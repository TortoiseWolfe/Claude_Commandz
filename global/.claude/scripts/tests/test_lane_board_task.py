"""Tests for lane_board_task.py: made-up home, fake docker, fake lane_board.py tick. No real container or Windows task is touched."""
import contextlib
import io
import contextlib
import datetime
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import lane_board_task as t  # noqa: E402


FAKE_DOCKER = """#!/bin/sh
# fake docker: logs every call; STATE file decides what inspect says
echo "$@" >> "$FAKE_LOG"
case "$1" in
  inspect) if [ -f "$FAKE_STATE" ]; then cat "$FAKE_STATE"; exit 0; else exit 1; fi ;;
  image) [ -f "$FAKE_IMAGE" ] || exit 1; [ -f "$FAKE_LABEL" ] && cat "$FAKE_LABEL"; exit 0 ;;
  build) for last; do :; done; : > "$FAKE_IMAGE"; echo "built-from-listing: $(ls "$last" | tr '\\n' ' ')" >> "$FAKE_LOG"; exit 0 ;;
  rm) rm -f "$FAKE_STATE"; exit 0 ;;
  exec) [ -f "$FAKE_STOPPED-$2" ] && exit 1; [ -f "$FAKE_EMPTY-$2" ] || echo model.json; exit 0 ;;
  *) exit 0 ;;
esac
"""


FAKE_DOWN_DOCKER = """#!/bin/sh
# fake docker with no engine behind it, as on 25 Dec 2026: every call fails until $FAKE_ENGINE exists
echo "$@" >> "$FAKE_LOG"
[ -f "$FAKE_ENGINE" ] || { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
case "$1" in
  inspect) echo true ;;
  image) exit 0 ;;
esac
"""


class DockerDownTest(unittest.TestCase):
    """Linux has restarted and Docker Desktop was left closed, or is not up yet."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / "calls.log"
        self.launched = self.home / "launched"
        self.programs = self.home / "programs"
        self.engine = self.home / "engine"
        self.boot = self.home / "boot_id"
        self.afa = self.home / "afa"
        self.afa.mkdir()
        self.boot.write_text("first-boot\n")
        self.programs.write_text('"explorer.exe","1","Console","1","1 K"\n')
        fakes = {"docker": FAKE_DOWN_DOCKER,
                 "explorer": '#!/bin/sh\necho "$1" >> "$FAKE_LAUNCHED"\nexit 1\n',       # the real one exits 1 when it worked
                 "tasklist": '#!/bin/sh\ncat "$FAKE_PROGRAMS"\n'}
        for name, text in fakes.items():
            path = self.home / name
            path.write_text(text)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        self.saved = dict(os.environ)
        os.environ.update(LANE_BOARD_HOME=str(self.home), LANE_BOARD_DOCKER=str(self.home / "docker"),
                          LANE_BOARD_EXPLORER=str(self.home / "explorer"), LANE_BOARD_TASKLIST=str(self.home / "tasklist"),
                          LANE_BOARD_BOOT_ID=str(self.boot), LANE_BOARD_AFA_STATE=str(self.afa), FAKE_LOG=str(self.log),
                          FAKE_LAUNCHED=str(self.launched), FAKE_PROGRAMS=str(self.programs), FAKE_ENGINE=str(self.engine))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def launches(self):
        return self.launched.read_text().splitlines() if self.launched.exists() else []

    def up(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = t.up()
        return code, said.getvalue()

    def squeeze_note(self, name, status, age_hours=0):
        when = datetime.datetime.now() - datetime.timedelta(hours=age_hours)
        (self.afa / name).write_text(json.dumps({"status": status, "updated": when.strftime("%Y-%m-%dT%H:%M:%S")}))

    def test_docker_desktop_left_closed_is_opened_and_the_board_comes_back_when_the_engine_answers(self):
        code, said = self.up()
        self.assertEqual(self.launches(), ["C:\\Program Files\\Docker\\Docker\\Docker Desktop.exe"])
        self.assertNotEqual(code, 0)
        self.assertIn("does not answer", said)
        self.assertNotIn("image lane-board:latest is missing", said, "a stopped engine is not a missing image")
        self.engine.write_text("")
        self.assertEqual(self.up()[0], 0)
        self.assertEqual(len(self.launches()), 1)

    def test_it_is_left_alone_once_the_engine_has_answered_until_linux_starts_again(self):
        self.engine.write_text("")
        self.assertEqual(self.up()[0], 0)
        self.engine.unlink()                       # closed on purpose, or C: filled up
        self.assertIn("left as it is", self.up()[1])
        self.assertEqual(self.launches(), [])
        self.boot.write_text("second-boot\n")
        self.up()
        self.assertEqual(len(self.launches()), 1)

    def test_an_open_docker_desktop_that_does_not_answer_is_not_opened_again(self):
        self.programs.write_text('"Docker Desktop.exe","2","Console","1","1 K"\n')
        self.assertIn("Windows needs a restart", self.up()[1])
        self.assertEqual(self.launches(), [])

    def test_nothing_is_started_while_the_disk_squeeze_works(self):
        for name, status in (("squeeze.json", "running"), ("compact-now.json", "started"), ("compaction.json", "compacting")):
            with self.subTest(name):
                self.squeeze_note(name, status)
                self.assertIn(name, self.up()[1])
                self.assertEqual(self.launches(), [])
                (self.afa / name).unlink()
        self.programs.write_text('"diskpart.exe","3","Console","1","1 K"\n')
        self.up()
        self.assertEqual(self.launches(), [])

    def test_a_finished_or_abandoned_squeeze_note_does_not_hold_it(self):
        self.squeeze_note("squeeze.json", "done")
        self.squeeze_note("compaction.json", "compacting", age_hours=t.SQUEEZE_HOURS + 1)
        self.up()
        self.assertEqual(len(self.launches()), 1)

    def test_it_stops_asking_after_three_tries(self):
        said = [self.up()[1] for _ in range(5)]
        self.assertEqual(len(self.launches()), 3)
        self.assertIn("a person has to look", said[-1])

    def test_an_unreadable_program_list_starts_nothing(self):
        self.programs.write_text("")
        self.up()
        self.assertEqual(self.launches(), [])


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
                          FAKE_STATE=str(self.state), FAKE_IMAGE=str(self.image), FAKE_LABEL=str(self.home / "label"))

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

    def test_up_rebuilds_the_image_and_replaces_the_container_when_the_page_changed_since_it_was_built(self):
        self.make_repo(with_folder_at_head=True)
        self.image.write_text("")
        self.state.write_text("true\n")
        (self.home / "label").write_text("a-hash-of-the-old-page\n")
        self.assertEqual(t.up(), 0)
        calls = self.calls()
        build = next(i for i, c in enumerate(calls) if c.startswith("build "))
        self.assertIn("--label lane-board.src=" + t.folder_hash(self.repo / "lane-board"), calls[build])
        remove = next(i for i, c in enumerate(calls) if c == "rm -f lane-board")
        run = next(i for i, c in enumerate(calls) if c.startswith("run "))
        self.assertLess(build, remove)
        self.assertLess(remove, run, "the old container goes before the new one starts")

    def test_up_leaves_a_running_container_alone_when_the_image_is_current(self):
        self.make_repo(with_folder_at_head=True)
        self.image.write_text("")
        self.state.write_text("true\n")
        (self.home / "label").write_text(t.folder_hash(self.repo / "lane-board") + "\n")
        self.assertEqual(t.up(), 0)
        self.assertEqual([c for c in self.calls() if c.startswith(("build ", "rm ", "run "))], [])

    def test_the_hash_changes_when_the_page_changes(self):
        self.make_repo(with_folder_at_head=True)
        before = t.folder_hash(self.repo / "lane-board")
        (self.repo / "lane-board" / "index.html").write_text("<p>changed</p>\n")
        self.assertNotEqual(t.folder_hash(self.repo / "lane-board"), before)

    def test_build_replaces_the_running_container_so_the_new_image_is_served(self):
        self.make_repo(with_folder_at_head=True)
        self.state.write_text("true\n")
        self.image.write_text("")
        self.assertEqual(t.build(), 0)
        calls = self.calls()
        self.assertIn("rm -f lane-board", calls)
        self.assertTrue(any(c.startswith("run ") for c in calls))

    def test_up_refuses_without_an_image(self):
        self.assertEqual(t.up(), 2)

    # build: a checkout with no lane-board folder (the main checkout on old history, 12 Dec 2026) builds from the installed commit
    def git(self, *args):
        import subprocess
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
                       check=True, capture_output=True)

    def make_repo(self, with_folder_at_head):
        """A repo in the made-up home: commit A holds lane-board/, commit B (HEAD) holds it only when with_folder_at_head. Returns A's short id."""
        import subprocess
        self.repo = self.home / "repos" / "Claude_Commandz"
        (self.repo / "lane-board").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "lane-board" / "Dockerfile").write_text("FROM scratch\n")
        (self.repo / "lane-board" / "index.html").write_text("<p>page</p>\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "A")
        a = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        if not with_folder_at_head:
            self.git("rm", "-q", "-r", "lane-board")
            (self.repo / "other.txt").write_text("x\n")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "B")
        return a

    def record_install(self, short):
        (self.home / ".claude/state/scripts-install-backups" / ("20261212-202450-" + short)).mkdir(parents=True)

    def test_build_without_a_lane_board_folder_uses_the_installed_commit_and_leaves_the_checkout_alone(self):
        a = self.make_repo(with_folder_at_head=False)
        self.record_install(a)
        before = sorted(p.name for p in self.repo.iterdir())
        self.assertEqual(t.build(), 0)
        calls = self.calls()
        build = [c for c in calls if c.startswith("build ")][0]
        folder = build.split()[-1]
        self.assertTrue(folder.endswith("/lane-board"), folder)
        self.assertIn("built-from-listing: Dockerfile index.html", " ".join(calls))
        self.assertFalse(Path(folder).exists(), "the temporary copy is removed after the build")
        self.assertEqual(sorted(p.name for p in self.repo.iterdir()), before, "the checkout is not touched")

    def test_build_prefers_the_checkouts_own_folder_when_it_has_one(self):
        self.make_repo(with_folder_at_head=True)
        self.assertEqual(t.build(), 0)
        build = [c for c in self.calls() if c.startswith("build ")][0]
        self.assertEqual(build.split()[-1], str(self.repo / "lane-board"))

    def installed_page_hash(self):
        """The fingerprint of commit A's page, built by hand in a temporary folder."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Dockerfile").write_text("FROM scratch\n")
            (Path(tmp) / "index.html").write_text("<p>page</p>\n")
            return t.folder_hash(Path(tmp))

    def put_checkout_on_an_old_branch(self):
        """Record the install at commit A, then change the checkout's own page: a main checkout left on another branch (16 Dec 2026)."""
        a = self.make_repo(with_folder_at_head=True)
        self.record_install(a)
        (self.repo / "lane-board" / "index.html").write_text("<p>old branch page</p>\n")
        self.git("commit", "-q", "-am", "old branch")
        self.image.write_text("")
        self.state.write_text("true\n")

    def test_up_does_not_rebuild_from_a_checkout_on_another_branch_when_the_image_matches_the_installed_page(self):
        self.put_checkout_on_an_old_branch()
        (self.home / "label").write_text(self.installed_page_hash() + "\n")
        self.assertEqual(t.up(), 0)
        self.assertEqual([c for c in self.calls() if c.startswith(("build ", "rm ", "run "))], [],
                         "the 5-minute task must not put the checkout's old page over the installed one")

    def test_up_rebuilds_from_the_installed_commit_not_from_the_checkouts_working_files(self):
        self.put_checkout_on_an_old_branch()
        (self.home / "label").write_text("a-hash-of-the-old-page\n")
        self.assertEqual(t.up(), 0)
        build = next(c for c in self.calls() if c.startswith("build "))
        self.assertIn("--label lane-board.src=" + self.installed_page_hash(), build)
        self.assertNotIn(str(self.repo), build)

    def test_build_without_a_folder_or_an_install_record_stops_and_builds_nothing(self):
        self.make_repo(with_folder_at_head=False)
        self.assertEqual(t.build(), 2)
        self.assertEqual([c for c in self.calls() if c.startswith("build ")], [])

    def test_build_with_an_install_record_the_repo_does_not_know_stops(self):
        self.make_repo(with_folder_at_head=False)
        self.record_install("deadbee")
        self.assertEqual(t.build(), 2)
        self.assertEqual([c for c in self.calls() if c.startswith("build ")], [])

    def test_build_takes_the_newest_install_record(self):
        a = self.make_repo(with_folder_at_head=False)
        (self.home / ".claude/state/scripts-install-backups/20261101-000000-deadbee").mkdir(parents=True)
        self.record_install(a)
        self.assertEqual(t.installed_ref(), a)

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


class EmptyMountTest(unittest.TestCase):
    """25 Dec 2026: containers started seconds after Linux saw empty folders, and the board answered data/model.json with 404."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        docker = self.home / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
        self.log = self.home / "calls.log"
        (self.home / "state").write_text("true\n")
        self.saved = dict(os.environ)
        os.environ.update(LANE_BOARD_HOME=str(self.home), LANE_BOARD_DOCKER=str(docker), FAKE_LOG=str(self.log),
                          FAKE_STATE=str(self.home / "state"), FAKE_IMAGE=str(self.home / "image"), FAKE_LABEL=str(self.home / "label"),
                          FAKE_EMPTY=str(self.home / "empty"), FAKE_STOPPED=str(self.home / "stopped"))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def restarts(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(t.up(), 0)
        return [line.split()[1] for line in self.log.read_text().splitlines() if line.startswith("restart ")]

    def linux_files(self):
        for _name, _inside, source in t.page_servers():
            source.mkdir(parents=True, exist_ok=True)
            (source / "model.json").write_text("{}")

    def test_a_page_server_that_sees_an_empty_folder_is_restarted(self):
        self.linux_files()
        (self.home / "empty-lane-board").write_text("")
        (self.home / "empty-hub-pages").write_text("")
        self.assertEqual(self.restarts(), ["lane-board", "hub-pages"])

    def test_a_healthy_page_server_is_left_alone(self):
        self.linux_files()
        self.assertEqual(self.restarts(), [])

    def test_an_empty_linux_folder_is_not_a_broken_mount(self):
        (self.home / "empty-lane-board").write_text("")
        self.assertEqual(self.restarts(), [])

    def test_a_stopped_page_server_stays_stopped(self):
        self.linux_files()
        (self.home / "stopped-hub-pages").write_text("")
        (self.home / "empty-hub-pages").write_text("")
        self.assertEqual(self.restarts(), [])


class FillerGate(unittest.TestCase):
    def _run(self, verdict):
        with mock.patch.object(t, "up", return_value=0), mock.patch.object(t, "refresh", return_value=0), \
                mock.patch.object(t.gh_room, "check", return_value=verdict), mock.patch.object(t, "_run_filler") as filler, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(t.run(), 0)
        return filler.call_count

    def test_filler_runs_when_github_has_room(self):
        self.assertEqual(self._run((True, "")), 1)

    def test_no_lane_starts_on_a_skipped_turn(self):
        self.assertEqual(self._run((False, "skipped: the Harmonic Egg release window")), 0)


if __name__ == "__main__":
    unittest.main()
