"""Two false refusals the hub hit on 3 Dec 2026, after the a84e19c install (refused-hub-2026-12-03-handoff-write.txt in the rule-g lane folder), and a third one
from guard-redesign's refused commit-and-push call (refused-call-4.txt in its lane folder). Fake folders only.

1. A hub write to its own hand-off file: `python3 - "$f" <<'EOF' ... EOF` whose body was prose holding the word `cd` and the repo path
   `global/.claude/no-ai-wall/no_ai_wall.py`. The check "a file's own name is written while the shell may be in that file's folder" counted the `cd` in the body as a
   `cd` the reader could not place, so the wall folder became a possible working folder, and the file name inside the repo path counted as the wall file. A path with a folder
   part (relative, `~/`, absolute) names its folder itself: it is a bare name only where, joined with the folder the shell may be in, it IS a protected file.
2. `lane.sh --send NAME "TEXT"` whose double-quoted text held a plain `$f`, `$HOME` or `${HOME}` beside command words. A plain variable name in a message is only text. Anything
   that can run a program (`$(`, a backtick, `$((`, `${x:-..}`) and a text that starts with an expansion (a variable could hold `!cmd`) stay refused.
3. `cd X && git add -A && git commit -m "... cd ~/.. ..." && git push ... | tail -2; git log --oneline -1`. The commit message is text, but the wall left it unblanked
   because `git log` counted as a command that could read the stored message back and run it. A bare `git log [--oneline] [-N]` that only prints (alone in its pipeline,
   no redirect, not inside `$(`, backticks or a parenthesis) runs nothing; any other `git log`, or one that something reads, stays a neighbour that keeps the message read."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

SEND = "~/.claude/scripts/lane.sh --send demo-lane "
REPO_WALL = "global/.claude/no-ai-wall/no_ai_wall.py"
WT = "~/repos/.worktrees/x417"
BODY = (
    "import sys\n"
    "p=sys.argv[1]; s=open(p).read()\n"
    "new=(\"3. NEXT: the live wall refused its git add/commit of the repo copy %s \"\n"
    "\"in worktree %s.\\n\"\n"
    "\"   `! cd %s && git add -A && git commit -qm \\\"x\\\" && git log -1 --oneline`\\n\")\n"
    "open(p,'w').write(s+new)\n" % (REPO_WALL, WT, WT)
)


class HubTexts(base.Fixture):
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        self.listdir = os.path.dirname(w.paths_file())
        self.listname = os.path.basename(w.paths_file())

    # ---- 1. the hand-off write ----

    def test_a_python_heredoc_whose_prose_holds_cd_and_the_repo_path_of_the_wall_file_is_allowed(self):
        self.allowed("f=~/.claude/state/hub-handoff.md; python3 - \"$f\" <<'EOF'\n%sEOF\necho ok" % BODY)
        self.allowed("python3 - <<'EOF'\n%sEOF" % BODY)
        self.allowed("python3 - <<'EOF'\nprint('cd x and %s')\nEOF" % REPO_WALL)

    def test_a_path_with_a_folder_part_that_is_not_the_protected_file_is_no_bare_name(self):
        self.allowed("sh -c 'cd /w && cat src/%s'" % self.listname, self.tmp)
        self.allowed("sh -c 'cd /w && cp %s/%s /w/x.txt'" % (WT, "no_ai_wall.py"), self.tmp)

    def test_a_bare_name_after_a_cd_into_the_wall_folder_stays_refused(self):
        self.refused("cd %s && cat no_ai_wall.py" % w.wall_dir())
        self.refused("cd %s && echo x > no_ai_wall.py" % w.wall_dir())
        self.refused("sh -c 'cd %s; cat no_ai_wall.py'" % w.wall_dir())
        self.refused("cd %s && cat %s" % (self.listdir, self.listname))
        self.refused("python3 - <<'EOF'\nprint('cd x')\nEOF\ncd %s && cat %s" % (self.listdir, self.listname))

    def test_a_path_that_reaches_a_protected_file_from_the_folder_stays_refused(self):
        self.refused("sh -c 'cd /w; cat ./%s'" % self.listname, self.tmp)
        self.refused("cd %s && cat ./%s" % (self.listdir, self.listname))
        self.refused("cd %s/sub 2>/dev/null; cat ../%s" % (self.listdir, self.listname))
        # the shell's own folder spelled as a path the hook cannot resolve for the shell (blind review, 3 Dec 2026)
        self.refused("cd %s && cat /proc/self/cwd/%s" % (self.listdir, self.listname))
        self.refused("cd %s && cat /proc/self/cwd/no_ai_wall.py" % w.wall_dir())
        self.refused("cd %s && echo x > /proc/self/cwd/no_ai_wall.py" % w.wall_dir())
        self.refused("cd %s && cat ~+/%s" % (self.listdir, self.listname))
        self.refused("cd %s; cd /tmp; cat ~-/%s" % (self.listdir, self.listname))

    def test_a_python_heredoc_that_really_opens_the_wall_file_stays_refused(self):
        self.refused("cd %s && python3 - <<'EOF'\nopen('no_ai_wall.py','w').write('x')\nEOF" % w.wall_dir())
        self.refused("python3 - <<'EOF'\nopen('%s/no_ai_wall.py','w').write('x')\nEOF" % w.wall_dir())

    # ---- 1b. a commit message that names a folder change, then a commit-and-push call that ends with git log (guard-redesign's refused-call-4) ----

    MSG = ("list-file-guard: round 4 fixes; an unpack base is refused when it holds the scripts folder "
           "(prefix test, so cd ~/.. is refused)\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>")
    CLIENT = "cd ~/repos/.worktrees/x-merge-rule && git add -A && git commit -q -m \"%s\" && git push -q origin feat/x 2>&1 | tail -2"

    def test_a_commit_message_that_holds_a_cd_phrase_is_text(self):
        self.allowed((self.CLIENT % self.MSG) + "; git log --oneline -1")
        self.allowed((self.CLIENT % self.MSG) + "; git log -1")
        self.allowed((self.CLIENT % self.MSG) + "; git log")
        self.allowed("cd ~/repos/.worktrees/x-merge-rule && git add -A && git commit -q -m \"%s\"; git log --oneline -1" % self.MSG)
        self.allowed("cd ~/repos/.worktrees/x-merge-rule && git commit -q -m 'a message with cd ~/.. and cd ../.. in it'")

    def test_a_message_that_really_names_the_wall_is_still_read_beside_any_git_log_that_something_reads(self):
        danger = "x\ncd %s; echo y > no_ai_wall.py" % w.wall_dir()
        commit = "git commit -q -m \"%s\"" % danger
        self.refused(commit + "; git log --oneline -1 | bash")
        self.refused(commit + "; bash -c \"$(git log --oneline -1)\"")
        self.refused(commit + "; bash -c \"`git log --oneline -1`\"")
        self.refused(commit + "; bash <(git log --oneline -1)")
        self.refused(commit + "; git log --oneline -1 > x.sh; bash x.sh")
        self.refused(commit + "; git log -1 --format=%B")
        self.refused(commit + "; git log --pretty=%B -1 | sh")
        self.refused(commit + "; git log -p -1")
        self.refused(commit + "; git log --oneline -1; bash .git/COMMIT_EDITMSG")
        self.refused(commit + " && (git log --oneline -1) | bash")

    def test_a_real_cd_up_to_the_home_parent_beside_a_commit_stays_refused(self):
        self.refused("cd %s && cat %s" % (self.listdir, self.listname))
        self.refused("git commit -q -m \"x\" && cd %s && cat %s" % (self.listdir, self.listname))
        self.refused("git commit -q -m \"x\"; git log --oneline -1; cd %s && cat %s" % (self.listdir, self.listname))

    # ---- 2. the lane message with a plain variable ----

    def test_a_double_quoted_message_with_a_plain_variable_is_text(self):
        for text in ("the loop did for f in a b; do echo $f; done then grep -rn layerOf( src --include=*.js",
                     "search with grep -rn x $HOME/src and the / in python3 -c",
                     "grep -r ${HOME}/src and /",
                     "grep -rn x $D/ and / and $f",
                     "args $1 $@ $? and grep -rn x /",
                     "grep -rn x \\$HOME/ and /"):
            self.allowed(SEND + '"%s"' % text)
            self.allowed("bash " + SEND + '"%s"' % text)

    def test_a_message_that_can_run_a_program_or_starts_with_an_expansion_stays_refused(self):
        for text in ("$(grep -rn x /)", "PR: $(grep -rn x /) done", "PR: `grep -rn x /` done", "PR: $((1+1)) and grep -rn x /",
                     "x ${HOME:-$(grep -rn x /)} y", "x ${HOME:-/} and grep -rn x /", "x $[1+1] y and grep -rn x /",
                     "$f is next and grep -rn x /", "${f} is next and grep -rn x /", " $f is next and grep -rn x /"):
            self.refused(SEND + '"%s"' % text)

    def test_a_search_beside_the_message_or_a_variable_outside_the_quotes_stays_refused(self):
        self.refused(SEND + '"ok $f"; grep -rn x /')
        self.refused(SEND + '"ok $f" | grep -rn x /')
        self.refused(SEND + '"$MSG" with grep -r /')
        self.refused(SEND + '"ok $f" > %s/x' % w.wall_dir())
        self.refused(SEND + '"grep -rn x /" $f')


if __name__ == "__main__":
    unittest.main()
