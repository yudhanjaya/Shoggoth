"""Shoggoth's own llama.cpp as the default engine: which build runs, what the page is told, the devices, the load log, and the server
routes that replaced Lemonade's. Run: python3 -m unittest discover tests"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import hardware  # noqa: E402
import llamacpp  # noqa: E402
import connections  # noqa: E402
import store  # noqa: E402
import util  # noqa: E402

FAKE_SERVER = """#!/bin/sh
case "$1" in
  --version) echo "version: 1.0.0-dev (build %s, commit abc)" ;;
  --list-devices) echo "Available devices:"; echo "  CUDA0: NVIDIA GeForce RTX 3080 (9875 MiB, 8703 MiB free)"; echo "  CUDA1: NVIDIA GeForce RTX 4080 SUPER (15941 MiB, 3413 MiB free)" ;;
esac
"""


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_LLAMACPP_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        os.environ["SHOGGOTH_LLAMACPP_DIR"] = os.path.join(self.tmp, "bundled")
        util.invalidate()

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        util.invalidate()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, tag, backend, bundled=False):
        d = os.path.join(self.tmp, "bundled" if bundled else os.path.join("data", "llamacpp"), tag, backend)
        os.makedirs(d, exist_ok=True)
        exe = os.path.join(d, "llama-server")
        with open(exe, "w") as f:
            f.write(FAKE_SERVER % tag[1:])
        os.chmod(exe, 0o755)
        return exe


class Builds(Env):
    def test_the_bundled_build_is_found_and_a_download_comes_first(self):
        self.build("b12375", "cpu", bundled=True)
        self.assertEqual([(b["tag"], b["backend"], b["bundled"]) for b in llamacpp.builds()], [("b12375", "cpu", True)])
        self.assertTrue(llamacpp.choose({})["bundled"])
        self.build("b12000", "cuda13")                                 # older, but for the graphics card
        self.assertEqual(llamacpp.choose({})["backend"], "cuda13")
        self.assertEqual(llamacpp.choose({"llamacpp": {"backend": "cpu"}})["backend"], "cpu")
        self.assertEqual(llamacpp.choose({"llamacpp": {"tag": "b12375", "backend": "cpu"}})["tag"], "b12375")

    def test_pruning_never_touches_the_bundled_build(self):
        self.build("b1", "cpu", bundled=True)
        for t in ("b2", "b3", "b4"):
            self.build(t, "cuda13")
        llamacpp._prune()
        self.assertEqual(sorted(b["tag"] for b in llamacpp.builds()), ["b1", "b3", "b4"])






class NewerLinux(Env):
    """A build that won't start on an older Linux says which Linux it needs."""

    GLIBC_ERROR = ("./llama-server: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.38' not found "
                   "(required by ./libggml-base.so)\n")

    def test_a_glibc_not_found_error_names_the_glibc_and_the_distros(self):
        with mock.patch.object(llamacpp.util, "run", return_value=(1, self.GLIBC_ERROR)), \
                mock.patch.object(llamacpp, "_glibc", lambda: (2, 31)):
            with self.assertRaises(RuntimeError) as e:
                llamacpp.check_build("/x/llama-server", "b12375")
        msg = str(e.exception)
        for bit in ("needs a newer Linux", "glibc 2.34", "Ubuntu 22.04", "Debian 12", "Fedora 35",
                    "Linux Mint 21", "this computer has 2.31"):
            self.assertIn(bit, msg)











class Connected(Env):

    def test_discover_never_contacts_hosted_services(self):
        asked = []
        pre = [{"id": "openrouter", "name": "OpenRouter", "url": "https://openrouter.ai/api", "category": "hosted"},
               {"id": "ollama", "name": "Ollama", "url": "http://127.0.0.1:9", "category": "local"},
               {"id": "other", "name": "Another server", "url": ""}]
        with mock.patch.object(connections, "known", lambda: pre), \
                mock.patch.object(connections, "probe", lambda u, k="", pin=None: asked.append(u) or {"reachable": False, "needs_key": False, "models": []}):
            connections.discover([])
        self.assertEqual(asked, ["http://127.0.0.1:9"])



class Routes(Env):
    """The routes that used to reach into Lemonade, now about Shoggoth's own llama.cpp."""
    def setUp(self):
        super().setUp()
        import server
        import uiauth
        self.server = server
        os.environ.pop("SHOGGOTH_AUTH", None)
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.token = uiauth.token()
        self.host = "127.0.0.1:%d" % self.port

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": self.host, "Authorization": "Bearer " + self.token} if headers is None else dict(headers, Host=self.host)
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        return r.status, r.read()






    def test_api_forwards_only_the_openai_style_paths(self):
        st, raw = self.call("GET", "/api/v1/system-info")
        self.assertEqual(st, 404)
        st, raw = self.call("POST", "/api/internal/set", {"x": 1})
        self.assertEqual(st, 404)








if __name__ == "__main__":
    unittest.main()


class UseHere(unittest.TestCase):
    """Asking for a model on this computer turns local models back on, so the pages never call a running llama.cpp off."""

    def test_connected_goes_back_to_builtin(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"SHOGGOTH_CONFIG_DIR": d}):
            import store
            import importlib.util
            spec = importlib.util.spec_from_file_location("llamacpp_engine_uh", os.path.join(HERE, "..", "shoggoth", "engines.d", "llamacpp.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for saved in ("existing", "connected"):
                store.update(lambda s: s.update(mode=saved, client_only=True))
                mod.use_here()
                s = store.load()
                self.assertEqual((s["mode"], s["client_only"]), ("builtin", False), saved)
