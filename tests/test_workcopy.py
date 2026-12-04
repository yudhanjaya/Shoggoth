"""Work copies: a job's copy of a folder, the list of what it changed, and applying those changes back without ever
overwriting what the person changed meanwhile or writing outside their folder. Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shoggoth"))

import workcopy  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "proj")
        self.root = os.path.join(self.tmp, "copy")
        write(os.path.join(self.src, "a.py"), "one\ntwo\n")
        write(os.path.join(self.src, "pkg", "b.py"), "b\n")
        write(os.path.join(self.src, "gone.txt"), "bye\n")
        write(os.path.join(self.src, "node_modules", "x", "index.js"), "huge\n")
        write(os.path.join(self.src, "__pycache__", "a.pyc"), "junk")
        self.work = workcopy.make(self.src, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def w(self, rel):
        return os.path.join(self.work, rel)


class Copy(Base):
    def test_the_copy_leaves_out_dependency_and_build_folders(self):
        self.assertTrue(os.path.isfile(self.w("pkg/b.py")))
        self.assertFalse(os.path.exists(self.w("node_modules")))
        self.assertFalse(os.path.exists(self.w("__pycache__")))
        s = workcopy.survey(self.src)
        self.assertEqual(s["files"], 3)
        self.assertIn("node_modules", s["left_out"])




class Changes(Base):
    def test_added_changed_and_deleted_files_with_line_counts(self):
        write(self.w("a.py"), "one\nTWO\nthree\n")
        write(self.w("new.md"), "x\ny\n")
        os.remove(self.w("gone.txt"))
        got = {c["path"]: (c["status"], c["add"], c["del"]) for c in workcopy.changes(self.root)}
        self.assertEqual(got, {"a.py": ("M", 2, 1), "new.md": ("A", 2, 0), "gone.txt": ("D", 0, 1)})


    def test_a_diff_never_reads_outside_the_copy(self):
        for bad in ("../proj/a.py", "/etc/passwd", "pkg/../../x", ""):
            with self.assertRaises(ValueError, msg=bad):
                workcopy.diff(self.root, bad)



class Apply(Base):
    def test_apply_copies_changes_back_and_deletes_what_was_deleted(self):
        write(self.w("a.py"), "fixed\n")
        write(self.w("pkg/new.py"), "new\n")
        os.remove(self.w("gone.txt"))
        r = workcopy.apply(self.root, self.src)
        self.assertEqual((sorted(r["applied"]), r["conflicts"]), (["a.py", "gone.txt", "pkg/new.py"], []))
        self.assertEqual(read(os.path.join(self.src, "a.py")), "fixed\n")
        self.assertEqual(read(os.path.join(self.src, "pkg", "new.py")), "new\n")
        self.assertFalse(os.path.exists(os.path.join(self.src, "gone.txt")))
        self.assertEqual(workcopy.changes(self.root), [], "after applying, nothing is left to apply")


    def test_a_file_the_person_changed_meanwhile_is_never_overwritten(self):
        write(self.w("a.py"), "from the job\n")
        write(os.path.join(self.src, "a.py"), "from the person\n")
        r = workcopy.apply(self.root, self.src)
        self.assertEqual(r["applied"], [])
        self.assertEqual([c["path"] for c in r["conflicts"]], ["a.py"])
        self.assertEqual(read(os.path.join(self.src, "a.py")), "from the person\n")

    def test_a_new_file_never_replaces_a_different_one_the_person_made(self):
        write(self.w("notes.md"), "job\n")
        write(os.path.join(self.src, "notes.md"), "mine\n")
        r = workcopy.apply(self.root, self.src)
        self.assertEqual([c["path"] for c in r["conflicts"]], ["notes.md"])
        self.assertEqual(read(os.path.join(self.src, "notes.md")), "mine\n")

    def test_a_deleted_file_the_person_changed_is_kept(self):
        os.remove(self.w("gone.txt"))
        write(os.path.join(self.src, "gone.txt"), "still needed\n")
        r = workcopy.apply(self.root, self.src)
        self.assertEqual([c["path"] for c in r["conflicts"]], ["gone.txt"])
        self.assertTrue(os.path.exists(os.path.join(self.src, "gone.txt")))

    def test_never_writes_into_a_sibling_folder_through_a_link(self):
        """A link inside the folder to a folder next to it (proj -> proj-other) must not pass for "inside the folder"."""
        other = os.path.join(self.tmp, "proj-other")
        os.makedirs(other)
        os.symlink(other, os.path.join(self.src, "lib"))
        write(self.w("lib/evil.py"), "x\n")
        r = workcopy.apply(self.root, self.src)
        self.assertEqual([c["path"] for c in r["conflicts"]], ["lib/evil.py"])
        self.assertFalse(os.path.exists(os.path.join(other, "evil.py")))

    def test_never_writes_through_a_link_to_a_file(self):
        """A new file with the name of a link in the folder must not be written to wherever the link points."""
        outside = os.path.join(self.tmp, "outside.txt")
        write(outside, "precious\n")
        os.symlink(outside, os.path.join(self.src, "config.txt"))
        write(self.w("config.txt"), "from the job\n")
        r = workcopy.apply(self.root, self.src)
        self.assertEqual([c["path"] for c in r["conflicts"]], ["config.txt"])
        self.assertEqual(read(outside), "precious\n")




if __name__ == "__main__":
    unittest.main()
