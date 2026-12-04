"""The page's model list, downloads, delete and per-model options (downloads.py), with library, hf and llama.cpp stood in for.
Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import downloads  # noqa: E402
import hf  # noqa: E402
import llamacpp  # noqa: E402

REC = [{"id": "Tiny-4B", "also": [], "title": "Tiny 4B", "size_gb": 2.5, "vision": False,
        "download": {"checkpoint": "acme/Tiny-4B-GGUF:Q4_K_M", "mmproj": "", "recipe": "llamacpp"}},
       {"id": "Big-30B", "also": [], "title": "Big 30B", "size_gb": 18.0, "vision": True,
        "download": {"checkpoint": "acme/Big-30B-GGUF:Big-30B-Q4_K_M.gguf", "mmproj": "", "recipe": "llamacpp"}}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"SHOGGOTH_DATA_DIR": os.path.join(self.tmp, "data"),
                                                "SHOGGOTH_CONFIG_DIR": os.path.join(self.tmp, "cfg")})
        self.env.start()
        self.patches = [mock.patch("downloads.recs.models", return_value={"recommended": REC}),
                        mock.patch("downloads.library.root", return_value=""),
                        mock.patch("downloads.library.reload_engine", return_value=(True, "")),
                        mock.patch("downloads.llamacpp.running", return_value=False),
                        mock.patch("downloads.llamacpp.loaded_ids", return_value=[])]
        for p in self.patches:
            p.start()
        downloads._jobs.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def file(self, *parts, n=1000):
        p = os.path.join(downloads.dest_dir(), *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x" * n)
        return p




class Pulling(Base):




    def test_the_download_lands_in_shoggoths_models_folder_then_llamacpp_reads_it(self):
        calls = {}
        def fake(repo, what, dest, progress=None, cancel=None, mmproj=False):
            calls.update(repo=repo, what=what, dest=dest)
            progress(50, 100)
            progress(100, 100)
        with mock.patch("downloads.hf.download", side_effect=fake):
            downloads.pull({"model_name": "Tiny-4B-Q8_0", "checkpoint": "acme/Tiny-4B-GGUF:Q8_0"})
            for _ in range(50):
                if downloads.jobs()[0]["status"] != "downloading":
                    break
                time.sleep(0.02)
        self.assertEqual(calls["dest"], os.path.join(os.environ["SHOGGOTH_DATA_DIR"], "models"))
        j = downloads.jobs()[0]
        self.assertEqual((j["status"], j["percent"]), ("completed", 100))
        downloads.library.reload_engine.assert_called()

    def test_a_failed_download_says_why(self):
        with mock.patch("downloads.hf.download", side_effect=hf.HFError("Hugging Face said no.")):
            downloads.pull({"model_name": "Tiny-4B"})
            time.sleep(0.1)
        j = downloads.jobs()[0]
        self.assertEqual((j["status"], j["error"]), ("error", "Hugging Face said no."))



class Deleting(Base):

    def test_a_model_in_someone_elses_folder_is_never_deleted(self):
        other = os.path.join(self.tmp, "mine", "Mine.gguf")
        os.makedirs(os.path.dirname(other))
        open(other, "w").close()
        with self.assertRaisesRegex(ValueError, "only reads"):
            downloads.delete("Mine", [{"ref": "Mine", "files": [other], "folder": os.path.dirname(other)}])
        self.assertTrue(os.path.exists(other))

    def test_a_link_into_shoggoths_folder_does_not_count_as_shoggoths(self):
        real = os.path.join(self.tmp, "mine", "Real.gguf")
        os.makedirs(os.path.dirname(real))
        open(real, "w").close()
        link = os.path.join(downloads.dest_dir(), "Real.gguf")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(real, link)
        with self.assertRaises(ValueError):
            downloads.delete("Real", [{"ref": "Real", "files": [link]}])
        self.assertTrue(os.path.exists(real))





if __name__ == "__main__":
    unittest.main()
