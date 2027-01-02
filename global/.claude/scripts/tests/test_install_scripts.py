"""install_scripts.py: the one command a person types to bring merged fleet scripts from origin/main into ~/.claude/scripts (issue 265).
Every repo, remote and "home" here is a throwaway folder; nothing touches the live ~/.claude. The script prints a per-file summary
(new, changed, same, DRIFT) before it changes anything, leaves the wall's own files alone, copies nothing for a file whose live copy
is not an older version from the repo's history, backs up what it replaces, and never reads the working tree."""

import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "install_scripts.py"
sys.path.insert(0, str(HERE.parent))
import install_scripts as ins  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
TREE = "global/.claude/scripts"


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.origin, self.dev, self.work, self.home = root / "origin.git", root / "dev", root / "work", root / "home"
        self.home.mkdir()
        self.sh("git", "-c", "init.defaultBranch=main", "init", "-q", "--bare", str(self.origin), cwd=root)
        self.sh("git", "clone", "-q", str(self.origin), str(self.dev), cwd=root)
        self.git(self.dev, "checkout", "-q", "-b", "main")
        self.first = True

    def sh(self, *cmd, cwd=None, input=None):
        return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, env=GIT_ENV, input=input).stdout.strip()

    def git(self, repo, *args):
        return self.sh("git", "-C", str(repo), *args)

    def publish(self, files, modes=None):
        """Commit these {path under the scripts folder: text} to dev and push to origin main; return the commit."""
        for rel, text in files.items():
            p = self.dev / TREE / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            os.chmod(p, (modes or {}).get(rel, 0o644))
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "c")
        self.git(self.dev, "push", "-q", "origin", "main")
        if not self.work.exists():
            self.sh("git", "clone", "-q", str(self.origin), str(self.work))  # the installing checkout starts level with origin
        return self.git(self.dev, "rev-parse", "HEAD")

    def live(self, rel, text=None, mode=0o644):
        p = self.home / "scripts" / rel
        if text is None:
            return p.read_text() if p.exists() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        os.chmod(p, mode)

    def run_ins(self, *args, input=None):
        p = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--repo", str(self.work), "--home", str(self.home), *args],
            capture_output=True, text=True, input=input if input is not None else "", env=GIT_ENV,
        )
        return p


class Summary(Base):
    def test_classifies_new_changed_same_and_drift(self):
        self.publish({"a.py": "a1", "b.py": "b1", "c.py": "c1", "d.py": "d1"})
        self.publish({"b.py": "b2", "c.py": "c2"})
        self.live("a.py", "a1")                  # equals the repo's latest -> same
        self.live("b.py", "b1")                  # an older repo version -> changed
        self.live("c.py", "c-local-edit")        # matches no version -> drift
        # d.py has no live copy -> new
        p = self.run_ins("--dry-run")
        self.assertIn("new      d.py", p.stdout)
        self.assertIn("changed  b.py", p.stdout)
        self.assertIn("DRIFT    c.py", p.stdout)
        self.assertNotIn("a.py", p.stdout.split("\n\n")[1])  # same files are counted, not listed
        self.assertIn("1 new, 1 changed, 1 same", p.stdout)
        self.assertIn("1 drifted", p.stdout)

    def test_list_same_names_the_same_files(self):
        self.publish({"a.py": "a1"})
        self.live("a.py", "a1")
        self.assertIn("same     a.py", self.run_ins("--dry-run", "--list-same").stdout)

    def test_dry_run_changes_nothing_and_says_so(self):
        self.publish({"a.py": "a1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "a1")
        p = self.run_ins("--dry-run")
        self.assertEqual(p.returncode, 0)
        self.assertIn("DRY RUN", p.stdout)
        self.assertEqual(self.live("a.py"), "a1")
        self.assertFalse((self.home / "state").exists())

    def test_the_summary_is_printed_before_the_prompt(self):
        self.publish({"a.py": "a1"})
        p = self.run_ins(input="n\n")
        self.assertLess(p.stdout.index("new      a.py"), p.stdout.index("Install? [y/N]"))

    def test_names_the_commit_it_reads(self):
        sha = self.publish({"a.py": "a1"})
        self.assertIn(f"origin/main {sha[:7]}", self.run_ins("--dry-run").stdout)


class Only(Base):
    def test_only_installs_the_named_files_and_leaves_the_rest_out_of_the_plan(self):
        self.publish({"a.py": "a1", "b.py": "b1", "c.py": "c1"})
        self.publish({"a.py": "a2", "b.py": "b2", "c.py": "c2", "d.py": "d1"})
        self.live("a.py", "a1"); self.live("b.py", "b1"); self.live("c.py", "c1")
        p = self.run_ins("--yes", "--only", "a.py", "d.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((self.live("a.py"), self.live("b.py"), self.live("c.py"), self.live("d.py")), ("a2", "b1", "c1", "d1"))
        self.assertIn("INSTALL OK", p.stdout)
        self.assertNotIn("b.py", p.stdout.split("INSTALL OK")[0])  # a file outside --only is neither listed nor counted
        self.assertIn("changed 1", p.stdout)
        self.assertIn("new 1", p.stdout)

    def test_only_backs_up_and_undoes_just_the_named_files(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2", "b.py": "b2"})
        self.live("a.py", "a1"); self.live("b.py", "b1")
        p = self.run_ins("--yes", "--only", "a.py")
        undo = [l.split("bash ", 1)[1] for l in p.stdout.splitlines() if l.startswith("undo:")][0]
        subprocess.run(["bash", undo], check=True, capture_output=True)
        self.assertEqual((self.live("a.py"), self.live("b.py")), ("a1", "b1"))

    def test_only_with_a_name_that_is_not_in_the_tree_changes_nothing(self):
        self.publish({"a.py": "a1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "a1")
        p = self.run_ins("--yes", "--only", "a.py", "nope.py")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("nope.py", p.stdout + p.stderr)
        self.assertEqual(self.live("a.py"), "a1")

    def test_only_given_twice_installs_both_lists(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2", "b.py": "b2"})
        self.live("a.py", "a1"); self.live("b.py", "b1")
        p = self.run_ins("--yes", "--only", "a.py", "--only", "b.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((self.live("a.py"), self.live("b.py")), ("a2", "b2"))

    def test_only_still_leaves_a_drifted_file_alone(self):
        self.publish({"a.py": "a1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "local-edit")
        p = self.run_ins("--yes", "--only", "a.py")
        self.assertEqual(self.live("a.py"), "local-edit")
        self.assertIn("DRIFT    a.py", p.stdout)

    def test_only_with_a_commit_as_the_ref_installs_that_commits_version(self):
        self.publish({"a.py": "a1"})
        second = self.publish({"a.py": "a2"})
        self.publish({"a.py": "a3"})
        self.git(self.work, "fetch", "-q", "origin", "main")  # a commit as --ref is not fetched for us
        self.live("a.py", "a1")
        p = self.run_ins("--yes", "--no-fetch", "--ref", second, "--only", "a.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.live("a.py"), "a2")


class Drift(Base):
    def test_a_drifted_file_is_never_copied_over_but_the_others_are(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2", "b.py": "b2"})
        self.live("a.py", "a1")
        self.live("b.py", "hand-edited")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout)  # issue 148: drift alone is not a failed install
        self.assertEqual(self.live("a.py"), "a2")
        self.assertEqual(self.live("b.py"), "hand-edited")
        self.assertIn("DRIFT    b.py", p.stdout)
        self.assertIn("drift 1", p.stdout.strip().splitlines()[-1])

    def test_a_live_file_equal_to_any_older_version_counts_as_an_ancestor(self):
        self.publish({"a.py": "v1"})
        self.publish({"a.py": "v2"})
        self.publish({"a.py": "v3"})
        self.live("a.py", "v1")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.live("a.py"), "v3")

    def test_a_version_that_never_reached_origin_is_drift(self):
        self.publish({"a.py": "v1"})
        (self.work / TREE).mkdir(parents=True, exist_ok=True)
        (self.work / TREE / "a.py").write_text("local-only")
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-qm", "local only, never pushed")
        self.publish({"a.py": "v2"})
        self.live("a.py", "local-only")
        p = self.run_ins("--yes")
        self.assertIn("DRIFT    a.py", p.stdout)
        self.assertEqual(self.live("a.py"), "local-only")

    def test_nothing_to_copy_but_drift_exits_0(self):
        self.publish({"a.py": "a1"})
        self.live("a.py", "other")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("nothing to copy", p.stdout)
        self.assertIn("drift 1", p.stdout.strip().splitlines()[-1])  # the drift is still said on the last line
        self.assertEqual(self.live("a.py"), "other")

    def test_strict_makes_drift_exit_1_again_when_something_was_installed(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2", "b.py": "b2"})
        self.live("a.py", "a1")
        self.live("b.py", "hand-edited")
        p = self.run_ins("--yes", "--strict")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(self.live("a.py"), "a2")                  # the install still happened
        self.assertEqual(self.live("b.py"), "hand-edited")

    def test_strict_makes_drift_exit_1_again_when_nothing_was_copied(self):
        self.publish({"a.py": "a1"})
        self.live("a.py", "other")
        self.assertEqual(self.run_ins("--yes", "--strict").returncode, 1)

    def test_strict_with_no_drift_still_exits_0(self):
        self.publish({"a.py": "a1"})
        self.assertEqual(self.run_ins("--yes", "--strict").returncode, 0)

    def test_a_dry_run_with_drift_exits_0_and_strict_dry_run_exits_1(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "a1")
        self.live("b.py", "hand-edited")
        self.assertEqual(self.run_ins("--dry-run").returncode, 0)
        self.assertEqual(self.run_ins("--dry-run", "--strict").returncode, 1)

    def test_a_set_e_chain_reaches_its_next_step_after_a_drift_only_run(self):
        # the tower's one-line install (issue 148): install_scripts.py, then the wall installer, in a script run with set -e
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "a1")
        self.live("b.py", "hand-edited")
        chain = 'set -e\n"$PY" -I "$SCRIPT" --repo "$WORK" --home "$HOME_DIR" --yes\necho NEXT-STEP-RAN\n'
        env = dict(GIT_ENV, PY=sys.executable, SCRIPT=str(SCRIPT), WORK=str(self.work), HOME_DIR=str(self.home))
        p = subprocess.run(["bash", "-c", chain], capture_output=True, text=True, env=env, input="")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("NEXT-STEP-RAN", p.stdout)
        self.assertIn("drift 1", p.stdout)


class AdoptOldHistory(Base):
    """A rebuilt repo keeps its old history on other branches; a live file from there is not a hand edit (13 Dec 2026, report_line.py)."""

    def old_branch_version(self, rel, text):
        """Commit this content to a side branch of origin that main's history never contains, as a rebuild leaves it."""
        self.git(self.dev, "checkout", "-q", "-b", "old-history")
        p = self.dev / TREE / rel
        p.write_text(text)
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "old")
        self.git(self.dev, "push", "-q", "origin", "old-history")
        self.git(self.dev, "checkout", "-q", "main")
        self.git(self.work, "fetch", "-q", "origin")

    def test_without_the_flag_an_old_branch_version_is_still_drift(self):
        self.publish({"a.py": "v1"})
        self.old_branch_version("a.py", "old-only")
        self.publish({"a.py": "v2"})
        self.live("a.py", "old-only")
        p = self.run_ins("--yes", "--only", "a.py")
        self.assertIn("DRIFT    a.py", p.stdout)
        self.assertEqual(self.live("a.py"), "old-only")

    def test_with_the_flag_an_old_branch_version_is_replaced_and_backed_up(self):
        self.publish({"a.py": "v1"})
        self.old_branch_version("a.py", "old-only")
        self.publish({"a.py": "v2"})
        self.live("a.py", "old-only")
        p = self.run_ins("--yes", "--only", "a.py", "--adopt-old-history")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.live("a.py"), "v2")
        self.assertIn("INSTALL OK", p.stdout)
        undo = [l.split("bash ", 1)[1] for l in p.stdout.splitlines() if l.startswith("undo:")][0]
        subprocess.run(["bash", undo], check=True, capture_output=True)
        self.assertEqual(self.live("a.py"), "old-only")

    def test_a_hand_edit_committed_nowhere_stays_drift_even_with_the_flag(self):
        self.publish({"a.py": "v1"})
        self.old_branch_version("a.py", "old-only")
        self.publish({"a.py": "v2"})
        self.live("a.py", "hand-edited")
        p = self.run_ins("--yes", "--only", "a.py", "--adopt-old-history")
        self.assertIn("DRIFT    a.py", p.stdout)
        self.assertEqual(self.live("a.py"), "hand-edited")

    def test_the_flag_without_only_is_refused_and_changes_nothing(self):
        self.publish({"a.py": "v1"})
        self.live("a.py", "v0")
        p = self.run_ins("--yes", "--adopt-old-history")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--only", p.stdout + p.stderr)
        self.assertEqual(self.live("a.py"), "v0")


class Wall(Base):
    FILES = {
        "no_ai_wall.py": "repo wall module",
        "no_ai_wall.sh": "repo wall helper",
        "no-ai-wall-guard.py": "repo wall hook",
        "settings.json": "{}",
        "settings.local.json": "{}",
        "tests/test_no_ai_wall_install.py": "wall test",
        "lane.sh": "lane v1",
    }

    def test_wall_and_settings_files_are_never_touched(self):
        self.publish(self.FILES)
        self.live("no_ai_wall.py", "live wall module")
        self.live("no-ai-wall-guard.py", "live wall hook")
        self.live("settings.json", "live settings")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.live("no_ai_wall.py"), "live wall module")
        self.assertEqual(self.live("no-ai-wall-guard.py"), "live wall hook")
        self.assertEqual(self.live("settings.json"), "live settings")
        self.assertIsNone(self.live("no_ai_wall.sh"))          # not even created
        self.assertIsNone(self.live("settings.local.json"))
        self.assertIsNone(self.live("tests/test_no_ai_wall_install.py"))
        self.assertEqual(self.live("lane.sh"), "lane v1")      # an ordinary file still installs

    def test_wall_files_are_listed_as_skipped_and_not_called_drift(self):
        self.publish(self.FILES)
        self.live("no_ai_wall.py", "live wall module")
        out = self.run_ins("--dry-run").stdout
        self.assertIn("skipped  no_ai_wall.py", out)
        self.assertNotIn("DRIFT    no_ai_wall.py", out)

    def test_wall_files_are_not_backed_up_or_read(self):
        self.publish(self.FILES)
        self.live("no_ai_wall.py", "live wall module")
        self.run_ins("--yes")
        backed = [p.name for p in (self.home / "state").rglob("*") if p.is_file()]
        self.assertNotIn("no_ai_wall.py", backed)
        self.assertNotIn("settings.json", backed)

    def test_the_name_rule(self):
        for name in ("no_ai_wall.py", "no_ai_wall.sh", "no-ai-wall-guard.py", "settings.json", "settings.local.json",
                     "tests/test_no_ai_wall_install.py", "x/no-ai-paths.txt"):
            self.assertTrue(ins.is_wall_file(name), name)
        for name in ("lane.sh", "install_global.py", "tests/test_lane_recycle.sh", "install_scripts.py"):
            self.assertFalse(ins.is_wall_file(name), name)


class BackupAndUndo(Base):
    def test_a_replaced_file_is_backed_up_and_undo_restores_everything(self):
        self.publish({"a.py": "a1", "new.py": "n1"})
        self.publish({"a.py": "a2"})
        self.live("a.py", "a1", 0o755)
        p = self.run_ins("--yes")
        self.assertEqual(self.live("a.py"), "a2")
        self.assertEqual(self.live("new.py"), "n1")
        bk = next((self.home / "state" / "scripts-install-backups").iterdir())
        self.assertEqual((bk / "files" / "scripts" / "a.py").read_text(), "a1")
        self.assertIn(str(bk), p.stdout)
        r = subprocess.run(["bash", str(bk / "undo.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.live("a.py"), "a1")
        self.assertIsNone(self.live("new.py"))   # a file the install created is removed again
        self.assertEqual(stat.S_IMODE(os.stat(self.home / "scripts" / "a.py").st_mode), 0o755)

    def test_nothing_is_backed_up_for_a_dry_run_or_a_refusal(self):
        self.publish({"a.py": "a1"})
        self.run_ins("--dry-run")
        self.run_ins(input="n\n")
        self.assertFalse((self.home / "state").exists())

    def test_a_failure_part_way_puts_every_file_back(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.publish({"a.py": "a2", "b.py": "b2"})
        self.live("a.py", "a1")
        self.live("b.py", "b1")
        real = ins.put
        calls = []

        def flaky(repo, home, rel, mode, sha):
            calls.append(rel)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(repo, home, rel, mode, sha)

        ins.put = flaky
        try:
            import io
            from contextlib import redirect_stdout
            out = io.StringIO()
            with redirect_stdout(out):
                code = ins.main(["--repo", str(self.work), "--home", str(self.home), "--yes"])   # fetches: the clone was made before the second publish
        finally:
            ins.put = real
        self.assertEqual(code, 2)
        self.assertIn("INSTALL FAILED", out.getvalue())
        self.assertIn("after undoing itself", out.getvalue())
        self.assertEqual(self.live("a.py"), "a1")
        self.assertEqual(self.live("b.py"), "b1")


class Source(Base):
    def test_it_fetches_origin_so_a_new_merge_is_installed(self):
        self.publish({"a.py": "a1"})
        self.run_ins("--yes")
        self.publish({"a.py": "a2"})          # merged on origin after the work checkout last fetched
        self.assertEqual(self.run_ins("--yes").returncode, 0)
        self.assertEqual(self.live("a.py"), "a2")

    def test_no_fetch_reads_what_the_checkout_already_has(self):
        self.publish({"a.py": "a1"})
        self.publish({"a.py": "a2"})          # the work checkout has not fetched this
        self.run_ins("--yes", "--no-fetch")
        self.assertEqual(self.live("a.py"), "a1")

    def test_the_working_tree_is_never_read(self):
        self.publish({"a.py": "from origin"})
        (self.work / TREE).mkdir(parents=True, exist_ok=True)
        (self.work / TREE / "a.py").write_text("uncommitted edit in the working tree")
        self.run_ins("--yes")
        self.assertEqual(self.live("a.py"), "from origin")

    def test_a_failed_fetch_changes_nothing_and_says_so(self):
        self.publish({"a.py": "a1"})
        shutil.rmtree(self.origin)
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("INSTALL FAILED", p.stdout)
        self.assertIsNone(self.live("a.py"))

    def test_a_folder_that_is_not_a_checkout_is_refused(self):
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--repo", str(self.home), "--home", str(self.home)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("INSTALL FAILED", p.stdout)

    def test_the_executable_bit_follows_the_repo(self):
        self.publish({"run.sh": "#!/bin/sh\n", "mod.py": "x"}, modes={"run.sh": 0o755})
        self.run_ins("--yes")
        self.assertTrue(os.access(self.home / "scripts" / "run.sh", os.X_OK))
        self.assertFalse(os.access(self.home / "scripts" / "mod.py", os.X_OK))

    def test_bytecode_caches_are_ignored(self):
        self.publish({"__pycache__/a.cpython-312.pyc": "junk", "a.py": "a1"})
        self.run_ins("--yes")
        self.assertIsNone(self.live("__pycache__/a.cpython-312.pyc"))

    def test_live_files_the_repo_does_not_have_are_left_alone(self):
        self.publish({"a.py": "a1"})
        self.live("only_here.py", "mine")
        self.run_ins("--yes")
        self.assertEqual(self.live("only_here.py"), "mine")

    def test_the_documented_one_line_command_works(self):
        """The command in the docstring and README: fetch, then run the copy of the script that sits on origin/main."""
        self.publish({"install_scripts.py": SCRIPT.read_text(), "a.py": "a1"})
        cmd = (f"git -C {self.work} fetch -q origin main && python3 -I <(git -C {self.work} show origin/main:{TREE}/install_scripts.py)"
               f" --repo {self.work} --home {self.home} --no-fetch --yes")
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env=GIT_ENV)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("INSTALL OK", p.stdout)
        self.assertEqual(self.live("a.py"), "a1")

    def test_the_documented_command_never_runs_git_against_the_local_clone(self):
        """A security review of the install command (16 Dec 2026): a lane can write the local clone's config and refs, and the command runs as a person. The
        documented command must make a fresh clone in a temp folder with no user git config, and name no path under ~/repos."""
        readme = (SCRIPT.parents[3] / "README.md").read_text()
        for name, text in (("README.md", readme), ("install_scripts.py", SCRIPT.read_text())):
            lines = [x for x in text.splitlines() if "install_scripts.py) " in x and "--no-fetch" in x]
            self.assertEqual(len(lines), 1, (name, lines))
            cmd = lines[0]
            self.assertIn("GIT_CONFIG_GLOBAL=/dev/null", cmd, name)
            self.assertIn("GIT_CONFIG_NOSYSTEM=1", cmd, name)
            self.assertIn("clone -q --no-checkout https://github.com/TortoiseWolfe/Claude_Commandz.git", cmd, name)
            self.assertIn('--repo "$T/r"', cmd, name)
            self.assertNotIn("~/repos", cmd, name)


class Confirm(Base):
    def test_no_leaves_everything_alone(self):
        self.publish({"a.py": "a1"})
        p = self.run_ins(input="n\n")
        self.assertEqual(p.returncode, 3)
        self.assertIsNone(self.live("a.py"))

    def test_end_of_input_counts_as_no(self):
        self.publish({"a.py": "a1"})
        self.assertEqual(self.run_ins(input="").returncode, 3)
        self.assertIsNone(self.live("a.py"))

    def test_yes_installs(self):
        self.publish({"a.py": "a1"})
        p = self.run_ins(input="y\n")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.live("a.py"), "a1")
        self.assertIn("INSTALL OK", p.stdout.strip().splitlines()[-1])

    def test_same_bytes_with_no_execute_bit_are_reinstalled_when_git_says_100755(self):
        """13 Dec 2026: report_line.py and lane_note.py were 100644, went in as mode 600, then became 100755 with their bytes unchanged; the blob match called them same."""
        self.publish({"run.py": "#!/usr/bin/env python3\nx", "doc.py": "d", "ok.sh": "o"}, modes={"run.py": 0o755, "ok.sh": 0o755})
        self.live("run.py", "#!/usr/bin/env python3\nx", mode=0o600)   # same bytes, no execute bit -> changed
        self.live("doc.py", "d", mode=0o600)                          # git says 100644: a mode 600 copy is fine -> same
        self.live("ok.sh", "o", mode=0o700)                           # same bytes, executable -> same
        p = self.run_ins("--dry-run")
        self.assertIn("changed  run.py", p.stdout)
        self.assertNotIn("doc.py", p.stdout.split("\n\n")[1])
        self.assertIn("1 changed, 2 same", p.stdout)
        self.assertEqual(self.run_ins("--yes").returncode, 0)
        self.assertTrue(os.access(self.home / "scripts" / "run.py", os.X_OK))
        self.assertIn("same     run.py", self.run_ins("--dry-run", "--list-same").stdout)

    def test_the_last_line_counts_every_class(self):
        self.publish({"a.py": "a1", "b.py": "b1"})
        self.live("b.py", "b1")
        last = self.run_ins("--yes").stdout.strip().splitlines()[-1]
        self.assertRegex(last, r"^INSTALL OK [0-9a-f]{7} new 1 changed 0 same 1 drift 0 held 0$")


LANE_LIKE = '#!/usr/bin/env bash\nNO_AI_WALL_SH="$HOME/.claude/no-ai-wall/no_ai_wall.sh"\n[ -r "$NO_AI_WALL_SH" ] || { echo refusing; exit 1; }\n'


class WallHome(Base):
    """6 Nov: a lane.sh that reads ~/.claude/no-ai-wall/no_ai_wall.sh was installed on a machine with no such folder and every
    lane.sh call refused to run. A script that needs the wall's home folder is held back until the folder is complete."""

    def wall_home(self, skip=(), empty=()):
        d = self.home / "no-ai-wall"
        d.mkdir(parents=True, exist_ok=True)
        for f in ins.WALL_HOME_FILES:
            if f not in skip:
                (d / f).write_text("" if f in empty else "x\n")

    def test_a_script_that_reads_the_wall_is_held_when_the_folder_is_missing(self):
        self.publish({"lane.sh": LANE_LIKE, "plain.py": "p1"})
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIsNone(self.live("lane.sh"))                    # not copied
        self.assertEqual(self.live("plain.py"), "p1")              # an ordinary script still goes in
        self.assertRegex(p.stdout, r"HELD\s+lane\.sh")
        self.assertIn("global/.claude/no-ai-wall/install.sh", p.stdout)
        self.assertIn("settings.json", p.stdout)                   # says what the wall install changes
        self.assertRegex(p.stdout.strip().splitlines()[-1], r"^INSTALL OK [0-9a-f]{7} new 1 changed 0 same 0 drift 0 held 1$")

    def test_the_help_names_the_exact_commit_to_install_the_wall_from(self):
        sha = self.publish({"lane.sh": LANE_LIKE})
        p = self.run_ins("--dry-run")
        self.assertIn(f"show {sha}:global/.claude/no-ai-wall/install.sh) {sha}", p.stdout)

    def test_an_incomplete_folder_still_holds_it(self):
        self.publish({"lane.sh": LANE_LIKE})
        self.wall_home(skip=("no-ai-wall-guard.py",))
        self.assertRegex(self.run_ins("--yes").stdout, r"HELD\s+lane\.sh.*no-ai-wall-guard\.py")
        self.assertIsNone(self.live("lane.sh"))

    def test_an_empty_wall_file_counts_as_missing(self):
        self.publish({"lane.sh": LANE_LIKE})
        self.wall_home(empty=("no_ai_wall.sh",))
        self.assertRegex(self.run_ins("--yes").stdout, r"HELD\s+lane\.sh")

    def test_a_complete_folder_lets_it_install(self):
        self.publish({"lane.sh": LANE_LIKE})
        self.wall_home()
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.live("lane.sh"), LANE_LIKE)
        self.assertNotIn("HELD", p.stdout)

    def locked_folder(self, skip=(), empty=()):
        d = self.home / "locked-wall"
        d.mkdir(parents=True, exist_ok=True)
        for f in ins.WALL_HOME_FILES:
            if f not in skip:
                (d / f).write_text("" if f in empty else "x\n")
        return str(d)

    def test_a_complete_locked_folder_counts_as_the_wall_home(self):
        # the OS lock (install_wall_lock.py) moves the wall out of ~/.claude/no-ai-wall into a root-owned folder
        self.assertEqual(ins.wall_home_missing(str(self.home), self.locked_folder()), [])

    def test_a_locked_folder_with_a_file_missing_or_empty_does_not_count(self):
        for kw in ({"skip": ("no_ai_wall.py",)}, {"empty": ("no-ai-wall-guard.py",)}):
            shutil.rmtree(self.home / "locked-wall", ignore_errors=True)
            self.assertEqual(ins.wall_home_missing(str(self.home), self.locked_folder(**kw)), sorted(ins.WALL_HOME_FILES, key=ins.WALL_HOME_FILES.index))

    def test_no_locked_folder_and_no_home_folder_lists_all_three(self):
        self.assertEqual(ins.wall_home_missing(str(self.home), str(self.home / "absent")), list(ins.WALL_HOME_FILES))

    def test_an_incomplete_home_folder_is_not_hidden_by_a_missing_locked_one(self):
        self.wall_home(skip=("no_ai_wall.sh",))
        self.assertEqual(ins.wall_home_missing(str(self.home), str(self.home / "absent")), ["no_ai_wall.sh"])

    def test_the_default_locked_folder_is_the_one_the_lock_installs_to(self):
        self.assertEqual(ins.LOCKED_WALL, "/usr/local/lib/afa-wall")

    def test_the_machines_locked_folder_is_read_only_for_the_machines_own_claude_folder(self):
        from unittest import mock
        locked = self.locked_folder()
        fake_home = self.home.parent / "fakehome"
        (fake_home / ".claude").mkdir(parents=True)
        with mock.patch.object(ins, "LOCKED_WALL", locked), mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            self.assertEqual(ins.wall_home_missing(str(fake_home / ".claude")), [])          # ~/.claude on this machine: the locked folder counts
            self.assertEqual(ins.wall_home_missing(str(self.home)), list(ins.WALL_HOME_FILES))  # any other --home (a test, a copy): never read

    def test_a_held_script_that_is_already_live_is_left_alone(self):
        self.publish({"lane.sh": "old\n"})
        self.live("lane.sh", "old\n")
        self.publish({"lane.sh": LANE_LIKE})
        self.run_ins("--yes")
        self.assertEqual(self.live("lane.sh"), "old\n")

    def test_the_repos_real_lane_sh_needs_the_wall_so_this_guard_covers_it(self):
        lane = HERE.parent / "lane.sh"
        self.assertTrue(lane.exists())
        self.assertTrue(ins.WALL_USE.search(lane.read_bytes()), "lane.sh no longer names the wall's home folder: update WALL_USE")

    def test_the_real_lane_sh_is_held_in_a_home_with_no_wall_folder(self):
        self.publish({"lane.sh": (HERE.parent / "lane.sh").read_text()})
        p = self.run_ins("--yes")
        self.assertRegex(p.stdout, r"HELD\s+lane\.sh")
        self.assertIsNone(self.live("lane.sh"))


class UnsafePaths(Base):
    def test_the_path_check(self):
        for bad in ("a\nb.py", "a\tb.py", "../x.py", "a/../x.py", "/etc/x", "a//b.py", "", "./x.py"):
            self.assertTrue(ins.unsafe_path(bad), repr(bad))
        for good in ("a.py", "tests/test_a.py", "dir/sub/b.sh"):
            self.assertFalse(ins.unsafe_path(good), repr(good))

    def test_a_file_with_a_newline_in_its_name_is_skipped_not_installed(self):
        self.publish({"ok.py": "o1", "evil\nremove\tx.py": "e1"})
        p = self.run_ins("--yes")
        self.assertEqual(self.live("ok.py"), "o1")
        self.assertIn("skipped", p.stdout)
        self.assertNotIn("\nremove\tx", p.stdout)
        manifests = list((self.home / "state").rglob("manifest.tsv"))
        self.assertEqual(len(manifests), 1)
        self.assertEqual(manifests[0].read_text().splitlines(), ["remove\tscripts/ok.py"])


FIXTURE_REL = "global/.claude/hooks/tests/fixtures/block-outbound.case.sh"
CASE = """case "$tool" in
  mcp__claude_ai_Gmail__create_draft|mcp__claude_ai_Gmail__update_draft)
    printf '%s' "$payload" | python3 "$guard" || exit 2 ;;
  mcp__claude_ai_Gmail__send_message) block "send" ;;
esac"""


GUARD_REL = "global/.claude/hooks/draft-recipient-guard.py"


class GuardCheck(Base):
    """The hand copy of the draft guard in <home>/hooks must be the repo's file; the installer is where both exist, so it refuses when they
    differ. These tests use a deliberately different guard file and fail if the check is taken out."""

    GOOD = "# guard v2\nprint('ok')\n"

    def repo_guard(self, text=GOOD):
        p = self.dev / GUARD_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return self.publish({"a.py": "a1"})

    def live_guard(self, text):
        p = self.home / "hooks" / "draft-recipient-guard.py"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_no_guard_anywhere_is_said_out_loud_and_installs_go_on(self):
        self.repo_guard()
        p = self.run_ins("--yes")
        self.assertIn("guard check: not run", p.stdout)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.live("a.py"), "a1")

    def test_an_equal_hand_copy_passes(self):
        self.repo_guard()
        self.live_guard(self.GOOD)
        p = self.run_ins("--yes")
        self.assertIn("guard check: ok", p.stdout)
        self.assertEqual(self.live("a.py"), "a1")

    def test_a_different_hand_copy_refuses_and_changes_nothing(self):
        self.repo_guard()
        self.live_guard("# guard v1 PRIVATE-MARK\nprint('stale')\n")
        for args in (("--yes",), ("--dry-run",)):
            p = self.run_ins(*args)
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("INSTALL FAILED", p.stdout)
            self.assertIn("differs from " + GUARD_REL, p.stdout)
            self.assertIsNone(self.live("a.py"))
            self.assertFalse((self.home / "state").exists())
            self.assertNotIn("PRIVATE-MARK", p.stdout + p.stderr)  # the guard is never printed
            self.assertNotIn("stale", p.stdout + p.stderr)

    def test_a_one_byte_difference_refuses(self):
        self.repo_guard()
        self.live_guard(self.GOOD + " ")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIsNone(self.live("a.py"))

    def test_a_hand_copy_with_no_guard_in_the_repo_refuses(self):
        self.publish({"a.py": "a1"})  # no guard in the repo
        self.live_guard(self.GOOD)
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("cannot be read", p.stdout)
        self.assertIsNone(self.live("a.py"))

    def test_a_wrapper_with_no_guard_beside_it_refuses(self):
        self.repo_guard()
        (self.home / "hooks").mkdir()
        (self.home / "hooks" / "block-outbound.sh").write_text("#!/bin/bash\n" + CASE + "\n")
        self.dev_fixture = self.dev / FIXTURE_REL
        self.dev_fixture.parent.mkdir(parents=True, exist_ok=True)
        self.dev_fixture.write_text("#!/bin/bash\n" + CASE + "\n")
        self.publish({"a.py": "a2"})
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("does not, so every Gmail draft would be refused", p.stdout)
        self.assertIsNone(self.live("a.py"))


class WrapperCheck(Base):
    """The live wrapper (private header, so it is not in the repo) must carry the same case block as the fixture CI tests; the installer
    is where both exist, so it refuses when they differ. A test that compared the fixture with itself in CI could never fail."""

    def fixture(self, text):
        p = self.dev / FIXTURE_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return self.publish({"a.py": "a1"})

    def wrapper(self, text):
        p = self.home / "hooks" / "block-outbound.sh"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_no_live_wrapper_is_said_out_loud_and_installs_go_on(self):
        self.fixture("#!/bin/bash\n" + CASE + "\n")
        p = self.run_ins("--yes")
        self.assertIn("wrapper check: not run", p.stdout)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.live("a.py"), "a1")

    def test_equal_case_blocks_pass_whatever_else_the_files_say(self):
        self.fixture("#!/bin/bash\n# stand-in\n" + CASE + "\n")
        self.wrapper("#!/bin/bash\n# a long private history\nexit_early_rules\n" + CASE + "\nif [ x ]; then block mta; fi\n")
        (self.dev / GUARD_REL).parent.mkdir(parents=True, exist_ok=True)
        (self.dev / GUARD_REL).write_text("# g\n")
        self.publish({"a.py": "a1"})
        (self.home / "hooks" / "draft-recipient-guard.py").write_text("# g\n")
        p = self.run_ins("--yes")
        self.assertIn("wrapper check: ok", p.stdout)
        self.assertEqual(self.live("a.py"), "a1")

    def test_a_different_case_block_refuses_and_changes_nothing(self):
        self.fixture("#!/bin/bash\n" + CASE + "\n")
        self.wrapper("#!/bin/bash\n# PRIVATE-MARK history\n" + CASE.replace("exit 2", "exit 0") + "\n")
        for args in (("--yes",), ("--dry-run",)):
            p = self.run_ins(*args)
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("INSTALL FAILED", p.stdout)
            self.assertIn("differs from " + FIXTURE_REL, p.stdout)
            self.assertIsNone(self.live("a.py"))
            self.assertFalse((self.home / "state").exists())
            self.assertNotIn("PRIVATE-MARK", p.stdout + p.stderr)  # the wrapper is never printed
            self.assertNotIn("exit 0", p.stdout + p.stderr)

    def test_a_wrapper_with_no_case_block_refuses(self):
        self.fixture("#!/bin/bash\n" + CASE + "\n")
        self.wrapper("#!/bin/bash\necho hi\n")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("has no case block", p.stdout)
        self.assertIsNone(self.live("a.py"))

    def test_a_fixture_that_cannot_be_read_refuses_when_a_wrapper_exists(self):
        self.publish({"a.py": "a1"})  # no fixture in the repo
        self.wrapper("#!/bin/bash\n" + CASE + "\n")
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("cannot be read", p.stdout)
        self.assertIsNone(self.live("a.py"))

    def test_the_repos_own_fixture_has_a_case_block(self):
        text = (HERE.parent.parent / "hooks" / "tests" / "fixtures" / "block-outbound.case.sh").read_text()
        block = ins.case_block(text)
        self.assertIsNotNone(block)
        self.assertIn("draft-recipient-guard.py", block)
        self.assertIn("mcp__claude_ai_Gmail__send_message", block)


class Docs(unittest.TestCase):
    def test_the_readme_gives_the_command(self):
        text = (HERE.parent.parent.parent.parent / "README.md").read_text()
        self.assertIn("install_scripts.py", text)
        self.assertIn("clone -q --no-checkout https://github.com/TortoiseWolfe/Claude_Commandz.git", text)

    def test_the_repo_instructions_name_the_installer(self):
        text = (HERE.parent.parent.parent.parent / "CLAUDE.md").read_text()
        self.assertIn("install_scripts.py", text)


PLACEHOLDER_GUARD = 'import sys\nSELF = "owner@example.com"\nprint(SELF)\n'
READING_GUARD = 'import sys\nSELF = None  # read at run time from ~/.config/afa/identity-guard.json\nprint(SELF)\n'


class Gate(GuardCheck):
    """While the draft guard at the ref still carries the placeholder address and does not read identity-guard.json, the installer
    refuses with exit 4 and changes nothing. The pass cases prove it lifts itself once the guard reads the private file."""

    def run_ins(self, *args, input=None):
        env = {k: v for k, v in GIT_ENV.items() if k != "INSTALL_GATE_OVERRIDE"}
        env.update(getattr(self, "extra_env", {}))
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "--repo", str(self.work), "--home", str(self.home), *args],
                              capture_output=True, text=True, input=input if input is not None else "", env=env)

    def test_a_placeholder_guard_is_refused_with_exit_4_and_nothing_changes(self):
        self.repo_guard(PLACEHOLDER_GUARD)
        for args in (("--yes",), ("--dry-run",)):
            p = self.run_ins(*args)
            self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
            self.assertIn("INSTALL FAILED", p.stdout)
            self.assertIn("identity-guard.json", p.stdout)
        self.assertIsNone(self.live("a.py"))

    def test_a_guard_that_reads_the_private_file_installs(self):
        self.repo_guard(READING_GUARD)
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("gate: ok", p.stdout)
        self.assertEqual(self.live("a.py"), "a1")

    def test_a_guard_with_the_placeholder_that_also_reads_the_file_installs(self):
        self.repo_guard(PLACEHOLDER_GUARD + "# falls back to ~/.config/afa/identity-guard.json\n")
        self.assertEqual(self.run_ins("--yes").returncode, 0)

    def test_a_person_can_override_it_and_it_says_so(self):
        self.repo_guard(PLACEHOLDER_GUARD)
        self.extra_env = {"INSTALL_GATE_OVERRIDE": "1"}
        p = self.run_ins("--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("OVERRIDDEN", p.stdout)


HOOKS = "global/.claude/hooks"


class Guards(Base):
    """--guards: the weekly guard install (his words, 23 Dec 2026: "One weekly script for installing guards: yes.")."""

    def put_repo(self, files, modes=None):
        """Like publish, with paths under global/.claude."""
        for rel, text in files.items():
            p = self.dev / "global/.claude" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            os.chmod(p, (modes or {}).get(rel, 0o644))
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "c")
        self.git(self.dev, "push", "-q", "origin", "main")
        if not self.work.exists():
            self.sh("git", "clone", "-q", str(self.origin), str(self.work))
        else:
            self.git(self.work, "fetch", "-q", "origin")

    def home_file(self, rel, text=None):
        p = self.home / rel
        if text is None:
            return p.read_text() if p.exists() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def two_versions(self):
        self.put_repo({"hooks/g.py": "x = 1\n", "scripts/redact_view.py": "y = 1\n", "scripts/other.py": "z = 1\n"})
        self.put_repo({"hooks/g.py": 'x = 2\nq = "decision_quotes.py"\n', "scripts/redact_view.py": "y = 2\n",
                       "scripts/decision_quotes.py": "d = 1\n", "scripts/other.py": "z = 2\n",
                       "hooks/unarmed.py": "u = 1\n", "hooks/tests/test_g.py": "t = 1\n"})
        self.home_file("hooks/g.py", "x = 1\n")
        self.home_file("scripts/redact_view.py", "y = 1\n")
        self.home_file("scripts/other.py", "z = 1\n")
        self.home_file("settings.json", "{}")

    def test_lists_first_then_installs_only_guard_files(self):
        self.two_versions()
        dry = self.run_ins("--guards", "--dry-run")
        self.assertIn("changed  hooks/g.py", dry.stdout)
        self.assertIn("new      scripts/decision_quotes.py", dry.stdout)
        self.assertIn("not live hooks/unarmed.py", dry.stdout)
        self.assertEqual(self.home_file("hooks/g.py"), "x = 1\n")
        p = self.run_ins("--guards", "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("x = 2", self.home_file("hooks/g.py"))
        self.assertEqual(self.home_file("scripts/redact_view.py"), "y = 2\n")
        self.assertEqual(self.home_file("scripts/decision_quotes.py"), "d = 1\n")
        self.assertEqual(self.home_file("scripts/other.py"), "z = 1\n")  # no hook loads it
        self.assertEqual(self.home_file("settings.json"), "{}")
        self.assertIsNone(self.home_file("hooks/unarmed.py"))
        self.assertIsNone(self.home_file("hooks/tests/test_g.py"))

    def test_the_undo_puts_hooks_and_helpers_back(self):
        self.two_versions()
        self.run_ins("--guards", "--yes")
        (undo,) = (self.home / "state/scripts-install-backups").glob("*/undo.sh")
        self.sh("bash", str(undo))
        self.assertEqual(self.home_file("hooks/g.py"), "x = 1\n")
        self.assertEqual(self.home_file("scripts/redact_view.py"), "y = 1\n")
        self.assertIsNone(self.home_file("scripts/decision_quotes.py"))

    def test_no_answer_changes_nothing(self):
        self.two_versions()
        self.assertEqual(self.run_ins("--guards").returncode, 3)
        self.assertEqual(self.home_file("hooks/g.py"), "x = 1\n")

    def test_a_local_edit_is_left_alone(self):
        self.two_versions()
        self.home_file("hooks/g.py", "x = 'mine'\n")
        p = self.run_ins("--guards", "--yes")
        self.assertIn("DRIFT    hooks/g.py", p.stdout)
        self.assertEqual(self.home_file("hooks/g.py"), "x = 'mine'\n")

    def test_one_held_file_means_nothing_is_installed(self):
        for bad in ("def (:\n", 'a = "someone@example.com"\n'):
            with self.subTest(bad=bad):
                self.setUp()
                self.put_repo({"hooks/g.py": "x = 1\n", "hooks/h.py": "h = 1\n"})
                self.put_repo({"hooks/g.py": bad, "hooks/h.py": "h = 2\n"})
                self.home_file("hooks/g.py", "x = 1\n")
                self.home_file("hooks/h.py", "h = 1\n")
                p = self.run_ins("--guards", "--yes")
                self.assertEqual(p.returncode, 1)
                self.assertIn("HELD     hooks/g.py", p.stdout)
                self.assertEqual(self.home_file("hooks/h.py"), "h = 1\n")

    def test_wall_files_are_skipped(self):
        self.put_repo({"hooks/wall_cleanup.py": "w = 1\n", "hooks/no-ai-wall-guard.py": "w = 1\n"})
        self.home_file("hooks/wall_cleanup.py", "w = 0\n")
        p = self.run_ins("--guards", "--yes")
        self.assertIn("skipped  hooks/wall_cleanup.py", p.stdout)
        self.assertEqual(self.home_file("hooks/wall_cleanup.py"), "w = 0\n")

    def test_refuses_a_commit_that_is_not_merged(self):
        self.put_repo({"hooks/g.py": "x = 1\n"})
        self.git(self.work, "checkout", "-q", "-b", "side")
        (self.work / "global/.claude/hooks/g.py").write_text("x = 9\n")
        self.git(self.work, "commit", "-qam", "side")
        p = self.run_ins("--guards", "--yes", "--ref", "side")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not on origin/main", p.stdout)
        self.assertIsNone(self.home_file("hooks/g.py"))

    def test_a_bad_copy_is_caught_by_the_hash_check_and_undone(self):
        self.two_versions()
        real = ins.put

        def broken(repo, home, rel, mode, sha, prefix="scripts/"):
            real(repo, home, rel, mode, sha, prefix)
            if rel == "hooks/g.py":
                (Path(home) / rel).write_text("half")

        with mock.patch.object(ins, "put", broken), contextlib.redirect_stdout(io.StringIO()) as out:
            rc = ins.main(["--repo", str(self.work), "--home", str(self.home), "--guards", "--yes", "--no-fetch"])
        self.assertEqual(rc, 2)
        self.assertIn("hash check failed", out.getvalue())
        self.assertEqual(self.home_file("hooks/g.py"), "x = 1\n")
        self.assertEqual(self.home_file("scripts/redact_view.py"), "y = 1\n")


class GuardHelpers(unittest.TestCase):
    """A script that a hook starts loading must be in GUARD_HELPERS, or --guards would leave it old."""

    # Named by a hook in quotes, but as a name the hook allows or refuses, not a file it loads.
    NAMED_NOT_LOADED = {"calendar_api.py", "gmail_api.py", "lane_merge.py", "merge_gate.py", "sound_yes.py", "clip_put.sh", "lane.sh", "muse_poll.sh"}

    def test_every_script_a_hook_loads_is_listed(self):
        claude = HERE.parent.parent
        scripts = [p.name for p in (claude / "scripts").iterdir() if p.suffix in (".py", ".sh")]
        loaded = set()
        for hook in [*(claude / "hooks").iterdir(), *(claude / "scripts" / n for n in ins.GUARD_HELPERS)]:
            if hook.suffix in (".py", ".sh"):
                data = hook.read_bytes()
                loaded |= {s for s in scripts if ins.loads(data, s)}
        missing = loaded - set(ins.GUARD_HELPERS) - self.NAMED_NOT_LOADED
        self.assertEqual(missing, set())
        self.assertEqual(set(ins.GUARD_HELPERS) - set(scripts), set())

if __name__ == "__main__":
    unittest.main()
