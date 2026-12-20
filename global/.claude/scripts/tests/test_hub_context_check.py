"""hub_context_check.py: hub window context analysis from made-up transcripts."""
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hub_context_check as hcc  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402


def write(path, rows):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows))


def assist(usage, tool_uses=None):
    """Create an assistant message with usage and optional tool_uses."""
    msg = {"type": "assistant", "message": {"usage": usage, "content": []}}
    if tool_uses:
        msg["message"]["content"] = tool_uses
    return msg


def user_result(tool_use_id, content):
    """Create a user message with a tool_result."""
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": content}]}}


def user_human(text):
    """Create a human/user turn (not a tool result)."""
    return {"type": "user", "message": {"content": text}}


class HubContextCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = fresh_dir(self)

    def test_turns_current_median_reread_share(self):
        """Three assistant messages with known usage -> turns, current, median, reread_share exact."""
        p = Path(self.tmp) / "t1.jsonl"
        write(p, [
            assist({"input_tokens": 1000, "cache_creation_input_tokens": 500, "cache_read_input_tokens": 200, "output_tokens": 100}),
            assist({"input_tokens": 2000, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 500, "output_tokens": 200}),
            assist({"input_tokens": 3000, "cache_creation_input_tokens": 1500, "cache_read_input_tokens": 1000, "output_tokens": 300}),
        ])
        r = hcc.analyse(p, 100000, 150, 3)
        self.assertEqual(r["turns"], 3)
        self.assertEqual(r["current_tokens"], 5500)  # 3000+1500+1000
        self.assertEqual(r["median_tokens"], 3500)   # median of [1700, 3500, 5500]
        # total context = 1700+3500+5500 = 10700, total cache_read = 200+500+1000 = 1700
        # reread_share = 1700*100/10700 = 15%
        self.assertEqual(r["reread_share"], 15)

    def test_tool_results_matched_top_order_and_sum(self):
        """Tool results matched to names; top 2 returns two largest in order; list sums; unmatched -> unknown."""
        p = Path(self.tmp) / "t2.jsonl"
        write(p, [
            assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10},
                   [{"type": "tool_use", "id": "toolu_1", "name": "Bash"}, {"type": "tool_use", "id": "toolu_2", "name": "Read"}]),
            user_result("toolu_1", "x" * 41200),           # Bash, 41200 chars
            user_result("toolu_2", [{"type": "text", "text": "a" * 15000}, {"type": "text", "text": "b" * 15100}]),  # Read, 30100 chars (sum)
            assist({"input_tokens": 200, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10},
                   [{"type": "tool_use", "id": "toolu_3", "name": "Write"}]),
            user_result("toolu_3", "y" * 12000),           # Write, 12000 chars
            user_result("toolu_99", "z" * 5000),           # unknown, 5000 chars
        ])
        r = hcc.analyse(p, 100000, 150, 2)
        self.assertEqual(len(r["top"]), 2)
        self.assertEqual(r["top"][0]["tool"], "Bash")
        self.assertEqual(r["top"][0]["chars"], 41200)
        self.assertEqual(r["top"][1]["tool"], "Read")
        self.assertEqual(r["top"][1]["chars"], 30100)

    def test_past_line_by_tokens_only(self):
        """past_line true when current_tokens > max_tokens."""
        p = Path(self.tmp) / "t3.jsonl"
        write(p, [
            assist({"input_tokens": 120000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10}),
        ])
        r = hcc.analyse(p, 100000, 150, 3)
        self.assertTrue(r["past_line"])
        self.assertIn("context 120000 tokens is over the 100000 line", r["reasons"])

    def test_past_line_by_turns_only(self):
        """past_line true when turns > max_turns."""
        p = Path(self.tmp) / "t4.jsonl"
        write(p, [
            assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10}),
            assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10}),
            assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10}),
        ])
        r = hcc.analyse(p, 100000, 2, 3)
        self.assertTrue(r["past_line"])
        self.assertIn("3 turns is over the 2 line", r["reasons"])

    def test_neither_line_ok(self):
        """Neither limit exceeded -> past_line false, ok line in text output."""
        p = Path(self.tmp) / "t5.jsonl"
        write(p, [
            assist({"input_tokens": 1000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10}),
        ])
        r = hcc.analyse(p, 100000, 150, 3)
        self.assertFalse(r["past_line"])
        # Check text output
        buf = StringIO()
        with redirect_stdout(buf):
            hcc.main([str(p)])
        out = buf.getvalue()
        self.assertIn("ok: under both lines", out)

    def test_default_folder_picks_newest(self):
        """Two files with different mtimes, --folder picks the newer one."""
        f1 = Path(self.tmp) / "old.jsonl"
        f2 = Path(self.tmp) / "new.jsonl"
        write(f1, [assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10})])
        write(f2, [assist({"input_tokens": 200, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10})])
        os.utime(f1, (1_700_000_000, 1_700_000_000))
        os.utime(f2, (1_700_000_100, 1_700_000_100))
        # Call main with --folder
        buf = StringIO()
        with redirect_stdout(buf):
            hcc.main(["--folder", self.tmp, "--max-tokens", "100000"])
        out = buf.getvalue()
        self.assertIn("new.jsonl", out)
        self.assertNotIn("old.jsonl", out)

    def test_no_usage_empty_missing_exits_2(self):
        """No usage / empty file / missing folder -> exit 2."""
        # Empty file
        p1 = Path(self.tmp) / "empty.jsonl"
        p1.write_text("")
        buf = StringIO()
        with redirect_stdout(buf):
            code = hcc.main([str(p1)])
        self.assertEqual(code, 2)

        # File with no assistant usage
        p2 = Path(self.tmp) / "noassist.jsonl"
        write(p2, [{"type": "user", "message": {"content": "hello"}}])
        buf = StringIO()
        with redirect_stdout(buf):
            code = hcc.main([str(p2)])
        self.assertEqual(code, 2)

        # Missing file
        buf = StringIO()
        with redirect_stdout(buf):
            code = hcc.main([str(Path(self.tmp) / "missing.jsonl")])
        self.assertEqual(code, 2)

        # Missing folder (no jsonl files)
        empty_dir = Path(self.tmp) / "empty_dir"
        empty_dir.mkdir()
        buf = StringIO()
        with redirect_stdout(buf):
            code = hcc.main(["--folder", str(empty_dir)])
        self.assertEqual(code, 2)

    def test_output_never_contains_message_text(self):
        """Output never contains message text: marker in tool result and assistant text block absent from stdout."""
        p = Path(self.tmp) / "secret.jsonl"
        write(p, [
            assist({"input_tokens": 1000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10},
                   [{"type": "tool_use", "id": "toolu_1", "name": "Bash"},
                    {"type": "text", "text": "assistant says SECRET-MARKER-123 here"}]),
            user_result("toolu_1", "tool result has SECRET-MARKER-123 inside"),
        ])
        # Text mode
        buf = StringIO()
        with redirect_stdout(buf):
            hcc.main([str(p)])
        out = buf.getvalue()
        self.assertNotIn("SECRET-MARKER-123", out)

        # JSON mode
        buf = StringIO()
        with redirect_stdout(buf):
            hcc.main([str(p), "--json"])
        out = buf.getvalue()
        self.assertNotIn("SECRET-MARKER-123", out)
        # Verify JSON is valid
        data = json.loads(out)
        self.assertEqual(data["file"], "secret.jsonl")

    def test_non_json_lines_skipped(self):
        """A line that is not JSON is skipped without error."""
        p = Path(self.tmp) / "badlines.jsonl"
        p.write_text("not json at all\n" +
                     json.dumps(assist({"input_tokens": 500, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10})) + "\n" +
                     "also not json\n")
        r = hcc.analyse(p, 100000, 150, 3)
        self.assertEqual(r["turns"], 1)
        self.assertEqual(r["current_tokens"], 500)

    def test_main_returns_exit_codes(self):
        """main returns 0 when ok, 1 when past line, 2 when no transcript/usage."""
        p = Path(self.tmp) / "ok.jsonl"
        write(p, [assist({"input_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10})])
        self.assertEqual(hcc.main([str(p)]), 0)

        p2 = Path(self.tmp) / "over.jsonl"
        write(p2, [assist({"input_tokens": 200000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 10})])
        self.assertEqual(hcc.main([str(p2)]), 1)

        p3 = Path(self.tmp) / "none.jsonl"
        write(p3, [{"type": "user"}])
        self.assertEqual(hcc.main([str(p3)]), 2)


if __name__ == "__main__":
    unittest.main()
