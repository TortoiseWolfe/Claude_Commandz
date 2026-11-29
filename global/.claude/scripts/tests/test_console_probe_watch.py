"""console_probe_watch.py: one hub-list line the first time a Console failure shows up, quiet on the days after, ticked on a 200.

A fake probe prints a canned answer and a fake muse_poll_record.sh appends what it was asked to a file; no key, no network, no board."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import console_probe_watch as w  # noqa: E402

TOOL = str(SCRIPTS / "console_probe_watch.py")
LIMIT = "HTTP 400 You have reached your specified workspace API usage limits. You will regain access on 2026-12-01 at 00:00 UTC."

FAKE_PROBE = """import sys, pathlib
d = pathlib.Path(sys.argv[0]).parent
n = d / "calls"
n.write_text(str(int(n.read_text() or 0) + 1) if n.exists() else "1")
print((d / "out").read_text().strip())
sys.exit(int((d / "code").read_text()))
"""
FAKE_RECORD = """#!/bin/bash
d="$(dirname "$0")"
printf '%s\\n' "$*" >> "$d/recorded"
[[ -f "$d/record-fails" ]] && exit 1
exit 0
"""


class Classify(unittest.TestCase):
    def test_a_200_is_ok(self):
        self.assertEqual(w.classify(0, "HTTP 200 OK: the Console key answers"), ("ok", None))

    def test_401_and_403_mean_a_new_key_through_key_from_clip(self):
        for status in (401, 403):
            kind, line = w.classify(1, "HTTP %d invalid x-api-key" % status)
            self.assertEqual(kind, "key:%d" % status)
            self.assertTrue(line.startswith("Job: [console-probe] "))
            self.assertIn("key_from_clip.py", line)

    def test_the_usage_limit_line_says_the_reset_date_the_api_printed(self):
        kind, line = w.classify(1, LIMIT)
        self.assertEqual(kind, "limit:2026-12-01")
        self.assertIn("2026-12-01 at 00:00 UTC", line)
        self.assertNotIn("key_from_clip", line)

    def test_a_new_reset_date_is_a_new_failure(self):
        a = w.classify(1, LIMIT)[0]
        b = w.classify(1, LIMIT.replace("2026-12-01", "2027-01-01"))[0]
        self.assertNotEqual(a, b)

    def test_any_other_status_is_other_and_keeps_the_status(self):
        kind, line = w.classify(1, "HTTP 500 overloaded")
        self.assertEqual(kind, "other:500")
        self.assertIn("HTTP 500 overloaded", line)

    def test_a_credit_balance_400_is_not_the_usage_limit(self):
        self.assertEqual(w.classify(1, "HTTP 400 Your credit balance is too low")[0], "other:400")

    def test_no_key_and_no_answer(self):
        self.assertEqual(w.classify(2, "no Console key: set it")[0], "other:nokey")
        self.assertEqual(w.classify(3, "no answer from the Console: timed out")[0], "other:network")

    def test_every_line_passes_the_hub_list_prefix_and_has_no_pipe(self):
        for code, out in ((1, LIMIT), (1, "HTTP 401 x"), (1, "HTTP 502 a | b"), (2, "no key"), (3, "no answer")):
            line = w.classify(code, out)[1]
            self.assertRegex(line, r"^Job: ")
            self.assertNotIn("\n", line)
        self.assertNotIn(" | ", w.classify(1, "HTTP 502 a | b")[1].replace("a | b", ""))


class Run(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        (self.d / "fake_probe.py").write_text(FAKE_PROBE)
        rec = self.d / "fake_record.sh"
        rec.write_text(FAKE_RECORD)
        rec.chmod(0o755)
        self.state = self.d / "state.json"
        self.log = self.d / "watch.log"

    def answer(self, code, out):
        (self.d / "code").write_text(str(code))
        (self.d / "out").write_text(out)

    def go(self, *extra):
        return subprocess.run(
            [sys.executable, "-I", TOOL, "run", "--probe", str(self.d / "fake_probe.py"), "--record", str(self.d / "fake_record.sh"),
             "--state", str(self.state), "--log", str(self.log), "--retry-wait", "0", *extra],
            capture_output=True, text=True)

    def recorded(self):
        p = self.d / "recorded"
        return p.read_text().splitlines() if p.exists() else []

    def test_the_first_usage_limit_raises_exactly_one_line_and_exits_1(self):
        self.answer(1, LIMIT)
        r = self.go()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        rec = self.recorded()
        self.assertEqual(len(rec), 1)
        self.assertTrue(rec[0].startswith("inbox Job: [console-probe] Console workspace usage limit"))
        self.assertIn("2026-12-01 at 00:00 UTC", rec[0])
        self.assertEqual(json.loads(self.state.read_text())["kind"], "limit:2026-12-01")

    def test_the_same_failure_the_next_day_adds_nothing(self):
        self.answer(1, LIMIT)
        self.go()
        r = self.go()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(self.recorded()), 1)
        self.assertIn("no new line", self.log.read_text())

    def test_a_different_failure_ticks_the_old_line_and_raises_a_new_one(self):
        self.answer(1, LIMIT)
        self.go()
        self.answer(1, "HTTP 401 invalid x-api-key")
        self.go()
        rec = self.recorded()
        self.assertEqual(len(rec), 3)
        self.assertTrue(rec[1].startswith("tick [console-probe] "))
        self.assertTrue(rec[2].startswith("inbox Job: [console-probe] Console worker key is rejected"))
        self.assertEqual(json.loads(self.state.read_text())["kind"], "key:401")

    def test_a_200_ticks_the_line_clears_the_state_and_exits_0(self):
        self.answer(1, LIMIT)
        self.go()
        self.answer(0, "HTTP 200 OK: the Console key answers")
        r = self.go()
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self.recorded()[-1].startswith("tick [console-probe] "))
        self.assertFalse(self.state.exists())

    def test_after_a_clear_the_next_failure_raises_again(self):
        self.answer(1, LIMIT)
        self.go()
        self.answer(0, "HTTP 200 OK")
        self.go()
        self.answer(1, LIMIT)
        self.go()
        self.assertEqual([x.split(" ", 1)[0] for x in self.recorded()], ["inbox", "tick", "inbox"])

    def test_a_healthy_key_with_no_earlier_failure_writes_nothing(self):
        self.answer(0, "HTTP 200 OK")
        r = self.go()
        self.assertEqual((r.returncode, self.recorded(), self.state.exists()), (0, [], False))

    def test_one_network_blip_is_retried_and_not_raised(self):
        self.answer(3, "no answer from the Console: timed out")
        r = self.go()
        self.assertEqual(int((self.d / "calls").read_text()), 2)
        self.assertEqual(r.returncode, 1)
        self.assertIn("got no answer from the Console twice", self.recorded()[0])

    def test_a_line_that_could_not_be_queued_is_not_recorded_as_raised(self):
        (self.d / "record-fails").write_text("")
        self.answer(1, LIMIT)
        r = self.go()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.state.exists())
        (self.d / "record-fails").unlink()
        self.go()
        self.assertTrue(self.state.exists())

    def test_a_dry_run_queues_nothing_and_writes_nothing(self):
        self.answer(1, LIMIT)
        r = self.go("--dry-run")
        self.assertEqual((self.recorded(), self.state.exists(), self.log.exists()), ([], False, False))
        self.assertIn("would run: muse_poll_record.sh inbox", r.stdout)

    def test_the_run_never_prints_more_than_the_probe_printed(self):
        self.answer(1, "HTTP 401 bad key [key] given")
        r = self.go()
        self.assertNotIn("invented", r.stdout + r.stderr)


class Header(unittest.TestCase):
    def test_script_header_has_a_use_when_line_for_the_tools_catalog(self):
        self.assertIn("Use when:", (w.__doc__ or ""))


if __name__ == "__main__":
    unittest.main()
