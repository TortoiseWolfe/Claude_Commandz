"""connector_need.py: a job that signs in to Gmail, Calendar or Drive is told apart from one that only mentions them."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import connector_need as cn
import tools_catalog

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "connector_need.py")

MENTIONS = [
    "Fix the typo and send no Gmail.",
    "Report in the file. Send nothing: no Gmail, no Discord.",
    "Never Gmail; ask in a board issue.",
    "Write the ask in a file in this folder (not a Gmail draft).",
    "Do not change Gmail settings yourself.",
    "Don't search Gmail for it.",
    "Google Drive is NOT available to you; do not wait on it.",
    "Do not read his calendar.",
    "Scope: pages, form, calendar, Nextcloud.",
    "How often does the web calendar refresh?",
    "No API does it and no browser you can drive does it.",
    "The account is someone@gmail.example.org on gmail.com; Message-ID <x@mail.gmail.example.org>.",
    "Gmail's forward keeps the original sender.",
    "The C: drive is filling up.",
    "Count how many prompts needed Gmail, Calendar or Drive.",
    "Do not sign in to Gmail.",
    "Never call mcp__claude_ai_Gmail__send_message.",
    "Use no Gmail for this.",
    "Do not read the Gmail thread until Monday.",
    "Do not use his calendar.",
    "Never go through Gmail.",
    "Nothing is in Google Drive for this.",
]

NEEDS = [
    "Read the Gmail thread about the invoice.",
    "Search Gmail for the receipt.",
    "Read each message in full (`get_thread`, plain text).",
    "Stage it with `gmail_api.py draft-create`.",
    "Upload the zip to Google Drive.",
    "Find the notes file on his Drive.",
    "Check his calendar for open slots.",
    "Save it as a Gmail draft.",
    "Use the Drive connector.",
    "# Absorb lane: the client",
    "Send nothing. Then read the Gmail thread.",
    "Do not send anything, read the Gmail thread.",
    "Never change Gmail settings, but search Gmail for the alert.",
    "Call mcp__claude_ai_Gmail__get_thread on the id.",
    "Use `mcp__claude_ai_Google_Drive__search_files` first.",
    "mcp__claude_ai_Google_Calendar__list_events has the date.",
    "Sign in to Gmail and pull the code.",
    "Signing into Google Drive is the first step.",
    "Log in to Gmail.",
    "Use Gmail to find the receipt.",
    "Using Google Calendar, pick a slot.",
    "Do not reply until you have read the Gmail thread.",
    "Do not start before you check his calendar.",
    "Don't answer unless you have searched Gmail.",
    "Do not reply without first reading the Gmail thread.",
    "Do NOT answer UNTIL you have read the Gmail thread.",
    "Go through Gmail and list unpaid invoices.",
    "Make a calendar event for Friday at 3.",
    "The contract is in Google Drive. Summarize it.",
    "Reschedule the calendar entry.",
    "Updating his calendar is the job.",
    "Getting the receipt out of Gmail.",
    "Don't forget to check Gmail for the reply.",
    "Never fail to search Gmail first.",
    "Don't make changes. Search Gmail for it.",
    "Do not make changes, then search Gmail for it.",
    "Never cancel the job but check his calendar.",
]


class Need(unittest.TestCase):
    def test_a_mention_is_not_a_need(self):
        for text in MENTIONS:
            self.assertIsNone(cn.need(text), text)

    def test_signing_in_is_a_need(self):
        for text in NEEDS:
            self.assertIsNotNone(cn.need(text), text)

    def appended_home(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        os.makedirs(os.path.join(home, ".claude", "scripts"))
        with open(os.path.join(home, ".claude", "scripts", "TOOLS.md"), "w", encoding="utf-8") as f:
            f.write("# tools\n- /h/.claude/scripts/gmail_api.py | Stage Gmail drafts. | Use when: read his calendar\n")
        return home

    def test_the_lines_lane_sh_appends_say_nothing_about_the_job(self):
        home = self.appended_home()
        text = ("Count lines.\n\n## Tools you already have for this job\n\n"
                "- /h/.claude/scripts/gmail_api.py | Stage Gmail drafts. | Use when: read his calendar\n"
                "- " + os.path.join(home, ".claude", "hooks", "secret-guard.py") + "\n\n" + cn.CLOSING + "\n\n## Standing goal\n" + cn.GOAL_LINE + "\n")
        self.assertIsNone(cn.need(cn.mission(text, home)))

    def test_a_job_written_under_one_of_those_headings_is_still_read(self):
        home = self.appended_home()
        for head in ("## Tools you already have for this job", "## Standing goal"):
            text = "Count lines.\n\n%s\nRead the Gmail thread.\n" % head
            self.assertIsNotNone(cn.need(cn.mission(text, home)), head)
        forged = "- /h/.claude/scripts/gmail_api.py | Read the Gmail thread.\n"
        self.assertIsNotNone(cn.need(cn.mission(forged, home)), "a tool line that is not in the catalog is part of the job")

    def test_the_fixed_lines_match_what_lane_sh_appends(self):
        here = os.path.dirname(SCRIPT)
        with open(os.path.join(here, "lane.sh"), encoding="utf-8") as f:
            sh = f.read().replace("'\"'\"'", "'")
        self.assertIn(cn.GOAL_HEADING + "\\n" + cn.GOAL_LINE + "\\n", sh)
        self.assertEqual(cn.CLOSING, tools_catalog.closing())
        self.assertEqual(cn.SAFETY, tuple(tools_catalog.SAFETY))

    def test_the_command_says_off_or_on_with_the_words(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "p.md")
        for text, want in (("Send no Gmail.\n", "off"), ("Read the Gmail thread.\n", "on\tRead the Gmail")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            r = subprocess.run([sys.executable, "-I", SCRIPT, path], capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, want), text)

    def test_a_prompt_that_cannot_be_read_counts_as_a_need(self):
        r = subprocess.run([sys.executable, "-I", SCRIPT, "/nonexistent/p.md"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split("\t")[0], "on")


if __name__ == "__main__":
    unittest.main()
