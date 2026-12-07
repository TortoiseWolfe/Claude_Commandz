"""19 Oct 11:59 PM: he-lift-move watched a 35-minute download with Monitor. Each progress line started a 2-second turn and lane_watch.sh woke the
hub for every one. lane_turn_kind.py tells such a turn (a Monitor event, answered with no question) from a real end of turn. The entries below
have the shapes of that lane's transcript."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lane_turn_kind as ltk  # noqa: E402

MONITOR = '<task-notification>\n<task-id>bny3f7dpg</task-id>\n<summary>Monitor event: "LiFT backup zip download progress"</summary>\n<event>downloaded 10% (1642 MiB) 11:59PM</event>\n</task-notification>'
JOB_DONE = '<task-notification>\n<task-id>bxnrx3xfx</task-id>\n<status>completed</status>\n<summary>Background command "Wait for the backup download" completed</summary>\n</task-notification>'


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def result():
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]}}


def said(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def used(name):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": name, "input": {}}]}}


def used_with(name, **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": name, "input": inp}]}}


def meta(text):
    return {"type": "user", "isMeta": True, "message": {"role": "user", "content": text}}


def ended():
    return {"type": "system", "subtype": "turn_duration"}


def kind(*entries):
    return ltk.turn_kind([json.dumps(e) for e in entries])


class TurnKind(unittest.TestCase):
    def test_monitor_tick_answered_with_a_status_line(self):
        self.assertEqual(kind(user("start"), said("ok"), user(MONITOR), said("Download is at 10% (1.6 GB). Still waiting.")), "monitor")

    def test_monitor_tick_that_ran_a_tool_and_asked_nothing(self):
        self.assertEqual(kind(user(MONITOR), used("Bash"), result(), said("Checked the file size; fine.")), "monitor")

    def test_monitor_tick_that_asks_a_question_is_real(self):
        self.assertEqual(kind(user(MONITOR), said("The download failed at 40%. Should I restart it?")), "real")

    def test_monitor_tick_that_opens_a_dialog_is_real(self):
        self.assertEqual(kind(user(MONITOR), used("AskUserQuestion")), "real")

    def test_finished_background_command_is_real(self):
        self.assertEqual(kind(user(JOB_DONE), said("The button stopped spinning without a file.")), "real")

    def test_the_words_outside_the_summary_tag_do_not_count(self):
        quoted = '<task-notification>\n<task-id>b2</task-id>\n<summary>Background command "grep Monitor event log" completed</summary>\n<result>Monitor event</result>\n</task-notification>'
        self.assertEqual(kind(user(quoted), said("Found it.")), "real")

    def test_a_typed_turn_is_real(self):
        self.assertEqual(kind(user("Merge it"), said("Merged.")), "real")

    def test_a_typed_turn_after_ticks_is_real(self):
        self.assertEqual(kind(user(MONITOR), said("10%"), user("how long left?"), said("About 20 minutes.")), "real")

    def test_content_list_form_of_the_notification(self):
        text = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": MONITOR}]}}
        self.assertEqual(kind(text, said("20%")), "monitor")

    def test_sidechain_entries_are_not_the_lane(self):
        side = {**said("Is this ok?"), "isSidechain": True}
        self.assertEqual(kind(user(MONITOR), side, said("30%")), "monitor")

    def test_no_input_at_all_is_unknown(self):
        self.assertEqual(kind(said("hello")), "?")
        self.assertEqual(ltk.turn_kind([]), "?")

    def test_garbage_lines_are_skipped(self):
        self.assertEqual(ltk.turn_kind(["not json", json.dumps(user(MONITOR)), "{", json.dumps(said("40%"))]), "monitor")

    def test_scheduled_check_after_a_finished_turn_is_monitor(self):
        self.assertEqual(kind(user("go"), said("Done."), ended(), meta("Check the Drive folder"), said("No new files.")), "monitor")

    def test_scheduled_check_that_asks_in_words_is_real(self):
        self.assertEqual(kind(user("go"), said("Done."), ended(), meta("Check the Drive folder"), said("A file arrived. Use it?")), "real")

    def test_scheduled_check_that_opens_a_dialog_is_real(self):
        self.assertEqual(kind(user("go"), said("Done."), ended(), meta("Check the Drive folder"), used("AskUserQuestion")), "real")

    def test_meta_entry_mid_turn_does_not_take_over(self):
        self.assertEqual(kind(ended(), user("Merge it"), meta("skill text"), said("Merged.")), "real")

    def test_meta_entry_without_an_end_marker_stays_real(self):
        self.assertEqual(kind(user("go"), said("Done."), meta("Check the Drive folder"), said("No new files.")), "real")

    # 30 Nov (peer-inbox line 298): ship-interior woke the hub 4 times in 10 minutes. Each turn began with its own background job finishing
    # ("Background command ... completed"), looked at the output and went back to waiting on pN/metrics.json: nothing to tell anyone.
    def test_finished_job_then_wait_again_in_the_background_is_monitor(self):
        self.assertEqual(kind(user(JOB_DONE), used("Read"), result(), said("Still waiting on p3/metrics.json."), used_with("Bash", command="until [ -f p3/metrics.json ]; do sleep 20; done", run_in_background=True)), "monitor")

    def test_finished_job_then_a_new_monitor_is_monitor(self):
        self.assertEqual(kind(user(JOB_DONE), said("Render p2 done; p3 not yet."), used_with("Monitor", command="tail -f p3/log")), "monitor")

    def test_finished_job_then_a_scheduled_wakeup_is_monitor(self):
        self.assertEqual(kind(user(JOB_DONE), said("Waiting."), used_with("ScheduleWakeup", delaySeconds=600)), "monitor")

    def test_finished_job_that_ends_with_no_wait_is_still_real(self):
        self.assertEqual(kind(user(JOB_DONE), used("Read"), result(), said("Metrics are in; the render is finished.")), "real")

    def test_finished_job_that_waits_but_asks_in_words_is_real(self):
        self.assertEqual(kind(user(JOB_DONE), said("p3 failed. Should I retry it?"), used_with("Bash", command="sleep 60", run_in_background=True)), "real")

    def test_finished_job_that_waits_after_a_dialog_is_real(self):
        self.assertEqual(kind(user(JOB_DONE), used("AskUserQuestion"), used_with("Bash", command="sleep 60", run_in_background=True)), "real")

    def test_a_foreground_bash_at_the_end_is_not_a_wait(self):
        self.assertEqual(kind(user(JOB_DONE), said("Checking."), used_with("Bash", command="ls p3", run_in_background=False)), "real")

    def test_hub_message_answered_by_a_wait_is_still_real(self):
        self.assertEqual(kind(user("hub: how is the render going?"), said("Still rendering."), used_with("Bash", command="sleep 60", run_in_background=True)), "real")

    def test_a_wait_that_was_followed_by_work_is_real(self):
        self.assertEqual(kind(user(JOB_DONE), used_with("Bash", command="sleep 60", run_in_background=True), result(), used_with("Edit", file_path="x")), "real")

    def test_command_line(self):
        import subprocess, tempfile, os
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "t.jsonl")
            Path(f).write_text("\n".join(json.dumps(e) for e in (user(MONITOR), said("50%"))) + "\n")
            out = subprocess.run([sys.executable, "-I", str(Path(ltk.__file__)), f], capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), "monitor")
            out = subprocess.run([sys.executable, "-I", str(Path(ltk.__file__)), os.path.join(d, "missing")], capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), "?")


if __name__ == "__main__":
    unittest.main()
