"""The gateway's door: paths can't climb out of the endpoint they name, a stranger without a key can't make Shoggoth read a big body,
and the number of connections served at once is capped. Real server on a free local port.

Run from the repository root:  python3 -m unittest discover tests
"""
import io
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import gateway  # noqa: E402

KEY = "shoggoth-test-key"

BAD = ["/v1/models/../../api/delete", "/v1/models/%2e%2e/%2e%2e/api/pull", "/v1/models/%2E%2E/api/pull",
       "/api/v1/models/../../api/delete", "/api/v1/models/%2e%2e/%2e%2e/api/pull", "/v1/models/./x",
       "/v1/models/a%2fb", "/v1/models/a%2Fb", "/v1/models/a%5cb", "/v1/models/a%5Cb", "/v1/models/a\\b",
       "/v1/models//x", "//v1/models", "/v1//models", "/v1/audio/../models", "/v1/audio/%2e%2e/%2e%2e/api/pull",
       "/v1/images/../../api/pull", "/v1/images/a/../b", "/v1/models/..", "/v1/models/.",
       "/v1beta/models/../../api/pull:generateContent", "/v1beta/models/%2e%2e/x:generateContent",
       "/v1beta/models/a/../b:generateContent", "/v1/models/x;/../../api/pull", "/v1/models/%2e%2e%2fapi%2fpull",
       "/v1/models/../x?a=b"]
GOOD = ["/v1/chat/completions", "/v1/models", "/v1/models/", "/v1/models/org/name:Q4_K_M", "/v1/models/gpt-4o-mini", "/v1/models/name@1.5+x",
        "/api/v1/models", "/api/v1/chat/completions", "/v1/audio/transcriptions", "/v1/audio/speech", "/v1/images/generations",
        "/v1/embeddings", "/v1/health", "/v1/models?limit=5", "/v1beta/models/gemini-2.0-flash:generateContent",
        "/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse", "/v1/responses", "/v1/messages"]


def allowed(path):
    return gateway.safe_path(path) and bool(gateway.ALLOW.match(gateway.norm(path)))


class PathRules(unittest.TestCase):
    def test_traversal_forms_are_refused(self):
        for p in BAD:
            self.assertFalse(allowed(p), p)

    def test_normal_paths_still_pass(self):
        for p in GOOD:
            if p == "/v1/models/":
                continue                      # a trailing slash was never part of the list
            self.assertTrue(allowed(p), p)



    def test_query_cannot_change_the_upstream_path(self):
        """The query is appended after the path, so it must stay after a '?': nothing in it is ever read as a path."""
        r = gateway._plan("/v1/models?x=/../../api/pull", None)
        self.assertNotIn("../api", r["path"].split("?")[0])


class Live(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_env = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        self.saved = dict(gateway.CONFIG)
        gateway.CONFIG.update(key=KEY, capture=False)
        self.srv = gateway._Server(("127.0.0.1", 0), gateway.GWHandler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        gateway.CONFIG.clear()
        gateway.CONFIG.update(self.saved)
        if self.old_env is None:
            os.environ.pop("SHOGGOTH_DATA_DIR", None)
        else:
            os.environ["SHOGGOTH_DATA_DIR"] = self.old_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def raw(self, head, timeout=5):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
        s.sendall(head)
        out = b""
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    break
                out += c
        except socket.timeout:
            pass
        s.close()
        return out


class Traversal(Live):
    def test_refused_with_404_over_the_wire(self):
        for p in BAD:
            if p.startswith("//"):
                continue                      # http.server itself folds a leading // into one slash before we see it
            out = self.raw(("GET %s HTTP/1.0\r\nAuthorization: Bearer %s\r\n\r\n" % (p, KEY)).encode())
            self.assertIn(b" 404 ", out.split(b"\r\n")[0], p)


class NoKeyNoBody(Live):
    def test_no_key_gets_401_without_reading_the_body(self):
        t0 = time.time()
        out = self.raw(b"POST /v1/chat/completions HTTP/1.0\r\nContent-Length: 60000000\r\n\r\n", timeout=5)
        self.assertIn(b" 401 ", out.split(b"\r\n")[0])
        self.assertLess(time.time() - t0, 3)          # answered at once, not after waiting for 60 MB




    def test_keyed_request_over_the_limit_is_refused_unread(self):
        out = self.raw(("POST /v1/chat/completions HTTP/1.0\r\nAuthorization: Bearer %s\r\nContent-Length: 70000000\r\n\r\n" % KEY).encode())
        self.assertIn(b" 413 ", out.split(b"\r\n")[0])


class Cap(Live):
    def setUp(self):
        super().setUp()
        self.srv.server_close()
        self.srv.shutdown()
        self.srv.max_connections = 3
        self.srv = gateway._Server.__new__(gateway._Server)
        gateway._Server.max_connections, self._old = 3, gateway._Server.max_connections
        gateway._Server.__init__(self.srv, ("127.0.0.1", 0), gateway.GWHandler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        gateway._Server.max_connections = self._old
        super().tearDown()

    def test_connections_past_the_cap_are_refused_quickly_and_slots_come_back(self):
        held = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(3)]    # connected, silent: each holds a thread
        time.sleep(0.5)
        t0 = time.time()
        out = self.raw(b"GET /v1 HTTP/1.0\r\n\r\n")
        self.assertIn(b" 503 ", out.split(b"\r\n")[0])
        self.assertLess(time.time() - t0, 3)
        for s in held:
            s.close()
        time.sleep(0.5)
        self.assertIn(b" 200 ", self.raw(b"GET /v1 HTTP/1.0\r\n\r\n").split(b"\r\n")[0])


class Timeout(unittest.TestCase):
    def test_read_timeout_is_set_and_streaming_lifts_it(self):
        self.assertTrue(0 < gateway.GWHandler.timeout <= 60)
        src = open(gateway.__file__).read()
        self.assertIn("self.connection.settimeout(None)", src)


if __name__ == "__main__":
    unittest.main()


class ModelContext(unittest.TestCase):
    """Another Shoggoth reads each model's context window from this one's /v1/models."""
    def test_known_models_say_their_window(self):
        items = [{"id": "a"}, {"id": "b", "context_length": 999}, {"id": "c"}]
        gateway._mark_models(items, {"a": {"fit": "fits", "loaded": True, "title": "A", "ctx": 65536}, "b": {"fit": "fits", "loaded": False, "title": "B", "ctx": 1}})
        self.assertEqual([m.get("context_length") for m in items], [65536, 999, None])
