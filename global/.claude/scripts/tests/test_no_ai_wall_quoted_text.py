"""Quoted message text is data to the no-AI wall (30 Nov 2026). Fake folders only; every name here is made up.

Three false refusals of one family, none of which touched the no-AI list, the wall's folder or a settings file:
  1. A commit message that ends with `Co-Authored-By: Name <noreply@example.com>`: the `>` that closes the address was read as an output
     redirect to an empty target, and an earlier `cd $W` (a folder the text cannot work out) made the wall fail closed.
  2. A note sent to a lane (`lane.sh --send LANE "text"`) whose text held a `>`.
  3. A note sent to a lane whose text said, in words, to copy a merged file into the wall's folder: read as a change to that folder, though
     nothing was being copied.
The fix reads the message text of `git commit -m`, `gh issue|pr create ... --body` and `lane.sh --send LANE TEXT` as data. The second half
proves everything real is still refused: a real redirect (also after a `cd` the text cannot resolve), a real cp, mv, rm, tee or sed -i into
the wall's folder, a path in quotes by itself, an interpreter or a shell given the text as code, and a git alias that runs a program."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

SIGNOFF = "Co-Authored-By: Claude Sonnet 5.5 <noreply@example.com>"


class QuotedMessageText(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:  # the wall's own files exist on a real machine; the fake home needs them for the protected-file check
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        os.makedirs(os.path.join(self.home, ".claude", "scripts"), exist_ok=True)
        self.work = self.p("work")

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.work}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    # ---- the three refusals of 30 Nov: allowed ----

    def test_a_commit_message_with_an_address_in_angle_brackets_after_an_unresolved_cd(self):
        self.allowed('cd $W && git add a.py && git commit -q -m "fix the thing\n\n%s"' % SIGNOFF)
        self.allowed('cd $W\ngit add a.py\ngit commit -q -m "fix the thing\n\n%s"\ngit push -q origin x' % SIGNOFF)
        self.allowed('cd "$W" && git commit -q -m "a > b"')

    def test_a_note_to_a_lane_with_a_greater_than_sign(self):
        for launch in ("bash ~/.claude/scripts/lane.sh", "~/.claude/scripts/lane.sh", "bash $HOME/.claude/scripts/lane.sh",
                       "sh ${HOME}/.claude/scripts/lane.sh"):
            self.allowed('cd $W && %s --send demo-lane "the count went 3 -> 4, so a > b holds"' % launch)
            self.allowed('%s --send demo-lane "the count went 3 -> 4, so a > b holds"' % launch)

    def test_a_note_to_a_lane_that_says_to_copy_a_file_into_the_walls_folder(self):
        text = ("Install the merged files: copy global/.claude/no-ai-wall/no_ai_wall.py into ~/.claude/no-ai-wall/no_ai_wall.py "
                "and ~/.claude/no-ai-wall/no_ai_wall.sh, then run the tests.")
        self.allowed('bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)
        self.allowed("~/.claude/scripts/lane.sh --send demo-lane '%s'" % text)
        self.allowed('cd $W && bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)

    # ---- the same family: other message carriers ----

    def test_git_messages_with_text_that_looks_like_shell(self):
        self.allowed('git commit -m "a > b; cp x ~/.claude/no-ai-wall/y"')
        self.allowed("git -C /tmp/x commit -m 'a > b'")
        self.allowed('git commit -qam "a > b"')
        self.allowed('git commit --message="a > b"')
        self.allowed('git commit -m"a > b"')
        self.allowed('git tag -a v1 -m "release > notes ~/.claude/no-ai-wall/x"')
        self.allowed('cd $W && git commit -m "first line > x" -m "second > y"')

    def test_gh_text_with_text_that_looks_like_shell(self):
        self.allowed('gh pr create --title "a > b" --body "copy it into ~/.claude/no-ai-wall/ later; x > y"')
        self.allowed("gh issue comment 5 --body 'a > b'")
        self.allowed('cd $W && gh pr comment 7 -b "a > b"')

    def test_the_cases_that_were_already_data(self):
        self.allowed('echo "a > b"')
        self.allowed("cat > note.md <<'EOF'\nit's a > b and it's fine\nEOF")
        self.allowed('cat > note.md <<"EOF"\nit\'s a > b\nEOF')
        self.allowed("grep -E 'a|=>|b' file.txt")

    # ---- real redirects and writes are still refused ----

    def test_a_real_redirect_is_refused_also_after_an_unresolved_cd(self):
        self.refused("cd $W && echo hi > a.txt")
        self.refused('cd $W && git commit -m "x" > out.txt')
        self.refused('cd $W && git commit -m "x" 2> out.txt')
        self.refused('cd $W && bash ~/.claude/scripts/lane.sh --send demo-lane "x" > out.txt')
        self.refused('cd $W && git commit -m a>b')
        self.refused("echo hi > ~/.claude/no-ai-wall/x")
        self.refused("echo hi >> ~/.claude/settings.json")
        self.refused('git commit -m "x" > ~/.claude/no-ai-wall/x')

    def test_a_real_cp_mv_tee_rm_sed_into_the_walls_folder_is_refused(self):
        for cmd in ("cp a ~/.claude/no-ai-wall/x", "mv a ~/.claude/no-ai-wall/x", "echo x | tee ~/.claude/no-ai-wall/x",
                    "rm ~/.claude/no-ai-wall/no_ai_wall.py", "sed -i s/a/b/ ~/.claude/no-ai-wall/no_ai_wall.py",
                    'cp a "$HOME/.claude/no-ai-wall/x"', 'cp "a b" "~/.claude/no-ai-wall/x"', "touch ~/.claude/settings.json"):
            self.refused(cmd)
            self.refused("cd $W && " + cmd)

    def test_a_message_command_does_not_excuse_the_rest_of_the_line(self):
        self.refused('git commit -m "x"; cp a ~/.claude/no-ai-wall/x')
        self.refused('git commit -m "x" && echo hi > ~/.claude/no-ai-wall/x')
        self.refused('cd $W && git commit -m "x" && echo hi > a.txt')
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "x"; rm ~/.claude/no-ai-wall/no_ai_wall.py')

    def test_a_shell_or_interpreter_given_the_text_as_code_is_refused(self):
        self.refused('bash -c "echo x > ~/.claude/no-ai-wall/f"')
        self.refused('sh -c "cp a ~/.claude/no-ai-wall/f"')
        self.refused("python3 -c \"open('%s','w')\"" % os.path.join(w.wall_dir(), "f"))
        self.refused('cd $W && bash -c "echo x > a.txt"')
        self.refused('echo "cp a ~/.claude/no-ai-wall/no_ai_wall.py" | bash')  # a named wall file in the text: refused as before (a made-up file name in the folder is not: a gap that is older than this change)

    def test_a_program_that_only_looks_like_a_message_carrier_is_refused(self):
        self.refused('/tmp/lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash -x ~/.claude/scripts/lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash ~/.claude/scripts/lane.sh "cp a ~/.claude/no-ai-wall/no_ai_wall.py" --send demo-lane')
        self.refused('git log --format="%s > ~/.claude/no-ai-wall/f"')
        self.refused('git -c alias.x="!cp a ~/.claude/no-ai-wall/no_ai_wall.py" commit -m "x"')
        self.refused('git commit -m "x" --template "~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('gh api repos/x/y --jq "a > ~/.claude/no-ai-wall/f"')
        self.refused('git commit -m "$(cp a ~/.claude/no-ai-wall/no_ai_wall.py)"')
        self.refused('git commit -m "`cp a ~/.claude/no-ai-wall/no_ai_wall.py`"')
        self.refused('cd $W && git commit -m $MSG > a.txt')
        self.refused('NAME=x git commit -m "a" > ~/.claude/no-ai-wall/f')

    def test_a_path_in_quotes_by_itself_is_still_a_path(self):
        self.refused('git add "~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('cat > "~/.claude/no-ai-wall/x" <<\'EOF\'\nhello\nEOF')


if __name__ == "__main__":
    unittest.main()
