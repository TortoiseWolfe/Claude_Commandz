"""hub-next.sh: every refusal, the dry run, the test tab and the proof of the new hub, with a fake wt.exe and a fake
process list. No Windows, no real Claude session."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SCRIPT = SCRIPTS / "hub-next.sh"
GOOD = "# hub hand-off\n\n## Done\n- x\n\n## Waiting on Jonathan\n- y\n\n## Lanes\n- z\n"

AWAY = "I'm going to bed"

# Records the call, then does what the case asks: runs the tab's script (test tab), or writes the session record and
# the process list a started hub would leave.
FAKE_WT = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE/wt.calls"
[ "$FAKE_WT_MODE" = fail ] && exit 1
script=${!#}
case $FAKE_WT_MODE in
  run) sed -i 's/^sleep 15$/sleep 0/' "$script"; bash "$script" >/dev/null ;;
  hub|hub-no-watch|other-watch)
    id=$(grep -o -- '--session-id [0-9a-f-]*' "$script" | cut -d' ' -f2)
    : > "$FAKE/projects/$id.jsonl"
    echo "100 1 claude --session-id $id --effort max" > "$FAKE/ps.txt"
    echo "101 100 bash -c eval 'bash $FAKE_WATCH 15:00'" >> "$FAKE/ps.txt"
    [ "$FAKE_WT_MODE" = hub ] && echo "102 101 bash $FAKE_WATCH 15:00" >> "$FAKE/ps.txt"
    [ "$FAKE_WT_MODE" = other-watch ] && echo "202 1 bash $FAKE_WATCH 15:00" >> "$FAKE/ps.txt"
    ;;
esac
exit 0
"""


class HubNext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        (self.d / "projects").mkdir()
        (self.d / "wt").write_text(FAKE_WT)
        (self.d / "ps").write_text('#!/usr/bin/env bash\ncat "$FAKE/ps.txt" 2>/dev/null\nexit 0\n')
        for name in ("wt", "ps"):
            (self.d / name).chmod(0o755)
        self.file = self.handoff("hub-handoff-2026-01-02-0900.md")
        self.typed("merge the green ones", AWAY + ". Keep going.")

    def handoff(self, name, text=GOOD, age=0):
        path = self.d / name
        path.write_text(text)
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def typed(self, *lines, name="aaaaaaaa.jsonl", first=()):
        """A hub transcript: each line is what he typed, one minute apart."""
        records = list(first)
        for n, text in enumerate(lines):
            records.append({"type": "user", "timestamp": f"2026-01-02T09:{n:02d}:00.000Z",
                            "origin": {"kind": "human"}, "message": {"content": text}})
        (self.d / "projects" / name).write_text("".join(json.dumps(r) + "\n" for r in records))

    def run_it(self, *args, mode="hub", away=AWAY):
        if away is not None and "--test" not in args:
            args = (*args, "--away", away)
        env = dict(os.environ, FAKE=str(self.d), FAKE_WT_MODE=mode, FAKE_WATCH=str(SCRIPTS / "hub-watch.sh"),
                   HUB_NEXT_STATE=str(self.d), HUB_NEXT_PROJECTS=str(self.d / "projects"), HUB_NEXT_REPOS=str(self.d),
                   HUB_NEXT_CHECK=str(SCRIPTS / "handoff_check.py"), HUB_NEXT_PS=str(self.d / "ps"),
                   HUB_NEXT_WT=str(self.d / "wt"), HUB_NEXT_WAIT="1", HUB_NEXT_STEP="1")
        return subprocess.run(["bash", str(SCRIPT), *map(str, args)], env=env, capture_output=True, text=True,
                              timeout=120)

    def opened(self):
        calls = self.d / "wt.calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def assert_refused(self, result, words):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(words, result.stderr)
        self.assertEqual(self.opened(), [])

    def test_refuses_a_missing_file(self):
        self.assert_refused(self.run_it(self.d / "hub-handoff-none.md"), "no such file")

    def test_refuses_another_kind_of_file(self):
        self.assert_refused(self.run_it(self.handoff("notes.md")), "not a hub hand-off file")

    def test_refuses_a_file_outside_the_state_folder(self):
        (self.d / "elsewhere").mkdir()
        self.assert_refused(self.run_it(self.handoff("elsewhere/hub-handoff-x.md")), "not in ")

    def test_refuses_an_older_hand_off(self):
        self.handoff("hub-handoff-2026-01-01-0900.md", age=60)
        self.assert_refused(self.run_it(self.d / "hub-handoff-2026-01-01-0900.md"), "not the newest")

    def test_refuses_a_hand_off_changed_over_15_minutes_ago(self):
        self.assert_refused(self.run_it(self.handoff(self.file.name, age=1000)), "the limit is 15")

    def test_refuses_what_handoff_check_refuses(self):
        self.assert_refused(self.run_it(self.handoff(self.file.name, "# empty\n")), "missing heading")

    def test_refuses_a_second_hub_from_the_same_file(self):
        self.assertEqual(self.run_it(self.file).returncode, 0)
        again = self.run_it(self.file)
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        self.assertIn("already opened", again.stderr)
        self.assertEqual(len(self.opened()), 1)

    def test_refuses_with_no_away_words(self):
        self.assert_refused(self.run_it(self.file, away=None), "no --away")

    def test_refuses_words_he_never_typed(self):
        self.assert_refused(self.run_it(self.file, away="I'm heading out"), "no line he typed")

    def test_refuses_a_typed_line_that_does_not_say_he_is_away(self):
        self.assert_refused(self.run_it(self.file, away="merge the green ones"), "no line he typed")

    def test_refuses_his_rule_about_being_away_and_a_denial(self):
        for text in ("Only open a new hub by yourself when I've told you I'm away.", "I'm not going to say I'm away."):
            with self.subTest(text):
                self.typed(text)
                self.assert_refused(self.run_it(self.file, away="I'm away"), "no line he typed")

    def test_refuses_once_he_has_typed_again(self):
        clear = "<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args></command-args>"
        for text in ("which window is this", clear):
            with self.subTest(text[:12]):
                self.typed(AWAY, text)
                self.assert_refused(self.run_it(self.file), "he is back")

    def test_refuses_away_words_that_came_from_a_tool_or_a_notice(self):
        self.typed("merge the green ones", first=[
            {"type": "user", "timestamp": "2026-01-02T10:00:00.000Z", "origin": {"kind": "task-notification"},
             "message": {"content": AWAY}},
            {"type": "user", "timestamp": "2026-01-02T10:01:00.000Z",
             "message": {"content": [{"type": "tool_result", "content": AWAY}]}}])
        self.assert_refused(self.run_it(self.file), "no line he typed")

    def test_a_machines_start_message_and_a_lanes_lines_are_not_him_coming_back(self):
        start = ("<command-message>prep</command-message>\n<command-name>/prep</command-name>\n"
                 "<command-args>You are the new NX-01 hub: the old hub opened you.</command-args>")
        self.typed(start, name="bbbbbbbb.jsonl")
        self.typed("Your task is in /x/prompt.md.", "Hub: carry on", name="cccccccc.jsonl")
        lines = (self.d / "projects" / "bbbbbbbb.jsonl").read_text().replace("T09:00", "T11:00")
        (self.d / "projects" / "bbbbbbbb.jsonl").write_text(lines)
        r = self.run_it(self.file, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_dry_run_opens_and_writes_nothing(self):
        r = self.run_it(self.file, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.file), r.stdout)
        self.assertIn("hub-watch.sh", r.stdout)
        self.assertIn("Do not wait for him", r.stdout)
        self.assertEqual(self.opened(), [])
        self.assertFalse((self.d / "hub-next").exists())

    def test_up_with_its_watch_is_exit_0_and_the_tab_command_has_no_semicolon(self):
        r = self.run_it(self.file)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"NEW HUB [0-9a-f]{8} UP \| WATCH RUNNING yes")
        self.assertNotIn(";", self.opened()[0])
        launch = (self.d / "hub-next" / (self.file.name + ".launch.sh")).read_text()
        self.assertIn("--effort max", launch)
        self.assertIn("/prep", launch)

    def test_no_watch_or_someone_elses_watch_is_not_success(self):
        for mode in ("hub-no-watch", "other-watch"):
            with self.subTest(mode):
                r = self.run_it(self.handoff(f"hub-handoff-{mode}.md"), mode=mode)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("UP | WATCH RUNNING no", r.stdout)

    def test_no_session_record_is_not_up(self):
        r = self.run_it(self.file, mode="nothing")
        self.assertEqual(r.returncode, 1)
        self.assertIn("NOT UP | WATCH RUNNING no", r.stdout)

    def test_a_tab_that_will_not_open_takes_the_lock_back(self):
        self.assertEqual(self.run_it(self.file, mode="fail").returncode, 1)
        self.assertEqual(self.run_it(self.file).returncode, 0)

    def test_test_tab_runs_no_claude_and_leaves_no_lock(self):
        r = self.run_it(self.file, "--test", mode="run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("TEST TAB OPENED yes | CLOSED yes", r.stdout)
        work = self.d / "hub-next"
        self.assertEqual(list(work.glob("*.opened")), [])
        self.assertNotIn("claude", "".join(p.read_text() for p in work.glob("*.sh")))


if __name__ == "__main__":
    unittest.main()
