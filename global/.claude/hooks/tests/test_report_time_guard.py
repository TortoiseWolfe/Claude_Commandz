"""report-time-guard.py (issue 123, piece 3): a lane may not type a clock time on line 1 of its report.md.

Made-up lane folders in a temporary directory; the hook is run as a real process the way Claude Code runs it.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
SRC = HOOKS / "report-time-guard.py"
REPORT_LINE = HOOKS.parent / "scripts" / "report_line.py"
spec = importlib.util.spec_from_file_location("report_time_guard", SRC)
rtg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rtg)
rl_spec = importlib.util.spec_from_file_location("report_line_for_guard", REPORT_LINE)
rl = importlib.util.module_from_spec(rl_spec)
rl_spec.loader.exec_module(rl)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lane = Path(self.tmp.name) / ".claude" / "state" / "lanes" / "2026-11-30-demo"
        self.lane.mkdir(parents=True)
        self.report = self.lane / "report.md"

    def run_hook(self, payload, **env):
        e = dict(os.environ)
        e.pop("REPORT_TIME_GUARD", None)
        e.update(env)
        return subprocess.run([sys.executable, "-I", str(SRC)], input=json.dumps(payload) if not isinstance(payload, str) else payload,
                              capture_output=True, text=True, env=e)

    def write(self, content, path=None):
        return {"tool_name": "Write", "tool_input": {"file_path": str(path or self.report), "content": content}}

    def edit(self, old, new, **kw):
        return {"tool_name": "Edit", "tool_input": {"file_path": str(self.report), "old_string": old, "new_string": new, **kw}}

    def multi(self, *pairs):
        return {"tool_name": "MultiEdit", "tool_input": {"file_path": str(self.report),
                                                         "edits": [{"old_string": o, "new_string": n} for o, n in pairs]}}

    def refused(self, payload, **env):
        res = self.run_hook(payload, **env)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("report_line.py", res.stderr)
        self.assertTrue(res.stderr.startswith("BLOCKED: "))
        return res

    def allowed(self, payload, **env):
        res = self.run_hook(payload, **env)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stderr, "")


class TypedTimes(Case):
    def test_a_written_line_one_with_a_time_is_refused(self):
        res = self.refused(self.write("DONE 3:15 PM items 4\n\n## Proof\n"))
        self.assertIn("3:15 PM", res.stderr)
        self.assertIn("2026-11-30-demo/report.md", res.stderr)

    def test_the_same_with_no_space_and_lower_case(self):
        self.refused(self.write("WORKING 11:05am item 2\n"))

    def test_a_line_one_with_no_time_is_allowed(self):
        self.allowed(self.write("QUEUE EMPTY items 8\n\n## Proof\n"))

    def test_a_time_later_in_the_file_is_allowed(self):
        self.allowed(self.write("DONE items 8\n\nwindow opens 3:15 PM\n"))

    def test_a_target_time_is_allowed(self):
        for text in ("WORKING, hub merges by 6:00 PM", "BLOCKED until 9:30 AM", "STATUS deadline: 5:00 PM", "WORKING due 4:45 PM"):
            with self.subTest(text):
                self.allowed(self.write(text + "\n"))

    def test_a_quoted_time_is_allowed(self):
        for text in ('BLOCKED hub said "3:15 PM" for the merge', "BLOCKED hub said '3:15 PM'", "BLOCKED the log shows `3:15 PM`",
                     "BLOCKED hub said “3:15 PM”"):
            with self.subTest(text):
                self.allowed(self.write(text + "\n"))

    def test_a_closing_quote_before_a_time_does_not_hide_it(self):
        self.refused(self.write('WORKING "item 2" 3:15 PM\n'))
        self.refused(self.write("WORKING \u201citem 2\u201d 3:15 PM\n"))
        self.allowed(self.write('WORKING "3:15 PM" and "item 2"\n'))

    def test_a_typed_time_after_a_quoted_one_still_counts_when_unquoted(self):
        self.refused(self.write('WORKING said "by 6:00 PM", now 3:15 PM\n'))

    def test_a_24_hour_clock_is_not_this_hooks_business(self):
        self.allowed(self.write("WORKING 15:15 item 2\n"))


class Existing(Case):
    def test_an_edit_that_leaves_line_one_alone_is_allowed_even_with_a_time_on_it(self):
        self.report.write_text("DONE 3:15 PM items 4\n\n## Proof\nold\n")
        self.allowed(self.edit("old", "new"))

    def test_rewriting_the_file_with_the_same_line_one_is_allowed(self):
        self.report.write_text("DONE 3:15 PM items 4\nbody\n")
        self.allowed(self.write("DONE 3:15 PM items 4\nnew body\n"))

    def test_an_edit_that_puts_a_time_on_line_one_is_refused(self):
        self.report.write_text("WORKING item 2\n\nbody\n")
        self.refused(self.edit("WORKING item 2", "WORKING 3:15 PM item 2"))

    def test_an_edit_that_changes_the_time_by_hand_is_refused(self):
        self.report.write_text("WORKING 3:15 PM item 2\n")
        self.refused(self.edit("3:15 PM", "3:40 PM"))

    def test_an_edit_that_takes_the_time_off_is_allowed(self):
        self.report.write_text("WORKING 3:15 PM item 2\n")
        self.allowed(self.edit("WORKING 3:15 PM item 2", "WORKING item 2"))

    def test_replace_all_counts(self):
        self.report.write_text("WORKING item 2\nitem 2 again\n")
        self.refused(self.edit("item 2", "item 2 at 3:15 PM", replace_all=True))

    def test_a_multi_edit_is_judged_on_the_result(self):
        self.report.write_text("WORKING item 2\n\nbody\n")
        self.allowed(self.multi(("body", "more body")))
        self.refused(self.multi(("body", "more body"), ("WORKING item 2", "WORKING 3:15 PM")))
        self.report.write_text("WORKING item 2\n\nbody\n")
        self.allowed(self.multi(("WORKING item 2", "WORKING 3:15 PM"), ("3:15 PM", "item 3")))

    def test_an_edit_that_will_fail_anyway_is_left_to_fail(self):
        self.report.write_text("WORKING item 2\n")
        self.allowed(self.edit("not in the file", "3:15 PM"))

    def test_an_edit_of_a_missing_file_is_left_to_fail(self):
        self.allowed(self.edit("a", "3:15 PM"))

    def test_an_edit_that_creates_the_file_is_judged_like_a_write(self):
        # an empty old_string makes a new file (or fills an empty one): a lane's first write of report.md
        self.refused(self.edit("", "DONE 3:15 PM | items 4\n"))
        self.allowed(self.edit("", "DONE | items 4\n"))
        self.refused(self.multi(("", "DONE 3:15 PM | items 4\n")))
        self.report.write_text("")
        self.refused(self.edit("", "DONE 3:15 PM | items 4\n"))
        self.report.write_text("  \n")
        self.refused(self.edit("", "DONE 3:15 PM\n"))

    def test_an_empty_old_string_on_a_file_with_text_is_left_to_fail(self):
        self.report.write_text("WORKING item 2\n")
        self.allowed(self.edit("", "DONE 3:15 PM\n"))

    def test_a_single_replace_of_a_repeated_text_is_left_to_fail(self):
        self.report.write_text("WORKING item 2\nitem 2 again\n")
        self.allowed(self.edit("item 2", "item 2 at 3:15 PM"))

    def test_crlf_line_one(self):
        self.report.write_text("WORKING 3:15 PM\r\nbody\r\n", newline="")
        self.allowed(self.write("WORKING 3:15 PM\r\nother\r\n"))


class Scope(Case):
    def test_other_spellings_of_the_path_are_looked_at(self):
        self.refused(self.write("DONE 3:15 PM\n", path=self.lane / "." / "report.md"))
        self.refused(self.write("DONE 3:15 PM\n", path=self.lane / ".." / self.lane.name / "report.md"))
        link = Path(self.tmp.name) / "linked-report.md"
        link.symlink_to(self.report)
        self.refused(self.write("DONE 3:15 PM\n", path=link))
        linked_lanes = Path(self.tmp.name) / "elsewhere"
        linked_lanes.symlink_to(self.lane.parent)
        self.refused(self.write("DONE 3:15 PM\n", path=linked_lanes / self.lane.name / "report.md"))

    def test_only_a_lane_report_is_looked_at(self):
        other = Path(self.tmp.name) / "notes.md"
        self.allowed(self.write("DONE 3:15 PM\n", path=other))
        other = self.lane / "status.md"
        self.allowed(self.write("DONE 3:15 PM\n", path=other))
        elsewhere = Path(self.tmp.name) / "repo" / "report.md"
        self.allowed(self.write("DONE 3:15 PM\n", path=elsewhere))
        deeper = self.lane / "sub" / "report.md"
        self.allowed(self.write("DONE 3:15 PM\n", path=deeper))

    def test_a_bash_call_and_other_tools_are_not_looked_at(self):
        self.allowed({"tool_name": "Bash", "tool_input": {"command": "python3 report_line.py set DONE --text x"}})
        self.allowed({"tool_name": "Read", "tool_input": {"file_path": str(self.report)}})

    def test_the_off_switch(self):
        self.allowed(self.write("DONE 3:15 PM\n"), REPORT_TIME_GUARD="off")

    def test_a_payload_it_cannot_read_is_allowed(self):
        for raw in ("", "{not json", "[]", json.dumps({"tool_name": "Write"}), json.dumps({"tool_name": "Write", "tool_input": []})):
            with self.subTest(raw):
                res = self.run_hook(raw)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_a_write_with_no_text_is_allowed(self):
        self.allowed({"tool_name": "Write", "tool_input": {"file_path": str(self.report)}})
        self.allowed({"tool_name": "Write", "tool_input": {"file_path": str(self.report), "content": 5}})


class ReportLineAgrees(Case):
    def test_the_two_readings_of_a_time_have_not_drifted(self):
        self.assertEqual(rtg.TIME_RE.pattern, rl.TIME_RE.pattern)
        self.assertEqual(rtg.TARGET_RE.pattern, rl.TARGET_RE.pattern)
        self.assertEqual(rtg.TARGET_RE.flags, rl.TARGET_RE.flags)

    def test_the_line_report_line_writes_is_left_alone_by_later_edits(self):
        # report_line.py is a Bash call, so the guard never sees it; what it wrote must not be refused when the lane
        # then edits further down the file.
        # report_line.py set writes only inside ~/.claude/state, so the throwaway folder is the home for this call.
        env = dict(os.environ, REPORT_LINE_NOW="3:15 PM", HOME=self.tmp.name)
        res = subprocess.run([sys.executable, "-I", str(REPORT_LINE), "set", str(self.report), "--state", "WORKING", "--text", "item 2"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(self.report.read_text().startswith("WORKING 3:15 PM | item 2"))
        with open(self.report, "a", encoding="utf-8") as f:
            f.write("\n## Proof\nold\n")
        self.allowed(self.edit("old", "new"))

    def test_the_refusal_names_a_command_report_line_accepts(self):
        res = self.refused(self.write("DONE 3:15 PM\n"))
        self.assertIn("report_line.py set <report.md> --state STATE --text", res.stderr)
        self.assertNotIn("no time in it", res.stderr)


if __name__ == "__main__":
    unittest.main()
