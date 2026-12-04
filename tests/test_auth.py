"""Shoggoth's own page only opens for the window Shoggoth started. Run: python3 -m unittest discover tests"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import server  # noqa: E402
import uiauth  # noqa: E402


class Door(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_AUTH", "SHOGGOTH_TOKEN")}
        uiauth._sessions = None
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        os.environ.pop("SHOGGOTH_AUTH", None)
        os.environ.pop("SHOGGOTH_TOKEN", None)
        self._search = server.websearch.search
        server.websearch.search = lambda *a, **k: []          # the door is under test here, not the research sources: no network
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        server.websearch.search = self._search
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=dict({"Host": "127.0.0.1:%d" % self.port}, **(headers or {})))
        r = c.getresponse()
        data = r.read()
        return r.status, dict(r.getheaders()), data

    def test_a_stranger_gets_the_locked_page_and_nothing_else(self):
        status, _, body = self.call("GET", "/")
        self.assertEqual(status, 401)
        self.assertIn(b"Start Shoggoth again", body)
        for method, path in (("GET", "/ui/info"), ("GET", "/ui/library"), ("GET", "/ui/engines"), ("POST", "/ui/model/ctx"), ("POST", "/ui/engines/reload"),
                             ("POST", "/ui/ping"), ("POST", "/ui/code"), ("GET", "/api/v1/models"), ("DELETE", "/ui/cowork/delete")):
            self.assertEqual(self.call(method, path, body="{}")[0], 401, (method, path))


    def test_the_secret_works_as_a_bearer_token(self):
        auth = {"Authorization": "Bearer " + uiauth.token()}
        self.assertEqual(self.call("GET", "/ui/disk", auth)[0], 200)
        self.assertEqual(self.call("GET", "/ui/disk", {"Authorization": "Bearer nope"})[0], 401)
        self.assertEqual(self.call("GET", "/ui/disk", {"Authorization": uiauth.token()})[0], 401)      # must say Bearer

    def test_a_one_time_code_becomes_a_cookie_and_cannot_be_used_twice(self):
        auth = {"Authorization": "Bearer " + uiauth.token()}
        status, _, body = self.call("POST", "/ui/code", auth, "{}")
        code = json.loads(body)["code"]
        status, headers, _ = self.call("GET", "/?c=" + code)
        self.assertEqual(status, 302)
        self.assertEqual(headers["Location"], "/")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("shoggoth_ui_%d=" % self.port, cookie)
        mine = {"Cookie": cookie.split(";")[0]}
        self.assertEqual(self.call("GET", "/", mine)[0], 200)                                                 # the page itself
        self.assertEqual(self.call("POST", "/ui/ping", mine)[0], 200)
        self.assertEqual(self.call("GET", "/?c=" + code)[0], 401)                                             # the code is spent

    def test_a_cookie_made_for_another_shoggoth_on_this_computer_is_not_accepted(self):
        other = {"Cookie": "shoggoth_ui_%d=%s" % (self.port + 1, uiauth.token())}
        self.assertEqual(self.call("GET", "/ui/info", other)[0], 401)




    def test_the_agents_search_key_opens_search_and_nothing_else(self):
        key = {"Authorization": "Bearer " + uiauth.search_token()}
        self.assertNotEqual(uiauth.search_token(), uiauth.token())
        self.assertNotEqual(self.call("GET", "/ui/search?q=x", key)[0], 401)                                   # may be 403 or 502 here, but it is let in
        for method, path in (("GET", "/ui/info"), ("GET", "/ui/disk"), ("POST", "/ui/code"), ("POST", "/ui/ping"), ("GET", "/ui/search/settings")):
            self.assertEqual(self.call(method, path, key, "{}")[0], 401, (method, path))
        self.assertEqual(self.call("POST", "/ui/search", key, "{}")[0], 401)
        self.assertFalse(uiauth.allowed(self.port, "", "Bearer " + uiauth.search_token()))
        self.assertEqual(self.call("GET", "/ui/search?q=x", {"Authorization": "Bearer nope"})[0], 401)





    def test_the_agent_is_not_given_the_secret(self):
        import agent
        os.environ["SHOGGOTH_TOKEN"] = "m" * 40
        try:
            e = agent._env()
        finally:
            os.environ.pop("SHOGGOTH_TOKEN", None)
        self.assertNotIn(uiauth.token(), e.values())
        self.assertNotIn("SHOGGOTH_TOKEN", e)
        self.assertEqual(e["SHOGGOTH_SEARCH_KEY"], uiauth.search_token())


if __name__ == "__main__":
    unittest.main()
