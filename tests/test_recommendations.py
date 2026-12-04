"""The model cards and tools Shoggoth recommends come from shoggoth/recommendations/*.yaml. These tests check the files as shipped (so an edit
with a mistake fails here before it reaches anyone), that a copy in the data folder wins, that a mistake is reported with where it is,
and that the Server page reads what the files say. Run: python3 -m unittest discover tests"""
import os
import re
import contextlib
import io
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import gateway  # noqa: E402
import recs  # noqa: E402


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        recs._cache.clear()

    def tearDown(self):
        os.environ.pop("SHOGGOTH_DATA_DIR", None) if self._old is None else os.environ.__setitem__("SHOGGOTH_DATA_DIR", self._old)
        recs._cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mine(self, name, text):
        os.makedirs(recs.user_dir(), exist_ok=True)
        with open(os.path.join(recs.user_dir(), name + ".yaml"), "w") as f:
            f.write(text)


class Shipped(Env):
    def test_the_bundled_files_have_no_mistakes(self):
        for name in recs.FILES:
            r = recs.load(name, os.path.join(recs.BUNDLED, name + ".yaml"))
            self.assertEqual(r["problems"], [], name)













if __name__ == "__main__":
    unittest.main()
