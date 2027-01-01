"""tmp_sweep.py: only old, repository-free tmpXXXXXXXX folders of ours go; everything else stays."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("tmp_sweep", Path(__file__).resolve().parent.parent / "tmp_sweep.py")
tmp_sweep = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tmp_sweep)

OLD = time.time() - 30 * 86400


class Sweep(unittest.TestCase):
    def setUp(self):
        self.box = tempfile.TemporaryDirectory(prefix="cc-test-sweep-")
        self.addCleanup(self.box.cleanup)
        self.root = Path(self.box.name)

    def folder(self, name, files=("a.json",), age_it=True):
        top = self.root / name
        top.mkdir(parents=True)
        for rel in files:
            path = top / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        if age_it:
            self.age(top)
        return top

    def age(self, top):
        for folder, dirs, files in os.walk(top, topdown=False):
            for n in files + dirs:
                os.utime(os.path.join(folder, n), (OLD, OLD), follow_symlinks=False)
        os.utime(top, (OLD, OLD))

    def run_sweep(self, apply=True, most=100):
        return tmp_sweep.sweep(str(self.root), apply, 7, most, 60)

    def test_old_stray_folder_goes(self):
        top = self.folder("tmpabcd1234", ("ids.json", "deep/er/file"))
        self.assertEqual(self.run_sweep(), {"removed": 1})
        self.assertFalse(top.exists())

    def test_dry_run_removes_nothing(self):
        top = self.folder("tmpabcd1234")
        self.assertEqual(self.run_sweep(apply=False), {"would remove": 1})
        self.assertTrue((top / "a.json").exists())

    def test_one_new_file_deep_inside_keeps_the_folder(self):
        top = self.folder("tmpabcd1234", ("deep/er/file",))
        os.utime(top / "deep/er/file", None)
        self.assertEqual(self.run_sweep(), {"too new": 1})
        self.assertTrue(top.exists())

    def test_any_git_repository_keeps_the_folder(self):
        kept = [self.folder("tmpclone001", ("work/.git/HEAD",)), self.folder("tmpworktre1", ("work/.git",)),
                self.folder("tmpbare0001", ("origin.git/HEAD", "origin.git/objects/x", "origin.git/refs/x"))]
        self.assertEqual(self.run_sweep(), {"git repository": 3})
        for top in kept:
            self.assertTrue(top.exists(), top.name)

    def test_an_empty_stand_in_git_folder_is_not_a_repository(self):
        top = self.folder("tmpabcd1234", age_it=False)
        (top / "repos" / "own-app" / ".git").mkdir(parents=True)
        self.age(top)
        self.assertEqual(self.run_sweep(), {"removed": 1})

    def test_other_names_and_links_are_left_alone(self):
        kept = [self.folder("cc-test-abc"), self.folder("tmpshort"), self.folder("tmpABCD1234"), self.folder("tmpabcd12345")]
        outside = self.folder("keep-me")
        (self.root / "tmplink0001").symlink_to(outside)
        self.assertEqual(self.run_sweep(), {})
        for top in kept + [outside]:
            self.assertTrue(top.exists(), top.name)

    def test_a_link_inside_is_removed_without_following_it(self):
        outside = self.folder("keep-me", ("precious",))
        top = self.folder("tmpabcd1234", age_it=False)
        (top / "way-out").symlink_to(outside)
        self.age(top)
        self.assertEqual(self.run_sweep(), {"removed": 1})
        self.assertTrue((outside / "precious").exists())

    def test_the_limit_stops_the_run(self):
        for i in range(5):
            self.folder(f"tmpabcd000{i}")
        self.assertEqual(self.run_sweep(most=2), {"removed": 2, "stopped early": 1})
        self.assertEqual(len(list(self.root.iterdir())), 3)


if __name__ == "__main__":
    unittest.main()
