"""One list of the states that say a lane is finished: report_line.FINISHED owns it, and every reader that asks "is this lane finished?" uses it.

Before, the container check, the board's group, the notes ledger and the dropped-lane check each spelled their own set, and the sets differed
(a lane that ended MERGED was finished for the board but not for the container check). Every report line here is invented text.
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import blocked_lanes as bl  # noqa: E402
import idle_lane_containers as ilc  # noqa: E402
import lane_board  # noqa: E402
import notes_ledger as nl  # noqa: E402
import report_line as rl  # noqa: E402

OWNER = "report_line.py"
# coop_scrubber keeps every word the fleet writes first on line 1 (finished or not) so it never masks one: a wider list for another job.
OTHER_JOB = ("coop_scrubber.py",)
# Two of the finished words next to each other in a string list or tuple: a second spelling of the set.
SECOND_LIST = re.compile(r"""["'](?:DONE|MERGED|QUEUE EMPTY|EMPTY)["']\s*,\s*["'](?:DONE|MERGED|QUEUE EMPTY|EMPTY|QUEUE)["']""")


def scripts_with_a_second_finished_list(folder, allowed=(OWNER,)):
    """-> 'file:line' for each script outside `allowed` with a line that lists two finished words side by side (comment lines are not counted)."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name in allowed:
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if SECOND_LIST.search(line) and not line.lstrip().startswith("#"):
                found.append("%s:%d" % (path.name, number))
    return found


class OneFinishedListTest(unittest.TestCase):
    def test_every_finished_state_is_a_state_report_line_knows(self):
        self.assertTrue(set(rl.FINISHED) <= set(rl.STATES))

    def test_the_container_check_counts_every_finished_state(self):
        for word in rl.FINISHED:
            r = ilc.classify([("x-box", 1)], {"l": "x-box"}, {"l": ("idle", word)})[0]
            self.assertEqual(r["verdict"], "FREE", word)

    def test_the_board_calls_a_stopped_lane_with_any_finished_state_idle(self):
        for word in rl.FINISHED:
            self.assertEqual(lane_board._group("stopped", word, "", "written"), "idle", word)
        self.assertEqual(lane_board._group("stopped", "FAILED", "", "written"), "failed")

    def test_the_notes_ledger_calls_any_finished_state_done(self):
        for word in rl.FINISHED:
            self.assertEqual(nl.lane_state(word + " 3 items")[0], "DONE", word)
        self.assertEqual(nl.lane_state("WORKING 2:00 PM | building")[0], "STARTED")

    def test_the_dropped_lane_check_does_not_drop_a_finished_lane(self):
        for word in rl.FINISHED:
            self.assertIn(word.split()[0], bl.STATED_WORDS, word)
        self.assertNotIn("WORKING", bl.STATED_WORDS)
        self.assertNotIn("FAILED", bl.STATED_WORDS)

    def test_no_other_script_lists_the_finished_states_itself(self):
        self.assertEqual(scripts_with_a_second_finished_list(SCRIPTS, allowed=(OWNER,) + OTHER_JOB), [])

    def test_the_scan_does_catch_a_planted_second_list(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "copy.py").write_text('DONE_WORDS = ("DONE", "QUEUE EMPTY")\n')
            (Path(folder) / "copy_two.py").write_text("X = ['MERGED', 'EMPTY']\n")
            (Path(folder) / "prose.py").write_text('# the words "DONE", "EMPTY" end a lane\nx = 1\n')
            (Path(folder) / "owner.py").write_text('FINISHED = ("DONE", "MERGED")\n')
            found = scripts_with_a_second_finished_list(folder, allowed=("owner.py",))
            self.assertEqual(found, ["copy.py:1", "copy_two.py:1"])


if __name__ == "__main__":
    unittest.main()
