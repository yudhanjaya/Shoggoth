"""Engines: every inference engine and service Shoggoth knows, one file each, in one format.

An engine file is `engines.d/<id>.yaml` (or `.yml`, `.json`): next to this file for the ones Shoggoth ships, and the same folder in
Shoggoth's data folder for yours. A file of yours with the same `id` replaces the shipped one; `enabled: false` hides it. Files are read
again when any of them changes. A file whose name starts with `_` or `.` is never loaded (the template is `_template.yaml`).

Every section is optional:

    id, name, summary, category, tier, docs, enabled     what it is
    detect:    match, cwd, ports, identify               how the scan recognises it running (and binaries, health, for one Shoggoth runs)
    endpoint:  url, apis, context, loads, key, key_url, hint   how to talk to it (and base_url, models, for one Shoggoth runs)
    run:       how Shoggoth starts and stops it, with install, update, models, memory, capabilities and options beside it

A file with no `run:` section is data only. It can name and describe an engine, say where to find it and how to recognise it, and that
is all: it can't carry a command (`run`, `install`, `update`, `models`, `memory`, `capabilities`, `options`, `detect.binaries`,
`detect.health`, `endpoint.base_url` and `endpoint.models` are refused), and a url that isn't http(s) or a probe path that isn't a plain
GET path is refused too. A file with a `run:` section is an engine Shoggoth runs (registry.py): a shipped one only when Shoggoth runs it
itself (llama.cpp; the others are recipes you copy with `engines new`), one of yours once you allow it. `<id>.py` next to the file
adds code when YAML can't say it (`class Engine(enginebase.GenericEngine)`), and a folder `<id>/` holds any other files it needs.

A file with mistakes still loads what it can. Each bad engine is skipped and reported as {file, line?, error}, see `problems()`.
`engines check <file>` prints the same report for one file, and more (enginecheck.py). Standard library only (YAML is read by the copy
in _vendor).
"""
import copy
import difflib
import json
import os
import re
import shutil
import sys
import threading
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "_vendor"))
import yaml  # noqa: E402

import store  # noqa: E402

BUNDLED = os.path.join(HERE, "engines.d")
EXTS = (".yaml", ".yml", ".json")
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9._~/-]*$")                  # a plain GET path: no query, no fragment, no host
JSON_RE = re.compile(r"^\$[A-Za-z0-9_.\[\]*-]*$")
API_VERSION = 1
SHOGGOTH_RUNS = ("llamacpp",)    # the shipped engines Shoggoth runs itself; no file of yours may take their id

TOP = ("id", "name", "summary", "category", "tier", "api_version", "docs", "enabled",
       "detect", "endpoint", "run", "install", "update", "models", "memory", "capabilities", "options")
DETECT = ("match", "cwd", "ports", "identify", "binaries", "health")
ENDPOINT = ("url", "apis", "context", "loads", "key", "key_url", "hint", "base_url", "models")
# The settings Shoggoth reads in each section of an engine it runs. Anything else is probably a typo, and is refused with a close match.
SECTIONS = {
    "detect": set(DETECT),
    "endpoint": set(ENDPOINT),
    "install": {"method", "url", "checksum", "unsafe_install"},
    "update": {"check", "apply", "series_guard"},
    "run": {"mode", "start", "stop", "ready", "stop_grace_secs", "port_range"},
    "models": {"formats", "architectures", "excluded_architectures", "prefer_architectures", "data_dir", "download", "setup", "view", "serve"},
    "memory": {"group", "exclusive", "idle_stop_minutes", "start_estimate", "max_loaded"},
    "capabilities": {"context", "multi_model", "tuning", "activity"},
}
RUN_SECTIONS = ("run", "install", "update", "models", "memory", "capabilities", "options")
RUN_KEYS = (("detect", "binaries"), ("detect", "health"), ("endpoint", "base_url"), ("endpoint", "models"))
LISTS = {("detect", "binaries"), ("models", "formats"), ("models", "architectures"), ("models", "excluded_architectures"), ("models", "prefer_architectures")}
RUN_MODES = ("managed", "service", "external")
# Where the settings of a 5.0 beta definition went. A file that still uses them is told, and `migrate_user` rewrites yours.
MOVED = {"url": ("endpoint", "url"), "ports": ("detect", "ports"), "match": ("detect", "match"), "cwd": ("detect", "cwd"),
         "identify": ("detect", "identify"), "formats": ("endpoint", "apis"), "context": ("endpoint", "context"),
         "loads": ("endpoint", "loads"), "key": ("endpoint", "key"), "key_url": ("endpoint", "key_url"), "hint": ("endpoint", "hint")}
# What a definition looks like to the scan, the Connect form and the chat: the fields that say what an engine is and where it answers.
KEYS = ("id", "name", "category", "summary", "tier", "url", "ports", "match", "cwd", "identify", "formats", "context", "loads", "key",
        "key_url", "docs", "hint", "enabled", "runs")
CATEGORIES = ("local", "specialized", "hosted")
LOADS = ("router", "ollama", "fixed")
KEY_MODES = ("none", "optional", "required")
APIS = ("openai-completions", "openai-responses", "anthropic-messages", "google-generative-ai")
IDENTIFY_KEYS = ("path", "json", "equals", "header", "contains")
MAX_FILE = 500_000
MAX_PORTS = 1000
_lock = threading.Lock()
_cache = {"sig": None, "val": None}


def user_dir():
    return os.path.join(store.data_dir(), "engines.d")


def _files(folder):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names
            if n.lower().endswith(EXTS) and not n.startswith(("_", ".")) and os.path.isfile(os.path.join(folder, n))]


def code_for(fname):
    """The `<id>.py` next to an engine file, or "" when there is none."""
    py = os.path.splitext(fname)[0] + ".py"
    return py if os.path.isfile(py) else ""


# ---------------------------------------------------------------- checking one engine
def _scalar(v):
    return isinstance(v, (str, int, float)) and not isinstance(v, bool)


def _url(v, errs, key, empty_ok=True):
    if v in (None, ""):
        if not empty_ok:
            errs.append((key, "`%s` is needed." % key))
        return ""
    if not isinstance(v, str):
        errs.append((key, "`%s` must be a web address." % key))
        return ""
    u = urllib.parse.urlsplit(v.strip())
    try:
        u.port
    except ValueError:
        errs.append((key, "`%s` has a port that isn't a number between 1 and 65535." % key))
        return ""
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        errs.append((key, "`%s` must start with http:// or https:// and have no user name in it." % key))
        return ""
    return v.strip().rstrip("/")


def _text(d, key, errs, need=False, limit=600):
    v = d.get(key)
    if v is None:
        if need:
            errs.append((key, "needs `%s`." % key))
        return ""
    if _scalar(v):
        v = str(v)
    if not isinstance(v, str) or (need and not v.strip()):
        errs.append((key, "`%s` must be some text." % key))
        return ""
    if len(v) > limit:
        errs.append((key, "`%s` is longer than %d characters." % (key, limit)))
        return ""
    return v.strip()


def _choice(d, key, options, default, errs):
    v = d.get(key, default)
    if v not in options:
        errs.append((key, "`%s` must be one of: %s." % (key, ", ".join(options))))
        return default
    return v


def _words(d, key, errs):
    v = d.get(key)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(_scalar(x) and str(x).strip() for x in v):
        errs.append((key, "`%s` must be a list, like [a, b]." % key))
        return []
    return [str(x).strip() for x in v]


def _group(d, key, errs, allowed, label):
    """The list of groups under `key`, each with only the keys in `allowed`."""
    v = d.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        errs.append((key, "`%s` must be a list (lines starting with -)." % key))
        return []
    out = []
    for i, x in enumerate(v):
        if not isinstance(x, dict):
            errs.append((key, "%s %d must be a group of settings (key: value)." % (label, i + 1)))
            continue
        bad = [k for k in x if k not in allowed]
        for k in bad:
            errs.append((k, "unknown key `%s` in %s %d of `%s`." % (k, label, i + 1, key)))
        if not bad:
            out.append(x)
    return out


def _probe_path(v, errs, key):
    if not isinstance(v, str) or not PATH_RE.match(v) or ".." in v or "//" in v:
        errs.append((key, "`%s` must be a plain path such as /props (no address, no ?query)." % key))
        return None
    return v


def _json_path(v, errs, key):
    if not isinstance(v, str) or not JSON_RE.match(v):
        errs.append((key, "`%s` must be a path such as $.data[*].owned_by." % key))
        return None
    return v


def _identify(d, errs):
    out = []
    for x in _group(d, "identify", errs, IDENTIFY_KEYS, "signature"):
        n = len(errs)
        item = {"path": _probe_path(x.get("path"), errs, "path")}
        if "json" in x:
            item["json"] = _json_path(x["json"], errs, "json")
        if "header" in x:
            if not isinstance(x["header"], str) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", x["header"]):
                errs.append(("header", "`header` must be a header name such as Server."))
            item["header"] = x["header"]
            if "equals" not in x and "contains" not in x:
                errs.append(("header", "a `header` signature needs `equals` or `contains`."))
        for k in ("equals", "contains"):
            if k in x:
                if not _scalar(x[k]) and not isinstance(x[k], bool):
                    errs.append((k, "`%s` must be a word or number." % k))
                item[k] = str(x[k])
        if len(errs) == n:
            out.append(item)
    return out


def _apis(d, errs):
    out = []
    for x in _group(d, "apis", errs, ("api", "match"), "format"):
        n = len(errs)
        api, pat = x.get("api"), x.get("match")
        if api not in APIS:
            errs.append(("api", "`api` must be one of: %s." % ", ".join(APIS)))
        if pat is not None:
            try:
                re.compile(str(pat))
            except re.error as e:
                errs.append(("match", "`match` isn't a usable pattern (%s)." % e))
        if len(errs) == n:
            out.append({"api": api, **({"match": str(pat)} if pat is not None else {})})
    return out


def _context(d, errs):
    v = d.get("context")
    if v in (None, {}):
        return {}
    if not isinstance(v, dict):
        errs.append(("context", "`context` must be a group with `path` and `json`."))
        return {}
    n = len(errs)
    for k in v:
        if k not in ("path", "json"):
            errs.append((k, "unknown key `%s` in `context`." % k))
    p, j = _probe_path(v.get("path"), errs, "path"), _json_path(v.get("json"), errs, "json")
    return {"path": p, "json": j} if len(errs) == n else {}


def port_list(spec):
    """8080, "8080-8089", or a list of either -> [8080, ...]. ValueError for anything else."""
    out = []
    for item in spec if isinstance(spec, list) else [spec]:
        if isinstance(item, bool):
            raise ValueError(item)
        a, _, b = str(item).strip().partition("-")
        lo, hi = int(a), int(b or a)
        if not (0 < lo <= hi < 65536):
            raise ValueError(item)
        out += list(range(lo, hi + 1))
        if len(out) > MAX_PORTS:
            raise ValueError(item)
    return out


def _ports(d, errs):
    v = d.get("ports")
    if v is None:
        return []
    try:
        return port_list(v)
    except (ValueError, TypeError):
        errs.append(("ports", "`ports` must be port numbers or ranges, like [8080] or 8090-8099."))
        return []


def _section(d, name, errs):
    """The group `name` in the file ({} when it isn't there), with every key it may hold."""
    v = d.get(name)
    if v is None:
        return {}
    if not isinstance(v, dict):
        errs.append((name, "`%s:` must be a group of settings (key: value lines, indented under %s:)." % (name, name)))
        return {}
    known = SECTIONS.get(name)
    for k in v if known else []:
        if k not in known:
            near = difflib.get_close_matches(str(k), sorted(known), 1)
            errs.append((str(k), "unknown key `%s.%s`%s." % (name, k, " (did you mean `%s.%s`?)" % (name, near[0]) if near else "")))
    return v


def _commands(spec):
    """Every (path, value) in an engine that is a command: a list of strings run without a shell."""
    out = []
    run = spec.get("run") or {}
    for k in ("start", "stop"):
        if k in run:
            out.append(("run." + k, run[k]))
    for k in ("check", "apply"):
        c = (spec.get("update") or {}).get(k)
        if isinstance(c, dict) and "command" in c:
            out.append(("update.%s.command" % k, c["command"]))
    m = spec.get("models") or {}
    for k in ("command", "plan"):
        if k in (m.get("setup") or {}):
            out.append(("models.setup." + k, m["setup"][k]))
    t = (spec.get("capabilities") or {}).get("tuning")
    if isinstance(t, dict):
        for k in ("plan", "run", "undo"):
            if k in t and isinstance(t[k], list):
                out.append(("capabilities.tuning." + k, t[k]))
    return out


def _walk_strings(o, path=""):
    if isinstance(o, str):
        yield path, o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from _walk_strings(v, "%s.%s" % (path, k) if path else str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _walk_strings(v, "%s[%d]" % (path, i))


def _check_run(spec, has_code, errs):
    """The checks for an engine Shoggoth runs: commands are lists of words, it says how to start it and how to tell it is ready."""
    import enginebase                     # here, not at the top: enginebase is only needed for engines that run
    for sec, key in sorted(LISTS):
        v = (spec.get(sec) or {}).get(key)
        if isinstance(v, (str, int, dict)) and not isinstance(v, bool):
            errs.append((key, "`%s.%s` must be a list, like [a, b]." % (sec, key)))
    for sec in RUN_SECTIONS:
        if spec.get(sec) is not None and not isinstance(spec[sec], dict):
            errs.append((sec, "`%s:` must be a group of settings (key: value lines, indented under %s:)." % (sec, sec)))
    if errs:
        return                            # the checks below assume the shape is right
    run = spec.get("run") or {}
    mode = run.get("mode", "managed")
    if mode not in RUN_MODES:
        errs.append(("mode", "`run.mode` must be one of %s, not %r." % (", ".join(RUN_MODES), mode)))
    if mode == "managed" and not has_code and not run.get("start"):
        errs.append(("run", "`run.start`: a managed engine needs the command that starts it."))
    for path, c in _commands(spec):
        if not (isinstance(c, list) and c and all(isinstance(x, (str, int)) for x in c)):
            errs.append((path.rsplit(".", 1)[-1], "`%s`: a command is a list of words, like [\"{bin}\", serve, --port, \"{port}\"]; never one shell string." % path))
    ep = spec.get("endpoint") or {}
    if not has_code and mode != "service" and not ep.get("base_url"):
        errs.append(("endpoint", "`endpoint.base_url`: the address other programs use, like http://127.0.0.1:{port}/v1."))
    inst = spec.get("install") or {}
    if inst.get("url") and not str(inst["url"]).startswith("https://"):
        errs.append(("install", "`install.url` must start with https://."))
    if inst.get("url") and not inst.get("checksum") and not inst.get("unsafe_install"):
        errs.append(("install", "`install`: a download needs a `checksum` (url and name), or `unsafe_install: true` to say it has none."))
    if run.get("port_range") is not None:
        try:
            port_list(run["port_range"])
        except (ValueError, TypeError):
            errs.append(("port_range", "`run.port_range`: write ports as 8080 or 8080-8089."))
    filled = {k: spec[k] for k in RUN_SECTIONS if k in spec}       # where {variables} are filled in; a hint or a pattern may hold braces
    for sec, key in RUN_KEYS:
        if key in (spec.get(sec) or {}):
            filled["%s.%s" % (sec, key)] = spec[sec][key]
    for path, t in _walk_strings(filled):
        try:
            enginebase.fill(t, **{})
        except enginebase.EngineError as e:
            errs.append((path.rsplit(".", 1)[-1].split("[")[0], "`%s`: %s" % (path, e)))
        except (ValueError, IndexError, KeyError):
            errs.append((path.rsplit(".", 1)[-1].split("[")[0], "`%s`: curly braces must hold a single variable name, like {port}." % path))
    serve = (spec.get("models") or {}).get("serve")
    if serve not in (None, "file"):
        errs.append(("serve", "`models.serve`: the only choice is `file` (each model is started from its file)."))
    uses_file = any("{model_file}" in " ".join(map(str, c)) for _, c in _commands(spec) if isinstance(c, list))
    if mode == "managed" and not has_code:
        if not (spec.get("detect") or {}).get("health") and not (run.get("ready") or {}).get("path"):
            errs.append(("ready", "`run.ready`: say how Shoggoth can tell the engine is ready, like {path: /health} (or set detect.health)."))
        if serve == "file" and not uses_file:
            errs.append(("serve", "`models.serve` is `file`, but run.start never uses {model_file}, so the engine would not be told which file to load."))
        if uses_file and serve != "file":
            errs.append(("start", "`run.start` uses {model_file}, which only has a value when models.serve is `file`."))


def clean(d, has_code=False):
    """(engine, errors) for one parsed entry. Errors are [(key, message)]; the engine is None when there are any.

    The engine is the flat view the scan, the Connect form and the chat read (KEYS), with `_spec`: the file's own sections, for the
    registry to run it."""
    errs = []
    if not isinstance(d, dict):
        return None, [("", "an engine must be a group of settings (key: value).")]
    for k in d:
        if k in MOVED:
            sec, new = MOVED[k]
            errs.append((str(k), "`%s` now goes under `%s:` as `%s`. `engines migrate` rewrites your files." % (k, sec, new)))
        elif k not in TOP:
            near = difflib.get_close_matches(str(k), TOP, 1)
            errs.append((str(k), "unknown key `%s`%s." % (k, " (did you mean `%s`?)" % near[0] if near else "")))
    runs = d.get("run") is not None
    det, ep = _section(d, "detect", errs), _section(d, "endpoint", errs)
    if runs:
        for sec in RUN_SECTIONS:
            _section(d, sec, errs)
    else:
        for sec in RUN_SECTIONS[1:]:
            if d.get(sec) is not None:
                errs.append((sec, "`%s:` only belongs in an engine Shoggoth runs (a file with a `run:` section). Without one, a file can't carry a command." % sec))
        for sec, key in RUN_KEYS:
            if key in (d.get(sec) if isinstance(d.get(sec), dict) else {}):
                errs.append((key, "`%s.%s` only belongs in an engine Shoggoth runs (a file with a `run:` section)." % (sec, key)))
    eid = d.get("id")
    if not isinstance(eid, str) or not ID_RE.match(eid):
        errs.append(("id", "`id` must be 2 to 48 lowercase letters, digits, - or _, starting with a letter."))
        eid = None
    enabled = d.get("enabled", True)
    if not isinstance(enabled, bool):
        errs.append(("enabled", "`enabled` must be true or false."))
        enabled = True
    if d.get("api_version", API_VERSION) != API_VERSION:
        errs.append(("api_version", "`api_version` must be %d (this Shoggoth reads version %d files), or left out." % (API_VERSION, API_VERSION)))
    out = {"id": eid, "enabled": enabled, "name": _text(d, "name", errs, need=enabled) or (eid or "")}
    out["category"] = _choice(d, "category", CATEGORIES, "local", errs)
    out["summary"] = _text(d, "summary", errs)
    out["tier"] = _text(d, "tier", errs)
    out["docs"] = _url(d.get("docs"), errs, "docs")
    out["url"] = _url(ep.get("url"), errs, "url")
    out["ports"] = _ports(det, errs)
    out["match"] = _words(det, "match", errs)
    out["cwd"] = _words(det, "cwd", errs)
    out["identify"] = _identify(det, errs)
    out["formats"] = _apis(ep, errs)
    out["context"] = _context(ep, errs)
    out["loads"] = _choice(ep, "loads", LOADS, "fixed", errs)
    out["key"] = _choice(ep, "key", KEY_MODES, "none", errs)
    out["key_url"] = _url(ep.get("key_url"), errs, "key_url")
    out["hint"] = _text(ep, "hint", errs)
    out["runs"] = runs
    if out["url"] and not out["ports"]:
        p = urllib.parse.urlsplit(out["url"]).port
        out["ports"] = [p] if p and urllib.parse.urlsplit(out["url"]).hostname in ("127.0.0.1", "localhost", "::1") else []
    if runs and not errs:
        _check_run(d, has_code, errs)
    out["_spec"] = d
    return (None if errs else out), errs


def public(e):
    """An engine as the page and the rest of Shoggoth see it: KEYS, without the file's own sections."""
    return {k: copy.deepcopy(v) for k, v in e.items() if not k.startswith("_")}


# ---------------------------------------------------------------- reading files
def _line(text, key):
    """The first line that holds `key` as a key, else None."""
    if not key:
        return None
    pat = re.compile(r"""^\s*(?:-\s*)?["']?%s["']?\s*:""" % re.escape(key))
    for i, ln in enumerate(text.splitlines(), 1):
        if pat.match(ln):
            return i
    return None


def _problem(label, error, line=None):
    p = {"file": label, "error": error}
    if line:
        p["line"] = line
    return p


MAX_YAML_NODES = 20000       # nodes after aliases are expanded
MAX_YAML_DEPTH = 40


class YamlTooBig(yaml.YAMLError):
    problem = "it uses too many anchors/aliases or is nested too deeply"


def _yaml_load(text):
    """yaml.safe_load, but the node graph is measured first: aliases make a few lines expand into a huge value ("billion laughs"),
    so a file whose expanded size or depth is over the limit is refused before anything is built."""
    loader = yaml.SafeLoader(text)
    try:
        node = loader.get_single_node()
        if node is not None:
            sizes, active = {}, set()

            def size(n, depth):
                if depth > MAX_YAML_DEPTH or id(n) in active:        # too deep, or an anchor that contains itself
                    raise YamlTooBig()
                if id(n) in sizes:
                    return sizes[id(n)]
                active.add(id(n))
                total = 1
                kids = n.value if isinstance(n, yaml.SequenceNode) else [x for kv in n.value for x in kv] if isinstance(n, yaml.MappingNode) else []
                for k in kids:
                    total += size(k, depth + 1)
                    if total > MAX_YAML_NODES:
                        raise YamlTooBig()
                active.discard(id(n))
                sizes[id(n)] = total
                return total
            size(node, 0)
        return loader.construct_document(node) if node is not None else None
    finally:
        loader.dispose()


def _parse(fname):
    """(document, text, problem or None) for one file."""
    try:
        with open(fname, encoding="utf8") as f:
            text = f.read(MAX_FILE + 1)
    except (OSError, UnicodeDecodeError) as e:
        return None, "", ("couldn't read it (%s)." % (getattr(e, "strerror", None) or "not text"), None)
    if len(text) > MAX_FILE:
        return None, text, ("the file is bigger than %d KB." % (MAX_FILE // 1000), None)
    try:
        return (json.loads(text) if fname.lower().endswith(".json") else _yaml_load(text)), text, None
    except json.JSONDecodeError as e:
        return None, text, ("isn't valid JSON: %s." % e.msg, e.lineno)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        return None, text, ("isn't valid YAML: %s." % (getattr(e, "problem", None) or e), mark.line + 1 if mark else None)


def read_file(fname, label=None):
    """([engines], [problems]) for one file. A bad engine is left out and reported; the rest still load. Each engine carries `_file` and
    `_code` (its `<id>.py`, only for a file that holds one engine)."""
    label = label or os.path.basename(fname)
    doc, text, bad = _parse(fname)
    if bad:
        return [], [_problem(label, bad[0], bad[1])]
    items = doc if isinstance(doc, list) else [doc]
    if doc is None or items == []:
        return [], [_problem(label, "holds no engines.")]
    code = code_for(fname) if len(items) == 1 else ""
    defs, probs = [], []
    for item in items:
        d, errs = clean(item, has_code=bool(code))
        for key, msg in errs:
            probs.append(_problem(label, msg, _line(text, key)))
        if d is not None:
            d["_file"], d["_code"] = os.path.abspath(fname), code
            defs.append(d)
    return defs, probs


def load(folders=None):
    """{engines, problems}: the shipped engines first, then yours (same id replaces, enabled false hides). `folders` is
    [(folder, shipped?)], by default this file's engines.d and the one in Shoggoth's data folder."""
    folders = folders if folders is not None else [(BUNDLED, True), (user_dir(), False)]
    byid, order, probs = {}, [], []
    for folder, shipped in folders:
        if not folder:
            continue
        for fname in _files(folder):
            label = "engines.d/%s" % os.path.basename(fname)
            defs, p = read_file(fname, label)
            probs += p
            for d in defs:
                if not shipped and d["id"] in SHOGGOTH_RUNS:
                    probs.append(_problem(label, "the id `%s` is the engine Shoggoth runs itself. Choose another id." % d["id"], 1))
                    continue
                d["_shipped"] = shipped
                if d["id"] not in byid:
                    order.append(d["id"])
                byid[d["id"]] = d
    found = [byid[i] for i in order if byid[i]["enabled"]]
    for e in found:
        if e["category"] == "hosted":
            e["host"] = urllib.parse.urlsplit(e["url"]).hostname or ""      # where the key goes, for the UI to show beside the key field
    found.sort(key=lambda e: e["id"] == "other")             # the catch-all is always last
    return {"engines": found, "problems": probs}


def _sig():
    out = []
    for folder in (BUNDLED, user_dir()):
        out.append(folder)
        for f in _files(folder):
            for g in (f, os.path.splitext(f)[0] + ".py"):
                try:
                    out.append((g, os.stat(g).st_mtime_ns))
                except OSError:
                    out.append((g, None))
    return tuple(out)


def get():
    """load(), kept until a file is added, removed or changed."""
    sig = _sig()
    with _lock:
        if _cache["sig"] != sig:
            _cache["val"], _cache["sig"] = load(), sig
        return _cache["val"]


def definitions():
    """Every engine Shoggoth knows, as the scan and the chat read it. The one Shoggoth runs itself isn't among them: it is never found
    on a port or connected by address."""
    return [public(e) for e in get()["engines"] if e["id"] not in SHOGGOTH_RUNS]


def presets():
    """The engines the Connect form offers: every definition, except an engine of yours that runs and has no usual address."""
    return [e for e in definitions() if not e["runs"] or e["url"] or e.get("id") == "other"]


def by_id(eid):
    return next((e for e in definitions() if e["id"] == eid), None)


DEFAULT_API = "openai-completions"


def api_for(engine, model):
    """The API format a hosted service wants for one model: the first `endpoint.apis` rule whose `match` fits the model name (a rule with
    no `match` fits everything), else OpenAI chat completions. `engine` is an engine id or a definition."""
    d = by_id(engine) if isinstance(engine, str) else engine
    for rule in (d or {}).get("formats") or []:
        pat = rule.get("match")
        if pat is None or re.search(pat, str(model or ""), re.I):
            return rule["api"]
    return DEFAULT_API


def pi_base_url(api, url):
    """The base address Pi's client for `api` wants, given a service's OpenAI-style address (".../v1"). Pi's Anthropic client adds /v1/messages
    itself, the Responses client adds /responses, and Google's adds /models/<name>:streamGenerateContent after the version."""
    u = str(url or "").rstrip("/")
    if api == "anthropic-messages":
        return u[:-3] if u.endswith("/v1") else u
    if api == "google-generative-ai":
        i = u.find("/v1beta")
        if i >= 0:
            return u[:i + 7]
        return (u[:-3] if u.endswith("/v1") else u) + "/v1beta"
    return u


def gemini_chat_models(listing):
    """Names of the models in a Gemini `GET /v1beta/models` reply that can chat (`supportedGenerationMethods` has generateContent), without
    the `models/` prefix. Embedding, image-only and other models stay out of the picker."""
    out = []
    for m in (listing.get("models") if isinstance(listing, dict) else None) or []:
        if isinstance(m, dict) and "generateContent" in (m.get("supportedGenerationMethods") or []) and m.get("name"):
            n = str(m["name"])
            out.append(n[7:] if n.startswith("models/") else n)
    return out


def problems():
    """[{file, line?, error}] for every engine that was left out, shipped or yours."""
    return [dict(p) for p in get()["problems"]]


# ---------------------------------------------------------------- the 5.0 beta files, carried over
def convert(doc):
    """A 5.0 beta definition (flat `url`, `ports`, `match`, `formats`...) in this format. Anything else comes back as it was."""
    if isinstance(doc, list):
        return [convert(x) for x in doc]
    if not isinstance(doc, dict) or not any(k in doc for k in MOVED):
        return doc
    out = {}
    for k, v in doc.items():
        if k in MOVED:
            sec, new = MOVED[k]
            if not isinstance(out.get(sec), dict):
                out[sec] = {}
            out[sec][new] = v
        elif k in ("detect", "endpoint") and isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def _dump(doc, fname, header=""):
    with open(fname, "w", encoding="utf8") as f:
        if fname.lower().endswith(".json"):
            json.dump(doc, f, indent=2)
        else:
            f.write(header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=140))


NOTE = """Shoggoth 5.0 keeps every engine in one folder, engines.d, in one format. What was here has moved:

  providers/<id>/provider.yaml  ->  engines.d/<id>.yaml
  providers/<id>/provider.py    ->  engines.d/<id>.py
  providers/<id>/<other files>  ->  engines.d/<id>/

Shoggoth asks again before it runs an engine you added, because the files it checks moved.
This folder is no longer read, and can be deleted.
"""


def migrate_user(data=None):
    """Carry the 5.0 beta files over, once: definitions in <data>/engines.d are rewritten in this format (the originals kept in
    engines.d/_before-5.0/), and each <data>/providers/<id>/ folder becomes engines.d/<id>.yaml, .py and <id>/. Returns
    [(what, where)] for what it changed. Nothing is deleted: providers/ is left with a note saying where things went."""
    data = data or store.data_dir()
    dest = os.path.join(data, "engines.d")
    keep = os.path.join(dest, "_before-5.0")
    done = []

    def backup(path):
        os.makedirs(keep, exist_ok=True)
        to = os.path.join(keep, os.path.basename(path))
        n = 1
        while os.path.exists(to):
            n += 1
            to = os.path.join(keep, "%s.%d" % (os.path.basename(path), n))
        shutil.copy2(path, to)

    for fname in _files(dest):
        doc, _text_, bad = _parse(fname)
        if bad or convert(doc) == doc:
            continue
        backup(fname)
        _dump(convert(doc), fname, "# Carried over from Shoggoth 5.0 beta (the original is in _before-5.0/).\n")
        done.append(("rewrote", fname))
    old = os.path.join(data, "providers")
    try:
        names = sorted(os.listdir(old))
    except OSError:
        names = []
    for name in names:
        src = os.path.join(old, name)
        yml = os.path.join(src, "provider.yaml")
        if name.startswith((".", "_")) or not os.path.isfile(yml):
            continue
        os.makedirs(dest, exist_ok=True)
        target = os.path.join(dest, name + ".yaml")
        if os.path.exists(target):                 # a definition of the same name: one file holds both now
            doc, _t, bad = _parse(target)
            mine, _t2, bad2 = _parse(yml)
            if bad or bad2 or not isinstance(doc, dict) or not isinstance(mine, dict):
                target = os.path.join(dest, name + "-engine.yaml")
                shutil.copy2(yml, target)
            else:
                backup(target)
                both = convert(doc)
                for k, v in mine.items():
                    if k in ("detect", "endpoint") and isinstance(v, dict) and isinstance(both.get(k), dict):
                        both[k].update(v)
                    else:
                        both[k] = v
                _dump(both, target, "# Carried over from Shoggoth 5.0 beta: %s and providers/%s/provider.yaml.\n" % (os.path.basename(target), name))
        else:
            shutil.copy2(yml, target)
        stem = os.path.splitext(target)[0]
        if os.path.isfile(os.path.join(src, "provider.py")):
            shutil.copy2(os.path.join(src, "provider.py"), stem + ".py")
        rest = [x for x in os.listdir(src) if x not in ("provider.yaml", "provider.py", "__pycache__")]
        if rest:
            os.makedirs(stem, exist_ok=True)
            for x in rest:
                shutil.move(os.path.join(src, x), os.path.join(stem, x))
        shutil.rmtree(src, ignore_errors=True)
        done.append(("moved", target))
    if any(w == "moved" for w, _ in done):
        try:
            with open(os.path.join(old, "MOVED.txt"), "w") as f:
                f.write(NOTE)
        except OSError:
            pass
    if done:
        _cache["sig"] = None
    return done


# ---------------------------------------------------------------- the command line
def main(argv):
    """`engines check|new|list|doctor|migrate ...` (enginecheck.py). Returns the exit code."""
    import enginecheck
    return enginecheck.main(argv)
