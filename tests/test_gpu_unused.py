"""A computer with a graphics card must not be left on the processor-only llama.cpp build.

People who came from Shoggoth 4 never saw the first-run screen, so they kept the processor-only build that comes in the AppImage,
and updating it fetched the processor-only build again. These tests cover the build an update fetches, the check that notices a
graphics card going unused, and the fix that switches llama.cpp over.
Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import llamacpp  # noqa: E402
import store  # noqa: E402
import updates  # noqa: E402
import util  # noqa: E402


class _Now:
    """threading.Thread that runs its target at start(), so a background update finishes inside the test."""
    def __init__(self, target=None, daemon=None, **kw):
        self.target = target

    def start(self):
        self.target()


class GpuCard(unittest.TestCase):
    """A scratch data folder, an AppImage that carries the processor-only build, and an NVIDIA card on a new driver."""
    rec = "cuda13"          # what backend_order says this computer should run

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "data"))
        os.makedirs(os.path.join(self.d, "config"))
        self._build(os.path.join(self.d, "bundled"), "b12977", "cpu")
        patches = [mock.patch.object(llamacpp, "root", lambda: os.path.join(self.d, "mine")),
                   mock.patch.object(llamacpp, "bundled_root", lambda: os.path.join(self.d, "bundled")),
                   mock.patch.object(llamacpp, "candidates", self._candidates),
                   mock.patch.object(llamacpp.threading, "Thread", _Now),
                   mock.patch.dict(os.environ, {"SHOGGOTH_DATA_DIR": os.path.join(self.d, "data"),
                                                  "SHOGGOTH_CONFIG_DIR": os.path.join(self.d, "config")})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        util.invalidate()
        self.addCleanup(util.invalidate)
        assert store._path().startswith(self.d), store._path()    # never the real settings file
        llamacpp.UPD.update(state="idle", error=None)
        self.installed = []
        self.sees = {"cuda13": True, "vulkan": True}

    def _candidates(self):
        return ["cpu"] if self.rec == "cpu" else [self.rec, "vulkan", "cpu"]

    @staticmethod
    def _build(root, tag, backend):
        d = os.path.join(root, tag, backend)
        os.makedirs(d)
        open(os.path.join(d, "llama-server"), "w").close()

    def settings(self, **llama):
        s = store.load()
        s.update(setup_done=True, mode="lemonade")             # what a Shoggoth 4 settings file says
        if llama:
            s["llamacpp"] = dict(s.get("llamacpp") or {}, **llama)
        store.save(s)
        return store.load()

    def fake_install(self, backend, release=None, cancel=None):
        self.installed.append(backend)
        self._build(os.path.join(self.d, "mine"), "b13000", backend)
        llamacpp.UPD["state"] = "done"
        return next(b for b in llamacpp.builds() if b["backend"] == backend and not b["bundled"])

    def update(self, backend=None, **kw):
        with mock.patch.object(llamacpp, "install", self.fake_install), \
             mock.patch.object(llamacpp, "sees_gpu", lambda b: self.sees.get(b["backend"], True)):
            return llamacpp.start_update(backend, **kw)


class WhatAnUpdateFetches(GpuCard):
    def test_bundled_processor_build_updates_to_the_card_build(self):
        self.settings()
        self.update()
        self.assertEqual(self.installed, ["cuda13"])
        self.assertEqual(store.load()["llamacpp"]["backend"], "cuda13")

    def test_processor_choice_an_old_update_saved_is_not_kept(self):
        self.settings(backend="cpu", tag="")                   # 5.0's update wrote this without anyone asking for it
        self.update()
        self.assertEqual(self.installed, ["cuda13"])

    def test_processor_the_person_chose_is_kept(self):
        self.settings(backend="cpu", keep_cpu=True)
        self.update()
        self.assertEqual(self.installed, ["cpu"])

    def test_no_card_gets_the_processor_build(self):
        self.rec = "cpu"
        self.settings()
        self.update()
        self.assertEqual(self.installed, ["cpu"])

    def test_card_builds_that_see_nothing_fall_back_and_stop_asking(self):
        self.sees = {"cuda13": False, "vulkan": False}
        self.settings()
        self.update()
        self.assertEqual(self.installed, ["cuda13", "vulkan", "cpu"])
        cfg = store.load()["llamacpp"]
        self.assertEqual(cfg["backend"], "cpu")
        self.assertTrue(cfg["keep_cpu"])                       # or the offer would come back after every fix
        self.assertFalse(llamacpp.gpu_unused())
        self.assertIn("processor", llamacpp.UPD["note"])

    def test_update_everything_fetches_the_card_build(self):
        self.settings()
        rel = {"tag_name": "b13000", "assets": [{"name": "x"}]}
        with mock.patch.object(llamacpp, "latest", lambda: rel), \
             mock.patch.object(llamacpp, "install", self.fake_install), \
             mock.patch.object(llamacpp, "sees_gpu", lambda b: True), \
             mock.patch.object(updates, "check", lambda v: {"update_available": False}), \
             mock.patch.object(updates.piup, "check", lambda s: {"update_available": False, "current": "1", "latest": "1"}), \
             mock.patch.object(updates.lightpanda, "status", lambda: {"installed": False}):
            updates._run_all("5.0.1", "builtin")
        self.assertEqual(self.installed, ["cuda13"])

    def test_update_everything_moves_a_downloaded_processor_build_onto_the_card(self):
        self._build(os.path.join(self.d, "mine"), "b13000", "cpu")
        self.settings(backend="cpu")
        rel = {"tag_name": "b13000", "assets": [{"name": "x"}]}
        with mock.patch.object(llamacpp, "latest", lambda: rel), \
             mock.patch.object(llamacpp, "install", self.fake_install), \
             mock.patch.object(llamacpp, "sees_gpu", lambda b: True), \
             mock.patch.object(updates, "check", lambda v: {"update_available": False}), \
             mock.patch.object(updates.piup, "check", lambda s: {"update_available": False, "current": "1", "latest": "1"}), \
             mock.patch.object(updates.lightpanda, "status", lambda: {"installed": False}):
            updates._run_all("5.0.1", "builtin")
        self.assertEqual(self.installed, ["cuda13"])


class NoticingTheCard(GpuCard):
    def test_bundled_processor_build_with_a_card_is_noticed(self):
        self.assertTrue(llamacpp.gpu_unused(self.settings()))
        self.assertTrue(llamacpp.summary(self.settings())["gpu_unused"])

    def test_downloaded_processor_build_with_a_card_is_noticed(self):
        self._build(os.path.join(self.d, "mine"), "b13000", "cpu")
        self.assertTrue(llamacpp.gpu_unused(self.settings(backend="cpu")))

    def test_quiet_without_a_card(self):
        self.rec = "cpu"
        self.assertFalse(llamacpp.gpu_unused(self.settings()))

    def test_quiet_when_the_person_keeps_the_processor(self):
        self.assertFalse(llamacpp.gpu_unused(self.settings(keep_cpu=True)))

    def test_quiet_on_a_card_build(self):
        self._build(os.path.join(self.d, "mine"), "b13000", "cuda13")
        self.assertFalse(llamacpp.gpu_unused(self.settings(backend="cuda13")))


class TheFix(GpuCard):
    def test_fix_runs_the_update_and_restarts_once_it_is_in(self):
        self.settings(backend="cpu", tag="b12977")
        with mock.patch.object(llamacpp, "install", self.fake_install), \
             mock.patch.object(llamacpp, "sees_gpu", lambda b: True), \
             mock.patch.object(llamacpp, "running", lambda: True), \
             mock.patch.object(llamacpp, "restart") as restart:
            self.assertTrue(llamacpp.fix_gpu())
        self.assertEqual(self.installed, ["cuda13"])
        cfg = store.load()["llamacpp"]
        self.assertEqual((cfg["backend"], cfg["tag"]), ("cuda13", ""))
        restart.assert_called_once()
        self.assertEqual(llamacpp.UPD["state"], "done")
        self.assertTrue(llamacpp.UPD["restarted"])
        self.assertFalse(llamacpp.gpu_unused())


if __name__ == "__main__":
    unittest.main()
