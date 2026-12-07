"""The three readers of the root-owned merge folder (issue 474): lane_merge.py, own-review-merge-guard.py, sound-gate-guard.py.

Each file picks /usr/local/lib/afa-merge/<name> when that folder is a directory at import, and the old home path when it is
not. The folder cannot be made in a test, so each case loads the file in a child python with os.path.isdir answering for that
one folder only. Nothing real is read; the child prints the three values the file chose.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # global/.claude
LOCK = "/usr/local/lib/afa-merge"

CHILD = r'''
import importlib.util, json, os, sys
real = os.path.isdir
os.path.isdir = lambda p, _r=real: (sys.argv[2] == "present") if str(p) == "/usr/local/lib/afa-merge" else _r(p)
path = sys.argv[1]
sys.path.insert(0, os.path.dirname(path))
spec = importlib.util.spec_from_file_location("probe_mod", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
names = {"lane_merge.py": ["OWN_REVIEW_PATH", "MERGE_REPOS_PATH", "RUN_FORM"],
         "own-review-merge-guard.py": ["LIST_PATH"],
         "sound-gate-guard.py": ["SCRIPTS"]}[os.path.basename(path)]
print(json.dumps({n: getattr(mod, n) for n in names}))
'''


def load(rel, state):
    r = subprocess.run([sys.executable, "-I", "-c", CHILD, str(ROOT / rel), state], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


class LaneMergeReader(unittest.TestCase):
    def test_folder_present_means_both_lists_come_from_it(self):
        v = load("scripts/lane_merge.py", "present")
        self.assertEqual(v["OWN_REVIEW_PATH"], LOCK + "/own-review-repos.txt")
        self.assertEqual(v["MERGE_REPOS_PATH"], LOCK + "/merge-repos.txt")

    def test_folder_absent_means_the_old_home_paths(self):
        v = load("scripts/lane_merge.py", "absent")
        self.assertEqual(v["OWN_REVIEW_PATH"], "~/.config/afa/own-review-repos.txt")
        self.assertEqual(v["MERGE_REPOS_PATH"], "~/.config/afa/merge-repos.txt")

    def test_the_run_form_names_the_locked_folder_either_way(self):
        for state in ("present", "absent"):
            self.assertEqual(load("scripts/lane_merge.py", state)["RUN_FORM"],
                             "python3 -I %s/lane_merge.py <n> -R OWNER/REPO" % LOCK)


class OwnReviewGuardReader(unittest.TestCase):
    def test_folder_present(self):
        self.assertEqual(load("hooks/own-review-merge-guard.py", "present")["LIST_PATH"], LOCK + "/own-review-repos.txt")

    def test_folder_absent(self):
        got = load("hooks/own-review-merge-guard.py", "absent")["LIST_PATH"]
        self.assertTrue(got.endswith("/.config/afa/own-review-repos.txt"), got)
        self.assertNotIn(LOCK, got)


class SoundGateReader(unittest.TestCase):
    def test_folder_present(self):
        self.assertEqual(load("hooks/sound-gate-guard.py", "present")["SCRIPTS"], LOCK)

    def test_folder_absent_keeps_the_scripts_folder_beside_the_hooks(self):
        got = load("hooks/sound-gate-guard.py", "absent")["SCRIPTS"]
        self.assertEqual(got, str(ROOT / "scripts"))


if __name__ == "__main__":
    unittest.main()
