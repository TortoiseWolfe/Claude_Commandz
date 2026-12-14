"""Tests for docker_down_watch.py (Claude_Commandz issue 213): a fake engine program and a fake clock; nothing touches real Docker."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "docker_down_watch.py"
MIN = 60


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ddw-")
        self.dir = Path(self.tmp.name)
        self.mode = self.dir / "mode"
        self.fake = self.dir / "fake-docker"
        self.fake.write_text('#!/bin/sh\ncase "$(cat "%s")" in\n  up) echo 27.0.1 ;;\n  hang) sleep 5 ;;\n  *) echo "Cannot connect to the Docker daemon" >&2; exit 1 ;;\nesac\n' % self.mode)
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.state = self.dir / "state.json"
        self.t = 1_000_000
        self.set("up")

    def tearDown(self):
        self.tmp.cleanup()

    def set(self, mode):
        self.mode.write_text(mode)

    def run_check(self, minutes_later=0, **extra):
        self.t += minutes_later * MIN
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DOCKER_WATCH_STATE": str(self.state), "DOCKER_WATCH_DOCKER": str(self.fake),
               "DOCKER_WATCH_NOW": str(self.t), "DOCKER_WATCH_TIMEOUT": "1", "HOME": str(self.dir)}
        env.update(extra)
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--check"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_an_engine_that_answers_prints_nothing(self):
        self.assertEqual(self.run_check(), "")
        self.assertEqual(self.run_check(10), "")

    def fail_three_times(self):
        """Three failed probes three minutes apart (a real outage is confirmed after three failures); the run starts at the first."""
        self.assertEqual(self.run_check(), "")
        self.assertEqual(self.run_check(3), "")
        self.assertEqual(self.run_check(3), "")

    def current(self):
        return json.loads(self.state.read_text())

    def test_down_under_thirty_minutes_prints_nothing(self):
        self.run_check()
        self.set("down")
        self.fail_three_times()
        self.assertEqual(self.run_check(5), "")
        self.assertEqual(self.run_check(20), "")

    def test_down_thirty_minutes_is_named_once(self):
        self.set("down")
        self.fail_three_times()  # the run starts at the first failure; the third confirms it
        out = self.run_check(26)
        self.assertTrue(out.startswith("docker: "), out)
        self.assertIn("32 minutes", out)
        self.assertEqual(self.run_check(10), "")  # the same outage is not named again
        self.assertEqual(self.run_check(60), "")

    def test_a_recovery_clears_it_and_the_next_outage_is_named_again(self):
        self.set("down")
        self.fail_three_times()
        self.assertTrue(self.run_check(30).startswith("docker: "))
        self.set("up")
        self.assertEqual(self.run_check(5), "")
        self.set("down")
        self.assertEqual(self.run_check(5), "")
        self.assertEqual(self.run_check(3), "")
        self.assertEqual(self.run_check(3), "")
        self.assertTrue(self.run_check(40).startswith("docker: "))

    def test_two_failures_are_not_enough_to_be_down(self):
        self.set("down")
        self.run_check()
        self.run_check(3)
        self.assertIsNone(self.current()["down_since"])
        self.assertEqual(self.current()["fails"], 2)
        self.set("up")
        self.assertEqual(self.run_check(60), "")  # it answers again: the run ends without a line

    def test_a_slow_engine_is_never_called_down(self):
        # 14 Dec 2026: a loaded machine answered docker info slowly and the probe called it down.
        self.set("hang")
        for _ in range(12):  # 36 minutes of slow answers
            self.assertEqual(self.run_check(3), "")
        self.assertIsNone(self.current()["down_since"])
        self.assertFalse(self.current()["named"])
        self.assertEqual(self.current()["fails"], 0)

    def test_a_slow_engine_that_then_answers_leaves_no_outage(self):
        self.set("hang")
        for _ in range(8):
            self.run_check(3)
        self.set("up")
        self.assertEqual(self.run_check(3), "")
        self.assertIsNone(self.current()["bad_since"])
        self.assertEqual(self.current()["fails"], 0)

    def test_slow_answers_between_failures_do_not_hide_a_real_outage(self):
        self.set("down")
        self.run_check()
        self.set("hang")
        self.run_check(3)
        self.set("down")
        self.run_check(3)
        self.run_check(3)
        self.assertEqual(self.current()["fails"], 3)
        self.assertTrue(self.run_check(30).startswith("docker: "))

    def test_an_engine_that_hangs_for_an_hour_counts_as_down(self):
        self.set("hang")
        self.run_check()
        self.assertEqual(self.run_check(31), "")  # a slow half hour is not enough
        self.assertEqual(self.run_check(20), "")
        out = self.run_check(10)  # an unbroken hour with no answer at all
        self.assertTrue(out.startswith("docker: "), out)

    def test_an_older_state_file_that_says_down_still_names_it(self):
        self.set("down")
        self.state.write_text(json.dumps({"checked": 0, "last_up": 999000, "down_since": 1_000_000 - 40 * MIN, "named": False}))
        self.assertTrue(self.run_check().startswith("docker: "))

    def test_the_probe_is_throttled(self):
        self.set("down")
        self.run_check()
        self.set("up")
        self.assertEqual(self.run_check(1), "")  # inside the 120 seconds: no probe, so the state still says the run is on
        self.assertEqual(self.current()["bad_since"], 1000000)
        self.run_check(3)  # past the throttle: the probe sees the engine up
        self.assertIsNone(self.current()["bad_since"])

    def test_the_limit_can_be_changed(self):
        self.set("down")
        extra = dict(DOCKER_WATCH_MINUTES="10", DOCKER_WATCH_FAILS="1")
        self.run_check(**extra)
        self.assertTrue(self.run_check(11, **extra).startswith("docker: "))

    def test_no_docker_program_is_left_alone(self):
        self.assertEqual(self.run_check(DOCKER_WATCH_DOCKER="", PATH=str(self.dir)), "")
        self.assertFalse(self.state.exists())

    def test_a_broken_state_file_starts_over_and_never_fails(self):
        self.state.write_text("{not json")
        self.assertEqual(self.run_check(), "")
        self.assertIn('"last_up"', self.state.read_text())

    def test_status_reads_without_changing_anything(self):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DOCKER_WATCH_STATE": str(self.state), "HOME": str(self.dir)}
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--status"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.stdout.strip(), "docker watch: no reading yet")
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
