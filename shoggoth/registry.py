"""The engines Shoggoth can use right now: the ones it runs, and the ones you connected.

Both come from engines.py's files in `engines.d`. An engine whose file has a `run:` section is one Shoggoth runs: a shipped one only when it
is in engines.SHOGGOTH_RUNS (llama.cpp; the other shipped `run:` sections are recipes for `engines new --from`), one of yours once you
allow it (asked once, and again when its files or its program change). Then each saved connection (connections.py) becomes an engine
that is only an address. A file that is wrong is skipped and reported with the line to fix; it never stops Shoggoth or the other
engines. Standard library only.
"""
import hashlib
import importlib.util
import os
import sys

import connections  # noqa: E402
import enginebase  # noqa: E402
import engines  # noqa: E402
import store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ID_RE = engines.ID_RE
_commands = engines._commands          # noqa: SLF001 - enginecheck reads them too


def files_of(e):
    """Every file an approval covers: the engine's file, its `<id>.py`, and the files in its `<id>/` folder."""
    out = [e.file] if e.file else []
    if getattr(e, "code", ""):
        out.append(e.code)
    folder = os.path.splitext(e.file)[0] if e.file else ""
    if folder and os.path.isdir(folder):
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            out += [os.path.join(root, n) for n in sorted(files)]
    return out


def fingerprint(e, program=""):
    """What an approval is for: every file of the engine (so a helper script can't change after you said yes) and the program it would
    run. A different file, or a different program at that name, asks again."""
    h = hashlib.sha256()
    base = os.path.dirname(e.file or "")
    for n, path in enumerate(files_of(e)):
        if n >= 200:
            break
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            h.update(os.path.relpath(path, base).encode() + b"\0" + f.read(2_000_000) + b"\0")
    if program:
        h.update(b"program\0" + os.path.realpath(program).encode())
    return h.hexdigest()


def _program(p):
    try:
        return (p.binary() if hasattr(p, "binary") else None) or ""
    except Exception:  # noqa: BLE001
        return ""


class Registry:
    def __init__(self, bundled=None, user=None, shoggoth_runs=None):
        self.bundled = bundled if bundled is not None else engines.BUNDLED
        self.user = user if user is not None else engines.user_dir()
        self.shoggoth_runs = tuple(shoggoth_runs if shoggoth_runs is not None else engines.SHOGGOTH_RUNS)
        self.engines, self.errors = {}, []

    # -- what engines are told about Shoggoth
    def context(self):
        s = store.load()
        def remember(eid, **kv):
            def put(st):
                mine = st.setdefault("engines", {}).setdefault(eid, {})
                for k, v in kv.items():
                    mine.pop(k, None) if v is None else mine.__setitem__(k, v)
            store.update(put)
        return enginebase.Context(library=(s.get("library") or {}).get("root", ""), data=store.data_dir(),
                                  settings=lambda eid: (store.load().get("engines") or {}).get(eid, {}), save=remember)

    def load(self):
        self.engines, self.errors = {}, []
        default = (self.bundled, self.user) == (engines.BUNDLED, engines.user_dir())
        got = engines.get() if default else engines.load([(self.bundled, True), (self.user, False)])
        self.errors = [dict(p) for p in got["problems"]]
        for rec in got["engines"]:
            if rec["runs"] and (not rec["_shipped"] or rec["id"] in self.shoggoth_runs):
                self._load_one(rec)
        self._load_connections()
        return self

    def _load_connections(self):
        """Connections come after the engines Shoggoth runs, so the default engine stays Shoggoth's llama.cpp."""
        for entry in connections.all():
            cid = entry["id"]
            if not ID_RE.match(cid):
                self.errors.append({"file": "connections", "error": "The connection %r has an id Shoggoth can't use. Remove it and connect it again." % cid})
            elif cid in self.engines:
                self.errors.append({"file": "connections", "error": "The connection %r uses the id of an engine that is already there, so it was skipped. Remove it and connect it again." % cid})
            else:
                self.engines[cid] = connections.Connection(entry, self.context())

    def load_file(self, fname, trusted=False):
        """Load the engine in one file on its own, as if it were one of yours (enginecheck). Returns the engine, or None (see .errors)."""
        defs, probs = engines.read_file(fname, os.path.basename(fname))
        self.errors += probs
        if probs or not defs or not defs[0]["runs"]:
            return None
        return self._load_one(dict(defs[0], _shipped=trusted))

    def _load_one(self, rec):
        label = "engines.d/%s" % os.path.basename(rec["_file"])
        spec, code = rec["_spec"], rec["_code"]
        cls = enginebase.GenericEngine
        if code:
            try:
                cls = self._import(code, spec["id"])
            except Exception as e:  # noqa: BLE001
                self.errors.append({"file": label, "error": "%s couldn't be loaded: %s" % (os.path.basename(code), e)})
                return None
        try:
            e = cls(spec, rec["_file"], self.context())
        except Exception as ex:  # noqa: BLE001
            self.errors.append({"file": label, "error": "The engine couldn't be set up: %s" % ex})
            return None
        e.code = code
        e.trusted = rec["_shipped"]
        e.approved = e.trusted or self.is_approved(e)
        self.engines[e.id] = e
        return e

    @staticmethod
    def _import(path, eid):
        spec = importlib.util.spec_from_file_location("shoggoth_engine_" + eid.replace("-", "_"), path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        cls = getattr(mod, "Engine", None) or getattr(mod, "Provider", None)          # Provider: what 5.0 beta called it
        if not (isinstance(cls, type) and issubclass(cls, enginebase.Base)):
            raise ValueError("it must define `class Engine(enginebase.GenericEngine)`")
        return cls

    # -- approval of engines the person added
    def is_approved(self, e):
        return ((store.load().get("engines") or {}).get(e.id) or {}).get("approved") == fingerprint(e, _program(e))

    def consent(self, e):
        """What a not-yet-approved engine would do, in words, or None when it needs no approval."""
        if e.trusted:
            return None
        spec, runs = e.spec, []
        run = spec.get("run") or {}
        if run.get("mode", "managed") == "managed" and run.get("start"):
            exe = os.path.basename(e.binary() or "") if hasattr(e, "binary") and e.binary() else os.path.basename(str(run["start"][0]).replace("{bin}", "its program"))
            runs.append("start a program on your computer (%s)" % (exe or "its program"))
        inst = spec.get("install") or {}
        if inst.get("url"):
            runs.append("download and run an installer from %s" % inst["url"])
        code = bool(getattr(e, "code", ""))
        if code:
            runs.append("run its own Python code inside Shoggoth")
        if not runs:
            return None                                    # it only points at an address that is already running
        return {"id": e.id, "name": e.name, "will": runs, "code": code, "unsafe_install": bool(inst.get("unsafe_install")),
                "commands": [{"where": w, "command": [(e.binary() or "its program") if str(x) == "{bin}" else x for x in c]} for w, c in _commands(spec)]}

    def approve(self, eid):
        e = self.engines.get(eid)
        if not e:
            raise enginebase.EngineError("No such engine.")
        fp = fingerprint(e, _program(e))
        store.update(lambda s: s.setdefault("engines", {}).setdefault(eid, {}).__setitem__("approved", fp))
        e.approved = True

    # -- what the rest of Shoggoth uses
    def get(self, eid):
        return self.engines.get(eid)

    def all(self):
        return list(self.engines.values())

    def summary(self):
        out = []
        for e in self.all():
            try:
                st = e.status()
            except NotImplementedError:
                st = e.summary()
            except Exception as ex:  # noqa: BLE001
                st = dict(e.summary(), problems=[str(ex)])
            try:
                us = e.update_status()
            except Exception:  # noqa: BLE001
                us = {"state": "idle", "text": "", "error": None}
            out.append(dict(st, consent=self.consent(e) if not e.approved else None, update=us))
        return {"engines": out, "errors": list(self.errors), "user_folder": self.user}


_default = {"r": None}


def default():
    if _default["r"] is None:
        _default["r"] = Registry().load()
    return _default["r"]


def reload():
    _default["r"] = Registry().load()
    return _default["r"]
