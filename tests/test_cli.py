"""`shoggoth <command>` (cli.py) drives the running Shoggoth: it finds it, signs in with the secret in the config folder, and runs a
chat and a whole job (question, answer, changes, apply) against the real server, with a stand-in for Pi. Run: python3 -m unittest discover tests"""
import contextlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import agent   # noqa: E402
import cli     # noqa: E402
import gateway  # noqa: E402
import store   # noqa: E402
import server  # noqa: E402
import uiauth  # noqa: E402

FAKE_PI = os.path.join(HERE, "fixtures", "fake_pi.py")
ENV = ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_AUTH", "SHOGGOTH_TOKEN", "SHOGGOTH_PI", "SHOGGOTH_PORT",
       "SHOGGOTH_APPROVAL", "SHOGGOTH_INJECT", "SHOGGOTH_FOLDERS")


def run(*args):
    """(exit code, stdout, stderr) of `shoggoth <args>`."""
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        code = cli.main(list(args))
    return code, o.getvalue(), e.getvalue()


def run_json(*args):
    code, o, e = run(*(args + ("--json",)))
    lines = [json.loads(x) for x in o.splitlines() if x.strip()]
    return code, lines[-1] if lines else None, lines


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._old = {k: os.environ.get(k) for k in ENV}
        for k in ENV:
            os.environ.pop(k, None)
        os.environ["SHOGGOTH_DATA_DIR"] = os.path.join(cls.tmp, "data")
        os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(cls.tmp, "config")
        os.chmod(FAKE_PI, os.stat(FAKE_PI).st_mode | stat.S_IXUSR)
        os.environ["SHOGGOTH_PI"] = FAKE_PI
        uiauth._sessions = None
        uiauth.token()
        gateway.ensure_key(store.load())
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        agent.set_ui_port(cls.port)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.p = str(cls.port)

    @classmethod
    def tearDownClass(cls):
        agent.stop_all()
        agent._down["on"] = False
        cls.srv.shutdown()
        cls.srv.server_close()
        for k, v in cls._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(cls.tmp, ignore_errors=True)


class Driving(Base):
    def test_a_whole_job_from_the_command_line(self):
        code, st, _ = run_json("status", "--port", self.p)
        self.assertEqual(code, 0)
        self.assertTrue(st["running"])
        self.assertEqual(st["port"], self.port)
        self.assertEqual(st["model"]["loaded"], None)

        code, models, _ = run_json("models", "--port", self.p)
        self.assertEqual((code, models["models"]), (0, []))

        proj = os.path.join(self.tmp, "proj")
        os.makedirs(proj)
        with open(os.path.join(proj, "a.txt"), "w") as f:
            f.write("x\n")

        # a chat: the reply comes back whole with --json, and streams word by word without it
        code, chat, _ = run_json("chat", "Say hi", "--folder", proj, "--port", self.p)
        self.assertEqual(code, 0, chat)
        self.assertEqual(chat["state"], "done")
        self.assertEqual(chat["reply"], "hi from the fake model")
        code, o, _ = run("chat", "Again", "--chat", chat["chat"][:5], "--port", self.p)
        self.assertEqual(code, 0)
        self.assertIn("hi from the fake model", o)

        # a chat that asks first stops with exit code 3 and the question; answering it and --wait reads the rest
        code, asked, _ = run_json("chat", "Make b.txt", "--chat", chat["chat"], "--port", self.p)
        self.assertEqual(code, cli.WAITING, asked)
        self.assertEqual(asked["state"], "asking")
        self.assertEqual(asked["question"]["tool"], "bash")
        self.assertEqual(asked["question"]["what"], "echo hello > b.txt")
        code, ans, _ = run_json("answer", asked["question"]["id"], "deny", "--port", self.p)
        self.assertEqual(code, 0, ans)
        self.assertEqual(ans["answer"], "Don't allow")
        code, rest, _ = run_json("chat", chat["chat"], "--wait", "--port", self.p)
        self.assertEqual(code, 0, rest)
        self.assertIn("left b.txt alone", rest["reply"])
        self.assertFalse(os.path.exists(os.path.join(proj, "b.txt")))

        # a job on a copy of the folder, with a command as its check
        code, job, _ = run_json("job", "start", "Write hello into b.txt", "--folder", proj, "--check", "test -f b.txt",
                                "--rounds", "3", "--time", "10m", "--port", self.p)
        self.assertEqual(code, 0, job)
        jid = job["id"]
        self.assertEqual((job["check_kind"], job["rounds_max"], job["seconds_max"], job["in_place"]), ("command", 3, 600, False))

        code, last, lines = run_json("job", "watch", jid[:6], "--timeout", "60", "--port", self.p)
        self.assertEqual(code, cli.WAITING, lines)
        self.assertEqual(last["event"], "waiting")
        self.assertEqual(len(last["questions"]), 1)

        code, pend, _ = run_json("pending", "--port", self.p)
        self.assertEqual(code, 0)
        q = [x for x in pend["pending"] if x["task"] == jid]
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["kind"], "job")
        self.assertIn("Always allow echo", q[0]["options"])
        code, ans, _ = run_json("answer", q[0]["id"][:8], "allow", "--port", self.p)
        self.assertEqual((code, ans["answer"]), (0, "Allow"))

        code, last, lines = run_json("job", "watch", jid, "--timeout", "60", "--port", self.p)
        self.assertEqual(code, 0, lines)
        self.assertEqual((last["event"], last["state"]), ("end", "done"))
        self.assertTrue(any(r["ok"] for r in last["results"]))
        self.assertFalse(os.path.exists(os.path.join(proj, "b.txt")), "a job on a copy leaves your folder alone until you apply")

        code, show, _ = run_json("job", "show", jid, "--port", self.p)
        self.assertEqual(show["state"], "done")
        code, o, _ = run("job", "show", jid, "--port", self.p)
        self.assertIn("shoggoth job apply " + jid, o)

        code, ch, _ = run_json("job", "changes", jid, "--port", self.p)
        self.assertEqual(code, 0)
        self.assertEqual([(f["path"], f["change"]) for f in ch["files"]], [("b.txt", "added")])
        code, d, _ = run_json("job", "diff", jid, "b.txt", "--port", self.p)
        self.assertIn("hello", d["diff"])
        code, ap, _ = run_json("job", "apply", jid, "--port", self.p)
        self.assertEqual((code, ap["applied"], ap["remaining"]), (0, ["b.txt"], 0))
        with open(os.path.join(proj, "b.txt")) as f:
            self.assertEqual(f.read(), "hello\n")

        code, tasks, _ = run_json("tasks", "--port", self.p)
        self.assertFalse([t for t in tasks["chats"] if any(j["id"] == jid for j in t["jobs"])])   # a job of its own, not under a chat
        self.assertEqual([j["id"] for j in tasks["jobs"]], [jid])
        self.assertEqual(show["origin"], os.path.realpath(proj))

        # a finished job can't be paused into starting fresh, and the error says why
        code, err, _ = run_json("job", "fresh", jid, "--port", self.p)
        self.assertEqual(code, 1)
        self.assertIn("paused", err["error"])


    def test_a_wrong_key_is_refused(self):
        real, cli.secret = cli.secret, lambda: "x" * 40
        try:
            code, err, _ = run_json("tasks", "--port", self.p)
        finally:
            cli.secret = real
        self.assertEqual(code, 1)
        self.assertIn("key", err["error"])

    def test_inside_a_shoggoth_agent_it_can_look_but_not_act(self):
        os.environ["SHOGGOTH_APPROVAL"] = "ask"
        try:
            looked = run_json("tasks", "--port", self.p)[0]
            for args in (("answer", "q1", "allow"), ("chat", "hi"), ("job", "start", "x", "--folder", self.tmp), ("job", "apply", "abc"),
                         ("models", "load", "m"), ("quit",)):
                code, err, _ = run_json(*(args + ("--port", self.p)))
                self.assertEqual(code, 1, args)
                self.assertIn("inside one of Shoggoth's own agents", err["error"])
        finally:
            os.environ.pop("SHOGGOTH_APPROVAL", None)
        self.assertEqual(looked, 0)





if __name__ == "__main__":
    unittest.main()
