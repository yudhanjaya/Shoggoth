"""Per-folder trust: the approval mode a folder starts with and the commands always allowed there, keyed by the folder's real
path; dangerous programs are never remembered, and the list agrees with the approval gate's. Run: python3 -m unittest discover tests"""
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import folders  # noqa: E402


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = os.path.join(self.tmp, "data")
        self.a = os.path.join(self.tmp, "a")
        os.makedirs(self.a)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("SHOGGOTH_DATA_DIR", None)
        else:
            os.environ["SHOGGOTH_DATA_DIR"] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dangerous_programs_are_never_remembered(self):
        for key in ("rm -rf build", "sudo apt install x", "/usr/bin/sudo ls", "bash -c x", "curl http://x", "", "  ", "a" * 81, "pytest\nrm -rf ~"):
            self.assertEqual(folders.valid_key(key), "", key)
            self.assertFalse(folders.allow_add(self.a, key), key)
        self.assertEqual(folders.get(self.a)["allow"], [])


    def test_trust_belongs_to_the_real_folder_not_the_way_it_was_reached(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.a, link)
        folders.allow_add(link, "pytest")
        folders.remember_mode(self.a + "/", "edits")
        self.assertEqual(folders.get(self.a), dict(folders.get(link)))
        self.assertEqual((folders.get(self.a)["mode"], folders.get(self.a)["allow"]), ("edits", ["pytest"]))
        self.assertEqual(folders.get(os.path.join(self.tmp, "elsewhere"))["allow"], [], "another folder starts with nothing")






if __name__ == "__main__":
    unittest.main()
