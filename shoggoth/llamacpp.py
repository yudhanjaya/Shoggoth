"""The llama.cpp that Shoggoth sets up and runs for you.

Shoggoth downloads llama.cpp's official Linux builds from its GitHub releases (one build per kind of graphics card),
checks each file against the checksum GitHub publishes, and runs `llama-server` in router mode: one process that loads
and unloads models on request. Per-model settings live in a presets file Shoggoth writes.

Builds live in <data>/llamacpp/<tag>/<backend>/. The two newest tags are kept. The AppImage also carries a processor-only build
(usr/llamacpp/<tag>/cpu), so Shoggoth works offline on first run; it is used only until a downloaded build is there.
"""
import hashlib
import http.client
import json
import logging
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request

import store
import util

REPO = "ggml-org/llama.cpp"
NEEDS_GLIBC = (2, 34)                 # what the official ubuntu builds link against (GLIBC_2.34 at most on b12977, from objdump -T)
GLIBC_DISTROS = "Ubuntu 22.04, Debian 12, Fedora 35 or Linux Mint 21"
HERE = os.path.dirname(os.path.abspath(__file__))
PORTS = range(13340, 13360)
_lock = threading.RLock()
_state = {"proc": None, "pid": None, "port": None, "key": None, "error": None}
UPD = {"state": "idle", "bytes": 0, "total": 0, "tag": None, "backend": None, "error": None, "note": "", "restarted": False}

# Backend → (main asset, runtime asset or None). {t} is the release tag, {a} the architecture name llama.cpp uses (x64, arm64).
ASSETS = {
    "cpu": ("llama-{t}-bin-ubuntu-{a}.tar.gz", None),
    "vulkan": ("llama-{t}-bin-ubuntu-vulkan-{a}.tar.gz", None),
    "cuda12": ("llama-{t}-bin-ubuntu-cuda-12.8-{a}.tar.gz", "cudart-llama-{t}-bin-ubuntu-cuda-12.8-{a}.tar.gz"),
    "cuda13": ("llama-{t}-bin-ubuntu-cuda-13.5-{a}.tar.gz", "cudart-llama-{t}-bin-ubuntu-cuda-13.5-{a}.tar.gz"),
    "rocm": ("llama-{t}-bin-ubuntu-rocm-10.0-{a}.tar.gz", None),
}
# Which architectures each backend is published for (llama.cpp's release page).
ARCHES = {"cpu": ("x64", "arm64"), "vulkan": ("x64", "arm64"), "cuda12": ("x64",), "cuda13": ("x64", "arm64"), "rocm": ("x64",)}
NAMES = {"cpu": "Processor only", "vulkan": "Vulkan (AMD, Intel, NVIDIA)", "cuda12": "NVIDIA CUDA 12",
         "cuda13": "NVIDIA CUDA 13", "rocm": "AMD ROCm"}
# The graphics chips llama.cpp's ROCm build is compiled for (the ubuntu-24-rocm job in its release workflow). Any other AMD chip uses Vulkan.
ROCM_TARGETS = frozenset("gfx908 gfx90a gfx942 gfx950 gfx1010 gfx1011 gfx1012 gfx1030 gfx1031 gfx1032 gfx1033 gfx1034 gfx1035 gfx1036 "
                         "gfx1100 gfx1101 gfx1102 gfx1103 gfx1150 gfx1151 gfx1152 gfx1200 gfx1201".split())
CUDA12_DRIVER = 525                   # CUDA 12.x needs an NVIDIA driver at least this new
CUDA13_MIN_CC = 7.5                   # CUDA 13 dropped Maxwell, Pascal and Volta cards
CUDA13_DRIVER = 580                   # CUDA 13.x needs an NVIDIA driver at least this new


# ---------------------------------------------------------------- where things live
def root():
    return os.path.join(store.data_dir(), "llamacpp")


def presets_path():
    return os.path.join(root(), "presets.ini")


def log_path():
    return os.path.join(root(), "llama-server.log")


def _run_file():
    return os.path.join(root(), "run.json")


def models_dir():
    """The folder the router reads models from: the library's view for llama.cpp (links only; see library.sync_views)."""
    return os.path.join(store.data_dir(), "views", "llamacpp")


def bundled_root():
    """Where a build that came with Shoggoth lives: SHOGGOTH_LLAMACPP_DIR, or usr/llamacpp inside the AppImage."""
    for c in (os.environ.get("SHOGGOTH_LLAMACPP_DIR"), os.path.join(HERE, "..", "..", "llamacpp")):
        if c and os.path.isdir(c):
            return os.path.realpath(c)
    return None


# ---------------------------------------------------------------- picking a release and a build
def _tag_num(tag):
    m = re.fullmatch(r"b(\d+)", str(tag or ""))
    return int(m.group(1)) if m else None


def pick_release(releases):
    """The newest real build among GitHub's releases. Only tags like b12375 count: llama.cpp also publishes tags such as
    v1.0.0 that hold no builds, and GitHub's "latest release" can point at one of those."""
    good = [r for r in releases if _tag_num(r.get("tag_name")) is not None and not r.get("draft") and r.get("assets")]
    return max(good, key=lambda r: _tag_num(r["tag_name"]), default=None)


def arch():
    """The architecture name llama.cpp's builds use for this computer: x64, arm64, or the raw name when there is no build."""
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())


def backend_order(nvidia_driver=None, amd_gfx=None, other_gpu=False, cuda_cc=None, machine_arch="x64"):
    """The builds to try on this computer, best first; the last is always the processor-only build.
    nvidia_driver: the NVIDIA driver's major version, or None with no NVIDIA card. cuda_cc: the lowest compute capability among the
    NVIDIA cards (None when unknown). amd_gfx: None with no AMD card, else the list of its chips' gfx names (it may be empty when
    unknown). other_gpu: a graphics card that only Vulkan drives (Intel, or one on a driver Shoggoth can't query)."""
    order = []
    if nvidia_driver:
        if nvidia_driver < CUDA12_DRIVER:
            order.append("vulkan")        # too old for any CUDA build Shoggoth ships
        elif nvidia_driver >= CUDA13_DRIVER and (cuda_cc is None or cuda_cc >= CUDA13_MIN_CC):
            order.append("cuda13")
        else:
            order.append("cuda12")
    if amd_gfx is not None:
        if any(g in ROCM_TARGETS for g in amd_gfx):
            order.append("rocm")          # ROCm where the build has kernels for the chip; Vulkan covers the rest
        order.append("vulkan")
    if other_gpu:
        order.append("vulkan")
    order.append("cpu")
    seen = []
    for b in order:
        if b not in seen and machine_arch in ARCHES[b]:
            seen.append(b)
    return seen or ["cpu"]


def pick_assets(release, backend, machine_arch="x64"):
    """[(name, url, size, sha256)] for the build, or raise if any file is missing or has no published checksum."""
    if backend not in ASSETS:
        raise RuntimeError("Shoggoth doesn't know the %s build." % backend)
    if machine_arch not in ARCHES[backend]:
        raise RuntimeError("llama.cpp has no %s build for %s computers." % (NAMES[backend], machine_arch))
    tag = release["tag_name"]
    by_name = {a.get("name"): a for a in release.get("assets", [])}
    out = []
    for pattern in ASSETS[backend]:
        if not pattern:
            continue
        name = pattern.format(t=tag, a=machine_arch)
        a = by_name.get(name)
        if not a:
            raise RuntimeError("llama.cpp %s has no %s build (%s)." % (tag, NAMES[backend], name))
        digest = str(a.get("digest") or "")
        if not digest.startswith("sha256:"):
            raise RuntimeError("GitHub didn't publish a checksum for %s, so Shoggoth won't install it." % name)
        out.append((name, a["browser_download_url"], int(a.get("size") or 0), digest[7:]))
    return out


def nvidia_driver():
    code, out = util.run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"], 5)
    m = re.match(r"\s*(\d+)", out) if code == 0 else None
    return int(m.group(1)) if m else None


def nvidia_min_cc():
    """The lowest compute capability among the NVIDIA cards (7.5 for a 2080, 8.9 for a 4080), or None when the driver doesn't say."""
    code, out = util.run(["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"], 5)
    vals = []
    for line in out.splitlines() if code == 0 else []:
        try:
            vals.append(float(line.strip()))
        except ValueError:
            return None
    return min(vals) if vals else None


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Shoggoth", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("GitHub answered %s. If this keeps happening, you may be rate-limited; try again later." % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError("Couldn't reach GitHub (%s). Check your internet connection." % getattr(e, "reason", e))


def latest():
    rel = pick_release(_get_json("https://api.github.com/repos/%s/releases?per_page=10" % REPO))
    if not rel:
        raise RuntimeError("Couldn't find a llama.cpp release with downloads.")
    return rel


# ---------------------------------------------------------------- installed builds
def builds():
    """Every installed build: [{tag, backend, dir, server, bundled}], newest first; a downloaded build before a bundled one of the same tag."""
    out = []
    for r, bundled in ((root(), False), (bundled_root(), True)):
        if not r or not os.path.isdir(r):
            continue
        for tag in os.listdir(r):
            if _tag_num(tag) is None or not os.path.isdir(os.path.join(r, tag)):
                continue
            for backend in os.listdir(os.path.join(r, tag)):
                d = os.path.join(r, tag, backend)
                exe = os.path.join(d, "llama-server")
                if backend in ASSETS and os.path.isfile(exe):
                    out.append({"tag": tag, "backend": backend, "dir": d, "server": exe, "bundled": bundled})
    return sorted(out, key=lambda b: (_tag_num(b["tag"]), not b["bundled"]), reverse=True)


def choose(settings=None):
    """The build to run: the pinned one if it is still here, else the newest build of the chosen backend, else the newest."""
    cfg = (settings or store.load()).get("llamacpp") or {}
    have = builds()
    pin = (cfg.get("tag"), cfg.get("backend"))
    for b in have:
        if (b["tag"], b["backend"]) == pin:
            return b
    want = cfg.get("backend")
    return (next((b for b in have if b["backend"] == want), None) or next((b for b in have if not b["bundled"]), None)
            or (have[0] if have else None))       # a build Shoggoth downloaded (for this computer's graphics card) before the bundled one


def _glibc():
    try:
        m = re.match(r"(\d+)\.(\d+)", os.confstr("CS_GNU_LIBC_VERSION").split()[-1])
        return (int(m.group(1)), int(m.group(2))) if m else None
    except (AttributeError, OSError, ValueError, IndexError):
        return None


def _env(build_dir):
    """The environment llama-server runs in: its own folder first on the library path (the CUDA libraries live there)."""
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = build_dir + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    return env


def _smoke(exe):
    """(version, output) from `llama-server --version`, run the way start() runs it."""
    _, out = util.run([exe, "--version"], 15, env=_env(os.path.dirname(os.path.abspath(exe))))
    m = re.search(r"build (\d+)", out)
    return ("b" + m.group(1) if m else None), out


def glibc_failure(out):
    """The glibc version a build asked for when it wouldn't run ('GLIBC_2.38 not found'), or None."""
    for line in str(out or "").splitlines():
        m = re.search(r"GLIBC_(\d+)\.(\d+)", line)
        if m and "not found" in line:
            return (int(m.group(1)), int(m.group(2)))
    return None


def newer_linux(have=None):
    """Why a build won't run here: the glibc it needs, and the distros that ship one at least that new. `have` is this computer's."""
    return ("This llama.cpp build needs a newer Linux: %s (glibc %d.%d or later%s)."
            % (GLIBC_DISTROS, NEEDS_GLIBC[0], NEEDS_GLIBC[1],
               "; this computer has %d.%d" % have if have else ""))


def check_build(exe, tag):
    """Raise why a freshly unpacked build can't run: too old a Linux, or something else."""
    ver, out = _smoke(exe)
    if ver == tag:
        return
    have = _glibc()
    if glibc_failure(out) or (have and have < NEEDS_GLIBC):
        raise RuntimeError(newer_linux(have))
    raise RuntimeError("The new llama.cpp won't start on this computer.")


# ---------------------------------------------------------------- installing
def _safe_extract(tar_path, dest, cap=2 * 1024 ** 3):
    """Unpack into `dest`, dropping the archive's top folder. Regular files, folders, and links that stay inside `dest`."""
    real = os.path.realpath(dest)
    inside = lambda p: p == real or p.startswith(real + os.sep)          # noqa: E731
    total, links, hard = 0, [], []
    with tarfile.open(tar_path, "r:gz") as tf:
        for m in tf.getmembers():
            parts = m.name.split("/")
            if m.name.startswith("/") or ".." in parts:
                raise RuntimeError("The download contains an unsafe path, so it was rejected.")
            rel = "/".join(parts[1:]) if len(parts) > 1 else ""
            if not rel:
                continue
            target = os.path.join(real, rel)
            if not inside(os.path.realpath(os.path.dirname(target))) and os.path.dirname(target) != real:
                raise RuntimeError("The download contains an unsafe path, so it was rejected.")
            if m.isdir():
                os.makedirs(target, exist_ok=True)
            elif m.issym():
                if os.path.isabs(m.linkname) or not inside(os.path.realpath(os.path.join(os.path.dirname(target), m.linkname))):
                    raise RuntimeError("The download contains a link that points outside it, so it was rejected.")
                links.append((m.linkname, target))
            elif m.isfile():
                total += m.size
                if total > cap:
                    raise RuntimeError("The download is far larger than expected, so it was rejected.")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with tf.extractfile(m) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
            elif m.islnk():                           # a hard link names another member of the archive
                src = "/".join(m.linkname.split("/")[1:])
                if m.linkname.startswith("/") or ".." in m.linkname.split("/") or not src:
                    raise RuntimeError("The download contains a link that points outside it, so it was rejected.")
                hard.append((os.path.join(real, src), target))
            else:
                raise RuntimeError("The download contains a file of a kind Shoggoth won't unpack (%s), so it was rejected." % m.name)
    for src, target in hard:                         # after the files, so the one linked to is already there
        if not inside(os.path.realpath(src)) or os.path.islink(src) or not os.path.isfile(src):
            raise RuntimeError("The download contains a link that points outside it, so it was rejected.")
        if os.path.lexists(target):
            os.remove(target)
        os.link(src, target)
    for link, target in links:                       # after the files, so a link never stands where a file goes
        if os.path.lexists(target):
            os.remove(target)
        os.symlink(link, target)


def _download(url, path, sha256, cancel=None, size=0):
    """Fetch url to `path`. The bytes arrive in a .part file that is kept when the transfer breaks, so the next try
    carries on from there (Range). The size (when known) and then the sha256 are checked before `path` appears."""
    part = os.path.join(root(), ".partial", sha256 + ".part")
    os.makedirs(os.path.dirname(part), exist_ok=True)
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if size and have > size:
        os.remove(part)
        have = 0
    h = hashlib.sha256()
    if have:
        with open(part, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    if not size or have < size:
        headers = {"User-Agent": "Shoggoth"}
        if have:
            headers["Range"] = "bytes=%d-" % have
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 416 and have:               # the part file doesn't fit the file any more
                os.remove(part)
            raise
        with r:
            mode = "ab"
            if have:
                m = re.match(r"bytes (\d+)-", r.headers.get("Content-Range") or "")
                if r.status == 206 and m and int(m.group(1)) == have:
                    pass
                elif r.status == 200:                # the server ignored Range and sends it all: start over
                    mode, have, h = "wb", 0, hashlib.sha256()
                else:
                    raise RuntimeError("The server gave an answer Shoggoth can't resume from. Try again.")
            UPD["bytes"] += have
            with open(part, mode) as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError("Cancelled.")
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
                    UPD["bytes"] += len(chunk)
    else:
        UPD["bytes"] += have
    got = os.path.getsize(part)
    if size and got != size:
        raise RuntimeError("The download was cut short. Try again; it will carry on from where it stopped.")
    if h.hexdigest() != sha256:
        os.remove(part)
        raise RuntimeError("The download didn't match GitHub's checksum, so it was thrown away. Try again.")
    os.replace(part, path)


def install(backend, release=None, cancel=None):
    """Download, verify and unpack one build. Returns its builds() entry. Progress is in UPD."""
    rel = release or latest()
    files = pick_assets(rel, backend, arch())
    tag = rel["tag_name"]
    final = os.path.join(root(), tag, backend)
    os.makedirs(root(), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".install-", dir=root())       # its own folder, so two installs never share files
    UPD.update(state="downloading", bytes=0, total=sum(f[2] for f in files), tag=tag, backend=backend, error=None)
    try:
        for name, url, size, sha in files:
            tgz = os.path.join(tmp, ".dl-" + name)
            _download(url, tgz, sha, cancel, size)
            UPD["state"] = "installing"
            _safe_extract(tgz, tmp)
            os.remove(tgz)
            UPD["state"] = "downloading"
        exe = os.path.join(tmp, "llama-server")
        if not os.path.isfile(exe):
            raise RuntimeError("The download doesn't contain llama-server.")
        check_build(exe, tag)
        with _lock:
            os.makedirs(os.path.dirname(final), exist_ok=True)
            shutil.rmtree(final, ignore_errors=True)
            os.replace(tmp, final)
            _prune()
        util.invalidate()
        UPD["state"] = "done"
        return next(b for b in builds() if b["dir"] == final)
    except Exception as e:  # noqa: BLE001
        UPD.update(state="error", error=str(e) or e.__class__.__name__)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _prune(keep=2):
    """Keep the newest `keep` tags (and never the one running)."""
    live = [_state.get("dir") or ""]
    info = _load_run()                              # a router an earlier Shoggoth started and this one hasn't adopted yet
    if info.get("pid") and _start_time(info["pid"]) is not None and _start_time(info["pid"]) == info.get("t"):
        live.append(info.get("dir") or "")
    tags = sorted({b["tag"] for b in builds() if not b["bundled"]}, key=_tag_num, reverse=True)      # never the bundled build
    for tag in tags[keep:]:
        d = os.path.join(root(), tag)
        if not any(r.startswith(d + os.sep) for r in live):
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- the presets file
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_COMMENT = re.compile(r"(^|\s)[;#]")              # llama.cpp's reader cuts a value at whitespace followed by ; or #
_RESERVED = ("default",)                          # (and "*": [*] is the defaults section for every model)
_SECTION = re.compile(r"^[^\[\]\r\n;#]+$")


def write_presets(models, defaults=None, path=None):
    """Write the router's presets file. models: {model_id: {option: value}}, options as llama-server long names without
    dashes (ctx-size, n-gpu-layers, flash-attn, cache-type-k, mmproj, model ...). True/False become true/false."""
    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        s = str(v)
        if "\n" in s or "\r" in s:
            raise ValueError("A preset value can't span lines.")
        if _COMMENT.search(s):
            raise ValueError("A preset value can't hold ; or # after a space (llama.cpp would cut it there): %r" % s)
        return s

    def block(name, opts):
        if not _SECTION.match(name):
            raise ValueError("Not a usable model name for the presets file: %r" % name)
        lines = ["[%s]" % name]
        for k, v in opts.items():
            if v is None:
                continue
            if not _KEY.match(k):
                raise ValueError("Not a llama-server option name: %r" % k)
            lines.append("%s = %s" % (k, val(v)))
        return lines

    out = ["; Written by Shoggoth. Changes here are replaced; change settings in Shoggoth instead.", "version = 1", ""]
    models = dict(models)
    star = models.pop("*", None)              # read_presets() hands the defaults section back among the models: it is the
    defaults = defaults or star               # defaults, never a model, and is written once
    if defaults:
        out += block("*", defaults) + [""]
    for mid in sorted(models):
        if mid in _RESERVED:
            raise ValueError("%r is not allowed as a model name." % mid)
        out += block(mid, models[mid]) + [""]
    p = path or presets_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        f.write("\n".join(out))
    os.replace(p + ".tmp", p)
    return p


def read_presets(path=None):
    """{section: {key: value}} from a presets file (values as strings)."""
    out, cur = {}, None
    try:
        with open(path or presets_path()) as f:
            for line in f:
                line = line.strip()
                if not line or line[0] in ";#":
                    continue
                if line.startswith("[") and line.endswith("]"):
                    cur = out.setdefault(line[1:-1], {})
                elif "=" in line and cur is not None:
                    k, v = line.split("=", 1)
                    cur[k.strip()] = v.strip()
    except OSError:
        pass
    return out


# Defaults every model gets unless its own preset says otherwise: flash attention and an 8-bit cache, which halves the
# memory the conversation takes compared with 16 bits at no noticeable cost in quality.
DEFAULTS = {"flash-attn": "on", "cache-type-k": "q8_0", "cache-type-v": "q8_0", "jinja": True, "ctx-size": 32768}


# ---------------------------------------------------------------- running the router
def _port_free(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
        return False
    except OSError:
        return True


def _start_time(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _write_private(path, text):
    """Write a file that only this user can read, from the first byte (never a moment at the default mode)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)                         # a stale temp file may have had another mode
        with os.fdopen(fd, "w") as f:
            f.write(text)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def _key_file():
    return os.path.join(root(), "api-key")


def _save_run(info):
    _write_private(_run_file(), json.dumps(info))    # it holds the server's key


def _load_run():
    try:
        with open(_run_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def request(method, path, body=None, timeout=10, port=None, key=None):
    """(status, json) from the router. status 0 means it didn't answer."""
    port, key = port or _state.get("port"), key if key is not None else _state.get("key")
    if not port:
        return 0, {}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, method=method,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):      # HTTPException: a reply cut off or garbled
        return 0, {}


def healthy(port=None, key=None):
    return request("GET", "/health", timeout=2, port=port, key=key)[0] == 200


def _is_ours(port, key):
    """True when what answers on the port really wants this key: /health is open to everyone, so ask for a model list
    (which needs the key) and check it is refused without it and served with it."""
    return (isinstance(key, str) and bool(key) and healthy(port, key)
            and request("GET", "/v1/models", timeout=3, port=port, key="")[0] == 401
            and request("GET", "/v1/models", timeout=3, port=port, key=key)[0] == 200)


def _adopt():
    """A router a previous Shoggoth started that is still running and answers to its key is reused."""
    info = _load_run()
    pid, port, t = info.get("pid"), info.get("port"), info.get("t")
    if (isinstance(pid, int) and isinstance(port, int) and isinstance(t, str) and t and _start_time(pid) == t
            and _is_ours(port, info.get("key"))):
        _state.update(proc=None, pid=pid, port=port, key=info.get("key"), dir=info.get("dir"), t=t, error=None)
        logging.getLogger("shoggoth").info("llama.cpp: reusing the router already running (pid %d, port %d)", pid, port)
        return True
    return False


def running():
    with _lock:
        if _state["pid"] and (_state["proc"] is None or _state["proc"].poll() is None) and _start_time(_state["pid"]):
            return True
        return _adopt()


def command(build, port, key, models_dir, max_loaded=1, extra=None):
    """The command line that starts the router. The key goes in a private file (start() writes it), never on the command
    line, where any user on the computer could read it."""
    cmd = [build["server"], "--host", "127.0.0.1", "--port", str(port), "--api-key-file", _key_file(),
           "--models-dir", models_dir, "--models-preset", presets_path(), "--models-max", str(max_loaded),
           "--no-webui", "--metrics", "--slots"]
    return cmd + list(extra or [])


def start(models_dir, settings=None, ready_timeout=60):
    """Start the router (or adopt the one already running). Returns True when it answers."""
    with _lock:
        if running():
            return True
        b = choose(settings)
        if not b:
            _state["error"] = "llama.cpp isn't set up yet."
            return False
        cfg = (settings or store.load()).get("llamacpp") or {}
        if not os.path.exists(presets_path()):
            write_presets({}, DEFAULTS)
        port = next((p for p in PORTS if _port_free(p)), None)
        if port is None:
            _state["error"] = "No free port for llama.cpp."
            return False
        key = store.new_key()
        _write_private(_key_file(), key + "\n")
        os.makedirs(models_dir, exist_ok=True)
        log = open(log_path(), "ab")
        env = _env(b["dir"])
        env["LLAMA_CACHE"] = os.path.join(root(), "cache")      # its own cache, so models other tools fetched into ~/.cache/llama.cpp stay theirs
        env.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")          # number NVIDIA cards the way nvidia-smi does
        extra = ["--device", cfg["device"]] if cfg.get("device") else []
        proc = subprocess.Popen(command(b, port, key, models_dir, max_loaded(cfg), extra), stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, cwd=b["dir"], env=env, start_new_session=True)
        log.close()
        _state.update(proc=proc, pid=proc.pid, port=port, key=key, dir=b["dir"], t=_start_time(proc.pid), error=None)
        end = time.time() + ready_timeout
        while time.time() < end:
            if proc.poll() is not None:
                _state.update(proc=None, pid=None, error="llama.cpp stopped right after starting. " + _log_tail())
                return False
            if healthy(port, key):
                _save_run({"pid": proc.pid, "port": port, "key": key, "t": _start_time(proc.pid), "dir": b["dir"], "tag": b["tag"]})
                return True
            time.sleep(0.3)
        stop()
        _state["error"] = "llama.cpp didn't become ready in time."
        return False


def stop(grace=20):
    """Stop the router Shoggoth started, and the model processes it started."""
    with _lock:
        pid, proc = _state.get("pid"), _state.get("proc")
        if not pid:
            return
        t = _start_time(pid)
        if _state.get("t") and t != _state["t"]:     # the pid now belongs to some other process: leave it alone
            _state.update(proc=None, pid=None, port=None, key=None, t=None)
            _forget_run_files()
            return
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass
        end = time.time() + grace
        while time.time() < end and _start_time(pid) == t and t is not None:
            if proc is not None and proc.poll() is not None:
                break
            time.sleep(0.1)
        if _start_time(pid) == t and t is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        _state.update(proc=None, pid=None, port=None, key=None, t=None)
        _forget_run_files()


def _forget_run_files():
    for p in (_run_file(), _run_file() + ".tmp", _key_file(), _key_file() + ".tmp"):
        try:
            os.remove(p)
        except OSError:
            pass


def _log_tail(n=6):
    try:
        with open(log_path(), errors="replace") as f:
            return " ".join(f.readlines()[-n:]).strip()[-600:]
    except OSError:
        return ""


# ---------------------------------------------------------------- models
def models():
    """[{id, status, ctx, args, failed}] from the router's own list."""
    status, d = request("GET", "/models", timeout=10)
    out = []
    for m in (d.get("data") or []) if status == 200 else []:
        st = m.get("status") or {}
        out.append({"id": m.get("id"), "status": st.get("value", "unloaded"), "args": st.get("args") or [],
                    "ctx": ctx_from_args(st.get("args") or []), "failed": bool(st.get("failed")), "path": m.get("path", ""),
                    "inputs": ((m.get("architecture") or {}).get("input_modalities") or ["text"])})
    return out


def ctx_from_args(args):
    for i, a in enumerate(args):
        if a in ("-c", "--ctx-size", "-ctx") and i + 1 < len(args):
            try:
                return int(args[i + 1])
            except ValueError:
                return 0
        if a.startswith("--ctx-size="):
            try:
                return int(a.split("=", 1)[1])
            except ValueError:
                return 0
    return 0


def reload():
    """Ask the router to read its models folder and presets again."""
    return request("GET", "/models?reload=1", timeout=30)[0] == 200


def load(model_id, timeout=900):
    """Load a model and wait until it is ready. Returns (ok, message)."""
    status, d = request("POST", "/models/load", {"model": model_id}, timeout=30)
    if status != 200:
        return False, _err(d, "llama.cpp couldn't load %s." % model_id)
    end = time.time() + timeout
    while time.time() < end:
        m = next((m for m in models() if m["id"] == model_id), None)
        if m and m["status"] == "loaded":
            return True, ""
        if m and m["failed"] and m["status"] == "unloaded":
            return False, "llama.cpp couldn't load %s. %s" % (model_id, _log_tail())
        time.sleep(0.5)
    return False, "%s took too long to load." % model_id


def unload(model_id):
    status, d = request("POST", "/models/unload", {"model": model_id}, timeout=60)
    return (True, "") if status == 200 else (False, _err(d, "llama.cpp couldn't free %s." % model_id))


def _err(d, fallback):
    e = d.get("error") if isinstance(d, dict) else None
    if isinstance(e, dict):
        return e.get("message") or fallback
    return str(e) if e else fallback


def endpoint():
    """Where chat requests go, or None when the router isn't running."""
    if not running():
        return None
    return {"base_url": "http://127.0.0.1:%d/v1" % _state["port"], "key": _state["key"]}


# ---------------------------------------------------------------- what the rest of Shoggoth asks
def max_loaded(cfg=None):
    """The "keep up to N models loaded" setting (default 1, at most 8)."""
    cfg = cfg if cfg is not None else (store.load().get("llamacpp") or {})
    try:
        return max(1, min(8, int(cfg.get("max_loaded") or 1)))
    except (TypeError, ValueError):
        return 1


def own_ports():
    """Ports Shoggoth's llama.cpp listens on: the router's and each loaded model's (the router starts one process per model), so a scan
    of this computer never offers them as somebody else's server."""
    if not running():
        return set()
    out = {_state["port"]}
    for m in models():
        a = m.get("args") or []
        for i, x in enumerate(a[:-1]):
            if x == "--port" and str(a[i + 1]).isdigit() and int(a[i + 1]):
                out.add(int(a[i + 1]))
    return out


def loaded_ids():
    """The models in memory right now."""
    return [m["id"] for m in models() if m["status"] == "loaded"] if running() else []


def restart(settings=None):
    """Stop the router and start it again (a new build, backend or device). Models load again on their next use."""
    stop()
    return start(models_dir(), settings)


def start_update(backend=None, release=None, restart_after=False):
    """Download a build in the background: the newest, for `backend` or else wanted_backend(). False when one is already downloading.
    restart_after: restart a running llama.cpp on the new build once it is in (the graphics card fix does this)."""
    if UPD["state"] in ("downloading", "installing"):
        return False
    s = store.load()
    want = backend or wanted_backend(s)
    UPD.update(state="downloading", bytes=0, total=0, tag=None, backend=want, error=None, note="", restarted=False)

    def run():
        try:
            chain = [want]
            if not backend and want == recommended():       # nothing was asked for: fall back down the list when a build can't use the card
                chain = [want] + [b for b in candidates() if b != want]
            for i, name in enumerate(chain):
                UPD.update(backend=name)
                b = install(name, release)
                UPD["state"] = "installing"                 # still busy until the settings and the restart below are done
                if name == "cpu" or i == len(chain) - 1 or sees_gpu(b):
                    break
                logging.getLogger("shoggoth").warning("llama.cpp %s build installed but sees no graphics card; trying %s", name, chain[i + 1])
                shutil.rmtree(b["dir"], ignore_errors=True)
            gave_up = b["backend"] == "cpu" and len(chain) > 1      # every graphics card build was tried and none could see the card
            store.update(lambda st: st.setdefault("llamacpp", {}).update(backend=b["backend"], tag="", keep_cpu=b["backend"] == "cpu"
                                                                         and (gave_up or bool((st.get("llamacpp") or {}).get("keep_cpu")))))
            util.invalidate()
            if gave_up:
                UPD["note"] = "None of the graphics card builds could see the card, so llama.cpp runs on the processor."
            if restart_after and running():
                restart()
                UPD["restarted"] = True
            UPD["state"] = "done"
        except Exception as e:  # noqa: BLE001 - install() already put the reason in UPD
            UPD.update(state="error", error=UPD.get("error") or str(e) or e.__class__.__name__)
    threading.Thread(target=run, daemon=True).start()
    return True


def wanted_backend(settings=None):
    """The build an update fetches when nobody named one: the backend in use, unless that is the processor-only build and the
    person never chose it while this computer has a graphics card. Then it is the build for the card. The AppImage carries the
    processor-only build, and Shoggoth 5.0's updates saved `cpu` on their own, so `cpu` alone doesn't say the person wanted it."""
    s = settings or store.load()
    cfg = s.get("llamacpp") or {}
    b = cfg.get("backend") or (choose(s) or {}).get("backend") or ""
    if b and (b != "cpu" or cfg.get("keep_cpu")):
        return b
    return recommended()


def gpu_unused(settings=None):
    """True when llama.cpp runs on the processor only while this computer has a graphics card it could use, and the person
    didn't ask for the processor. The page offers fix_gpu() then."""
    s = settings or store.load()
    if (s.get("mode") in ("connected", "existing")) or (s.get("llamacpp") or {}).get("keep_cpu"):
        return False
    b = choose(s)
    return bool(b) and b["backend"] == "cpu" and util.cached("llamacpp-rec", 300, recommended) != "cpu"


def fix_gpu():
    """Move llama.cpp onto the graphics card: fetch the build for the card (falling back down the list if it can't see it),
    use it, and restart llama.cpp on it. False when a download is already going."""
    store.update(lambda st: st.setdefault("llamacpp", {}).update(tag="", keep_cpu=False))
    return start_update(None, None, restart_after=True)


def keep_cpu(keep=True):
    """The person wants llama.cpp on the processor (or no longer does). gpu_unused() stays quiet while this is set."""
    store.update(lambda st: st.setdefault("llamacpp", {}).update(keep_cpu=bool(keep)))
    util.invalidate()


def candidates():
    """The builds to try for this computer, best first (see backend_order)."""
    amd, other = None, False
    try:
        import hardware
        amd = hardware.amd_gfx_targets() if any(g.get("vendor") == "AMD" for g in hardware.detect_gpus()) else None
        other = any(g.get("vendor") == "Intel" for g in hardware.detect_gpus())
    except Exception:  # noqa: BLE001
        pass
    drv = nvidia_driver()
    if not drv:                           # a card is there but nvidia-smi can't speak for it: Vulkan can still drive it
        try:
            import hardware
            other = other or any(g.get("vendor") == "NVIDIA" for g in hardware.detect_gpus())
        except Exception:  # noqa: BLE001
            pass
    return backend_order(drv, amd, other, nvidia_min_cc() if drv else None, arch())


def recommended():
    """The build for this computer's graphics card."""
    return candidates()[0]


def sees_gpu(build):
    """True when the build can use a graphics card here: `llama-server --list-devices` names a device other than the processor."""
    _, out = util.run([build["server"], "--list-devices"], 30, env=_env(build["dir"]))
    return any(not m.group(1).lower().startswith("cpu") for m in re.finditer(r"^\s*([A-Za-z]+\d*):\s*\S.*\(\d+ MiB", out, re.M))


def summary(settings=None):
    """What the page shows about Shoggoth's llama.cpp: {installed, running, port, tag, backend, backend_name, bundled, pinned, builds,
    backends, recommended, max_loaded, device, error, gpu_unused, keep_cpu, update, log}."""
    s = settings or store.load()
    cfg = s.get("llamacpp") or {}
    b = choose(s)
    up = running()
    return {"installed": bool(b), "running": up, "port": _state["port"] if up else None,
            "tag": (b or {}).get("tag", ""), "backend": (b or {}).get("backend", ""), "backend_name": NAMES.get((b or {}).get("backend"), ""),
            "bundled": bool((b or {}).get("bundled")), "pinned": cfg.get("tag") or "",
            "builds": [{"tag": x["tag"], "backend": x["backend"], "name": NAMES[x["backend"]], "bundled": x["bundled"]} for x in builds()],
            "backends": [{"id": k, "name": NAMES[k]} for k in ASSETS], "recommended": util.cached("llamacpp-rec", 300, recommended),
            "max_loaded": max_loaded(cfg), "device": cfg.get("device", ""), "error": _state.get("error"),
            "gpu_unused": gpu_unused(s), "keep_cpu": bool(cfg.get("keep_cpu")),
            "update": dict(UPD), "log": log_path()}


_BUF = re.compile(r"(?:model buffer size|compute buffer size)\s*=\s*([\d.]+) MiB|llama_kv_cache: size\s*=\s*([\d.]+) MiB")


def _port_from_args(args):
    for i, x in enumerate(args[:-1]):
        if x == "--port" and str(args[i + 1]).isdigit():
            return int(args[i + 1])
    for x in args:
        if x.startswith("--port=") and x.split("=", 1)[1].isdigit():
            return int(x.split("=", 1)[1])
    return None


def instance_port(model_id):
    """The port the router gave the process serving `model_id`, or None."""
    m = next((m for m in models() if m["id"] == model_id), None)
    return _port_from_args((m or {}).get("args") or [])


def measured_gb(model_id, text=None):
    """What loading `model_id` really took, in GB: its model buffers, the conversation cache and the compute buffers, read from the lines
    the router copies from that model's process into its log (each starts with "[port]"). None when the log doesn't say."""
    port = instance_port(model_id) if text is None else None
    if text is None:
        if not port:
            return None
        try:
            with open(log_path(), "rb") as f:
                f.seek(max(0, os.path.getsize(log_path()) - 2_000_000))
                text = f.read().decode("utf8", "replace")
        except OSError:
            return None
    mib = 0.0
    tag = "[%d]" % port if port else ""
    for line in text.splitlines():
        if tag and not line.lstrip().startswith(tag):
            continue
        m = _BUF.search(line)
        if m:
            mib += float(m.group(1) or m.group(2))
    return round(mib / 1024, 2) if mib else None


# ---------------------------------------------------------------- what a loaded model really holds
# The router starts one llama-server per model, so the memory that model takes is its own child process's. At the default log
# level the router's log has no buffer sizes, so ask the kernel (VmRSS) and nvidia-smi (what the card holds) instead.
def _children(pid, proc_root="/proc"):
    """The pids of the processes `pid` started. Read from the kernel's children lists (one per thread), or by each process's
    parent when those files aren't there."""
    base = os.path.join(proc_root, str(pid), "task")
    out, read = set(), False
    try:
        tids = os.listdir(base)
    except OSError:
        tids = []
    for tid in tids:
        try:
            with open(os.path.join(base, tid, "children")) as f:
                text = f.read()
        except OSError:
            continue
        read = True
        out.update(int(x) for x in text.split() if x.isdigit())
    if read:
        return sorted(out)
    try:
        pids = [p for p in os.listdir(proc_root) if p.isdigit()]
    except OSError:
        return []
    for p in pids:
        try:
            with open(os.path.join(proc_root, p, "stat")) as f:
                stat = f.read()
            if int(stat.rsplit(")", 1)[1].split()[1]) == pid:      # state, then the parent's pid
                out.add(int(p))
        except (OSError, ValueError, IndexError):
            continue
    return sorted(out)


def _cmdline(pid, proc_root="/proc"):
    try:
        with open(os.path.join(proc_root, str(pid), "cmdline"), "rb") as f:
            raw = f.read()
    except OSError:
        return []
    return [a.decode("utf8", "replace") for a in raw.split(b"\0") if a]


def _instance(model_id, proc_root="/proc"):
    """(pid, args) of the process serving `model_id`: the router's child whose own command line carries the port the router
    listed for the model. Either half is None when it can't be found."""
    m = next((m for m in models() if m["id"] == model_id), None)
    args = (m or {}).get("args") or []
    router = _state.get("pid")
    port = _port_from_args(args)
    if not router or not port:
        return None, args
    for pid in _children(router, proc_root):
        if _port_from_args(_cmdline(pid, proc_root)) == port:
            return pid, args
    return None, args


def rss_gb(pid, proc_root="/proc"):
    """The memory a process really holds (VmRSS), in GB, or None when it can't be read."""
    try:
        with open(os.path.join(proc_root, str(pid), "status")) as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1048576, 2)
    except (OSError, ValueError, IndexError):
        return None
    return None


def gpu_mib():
    """{pid: MiB} of graphics memory each compute process holds, from nvidia-smi, or None when it isn't here (AMD, or processor
    only). An empty dict means it is here but no process holds any."""
    code, out = util.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"], 5)
    if code != 0:
        return None
    held = {}
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 2 or not p[0].isdigit():
            continue
        try:
            held[int(p[0])] = held.get(int(p[0]), 0.0) + float(p[1])
        except ValueError:
            continue
    return held


def _arg_value(args, names):
    for i, a in enumerate(args):
        for n in names:
            if a == n and i + 1 < len(args):
                return args[i + 1]
            if a.startswith(n + "="):
                return a.split("=", 1)[1]
    return None


def runs_on_processor(args):
    """True when the model's settings keep it off the graphics card altogether."""
    if (_arg_value(args, ("--device", "-dev")) or "").lower() == "none":
        return True
    v = _arg_value(args, ("--n-gpu-layers", "-ngl", "--gpu-layers"))
    if v is None:
        return False
    try:
        return int(v) <= 0
    except ValueError:
        return False


def offloads_experts(args):
    """True when the model's settings keep some expert layers in memory on the processor (--n-cpu-moe and friends)."""
    if any(a in ("--cpu-moe", "-cmoe") for a in args):
        return True
    v = _arg_value(args, ("--n-cpu-moe", "-ncmoe"))
    if v is None:
        return False
    try:
        return int(v) > 0
    except ValueError:
        return True


def measured_process_gb(model_id, proc_root="/proc"):
    """What a loaded model really holds, in GB, over the whole load of `model_id`: the graphics memory nvidia-smi reports for its
    own process, plus the memory it holds on the processor when it runs there or keeps experts there, or its processor memory
    alone when nvidia-smi isn't here. None when it can't be told (nothing is recorded then)."""
    pid, args = _instance(model_id, proc_root)
    if not pid:
        return None
    held = gpu_mib()
    rss = rss_gb(pid, proc_root)
    if held is None:
        return rss
    vram = round(held.get(pid, 0.0) / 1024, 2)
    if not vram:
        return rss                                 # nvidia-smi is here, but this process isn't on a card
    if runs_on_processor(args) or offloads_experts(args):
        return round(vram + (rss or 0), 2)
    return vram
