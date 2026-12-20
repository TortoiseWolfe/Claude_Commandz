"""approved_text.py: text a person typed, word for word, recorded once for one destination. Synthetic transcripts only."""
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tmpdirs import fresh_dir
import approved_fixtures as fx
import approved_text


class Base(unittest.TestCase):
    def setUp(self):
        self.root = fresh_dir(self)
        p = mock.patch.dict(os.environ, fx.set_env(self.root))
        p.start()
        self.addCleanup(p.stop)

    def transcript(self, *lines):
        return fx.write_transcript(self.root, list(lines))

    def approve(self, text=fx.APPROVED, dest=fx.DEST):
        rec, why = approved_text.add(text, dest, fx.SESSION)
        self.assertEqual(why, "")
        return rec


class Add(Base):
    def test_records_text_a_person_typed(self):
        self.transcript(fx.line("typed", "Please post this: " + fx.APPROVED + " Go."))
        rec = self.approve()
        self.assertEqual(rec["sha256"], approved_text.sha_of(fx.APPROVED))
        self.assertEqual(rec["dest"], fx.DEST)
        self.assertIn(fx.APPROVED, rec["quote"])
        self.assertEqual(rec["said_at_eastern"], "19 Dec 2026, 8:06 PM Eastern")
        self.assertIn(fx.SESSION, rec["source"])
        self.assertIsNone(rec["used"])
        self.assertTrue(rec["recorded_at"])
        self.assertEqual(stat.S_IMODE(os.stat(fx.records_file(self.root)).st_mode), 0o600)

    def test_a_typed_message_in_text_blocks_counts(self):
        self.transcript(fx.line("blocks"))
        self.approve()

    def test_nothing_is_written_when_no_person_typed_the_text(self):
        for kind in ("tool_result", "tool_result_human", "card", "card_human", "slash", "meta", "sidechain", "noorigin", "tool_blocks",
                     "assistant"):
            with self.subTest(kind=kind):
                self.transcript(fx.line(kind))
                rec, why = approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
                self.assertIsNone(rec)
                self.assertIn("person typed", why)
                self.assertFalse(fx.records_file(self.root).exists())

    def test_the_text_must_be_whole_inside_one_message(self):
        half = fx.APPROVED[:20], fx.APPROVED[20:]
        self.transcript(fx.line("typed", half[0], "u-1"), fx.line("typed", half[1], "u-2"))
        rec, why = approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
        self.assertIsNone(rec)

    def test_refuses_a_missing_transcript_a_bad_session_a_bad_destination_and_empty_text(self):
        self.transcript(fx.line())
        self.assertIn("no transcript", approved_text.add(fx.APPROVED, fx.DEST, "99999999-aaaa")[1])
        self.assertIn("session", approved_text.add(fx.APPROVED, fx.DEST, "../../etc")[1])
        self.assertIn("destination", approved_text.add(fx.APPROVED, "anywhere", fx.SESSION)[1])
        self.assertIn("empty", approved_text.add("  \n", fx.DEST, fx.SESSION)[1])
        self.assertFalse(fx.records_file(self.root).exists())

    def test_an_older_typed_message_is_found_past_later_non_typed_ones(self):
        self.transcript(fx.line("typed", uuid="u-1"), fx.line("tool_result", uuid="u-2"), fx.line("card", uuid="u-3"))
        self.assertEqual(self.approve()["message_uuid"], "u-1")


class Verify(Base):
    def setUp(self):
        super().setUp()
        self.transcript(fx.line())
        self.rec = self.approve()
        self.id = self.rec["id"]

    def ok(self, text=fx.APPROVED, dest=fx.DEST, rec_id=None):
        return approved_text.check(rec_id or self.id, text, dest)[1]

    def test_the_exact_text_for_its_destination_is_ok(self):
        self.assertEqual(self.ok(), "")
        self.assertEqual(self.ok(fx.APPROVED + "\n"), "")   # a trailing newline is not a change

    def test_one_changed_character_fails(self):
        self.assertIn("hash", self.ok(fx.APPROVED.replace("Tuesday", "Tuesdai")))
        self.assertIn("hash", self.ok(fx.APPROVED + "!"))

    def test_another_destination_fails(self):
        self.assertIn("destination", self.ok(dest="talk:other999"))
        self.assertIn("destination", self.ok(dest=""))
        self.assertIn("destination", self.ok(dest="mail:" + fx.ROOM))

    def test_a_used_record_fails(self):
        self.assertEqual(approved_text.mark_used(self.id, "77"), "")
        self.assertIn("already used", self.ok())
        self.assertIn("already used", approved_text.mark_used(self.id, "78"))
        self.assertEqual(json.loads(fx.records_file(self.root).read_text())["used"]["message"], "77")

    def test_a_missing_quote_date_or_source_fails(self):
        original = fx.records_file(self.root).read_text()
        for field, word in (("quote", "quote"), ("said_at", "date"), ("said_at_eastern", "date"), ("source", "source")):
            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    fx.records_file(self.root).write_text(original)
                    fx.edit_record(self.root, **{field: value})
                    self.assertIn(word, self.ok())

    def test_a_quote_that_does_not_hold_the_text_fails(self):
        fx.edit_record(self.root, quote="something else the person typed")
        self.assertIn("does not hold", self.ok())

    def test_a_record_not_in_the_file_fails(self):
        self.assertIn("no such", self.ok(rec_id="deadbeef"))
        self.assertIn("not an approval id", self.ok(rec_id="../x"))
        self.assertIn("not an approval id", approved_text.check("", fx.APPROVED, fx.DEST)[1])
        fx.records_file(self.root).unlink()
        self.assertIn("no such", self.ok())

    def test_the_same_id_twice_in_the_file_fails(self):
        path = fx.records_file(self.root)
        path.write_text(path.read_text() * 2)
        self.assertIn("more than once", self.ok())

    def test_a_record_with_no_typed_message_behind_it_fails(self):
        # a hand-written record, or one whose quote the transcript never held
        fx.edit_record(self.root, message_uuid="u-forged")
        self.assertIn("no message a person typed", self.ok())

    def test_a_transcript_that_no_longer_holds_a_typed_message_fails(self):
        for kind in ("tool_result", "card", "slash", "meta", "noorigin"):
            with self.subTest(kind=kind):
                self.transcript(fx.line(kind))
                self.assertIn("no message a person typed", self.ok())

    def test_a_missing_transcript_fails(self):
        fx.write_transcript(self.root, [fx.line()]).unlink()
        self.assertIn("transcript", self.ok())

    def test_a_transcript_message_that_was_edited_fails(self):
        self.transcript(fx.line("typed", fx.APPROVED + " (changed after the fact)"))
        self.assertIn("differs", self.ok())

    def test_a_garbled_records_line_is_skipped_not_trusted(self):
        path = fx.records_file(self.root)
        path.write_text("not json\n" + path.read_text())
        self.assertEqual(self.ok(), "")


class Hardening(Base):
    def test_a_transcript_in_a_lane_folder_or_worktree_never_counts(self):
        for project in ("-home-x--claude-state-lanes-2026-12-01-job", "-home-x-repos--worktrees-repo--topic"):
            with self.subTest(project=project):
                fx.write_transcript(self.root, [fx.line()], project=project)
                rec, why = approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
                self.assertIsNone(rec)
                self.assertFalse(fx.records_file(self.root).exists())

    def test_pasted_text_is_not_typed_text(self):
        self.transcript(fx.line("typed", "<pasted_content id=\"a1\">" + fx.APPROVED + "</pasted_content>"))
        rec, why = approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
        self.assertIsNone(rec)

    def test_a_session_id_found_in_two_folders_is_not_trusted(self):
        fx.write_transcript(self.root, [fx.line()], project="-proj-a")
        fx.write_transcript(self.root, [fx.line()], project="-proj-b")
        rec, why = approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
        self.assertIsNone(rec)

    def test_a_record_whose_transcript_moved_into_a_lane_folder_fails(self):
        self.transcript(fx.line())
        rec_id = self.approve()["id"]
        fx.write_transcript(self.root, [fx.line()], project="-x--claude-state-lanes-1")
        import shutil
        shutil.rmtree(Path(self.root) / "projects" / "-proj")
        self.assertIn("transcript", approved_text.check(rec_id, fx.APPROVED, fx.DEST)[1])

    def test_many_writers_at_once_lose_nothing_and_a_spent_record_stays_spent(self):
        import threading
        self.transcript(fx.line())
        rec_id = self.approve()["id"]
        errors = []

        def spend():
            try:
                approved_text.mark_used(rec_id, "1")
            except Exception as e:   # pragma: no cover
                errors.append(e)

        def add_more():
            try:
                for _ in range(5):
                    approved_text.add(fx.APPROVED, fx.DEST, fx.SESSION)
            except Exception as e:   # pragma: no cover
                errors.append(e)
        threads = [threading.Thread(target=f) for f in (spend, add_more, add_more, add_more)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        recs = approved_text.read_records()
        self.assertEqual(len(recs), 16)
        self.assertEqual([r["used"] is not None for r in recs if r["id"] == rec_id], [True])
        self.assertEqual(sorted(p.name for p in fx.records_file(self.root).parent.iterdir()),
                         ["approved-texts.jsonl", "approved-texts.jsonl.lock"])


class Dates(unittest.TestCase):
    def test_winter_and_summer_in_eastern_twelve_hour(self):
        self.assertEqual(approved_text.eastern("2026-12-20T01:06:47.000Z"), "19 Dec 2026, 8:06 PM Eastern")
        self.assertEqual(approved_text.eastern("2026-07-01T16:00:00Z"), "1 Jul 2026, 12:00 PM Eastern")
        self.assertEqual(approved_text.eastern("2026-07-01T04:05:00+00:00"), "1 Jul 2026, 12:05 AM Eastern")

    def test_without_a_tz_database_the_us_rule_gives_the_same_answers(self):
        with mock.patch.dict(sys.modules, {"zoneinfo": None}):
            self.assertEqual(approved_text.eastern("2026-12-20T01:06:47.000Z"), "19 Dec 2026, 8:06 PM Eastern")
            self.assertEqual(approved_text.eastern("2026-07-01T16:00:00Z"), "1 Jul 2026, 12:00 PM Eastern")
            self.assertEqual(approved_text.eastern("2026-03-08T06:59:00Z"), "8 Mar 2026, 1:59 AM Eastern")
            self.assertEqual(approved_text.eastern("2026-03-08T07:00:00Z"), "8 Mar 2026, 3:00 AM Eastern")
            self.assertEqual(approved_text.eastern("2026-11-01T05:59:00Z"), "1 Nov 2026, 1:59 AM Eastern")
            self.assertEqual(approved_text.eastern("2026-11-01T06:00:00Z"), "1 Nov 2026, 1:00 AM Eastern")

    def test_an_unreadable_stamp_comes_back_unchanged(self):
        self.assertEqual(approved_text.eastern("last Tuesday"), "last Tuesday")


class CommandLine(Base):
    def run_cli(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = approved_text.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_add_verify_show_list_and_mark_used(self):
        self.transcript(fx.line())
        text_file = Path(self.root) / "t.txt"
        text_file.write_text(fx.APPROVED + "\n")
        code, out, _ = self.run_cli("add", "--text-file", str(text_file), "--dest", fx.DEST, "--session", fx.SESSION,
                                    "--where", "test terminal", "--also", "confirmed later")
        self.assertEqual(code, 0)
        rec_id = out.split()[1]
        code, out, _ = self.run_cli("verify", rec_id, "--text-file", str(text_file), "--dest", fx.DEST)
        self.assertEqual((code, out.strip()), (0, "OK " + rec_id))
        code, out, _ = self.run_cli("verify", rec_id, "--text-file", str(text_file), "--dest", "talk:other999")
        self.assertEqual(code, 1)
        self.assertIn("NOT OK", out)
        shown = json.loads(self.run_cli("show", rec_id)[1])
        self.assertEqual((shown["also"], shown["source"].split(",")[0]), ("confirmed later", "test terminal"))
        self.assertIn(rec_id, self.run_cli("list")[1])
        self.assertIn("unused", self.run_cli("list")[1])
        self.assertEqual(self.run_cli("mark-used", rec_id, "91")[0], 0)
        self.assertEqual(self.run_cli("mark-used", rec_id, "92")[0], 1)
        self.assertIn(" used ".strip(), self.run_cli("list")[1].split("\t")[2])

    def test_add_with_no_typed_match_writes_nothing_and_exits_1(self):
        self.transcript(fx.line("card"))
        text_file = Path(self.root) / "t.txt"
        text_file.write_text(fx.APPROVED)
        code, _, err = self.run_cli("add", "--text-file", str(text_file), "--dest", fx.DEST, "--session", fx.SESSION)
        self.assertEqual(code, 1)
        self.assertIn("nothing recorded", err)
        self.assertFalse(fx.records_file(self.root).exists())

    def test_show_of_an_unknown_id_exits_1(self):
        self.assertEqual(self.run_cli("show", "deadbeef")[0], 1)


if __name__ == "__main__":
    unittest.main()
