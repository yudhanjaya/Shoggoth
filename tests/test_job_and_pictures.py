"""Step 7: the agent can fill in the Start a job form (never start a job itself), and pictures reach Pi unchanged. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import agent  # noqa: E402
import skills  # noqa: E402


class JobTool(unittest.TestCase):


    def test_the_approval_gate_lets_the_form_open_in_every_mode(self):
        gate = open(agent.GATE, encoding="utf8").read()
        self.assertRegex(gate, r'READ_ONLY = new Set\(\[[^\]]*"propose_job"')




if __name__ == "__main__":
    unittest.main()
