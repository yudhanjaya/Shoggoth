"""Pi packages: installing from a fake npm registry (a local http.server) checks the sha512, refuses tarballs that escape
their folder, resolves dependencies with exact versions, and never runs anything. Run: python3 -m unittest discover tests"""
import base64
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import pipkgs  # noqa: E402
import store  # noqa: E402
import piup  # noqa: E402


def sri(data):
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def tarball(files, extra=None):
    """An npm-style tgz: files is {path under package/: text}; extra is a list of callables that add odd members."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, text in files.items():
            data = text.encode()
            ti = tarfile.TarInfo("package/" + rel)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for fn in extra or []:
            fn(tf)
    return buf.getvalue()


class Registry:
    """Serves /<name> (all versions) and /<name>/<version> (one) plus /tgz/<name>-<version>.tgz."""

    def __init__(self):
        self.pkgs = {}            # name -> {version: (meta extras, tgz bytes, integrity override)}
        self.hits = []
        reg = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                reg.hits.append(self.path)
                path = self.path.lstrip("/")
                if path.startswith("tgz/"):
                    key = path[4:-4]
                    name, _, ver = key.rpartition("@")
                    entry = reg.pkgs.get(name.replace("__", "/"), {}).get(ver)
                    return self.send(200, entry[1], "application/octet-stream") if entry else self.send(404, b"")
                parts = path.split("/")
                name = "/".join(parts[:2]) if parts[0].startswith("@") else parts[0]
                rest = parts[2:] if parts[0].startswith("@") else parts[1:]
                versions = reg.pkgs.get(name)
                if not versions:
                    return self.send(404, b"{}")
                if not rest:
                    return self.send(200, json.dumps({"name": name, "versions": {v: {} for v in versions}}).encode())
                entry = versions.get(rest[0])
                if not entry:
                    return self.send(404, b"{}")
                extras, tgz, integ = entry
                meta = dict(extras, name=name, version=rest[0],
                            dist={"integrity": integ or sri(tgz), "tarball": "%s/tgz/%s@%s.tgz" % (reg.base, name.replace("/", "__"), rest[0])})
                self.send(200, json.dumps(meta).encode())

            def send(self, code, body, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def add(self, name, version, deps=None, files=None, scripts=None, extra=None, integrity=None, raw=None, pi=True):
        pj = {"name": name, "version": version, "dependencies": deps or {}}
        if pi:
            pj["pi"] = {}
        if scripts:
            pj["scripts"] = scripts
        data = raw or tarball(dict({"package.json": json.dumps(pj), "index.js": "// " + name}, **(files or {})), extra)
        meta = {"dependencies": deps or {}}
        if scripts:
            meta["scripts"] = scripts
        self.pkgs.setdefault(name, {})[version] = (meta, data, integrity)
        return sri(data)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = os.environ.get("SHOGGOTH_DATA_DIR")
        self._cfg = os.environ.get("SHOGGOTH_CONFIG_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "config")
        self.reg = Registry()
        self._reg = piup.REGISTRY
        piup.REGISTRY = self.reg.base + "/"

    def tearDown(self):
        piup.REGISTRY = self._reg
        self.reg.close()
        for k, v in (("SHOGGOTH_DATA_DIR", self._env), ("SHOGGOTH_CONFIG_DIR", self._cfg)):
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def entry(self, name, version, integrity=None, enabled=True):
        if integrity is None:                       # pin what the fake registry serves; pass "" for an entry with no checksum
            _, data, over = self.reg.pkgs[name][version] if name in self.reg.pkgs and version in self.reg.pkgs[name] else (None, b"", None)
            integrity = over or sri(data)
        return [{"name": name, "version": version, "integrity": integrity, "enabled": enabled, "notes": ""}]


class Installing(Base):
    def test_installs_and_lists_and_removes(self):
        integ = self.reg.add("@acme/tool", "1.2.3")
        got = pipkgs.install("@acme/tool", "1.2.3", self.entry("@acme/tool", "1.2.3", integ))
        self.assertTrue(os.path.isfile(os.path.join(got["dir"], "package.json")))
        self.assertEqual([(p["name"], p["version"]) for p in pipkgs.installed()], [("@acme/tool", "1.2.3")])
        self.assertEqual([p["dir"] for p in pipkgs.installed()], [got["dir"]])
        self.assertTrue(pipkgs.remove("@acme/tool"))
        self.assertEqual(pipkgs.installed(), [])
        self.assertFalse(pipkgs.remove("@acme/tool"))


    def test_switches_decide_what_loads(self):
        integ = self.reg.add("@acme/tool", "1.2.3")
        entries = self.entry("@acme/tool", "1.2.3", integ)
        pipkgs.install("@acme/tool", "1.2.3", entries)
        with mock.patch.object(pipkgs, "suggested", lambda: entries):
            self.assertEqual([p["name"] for p in pipkgs.active()], ["@acme/tool"])
            self.assertTrue(pipkgs.set_on("@acme/tool", False))
            self.assertEqual(pipkgs.active(), [])
            row = pipkgs.summary()["packages"][0]
            self.assertEqual((row["name"], row["version"], row["on"]), ("@acme/tool", "1.2.3", False))
            pipkgs.set_on("@acme/tool", True)
            pipkgs.set_all(False)
            self.assertEqual(pipkgs.active(), [])
            self.assertFalse(pipkgs.summary()["on"])
            pipkgs.set_all(True)
            self.assertEqual(len(pipkgs.active()), 1)
            self.assertFalse(pipkgs.set_on("not-installed", False))
            pipkgs.set_on("@acme/tool", False)
            pipkgs.remove("@acme/tool")
            self.assertEqual(store.load()["pi_tools"]["off"], [])      # an uninstalled package's switch is forgotten

    def test_any_package_installs_at_the_latest_version_and_an_update_replaces_it(self):
        self.reg.add("pi-thing", "1.0.0")
        self.reg.add("pi-thing", "1.1.0")
        self.reg.add("pi-thing", "2.0.0-beta.1")
        self.assertEqual(pipkgs.install("pi-thing", "1.0.0", [])["version"], "1.0.0")
        got = pipkgs.install("pi-thing", None, [])                           # no version: npm's latest release
        self.assertEqual(got["version"], "1.1.0")
        self.assertEqual([(p["name"], p["version"]) for p in pipkgs.installed()], [("pi-thing", "1.1.0")])

    def test_a_package_that_is_not_a_pi_package_is_refused(self):
        self.reg.add("left-pad", "1.0.0", pi=False)
        with self.assertRaises(RuntimeError) as c:
            pipkgs.install("left-pad", "1.0.0", [])
        self.assertIn("isn't a Pi package", str(c.exception))
        self.assertEqual(pipkgs.installed(), [])
        self.reg.add("by-folder", "1.0.0", pi=False, files={"skills/x/SKILL.md": "x"})   # Pi's conventional folders count
        self.assertEqual(pipkgs.install("by-folder", "1.0.0", [])["version"], "1.0.0")

    def test_a_suggestions_pinned_checksum_must_match_too(self):
        self.reg.add("a", "1.0.0")
        with self.assertRaises(RuntimeError) as c:
            pipkgs.install("a", "1.0.0", self.entry("a", "1.0.0", sri(b"not this one")))
        self.assertIn("checksum", str(c.exception))
        self.assertEqual(pipkgs.installed(), [])

    def test_check_updates_reports_a_newer_version(self):
        self.reg.add("pi-thing", "1.0.0")
        pipkgs.install("pi-thing", "1.0.0", [])
        self.reg.add("pi-thing", "1.2.0")
        pipkgs.LATEST.clear()
        self.assertEqual(pipkgs.check_updates(), 1)
        row = pipkgs.summary()["packages"][0]
        self.assertEqual((row["latest"], row["update"]), ("1.2.0", True))
        pipkgs.install("pi-thing", row["latest"], [])
        row = pipkgs.summary()["packages"][0]
        self.assertEqual((row["version"], row["update"]), ("1.2.0", False))

    def test_parse_spec_reads_what_people_type(self):
        for text, want in (("pi-thing", ("pi-thing", None)), ("pi-thing@1.2.3", ("pi-thing", "1.2.3")), ("@a/b", ("@a/b", None)),
                           ("@a/b@1.0.0", ("@a/b", "1.0.0")), ("npm i @a/b@latest", ("@a/b", None)),
                           ("https://www.npmjs.com/package/@a/b/v/2.0.0", ("@a/b", "2.0.0"))):
            self.assertEqual(pipkgs.parse_spec(text), want, text)
        for bad in ("", "../etc", "a b", "pi-thing@^1.0.0", "https://example.com/x"):
            with self.assertRaises(RuntimeError, msg=bad):
                pipkgs.parse_spec(bad)



    def test_integrity_mismatch_in_the_download_is_refused(self):
        self.reg.add("evil", "1.0.0", integrity=sri(b"something else"))
        with self.assertRaises(RuntimeError) as c:
            pipkgs.install("evil", "1.0.0", self.entry("evil", "1.0.0"))
        self.assertIn("checksum", str(c.exception))
        self.assertEqual(pipkgs.installed(), [])
        self.assertEqual([d for d in os.listdir(pipkgs.root())], [])          # nothing left behind


    def test_a_dependency_with_a_bad_checksum_fails_the_whole_install(self):
        self.reg.add("a", "1.0.0", deps={"b": "^1.0.0"})
        self.reg.add("b", "1.4.0", integrity=sri(b"nope"))
        with self.assertRaises(RuntimeError):
            pipkgs.install("a", "1.0.0", self.entry("a", "1.0.0"))
        self.assertEqual(pipkgs.installed(), [])

    def test_path_escape_tarballs_are_rejected(self):
        def escape(tf):
            data = b"pwned"
            ti = tarfile.TarInfo("package/../../escaped.txt")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        self.reg.add("esc", "1.0.0", extra=[escape])
        with self.assertRaises(RuntimeError):
            pipkgs.install("esc", "1.0.0", self.entry("esc", "1.0.0"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escaped.txt")))
        self.assertFalse(os.path.exists(os.path.join(pipkgs.root(), "escaped.txt")))
        self.assertEqual(pipkgs.installed(), [])


    def test_symlinks_and_special_files_are_not_unpacked(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)

        def links(tf):
            ln = tarfile.TarInfo("package/link")
            ln.type, ln.linkname = tarfile.SYMTYPE, outside
            tf.addfile(ln)
            hl = tarfile.TarInfo("package/hard")
            hl.type, hl.linkname = tarfile.LNKTYPE, "package/package.json"
            tf.addfile(hl)
            # a file written "through" the symlink must not land outside
            data = b"pwned"
            ti = tarfile.TarInfo("package/link/pwn.txt")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        self.reg.add("sym", "1.0.0", extra=[links])
        try:
            got = pipkgs.install("sym", "1.0.0", self.entry("sym", "1.0.0"))
        except RuntimeError:
            got = None                                       # refusing outright is fine too
        self.assertEqual(os.listdir(outside), [])
        if got:
            self.assertFalse(os.path.lexists(os.path.join(got["dir"], "link")) and os.path.islink(os.path.join(got["dir"], "link")))
            self.assertFalse(os.path.lexists(os.path.join(got["dir"], "hard")))



class Dependencies(Base):
    def test_resolves_ranges_to_exact_versions_recursively(self):
        self.reg.add("app", "1.0.0", deps={"left": "^1.1.0", "right": "~2.0.1", "star": "*"})
        for v in ("1.0.0", "1.1.0", "1.9.2", "2.0.0"):
            self.reg.add("left", v, deps={"deep": ">=0.1.0 <0.3.0"} if v == "1.9.2" else {})
        for v in ("2.0.0", "2.0.1", "2.0.7", "2.1.0"):
            self.reg.add("right", v)
        for v in ("0.1.0", "0.2.5", "0.3.0"):
            self.reg.add("deep", v)
        self.reg.add("star", "3.0.0")
        self.reg.add("star", "4.0.0-beta.1")
        got = pipkgs.install("app", "1.0.0", self.entry("app", "1.0.0"))
        nm = os.path.join(got["dir"], "node_modules")

        def ver(n):
            with open(os.path.join(nm, n, "package.json")) as f:
                return json.load(f)["version"]
        self.assertEqual((ver("left"), ver("right"), ver("deep"), ver("star")), ("1.9.2", "2.0.7", "0.2.5", "3.0.0"))



    def test_dependencies_from_outside_the_registry_are_refused(self):
        for rng in ("git+https://example.com/x.git", "file:../x", "https://example.com/x.tgz", "user/repo", "npm:other@1"):
            self.reg.add("app", "1.0.0", deps={"x": rng})
            with self.assertRaises(RuntimeError, msg=rng):
                pipkgs.install("app", "1.0.0", self.entry("app", "1.0.0"))





class NothingRuns(Base):
    def test_lifecycle_scripts_are_never_run(self):
        marker = os.path.join(self.tmp, "ran")
        script = "touch " + marker
        self.reg.add("app", "1.0.0", deps={"dep": "1.0.0"}, scripts={"preinstall": script, "install": script, "postinstall": script},
                     files={"install.js": "require('fs').writeFileSync(%r, 'x')" % marker})
        self.reg.add("dep", "1.0.0", scripts={"postinstall": script})
        got = pipkgs.install("app", "1.0.0", self.entry("app", "1.0.0"))
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(os.path.isfile(os.path.join(got["dir"], "install.js")))        # unpacked, but not run
        self.assertTrue(os.path.isfile(os.path.join(got["dir"], "node_modules", "dep", "package.json")))





if __name__ == "__main__":
    unittest.main()
