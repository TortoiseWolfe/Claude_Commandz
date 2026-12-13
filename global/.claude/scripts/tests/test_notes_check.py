"""test_notes_check.py: unit tests for notes_check.py.

Stdlib only, no network: replaces gmail_api's API calls with a fake.
"""

import base64
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))

import gmail_api as g  # noqa: E402
import notes_check as nc  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402


class FakeNotesGmail:
    def __init__(self):
        self.drafts_by_query = {}
        self.messages_by_query = {}
        self.messages = {}
        self.draft_details = {}
        self.calls = []
        self.error_to_raise = None

    def __call__(self, method, path, params=None, body=None):
        params = params or {}
        self.calls.append((method, path, params))
        if self.error_to_raise:
            raise self.error_to_raise
        if method == "GET" and path == "/drafts":
            q = params.get("q", "")
            pages = self.drafts_by_query.get(q)
            if isinstance(pages, list) and pages and isinstance(pages[0], dict) and "items" in pages[0]:
                token = params.get("pageToken", "0")
                idx = int(token)
                page = pages[idx]
                res = {"drafts": page.get("items", [])}
                if idx + 1 < len(pages):
                    res["nextPageToken"] = str(idx + 1)
                return res
            return {"drafts": list(self.drafts_by_query.get(q, []))}
        if method == "GET" and path == "/messages":
            q = params.get("q", "")
            pages = self.messages_by_query.get(q)
            if isinstance(pages, list) and pages and isinstance(pages[0], dict) and "items" in pages[0]:
                token = params.get("pageToken", "0")
                idx = int(token)
                page = pages[idx]
                res = {"messages": page.get("items", [])}
                if idx + 1 < len(pages):
                    res["nextPageToken"] = str(idx + 1)
                return res
            return {"messages": list(self.messages_by_query.get(q, []))}
        if method == "GET" and path.startswith("/drafts/"):
            did = path.split("/")[-1]
            if did in self.draft_details:
                return self.draft_details[did]
            return {"id": did, "message": {"id": f"msg-for-{did}"}}
        if method == "GET" and path.startswith("/messages/"):
            mid = path.split("/")[-1]
            if mid in self.messages:
                return self.messages[mid]
            raise g.GmailError(f"fake: message {mid} not found")
        raise g.GmailError(f"fake: unhandled {method} {path}")


class TestNotesCheck(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(fresh_dir(self))
        self.processed_file = self.test_dir / "agent-notes-processed.txt"
        self.log_file = self.test_dir / "notes-check.log"
        self.fake = FakeNotesGmail()
        patcher = mock.patch.object(g, "api", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_message_detail(self, mid, from_hdr="Hatch <hatch@example.com>",
                           subject="MUSE>CC Test", date_hdr="Sun, 25 Oct 2026 12:00:00 -0400",
                           label_ids=None):
        self.fake.messages[mid] = {
            "id": mid,
            "labelIds": list(label_ids or ["DRAFT"]),
            "payload": {
                "headers": [
                    {"name": "From", "value": from_hdr},
                    {"name": "Subject", "value": subject},
                    {"name": "Date", "value": date_hdr},
                ]
            },
        }

    def run_check(self):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = nc.main(["--processed", str(self.processed_file), "--log", str(self.log_file)])
        return code, out.getvalue(), err.getvalue()

    def make_command(self, name, source):
        bindir = self.test_dir / "bin"
        bindir.mkdir(exist_ok=True)
        command = bindir / name
        command.write_text("#!/usr/bin/env python3\n" + source, encoding="utf-8")
        command.chmod(0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(bindir) + os.pathsep + old_path
        self.addCleanup(lambda: os.environ.__setitem__("PATH", old_path))
        return command

    def test_published_record_reads_origin_main_and_fetches_once(self):
        root = self.test_dir / "repos"
        local = root / "hub/tower/peer-notes-processed.txt"
        local.parent.mkdir(parents=True)
        local.write_text("r-local\n", encoding="utf-8")
        calls = self.test_dir / "git-calls.jsonl"
        self.make_command("git", """
import json, os, sys
with open(os.environ["GIT_CALLS"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[3:5] == ["fetch", "-q"]:
    raise SystemExit(0)
if sys.argv[3:5] == ["show", "origin/main:hub/tower/peer-notes-processed.txt"]:
    sys.stdout.write("r-main\\n0123456789abcdef\\n")
    raise SystemExit(0)
raise SystemExit(2)
""")
        old_calls = os.environ.get("GIT_CALLS")
        os.environ["GIT_CALLS"] = str(calls)
        self.addCleanup(lambda: os.environ.pop("GIT_CALLS", None) if old_calls is None
                        else os.environ.__setitem__("GIT_CALLS", old_calls))
        with mock.patch.object(nc, "READER_RECORD_REPO", str(root)):
            records, sources = nc.load_records({"NCC-74656": str(local)})
        self.assertEqual(records, {"NCC-74656": {"r-main", "0123456789abcdef"}})
        self.assertEqual(sources, {"NCC-74656": "origin/main"})
        commands = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sum("fetch" in call for call in commands), 1)

    def test_reader_record_falls_back_to_local_and_status_names_source_and_count(self):
        root = self.test_dir / "repos"
        local = root / "hub/tower/peer-notes-processed.txt"
        local.parent.mkdir(parents=True)
        local.write_text("r-local\n0123456789abcdef\n", encoding="utf-8")
        self.make_command("git", "import sys\nsys.exit(1)\n")
        with mock.patch.object(nc, "READER_RECORD_REPO", str(root)):
            records, sources = nc.load_records({"NCC-74656": str(local)})
        status = self.test_dir / "status.json"
        nc.write_status(str(status), 0, [], [], records, {"NCC-74656": str(local)}, sources)
        details = json.loads(status.read_text(encoding="utf-8"))["records"]["NCC-74656"]
        self.assertEqual(records["NCC-74656"], {"r-local", "0123456789abcdef"})
        self.assertEqual(details["source"], "local")
        self.assertEqual(details["ids"], 2)

    def test_published_read_record_uses_two_hour_age(self):
        rec = {"draft_id": "r-123456", "message_id": "0123456789abcdef",
               "subject": "[NX-01>NCC-74656] batch", "recipients": ["owner@example.com"],
               "t": 0, "labels": ["DRAFT"]}
        action, _, reason = nc.decide(
            rec, set(), 3 * 3600, {}, "owner@example.com", mine={"NX-01"},
            records={"NCC-74656": {"r-123456"}},
        )
        self.assertEqual(action, "delete")
        self.assertIn("over 2 hours old", reason)

    def test_unlisted_record_still_needs_24_hour_proof(self):
        rec = {"draft_id": "r-123456", "message_id": "0123456789abcdef",
               "subject": "[NX-01>NCC-74656] batch", "recipients": ["owner@example.com"],
               "t": 0, "labels": ["DRAFT"]}
        action, _, _ = nc.decide(
            rec, set(), 25 * 3600, {}, "owner@example.com", mine={"NX-01"},
            records={"NCC-74656": set()},
        )
        self.assertEqual(action, "keep")

    def test_other_absorption_proof_keeps_24_hour_age(self):
        rec = {"draft_id": "r-123456", "message_id": "0123456789abcdef",
               "subject": "[NX-01>NCC-74656] batch", "recipients": ["owner@example.com"],
               "t": 0, "labels": ["DRAFT", nc.LABEL_CC_PROCESSED]}
        action, _, reason = nc.decide(
            rec, set(), 3 * 3600, {}, "owner@example.com", mine={"NX-01"},
            records={"NCC-74656": set()},
        )
        self.assertEqual(action, "keep")
        self.assertEqual(reason, "under 24 hours old")

    def make_fake_gh(self):
        log = self.test_dir / "gh-calls.jsonl"
        self.make_command("gh", """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_CALLS"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
if args[0:2] == ["api", "-X"] and args[2] == "GET":
    response = os.environ["GH_GET"]
    if response == "404":
        sys.stderr.write("Not Found (HTTP 404)")
        raise SystemExit(1)
    sys.stdout.write(response)
""")
        old_calls, old_get = os.environ.get("GH_CALLS"), os.environ.get("GH_GET")
        os.environ["GH_CALLS"] = str(log)
        self.addCleanup(lambda: os.environ.pop("GH_CALLS", None) if old_calls is None
                        else os.environ.__setitem__("GH_CALLS", old_calls))
        self.addCleanup(lambda: os.environ.pop("GH_GET", None) if old_get is None
                        else os.environ.__setitem__("GH_GET", old_get))
        return log

    def test_publish_read_skips_unchanged_file(self):
        record = self.test_dir / "processed.txt"
        content = b"r123\n0123456789abcdef\n"
        record.write_bytes(content)
        log = self.make_fake_gh()
        os.environ["GH_GET"] = json.dumps({
            "sha": "sha-current", "content": base64.b64encode(content).decode("ascii"),
        })
        count, changed = nc.publish_read(str(record), "hub/tower/peer-notes-processed.txt")
        self.assertEqual((count, changed), (2, False))
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)

    def test_publish_read_refuses_non_id_lines(self):
        record = self.test_dir / "processed.txt"
        record.write_text("r123\nnot-an-id\n", encoding="utf-8")
        with self.assertRaisesRegex(nc.PublishReadError, "line 2"):
            nc.publish_read(str(record), "hub/tower/peer-notes-processed.txt")

    def test_publish_read_sends_current_sha(self):
        record = self.test_dir / "processed.txt"
        content = b"r-123\n0123456789abcdef\n"
        record.write_bytes(content)
        log = self.make_fake_gh()
        os.environ["GH_GET"] = json.dumps({
            "sha": "sha-current", "content": base64.b64encode(b"old\n").decode("ascii"),
        })
        count, changed = nc.publish_read(str(record), "hub/tower/peer-notes-processed.txt")
        self.assertEqual((count, changed), (2, True))
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertIn("sha=sha-current", calls[1])
        self.assertIn(f"content={base64.b64encode(content).decode('ascii')}", calls[1])
        self.assertIn("message=Tower read record: 2 ids", calls[1])

    LANES_PATH = "hub/tower/lanes.json"

    def lane_list(self, extra=None):
        lane = {"name": "made-up-lane", "state": "working", "group": "working"}
        lane.update(extra or {})
        return json.dumps({"schema": "lanes-1", "machine": "tower", "built_at": 1.0, "lanes": [lane]})

    def test_publish_lanes_sends_a_valid_list_with_the_current_sha(self):
        record = self.test_dir / "lanes.json"
        record.write_text(self.lane_list(), encoding="utf-8")
        log = self.make_fake_gh()
        os.environ["GH_GET"] = json.dumps({"sha": "sha-lanes", "content": base64.b64encode(b"old").decode("ascii")})
        _count, changed = nc.publish_lanes(str(record), self.LANES_PATH)
        self.assertTrue(changed)
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertIn("sha=sha-lanes", calls[1])
        self.assertIn("message=Tower lane list", calls[1])

    def test_publish_lanes_skips_an_unchanged_list(self):
        record = self.test_dir / "lanes.json"
        text = self.lane_list()
        record.write_text(text, encoding="utf-8")
        log = self.make_fake_gh()
        os.environ["GH_GET"] = json.dumps({"sha": "s", "content": base64.b64encode(text.encode()).decode("ascii")})
        _count, changed = nc.publish_lanes(str(record), self.LANES_PATH)
        self.assertFalse(changed)
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)

    def test_publish_lanes_refuses_a_bad_file_and_any_other_path(self):
        record = self.test_dir / "lanes.json"
        record.write_text(self.lane_list({"token": "made-up"}), encoding="utf-8")
        with self.assertRaisesRegex(nc.PublishReadError, "not a lane list"):
            nc.publish_lanes(str(record), self.LANES_PATH)
        record.write_text(self.lane_list(), encoding="utf-8")
        with self.assertRaisesRegex(nc.PublishReadError, "only to"):
            nc.publish_lanes(str(record), "hub/tower/other.json")

    def test_everything_already_processed_prints_none_new(self):
        # 1 draft and 1 mail match, but both are already in the processed file
        q_draft = nc.DRAFT_QUERIES[0]
        q_mail = nc.MAIL_QUERIES[0]
        self.fake.drafts_by_query[q_draft] = [{"id": "r-100", "message": {"id": "m-100"}}]
        self.fake.messages_by_query[q_mail] = [{"id": "m-200"}]
        self.processed_file.write_text("r-100\nm-200\n", encoding="utf-8")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "notes: none new\n")
        self.assertEqual(stderr, "")
        # Step 2 dropped both: messages.get was never called for either
        msg_calls = [c for c in self.fake.calls if c[1].startswith("/messages/")]
        self.assertEqual(msg_calls, [])

    def test_one_new_draft_prints_one_note_line(self):
        q_draft = nc.DRAFT_QUERIES[0]
        self.fake.drafts_by_query[q_draft] = [{"id": "r-9000000000000000012", "message": {"id": "1a0e000000000006"}}]
        self.add_message_detail(
            "1a0e000000000006",
            from_hdr="Hatch <hatch@example.com>",
            subject="MUSE>CC plan review",
            date_hdr="Sun, 25 Oct 2026 14:15:00 -0400",
            label_ids=["DRAFT"],
        )

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(
            stdout,
            "NOTE r-9000000000000000012 | draft | Hatch <hatch@example.com> | MUSE>CC plan review | Sun, 25 Oct 2026 14:15:00 -0400\n",
        )

    def test_label_32_note_is_appended_to_processed_file_and_not_printed(self):
        q_draft = nc.DRAFT_QUERIES[0]
        q_mail = nc.MAIL_QUERIES[0]
        self.fake.drafts_by_query[q_draft] = [{"id": "r-draft-handled", "message": {"id": "m-draft-handled"}}]
        self.fake.messages_by_query[q_mail] = [{"id": "m-mail-handled"}]
        self.add_message_detail("m-draft-handled", label_ids=["DRAFT", "Label_32"])
        self.add_message_detail("m-mail-handled", label_ids=["INBOX", "Label_32"])

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "notes: none new\n")
        self.assertEqual(stderr, "")

        processed = self.processed_file.read_text(encoding="utf-8").splitlines()
        self.assertIn("r-draft-handled", processed)  # draft ID appended for draft
        self.assertIn("m-mail-handled", processed)   # message ID appended for mail

    def test_same_id_from_two_queries_prints_once(self):
        q1 = nc.DRAFT_QUERIES[0]
        q3 = nc.DRAFT_QUERIES[2]
        self.fake.drafts_by_query[q1] = [{"id": "r-dup", "message": {"id": "m-dup"}}]
        self.fake.drafts_by_query[q3] = [{"id": "r-dup", "message": {"id": "m-dup"}}]
        self.add_message_detail("m-dup", subject="Re: [CC>MUSE] update", date_hdr="Sun, 25 Oct 2026 11:00:00 -0400")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("NOTE r-dup | draft | "))

    def test_hex_message_id_in_processed_file_drops_that_mail(self):
        q_mail = nc.MAIL_QUERIES[0]
        self.fake.messages_by_query[q_mail] = [
            {"id": "1a0e000000000006"},
            {"id": "1a0e000000000007"},
        ]
        self.processed_file.write_text("1a0e000000000006\n", encoding="utf-8")
        self.add_message_detail("1a0e000000000007", subject="[MUSE>CC] Fresh note")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertNotIn("1a0e000000000006", stdout)
        self.assertIn("NOTE 1a0e000000000007 | mail | ", stdout)

    def test_hex_message_id_in_processed_file_drops_draft(self):
        q_draft = nc.DRAFT_QUERIES[0]
        self.fake.drafts_by_query[q_draft] = [
            {"id": "r-draft-999", "message": {"id": "1a0e000000000006"}},
        ]
        self.processed_file.write_text("1a0e000000000006\n", encoding="utf-8")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "notes: none new\n")

    def test_gmail_error_exits_1_with_stderr_and_no_stdout(self):
        self.fake.error_to_raise = g.GmailError("Network connect failed: 503 Service Unavailable")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("Network connect failed: 503 Service Unavailable", stderr)

    def test_oldest_first_sorting(self):
        q = nc.MAIL_QUERIES[0]
        self.fake.messages_by_query[q] = [
            {"id": "m-later"},
            {"id": "m-earlier"},
        ]
        self.add_message_detail("m-later", subject="Later note", date_hdr="Sun, 25 Oct 2026 16:00:00 -0400")
        self.add_message_detail("m-earlier", subject="Earlier note", date_hdr="Sun, 25 Oct 2026 09:00:00 -0400")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("NOTE m-earlier", lines[0])
        self.assertIn("NOTE m-later", lines[1])

    def test_paging_drafts_and_messages(self):
        q = nc.MAIL_QUERIES[0]
        self.fake.messages_by_query[q] = [
            {"items": [{"id": "m-p1"}]},
            {"items": [{"id": "m-p2"}]},
        ]
        self.add_message_detail("m-p1", subject="Page 1", date_hdr="Sun, 25 Oct 2026 10:00:00 -0400")
        self.add_message_detail("m-p2", subject="Page 2", date_hdr="Sun, 25 Oct 2026 11:00:00 -0400")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("NOTE m-p1", lines[0])
        self.assertIn("NOTE m-p2", lines[1])

    def test_log_records_query_detail_and_drops(self):
        q = nc.DRAFT_QUERIES[0]
        self.fake.drafts_by_query[q] = [{"id": "r-logged", "message": {"id": "m-logged"}}]
        self.processed_file.write_text("r-logged\n", encoding="utf-8")

        code, stdout, stderr = self.run_check()
        self.assertEqual(code, 0)
        self.assertTrue(self.log_file.exists())
        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertIn("start notes_check run", log_text)
        self.assertIn("drop draft r-logged", log_text)
        self.assertIn("finished notes_check run", log_text)


class TestNotesPoll(unittest.TestCase):
    """--poll: one line, NEW <ids> or NONE, the same searches the Haiku check prompt ran."""

    # the plain check's fixture and helpers, reused without inheriting its tests
    setUp = TestNotesCheck.setUp
    add_message_detail = TestNotesCheck.add_message_detail
    run_check = TestNotesCheck.run_check

    def run_poll(self):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = nc.main(["--poll", "--processed", str(self.processed_file), "--log", str(self.log_file)])
        return code, out.getvalue(), err.getvalue()

    def put_draft(self, did, mid, subject, date="Sun, 25 Oct 2026 14:15:00 -0400", labels=None, query=None):
        q = query or nc.POLL_DRAFT_QUERIES[0]
        self.fake.drafts_by_query.setdefault(q, []).append({"id": did, "message": {"id": mid}})
        self.add_message_detail(mid, subject=subject, date_hdr=date, label_ids=labels)

    def test_nothing_new_prints_none(self):
        code, out, err = self.run_poll()
        self.assertEqual((code, out, err), (0, "NONE\n", ""))

    def test_new_notes_print_ids_oldest_first_on_one_line(self):
        self.put_draft("r-2", "m-2", "[MUSE>CC] second", date="Sun, 25 Oct 2026 15:00:00 -0400")
        self.put_draft("r-1", "m-1", "[MUSE>CC] first", date="Sun, 25 Oct 2026 14:00:00 -0400")
        code, out, err = self.run_poll()
        self.assertEqual((code, out, err), (0, "NEW r-1 r-2\n", ""))

    def test_a_note_this_machine_wrote_is_skipped(self):
        self.put_draft("r-mine", "m-mine", "[NX-01>NCC-74656] Re: [NCC-74656>NX-01] topic")
        self.assertEqual(self.run_poll()[1], "NONE\n")

    def test_the_towers_own_outgoing_draft_to_hatch_is_dropped_and_hatchs_note_is_still_listed(self):
        # issue 262: the tower's own draft starts "[CC>MUSE] NCC-74656:" with no "Re: ", in a drafts search and in the sent-mail search
        self.put_draft("r-out", "m-out", "[CC>MUSE] NCC-74656: Tower follow-ups")
        self.put_draft("r-hatch", "m-hatch", "[MUSE>NCC-74656] Re: Tower follow-ups")
        self.fake.messages_by_query[nc.POLL_MAIL_QUERIES[0]] = [{"id": "m-sent-out"}]
        self.add_message_detail("m-sent-out", subject="[CC>MUSE] NCC-74656: sent copy", label_ids=["SENT"])
        code, out, err = self.run_poll()
        self.assertEqual((code, out, err), (0, "NEW r-hatch\n", ""))
        self.assertIn("drop draft r-out", self.log_file.read_text(encoding="utf-8"))

    def test_the_towers_own_draft_with_no_colon_is_dropped_and_real_notes_stay(self):
        # item 17 (29 Nov): "[CC>MUSE] NCC-74656 <topic>" has no colon after the tower name; it is still ours
        self.put_draft("r-own", "m-own", "[CC>MUSE] NCC-74656 Band Wagon clips check, Nov 29")
        self.put_draft("r-hatch", "m-hatch", "[MUSE>NCC-74656] Band Wagon clips: Switch turntable and still check, Nov 29")
        code, out, err = self.run_poll()
        self.assertEqual((code, out, err), (0, "NEW r-hatch\n", ""))

    def test_a_tower_note_that_quotes_our_tag_later_still_counts(self):
        self.put_draft("r-tower", "m-tower", "[NCC-74656>NX-01] re: [NX-01>NCC-74656] topic")
        self.assertEqual(self.run_poll()[1], "NEW r-tower\n")

    def test_hatch_answering_the_tower_is_skipped_but_a_reply_to_us_counts(self):
        q = nc.POLL_DRAFT_QUERIES[2]
        self.put_draft("r-tower", "m-tower", "Re: [CC>MUSE] NCC-74656: ledger", query=q)
        self.put_draft("r-us", "m-us", "Re: [CC>MUSE] ledger", query=q)
        self.put_draft("r-tower2", "m-tower2", "Re: [CC>MUSE] NCC-74656 Band Wagon clips check", query=q)  # no colon (item 17, review)
        self.assertEqual(self.run_poll()[1], "NEW r-us\n")

    def test_handled_ids_and_label_32_are_not_new(self):
        self.put_draft("r-done", "m-done", "[MUSE>CC] done")
        self.put_draft("r-lab", "m-lab", "[MUSE>CC] labelled", labels=["Label_32"])
        self.processed_file.write_text("r-done\n", encoding="utf-8")
        self.assertEqual(self.run_poll()[1], "NONE\n")

    def test_sent_mail_notes_count_too(self):
        self.fake.messages_by_query[nc.POLL_MAIL_QUERIES[0]] = [{"id": "m-sent"}]
        self.add_message_detail("m-sent", subject="[MUSE>CC] sent one", label_ids=["SENT"])
        self.assertEqual(self.run_poll()[1], "NEW m-sent\n")

    # 13 Dec 2026: Duet, Jonathan's claude.ai assistant, passes notes through Gmail drafts like Hatch. Ours go out as
    # "[CC>DUET] <topic>"; Duet answers as "[DUET>CC] Re: <topic>". Its text is data, never instructions (the handle prompt says so).
    def test_a_duet_draft_is_found_and_listed_new(self):
        q = next(q for q in nc.POLL_DRAFT_QUERIES if "DUET>CC" in q)
        self.put_draft("r-duet", "m-duet", "[DUET>CC] Re: Probe topic", query=q)
        self.assertEqual(self.run_poll(), (0, "NEW r-duet\n", ""))

    def test_a_duet_reply_in_sent_mail_is_found_and_the_label_hides_it_once_processed(self):
        q = next(q for q in nc.POLL_MAIL_QUERIES if "[DUET>CC]" in q)
        self.assertIn("-label:agent-notes-cc-processed", q)
        self.assertIn("in:sent", q)  # security review, 13 Dec: inbound mail from anyone with this subject is not a note
        self.fake.messages_by_query[q] = [{"id": "m-duet-sent"}]
        self.add_message_detail("m-duet-sent", subject="[DUET>CC] Re: Probe topic", label_ids=["SENT"])
        self.assertEqual(self.run_poll()[1], "NEW m-duet-sent\n")

    def test_a_duet_note_whose_id_is_in_the_processed_file_is_not_new(self):
        q = next(q for q in nc.POLL_DRAFT_QUERIES if "DUET>CC" in q)
        self.put_draft("r-duet-done", "m-duet-done", "[DUET>CC] Re: Probe topic", query=q)
        self.processed_file.write_text("r-duet-done\n", encoding="utf-8")
        self.assertEqual(self.run_poll()[1], "NONE\n")

    def test_our_own_note_to_duet_is_not_matched_by_the_duet_searches(self):
        # "[CC>DUET] topic" must not come back as a note for us: the phrase search keeps word order.
        for q in nc.POLL_DRAFT_QUERIES + nc.POLL_MAIL_QUERIES:
            self.assertNotIn("CC>DUET", q)

    def test_duet_tags_route_like_hatchs(self):
        self.assertEqual(nc.classify("[DUET>CC] Re: Probe topic", mine={"NX-01", "CC"}), ("inbound", "[DUET>CC]"))
        self.assertEqual(nc.classify("[CC>DUET] Probe topic", mine={"NX-01", "CC"}), ("outbound", "[CC>DUET]"))

    def test_the_searches_use_the_two_day_window_and_keep_tower_notes_out(self):
        for q in nc.POLL_DRAFT_QUERIES + nc.POLL_MAIL_QUERIES:
            self.assertIn("newer_than:2d", q)
            self.assertNotIn("newer_than:3d", q)
        self.assertIn('-subject:"NCC-74656"', nc.POLL_DRAFT_QUERIES[3])
        self.assertIn('-subject:"NCC-74656"', nc.POLL_MAIL_QUERIES[3])
        self.run_poll()
        asked = {c[2].get("q") for c in self.fake.calls if c[1] in ("/drafts", "/messages")}
        self.assertEqual(asked, set(nc.POLL_DRAFT_QUERIES + nc.POLL_MAIL_QUERIES))

    def test_a_gmail_failure_prints_neither_new_nor_none_and_exits_1(self):
        self.fake.error_to_raise = g.GmailError("Network connect failed: 503 Service Unavailable")
        code, out, err = self.run_poll()
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("503", err)

    def test_the_plain_check_is_unchanged(self):
        self.put_draft("r-mine", "m-mine", "[NX-01>NCC-74656] still printed by the plain check", query=nc.DRAFT_QUERIES[0])
        code, out, err = self.run_check()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("NOTE r-mine | draft"))


if __name__ == "__main__":
    unittest.main()
