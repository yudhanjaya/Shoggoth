"""Shoggoth's own update check finds the release's AppImage, and "update everything" covers Lightpanda too.
Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import lightpanda  # noqa: E402  (the page reader, updated like Pi)
import llamacpp as engine  # noqa: E402  (updates asks GitHub through llamacpp._get_json)
import piup  # noqa: E402
import updates  # noqa: E402


class Updater(unittest.TestCase):
    def release(self, name):
        return {"tag_name": "v4.0.1", "html_url": "page", "assets": [
            {"name": name, "browser_download_url": "url", "size": 5, "digest": "sha256:" + "a" * 64}]}

    def setUp(self):
        self._get = engine._get_json

    def tearDown(self):
        engine._get_json = self._get

    def test_a_release_named_shoggoth_is_found(self):
        engine._get_json = lambda url: self.release("Shoggoth-4.0.1-x86_64.AppImage")
        self.assertEqual(updates.latest_release("4.0.0")["name"], "Shoggoth-4.0.1-x86_64.AppImage")




if __name__ == "__main__":
    unittest.main()
