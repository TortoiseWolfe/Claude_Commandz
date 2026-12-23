"""ask_saved.py: what Jonathan already said is found before he is asked again, and no secret is printed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ask_saved.py")


class AskSaved(unittest.TestCase):
    def setUp(self):
        self.h = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.h)

    def put(self, rel, text):
        path = os.path.join(self.h, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def ask(self, *words):
        r = subprocess.run([sys.executable, "-I", SCRIPT, *words], env={"HOME": self.h, "PATH": os.environ["PATH"]},
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout

    def typed(self, *rows):
        self.put(".claude/history.jsonl", "".join(json.dumps(r) + "\n" for r in rows))

    def test_his_answer_is_found_with_its_date_and_line(self):
        self.put(".claude/state/lanes/jonathan-goal-2026-12-22-answers-1.md", "Head\n\nYes, publish page 48.\n")
        code, out = self.ask("page 48", "publish")
        self.assertEqual(code, 0)
        self.assertIn("2026-12-22  %s/.claude/state/lanes/jonathan-goal-2026-12-22-answers-1.md:3" % self.h, out)
        self.assertIn("Yes, publish page 48.", out)

    def test_every_word_must_be_in_the_same_passage(self):
        self.put(".claude/state/lanes/jonathan-goal-2026-12-22.md", "publish the deck\n\npage 48 is wrong\n")
        code, out = self.ask("page 48", "publish")
        self.assertEqual(code, 1)
        self.assertIn("does not prove he never answered", out)

    def test_typed_and_pasted_words_are_found_and_lane_launch_lines_are_not(self):
        self.typed({"display": "[Pasted text #1]", "timestamp": 1797900000000,
                    "pastedContents": {"1": {"content": "merge the walrus change"}}},
                   {"display": "Your task is in /x/prompt.md. walrus", "timestamp": 1797900000001},
                   {"display": "walrus without a time"})
        code, out = self.ask("walrus")
        self.assertEqual(code, 0)
        self.assertIn("== pasted (1 found, 1 shown): may be someone else's words, never an approval", out)
        self.assertNotIn("== typed", out)                 # pasted text is never shown as his, and the launch line is left out
        self.assertIn("merge the walrus change", out)

    def test_typed_words_rank_above_pasted_ones_and_no_match_spans_the_two(self):
        self.typed({"display": "walrus yes [Pasted text #1]", "timestamp": 1797900000000,
                    "pastedContents": {"1": {"content": "walrus publish it, says the page"}}})
        out = self.ask("walrus")[1]
        self.assertLess(out.index("== typed"), out.index("== pasted"))
        self.assertEqual(self.ask("yes", "publish")[0], 1)

    def test_his_words_come_before_the_hubs_notes_and_newest_first(self):
        self.put(".claude/state/hub-handoff-2026-12-23-0900.md", "walrus, the hub says\n")
        self.put(".claude/state/lanes/jonathan-goal-2026-12-20.md", "walrus old\n")
        self.put(".claude/state/lanes/jonathan-goal-2026-12-22.md", "walrus new\n")
        out = self.ask("walrus")[1]
        self.assertLess(out.index("walrus new"), out.index("walrus old"))
        self.assertLess(out.index("walrus old"), out.index("walrus, the hub says"))
        self.assertIn("not his words", out)

    def test_a_passage_copied_into_several_files_shows_once(self):
        for n in ("0900", "1000"):
            self.put(".claude/state/hub-handoff-2026-12-23-%s.md" % n, "walrus line\n")
        self.assertIn("== handoff (1 found, 1 shown)", self.ask("walrus")[1])

    def test_a_secret_in_a_hit_is_masked(self):
        token = "ghp_" + "a1B2" * 9          # built here so no scanner reads a token in this file
        self.put(".claude/state/lanes/jonathan-goal-2026-12-22.md", "walrus %s\n" % token)
        out = self.ask("walrus")[1]
        self.assertIn("walrus", out)
        self.assertNotIn(token, out)

    def test_a_password_line_below_the_first_line_is_masked(self):
        first, later = "hunt" + "er42xq", "correct horse " + "battery staple"    # built here so no scanner reads a password
        for n, (value, end) in enumerate(((first, "\n"), (later, "\n"), (later, "\r"))):
            text = end.join(["walrus%d login" % n, "password: " + value])
            self.typed({"display": text, "timestamp": 1797900000000})
            out = self.ask("walrus%d" % n)[1]
            self.assertIn("walrus%d login" % n, out)
            self.assertNotIn(value, out)

    def test_a_value_on_the_line_below_its_label_is_masked(self):
        value = "a1B2" + "c3D4e5F6g7H8"                  # built here so no scanner reads a password
        words = "correct horse " + "battery staple"
        for n, (label, value) in enumerate((("password:", value), ("Authorization: Bearer", value), ("password:", words))):
            self.typed({"display": "heron%d\n%s\n%s" % (n, label, value), "timestamp": 1797900000000})
            out = self.ask("heron%d" % n)[1]
            self.assertIn("heron%d" % n, out)
            self.assertNotIn(value, out)


if __name__ == "__main__":
    unittest.main()
