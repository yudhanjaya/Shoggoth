"""Every chat gets Pi's tools: an old tool-less plain chat becomes a home-folder chat that asks first. Run: python3 -m unittest discover tests"""
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402
import lightpanda  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
import uiauth  # noqa: E402


class ChatTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR")}
        os.environ["SHOGGOTH_DATA_DIR"], os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "config")

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)


    def test_a_home_chat_starts_pi_with_its_tools(self):
        t = agent.create("")
        seen = {}

        class Proc:
            stdin, stdout, stderr = io.BytesIO(), io.BytesIO(), io.BytesIO()

            def poll(self):
                return None

        def popen(args, **kw):
            seen["args"] = args
            return Proc()

        orig = agent.find_pi, agent.subprocess.Popen, agent._sync_packages
        agent.find_pi, agent.subprocess.Popen, agent._sync_packages = (lambda: (["pi"], "test")), popen, (lambda: None)
        try:
            agent.Session(t).start()
        finally:
            agent.find_pi, agent.subprocess.Popen, agent._sync_packages = orig
        self.assertNotIn("--no-builtin-tools", seen["args"])
        self.assertIn("--skill", seen["args"])
        self.assertIn("home folder", seen["args"][seen["args"].index("--append-system-prompt") + 1])





if __name__ == "__main__":
    unittest.main()
