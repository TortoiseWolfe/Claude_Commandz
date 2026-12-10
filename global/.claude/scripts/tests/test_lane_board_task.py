"""Tests for lane_board_task.py: made-up home, fake docker, fake lane_board.py tick. No real container or Windows task is touched."""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import lane_board_task as t  # noqa: E402


FAKE_DOCKER = """#!/bin/sh
# fake docker: logs every call; STATE file decides what inspect says
echo "$@" >> "$FAKE_LOG"
case "$1" in
  inspect) if [ -f "$FAKE_STATE" ]; then cat "$FAKE_STATE"; exit 0; else exit 1; fi ;;
  image) [ -f "$FAKE_IMAGE" ] && exit 0 || exit 1 ;;
  *) exit 0 ;;
esac
"""


class TaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        d = self.bin / "docker"
        d.write_text(FAKE_DOCKER)
        d.chmod(d.stat().st_mode | stat.S_IEXEC)
        self.log = self.home / "calls.log"
        self.state = self.home / "state"
        self.image = self.home / "image"
        self.saved = dict(os.environ)
        os.environ.update(LANE_BOARD_HOME=str(self.home), LANE_BOARD_DOCKER=str(d), FAKE_LOG=str(self.log),
                          FAKE_STATE=str(self.state), FAKE_IMAGE=str(self.image))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_up_creates_container_bound_to_loopback_with_only_the_web_folder(self):
        self.image.write_text("")
        self.assertEqual(t.up(), 0)
        run = [c for c in self.calls() if c.startswith("run ")][0]
        self.assertIn("127.0.0.1:8421:8080", run)
        self.assertIn(str(self.home / ".claude/state/lane-board/web") + ":/srv/data:ro", run)
        self.assertIn("--read-only", run)
        self.assertNotIn("0.0.0.0", run)

    def test_up_does_nothing_when_already_running(self):
        self.state.write_text("true\n")
        self.assertEqual(t.up(), 0)
        self.assertEqual([c for c in self.calls() if c.startswith(("run ", "start "))], [])

    def test_up_starts_a_stopped_container(self):
        self.state.write_text("false\n")
        self.assertEqual(t.up(), 0)
        self.assertIn("start lane-board", self.calls())

    def test_up_refuses_without_an_image(self):
        self.assertEqual(t.up(), 2)

    def test_refresh_copies_only_model_json(self):
        board = self.home / ".claude/state/lane-board"
        board.mkdir(parents=True)
        (board / "model.json").write_text('{"lanes": []}')
        (board / "cache.json").write_text("secret-ish")
        (board / "lock").write_text("")
        stub_dir = self.home / "scripts"
        stub_dir.mkdir()
        (stub_dir / "lane_board.py").write_text("import sys; sys.exit(0)\n")
        old = t.HERE
        t.HERE = stub_dir
        try:
            self.assertEqual(t.refresh(), 0)
        finally:
            t.HERE = old
        web = board / "web"
        self.assertEqual(sorted(p.name for p in web.iterdir()), ["model.json"])
        self.assertEqual((web / "model.json").read_text(), '{"lanes": []}')
        self.assertEqual(stat.S_IMODE((web / "model.json").stat().st_mode), 0o644)

    def test_refresh_also_writes_next_json_when_the_reader_is_installed(self):
        board = self.home / ".claude/state/lane-board"
        board.mkdir(parents=True)
        (board / "model.json").write_text('{"lanes": [{"name": "x", "report_line1": "BLOCKED | y"}]}')
        stub_dir = self.home / "scripts"
        stub_dir.mkdir()
        (stub_dir / "lane_board.py").write_text("import sys; sys.exit(0)\n")
        (stub_dir / "lane_board_next.py").write_text((SCRIPTS / "lane_board_next.py").read_text())
        old = t.HERE
        t.HERE = stub_dir
        try:
            self.assertEqual(t.refresh(), 0)
        finally:
            t.HERE = old
        web = board / "web"
        self.assertEqual(sorted(p.name for p in web.iterdir()), ["model.json", "next.json"])

    def test_refresh_reports_a_failed_tick_and_copies_nothing(self):
        stub_dir = self.home / "scripts"
        stub_dir.mkdir()
        (stub_dir / "lane_board.py").write_text("import sys; sys.stderr.write('boom\\n'); sys.exit(3)\n")
        old = t.HERE
        t.HERE = stub_dir
        try:
            self.assertEqual(t.refresh(), 3)
        finally:
            t.HERE = old
        self.assertFalse((self.home / ".claude/state/lane-board/web/model.json").exists())

    def test_xml_repeats_every_five_minutes_and_needs_no_admin_trigger(self):
        x = t.xml_text("C:\\x\\lane_board.vbs")
        self.assertNotIn("LogonTrigger", x)
        self.assertIn("<StartWhenAvailable>true", x)
        self.assertIn("<Interval>PT5M</Interval>", x)
        self.assertIn("C:\\x\\lane_board.vbs", x)
        self.assertIn("\\AFA\\LaneBoard", x)

    def test_launcher_runs_installed_script_hidden_and_passes_exit_code(self):
        v = t.vbs_text()
        self.assertIn("lane_board_task.py run", v)
        self.assertIn(", 0, True)", v)
        self.assertIn("WScript.Quit(rc)", v)

    def test_install_refuses_outside_the_installed_folder(self):
        self.assertEqual(t.install(), 2)

    def test_site_never_inserts_model_text_as_html(self):
        js = (SCRIPTS.parent.parent.parent / "lane-board" / "site" / "board.js").read_text()
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("insertAdjacentHTML", js)


if __name__ == "__main__":
    unittest.main()
