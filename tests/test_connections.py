"""Servers the person connected under Advanced > Engines. Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import enginebase  # noqa: E402
import connections  # noqa: E402
import store  # noqa: E402


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)


def fake_server(status=200, models=("m1",), meta=None):
    """A server that answers /v1/models like an OpenAI-style one. Returns (base url, stop)."""
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"data": [dict({"id": m}, **({"meta": meta} if meta else {})) for m in models]}).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1], lambda: (srv.shutdown(), srv.server_close())


class Saving(Env):




    def test_public_never_returns_the_key(self):
        connections.add("strata", "http://h:1", key="sk-abcd1234efgh5678")
        self.assertNotIn("sk-abcd1234efgh5678", json.dumps(connections.public()))
        self.assertEqual(connections.public()[0]["key_hint"], "5678")







class Discovering(Env):
    """The "Probe and connect" button: look at each engine's usual address, connect what answers."""
    def known_at(self, **urls):
        from unittest import mock
        pre = [{"id": k, "name": k.title(), "url": u, "hint": ""} for k, u in urls.items()] + [{"id": "other", "name": "Another server", "url": "", "hint": ""}]
        return mock.patch.object(connections, "known", lambda: pre)

    def test_it_connects_what_answers_and_skips_the_rest(self):
        (a, sa), (b, sb) = fake_server(models=("m1",)), fake_server(status=401)
        sc = fake_server()
        sc[1]()                                                   # a closed port
        try:
            with self.known_at(ollama=a, lmstudio=b, unsloth=sc[0]):
                r = connections.connect_found()
            self.assertEqual((r["found"], [c["id"] for c in r["connected"]], r["needs_key"]), (2, ["ollama"], [b]))
            self.assertEqual([s["id"] for s in connections.all()], ["ollama"])
        finally:
            sa()
            sb()




    def test_it_finds_nothing_on_a_computer_with_no_servers_without_waiting(self):
        t = time.time()
        connections.discover()
        self.assertLess(time.time() - t, 4.0)


class TypedAddress(Env):
    """The one yellow button also looks at the address in the box."""
    def only_other(self):
        from unittest import mock
        return mock.patch.object(connections, "known", lambda: [{"id": "other", "name": "Another server", "url": "", "hint": ""}])

    def test_the_typed_address_is_connected_with_its_key(self):
        url, stop = fake_server()
        try:
            with self.only_other():
                r = connections.connect_found(typed={"engine": "other", "url": url + "/v1/", "key": "k1"})
            self.assertEqual([c["url"] for c in r["connected"]], [connections.normalise(url)])
            self.assertEqual(connections.all()[0]["key"], "k1")
        finally:
            stop()






class Migrating(Env):
    def old(self, remote, keys):
        store.update(lambda s: s.__setitem__("strata", {"remote": remote, "keys": keys, "owned": {"preset": "", "port": 0}, "known": {}, "idle_minutes": 20}))

    def test_remote_addresses_and_keys_carry_over(self):
        self.old([{"url": "http://10.0.0.5:8080/"}, {"url": "http://10.0.0.6:8080"}], {"http://10.0.0.5:8080": "k1", "http://10.0.0.6:8080": "k2"})
        self.assertEqual(connections.migrate_strata(), 2)
        got = {s["id"]: (s["url"], s["key"]) for s in connections.all()}
        self.assertEqual(got, {"strata": ("http://10.0.0.5:8080", "k1"), "strata-2": ("http://10.0.0.6:8080", "k2")})








class AsAnEngine(Env):
    def provider(self, entry):
        return connections.Connection(entry, enginebase.Context(settings=lambda pid: {}))

    def test_it_lists_models_hands_out_its_address_and_never_stops(self):
        url, stop = fake_server(models=("m1",), meta={"n_ctx": 4096})
        try:
            e = connections.add("ollama", url, key="k")
            p = self.provider(e)
            self.assertEqual([m["id"] for m in p.models()], ["m1"])
            ep = p.endpoint("m1")
            self.assertEqual((ep["base_url"], ep["key"], ep["ctx"]), (url + "/v1", "k", 4096))
            self.assertEqual(p.ref("m1"), "ollama/m1")
            ok, _ = p.stop()
            self.assertFalse(ok)
            self.assertIsNone(p.owned_instance())
            self.assertEqual(p.memory()["group"], "")
            self.assertEqual(p.ensure("m1", lambda *_: None)["model"], "m1")
        finally:
            stop()






class ContextWindow(Env):
    """Each server's models carry a context window: what the server says, else what the person typed, else 128k."""
    def provider(self, entry):
        return connections.Connection(entry, enginebase.Context(settings=lambda pid: {}))

    def test_it_reads_the_window_wherever_an_engine_puts_it(self):
        for m, want in (({"meta": {"n_ctx": 4096}}, 4096), ({"max_model_len": 8192}, 8192), ({"context_length": 65536}, 65536),
                        ({"max_context_length": 32768}, 32768), ({"meta": {"n_ctx_train": 262144}}, 262144), ({}, 0),
                        ({"context_length": True}, 0)):
            self.assertEqual(connections.ctx_of(m), want, m)

    def test_the_server_says(self):
        url, stop = fake_server(models=("m1",), meta={"n_ctx": 16384})
        try:
            m = self.provider(connections.add("ollama", url)).chat_models()[0]
            self.assertEqual((m["ctx"], m["ctx_from"]), (16384, "engine"))
        finally:
            stop()

    def test_a_silent_server_is_assumed_128k(self):
        url, stop = fake_server(models=("m1",))
        try:
            m = self.provider(connections.add("ollama", url)).chat_models()[0]
            self.assertEqual((m["ctx"], m["ctx_from"]), (131072, "assumed"))
        finally:
            stop()

    def test_the_typed_window_beats_the_assumption(self):
        url, stop = fake_server(models=("m1",))
        try:
            m = self.provider(connections.add("ollama", url, extra={"ctx": 8192})).chat_models()[0]
            self.assertEqual((m["ctx"], m["ctx_from"]), (8192, "set"))
        finally:
            stop()

    def test_a_chat_cannot_resize_a_server(self):
        p = self.provider({"id": "ollama", "url": "http://127.0.0.1:1", "name": "x"})
        self.assertEqual(p.spec["capabilities"]["context"], "fixed")

    def test_the_engines_page_shows_it(self):
        import scan
        url, stop = fake_server(models=("m1", "m2"), meta={"n_ctx": 4096})
        try:
            connections.add("ollama", url)
            src = scan._state(connections.all()[0], [])
            self.assertEqual([(i["ctx"], i["ctx_from"]) for i in src["items"]], [(4096, "engine"), (4096, "engine")])
        finally:
            stop()


class Routes(Env):
    def setUp(self):
        super().setUp()
        import http.client  # noqa: F401
        import server
        import uiauth
        os.environ.pop("SHOGGOTH_AUTH", None)
        os.environ.pop("SHOGGOTH_TOKEN", None)
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = {"Authorization": "Bearer " + uiauth.token(), "Host": "127.0.0.1:%d" % self.port}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None, auth=True):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=self.auth if auth else {"Host": self.auth["Host"]})
        r = c.getresponse()
        raw = r.read()
        return r.status, raw

    def probe(self, **body):
        from unittest import mock
        only_typed = [{"id": "other", "name": "Another server", "url": "", "hint": ""}]          # nothing usual to scan: only what was typed
        with mock.patch.object(connections, "known", lambda: only_typed):
            return self.call("POST", "/ui/connections", dict(action="probe", engine="other", **body))



    def test_the_key_is_in_no_response(self):
        url, stop = fake_server()
        try:
            out = [self.probe(url=url, key="sk-abcd1234efgh5678")[1], self.call("GET", "/ui/connections")[1], self.call("GET", "/ui/engines")[1]]
            for raw in out:
                self.assertNotIn(b"sk-abcd1234efgh5678", raw)
        finally:
            stop()





    def test_it_needs_the_page_key(self):
        for m, path in (("GET", "/ui/connections"), ("POST", "/ui/connections"), ("GET", "/ui/sources"), ("POST", "/ui/sources/scan")):
            self.assertEqual(self.call(m, path, {}, auth=False)[0], 401)




if __name__ == "__main__":
    unittest.main()
