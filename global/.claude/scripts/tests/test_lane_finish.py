"""Tests for lane_finish.py (issue 131): real git repos, bare origin with insteadOf, fake gh on PATH."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import lane_finish  # noqa: E402

SCRIPT = SCRIPTS / "lane_finish.py"

FAKE_GH = """#!/usr/bin/env bash
set -eu
log="${FAKE_GH_LOG:?}"
printf '%s\\0' "$@" >>"$log"
printf '===END===\\0' >>"$log"
if [ "${1:-}" = "pr" ] && [ "${2:-}" = "list" ]; then
  if [ -n "${FAKE_GH_LIST_OUT:-}" ]; then
    printf '%s\\n' "$FAKE_GH_LIST_OUT"
  fi
  exit 0
fi
if [ "${1:-}" = "pr" ] && [ "${2:-}" = "create" ]; then
  if [ -n "${FAKE_GH_CREATE_FAIL:-}" ]; then
    printf '%s\\n' "$FAKE_GH_CREATE_FAIL" >&2
    exit 1
  fi
  printf '%s\\n' "${FAKE_GH_CREATE_URL:-https://github.com/TortoiseWolfe/x/pull/9}"
  exit 0
fi
exit 1
"""


class ParseRemoteTests(unittest.TestCase):
    def test_parse_remote_variants(self):
        self.assertEqual(
            lane_finish.parse_remote("git@github.com:TortoiseWolfe/Claude_Commandz.git"),
            ("TortoiseWolfe", "Claude_Commandz"),
        )
        self.assertEqual(
            lane_finish.parse_remote("git@github.com:TortoiseWolfe/Claude_Commandz"),
            ("TortoiseWolfe", "Claude_Commandz"),
        )
        self.assertEqual(
            lane_finish.parse_remote("https://github.com/TortoiseWolfe/x.git"),
            ("TortoiseWolfe", "x"),
        )
        self.assertEqual(
            lane_finish.parse_remote("https://github.com/TortoiseWolfe/x"),
            ("TortoiseWolfe", "x"),
        )
        self.assertEqual(
            lane_finish.parse_remote("git@github.com:OtherOrg/client-repo.git"),
            ("OtherOrg", "client-repo"),
        )
        self.assertEqual(
            lane_finish.parse_remote("https://github.com/OtherOrg/client-repo"),
            ("OtherOrg", "client-repo"),
        )
        for junk in (
            "",
            None,
            "not-a-url",
            "/tmp/bare.git",
            "https://gitlab.com/TortoiseWolfe/x.git",
            "https://github.com/TortoiseWolfe",
            "https://github.com/TortoiseWolfe/x/extra",
            "git@github.com:TortoiseWolfe",
            "http://github.com/TortoiseWolfe/x.git",
        ):
            self.assertIsNone(lane_finish.parse_remote(junk), repr(junk))


class LaneFinishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.repos = self.home / "repos"
        self.worktrees = self.repos / ".worktrees"
        self.main_wt = self.repos / "x"
        self.bare = self.root / "bare.git"
        self.wt = self.worktrees / "x--topic"
        self.hand = self.home / ".claude" / "state" / "lanes" / "2026-12-17-topic"
        self.bin = self.root / "bin"
        self.gh_log = self.root / "gh.log"

        for d in (self.worktrees, self.main_wt, self.hand, self.bin):
            d.mkdir(parents=True, exist_ok=True)

        gh_path = self.bin / "gh"
        gh_path.write_text(FAKE_GH, encoding="utf-8")
        gh_path.chmod(0o755)

        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(self.bare)], check=True)
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(self.main_wt)], check=True)
        self._git(self.main_wt, "config", "user.name", "Lane Tester")
        self._git(self.main_wt, "config", "user.email", "tester@example.invalid")
        (self.main_wt / "README.md").write_text("init\n", encoding="utf-8")
        self._git(self.main_wt, "add", "-A")
        self._git(self.main_wt, "commit", "-q", "-m", "initial")
        self._git(self.main_wt, "remote", "add", "origin", str(self.bare))
        self._git(self.main_wt, "push", "-q", "-u", "origin", "main")
        self._git(self.main_wt, "remote", "set-head", "origin", "main")
        self._git(self.main_wt, "worktree", "add", "-q", "-b", "topic", str(self.wt), "origin/main")
        self._git(self.wt, "config", "remote.origin.url", "https://github.com/TortoiseWolfe/x.git")
        # The redirect lives in the test home's global config: a repo-local url.* setting is refused by design.
        (self.home / ".gitconfig").write_text(
            f'[url "{self.bare}"]\n\tinsteadOf = https://github.com/TortoiseWolfe/x.git\n', encoding="utf-8"
        )

    def _refused_with(self, reason_start):
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith(f"FAILED lane_finish: {reason_start}"), lines[0])
        self.assertIn("refused:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def _git(self, cwd, *args, check=True):
        env = {**os.environ, "HOME": str(self.home)}
        return subprocess.run(["git", "-C", str(cwd), *args], check=check, capture_output=True, text=True, env=env)

    def _commit_on_main(self, rel_path, content):
        target = self.main_wt / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self._git(self.main_wt, "add", "-A")
        self._git(self.main_wt, "commit", "-q", "-m", f"add {rel_path}")
        self._git(self.main_wt, "push", "-q", "origin", "main")
        self._git(self.wt, "reset", "-q", "--hard", "origin/main")

    def _gh_calls(self):
        if not self.gh_log.exists():
            return []
        raw = self.gh_log.read_bytes()
        calls = []
        for chunk in raw.split(b"===END===\x00"):
            if not chunk:
                continue
            parts = [p.decode("utf-8", errors="replace") for p in chunk.split(b"\x00") if p != b""]
            if parts:
                calls.append(parts)
        return calls

    def _bare_has_branch(self, branch):
        r = self._git(self.bare, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
        return r.returncode == 0

    def _run_finish(self, engine="agy", worktree=None, hand=None, name="topic", rc=0, checks_timeout=None, extra_env=None):
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{os.environ.get('PATH', '')}",
            "FAKE_GH_LOG": str(self.gh_log),
        }
        if extra_env:
            env.update(extra_env)
        argv = [
            sys.executable,
            "-I",
            str(SCRIPT),
            "--engine",
            engine,
            "--dir",
            str(worktree or self.wt),
            "--hand",
            str(hand or self.hand),
            "--name",
            name,
            "--rc",
            str(rc),
        ]
        if checks_timeout is not None:
            argv.extend(["--checks-timeout", str(checks_timeout)])
        return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)

    def test_happy_path(self):
        (self.wt / "feature.txt").write_text("new feature\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n\nImplemented feature.\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)

        msg = self._git(self.wt, "log", "-1", "--format=%B").stdout
        self.assertEqual(msg.splitlines()[0], "did the thing")
        self.assertIn("Lane topic, engine agy. Committed and pushed by lane_finish.py (no model).", msg)

        self.assertTrue(self._bare_has_branch("topic"))
        wt_sha = self._git(self.wt, "rev-parse", "HEAD").stdout.strip()
        bare_sha = self._git(self.bare, "rev-parse", "refs/heads/topic").stdout.strip()
        self.assertEqual(wt_sha, bare_sha)

        calls = self._gh_calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:2], ["pr", "list"])
        create = calls[1]
        self.assertEqual(create[:2], ["pr", "create"])
        self.assertEqual(create[create.index("--repo") + 1], "TortoiseWolfe/x")
        self.assertEqual(create[create.index("--base") + 1], "main")
        self.assertEqual(create[create.index("--head") + 1], "topic")
        self.assertEqual(create[create.index("--title") + 1], "did the thing")
        body = create[create.index("--body") + 1]
        self.assertIn("DONE did the thing", body)
        self.assertIn("Opened by lane_finish.py after the agy lane topic ended cleanly; no Claude lane was started for this step.", body)

        report_lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(report_lines[0], "DONE did the thing")
        self.assertEqual(report_lines[-1], "PR: https://github.com/TortoiseWolfe/x/pull/9")
        finish_log = (self.hand / "finish.log").read_text(encoding="utf-8")
        self.assertIn("pr opened: https://github.com/TortoiseWolfe/x/pull/9", finish_log)

    def test_rc_nonzero_skips(self):
        (self.wt / "feature.txt").write_text("x\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish(rc=1)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_report_blocked_skips(self):
        (self.wt / "feature.txt").write_text("x\n", encoding="utf-8")
        (self.hand / "report.md").write_text("BLOCKED need credentials\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_main_checkout_skips(self):
        (self.main_wt / "feature.txt").write_text("x\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish(worktree=self.main_wt)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_branch_main_skips(self):
        self._git(self.main_wt, "checkout", "-q", "--detach", "main")
        wt_main = self.worktrees / "x--main"
        self._git(self.main_wt, "worktree", "add", "-q", str(wt_main), "main")
        (wt_main / "feature.txt").write_text("x\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish(worktree=wt_main)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_other_owner_skips_without_push(self):
        self._git(self.wt, "config", "remote.origin.url", "https://github.com/ClientOrg/x.git")
        (self.wt / "feature.txt").write_text("x\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip: owner ClientOrg is not ours", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_nothing_to_publish_skips(self):
        (self.hand / "report.md").write_text("DONE nothing changed\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        self.assertIn("skip: nothing to publish", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_env_file_refused_with_failed_line1_and_no_push(self):
        (self.wt / ".env").write_text("SECRET=123\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n\nDetails.\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])

        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish:"))
        self.assertTrue(lines[0].endswith("| the diff is left in the worktree"))
        self.assertEqual(lines[1], "DONE did the thing")
        self.assertIn("refused:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_global_claude_scripts_allowed(self):
        target = self.wt / "global" / ".claude" / "scripts" / "a.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("print('ok')\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE added script\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self._bare_has_branch("topic"))
        self.assertEqual(len(self._gh_calls()), 2)
        self.assertIn("pr opened:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_root_claude_settings_refused(self):
        (self.wt / ".claude").mkdir(parents=True, exist_ok=True)
        (self.wt / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish: unsafe path under restricted directory:"))
        self.assertIn("refused:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_root_claude_hooks_refused(self):
        (self.wt / ".claude" / "hooks").mkdir(parents=True, exist_ok=True)
        (self.wt / ".claude" / "hooks" / "x.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])
        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish: unsafe path under restricted directory:"))
        self.assertIn("refused:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_root_claude_commands_allowed(self):
        (self.wt / ".claude" / "commands").mkdir(parents=True, exist_ok=True)
        (self.wt / ".claude" / "commands" / "x.md").write_text("# cmd\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE added command\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self._bare_has_branch("topic"))
        self.assertEqual(len(self._gh_calls()), 2)

    def test_director_check_failing_refused_and_writes_checks_log(self):
        self._commit_on_main(
            ".claude/director.json",
            json.dumps({"checks": {"unit": "printf 'line1\\nline2\\nboom\\n'; exit 3"}}),
        )
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])

        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish: check unit failed (exit 3) | the diff is left in the worktree"))
        self.assertEqual(lines[1], "DONE did the thing")
        checks_log = (self.hand / "finish-checks.log").read_text(encoding="utf-8")
        self.assertIn("boom", checks_log)
        self.assertIn("refused: check unit failed (exit 3)", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_director_check_passing_runs_and_publishes(self):
        marker = self.root / "check-ran.marker"
        self._commit_on_main(
            ".claude/director.json",
            json.dumps({"checks": {"unit": f"touch '{marker}'"}}),
        )
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertTrue(marker.exists())
        self.assertTrue(self._bare_has_branch("topic"))
        self.assertEqual(len(self._gh_calls()), 2)

    def test_director_diff_is_refused_outright(self):
        self._commit_on_main(
            ".claude/director.json",
            json.dumps({"checks": {"unit": "exit 3"}}),
        )
        (self.wt / ".claude" / "director.json").write_text(
            json.dumps({"checks": {"unit": "true"}}),
            encoding="utf-8",
        )
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self._bare_has_branch("topic"))
        self.assertEqual(self._gh_calls(), [])

        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish: unsafe path under restricted directory: .claude/director.json"))
        self.assertEqual(lines[1], "DONE did the thing")
        self.assertIn("refused: unsafe path", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_existing_open_pr_does_not_call_pr_create(self):
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")

        r = self._run_finish(extra_env={"FAKE_GH_LIST_OUT": "https://github.com/TortoiseWolfe/x/pull/42"})
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self._bare_has_branch("topic"))

        calls = self._gh_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ["pr", "list"])
        finish_log = (self.hand / "finish.log").read_text(encoding="utf-8")
        self.assertIn("pr exists: https://github.com/TortoiseWolfe/x/pull/42", finish_log)

    def test_push_failure_refused(self):
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        hook = self.bare / "hooks" / "pre-receive"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self._gh_calls(), [])

        lines = (self.hand / "report.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("FAILED lane_finish: push failed:"))
        self.assertTrue(lines[0].endswith("| the diff is left in the worktree"))
        self.assertEqual(lines[1], "DONE did the thing")
        self.assertIn("refused: push failed:", (self.hand / "finish.log").read_text(encoding="utf-8"))

    def test_failed_base_fetch_refused_with_no_push(self):
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        shutil.rmtree(self.bare)

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        self._refused_with("base fetch failed:")

    def test_base_is_fetched_fresh_into_private_ref(self):
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        self._commit_on_main("other.txt", "later\n")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)
        fresh = self._git(self.wt, "rev-parse", "refs/lane-finish/topic-base").stdout.strip()
        main_sha = self._git(self.bare, "rev-parse", "refs/heads/main").stdout.strip()
        self.assertEqual(fresh, main_sha)

    def test_unsafe_repo_local_git_settings_refused(self):
        for key, value in (
            ("core.hooksPath", "/tmp/evil"),
            ("alias.push", "!true"),
            ("url.https://evil.invalid/.insteadOf", "https://github.com/"),
        ):
            with self.subTest(key=key):
                self._git(self.wt, "config", key, value)
                (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
                (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
                (self.hand / "finish.log").unlink(missing_ok=True)
                r = self._run_finish()
                self.assertEqual(r.returncode, 0)
                self._refused_with("unsafe git setting in the repo's own config:")
                self._git(self.wt, "config", "--unset-all", key)

    def test_only_the_commit_checks_own_include_is_accepted(self):
        check = self.home / ".local" / "share" / "commit-check"
        check.mkdir(parents=True)
        ours = check.resolve() / "override.gitconfig"
        good = '[core]\n\thooksPath = "%s"\n' % (check.resolve() / "hooks")          # listed only if includes were followed
        ours.write_text(good, encoding="utf-8")
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        for values in (("/tmp/evil",), (str(ours), "/tmp/evil"), ("/tmp/evil", str(ours))):
            with self.subTest(values=values):
                for value in values:
                    self._git(self.wt, "config", "--add", "include.path", value)
                (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
                (self.hand / "finish.log").unlink(missing_ok=True)
                self.assertEqual(self._run_finish().returncode, 0)
                self._refused_with("unsafe git setting in the repo's own config: include.path")
                self._git(self.wt, "config", "--unset-all", "include.path")
        self._git(self.wt, "config", "include.path", str(ours))
        for text in (good + "\tfsmonitor = /tmp/evil\n", "[core]\n\thooksPath = /tmp/evil\n", ""):
            with self.subTest(text=text):
                ours.write_text(text, encoding="utf-8")
                (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
                (self.hand / "finish.log").unlink(missing_ok=True)
                self.assertEqual(self._run_finish().returncode, 0)
                self._refused_with("unsafe git setting in the repo's own config: include.path")
        ours.write_text(good, encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        self.assertEqual(self._run_finish().returncode, 0)
        self.assertTrue(self._bare_has_branch("topic"), (self.hand / "report.md").read_text(encoding="utf-8"))

    def test_only_graphifys_own_merge_driver_is_accepted(self):
        tool = str(self.home / ".local" / "share" / "uv" / "tools" / "graphifyy" / "bin") + "/"
        tail = " merge-driver %O %A %B"
        ours = tool + "python3 -m graphify" + tail
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        refused = (
            ("merge.graphify.driver", (ours + "; touch /tmp/x",)),
            ("merge.graphify.driver", ("/tmp/evil/python3 -m graphify" + tail,)),
            ("merge.graphify.driver", ("/tmp/evil", ours)),
            ("merge.graphify.driver", (ours, "/tmp/evil")),
            ("merge.graphify.driver", (ours + "\n/tmp/evil",)),
            ("merge.Graphify.driver", (ours,)),
            ("merge.union-merge.driver", (ours,)),
        )
        for key, values in refused:
            with self.subTest(key=key, values=values):
                for value in values:
                    self._git(self.wt, "config", "--add", key, value)
                (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
                (self.hand / "finish.log").unlink(missing_ok=True)
                self.assertEqual(self._run_finish().returncode, 0)
                self._refused_with("unsafe git setting in the repo's own config: merge.")
                self._git(self.wt, "config", "--unset-all", key)
        # a case variant beside graphify's own line is still another driver
        self._git(self.wt, "config", "merge.graphify.driver", ours)
        self._git(self.wt, "config", "merge.GRAPHIFY.driver", "/tmp/evil")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        self.assertEqual(self._run_finish().returncode, 0)
        self._refused_with("unsafe git setting in the repo's own config: merge.graphify.driver")
        self._git(self.wt, "config", "--unset-all", "merge.GRAPHIFY.driver")
        self._git(self.wt, "config", "merge.graphify.name", "graphify graph.json union merge")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        self.assertEqual(self._run_finish().returncode, 0)
        self.assertTrue(self._bare_has_branch("topic"), (self.hand / "report.md").read_text(encoding="utf-8"))

    def test_the_tree_scan_runs_on_the_real_gitleaks(self):
        # CI puts the pinned release in /opt/gitleaks, off PATH so no other test changes; a machine without it fails here, never skips.
        exe = shutil.which("gitleaks") or "/opt/gitleaks/gitleaks"
        self.assertTrue(os.access(exe, os.X_OK), "this test needs the real gitleaks, on PATH or in /opt/gitleaks")
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        path = os.path.dirname(exe) + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, {"PATH": path, "HOME": str(self.home)}):
            # an unknown flag makes gitleaks exit non-zero, which reads as a finding (issue 635)
            self.assertIsNone(lane_finish._check_safety(self.wt, "origin/main", str(self.hand)))
            made_up = "gh" + "p_" + hashlib.sha1(b"not a real token").hexdigest()[:36]     # built here so no literal sits in the repo
            (self.wt / "settings.txt").write_text("token = %s\n" % made_up, encoding="utf-8")
            self.assertEqual(lane_finish._check_safety(self.wt, "origin/main", str(self.hand)), "gitleaks found a possible secret")

    def test_the_one_checkout_case_reads_the_same_file_twice(self):
        lone = self.home / "lone"
        subprocess.run(["git", "init", "-q", str(lone)], check=True)
        ours = os.path.join(os.path.realpath(self.home), "check", "override.gitconfig")
        os.makedirs(os.path.dirname(ours))
        with open(ours, "w", encoding="utf-8") as fh:
            fh.write('[core]\n\thooksPath = "%s"\n' % os.path.join(os.path.dirname(ours), "hooks"))
        self._git(lone, "config", "include.path", ours)
        with mock.patch.dict(os.environ, {"COMMIT_CHECK_HOME": os.path.dirname(ours), "HOME": str(self.home)}):
            self.assertIsNone(lane_finish._check_repo_git_config(lone, lone / ".git", lone / ".git"))
            self._git(lone, "config", "--add", "include.path", "/tmp/evil")
            self.assertIn("include.path", lane_finish._check_repo_git_config(lone, lone / ".git", lone / ".git"))

    def test_benign_repo_local_git_setting_allowed(self):
        self._git(self.wt, "config", "user.name", "Lane Tester")
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self._bare_has_branch("topic"))

    def test_ci_and_hook_config_paths_refused(self):
        for rel in (
            ".github/workflows/ci.yml",
            ".gitleaks.toml",
            ".gitattributes",
            ".husky/pre-commit",
            ".claude/director.json",
        ):
            with self.subTest(path=rel):
                target = self.wt / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("x\n", encoding="utf-8")
                (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
                (self.hand / "finish.log").unlink(missing_ok=True)
                r = self._run_finish()
                self.assertEqual(r.returncode, 0)
                self._refused_with("unsafe ")
                target.unlink()

    def test_ordinary_src_path_allowed(self):
        target = self.wt / "src" / "a.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("print('ok')\n", encoding="utf-8")
        (self.hand / "report.md").write_text("DONE did the thing\n", encoding="utf-8")
        r = self._run_finish()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self._bare_has_branch("topic"))

    def test_commit_message_cut_at_72_chars(self):
        (self.wt / "feature.txt").write_text("ok\n", encoding="utf-8")
        long_title = "a" * 100
        (self.hand / "report.md").write_text(f"DONE: {long_title}\n", encoding="utf-8")

        r = self._run_finish()
        self.assertEqual(r.returncode, 0)
        subject = self._git(self.wt, "log", "-1", "--format=%s").stdout.strip()
        self.assertEqual(len(subject), 72)
        self.assertEqual(subject, "a" * 72)


if __name__ == "__main__":
    unittest.main()
