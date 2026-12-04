"""llama.cpp set up by Shoggoth: picking the release and build, the presets file, unpacking safely."""
import io
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "shoggoth"))
import llamacpp  # noqa: E402


def _asset(name, digest="sha256:" + "a" * 64):
    return {"name": name, "browser_download_url": "https://example.invalid/" + name, "size": 10, "digest": digest}


def _release(tag, names):
    return {"tag_name": tag, "assets": [_asset(n) for n in names]}


class PickRelease(unittest.TestCase):
    def test_skips_tags_without_builds(self):
        # llama.cpp's v1.0.0 tag holds only nightly-tag.txt; GitHub's "latest" pointed at it on 13 Nov 2026
        rels = [_release("v1.0.0", ["nightly-tag.txt"]), _release("b12375", ["x"]), _release("b12374", ["x"])]
        self.assertEqual(llamacpp.pick_release(rels)["tag_name"], "b12375")





class PickBackend(unittest.TestCase):
    def test_cuda13_needs_new_driver(self):
        self.assertEqual(llamacpp.backend_order(580)[0], "cuda13")
        self.assertEqual(llamacpp.backend_order(575)[0], "cuda12")

    def test_amd_prefers_rocm_then_vulkan(self):
        self.assertEqual(llamacpp.backend_order(None, ["gfx1100"]), ["rocm", "vulkan", "cpu"])
        self.assertEqual(llamacpp.backend_order(None, ["gfx803"]), ["vulkan", "cpu"])      # a chip the ROCm build has no kernels for
        self.assertEqual(llamacpp.backend_order(None, [])[0], "vulkan")                    # chip unknown (no amdkfd)
        self.assertEqual(llamacpp.backend_order(None, ["gfx1030"])[0], "rocm")






class PickAssets(unittest.TestCase):


    def test_refuses_without_checksum(self):
        rel = {"tag_name": "b5", "assets": [_asset("llama-b5-bin-ubuntu-x64.tar.gz", digest=None)]}
        with self.assertRaises(RuntimeError) as e:
            llamacpp.pick_assets(rel, "cpu")
        self.assertIn("checksum", str(e.exception))



class Presets(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "presets.ini")


    def test_rejects_bad_keys_values_and_names(self):
        for models in ({"m": {"--ctx-size": 1}}, {"m": {"model": "a\nb"}}, {"bad]name": {"c": 1}}, {"m": {"x y": 1}}):
            with self.assertRaises(ValueError):
                llamacpp.write_presets(models, path=self.p)


class Extract(unittest.TestCase):
    def _tar(self, members):
        path = os.path.join(tempfile.mkdtemp(), "t.tar.gz")
        with tarfile.open(path, "w:gz") as tf:
            for kind, name, extra in members:
                ti = tarfile.TarInfo(name)
                if kind == "file":
                    ti.size, ti.mode = len(extra), 0o755
                    tf.addfile(ti, io.BytesIO(extra))
                elif kind == "link":
                    ti.type, ti.linkname = tarfile.SYMTYPE, extra
                    tf.addfile(ti)
        return path


    def test_rejects_escapes(self):
        for members in ([("file", "top/../../evil", b"x")], [("link", "top/x", "/etc/passwd")], [("link", "top/x", "../../etc")]):
            with self.assertRaises(RuntimeError):
                llamacpp._safe_extract(self._tar(members), tempfile.mkdtemp())




if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- Wave 0 review fixes (L1-L9)
import hashlib  # noqa: E402
import http.server  # noqa: E402
import shutil  # noqa: E402
import threading  # noqa: E402
from unittest import mock  # noqa: E402


class Profile(unittest.TestCase):
    """A scratch data folder for the functions that use root()."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        p = mock.patch.object(llamacpp, "root", lambda: self.d)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.d, True)


class KeyNotOnCommandLine(Profile):                      # L1
    def test_key_goes_in_a_private_file(self):
        cmd = llamacpp.command({"server": "/x/llama-server"}, 13340, "s3cretkey", "/models")
        self.assertNotIn("--api-key", cmd)
        self.assertNotIn("s3cretkey", " ".join(cmd))
        self.assertEqual(cmd[cmd.index("--api-key-file") + 1], llamacpp._key_file())
        llamacpp._write_private(llamacpp._key_file(), "s3cretkey\n")
        self.assertEqual(os.stat(llamacpp._key_file()).st_mode & 0o777, 0o600)




class Adopt(Profile):                                    # L3
    def _info(self, **kw):
        info = {"pid": os.getpid(), "port": self.port, "key": "k", "t": llamacpp._start_time(os.getpid()), "dir": "/d"}
        info.update(kw)
        llamacpp._save_run(info)

    def setUp(self):
        super().setUp()
        for k in ("pid", "port", "key", "dir", "t"):
            llamacpp._state[k] = None
        outer = self

        class H(http.server.BaseHTTPRequestHandler):     # /health open; everything else needs the key when protected
            def log_message(self, *a):
                pass

            def do_GET(self):
                ok = self.path == "/health" or not outer.protected or self.headers.get("Authorization") == "Bearer k"
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
        self.protected = True
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]

    def test_adopts_a_verified_router(self):
        self._info()
        self.assertTrue(llamacpp._adopt())
        self.assertEqual(llamacpp._state["t"], llamacpp._start_time(os.getpid()))


    def test_something_that_ignores_the_key_is_refused(self):
        self.protected = False                           # answers 200 to everyone, so it isn't a router with our key
        self._info()
        self.assertFalse(llamacpp._adopt())





class _Serve(http.server.BaseHTTPRequestHandler):
    data = b""
    ranges = True
    log = []
    drop = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        _Serve.log.append(rng)
        b, start = _Serve.data, 0
        if rng and _Serve.ranges:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(b) - 1, len(b)))
        else:
            self.send_response(200)
        body = b[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if _Serve.drop is not None:
            cut, _Serve.drop = _Serve.drop, None
            self.wfile.write(body[:cut])
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(body)


class Download(Profile):                                 # L5
    def setUp(self):
        super().setUp()
        _Serve.data, _Serve.ranges, _Serve.log, _Serve.drop = bytes(range(251)) * 2000, True, [], None
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Serve)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d/a" % self.srv.server_address[1]
        self.sha = hashlib.sha256(_Serve.data).hexdigest()
        self.out = os.path.join(self.d, "out")



    def test_wrong_hash_is_thrown_away(self):
        with self.assertRaises(RuntimeError) as c:
            llamacpp._download(self.url, self.out, "0" * 64, size=len(_Serve.data))
        self.assertIn("checksum", str(c.exception))
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual(os.listdir(os.path.join(self.d, ".partial")), [])





class Prune(Profile):                                    # L7
    def test_never_removes_the_build_a_previous_shoggoth_left_running(self):
        for tag in ("b1", "b2", "b3"):
            os.makedirs(os.path.join(self.d, tag, "cpu"))
            open(os.path.join(self.d, tag, "cpu", "llama-server"), "w").close()
        llamacpp._state["dir"] = None
        llamacpp._save_run({"pid": os.getpid(), "t": llamacpp._start_time(os.getpid()), "dir": os.path.join(self.d, "b1", "cpu")})
        llamacpp._prune(keep=2)
        self.assertTrue(os.path.isdir(os.path.join(self.d, "b1")))
        os.remove(llamacpp._run_file())
        llamacpp._prune(keep=2)
        self.assertFalse(os.path.isdir(os.path.join(self.d, "b1")))


class Hardlinks(unittest.TestCase):                      # L8
    def _tar(self, members):
        path = os.path.join(tempfile.mkdtemp(), "t.tar.gz")
        with tarfile.open(path, "w:gz") as tf:
            for kind, name, extra in members:
                ti = tarfile.TarInfo(name)
                if kind == "file":
                    ti.size = len(extra)
                    tf.addfile(ti, io.BytesIO(extra))
                elif kind == "hard":
                    ti.type, ti.linkname = tarfile.LNKTYPE, extra
                    tf.addfile(ti)
                elif kind == "fifo":
                    ti.type = tarfile.FIFOTYPE
                    tf.addfile(ti)
        return path


    def test_hard_link_outside_and_special_files_are_refused(self):
        for members in ([("hard", "b/x", "../../etc/passwd")], [("hard", "b/x", "b/missing")], [("fifo", "b/pipe", None)]):
            with self.assertRaises(RuntimeError):
                llamacpp._safe_extract(self._tar(members), tempfile.mkdtemp())


