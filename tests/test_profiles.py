"""Two profiles on one computer each get their own Shoggoth, even though they both ask for the same port. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import server  # noqa: E402

ME = {"shoggoth": "1.0", "profile": "me"}
THEM = {"shoggoth": "1.0", "profile": "alberto"}


def pick(running, port=13306, version="1.0", profile="me"):
    """running: {port: ping info} for what is listening; anything else is free."""
    return server.choose_port(port, version, profile, probe=lambda p: running.get(p), taken=lambda p: p in running)


class Choose(unittest.TestCase):

    def test_my_own_running_shoggoth_is_reused(self):
        self.assertEqual(pick({13306: ME}), ("reuse", 13306))

    def test_another_profiles_shoggoth_is_left_alone_and_the_next_port_used(self):
        self.assertEqual(pick({13306: THEM}), ("start", 13307))





    def test_something_else_on_the_port_is_not_shoggoth(self):
        self.assertEqual(pick({13306: None}, ), ("start", 13306))




if __name__ == "__main__":
    unittest.main()
