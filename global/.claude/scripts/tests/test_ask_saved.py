"""ask_saved.py: where Jonathan already answered is found before he is asked again, and no saved text is ever printed."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ask_saved.py")
ANSWERS = ".claude/state/lanes/jonathan-goal-2026-12-22.md"
HANDOFF = ".claude/state/hub-handoff-2026-12-22.md"
NOTHING = "no saved passage holds all of those words (try fewer words; this does not prove he never answered)"


class Home(unittest.TestCase):
    """A throwaway home folder and the script run against it. Holds no tests."""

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
        return r.returncode, r.stdout + r.stderr

    def at(self, rel, line):
        return "%s:%d" % (os.path.join(self.h, rel), line)


class AskSaved(Home):
    def test_his_answer_is_found_with_its_date_file_and_line(self):
        self.put(ANSWERS, "Head\n\nYes, publish page 48.\n")
        code, out = self.ask("page 48", "publish")
        self.assertEqual(code, 0)
        self.assertEqual(out, "== answers (1 found, 1 shown)\n2026-12-22  %s\n" % self.at(ANSWERS, 3))

    def test_every_word_must_be_in_the_same_passage(self):
        self.put(ANSWERS, "publish the deck\n\npage 48 is wrong\n")
        self.assertEqual(self.ask("page 48", "publish"), (1, NOTHING + "\n"))

    def test_a_quoted_phrase_is_matched_across_a_line_break(self):
        self.put(ANSWERS, "publish page\n48 today\n")
        code, out = self.ask("Page  48")
        self.assertEqual(code, 0)
        self.assertIn(self.at(ANSWERS, 1), out)

    def test_answers_come_first_and_the_hubs_notes_say_they_are_not_his_words(self):
        self.put(HANDOFF, "deck went out\n")
        self.put(ANSWERS, "send the deck\n")
        code, out = self.ask("deck")
        self.assertEqual(code, 0)
        self.assertLess(out.index("== answers"), out.index("== handoff"))
        self.assertIn("== handoff (1 found, 1 shown): the hub's notes, not his words\n", out)

    def test_newest_first_and_max_limits_what_is_shown(self):
        for day in ("20", "22", "21"):
            self.put(".claude/state/lanes/jonathan-goal-2026-12-%s.md" % day, "deck number %s\n" % day)
        code, out = self.ask("deck", "--max", "2")
        self.assertEqual(code, 0)
        self.assertIn("== answers (3 found, 2 shown)", out)
        self.assertEqual(re.findall(r"^(2026-12-\d\d)  ", out, re.M), ["2026-12-22", "2026-12-21"])

    def test_a_passage_copied_into_two_files_is_reported_once(self):
        self.put(".claude/state/lanes/jonathan-goal-2026-12-20.md", "send the deck\n")
        self.put(ANSWERS, "send the deck\n")
        code, out = self.ask("deck")
        self.assertIn("== answers (1 found, 1 shown)", out)
        self.assertIn(self.at(ANSWERS, 1), out)

    def test_an_empty_word_is_refused(self):
        code, _ = self.ask(" ")
        self.assertEqual(code, 2)


class ItCannotShowAPassword(Home):
    """Jonathan, 23 Dec 2026: "hold until it can't show a password." Nothing saved is printed, so no spelling of one gets out."""

    # Made up here. Ordinary words first: nothing about their shape gives them away.
    SECRETS = ("purple monkey dishwasher", "marmalade", "Pa$$walnut", "4821", "correct\nhorse battery")

    def test_the_output_is_the_same_whatever_the_passage_says_around_the_search_word(self):
        for rel in (ANSWERS, HANDOFF):
            outputs = set()
            for secret in self.SECRETS + ("",):
                self.put(rel, "the wifi password is %s\nrouter %s\n" % (secret.replace("\n", " "), secret.replace("\n", " ")))
                code, out = self.ask("router")
                self.assertEqual(code, 0, rel)
                outputs.add(out)
            self.assertEqual(len(outputs), 1, outputs)
            os.remove(os.path.join(self.h, rel))

    def test_every_printed_line_is_a_heading_or_a_place(self):
        for rel in (ANSWERS, HANDOFF):
            for secret in self.SECRETS:
                self.put(rel, "router\n%s\n\n%s router\n" % (secret, secret))
                code, out = self.ask("router")
                self.assertEqual(code, 0)
                for line in out.splitlines():
                    self.assertRegex(line, r"^(== (answers|handoff) \(\d+ found, \d+ shown\).*|\d{4}-\d\d-\d\d  %s:\d+)$"
                                     % re.escape(os.path.join(self.h, rel)))
            os.remove(os.path.join(self.h, rel))

    def test_typed_and_pasted_history_is_never_searched(self):
        rows = [{"display": "the wifi password is purple monkey dishwasher", "timestamp": 1798000000000, "sessionId": "a",
                 "pastedContents": {"1": {"content": "pasted marmalade router"}}}]
        self.put(".claude/history.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        for word in ("wifi", "monkey", "marmalade", "router"):
            self.assertEqual(self.ask(word), (1, NOTHING + "\n"), word)


if __name__ == "__main__":
    unittest.main()
