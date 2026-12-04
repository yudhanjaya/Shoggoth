"""The Large section of the Models page (its heading and the text above its cards) comes from the `large` block of models.yaml.
These tests check the shipped block, that a copy in the data folder replaces it, and that a mistake is reported without breaking
the rest. Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import recs  # noqa: E402

ONE_MODEL = """version: 1
recommended:
  - id: Tiny
    download: {checkpoint: "unsloth/Tiny-GGUF:Tiny-Q4_K_M.gguf"}
"""


class LargeNote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        recs._cache.clear()

    def tearDown(self):
        os.environ.pop("SHOGGOTH_DATA_DIR", None) if self._old is None else os.environ.__setitem__("SHOGGOTH_DATA_DIR", self._old)
        recs._cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mine(self, text):
        os.makedirs(recs.user_dir(), exist_ok=True)
        with open(os.path.join(recs.user_dir(), "models.yaml"), "w") as f:
            f.write(text)
        recs._cache.clear()

    def test_the_shipped_file_has_a_large_section(self):
        large = recs.models()["large"]
        self.assertTrue(large["title"].startswith("Large models"))
        self.assertGreaterEqual(len(large["parts"]), 3)
        links = [ln for p in large["parts"] for ln in p["links"]]
        self.assertGreaterEqual(len(links), 3)
        for ln in links:
            self.assertTrue(ln["url"].startswith("https://"), ln)

    def test_the_shipped_engines_are_linked(self):
        urls = {ln["url"] for p in recs.models()["large"]["parts"] for ln in p["links"]}
        for repo in ("Niko1221/Strata", "simplexai-labs/PolyStrata", "mw00/project-maya"):
            self.assertIn("https://github.com/" + repo, urls)

    def test_a_file_without_large_keeps_shoggoths(self):
        self.mine(ONE_MODEL)
        self.assertEqual(recs.models()["large"], recs.load("models", os.path.join(recs.BUNDLED, "models.yaml"))["data"]["large"])

    def test_a_large_of_yours_replaces_it(self):
        self.mine(ONE_MODEL + "large:\n  title: Big ones\n  parts:\n    - text: Use [Maya](https://example.com).\n")
        large = recs.models()["large"]
        self.assertEqual(large["title"], "Big ones")
        self.assertEqual(large["parts"], [{"text": "Use [Maya](https://example.com).", "links": []}])

    def test_a_bad_link_is_reported_and_skipped(self):
        self.mine(ONE_MODEL + "large:\n  parts:\n    - text: Hi\n      links:\n        - {label: Bad, url: \"ftp://x\"}\n        - {label: Good, url: \"https://x.org\"}\n")
        r = recs.get("models")
        self.assertTrue(any("must start with https://" in p for p in r["problems"]), r["problems"])
        self.assertEqual(r["data"]["large"]["parts"][0]["links"], [{"label": "Good", "url": "https://x.org"}])

    def test_a_large_that_is_not_a_group_is_reported(self):
        self.mine(ONE_MODEL + "large: nope\n")
        r = recs.get("models")
        self.assertTrue(any("large" in p and "group of settings" in p for p in r["problems"]), r["problems"])
        self.assertEqual(r["data"]["recommended"][0]["id"], "Tiny")


if __name__ == "__main__":
    unittest.main()
