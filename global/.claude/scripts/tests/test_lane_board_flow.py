"""Cache and tick-envelope tests use only the fictional lane-board fixture."""

import fcntl
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from lane_board_common import board_env, fixture_home  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402


SPEND = {"hub": {"usd": 0.0}, "lanes": [], "total": 0.0}


class LaneBoardFlowTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture_home(self)
        self.env = mock.patch.dict(os.environ, board_env(self.fx))
        self.env.start()
        self.addCleanup(self.env.stop)
        for gh_reader in (mock.patch.object(lane_board, "run_egg_issues", return_value=None),
                          mock.patch.object(lane_board.intake, "run_issue_list", return_value=None)):
            gh_reader.start()   # no test asks GitHub
            self.addCleanup(gh_reader.stop)
        old_home, old_cache = hd.HOME, hd.DECK_CACHE
        self.addCleanup(lambda: setattr(hd, "HOME", old_home))
        self.addCleanup(lambda: setattr(hd, "DECK_CACHE", old_cache))
        hd.HOME = self.fx["home"]
        hd.DECK_CACHE = self.fx["state"] / "deck-cards-cache.json"
        self.out = self.fx["state"] / "lane-board"

    def test_quiet_tick_and_individual_source_changes(self):
        now = self.fx["now"]
        with (mock.patch.object(lane_board.lb, "brief", wraps=lane_board.lb.brief) as brief,
              mock.patch.object(lane_board.lb, "recycle_point", return_value=120) as recycle,
              mock.patch.object(lane_board, "run_spend", return_value=SPEND) as spend,
              mock.patch.object(hd, "deck_read_dues", wraps=hd.deck_read_dues) as deck_read):
            lane_board.tick(self.out, full=True, now=now)
            self.assertGreater(brief.call_count, 0)
            first_html = (self.out / "board.html").read_bytes()
            first_mtime = (self.out / "board.html").stat().st_mtime_ns

            brief.reset_mock()
            recycle.reset_mock()
            spend.reset_mock()
            lane_board.tick(self.out, now=now + 60)
            self.assertEqual(brief.call_count, 0)
            self.assertEqual(recycle.call_count, 0)
            spend.assert_not_called()
            deck_read.assert_not_called()
            self.assertEqual((self.out / "board.html").read_bytes(), first_html)
            self.assertEqual((self.out / "board.html").stat().st_mtime_ns, first_mtime)
            model = json.loads((self.out / "model.json").read_text())
            self.assertEqual(model["checked_at"], now + 60)
            self.assertEqual(model["built_at"], now)

            report = self.fx["lanes"] / "2026-12-07-idle-fixture" / "report.md"
            report.write_text("DONE changed fixture report\n")
            lane_board.tick(self.out, now=now + 120)
            self.assertEqual([call.args[0] for call in brief.call_args_list], ["idle-fixture"])

            brief.reset_mock()
            window = self.fx["tmux"] / "working-fixture.window"
            window.write_text(f"working-fixture {now + 1} claude\n")
            lane_board.tick(self.out, now=now + 180)
            self.assertEqual([call.args[0] for call in brief.call_args_list], ["working-fixture"])

            brief.reset_mock()
            recycle.reset_mock()
            index = self.fx["state"] / "lanes" / "index.tsv"
            rows = index.read_text().splitlines()
            rows = [row.replace("\t120\t", "\t121\t", 1) if "\tworking-fixture\t" in row else row
                    for row in rows]
            index.write_text("\n".join(rows) + "\n")
            lane_board.tick(self.out, now=now + 240)
            self.assertEqual([call.args[0] for call in brief.call_args_list], ["working-fixture"])
            recycle.assert_called_once_with("working-fixture")

            brief.reset_mock()
            recycle.reset_mock()
            os.utime(index, None)
            lane_board.tick(self.out, now=now + 300)
            self.assertEqual(brief.call_count, 0)
            recycle.assert_not_called()

            brief.reset_mock()
            spend.reset_mock()
            lane_board.tick(self.out, full=True, now=now + 360)
            self.assertGreater(brief.call_count, 0)
            spend.assert_called_once()

    def test_model_carries_the_intake_with_tickets_flags_and_openings(self):
        now = self.fx["now"]
        handoff = self.fx["home"] / ".claude" / "state" / "hub-handoff-fixture.md"
        action = ("Ask: May the fixture action run? About: A made-up action waits. Changes: action: waiting -> run "
                  "Pick: yes Why: the fixture needs it Yes does: it runs, and you'd lose nothing Undo: run it back")
        handoff.write_text(f"## Waiting on Jonathan, in order\n1. {action}\n2. A thin fixture line\n")
        made_up = [{"number": 7, "title": "made-up outage", "labels": ["outage"], "created_at": "2026-12-01T00:00:00Z", "url": "https://example.test/7"},
                   {"number": 8, "title": "made-up chore", "labels": [], "created_at": "2026-11-20T00:00:00Z", "url": "https://example.test/8"}]
        with (mock.patch.object(lane_board.intake, "run_issue_list", return_value=made_up),
              mock.patch.object(lane_board, "run_spend", return_value=SPEND)):
            lane_board.tick(self.out, full=True, now=now)
        model = json.loads((self.out / "model.json").read_text())
        block = model["intake"]
        self.assertEqual({s["key"] for s in block["sources"]} >= {"harmonic-egg", "deck"}, True)
        flags = {t["id"]: t["flag"] for t in block["tickets"]}
        self.assertEqual(flags["harmonic-egg-7"], "P0")
        self.assertEqual(flags["harmonic-egg-8"], "P2")
        self.assertEqual(flags["claude-commandz-8"], "P4")
        self.assertGreaterEqual(block["opening"], 0)
        self.assertEqual(block["slots"], 10)   # the shipped rule file since PR 478
        self.assertEqual(model["needs"], [{"n": 1, "text": action}])
        self.assertEqual([w["n"] for w in model["needs_writing"] if "n" in w], [2])

    def test_throttle_lane_override_lock_off_and_private_modes(self):
        now = self.fx["now"]
        with (mock.patch.object(lane_board, "run_spend", return_value=SPEND),
              mock.patch.object(lane_board.lb, "recycle_point", return_value=120)):
            lane_board.tick(self.out, full=True, now=now)
            page = self.out / "board.html"
            before = page.read_bytes()
            with mock.patch.object(lane_board.lb, "brief", wraps=lane_board.lb.brief) as brief:
                lane_board.tick(self.out, now=now + 30)
                brief.assert_not_called()
                self.assertEqual(page.read_bytes(), before)

                report = self.fx["lanes"] / "2026-12-07-idle-fixture" / "report.md"
                report.write_text("DONE lane override fixture\n")
                lane_board.tick(self.out, lane="idle-fixture", now=now + 31)
                self.assertEqual([call.args[0] for call in brief.call_args_list], ["idle-fixture"])

            with (self.out / "lock").open("a+") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                before = page.read_bytes()
                lane_board.tick(self.out, full=True, now=now + 500)
                self.assertEqual(page.read_bytes(), before)

        for path in (self.out / "board.html", self.out / "model.json",
                     self.out / "cache.json", self.out / "lock"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)

        os.environ["LANE_BOARD_OFF"] = "1"
        self.addCleanup(os.environ.pop, "LANE_BOARD_OFF", None)
        disabled = self.fx["state"] / "disabled"
        self.assertEqual(lane_board.tick(disabled, full=True, now=now), 0)
        self.assertFalse(disabled.exists())

    def test_full_tick_keeps_the_history_it_has_recorded(self):
        # lane_board_task runs tick --full every 5 minutes; a full tick refetches but must not wipe the first reading of the In total
        now = self.fx["now"]
        with (mock.patch.object(lane_board, "run_spend", return_value=SPEND),
              mock.patch.object(lane_board.lb, "recycle_point", return_value=120)):
            lane_board.tick(self.out, full=True, now=now)
            cache = json.loads((self.out / "cache.json").read_text())
            cache.setdefault("intake_hist", {})["_total"] = [{"t": now - 3 * 3600, "n": 7}]
            (self.out / "cache.json").write_text(json.dumps(cache))
            lane_board.tick(self.out, full=True, now=now + 300)
            kept = json.loads((self.out / "cache.json").read_text())["intake_hist"]["_total"]
        self.assertEqual(kept[0], {"t": now - 3 * 3600, "n": 7})

    def test_failed_render_leaves_previous_page_whole_and_corrupt_cache_recovers(self):
        now = self.fx["now"]
        with (mock.patch.object(lane_board, "run_spend", return_value=SPEND),
              mock.patch.object(lane_board.lb, "recycle_point", return_value=120)):
            lane_board.tick(self.out, full=True, now=now)
            page = self.out / "board.html"
            original = page.read_bytes()
            report = self.fx["lanes"] / "2026-12-07-idle-fixture" / "report.md"
            report.write_text("DONE render failure fixture\n")
            with mock.patch.object(lane_board, "render_html", side_effect=RuntimeError("fixture failure")):
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    lane_board.tick(self.out, now=now + 60)
            self.assertEqual(page.read_bytes(), original)
            (self.out / "cache.json").write_text("{")
            lane_board.tick(self.out, full=True, now=now + 120)
            self.assertIn(b"Lane board", page.read_bytes())

    def test_quiet_tick_stays_under_one_second_for_fifty_lanes(self):
        index = self.fx["state"] / "lanes" / "index.tsv"
        rows = index.read_text().splitlines()
        base = next(row for row in rows if "\tdone-fixture\t" in row).split("\t")
        for number in range(50 - len(rows)):
            name = f"headless-{number:02d}"
            folder = self.fx["state"] / "lanes" / f"2026-12-07-{name}"
            folder.mkdir()
            prompt = folder / "prompt.md"
            report = folder / "report.md"
            prompt.write_text("Synthetic prompt without card references.\n")
            report.write_text("DONE synthetic fixture\n")
            (folder / "out.log").write_text("finished\nexit 0\n")
            row = list(base)
            row[1], row[2], row[4] = name, str(self.fx["repo"]), "codex"
            row[5], row[6], row[7] = str(prompt), str(report), "-"
            rows.append("\t".join(row))
        index.write_text("\n".join(rows) + "\n")
        now = self.fx["now"]
        with (mock.patch.object(lane_board, "run_spend", return_value=SPEND),
              mock.patch.object(lane_board.lb, "recycle_point", return_value=120)):
            lane_board.tick(self.out, full=True, now=now)
            start = time.perf_counter()
            lane_board.tick(self.out, now=now + 60)
        self.assertLess(time.perf_counter() - start, 1.0)
        self.assertLess((self.out / "board.html").stat().st_size, 150_000)


if __name__ == "__main__":
    unittest.main()
