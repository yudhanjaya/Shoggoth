"""The save_skill Pi extension (shoggoth/pi/shoggoth-skillsmith.js): validation, the always-ask dialog, and what it writes.
The checks are in tests/ui/skillsmith.test.mjs and run under node; skipped where node is missing."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class Skillsmith(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is needed")
    def test_save_skill(self):
        r = subprocess.run(["node", os.path.join(HERE, "ui", "skillsmith.test.mjs")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)



if __name__ == "__main__":
    unittest.main()
