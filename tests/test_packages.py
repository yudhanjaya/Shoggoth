"""S5: installing, updating and removing Pi packages from the page, with progress while it runs. The fake npm registry is the one
tests/test_pipkgs.py uses. Run: python3 -W ignore -m unittest discover tests"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import agent  # noqa: E402
import pipkgs  # noqa: E402
import piup  # noqa: E402
import server  # noqa: E402
import uiauth  # noqa: E402
from test_pipkgs import Registry, sri  # noqa: E402

IDLE = {"state": "idle", "name": None, "done": 0, "total": 0, "error": None}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_AUTH", "SHOGGOTH_TOKEN")}
        os.environ["SHOGGOTH_DATA_DIR"] = os.path.join(self.tmp, "data")
        os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "config")
        os.environ.pop("SHOGGOTH_AUTH", None)
        os.environ.pop("SHOGGOTH_TOKEN", None)
        self.reg = Registry()
        self._reg = piup.REGISTRY
        piup.REGISTRY = self.reg.base + "/"
        pipkgs.UPD.update(IDLE)
        self.entries = []

    def tearDown(self):
        pipkgs.UPD.update(IDLE)
        piup.REGISTRY = self._reg
        self.reg.close()
        for k, v in self._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, name, version, deps=None, **kw):
        integ = self.reg.add(name, version, deps=deps, **kw)
        if not any(e["name"] == name for e in self.entries):
            self.entries.append({"name": name, "version": version, "integrity": integ, "enabled": True, "notes": "Adds things."})
        return integ

    def entry(self, name, version, enabled=True, notes="Adds things.", integrity=None):
        if integrity is None:
            _, data, over = self.reg.pkgs[name][version]
            integrity = over or sri(data)
        return {"name": name, "version": version, "integrity": integrity, "enabled": enabled, "notes": notes}

    def wait(self, pred, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if pred():
                return True
            time.sleep(0.02)
        return False


class Installing(Base):
    def test_a_package_and_its_dependencies_are_installed_in_a_thread_with_progress(self):
        self.add("app", "1.0.0", deps={"left": "^1.0.0", "right": "^2.0.0"})
        self.add("left", "1.2.0")
        self.add("right", "2.0.0")
        gate, done = threading.Event(), threading.Event()

        def slow_meta(name, version):
            gate.wait(10)
            return real_meta(name, version)
        real_meta = pipkgs._meta
        with mock.patch.object(pipkgs, "_meta", slow_meta):
            self.assertTrue(pipkgs.start_install("app", "1.0.0", accept_risk=True, entries=self.entries, on_done=done.set))
            self.assertEqual(pipkgs.UPD["state"], "installing")
            self.assertEqual((pipkgs.UPD["name"], pipkgs.UPD["done"], pipkgs.UPD["total"]), ("app", 0, 1))
            self.assertEqual(pipkgs.installed(), [])
            gate.set()
            self.assertTrue(done.wait(15), "the install never finished")
        self.assertTrue(self.wait(lambda: pipkgs.UPD["state"] == "done"))
        self.assertEqual(pipkgs.UPD["done"], pipkgs.UPD["total"])
        self.assertEqual(pipkgs.UPD["total"], 3)                       # app, left, right
        self.assertEqual([(p["name"], p["version"]) for p in pipkgs.installed()], [("app", "1.0.0")])

    def test_an_install_without_accepting_the_risk_is_refused_at_once(self):
        self.reg.add("loose", "1.0.0")
        for accept in (False, None, "yes"):
            with self.assertRaises(RuntimeError) as c:
                pipkgs.start_install("loose", None, accept_risk=accept, entries=self.entries)
            self.assertIn("risk", str(c.exception))
        self.assertEqual(pipkgs.UPD["state"], "idle")
        self.assertEqual(pipkgs.installed(), [])









if __name__ == "__main__":
    unittest.main()
