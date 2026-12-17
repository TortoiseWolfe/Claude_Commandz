"""The command rules of block-outbound.sh: a line that only searches or counts may name a mail program; every send is still refused.

Jonathan, 16 Dec 2026: "let the outbound guard skip the mail-word check for read-only lines (grep, rg, head, tail, wc). Every send stays
refused." Two layers are tested: read-only-search.py on its own (the decision), and the hook stand-in
(tests/fixtures/block-outbound.case.sh) run in a temporary HOME beside a copy of that script (the wiring), both ways.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent / "read-only-search.py"
FIXTURE = HERE / "fixtures" / "block-outbound.case.sh"

# Lines that only search or count: the hook may let them through even with a mail program's name in the pattern.
READ_ONLY = [
    "grep -rn sendmail global/",
    "grep -E 'sendmail|msmtp|swaks' notes.md",
    "grep -rnE '\\b(sendmail|mutt)\\b' ~/.claude/hooks 2>/dev/null | head -20",
    "rg mailx global/.claude",
    "rg -n 'gmail.googleapis.com' .",
    "egrep -c 'mutt|s-nail' file.txt",
    "fgrep sendmail file.txt | wc -l",
    "head -n 20 sendmail.log",
    "tail -n 5 msmtp.log 2>&1",
    "wc -l sendmail.conf",
    "grep -n swaks a.txt | tail -3 | head -1",
    'grep "api.resend.com" notes.md',
]

# Every one of these must stay refused: a sender, or a read-only command joined to one, or a way to run another program.
SENDS = [
    "sendmail -t < msg.txt",
    "mutt -s hi someone@example.org",
    "msmtp someone@example.org",
    "swaks --to someone@example.org",
    "echo hi | mailx -s hi someone@example.org",
    "curl -X POST https://api.resend.com/emails -d @body.json",
    "curl https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
    # a read-only command piped or chained into a sender
    "grep x notes.md | sendmail -t",
    "grep x notes.md | head | mutt someone@example.org",
    "grep x notes.md && sendmail -t",
    "grep x notes.md; sendmail -t",
    "grep x notes.md || sendmail -t",
    "grep x notes.md & sendmail -t",
    "grep sendmail notes.md | xargs sendmail",
    "grep -l x . | xargs msmtp",
    "grep -l x . | xargs -I{} mutt {}",
    "grep $(sendmail -t) notes.md",
    "grep `sendmail -t` notes.md",
    "grep \"$(sendmail -t)\" notes.md",
    "grep ${X:-$(sendmail)} notes.md",
    "grep x <(sendmail -t)",
    "grep x notes.md > out.txt; sendmail -t",
    "grep x notes.md\nsendmail -t",
    # a read-only name that is not the program run, or that runs one
    "rg --pre sendmail x .",
    "rg --pre=sendmail x .",
    "rg --hostname-bin=sendmail x .",
    # bash builds the option after the check: brace, glob and variable expansion in rg arguments (security review of PR 378)
    "rg {--pr,e=sendmail} x .",
    "rg {--pre=sendmail,x} .",
    "rg x --p?e=sendmail .",
    "rg x [-]-pre=sendmail",
    "rg 'foo.*sendmail' .",
    "/usr/bin/grep sendmail x",
    "FOO=1 grep sendmail x",
    "env grep sendmail x",
    "time grep sendmail x",
    "sudo grep sendmail x",
    "sendmail -t | grep x",
    "grep x | sendmail",
    # quoting tricks
    "grep $'x' ; sendmail -t",
    "grep 'x ; sendmail -t",
    "grep x 2>/dev/nullfoo; sendmail",
    "grep sendmail x > /tmp/f",
    "(grep sendmail x)",
]


# Not read-only for the checker, but with no mail word in them the hook's word checks (unchanged by this PR) let them through: only the
# checker's answer is tested for these.
NOT_SURE = ["rg x --pre*", "rg $OPT x .", "rg ~/x y", "rg x [a-z]*.md", "rg --p?e x ."]


def payload(cmd, tool="Bash"):
    return json.dumps({"tool_name": tool, "tool_input": {"command": cmd}})


class Checker(unittest.TestCase):
    def run_checker(self, cmd):
        return subprocess.run([sys.executable, str(CHECKER)], input=cmd, capture_output=True, text=True).returncode

    def test_read_only_lines_pass(self):
        for cmd in READ_ONLY:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_checker(cmd), 0)

    def test_sends_and_unsure_lines_do_not_pass(self):
        for cmd in SENDS + NOT_SURE:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_checker(cmd), 1)

    def test_empty_and_odd_input_do_not_pass(self):
        for cmd in ("", "   ", "|", "grep x |", "| grep x", "grep 'unbalanced"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_checker(cmd), 1)


class Hook(unittest.TestCase):
    """The stand-in hook run in a temporary HOME. With the checker beside it, read-only lines pass and sends are refused; without the
    checker (missing or crashing) the old word checks apply to every line, so a read-only search that names a mail program is refused
    again. The checker can only ever let more through when present and sure, never when absent."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        self.hooks = self.home / ".claude" / "hooks"
        self.hooks.mkdir(parents=True)
        shutil.copy(FIXTURE, self.hooks / "block-outbound.sh")
        shutil.copy(CHECKER, self.hooks / "read-only-search.py")

    def run_hook(self, cmd, tool="Bash"):
        env = {**os.environ, "HOME": str(self.home)}
        return subprocess.run(["bash", str(self.hooks / "block-outbound.sh")], input=payload(cmd, tool), capture_output=True, text=True, env=env)

    def test_read_only_lines_naming_a_mail_program_pass(self):
        for cmd in READ_ONLY:
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_send_is_still_refused(self):
        for cmd in SENDS:
            with self.subTest(cmd=cmd):
                r = self.run_hook(cmd)
                self.assertEqual(r.returncode, 2, f"passed: {cmd!r}")
                self.assertIn("BLOCKED", r.stderr)

    def test_ordinary_commands_still_pass(self):
        for cmd in ("ls -la", "git status", "python3 -m unittest", "gh pr view 1"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook(cmd).returncode, 0)

    def test_the_gmail_send_tools_are_still_refused(self):
        for tool in ("send_message", "reply", "forward"):
            with self.subTest(tool=tool):
                self.assertEqual(self.run_hook("grep x y", f"mcp__claude_ai_Gmail__{tool}").returncode, 2)

    def test_a_missing_checker_falls_back_to_the_word_checks(self):
        (self.hooks / "read-only-search.py").unlink()
        self.assertEqual(self.run_hook("grep -rn sendmail global/").returncode, 2)
        self.assertEqual(self.run_hook("grep -rn hello global/").returncode, 0)

    def test_a_crashing_checker_falls_back_to_the_word_checks(self):
        (self.hooks / "read-only-search.py").write_text("import nosuchmodule_xyz\n")
        self.assertEqual(self.run_hook("sendmail -t").returncode, 2)
        self.assertEqual(self.run_hook("grep -rn sendmail global/").returncode, 2)


if __name__ == "__main__":
    unittest.main()
