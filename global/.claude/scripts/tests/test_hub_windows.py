"""hub_windows.py: how many hub windows are open and which is his, on a made-up sessions folder and /proc."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "hub_windows.py"


class HubWindows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        for name in ("sessions", "projects", "proc"):
            (self.d / name).mkdir()

    def window(self, pid, typed=None, cwd="/w", env=b"HOME=/h\0", kind="interactive", start="55", alive=True):
        sid = f"{pid:08d}-0000"
        (self.d / "sessions" / f"{pid}.json").write_text(json.dumps(
            {"pid": pid, "sessionId": sid, "cwd": cwd, "kind": kind, "procStart": "55", "name": f"tab {pid}"}))
        if typed:
            (self.d / "projects" / f"{sid}.jsonl").write_text(json.dumps(
                {"type": "user", "timestamp": typed, "origin": {"kind": "human"},
                 "message": {"content": "which window"}}) + "\n")
        if not alive:
            return
        here = self.d / "proc" / str(pid)
        (here / "fd").mkdir(parents=True)
        (here / "environ").write_bytes(env)
        (here / "stat").write_text(f"{pid} (claude) " + " ".join(["S"] + ["0"] * 18 + [start]) + "\n")
        os.symlink(f"/dev/pts/{pid}", here / "fd" / "0")

    def count(self):
        return subprocess.run([sys.executable, str(SCRIPT), "--sessions", str(self.d / "sessions"), "--projects",
                               str(self.d / "projects"), "--repos", "/w", "--proc", str(self.d / "proc")],
                              capture_output=True, text=True, timeout=60)

    def test_one_hub_beside_lanes_dead_reused_and_other_folders(self):
        self.window(1, "2026-01-02T09:00:00Z")
        self.window(2, env=b"HOME=/h\0AFA_LANE=x\0")
        self.window(3, cwd="/w/other")
        self.window(4, kind="bg")
        self.window(5, alive=False)
        self.window(6, start="77")
        r = self.count()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('HUB WINDOWS 1 | HIS "tab 1" 00000001 on /dev/pts/1', r.stdout)

    def test_two_hubs_names_the_one_he_typed_in_last(self):
        self.window(1, "2026-01-02T09:00:00Z")
        self.window(2, "2026-01-02T10:00:00Z")
        r = self.count()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('HUB WINDOWS 2 | HIS "tab 2"', r.stdout)
        self.assertIn('other: "tab 1"', r.stdout)

    def test_typed_in_neither_is_said_not_guessed(self):
        self.window(1)
        self.window(2)
        self.assertIn("HUB WINDOWS 2 | HIS unknown", self.count().stdout)

    def test_no_hub(self):
        r = self.count()
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "HUB WINDOWS 0"))

    def said(self, name, *texts, start=9):
        """One transcript of typed lines, a minute apart; a text starting "/" is a slash command."""
        rows = []
        for n, text in enumerate(texts):
            content = f"<command-name>{text}</command-name>" if text.startswith("/") else text
            rows.append(json.dumps({"type": "user", "timestamp": f"2026-01-02T{start:02d}:{n:02d}:00Z",
                                    "origin": {"kind": "human"}, "message": {"content": content}}) + "\n")
        (self.d / "projects" / f"{name}.jsonl").write_text("".join(rows))

    def away(self, words):
        return subprocess.run([sys.executable, str(SCRIPT), "--away", words, "--projects", str(self.d / "projects")],
                              capture_output=True, text=True, timeout=60)

    def test_a_line_typed_beside_a_machine_line_is_him_back(self):
        self.said("a", "I'm going to bed")
        for name, texts in (("b", ("Hub: report now", "are you there")), ("c", ("which one", "Hub: x", "/clear"))):
            with self.subTest(name):
                self.said(name, *texts, start=10)
                r = self.away("I'm going to bed")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("he is back", r.stdout)
                (self.d / "projects" / f"{name}.jsonl").unlink()

    def test_what_a_machine_types_into_a_lane_is_not_him_back(self):
        self.said("a", "I'm going to bed")
        self.said("b", "/clear", "Hub: your context was cleared", "/model", start=10)
        r = self.away("I'm going to bed")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_an_unreadable_transcript_refuses(self):
        self.said("a", "I'm going to bed")
        (self.d / "projects" / "b.jsonl").mkdir()
        r = self.away("I'm going to bed")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("cannot read", r.stdout)

    def test_only_a_whole_statement_that_he_is_away_counts(self):
        yes = (("I'm away.", "I'm away"), ("ok, I'm going to bed now", "I'm going to bed"),
               ("I'll be away for 3 hours.", "I'll be away"), ("Good night!", "Good night"))
        no = (("I'm out of patience with this", "I'm out"), ("I'm leaving that to you", "I'm leaving"),
              ("I'm away tomorrow", "I'm away"), ("I'm going to bed later", "I'm going to bed"),
              ("Do you think I'm away?", "I'm away"), ("when I'm away, wait", "I'm away"))
        for good, cases in ((0, yes), (1, no)):
            for text, words in cases:
                with self.subTest(text):
                    self.said("a", text)
                    self.assertEqual(self.away(words).returncode, good, self.away(words).stdout)


if __name__ == "__main__":
    unittest.main()
