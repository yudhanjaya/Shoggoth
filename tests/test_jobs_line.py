"""Jobs on their own: one works at a time (the rest wait in line), check-in modes, jobs without a chat, Try the check now and
Chat about this job. Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402


def wait_for(fn, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        self.orig = agent._run_check, agent._round, agent._default_model
        self.gate = {}                    # job id -> Event a round waits on
        self.metric = {}                  # job id -> the failure count each round reports

        def fake_round(jid, c, n):
            ev = self.gate.setdefault(jid, threading.Event())
            while not ev.wait(0.05):
                if c.stop:
                    return "stop"
            ev.clear()
            j = agent.get_task(jid)["job"]
            m = self.metric.get(jid, 0)
            agent._update_job(jid, results=j["results"] + [{"n": n, "ok": m == 0, "metric": m, "summary": "%d failing" % m, "tail": "", "note": "r%d" % n}], round=n)
            return "settled"

        agent._run_check = lambda jid, cmd, cwd: {"ok": False, "metric": 5, "summary": "5 failing", "tail": "E"}
        agent._round = fake_round
        agent._default_model = lambda: "m"

    def tearDown(self):
        for jid, c in list(agent._ctl.items()):
            c.stop = True
            c.cont.set()
            for ev in self.gate.values():
                ev.set()
            if c.thread:
                c.thread.join(5)
        agent._ctl.clear()
        agent._run_check, agent._round, agent._default_model = self.orig
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def job(self, **spec):
        spec = dict({"goal": "Make it pass", "check": "pytest", "check_kind": "command", "folder": self.proj, "source": "jobs"}, **spec)
        return agent.create_job("", spec)["id"]

    def state(self, jid):
        return agent.get_task(jid)["job"]["state"]


class Alone(Base):

    def test_a_job_on_its_own_still_wants_a_real_folder(self):
        with self.assertRaises(ValueError):
            agent.create_job("", {"goal": "x", "folder": os.path.join(self.tmp, "nope")})
        with self.assertRaises(ValueError):
            agent.create_job("", {"goal": "x"})


class Line(Base):
    def test_one_job_works_at_a_time_and_the_next_waits_in_line(self):
        a = self.job(copy=False)
        self.assertTrue(wait_for(lambda: self.state(a) == "working"))
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        b = self.job(copy=False, folder=other)
        c = self.job(copy=False, folder=other)
        self.assertTrue(wait_for(lambda: self.state(b) == "queued" and self.state(c) == "queued"))
        self.assertEqual({j["id"]: j.get("line") for j in agent.all_jobs() if j["state"] == "queued"}, {b: 1, c: 2})

        agent.ctl_job(c, "up")                                 # Move up
        self.assertEqual({j["id"]: j.get("line") for j in agent.all_jobs() if j["state"] == "queued"}, {c: 1, b: 2})

        agent.ctl_job(a, "stop")
        self.assertTrue(wait_for(lambda: self.state(c) == "working"))
        self.assertEqual(self.state(b), "queued")







if __name__ == "__main__":
    unittest.main()
