"""The router: one model name in, the right engine running out, with memory made room for and nothing of yours ever stopped.

Real processes (a tiny OpenAI-style server) started through YAML-only engines. Run from the repository root:
python3 -m unittest discover tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import gateway  # noqa: E402
import library  # noqa: E402
import enginebase  # noqa: E402
import registry  # noqa: E402
import router  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "openai_server.py")
YAML = """
    id: %(id)s
    name: %(name)s
    api_version: 1
    tier: %(tier)s
    detect: {binaries: [%(py)s], ports: %(ports)s, health: {path: /health}}
    run:
      mode: managed
      start: ["{bin}", "%(fixture)s", "{port}"]
      ready: {path: /health, timeout: 20}
      stop_grace_secs: 5
      port_range: %(ports)s
    endpoint:
      base_url: "http://127.0.0.1:{port}/v1"
      models: {path: /v1/models, id: "$.data[*].id", context: "$.data[*].meta.n_ctx"}
    models: {formats: [gguf]}
    memory: {group: gpu, exclusive: %(exclusive)s, idle_stop_minutes: %(idle)d}
    """



def _free_block(n=20):
    """A run of n free ports starting at a multiple of 10, so two test runs (or a running Shoggoth) never share one."""
    import random
    import socket
    for _ in range(200):
        base = random.randrange(20000, 60000, 10)
        ok = True
        for p in range(base, base + n):
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", p))
                except OSError:
                    ok = False
                    break
        if ok:
            return base
    raise RuntimeError("no free ports")


B = _free_block()

class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        self.user = os.path.join(self.tmp, "engines.d")
        os.makedirs(self.user)
        self.add("fast", id="fast", name="Fast", tier="small-medium", ports="%d-%d" % (B + 0, B + 4), exclusive="false", idle=0)
        self.add("big", id="big", name="Big", tier="large", ports="%d-%d" % (B + 5, B + 9), exclusive="true", idle=1)
        self.reg = registry.Registry(bundled=os.path.join(self.tmp, "none"), user=self.user).load()
        self.assertEqual(self.reg.errors, [])
        for pid in ("fast", "big"):
            self.reg.approve(pid)
        registry._default["r"] = self.reg
        router._idx["v"] = None
        router._idle.clear()
        router.busy_checks[:] = []
        self.fast, self.big = self.reg.get("fast"), self.reg.get("big")
        self.stray = []

    def tearDown(self):
        for p in (self.fast, self.big):
            p.stop()
        for s in self.stray:
            s.terminate()
            s.wait()
        registry._default["r"] = None
        router.busy_checks[:] = []
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, stem, code=None, **v):
        with open(os.path.join(self.user, stem + ".yaml"), "w") as f:
            f.write(textwrap.dedent(YAML % dict(v, py=sys.executable, fixture=FIXTURE)))
        if code:
            with open(os.path.join(self.user, stem + ".py"), "w") as f:
                f.write(textwrap.dedent(code))

    def start_stray(self, port):
        """An engine somebody else started, listening where an engine looks."""
        p = subprocess.Popen([sys.executable, FIXTURE, str(port)], stdin=subprocess.DEVNULL)
        self.stray.append(p)
        for _ in range(50):
            if enginebase.port_open(port):
                return
            time.sleep(0.1)
        self.fail("stray server didn't start")


class Resolving(Env):
    def test_names_go_to_the_engine_that_serves_them(self):
        self.fast.ensure("m1", lambda t: None)
        self.assertEqual(router.resolve("fast/m1")[0].id, "fast")
        self.assertEqual(router.resolve("fast/m1")[1], "m1")
        # an engine's name for a model that is not the default's also works for an app that uses it
        self.big.ensure("m1", lambda t: None)
        router._idx["v"] = None
        self.assertEqual(router.resolve("big/m1")[0].id, "big")
        # anything unknown goes to the default (the first engine that isn't for large models), unchanged
        p, mid = router.resolve("some-embedding-model")
        self.assertEqual((p.id, mid), ("fast", "some-embedding-model"))
        self.assertFalse(router.known("some-embedding-model"))



class Progress(Env):



    def test_what_shoggoth_started_goes_when_shoggoth_quits_and_what_you_started_stays(self):
        self.start_stray(B + 4)                                                   # yours, on the fast engine's ports
        router.activate("fast/m2", lambda x: None)                                # a name the stray doesn't serve, so Shoggoth starts its own
        self.assertTrue(enginebase.port_open(B + 0))                                # Shoggoth's own, on the first free port
        stopped = router.stop_started()
        self.assertEqual(stopped, ["fast"])
        self.assertFalse(enginebase.port_open(B + 0))
        self.assertTrue(enginebase.port_open(B + 4))                                # what you started is still there


class Arbiter(Env):
    def test_a_big_model_frees_the_fast_engine_and_back(self):
        log = []
        router.activate("fast/m1", log.append)
        self.assertTrue(self.fast.is_running())
        ep = router.activate("big/m1", log.append)                 # exclusive: Fast shares its memory group, so it is stopped first
        self.assertFalse(self.fast.is_running())
        self.assertTrue(self.big.is_running())
        self.assertEqual(ep["engine"], "big")
        self.assertTrue(any("stopping Fast" in t for t in log), log)
        router.activate("fast/m1", log.append)                     # and Big is stopped for Fast
        self.assertTrue(self.fast.is_running())
        self.assertFalse(self.big.is_running())


    def test_an_engine_that_is_answering_is_not_stopped(self):
        router.activate("fast/m1")
        router.busy_checks.append(lambda pid: pid == "fast")
        with self.assertRaises(enginebase.EngineError) as cm:
            router.activate("big/m1")
        self.assertIn("answering right now", str(cm.exception))
        self.assertTrue(self.fast.is_running())
        self.assertFalse(self.big.is_running())





class Idle(Env):
    CODE = """
        import enginebase

        class Engine(enginebase.GenericEngine):
            def activity(self):
                return False, 7            # idle, and the output counter never moves
        """

    def setUp(self):
        super().setUp()
        self.add("quiet", code=self.CODE, id="quiet", name="Quiet", tier="large", ports="%d-%d" % (B + 10, B + 14), exclusive="true", idle=1)
        self.reg = registry.Registry(bundled=os.path.join(self.tmp, "none"), user=self.user).load()
        self.assertEqual(self.reg.errors, [])
        for pid in ("fast", "big", "quiet"):
            self.reg.approve(pid)
        registry._default["r"] = self.reg
        self.reg = registry.Registry(bundled=os.path.join(self.tmp, "none"), user=self.user).load()
        registry._default["r"] = self.reg
        self.quiet = self.reg.get("quiet")
        self.fast, self.big = self.reg.get("fast"), self.reg.get("big")

    def tearDown(self):
        self.quiet.stop()
        super().tearDown()

    def test_what_shoggoth_started_is_stopped_once_idle_and_only_then(self):
        router.activate("quiet/m1")
        self.assertTrue(self.quiet.is_running())
        t0 = time.time()
        self.assertEqual(router.idle_tick(t0)["quiet"], "busy")        # first look: the counter is new, the clock starts
        self.assertEqual(router.idle_tick(t0 + 30)["quiet"], "idle")
        self.assertEqual(router.idle_tick(t0 + 61)["quiet"], "stopped")
        self.assertFalse(self.quiet.is_running())



    def test_nothing_of_yours_is_ever_idle_stopped(self):
        self.start_stray(B + 11)
        self.assertEqual(router.idle_tick(time.time() + 9999), {})




class GatewayRouting(Env):
    def test_a_request_for_another_engines_model_goes_there(self):
        body = json.dumps({"model": "big/m1", "messages": []}).encode()
        r = gateway._plan("/v1/chat/completions", body)
        self.assertIsNone(r["error"])
        self.assertEqual((r["host"], r["port"] // 5), ("127.0.0.1", (B + 5) // 5))
        self.assertEqual(r["path"], "/v1/chat/completions")
        self.assertEqual(json.loads(r["body"])["model"], "m1")             # rewritten to the engine's own name
        self.assertTrue(self.big.is_running())


    def test_nothing_running_is_a_plain_error_not_a_guess(self):
        self.fast.stop()
        err = gateway._plan("/v1/embeddings", json.dumps({"model": "x"}).encode())["error"]
        self.assertIn("Fast", err)



    def test_an_apps_request_in_flight_keeps_its_engine_from_being_stopped(self):
        self.big.ensure("m1", lambda t: None)
        router._idx["v"] = None
        router.busy_checks.append(gateway._engine_busy)
        r = gateway.REC.start("app", "gateway", "POST", "/v1/chat/completions", "big/m1", True, "127.0.0.1")
        r.update(sent=True, state="answering")
        try:
            with self.assertRaises(enginebase.EngineError) as e:
                router.activate("fast/m1")
            self.assertIn("answering", str(e.exception))
            self.assertTrue(self.big.is_running())
            r["state"] = "done"
            router.activate("fast/m1")                                    # finished: now it gives way
            self.assertFalse(self.big.is_running())
        finally:
            r["state"] = "done"





if __name__ == "__main__":
    unittest.main()
