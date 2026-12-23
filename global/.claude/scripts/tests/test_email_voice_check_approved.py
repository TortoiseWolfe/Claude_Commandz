"""email_voice_check.py --approved/--dest: the exemption decides nothing by itself. Synthetic transcripts and texts only."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from tmpdirs import fresh_dir
import approved_fixtures as fx
import approved_text

CHECKER = HERE.parent / "email_voice_check.py"
CLEAN = "Thanks, that works for us. We will look at it tonight."


class Base(unittest.TestCase):
    def setUp(self):
        self.root = fresh_dir(self)
        p = mock.patch.dict(os.environ, fx.set_env(self.root))
        p.start()
        self.addCleanup(p.stop)

    def record(self, text=fx.APPROVED, dest=fx.DEST):
        fx.write_transcript(self.root, [fx.line("typed", text)])
        rec, why = approved_text.add(text, dest, fx.SESSION)
        self.assertEqual(why, "")
        return rec["id"]

    def run_checker(self, text, *extra):
        env = dict(os.environ)
        return subprocess.run([sys.executable, str(CHECKER), "--stdin", "--chat", "--strict", *extra],
                              input=text, capture_output=True, text=True, env=env, check=False)


class WithoutTheFlags(Base):
    def test_the_text_fails_the_full_check_on_its_own(self):
        run = self.run_checker(fx.APPROVED)
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("APPROVED", run.stdout)

    def test_a_clean_text_passes_with_no_approval_lines_at_all(self):
        run = self.run_checker(CLEAN)
        self.assertEqual(run.returncode, 0)
        self.assertNotIn("APPROVAL", run.stdout)
        self.assertNotIn("APPROVED", run.stdout)

    def test_output_is_the_same_with_and_without_an_unrelated_record_on_disk(self):
        before = self.run_checker(fx.APPROVED)
        self.record()
        after = self.run_checker(fx.APPROVED)
        self.assertEqual((before.returncode, before.stdout, before.stderr), (after.returncode, after.stdout, after.stderr))


class WithApproval(Base):
    def test_an_approved_text_for_its_destination_passes_and_notes_the_findings(self):
        rec_id = self.record()
        run = self.run_checker(fx.APPROVED, "--approved", rec_id, "--dest", fx.DEST)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn(f"APPROVED TEXT {rec_id}", run.stdout)
        self.assertIn("Verdict: PASS", run.stdout)
        self.assertIn("the full check alone said", run.stdout)
        self.assertIn("noted, not blocking", run.stdout)

    def test_every_other_case_falls_through_to_the_full_check(self):
        rec_id = self.record()
        cases = {
            "changed text": (fx.APPROVED.replace("Tuesday", "Wednesday"), rec_id, fx.DEST),
            "another destination": (fx.APPROVED, rec_id, "talk:other999"),
            "unknown record": (fx.APPROVED, "no-such-id", fx.DEST),
            "no destination": (fx.APPROVED, rec_id, ""),
        }
        for name, (text, got_id, dest) in cases.items():
            with self.subTest(case=name):
                run = self.run_checker(text, "--approved", got_id, "--dest", dest)
                self.assertNotEqual(run.returncode, 0, run.stdout)
                self.assertIn("APPROVAL NOT USED", run.stdout)
                self.assertNotIn("APPROVED TEXT", run.stdout)

    def test_a_used_record_falls_through(self):
        rec_id = self.record()
        self.assertEqual(approved_text.mark_used(rec_id, "99"), "")
        run = self.run_checker(fx.APPROVED, "--approved", rec_id, "--dest", fx.DEST)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("already used", run.stdout)

    def test_a_record_whose_typed_message_is_gone_falls_through(self):
        rec_id = self.record()
        fx.write_transcript(self.root, [fx.line("tool_result")])
        run = self.run_checker(fx.APPROVED, "--approved", rec_id, "--dest", fx.DEST)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("APPROVAL NOT USED", run.stdout)

    def test_the_checker_never_spends_the_record(self):
        rec_id = self.record()
        self.run_checker(fx.APPROVED, "--approved", rec_id, "--dest", fx.DEST)
        self.assertEqual(approved_text.check(rec_id, fx.APPROVED, fx.DEST)[1], "")

    def test_a_flag_with_no_value_is_refused(self):
        for flag in ("--approved", "--dest"):
            with self.subTest(flag=flag):
                run = self.run_checker(fx.APPROVED, flag)
                self.assertEqual(run.returncode, 2)

    def test_a_text_with_no_findings_still_passes_with_a_bad_record(self):
        run = self.run_checker(CLEAN, "--approved", "no-such-id", "--dest", fx.DEST)
        self.assertEqual(run.returncode, 0)


if __name__ == "__main__":
    unittest.main()
