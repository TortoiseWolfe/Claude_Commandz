"""lane_merge.py: checks everything, then squash-merges one pull request, and refuses on anything doubtful.

Every pull request, log and diff here is invented; a fake gh program stands in for GitHub and records each call it gets."""

import datetime
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import lane_merge  # noqa: E402

TOOL = str(SCRIPTS / "lane_merge.py")
REPO = "example-org/reviewed-app"
HEAD = "0123456789abcdef0123456789abcdef01234567"
MERGE_OID = "eaa22110ffffffffffffffffffffffffffffffff"

FAKE_GH = '''#!%(py)s
import json, os, sys
sc = json.load(open(os.environ["FAKE_GH_SCENARIO"]))
calls = os.environ["FAKE_GH_CALLS"]
args = sys.argv[1:]
prior = [json.loads(l) for l in open(calls)] if os.path.exists(calls) else []
open(calls, "a").write(json.dumps(args) + "\\n")
if args[:2] == ["pr", "view"]:
    views = sum(1 for c in prior if c[:2] == ["pr", "view"])
    # first view: the pull request; second view: the re-check just before the merge; later views: after the merge
    print(json.dumps(sc["pr"] if views == 0 else sc.get("recheck", sc["pr"]) if views == 1 else sc.get("after", sc["pr"])))
elif args[:2] == ["pr", "diff"]:
    if "--name-only" in args:
        if sc.get("names_fail"):
            sys.stderr.write("no diff\\n"); sys.exit(1)
        print(sc["names"])
    else:
        if sc.get("diff_fail"):
            sys.stderr.write("no diff\\n"); sys.exit(1)
        print(sc["diff"])
elif args[:1] == ["api"] and any(a.startswith("repos/") and "/commits/" in a for a in args[1:3]):
    # the base branch's tip: "<sha> <committer date>"
    if sc.get("base_fail"):
        sys.stderr.write("HTTP 502\\n"); sys.exit(1)
    print(sc.get("base_tip", "b" * 40 + " 2026-11-11T09:00:00Z"))
elif args[:1] == ["api"] and any(a.startswith("repos/") and "/pulls/" in a and a.endswith("/files") for a in args[1:4]):
    print("\\n".join(sc.get("pr_files", [])))
elif args[:1] == ["api"] and any(a.startswith("repos/") and "/compare/" in a for a in args[1:3]):
    if sc.get("compare") is None:
        sys.stderr.write("HTTP 404\\n"); sys.exit(1)
    print("\\n".join(sc["compare"]))
elif args[:1] == ["api"] and "/contents/" in args[-1]:
    wf = sc.get("workflows")
    if wf is None:
        sys.stderr.write("HTTP 404\\n"); sys.exit(1)
    path = args[-1].split("/contents/", 1)[1].split("?")[0]
    if path == ".github/workflows":
        print(json.dumps([{"type": "file", "path": p} for p in wf]))
    elif path in wf:
        sys.stdout.write(wf[path])
    else:
        sys.stderr.write("HTTP 404\\n"); sys.exit(1)
elif args[:1] == ["api"]:
    allowed = "--allow-escape-sequences" in args
    if allowed and sc.get("old_gh"):
        sys.stderr.write("unknown flag: --allow-escape-sequences\\n"); sys.exit(1)
    job = args[-1].split("/")[-2]
    text = sc["logs"].get(job)
    if text is None:
        sys.stderr.write("HTTP 410\\n"); sys.exit(1)
    if "\\x1b" in text and not allowed and not sc.get("old_gh"):
        # what the real gh does with a job log: it holds colour codes, and gh will not print them unasked
        sys.stderr.write("the response contains terminal escape sequences; pass --allow-escape-sequences to output it anyway\\n")
        sys.exit(1)
    sys.stdout.write(text)
elif args[:2] == ["pr", "merge"]:
    if sc.get("merge_fail"):
        sys.stderr.write(sc["merge_fail"] + "\\n"); sys.exit(1)
else:
    sys.stderr.write("unexpected gh call\\n"); sys.exit(9)
'''

# The script reads nothing from the environment that could point it at another gh, list or state folder, so the tests load it
# as a module and set those four names themselves. Running the file itself (TOOL) always uses the real ones.
RUNNER = '''import os, sys
sys.path.insert(0, os.environ["T_SCRIPTS"])
import lane_merge
lane_merge.GH_PROGRAM = os.environ["T_GH"]
lane_merge.OWN_REVIEW_PATH = os.environ["T_OWN_REVIEW"]
lane_merge.MERGE_REPOS_PATH = os.environ["T_MERGE_REPOS"]
lane_merge.STATE_DIR = os.environ["T_STATE_DIR"]
sys.exit(lane_merge.main(sys.argv[1:]))
'''

PYTEST_OK = "2026-11-11T10:00:01.1234567Z \x1b[32m============ 521 passed in 3.2s ============\x1b[0m\n"
DIFF_OK = "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-old\n+new\n"


def job(name, n, conclusion="SUCCESS"):
    return {"__typename": "CheckRun", "name": name, "status": "COMPLETED", "conclusion": conclusion, "startedAt": "2026-11-11T10:00:00Z",
            "detailsUrl": "https://github.com/%s/actions/runs/9/job/%d" % (REPO, n)}


def pr_json(rollup=None, **kw):
    p = {"number": 51, "title": "Invented change", "state": "OPEN", "mergeable": "MERGEABLE", "isDraft": False,
         "headRefOid": HEAD, "baseRefName": "main", "mergeCommit": None,
         "url": "https://github.com/%s/pull/51" % REPO,
         "statusCheckRollup": rollup if rollup is not None else [job("pytest", 101), job("shell", 102)]}
    p.update(kw)
    return p


def scenario(**kw):
    s = {"pr": pr_json(), "after": pr_json(state="MERGED", mergeCommit={"oid": MERGE_OID}),
         "logs": {"101": PYTEST_OK, "102": PYTEST_OK}, "names": "src/app.py", "diff": DIFF_OK}
    s.update(kw)
    return s


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.gh = self.d / "gh"
        self.gh.write_text(FAKE_GH % {"py": sys.executable})
        self.gh.chmod(0o755)
        self.calls = self.d / "calls.jsonl"
        self.state = self.d / "state"
        self.listfile = self.d / "own-review.txt"
        self.listfile.write_text("# repos that keep their own review\nexample-org/other-*\n\n")
        self.allowfile = self.d / "merge-repos.txt"
        self.allowfile.write_text("# repos we merge in\nexample-org/*\n\n")

    def go(self, sc=None, *extra, env=None, repo=REPO, listed=True, allowed=True):
        sc = sc if sc is not None else scenario()
        if self.calls.exists():
            self.calls.unlink()
        (self.d / "scenario.json").write_text(json.dumps(sc))
        e = dict(os.environ, T_SCRIPTS=str(SCRIPTS), T_GH=str(self.gh), FAKE_GH_SCENARIO=str(self.d / "scenario.json"),
                 FAKE_GH_CALLS=str(self.calls), MERGE_GATE_NOW="8:05 PM", T_STATE_DIR=str(self.state),
                 T_OWN_REVIEW=str(self.listfile if listed else self.d / "missing.txt"),
                 T_MERGE_REPOS=str(self.allowfile if allowed else self.d / "missing-repos.txt"))
        e.update(env or {})
        return subprocess.run([sys.executable, "-c", RUNNER, "51", "-R", repo, *extra], capture_output=True, text=True, env=e)

    def calls_made(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def merges(self):
        return [c for c in self.calls_made() if c[:2] == ["pr", "merge"]]

    def rollup_file(self):
        return self.state / ("merge-rollup-%s.md" % datetime.date.today().isoformat())

    def refused(self, r, *words):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("REFUSED: "), r.stdout)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1, r.stdout)
        for w in words:
            self.assertIn(w, r.stdout)
        self.assertEqual(self.merges(), [], "gh pr merge must never be called on a refusal")
        self.assertFalse(self.rollup_file().exists())


class CleanMerge(Base):
    def test_a_clean_merge_pins_the_head_and_writes_the_rollup_line(self):
        r = self.go()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.merges(), [["pr", "merge", "51", "-R", REPO, "--squash", "--delete-branch",
                                          "--match-head-commit", HEAD]])
        want = ("- 8:05 PM example-org/reviewed-app PR 51 (Invented change) squash-merged eaa22110 on green "
                "(2 checks: pytest, shell; 0 skipped, read from 2 job logs; lane_merge.py).")
        self.assertEqual(self.rollup_file().read_text(), want + "\n")
        self.assertEqual(r.stdout.splitlines(), [want, "not readable: none; no test summary in: none", "MERGED"])

    def test_the_rollup_file_is_appended_not_replaced(self):
        self.state.mkdir()
        self.rollup_file().write_text("- earlier line\n")
        self.go()
        lines = self.rollup_file().read_text().splitlines()
        self.assertEqual(lines[0], "- earlier line")
        self.assertEqual(len(lines), 2)

    def test_check_mode_merges_nothing_and_writes_nothing(self):
        r = self.go(None, "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("WOULD MERGE example-org/reviewed-app PR 51"), r.stdout)
        self.assertIn("0 skipped, read from 2 job logs", r.stdout)
        self.assertEqual(self.merges(), [])
        self.assertFalse(self.state.exists())

    def test_check_mode_still_refuses(self):
        r = self.go(scenario(pr=pr_json(isDraft=True)), "--check")
        self.refused(r, "draft")

    def test_checks_that_are_not_actions_jobs_are_listed_as_not_readable(self):
        status = {"__typename": "StatusContext", "context": "ci/old", "state": "SUCCESS", "startedAt": "2026-11-11T10:00:00Z"}
        r = self.go(scenario(pr=pr_json([job("pytest", 101), status])), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("not readable: ci/old", r.stdout)

    def test_only_unreadable_checks_means_no_proof_and_a_refusal(self):
        status = {"__typename": "StatusContext", "context": "ci/old", "state": "SUCCESS", "startedAt": "2026-11-11T10:00:00Z"}
        r = self.go(scenario(pr=pr_json([status])))
        self.refused(r, "could not find a test summary")


class OwnReviewList(Base):
    def test_a_missing_list_refuses_fail_closed(self):
        r = self.go(listed=False)
        self.refused(r, "own-review list not found at", "missing.txt", "the hub merges this one")

    def test_a_repo_on_the_list_is_refused_in_any_letter_case(self):
        r = self.go(None, repo="Example-Org/Other-App")
        self.refused(r, "keeps its own review process", "nobody here merges in it", "not a lane and not the hub")

    def test_an_own_review_refusal_never_says_the_hub_merges_it(self):
        r = self.go(None, repo="example-org/other-app")
        self.refused(r, "ask for a review the way that repo's own team does")
        self.assertNotIn("the hub merges this one", r.stdout + r.stderr)

    def test_comments_and_blank_lines_in_the_list_are_ignored(self):
        self.listfile.write_text("# example-org/*\n\n   \n")
        self.assertEqual(self.go(None, "--check").returncode, 0)

    def test_the_list_is_checked_before_gh_is_asked_anything(self):
        self.go(None, repo="example-org/other-app")
        self.assertEqual(self.calls_made(), [])


class MergeRepoList(Base):
    """Only a repo named on the list of repos we merge in gets through; every other repo is refused."""

    def test_a_repo_that_is_not_on_the_list_is_refused_before_gh_is_asked_anything(self):
        r = self.go(None, repo="someone-else/their-app")
        self.refused(r, "not on the list of repos we merge in", "merge-repos.txt", "the hub merges this one")
        self.assertEqual(self.calls_made(), [])

    def test_a_missing_list_refuses_fail_closed(self):
        r = self.go(allowed=False)
        self.refused(r, "list of repos we merge in not found at", "missing-repos.txt", "the hub merges this one")
        self.assertEqual(self.calls_made(), [])

    def test_a_list_with_no_patterns_refuses_every_repo(self):
        self.allowfile.write_text("# nothing yet\n\n   \n")
        self.refused(self.go(), "not on the list of repos we merge in")

    def test_an_owner_wildcard_line_lets_that_owners_repos_through_in_any_letter_case(self):
        self.allowfile.write_text("Example-Org/*\n")
        self.assertEqual(self.go(None, "--check").returncode, 0)
        self.assertEqual(self.go(None, "--check", repo="EXAMPLE-ORG/Reviewed-App").returncode, 0)

    def test_a_line_naming_one_repo_lets_only_that_repo_through(self):
        self.allowfile.write_text("example-org/reviewed-app\n")
        self.assertEqual(self.go(None, "--check").returncode, 0)
        self.refused(self.go(None, repo="example-org/reviewed-app-2"), "not on the list of repos we merge in")

    def test_an_owner_whose_name_only_starts_the_same_is_refused(self):
        self.refused(self.go(None, repo="example-org-evil/reviewed-app"), "not on the list of repos we merge in")

    def test_the_own_review_list_wins_when_a_repo_is_on_both(self):
        self.allowfile.write_text("example-org/*\nexample-org/other-app\n")
        self.refused(self.go(None, repo="example-org/other-app"), "keeps its own review process")

    def test_a_line_that_does_not_name_its_owner_in_full_refuses_even_a_repo_another_line_allows(self):
        for bad in ("*/*", "*", "exam*/reviewed-app", "example-or?/reviewed-app", "[e]xample-org/*", "reviewed-app",
                    "example-org/sub/app", "/reviewed-app"):
            self.allowfile.write_text("example-org/*\n%s\n" % bad)
            if self.calls.exists():
                self.calls.unlink()
            r = self.go()
            self.refused(r, "does not name its owner in full", repr(bad))
            self.assertEqual(self.calls_made(), [], bad)


class PullRequestState(Base):
    def test_a_draft_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json(isDraft=True))), "draft")

    def test_a_conflict_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json(mergeable="CONFLICTING"))), "conflicts")

    def test_a_closed_pull_request_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json(state="CLOSED"))), "CLOSED")

    def test_a_pending_check_is_refused(self):
        pending = {"__typename": "CheckRun", "name": "shell", "status": "IN_PROGRESS", "conclusion": "",
                   "detailsUrl": "https://github.com/x/y/actions/runs/9/job/102"}
        self.refused(self.go(scenario(pr=pr_json([job("pytest", 101), pending]))), "not green", "PENDING")

    def test_a_failed_check_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json([job("pytest", 101), job("shell", 102, "FAILURE")]))), "RED")

    def test_a_skipped_job_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json([job("pytest", 101), job("shell", 102, "SKIPPED")]))), "SKIPS")

    def test_no_checks_is_refused(self):
        self.refused(self.go(scenario(pr=pr_json([]))), "NO CHECKS")


class LogSkips(Base):
    def with_log(self, text):
        return self.go(scenario(logs={"101": text, "102": PYTEST_OK}))

    def test_pytest_skips_are_refused(self):
        r = self.with_log("=== 3360 passed, 2 skipped in 12.3s ===\n")
        self.refused(r, "pytest", "2 skipped")

    def test_pytest_deselected_is_refused(self):
        self.refused(self.with_log("=== 12 passed, 1 deselected ===\n"), "deselected")

    # 13 Dec 2026 (workspace PRs 150 and 151): pipeline-tests runs "-m 'not requires_blender'" and prints "104 passed, 9 deselected"; blender-tests runs
    # "-m 'requires_blender'" and prints "9 passed, 104 deselected". Each job's deselected tests are exactly what the other job ran, so nothing was left out.
    # Both jobs print their summary twice (the test output and the workflow's own "tail -1"), as the real logs do.
    @staticmethod
    def marker_log(expr, passed, deselected):
        cmd = "2026-12-14T03:31:33.0Z   -m '%s' \\\n" % expr
        line = "2026-12-14T03:31:35.8Z %d passed, %d deselected in 2.11s\n" % (passed, deselected)
        return "2026-12-14T03:31:33.0Z python3 -m pytest -q \\\n" + cmd + line + line

    def pair(self, a=(104, 9), b=(9, 104), expr_b="requires_blender", extra=None):
        logs = {"101": self.marker_log("not requires_blender", *a), "102": self.marker_log(expr_b, *b)}
        logs.update(extra or {})
        roll = [job("pipeline-tests", 101), job("blender-tests", 102)]
        return self.go(scenario(pr=pr_json(rollup=roll), logs=logs))

    def test_deselected_tests_that_the_opposite_marker_job_ran_are_clean(self):
        r = self.pair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.merges()), 1)

    def test_deselected_tests_the_opposite_job_did_not_run_are_refused(self):
        self.refused(self.pair(b=(8, 104)), "deselected")  # the other job passed 8, not the 9 that were left out

    def test_deselected_without_an_opposite_marker_is_refused(self):
        self.refused(self.pair(expr_b="slow"), "deselected")  # a different filter is not the opposite one

    def test_a_real_skip_in_the_opposite_job_still_refuses(self):
        extra = {"102": self.marker_log("requires_blender", 9, 104).replace("9 passed,", "9 passed, 1 skipped,")}
        self.refused(self.pair(extra=extra), "skipped")

    def test_one_job_cannot_vouch_for_two(self):
        roll = [job("pipeline-tests", 101), job("pipeline-tests-2", 103), job("blender-tests", 102)]
        logs = {"101": self.marker_log("not requires_blender", 104, 9), "103": self.marker_log("not requires_blender", 104, 9),
                "102": self.marker_log("requires_blender", 9, 104)}
        r = self.go(scenario(pr=pr_json(rollup=roll), logs=logs))
        self.refused(r, "deselected")

    def test_pytest_xfailed_is_refused(self):
        self.refused(self.with_log("=== 12 passed, 1 xfailed in 1.0s ===\n"), "xfailed")

    def test_vitest_skips_are_refused(self):
        self.refused(self.with_log(" Tests  10 passed | 2 skipped (12)\n"), "skipped")

    def test_vitest_test_files_skips_are_refused(self):
        self.refused(self.with_log(" Test Files  3 passed | 1 skipped (4)\n"), "skipped")

    def test_jest_skips_are_refused(self):
        self.refused(self.with_log("Tests:  2 skipped, 10 passed, 12 total\n"), "skipped")

    def test_jest_todo_is_refused(self):
        self.refused(self.with_log("Tests:  1 todo, 10 passed, 11 total\n"), "todo")

    def test_playwright_skips_and_flaky_are_refused(self):
        self.refused(self.with_log("  10 passed (30s)\n  3 skipped\n"), "3 skipped")
        self.calls.unlink()
        self.refused(self.with_log("  10 passed (30s)\n  1 flaky\n"), "flaky")

    def test_node_test_skips_are_refused(self):
        self.refused(self.with_log("# tests 5\n# pass 3\n# skipped 2\n"), "skipped 2")
        self.calls.unlink()
        self.refused(self.with_log("ℹ tests 5\nℹ todo 1\n"), "todo 1")

    def test_phpunit_skipped_is_refused(self):
        self.refused(self.with_log("Tests: 5, Assertions: 9, Skipped: 3.\n"), "Skipped: 3")

    def test_phpunit_ok_but_incomplete_is_refused(self):
        self.refused(self.with_log("OK, but incomplete, skipped, or risky tests!\n"), "incomplete")

    def test_tap_skip_is_refused(self):
        self.refused(self.with_log("1..4\nok 1 - a\nok 4 # SKIP no network\n"), "SKIP")

    def test_go_skip_is_refused(self):
        self.refused(self.with_log("--- SKIP: TestThing (0.00s)\nok  \texample/pkg\t0.01s\n"), "SKIP")

    def test_zero_counts_count_as_a_suite_that_ran(self):
        for text in ("=== 521 passed in 3s ===\n", "=== 5 passed, 0 skipped, 0 deselected in 1s ===\n",
                     "# tests 5\n# pass 5\n# skipped 0\n# todo 0\n", " Tests  10 passed (10)\n"):
            self.assertEqual(self.go(scenario(logs={"101": text, "102": text}), "--check").returncode, 0, text)

    def test_a_line_with_timestamp_and_colour_codes_is_still_read(self):
        text = "2026-11-11T10:00:01.1234567Z \x1b[1m\x1b[33m=== 5 passed, 2 skipped in 1.0s ===\x1b[0m\n"
        self.refused(self.with_log(text), "2 skipped")

    def test_no_summary_in_any_log_is_refused(self):
        r = self.go(scenario(logs={"101": "building\nall done\n", "102": "more noise\n"}))
        self.refused(r, "could not find a test summary", "zero skips is not proven")

    def test_one_log_with_a_summary_is_enough_and_the_quiet_job_is_named(self):
        r = self.go(scenario(logs={"101": PYTEST_OK, "102": "lint ok\n"}), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("not readable: none; no test summary in: shell", r.stdout)

    def test_the_quiet_job_is_named_after_a_real_merge_too(self):
        r = self.go(scenario(logs={"101": PYTEST_OK, "102": "lint ok\n"}))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout.splitlines()[1:], ["not readable: none; no test summary in: shell", "MERGED"])

    def test_a_quiet_job_that_is_not_a_known_non_test_job_is_refused(self):
        # A test job that ran nothing prints no summary either, so only the named non-test jobs may be quiet.
        for name in ("unit", "e2e", "shell-tests", "gitleaks2", "lint"):
            if self.calls.exists():
                self.calls.unlink()
            r = self.go(scenario(pr=pr_json([job("pytest", 101), job(name, 102)]), logs={"101": PYTEST_OK, "102": "all done\n"}))
            self.refused(r, "job %r is green but its log shows no test summary" % name, "not a known non-test job",
                         "email-guard, gitleaks, shell", "zero skips is not proven")

    def test_each_known_non_test_job_may_be_quiet_in_any_letter_case(self):
        rollup = [job("pytest", 101), job("gitleaks", 102), job("Email-Guard", 103), job("SHELL", 104)]
        logs = {"101": PYTEST_OK, "102": "no leaks found\n", "103": "ok\n", "104": "lint ok\n"}
        r = self.go(scenario(pr=pr_json(rollup), logs=logs), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("no test summary in: gitleaks, Email-Guard, SHELL", r.stdout)

    # The "pytest" roll-up job of scripts-tests.yml runs no tests; it prints "pytest suite: success; pytest leak: success".
    ROLLUP_LOG = "2026-12-09T10:00:01.1234567Z pytest suite: success; pytest leak: success\n"

    def rollup_pr(self, suite=True, leak=True):
        jobs = [job("pytest", 103)]
        logs = {"103": self.ROLLUP_LOG}
        if suite:
            jobs.append(job("pytest suite", 101))
            logs["101"] = PYTEST_OK
        if leak:
            jobs.append(job("pytest leak", 102))
            logs["102"] = PYTEST_OK
        return scenario(pr=pr_json(jobs), logs=logs)

    def test_the_pytest_roll_up_may_be_quiet_when_its_two_jobs_show_summaries(self):
        r = self.go(self.rollup_pr(), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("no test summary in: pytest", r.stdout)

    def test_the_pytest_roll_up_is_refused_when_a_job_it_rolls_up_is_missing_or_quiet(self):
        for kwargs in ({"suite": False}, {"leak": False}, {"suite": False, "leak": False}):
            if self.calls.exists():
                self.calls.unlink()
            sc = self.rollup_pr(**kwargs)
            if kwargs.get("suite") is False and kwargs.get("leak") is False:
                # nothing shows a summary at all
                self.refused(self.go(sc), "could not find a test summary")
            else:
                self.refused(self.go(sc), "job 'pytest' is green but its log shows no test summary", "not a known non-test job")

    # Issue 412: the gate now names three jobs: "pytest suite: success; pytest hooks: success; pytest leak: success".
    THREE_LOG = "2026-12-17T10:00:01.1234567Z pytest suite: success; pytest hooks: success; pytest leak: success\n"

    def three_job_pr(self, hooks=True, hooks_log=None, gate_log=None):
        jobs = [job("pytest", 103), job("pytest suite", 101), job("pytest leak 0", 200), job("pytest leak 1", 201)]
        logs = {"103": gate_log or self.THREE_LOG, "101": PYTEST_OK, "200": PYTEST_OK, "201": PYTEST_OK}
        if hooks:
            jobs.append(job("pytest hooks", 102))
            logs["102"] = hooks_log or PYTEST_OK
        return scenario(pr=pr_json(jobs), logs=logs)

    def test_the_three_job_gate_may_be_quiet_when_suite_hooks_and_leak_each_show_a_summary(self):
        r = self.go(self.three_job_pr(), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_three_job_gate_is_refused_when_the_hook_job_is_missing_quiet_or_not_success(self):
        for sc in (self.three_job_pr(hooks=False), self.three_job_pr(hooks_log="all done\n"),
                   self.three_job_pr(gate_log=self.THREE_LOG.replace("hooks: success", "hooks: cancelled"))):
            self.refused(self.go(sc), "job 'pytest' is green but its log shows no test summary")

    # Issue 354: the gate names "pytest leak", the checks are the matrix legs "pytest leak 0" to "pytest leak 3".
    def matrix_pr(self, legs=("0", "1", "2", "3"), quiet=(), dup=()):
        jobs = [job("pytest", 103), job("pytest suite", 101)]
        logs = {"103": self.ROLLUP_LOG, "101": PYTEST_OK}
        for i, leg in enumerate(legs):
            jobs.append(job("pytest leak %s" % leg, 200 + i))
            logs[str(200 + i)] = "all done\n" if leg in quiet else PYTEST_OK
        for i, leg in enumerate(dup):
            jobs.append(job("pytest leak %s" % leg, 300 + i))
            logs[str(300 + i)] = PYTEST_OK
        return scenario(pr=pr_json(jobs), logs=logs)

    def test_a_roll_up_of_matrix_legs_may_be_quiet_when_every_leg_shows_a_summary(self):
        r = self.go(self.matrix_pr(), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_roll_up_of_matrix_legs_is_refused_when_one_leg_shows_no_summary(self):
        self.refused(self.go(self.matrix_pr(quiet=("2",))), "job 'pytest' is green but its log shows no test summary")

    def test_a_roll_up_naming_a_job_with_no_check_and_no_matrix_leg_is_refused(self):
        self.refused(self.go(self.matrix_pr(legs=())), "job 'pytest' is green but its log shows no test summary")

    def test_a_matrix_leg_name_that_two_checks_share_is_refused(self):
        self.refused(self.go(self.matrix_pr(dup=("1",))), "job 'pytest' is green but its log shows no test summary")

    def test_a_matrix_leg_is_one_word_after_the_job_name(self):
        # "pytest leak extra thing" is not a leg of "pytest leak"; with no leg and no exact check the gate is refused
        jobs = [job("pytest", 103), job("pytest suite", 101), job("pytest leak extra thing", 201)]
        sc = scenario(pr=pr_json(jobs), logs={"103": self.ROLLUP_LOG, "101": PYTEST_OK, "201": PYTEST_OK})
        self.refused(self.go(sc), "job 'pytest' is green but its log shows no test summary")

    # Issue 393: the real PR 401 check set (run 50053444678) and the real log of its "pytest" gate job (job 154328401411), saved byte for byte.
    # The gate prints "pytest suite: success; pytest leak: success"; the checks are "pytest suite" and the matrix legs "pytest leak 0" to "pytest leak 3".
    PR401_CHECKS = ["email-guard", "pytest suite", "gitleaks", "pytest leak 0", "pytest leak 1", "pytest leak 2", "pytest leak 3",
                    "shell part 0", "shell part 1", "shell part 2", "shell part 3", "accessibility (axe-core WCAG 2.2 AA)", "pytest", "shell"]
    PR401_GATE = (HERE / "fixtures" / "pr401_pytest_gate_log.txt").read_text(encoding="utf-8")

    def pr401(self, gate_log=None, quiet_leg=None):
        jobs, logs = [], {}
        for i, name in enumerate(self.PR401_CHECKS):
            jobs.append(job(name, 400 + i))
            logs[str(400 + i)] = "all done\n" if name == quiet_leg else PYTEST_OK
        logs[str(400 + self.PR401_CHECKS.index("pytest"))] = gate_log if gate_log is not None else self.PR401_GATE
        return scenario(pr=pr_json(jobs), logs=logs)

    def test_the_real_pr_401_gate_log_names_the_suite_and_the_leak_job(self):
        self.assertEqual(lane_merge.rollup_names(self.PR401_GATE), ["pytest suite", "pytest leak"])

    def test_pr_401_as_it_really_was_is_not_refused_for_its_pytest_gate(self):
        r = self.go(self.pr401(), "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_pr_401_is_refused_when_one_leak_leg_shows_no_summary(self):
        self.refused(self.go(self.pr401(quiet_leg="pytest leak 3")), "job 'pytest leak 3' is green but its log shows no test summary")

    def test_pr_401_is_refused_when_the_gate_log_reports_a_failed_job(self):
        failed = self.PR401_GATE.replace("pytest leak: success", "pytest leak: failure")
        self.refused(self.go(self.pr401(gate_log=failed)), "job 'pytest' is green but its log shows no test summary")

    # The gate's real log (issue 103): the shell source, then the `env:` block, then the line it prints. The env lines look like roll-up lines.
    @staticmethod
    def real_gate_log(suite="success", leak="success", printed=None):
        t = "2026-12-10T00:15:27.%dZ"
        printed = printed if printed is not None else "pytest suite: %s; pytest leak: %s" % (suite, leak)
        return "\n".join([
            t % 7291130 + " ##[group]Run echo \"pytest suite: $SUITE_RESULT; pytest leak: $LEAK_RESULT\"",
            t % 7292072 + " echo \"pytest suite: $SUITE_RESULT; pytest leak: $LEAK_RESULT\"",
            t % 7293266 + " if [ \"$SUITE_RESULT\" != \"success\" ] || [ \"$LEAK_RESULT\" != \"success\" ]; then exit 1; fi",
            t % 7619163 + " shell: /usr/bin/bash -e {0}",
            t % 7620392 + " env:",
            t % 7620956 + "   SUITE_RESULT: %s" % suite,
            t % 7621575 + "   LEAK_RESULT: %s" % leak,
            t % 7622339 + " ##[endgroup]",
            t % 7805996 + " " + printed,
            ""])

    def real_gate_pr(self, log, suite_log=None, leak_log=None, suite=True, leak=True):
        jobs = [job("pytest", 103)]
        logs = {"103": log}
        if suite:
            jobs.append(job("pytest suite", 101))
            logs["101"] = suite_log if suite_log is not None else PYTEST_OK
        if leak:
            jobs.append(job("pytest leak", 102))
            logs["102"] = leak_log if leak_log is not None else PYTEST_OK
        return scenario(pr=pr_json(jobs), logs=logs)

    def test_the_real_gate_log_with_its_env_block_is_accepted_when_both_jobs_show_clean_summaries(self):
        r = self.go(self.real_gate_pr(self.real_gate_log()), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("no test summary in: pytest", r.stdout)

    def test_the_real_gate_log_is_refused_when_an_upstream_job_has_skips_is_missing_or_failed(self):
        skipped = "=== 5 passed, 2 skipped in 1.0s ===\n"
        cases = [
            ("a skipped test in pytest suite", self.real_gate_pr(self.real_gate_log(), suite_log=skipped), "skipped"),
            ("a skipped test in pytest leak", self.real_gate_pr(self.real_gate_log(), leak_log=skipped), "skipped"),
            ("pytest leak missing", self.real_gate_pr(self.real_gate_log(), leak=False), "job 'pytest' is green but its log shows no test summary"),
            ("pytest suite missing", self.real_gate_pr(self.real_gate_log(), suite=False), "job 'pytest' is green but its log shows no test summary"),
            ("pytest suite has no summary", self.real_gate_pr(self.real_gate_log(), suite_log="all done\n"), "job 'pytest' is green but its log shows no test summary"),
            ("the gate printed a failure", self.real_gate_pr(self.real_gate_log(suite="failure")), "job 'pytest' is green but its log shows no test summary"),
            ("the gate printed a different line", self.real_gate_pr(self.real_gate_log(printed="all done")), "job 'pytest' is green but its log shows no test summary"),
        ]
        for label, sc, words in cases:
            if self.calls.exists():
                self.calls.unlink()
            with self.subTest(label):
                self.refused(self.go(sc), words)

    def test_a_log_with_only_env_lines_and_no_printed_line_is_refused(self):
        log = self.real_gate_log(printed="")
        self.refused(self.go(self.real_gate_pr(log)), "job 'pytest' is green but its log shows no test summary")

    def test_an_indented_line_that_looks_like_a_roll_up_is_not_the_gates_line(self):
        log = "2026-12-10T00:15:27.0000000Z   pytest suite: success; pytest leak: success\n"
        self.refused(self.go(self.real_gate_pr(log)), "job 'pytest' is green but its log shows no test summary")

    def test_any_gate_job_may_be_quiet_when_its_log_names_jobs_that_each_show_a_summary(self):
        log = "2026-12-09T10:00:01.1234567Z unit 1: success; unit 2: success; e2e: success\n"
        jobs = [job("gate", 101), job("unit 1", 102), job("unit 2", 103), job("e2e", 104)]
        logs = {"101": log, "102": PYTEST_OK, "103": PYTEST_OK, "104": PYTEST_OK}
        r = self.go(scenario(pr=pr_json(jobs), logs=logs), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("no test summary in: gate", r.stdout)

    def test_a_gate_job_is_refused_when_a_job_its_log_names_shows_no_summary(self):
        log = "unit 1: success; unit 2: success\n"
        jobs = [job("gate", 101), job("unit 1", 102), job("unit 2", 103)]
        r = self.go(scenario(pr=pr_json(jobs), logs={"101": log, "102": PYTEST_OK, "103": "all done\n"}))
        self.refused(r, "job 'gate' is green but its log shows no test summary")

    def test_a_gate_job_whose_log_names_a_failed_or_unknown_job_is_refused(self):
        for log in ("unit 1: failure\n", "unit 1: success; unit 9: success\n", "gate: success\n"):
            if self.calls.exists():
                self.calls.unlink()
            jobs = [job("gate", 101), job("unit 1", 102)]
            r = self.go(scenario(pr=pr_json(jobs), logs={"101": log, "102": PYTEST_OK}))
            self.refused(r, "job 'gate' is green but its log shows no test summary")

    def test_two_jobs_with_one_name_never_stand_in_for_each_other(self):
        # a gate that names "unit" is refused when a second job called "unit" ran nothing
        jobs = [job("gate", 101), job("unit", 102), job("unit", 103)]
        r = self.go(scenario(pr=pr_json(jobs), logs={"101": "unit: success\\n", "102": PYTEST_OK, "103": "all done\\n"}))
        self.refused(r, "is green but its log shows no test summary")
        self.calls.unlink()
        # and a second job called "gate" does not inherit the first one's roll-up log
        jobs = [job("gate", 101), job("unit", 102), job("gate", 103)]
        r = self.go(scenario(pr=pr_json(jobs), logs={"101": "unit: success\\n", "102": PYTEST_OK, "103": "all done\\n"}))
        self.refused(r, "job 'gate' is green but its log shows no test summary")

    def test_a_lone_pytest_job_that_ran_nothing_is_still_refused(self):
        sc = scenario(pr=pr_json([job("pytest", 101), job("lint", 102)]), logs={"101": "nothing here\n", "102": PYTEST_OK})
        self.refused(self.go(sc), "job 'pytest' is green but its log shows no test summary", "not a known non-test job")

    def test_a_known_non_test_job_still_has_its_skips_read(self):
        r = self.go(scenario(logs={"101": PYTEST_OK, "102": "# tests 5\n# pass 3\n# skipped 2\n"}))
        self.refused(r, "'shell'", "skipped 2")

    def test_a_skip_is_still_named_when_another_job_is_quiet_and_unknown(self):
        rollup = [job("unit", 101), job("pytest", 102)]
        r = self.go(scenario(pr=pr_json(rollup), logs={"101": "all done\n", "102": "=== 5 passed, 2 skipped in 1.0s ===\n"}))
        self.refused(r, "'pytest'", "2 skipped")

    def test_a_summary_with_subtests_counts_as_a_suite_that_ran(self):
        for text in ("3501 passed, 227 subtests passed in 275.53s (0:04:35)\n", "153 passed, 89 subtests passed in 4.58s\n",
                     "2026-11-11T10:00:01.1234567Z \x1b[32m\x1b[1m3501 passed\x1b[0m\x1b[32m, 227 subtests passed in 275.53s\x1b[0m\n"):
            r = self.go(scenario(logs={"101": text, "102": "lint ok\n"}), "--check")
            self.assertEqual(r.returncode, 0, text + r.stdout)
            self.assertIn("no test summary in: shell", r.stdout)

    def test_skipped_subtests_and_reruns_are_refused(self):
        self.refused(self.with_log("10 passed, 3 subtests skipped in 1.00s\n"), "3 subtests skipped")
        self.calls.unlink()
        self.refused(self.with_log("=== 10 passed, 1 rerun in 1.00s ===\n"), "1 rerun")

    def test_a_workflow_comment_echoed_into_the_log_is_not_a_summary(self):
        echo = ('2026-11-11T10:00:01.1234567Z \x1b[36;1m# A deselected test never runs either; pytest only counts it in the '
                'summary line ("5 deselected"), never as SKIPPED.\x1b[0m\n')
        r = self.go(scenario(logs={"101": echo + PYTEST_OK, "102": PYTEST_OK}), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.refused(self.go(scenario(logs={"101": echo, "102": echo})), "could not find a test summary")

    # ---- issue 207: the "shell part N" jobs print "N checks passed, M failed" and "shell tests run: N", not a pytest line ----

    SHELL_PART_LOG = ("2026-11-25T23:04:28.1384309Z \x1b[36;1mecho \"shell tests run: $ran\"\x1b[0m\n"
                      "2026-11-25T23:04:31.7719110Z 55 checks passed, 0 failed\n"
                      "2026-11-25T23:04:33.5589406Z ok - 33 checks passed\n"
                      "2026-11-25T23:04:40.1540334Z All 7 checks passed\n"
                      "2026-11-25T23:08:49.3203816Z ok   all checks passed on his own repo's PR wakes the hub\n"
                      "2026-11-25T23:11:40.4629915Z shell tests run: 18\n")

    def shell_part(self, text):
        rollup = [job("shell part 0", 101), job("pytest", 102)]
        return self.go(scenario(pr=pr_json(rollup), logs={"101": text, "102": PYTEST_OK}), "--check")

    def test_a_shell_part_log_with_files_run_and_no_failure_is_proven(self):
        r = self.shell_part(self.SHELL_PART_LOG)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("shell part 0", r.stdout.split("no test summary in:")[-1])

    def test_either_shell_line_alone_is_proven(self):
        for text in ("shell tests run: 18\n", "55 checks passed, 0 failed\n"):
            r = self.shell_part(text)
            self.assertEqual(r.returncode, 0, text + r.stdout)
            self.assertNotIn("shell part 0", r.stdout.split("no test summary in:")[-1], text)

    def test_a_shell_part_that_ran_nothing_is_still_refused(self):
        for text in ("shell tests run: 0\n", "0 checks passed, 0 failed\n", "echo \"shell tests run: $ran\"\n"):
            self.refused(self.go(scenario(pr=pr_json([job("shell part 0", 101)]), logs={"101": text})), "could not find a test summary")
            self.calls.unlink()
            self.refused(self.go(scenario(pr=pr_json([job("shell part 0", 101), job("pytest", 102)]), logs={"101": text, "102": PYTEST_OK})),
                         "'shell part 0'", "no test summary")
            self.calls.unlink()

    def test_a_shell_check_failure_is_refused_even_in_a_green_job(self):
        self.refused(self.shell_part("55 checks passed, 2 failed\nshell tests run: 18\n"), "'shell part 0'", "2 skipped or unclean")

    def test_other_checks_lines_are_not_a_shell_summary(self):
        for text in ("ok - 33 checks passed\n", "All 7 checks passed\n", "ok   all checks passed on his own repo's PR wakes the hub\n",
                     "55 checks passed, 0 failed in the lint step\n"):
            self.refused(self.go(scenario(pr=pr_json([job("shell part 0", 101)]), logs={"101": text})), "could not find a test summary")
            self.calls.unlink()

    def test_a_log_that_cannot_be_fetched_is_refused(self):
        r = self.go(scenario(logs={"101": PYTEST_OK}))
        self.refused(r, "could not fetch the CI log")

    def test_logs_are_fetched_with_the_api_path_for_the_job(self):
        self.go(None, "--check")
        apis = [c for c in self.calls_made() if c[0] == "api" and "/actions/jobs/" in c[-1]]
        self.assertEqual(apis, [["api", "--allow-escape-sequences", "repos/%s/actions/jobs/101/logs" % REPO],
                                ["api", "--allow-escape-sequences", "repos/%s/actions/jobs/102/logs" % REPO]])

    def test_an_older_gh_without_the_colour_code_flag_is_asked_again_without_it(self):
        r = self.go(scenario(old_gh=True), "--check")
        self.assertEqual(r.returncode, 0, r.stdout)
        apis = [c for c in self.calls_made() if c[0] == "api" and "/actions/jobs/" in c[-1]]
        self.assertEqual(apis[:2], [["api", "--allow-escape-sequences", "repos/%s/actions/jobs/101/logs" % REPO],
                                    ["api", "repos/%s/actions/jobs/101/logs" % REPO]])

    def test_an_older_gh_still_has_its_skips_read(self):
        self.refused(self.go(scenario(old_gh=True, logs={"101": "=== 5 passed, 2 skipped in 1.0s ===\n", "102": PYTEST_OK})),
                     "2 skipped")


class RepoQuietJobs(Base):
    SH = "TortoiseWolfe/ScriptHammer"
    NAMES = ("Is a Supabase project configured?", "Does this change need E2E?", "Build the app once for every shard",
             "Build with band overlay", "Validate Component Structure", "Live auth config matches the repo",
             "Auth Config Drift result", "Component Structure result", "Conformance result", "Signup Mailer result",
             "E2E (local) result")

    def run_in(self, repo, names):
        self.allowfile.write_text("example-org/*\nTortoiseWolfe/ScriptHammer\n")
        rollup = [job("pytest", 101)] + [job(n, 102 + i) for i, n in enumerate(names)]
        logs = {"101": PYTEST_OK}
        logs.update({str(102 + i): "Supabase project configured\n" for i in range(len(names))})
        return self.go(scenario(pr=pr_json(rollup), logs=logs), "--check", repo=repo)

    def test_scripthammers_own_non_test_jobs_may_be_quiet_there(self):
        r = self.run_in(self.SH, self.NAMES)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no test summary in: " + ", ".join(self.NAMES), r.stdout)

    def test_the_same_names_are_refused_in_any_other_repo(self):
        for name in self.NAMES:
            r = self.run_in(REPO, (name,))
            self.refused(r, "job %r is green but its log shows no test summary" % name, "email-guard, gitleaks, shell)")

    def test_a_job_that_is_not_listed_is_still_refused_there(self):
        for name in ("Test", "chromium-gen 1/6", "Conformance result 2"):
            r = self.run_in(self.SH, (name,))
            self.refused(r, "job %r is green but its log shows no test summary" % name)

    def test_two_checks_sharing_a_listed_name_are_refused(self):
        r = self.run_in(self.SH, ("Conformance result", "Conformance result"))
        self.refused(r, "job 'Conformance result' is green but its log shows no test summary")

    def test_a_skip_in_a_listed_job_still_refuses(self):
        self.allowfile.write_text("TortoiseWolfe/ScriptHammer\n")
        rollup = [job("pytest", 101), job("Conformance result", 102)]
        r = self.go(scenario(pr=pr_json(rollup), logs={"101": PYTEST_OK, "102": "  3 skipped\n"}), "--check", repo=self.SH)
        self.refused(r, "job 'Conformance result' shows 3 skipped")


class Diff(Base):
    def named(self, path, diff=DIFF_OK):
        return self.go(scenario(names=path, diff=diff))

    def test_a_migration_path_is_refused(self):
        self.refused(self.named("db/migrations/0001_init.py"), "database migration or a deploy step", "db/migrations/0001_init.py")

    def test_other_database_paths_are_refused(self):
        for path in ("supabase/schema/x.sql", "prisma/schema.prisma", "alembic/env.py", "db/migrate/1.rb",
                     "web/modules/x/x.install", "web/modules/x/x.post_update.php", "web/modules/x/x.deploy.php"):
            self.setUp()
            self.refused(self.named(path), "the hub decides this one")

    def test_a_deploy_workflow_path_is_refused(self):
        self.refused(self.named(".github/workflows/deploy-prod.yml"), "deploy, release or publish workflow")

    def test_any_change_to_the_ci_itself_is_refused(self):
        for path in (".github/workflows/ci.yml", ".github/actions/setup/action.yml", ".github/scripts/coverage.py",
                     ".GitHub/Workflows/CI.yml"):
            self.setUp()
            self.refused(self.named(path), "this change edits the CI itself; the hub merges this one", path)

    def test_a_folder_that_only_looks_like_dot_github_is_allowed(self):
        self.assertEqual(self.go(scenario(names="docs/.github/notes.md"), "--check").returncode, 0)

    def test_a_migration_renamed_away_is_refused_by_its_old_name(self):
        patch = ("diff --git a/db/migrations/0002_users.py b/attic/0002_users.py\nsimilarity index 100%\n"
                 "rename from db/migrations/0002_users.py\nrename to attic/0002_users.py\n")
        self.refused(self.named("attic/0002_users.py", patch), "database migration or a deploy step", "db/migrations/0002_users.py")

    def test_a_deleted_migration_is_refused_even_when_the_file_list_leaves_it_out(self):
        patch = DIFF_OK + ("diff --git a/schema/users.sql b/schema/users.sql\ndeleted file mode 100644\nindex 1111111..0000000\n"
                           "--- a/schema/users.sql\n+++ /dev/null\n@@ -1 +0,0 @@\n-select 1;\n")
        self.refused(self.named("src/app.py", patch), "schema/users.sql", "a .sql file")

    def test_a_ci_file_renamed_away_is_refused_by_its_old_name(self):
        patch = ("diff --git a/.github/workflows/ci.yml b/attic/ci.yml\nsimilarity index 90%\n"
                 "rename from .github/workflows/ci.yml\nrename to attic/ci.yml\n")
        self.refused(self.named("attic/ci.yml", patch), "edits the CI itself", ".github/workflows/ci.yml")

    def test_a_quoted_old_name_is_still_read(self):
        patch = ('diff --git "a/db/migrations/caf\\303\\251.py" "b/attic/caf\\303\\251.py"\nsimilarity index 100%\n'
                 'rename from "db/migrations/caf\\303\\251.py"\nrename to "attic/caf\\303\\251.py"\n')
        self.refused(self.named("attic/x.py", patch), "a folder named migrations")

    def test_a_changed_line_that_looks_like_a_file_header_is_not_a_path(self):
        patch = DIFF_OK + "--- a/db/migrations/0001_init.py\n+++ b/deploy.sh\n"
        self.assertEqual(self.go(scenario(diff=patch), "--check").returncode, 0)

    def test_deploy_files_and_folders_are_refused(self):
        for path in ("deploy.sh", "Procfile", "fly.toml", "vercel.json", "netlify.toml", "eas.json", "ops/deploy/run.sh",
                     "docker-compose.yml", "compose.prod.yml", "Dockerfile", "app/Dockerfile.dev"):
            self.setUp()
            self.refused(self.named(path), "the hub decides this one")

    def test_compose_and_dockerfiles_under_tests_are_allowed(self):
        for path in ("tests/docker-compose.yml", "tests/fixtures/Dockerfile"):
            self.assertEqual(self.go(scenario(names=path), "--check").returncode, 0, path)

    def test_an_added_drupal_update_line_is_refused(self):
        patch = DIFF_OK + "+function mymodule_update_9001() {\n"
        self.refused(self.named("src/app.py", patch), "src/app.py", "_update_")

    def test_other_added_deploy_lines_are_refused(self):
        for added in ("+function mymodule_post_update_fix() {", "+function mymodule_deploy_things() {", "+ * Implements hook_update_N().",
                      "+create table users (id int);", "+DROP TABLE users;", "+DROP COLUMN name"):
            self.setUp()
            self.refused(self.named("src/app.py", DIFF_OK + added + "\n"), "the hub decides this one")

    def test_an_added_alter_table_line_is_refused(self):
        self.refused(self.named("src/app.py", DIFF_OK + "+ALTER TABLE users ADD x int;\n"), "ALTER TABLE")

    def test_a_removed_alter_table_line_is_not_a_refusal(self):
        patch = DIFF_OK + "-ALTER TABLE users ADD x int;\n"
        self.assertEqual(self.go(scenario(diff=patch), "--check").returncode, 0)

    def test_a_diff_that_cannot_be_read_or_is_empty_is_refused(self):
        self.refused(self.go(scenario(names_fail=True)), "could not read the list of changed files")
        self.setUp()
        self.refused(self.go(scenario(diff_fail=True)), "could not read the patch")
        self.setUp()
        self.refused(self.go(scenario(diff="")), "could not read the patch")


TIP = "c" * 40
AFTER = TIP + " 2026-11-11T11:00:00Z"        # the base moved after the checks started (10:00)
BEFORE = TIP + " 2026-11-11T09:00:00Z"       # the base has not moved since


def compare(*paths):
    """What the compare call prints: commits ahead, commit count, file count, then one C line per commit and one F line per file."""
    return ["1", "1", str(len(paths)), "C " + "d" * 40 + " Invented base change"] + ["F " + p for p in paths]


class StaleBase(Base):
    """Job 317: a head whose checks started before the base branch moved is refused, by the same rule merge_gate.py uses."""

    def test_checks_that_ran_before_the_base_changed_a_file_this_pull_request_changes_are_refused(self):
        # the case of a pull request that merge_gate called STALE while this lock said it would merge
        sc = scenario(base_tip=AFTER, pr_files=["src/app.py", "tests/test_app.py"], compare=compare("src/app.py"))
        for extra in ((), ("--check",)):
            with self.subTest(extra=extra):
                self.refused(self.go(sc, *extra), "STALE", "checks started 2026-11-11T10:00:00Z", "src/app.py", "a file this pull request changes")

    def test_a_base_change_to_a_test_the_pull_request_runs_is_refused(self):
        sc = scenario(base_tip=AFTER, pr_files=["src/app.py"], compare=compare("tests/test_app.py"))
        self.refused(self.go(sc), "STALE", "tests/test_app.py", "a test this pull request runs")

    def test_a_base_change_to_the_test_harness_is_refused(self):
        self.refused(self.go(scenario(base_tip=AFTER, pr_files=["src/app.py"], compare=compare("conftest.py"))), "STALE", "CI or test-harness files")

    def test_a_base_change_that_touches_nothing_the_pull_request_depends_on_still_merges(self):
        r = self.go(scenario(base_tip=AFTER, pr_files=["src/app.py"], compare=compare("docs/readme.md")))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.merges()), 1)

    def test_a_base_that_has_not_moved_since_the_checks_started_merges(self):
        r = self.go(scenario(base_tip=BEFORE))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.merges()), 1)

    def test_what_cannot_be_told_stays_stale(self):
        for name, sc in (("no compare", scenario(base_tip=AFTER, pr_files=["src/app.py"])),
                         ("no file list", scenario(base_tip=AFTER, compare=compare("docs/readme.md"))),
                         ("no start time", scenario(pr=pr_json(rollup=[{k: v for k, v in job("pytest", 101).items() if k != "startedAt"},
                                                                                    {k: v for k, v in job("shell", 102).items() if k != "startedAt"}])))):
            with self.subTest(name):
                self.refused(self.go(sc), "STALE")

    def test_an_unreadable_base_branch_refuses(self):
        self.refused(self.go(scenario(base_fail=True)), "base branch")

    def test_the_gh_named_in_the_environment_is_not_used_for_the_stale_check(self):
        # merge_gate.py reads GH from the environment; the lock must not: a fake gh that says the base never moved would let a stale head through
        fake = self.d / "other-gh"
        fake.write_text("#!%s\nimport sys\nprint('%s 2026-11-11T09:00:00Z' if 'commits' in ' '.join(sys.argv) else '')\n" % (sys.executable, TIP))
        fake.chmod(0o755)
        sc = scenario(base_tip=AFTER, pr_files=["src/app.py"], compare=compare("src/app.py"))
        self.refused(self.go(sc, env={"GH": str(fake)}), "STALE")


class HeadMoved(Base):
    def test_a_head_that_moved_while_it_was_checked_is_refused(self):
        moved = pr_json(headRefOid="f" * 40)
        self.refused(self.go(scenario(recheck=moved)), "the branch moved while it was being checked", HEAD[:8], "ffffffff")
        self.assertEqual(self.calls_made()[-1][:2], ["pr", "view"], "the second read comes after the diff and is the last call")

    def test_check_mode_refuses_a_moved_head_too(self):
        self.refused(self.go(scenario(recheck=pr_json(headRefOid="f" * 40)), "--check"), "the branch moved")

    def test_the_second_read_comes_after_the_diff_and_before_the_merge(self):
        self.go()
        kinds = [" ".join(c[:2]) for c in self.calls_made() if c[0] == "pr"]
        self.assertEqual(kinds, ["pr view", "pr diff", "pr diff", "pr view", "pr merge", "pr view"])


class Merge(Base):
    def test_gh_refusing_the_merge_prints_its_message_and_does_not_retry(self):
        r = self.go(scenario(merge_fail="At least 1 approving review is required"))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.strip(), "REFUSED: gh would not merge: At least 1 approving review is required")
        self.assertEqual(len(self.merges()), 1)
        self.assertFalse(self.rollup_file().exists())

    def test_a_merge_that_is_not_confirmed_writes_no_line(self):
        r = self.go(scenario(after=pr_json(state="OPEN")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("MERGE NOT CONFIRMED", r.stdout)
        self.assertFalse(self.rollup_file().exists())

    def test_merged_without_a_merge_commit_is_not_confirmed(self):
        r = self.go(scenario(after=pr_json(state="MERGED", mergeCommit=None)))
        self.assertIn("MERGE NOT CONFIRMED", r.stdout)
        self.assertEqual(r.returncode, 1)


class NoWayAround(Base):
    def test_unknown_flags_exit_non_zero_and_merge_nothing(self):
        for flag in ("--admin", "--force", "--merge", "--rebase", "--skip-checks"):
            r = self.go(None, flag)
            self.assertNotEqual(r.returncode, 0, flag)
            self.assertEqual(self.merges(), [], flag)

    def test_the_repo_flag_is_required(self):
        r = subprocess.run([sys.executable, "-I", TOOL, "51"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_no_environment_variable_turns_a_check_off(self):
        env = {"LANE_MERGE_SKIP_CHECKS": "1", "LANE_MERGE_FORCE": "1", "LANE_MERGE_ADMIN": "1", "MERGE_GATE_SKIP": "1", "FORCE": "1"}
        r = self.go(scenario(pr=pr_json([job("pytest", 101), job("shell", 102, "SKIPPED")])), env=env)
        self.refused(r, "SKIPS")

    def test_the_environment_cannot_point_the_real_file_at_another_list_gh_or_state_folder(self):
        # Run the file itself, the way a lane would, with every old hook name set and a home folder that holds no lists.
        home = self.d / "home"
        (home / ".config" / "afa").mkdir(parents=True)
        empty = self.d / "empty-bin"
        empty.mkdir()
        (self.d / "scenario.json").write_text(json.dumps(scenario()))
        env = dict(os.environ, HOME=str(home), PATH=str(empty), GH=str(self.gh), LANE_MERGE_OWN_REVIEW=str(self.listfile),
                   LANE_MERGE_REPOS=str(self.allowfile), LANE_MERGE_STATE_DIR=str(self.state),
                   FAKE_GH_SCENARIO=str(self.d / "scenario.json"), FAKE_GH_CALLS=str(self.calls), MERGE_GATE_NOW="8:05 PM")
        r = subprocess.run([sys.executable, "-I", TOOL, "51", "-R", REPO], capture_output=True, text=True, env=env)
        self.refused(r, "own-review list not found at", str(home / ".config" / "afa" / "own-review-repos.txt"))
        (home / ".config" / "afa" / "own-review-repos.txt").write_text("example-org/other-*\n")
        r = subprocess.run([sys.executable, "-I", TOOL, "51", "-R", REPO], capture_output=True, text=True, env=env)
        self.refused(r, "list of repos we merge in not found at", str(home / ".config" / "afa" / "merge-repos.txt"))
        # With both real lists in place the script goes on to gh, and it is the gh on the PATH (none here), not the one in GH.
        (home / ".config" / "afa" / "merge-repos.txt").write_text("example-org/*\n")
        r = subprocess.run([sys.executable, "-I", TOOL, "51", "-R", REPO], capture_output=True, text=True, env=env)
        self.refused(r, "could not read the pull request", "cannot run gh")
        self.assertEqual(self.calls_made(), [], "the gh named in the environment must never be run")
        self.assertFalse(self.state.exists())

    def test_it_refuses_to_run_without_the_isolated_flag(self):
        r = subprocess.run([sys.executable, TOOL, "51", "-R", REPO], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO", r.stdout)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)

    def test_a_shadow_module_in_the_folder_or_on_pythonpath_is_never_imported(self):
        shadows = self.d / "shadows"
        shadows.mkdir()
        mark = self.d / "shadow-ran"
        for name in ("json", "subprocess", "merge_gate", "sound_yes"):
            (shadows / (name + ".py")).write_text("open(%r, 'a').write(%r)\nraise SystemExit(99)\n" % (str(mark), name))
        home = self.d / "home"
        home.mkdir(exist_ok=True)
        env = dict(os.environ, HOME=str(home), PYTHONPATH=str(shadows))
        r = subprocess.run([sys.executable, "-I", TOOL, "51", "-R", REPO], capture_output=True, text=True, env=env, cwd=str(shadows))
        self.assertFalse(mark.exists(), "a shadow module was imported")
        self.assertNotEqual(r.returncode, 99)
        self.assertIn("REFUSED", r.stdout)

    def test_a_bad_repo_name_is_refused_before_anything_runs(self):
        r = self.go(None, repo="not-a-repo")
        self.refused(r, "OWNER/REPO")
        self.assertEqual(self.calls_made(), [])


WF_BUILD = """name: CI
on: [push]
jobs:
  compile:
    name: infra - compile
    runs-on: ubuntu-24.04
    defaults:
      run:
        working-directory: server/infra
    steps:
      - uses: actions/checkout@abc123 # v4
      - uses: actions/setup-node@def456 # v4
        with:
          node-version: '22'
      # a comment between steps
      - name: Install dependencies
        run: npm ci
      - name: npm audit (report only)
        continue-on-error: true
        run: npm audit --audit-level=high
      - name: Typecheck
        run: npx --no-install tsc --noEmit -p .
  unit:
    name: unit
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@abc123
      - run: npm ci
      - run: npm test
"""


class BuildOnlyJobs(Base):
    """14 Dec 2026: a green compile job ("npm ci", "npm audit", "tsc --noEmit") prints no test summary and was refused as unknown. The
    workflow file at the checked commit now says whether a job runs any test command; a name list cannot keep up with the repos we merge in."""

    def run_pr(self, workflows, name="infra - compile", *extra):
        rollup = [job("pytest", 101), job(name, 102)]
        logs = {"101": PYTEST_OK, "102": "added 40 packages\nfound 0 vulnerabilities\n"}
        return self.go(scenario(pr=pr_json(rollup), logs=logs, workflows=workflows), *extra)

    def test_a_job_that_only_installs_audits_and_compiles_is_build_only(self):
        r = self.run_pr({".github/workflows/ci.yml": WF_BUILD})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MERGED", r.stdout)
        self.assertIn("no test summary in: infra - compile", r.stdout)
        # the workflow is read at the commit the checks ran on, never at the branch tip
        reads = [c[-1] for c in self.calls_made() if c[:1] == ["api"] and "/contents/" in c[-1]]
        self.assertTrue(reads and all(x.endswith("ref=" + HEAD) for x in reads), reads)

    def test_words_in_comments_do_not_count_as_yaml(self):
        wf = "# That gates *deploys*, see &note and ... \n" + WF_BUILD.replace("  compile:", "  # the *compile* job & more\n  compile:", 1)
        self.assertEqual(self.run_pr({".github/workflows/ci.yml": wf}).returncode, 0)

    def test_the_job_is_found_by_its_id_when_it_has_no_name(self):
        wf = WF_BUILD.replace("    name: infra - compile\n", "")
        r = self.run_pr({".github/workflows/ci.yml": wf}, "compile")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_test_command_in_any_run_step_makes_it_a_test_job_again(self):
        for cmd in ("npm test", "npx vitest run", "pytest -q", "python -m unittest", "npm run build:web", "make check", "go test ./..."):
            wf = WF_BUILD.replace("run: npm ci\n      - name: npm audit", "run: npm ci\n      - run: %s\n      - name: npm audit" % cmd, 1)
            with self.subTest(cmd):
                self.refused(self.run_pr({".github/workflows/ci.yml": wf}), "job 'infra - compile' is green but its log shows no test summary")

    def test_a_test_command_after_a_compile_in_one_block_or_one_line_is_caught(self):
        for body in ("run: npm ci && npm test", "run: |\n          npm ci\n          npm test", "run: npm ci; npm test",
                     "run: npm ci | tee out.txt", "run: $(echo npm) test", "run: npm ci\n        env:\n          X: 1\n      - run: ./scripts/check.sh"):
            wf = WF_BUILD.replace("run: npm ci\n", body + "\n", 1)
            with self.subTest(body):
                self.refused(self.run_pr({".github/workflows/ci.yml": wf}), "not a known non-test job")

    def test_an_action_that_is_not_plain_set_up_makes_it_unknown(self):
        wf = WF_BUILD.replace("      - name: Install dependencies", "      - uses: some-org/run-everything@v1\n      - name: Install dependencies", 1)
        self.refused(self.run_pr({".github/workflows/ci.yml": wf}), "not a known non-test job")

    def test_a_job_that_calls_a_reusable_workflow_or_uses_a_matrix_or_container_is_unknown(self):
        for extra in ("    uses: ./.github/workflows/shared.yml\n", "    strategy:\n      matrix:\n        n: [1, 2]\n",
                      "    container: node:22\n", "    services:\n      db:\n        image: postgres\n"):
            wf = WF_BUILD.replace("    runs-on: ubuntu-24.04\n    defaults:", "    runs-on: ubuntu-24.04\n" + extra + "    defaults:", 1)
            with self.subTest(extra):
                self.refused(self.run_pr({".github/workflows/ci.yml": wf}), "not a known non-test job")

    def test_two_jobs_with_one_name_in_the_workflows_are_unknown(self):
        other = WF_BUILD.split("  unit:")[0].replace("name: CI", "name: Other")
        self.refused(self.run_pr({".github/workflows/ci.yml": WF_BUILD, ".github/workflows/other.yml": other}), "not a known non-test job")

    def test_a_missing_or_unreadable_workflow_keeps_the_old_refusal(self):
        self.refused(self.run_pr(None), "not a known non-test job")
        self.refused(self.run_pr({}), "not a known non-test job")
        self.refused(self.run_pr({".github/workflows/ci.yml": "jobs: [not, a, mapping\n"}), "not a known non-test job")

    def test_a_yaml_anchor_or_flow_style_steps_or_a_second_document_is_not_trusted(self):
        for wf in (WF_BUILD.replace("      - name: Typecheck", "      - &t\n        name: Typecheck", 1),
                   WF_BUILD.replace("    steps:\n      - uses: actions/checkout@abc123 # v4", "    steps: [{run: npm ci}]\n    xsteps:\n      - uses: actions/checkout@abc123 # v4", 1),
                   WF_BUILD + "---\nname: Second\n"):
            with self.subTest(wf[:0]):
                self.refused(self.run_pr({".github/workflows/ci.yml": wf}), "not a known non-test job")

    def test_a_test_job_that_prints_nothing_is_still_refused_even_when_a_build_job_is_in_the_file(self):
        rollup = [job("pytest", 100), job("unit", 101)]
        r = self.go(scenario(pr=pr_json(rollup), logs={"100": PYTEST_OK, "101": "all done\n"}, workflows={".github/workflows/ci.yml": WF_BUILD}))
        self.refused(r, "job 'unit' is green but its log shows no test summary")

    def test_an_unreadable_job_log_is_still_refused_for_a_build_job(self):
        r = self.go(scenario(pr=pr_json([job("pytest", 101), job("infra - compile", 102)]), logs={"101": PYTEST_OK},
                             workflows={".github/workflows/ci.yml": WF_BUILD}))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.merges(), [])

    # harmonic-egg PR 714 (20 Dec 2026): its compile job starts with the workspace heal step, which the reader did not know.
    HEAL = ("      - name: Hand the workspace back to the runner user\n        run: |\n"
            "          if [ -d \"$GITHUB_WORKSPACE\" ] && find \"$GITHUB_WORKSPACE\" -not -user \"$(id -u)\" -print -quit | grep -q .; then\n"
            "            docker run --rm -v \"$GITHUB_WORKSPACE:/w\" alpine:3.20 chown -R \"$(id -u):$(id -g)\" /w\n"
            "          fi\n\n")

    def with_heal(self, wf=WF_BUILD):
        return wf.replace("    steps:\n      - uses: actions/checkout@abc123 # v4", "    steps:\n" + self.HEAL + "      - uses: actions/checkout@abc123 # v4", 1)

    def test_a_compile_job_that_starts_with_the_workspace_heal_step_is_build_only(self):
        r = self.run_pr({".github/workflows/ci.yml": self.with_heal()})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MERGED", r.stdout)
        self.assertIn("no test summary in: infra - compile", r.stdout)

    def test_the_heal_step_is_known_by_its_text_and_not_by_its_name(self):
        renamed = self.with_heal().replace("Hand the workspace back to the runner user", "Run the tests")
        self.assertEqual(self.run_pr({".github/workflows/ci.yml": renamed}).returncode, 0)

    def test_a_changed_heal_command_is_not_the_heal_step(self):
        changed = self.with_heal().replace("alpine:3.20 chown", "alpine:3.20 sh -c 'npm test; chown")
        self.refused(self.run_pr({".github/workflows/ci.yml": changed}), "not a known non-test job")

    def test_a_job_that_runs_tests_after_the_heal_step_is_still_refused(self):
        wf = WF_BUILD.replace("  unit:\n    name: unit\n    runs-on: ubuntu-24.04\n    steps:\n", "  unit:\n    name: unit\n    runs-on: ubuntu-24.04\n    steps:\n" + self.HEAL, 1)
        rollup = [job("pytest", 100), job("unit", 101)]
        r = self.go(scenario(pr=pr_json(rollup), logs={"100": PYTEST_OK, "101": "all done\n"}, workflows={".github/workflows/ci.yml": wf}))
        self.refused(r, "job 'unit' is green but its log shows no test summary")
        # and a test command inside the heal step's own block is not the heal step
        for extra in ("          npm test\n", "          fi; npm test\n"):
            sneaky = self.with_heal().replace("          fi\n\n", "          fi\n" + extra + "\n", 1)
            with self.subTest(extra):
                self.refused(self.run_pr({".github/workflows/ci.yml": sneaky}), "not a known non-test job")

    def test_a_job_with_only_the_heal_step_runs_nothing_and_is_not_build_only(self):
        wf = "name: CI\non: [push]\njobs:\n  h:\n    name: only heal\n    runs-on: ubuntu-24.04\n    steps:\n" + self.HEAL
        self.refused(self.run_pr({".github/workflows/ci.yml": wf}, "only heal"), "not a known non-test job")

    def test_the_reader_alone(self):
        jobs = lane_merge.workflow_jobs(WF_BUILD)
        self.assertEqual(sorted(jobs), ["infra - compile", "unit"])
        self.assertTrue(lane_merge.job_is_build_only(jobs["infra - compile"][0]))
        self.assertFalse(lane_merge.job_is_build_only(jobs["unit"][0]))
        for ok in ("npm ci", "npm ci --ignore-scripts", "npm audit --audit-level=high", "npx --no-install tsc --noEmit -p .", "tsc --noEmit",
                   "python -m pip install -r requirements.txt", "go build ./...", "cargo check --all-targets"):
            self.assertTrue(lane_merge.build_commands_only([ok]), ok)
        for bad in ("npm test", "npm run test:ci", "tsc && node dist/index.js", "npm ci > /dev/null", "npm ci || true", "pytest", "./run.sh", "cargo test", ""):
            self.assertFalse(lane_merge.build_commands_only([bad]), bad)


class ScanUnits(unittest.TestCase):
    def test_scan_log_counts_a_summary_with_nothing_skipped(self):
        seen, skips = lane_merge.scan_log("=== 521 passed in 3s ===\n")
        self.assertEqual((seen, skips), (1, []))

    def test_scan_log_reads_this_repos_own_summary_line(self):
        seen, skips = lane_merge.scan_log("3501 passed, 227 subtests passed in 275.53s (0:04:35)\n")
        self.assertEqual((seen, skips), (1, []))

    def test_scan_log_counts_every_unclean_pytest_word(self):
        seen, skips = lane_merge.scan_log("== 9 passed, 1 skipped, 2 deselected, 3 xfailed, 4 xpassed, 5 subtests skipped in 1s ==\n")
        self.assertEqual((seen, [n for n, _ in skips]), (1, [15]))

    def test_scan_log_reads_the_shell_parts_summary_lines(self):
        self.assertEqual(lane_merge.scan_log("55 checks passed, 0 failed\n"), (1, []))
        self.assertEqual(lane_merge.scan_log("2026-11-25T23:11:40.4629915Z shell tests run: 18\n"), (1, []))
        self.assertEqual(lane_merge.scan_log("55 checks passed, 0 failed\nshell tests run: 18\n"), (2, []))

    def test_scan_log_does_not_count_an_empty_shell_run_and_counts_a_failure(self):
        self.assertEqual(lane_merge.scan_log("0 checks passed, 0 failed\nshell tests run: 0\n"), (0, []))
        seen, skips = lane_merge.scan_log("55 checks passed, 3 failed\n")
        self.assertEqual((seen, [n for n, _ in skips]), (1, [3]))

    def test_scan_log_ignores_counts_that_are_not_test_results(self):
        self.assertEqual(lane_merge.scan_log("12 files changed in 3.5s\n"), (0, []))

    def test_patch_paths_gives_old_and_new_names_once_each(self):
        patch = ("diff --git a/old/a.py b/new/a.py\nrename from old/a.py\nrename to new/a.py\n"
                 "diff --git a/src/b.py b/src/b.py\n--- a/src/b.py\n+++ b/src/b.py\n@@ -1 +1 @@\n-x\n+y\n--- a/not/a/path\n"
                 "diff --git a/gone.bin b/gone.bin\ndeleted file mode 100644\nBinary files a/gone.bin and /dev/null differ\n"
                 "diff --git a/run.sh b/run.sh\nold mode 100644\nnew mode 100755\n")
        self.assertEqual(lane_merge.patch_paths(patch), ["old/a.py", "new/a.py", "src/b.py", "gone.bin", "run.sh"])

    def test_path_rule_is_case_insensitive(self):
        self.assertTrue(lane_merge.path_rule("DB/Migrations/X.py"))
        self.assertEqual(lane_merge.path_rule("src/app.py"), "")


PA11Y_REAL = (HERE / "fixtures" / "pa11y_ci_job_scripthammer_1574.txt").read_text(encoding="utf-8")  # the real log of ScriptHammer PR 1574, job 145438162491


class Pa11yLogs(Base):
    """Issue 527: ScriptHammer's accessibility job prints pa11y-ci's summary, "✔ 5/5 URLs passed", and no other parser reads it."""

    def accessibility(self, text):
        rollup = [job("accessibility", 101), job("pytest", 102)]
        return self.go(scenario(pr=pr_json(rollup), logs={"101": text, "102": PYTEST_OK}), "--check")

    def not_proven(self, text):
        self.refused(self.go(scenario(pr=pr_json([job("accessibility", 101)]), logs={"101": text})), "could not find a test summary")
        self.calls.unlink()

    def test_the_real_pr_1574_log_is_a_test_summary(self):
        self.assertEqual(lane_merge.scan_log(PA11Y_REAL), (1, []))
        r = self.accessibility(PA11Y_REAL)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("accessibility", r.stdout.split("no test summary in:")[-1])

    def test_a_pa11y_job_with_every_url_passed_is_merged_without_a_quiet_job_entry(self):
        self.assertNotIn("accessibility", lane_merge.QUIET_JOBS)
        self.assertEqual(lane_merge.scan_log("\x1b[32m✔ 1/1 URLs passed\x1b[0m\n"), (1, []))

    def test_a_failed_url_is_refused(self):
        text = PA11Y_REAL.replace("✔ 5/5 URLs passed", "✘ 4/5 URLs passed").replace("blog - 0 errors", "blog - 3 errors")
        seen, skips = lane_merge.scan_log(text)
        self.assertEqual(seen, 0)
        self.assertEqual(sorted(n for n, _ in skips), [1, 3])
        self.refused(self.accessibility(text), "'accessibility'", "unclean")

    def test_any_count_below_the_total_or_a_cross_is_refused(self):
        for line in ("✘ 4/5 URLs passed", "✔ 4/5 URLs passed", "✘ 5/5 URLs passed", "✘ 0/5 URLs passed"):
            seen, skips = lane_merge.scan_log(line + "\n")
            self.assertEqual(seen, 0, line)
            self.assertTrue(skips, line)

    def test_a_run_of_zero_urls_is_refused(self):
        for text in ("Running Pa11y on 0 URLs:\n✔ 0/0 URLs passed\n", "Running Pa11y on 0 URLs:\n", "✔ 0/0 URLs passed\n"):
            seen, skips = lane_merge.scan_log(text)
            self.assertEqual(seen, 0, text)
            self.assertTrue(skips, text)
            self.refused(self.go(scenario(pr=pr_json([job("accessibility", 101)]), logs={"101": text})), "'accessibility'", "unclean")
            self.calls.unlink()

    def test_a_log_with_no_pa11y_summary_is_not_a_test_summary(self):
        no_summary = "\n".join(line for line in PA11Y_REAL.splitlines() if "URLs passed" not in line) + "\n"
        self.assertEqual(lane_merge.scan_log(no_summary), (0, []))
        self.refused(self.accessibility(no_summary), "'accessibility'", "no test summary")
        self.not_proven("STALE-HTML CHECK PASSED — a returning visitor is styled across a deploy, and across two.\n")

    def test_lines_that_only_look_like_the_summary_are_not_one(self):
        for text in ("5/5 URLs passed\n", "✔ 5/5 URLs passed in the lint step\n", "✔ 5/5 pages passed\n", "✔ 5 URLs passed\n"):
            self.assertEqual(lane_merge.scan_log(text), (0, []), text)


class CoopNextcloudCounts(Base):
    CD = "Chattanooga-Digital/cd-nextcloud"
    TESTS, LINKS = "Python and PHP scripts compile, offline tests pass", "relative links in the docs resolve"
    LINT, STACK = "shellcheck (errors)", "stack file is valid YAML and a valid compose file"
    CLEAN = ("2026-12-22T10:00:00.0Z   17 passed, 0 failed\n2026-12-22T10:00:01.0Z 25 passed, 0 failed\n"
             "2026-12-22T10:00:02.0Z 4 passed, 0 failed\n2026-12-22T10:00:03.0Z 6 passed, 0 failed\n")
    THREE = "17 passed, 0 failed\n25 passed, 0 failed\n4 passed, 0 failed\n"

    def step(self, cmd, out):
        return "2026-12-22T10:00:00.0Z ##[group]Run %s\n2026-12-22T10:00:00.1Z %s\n2026-12-22T10:00:00.2Z ##[endgroup]\n%s" % (cmd, cmd, out)

    def run_in(self, repo, tests=CLEAN, links="59 links checked, 0 broken\n", lint="ShellCheck\n"):
        self.allowfile.write_text("example-org/*\nChattanooga-Digital/cd-nextcloud\n")
        names = (self.TESTS, self.LINKS, self.LINT, self.STACK)
        rollup = [job(n, 101 + i) for i, n in enumerate(names)]
        logs = {"101": tests, "102": links, "103": lint, "104": "name: nextcloud\n"}
        return self.go(scenario(pr=pr_json(rollup), logs=logs), "--check", repo=repo)

    def test_its_own_count_lines_are_a_summary_there(self):
        r = self.run_in(self.CD)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_failed_broken_or_skipped_count_is_refused(self):
        self.refused(self.run_in(self.CD, tests=self.CLEAN + "4 passed, 1 failed\n"), "4 passed, 1 failed")
        self.refused(self.run_in(self.CD, tests=self.CLEAN + "4 passed, 0 failed, 2 skipped\n"), "2 skipped")
        self.refused(self.run_in(self.CD, links="59 links checked, 1 broken\n"), "1 broken")

    def test_a_zero_count_is_no_summary(self):
        self.refused(self.run_in(self.CD, tests="0 passed, 0 failed\n"), "zero skips is not proven")

    def test_one_test_file_that_counts_nothing_is_refused(self):
        for silent in ("0 passed, 0 failed\n", "SKIP: php not found\n", ""):
            self.refused(self.run_in(self.CD, tests=self.THREE + silent), "3 of 4", "zero skips is not proven")
        self.refused(self.run_in(self.CD, tests="17 passed, 0 failed\n"), "1 of 4")

    def test_a_silent_link_check_is_refused(self):
        self.refused(self.run_in(self.CD, links="0 links checked, 0 broken\n"), "0 of 1")

    def test_a_silent_test_step_is_refused_when_the_minimum_is_still_met(self):
        steps = "".join(self.step("sh tests/test_%d.sh" % i, "4 passed, 0 failed\n") for i in range(4))
        good = self.step("python3 -I -m py_compile scripts/nextcloud/*.py", "") + steps
        self.assertEqual(self.run_in(self.CD, tests=good).returncode, 0)
        for silent in ("", "0 passed, 0 failed\n", "SKIP: php not found\n"):
            fifth = self.step("sh tests/test_fifth.sh", silent) + self.step("echo done", "1 passed, 0 failed\n")
            self.refused(self.run_in(self.CD, tests=good + fifth), "tests/test_fifth.sh")
            self.refused(self.run_in(self.CD, tests=self.step("sh tests/test_fifth.sh", silent) + good), "tests/test_fifth.sh")

    def test_count_lines_in_a_job_with_no_recorded_number_are_refused(self):
        self.refused(self.run_in(self.CD, lint="4 passed, 0 failed\n"), "shellcheck (errors)", "not recorded")

    def test_the_same_lines_prove_nothing_in_another_repo(self):
        self.refused(self.run_in(REPO), "could not find a test summary")   # other-* is on the own-review list, refused earlier


if __name__ == "__main__":
    unittest.main()
