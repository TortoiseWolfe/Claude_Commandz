"""gh_room.py: a background GitHub reader skips its turn when the hour's requests run low, and through the release window.

Every call to gh is a fake: no test reaches GitHub, and the saved reading lives in a fresh folder.
"""
import datetime
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tmpdirs import fresh_dir  # noqa: E402
import gh_room  # noqa: E402
import lane_board as lb  # noqa: E402

NOW = 1798087000.0          # Wed 23 Dec 2026, outside every hold


def at(stamp):
    return datetime.datetime.fromisoformat(stamp).timestamp()


def fake(remaining, reset=int(NOW) + 1800, status="200 OK", etag='W/"abc"'):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        head = "HTTP/2.0 %s\r\nEtag: %s\r\nX-Ratelimit-Remaining: %d\r\nX-Ratelimit-Reset: %d\r\n\r\n{}" % (status, etag, remaining, reset)
        return subprocess.CompletedProcess(cmd, 1 if status.startswith("304") else 0, stdout=head, stderr="")
    run.calls = calls
    return run


class Room(unittest.TestCase):
    def setUp(self):
        self.dir = fresh_dir()
        patch = mock.patch.dict(os.environ, {"GH_ROOM_STATE": os.path.join(str(self.dir), "gh-room.json"), "GH": "gh"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_takes_the_turn_above_the_floor_and_skips_below_it(self):
        self.assertTrue(gh_room.check(now=NOW, run=fake(1500))[0])
        os.remove(gh_room.state_path())
        ok, why = gh_room.check(now=NOW, run=fake(1499))
        self.assertFalse(ok)
        self.assertIn("1499 requests left", why)

    def test_a_bulk_job_counts_what_it_will_spend(self):
        self.assertFalse(gh_room.check(need=600, now=NOW, run=fake(2000))[0])

    def test_one_reading_is_shared_for_a_minute_then_asked_again_with_its_etag(self):
        run = fake(4000)
        gh_room.check(now=NOW, run=run)
        gh_room.check(now=NOW + 59, run=run)
        self.assertEqual(len(run.calls), 1)
        later = fake(4000, status="304 Not Modified")
        self.assertTrue(gh_room.check(now=NOW + 61, run=later)[0])
        self.assertIn('If-None-Match: W/"abc"', later.calls[0])

    def test_a_reading_from_before_the_reset_is_not_reused(self):
        gh_room.check(now=NOW, run=fake(0, reset=int(NOW) + 5))
        self.assertTrue(gh_room.check(now=NOW + 10, run=fake(5000))[0])

    def test_a_reading_taken_with_another_gh_is_not_reused(self):
        gh_room.check(now=NOW, run=fake(10))
        self.assertTrue(gh_room.check(now=NOW, run=fake(5000), gh="/tmp/other-gh")[0])

    def test_unreadable_means_take_the_turn(self):
        def broken(cmd, **kw):
            raise OSError("no gh")
        self.assertEqual(gh_room.check(now=NOW, run=broken), (True, ""))

        def noise(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, stdout="no headers here", stderr="")
        self.assertTrue(gh_room.check(now=NOW, run=noise)[0])

    def test_release_window_holds_2_to_5_am_eastern_and_asks_github_nothing(self):
        run = fake(5000)
        for stamp in ("2026-12-26T02:00:00-05:00", "2026-12-26T03:05:00-05:00", "2026-12-26T04:59:59-05:00"):
            self.assertFalse(gh_room.check(now=at(stamp), run=run)[0], stamp)
        self.assertEqual(run.calls, [])
        with mock.patch.object(gh_room.time, "time", return_value=at("2026-12-26T03:00:00-05:00")):
            self.assertEqual(gh_room.main(["hold"]), 75)
        with mock.patch.object(gh_room.time, "time", return_value=NOW):
            self.assertEqual(gh_room.main(["hold"]), 0)
        for stamp in ("2026-12-26T01:59:59-05:00", "2026-12-26T05:00:00-05:00"):
            self.assertTrue(gh_room.check(now=at(stamp), run=run)[0], stamp)

    def test_command_line_exits_75_to_skip(self):
        with mock.patch.object(gh_room, "check", return_value=(False, "skipped: why")):
            self.assertEqual(gh_room.main(["check", "--quiet"]), 75)
        with mock.patch.object(gh_room, "check", return_value=(True, "")):
            self.assertEqual(gh_room.main(["check"]), 0)


class BoardKeepsGitHubAnswers(unittest.TestCase):
    """The 5-minute refresh ran `tick --full`, which threw away every saved GitHub answer and asked again."""

    def setUp(self):
        self.home = fresh_dir()
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "LANE_BOARD_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def saved(self, keep_github):
        out = Path(str(self.home)) / "board"
        out.mkdir(exist_ok=True)
        (out / "cache.json").write_text('{"intake_prs": {"o/r": 1}, "lanes": {"x": 1}, "gauges": {"harmonic_egg": {"count": 3}, "other": 1}}')
        seen = {}

        def stop(now_ts, cache, **kw):
            seen.update(cache)
            raise StopIteration
        with mock.patch.object(lb, "collect_lanes", stop), self.assertRaises(StopIteration):
            lb.tick(str(out), full=True, keep_github=keep_github, now=NOW)
        return seen

    def test_full_alone_forgets_and_keep_github_remembers_only_githubs_answers(self):
        self.assertEqual(self.saved(False), {})
        self.assertEqual(self.saved(True), {"intake_prs": {"o/r": 1}, "gauges": {"harmonic_egg": {"count": 3}}})

    def test_room_is_asked_only_when_a_reader_is_about_to_use_github_and_once(self):
        with mock.patch.object(lb.gh_room, "check", return_value=(False, "skipped: why")) as check:
            runner = lb._WhenRoom()
            self.assertEqual(check.call_count, 0)
            self.assertEqual(runner(["gh", "api", "x"]).returncode, gh_room.SKIP)
            self.assertTrue(runner.skipped)
            self.assertEqual(check.call_count, 1)


if __name__ == "__main__":
    unittest.main()
