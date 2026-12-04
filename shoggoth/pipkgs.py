"""Pi packages: npm packages that add extensions, skills or prompts to Pi. The person installs, updates and removes any package they
choose, at their own risk: Shoggoth doesn't review what a package does. It does check every download against the sha512 npm
publishes, takes dependencies only from the npm registry, caps sizes, and never runs a lifecycle script. Nothing here calls npm or an
install hook, so the files are only unpacked. recommendations/pi-packages.yaml is a short list of suggestions with notes on known
problems. Standard library only.

Each package is unpacked to <data>/pi-packages/<name>@<version>/ with its dependencies in node_modules beside it.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "_vendor"))
import yaml  # noqa: E402

import piup  # noqa: E402
import store  # noqa: E402

LIST_FILE = os.path.join(HERE, "recommendations", "pi-packages.yaml")
MARK = ".shoggoth-package.json"
MAX_TARBALL = 60 * 1024 * 1024
MAX_UNPACKED = 150 * 1024 * 1024          # per package, its dependencies included
MAX_PACKAGES = 400                         # how many packages one install may pull in
NAME_RE = re.compile(r"^(@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
# Pi supplies these to its packages; a second copy in node_modules would split Pi's registries.
HOST_PROVIDED = {"@earendil-works/pi-ai", "@earendil-works/pi-agent-core", "@earendil-works/pi-coding-agent", "@earendil-works/pi-tui", "typebox"}
_lock = threading.RLock()
_start_lock = threading.Lock()
RUNS_CODE = "Runs code on your computer"
# What the install in progress is doing: state idle | installing | done | error, done of total packages fetched.
UPD = {"state": "idle", "name": None, "done": 0, "total": 0, "error": None}


def root():
    return os.path.join(store.data_dir(), "pi-packages")


def _dirname(name, version):
    return "%s@%s" % (name.replace("/", "__"), version)


def suggested():
    """The suggestions list: [{name, version, integrity, enabled, notes}]. Entries with a bad name or version are left out. The
    version and integrity pin what to install when the person picks a suggestion without naming a version."""
    try:
        with open(LIST_FILE, encoding="utf8") as f:
            doc = yaml.safe_load(f.read(200000))
    except (OSError, yaml.YAMLError):
        return []
    out = []
    for e in doc if isinstance(doc, list) else []:
        if not isinstance(e, dict):
            continue
        name, ver, integ = str(e.get("name") or ""), str(e.get("version") or ""), str(e.get("integrity") or "")
        if not NAME_RE.match(name) or (ver and not VERSION_RE.match(ver)) or (integ and not integ.startswith("sha512-")):
            continue
        out.append({"name": name, "version": ver, "integrity": integ, "notes": str(e.get("notes") or "")})
    return out


# ---------------------------------------------------------------- versions
def _parse(v):
    """([major, minor, patch], prerelease); a missing or x part is None."""
    m = re.match(r"^v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$", v.strip())
    if not m:
        raise RuntimeError("Can't read the version range '%s'." % v)
    return [None if (g is None or g in "xX*") else int(g) for g in m.groups()[:3]], m.group(4)


def _cmp(a, b):
    """Compare two exact versions; a prerelease sorts before its release."""
    (an, ap), (bn, bp) = _parse(a), _parse(b)
    an, bn = tuple(an), tuple(bn)
    if an != bn:
        return -1 if an < bn else 1
    if ap == bp:
        return 0
    if ap is None or bp is None:
        return 1 if ap is None else -1
    xs, ys = ap.split("."), bp.split(".")
    for x, y in zip(xs, ys):
        if x == y:
            continue
        if x.isdigit() and y.isdigit():
            return -1 if int(x) < int(y) else 1
        if x.isdigit() != y.isdigit():
            return -1 if x.isdigit() else 1
        return -1 if x < y else 1
    return (len(xs) > len(ys)) - (len(xs) < len(ys))


def _comparators(token):
    """One range token (^1.2.3, ~1.2, 1.x, >=1.0.0, 1.2.3) as a list of (op, version) pairs, all of which must hold."""
    m = re.match(r"^(\^|~>?|>=|<=|>|<|=)?(.+)$", token)
    op, (ma, mi, pa), pre = m.group(1) or "", _parse(m.group(2))[0], _parse(m.group(2))[1]
    full = None not in (ma, mi, pa)
    lo = "%d.%d.%d" % (ma or 0, mi or 0, pa or 0) + ("-" + pre if pre else "")
    if ma is None:
        return [] if op in ("", "=", "^", "~", "~>") else ([(">=", "0.0.0")] if op in (">=", "<=") else [("<", "0.0.0")])
    nxt_minor = "%d.%d.0" % (ma, (mi or 0) + 1)
    nxt_major = "%d.0.0" % (ma + 1)
    if op in ("", "="):
        return [("=", lo)] if full else [(">=", lo), ("<", nxt_major if mi is None else nxt_minor)]
    if op == "^":
        if ma > 0 or mi is None:
            hi = nxt_major
        elif mi > 0 or pa is None:
            hi = nxt_minor
        else:
            hi = "0.0.%d" % (pa + 1)
        return [(">=", lo), ("<", hi)]
    if op in ("~", "~>"):
        return [(">=", lo), ("<", nxt_major if mi is None else nxt_minor)]
    if op == ">=":
        return [(">=", lo)]
    if op == "<":
        return [("<", lo)]
    if op == ">":
        return [(">", lo)] if full else [(">=", nxt_major if mi is None else nxt_minor)]
    return [("<=", lo)] if full else [("<", nxt_major if mi is None else nxt_minor)]       # <=


_OPS = {"=": lambda c: c == 0, ">=": lambda c: c >= 0, "<=": lambda c: c <= 0, ">": lambda c: c > 0, "<": lambda c: c < 0}


def satisfies(version, rng):
    """Whether an exact version meets an npm range (^ ~ x-ranges, comparators, hyphen ranges, ||). A prerelease only matches exactly."""
    rng = (rng or "*").strip()
    pre = _parse(version)[1]
    if rng in ("", "*", "latest", "x"):
        return not pre
    for alt in rng.split("||"):
        alt = re.sub(r"^\s*(\S+)\s+-\s+(\S+)\s*$", r">=\1 <=\2", alt.strip())
        alt = re.sub(r"(>=|<=|>|<|=|\^|~>?)\s+", r"\1", alt)
        pairs = [p for tok in alt.split() for p in _comparators(tok)]
        if pre and not any(o == "=" and v == version for o, v in pairs):
            continue
        if all(_OPS[o](_cmp(version, v)) for o, v in pairs):
            return True
    return False


def _pick(versions, rng):
    best = None
    for v in versions:
        if VERSION_RE.match(v) and satisfies(v, rng) and (best is None or _cmp(v, best) > 0):
            best = v
    if best is None:
        raise RuntimeError("No published version fits '%s'." % rng)
    return best


# ---------------------------------------------------------------- registry
def _url(name, *rest):
    return piup.REGISTRY.rstrip("/") + "/" + "/".join([name] + list(rest))


def _meta(name, version):
    meta = piup._get_json(_url(name, version))
    dist = meta.get("dist") or {}
    integ = str(dist.get("integrity") or "")
    if not integ.startswith("sha512-") or not dist.get("tarball"):
        raise RuntimeError("npm didn't publish a checksum for %s, so Shoggoth won't install it." % name)
    if str(meta.get("name")) != name or str(meta.get("version")) != version:
        raise RuntimeError("npm answered with a different package than %s@%s." % (name, version))
    return meta


def latest(name):
    """The version npm calls latest, or the highest release when it names none."""
    doc = piup._get_json(_url(name))
    versions = list((doc.get("versions") or {}).keys())
    tag = str((doc.get("dist-tags") or {}).get("latest") or "")
    if tag in versions and VERSION_RE.match(tag):
        return tag
    return _pick(versions, "*")


def _resolve(name, rng):
    """The exact version of `name` that fits `rng`, from the registry."""
    if VERSION_RE.match(rng):
        return rng
    doc = piup._get_json(_url(name))
    return _pick(list((doc.get("versions") or {}).keys()), rng)


def _read_version(d):
    try:
        with open(os.path.join(d, "package.json")) as f:
            return str(json.load(f).get("version") or "")
    except (OSError, ValueError):
        return ""


class _Job:
    """One install: fetches and unpacks packages, counting what it has taken."""

    def __init__(self, work, on_step=None):
        self.count, self.size, self.total = 0, 0, 0
        self.on_step = on_step
        self.tmp = os.path.join(work, ".dl")
        os.makedirs(self.tmp, exist_ok=True)

    def step(self):
        if self.on_step:
            self.on_step(self.count, max(self.total, self.count))

    def fetch(self, name, version, dest, expect=None):
        if not NAME_RE.match(name):
            raise RuntimeError("'%s' isn't a valid package name." % name)
        self.count += 1
        if self.count > MAX_PACKAGES:
            raise RuntimeError("This package pulls in too many others, so it was not installed.")
        meta = _meta(name, version)
        integ = meta["dist"]["integrity"]
        if expect and integ != expect:
            raise RuntimeError("npm's checksum for %s@%s differs from the one Shoggoth was given, so it was not installed." % (name, version))
        tar = urllib.parse.urlparse(meta["dist"]["tarball"])
        reg = urllib.parse.urlparse(piup.REGISTRY)
        if tar.scheme not in ("http", "https") or tar.scheme != reg.scheme or tar.netloc != reg.netloc:
            raise RuntimeError("%s is hosted outside the npm registry, so it was not installed." % name)
        path = os.path.join(self.tmp, "%d.tgz" % self.count)
        piup._download(meta["dist"]["tarball"], path, integ, max_bytes=MAX_TARBALL)
        piup._extract(path, dest, limit=MAX_UNPACKED - self.size)
        os.remove(path)
        for d, dirs, files in os.walk(dest):
            if d == dest and "node_modules" in dirs:
                dirs.remove("node_modules")                       # already counted when it was unpacked
            self.size += sum(os.path.getsize(os.path.join(d, f)) for f in files)
        if not os.path.isfile(os.path.join(dest, "package.json")):
            raise RuntimeError("%s has no package.json, so it was not installed." % name)
        self.step()
        return meta

    def deps(self, meta, where, top):
        """Install meta's dependencies. They go in <top>/node_modules, or <where>/node_modules when a different version is already there.
        All of a package's own dependencies are placed before any of theirs, so what a package asks for directly gets the shared spot."""
        placed = []
        for dep, rng in sorted((meta.get("dependencies") or {}).items()):
            if dep in HOST_PROVIDED:
                continue
            if not NAME_RE.match(dep) or not isinstance(rng, str) or re.match(r"^(npm:|file:|git|https?:|link:|workspace:|[\w.-]+/[\w.-]+$)", rng.strip()):
                raise RuntimeError("%s depends on '%s' from somewhere other than the npm registry, so it was not installed." % (meta.get("name"), dep))
            rng = rng.strip() or "*"
            nested = os.path.join(where, "node_modules", dep)
            if any((_read_version(p) and satisfies(_read_version(p), rng)) for p in (nested, os.path.join(top, "node_modules", dep))):
                continue
            ver = _resolve(dep, rng)
            dest = os.path.join(top, "node_modules", dep)
            if os.path.exists(dest):
                dest = nested
            self.total += 1
            self.step()
            placed.append((self.fetch(dep, ver, dest), dest))
        for sub, dest in placed:
            self.deps(sub, dest, top)


# ---------------------------------------------------------------- what is installed
def installed():
    """[{name, version, dir}] for every package that was installed completely, sorted by name."""
    out = []
    try:
        names = os.listdir(root())
    except OSError:
        return out
    for d in names:
        try:
            with open(os.path.join(root(), d, MARK)) as f:
                m = json.load(f)
            out.append({"name": str(m["name"]), "version": str(m["version"]), "dir": os.path.join(root(), d)})
        except (OSError, ValueError, KeyError):
            continue
    return sorted(out, key=lambda p: (p["name"], piup.vkey(p["version"])))


SPEC_URL = re.compile(r"^https?://(?:www\.)?npmjs\.com/package/((?:@[^/]+/)?[^/?#]+)(?:/v/([^/?#]+))?")


def parse_spec(text):
    """(name, version or None) from what the person typed: name, name@1.2.3, @scope/name@1.2.3, "npm install name" or an
    npmjs.com package link. Raises RuntimeError with a message fit to show."""
    t = re.sub(r"^(?:npm|pnpm|yarn)\s+(?:i|install|add)\s+", "", (text or "").strip())
    m = SPEC_URL.match(t)
    name, ver = (urllib.parse.unquote(m.group(1)), m.group(2)) if m else (t, None)
    if not m:
        at = t.rfind("@")
        if at > 0:
            name, ver = t[:at], t[at + 1:]
    name, ver = name.strip().lower(), (ver or "").strip() or None
    if not NAME_RE.match(name):
        raise RuntimeError("'%s' isn't an npm package name." % (text or "").strip()[:80])
    if ver is not None and ver != "latest" and not VERSION_RE.match(ver):
        raise RuntimeError("'%s' isn't an exact version. Leave it out to get the latest one." % ver[:40])
    return name, (None if ver == "latest" else ver)


def looks_like_pi(pkg_dir):
    """Whether an unpacked package is a Pi package: a `pi` key or the pi-package keyword in package.json, or one of the folders
    Pi reads by convention."""
    try:
        with open(os.path.join(pkg_dir, "package.json")) as f:
            pj = json.load(f)
    except (OSError, ValueError):
        return False
    if isinstance(pj.get("pi"), dict) or "pi-package" in (pj.get("keywords") or []):
        return True
    return any(os.path.isdir(os.path.join(pkg_dir, d)) for d in ("extensions", "skills", "prompts", "themes"))


def install(name, version=None, entries=None):
    """Install `name` at `version`, or at npm's latest. A suggestion's pinned checksum is checked too when the versions match. Other
    installed versions of it are
    removed once the new one is in place, so this is also the update. Raises RuntimeError with a message fit to show. Progress
    goes in UPD, for the page to read while the install runs in its thread."""
    if not NAME_RE.match(name or ""):
        raise RuntimeError("'%s' isn't an npm package name." % name)
    UPD.update(state="installing", name=name, done=0, total=1, error=None)
    try:
        with _lock:
            os.makedirs(root(), exist_ok=True)
            work = tempfile.mkdtemp(prefix=".work-", dir=root())
            try:
                ver = version or latest(name)
                pin = next((e for e in (suggested() if entries is None else entries) if e["name"] == name and e["version"] == ver), None)
                expect = pin["integrity"] if pin and pin["integrity"] else None      # a suggestion's pinned checksum, when it is that version
                final = os.path.join(root(), _dirname(name, ver))
                job = _Job(work, lambda done, total: UPD.update(done=done, total=total))
                job.total = 1
                dest = os.path.join(work, "pkg")
                meta = job.fetch(name, ver, dest, expect=expect)
                if not looks_like_pi(dest):
                    raise RuntimeError("%s isn't a Pi package. It has no pi section in package.json and none of the folders Pi reads." % name)
                job.deps(meta, dest, dest)
                with open(os.path.join(dest, MARK), "w") as f:
                    json.dump({"name": name, "version": ver, "integrity": meta["dist"]["integrity"], "packages": job.count}, f)
                shutil.rmtree(final, ignore_errors=True)
                os.replace(dest, final)
                for p in installed():
                    if p["name"] == name and p["dir"] != final:
                        shutil.rmtree(p["dir"], ignore_errors=True)       # the version this one replaces
                if LATEST.get(name) != ver:
                    LATEST.pop(name, None)                 # a check that named this version still holds
                UPD.update(done=job.count, total=job.count)
            except OSError as e:
                raise RuntimeError("Couldn't install %s (%s)." % (name, getattr(e, "reason", None) or e))
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except Exception as e:  # noqa: BLE001 - the page shows the reason from UPD
        UPD.update(state="error", error=str(e) or e.__class__.__name__)
        raise
    UPD["state"] = "done"
    return {"name": name, "version": ver, "dir": final}


def start_install(name, version=None, accept_risk=False, entries=None, on_done=None):
    """Install or update a package in the background; progress is in UPD and `on_done` runs after a successful install (idle chats
    restart, so they get the package's tools). The person must have accepted the risk. False when an install is already running.
    Refusals raise RuntimeError at once."""
    if accept_risk is not True:
        raise RuntimeError("Pi tools run someone else's code on your computer. Confirm that you accept the risk to install one.")
    if not NAME_RE.match(name or ""):
        raise RuntimeError("'%s' isn't an npm package name." % name)
    if version is not None and not VERSION_RE.match(version):
        raise RuntimeError("'%s' isn't an exact version." % version)
    with _start_lock:
        if UPD["state"] == "installing":
            return False
        UPD.update(state="installing", name=name, done=0, total=1, error=None)

    def run():
        try:
            install(name, version, entries)
        except Exception:  # noqa: BLE001 - install() left the reason in UPD
            return
        if on_done:
            try:
                on_done()
            except Exception:  # noqa: BLE001 - a failed restart must not lose the install
                pass

    threading.Thread(target=run, daemon=True).start()
    return True


def _prefs():
    """The person's switches: {on: load Pi tools at all, off: names of installed ones switched off}."""
    t = store.load().get("pi_tools") or {}
    off = t.get("off") if isinstance(t.get("off"), list) else []
    return {"on": t.get("on") is not False, "off": [str(x) for x in off]}


def set_on(name, on):
    """Switch one installed package on or off for every chat. False when it isn't installed."""
    if not any(p["name"] == name for p in installed()):
        return False
    s = store.load()
    t = _prefs()
    off = [x for x in t["off"] if x != name] + ([] if on else [name])
    s["pi_tools"] = {"on": t["on"], "off": off}
    store.save(s)
    return True


def set_all(on):
    """The global switch: with it off, no Pi tool loads in any chat, whatever each one's own switch says."""
    s = store.load()
    s["pi_tools"] = dict(_prefs(), on=bool(on))
    store.save(s)


LATEST = {}          # name -> the latest version npm reported, or {"error": message}, from the last check_updates()


def check_updates():
    """Ask npm for the latest version of every installed package. Remembers the answers for summary(); returns how many are newer."""
    newer = 0
    for p in installed():
        try:
            LATEST[p["name"]] = v = latest(p["name"])
            newer += _cmp(v, p["version"]) > 0
        except Exception as e:  # noqa: BLE001 - one unreachable package must not hide the others
            LATEST[p["name"]] = {"error": str(e) or e.__class__.__name__}
    return newer


def summary():
    """Advanced > Pi tools: every installed package (its version, the latest npm reported, whether it is switched on, and the
    suggestion's note when it has one), the suggestions not installed yet, the global switch and the install in progress."""
    prefs = _prefs()
    notes = {e["name"]: e["notes"] for e in suggested()}
    mine = []
    for p in installed():
        lt = LATEST.get(p["name"])
        newer = isinstance(lt, str) and _cmp(lt, p["version"]) > 0
        mine.append({"name": p["name"], "version": p["version"], "latest": lt if isinstance(lt, str) else None,
                     "update": newer, "check_error": lt.get("error") if isinstance(lt, dict) else None,
                     "on": p["name"] not in prefs["off"], "note": notes.get(p["name"], ""), "runs_code": RUNS_CODE})
    have = {p["name"] for p in mine}
    sug = [{"name": e["name"], "version": e["version"], "note": e["notes"]} for e in suggested() if e["name"] not in have]
    return {"packages": mine, "suggested": sug, "on": prefs["on"], "install": dict(UPD)}


def remove(name):
    """Delete every installed version of `name`, and forget its switch. True when something was removed."""
    gone = False
    with _lock:
        for p in installed():
            if p["name"] == name:
                shutil.rmtree(p["dir"], ignore_errors=True)
                gone = True
    t = _prefs()
    if name in t["off"]:
        s = store.load()
        s["pi_tools"] = dict(t, off=[x for x in t["off"] if x != name])
        store.save(s)
    return gone


def active():
    """The installed packages that load into Pi: installed completely and switched on by the person, by the global switch and by
    its own."""
    prefs = _prefs()
    if not prefs["on"]:
        return []
    return [p for p in installed() if p["name"] not in prefs["off"]]


def skill_dirs(pkg_dir):
    """The folders inside an unpacked package that hold its skills: package.json's pi.skills paths, else skills/. Never outside the package."""
    try:
        with open(os.path.join(pkg_dir, "package.json")) as f:
            declared = ((json.load(f).get("pi") or {}).get("skills"))
    except (OSError, ValueError, AttributeError):
        declared = None
    paths = [x for x in declared if isinstance(x, str)] if isinstance(declared, list) else ["skills"]
    base = os.path.realpath(pkg_dir)
    out = []
    for rel in paths:
        d = os.path.realpath(os.path.join(base, rel))
        if d.startswith(base + os.sep) and os.path.isdir(d) and d not in out:
            out.append(d)
    return out
