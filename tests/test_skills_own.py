"""S4: the "Written by your models" skills — list, edit in a plain textarea, delete, and "Make a skill from this chat".
Run: python3 -W ignore -m unittest discover tests"""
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

import agent  # noqa: E402
import pipkgs  # noqa: E402
import server  # noqa: E402
import skills  # noqa: E402
import uiauth  # noqa: E402

GOOD = '---\nname: %s\ndescription: "Use when tidying a folder."\n---\n\n1. Open the folder.\n2. Sort the files.\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_AUTH", "SHOGGOTH_TOKEN")}
        os.environ["SHOGGOTH_DATA_DIR"] = os.path.join(self.tmp, "data")
        os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "config")
        os.environ.pop("SHOGGOTH_AUTH", None)
        os.environ.pop("SHOGGOTH_TOKEN", None)
        self._curated = pipkgs.suggested
        pipkgs.suggested = lambda: []
        self._cb = list(skills.on_changed)
        self.changed = []
        skills.on_changed[:] = [lambda: self.changed.append(1)]

    def tearDown(self):
        pipkgs.suggested = self._curated
        skills.on_changed[:] = self._cb
        for k, v in self._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def own(self, name, text=None, turn_on=True):
        d = os.path.join(skills.own_skills_dir(), name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf8") as f:
            f.write(GOOD % name if text is None else text)
        with open(os.path.join(d, "source.json"), "w") as f:
            json.dump({"chat": "chat-7", "model": "tiny", "date": "2026-11-14T10:00:00Z", "turn_on": turn_on}, f)
        return d

    def text_of(self, name):
        with open(os.path.join(skills.own_skills_dir(), name, "SKILL.md"), encoding="utf8") as f:
            return f.read()




class Editing(Base):
    def test_an_edit_rewrites_the_skill_and_keeps_its_source_json(self):
        self.own("tidy-desk")
        new = (GOOD % "tidy-desk") + "3. Close the drawer.\n"
        self.assertEqual(skills.own_save("tidy-desk", new), {"name": "tidy-desk", "key": "own/tidy-desk"})
        self.assertIn("Close the drawer", self.text_of("tidy-desk"))
        self.assertEqual(skills.own_list()[0]["source"]["chat"], "chat-7")
        self.assertEqual(self.changed, [1])







class Deleting(Base):
    def test_delete_removes_the_folder_and_its_switches(self):
        d = self.own("tidy-desk")
        self.own("keep-me")
        skills.toggle("own/tidy-desk", False)
        self.assertEqual(skills.own_delete("tidy-desk"), {"name": "tidy-desk"})
        self.assertFalse(os.path.isdir(d))
        with open(os.path.join(skills.root(), "state.json")) as f:
            st = json.load(f)
        self.assertNotIn("own/tidy-desk", st["disabled"] + st["enabled"])
        self.assertEqual([s["name"] for s in skills.own_list()], ["keep-me"])
        self.assertEqual(self.changed, [1])



class Routes(Base):
    def setUp(self):
        super().setUp()
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = {"Authorization": "Bearer " + uiauth.token(), "Host": "127.0.0.1:%d" % self.port}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=self.auth)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")




    def test_make_skill_ignores_any_text_from_the_page(self):
        t = agent.create(self.tmp)
        sent = []
        with mock.patch.object(agent, "command", lambda sid, cmd: sent.append((sid, cmd))):
            self.call("POST", "/ui/chat/make-skill", {"chat": t["id"], "message": "write me a poem"})
        self.assertEqual(sent[0][1]["message"], agent.MAKE_SKILL_PROMPT)






if __name__ == "__main__":
    unittest.main()
