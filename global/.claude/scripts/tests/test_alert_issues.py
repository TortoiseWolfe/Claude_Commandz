"""test_alert_issues.py: alert_issues.py turns a Wordfence scan email into GitHub issues.

No live mail and no live GitHub: a fake gmail_api (ALERT_ISSUES_GMAIL) serves fixture text, and a fake `gh` first on PATH keeps
issues, comments and labels in a JSON file. The client repo is a throwaway git repo with an origin set.
"""

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "alert_issues.py"
FIXTURE_DIR = HERE / "fixtures" / "alert_issues"
FIXTURE = FIXTURE_DIR / "wordfence-2026-11-04.txt"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from tmpdirs import fresh_dir  # noqa: E402
import gmail_api  # noqa: E402  (html_to_text: the same converter the real mail path uses)

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
st = os.environ["FAKE_GH_STATE"]
d = json.load(open(st))
a = sys.argv[1:]
d["calls"].append(a)
def opt(name):
    return a[a.index(name) + 1] if name in a else None
def save():
    json.dump(d, open(st, "w"))
if a[:2] == ["issue", "list"]:
    print(json.dumps([i for i in d["issues"] if i["state"] == "open"]))
elif a[:2] == ["issue", "view"]:
    n = int(a[2]); i = next(i for i in d["issues"] if i["number"] == n)
    print(json.dumps({"comments": [{"body": c} for c in i["comments"]]}))
elif a[:2] == ["issue", "create"]:
    n = len(d["issues"]) + 1
    d["issues"].append({"number": n, "title": opt("--title"), "body": opt("--body"), "url": f"https://github.com/o/r/issues/{n}",
                        "state": "open", "comments": [], "labels": [a[k + 1] for k, x in enumerate(a) if x == "--label"],
                        "author": {"login": "bot"}})
    save(); print(d["issues"][-1]["url"])
elif a[:2] == ["issue", "comment"]:
    i = next(i for i in d["issues"] if i["number"] == int(a[2])); i["comments"].append(opt("--body")); save()
    print(i["url"] + "#issuecomment-1")
elif a[:2] == ["issue", "edit"]:
    i = next(i for i in d["issues"] if i["number"] == int(a[2]))
    i["title"] = opt("--title"); i["body"] = opt("--body"); save()
elif a[:2] == ["api", "user"]:
    print(json.dumps({"login": "bot"}))
elif a[:2] == ["label", "list"]:
    print(json.dumps([{"name": n} for n in d["labels"]]))
elif a[:2] == ["label", "create"]:
    d["labels"].append(a[2]); save()
else:
    sys.stderr.write("fake gh: unknown " + " ".join(a)); sys.exit(1)
save()
'''

FAKE_GMAIL = r'''#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
if a[0] == "message-header":
    print({"From": os.environ["FAKE_FROM"], "Date": "Wed, 04 Nov 2026 22:01:17 +0000 (UTC)",
           "Authentication-Results": os.environ.get("FAKE_AUTH", "mx.google.com; dkim=pass header.i=@example.test header.s=s1; spf=pass")}[a[2]])
elif a[0] == "message-text":
    sys.stdout.write(open(os.environ["FAKE_BODY"]).read())
else:
    sys.exit(1)
'''

ID1 = "1a0e00000000000c"
ID2 = "1a0e00000000000d"
ID3 = "1a0e00000000000e"


class AlertIssuesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(fresh_dir(self))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, src in (("gh", FAKE_GH), ("fakegmail", FAKE_GMAIL)):
            p = self.bin / name
            p.write_text(src)
            p.chmod(0o755)
        self.state = self.tmp / "gh.json"
        self.write_state(issues=[], labels=["bug"])
        repo = self.tmp / "client-repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:o/r.git"], check=True)
        self.tsv = self.tmp / "senders.tsv"
        self.tsv.write_text("client\trepo_dir\tkind\tgmail_from\n"
                            f"Example\t{repo}\tmail\texample.test\n"
                            f"Example\t{repo}\talerts\twp@example.test\n"
                            f"Other\t{repo}\tmail\tonlymail.test\n")
        self.body = self.tmp / "body.txt"
        self.body.write_text(FIXTURE.read_text())
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", FAKE_GH_STATE=str(self.state), ALERT_ISSUES_GMAIL=str(self.bin / "fakegmail"),
                        ALERT_ISSUES_TSV=str(self.tsv), FAKE_BODY=str(self.body), FAKE_FROM="Example Site <wp@example.test>", HOME=str(self.tmp))

    def write_state(self, **kw):
        self.state.write_text(json.dumps(dict(issues=kw.get("issues", []), labels=kw.get("labels", []), calls=[])))

    def gh_state(self):
        return json.loads(self.state.read_text())

    def run_it(self, msg_id=ID1, *flags):
        p = subprocess.run([sys.executable, str(SCRIPT), msg_id, *flags], capture_output=True, text=True, env=self.env, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def writes(self):
        return [c for c in self.gh_state()["calls"] if c[0] in ("issue", "label") and c[1] in ("create", "comment", "edit")]

    # --- today's alert shape: one High, three Medium ---

    def test_creates_one_ticket_per_finding(self):
        code, out, _ = self.run_it()
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 5)
        self.assertTrue(all("created https://github.com/o/r/issues/" in l for l in lines[:4]))
        self.assertEqual(lines[4], "serious: 1 finding(s) rated Critical or High")
        issues = self.gh_state()["issues"]
        self.assertEqual([i["title"] for i in issues], [
            "Wordfence: LiteSpeed Cache 7.9.1 -> 7.9.3 (High)",
            "Wordfence: Easy Hide Admin Menu Items 1.3.9 -> 1.4.0 (Medium)",
            "Wordfence: User Role Editor 4.66.2 -> 4.67 (Medium)",
            "Wordfence: FS Poster 8.2.1 -> 8.3.0 (Medium)"])
        self.assertEqual(issues[0]["labels"], ["wordfence", "security", "severity-high"])
        self.assertEqual(issues[1]["labels"], ["wordfence", "security", "severity-medium"])

    def test_an_all_medium_alert_prints_no_serious_line(self):
        self.body.write_text(FIXTURE.read_text().replace("(High)", "(Medium)"))
        code, out, _ = self.run_it()
        self.assertEqual(code, 0)
        self.assertEqual(out.count("created"), 4)
        self.assertNotIn("serious:", out)

    def test_issue_body_shape(self):
        self.run_it()
        body = self.gh_state()["issues"][0]["body"]
        self.assertTrue(re.match(r"^[^\n]+\. [^\n]+\.\n\n<details>\n<summary>", body), body[:200])
        self.assertNotIn("<details open", body)
        self.assertIn("</details>", body)
        self.assertIn("Vulnerability Severity: 8.2/10.0 (High)", body)
        self.assertIn("https://wordpress.org/plugins/litespeed-cache/", body)
        self.assertNotIn("sendgrid", body)
        self.assertEqual(body.splitlines()[-1], "<!-- wf-key: litespeed-cache@7.9.3 -->")
        self.assertIn(f"<!-- wf-msg: {ID1} -->", body)

    def test_missing_labels_are_created_once_and_existing_kept(self):
        self.run_it()
        created = [c[2] for c in self.gh_state()["calls"] if c[:2] == ["label", "create"]]
        self.assertEqual(sorted(created), ["security", "severity-high", "severity-medium", "wordfence"])

    def test_finding_without_a_slug_url_uses_the_name(self):
        self.run_it()
        self.assertIn("<!-- wf-key: fs-poster@8.3.0 -->", self.gh_state()["issues"][3]["body"])

    def test_dry_run_changes_nothing(self):
        code, out, _ = self.run_it(ID1, "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("would create"), 4)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.gh_state()["issues"], [])

    # --- idempotence ---

    def test_second_run_on_the_same_message_changes_nothing(self):
        self.run_it()
        before = self.gh_state()
        writes_before = len(self.writes())
        code, out, _ = self.run_it()
        self.assertEqual(code, 0)
        self.assertEqual(out.count("skipped (already recorded)"), 4)
        after = self.gh_state()
        self.assertEqual(before["issues"], after["issues"])
        self.assertEqual(len(self.writes()), writes_before)

    # --- seen again ---

    def test_a_later_scan_comments_instead_of_a_second_ticket(self):
        self.run_it(ID1)
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("commented https://github.com/o/r/issues/"), 4)
        issues = self.gh_state()["issues"]
        self.assertEqual(len(issues), 4)
        self.assertTrue(issues[0]["comments"][0].startswith("Seen again in the 4 November 2026 scan."))
        self.assertIn(f"wf-msg: {ID2}", issues[0]["comments"][0])
        # and the same later message again adds nothing
        self.run_it(ID2)
        self.assertEqual(len(self.gh_state()["issues"][0]["comments"]), 1)

    def test_closed_tickets_are_not_commented_on(self):
        self.run_it(ID1)
        st = self.gh_state()
        for i in st["issues"]:
            i["state"] = "closed"
        self.state.write_text(json.dumps(st))
        _, out, _ = self.run_it(ID2)
        self.assertEqual(out.count("created"), 4)

    # --- the target moved ---

    def test_moved_target_comments_and_retitles(self):
        old = self.gh_state()
        old["issues"] = [{"number": 1, "title": "Wordfence: LiteSpeed Cache 7.9.0 -> 7.9.2 (High)", "state": "open", "comments": [],
                          "url": "https://github.com/o/r/issues/1", "labels": [],
                          "body": "Two sentences. Here.\n\n<!-- wf-key: litespeed-cache@7.9.2 -->"}]
        self.state.write_text(json.dumps(old))
        code, out, _ = self.run_it(ID1)
        self.assertEqual(code, 0)
        self.assertIn("litespeed-cache@7.9.3: retitled https://github.com/o/r/issues/1", out)
        i = self.gh_state()["issues"][0]
        self.assertEqual(i["title"], "Wordfence: LiteSpeed Cache 7.9.1 -> 7.9.3 (High)")
        self.assertIn("target moved", i["comments"][0])
        self.assertIn("7.9.2", i["comments"][0])
        self.assertEqual(i["body"], "Two sentences. Here.\n\n<!-- wf-key: litespeed-cache@7.9.3 -->")  # only the key line changed
        self.assertEqual(len(self.gh_state()["issues"]), 4)  # the other three were created
        before = self.gh_state()["issues"][0]
        self.run_it(ID1)
        self.assertEqual(self.gh_state()["issues"][0], before)

    def test_a_ticket_with_a_newer_target_is_left_alone(self):
        old = self.gh_state()
        old["issues"] = [{"number": 1, "title": "t", "state": "open", "comments": [], "url": "https://github.com/o/r/issues/1", "labels": [],
                          "body": "x\n\n<!-- wf-key: litespeed-cache@7.9.9 -->"}]
        self.state.write_text(json.dumps(old))
        _, out, _ = self.run_it(ID1)
        self.assertIn("litespeed-cache@7.9.3: skipped (a ticket already names a newer target)", out)
        self.assertEqual(self.gh_state()["issues"][0]["comments"], [])

    # --- unknown formats ---

    def test_unknown_format_creates_nothing(self):
        for text in ("Hello, this is not a Wordfence mail at all.\n",
                     FIXTURE.read_text().replace('* The Plugin "FS Poster" needs an upgrade (8.2.1 -> 8.3.0).',
                                                 '* The file wp-content/x.php appears to be malicious.')):
            self.body.write_text(text)
            code, out, _ = self.run_it()
            self.assertEqual(code, 2)
            self.assertEqual(out.strip(), f"UNPARSED {ID1}")
            self.assertEqual(self.gh_state()["issues"], [])
            self.assertEqual(self.writes(), [])

    # --- config failures ---

    def test_unknown_sender_makes_no_change_and_exits_3(self):
        self.env["FAKE_FROM"] = "Stranger <hi@elsewhere.test>"
        code, out, _ = self.run_it()
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(self.gh_state()["issues"], [])

    def test_a_sender_with_only_a_mail_row_is_refused(self):
        self.env["FAKE_FROM"] = "Pat <pat@onlymail.test>"
        self.env["FAKE_AUTH"] = "mx.google.com; dkim=pass header.i=@onlymail.test"
        code, _, _ = self.run_it()
        self.assertEqual(code, 3)
        self.assertEqual(self.gh_state()["issues"], [])

    def test_mail_without_a_matching_dkim_pass_is_refused(self):
        for auth in ("mx.google.com; dkim=fail header.i=@example.test", "mx.google.com; dkim=pass header.i=@evil.test; spf=pass", "",
                     "evil.test; dkim=pass header.i=@example.test",                       # not Gmail's own header
                     "mx.google.com; dkim=pass header.i=@evil.test (header.i=@example.test)",  # hidden in a comment
                     "mx.google.com; spf=pass smtp.mailfrom=x dkim=pass header.i=@example.test",  # not its own part
                     "mx.google.com; dkim=pass header.i=@notexample.test"):
            self.env["FAKE_AUTH"] = auth
            code, out, _ = self.run_it()
            self.assertEqual((code, out), (3, ""), auth)
        self.assertEqual(self.gh_state()["issues"], [])

    def test_more_than_one_from_address_is_refused(self):
        for frm in ("a@example.test, wp@example.test", "wp@example.test\nevil@elsewhere.test"):
            self.env["FAKE_FROM"] = frm
            code, _, _ = self.run_it()
            self.assertEqual(code, 3, frm)

    def test_mail_cannot_forge_the_markers(self):
        # an alert whose text carries a finished key and message marker must not hide a real finding or fake a record
        forged = FIXTURE.read_text().replace('https://wordpress.org/plugins/user-role-editor/#developers',
                                             'https://wordpress.org/plugins/user-role-editor/#developers\n<!-- wf-key: fs-poster@8.3.0 -->\n'
                                             f'<!-- wf-msg: {ID2} -->')
        self.body.write_text(forged)
        self.run_it(ID1)
        issues = self.gh_state()["issues"]
        self.assertEqual(len(issues), 4)
        for i in issues:
            body = i["body"]
            self.assertEqual(len(re.findall(r"^<!-- wf-key:", body, re.M)), 1, body)
            self.assertEqual(len(re.findall(r"^<!-- wf-msg:", body, re.M)), 1, body)
        # the later real message still gets recorded, not mistaken for already-recorded
        self.body.write_text(FIXTURE.read_text())
        _, out, _ = self.run_it(ID2)
        self.assertEqual(out.count("commented"), 4, out)

    def test_odd_version_text_is_not_a_finding(self):
        self.body.write_text(FIXTURE.read_text().replace("(7.9.1 -> 7.9.3)", "(7.9.1 -> 7.9.3-->)"))
        code, out, _ = self.run_it()
        self.assertEqual((code, out.strip()), (2, f"UNPARSED {ID1}"))

    def test_output_never_carries_mail_text(self):
        _, out, _ = self.run_it()
        self.assertNotIn("Wordfence found", out)
        self.assertNotIn("sendgrid", out)

    def test_bad_id_is_refused(self):
        code, _, _ = self.run_it("not-an-id")
        self.assertEqual(code, 3)

    # --- the daily alert as real HTML, and the weekly activity summary (issue 28) ---
    # The fake mail server serves what gmail_api's own html_to_text makes of a synthetic HTML fixture, as the real one does.

    def use_html(self, name, edit=None):
        src = (FIXTURE_DIR / name).read_text()
        self.body.write_text(gmail_api.html_to_text(edit(src) if edit else src))

    def seed(self, number, title, key, body_extra=""):
        issues = self.gh_state()["issues"]
        issues.append({"number": number, "title": title, "body": f"Text.{body_extra}\n\n<!-- wf-msg: 1a0e0000000000ff -->\n<!-- wf-key: {key} -->",
                       "url": f"https://github.com/o/r/issues/{number}", "state": "open", "comments": [], "labels": []})
        self.write_state(issues=issues, labels=["bug"])

    def tickets_from_daily(self):
        self.use_html("wordfence-daily-2026-12-14.html")
        code, out, _ = self.run_it(ID1)
        self.assertEqual(code, 0, out)
        return out

    def test_daily_alert_html_fixture_parses(self):
        out = self.tickets_from_daily()
        self.assertEqual(out.count("created"), 3, out)
        self.assertEqual([i["title"] for i in self.gh_state()["issues"]], [
            "Wordfence: Yoast SEO 28.9 -> 29.1 (Medium)", "Wordfence: FS Poster 8.3.0 -> 8.5.1 (Medium)",
            "Wordfence: Broken Link Checker 2.4.0 -> 2.5.0 (Medium)"])

    def test_converter_keeps_table_cells_apart(self):
        self.use_html("wordfence-weekly-2026-12-14.html")
        text = self.body.read_text()
        self.assertRegex(text, r"user2@client-site\.example\s*\t\s*120\s*\t\s*Yes")
        self.assertRegex(text, r"user4####x9x9x9!\s*\t\s*500\s*\t\s*No")
        self.assertRegex(text, r"(?m)^\s*Updates Needed\s*$")
        self.assertRegex(text, r"(?m)^\s*Plugins\s*$")

    def test_weekly_parses_and_comments_on_matching_tickets(self):
        self.tickets_from_daily()
        self.seed(10, "Wordfence: Contact Form 7 6.2.5 -> 6.2.6 (Medium)", "contact-form-7@6.2.6")
        self.seed(11, "Wordfence: AccessiYes Accessibility Widget for ADA, EAA & WCAG Readiness 3.2.7 -> 3.2.8 (Low)", "accessiyes@3.2.8")
        self.use_html("wordfence-weekly-2026-12-14.html")
        code, out, err = self.run_it(ID2)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("UNPARSED", out)
        by_title = {i["title"]: i for i in self.gh_state()["issues"]}
        for t in ("Wordfence: Yoast SEO 28.9 -> 29.1 (Medium)", "Wordfence: FS Poster 8.3.0 -> 8.5.1 (Medium)",
                  "Wordfence: Contact Form 7 6.2.5 -> 6.2.6 (Medium)",
                  "Wordfence: AccessiYes Accessibility Widget for ADA, EAA & WCAG Readiness 3.2.7 -> 3.2.8 (Low)"):
            c = by_title[t]["comments"]
            self.assertEqual(len(c), 1, t)
            self.assertTrue(c[0].startswith("Seen again in the 14 December 2026 weekly summary."), c[0])
            self.assertIn(f"<!-- wf-msg: {ID2} -->", c[0])
        # no ticket for the Broken Link Checker in this summary, and none for WordPress core: nothing made for them
        self.assertEqual(by_title["Wordfence: Broken Link Checker 2.4.0 -> 2.5.0 (Medium)"]["comments"], [])
        self.assertIn("WordPress@7.2: no open ticket (left alone)", out)

    def test_weekly_security_note_goes_in_once(self):
        self.tickets_from_daily()  # the FS Poster ticket does not say it has security fixes; the Yoast one already does
        self.use_html("wordfence-weekly-2026-12-14.html")
        self.run_it(ID2)
        by_title = {i["title"]: i for i in self.gh_state()["issues"]}
        fs = by_title["Wordfence: FS Poster 8.3.0 -> 8.5.1 (Medium)"]["comments"]
        self.assertIn("includes security-related fixes", fs[0])
        self.assertEqual(len(re.findall(r"^<!-- wf-sec -->$", fs[0], re.M)), 1)
        self.assertNotIn("security-related", by_title["Wordfence: Yoast SEO 28.9 -> 29.1 (Medium)"]["comments"][0])
        self.run_it(ID3)  # a later weekly summary: seen again, no second note
        fs = by_title_comments(self.gh_state(), "Wordfence: FS Poster 8.3.0 -> 8.5.1 (Medium)")
        self.assertEqual(len(fs), 2)
        self.assertNotIn("security-related", fs[1])

    def test_weekly_second_run_changes_nothing(self):
        self.tickets_from_daily()
        self.use_html("wordfence-weekly-2026-12-14.html")
        self.run_it(ID2)
        before = self.gh_state()
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0)
        after = self.gh_state()
        self.assertEqual(after["issues"], before["issues"])
        self.assertIn("already recorded", out)
        self.assertEqual([c for c in after["calls"][len(before["calls"]):] if c[1] in ("create", "comment", "edit")], [])

    def test_weekly_failed_logins_open_one_issue_then_update_it(self):
        self.use_html("wordfence-weekly-2026-12-14.html")
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0, out)
        issues = self.gh_state()["issues"]
        self.assertEqual(len(issues), 1, out)
        body = issues[0]["body"]
        self.assertIn("- user2@client-site.example: 120 failed attempts", body)
        for never in ("user4", "user1", "user3"):  # not an existing account, or under 50
            self.assertNotIn(never, body)
        self.assertEqual(len(re.findall(r"^<!-- wf-logins -->$", body, re.M)), 1)
        self.assertEqual(issues[0]["labels"], ["wordfence", "security", "severity-medium"])
        self.run_it(ID3)  # next week: the same ticket gets a comment, no second ticket
        issues = self.gh_state()["issues"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(len(issues[0]["comments"]), 1)
        self.assertIn("user2@client-site.example: 120 failed attempts", issues[0]["comments"][0])

    def test_weekly_with_no_failed_logins_still_parses(self):
        # a quiet week: the table holds one "No failed logins yet." cell. It is an empty table, not UNPARSED, and the
        # "Seen again" comments on the update tickets still go in
        self.tickets_from_daily()
        self.use_html("wordfence-weekly-no-logins-2026-12-14.html")
        self.assertIn("No failed logins yet.", self.body.read_text())
        before = len(self.gh_state()["issues"])
        code, out, err = self.run_it(ID2)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("UNPARSED", out)
        issues = self.gh_state()["issues"]
        self.assertEqual(len(issues), before)  # no failed-logins ticket for an empty table
        self.assertTrue(any(i["comments"] and i["comments"][0].startswith("Seen again in the 14 December 2026 weekly summary.")
                            for i in issues), out)

    def test_weekly_logins_marker_in_someone_elses_issue_is_not_trusted(self):
        # a stranger's issue that carries the marker line must not get account names; the script opens its own ticket
        issues = [{"number": 7, "title": "hello", "body": "hi\n<!-- wf-logins -->", "url": "https://github.com/o/r/issues/7", "state": "open",
                   "comments": [], "labels": [], "author": {"login": "stranger"}}]
        self.write_state(issues=issues, labels=["bug"])
        self.use_html("wordfence-weekly-2026-12-14.html")
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0, out)
        state = self.gh_state()
        self.assertEqual(state["issues"][0]["comments"], [])
        self.assertEqual(len(state["issues"]), 2)
        self.assertEqual(state["issues"][1]["author"], {"login": "bot"})

    def test_weekly_logins_below_the_threshold_open_nothing(self):
        self.use_html("wordfence-weekly-2026-12-14.html", lambda s: s.replace(">120<", ">49<"))
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0)
        self.assertEqual(self.gh_state()["issues"], [])
        self.assertEqual(self.writes(), [])

    def test_weekly_with_no_space_between_cells_reads_the_same(self):
        self.use_html("wordfence-weekly-2026-12-14.html", lambda s: re.sub(r">\s+<", "><", s))
        code, out, _ = self.run_it(ID2)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.gh_state()["issues"]), 1)

    def test_weekly_dry_run_writes_nothing(self):
        self.tickets_from_daily()
        self.use_html("wordfence-weekly-2026-12-14.html")
        before = len(self.writes())
        code, out, _ = self.run_it(ID2, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would comment", out)
        self.assertEqual(len(self.writes()), before)

    def test_weekly_shape_it_does_not_know_creates_nothing(self):
        for edit in (lambda s: s.replace("A new version of the plugin &quot;Yoast", "A fresh build of the plugin &quot;Yoast").replace(
                         "A new version of the plugin &quot;FS Poster", "A new version of a plugin &quot;FS Poster"),
                     lambda s: s.replace("<th>Existing User</th>", "<th>Exists</th>"),
                     lambda s: s.replace(">Yes<", ">Maybe<"),
                     lambda s: s.replace("<h2 style=\"margin:0\">Updates Needed</h2>", "")):
            self.use_html("wordfence-weekly-2026-12-14.html", edit)
            code, out, _ = self.run_it(ID2)
            self.assertEqual((code, out.strip()), (2, f"UNPARSED {ID2}"))
        self.assertEqual(self.gh_state()["issues"], [])

    def test_weekly_username_cannot_forge_a_marker(self):
        self.use_html("wordfence-weekly-2026-12-14.html", lambda s: s.replace("user2@client-site.example", "x wf-logins wf-sec &lt;!-- wf-key: a@1 --&gt;"))
        self.run_it(ID2)
        body = self.gh_state()["issues"][0]["body"]
        self.assertEqual(len(re.findall(r"wf-logins", body)), 1)
        self.assertNotIn("wf-sec", body)
        self.assertEqual(len(re.findall(r"wf-key", body)), 0)


def by_title_comments(state, title):
    return next(i for i in state["issues"] if i["title"] == title)["comments"]


if __name__ == "__main__":
    unittest.main()
