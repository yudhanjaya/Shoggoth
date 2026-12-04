"""Settings: saved by several threads at once (none may undo another's change), and usable where the home folder can't be written.
Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import store  # noqa: E402


class Merging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = os.environ.get("SHOGGOTH_CONFIG_DIR")
        os.environ["SHOGGOTH_CONFIG_DIR"] = self.tmp

    def tearDown(self):
        os.environ.pop("SHOGGOTH_CONFIG_DIR", None) if self._old is None else os.environ.__setitem__("SHOGGOTH_CONFIG_DIR", self._old)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_two_writers_that_changed_different_settings_both_keep_their_change(self):
        a, b = store.load(), store.load()                     # both read the file before either saved
        a["gateway"]["port"] = 14000
        b["chat"]["ctx"] = 65536
        store.save(a)
        store.save(b)
        now = store.load()
        self.assertEqual(now["gateway"]["port"], 14000)
        self.assertEqual(now["chat"]["ctx"], 65536)
        self.assertEqual(b["gateway"]["port"], 14000)         # and the one who saved last carries on with the merged result



    def test_many_threads_changing_their_own_setting_lose_nothing(self):
        def work(i):
            for _ in range(5):
                s = store.load()
                s["engines"].setdefault("p%d" % i, {})["n"] = s["engines"].get("p%d" % i, {}).get("n", 0) + 1
                store.save(s)
        ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual([store.load()["engines"]["p%d" % i]["n"] for i in range(8)], [5] * 8)

    def test_a_saved_search_block_loses_its_keys_on_load(self):
        path = os.path.join(self.tmp, "settings.json")     # SHOGGOTH_CONFIG_DIR is used as it is, no folder added
        with open(path, "w") as f:
            json.dump({"search": {"enabled": True, "provider": "brave", "brave_key": "k1", "tavily_key": "k2", "email": "a@b.c"}}, f)
        self.assertEqual(store.load()["search"], {"enabled": True, "email": "a@b.c", "ask": True})
        store.save(store.load())                              # and the next save leaves the file without them too
        with open(path, encoding="utf8") as f:
            self.assertEqual(json.load(f)["search"], {"enabled": True, "email": "a@b.c", "ask": True})






class Shipping(unittest.TestCase):
    def test_every_module_is_readable_by_other_users(self):
        # The catalog runs the AppImage as another user; a 0600 module crashed it on import.
        root = os.path.join(HERE, "..", "shoggoth")
        bad = [f for f in os.listdir(root) if f.endswith(".py") and not os.stat(os.path.join(root, f)).st_mode & 0o004]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
