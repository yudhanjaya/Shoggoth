"""Finding the inference servers that are already running. Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import engines  # noqa: E402
import scan  # noqa: E402
import connections  # noqa: E402
import store  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "proc")


def defn(**kw):
    """An engine from flat settings (match=..., url=...), put in their sections the way `engines migrate` would."""
    d, errs = engines.clean(engines.convert(dict({"id": "x", "name": "X"}, **kw)))
    assert d, errs
    return d


def serve(routes):
    """A local server. routes: {path: (status, json, headers)}. Returns (port, stop)."""
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body, head = routes.get(self.path.split("?")[0], (404, {}, {}))
            raw = json.dumps(body).encode()
            self.send_response(status)
            for k, v in head.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1], lambda: (srv.shutdown(), srv.server_close())


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        scan._last.update(at=0.0, found=[])

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def proc_for(self, port, comm="", cmd="", pid=777, cwd=""):
        """A fake /proc where one process (or none, when comm is empty) listens on `port` on loopback."""
        root = tempfile.mkdtemp(dir=self.tmp)
        os.makedirs(os.path.join(root, "net"))
        row = "   0: 0100007F:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 9090 1 0 100 0 0 10 0\n" % port
        with open(os.path.join(root, "net", "tcp"), "w") as f:
            f.write("  sl  local_address rem_address   st\n" + row)
        if comm:
            os.makedirs(os.path.join(root, str(pid), "fd"))
            os.symlink("socket:[9090]", os.path.join(root, str(pid), "fd", "3"))
            with open(os.path.join(root, str(pid), "comm"), "w") as f:
                f.write(comm + "\n")
            with open(os.path.join(root, str(pid), "cmdline"), "wb") as f:
                f.write(cmd.replace(" ", "\0").encode() + b"\0")
            if cwd:
                os.symlink(cwd, os.path.join(root, str(pid), "cwd"))
        return root


class ReadingProc(unittest.TestCase):



    def test_listening_joins_ports_and_processes(self):
        by = {r["port"]: r for r in scan.listening(FIXTURE)}
        self.assertEqual(sorted(by), [5000, 8080, 8081, 11434])
        self.assertEqual((by[8080]["process"], by[8080]["pid"]), ("strata", 4242))       # the v6 row for 8080 doesn't hide the process
        self.assertEqual(by[8081]["process"], "llama-server")
        self.assertEqual((by[11434]["process"], by[11434]["pid"]), ("", 0))              # unreadable: still listed, unnamed
        self.assertEqual(by[5000]["host"], "[::1]")

    def test_missing_proc_is_empty_not_an_error(self):
        self.assertEqual(scan.listening(os.path.join(FIXTURE, "nope")), [])




class Scanning(Env):
    def test_finds_a_server_by_process_name_and_reads_its_models(self):
        port, stop = serve({"/v1/models": (200, {"data": [{"id": "m1", "meta": {"n_ctx": 4096}}, {"id": "m2"}]}, {})})
        try:
            defs = [defn(id="strata", name="Strata", category="specialized", match=["strata"])]
            found = scan.scan(proc=self.proc_for(port, "strata", "/b/strata serve"), defs=defs)
        finally:
            stop()
        self.assertEqual(len(found), 1)
        f = found[0]
        self.assertEqual((f["port"], f["engine"], f["how"], f["url"]), (port, "strata", "process", "http://127.0.0.1:%d" % port))
        self.assertEqual([(m["id"], m["ctx"]) for m in f["models"]], [("m1", 4096), ("m2", 0)])








    def test_shoggoths_own_ports_and_process_are_skipped(self):
        port, stop = serve({"/v1/models": (200, {"data": []}, {})})
        try:
            self.assertEqual(scan.scan(proc=self.proc_for(port), defs=[], own_ports=[port]), [])
            self.assertEqual(scan.scan(proc=self.proc_for(port, "python3", "python3", pid=os.getpid()), defs=[]), [])
        finally:
            stop()


class Hardening(Env):

    def test_redirects_are_not_followed_and_the_user_agent_says_shoggoth(self):
        seen = []
        target, stop_t = serve({"/x": (200, {"data": []}, {})})
        seen_ua = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen_ua.append(self.headers.get("User-Agent"))
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d/x" % target)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            st, _, _, _ = scan._get("http://127.0.0.1:%d" % srv.server_address[1], "/v1/models")
            self.assertEqual(st, 302)
            self.assertTrue(seen_ua[0].startswith("Shoggoth/"))
        finally:
            srv.shutdown(), srv.server_close(), stop_t()





    def test_a_malformed_stored_url_is_skipped(self):
        connections.add("other", "http://127.0.0.1:1")
        import store
        st = store.load()
        st.setdefault("connections", []).append({"id": "bad", "url": "localhost:11434"})
        store.save(st)
        d = scan.sources(proc=self.proc_for(2), defs=[], fresh=True)
        self.assertEqual([s["id"] for s in d["sources"]], ["other"])











if __name__ == "__main__":
    unittest.main()
