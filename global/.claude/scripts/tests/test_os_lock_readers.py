"""The three readers of the root-owned merge folder (issue 474): lane_merge.py, own-review-merge-guard.py, sound-gate-guard.py.

Each file picks /usr/local/lib/afa-merge/<name> when that folder is a directory at import, and the old home path when it is
not. The folder cannot be made in a test, so each case loads the file in a child python with os.path.isdir answering for that
one folder only. Nothing real is read; the child prints the three values the file chose.
"""
import json
import subprocess
import sys
import tempfile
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


PROBE = r'''
import importlib.util, json, os, stat, sys
path, state, action, tmp = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
LOCKDIR = "/usr/local/lib/afa-merge"
real_isdir, real_stat = os.path.isdir, os.stat
FAKE = {"present": (0, 0o755), "foreign": (1000, 0o755), "groupw": (0, 0o775), "otherw": (0, 0o757)}


def fake_stat(p, *a, **k):
    if str(p) == LOCKDIR and state in FAKE:
        uid, mode = FAKE[state]
        return os.stat_result((stat.S_IFDIR | mode, 1, 1, 2, uid, 0, 4096, 0, 0, 0))
    return real_stat(p, *a, **k)


os.path.isdir = lambda p: (state != "absent") if str(p) == LOCKDIR else real_isdir(p)
os.stat = fake_stat
sys.path.insert(0, os.path.dirname(path))
spec = importlib.util.spec_from_file_location("probe_mod", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
missing = os.path.join(tmp, "missing.txt")
out = {}
if action == "lane_merge_repo":
    mod.OWN_REVIEW_PATH = missing
    mod.MERGE_REPOS_PATH = missing
    try:
        mod.check_repo("owner/repo")
        out["result"] = "allowed"
    except mod.Refused as e:
        out["result"] = "refused: %s" % e
elif action == "guard_merge":
    mod.LIST_PATH = missing
    out["result"] = mod.check_merges("gh pr merge 5 -R owner/repo", tmp)
elif action == "guard_push":
    mod.LIST_PATH = missing
    out["result"] = mod.check_push("git push origin main", tmp)
elif action == "gate_load":
    mod.SCRIPTS = tmp
    try:
        mod.load_library()
        out["result"] = "loaded"
    except mod.Refuse as e:
        out["result"] = "refused: %s" % e
print(json.dumps(out))
'''


def probe(rel, state, action):
    with tempfile.TemporaryDirectory() as tmp:  # removed here, so a suite run leaves nothing in the temp folder
        r = subprocess.run([sys.executable, "-I", "-c", PROBE, str(ROOT / rel), state, action, tmp], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])["result"]


UNSAFE = ("foreign", "groupw", "otherw")
MERGE_READER = "scripts/lane_merge.py"
GUARD = "hooks/own-review-merge-guard.py"
GATE = "hooks/sound-gate-guard.py"


class FolderPresentFileMissing(unittest.TestCase):
    """Issue 66, point 3: the folder is there and a list or the library is not."""

    def test_lane_merge_refuses(self):
        got = probe(MERGE_READER, "present", "lane_merge_repo")
        self.assertTrue(got.startswith("refused") and "not found" in got, got)

    def test_sound_gate_refuses(self):
        got = probe(GATE, "present", "gate_load")
        self.assertTrue(got.startswith("refused") and "could not be loaded" in got, got)

    def test_own_review_guard_blocks_a_merge(self):
        got = probe(GUARD, "present", "guard_merge")
        self.assertTrue(got and got.startswith("BLOCKED") and "missing" in got, got)

    def test_own_review_guard_blocks_a_push_when_the_folder_is_there(self):
        got = probe(GUARD, "present", "guard_push")
        self.assertTrue(got and got.startswith("BLOCKED") and "missing" in got, got)

    def test_own_review_guard_keeps_the_old_push_behaviour_with_no_folder(self):
        self.assertIsNone(probe(GUARD, "absent", "guard_push"))


class FolderNotSafe(unittest.TestCase):
    """Issue 66, point 2: the folder must belong to root and be closed to group and others."""

    def test_lane_merge_refuses_each_unsafe_folder(self):
        for state in UNSAFE:
            got = probe(MERGE_READER, state, "lane_merge_repo")
            self.assertTrue(got.startswith("refused") and "root" in got, (state, got))

    def test_sound_gate_refuses_each_unsafe_folder(self):
        for state in UNSAFE:
            got = probe(GATE, state, "gate_load")
            self.assertTrue(got.startswith("refused") and "root" in got, (state, got))

    def test_own_review_guard_blocks_a_merge_and_a_push_for_each_unsafe_folder(self):
        for state in UNSAFE:
            for action in ("guard_merge", "guard_push"):
                got = probe(GUARD, state, action)
                self.assertTrue(got and got.startswith("BLOCKED") and "root" in got, (state, action, got))

    def test_a_safe_folder_does_not_trip_the_check(self):
        got = probe(MERGE_READER, "present", "lane_merge_repo")
        self.assertNotIn("owned by root", got)


if __name__ == "__main__":
    unittest.main()
