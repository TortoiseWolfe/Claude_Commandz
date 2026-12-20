"""draft-time-guard.py (issue 13): a Gmail draft signed "<machine> hub, <time> Eastern" must carry the real time.

The clock is passed in (check(payload, now=...)) so no test reads the real time or needs the time-zone database.
The hook is also run once as a real process for the cases that are decided before the clock is read.
"""
import importlib.util
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
SRC = HOOKS / "draft-time-guard.py"
spec = importlib.util.spec_from_file_location("draft_time_guard", SRC)
dtg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dtg)

CREATE = "mcp__claude_ai_Gmail__create_draft"
UPDATE = "mcp__claude_ai_Gmail__update_draft"
NOW = datetime(2026, 12, 17, 22, 35, tzinfo=timezone(timedelta(hours=-5)))  # 10:35 PM, a made-up clock


def call(tool=CREATE, **args):
    return {"tool_name": tool, "tool_input": args}


def signed(text, machine="NX-01"):
    return "Notes for the next run.\n\n%s hub, %s Eastern\n" % (machine, text)


class Check(unittest.TestCase):
    def test_the_exact_time_is_allowed(self):
        self.assertIsNone(dtg.check(call(body=signed("10:35 PM")), now=NOW))

    def test_one_minute_behind_is_allowed(self):
        self.assertIsNone(dtg.check(call(body=signed("10:34 PM")), now=NOW))

    def test_two_minutes_behind_is_refused_and_names_the_right_time(self):
        reason = dtg.check(call(body=signed("10:33 PM")), now=NOW)
        self.assertIn("10:35 PM", reason)
        self.assertIn("10:33 PM", reason)

    def test_the_wrong_stamps_from_7_november_are_refused(self):
        # (stamp, real clock): the drafts that had to be written again
        for stamp, real in (("9:22 PM", (21, 17)), ("10:06 PM", (22, 5)), ("10:36 PM", (22, 35))):
            with self.subTest(stamp=stamp):
                now = datetime(2026, 11, 7, real[0], real[1], tzinfo=timezone(timedelta(hours=-5)))
                self.assertTrue(dtg.check(call(body=signed(stamp)), now=now))

    def test_a_stamp_ahead_of_the_clock_is_refused(self):
        self.assertTrue(dtg.check(call(body=signed("10:36 PM")), now=NOW))

    def test_a_stamp_just_before_midnight_is_one_minute_behind_at_midnight(self):
        now = datetime(2026, 12, 18, 0, 0, tzinfo=timezone(timedelta(hours=-5)))
        self.assertIsNone(dtg.check(call(body=signed("11:59 PM")), now=now))
        self.assertTrue(dtg.check(call(body=signed("12:01 AM")), now=now))

    def test_noon_and_midnight_read_as_12_hour_times(self):
        noon = datetime(2026, 12, 17, 12, 0, tzinfo=timezone(timedelta(hours=-5)))
        self.assertIsNone(dtg.check(call(body=signed("12:00 PM")), now=noon))
        self.assertTrue(dtg.check(call(body=signed("12:00 AM")), now=noon))

    def test_the_word_TIME_left_in_place_is_refused_without_reading_the_clock(self):
        reason = dtg.check(call(body=signed("TIME")), now=NOW)
        self.assertIn("no time", reason)
        self.assertIn("10:35 PM", reason)

    def test_a_signoff_with_nothing_between_the_comma_and_Eastern_is_refused(self):
        self.assertIn("no time", dtg.check(call(body="x\nNCC-74656 hub, Eastern\n"), now=NOW))

    def test_the_second_machine_name_is_checked_too(self):
        self.assertTrue(dtg.check(call(body=signed("9:00 PM", machine="NCC-74656")), now=NOW))
        self.assertIsNone(dtg.check(call(body=signed("10:35 PM", machine="NCC-74656")), now=NOW))

    def test_html_body_is_read_after_tags_and_entities_are_removed(self):
        html = "<p>Notes</p><p>NX-01&nbsp;hub, <b>9:00 PM</b> Eastern</p>"
        self.assertTrue(dtg.check(call(htmlBody=html), now=NOW))
        html_ok = "<p>NX-01 hub, <b>10:35 PM</b> Eastern</p>"
        self.assertIsNone(dtg.check(call(htmlBody=html_ok), now=NOW))

    def test_only_the_last_signoff_is_checked(self):
        old_then_new = signed("8:00 PM") + "\nnew note\n" + signed("10:35 PM")
        self.assertIsNone(dtg.check(call(body=old_then_new), now=NOW))
        self.assertIsNone(dtg.check(call(tool=UPDATE, body=old_then_new), now=NOW))
        new_then_old = signed("10:35 PM") + "\nlast\n" + signed("8:00 PM")
        self.assertIn("behind", dtg.check(call(body=new_then_old), now=NOW))

    def test_a_signoff_with_a_date_in_it_is_read_for_its_time(self):
        self.assertIsNone(dtg.check(call(body=signed("Thu 17 Dec 10:35 PM")), now=NOW))
        self.assertIn("behind", dtg.check(call(body=signed("Thu 17 Dec 9:00 PM")), now=NOW))
        self.assertIn("no time", dtg.check(call(body=signed("Thu 17 Dec")), now=NOW))

    def test_a_24_hour_stamp_is_no_time_not_its_last_digits(self):
        # "22:35 PM" must not be read as "2:35 PM": it is not a 12-hour time, so it is refused as having no time.
        self.assertIn("no time", dtg.check(call(body=signed("22:35 PM")), now=NOW))
        self.assertIn("no time", dtg.check(call(body=signed("Thu 17 Dec 13:05 PM")), now=NOW))
        self.assertIsNone(dtg.check(call(body=signed("10:35 PM")), now=NOW))

    def test_both_body_and_html_body_signoffs_are_checked(self):
        right = "<p>NX-01 hub, 10:35 PM Eastern</p>"
        wrong = "<p>NX-01 hub, 9:00 PM Eastern</p>"
        self.assertIn("behind", dtg.check(call(body=signed("9:00 PM"), htmlBody=right), now=NOW))
        self.assertIn("behind", dtg.check(call(body=signed("10:35 PM"), htmlBody=wrong), now=NOW))
        self.assertIsNone(dtg.check(call(body=signed("10:35 PM"), htmlBody=right), now=NOW))

    def test_update_draft_is_checked_like_create_draft(self):
        self.assertTrue(dtg.check(call(tool=UPDATE, body=signed("9:00 PM")), now=NOW))
        self.assertIsNone(dtg.check(call(tool=UPDATE, body=signed("10:35 PM")), now=NOW))

    def test_a_draft_with_no_signoff_is_allowed(self):
        self.assertIsNone(dtg.check(call(body="Plain note, nothing signed."), now=NOW))
        self.assertIsNone(dtg.check(call(body="NX-01 hub, please look at this"), now=NOW))
        self.assertIsNone(dtg.check(call(subject="s"), now=NOW))  # an update with no body

    def test_another_hub_name_is_not_a_signoff_this_check_reads(self):
        self.assertIsNone(dtg.check(call(body=signed("9:00 PM", machine="LANE-X")), now=NOW))

    def test_other_tools_are_not_looked_at(self):
        self.assertIsNone(dtg.check({"tool_name": "Bash", "tool_input": {"command": signed("9:00 PM")}}, now=NOW))

    def test_a_non_string_body_does_not_crash_the_check(self):
        self.assertIsNone(dtg.check(call(body=None, htmlBody=5), now=NOW))


class Process(unittest.TestCase):
    def run_hook(self, payload):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run([sys.executable, "-I", str(SRC)], input=text, capture_output=True, text=True)

    def test_a_clean_draft_exits_0(self):
        r = self.run_hook(call(body="Plain note."))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_word_TIME_exits_2_with_BLOCKED_on_stderr(self):
        r = self.run_hook(call(body=signed("TIME")))
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("BLOCKED: "), r.stderr)

    def test_an_unreadable_payload_is_allowed(self):
        # a slip guard, not a security boundary: it must never stop mail on its own bug
        self.assertEqual(self.run_hook("not json").returncode, 0)
        self.assertEqual(self.run_hook("[]").returncode, 0)


class SendCheck(unittest.TestCase):
    """lane.sh --send (issue 13, second half): the same parser, asked only about a sign-off that ends the message."""

    def test_a_sign_off_that_ends_the_message_is_checked_like_a_draft(self):
        self.assertIsNone(dtg.send_check("Notes.\nNX-01 hub, 10:35 PM Eastern", NOW))
        reason = dtg.send_check("Notes.\nNX-01 hub, 10:33 PM Eastern", NOW)
        self.assertIn("10:35 PM Eastern", reason)

    def test_a_final_period_does_not_hide_a_wrong_sign_off(self):
        self.assertIn("10:35 PM Eastern", dtg.send_check("Notes.\nNX-01 hub, 10:33 PM Eastern.", NOW))
        self.assertIsNone(dtg.send_check('Your report said "NCC-74656 hub, 1:10 PM Eastern".', NOW))

    def test_a_wrong_sign_off_inside_brackets_is_still_refused(self):
        for text in ("Notes. (NX-01 hub, 10:33 PM Eastern)", "Notes. [NCC-74656 hub, 10:33 PM Eastern].", "Notes.\n(NX-01 hub, 10:33 PM Eastern)",
                     "Notes. (NX-01 hub, 10:33 PM Eastern))", "Notes. ((NX-01 hub, 10:33 PM Eastern))."):
            with self.subTest(text=text):
                self.assertIn("10:35 PM Eastern", dtg.send_check(text, NOW))
        self.assertIsNone(dtg.send_check("Notes. (NX-01 hub, 10:35 PM Eastern)", NOW))
        # a bracketed remark ABOUT somebody's sign-off is not this message's signature
        self.assertIsNone(dtg.send_check("Her note (she signed NX-01 hub, 1:10 PM Eastern) came late", NOW))
        self.assertIsNone(dtg.send_check("See the note (it ends NX-01 hub, 1:10 PM Eastern).", NOW))

    def test_review_lines_that_must_go_through(self):
        for text in (
            "Stand-up is at 5:00 PM today",
            'Your report said "NCC-74656 hub, 1:10 PM Eastern"',
            "Tell the hub, 9:00 AM Saturday works",
            "Window is now 9:00 PM Monday",
            "The deadline? It is 12:00 PM Sat 19 Dec",
            "Please finish at 1:58 PM today",
        ):
            with self.subTest(text=text):
                self.assertIsNone(dtg.send_check(text, NOW))

    def test_an_older_sign_off_followed_by_more_text_is_not_this_messages_signature(self):
        self.assertIsNone(dtg.send_check("NX-01 hub, 9:00 PM Eastern\nP.S. thanks", NOW))

    def test_an_unreadable_clock_refuses_nothing(self):
        self.assertIsNone(dtg.send_check("Notes.\nNX-01 hub, 3:33 AM Eastern", None))

    def test_the_stamp_is_12_hour_with_day_and_date(self):
        self.assertEqual(dtg.eastern_stamp(datetime(2026, 12, 17, 13, 5)), "Thu 17 Dec 1:05 PM")
        self.assertEqual(dtg.eastern_stamp(datetime(2026, 12, 18, 0, 7)), "Fri 18 Dec 12:07 AM")


class SendCli(unittest.TestCase):
    def run_cli(self, *args, text="", env=None):
        return subprocess.run([sys.executable, "-I", str(SRC), *args], input=text, capture_output=True, text=True, env=env)

    def test_stamp_takes_the_clock_from_the_now_argument(self):
        r = self.run_cli("stamp", "--now", "2026-12-17 13:05")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "Thu 17 Dec 1:05 PM"))

    def test_stamp_with_an_unreadable_clock_exits_1_and_prints_nothing(self):
        r = self.run_cli("stamp", "--now", "none")
        self.assertEqual((r.returncode, r.stdout), (1, ""))

    def test_send_check_refuses_with_exit_2_and_a_refusing_line(self):
        r = self.run_cli("send-check", "--now", "2026-12-17 22:35", text="Notes.\nNX-01 hub, 10:33 PM Eastern")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("refusing: "), r.stderr)
        self.assertIn("10:35 PM Eastern", r.stderr)

    def test_send_check_allows_a_deadline(self):
        r = self.run_cli("send-check", "--now", "2026-12-17 14:00", text="Stand-up is at 5:00 PM today")
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_a_bad_now_argument_is_a_usage_error_not_a_refusal(self):
        self.assertEqual(self.run_cli("stamp", "--now", "soon").returncode, 64)


class LiveHookClock(unittest.TestCase):
    """A guard that a plain environment variable can steer is a hole: no variable sets the live hook's clock."""

    def test_FAKE_EASTERN_TIME_does_not_set_the_clock(self):
        import os
        old = os.environ.get("FAKE_EASTERN_TIME")
        os.environ["FAKE_EASTERN_TIME"] = "2001-01-02 03:04"
        try:
            now = dtg.eastern_now()
        finally:
            if old is None:
                del os.environ["FAKE_EASTERN_TIME"]
            else:
                os.environ["FAKE_EASTERN_TIME"] = old
        self.assertTrue(now is None or now.year != 2001, now)

    def test_the_hook_source_does_not_read_the_variable(self):
        self.assertNotIn("FAKE_EASTERN_TIME", SRC.read_text())


class Clock(unittest.TestCase):
    def test_the_message_time_is_12_hour_with_no_leading_zero(self):
        self.assertEqual(dtg.clock(datetime(2026, 12, 17, 9, 5, tzinfo=timezone.utc)), "9:05 AM")
        self.assertEqual(dtg.clock(datetime(2026, 12, 17, 0, 7, tzinfo=timezone.utc)), "12:07 AM")


if __name__ == "__main__":
    unittest.main()
