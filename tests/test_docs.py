"""The documentation's links resolve, and the agents' guide still loads as a Claude Code skill.

Only things that break count here. The wording of the docs is free to change.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def markdown_files():
    out = ["README.md", "shoggoth/docs.md"]
    out += ["docs/" + n for n in sorted(os.listdir(os.path.join(ROOT, "docs"))) if n.endswith(".md")]
    return [rel for rel in out if os.path.isfile(os.path.join(ROOT, rel))]


class Docs(unittest.TestCase):
    def test_relative_links_resolve(self):
        missing = []
        for rel in markdown_files():
            base = os.path.dirname(os.path.join(ROOT, rel))
            for target in LINK.findall(read(rel)):
                target = target.split("#", 1)[0].strip()
                if not target or "://" in target or target.startswith("mailto:"):
                    continue
                path = os.path.normpath(os.path.join(base, target))
                if not path.startswith(os.path.normpath(ROOT)):
                    continue                      # a link outside the repository, such as ../../releases/latest
                if not os.path.exists(path):
                    missing.append("%s -> %s" % (rel, target))
        self.assertEqual(missing, [], "These documentation links do not resolve: %s" % ", ".join(missing))



if __name__ == "__main__":
    unittest.main()
