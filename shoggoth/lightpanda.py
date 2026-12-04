"""Finds, installs, updates and runs Lightpanda, the small browser Shoggoth uses to read web pages.

Modelled on piup.py: after the person agrees, it downloads the release for this computer from GitHub, checks it against
the sha256 GitHub publishes, runs it once to make sure it works, and keeps the two newest copies in Shoggoth's data
folder. Every Lightpanda process gets its telemetry switched off. Standard library only.
"""
import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import store
import util

# The 1.0.6 command line, checked by hand (the download's sha256 matched GitHub's digest before it was run):
#   lightpanda version     -> "1.0.6" on stdout, exit 0. (--version is refused: "unknown command".)
#   lightpanda fetch --obey-robots --dump markdown --log-level error URL
#                          -> Markdown on stdout, exit 0. The page title is a "# " line somewhere in it.
#   a URL robots.txt refuses
#                          -> exit 1; stdout ends with "# Navigation failed" / "Reason: RobotsBlocked".
#   a PDF URL              -> exit 0 but EMPTY stdout: no error to catch, so read() checks the Content-Type itself
#                             first and hands PDFs to pdftotext (or advises the model) instead of Lightpanda.
#   an unreachable host    -> exit 1, "Reason: CouldntResolveHost" in the same shape.
API = "https://api.github.com/repos/lightpanda-io/browser/releases/latest"
RELEASES = "https://github.com/lightpanda-io/browser/releases"
UPD = {"state": "idle", "bytes": 0, "total": 0, "version": None, "error": None}
on_installed = []            # callables run after a new copy is installed (the server restarts idle tasks)
READ_TIMEOUT = 30
MAX_CHARS = 40_000
MAX_DOWNLOAD = 200 * 1024 * 1024
CUT_NOTE = "\n\n[Shoggoth: this page is very long, so the rest was cut.]"
SMOKE_URL = "data:text/html,%3Ch1%3EHello%3C/h1%3E%3Cp%3EShoggoth%20smoke%20test%3C/p%3E"
_rel = None                  # the release we last learned about, so the setup card can name a size without asking again
_vcache = {}                 # path -> (mtime, version) for copies Shoggoth didn't download itself
_asked = {"until": 0}        # after GitHub fails to answer, status() doesn't ask again until this time


def root():
    return os.path.join(store.data_dir(), "lightpanda")


def env():
    """The environment for any Lightpanda process: the person's own, plus its usage reporting switched off."""
    e = dict(os.environ)
    e["LIGHTPANDA_DISABLE_TELEMETRY"] = "true"
    e["LIGHTPANDA_DISABLE_CORE_DUMP"] = "1"
    return e


def asset_name(system=None, machine=None):
    """The release file GitHub names for this computer, or None when there isn't one (no download is offered)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if system == "linux" and machine in ("x86_64", "amd64"):
        return "lightpanda-x86_64-linux"
    if system == "linux" and machine in ("aarch64", "arm64"):
        return "lightpanda-aarch64-linux"
    if system == "darwin" and machine in ("arm64", "aarch64"):
        return "lightpanda-aarch64-macos"
    if system == "darwin" and machine in ("x86_64", "amd64"):
        return "lightpanda-x86_64-macos"
    return None


def vkey(v):
    return tuple(int(x) if x.isdigit() else 0 for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def _installed():
    """The copies Shoggoth downloaded, newest first: [{"version", "dir"}]."""
    out = []
    try:
        for d in os.listdir(root()):
            p = os.path.join(root(), d)
            if os.path.isfile(os.path.join(p, "lightpanda")):
                out.append({"version": d, "dir": p})
    except OSError:
        pass
    return sorted(out, key=lambda c: vkey(c["version"]), reverse=True)


def _bin_version(path):
    """Ask a copy Shoggoth didn't download what version it is (cached until the file changes)."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return ""
    hit = _vcache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    code, out = util.run([path, "version"], 10, env=env())
    v = out.strip().splitlines()[0].strip() if code == 0 and out.strip() else ""
    _vcache[path] = (mtime, v)
    return v


def find():
    """The Lightpanda to use: SHOGGOTH_LIGHTPANDA, then the newest downloaded copy, then one on the PATH."""
    p = os.environ.get("SHOGGOTH_LIGHTPANDA")
    if p and os.path.isfile(p):
        return {"path": p, "version": _bin_version(p), "own": False}
    copies = _installed()
    if copies:
        return {"path": os.path.join(copies[0]["dir"], "lightpanda"), "version": copies[0]["version"], "own": True}
    p = shutil.which("lightpanda")
    if p:
        return {"path": p, "version": _bin_version(p), "own": False}
    return None


# ---------------------------------------------------------------- looking for a release
def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Shoggoth", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("GitHub answered %s when Shoggoth asked about the Lightpanda release. Try again later." % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError("Couldn't reach GitHub to look for a Lightpanda release (%s). Check your internet connection." % getattr(e, "reason", e))


def latest_release():
    """The newest proper release on GitHub for this computer, with the checksum to hold it to."""
    global _rel
    meta = _get_json(API)
    if meta.get("prerelease"):
        raise RuntimeError("The newest Lightpanda release is a test version, so Shoggoth will wait for a proper one.")
    name = asset_name()
    asset = next((a for a in meta.get("assets", []) if a.get("name") == name), None) if name else None
    if not asset:
        raise RuntimeError("GitHub has no Lightpanda build for this kind of computer, so page reading isn't available here.")
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:") or not asset.get("browser_download_url"):
        raise RuntimeError("GitHub didn't publish a checksum for this release, so Shoggoth won't install it.")
    _rel = {"version": str(meta.get("tag_name") or "").lstrip("v"), "url": asset["browser_download_url"],
            "sha256": digest.split(":", 1)[1], "size": int(asset.get("size") or 0),
            "page": meta.get("html_url") or RELEASES}
    return dict(_rel)


def check():
    """The newest release next to what is installed, for the Engines page's Check button."""
    rel = latest_release()
    copies = _installed()
    return {"latest": rel["version"], "current": copies[0]["version"] if copies else None,
            "update_available": vkey(rel["version"]) > max((vkey(c["version"]) for c in copies), default=(0,)),
            "page": rel["page"], "size": rel["size"]}


# ---------------------------------------------------------------- installing one
def _download(url, dest, sha256=None, progress=False, max_bytes=None, public_only=False):
    """Stream a file to disk, hashing it as it goes and stopping at the size cap. `public_only` refuses redirects onto this
    computer or its network (for PDFs a page linked to; GitHub's own release downloads don't need it)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Shoggoth"})
    got, h = 0, hashlib.sha256()
    opened = _open_public(req, 30) if public_only else urllib.request.urlopen(req, timeout=30)
    with opened as r, open(dest, "wb") as out:
        if progress:
            UPD["total"] = int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            out.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if max_bytes and got > max_bytes:
                raise RuntimeError("The download is far larger than expected, so it was stopped.")
            if progress:
                UPD["bytes"] += len(chunk)
    if sha256 and h.hexdigest() != sha256:
        raise RuntimeError("The download didn't match GitHub's checksum for this release, so it was thrown away. Try again.")


def _smoke_test(binary):
    """Run the new copy once: it must say its version and turn a tiny page into Markdown."""
    code, out = util.run([binary, "version"], 30, env=env())
    if code != 0 or not out.strip():
        raise RuntimeError("The downloaded Lightpanda won't start on this computer.")
    code, out = util.run([binary, "fetch", "--obey-robots", "--dump", "markdown", "--log-level", "error", SMOKE_URL], 30, env=env())
    if code != 0 or not out.strip():
        raise RuntimeError("The downloaded Lightpanda starts but can't read a page.")


def _prune(base):
    """Keep only the two newest downloaded copies."""
    dirs = [d for d in os.listdir(base) if os.path.isfile(os.path.join(base, d, "lightpanda"))]
    for old in sorted(dirs, key=vkey, reverse=True)[2:]:
        shutil.rmtree(os.path.join(base, old), ignore_errors=True)


def _do_install(rel):
    dl = os.path.join(root(), ".download-" + rel["version"])
    try:
        os.makedirs(root(), exist_ok=True)
        UPD.update(state="downloading", bytes=0, total=rel["size"], version=rel["version"], error=None)
        _download(rel["url"], dl, rel["sha256"], progress=True, max_bytes=MAX_DOWNLOAD)
        os.chmod(dl, 0o755)
        UPD["state"] = "installing"
        _smoke_test(dl)
        final = os.path.join(root(), rel["version"])
        shutil.rmtree(final, ignore_errors=True)
        os.makedirs(final)
        os.replace(dl, os.path.join(final, "lightpanda"))
        _prune(root())
        UPD["state"] = "done"
        for fn in on_installed:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        UPD.update(state="error", error=str(e) or e.__class__.__name__)
    finally:
        try:
            os.remove(dl)
        except OSError:
            pass


def start_install():
    """Start downloading Lightpanda in the background; False when a download is already under way."""
    if UPD["state"] in ("downloading", "installing"):
        return False
    if not asset_name():
        UPD.update(state="error", error="Page reading isn't available on this kind of computer: GitHub has no Lightpanda build for it.")
        return False
    try:
        rel = latest_release()
    except RuntimeError as e:
        UPD.update(state="error", error=str(e))
        return False
    UPD.update(state="downloading", bytes=0, total=rel["size"], version=rel["version"], error=None)
    threading.Thread(target=_do_install, args=(rel,), daemon=True).start()
    return True


def status():
    """What the Engines page and the setup card need to know, without touching the network when it can be helped."""
    f = find()
    return {"installed": bool(f), "version": f["version"] if f else None, "path": f["path"] if f else None,
            "supported": asset_name() is not None, "size": _size_for(f), "update": dict(UPD)}


def _size_for(f):
    """The size the next download would have, from the release we last saw; else the copy on disk."""
    global _rel
    if _rel and _rel.get("size"):
        return _rel["size"]
    if f:
        try:
            return os.path.getsize(f["path"])
        except OSError:
            return None
    if time.time() < _asked["until"]:
        return None                          # GitHub didn't answer a moment ago: the Engines page polls, so don't ask on every poll
    try:
        return latest_release()["size"]      # first time: ask once, so the setup card can name a size
    except RuntimeError:
        _asked["until"] = time.time() + 10 * 60
        return None


# ---------------------------------------------------------------- reading a page
class ReadError(Exception):
    """Reading a page failed, with a code the caller can act on."""

    def __init__(self, message, code="failed"):
        super().__init__(message)
        self.code = code


def _refuse_local(host):
    """Refuse addresses on this computer or its network before Lightpanda starts: Shoggoth must not read itself."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ReadError("Couldn't find the computer named in that address, so there is nothing to read.", code="failed")
    except OSError:
        raise ReadError("That address can't be looked up, so Shoggoth won't read it.", code="failed")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        # anything not on the public internet: loopback, LAN, link-local, carrier-grade NAT (Tailscale's 100.64/10), reserved
        if not ip.is_global or ip.is_multicast:
            raise ReadError("That address points at this computer or its local network, so Shoggoth won't read it.", code="local")


class _PublicOnly(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another public address: a page on the internet must not bounce Shoggoth onto itself."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise ReadError("That page redirects somewhere Shoggoth won't follow.", code="refused")
        _refuse_local(parts.hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_public(req, timeout):
    return urllib.request.build_opener(_PublicOnly).open(req, timeout=timeout)


def _head_type(url):
    """The page's Content-Type from a HEAD request; "" when it can't be asked (the fetch reports its own trouble)."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Shoggoth"})
    try:
        with _open_public(req, 10) as r:
            return (r.headers.get("Content-Type") or "").lower()
    except ReadError:
        raise
    except Exception:  # noqa: BLE001
        return ""


def _pdf_advice(url, why):
    """The sentence for a PDF we can't read: use the abstract, or arXiv's HTML copy."""
    parts = urllib.parse.urlsplit(url)
    if (parts.hostname or "").lower().endswith("arxiv.org"):
        seg = parts.path.rstrip("/").rsplit("/", 1)[-1]
        if seg.endswith(".pdf"):
            seg = seg[:-4]
        return "%s Use the paper's abstract, or read the HTML version at https://arxiv.org/html/%s instead." % (why, seg)
    return "%s Use the paper's abstract instead, or find an HTML version." % why


def _read_pdf(url):
    """A PDF gives Lightpanda nothing (it answers with an empty page), so the text is pulled out with pdftotext."""
    tool = shutil.which("pdftotext")
    if not tool:
        raise ReadError(_pdf_advice(url, "Lightpanda can't read PDFs."), code="pdf")
    work = tempfile.mkdtemp(prefix="shoggoth-pdf-")
    pdf = os.path.join(work, "page.pdf")
    try:
        try:
            _download(url, pdf, max_bytes=MAX_DOWNLOAD, public_only=True)
        except ReadError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ReadError("Shoggoth couldn't download that PDF (%s)." % e, code="failed")
        code, out = util.run([tool, pdf, "-"], 60)
        text = out if code == 0 and out.strip() else ""
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not text.strip():
        raise ReadError(_pdf_advice(url, "Shoggoth got the PDF but couldn't turn it into text."), code="pdf")
    return _finish(url, text)


def _run_fetch(url, binary, timeout):
    """Run Lightpanda's fetch once and cut the answer to size."""
    work = tempfile.mkdtemp(prefix="shoggoth-read-")
    cmd = [binary["path"], "fetch", "--obey-robots", "--dump", "markdown", "--log-level", "error", url]
    try:
        p = subprocess.Popen(cmd, cwd=work, env=env(), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as e:
        raise ReadError("Shoggoth couldn't start the page reader (%s)." % e, code="failed")
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)     # the whole group: Lightpanda and whatever it started
        except OSError:
            pass
        p.communicate()
        raise ReadError("The page took longer than %d seconds to read, so Shoggoth gave up." % timeout, code="timeout")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    text = out.decode("utf8", "replace")
    if p.returncode != 0:
        if "RobotsBlocked" in text:
            raise ReadError("That page's robots.txt refuses automatic readers, so Shoggoth won't read it. Work from the search snippets instead.", code="robots")
        tail = err.decode("utf8", "replace").strip().splitlines()
        raise ReadError("Shoggoth couldn't read that page." + (" " + tail[-1][:200] if tail else ""), code="failed")
    return _finish(url, text)


def _finish(url, text):
    """The result dict: the title is the first "# " line, and long pages are cut with a note saying so."""
    cut = False
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + CUT_NOTE
        cut = True
    title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), "")
    return {"url": url, "title": title, "text": text, "cut": cut}


def read(url, timeout=READ_TIMEOUT):
    """One web page as Markdown, read by Lightpanda. Raises ReadError with a code saying what went wrong."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise ReadError("Shoggoth only reads web pages (http or https), not %s addresses." % (parts.scheme or "that"), code="refused")
    if not parts.hostname:
        raise ReadError("That doesn't look like a web address Shoggoth can read.", code="refused")
    _refuse_local(parts.hostname)
    binary = find()
    if not binary:
        raise ReadError("Page reading isn't set up yet: Lightpanda hasn't been downloaded.", code="missing")
    if "application/pdf" in _head_type(url):
        return _read_pdf(url)
    return _run_fetch(url, binary, timeout)
