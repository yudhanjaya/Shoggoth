"""Version order for updates: a beta sorts below its release, so a beta install is still offered the release.
Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import updates as engine  # noqa: E402  (vkey lives in updates now)


class VersionOrder(unittest.TestCase):

    def test_a_beta_install_is_offered_the_release(self):
        self.assertGreater(engine.vkey("4.1.0"), engine.vkey("4.1.0-beta.1"))
        self.assertGreater(engine.vkey("4.1.0-beta.1"), engine.vkey("4.0.0"))      # and not the older stable one



if __name__ == "__main__":
    unittest.main()
