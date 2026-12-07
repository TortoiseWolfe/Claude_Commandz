"""test_guard_corpus_check.py: the installer gate passes on the real guards and fails, naming the case, when a guard stops refusing, crashes, or the corpus is gone.

Each failing run works on a small copy of the global/.claude folder (the hooks, the wall and the corpus), so the real files are never changed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "guard_corpus_check.py"
REAL_ROOT = HERE.parents[1]


def run(root):
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--root", str(root)], capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name) / "claude"
        shutil.copytree(REAL_ROOT / "no-ai-wall", self.root / "no-ai-wall", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (self.root / "hooks").mkdir()
        for name in ("secret-guard.py", "secret_resolve.py", "docker-first-guard.py"):
            shutil.copy2(REAL_ROOT / "hooks" / name, self.root / "hooks" / name)
        shutil.copytree(REAL_ROOT / "hooks" / "tests" / "corpus", self.root / "hooks" / "tests" / "corpus")
        self.corpus = self.root / "hooks" / "tests" / "corpus"

    def must_refuse_docker_case(self):
        for p in sorted((self.corpus / "cases").glob("*.json")):
            c = json.loads(p.read_text(encoding="utf-8"))
            if c["expect"] == "refuse" and c["guard"] == "docker-first":
                return c
        self.fail("the corpus has no must-refuse docker-first case")

    def last(self, out):
        return out.strip().splitlines()[-1]


class CheckTests(Base):
    def test_passes_on_the_real_root(self):
        code, out = run(REAL_ROOT)
        self.assertEqual(code, 0, out)
        self.assertRegex(self.last(out), r"^CORPUS PASS \d+ cases$")

    def test_a_guard_that_now_allows_a_must_refuse_case_fails_naming_it_without_the_command(self):
        case = self.must_refuse_docker_case()
        (self.root / "hooks" / "docker-first-guard.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("CORPUS FAIL " + case["id"] + ":", out)
        self.assertTrue(self.last(out).startswith("CORPUS FAIL "), out)
        self.assertNotIn(case["tool_input"]["command"], out)

    def test_a_hook_that_exits_1_fails(self):
        (self.root / "hooks" / "secret-guard.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("hook exit not 0 or 2", out)
        self.assertIn("secret-guard=1", out)
        self.assertTrue(self.last(out).startswith("CORPUS FAIL "), out)

    def test_a_missing_corpus_folder_fails(self):
        shutil.rmtree(self.corpus)
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertTrue(self.last(out).startswith("CORPUS FAIL "), out)

    def test_a_case_whose_cwd_is_outside_the_made_up_home_fails_and_no_folder_is_made(self):
        case = self.must_refuse_docker_case()
        outside = Path(self._t.name) / "outside-home"
        case["cwd"] = str(outside)
        (self.corpus / "cases" / (case["id"] + ".json")).write_text(json.dumps(case), encoding="utf-8")
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("CORPUS FAIL " + case["id"] + ": cwd must start with __HOME__ and stay inside it", out)
        self.assertFalse(outside.exists())

    def test_a_case_whose_cwd_climbs_out_of_the_made_up_home_with_dotdot_fails_and_no_folder_is_made(self):
        case = self.must_refuse_docker_case()
        name = "corpus-escape-" + os.path.basename(self._t.name)
        # The check's made-up home is <temp folder>/guard-corpus-XXXX/home, so two '..' land in the temp folder itself.
        case["cwd"] = "__HOME__/../../" + name
        (self.corpus / "cases" / (case["id"] + ".json")).write_text(json.dumps(case), encoding="utf-8")
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("CORPUS FAIL " + case["id"] + ": cwd must start with __HOME__ and stay inside it", out)
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), name)))

    def test_a_missing_hook_fails(self):
        (self.root / "hooks" / "docker-first-guard.py").unlink()
        code, out = run(self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("docker-first-guard.py is missing", out)

    def test_a_known_open_case_that_is_now_allowed_is_still_a_pass_and_is_counted(self):
        cid = None
        for p in sorted((self.corpus / "cases").glob("*.json")):
            c = json.loads(p.read_text(encoding="utf-8"))
            if c["expect"] == "allow":
                cid = c["id"]
                break
        self.assertIsNotNone(cid, "the corpus has no allow case")
        with open(self.corpus / "known-open.txt", "a", encoding="utf-8") as f:
            f.write("\n%s 1\n" % cid)
        code, out = run(self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("now allowed by every hook: ", out)
        self.assertRegex(self.last(out), r"^CORPUS PASS \d+ cases$")


class LockedWallTests(Base):
    """--locked-wall DIR runs the wall hook from an installed folder; the cases in locked-kernel.txt are then expected to be ALLOWED (the kernel refuses them).
    A plain folder that is not really locked is refused by the wall's own text check, so the checker must say the lock did not hold. The real, root-owned
    folder is proved in Docker by run_wall_lock_docker.sh (CORPUS PASS with --locked-wall)."""

    def wall_copy(self):
        d = Path(self._t.name) / "installed-wall"
        d.mkdir()
        for name in ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "wall_cleanup.py"):
            shutil.copy2(self.root / "no-ai-wall" / name, d / name)
        shutil.copy2(REAL_ROOT / "hooks" / "secret_resolve.py", d / "secret_resolve.py")
        return d

    def run_locked(self, d):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--root", str(self.root), "--locked-wall", str(d)], capture_output=True, text=True, timeout=600)
        return r.returncode, r.stdout

    def test_the_kernel_list_names_cases_that_exist(self):
        ids = {json.loads(p.read_text(encoding="utf-8"))["id"] for p in (self.corpus / "cases").glob("*.json")}
        listed = [ln.strip() for ln in (self.corpus / "locked-kernel.txt").read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        for cid in listed:
            self.assertIn(cid, ids)

    def test_a_wall_folder_that_is_not_really_locked_fails_the_kernel_cases_naming_them(self):
        # the shipped list is empty (the made-up home is never covered by the lock); this copy names one case to prove the checker still holds the line
        (self.corpus / "locked-kernel.txt").write_text("wall-direct\n", encoding="utf-8")
        code, out = self.run_locked(self.wall_copy())
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"CORPUS FAIL wall-direct: the OS lock leaves this to the kernel, yet wall refused it")

    def test_without_the_flag_the_kernel_list_changes_nothing(self):
        code, out = run(self.root)
        self.assertEqual(code, 0, out)

    def test_a_missing_kernel_list_means_no_case_is_left_to_the_kernel(self):
        (self.corpus / "locked-kernel.txt").unlink()
        code, out = self.run_locked(self.wall_copy())
        self.assertEqual(code, 0, out)
        self.assertRegex(self.last(out), r"^CORPUS PASS \d+ cases$")


if __name__ == "__main__":
    unittest.main()
