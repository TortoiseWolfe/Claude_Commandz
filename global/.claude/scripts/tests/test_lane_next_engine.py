"""Tests for lane_next_engine.py (token study item 5) and engine_blocks.py reset. Made-up lanes in a temporary HOME."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import engine_blocks  # noqa: E402

HELPER = SCRIPTS / "lane_next_engine.py"
EASTERN = ZoneInfo("America/New_York")


class NextEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.lanes = self.home / ".claude/state/lanes"
        self.blocks = self.home / "blocks.json"

    def make_lane(self, name, engine, model="sonnet", prompt="Build the thing.\n\nSecond paragraph.\n", handoff=None):
        folder = self.lanes / ("2026-11-28-" + name)
        folder.mkdir(parents=True)
        (folder / "prompt.md").write_text(prompt, encoding="utf-8")
        if handoff is not None:
            (folder / "handoff.md").write_text(handoff, encoding="utf-8")
        row = ["2026-11-28", name, "/work/" + name, model, engine, str(folder / "prompt.md"), str(folder / "report.md"), "-"]
        with open(self.lanes / "index.tsv", "a", encoding="utf-8") as f:
            f.write("\t".join(row) + "\n")
        return folder

    def run_helper(self, *args):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", ""), "AFA_ENGINE_BLOCKS": str(self.blocks)}
        r = subprocess.run([sys.executable, "-I", str(HELPER), *args], env=env, capture_output=True, text=True, timeout=30)
        return r, dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)

    def block(self, engine, seconds):
        data = json.loads(self.blocks.read_text()) if self.blocks.exists() else {}
        now = time.time()
        data[engine] = {"until": now + seconds, "evidence": now, "source": "test"}
        self.blocks.write_text(json.dumps(data))

    def test_agy_goes_to_codex_and_the_old_prompt_is_kept(self):
        folder = self.make_lane("alpha", "agy", handoff="# Hand-off\n\n## Done\nPR 1 opened.\n\n## Next step\nfix CI\n")
        r, f = self.run_helper("alpha")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((f["engine"], f["model"], f["wait"]), ("codex", "sonnet", "0"))
        self.assertEqual(f["dir"], "/work/alpha")
        new = Path(f["prompt"])
        self.assertEqual(new, folder / "prompt-codex.md")
        text = new.read_text()
        self.assertTrue(text.startswith("Continuing on codex: the lane's engine (agy) ran out of usage."))
        self.assertIn("PR 1 opened.", text)
        self.assertNotIn("fix CI", text)  # only the Done section
        self.assertIn("Build the thing.\n\nSecond paragraph.", text)
        self.assertEqual((folder / "prompt.md").read_text(), "Build the thing.\n\nSecond paragraph.\n")

    def test_a_blocked_engine_is_skipped(self):
        self.make_lane("beta", "agy")
        self.block("codex", 3600)
        self.block("copilot", 3600)
        r, f = self.run_helper("beta")
        self.assertEqual(f["engine"], "opencode")

    def test_a_lane_with_no_github_access_never_moves_to_copilot(self):
        folder = self.make_lane("zeta", "codex")
        (self.lanes / (".no-github-" + folder.name)).write_text("")
        r, f = self.run_helper("zeta")
        self.assertEqual(f["engine"], "opencode", r.stderr)
        r, f = self.run_helper("zeta", "--at-reset")
        self.assertEqual(f["engine"], "opencode", r.stderr)

    def test_everything_blocked_ends_on_claude_sonnet(self):
        self.make_lane("gamma", "codex")
        self.block("copilot", 3600)
        self.block("opencode", 3600)
        r, f = self.run_helper("gamma")
        self.assertEqual((f["engine"], f["model"]), ("claude", "sonnet"))

    def test_at_reset_takes_the_next_engine_and_waits_for_its_block(self):
        self.make_lane("delta", "agy")
        self.block("codex", 1800)
        r, f = self.run_helper("delta", "--at-reset")
        self.assertEqual(f["engine"], "codex")
        self.assertTrue(1700 <= int(f["wait"]) <= 1800, f["wait"])

    def test_at_reset_with_no_block_waits_nothing(self):
        self.make_lane("eps", "agy")
        r, f = self.run_helper("eps", "--at-reset")
        self.assertEqual((f["engine"], f["wait"]), ("codex", "0"))

    def test_a_lane_on_claude_has_nothing_after_it(self):
        self.make_lane("zeta", "subscription")
        r, _ = self.run_helper("zeta")
        self.assertEqual(r.returncode, 3)

    def test_unknown_lane_and_missing_prompt(self):
        r, _ = self.run_helper("nope")
        self.assertEqual(r.returncode, 1)
        folder = self.make_lane("eta", "agy")
        (folder / "prompt.md").unlink()
        r, _ = self.run_helper("eta")
        self.assertEqual(r.returncode, 1)

    def test_a_second_hop_replaces_the_first_paragraph_and_does_not_stack(self):
        folder = self.make_lane("theta", "agy")
        self.run_helper("theta")
        # the lane now runs on codex from the new prompt; point its row at that file
        new_prompt = (folder / "prompt-codex.md").read_text()
        (folder / "prompt.md").write_text(new_prompt)
        with open(self.lanes / "index.tsv", "a", encoding="utf-8") as f:
            f.write("\t".join(["2026-11-28", "theta", "/work/theta", "sonnet", "codex", str(folder / "prompt.md"), str(folder / "report.md"), "-"]) + "\n")
        r, f = self.run_helper("theta")
        self.assertEqual(f["engine"], "copilot")
        text = Path(f["prompt"]).read_text()
        self.assertEqual(text.count("Continuing on "), 1)
        self.assertTrue(text.startswith("Continuing on copilot:"))

    def test_agy_model_and_dry_run_and_field(self):
        folder = self.make_lane("iota", "codex")
        self.block("copilot", 3600)
        self.block("opencode", 3600)
        r, f = self.run_helper("iota", "--dry-run", "--field", "engine")
        self.assertEqual(r.stdout.strip(), "claude")
        self.assertFalse((folder / "prompt-claude.md").exists())

    def test_agy_is_reported_with_its_own_model(self):
        # the order never leads back to agy, so check the model table directly
        sys.path.insert(0, str(SCRIPTS))
        import lane_next_engine
        self.assertEqual(lane_next_engine.MODELS["agy"], "gemini-4-hydrogen-high")


class Resets(unittest.TestCase):
    def test_agy_resets_at_3_am_eastern(self):
        now = datetime(2026, 11, 28, 18, 40, tzinfo=EASTERN).timestamp()
        got = datetime.fromtimestamp(engine_blocks.next_reset("agy", now), EASTERN)
        self.assertEqual((got.day, got.hour, got.minute), (29, 3, 0))

    def test_opencode_resets_at_8_pm_eastern_today_or_tomorrow(self):
        before = datetime(2026, 11, 28, 18, 40, tzinfo=EASTERN).timestamp()
        got = datetime.fromtimestamp(engine_blocks.next_reset("opencode", before), EASTERN)
        self.assertEqual((got.day, got.hour), (28, 20))
        after = datetime(2026, 11, 28, 21, 0, tzinfo=EASTERN).timestamp()
        got = datetime.fromtimestamp(engine_blocks.next_reset("opencode", after), EASTERN)
        self.assertEqual((got.day, got.hour), (29, 20))

    def test_an_engine_with_no_daily_reset_returns_zero(self):
        self.assertEqual(engine_blocks.next_reset("codex"), 0)

    def test_reset_command(self):
        r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "engine_blocks.py"), "reset", "agy"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(int(r.stdout), time.time())


if __name__ == "__main__":
    unittest.main()
