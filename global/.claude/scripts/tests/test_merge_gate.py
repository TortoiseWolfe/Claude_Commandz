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
                           'if [ "$1 $2" = "pr list" ]; then if [ -n "$FAKE_GH_LIST" ]; then cat "$FAKE_GH_LIST"; else echo "[]"; fi; exit 0; fi\n'
                           'if [ "$1" = api ]; then [ -n "$FAKE_GH_BASE_FAIL" ] && { echo "no base" >&2; exit 1; }; cat "$FAKE_GH_BASE"; exit 0; fi\n'
                           'cat "$FAKE_GH_JSON"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.json = self.d / "pr.json"
        self.base = self.d / "base.txt"
        self.args = self.d / "args.txt"

    def go(self, p, *extra, fail=False, base=BASE_OLD, base_fail=False, others=None, list_fail=False):
        self.json.write_text(json.dumps(p))
        self.base.write_text("%s %s\n" % base)
        env = dict(os.environ, GH=str(self.gh), FAKE_GH_JSON=str(self.json), FAKE_GH_ARGS=str(self.args),
                   FAKE_GH_BASE=str(self.base), MERGE_GATE_NOW="9:05 AM")
        if others is not None:
            (self.d / "list.json").write_text(others if isinstance(others, str) else json.dumps(others))
            env["FAKE_GH_LIST"] = str(self.d / "list.json")
        if list_fail:
            env["FAKE_GH_LIST"] = str(self.d / "missing-list.json")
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


EARLIER = "2026-11-29T09:30:00Z"   # after the base tip (09:00) and before this pull request's checks (10:00)
LATER = "2026-11-29T10:30:00Z"


def other(number, rollup, draft=False, mergeable="MERGEABLE"):
    return {"number": number, "isDraft": draft, "mergeable": mergeable, "statusCheckRollup": rollup}


class OneAtATime(WithFakeGh):
    """30 Nov 2026 (hub peer-inbox line 314): PR 349 went stale three times as main moved under its CI, because a later pull request
    merged first. GitHub's merge queue is for organisation-owned repositories (docs.github.com, merge queue), so the gate keeps the
    order itself: the open pull request whose fresh checks started first merges first; the others wait for it."""

    def test_an_earlier_fresh_pull_request_goes_first(self):
        r = self.go(pr([run("pytest")]), others=[other(3, [run("pytest", started=EARLIER)])])
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(r.stdout.splitlines()[0].startswith("WAIT:"), r.stdout)
        self.assertIn("#3", r.stdout.splitlines()[0])
        self.assertNotIn("gh pr merge", r.stdout)

    def test_an_earlier_pull_request_still_running_goes_first_too(self):
        r = self.go(pr([run("pytest")]), others=[other(3, [run("pytest", status="IN_PROGRESS", conclusion="", started=EARLIER)])])
        self.assertTrue(r.stdout.startswith("WAIT:"), r.stdout)

    def test_a_later_pull_request_does_not_hold_this_one_back(self):
        r = self.go(pr([run("pytest")]), others=[other(3, [run("pytest", started=LATER)])])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "GREEN 1/1 skips 0")
        self.assertIn("gh pr merge 7", r.stdout)

    def test_the_same_start_goes_to_the_lower_number(self):
        r = self.go(pr([run("pytest")]), others=[other(3, [run("pytest")])])
        self.assertTrue(r.stdout.startswith("WAIT:"), r.stdout)
        r = self.go(pr([run("pytest")], number=7), others=[other(9, [run("pytest")])])
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_pull_request_that_cannot_merge_does_not_hold_this_one_back(self):
        for label, o in (("red", other(3, [run("pytest", conclusion="FAILURE", started=EARLIER)])),
                         ("skips", other(3, [run("pytest", conclusion="SKIPPED", started=EARLIER)])),
                         ("draft", other(3, [run("pytest", started=EARLIER)], draft=True)),
                         ("conflict", other(3, [run("pytest", started=EARLIER)], mergeable="CONFLICTING")),
                         ("no checks", other(3, [])),
                         ("stale", other(3, [run("pytest", started="2026-11-29T08:00:00Z")]))):
            with self.subTest(label):
                r = self.go(pr([run("pytest")]), others=[o])
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("gh pr merge 7", r.stdout)

    def test_itself_in_the_list_is_not_ahead_of_itself(self):
        r = self.go(pr([run("pytest")]), others=[other(7, [run("pytest", started=EARLIER)])])
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_wait_line_names_the_first_in_line_when_several_are_ahead(self):
        r = self.go(pr([run("pytest")]), others=[other(5, [run("pytest", started=EARLIER)]), other(3, [run("pytest", started="2026-11-29T09:10:00Z")])])
        self.assertIn("#3", r.stdout.splitlines()[0])

    def test_ignore_queue_lets_it_through_and_says_so(self):
        r = self.go(pr([run("pytest")]), "--ignore-queue", others=[other(3, [run("pytest", started=EARLIER)])])
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ignore-queue", r.stdout)
        self.assertIn("gh pr merge 7", r.stdout)

    def test_a_list_gh_cannot_read_is_said_on_stderr_and_does_not_hold_the_merge(self):
        r = self.go(pr([run("pytest")]), list_fail=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("queue", r.stderr)

    def test_the_list_is_read_once_for_the_pull_requests_repo_and_base(self):
        self.go(pr([run("pytest")]), "-R", "other-org/other-repo")
        lists = [c for c in self.args.read_text().splitlines() if c.startswith("pr list")]
        self.assertEqual(len(lists), 1, lists)
        self.assertIn("-R other-org/other-repo", lists[0])
        self.assertIn("--base main", lists[0])

    def test_a_pull_request_that_is_not_green_never_reads_the_list(self):
        self.go(pr([run("pytest", conclusion="FAILURE")]))
        self.assertNotIn("pr list", self.args.read_text())


class SoundChanges(unittest.TestCase):
    """A pull request that touches what a player hears needs the Sound gate green AND his recorded yes for its head commit."""

    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        # api .../pulls/N/files -> the changed file names; api .../commits/... -> the base tip; anything else -> the pull request.
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_GH_FAIL" ] && { echo "boom" >&2; exit 1; }\n'
                           'echo "$@" >> "$FAKE_GH_ARGS"\n'
                           'if [ "$1 $2" = "pr list" ]; then echo "[]"; exit 0; fi\n'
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

    def test_a_sound_yes_in_the_current_folder_or_on_pythonpath_is_never_imported(self):
        import shutil
        lone = self.d / "lone2"
        lone.mkdir()
        shutil.copy(TOOL, lone / "merge_gate.py")
        shadows = self.d / "shadows"
        shadows.mkdir()
        mark = self.d / "shadow-ran"
        (shadows / "sound_yes.py").write_text("open(%r, 'a').write('x')\n" % str(mark))
        (self.d / "pr.json").write_text(json.dumps(self.pr()))
        (self.d / "base.txt").write_text("%s %s\n" % BASE_OLD)
        env = dict(os.environ, GH=str(self.gh), FAKE_GH_JSON=str(self.d / "pr.json"), FAKE_GH_ARGS=str(self.args),
                   FAKE_GH_BASE=str(self.d / "base.txt"), MERGE_GATE_NOW="9:05 AM", PYTHONPATH=str(shadows))
        r = subprocess.run([sys.executable, "-I", str(lone / "merge_gate.py"), "7", "-R", STAGE], capture_output=True, text=True,
                           env=env, cwd=str(shadows))
        self.assertFalse(mark.exists(), "a shadow sound_yes was imported")
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)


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

    def test_lock_files_toolchain_and_config_files_are_harness_too(self):
        for path in ("yarn.lock", "pnpm-lock.yaml", "npm-shrinkwrap.json", "tsconfig.json", "app/tsconfig.build.json",
                     "vitest.config.ts", "playwright.config.ts", "jest.config.js", "babel.config.js", "setup.py",
                     "requirements-dev.txt", "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock", ".nvmrc", ".node-version",
                     ".python-version", ".tool-versions", ".dockerignore", "rules.mk", "docker-compose.override.yml",
                     "compose.dev.yml", "Dockerfile.dev"):
            self.assertTrue(self.rel(path, "scripts/foo.py"), path)

    def test_a_renamed_file_counts_under_its_old_name_and_its_new_one(self):
        self.assertTrue(self.rel("old/foo.py", "new/foo.py", "old/foo.py"))
        self.assertTrue(self.rel("new/foo.py", "new/foo.py", "old/foo.py"))


HEAD_SHA = "feedfacefeedface"   # the pull request's head in pr(); the compare runs from it to the base tip
TIP_SHA = BASE_MOVED[0]


class MergeRace(unittest.TestCase):
    """The base moved after the checks started: STALE only when what the base gained since the branch touches a file the pull request
    changes, a test it runs, or CI and test-harness files. Otherwise GREEN with a note naming the commits."""

    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_GH_FAIL" ] && { echo "boom" >&2; exit 1; }\n'
                           'echo "$@" >> "$FAKE_GH_ARGS"\n'
                           'if [ "$1" = api ]; then\n'
                           '  case "$*" in\n'
                           '    *pulls/*/files*) [ -n "$FAKE_FILES_FAIL" ] && { echo "no files" >&2; exit 1; }; cat "$FAKE_DIR/files.txt"; exit 0;;\n'
                           '    *compare/*) [ -n "$FAKE_COMPARE_FAIL" ] && { echo "no compare" >&2; exit 1; }; cat "$FAKE_DIR/compare.txt"; exit 0;;\n'
                           '    *commits/main*) cat "$FAKE_DIR/base.txt"; exit 0;;\n'
                           '  esac\n'
                           'fi\n'
                           'cat "$FAKE_DIR/pr.json"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.args = self.d / "args.txt"

    def go(self, pr_files, commits, gained, p=None, env_extra=None, tip=BASE_MOVED, flags=(), ahead=None, ncommits=None, nfiles=None):
        """commits: [(sha, title)] the base has that the branch does not; gained: the files they change together (the compare's tree diff).
        The three counts the compare reports default to the lists' lengths."""
        (self.d / "pr.json").write_text(json.dumps(p or pr([run("pytest"), run("shell")])))
        (self.d / "base.txt").write_text("%s %s\n" % tip)
        (self.d / "files.txt").write_text("\n".join(pr_files) + "\n")
        head = [len(commits) if ahead is None else ahead, len(commits) if ncommits is None else ncommits,
                len(gained) if nfiles is None else nfiles]
        lines = [str(n) for n in head] + ["C %s %s" % c for c in commits] + ["F %s" % f for f in gained]
        (self.d / "compare.txt").write_text("\n".join(lines) + "\n")
        env = dict(os.environ, GH=str(self.gh), FAKE_DIR=str(self.d), FAKE_GH_ARGS=str(self.args), MERGE_GATE_NOW="9:05 AM",
                   SOUND_YES_DIR=str(self.d / "sound-yes"))
        env.update(env_extra or {})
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

    def test_commits_that_touch_nothing_of_ours_leave_it_green_and_are_named(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "Tidy the docs"), ("bbbbbbbb33334444", "Add a note")], ["docs/notes.md", "README.md"])
        self.assert_green(r)
        self.assertIn("note:", r.stdout)
        for word in ("aaaaaaaa", "Tidy the docs", "bbbbbbbb", "Add a note", "2 commit(s)"):
            self.assertIn(word, r.stdout)

    def test_the_compare_runs_from_the_pr_head_to_the_base_tip_and_no_commit_date_is_used(self):
        self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"])
        said = self.args.read_text()
        self.assertIn("compare/%s...%s" % (HEAD_SHA, TIP_SHA), said)
        self.assertNotIn("since=", said)

    def test_a_change_to_one_of_our_files_is_stale_and_says_which_file_and_commit(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "Change foo")], ["scripts/foo.py"])
        self.assert_stale(r, "scripts/foo.py")
        self.assertIn("aaaaaaaa", r.stdout)
        self.assertIn("Change foo", r.stdout)

    def test_a_change_to_a_test_for_our_file_is_stale(self):
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["tests/test_foo.py"]), "tests/test_foo.py")

    def test_a_change_to_the_file_our_test_covers_is_stale(self):
        self.assert_stale(self.go(["tests/test_foo.py"], [("aaaaaaaa11112222", "t")], ["scripts/foo.py"]), "scripts/foo.py")

    def test_a_change_to_ci_is_stale(self):
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], [".github/workflows/ci.yml"]), ".github/workflows/ci.yml")

    def test_a_change_to_a_test_helper_or_a_lock_file_is_stale(self):
        for path in ("scripts/tests/tmpdirs.py", "yarn.lock", "vitest.config.ts"):
            self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md", path]), path)

    def test_the_clean_files_do_not_hide_the_one_that_matters(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "ok"), ("bbbbbbbb33334444", "bad")], ["docs/a.md", "scripts/foo.py", "docs/b.md"])
        self.assert_stale(r, "scripts/foo.py")

    def test_a_compare_gh_cannot_read_stays_stale(self):
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], env_extra={"FAKE_COMPARE_FAIL": "1"}))

    def test_a_pull_request_file_list_gh_cannot_read_stays_stale(self):
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], env_extra={"FAKE_FILES_FAIL": "1"}))

    def test_a_pull_request_that_lists_no_files_stays_stale(self):
        self.assert_stale(self.go([], [("aaaaaaaa11112222", "t")], ["docs/a.md"]))

    def test_a_pull_request_with_a_full_3000_file_list_stays_stale(self):
        self.assert_stale(self.go(["f%d.txt" % i for i in range(3000)], [("aaaaaaaa11112222", "t")], ["docs/a.md"]))

    def test_a_compare_that_lists_no_commit_stays_stale(self):
        self.assert_stale(self.go(["scripts/foo.py"], [], []))

    def test_a_compare_cut_short_stays_stale(self):
        c = [("aaaaaaaa11112222", "t")]
        self.assert_stale(self.go(["scripts/foo.py"], c, ["docs/a.md"], ahead=3))         # three ahead, one listed
        self.assert_stale(self.go(["scripts/foo.py"], c, ["docs/a.md"], ncommits=250, ahead=250))
        self.assert_stale(self.go(["scripts/foo.py"], c, ["docs/a.md"], nfiles=300))

    def test_a_compare_with_too_many_files_says_it_cannot_rule_them_out(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], nfiles=300)
        self.assert_stale(r, "cannot be ruled out")

    def test_checks_with_no_start_time_stay_stale(self):
        p = pr([run("pytest", started=None), run("shell", started=None)])
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], p=p))

    def test_a_pull_request_with_no_head_sha_stays_stale(self):
        p = pr([run("pytest"), run("shell")])
        p["headRefOid"] = ""
        self.assert_stale(self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], p=p))

    def test_nothing_moved_asks_for_no_file_lists(self):
        r = self.go(["scripts/foo.py"], [], [], tip=BASE_OLD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = self.args.read_text()
        self.assertNotIn("pulls/", said)
        self.assertNotIn("compare/", said)

    def test_only_reads_are_made(self):
        self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["docs/a.md"])
        said = self.args.read_text()
        self.assertIn("compare/", said)
        for word in ("pr merge", "POST", "PUT", "PATCH", "DELETE", "--method", "-X "):
            self.assertNotIn(word, said)

    def test_allow_stale_still_passes_without_asking_for_lists(self):
        r = self.go(["scripts/foo.py"], [("aaaaaaaa11112222", "t")], ["scripts/foo.py"], flags=("--allow-stale",))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("allow-stale", r.stdout)
        self.assertNotIn("compare/", self.args.read_text())

    def test_a_sound_change_is_still_held_after_the_race_is_relieved(self):
        p = pr([run("Lint and build"), run("Sound gate")])
        p["url"] = "https://github.com/%s/pull/7" % STAGE
        r = self.go(["public/audio/performance/count-me-in/vocals.mp3"], [("aaaaaaaa11112222", "t")], ["docs/a.md"], p=p, flags=("-R", STAGE))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("NEEDS-EAR:"), r.stdout)
        self.assertNotIn("gh pr merge", r.stdout)


if __name__ == "__main__":
    unittest.main()

