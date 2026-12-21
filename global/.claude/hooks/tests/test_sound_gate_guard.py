"""sound-gate-guard.py: no merge and no publish of a sound change without the Sound gate and Jonathan's recorded yes.

The hook is run the way Claude Code runs it: as its own process, the tool call as JSON on stdin, exit 2 with a reason on stderr to refuse.
A fake gh program stands in for GitHub, every checkout is a temp folder made with git init, and SOUND_YES_DIR points at a temp folder, so
nothing reads a real repo, a real yes or GitHub. All pull requests, names and clips are invented.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
HOOK = HOOKS / "sound-gate-guard.py"
SCRIPTS = HOOKS.parent / "scripts"
STAGE = "TortoiseWolfe/scripthammer-stage-play"
HEAD = "c0ffee" * 6 + "c0ff"

spec = importlib.util.spec_from_file_location("sound_yes_under_test", SCRIPTS / "sound_yes.py")
sound_yes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sound_yes)


def check(name, conclusion="SUCCESS"):
    return {"__typename": "CheckRun", "name": name, "status": "COMPLETED", "conclusion": conclusion}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="sound-gate-guard-"))
        cls.home = cls.tmp / "home"
        cls.home.mkdir()
        cls.yes_dir = cls.tmp / "sound-yes"
        cls.gh = cls.tmp / "gh"
        # gh pr view -> $FAKE_PR (json) unless FAKE_PR_FAIL; gh api .../files -> $FAKE_FILES; the call is logged.
        cls.gh.write_text('#!/bin/sh\necho "$@" >> "$FAKE_LOG"\n'
                          'if [ "$1" = api ]; then [ -n "$FAKE_FILES_FAIL" ] && exit 1; cat "$FAKE_FILES"; exit 0; fi\n'
                          '[ -n "$FAKE_PR_FAIL" ] && { echo "no such pull request" >&2; exit 1; }\n'
                          'cat "$FAKE_PR"\n')
        cls.gh.chmod(cls.gh.stat().st_mode | stat.S_IXUSR)
        cls.cwd = cls.tmp / "cwd"
        cls.cwd.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(self.yes_dir, ignore_errors=True)
        self.log = self.tmp / "log.txt"
        self.log.write_text("")

    def set_pr(self, repo=STAGE, gate="SUCCESS", head=HEAD, files=("public/audio/playback/count-me-in.mp3",), number=7):
        rollup = [check("Lint and build")] + ([check("Sound gate", gate)] if gate else [])
        (self.tmp / "pr.json").write_text(json.dumps({
            "number": number, "url": "https://github.com/%s/pull/%d" % (repo, number), "headRefOid": head,
            "statusCheckRollup": rollup, "state": "OPEN"}))
        (self.tmp / "files.txt").write_text("\n".join(files) + "\n")

    def write_yes(self, repo=STAGE, head=HEAD, **over):
        rec = {"schema": 1, "kind": "pr", "repo": repo, "head": head, "pr": 7, "said": "yes", "his_words": "yes, that is the sound",
               "clip": "/nonexistent/clip.wav", "clip_sha256": "a" * 64, "heard_build": "f255033", "heard_tree": "b" * 64,
               "recorded_by": "hub", "recorded_on": "2026-11-30"}
        rec.update(over)
        folder = self.yes_dir / repo.lower().replace("/", "--")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ("%s.json" % rec["head"])).write_text(json.dumps(rec))

    def env(self, **extra):
        e = dict(os.environ, HOME=str(self.home), GH=str(self.gh), FAKE_PR=str(self.tmp / "pr.json"), FAKE_FILES=str(self.tmp / "files.txt"),
                 FAKE_LOG=str(self.log), SOUND_YES_DIR=str(self.yes_dir))
        e.pop("SOUND_GATE_GUARD", None)
        e.update(extra)
        return e

    def run_hook(self, command=None, tool="Bash", tool_input=None, cwd=None, env=None, hook=HOOK, stdin=None):
        if stdin is None:
            ti = tool_input if tool_input is not None else {"command": command}
            stdin = json.dumps({"tool_name": tool, "tool_input": ti, "cwd": str(cwd or self.cwd)})
        return subprocess.run([sys.executable, str(hook)], input=stdin, capture_output=True, text=True, env=env or self.env())

    def blocked(self, r):
        self.assertEqual(r.returncode, 2, "expected a refusal, got %r %r" % (r.returncode, r.stderr))
        self.assertIn("BLOCKED (sound gate)", r.stderr)

    def allowed(self, r):
        self.assertEqual(r.returncode, 0, "expected to pass, got %r" % r.stderr)


class FastPath(Base):
    def test_ordinary_commands_pass_without_calling_github(self):
        for cmd in ("ls -la", "git status", "gh pr view 7 -R %s" % STAGE, "gh pr checks 7", "echo 'a pr was merged'", "npm test"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))
        self.assertEqual(self.log.read_text(), "")

    def test_a_tool_that_is_not_watched_passes(self):
        self.allowed(self.run_hook(tool="Read", tool_input={"file_path": "/x/state/sound-yes/a.json"}))

    def test_bad_input_passes(self):
        self.allowed(self.run_hook(stdin="not json"))
        self.allowed(self.run_hook(stdin=json.dumps({"tool_name": "Bash", "tool_input": {"command": 5}})))

    def test_the_off_switch_passes_a_merge(self):
        self.set_pr()
        self.allowed(self.run_hook("gh pr merge 7 -R %s --squash" % STAGE, env=self.env(SOUND_GATE_GUARD="off")))


class Merges(Base):
    CMD = "gh pr merge 7 -R %s --squash --delete-branch" % STAGE

    def test_a_sound_pr_with_gate_green_but_no_yes_is_refused(self):
        self.set_pr()
        r = self.run_hook(self.CMD)
        self.blocked(r)
        self.assertIn("touches what a player hears", r.stderr)
        self.assertIn("no yes of Jonathan's", r.stderr)

    def test_a_sound_pr_with_his_yes_but_no_gate_check_is_refused(self):
        self.set_pr(gate=None)
        self.write_yes()
        self.blocked(self.run_hook(self.CMD))

    def test_a_sound_pr_with_a_failed_gate_is_refused(self):
        self.set_pr(gate="FAILURE")
        self.write_yes()
        self.blocked(self.run_hook(self.CMD))

    def test_a_sound_pr_with_gate_and_yes_passes(self):
        self.set_pr()
        self.write_yes()
        self.allowed(self.run_hook(self.CMD))

    def test_a_yes_for_another_head_does_not_pass_a_new_push(self):
        self.set_pr(head="d" * 40)
        self.write_yes()
        self.blocked(self.run_hook(self.CMD))

    def test_a_pr_that_touches_no_sound_passes(self):
        self.set_pr(files=("src/components/Header.jsx", "README.md"), gate=None)
        self.allowed(self.run_hook(self.CMD))

    def test_a_repo_that_is_not_guarded_passes_and_no_files_are_listed(self):
        self.set_pr(repo="example-org/other-app", gate=None, files=("public/audio/x.mp3",))
        self.allowed(self.run_hook("gh pr merge 7 -R example-org/other-app --squash"))
        self.assertNotIn("api ", self.log.read_text())

    def test_the_pull_request_is_read_from_github_not_from_the_commands_words(self):
        self.set_pr()
        self.blocked(self.run_hook("gh pr merge 7 -R example-org/harmless --squash"))  # GitHub says the PR is the stage-play one

    def test_every_spelling_of_the_merge_is_read(self):
        self.set_pr()
        for cmd in ("gh pr merge 7 --repo %s" % STAGE, "gh pr merge 7 --repo=%s" % STAGE, "gh pr merge 7 -R%s" % STAGE,
                    "gh pr merge -R %s --auto 7" % STAGE, "gh pr merge https://github.com/%s/pull/7" % STAGE,
                    "bash -c 'gh pr merge 7 -R %s'" % STAGE, "cd /tmp && gh pr merge 7 -R %s; echo done" % STAGE,
                    "gh pr merge --squash --body 'x' 7 -R %s" % STAGE, "\"gh\" pr merge 7 -R %s" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_selector_or_repo_written_as_a_variable_is_refused(self):
        self.set_pr(files=("README.md",), gate=None)
        for cmd in ("gh pr merge $PR -R %s" % STAGE, "gh pr merge 7 -R $REPO", "gh pr merge $(gh pr list) -R %s" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_when_github_cannot_be_read_the_merge_is_refused(self):
        self.set_pr()
        self.blocked(self.run_hook(self.CMD, env=self.env(FAKE_PR_FAIL="1")))
        self.blocked(self.run_hook(self.CMD, env=self.env(FAKE_FILES_FAIL="1")))

    def test_an_api_merge_of_a_sound_pr_is_refused_and_a_read_is_not(self):
        self.set_pr()
        put = "gh api -X PUT repos/%s/pulls/7/merge -f merge_method=squash" % STAGE
        self.blocked(self.run_hook(put))
        self.blocked(self.run_hook("curl -X PUT https://api.github.com/repos/%s/pulls/7/merge -d '{}'" % STAGE))
        self.allowed(self.run_hook("gh api repos/%s/pulls/7/merge" % STAGE))
        self.write_yes()
        self.allowed(self.run_hook(put))

    def test_an_api_merge_that_hides_its_repo_is_refused(self):
        self.set_pr(files=("README.md",), gate=None)
        self.blocked(self.run_hook("gh api -X PUT repos/$REPO/pulls/7/merge"))

    def test_a_branch_merge_in_a_guarded_repo_is_refused(self):
        self.blocked(self.run_hook("gh api -X POST repos/%s/merges -f base=main -f head=fix" % STAGE))
        self.allowed(self.run_hook("gh api -X POST repos/example-org/other/merges -f base=main -f head=fix"))

    def test_a_graphql_merge_is_refused_everywhere(self):
        self.blocked(self.run_hook("gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'"))
        self.blocked(self.run_hook("gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"x\"}) { clientMutationId } }'"))

    def test_a_merge_with_no_repo_named_is_refused_wherever_it_runs(self):
        self.set_pr(files=("README.md",), gate=None)  # nothing sound: only the missing repo can refuse these
        for cmd in ("gh pr merge 7", "gh pr merge 7 --squash", "gh pr merge --auto", "cd /tmp && gh pr merge 7", "cd /tmp; cd /var; gh pr merge 7 --squash",
                    "pushd /tmp && gh pr merge 7", "git -C /tmp status && gh pr merge 7", "GH_TOKEN=x gh pr merge 7", "GH_REPO=a/b gh pr merge 7",
                    "export GH_REPO=a/b; gh pr merge 7", "env XDG_CONFIG_HOME=/tmp/x gh pr merge 7", "GIT_DIR=/tmp/x/.git gh pr merge 7",
                    "(FOO=1 gh pr merge 7)", "bash -c 'gh pr merge 7'", "echo go | sh -c 'gh pr merge 7'", "gh pr merge 7 -R foo", "gh pr merge 7 -R a/b/c",
                    "gh pr merge https://example.test/x/y/pull/7", "gh pr merge feature-branch"):
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.blocked(r)
                self.assertTrue("-R OWNER/REPO" in r.stderr, r.stderr)

    def test_a_merge_that_names_its_repo_is_judged_whatever_surrounds_it(self):
        self.set_pr(files=("README.md",), gate=None)
        for cmd in ("gh pr merge 7 -R example-org/other-app --squash", "cd /tmp && gh pr merge 7 -R example-org/other-app --squash",
                    "GH_TOKEN=x gh pr merge 7 -R example-org/other-app", "GH_REPO=a/b gh pr merge 7 -R example-org/other-app",
                    "cd /tmp && gh pr merge https://github.com/example-org/other-app/pull/7", "gh pr merge https://github.com/example-org/other-app/pull/7/",
                    "gh pr merge --repo example-org/other-app 7"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))
        self.blocked(self.run_hook("GH_HOST=example.test gh pr merge 7 -R a/b"))
        self.set_pr()  # a sound pull request with no yes: naming the repo does not get it through
        self.blocked(self.run_hook("cd /tmp && gh pr merge 7 -R %s" % STAGE))

    def test_the_merge_phrase_inside_message_text_is_not_a_merge(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block these
        for cmd in ("git commit -m 'document how gh pr merge 7 is refused'", "git commit -m \"the guard now reads gh pr merge 7\"",
                    "git commit --message='gh pr merge 7 needs -R'", "gh pr comment 7 -R %s --body 'run gh pr merge 7 after the yes'" % STAGE,
                    "gh pr create --title 'gh pr merge 7' --body \"gh pr merge 7 -R a/b\"", "gh issue comment 3 -b 'gh pr merge 7'",
                    "git tag -a v1 -m 'gh pr merge 7'", "gh release create v1 --notes 'gh pr merge 7'",
                    "git commit -m 'x' -m 'gh pr merge 7' && echo done"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_quoted_text_that_only_mentions_the_merge_command_in_a_text_only_command_passes(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block these
        for cmd in ("printf '%%s\\n' '- [A note](note.md) — says gh pr merge 7 -R %s needs the yes' >> /tmp/made-up-index.md" % STAGE,
                    "echo 'remember: gh pr merge 7 -R %s waits for the yes' >> /tmp/made-up-notes.md" % STAGE,
                    "~/.claude/scripts/lane.sh --send made-up-lane \"Hub says run gh pr merge 7 -R %s later\"" % STAGE,
                    "/home/someone/.claude/scripts/lane.sh --send made-up-lane 'gh pr merge 7 -R %s after the checks'" % STAGE,
                    "NOTE=1 echo \"gh pr merge 7 -R %s\"" % STAGE,
                    "echo 'gh pr merge 7' && echo 'gh pr merge 8 -R %s'" % STAGE):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_message_held_in_a_variable_and_sent_to_a_lane_is_text(self):
        # issue 521: the hub's own send, `msg="...never gh pr merge..."; lane.sh --send NAME "$msg Order: ..."`, was refused as a merge
        self.set_pr()  # sound, no yes: a misread as a merge would block these
        for cmd in ("msg=\"Do the merges yourself: gh pr update-branch 5 -R %s, then gh pr merge 5 -R %s. Never --auto.\"; "
                    "~/.claude/scripts/lane.sh --send made-up-lane \"$msg Order: 5, then 6.\" 2>&1 | tail -1" % (STAGE, STAGE),
                    "msg='gh pr merge 7 -R %s later'\n~/.claude/scripts/lane.sh --send made-up-lane \"$msg\"" % STAGE,
                    "msg='gh pr merge 7'; a='gh pr merge 8'; lane.sh --send one \"$msg\"; lane.sh --send two \"$a $msg\"",
                    "note=\"run gh pr merge 7\"; echo \"$note\" >> /tmp/made-up-notes.md",
                    "note='gh pr merge 7'; printf '%%s\\n' \"${note}\" >> /tmp/made-up-notes.md"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_variable_holding_merge_text_that_can_run_is_still_read_as_a_merge(self):
        self.set_pr()
        for cmd in ("msg='gh pr merge 7 -R %s'; $msg" % STAGE,
                    "msg='gh pr merge 7 -R %s'; ${msg}" % STAGE,
                    "msg='gh pr merge 7 -R %s'; \"$msg\"" % STAGE,
                    "msg='gh pr merge 7 -R %s'; echo ok; $msg --auto" % STAGE,
                    "msg='gh pr merge 7 -R %s'; eval \"$msg\"" % STAGE,
                    "msg='gh pr merge 7 -R %s'; bash -c \"$msg\"" % STAGE,
                    "msg='gh pr merge 7 -R %s'; echo \"$msg\" | sh" % STAGE,
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; $msg" % STAGE,
                    "msg='gh pr merge 7 -R %s'; export msg; ./made-up-script.sh" % STAGE,
                    "msg='$(gh pr merge 7 -R %s)'; echo \"${msg@P}\"" % STAGE,
                    "msg='gh pr merge 7 -R %s'; n=msg; echo \"${!n}\"; ${!n}" % STAGE,
                    "msg=\"$(gh pr merge 7 -R %s)\"; lane.sh --send made-up-lane \"$msg\"" % STAGE,
                    "msg='gh pr merge 7 -R %s' gh pr merge 7 -R %s" % (STAGE, STAGE),
                    "msg='x'; gh pr merge 7 -R %s; lane.sh --send made-up-lane \"$msg\"" % STAGE,
                    # security review of the first commit: a second variable hands the text on, the name is spelled in pieces, the value runs inside arithmetic,
                    # a variable a program reads, a name used as a bare word
                    "a='gh pr merge 7 -R %s'; b=\"$a\"; lane.sh --send made-up-lane \"$a\"; $b" % STAGE,
                    "msg='gh pr merge 7 -R %s'; e'v'al \"\\$m\"s'g'" % STAGE,
                    "s'e't -a; msg='gh pr merge 7 -R %s'; ./made-up-script.sh" % STAGE,
                    "msg='a[$(gh pr merge 7 -R %s)]'; echo \"$((msg))\"" % STAGE,
                    "msg='a[$(gh pr merge 7 -R %s)]'; lane.sh --send made-up-lane 'x'; (( msg ))" % STAGE,
                    "GIT_PAGER='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; git log" % STAGE,
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; declare -n r=msg; $r" % STAGE,
                    "printf -v x '%%s' 'gh pr merge 7 -R %s'; $x" % STAGE,
                    # second review: strings side by side or a quoted command word spell eval and a name; $_ is the last argument of the line before
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; \"eval\" '$m'\"sg\"" % STAGE,
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; $'eval' '$m'sg" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; $_" % STAGE,
                    # third review: pieces joined through an expansion, a quoted command word behind a prefix, $_ inside a string, a name reference to $_
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; command \"eval\" '$m'${e}'sg'" % STAGE,
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; ! \"eval\" '$msg'" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; x=\"$_\"; $x" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; n=_; ${!n}" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; declare -n r=_; $r" % STAGE,
                    "msg='gh pr merge 7 -R %s'; lane.sh --send made-up-lane 'x'; ${_}" % STAGE,
                    # fourth review: n in a later option word, a quoted option word, and the option list after a quoted word
                    "echo 'gh pr merge 7 -R %s'; declare -r -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; declare '-n' r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; typeset -g -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; local -i -n r=_; $r" % STAGE,
                    # fifth review: the option built at run time, so any declare, typeset or local counts
                    "echo 'gh pr merge 7 -R %s'; o=-n; declare $o r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; declare $(echo -n) r=_; $r" % STAGE,
                    # sixth review: the word declare itself built at run time, quoted, escaped or behind a prefix word
                    "echo 'gh pr merge 7 -R %s'; d=declare; $d -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; d=declare; ${d} -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; x=decl; ${x}are -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; d=declare; \"$d\" -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; \\declare -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; d=declare; command $d -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; builtin declare -n r=_; $r" % STAGE,
                    # seventh review: the built word after ( or a time option, and any unquoted $ in the call
                    "echo 'gh pr merge 7 -R %s'; d=declare; ( $d -n r=_; ( $r ) )" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; d=declare; time -p $d -n r=_; $r" % STAGE,
                    "echo 'gh pr merge 7 -R %s'; coproc ${d:-declare} -n r=_; $r" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_text_only_command_that_can_reach_a_shell_is_still_read_as_a_merge(self):
        self.set_pr()
        for cmd in ("echo 'gh pr merge 7 -R %s' | sh" % STAGE, "echo 'gh pr merge 7 -R %s' | bash -s" % STAGE,
                    "printf '%%s' 'gh pr merge 7 -R %s' | xargs -I{} sh -c {}" % STAGE,
                    "echo \"$(gh pr merge 7 -R %s)\"" % STAGE, "echo \"`gh pr merge 7 -R %s`\"" % STAGE,
                    "echo 'x' && bash -c 'gh pr merge 7 -R %s'" % STAGE, "eval 'gh pr merge 7 -R %s'" % STAGE,
                    "echo 'gh pr merge 7 -R %s' > /tmp/made-up.sh; . /tmp/made-up.sh" % STAGE,
                    "cat <<EOF | sh\ngh pr merge 7 -R %s\nEOF" % STAGE,
                    "echo ok; tmux send-keys 'gh pr merge 7 -R %s' Enter" % STAGE,
                    "lane.sh --send made-up-lane 'x'; bash -c 'gh pr merge 7 -R %s'" % STAGE,
                    # a program that is not text-only keeps its quoted text readable
                    "ssh made-up-host 'gh pr merge 7 -R %s'" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_text_that_can_run_a_merge_is_still_read_as_one(self):
        self.set_pr()
        for cmd in ("bash -c 'gh pr merge 7 -R %s'" % STAGE, "echo 'x' | sh -c 'gh pr merge 7'", "sh -c \"gh pr merge 7 -R %s\"" % STAGE,
                    "git commit -m \"$(gh pr merge 7 -R %s)\"" % STAGE, "git commit -m \"`gh pr merge 7 -R %s`\"" % STAGE,
                    "git commit -m 'x' && gh pr merge 7 -R %s" % STAGE, "git commit -m 'x'; gh pr merge 7",
                    "gh pr merge 7 -R %s -b 'note'" % STAGE, "gh pr merge -b 'note' 7 -R %s" % STAGE,
                    "git -c alias.go='!gh pr merge 7 -R %s' go" % STAGE,
                    # a message flag that belongs to a program that runs its argument, not to git or gh
                    "bash -c -b 'gh pr merge 7 -R %s'" % STAGE, "watch -b 'gh pr merge 7 -R %s'" % STAGE, "xargs -b 'gh pr merge 7 -R %s'" % STAGE,
                    "eval --body 'gh pr merge 7 -R %s'" % STAGE,
                    # quote marks inside a shell comment are not quotes
                    "true # -m '\ngh pr merge 7 -R %s\ntrue # '" % STAGE, "git status # -m '\ngh pr merge 7 -R %s\n# '" % STAGE,
                    # a heredoc body, or a message that spans lines, is read in full
                    "cat <<EOF\ngit commit -m '\nEOF\ngh pr merge 7 -R %s\necho '" % STAGE,
                    # (a message of several lines that is NOT one plain command with listed options and a plain tail is still read in full: see the 421 test below)
                    "git commit -m 'line one\ngh pr merge 7 -R %s\nline three' | sh" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_search_or_an_inline_message_that_only_mentions_the_merge_passes_issue_421(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block these
        for cmd in ("grep -n 'gh pr merge 7' made-up-draft.md", "grep -c \"pr merge\" made-up-draft.md | head", "rg -i 'gh pr merge 7' made-up-folder",
                    "egrep -E \"gh (pr|issue) merge\" made-up-draft.md", "grep -rn --include='*.md' 'gh pr merge' made-up-folder", "grep -A3 -e 'gh pr merge 7' made-up-draft.md",
                    "gh issue create --title 'a note' --body \"line one\ngh pr merge 7 is refused when it names no repo\nline three\"",
                    "gh pr comment 7 -R %s --body 'line one\ngh pr merge 7\nline three'" % STAGE,
                    "git commit -m 'line one\ngh pr merge 7 -R %s\nline three'" % STAGE,
                    "git commit -m 'line one\ngh pr merge 7\nline three' && git status"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_search_or_an_inline_message_that_can_run_the_merge_is_still_read_as_one_issue_421(self):
        self.set_pr()
        for cmd in ("rg --pre 'gh pr merge 7' made-up-folder", "rg --pre='gh pr merge 7' x made-up-folder", "rg --hostname-bin 'gh pr merge 7' x",
                    "grep -x --exec 'gh pr merge 7' made-up-draft.md", "grep 'gh pr merge 7' made-up-draft.md | sh", "grep 'x' made-up-draft.md; gh pr merge 7",
                    "grep 'x' made-up-draft.md && bash -c 'gh pr merge 7'", "grep \"$(gh pr merge 7)\" made-up-draft.md",
                    "grep 'x' made-up-draft.md | xargs -I{} sh -c 'gh pr merge 7'",
                    # a function or an alias can make the word grep or echo run anything; an unquoted variable can hold an option (security review of this change)
                    "grep() { gh pr \"$@\"; }; grep 'gh pr merge 7'", "echo() { cat; }; echo 'gh pr merge 7'", "function rg { cat; }; rg 'gh pr merge 7' x",
                    "alias grep=cat; grep 'gh pr merge 7' made-up-draft.md", "l=--pre=cat; rg $l 'gh pr merge 7' made-up-folder",
                    "grep \"$1\" 'gh pr merge 7' made-up-draft.md", "grep \\'x 'gh pr merge 7' made-up-draft.md", "grep x\\\" 'gh pr merge 7' \" made-up-draft.md",
                    "grep 'a' 'gh pr merge 7' \"b made-up-draft.md", "grep \"it's $x\" 'gh pr merge 7' made-up-draft.md",
                    "gr\\ep() { cat; }; grep 'gh pr merge 7'", "'grep'() { cat; }; grep 'gh pr merge 7'", "\"alias\" grep=cat; grep 'gh pr merge 7' made-up-draft.md",
                    # a shell comment hides a quote from the shell but not from our pairing: bash reads the hash and the quote after it as a comment and runs
                    # the middle line, while we pair the two quotes into one pattern (blind review of this change)
                    "grep x #'\ngh pr merge 7 -R %s\ngrep y #'" % STAGE, "grep x #'\ngh pr merge 7\ngrep y #'", "rg x #\"\ngh pr merge 7 -R %s\nrg y #\"" % STAGE,
                    "grep -n x # 'a\ngh pr merge 7 -R %s\ngrep y # b'" % STAGE,
                    # an inline message of several lines: anything unlisted before it, anything but a plain tail after it, or an expansion inside it keeps it whole
                    "gh issue create --web --body 'line one\ngh pr merge 7\nline three'", "git commit -e -m 'line one\ngh pr merge 7\nline three'",
                    "gh issue create --title -b 'line one\ngh pr merge 7\nline three'", "gh issue create --body 'line one\ngh pr merge 7\nline three' | sh",
                    "gh issue create --body 'line one\ngh pr merge 7\nline three' && gh pr merge 7",
                    "gh issue create --body \"line one\n$(gh pr merge 7)\nline three\"", "gh issue create --body \"line one\n$HOME gh pr merge 7\nline three\"",
                    "gh issue create --body \"line one\\\"\ngh pr merge 7\nline three\"", "gh issue create --body='line one\ngh pr merge 7\nline three'",
                    "echo x; gh issue create --body 'line one\ngh pr merge 7\nline three'", "bash -c \"gh issue create --body 'line one\ngh pr merge 7\nline three'\"",
                    "FOO=1 gh issue create --body 'line one\ngh pr merge 7\nline three'"):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_message_behind_an_option_that_opens_the_editor_is_still_read_as_one_issue_420(self):
        self.set_pr()  # sound, no yes: the merge shows only when the text is read, not blanked or cut
        text = "gh pr merge 7 -R %s" % STAGE
        cmds = []
        # every shape, as an inline message and as a heredoc, with the option before the message, after it, and after the heredoc marker
        for pre, opt in (("", "-e"), ("", "--edit"), ("", "-t made-up.txt"), ("", "--template made-up.txt"), ("", "-ae"), ("", "--templ made-up.txt"),
                         ("GIT_EDITOR=made-up-editor ", ""), ("EDITOR=made-up-editor ", "")):
            cmds += ["%sgit commit %s -m '%s'" % (pre, opt, text), "%sgit commit -m '%s' %s" % (pre, text, opt),
                     "%sgit commit %s -F - <<'EOF'\n%s\nEOF" % (pre, opt, text), "%sgit commit -F - <<'EOF' %s\n%s\nEOF" % (pre, opt, text)]
        for opt in ("--web", "-w"):
            cmds += ["gh issue create %s --body '%s'" % (opt, text), "gh issue create --body '%s' %s" % (text, opt),
                     "gh issue create %s -F - <<'EOF'\n%s\nEOF" % (opt, text), "gh issue create -F - <<'EOF' %s\n%s\nEOF" % (opt, text)]
        cmds += [
            # an option behind the message through a redirect, a continuation line, a variable or a glob, and a subshell or git -C around it
            "git commit -m '%s' 2>&1 -e" % text, "git commit -m '%s' \\\n-e" % text, "git commit -m '%s' $made_up_opts" % text,
            "git commit -m '%s' --ed*" % text, "git commit -m '%s' {-e,}" % text, "(git commit -m '%s' -e)" % text,
            "git -C /made-up/dir commit -m '%s' -e" % text, "git -C /made-up/dir commit -F - <<'EOF' -e\n%s\nEOF" % text,
            "git -c core.editor=made-up-editor commit -m '%s'" % text, "git -C \"$made_up_dir\" commit -m '%s'" % text,
            # a -- right after an option is that option's value, not the end of the options; an option after a message substitution
            "git commit -m -- -e -m '%s'" % text, "git commit -m >/dev/null -- -e -m '%s'" % text, "git commit -m '%s' 2>&1 -- -e" % text,
            # the >| redirect is not a pipe; a quoted variable value with a space before git is still a variable
            "git commit -m '%s' >|/dev/null -e" % text, "git commit -m '%s' 2>|/dev/null --edit" % text,
            "GIT_EDITOR='bash -e' git commit -e -F - <<'EOF'\n%s\nEOF" % text, "GIT_EDITOR='made up editor' git commit -F - <<'EOF'\n%s\nEOF" % text,
            "GIT_EDITOR='made up editor' git commit -m '%s'" % text, "git -C ~/made-up/dir commit -e -m '%s'" % text,
            "git commit -m '%s' ~/made-up/file.txt" % text,
            "git commit -m \"$(cat <<'EOF'\n%s\nEOF\n)\" -e" % text]
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))
        note = "only mentions gh pr merge 7 -R %s" % STAGE
        for cmd in ("git commit -m '%s'" % note, "git commit -a -m '%s'" % note, "git commit -s -m '%s'" % note, "git commit -m '%s' -s" % note,
                    "git commit -m '%s' 2>&1" % note, "git commit -m '%s' && git status" % note,
                    "git -C /made-up/dir commit -m '%s'" % note, "git -C made-up-dir commit -s -m '%s'" % note, "(git commit -m '%s')" % note,
                    "GIT_AUTHOR_NAME=made-up git commit -m '%s'" % note,
                    # gh's --comment (close, review) and the review flags, and a bare -- before paths
                    "gh issue close 3 -R made-up/repo --comment '%s'" % note, "gh pr close 7 -R made-up/repo --comment '%s'" % note,
                    "gh pr review 7 -R made-up/repo --comment --body '%s'" % note, "gh pr review 7 -R made-up/repo --approve --body '%s'" % note,
                    "gh pr review 7 -R made-up/repo --request-changes --body '%s'" % note,
                    "git commit -m '%s' -- file.txt" % note, "git commit -s -m '%s' -- made-up/a.txt made-up/b.txt" % note,
                    "git commit -F - <<'EOF'\n%s\nEOF" % note, "git -C /made-up/dir commit -F - <<'EOF'\n%s\nEOF" % note,
                    # a tilde in the path of git -C is the home folder, not an option
                    "git -C ~/made-up/dir commit -m '%s'" % note, "git -C ~ commit -s -m '%s'" % note,
                    "git -C ~/made-up/dir commit -F - <<'EOF'\n%s\nEOF" % note,
                    "gh issue comment 3 -R made-up/repo --body-file - <<'EOF'\n%s\nEOF" % note):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_text_heredoc_that_only_mentions_the_merge_passes_and_one_that_can_run_it_does_not(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block
        for cmd in ("cat > /tmp/made-up-note.md <<'EOF'\nrun gh pr merge 7 -R %s after the yes\nEOF" % STAGE,
                    "gh issue comment 3 -R made-up/repo -F - <<'EOF'\nthen gh pr merge 7 -R %s\nEOF" % STAGE):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))
        for cmd in ("bash <<'EOF'\ngh pr merge 7 -R %s\nEOF" % STAGE, "cat <<'EOF' | sh\ngh pr merge 7 -R %s\nEOF" % STAGE,
                    "cat <<EOF\n$(gh pr merge 7 -R %s)\nEOF" % STAGE, "cat <<'EOF' > /tmp/made-up-note.md\nnote\nEOF\ngh pr merge 7 -R %s" % STAGE,
                    "cat <<'EOF'\ngh pr merge 7 -R %s" % STAGE,
                    # each text sink on the list (cat, tee, lane.sh --send) whose text then reaches a shell is still read in full
                    "tee /tmp/made-up-run.sh <<'EOF'\ngh pr merge 7 -R %s\nEOF\nbash /tmp/made-up-run.sh" % STAGE,
                    "lane.sh --send made-up-lane <<'EOF' | bash\ngh pr merge 7 -R %s\nEOF" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_message_cut_may_follow_a_cd_and_precede_an_output_trim_job_304(self):
        # Job 304: an issue body that only quoted the merge command was refused when the call also began with `cd <folder> &&` or ended with `2>&1 | tail -2`.
        self.set_pr()  # sound, no yes: a misread as a merge would block
        body = "a lane ran `gh pr merge 340 -R made-up/repo --squash` and then gh pr merge 343, so it read these as merges"
        issue = "gh issue create -R made-up/repo --title 'a note' --body \"$(cat <<'EOF'\n%s\nEOF\n)\"" % body
        for cmd in (issue,
                    issue + " 2>&1",
                    issue + " 2>&1 | tail -2",
                    issue + " | tail -n 3",
                    issue + " 2>&1 | head -5",
                    issue + " | tail",
                    "cd /tmp/made-up && " + issue,
                    "cd ~/made-up/sub-dir && " + issue + " 2>&1 | tail -2",
                    "cd /tmp/made-up && git commit -m \"$(cat <<'EOF'\n%s\nEOF\n)\" && git status 2>&1 | tail -3" % body):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))
        for cmd in (
                # what follows the trim must stay a trim: a pipe into a runner, a second pipe, a chain, a redirect or a substitution is read as before
                issue + " | sh", issue + " 2>&1 | tail -2 | sh", issue + " | tail -2 | bash", issue + " | tail -f made-up.txt",
                issue + " | tail -2; gh pr merge 7 -R %s" % STAGE, issue + " | tail -2 && gh pr merge 7 -R %s" % STAGE,
                issue + " 2>&1 | tail $(gh pr merge 7 -R %s)" % STAGE, issue + " | tail -2 > made-up.txt", issue + " | tee made-up.txt",
                issue + " | xargs -n1 echo", issue + " | tail -2 &",
                # the cd must be one literal folder and the only thing before the command
                "cd /tmp/made-up; " + issue, "cd $(gh pr merge 7 -R %s) && %s" % (STAGE, issue), "cd /tmp/made-up && cd /tmp/other && " + issue,
                "cd /tmp/made-up && gh pr merge 7 -R %s && %s" % (STAGE, issue), "cd /tmp/made-up || " + issue, "cd -P /tmp/made-up && " + issue,
                "cd \"/tmp/made-up\" && " + issue, "cd /tmp/made-up && sh -c \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                "cd /tmp/made-up && gh pr merge 7 -R %s --body \"$(cat <<'EOF'\nnote\nEOF\n)\"" % STAGE,
                # a real merge is still a merge, with or without the trim
                "gh pr merge 7 -R %s 2>&1 | tail -2" % STAGE, "cd /tmp/made-up && gh pr merge 7 -R %s" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_message_given_as_a_text_heredoc_in_a_substitution_passes_and_one_that_can_run_it_does_not(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block
        for cmd in ("gh issue create -R made-up/repo --title 'a note' --body \"$(cat <<'EOF'\nthen run gh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                    "gh pr comment 7 -R made-up/repo --body \"$(cat <<'EOF'\nrun gh pr merge 7 -R %s after the yes\nEOF\n)\"" % STAGE,
                    "git commit -m \"$(cat <<'EOF'\nnote: gh pr merge 7 -R %s waits\n\nmore\nEOF\n)\"" % STAGE,
                    "git commit -m \"$(cat <<'EOF'\nnote about gh pr merge 7\nEOF\n)\" && git status",
                    "git commit -m \"$(cat <<'EOF'\nnote about gh pr merge 7\nEOF\n)\" && git add -A && git log -1 --stat; git diff HEAD~1"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))
        for cmd in (
                # a real merge before, after or beside the message is still read
                "gh pr merge 7 -R %s && git commit -m \"$(cat <<'EOF'\nnote\nEOF\n)\"" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF\n)\" && gh pr merge 7 -R %s" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF\n)\"; gh pr merge 7 -R %s" % STAGE,
                # a substitution that is not a quoted-delimiter text heredoc, or is not a message of git or gh, can run the body
                "git commit -m \"$(cat <<EOF\n$(gh pr merge 7 -R %s)\nEOF\n)\"" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF\n; gh pr merge 7 -R %s)\"" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF\n) $(gh pr merge 7 -R %s)\"" % STAGE,
                "sh -c \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                "eval \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                "bash -c -b \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                "echo \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" | sh" % STAGE,
                "gh pr merge 7 -R %s --body \"$(cat <<'EOF'\nnote\nEOF\n)\"" % STAGE,
                # <<- ends at a tab-indented terminator, so the lines after it are commands, not body
                "git commit -m \"$(cat <<-'EOF'\nnote\n\tEOF\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                # bash ends a here-document inside a substitution at the end marker followed by a closing parenthesis (it warns and goes on), so the lines after
                # such a line run. A body line that starts with the marker but is not exactly it: nothing is cut. The first has the closing quote on that line, a
                # real merge on the next line, and a later bare marker line that only looks like the end; the second leaves the quote for the later line
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF)\"\ngh pr merge 7 -R %s; echo \"\nEOF\n)\"" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF)\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                "git commit -m \"$(cat <<'EOF'\nnote\nEOF )\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                # the commit editor variable set to a quoted shell, with an edit flag and a here-document message that names the merge
                "GIT_EDITOR='sh -c \"cat\"' git commit -e -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                # a shell function named git, defined on an earlier line, that hands its third argument to a quoted shell
                "git() { sh -c \"$3\"; }\ngit commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                # an edit flag on its own
                "git commit -e -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE,
                # the opening quote sits inside a string, or is escaped, or a runner comes first
                "echo 'x -m \"$(cat <<'EOF'\nnote\nEOF\n)\" gh pr merge 7 -R %s" % STAGE,
                # fifth blind review: the text left after the cut message is a runner that reads the message back, so the merge in the message runs
                "git commit --allow-empty -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git log -1 --format=%%B | sh" % STAGE,
                "git commit --allow-empty -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" | sh" % STAGE,
                # the security review of the same fix: a runner list is never complete, so anything but a plain git status, log, diff, show or add after the message keeps it whole
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git log -1 --format=%%B > /tmp/made-up-run && . /tmp/made-up-run" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && ./made-up-runner" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git -c alias.l='!sh' l" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git push --receive-pack sh made-up-remote" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git show --output=/tmp/made-up-out" % STAGE,
                # second security review: an option that takes its value as the next word
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git show --output /tmp/made-up-out" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git diff --ext-diff" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git log -O made-up-order-file" % STAGE,
                "git commit -m \"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\" && git log --pretty tformat:x" % STAGE,
                "git commit -m \\\"$(cat <<'EOF'\nnote\nEOF\n)\" && gh pr merge 7 -R %s" % STAGE,
                "bash -c 'git status' ; git commit -m \"$(cat <<'EOF'\nnote\nEOF\n)\" ; gh pr merge 7 -R %s" % STAGE,
                # third blind review: an earlier substitution whose quote swallows the heredoc start and newline (so blanking hid them), then a second
                # message substitution whose fake body is cut. Bash runs the merge line after the first end marker, with tee and with cat
                "git commit -m \"$(tee <<'A'\nx\" -m \"$(cat <<'B'\nA\ngh pr merge 7 -R %s\ncat <<'B'\nB\n)\"" % STAGE,
                "git commit -m \"$(cat <<'A'\nx\" -m \"$(cat <<'B'\nA\ngh pr merge 7 -R %s\ncat <<'B'\nB\n)\"" % STAGE,
                # fourth blind review: a parameter default with nested quotes ("${x:-"'"}") reads as two balanced strings to the hook but as one word to
                # bash, so the single quote after it pairs with the one in the next line and the merge line runs after the ;
                "git commit -m \"${x:-\"'\"}\"' -m \"$(cat <<'EOF'\n';gh pr merge 7 -R %s;'\nEOF\n)\"'" % STAGE,
                # a refused message heredoc is not skipped over: the scan never resumes inside its body
                "git commit -m \"$(cat <<'A'\nnote\nA\ngh pr merge 7 -R %s\nA2\n)\" -m \"$(cat <<'B'\nz\nB\n)\"" % STAGE):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_an_option_that_makes_git_or_gh_run_a_program_on_the_message_keeps_the_command_whole(self):
        # Sixth blind review: git takes any unique prefix of a long option, so --edi means --edit and opens the editor on the message. The words before a cut
        # message must be on a short list for that verb; anything else (a prefix, a template, a trailer, a message file, a signing option, a web page) keeps it whole.
        self.set_pr()
        body = "\"$(cat <<'EOF'\ngh pr merge 7 -R %s\nEOF\n)\"" % STAGE
        for before in ("git commit --edi -m", "git commit --ed -m", "git commit --e -m", "git commit -e -m", "git commit --edit -m", "git commit --editor -m",
                       "git commit --no-e -m", "git commit --template made-up-file -m", "git commit --templ=made-up-file -m", "git commit -t made-up-file -m",
                       "git commit -F made-up-file -m", "git commit -S -m", "git commit --gpg-sign -m", "git commit --trailer made-up:x -m",
                       "git commit -c made-up-commit -m", "git commit -C made-up-commit -m",
                       "git -c core.editor=sh commit -m", "EDITOR=sh git commit -m", "GIT_EDITOR=sh git commit -m",
                       "git tag -s v1 -m", "git tag --edi v1 -m", "git tag -e v1 -m",
                       "gh issue create --web --body", "gh issue create -w --body", "gh pr comment 7 -F made-up-file --body", "gh pr comment 7 --editor --body",
                       "gh pr comment 7 -e --body", "gh issue create --body-file made-up-file --body",
                       # automated security review of the sixth fix: a quoted option reads as a run of Q once its quotes are blanked, and a glob can expand to an option
                       "git commit \"--edit\" -m", "git commit '--edit' -m", "git commit --e\"dit\" -m", "git commit \"--e\"dit -m", "git commit -\"e\" -m",
                       "git commit * -m", "git commit ? -m", "git commit ~ -m", "git commit [a-z]* -m", "git commit --author=* -m", "git tag \"v1\" -m",
                       "gh issue create \"--web\" --body", "gh pr comment 7 --draft \"--editor\" --body", "gh pr comment 7 --title=* --body",
                       "gh pr comment 7 -R * --body",
                       # seventh blind review: a short group whose value letter is followed by more letters has the value attached (-mm is message "m"), so the NEXT
                       # word is not a value and a quoted option there must keep the command whole
                       "git commit -mm \"--edit\" -m", "gh issue create -at \"--editor\" --body",
                       "gh release create v1 -tx \"--editor\" --notes", "gh release create v1 -p \"--editor\" --notes",
                       # eighth blind review: an option waiting for its value takes the next word whatever it looks like (git reads `-m -m` as the message "-m"),
                       # so pairing words with options cannot be complete. Any word that could be an editor option, with its quotes removed, keeps the command whole
                       "git commit -m -m \"--edit\" -m", "git commit -m --author \"--edit\" -m", "gh issue create --title --body \"--editor\" --body",
                       "git commit --author --date \"--edit\" -m", "git commit -m -m \"--e\" -m", "git commit -m -m '-e' -m", "git commit -m -m \"-me\" -m",
                       "git commit -m -m --ed\"it\" -m", "git commit -m \"--edit\" -m", "gh pr comment 7 --title \"--editor\" --body",
                       "gh pr comment 7 --body -b \"-e\" --body",
                       # ninth blind review: the same trick with an option that is on no list (gh's web flag hands the body to a browser launcher); every dash word must be listed
                       "gh issue create --title --body \"--web\" --body", "gh issue create -t -b \"-w\" -b", "gh issue create --title --body --web --body",
                       "gh pr create --title --body \"-w\" --body", "git commit -m -m \"-S\" -m", "git commit -m -m \"--gpg-sign\" -m",
                       "git commit -m -m '--template=made-up-file' -m", "gh issue create --title --body \"--web=1\" --body", "gh release create v1 --notes --notes \"--web\" --notes",
                       "git commit -m -m \"-\" -m", "git commit -m -m \"--\" -m"):
            with self.subTest(before=before):
                self.blocked(self.run_hook(before + " " + body))
        # the plain messages still pass, with the options the verb is expected to take
        calm = "\"$(cat <<'EOF'\nnote about gh pr merge 7 -R %s\nEOF\n)\"" % STAGE
        for before in ("git commit -m", "git commit --allow-empty -m", "git commit -a --no-verify -m", "git commit --amend --no-edit -m",
                       "git tag -a v1 -m", "gh issue create -R made-up/repo --title 'a note' --body", "gh pr comment 7 -R made-up/repo --body",
                       "gh issue create --title='a note' --label 'a label' --body", "git commit --author 'A Person <made-up@example.invalid>' -m"):
            with self.subTest(before=before):
                self.allowed(self.run_hook(before + " " + calm))

    def test_a_merge_that_changes_its_host_through_the_environment_is_refused(self):
        self.set_pr(files=("README.md",), gate=None)
        self.blocked(self.run_hook("GH_HOST=example.test gh pr merge 7 -R a/b"))
        self.blocked(self.run_hook("export GH_HOST=example.test; gh pr merge https://github.com/a/b/pull/7"))

    def test_a_graphql_call_whose_query_cannot_be_read_is_refused_but_a_plain_read_passes(self):
        for cmd in ("gh api graphql -F query=@/tmp/q.graphql", "gh api graphql --input /tmp/q.json", "gh api graphql -f query=\"$Q\"",
                    "curl -s -d @/tmp/q.json https://api.github.com/graphql", "gh api graphql --input - < /tmp/q.json",
                    "gh api graphql --input - <<EOF\n{}\nEOF"):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))
        self.allowed(self.run_hook("gh api graphql -f query='query { viewer { login } }'"))

    def test_without_sound_yes_beside_it_a_merge_is_refused_but_other_calls_pass(self):
        lone = self.tmp / "lone"
        (lone / "hooks").mkdir(parents=True, exist_ok=True)
        (lone / "scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy(HOOK, lone / "hooks" / "sound-gate-guard.py")
        self.set_pr(files=("README.md",), gate=None)
        r = self.run_hook(self.CMD, hook=lone / "hooks" / "sound-gate-guard.py")
        self.blocked(r)
        self.assertIn("sound_yes.py could not be loaded", r.stderr)
        self.allowed(self.run_hook("ls", hook=lone / "hooks" / "sound-gate-guard.py"))


class LanePromptAndInboxLine(Base):
    """Item 20, 18 Dec 2026: two Bash calls with no merge in them were refused as "this merge command could not be read" and "a merge must name its repo". (1) A prose
    note written for a lane (it said the hub runs gh pr merge), then `lane.sh --engine opencode NAME WORKTREE MODEL prompt.md`: the start line was not a line that may
    stand beside a stored note, so the note was read as commands. (2) `muse_poll_record.sh inbox-self "<a Job line that described case 1>"`: a line that only appends text
    to the inbox was read as if it could run its words. A real merge, a note that can be run and a start that can reach a shell stay read in full."""
    DIR = "~/.claude/state/lanes/2026-12-18-made-up-lane"
    WT = "~/repos/.worktrees/Made-Up--topic"
    LANE = "~/.claude/scripts/lane.sh"
    NOTE = "Open your own pull request when done. Never run gh pr merge 7 yourself; the hub does. A bare gh pr merge 9 is refused."
    JOB = "Job: the sound gate refused a lane start after a prompt that says the hub runs gh pr merge 7 and gh pr merge 9."

    def note(self, text=None, path=None, quote="'"):
        return "cat > " + (path or self.DIR + "/prompt.md") + " <<" + quote + "EOF" + quote + "\n" + (text or self.NOTE) + "\nEOF\n"

    def start(self, tail=""):
        return self.LANE + " --engine opencode made-up-lane " + self.WT + " opus " + self.DIR + "/prompt.md" + tail

    def test_a_prose_note_then_the_lane_start_passes(self):
        self.set_pr()  # sound, no yes: a misread as a merge would block
        for cmd in (self.note() + self.start(),
                    self.note() + self.LANE + " --dry-run --engine opencode made-up-lane",
                    "mkdir -p " + self.DIR + "\n" + self.note() + self.start(),
                    self.note(path=self.DIR + "/prompt.txt") + self.start()):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_the_inbox_line_that_describes_a_merge_in_words_passes(self):
        self.set_pr()
        for cmd in ('muse_poll_record.sh inbox-self "%s"' % self.JOB,
                    "~/.claude/scripts/muse_poll_record.sh inbox-self '%s'" % self.JOB):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_real_merge_is_still_read_exactly_as_before(self):
        self.set_pr()
        # the bare number is refused with its own reason, alone, after the note and after the start
        for cmd in ("gh pr merge 7", self.note() + "gh pr merge 7", self.note() + self.start() + "\ngh pr merge 7",
                    self.note() + self.start(" ; gh pr merge 7"), 'muse_poll_record.sh inbox-self "x" ; gh pr merge 7'):
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.blocked(r)
                self.assertIn("must name its repo", r.stderr)
        # a merge that names its repo is checked against GitHub: a sound pull request with no yes is refused
        for cmd in ("gh pr merge 7 -R %s --squash" % STAGE, self.note("Open your own pull request.") + self.start() + "\ngh pr merge 7 -R %s" % STAGE):
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.blocked(r)
                self.assertIn("no yes of Jonathan's", r.stderr)

    def test_a_note_or_a_start_that_can_reach_a_shell_is_still_read_as_a_merge(self):
        self.set_pr()
        for cmd in (self.note("gh pr merge 7") + "bash " + self.DIR + "/prompt.md",
                    self.note("gh pr merge 7") + self.start() + "\nsh " + self.DIR + "/prompt.md",
                    self.note("gh pr merge 7", path="lane.sh") + "bash lane.sh",
                    self.note("gh pr merge 7", path=self.DIR + "/run.sh") + self.LANE + " --engine opencode made-up-lane " + self.DIR + "/run.sh",
                    self.note() + self.LANE + " --engine opencode $(gh pr merge 7)",
                    self.note() + self.LANE + " --engine opencode made-up-lane > /tmp/made-up-out",
                    self.note() + self.LANE + " --engine opencode made-up-lane | sh",
                    self.note("gh pr merge 7 -R %s $X" % STAGE, quote="") + self.start(),
                    # review of the first version: a tee with a second operand writes a file the check never listed, the start must be the installed script, and a
                    # folder made beside the note is still a write to the sound-yes folder
                    "tee " + self.DIR + "/prompt.md ~/.claude/scripts/lane.sh <<'EOF'\ngh pr merge 7\nEOF\n" + self.start(),
                    # second review: a tee operand after the marker or after --, and two heredocs on one line
                    "cat <<'EOF' | tee " + self.DIR + "/prompt.md -- ~/.claude/scripts/lane.sh\ngh pr merge 7\nEOF\n" + self.start(),
                    "cat <<'A' <<'B' > " + self.DIR + "/prompt.md\ngh pr merge 7\nA\nB\n" + self.start(),
                    self.note("gh pr merge 7") + "lane.sh --engine opencode made-up-lane",
                    self.note("gh pr merge 7") + "~/other/lane.sh --engine opencode made-up-lane",
                    "mkdir -p ~/.claude/state/sound-yes/made-up\n" + self.note("gh pr merge 7") + self.start(),
                    'other/muse_poll_record.sh inbox-self "gh pr merge 7"',
                    'muse_poll_record.sh inbox-self "$(gh pr merge 7)"', 'muse_poll_record.sh inbox-self "`gh pr merge 7`"',
                    'muse_poll_record.sh inbox-self "x" && bash -c "gh pr merge 7"', 'muse_poll_record.sh made-up-other "gh pr merge 7"'):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))


class Publishing(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def make(name, remote):
            d = cls.tmp / name
            (d / "public" / "audio").mkdir(parents=True)
            (d / "public" / "audio" / "a.mp3").write_bytes(b"sound one")
            subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(d), "remote", "add", "origin", "https://github.com/%s.git" % remote], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(d), "add", "-A"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one"],
                           check=True, capture_output=True)
            return d
        cls.stage = make("stage", STAGE)
        cls.other = make("other", "example-org/other-app")

    def head(self, checkout):
        return subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    def test_a_publish_of_sound_nobody_heard_is_refused(self):
        r = self.run_hook("base44 deploy", cwd=self.stage)
        self.blocked(r)
        self.assertIn("not any build he has said yes to", r.stderr)

    def test_a_publish_of_the_sound_he_said_yes_to_passes(self):
        tree = sound_yes.tree_hash(str(self.stage), "HEAD", STAGE)
        self.write_yes(head=self.head(self.stage), heard_tree=tree)
        self.allowed(self.run_hook("base44 deploy", cwd=self.stage))
        self.allowed(self.run_hook("cd %s && npm run build && base44 deploy --yes" % self.stage, cwd=self.cwd))

    def test_a_yes_to_other_sound_does_not_pass_this_publish(self):
        self.write_yes(head=self.head(self.stage), heard_tree="e" * 64)
        self.blocked(self.run_hook("base44 deploy", cwd=self.stage))

    def test_sound_files_that_are_not_committed_are_refused(self):
        tree = sound_yes.tree_hash(str(self.stage), "HEAD", STAGE)
        self.write_yes(head=self.head(self.stage), heard_tree=tree)
        extra = self.stage / "public" / "audio" / "new.mp3"
        extra.write_bytes(b"not heard")
        try:
            r = self.run_hook("base44 deploy", cwd=self.stage)
        finally:
            extra.unlink()
        self.blocked(r)
        self.assertIn("not committed", r.stderr)

    def test_a_base44_project_with_no_github_remote_is_refused_and_a_plain_folder_is_not(self):
        for name, with_base44 in (("lone-base44", True), ("lone-plain", False)):
            d = self.tmp / name
            (d / "base44").mkdir(parents=True) if with_base44 else d.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True, capture_output=True)
        r = self.run_hook("base44 deploy", cwd=self.tmp / "lone-base44")
        self.blocked(r)
        self.assertIn("does not name a GitHub repo", r.stderr)
        self.allowed(self.run_hook("base44 deploy", cwd=self.tmp / "lone-plain"))
        # a second remote that is not a GitHub address cannot hide behind a GitHub one
        d = self.tmp / "two-remotes"
        (d / "base44").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "origin", "https://github.com/example-org/other-app.git"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "mirror", "https://git.example.test/other-app.git"], check=True, capture_output=True)
        r = self.run_hook("base44 deploy", cwd=d)
        self.blocked(r)
        self.assertIn("not a GitHub address", r.stderr)
        # a non-GitHub address that merely contains a github.com/owner/repo path is not a GitHub address
        d = self.tmp / "lookalike-remote"
        (d / "base44").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "origin", "https://github.com/example-org/other-app.git"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(d), "remote", "add", "mirror", "https://git.example.test/github.com/example-org/other-app.git"], check=True, capture_output=True)
        r = self.run_hook("base44 deploy", cwd=d)
        self.blocked(r)
        self.assertIn("not a GitHub address", r.stderr)

    def test_a_publish_in_another_repo_passes(self):
        self.allowed(self.run_hook("base44 deploy", cwd=self.other))

    def test_a_mention_of_publish_in_quotes_or_a_log_line_passes(self):
        self.allowed(self.run_hook("echo 'then base44 deploy'", cwd=self.stage))
        self.allowed(self.run_hook("git log --grep 'base44 deploy'", cwd=self.stage))


class TheYesFolder(Base):
    def test_writing_a_yes_by_hand_is_refused(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            with self.subTest(tool=tool):
                self.blocked(self.run_hook(tool=tool, tool_input={"file_path": "/home/x/.claude/state/sound-yes/o--r/%s.json" % HEAD}))
        self.allowed(self.run_hook(tool="Write", tool_input={"file_path": "/home/x/notes/sound-gate.md"}))

    def test_shell_changes_to_the_folder_are_refused(self):
        for cmd in ("echo '{}' > ~/.claude/state/sound-yes/o--r/%s.json" % HEAD, "rm -rf ~/.claude/state/sound-yes",
                    "cp x.json ~/.claude/state/sound-yes/o--r/", "sed -i s/no/yes/ ~/.claude/state/sound-yes/o--r/a.json",
                    "SOUND_YES_DIR=/tmp/y python3 -c 'print(1)'", "cat y > ~/.claude/state/sound-yes/o--r/a.json"):
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_a_text_heredoc_that_only_names_the_folder_passes(self):
        # 13 Dec 2026: a hand-off note written with a quoted heredoc was refused because its body named the folder
        for cmd in ("cat > /tmp/made-up-note.md <<'EOF'\nthe record lives in ~/.claude/state/sound-yes and only the hub writes it\nEOF",
                    "cat > /tmp/made-up-note.md <<\"EOF\"\nrm -rf ~/.claude/state/sound-yes would be refused\nEOF",
                    "cat > /tmp/made-up-note.md <<-'EOF'\n\tcp x ~/.claude/state/sound-yes/o--r/\n\tEOF",
                    "cat > /tmp/made-up-note.md <<EOF\nplain text about state/sound-yes, no expansion\nEOF",
                    "git commit -F - <<'EOF'\nthe guard reads state/sound-yes\nEOF",
                    "tee /tmp/made-up-note.md <<'EOF'\nnotes on ~/.claude/state/sound-yes\nEOF",
                    "cat > /tmp/a.md <<'A' && cat > /tmp/b.md <<'B'\nstate/sound-yes one\nA\nstate/sound-yes two\nB"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))

    def test_a_heredoc_that_can_write_or_run_still_counts(self):
        for cmd in ("cat > ~/.claude/state/sound-yes/o--r/a.json <<'EOF'\n{}\nEOF",  # the redirect is on the marker line
                    "python3 - <<'EOF'\nopen('/home/x/.claude/state/sound-yes/a.json', 'w')\nEOF",
                    "bash <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "cat <<'EOF' | sh\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "cat > /tmp/made-up.sh <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\nbash /tmp/made-up.sh",
                    "cat <<EOF\n$(cp x ~/.claude/state/sound-yes/y)\nEOF",  # an unquoted delimiter expands its body
                    "cat <<EOF\n`rm -rf ~/.claude/state/sound-yes`\nEOF",
                    "echo '<<EOF'\nrm -rf ~/.claude/state/sound-yes\nEOF",  # the marker is inside quotes: not a heredoc
                    "cat <<'EOF'\nrm ~/.claude/state/sound-yes/a",  # no terminator: nothing is cut
                    # security review of 239: a delimiter that is not one plain word, a comment, an escape, a program that is not a text sink, a file written then run
                    "cat <<'EOF'x\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "cat <<E\"O\"F\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "echo hi # cat <<'EOF'\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "echo \\<<'EOF'\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "echo $(( 1 << 2 )); cat <<'EOF'\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "./made-up-tool <<'EOF'\nrm -rf ~/.claude/state/sound-yes\nEOF",
                    "cat > /tmp/made-up.sh <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\nchmod +x /tmp/made-up.sh && /tmp/made-up.sh",
                    "tee /tmp/made-up.sh <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\n/tmp/made-up.sh",
                    # third security review of 239: the sink must end the line, a continuation or escape makes the line uncertain, a written file must not be followed by anything
                    "cat <<'EOF' | ./made-up-runner\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "cat <<'EOF' && /tmp/made-up-script\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "cat <<'EOF' \\\n| ./made-up-runner\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "cat > /tmp/made-up.sh <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\n./made-up-runner < /tmp/made-up.sh",
                    # fourth security review of 239: lines are tracked by position, and the marker line must be a strict chain of text sinks
                    "cat > /tmp/made-up.sh <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\nEOF\nmake -f /tmp/made-up.sh",
                    "echo hi; cat <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF",
                    "(cat <<'EOF'\ncp x ~/.claude/state/sound-yes/\nEOF\n) | ./made-up-runner",
                    "{ cat; } <<'EOF' | ./made-up-runner\ncp x ~/.claude/state/sound-yes/\nEOF",
                    # fifth security review of 239: a line whose heredoc cannot be read leaves the whole command uncut, so a text heredoc inside its body is not cut either
                    "bash <<'A' | cat\ncat <<'B'\nB\ncp x ~/.claude/state/sound-yes/\nA",
                    "echo hi # <<'A'\ncat <<'B'\nB\ncp x ~/.claude/state/sound-yes/\nA",
                    "./made-up-tool <<'A'\ncat <<'B'\nB\nrm -rf ~/.claude/state/sound-yes\nA",  # a marker inside a body that is kept does not start a cut
                    "cat <<'EOF' > /tmp/made-up-note.md\ntext\nEOF\nrm -rf ~/.claude/state/sound-yes"):  # a command after the body
            with self.subTest(cmd=cmd):
                self.blocked(self.run_hook(cmd))

    def test_reading_the_folder_and_the_recorder_pass(self):
        for cmd in ("ls ~/.claude/state/sound-yes/", "cat ~/.claude/state/sound-yes/o--r/a.json",
                    "python3 ~/.claude/scripts/sound_yes.py show --repo %s --head %s" % (STAGE, HEAD),
                    "git commit -m 'the sound-yes record is read by the guard'"):
            with self.subTest(cmd=cmd):
                self.allowed(self.run_hook(cmd))


if __name__ == "__main__":
    unittest.main()
