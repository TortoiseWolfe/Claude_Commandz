"""merge_gate.py: counts checks and skips the same way every time, and never merges.

The pull requests here are invented JSON; a fake gh program stands in for GitHub."""

import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import merge_gate  # noqa: E402

TOOL = str(SCRIPTS / "merge_gate.py")


CHECKS_STARTED = "2026-11-29T10:00:00Z"
BASE_OLD = ("1111111122222222", "2026-11-29T09:00:00Z")   # the base tip is older than the checks: nothing moved
BASE_MOVED = ("aaaaaaaabbbbbbbb", "2026-11-29T11:00:00Z")  # the base tip came after the checks started


def run(name, conclusion="SUCCESS", status="COMPLETED", started=CHECKS_STARTED):
    out = {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}
    if started:
        out["startedAt"] = started
    return out


def pr(rollup, state="OPEN", mergeable="MERGEABLE", oid=None, number=7, title="Invented change"):
    return {
        "number": number, "title": title, "state": state, "mergeable": mergeable,
        "mergeCommit": {"oid": oid} if oid else None, "statusCheckRollup": rollup,
        "url": "https://github.com/example-org/example-repo/pull/%d" % number,
        "baseRefName": "main", "headRefOid": "feedfacefeedface",
    }


class Counting(unittest.TestCase):
    def word(self, p):
        return merge_gate.verdict(p)[0]

    def test_all_passing_is_green(self):
        self.assertEqual(self.word(pr([run("pytest"), run("shell")])), "GREEN")

    def test_a_pending_check_is_not_green(self):
        self.assertEqual(self.word(pr([run("pytest"), run("shell", "", "IN_PROGRESS")])), "PENDING")
        self.assertEqual(self.word(pr([run("pytest"), run("shell", "", "QUEUED")])), "PENDING")

    def test_a_skipped_check_blocks_and_is_counted(self):
        p = pr([run("pytest"), run("shell", "SKIPPED")])
        word, line, c, total = merge_gate.verdict(p)
        self.assertEqual(word, "SKIPS")
        self.assertIn("skips 1", line)
        self.assertEqual(c["skip"], ["shell"])

    def test_neutral_counts_as_a_skip(self):
        self.assertEqual(self.word(pr([run("a"), run("b", "NEUTRAL")])), "SKIPS")

    def test_every_failure_kind_is_red_and_red_wins_over_pending_and_skips(self):
        for conc in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"):
            self.assertEqual(self.word(pr([run("a", conc), run("b", "", "IN_PROGRESS"), run("c", "SKIPPED")])), "RED", conc)

    def test_commit_statuses_count_too(self):
        ok = {"__typename": "StatusContext", "context": "ci/old", "state": "SUCCESS"}
        wait = {"__typename": "StatusContext", "context": "ci/old", "state": "PENDING"}
        bad = {"__typename": "StatusContext", "context": "ci/old", "state": "ERROR"}
        self.assertEqual(self.word(pr([run("a"), ok])), "GREEN")
        self.assertEqual(self.word(pr([run("a"), wait])), "PENDING")
        self.assertEqual(self.word(pr([run("a"), bad])), "RED")

    def test_no_checks_is_never_green(self):
        self.assertEqual(self.word(pr([])), "NO CHECKS")
        self.assertEqual(self.word(pr(None)), "NO CHECKS")

    def test_a_conflict_blocks_even_when_checks_pass(self):
        self.assertEqual(self.word(pr([run("a")], mergeable="CONFLICTING")), "CONFLICT")

    def test_merged_and_closed_are_reported_as_such(self):
        self.assertEqual(self.word(pr([run("a")], state="MERGED", oid="0123456789abcdef")), "MERGED")
        self.assertEqual(self.word(pr([run("a")], state="CLOSED")), "CLOSED")

    def test_the_rollup_line_has_time_repo_title_number_sha_checks_skips(self):
        os.environ["MERGE_GATE_NOW"] = "9:05 AM"
        self.addCleanup(os.environ.pop, "MERGE_GATE_NOW", None)
        p = pr([run("pytest"), run("shell")], state="MERGED", oid="0123456789abcdef", number=12, title="Add  the\nthing")
        _, _, c, total = merge_gate.verdict(p)
        self.assertEqual(merge_gate.rollup_line("example-org/example-repo", p, c, total),
                         "9:05 AM | example-org/example-repo | Add the thing (#12) | 01234567 | 2 of 2 checks pass | skips 0")

    def test_an_unmerged_pr_says_so_instead_of_inventing_a_sha(self):
        p = pr([run("a")])
        _, _, c, total = merge_gate.verdict(p)
        self.assertIn("not merged yet", merge_gate.rollup_line("o/r", p, c, total))


class Staleness(unittest.TestCase):
    """Issue 310: a pull request whose checks started before the base branch last moved is not GREEN."""

    def test_checks_that_started_before_the_base_moved_are_stale(self):
        p = pr([run("a"), run("b")])
        self.assertTrue(merge_gate.stale_line(p, *BASE_MOVED).startswith("STALE:"))

    def test_checks_that_started_after_the_base_tip_are_not_stale(self):
        self.assertIsNone(merge_gate.stale_line(pr([run("a")]), *BASE_OLD))

    def test_the_earliest_check_start_counts(self):
        p = pr([run("a", started="2026-11-29T12:00:00Z"), run("b", started="2026-11-29T10:00:00Z")])
        self.assertTrue(merge_gate.stale_line(p, *BASE_MOVED).startswith("STALE:"))

    def test_the_line_names_both_commits_and_says_what_to_do(self):
        line = merge_gate.stale_line(pr([run("a")]), *BASE_MOVED)
        self.assertIn("aaaaaaaa", line)
        self.assertIn(CHECKS_STARTED, line)
        self.assertIn("main", line)
        self.assertIn("update the branch and let CI run again", line)

    def test_a_tip_at_the_very_second_the_checks_started_is_not_stale(self):
        self.assertIsNone(merge_gate.stale_line(pr([run("a")]), "1111111122222222", CHECKS_STARTED))

    def test_ghs_zero_time_counts_as_no_start_time(self):
        line = merge_gate.stale_line(pr([run("a", started="0001-01-01T00:00:00Z")]), *BASE_OLD)
        self.assertIn("did not report", line)

    def test_checks_with_no_start_time_cannot_be_trusted(self):
        self.assertTrue(merge_gate.stale_line(pr([run("a", started=None)]), *BASE_OLD).startswith("STALE:"))


class WithFakeGh(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        # "gh api ..." answers with the base tip line; anything else is the pull request. Every call is logged, one line each.
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_GH_FAIL" ] && { echo "boom" >&2; exit 1; }\n'
                           'echo "$@" >> "$FAKE_GH_ARGS"\n'
                           'if [ "$1" = api ]; then [ -n "$FAKE_GH_BASE_FAIL" ] && { echo "no base" >&2; exit 1; }; cat "$FAKE_GH_BASE"; exit 0; fi\n'
                           'cat "$FAKE_GH_JSON"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.json = self.d / "pr.json"
        self.base = self.d / "base.txt"
        self.args = self.d / "args.txt"

    def go(self, p, *extra, fail=False, base=BASE_OLD, base_fail=False):
        self.json.write_text(json.dumps(p))
        self.base.write_text("%s %s\n" % base)
        env = dict(os.environ, GH=str(self.gh), FAKE_GH_JSON=str(self.json), FAKE_GH_ARGS=str(self.args),
                   FAKE_GH_BASE=str(self.base), MERGE_GATE_NOW="9:05 AM")
        if fail:
            env["FAKE_GH_FAIL"] = "1"
        if base_fail:
            env["FAKE_GH_BASE_FAIL"] = "1"
        return subprocess.run([sys.executable, TOOL, "7", *extra], capture_output=True, text=True, env=env)

    def test_a_moved_base_refuses_with_stale_and_prints_no_merge_command(self):
        r = self.go(pr([run("pytest"), run("shell")]), base=BASE_MOVED)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(r.stdout.splitlines()[0].startswith("STALE:"), r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)

    def test_allow_stale_lets_a_moved_base_through_and_says_so(self):
        r = self.go(pr([run("pytest")]), "--allow-stale", base=BASE_MOVED)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 1/1 skips 0")
        self.assertIn("allow-stale", r.stdout)
        self.assertIn("gh pr merge 7", r.stdout)

    def test_an_up_to_date_pull_request_is_green_as_before_and_asks_the_base_once(self):
        r = self.go(pr([run("pytest")]), base=BASE_OLD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 1/1 skips 0")
        calls = self.args.read_text().splitlines()
        self.assertEqual(len([c for c in calls if c.startswith("api ")]), 1, calls)
        self.assertIn("repos/example-org/example-repo/commits/main", [c for c in calls if c.startswith("api ")][0])

    def test_a_red_pull_request_is_red_and_the_base_is_not_asked(self):
        r = self.go(pr([run("pytest", "FAILURE")]), base_fail=True)
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("RED"))
        self.assertNotIn("api ", self.args.read_text())

    def test_a_base_that_cannot_be_read_exits_2_and_prints_no_merge_command(self):
        r = self.go(pr([run("pytest")]), base_fail=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no base", r.stderr)
        self.assertNotIn("gh pr merge", r.stdout)

    def test_green_prints_verdict_rollup_and_the_hub_merge_command_and_exits_0(self):
        r = self.go(pr([run("pytest"), run("shell")]))
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "GREEN 2/2 skips 0")
        self.assertTrue(lines[1].startswith("9:05 AM | example-org/example-repo | Invented change (#7) | not merged yet"))
        self.assertEqual(lines[2], "gh pr merge 7 -R example-org/example-repo --squash --delete-branch")

    def test_it_only_reads_the_pr_and_never_runs_a_merge(self):
        self.go(pr([run("pytest")]))
        said = self.args.read_text()
        self.assertTrue(said.startswith("pr view 7"))
        self.assertNotIn("merge", said.split("--json")[0])

    def test_not_green_exits_1_and_prints_no_merge_command(self):
        r = self.go(pr([run("pytest"), run("shell", "", "IN_PROGRESS")]))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("gh pr merge", r.stdout)
        self.assertIn("waiting on: shell", r.stdout)

    def test_the_repo_flag_is_passed_to_gh_and_used_in_the_command(self):
        r = self.go(pr([run("a")]), "-R", "other-org/other-repo")
        self.assertIn("-R other-org/other-repo", self.args.read_text())
        self.assertIn("gh pr merge 7 -R other-org/other-repo --squash --delete-branch", r.stdout)

    def test_a_gh_failure_exits_2(self):
        r = self.go(pr([run("a")]), fail=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("boom", r.stderr)

    def test_an_already_merged_pr_exits_0_with_its_sha_and_no_command(self):
        r = self.go(pr([run("a")], state="MERGED", oid="abcdef0123456789"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("abcdef01", r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)


STAGE = "TortoiseWolfe/scripthammer-stage-play"
HEAD40 = "c0ffee" * 6 + "c0ff"


class SoundChanges(unittest.TestCase):
    """A pull request that touches what a player hears needs the Sound gate green AND his recorded yes for its head commit."""

    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        # api .../pulls/N/files -> the changed file names; api .../commits/... -> the base tip; anything else -> the pull request.
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_GH_FAIL" ] && { echo "boom" >&2; exit 1; }\n'
                           'echo "$@" >> "$FAKE_GH_ARGS"\n'
                           'if [ "$1" = api ]; then\n'
                           '  case "$*" in *pulls/*/files*) [ -n "$FAKE_GH_FILES_FAIL" ] && { echo "no files" >&2; exit 1; }; cat "$FAKE_GH_FILES"; exit 0;; esac\n'
                           '  cat "$FAKE_GH_BASE"; exit 0\n'
                           'fi\n'
                           'cat "$FAKE_GH_JSON"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.yes_dir = self.d / "sound-yes"
        self.args = self.d / "args.txt"

    def pr(self, gate="SUCCESS"):
        rollup = [run("Lint and build")]
        if gate:
            rollup.append(run("Sound gate", gate))
        p = pr(rollup)
        p["headRefOid"] = HEAD40
        p["url"] = "https://github.com/%s/pull/7" % STAGE
        return p

    def write_yes(self, **over):
        rec = {"schema": 1, "kind": "pr", "repo": STAGE, "head": HEAD40, "pr": 7, "said": "yes", "his_words": "yes, ship it",
               "clip": "/nonexistent/clip.wav", "clip_sha256": "a" * 64, "heard_build": "f255033", "heard_tree": "b" * 64,
               "recorded_by": "hub", "recorded_on": "2026-11-30"}
        rec.update(over)
        folder = self.yes_dir / STAGE.lower().replace("/", "--")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ("%s.json" % rec["head"])).write_text(json.dumps(rec))

    def go(self, p, files, *extra, files_fail=False, repo=STAGE):
        (self.d / "pr.json").write_text(json.dumps(p))
        (self.d / "base.txt").write_text("%s %s\n" % BASE_OLD)
        (self.d / "files.txt").write_text("\n".join(files) + "\n")
        env = dict(os.environ, GH=str(self.gh), FAKE_GH_JSON=str(self.d / "pr.json"), FAKE_GH_ARGS=str(self.args),
                   FAKE_GH_BASE=str(self.d / "base.txt"), FAKE_GH_FILES=str(self.d / "files.txt"),
                   SOUND_YES_DIR=str(self.yes_dir), MERGE_GATE_NOW="9:05 AM")
        if files_fail:
            env["FAKE_GH_FILES_FAIL"] = "1"
        return subprocess.run([sys.executable, TOOL, "7", "-R", repo, *extra], capture_output=True, text=True, env=env)

    def test_a_sound_pr_with_the_gate_green_but_no_yes_is_held(self):
        r = self.go(self.pr(), ["public/audio/performance/count-me-in/vocals.mp3"])
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertIn("no yes of Jonathan's is recorded", r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)

    def test_a_sound_pr_with_a_yes_but_no_gate_check_is_held(self):
        self.write_yes()
        r = self.go(self.pr(gate=None), ["src/game/sound/mixer.js"])
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertIn("Sound gate check to pass", r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)

    def test_a_sound_pr_whose_gate_failed_is_red_not_asked_about_his_ear(self):
        self.write_yes()
        r = self.go(self.pr(gate="FAILURE"), ["src/game/sound/mixer.js"])
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("RED"), r.stdout)

    def test_a_sound_pr_with_the_gate_green_and_his_yes_is_green_with_a_merge_command(self):
        self.write_yes()
        r = self.go(self.pr(), ["src/game/performance/performancePlayer.js", "README.md"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 2/2 skips 0")
        self.assertIn("gh pr merge 7 -R %s --squash --delete-branch" % STAGE, r.stdout)

    def test_a_yes_for_an_older_head_does_not_carry_over_a_new_push(self):
        self.write_yes(head="d" * 40)
        r = self.go(self.pr(), ["public/audio/playback/count-me-in.mp3"])
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)

    def test_a_yes_that_says_no_or_has_none_of_his_words_does_not_count(self):
        for over in ({"said": "no"}, {"his_words": "  "}, {"recorded_by": "someone"}, {"clip_sha256": "xyz"}, {"pr": 8}, {"schema": 2}):
            with self.subTest(over=over):
                self.write_yes(**over)
                r = self.go(self.pr(), ["public/audio/playback/count-me-in.mp3"])
                self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
                self.assertNotIn("gh pr merge", r.stdout)

    def test_a_yes_whose_clip_changed_after_he_heard_it_does_not_count(self):
        clip = self.d / "clip.wav"
        clip.write_bytes(b"the clip he heard")
        import hashlib
        self.write_yes(clip=str(clip), clip_sha256=hashlib.sha256(b"the clip he heard").hexdigest())
        ok = self.go(self.pr(), ["src/game/sound/a.js"])
        self.assertEqual(ok.returncode, 0, ok.stdout)
        clip.write_bytes(b"a different clip")
        r = self.go(self.pr(), ["src/game/sound/a.js"])
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertIn("no longer matches", r.stdout)

    def test_a_change_to_the_gate_itself_needs_his_ear_too(self):
        r = self.go(self.pr(), ["tools/sound-gate/reference.json"])
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)

    def test_a_pr_that_touches_no_sound_is_untouched_by_all_this(self):
        r = self.go(self.pr(), ["src/components/Header.jsx", "docs/notes.md", "public/images/logo.png"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 2/2 skips 0")

    def test_when_github_will_not_list_the_files_the_pr_is_held(self):
        r = self.go(self.pr(), ["README.md"], files_fail=True)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)

    def test_scripthammer_needs_only_his_yes_there_is_no_gate_check_there(self):
        repo = "TortoiseWolfe/ScriptHammer"
        p = self.pr(gate=None)
        p["url"] = "https://github.com/%s/pull/7" % repo
        held = self.go(p, ["src/lib/cod/audio/engine.ts"], repo=repo)
        self.assertTrue(held.stdout.startswith("NEEDS-EAR:"), held.stdout)
        self.assertNotIn("Sound gate check", held.stdout)
        folder = self.yes_dir / repo.lower().replace("/", "--")
        folder.mkdir(parents=True)
        (folder / (HEAD40 + ".json")).write_text(json.dumps({
            "schema": 1, "kind": "pr", "repo": repo, "head": HEAD40, "pr": 7, "said": "yes", "his_words": "yes",
            "clip": "/x", "clip_sha256": "a" * 64, "recorded_by": "hub"}))
        ok = self.go(p, ["src/lib/cod/audio/engine.ts"], repo=repo)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

    def test_a_repo_that_is_not_guarded_never_asks_github_for_files(self):
        r = self.go(self.pr(), ["public/audio/x.mp3"], repo="example-org/example-repo")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("pulls/", self.args.read_text())

    def test_without_sound_yes_beside_it_the_gate_holds_everything(self):
        import shutil
        lone = self.d / "lone"
        lone.mkdir()
        shutil.copy(TOOL, lone / "merge_gate.py")
        (self.d / "pr.json").write_text(json.dumps(self.pr()))
        (self.d / "base.txt").write_text("%s %s\n" % BASE_OLD)
        env = dict(os.environ, GH=str(self.gh), FAKE_GH_JSON=str(self.d / "pr.json"), FAKE_GH_ARGS=str(self.args),
                   FAKE_GH_BASE=str(self.d / "base.txt"), MERGE_GATE_NOW="9:05 AM")
        r = subprocess.run([sys.executable, str(lone / "merge_gate.py"), "7", "-R", STAGE], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)


class Relation(unittest.TestCase):
    """The merge race: which base-branch files make a pull request's checks out of date."""

    def rel(self, base_file, *pr_files):
        return merge_gate.relation(list(pr_files), base_file)

    def test_the_same_file_is_related(self):
        self.assertTrue(self.rel("a/b.py", "a/b.py", "c.md"))

    def test_an_unrelated_file_is_not(self):
        self.assertIsNone(self.rel("docs/notes.md", "scripts/foo.py"))

    def test_a_test_named_for_a_changed_file_is_related(self):
        self.assertTrue(self.rel("tests/test_foo.py", "scripts/foo.py"))
        self.assertTrue(self.rel("tests/test_lane_watch_reminders.sh", "scripts/lane_watch.sh"))
        self.assertTrue(self.rel("tests/test_secret_guard.py", "hooks/secret-guard.py"))

    def test_a_file_the_changed_test_is_named_for_is_related(self):
        self.assertTrue(self.rel("scripts/foo.py", "tests/test_foo.py"))

    def test_two_files_with_the_same_name_in_other_folders_are_not_related(self):
        self.assertIsNone(self.rel("other/foo.py", "scripts/foo.py"))

    def test_a_test_for_something_else_is_not_related(self):
        self.assertIsNone(self.rel("tests/test_bar.py", "scripts/foo.py"))

    def test_ci_and_harness_files_are_always_related(self):
        for path in (".github/workflows/ci.yml", "ci.sh", "scripts/ci.sh", "conftest.py", "tests/tmpdirs.py",
                     "tests/lane_watch_common.sh", "Dockerfile", "docker-compose.yml", "pyproject.toml", "package.json"):
            self.assertTrue(self.rel(path, "scripts/foo.py"), path)

    def test_a_readme_or_a_data_file_is_not_harness(self):
        for path in ("README.md", "docs/x.md", "global/dotfiles/settings.json"):
            self.assertIsNone(self.rel(path, "scripts/foo.py"), path)


class MergeRace(unittest.TestCase):
    """The base moved after the checks started: STALE only when a commit since then touches a file the pull request changes,
    a test it runs, or CI and test-harness files. Otherwise GREEN with a note naming the commits."""

    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_GH_FAIL" ] && { echo "boom" >&2; exit 1; }\n'
                           'echo "$@" >> "$FAKE_GH_ARGS"\n'
                           'if [ "$1" = api ]; then\n'
                           '  case "$*" in\n'
                           '    *pulls/*/files*) [ -n "$FAKE_FILES_FAIL" ] && { echo "no files" >&2; exit 1; }; cat "$FAKE_DIR/files.txt"; exit 0;;\n'
                           '    *commits?sha=*) [ -n "$FAKE_LIST_FAIL" ] && { echo "no list" >&2; exit 1; }; cat "$FAKE_DIR/list.txt"; exit 0;;\n'
                           '    *commits/main*) cat "$FAKE_DIR/base.txt"; exit 0;;\n'
                           '    *commits/*) s="${*##*commits/}"; s="${s%% *}"; f="$FAKE_DIR/commit-$s.txt"\n'
                           '      [ -f "$f" ] || { echo "no such commit" >&2; exit 1; }; cat "$f"; exit 0;;\n'
                           '  esac\n'
                           'fi\n'
                           'cat "$FAKE_DIR/pr.json"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.args = self.d / "args.txt"

    def go(self, pr_files, commits, p=None, extra_env=None, tip=BASE_MOVED, *flags):
        """commits: [(sha, iso date, title, [files])]; each is listed newest first and has its own file answer."""
        (self.d / "pr.json").write_text(json.dumps(p or pr([run("pytest"), run("shell")])))
        (self.d / "base.txt").write_text("%s %s\n" % tip)
        (self.d / "files.txt").write_text("\n".join(pr_files) + "\n")
        (self.d / "list.txt").write_text("".join("%s %s %s\n" % (s, d, t) for s, d, t, _ in commits))
        for s, _, _, files in commits:
            (self.d / ("commit-%s.txt" % s)).write_text("\n".join([str(len(files))] + files) + "\n")
        env = dict(os.environ, GH=str(self.gh), FAKE_DIR=str(self.d), FAKE_GH_ARGS=str(self.args), MERGE_GATE_NOW="9:05 AM")
        env.update(extra_env or {})
        return subprocess.run([sys.executable, TOOL, "7", *flags], capture_output=True, text=True, env=env)

    def assert_green(self, r):
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 2/2 skips 0")
        self.assertIn("gh pr merge 7", r.stdout)

    def assert_stale(self, r, why=None):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue(r.stdout.splitlines()[0].startswith("STALE:"), r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)
        if why:
            self.assertIn(why, r.stdout)

    def test_a_commit_that_touches_nothing_of_ours_leaves_it_green_and_is_named(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "Tidy the docs", ["docs/notes.md"])])
        self.assert_green(r)
        self.assertIn("aaaaaaaa", r.stdout)
        self.assertIn("Tidy the docs", r.stdout)
        self.assertIn("note:", r.stdout)

    def test_a_commit_that_changes_one_of_our_files_is_stale_and_says_which(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "Change foo", ["scripts/foo.py"])])
        self.assert_stale(r, "scripts/foo.py")
        self.assertIn("aaaaaaaa", r.stdout)

    def test_a_commit_that_changes_a_test_for_our_file_is_stale(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["tests/test_foo.py"])])
        self.assert_stale(r, "tests/test_foo.py")

    def test_a_commit_that_changes_the_file_our_test_covers_is_stale(self):
        r = self.go(["tests/test_foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["scripts/foo.py"])])
        self.assert_stale(r, "scripts/foo.py")

    def test_a_commit_that_changes_ci_is_stale(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", [".github/workflows/ci.yml"])])
        self.assert_stale(r, ".github/workflows/ci.yml")

    def test_a_commit_that_changes_a_test_helper_is_stale(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["scripts/tests/tmpdirs.py"])])
        self.assert_stale(r)

    def test_one_bad_commit_among_clean_ones_makes_it_stale(self):
        r = self.go(["scripts/foo.py"], [("bbbbbbbb", "2026-11-29T11:30:00Z", "ok", ["docs/a.md"]),
                                         ("aaaaaaaa", "2026-11-29T11:00:00Z", "bad", ["scripts/foo.py"])])
        self.assert_stale(r, "aaaaaaaa")

    def test_a_commit_from_before_the_checks_started_is_not_looked_at(self):
        r = self.go(["scripts/foo.py"], [("bbbbbbbb", "2026-11-29T11:00:00Z", "newer and clean", ["docs/a.md"]),
                                         ("cccccccc", "2026-11-29T09:30:00Z", "older, in the checks already", ["scripts/foo.py"])])
        self.assert_green(r)
        self.assertIn("bbbbbbbb", r.stdout)
        self.assertNotIn("cccccccc", r.stdout)

    def test_a_list_gh_cannot_read_stays_stale(self):
        for env in ({"FAKE_LIST_FAIL": "1"}, {"FAKE_FILES_FAIL": "1"}):
            r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["docs/a.md"])], extra_env=env)
            self.assert_stale(r)

    def test_a_commit_whose_files_cannot_be_read_stays_stale(self):
        self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["docs/a.md"])])
        (self.d / "commit-aaaaaaaa.txt").unlink()
        env = dict(os.environ, GH=str(self.gh), FAKE_DIR=str(self.d), FAKE_GH_ARGS=str(self.args), MERGE_GATE_NOW="9:05 AM")
        r = subprocess.run([sys.executable, TOOL, "7"], capture_output=True, text=True, env=env)
        self.assert_stale(r)

    def test_a_commit_with_too_many_files_to_list_stays_stale(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "huge", ["docs/a.md"])])
        (self.d / "commit-aaaaaaaa.txt").write_text("300\ndocs/a.md\n")
        env = dict(os.environ, GH=str(self.gh), FAKE_DIR=str(self.d), FAKE_GH_ARGS=str(self.args), MERGE_GATE_NOW="9:05 AM")
        r = subprocess.run([sys.executable, TOOL, "7"], capture_output=True, text=True, env=env)
        self.assert_stale(r)

    def test_a_full_page_of_commits_stays_stale_because_more_may_follow(self):
        commits = [("%08d" % i, "2026-11-29T11:00:00Z", "t%d" % i, ["docs/a.md"]) for i in range(100)]
        self.assert_stale(self.go(["scripts/foo.py"], commits))

    def test_a_moved_tip_with_no_newer_commit_listed_stays_stale(self):
        r = self.go(["scripts/foo.py"], [("cccccccc", "2026-11-29T09:30:00Z", "old", ["docs/a.md"])])
        self.assert_stale(r)

    def test_checks_with_no_start_time_stay_stale(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["docs/a.md"])],
                    p=pr([run("pytest", started=None), run("shell", started=None)]))
        self.assert_stale(r)

    def test_a_pull_request_that_lists_no_files_stays_stale(self):
        self.assert_stale(self.go([], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["docs/a.md"])]))

    def test_nothing_moved_asks_for_no_file_lists(self):
        r = self.go(["scripts/foo.py"], [], tip=BASE_OLD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = self.args.read_text()
        self.assertNotIn("pulls/", said)
        self.assertNotIn("sha=", said)

    def test_only_reads_are_made(self):
        self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["docs/a.md"])])
        said = self.args.read_text()
        self.assertGreater(said.count("api "), 2)
        for word in ("pr merge", "POST", "PUT", "PATCH", "DELETE", "--method", "-X "):
            self.assertNotIn(word, said)

    def test_allow_stale_still_passes_without_asking_for_lists(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa", "2026-11-29T11:00:00Z", "t", ["scripts/foo.py"])], None, None, BASE_MOVED, "--allow-stale")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("allow-stale", r.stdout)
        self.assertNotIn("pulls/", self.args.read_text())


if __name__ == "__main__":
    unittest.main()
