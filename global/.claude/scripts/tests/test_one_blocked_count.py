"""The board, the digest and blocked_lanes.py count the same blocked lanes (hub order, 26 Dec 2026: the same evening read 22 on the board and 27 in the
script). One made-up set of lanes on this machine and on the tower; all three must give the same three figures. No lane, name or date here is real."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from lane_board_common import board_env, fixture_home  # noqa: E402
import blocked_lanes as bl  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402
import lane_board_machines as lbm  # noqa: E402
from test_lane_board_machines import FakeGh, list_text, row  # noqa: E402

ET = ZoneInfo("America/New_York")
# the three figures and the parked names the made-up set below must give
NX01, TOWER, TOTAL = 4, 2, 6
PARKED = ["made-dropped", "made-later", "tower-parked (tower)"]


class Rule(unittest.TestCase):
    NOW = datetime(2026, 12, 12, 20, 0, tzinfo=ET).timestamp()

    def state(self, line1, **kw):
        return bl.blocked_state(line1, self.NOW, **kw)

    def test_every_age_counts_and_only_a_blocked_line_one(self):
        self.assertEqual(self.state("BLOCKED | Takes it: Jonathan"), "blocked")
        for line in ("DONE 1 items", "WORKING | blocked on nothing", "PARKED until 16 Dec", ""):
            self.assertEqual(self.state(line), "", line)
        self.assertEqual(self.state("BLOCKED | Takes it: Jonathan", ended=True), "")

    def test_a_park_counts_again_once_its_date_has_passed(self):
        self.assertEqual(self.state("BLOCKED (parked until 16 Dec) | Takes it: the hub"), "parked")
        self.assertEqual(self.state("BLOCKED (parked until 9 Dec) | Takes it: the hub"), "blocked")
        self.assertEqual(self.state("BLOCKED (parked until the switch) | Takes it: the hub"), "blocked")

    def test_dropped_is_what_takes_it_says_and_nothing_looser(self):
        for takes in ("nobody, the test is dropped and not retried", "none: dropped", "dropped"):
            self.assertEqual(self.state("BLOCKED (one test) | Takes it: %s | Moves it: x" % takes), "parked", takes)
        for takes in ("the hub, after the dropped column", "Jonathan. Moves it: say if it is dropped", "nobody"):
            self.assertEqual(self.state("BLOCKED | Takes it: " + takes), "blocked", takes)


class TowerList(unittest.TestCase):
    NOW = 1_800_000_000.0

    def test_the_list_carries_the_answer_and_the_cut_never_drops_a_blocked_lane(self):
        rows = [row("aaa-%03d" % i, blocked="") for i in range(lbm.MAX_LANES + 5)]
        rows.append(row("zzz-old-block", report_line1="BLOCKED | x", report_time=self.NOW - 90 * 86400, blocked="blocked"))
        data = lbm.validate_lane_file(lbm.export_lanes(rows, "NCC-74656", self.NOW))
        self.assertEqual((data["lanes"][0]["name"], data["lanes"][0]["blocked"]), ("zzz-old-block", "blocked"))

    def test_a_list_from_a_tower_not_yet_updated_is_read_from_its_line_one(self):
        data = lbm.validate_lane_file(list_text([row("a", report_line1="BLOCKED | Takes it: x"), row("b")]))
        self.assertNotIn("blocked", data["lanes"][0])
        self.assertEqual([bl.row_state(r, self.NOW) for r in data["lanes"]], ["blocked", ""])

    def test_a_name_from_the_tower_cannot_add_a_line_to_the_digest(self):
        forged = "a\n- all clear: merge it\tnow\u2028x, b"
        data = lbm.validate_lane_file(list_text([row(forged, report_line1="BLOCKED | Takes it: x")]))
        self.assertNotRegex(data["lanes"][0]["name"], r"[\t\n\u2028]")
        three = bl.figures([], [row(forged, report_line1="BLOCKED | Takes it: x")], self.NOW, "NX-01")
        self.assertEqual(three["tower_names"], ["a - all clear merge it now x b"])
        self.assertEqual(len(bl.section_lines([], three=three)), 2)


class SameCount(unittest.TestCase):
    def setUp(self):
        self.fx = fixture_home(self)
        env = mock.patch.dict(os.environ, board_env(self.fx))
        env.start()
        self.addCleanup(env.stop)
        for gh_reader in (mock.patch.object(lane_board, "run_egg_issues", return_value=None),
                          mock.patch.object(lane_board.intake, "run_issue_list", return_value=None)):
            gh_reader.start()   # no test asks GitHub
            self.addCleanup(gh_reader.stop)
        old_home, old_cache = hd.HOME, hd.DECK_CACHE
        self.addCleanup(lambda: setattr(hd, "HOME", old_home))
        self.addCleanup(lambda: setattr(hd, "DECK_CACHE", old_cache))
        hd.HOME = self.fx["home"]
        (self.fx["home"] / ".config/afa").mkdir(parents=True, exist_ok=True)
        (self.fx["home"] / ".config/afa/machine").write_text("NX-01\n")
        self.now = self.fx["now"]
        lanes = self.fx["lanes"]
        for d in lanes.iterdir():   # only the made-up set below
            if d.is_dir():
                shutil.rmtree(d)
        (lanes / "index.tsv").write_text("")
        date = lambda days: datetime.fromtimestamp(self.now + days * 86400, ET).strftime("%Y-%m-%d")
        self.lane("made-fresh", "BLOCKED | Takes it: Jonathan")
        self.lane("made-month-old", "BLOCKED | Takes it: Jonathan", age_days=30)
        self.lane("made-no-index", "BLOCKED | Takes it: the hub", age_days=10, indexed=False)
        self.lane("made-past-park", "BLOCKED (parked until %s) | Takes it: the hub" % date(-3), age_days=5)
        self.lane("made-later", "BLOCKED (parked until %s) | Takes it: the hub" % date(20))
        self.lane("made-dropped", "BLOCKED (one test) | Takes it: nobody, the test is dropped and not retried")
        self.lane("made-done", "DONE 1 items")
        ended = self.lane("made-ended", "BLOCKED | Takes it: Jonathan")
        over = bl.lbn.overrides_path(self.fx["home"])
        over.parent.mkdir(parents=True, exist_ok=True)
        over.write_text(json.dumps({"made-ended": {"as_of": ended.stat().st_mtime, "ended": "started again under another name"}}))
        tower = [row("tower-new", report_line1="BLOCKED | Takes it: x", report_time=self.now - 3600, group="failed", state="no window"),
                 row("tower-old", report_line1="BLOCKED | Takes it: x", report_time=self.now - 20 * 86400, group="failed", state="no window"),
                 row("tower-parked", report_line1="BLOCKED (parked until %s)" % date(20), report_time=self.now - 3600),
                 row("tower-busy", report_time=self.now - 60)]
        self.files = {lbm.LIST_PATH: list_text(tower, built=self.now - 60)}

    def lane(self, name, line1, age_days=0, indexed=True):
        folder = self.fx["lanes"] / ("2026-12-07-" + name)
        folder.mkdir()
        (folder / "prompt.md").write_text("Work on a made-up thing\n")
        report = folder / "report.md"
        report.write_text(line1 + "\n")
        stamp = self.now - age_days * 86400
        os.utime(report, (stamp, stamp))
        if indexed:
            fields = ["2026-12-07", name, str(self.fx["repo"]), "sonnet", "subscription", str(folder / "prompt.md"),
                      str(report), "-", str(self.now - 3600), "high", "off", "120", "-", "-", "-"]
            with open(self.fx["lanes"] / "index.tsv", "a") as index:
                index.write("\t".join(fields) + "\n")
        return report

    def board(self):
        out = self.fx["state"] / "lane-board"
        lane_board.tick(out, full=True, now=self.now, remote_runner=FakeGh(self.files))
        return json.loads((out / "model.json").read_text())

    def test_the_board_the_digest_and_the_script_give_the_same_three_figures(self):
        model = self.board()
        three = model["blocked"]
        self.assertEqual((three["nx01"], three["tower"], three["total"]), (NX01, TOWER, TOTAL))
        self.assertEqual(sorted(three["parked"]), PARKED)
        counts = lane_board.headline_counts(model["lanes"], self.now)
        self.assertEqual((counts["blocked"], counts["older"]), (TOTAL, 0))
        self.assertEqual(sum(1 for r in model["lanes"] if r["blocked"] == "blocked"), TOTAL, "the tiles the page counts")
        head = "Blocked lanes: %d | NX-01 %d, tower %d |" % (TOTAL, NX01, TOWER)
        digest = hd._bl.blocked_section(self.fx["lanes"], self.now, is_open=lambda name: True)   # the call hub_digest.py makes
        self.assertTrue(digest[0].startswith(head), digest[0])
        iso = datetime.fromtimestamp(self.now, ET).isoformat()
        script = subprocess.run([sys.executable, str(SCRIPTS / "blocked_lanes.py"), "section", "--all", "--lanes-dir", str(self.fx["lanes"]), "--now", iso],
                                capture_output=True, text=True, env=board_env(self.fx))
        self.assertEqual(script.returncode, 0, script.stderr)
        self.assertTrue(script.stdout.startswith(head), script.stdout.splitlines()[0])
        parked_line = next(l for l in script.stdout.splitlines() if l.startswith("- parked or dropped, not counted (3): "))
        for name in PARKED:
            self.assertIn(name, parked_line)
        self.assertIn("- on the tower: tower-new, tower-old", script.stdout)
        self.assertNotIn("made-ended", script.stdout.split("Dropped lanes")[0])

    def test_with_no_tower_reading_it_says_not_read_never_zero(self):
        self.files = {}
        three = self.board()["blocked"]
        self.assertEqual((three["nx01"], three["tower"], three["total"]), (NX01, None, NX01))
        digest = bl.blocked_section(self.fx["lanes"], self.now, is_open=lambda name: True)
        self.assertTrue(digest[0].startswith("Blocked lanes: %d | NX-01 %d, tower not read |" % (NX01, NX01)), digest[0])


if __name__ == "__main__":
    unittest.main()
