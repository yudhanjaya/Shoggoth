"""Projects hold chats and jobs; removing one deletes nothing; a chat moves with its jobs; Shoggoth offers a project for a folder
with several loose chats; search finds titles, job goals and what was said. Run: python3 -m unittest discover tests"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402
import projects  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        self.proj = os.path.join(self.tmp, "receipts")
        os.makedirs(self.proj)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def chat(self, cwd=None, title="New chat", **kw):
        t = agent.create(cwd if cwd is not None else self.proj, **kw)
        agent._update_meta(t["id"], title=title)
        return t["id"]

    def job_under(self, parent, goal="Make it pass"):
        jid = "j" + parent[1:]
        with agent._lock:
            tasks = agent._load_index()
            tasks.append({"id": jid, "kind": "job", "parent": parent, "project": agent.get_task(parent).get("project", ""), "title": goal,
                          "cwd": self.proj, "job": {"goal": goal, "state": "done", "results": [{"n": 1, "note": "Fixed the VAT column."}]}})
            agent._save_index(tasks)
        return jid

    def said(self, sid, *texts):
        d = os.path.join(os.environ["SHOGGOTH_DATA_DIR"], "cowork", "sessions", sid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "s.jsonl"), "w") as f:
            f.write(json.dumps({"type": "session"}) + "\n")
            for i, t in enumerate(texts):
                f.write(json.dumps({"type": "message", "message": {"role": "user" if i % 2 == 0 else "assistant",
                                                                    "content": [{"type": "thinking", "thinking": "secret plans"}, {"type": "text", "text": t}]}}) + "\n")


class Projects(Base):
    def test_make_rename_and_remove_a_project_without_losing_anything(self):
        c = self.chat()
        p = projects.create("Receipts", "leaf", self.proj, "Money is in LKR.", bring=[c])
        self.assertEqual(agent.get_task(c)["project"], p["id"])
        with self.assertRaises(ValueError):
            projects.create("receipts")                               # names are unique, ignoring case
        projects.update(p["id"], name="Till", instructions="Round once.")
        self.assertEqual(projects.get(p["id"])["name"], "Till")
        projects.remove(p["id"])
        self.assertIsNone(projects.get(p["id"]))
        self.assertEqual(agent.get_task(c)["project"], "")            # back to loose
        self.assertTrue(os.path.isdir(self.proj))

    def test_a_chat_moves_with_its_jobs(self):
        c = self.chat()
        j = self.job_under(c)
        p = projects.create("Receipts")
        self.assertEqual(projects.move([c], p["id"]), 2)
        self.assertEqual(agent.get_task(j)["project"], p["id"])
        self.assertEqual([j["project"] for j in agent.all_jobs()], [p["id"]])
        projects.move([j], "")
        self.assertEqual(agent.get_task(j)["project"], "")
        with self.assertRaises(ValueError):
            projects.move([c], "nope")








if __name__ == "__main__":
    unittest.main()
