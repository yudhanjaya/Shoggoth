"""Engines Shoggoth runs: the file is checked, files that are wrong are skipped and explained, and an engine can be added with one YAML
file alone.

Run from the repository root:  python3 -m unittest discover tests
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import llamacpp  # noqa: E402
import enginebase  # noqa: E402
import engines  # noqa: E402
import enginecheck  # noqa: E402
import registry  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "openai_server.py")
GOOD = {"id": "demo", "name": "Demo", "api_version": 1, "run": {"mode": "managed", "start": ["{bin}", "--port", "{port}"], "ready": {"path": "/health"}},
        "endpoint": {"base_url": "http://127.0.0.1:{port}/v1"}}


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        self.user = os.path.join(self.tmp, "data", "engines.d")
        os.makedirs(self.user)

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, name, yaml_text, code=None):
        f = os.path.join(self.user, name + ".yaml")
        with open(f, "w") as fh:
            fh.write(textwrap.dedent(yaml_text))
        if code:
            with open(os.path.join(self.user, name + ".py"), "w") as fh:
                fh.write(textwrap.dedent(code))
        return f

    def registry(self):
        return registry.Registry(bundled=engines.BUNDLED, user=self.user).load()






class Loading(Env):
    def test_only_the_engine_shoggoth_runs_itself_is_started_from_the_shipped_files(self):
        r = self.registry()
        self.assertEqual(sorted(p.id for p in r.all()), ["llamacpp"])
        self.assertEqual(r.errors, [])
        self.assertNotIn("my-engine", r.engines)          # the template starts with _ and is never loaded
        self.assertNotIn("llama-server", r.engines)       # a shipped run: section is a recipe, never run as it is
        self.assertIn("llama-server", [d["id"] for d in engines.presets()])     # ... and still a server you can connect

    def test_your_copy_of_a_recipe_runs_once_allowed_and_replaces_the_shipped_one(self):
        enginecheck.new("llama-server", where=self.user, example="llama-server")
        r = self.registry()
        p = r.get("llama-server")
        self.assertIsNotNone(p, r.errors)
        self.assertFalse(p.trusted)
        self.assertFalse(p.approved)

    def test_no_file_of_yours_takes_the_id_of_the_engine_shoggoth_runs(self):
        self.add("llamacpp", "id: llamacpp\nname: Mine\n")
        r = self.registry()
        self.assertTrue(r.get("llamacpp").trusted)
        self.assertTrue(any("Shoggoth runs itself" in e["error"] for e in r.errors), r.errors)

    def test_engine_code_written_for_5_0_beta_still_loads(self):
        self.add("old", """
            id: old
            name: Old
            run: {mode: service}
            endpoint: {base_url: "http://127.0.0.1:18999/v1"}
            """, code="""
            import provbase
            class Provider(provbase.GenericProvider):
                def ref(self, model_id):
                    return "old:" + model_id
            """)
        r = self.registry()
        p = r.get("old")
        self.assertIsNotNone(p, r.errors)
        self.assertEqual(p.ref("m"), "old:m")
        self.assertIn("run its own Python code inside Shoggoth", r.consent(p)["will"])






class YamlOnlyEngine(Env):
    """The promise of the design: drop one YAML file in, and Shoggoth can start the engine and use its models."""
    PORTS = "18970-18979"

    def add_demo(self, **over):
        y = """
            id: demo-openai
            name: Demo OpenAI-style server
            summary: A test engine that is only a YAML file.
            api_version: 1
            detect:
              binaries: [%s]
              ports: %s
              health: {path: /health}
            run:
              mode: managed
              start: ["{bin}", "%s", "{port}"]
              ready: {path: /health, timeout: 20}
              stop_grace_secs: 5
              port_range: %s
            endpoint:
              base_url: "http://127.0.0.1:{port}/v1"
              models: {path: /v1/models, id: "$.data[*].id", context: "$.data[*].meta.n_ctx"}
            models: {formats: [gguf]}
            memory: {group: gpu, exclusive: true}
            """ % (sys.executable, self.PORTS, FIXTURE, self.PORTS)
        return self.add("demo-openai", y)

    def test_needs_approval_before_it_runs_a_program(self):
        self.add_demo()
        r = self.registry()
        p = r.get("demo-openai")
        self.assertFalse(p.trusted)
        self.assertFalse(p.approved)
        c = r.consent(p)
        self.assertIsNotNone(c)
        self.assertTrue(any("start a program" in w for w in c["will"]))
        with self.assertRaises(enginebase.EngineError):
            p.ensure("m1", lambda t: None)

    def test_start_use_and_stop(self):
        self.add_demo()
        r = self.registry()
        p = r.get("demo-openai")
        r.approve("demo-openai")
        self.assertTrue(p.approved)
        self.assertEqual(p.models(), [])                               # nothing running yet
        msgs = []
        ep = p.ensure("m1", msgs.append)
        try:
            self.assertEqual(ep["model"], "m1")
            self.assertEqual(ep["ctx"], 4096)
            self.assertTrue(ep["base_url"].startswith("http://127.0.0.1:1897"))
            self.assertEqual([m["owner"] for m in p.models()], ["shoggoth"])
            self.assertTrue(p.status()["installed"])
            self.assertTrue(msgs)
            # asking again reuses what is running
            self.assertEqual(p.ensure("m1", lambda t: None)["base_url"], ep["base_url"])
        finally:
            ok, msg = p.stop()
        self.assertTrue(ok, msg)
        self.assertEqual(p.models(), [])




    def test_a_model_name_that_looks_like_an_option_is_never_handed_to_a_program(self):
        yml = """
            id: files
            name: Files
            api_version: 1
            detect: {binaries: [%s], ports: 18975-18976, health: {path: /health}}
            run: {mode: managed, start: ["{bin}", "%s", "{port}", "{model_file}"], ready: {path: /health}, port_range: 18975-18976}
            endpoint: {base_url: "http://127.0.0.1:{port}/v1"}
            models: {formats: [gguf], serve: file}
            """ % (sys.executable, FIXTURE)
        self.add("files", yml)
        r = self.registry()
        r.approve("files")
        p = r.get("files")
        self.assertIsNone(p.model_id({"stem": "--evil", "files": ["/m/--evil.gguf"], "complete": True}))
        self.assertEqual(p.model_id({"stem": "fine", "files": ["/m/fine.gguf"], "complete": True}), "fine")
        with self.assertRaises(enginebase.EngineError) as cm:
            p.ensure("--evil", lambda t: None)
        self.assertIn("dash", str(cm.exception))
        self.assertFalse(enginebase.port_open(18975))                      # nothing was started

    def test_approval_is_tied_to_the_files(self):
        f = self.add_demo()
        r = self.registry()
        r.approve("demo-openai")
        self.assertTrue(self.registry().get("demo-openai").approved)       # remembered
        with open(f, "a") as fh:
            fh.write("\n# changed\n")
        self.assertFalse(self.registry().get("demo-openai").approved)      # a changed file asks again
        r = self.registry()
        r.approve("demo-openai")
        os.makedirs(os.path.join(self.user, "demo-openai"))
        with open(os.path.join(self.user, "demo-openai", "helper.sh"), "w") as fh:
            fh.write("echo hi\n")
        self.assertFalse(self.registry().get("demo-openai").approved)      # so does a new file in its folder

    def test_an_engine_that_started_elsewhere_is_never_stopped(self):
        import subprocess
        self.add_demo()
        r = self.registry()
        p = r.get("demo-openai")
        theirs = subprocess.Popen([sys.executable, FIXTURE, "18971"], stdin=subprocess.DEVNULL)
        try:
            for _ in range(40):
                if enginebase.port_open(18971):
                    break
                time.sleep(0.1)
            self.assertEqual([m["owner"] for m in p.models()], ["yours"])
            ok, msg = p.stop()
            self.assertFalse(ok)
            self.assertTrue(enginebase.port_open(18971))                    # still running
        finally:
            theirs.terminate()
            theirs.wait()









class Sdk(Env):
    """What someone writing an engine uses: the checker, the template and the llama-server recipe."""
    GOOD_YAML = """
        id: mine
        name: Mine
        tier: small-medium
        api_version: 1
        detect: {binaries: [%s], ports: 18980-18981, health: {path: /health}}
        run: {mode: managed, start: ["{bin}", serve, "--port", "{port}"], ready: {path: /health}, port_range: 18980-18981}
        endpoint: {base_url: "http://127.0.0.1:{port}/v1"}
        models: {formats: [gguf]}
        memory: {group: gpu, exclusive: true}
        """ % sys.executable

    def levels(self, rep):
        return [(i["level"], i["text"]) for i in rep["items"]]








    def test_the_shipped_recipe_is_a_working_engine_file(self):
        f = enginecheck.new("llama-server", where=self.user, example="llama-server")
        rep = enginecheck.check(f)
        self.assertTrue(rep["ok"], self.levels(rep))
        self.assertFalse([1 for lv, _ in self.levels(rep) if lv == "warn"], self.levels(rep))        # the example sets an example
        with self.assertRaises(ValueError):
            enginecheck.new("x-y", where=self.user, example="nothing")





if __name__ == "__main__":
    unittest.main()
