"""llamatune: measuring with llama-bench (a fake one that prints fixture JSON), and keeping the winning flags in presets.ini."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import llamacpp  # noqa: E402
import llamatune  # noqa: E402
import tuning  # noqa: E402

FIXTURE = [
    {"n_prompt": 512, "n_gen": 0, "avg_ts": 42206.3, "stddev_ts": 7689.5, "samples_ts": [36768.9, 47643.6]},
    {"n_prompt": 0, "n_gen": 64, "avg_ts": 663.4, "stddev_ts": 16.0, "samples_ts": [652.1, 674.8]},
]


class Job:
    def __init__(self):
        self.log = []
        self.stop = False

    def update(self, **kw):
        self.log.append(kw)

    def cancelled(self):
        return self.stop


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "FAKE_BENCH_LOG", "FAKE_BENCH_FAIL")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")
        os.environ["FAKE_BENCH_LOG"] = os.path.join(self.tmp, "calls.log")
        os.environ.pop("FAKE_BENCH_FAIL", None)
        d = os.path.join(llamacpp.root(), "b100", "cpu")
        os.makedirs(d)
        open(os.path.join(d, "llama-server"), "w").close()
        shutil.copy(os.path.join(HERE, "fixtures", "fake-llama-bench"), os.path.join(d, "llama-bench"))
        os.chmod(os.path.join(d, "llama-bench"), 0o755)
        self.gguf = os.path.join(self.tmp, "m.gguf")
        open(self.gguf, "w").close()
        llamacpp.write_presets({"m": {"model": self.gguf, "ctx-size": 8192}}, llamacpp.DEFAULTS)

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def calls(self):
        try:
            return open(os.environ["FAKE_BENCH_LOG"]).read().splitlines()
        except OSError:
            return []






class Bench(Env):

    def test_a_failing_bench_is_a_plain_error(self):
        os.environ["FAKE_BENCH_FAIL"] = "-ub"
        with self.assertRaises(RuntimeError) as cm:
            llamatune.bench(self.gguf, {"ubatch-size": 256}, 2)
        self.assertIn("cannot run that", str(cm.exception))





class Run(Env):
    def test_a_win_is_written_to_presets_and_can_be_undone(self):
        before = llamacpp.read_presets()
        job = Job()
        res = llamatune.run("m", {"use": "chat"}, job, [], [], 8, env={"llama": "b100"})
        self.assertEqual(res["outcome"], "improved")
        self.assertEqual(res["engine"], "llamacpp")
        self.assertEqual(res["change"], "micro-batch 1024")
        self.assertEqual(res["flags"], {"ubatch-size": 1024})
        self.assertGreater(res["gain_pct"], 3)
        pres = llamacpp.read_presets()
        self.assertEqual(pres["m"]["ubatch-size"], "1024")
        self.assertEqual(pres["m"]["model"], self.gguf)               # the rest of the section is kept
        self.assertEqual(pres["*"], before["*"])                      # and so are the defaults
        self.assertEqual(llamatune.results()["m"]["env"], {"llama": "b100"})
        self.assertEqual(tuning.tuning_for("m")["can_undo"], True)

        ok, msg = llamatune.rollback("m")
        self.assertTrue(ok, msg)
        self.assertEqual(llamacpp.read_presets(), before)
        self.assertFalse(llamatune.results()["m"]["applied"])
        self.assertFalse(llamatune.rollback("m")[0])



    def test_cancelled_changes_nothing(self):
        job = Job()
        job.stop = True
        before = llamacpp.read_presets()
        with self.assertRaises(llamatune.Cancelled):
            llamatune.run("m", {}, job, [], [], 8)
        self.assertEqual(llamacpp.read_presets(), before)
        self.assertEqual(llamatune.results(), {})





if __name__ == "__main__":
    unittest.main()
