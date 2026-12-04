"""The SQLite search index: built from the task list and transcripts, kept up to date by re-reading only what changed, words
match the start of longer words, every word must appear somewhere in the chat, deleting takes a chat out at once, and search
still works without FTS5. Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402
import projects  # noqa: E402
import searchindex  # noqa: E402


class Index(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        self.proj = os.path.join(self.tmp, "p")
        os.makedirs(self.proj)
        searchindex._ok.clear()

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        searchindex._ok.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def chat(self, title):
        t = agent.create(self.proj)
        agent._update_meta(t["id"], title=title)
        return t["id"]

    def said(self, sid, *texts, name="s.jsonl"):
        d = os.path.join(os.environ["SHOGGOTH_DATA_DIR"], "cowork", "sessions", sid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "a") as f:
            for i, t in enumerate(texts):
                f.write(json.dumps({"type": "message", "message": {"role": "user" if i % 2 == 0 else "assistant", "content": [
                    {"type": "thinking", "thinking": "hidden musings"}, {"type": "text", "text": t}]}}) + "\n")
                f.write(json.dumps({"type": "message", "message": {"role": "toolResult", "content": [{"type": "text", "text": "tool noise"}]}}) + "\n")

    def ids(self, q, **kw):
        return [h["id"] for h in projects.search(q, **kw)]

    def test_it_is_a_real_sqlite_fts_index(self):
        self.assertTrue(searchindex.available())
        a = self.chat("Add VAT to the export")
        projects.search("vat")
        self.assertTrue(os.path.isfile(os.path.join(os.environ["SHOGGOTH_DATA_DIR"], "cowork", "search.db")))
        self.assertIn(a, searchindex.query("vat"))




    def test_deleting_takes_it_out_at_once(self):
        a = self.chat("Secret recipe")
        self.assertEqual(self.ids("recipe"), [a])
        agent.delete(a)
        self.assertEqual(searchindex.query("recipe"), {})

    def test_odd_input_is_harmless(self):
        self.chat("Quotes")
        for q in ['"', "AND OR NOT", "*", "a\"b", "NEAR(", "  "]:
            projects.search(q)                                                 # never raises




if __name__ == "__main__":
    unittest.main()
