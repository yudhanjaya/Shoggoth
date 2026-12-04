"""A job whose check stops improving pauses and asks; Start fresh clears the model's history and tells it what was tried.
Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402


def res(n, metric=None, summary="", tail="", ok=False, note=""):
    return {"n": n, "metric": metric, "summary": summary or ("%d failing" % metric if metric is not None else "It fails (exit 1)"),
            "tail": tail, "ok": ok, "note": note}


class Stuck(unittest.TestCase):
    def job(self, results, **kw):
        return dict({"check_kind": "command", "results": results}, **kw)

    def test_two_rounds_without_fewer_failures_is_stuck(self):
        self.assertIn("3 failing", agent._stuck(self.job([res(0, 3), res(1, 3), res(2, 3)])))
        self.assertTrue(agent._stuck(self.job([res(0, 3), res(1, 2), res(2, 4)])))







class FreshStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        self.jid = "j1"
        job = {"goal": "Make the tests pass", "check": "pytest", "check_kind": "command", "rounds_max": 10, "seconds_max": 0,
               "review": False, "copy": True, "state": "queued", "round": 0, "results": [], "notes": [], "spent_before": 0}
        agent._save_index([{"id": self.jid, "kind": "job", "parent": "", "title": "t", "cwd": self.tmp, "job": job}])

    def tearDown(self):
        if self._env is None:
            os.environ.pop("SHOGGOTH_DATA_DIR", None)
        else:
            os.environ["SHOGGOTH_DATA_DIR"] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_job_pauses_asks_and_starts_fresh_on_ok(self):
        prompts = []
        orig = agent._run_check, agent._round
        sdir = os.path.join(self.tmp, "cowork", "sessions", self.jid)
        os.makedirs(sdir)
        open(os.path.join(sdir, "old.jsonl"), "w").close()

        def fake_round(jid, c, n):
            j = agent.get_task(jid)["job"]
            prompts.append(agent._round_prompt(j, n, []))
            if j.get("fresh_pending"):
                agent._update_job(jid, fresh_pending=False)
            r = res(n, 0 if n == 3 else 2, ok=n == 3, note="Tried thing %d." % n)
            agent._update_job(jid, results=j["results"] + [r], round=n)
            return "settled"

        agent._run_check = lambda jid, cmd, cwd: {"ok": False, "metric": 2, "summary": "2 failing", "tail": ""}
        agent._round = fake_round
        try:
            c = agent.Ctl()
            c.thread = threading.Thread(target=agent._job_loop, args=(self.jid, c, False), daemon=True)
            agent._ctl[self.jid] = c
            c.thread.start()
            for _ in range(100):
                j = agent.get_task(self.jid)["job"]
                if j["state"] == "paused":
                    break
                time.sleep(0.05)
            self.assertEqual((j["state"], j["wait_reason"], j["round"]), ("paused", "stuck", 2))
            row = agent._job_summary(agent.get_task(self.jid))
            self.assertEqual(row["need"], 1)
            self.assertIn("2 failing", row["stuck_msg"])

            agent.ctl_job(self.jid, "fresh")
            c.thread.join(5)
            j = agent.get_task(self.jid)["job"]
            self.assertEqual(j["state"], "done")
            self.assertIn("fresh start", prompts[-1])
            self.assertIn("Round 2: Tried thing 2.", prompts[-1])
            self.assertFalse(os.path.exists(os.path.join(sdir, "old.jsonl")))       # Pi starts a new session...
            self.assertTrue(os.path.exists(os.path.join(sdir, "before-fresh-start-1", "old.jsonl")))   # ...the old one is kept
        finally:
            agent._run_check, agent._round = orig
            agent._ctl.pop(self.jid, None)



if __name__ == "__main__":
    unittest.main()
