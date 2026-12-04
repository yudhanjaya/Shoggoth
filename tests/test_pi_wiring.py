"""Pi's start-up: Pi packages in settings.json, the save_skill environment, the "Written by your models" set, and the restart
after a save. Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import agent  # noqa: E402
import pipkgs  # noqa: E402
import skills  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = os.environ.get("SHOGGOTH_DATA_DIR")
        os.environ["SHOGGOTH_DATA_DIR"] = self.tmp
        self._curated = pipkgs.suggested
        self.curated = []
        pipkgs.suggested = lambda: self.curated
        self._cb = list(skills.on_changed)

    def tearDown(self):
        pipkgs.suggested = self._curated
        skills.on_changed[:] = self._cb
        if self._env is None:
            os.environ.pop("SHOGGOTH_DATA_DIR", None)
        else:
            os.environ["SHOGGOTH_DATA_DIR"] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_fake(self, name="@acme/pi-tools", version="1.0.0", skill="tidy"):
        d = os.path.join(pipkgs.root(), pipkgs._dirname(name, version))
        os.makedirs(os.path.join(d, "skills", skill))
        with open(os.path.join(d, "package.json"), "w") as f:
            json.dump({"name": name, "version": version}, f)
        with open(os.path.join(d, "skills", skill, "SKILL.md"), "w") as f:
            f.write("---\nname: %s\ndescription: Tidies.\n---\n\n1. Tidy.\n" % skill)
        with open(os.path.join(d, pipkgs.MARK), "w") as f:
            json.dump({"name": name, "version": version}, f)
        return d

    def settings(self):
        with open(os.path.join(agent.agent_dir(), "settings.json")) as f:
            return json.load(f)

    def own(self, name, turn_on, chat="chat-1"):
        d = os.path.join(skills.own_skills_dir(), name)
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w") as f:
            f.write('---\nname: %s\ndescription: "Use when testing."\n---\n\n1. Test.\n' % name)
        with open(os.path.join(d, "source.json"), "w") as f:
            json.dump({"chat": chat, "model": "m", "date": "2026-11-14T00:00:00Z", "turn_on": turn_on}, f)




class SearchTools(Base):
    """The web_search and read_page extension: it runs, and every task gets it."""

    def test_the_search_extension_passes_its_node_test(self):
        if not shutil.which("node"):
            self.skipTest("node is needed")
        r = subprocess.run(["node", "--test", os.path.join(HERE, "ui", "search-tool.test.mjs")],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_every_task_gets_the_search_extension_and_it_names_both_tools(self):
        src = open(agent.__file__, encoding="utf8").read()
        self.assertIn('"-e", SEARCH_EXT', src)
        self.assertTrue(os.path.isfile(agent.SEARCH_EXT))
        ext = open(agent.SEARCH_EXT, encoding="utf8").read()
        for name in ("web_search", "read_page", "SHOGGOTH_READ_URL", "SHOGGOTH_LIGHTPANDA_URL"):
            self.assertIn(name, ext)


class SkillsmithEnv(Base):


    def test_the_gate_runner_passes_the_gate_test(self):
        if not shutil.which("node"):
            self.skipTest("node is needed")
        r = subprocess.run(["node", os.path.join(HERE, "ui", "gate-skillsmith.test.mjs")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)




class Bundled(Base):

    def test_every_bundled_skill_is_on_by_default(self):
        """A bundled skill nobody gets by default shouldn't ship: every one is on, and none is a placeholder."""
        for s in skills.scan():
            if s.get("bundled"):
                for k in s["skills"]:
                    self.assertTrue(k["enabled"], k["key"])
                    self.assertFalse(k["placeholder"], k["key"])
        for d in os.listdir(skills.BUNDLED):
            with open(os.path.join(skills.BUNDLED, d, "set.json")) as f:
                self.assertFalse(json.load(f).get("off"), d)


if __name__ == "__main__":
    unittest.main()
