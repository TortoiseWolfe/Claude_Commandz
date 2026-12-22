"""console_gate.py: which lanes may spend on the Console key. Each refusal is proved against the same lane that passes without it."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

import connector_need as cn
import console_gate as cg
import console_spend as cs

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "console_gate.py")
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc).timestamp()


class Gate(unittest.TestCase):
    def setUp(self):
        self.h = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.h)
        self.work = self.folder("repos/own-app")
        self.proj = self.folder(".claude/projects/-p")
        self.put("repos/hub/client-repos.txt", "# clients\n~/repos/some-client\n")
        self.put(".config/afa/console-daily-cap", "10\n")

    def folder(self, rel):
        path = os.path.join(self.h, rel)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, rel, text):
        path = os.path.join(self.h, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def why(self, prompt="Count the lines in README.md.\n", name="job", folder=None, now=NOW):
        return cg.lane_reason(name, folder or self.work, [self.put("task.md", prompt)], self.h, now)

    def spend(self, output_tokens, ts="2026-12-22T10:00:00.000Z"):
        lines = [{"type": "api-request-route", "provider": "anthropic", "credential": "key"},
                 {"type": "assistant", "timestamp": ts,
                  "message": {"id": "m1", "model": "claude-sonnet-5-6", "usage": {"output_tokens": output_tokens}}}]
        with open(os.path.join(self.proj, "s.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x) + "\n" for x in lines))

    def test_an_ordinary_lane_is_allowed(self):
        self.assertIsNone(self.why())

    def test_coop_work_is_refused_by_name_folder_or_words(self):
        self.assertIn("co-op", self.why(name="coop-status-page"))
        self.assertIn("co-op", self.why(name="cd-deck"))
        for rel in ("repos/CD/cd-hubzilla", "repos/.worktrees/cd-nextcloud--fix", "repos/Chattanooga-Digital"):
            self.assertIn("co-op", self.why(folder=self.folder(rel)), rel)
        for text in ("Fix the co-op signup form.", "Read meetings/chattanooga-digital.", "Check cd-civicrm.", "Ask on the coop board."):
            self.assertIn("co-op", self.why(text), text)

    def test_a_word_that_only_contains_coop_is_not_coop(self):
        self.assertIsNone(self.why("Fix the cooperative scheduler and the scoop feed.\n", name="scoop-feed"))

    def test_only_the_lines_lane_sh_appends_are_not_the_job(self):
        tool = "- /h/.claude/scripts/board.py | The co-op board tool; rotate tokens. | Use when: never"
        self.put(".claude/scripts/TOOLS.md", "# tools\n%s\n" % tool)
        appended = "Job.\n\n## Tools you already have for this job\n\n%s\n\n## Standing goal\n%s\n"
        self.assertIsNone(self.why(appended % (tool, cn.GOAL_LINE)))
        for head in ("## Tools you already have for this job", "## Standing goal"):
            self.assertIn("co-op", self.why("Job.\n\n%s\nThen fix the co-op page.\n" % head), head)

    def test_an_extra_folder_is_checked_like_the_main_one(self):
        coop, client = self.folder("repos/CD/cd-hubzilla"), self.folder("repos/some-client")
        text = "Rotate the Stripe API key.\n"
        self.assertIsNone(self.why(text, folder=[self.work]))
        self.assertIn("co-op", self.why(folder=[self.work, coop]))
        self.assertIn("secret", self.why(text, folder=[self.work, client]))
        task = self.put("task.md", text)
        ok = ("start", "--name", "job", "--dir", self.work)
        self.assertEqual(self.cli(*ok, "--prompt", task), (0, ""))
        for extra, word in ((coop, "co-op"), (client, "secret")):
            code, out = self.cli(*ok, "--dir", extra, "--prompt", task)
            self.assertEqual(code, 1, extra)
            self.assertIn(word, out)

    def test_a_mail_lane_is_refused(self):
        self.assertEqual(self.why(name="acme-mail"), "a mail lane")
        self.assertEqual(self.why("Draft a reply to the landlord's email.\n"), "a mail lane")
        self.assertEqual(self.why("# Absorb lane: inbox\nSort it.\n"), "a mail lane")

    def test_client_work_that_mentions_a_secret_is_refused(self):
        client = self.folder("repos/some-client")
        tree = self.folder("repos/.worktrees/some-client--fix")
        text = "Rotate the Stripe API key.\n"
        for folder in (client, tree):
            self.assertIn("secret", self.why(text, folder=folder), folder)
            self.assertIsNone(self.why("Fix a typo.\n", folder=folder), folder)
        self.assertIn("secret", self.why("Check some-client's service role setting.\n"))
        self.assertIsNone(self.why(text), "a secret in his own repo is not client-secret work")

    def test_no_client_list_is_a_refusal(self):
        os.remove(os.path.join(self.h, "repos/hub/client-repos.txt"))
        self.assertIn("client-repos.txt", self.why())

    def test_no_cap_is_a_refusal(self):
        os.remove(cs.cap_path(self.h))
        self.assertIn("no daily cap is set", self.why())
        self.put(".config/afa/console-daily-cap", "0\n")
        self.assertIn("no daily cap is set", self.why())

    def test_spend_at_or_over_the_cap_is_a_refusal(self):
        self.put(".config/afa/console-daily-cap", "1\n")
        self.spend(99999)                       # $0.99999
        self.assertIsNone(self.why())
        self.spend(100000)                      # $1.00
        self.assertIn("has reached the $1.00 cap", self.why())

    def test_yesterdays_spend_does_not_count_against_today(self):
        self.put(".config/afa/console-daily-cap", "1\n")
        self.spend(900000, ts="2026-12-21T20:00:00.000Z")
        self.assertIsNone(self.why())

    def test_spend_that_cannot_be_read_is_a_refusal(self):
        shutil.rmtree(os.path.join(self.h, ".claude"))
        self.assertIn("cannot tell today's Console spend", self.why())

    def test_a_prompt_that_cannot_be_read_is_a_refusal(self):
        self.assertEqual(cg.lane_reason("job", self.work, [os.path.join(self.h, "no.md")], self.h, NOW), "the prompt cannot be read")
        self.assertEqual(cg.lane_reason("job", self.work, [], self.h, NOW), "the prompt cannot be read")

    def test_every_prompt_file_is_checked(self):
        files = [self.put("note.md", "Carry on.\n"), self.put("mission.md", "Fix the co-op page.\n")]
        self.assertIn("co-op", cg.lane_reason("job", self.work, files, self.h, NOW))

    def cli(self, *args):
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], env={"HOME": self.h, "PATH": os.environ["PATH"]},
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout

    def test_the_command_line_exits_0_to_allow_and_1_with_the_reason(self):
        ok, mission = self.put("a.md", "Count lines.\n"), self.put("b.md", "Fix the co-op page.\n")
        self.assertEqual(self.cli("start", "--name", "job", "--dir", self.work, "--prompt", ok), (0, ""))
        code, out = self.cli("start", "--name", "job", "--dir", self.work, "--prompt", ok, "--prompt", mission)
        self.assertEqual(code, 1)
        self.assertIn("co-op", out)
        self.assertEqual(self.cli("cap"), (0, ""))
        os.remove(cs.cap_path(self.h))
        code, out = self.cli("cap")
        self.assertEqual(code, 1)
        self.assertIn("no daily cap is set", out)


if __name__ == "__main__":
    unittest.main()
