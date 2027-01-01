"""client_mail_today.py and the digest's trim order (30 Dec 2026). Invented clients, a stand-in for gmail_api.py, no network."""
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import client_mail_today as cm  # noqa: E402
import hub_digest as hd  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

NOW = datetime(2026, 10, 16, 21, 0)

TSV = ("client\trepo_dir\tkind\tgmail_from\n"
       "Example Co-op\tco-op\tmail\tchair@coop.example\n"
       "Example Co-op\tco-op\tmail\t@members.example\n"
       "Example Bakery\tbakery\tmail\towner@bakery.example\n"
       "Example Bakery\tbakery\talerts\talerts@host.example\n"
       "Quiet Client\tquiet\tmail\tsomeone@quiet.example\n"
       "Bad Row\tbad\tmail\ta@b.example OR from:x\n")

FAKE = '''#!%s
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(args) + "\\n")
if os.environ.get("FAKE_FAIL") == args[0]:
    sys.exit(3)
if args[0] == "drafts-list":
    print("r1\\tt1\\tThe Chair <chair@coop.example>\\tAgenda for Monday")
    print("r2\\tt2\\tsomebody@else.example\\tNot a client draft")
    print("r3\\tt3\\tx@list.members.example, y@else.example\\tDues ## reminder")
elif "owner@bakery.example" in args[1]:
    print("MSG a1 | me@studio.example | Me <me@studio.example> | Invoice | with a bar | Fri, 16 Oct 2026 15:05:00 +0000 | SENT | t9")
''' % sys.executable


def clean(text, width):
    return hd.plain_title(text, width)


class ClientMailToday(unittest.TestCase):
    def setUp(self):
        d = Path(fresh_dir(self))
        self.tsv = d / "client-senders.tsv"
        self.tsv.write_text(TSV)
        self.log = d / "calls.log"
        fake = d / "fake_gmail"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        p = mock.patch.dict(os.environ, {"HUB_DIGEST_GMAIL": str(fake), "FAKE_LOG": str(self.log)})
        p.start()
        self.addCleanup(p.stop)

    def test_patterns_are_mail_rows_only_and_unsafe_ones_are_dropped(self):
        self.assertEqual(cm.client_patterns(self.tsv),
                         {"Example Co-op": ["chair@coop.example", "members.example"],
                          "Example Bakery": ["owner@bakery.example"], "Quiet Client": ["someone@quiet.example"]})

    def test_sent_and_waiting_drafts_per_client_subjects_only(self):
        out = cm.lines(NOW, clean, path=self.tsv)
        self.assertEqual(out[0], "- Example Co-op: none sent today, 2 drafts waiting")  # nothing sent: the count alone
        self.assertEqual(out[1], "- Example Bakery: 1 sent today")
        self.assertRegex(out[2], r'^  - sent \d{1,2}:05 [AP]M "Invoice \| with a bar"$')
        self.assertEqual(len(out), 3)
        page = "\n".join(out)
        self.assertNotIn("Quiet Client", page)
        self.assertNotIn("Not a client draft", page)
        self.assertNotIn("@", page)

    def test_the_sent_query_asks_for_today_in_sent_to_and_cc(self):
        cm.lines(NOW, clean, path=self.tsv)
        since = int(datetime(2026, 10, 16).timestamp())
        self.assertIn(f"in:sent after:{since} {{to:owner@bakery.example cc:owner@bakery.example}}", self.log.read_text())

    def test_a_failed_read_says_not_read_and_never_nothing_sent(self):
        with mock.patch.dict(os.environ, {"FAKE_FAIL": "messages-list"}):
            out = cm.lines(NOW, clean, path=self.tsv)
        self.assertEqual(len([l for l in out if "Sent NOT READ (gmail_api.py exit 3)" in l]), 3)
        self.assertIn('  - draft waiting "Agenda for Monday"', out)  # Sent unread: the waiting drafts are still named
        self.assertNotIn("nothing sent", "\n".join(out))
        with mock.patch.dict(os.environ, {"FAKE_FAIL": "drafts-list"}):
            out = cm.lines(NOW, clean, path=self.tsv)
        self.assertTrue(out[0].startswith("- Drafts NOT READ"))

    def test_no_client_list_says_not_read(self):
        self.assertIn("NOT READ", cm.lines(NOW, clean, path=self.tsv.parent / "gone.tsv")[0])


class ActSectionsFirst(unittest.TestCase):
    def secs(self):
        return [
            ("Deadlines (x)", ["- DAY BEFORE d%d: %s" % (i, "name and next step " * 7) for i in range(6)]
             + ["- 7 DAYS later%d: %s" % (i, "name and next step " * 7) for i in range(20)]),
            (cm.TITLE, ["- Example Co-op: 2 sent today"] + ['  - sent 4:0%d PM "Subject %d"' % (i, i) for i in range(2)]),
            ("Green PRs waiting for a merge (x)", ["- repo #%d a title | 3 h open | merge command %s" % (i, "c" * 80) for i in range(7)]),
            (hd.HUB_JOB_TITLE, ["- job %d %s" % (i, "j" * 130) for i in range(6)]),
            ("Co-op cards (x)", ["moving   b2/%d %s" % (i, "word " * 30) for i in range(25)]),
            ("Lanes running", ["- lane-%d: working, %s" % (i, "detail " * 30) for i in range(70)]),
        ]

    def body(self, page, title):
        return page.split("## " + title, 1)[1].split("\n\n", 1)[0].split("\n")[1:]

    def test_menus_are_cut_before_the_sections_the_hub_acts_on(self):
        secs = self.secs()
        page = hd.render(secs, NOW, "NX-01", hd.CAP_DEFAULT)
        self.assertLessEqual(len(page.encode()), hd.CAP_DEFAULT)
        for title, lines in secs[:4]:  # deadlines included: not a character lost while a menu still has lines to give
            self.assertEqual(self.body(page, title), lines, title)
        self.assertLess(len(self.body(page, "Lanes running")), 70)

    def test_menus_reach_their_floor_then_far_deadlines_narrow_before_near_ones(self):
        secs = self.secs()
        page = hd.render(secs, NOW, "NX-01", 7600)
        self.assertLessEqual(len(page.encode()), 7600)
        for title, lines in secs[1:4]:
            self.assertEqual(self.body(page, title), lines, title)
        self.assertLess(len([l for l in self.body(page, "Lanes running") if l.startswith("- lane-")]), 20)
        self.assertLess(len([l for l in self.body(page, "Co-op cards (x)") if l.startswith("moving")]), 20)
        near = [l for l in self.body(page, "Deadlines (x)") if l.startswith("- DAY BEFORE")]
        self.assertEqual(len(near), 6)
        self.assertTrue(all(len(l) > 130 for l in near), near)

    def test_green_pr_rows_give_way_before_a_near_deadline_is_folded(self):
        page = hd.render(self.secs(), NOW, "NX-01", 3300)
        self.assertLessEqual(len(page.encode()), 3300)
        self.assertEqual(len([l for l in self.body(page, "Deadlines (x)") if l.startswith("- DAY BEFORE")]), 6)
        self.assertLess(len([l for l in self.body(page, "Green PRs waiting for a merge (x)") if l.startswith("- repo")]), 7)
        self.assertIn("job 5", page)

    def test_act_sections_are_cut_only_when_nothing_else_is_left(self):
        page = hd.render(self.secs(), NOW, "NX-01", 1500)
        self.assertLessEqual(len(page.encode()), 1500)
        self.assertIn("job 0", page)


if __name__ == "__main__":
    unittest.main()
