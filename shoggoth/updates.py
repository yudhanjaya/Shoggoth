"""Updates Shoggoth itself, and runs "update everything" (Shoggoth, its llama.cpp and Pi) from one button.

Shoggoth ships as an AppImage, so an update is a new AppImage: download it from the project's latest GitHub release, check it
against the checksum GitHub publishes, and save it next to the running one (which is never touched). Restarting hands
over to the new file. Standard library only.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

import llamacpp
import lightpanda
import piup
import store

REPO = "yudhanjaya/Shoggoth"
UPD = {"state": "idle", "bytes": 0, "total": 0, "version": None, "error": None, "path": None}
ALL = {"state": "idle", "items": {}, "error": None}
_lock = threading.Lock()


def appimage_path():
    """The AppImage file we are running from, or None (running from source, or an unpacked image)."""
    p = os.environ.get("APPIMAGE")
    return p if p and os.path.isfile(p) else None


_PRE = {"dev": 0, "alpha": 1, "a": 1, "beta": 2, "b": 2, "rc": 3, "pre": 3}


def vkey(v):
    """A sortable key for a version: 4.1.0-beta.1 < 4.1.0-rc.1 < 4.1.0 < 4.1.1. Missing parts count as 0 (4.1 == 4.1.0)."""
    v = str(v or "")
    m = re.search(r"\d+(?:\.\d+)*", v)
    if not m:
        return (0,)
    nums = [int(x) for x in m.group(0).split(".")]
    nums += [0] * (4 - len(nums))
    pre = re.match(r"[-.+]?(dev|alpha|beta|rc|pre|a|b)\.?(\d*)", v[m.end():], re.I)
    tail = (_PRE[pre.group(1).lower()], int(pre.group(2) or 0)) if pre else (9, 0)       # a release outranks its own pre-releases
    return tuple(nums) + tail


def latest_release(version):
    data = llamacpp._get_json(f"https://api.github.com/repos/{REPO}/releases/latest")
    tag = str(data.get("tag_name", ""))
    ver = tag.lstrip("v")
    assets = data.get("assets", [])
    a = next((x for x in assets if x.get("name") == f"Shoggoth-{ver}-x86_64.AppImage"), None)
    want = a.get("name") if a else ""
    if not a:
        raise RuntimeError(f"Shoggoth {ver} has no AppImage attached to its release yet. Try again a little later.")
    digest = str(a.get("digest") or "")
    sha = digest[7:] if digest.startswith("sha256:") else ""
    if not sha:
        side = next((x for x in assets if x.get("name") == want + ".sha256"), None)
        if side:
            req = urllib.request.Request(side["browser_download_url"], headers={"User-Agent": "Shoggoth"})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    m = re.match(r"[0-9a-fA-F]{64}", r.read(500).decode("utf8", "replace").strip())
                    sha = m.group(0).lower() if m else ""
            except OSError:
                sha = ""
    if not sha:
        raise RuntimeError("GitHub didn't publish a checksum for this release, so Shoggoth won't install it.")
    return {"version": ver, "name": want, "url": a["browser_download_url"], "size": int(a.get("size", 0)), "sha256": sha,
            "page": data.get("html_url", "")}


def check(version):
    rel = latest_release(version)
    dest = _dest(rel)
    return {"latest": rel["version"], "current": version, "page": rel["page"], "size": rel["size"],
            "update_available": vkey(rel["version"]) > vkey(version),
            "can_install": bool(appimage_path()),
            "have_latest": bool(dest and os.path.isfile(dest))}


def _dest(rel):
    cur = appimage_path()
    return os.path.join(os.path.dirname(cur), rel["name"]) if cur else None


def _do_update(rel):
    dest = _dest(rel)
    tmp = dest + ".part"
    try:
        UPD.update(state="downloading", bytes=0, total=rel["size"], version=rel["version"], error=None, path=None)
        sha = hashlib.sha256()
        req = urllib.request.Request(rel["url"], headers={"User-Agent": "Shoggoth"})
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as out:
            while True:
                chunk = r.read(262144)
                if not chunk:
                    break
                out.write(chunk)
                sha.update(chunk)
                UPD["bytes"] += len(chunk)
        UPD["state"] = "verifying"
        if sha.hexdigest() != rel["sha256"]:
            raise RuntimeError("The download didn't match GitHub's checksum, so it was thrown away. Try again.")
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
        UPD.update(state="done", path=dest)
    except PermissionError:
        UPD.update(state="error", error="Shoggoth can't save the new version next to the current one (that folder isn't writable). Download it from the releases page instead.")
    except Exception as e:  # noqa: BLE001
        UPD.update(state="error", error=str(e) or e.__class__.__name__)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def start_update(version):
    if UPD["state"] in ("downloading", "verifying"):
        return False
    if not appimage_path():
        UPD.update(state="error", error="This copy of Shoggoth isn't running from an AppImage, so it can't replace itself. Update it the way you installed it.")
        return False
    try:
        rel = latest_release(version)
    except RuntimeError as e:
        UPD.update(state="error", error=str(e))
        return False
    if vkey(rel["version"]) <= vkey(version):
        UPD.update(state="idle", error=None)
        return False
    dest = _dest(rel)
    if os.path.isfile(dest):
        UPD.update(state="done", version=rel["version"], path=dest, error=None)
        return False
    UPD.update(state="downloading", bytes=0, total=rel["size"], version=rel["version"], error=None, path=None)
    threading.Thread(target=_do_update, args=(rel,), daemon=True).start()
    return True


def restart(path):
    """Start the new AppImage once this process has gone, then let the caller shut this one down."""
    if not path or not os.path.isfile(path) or os.path.dirname(os.path.abspath(path)) != os.path.dirname(appimage_path() or ""):
        raise ValueError("There's no downloaded update to restart into.")
    env = {k: v for k, v in os.environ.items() if k not in ("APPIMAGE", "APPDIR", "ARGV0", "OWD")}
    script = 'while kill -0 "$1" 2>/dev/null; do sleep 0.5; done; exec "$2"'
    subprocess.Popen(["/bin/sh", "-c", script, "shoggoth-restart", str(os.getpid()), os.path.abspath(path)], env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------------------------------------------------------------- everything at once
def _item(name, **kw):
    ALL["items"][name] = dict(ALL["items"].get(name, {}), **kw)


def _wait(upd, active):
    while upd["state"] in active:
        time.sleep(0.5)


def _run_all(version, mode):
    settings = store.load()
    ALL.update(state="working", items={}, error=None)
    names = ["shoggoth", "llamacpp", "pi", "lightpanda"]
    for n in names:
        _item(n, state="checking", text="Looking for updates…")
    jobs = []
    # Shoggoth
    try:
        c = check(version)
        if not c["update_available"]:
            _item("shoggoth", state="current", text="Shoggoth %s is the latest." % version)
        elif not c["can_install"]:
            _item("shoggoth", state="manual", text="Shoggoth %s is out. This copy can't replace itself; get it from the releases page." % c["latest"], page=c["page"])
        else:
            _item("shoggoth", state="working", text="Downloading Shoggoth %s…" % c["latest"])
            jobs.append(("shoggoth", lambda: start_update(version), UPD, ("downloading", "verifying")))
    except RuntimeError as e:
        _item("shoggoth", state="error", text=str(e))
    # Shoggoth's llama.cpp
    cur = llamacpp.choose(settings)
    if mode != "builtin" or cur is None:
        _item("llamacpp", state="skipped", text="Shoggoth's llama.cpp isn't set up here." if mode == "builtin" else "You use connected servers only.")
    else:
        try:
            rel = llamacpp.latest()
            card = llamacpp.gpu_unused(settings)         # on the processor-only build with a graphics card here: get the card's build
            if not card and not cur.get("bundled") and llamacpp._tag_num(rel["tag_name"]) <= llamacpp._tag_num(cur["tag"]):
                _item("llamacpp", state="current", text="llama.cpp %s is the latest." % cur["tag"])
            else:
                def go(rel=rel):
                    store.update(lambda s: s.setdefault("llamacpp", {}).update(tag=""))
                    return llamacpp.start_update(None, rel)      # None: the backend in use, or the card's build (wanted_backend)
                _item("llamacpp", state="working", text=("Downloading llama.cpp %s for your graphics card…" if card
                                                         else "Downloading llama.cpp %s…") % rel["tag_name"])
                jobs.append(("llamacpp", go, llamacpp.UPD, ("downloading", "installing")))
        except RuntimeError as e:
            _item("llamacpp", state="error", text=str(e))
    # Pi
    try:
        c = piup.check(settings)
        if not c["update_available"]:
            _item("pi", state="current", text="Pi %s is the latest." % (c["current"] or c["latest"]))
        else:
            _item("pi", state="working", text="Downloading Pi %s…" % c["latest"])
            jobs.append(("pi", piup.start_update, piup.UPD, ("downloading", "installing")))
    except RuntimeError as e:
        _item("pi", state="error", text=str(e))
    # Lightpanda, the page reader: there is nothing to update until a chat has asked for it and been told yes
    if not lightpanda.status()["installed"]:
        _item("lightpanda", state="skipped", text="Lightpanda isn't set up here. It is downloaded the first time a chat reads a web page.")
    else:
        try:
            c = lightpanda.check()
            if not c["update_available"]:
                _item("lightpanda", state="current", text="Lightpanda %s is the latest." % (c["current"] or c["latest"]))
            else:
                _item("lightpanda", state="working", text="Downloading Lightpanda %s…" % c["latest"])
                jobs.append(("lightpanda", lightpanda.start_install, lightpanda.UPD, ("downloading", "installing")))
        except RuntimeError as e:
            _item("lightpanda", state="error", text=str(e))
    for name, start, upd, active in jobs:
        start()
    for name, start, upd, active in jobs:
        _wait(upd, active)
        if upd["state"] == "error":
            _item(name, state="error", text=upd.get("error") or "The update failed.")
        else:
            _item(name, state="updated", text={"shoggoth": "Shoggoth %s is downloaded. Restart to start using it.",
                                               "llamacpp": "llama.cpp %s is installed. It is used the next time llama.cpp starts.",
                                               "pi": "Pi %s is installed. Your next message uses it.",
                                               "lightpanda": "Lightpanda %s is installed. The next page a chat reads uses it."}[name] % (upd.get("tag") if name == "llamacpp" else upd.get("version")),
                  **({"path": upd.get("path")} if name == "shoggoth" else {}))
    ALL["state"] = "done"


def start_all(version, mode):
    with _lock:
        if ALL["state"] == "working":
            return False
        ALL.update(state="working", items={}, error=None)
    def run():
        try:
            _run_all(version, mode)
        except Exception as e:  # noqa: BLE001
            ALL.update(state="done", error=str(e) or e.__class__.__name__)
    threading.Thread(target=run, daemon=True).start()
    return True


def status():
    return {"state": ALL["state"], "error": ALL["error"], "items": json.loads(json.dumps(ALL["items"])),
            "restart": bool(UPD["state"] == "done" and UPD.get("path") and os.path.isfile(UPD["path"]))}
