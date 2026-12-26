"""narrow_lock.py: what goes into the locked Claude_Commandz main with no person looking, and what waits for Jonathan's word.

Every pull request, tree, log and diff here is invented. A fake gh program stands in for GitHub (it keeps the lock's state and records
each call), and a fake reviewer program stands in for the model."""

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
import narrow_lock as nl  # noqa: E402

REPO = "TortoiseWolfe/Claude_Commandz"
HEAD = "0123456789abcdef0123456789abcdef01234567"
S = nl.SCRIPTS_DIR
H = nl.HOOKS_DIR

# The files the invented branch head holds: a plain tested script, a guard and their tests.
TREE = {p: "100644" for p in (
    S + "word_count.py", S + "tests/test_word_count.py", S + "tests/test_word_count_more.sh", S + "untested.py",
    S + "approved_text.py", S + "tests/test_approved_text.py", S + "lane.sh", S + "tests/test_lane_status.sh",
    S + "send_note.py", S + "tests/test_send_note.py", S + "tests/test_mystery_feature.py", S + "tests/tmpdirs.py",
    H + "list-file-guard.py", H + "tests/test_list_file_guard.py", "docs/notes.md", "README.md")}


def why(path, status="modified", **extra):
    return nl.why_his(path, status, dict(TREE, **{path: "100644"}, **extra))


class GoesInAlone(unittest.TestCase):
    def passes(self, *cases):
        for path, status in cases:
            self.assertEqual(why(path, status), "", (path, status))

    def test_a_tested_script(self):
        self.passes((S + "word_count.py", "modified"))
        self.assertEqual(why(S + "new_tool.py", "added", **{S + "tests/test_new_tool.py": "100644"}), "")

    def test_a_board_or_report_page(self):
        self.passes(("global/.claude/scripts/board/columns.md", "modified"), ("notes/weekly-report.md", "added"))

    def test_a_doc(self):
        self.passes(("README.md", "modified"), ("docs/page.html", "added"), ("REFRESH.md", "modified"))

    def test_a_new_test_and_a_changed_test_of_a_plain_script(self):
        self.passes((S + "tests/test_anything.py", "added"), (S + "tests/test_word_count.py", "modified"),
                    (S + "tests/test_word_count_more.sh", "modified"), (H + "tests/test_new_guard.py", "added"))

    def test_a_new_guard(self):
        self.passes((H + "loud-noise-guard.py", "added"), (S + "disk_guard.py", "added"))


class NeedsHisWord(unittest.TestCase):
    def held(self, path, status="modified", word="", **extra):
        got = why(path, status, **extra)
        self.assertNotEqual(got, "", (path, status))
        self.assertIn(word, got, (path, status))

    def test_an_existing_guard(self):
        self.held(H + "list-file-guard.py", word="existing guard")
        self.held(S + "disk_guard.py", word="guard", **{S + "tests/test_disk_guard.py": "100644"})

    def test_guards_and_permissions_under_names_the_words_miss_or_catch(self):
        for name in ("state_confine.py", "lane_container.sh", "approved_text.py", "lane.sh", "lane_dialog.py", "user_model.py",
                     "openclaw_dispatch.py", "muse_poll.sh", "portainer_status.py", "repo_rebuild.py"):
            test = S + "tests/test_%s.py" % name.split(".")[0]
            self.held(S + name, **{test: "100644"})

    def test_a_script_with_no_test(self):
        self.held(S + "untested.py", word="no test file")

    def test_a_changed_test_of_a_guard_or_of_a_held_script(self):
        self.held(H + "tests/test_list_file_guard.py", word="test of a guard")
        self.held(S + "tests/test_approved_text.py", word="needs his word")
        self.held(S + "tests/test_lane_status.sh", word="needs his word")
        self.held(S + "tests/test_send_note.py", word="needs his word")

    def test_a_changed_test_named_for_no_script_and_a_changed_helper(self):
        self.held(S + "tests/test_mystery_feature.py", word="named for no script")
        self.held(S + "tests/tmpdirs.py", word="helper")

    def test_a_file_that_only_looks_like_a_test(self):
        for path in ("global/.claude/commands/test_x.md", H + "test_x.py", "global/.claude/tests/settings.json",
                     "global/.claude/commands/tests/test_x.sh", "other/tests/test_x.py", S + "tests/settings.json"):
            self.held(path, "added")
            self.held(path, "modified")

    def test_the_merge_rules_the_wall_and_the_automatic_checks(self):
        for name in sorted(nl.MERGE_RULE_FILES):
            self.held(S + name, word="merge rules")
        self.held("global/.claude/no-ai-wall/README.md", word="wall")
        self.held(".github/workflows/scripts-tests.yml", word="automatic checks")
        self.held(".github/scripts/ci_test_coverage.py", "added", word="automatic checks")

    def test_settings_installers_and_session_rules(self):
        self.held("global/dotfiles/statusline-command.sh", word="settings")
        self.held("global/.claude/scripts/board/settings.json", word="settings")
        self.held(S + "install_thing.py", "added", word="installer")
        self.held("global/.claude/commands/prep.md", word="sessions act on it")
        self.held("CLAUDE.md", word="rules that sessions read")
        self.held("docs/GEMINI.md", "added", word="rules that sessions read")
        self.held("CLAUDE.local.md", "added", word="rules that sessions read")
        self.held("CHANGES.md", "added", word="not one of the kinds")
        self.held("global/.claude/skills/x/SKILL.md", "added")

    def test_delete_and_rename(self):
        for status in ("removed", "renamed", "copied", "changed"):
            self.held("docs/notes.md", status, word="deletes, moves or copies")

    def test_an_unknown_kind_of_file(self):
        self.held("tools/thing.py", "added", word="not one of the kinds")
        self.held("photo.png", "added")

    def test_a_link_or_a_submodule_at_the_head(self):
        for mode in ("120000", "160000"):
            held = nl.sort_files([("modified", "docs/notes.md")], dict(TREE, **{"docs/notes.md": mode}))
            self.assertIn("not a plain file", held[0][1])
        self.assertIn("not a plain file", nl.sort_files([("added", "docs/gone.md")], TREE)[0][1])
        self.assertEqual(nl.sort_files([("modified", "docs/notes.md")], TREE), [])

    def test_a_test_that_is_a_link_does_not_count(self):
        tree = dict(TREE, **{S + "tests/test_untested.py": "120000"})
        self.assertIn("no test file", nl.why_his(S + "untested.py", "modified", tree))


class Patch(unittest.TestCase):
    def test_what_the_file_list_cannot_show(self):
        head = "diff --git a/x b/x\n"
        for line, word in (("new file mode 120000", "link"), ("deleted file mode 160000", "link"), ("new mode 100755", "mode"),
                           ("Binary files a/x and b/x differ", "binary")):
            self.assertIn(word, nl.patch_problem(head + line + "\n"), line)

    def test_a_plain_patch_and_the_same_words_in_the_changed_lines(self):
        self.assertEqual(nl.patch_problem("diff --git a/x b/x\nindex 1..2 100644\n@@ -1 +1 @@\n+new mode 100755\n"), "")


def said(verdict="pass", his=(), reason="fine", wrap=""):
    text = json.dumps({"verdict": verdict, "needs_his_word": list(his), "reason": reason})
    return json.dumps({"result": "```json\n%s\n```" % text if wrap else text})


class Answer(unittest.TestCase):
    def test_only_a_clear_pass_passes(self):
        self.assertEqual(nl.read_answer(said()), (True, "fine"))
        self.assertEqual(nl.read_answer(said(wrap="yes")), (True, "fine"))
        for out in (said("fail"), said("pass", ["sends"]), said("Pass"), said("yes"), "", "not json", "{}",
                    json.dumps({"result": "I pass it"}), json.dumps({"result": '{"verdict": "pass"}'}),
                    json.dumps({"result": '{"verdict": "pass", "needs_his_word": "", "reason": "x"}'}),
                    json.dumps({"result": "[]"}), json.dumps({"result": None})):
            self.assertFalse(nl.read_answer(out)[0], out)


class Reviewer(unittest.TestCase):
    def setUp(self):
        self.dir = fresh_dir(self)
        self.addCleanup(setattr, nl, "REVIEWER_PROGRAM", nl.REVIEWER_PROGRAM)

    def fake(self, body):
        path = os.path.join(self.dir, "claude")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!%s\nimport json, os, sys\n%s\n" % (sys.executable, body))
        os.chmod(path, 0o755)
        nl.REVIEWER_PROGRAM = path

    def test_it_is_started_with_no_tools_a_short_environment_and_an_empty_folder(self):
        seen = os.path.join(self.dir, "seen.json")
        self.fake("json.dump({'argv': sys.argv[1:], 'env': sorted(os.environ), 'here': os.listdir('.'), 'in': sys.stdin.read()},"
                  " open(%r, 'w'))\nprint(%r)" % (seen, said()))
        os.environ["SOMETHING_OF_THE_CALLER"] = "x"
        self.addCleanup(os.environ.pop, "SOMETHING_OF_THE_CALLER")
        self.assertEqual(nl.review([("added", "docs/a.md")], "+hello"), (True, "fine"))
        with open(seen, encoding="utf-8") as f:
            got = json.load(f)
        self.assertEqual(got["argv"][got["argv"].index("--tools") + 1], "")
        self.assertIn("--safe-mode", got["argv"])
        self.assertNotIn("SOMETHING_OF_THE_CALLER", got["env"])
        self.assertEqual(got["here"], [])
        self.assertIn("added docs/a.md", got["in"])
        self.assertIn("+hello", got["in"])

    def test_every_way_of_not_answering_is_a_refusal(self):
        self.fake("sys.exit(1)")
        self.assertFalse(nl.review([], "x")[0])
        nl.REVIEWER_PROGRAM = os.path.join(self.dir, "not-there")
        self.assertFalse(nl.review([], "x")[0])

    def test_a_diff_too_large_to_read_whole_is_not_sent(self):
        nl.REVIEWER_PROGRAM = os.path.join(self.dir, "not-there")
        passed, reason = nl.review([], "x" * (nl.REVIEW_MAX_CHARS + 1))
        self.assertFalse(passed)
        self.assertIn("too large", reason)


class DailyLine(unittest.TestCase):
    def setUp(self):
        self.dir = fresh_dir(self)
        self.day = datetime.date(2026, 12, 26)

    def test_nothing_then_what_went_in_with_the_day_before(self):
        self.assertEqual(nl.daily_line(self.day, self.dir), "Went in alone Sat 26 Dec: nothing today.")
        nl.record(self.dir, "https://x/pull/1", "Fix [one]|two", "in", self.day - datetime.timedelta(days=1))
        nl.record(self.dir, "https://x/pull/2", "Second", "trying", self.day)
        nl.record(self.dir, "https://x/pull/2", "Second", "in", self.day)
        self.assertEqual(nl.daily_line(self.day, self.dir),
                         "Went in alone Sat 26 Dec: [Second](https://x/pull/2). The day before: [Fix one two](https://x/pull/1).")

    def test_a_merge_that_was_not_confirmed_shows_and_one_that_did_not_happen_does_not(self):
        nl.record(self.dir, "https://x/pull/3", "Third", "trying", self.day)
        nl.record(self.dir, "https://x/pull/4", "Fourth", "trying", self.day)
        nl.record(self.dir, "https://x/pull/4", "Fourth", "out", self.day)
        self.assertEqual(nl.daily_line(self.day, self.dir),
                         "Went in alone Sat 26 Dec: [Third](https://x/pull/3) (merge not confirmed).")

    def test_the_hub_page_carries_the_line(self):
        import hub_digest
        lines = hub_digest.went_in_alone_lines(datetime.datetime(2026, 12, 26, 9, 0), self.dir)
        self.assertEqual(lines, ["- Went in alone Sat 26 Dec: nothing today."])


# ---- the whole run, through lane_merge.py ---------------------------------------------------------------------------------

FAKE_GH = '''#!%(py)s
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sc = json.load(open(os.path.join(here, "scenario.json")))
state_file = os.path.join(here, "github.json")
st = json.load(open(state_file))
args = sys.argv[1:]
open(os.path.join(here, "calls.log"), "a").write(json.dumps(args) + "\\n")
def save():
    json.dump(st, open(state_file, "w"))
def nth(key):
    st[key] = st.get(key, 0) + 1
    save()
    return st[key]
def pick(key, n):
    return sc.get(key + "2", sc[key]) if n > 1 else sc[key]
def die(msg):
    sys.stderr.write(msg + "\\n"); sys.exit(1)
path = next((a for a in args if a.startswith("repos/")), "")
if args[:2] == ["pr", "view"]:
    if st.get("merged"):
        print(json.dumps(sc["after"]))
    else:
        print(json.dumps(pick("pr", nth("views"))))
elif args[:2] == ["pr", "diff"]:
    if "--name-only" in args:
        print("\\n".join(f.split("\\t")[1] for f in sc["files"]))
    else:
        print(pick("diff", nth("diffs")))
elif args[:2] == ["pr", "merge"]:
    how = sc.get("merge", "ok")
    st["locked_at_merge"] = st["lock"]
    if how in ("ok", "err_merged"):
        st["merged"] = True
    save()
    if how != "ok":
        die("HTTP 502 from the merge")
elif path.endswith("/protection"):
    if "PUT" in args:
        want = json.load(open(args[args.index("--input") + 1]))["lock_branch"]
        st.setdefault("puts", []).append(want)
        if not (want and sc.get("relock_fails")):
            st["lock"] = want
        save()
    else:
        doc = {k: {"enabled": False} for k in ("required_signatures", "required_linear_history", "allow_force_pushes",
               "allow_deletions", "block_creations", "required_conversation_resolution", "allow_fork_syncing")}
        doc["enforce_admins"] = {"enabled": sc.get("admins", True)}
        doc["lock_branch"] = {"enabled": st["lock"]}
        print(json.dumps(doc))
elif "/git/trees/" in path:
    tree = [{"path": p, "mode": m, "type": "commit" if m == "160000" else "blob"} for p, m in sc["tree"].items()]
    print(json.dumps({"truncated": sc.get("truncated", False), "tree": tree}))
elif path.endswith("/files"):
    print("\\n".join(pick("files", nth("file_reads"))))
elif "/collaborators/" in path:
    who = path.split("/collaborators/")[1].split("/")[0]
    if who not in sc["perms"]:
        die("HTTP 404 Not Found")
    print(sc["perms"][who])
elif "/pulls/" in path:
    if sc["who"] is None:
        die("HTTP 502")
    print(json.dumps(sc["who"]))
elif "/commits/" in path:
    print("b" * 40 + " 2026-11-11T09:00:00Z")
elif "/logs" in path:
    sys.stdout.write("============ 5 passed in 1.0s ============\\n")
else:
    sys.stderr.write("unexpected gh call\\n"); sys.exit(9)
'''

FAKE_REVIEWER = '''#!%(py)s
import os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.stdin.read()
open(os.path.join(here, "reviewed"), "a").write("x")
sys.stdout.write(open(os.path.join(here, "answer.json")).read())
'''

RUNNER = '''import os, sys
sys.path.insert(0, %(scripts)r)
import lane_merge
here = os.path.dirname(os.path.abspath(__file__))
lane_merge.GH_PROGRAM = os.path.join(here, "gh")
lane_merge.OWN_REVIEW_PATH = os.path.join(here, "own.txt")
lane_merge.MERGE_REPOS_PATH = os.path.join(here, "repos.txt")
lane_merge.STATE_DIR = os.path.join(here, "state")
lane_merge.narrow_lock.REVIEWER_PROGRAM = os.path.join(here, "claude")
sys.exit(lane_merge.main(sys.argv[1:]))
'''

DOC_DIFF = "diff --git a/docs/notes.md b/docs/notes.md\nindex 1..2 100644\n--- a/docs/notes.md\n+++ b/docs/notes.md\n@@ -1 +1 @@\n-a\n+b\n"
GUARD_FILE = H + "list-file-guard.py"
GUARD_DIFF = DOC_DIFF.replace("docs/notes.md", GUARD_FILE)


def pr(**kw):
    check = {"__typename": "CheckRun", "name": "pytest", "status": "COMPLETED", "conclusion": "SUCCESS",
             "startedAt": "2026-11-11T10:00:00Z", "detailsUrl": "https://github.com/%s/actions/runs/9/job/101" % REPO}
    p = {"number": 7, "title": "Invented doc change", "state": "OPEN", "mergeable": "MERGEABLE", "isDraft": False,
         "headRefOid": HEAD, "baseRefName": "main", "mergeCommit": None, "url": "https://github.com/%s/pull/7" % REPO,
         "statusCheckRollup": [check]}
    p.update(kw)
    return p


def opened_by(login="owner-person", kind="User", head=REPO):
    return {"user": {"login": login, "type": kind}, "head": {"repo": None if head is None else {"full_name": head}}}


class WholeRun(unittest.TestCase):
    def go(self, *extra, lock=True, repo=REPO, answer=None, marker=False, **sc):
        d = self.dir = fresh_dir(self)
        scenario = {"pr": pr(), "after": pr(state="MERGED", mergeCommit={"oid": "e" * 40}), "diff": DOC_DIFF,
                    "files": ["modified\tdocs/notes.md"], "tree": TREE,
                    "who": opened_by(), "perms": {"owner-person": "admin", "helper": "write", "stranger": "read"}}
        scenario.update(sc)
        files = {"scenario.json": json.dumps(scenario), "github.json": json.dumps({"lock": lock}), "own.txt": "nobody/nothing\n",
                 "repos.txt": "TortoiseWolfe/*\n", "answer.json": answer or said(), "run.py": RUNNER % {"scripts": str(SCRIPTS)},
                 "gh": FAKE_GH % {"py": sys.executable}, "claude": FAKE_REVIEWER % {"py": sys.executable}}
        for name, text in files.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        for name in ("gh", "claude"):
            os.chmod(os.path.join(d, name), 0o755)
        os.makedirs(os.path.join(d, "state"))
        if marker:
            Path(nl.marker_path(os.path.join(d, "state"))).write_text("left by a killed run\n", encoding="utf-8")
        r = subprocess.run([sys.executable, os.path.join(d, "run.py"), "7", "-R", repo, *extra], capture_output=True, text=True,
                           timeout=60, env=dict(os.environ, HOME=d))
        self.out = r.stdout + r.stderr
        with open(os.path.join(d, "github.json"), encoding="utf-8") as f:
            self.github = json.load(f)
        return r.returncode

    def daily(self):
        return nl.daily_line(state_dir=os.path.join(self.dir, "state"))

    def reviewed(self):
        return os.path.exists(os.path.join(self.dir, "reviewed"))

    def refused(self, code, *words):
        self.assertEqual(code, 1, self.out)
        self.assertIn("REFUSED", self.out)
        for word in words:
            self.assertIn(word, self.out)

    def not_merged(self, code, *words):
        self.refused(code, *words)
        self.assertNotIn("locked_at_merge", self.github, self.out)
        self.assertNotIn("puts", self.github, self.out)
        self.assertIn("nothing today", self.daily())

    def test_a_harmless_change_goes_in_and_the_lock_is_back_on(self):
        self.assertEqual(self.go(), 0, self.out)
        self.assertIn("MERGED", self.out)
        self.assertEqual(self.github["puts"], [False, True])
        self.assertIs(self.github["locked_at_merge"], False)
        self.assertIs(self.github["lock"], True)
        self.assertIn("[Invented doc change](https://github.com/%s/pull/7)." % REPO, self.daily())
        self.assertNotIn("CHECK NOW", self.daily())

    def test_check_mode_reviews_and_changes_nothing(self):
        self.assertEqual(self.go("--check"), 0, self.out)
        self.assertIn("WOULD MERGE", self.out)
        self.assertNotIn("puts", self.github)
        self.assertNotIn("locked_at_merge", self.github)
        self.assertIn("nothing today", self.daily())

    def test_a_file_that_needs_his_word_stays_out_and_is_not_sent_to_the_reviewer(self):
        self.not_merged(self.go(files=["modified\t" + GUARD_FILE], diff=GUARD_DIFF), "needs his word", "existing guard")
        self.assertFalse(self.reviewed())

    def test_the_gates_hold_when_the_lock_reads_off(self):
        self.not_merged(self.go(lock=False, files=["modified\t" + GUARD_FILE], diff=GUARD_DIFF), "needs his word")
        self.not_merged(self.go(lock=False, answer=said("fail", reason="no")), "did not pass")

    def test_with_the_lock_off_a_harmless_change_goes_in_and_the_lock_is_left_alone(self):
        self.assertEqual(self.go(lock=False), 0, self.out)
        self.assertNotIn("puts", self.github)
        self.assertTrue(self.reviewed())
        self.assertIn("Invented doc change", self.daily())

    def test_the_reviewer_can_refuse_what_the_sorter_passed(self):
        self.not_merged(self.go(answer=said("fail", ["sends"], "posts to a channel")), "did not pass", "posts to a channel")

    def test_a_link_in_the_tree_a_cut_off_tree_and_another_base(self):
        self.not_merged(self.go(tree=dict(TREE, **{"docs/notes.md": "120000"})), "not a plain file")
        self.not_merged(self.go(truncated=True), "whole file tree")
        self.not_merged(self.go(pr=pr(baseRefName="side")), "does not merge into main")

    def test_protection_that_is_not_the_known_shape(self):
        self.not_merged(self.go(admins=False), "shape")

    def test_what_changes_during_the_review_stops_the_merge(self):
        self.not_merged(self.go(pr2=pr(baseRefName="side")), "base branch was changed")
        self.not_merged(self.go(diff2=DOC_DIFF + "+more\n"), "changed while it was being reviewed")
        self.not_merged(self.go(files2=["modified\tdocs/notes.md", "modified\tREADME.md"]), "changed while it was being reviewed")
        red = pr()
        red["statusCheckRollup"][0]["conclusion"] = "FAILURE"
        self.not_merged(self.go(pr2=red), "stopped being green")
        self.not_merged(self.go(pr2=pr(headRefOid="f" * 40)), "branch moved")

    def test_an_error_after_a_merge_that_happened_is_still_recorded(self):
        self.assertEqual(self.go(merge="err_merged"), 0, self.out)
        self.assertIn("MERGED", self.out)
        self.assertIn("Invented doc change", self.daily())
        self.assertNotIn("not confirmed", self.daily())
        self.assertIs(self.github["lock"], True)

    def test_a_merge_gh_refused_leaves_the_lock_on_and_nothing_on_the_daily_line(self):
        self.refused(self.go(merge="err"), "gh would not merge")
        self.assertIs(self.github["lock"], True)
        self.assertIn("nothing today", self.daily())

    def test_a_lock_that_cannot_be_put_back_is_shouted(self):
        self.assertEqual(self.go(relock_fails=True), 0, self.out)
        self.assertIn("MAIN IS UNLOCKED", self.out)
        self.assertIn("CHECK NOW", self.daily())

    def test_a_lock_a_killed_run_left_off_is_put_back_first(self):
        self.assertEqual(self.go("--check", lock=False, marker=True), 0, self.out)
        self.assertEqual(self.github["puts"], [True])
        self.assertIs(self.github["lock"], True)

    def test_a_stranger_a_fork_or_a_bot_never_goes_in_alone(self):
        cases = ((opened_by("stranger"), "does not show as having write"),
                 (opened_by("nobody-at-all"), "does not show as having write"),
                 (opened_by(head="stranger/Claude_Commandz"), "comes from a fork"),
                 (opened_by(head=None), "comes from a fork"),
                 (opened_by("dependabot[bot]", "Bot"), "a bot opened it"),
                 (None, "could not read who opened it"),
                 ({"user": None, "head": None}, "could not read who opened it"))
        for who, words in cases:
            for lock in (True, False):
                with self.subTest(who=who, lock=lock):
                    self.not_merged(self.go(lock=lock, who=who), "needs his word", words)
                    self.assertFalse(self.reviewed())

    def test_a_person_with_write_goes_in(self):
        self.assertEqual(self.go(who=opened_by("helper", head=REPO.lower())), 0, self.out)

    def test_another_repo_is_not_gated(self):
        self.assertEqual(self.go(repo="TortoiseWolfe/other", files=["modified\t" + GUARD_FILE], diff=GUARD_DIFF), 0, self.out)
        self.assertNotIn("puts", self.github)
        self.assertFalse(self.reviewed())
        self.assertIn("nothing today", self.daily())


if __name__ == "__main__":
    unittest.main()
