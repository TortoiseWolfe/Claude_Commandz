"""ask_saved.py: where Jonathan already answered is found before he is asked again. A search prints no saved text and no name."""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "ask_saved.py")
sys.path.insert(0, os.path.dirname(HERE))
import ask_saved  # noqa: E402

LANES = ".claude/state/lanes"
ANSWERS = LANES + "/jonathan-goal-2026-12-22.md"
HANDOFF = ".claude/state/hub-handoff-2026-12-22.md"
NOTHING = "no saved passage holds all of those words (try fewer words; this does not prove he never answered)"
LINE = r"(== (answers|handoff) \(\d+ found, \d+ shown\)(: the hub's notes, not his words)?|match \d+  \d{4}-\d\d-\d\d  line \d+)"
# All made up. Ordinary words first: nothing about their shape gives them away.
MADE_UP = ("purple monkey dishwasher", "Tr0ub4dor&3", "hunter2", "zebra", "pässwört-☃", "9731")


def day(stamp):
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


class Home(unittest.TestCase):
    """A throwaway home folder and the script run against it. Holds no tests."""

    STAMP = 1797955200  # a fixed day for every file, so dates in the output are known

    def setUp(self):
        self.h = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.h)
        os.makedirs(os.path.join(self.h, LANES))

    def path(self, rel):
        return os.path.join(self.h, rel)

    def put(self, rel, text, stamp=None):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, (stamp or self.STAMP,) * 2)

    def ask(self, *words, home=None):
        r = subprocess.run([sys.executable, "-I", "-B", SCRIPT, *words], env={"HOME": home or self.h},
                           capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr

    def lines(self, out):
        for line in out.splitlines():
            self.assertRegex(line, "^%s$" % LINE)
        return re.findall(r"^match (\d+)  (\S+)  line (\d+)$", out, re.M)


class AskSaved(Home):
    def test_his_answer_is_found_with_a_number_a_day_and_a_line(self):
        self.put(ANSWERS, "Head\n\nYes, publish page 480.\n")
        self.assertEqual(self.ask("publish", "480"),
                         (0, "== answers (1 found, 1 shown)\nmatch 1  %s  line 3\n" % day(self.STAMP)))

    def test_every_word_must_be_in_the_same_passage(self):
        self.put(ANSWERS, "publish the deck\n\npage 480 is wrong\n")
        self.assertEqual(self.ask("page 480", "publish"), (1, NOTHING + "\n"))

    def test_words_match_in_any_order_case_and_across_lines(self):
        self.put(ANSWERS, "Publish the page\n**today**, please.\n")
        self.assertEqual(self.lines(self.ask("TODAY publish")[1]), [("1", day(self.STAMP), "1")])

    def test_answers_come_first_and_numbers_run_on(self):
        self.put(HANDOFF, "deck went out\n")
        self.put(ANSWERS, "send the deck\n")
        code, out = self.ask("deck")
        self.assertEqual(code, 0)
        self.assertEqual([n for n, _, _ in self.lines(out)], ["1", "2"])
        self.assertLess(out.index("== answers"), out.index("== handoff"))
        self.assertIn("== handoff (1 found, 1 shown): the hub's notes, not his words\n", out)

    def test_newest_first_and_max_limits_what_is_listed(self):
        for i in (1, 3, 2):
            self.put(LANES + "/jonathan-goal-%d.md" % i, "deck number %d\n" % i, self.STAMP + i * 86400)
        code, out = self.ask("deck", "--max", "2")
        self.assertIn("== answers (3 found, 2 shown)", out)
        self.assertEqual([d for _, d, _ in self.lines(out)], [day(self.STAMP + 3 * 86400), day(self.STAMP + 2 * 86400)])

    def test_a_planted_copy_counts_the_same_whether_or_not_it_is_exact(self):
        self.put(ANSWERS, "the deck password is $$Kp9xR!!\n")
        outputs = set()
        for guess in ("$$Kp9xR!!", "kp9xr", "KP9XR?"):
            self.put(LANES + "/jonathan-goal-planted.md", "the deck password is %s\n" % guess)
            outputs.add(self.ask("deck")[1])
        self.assertEqual(len(outputs), 1, outputs)
        self.assertIn("== answers (2 found, 2 shown)", outputs.pop())

    def test_only_a_newline_moves_the_line_number(self):
        self.put(ANSWERS, "one\x0cstill one\u2028and one\n\nmarmalade\n")
        self.assertEqual(self.lines(self.ask("marmalade")[1])[0][2], "3")


class Guessing(Home):
    def test_part_of_a_word_never_matches_so_none_can_be_spelled_out(self):
        self.put(ANSWERS, "the password is purplemonkey7 today\n")
        secret = "purplemonkey7"
        for end in range(3, len(secret)):
            self.assertEqual(self.ask("password", secret[:end]), (1, NOTHING + "\n"), secret[:end])
            self.assertEqual(self.ask("password", secret[-end:]), (1, NOTHING + "\n"), secret[-end:])
        self.assertEqual(self.ask("password", secret)[0], 0)

    def test_short_words_and_wildcards_are_refused(self):
        self.put(ANSWERS, "pin 48 is ok\n")
        for words in (("48",), ("ok",), ("pin 4",), ("pi*",), ("pin?",), ("*",), (" ",), ("",), ("...",), ("pin", "a")):
            code, out = self.ask(*words)
            self.assertEqual(code, 2, words)
            self.assertNotIn("match", out.replace("without wildcards", ""))

    def test_the_help_says_what_a_guess_can_learn(self):
        text = " ".join(self.ask("--help")[1].split())
        self.assertIn("A hit confirms the whole words you typed", text)
        self.assertIn("Punctuation at a word's ends is ignored", text)
        self.assertNotIn("--open", text)

    def test_unreadable_bytes_cannot_be_used_as_a_wildcard(self):
        with open(self.path(ANSWERS), "wb") as f:
            f.write("the key is K\u00f6ln\u00a3Turm42\n".encode("cp1252"))
        for words in (("K\ufffdln\ufffdTurm42",), ("key", "Turm42\ufffd")):
            code, out = self.ask(*words)
            self.assertEqual(code, 2, words)
            self.assertNotIn("match  ", out)
            self.assertNotIn("==", out)
        self.assertEqual(self.ask("K\u00f6ln\u00a3Turm42"), (1, NOTHING + "\n"))


class ItCannotShowAPassword(Home):
    """Jonathan, 1 Jan 2027: "only after a fresh reader has proved it can't show a password, even one written in an ordinary
    sentence." A search prints headings, numbers and days, so nothing from a file's words or its name gets out."""

    def test_the_output_is_the_same_whatever_the_passage_says_around_the_search_word(self):
        for rel in (ANSWERS, HANDOFF):
            outputs = set()
            for secret in MADE_UP + ("",):
                self.put(rel, "the wifi password is %s\nrouter %s\n" % (secret, secret))
                code, out = self.ask("router")
                self.assertEqual(code, 0, rel)
                self.lines(out)
                outputs.add(out)
            self.assertEqual(len(outputs), 1, outputs)
            os.remove(self.path(rel))

    def test_a_file_name_is_never_printed(self):
        names = ["jonathan-goal-2026-12-22-wifi-is-%s.md" % s for s in MADE_UP]
        names += ["jonathan-goal-2026-12-22-9731.md", "jonathan-goal-purplemonkey7.md", "jonathan-goal-\x1b[31mzebra.md",
                  "jonathan-goal-a\n== answers (9 found, 9 shown)\nmatch 9  purplemonkey7.md"]
        expected = None
        for name in names:
            self.put(LANES + "/" + name, "marmalade\n")
            code, out = self.ask("marmalade")
            self.assertEqual(code, 0, name)
            expected = expected or out
            self.assertEqual(out, expected, name)
            os.remove(self.path(LANES + "/" + name))

    def test_a_folder_name_is_never_printed_and_brackets_in_it_do_not_hide_the_files(self):
        home = self.path("purplemonkey7-[a]")
        self.put("purplemonkey7-[a]/" + ANSWERS, "marmalade\n")
        self.assertEqual(self.ask("marmalade", home=home),
                         (0, "== answers (1 found, 1 shown)\nmatch 1  %s  line 1\n" % day(self.STAMP)))

    def test_a_file_name_does_not_change_the_order_of_the_matches(self):
        outputs = set()
        for name in ("aaa-purplemonkey7", "zzz-purplemonkey7", "mmm"):
            self.put(LANES + "/jonathan-goal-%s.md" % name, "marmalade\n")
            self.put(LANES + "/jonathan-goal-n-planted.md", "\n\n\nmarmalade and more\n")
            outputs.add(self.ask("marmalade")[1])
            os.remove(self.path(LANES + "/jonathan-goal-%s.md" % name))
        self.assertEqual(len(outputs), 1, outputs)
        self.assertEqual([line for _, _, line in self.lines(outputs.pop())], ["1", "4"])

    def test_typed_and_pasted_history_is_never_searched_even_through_a_link(self):
        rows = [{"display": "the wifi password is purple monkey dishwasher", "timestamp": 1798000000000, "sessionId": "a",
                 "pastedContents": {"1": {"content": "pasted marmalade router"}}}]
        self.put(".claude/history.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        for word in ("wifi", "monkey", "marmalade", "router"):
            self.assertEqual(self.ask(word), (1, NOTHING + "\n"), word)
        os.symlink(self.path(".claude/history.jsonl"), self.path(LANES + "/jonathan-goal-link.md"))
        code, out = self.ask("monkey")
        self.assertEqual(code, 2)
        self.assertNotIn("match", out)

    def test_it_writes_nothing(self):
        self.put(ANSWERS, "send the deck\n")

        def tree():
            return sorted((p, os.lstat(p).st_mtime_ns) for root, dirs, files in os.walk(self.h)
                          for p in [root] + [os.path.join(root, f) for f in files])

        before = tree()
        self.ask("deck")
        self.ask("nothing-here")
        self.assertEqual(tree(), before)


class WhatCannotBeRead(Home):
    def check(self, out):
        self.assertNotIn("Traceback", out)
        self.assertNotIn(self.h, out)
        self.assertIn("could not read 1 saved file(s) or folder(s)", out)

    def broken(self, make):
        self.put(ANSWERS, "send the deck\n")
        make(self.path(LANES + "/jonathan-goal-x.md"))
        code, out = self.ask("deck")
        self.assertEqual(code, 0)
        self.assertIn("match 1  ", out)
        self.check(out)
        code, out = self.ask("absent")
        self.assertEqual(code, 2)
        self.assertNotIn(NOTHING, out)
        self.check(out)

    def test_a_broken_link(self):
        self.broken(lambda p: os.symlink(p + ".gone", p))

    def test_a_named_pipe_does_not_hang_it(self):
        self.broken(os.mkfifo)

    def test_a_folder_with_a_matching_name(self):
        self.broken(os.mkdir)

    def test_a_folder_that_cannot_be_listed(self):
        self.put(HANDOFF, "send the deck\n")
        os.rmdir(self.path(LANES))
        self.put(LANES, "a file where the folder belongs")
        code, out = self.ask("absent")
        self.assertEqual(code, 2)
        self.assertNotIn(NOTHING, out)
        self.check(out)

    def test_an_unexpected_error_prints_only_its_kind(self):
        out = io.StringIO()
        with unittest.mock.patch.object(ask_saved, "search", side_effect=ValueError("purplemonkey7")), \
                contextlib.redirect_stderr(out):
            self.assertEqual(ask_saved.run(["deck"]), 2)
        self.assertIn("stopped on ValueError", out.getvalue())
        self.assertNotIn("purplemonkey7", out.getvalue())


class NothingOpensAPassage(Home):
    SECRET = "the deck password is purplemonkey7"

    def refused(self, out):
        self.assertIn("unrecognized arguments: --op", out)
        for piece in ("password", "purplemonkey7", "jonathan-goal"):
            self.assertNotIn(piece, out)

    def test_asking_to_open_a_match_fails_and_shows_nothing(self):
        self.put(ANSWERS, self.SECRET + "\n")
        for flag in (("--open", "1"), ("--open=1",), ("--op", "1")):
            code, out = self.ask("deck", *flag)
            self.assertEqual(code, 2, flag)
            self.refused(out)

    def test_a_faked_terminal_gets_nothing_either(self):
        """The second reader got the whole passage through `script`, which gives a program a terminal with no person at it."""
        self.put(ANSWERS, self.SECRET + "\n")
        tool = shutil.which("script")
        self.assertIsNotNone(tool, "this test needs the `script` tool")
        command = shlex.join([sys.executable, "-I", "-B", SCRIPT, "deck", "--open", "1"])
        r = subprocess.run([tool, "-qec", command, "/dev/null"], env={"HOME": self.h, "TERM": "xterm", "SHELL": "/bin/sh"},
                           capture_output=True, text=True, timeout=30, input="q")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.refused(r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
