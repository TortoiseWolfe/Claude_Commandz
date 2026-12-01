"""Hub case 3 (1 Dec 2026, lane rule-g): `cat > NOTE <<'EOF' ... EOF` writes its body to a file; the body is data, not commands. Fake folders only.

The hub wrote a note into a lane folder with a quoted-tag heredoc whose body quoted two refused grep commands, then appended one line to an inbox file with echo. The wall read the
body lines as commands and refused the note. Now a `cat > FILE <<'TAG'` heredoc (a quoted plain tag, first in its statement, nothing odd before it) has its body read as data
when nothing in the command can run that file: FILE is named once, and every other statement starts with a program that only prints, searches or moves around (echo, cat,
grep, ls, cd ...). A write to FILE itself, a later `bash FILE`, an unquoted tag, a header with a pipe after it and anything else leave the body read as before."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class FileHeredocIsData(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        self.lane = os.path.join(self.home, "lane")
        os.makedirs(self.lane)
        self.wallfile = os.path.join(self.home, ".claude", "no-ai-wall", "no_ai_wall.py")
        os.makedirs(os.path.dirname(self.wallfile))
        self.up = self.tmp
        self.body = ("1. Refused: a search.\n   grep -rh -o -E '(W8|BB) *(=|is) *`?%s[^ `]+' $B/*.md\n2. Refused: another.\n   grep -rh 'x' %s/wall/clientA\n   echo x > %s\n"
                     % (self.up, self.tmp, self.wallfile))
        self.inbox = os.path.join(self.lane, "inbox.md")

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.lane}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        self.assertIsNotNone(self.run_bash(command), "wrongly allowed: %r" % command)

    def note(self, tag="EOF", file=None, op=">"):
        return "cat %s %s <<'%s'\n%s%s\n" % (op, file or os.path.join(self.lane, "note.md"), tag, self.body, tag)

    def test_case_3_a_note_with_refused_commands_in_its_body_is_data(self):
        self.allowed(self.note() + "echo \"- note written\" >> %s\n" % self.inbox)
        self.allowed(self.note())
        self.allowed(self.note(op=">>"))
        self.allowed("cd %s && " % self.lane + self.note("NOTE_END"))

    def test_the_file_the_heredoc_writes_is_still_judged(self):
        self.refused("cat > %s <<'EOF'\nhi\nEOF\n" % self.wallfile)
        self.refused(self.note(file=self.wallfile))

    def test_a_file_that_the_command_can_run_keeps_the_body_read(self):
        f = os.path.join(self.lane, "x.sh")
        self.refused(self.note(file=f) + "bash %s\n" % f)
        self.refused(self.note(file=f) + ". %s\n" % f)
        self.refused(self.note(file=f) + "source %s\n" % f)
        self.refused(self.note(file=f) + "chmod +x %s; %s\n" % (f, f))
        self.refused(self.note(file=f) + "python3 -I %s\n" % f)
        self.refused(self.note(file=f) + "echo x | sh\n")
        self.refused(self.note(file=f) + "xargs -a %s sh -c x\n" % f)

    def test_an_unquoted_tag_or_a_pipe_after_the_header_keeps_the_body_read(self):
        self.refused("cat > %s/n.md <<EOF\n%sEOF\n" % (self.lane, self.body))
        self.refused("cat > %s/n.md <<\"EOF\"\n%sEOF\n" % (self.lane, self.body))
        self.refused("cat <<'EOF' | bash\n%sEOF\n" % self.body)
        self.refused("cat > %s/n.md <<'EOF' | bash\n%sEOF\n" % (self.lane, self.body))
        self.refused("cat > %s/n.md <<'EOF'; bash\n%sEOF\n" % (self.lane, self.body))

    def test_a_header_behind_a_comment_or_an_open_quote_is_no_heredoc(self):
        self.refused("true # ;cat > %s/n.md <<'EOF'\n%sEOF\n" % (self.lane, self.body))
        self.refused("echo 'a\n;cat > %s/n.md <<'EOF'\n%sEOF\n" % (self.lane, self.body))
        self.refused("cat <<'A'\nA\ncat > %s/n.md <<'EOF'\n%sEOF\n" % (self.lane, self.body))

    def test_review_only_a_note_file_and_a_real_quote_scan(self):
        # a file that is not a note (.sh, .py, no extension) may be run later: its body keeps being read as commands
        for name in ("run.sh", "tool.py", "Makefile", ".bashrc"):
            self.refused(self.note(file=os.path.join(self.lane, name)))
        # a ' inside "..." leaves bash in a string that an even quote count calls closed
        self.refused("echo \"'\"'\n" + self.note())
        self.allowed("echo \"it's\"; " + self.note())

    def test_the_tag_must_close_the_body_exactly(self):
        # bash ends the body at a line that is exactly the tag: an indented or longer line does not, so it is still body (data) up to the real end
        self.allowed("cat > %s/n.md <<'EOF'\nhi\n EOF\n%sEOF\n" % (self.lane, self.body))
        self.allowed("cat > %s/n.md <<'EOF'\nhi\nEOFX\n%sEOF\n" % (self.lane, self.body))
        # the lines after the real end are commands
        self.refused("cat > %s/n.md <<'EOF'\nhi\nEOF\n%s" % (self.lane, self.body))

    def test_the_fold_changes_only_a_file_heredoc_body(self):
        cmd = self.note()
        folded = w._fold_message_heredocs(cmd)
        self.assertNotIn("grep", folded)
        self.assertIn("cat > %s <<'EOF'" % os.path.join(self.lane, "note.md"), folded)
        for odd in ("echo hi", "cat <<'EOF'\nx\nEOF\n", "cat > f <<EOF\nx\nEOF\n", self.note() + "bash %s\n" % os.path.join(self.lane, "note.md")):
            self.assertEqual(w._fold_message_heredocs(odd), odd)


if __name__ == "__main__":
    unittest.main()
