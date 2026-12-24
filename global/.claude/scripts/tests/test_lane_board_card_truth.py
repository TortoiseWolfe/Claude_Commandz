"""13 Dec 2026, issue 227: the lane board's Working section told the truth about three things, and this holds each one.

Made-up lane names, a made-up /proc folder and a made-up tmux window list only; no live state is read.
  - a lane is live only when a claude process runs under its own window (not any claude in the same repo)
  - a lane's card shows the folder its window works in now (a worktree of another repo, not where it started)
  - a BLOCKED line 1 puts the lane out of the working group, on both machines' rows
(The machine name on every card and the Blocked placement on the page are in test_lane_board_page.js, test 227.)"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board  # noqa: E402
import lane_board_machines as machines  # noqa: E402

HOME_REPOS = "/home/someone/repos"


def fake_proc(root, procs):
    """procs: {pid: (ppid, comm, cwd)} written as a /proc folder the reader can walk."""
    for pid, (ppid, comm, cwd) in procs.items():
        d = Path(root) / str(pid)
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
        (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0 -1\n")
        (d / "cwd").symlink_to(cwd)


class LiveMeansItsOwnWindow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # pane 100 is lane "alpha": a shell, then claude (101), then a script it started (102) in a worktree.
        # claude 300 is another lane's, started in the same repo that "dead-lane" was once started in.
        fake_proc(self.tmp.name, {
            100: (1, "bash", f"{HOME_REPOS}/app"),
            101: (100, "claude", f"{HOME_REPOS}/app"),
            102: (101, "python3", f"{HOME_REPOS}/.worktrees/other--topic"),
            200: (1, "bash", f"{HOME_REPOS}/app"),
            300: (1, "claude", f"{HOME_REPOS}/app"),
        })
        self.table = lane_board._proc_table(self.tmp.name)

    def test_a_window_with_claude_under_its_pane_is_live(self):
        self.assertTrue(lane_board._is_live("WORKING", {"pid": "100", "path": f"{HOME_REPOS}/app"}, self.table))

    def test_a_lane_with_no_window_is_not_live_even_when_claude_runs_in_its_start_folder(self):
        # the 17-day-old lane: no window, and claude 300 sits in the folder it started in
        self.assertFalse(lane_board._is_live("WORKING", None, self.table))
        self.assertFalse(lane_board._is_live("WORKING", {}, self.table))

    def test_a_window_whose_pane_holds_no_claude_is_not_live(self):
        self.assertFalse(lane_board._is_live("WORKING", {"pid": "200", "path": f"{HOME_REPOS}/app"}, self.table))

    def test_only_a_working_line_1_is_live(self):
        self.assertFalse(lane_board._is_live("DONE", {"pid": "100"}, self.table))

    def test_an_unreadable_proc_folder_is_no_process(self):
        self.assertEqual(lane_board._proc_table(self.tmp.name + "/none"), {})


class CurrentFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        fake_proc(self.tmp.name, {
            100: (1, "bash", f"{HOME_REPOS}/start-repo/sub"),
            101: (100, "claude", f"{HOME_REPOS}/start-repo/sub"),
            102: (101, "socat", f"{HOME_REPOS}/start-repo/sub"),
            103: (101, "python3", f"{HOME_REPOS}/.worktrees/other-repo--topic"),
            110: (1, "bash", f"{HOME_REPOS}/plain"),
            111: (110, "claude", f"{HOME_REPOS}/plain"),
        })
        self.table = lane_board._proc_table(self.tmp.name)

    def test_a_lane_working_in_a_worktree_shows_the_worktree_folder(self):
        window = {"pid": "100", "path": f"{HOME_REPOS}/start-repo/sub"}
        self.assertEqual(lane_board._window_folder(window, self.table), "other-repo--topic")

    def test_otherwise_the_pane_folder_names_the_first_folder_under_repos(self):
        self.assertEqual(lane_board._window_folder({"pid": "110", "path": f"{HOME_REPOS}/plain"}, self.table), "plain")
        self.assertEqual(lane_board._window_folder({"pid": "", "path": f"{HOME_REPOS}/start-repo/sub"}, {}), "start-repo")

    def test_no_window_shows_nothing_new(self):
        self.assertEqual(lane_board._window_folder(None, self.table), "")

    def test_the_tmux_listing_carries_the_pane_folder_and_pid(self):
        bin_dir = Path(self.tmp.name) / "bin"
        bin_dir.mkdir()
        tmux = bin_dir / "tmux"
        tmux.write_text("#!/bin/sh\nprintf 'alpha\\t1797000000\\tclaude\\t/home/someone/repos/app\\t4242\\n'\n")
        tmux.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
            windows, problem = lane_board._windows()
        self.assertEqual(problem, "")
        self.assertEqual(windows["alpha"]["path"], "/home/someone/repos/app")
        self.assertEqual(windows["alpha"]["pid"], "4242")
        self.assertEqual(windows["alpha"]["command"], "claude")


class BlockedIsNeverWorking(unittest.TestCase):
    def test_a_busy_window_with_a_blocked_line_1_is_not_in_the_working_group(self):
        self.assertEqual(lane_board._group("working", "BLOCKED", "", "written"), "blocked")
        self.assertEqual(lane_board._group("working", "WORKING", "", "written"), "working")

    def test_a_blocked_row_from_the_other_machine_is_not_counted_as_working(self):
        now = 1_797_000_000.0
        rows = [{"name": "far-lane", "group": "working", "state": "working", "report_line1": "BLOCKED | needs a step", "report_time": now - 600},
                {"name": "far-ok", "group": "working", "state": "working", "report_line1": "WORKING | busy", "report_time": now - 60}]
        counts = lane_board.headline_counts(rows, now)
        self.assertEqual(counts["blocked"], 1)

    def test_every_merged_row_names_its_machine(self):
        remote = {"lanes": [{"name": "far-lane"}, {"name": "shared"}]}
        merged = machines.merge_lanes([{"name": "near-lane"}, {"name": "shared"}], remote, "NX-01")
        self.assertEqual({r["name"]: r["machine"] for r in merged},
                         {"near-lane": "NX-01", "shared": "NX-01", "far-lane": "NCC-74656", "shared@NCC-74656": "NCC-74656"})


if __name__ == "__main__":
    unittest.main()
