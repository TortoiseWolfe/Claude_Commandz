"""ask_saved.py: what Jonathan already said is found before he is asked again, and no secret is printed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ask_saved.py")
AZ = "abcdefghijklmnopqrstuvwxyz"          # markers are letters only: a digit would make the marker itself look like a password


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
        return r.returncode, r.stdout

    def typed(self, *rows):
        self.put(".claude/history.jsonl", "".join(json.dumps(r) + "\n" for r in rows))


class AskSaved(Home):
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
        self.assertIn(".md:1", out)
        self.assertNotIn(token, out)

    def test_a_password_line_below_the_first_line_is_masked(self):
        first, later = "hunt" + "er42xq", "correct horse " + "battery staple"    # built here so no scanner reads a password
        for n, (value, end) in enumerate(((first, "\n"), (later, "\n"), (later, "\r"))):
            text = end.join(["walrus%s login" % AZ[n], "password: " + value])
            self.typed({"display": text, "timestamp": 1797900000000})
            out = self.ask("walrus%s" % AZ[n])[1]
            self.assertIn("history.jsonl:1", out)
            self.assertNotIn(value, out)

    def test_a_value_on_the_line_below_its_label_is_masked(self):
        value = "a1B2" + "c3D4e5F6g7H8"                  # built here so no scanner reads a password
        words = "correct horse " + "battery staple"
        for n, (label, value) in enumerate((("password:", value), ("Authorization: Bearer", value), ("password:", words))):
            self.typed({"display": "heron%s\n%s\n%s" % (AZ[n], label, value), "timestamp": 1797900000000})
            out = self.ask("heron%s" % AZ[n])[1]
            self.assertIn("history.jsonl:1", out)
            self.assertNotIn(value, out)


# Made-up passwords, built here so no scanner reads one in this file.
MIXED = "Blue" + "Heron" + "42"
BANG = "Tr0ub" + "4dor&3"
SHORT = "hunt" + "er2"
DOLLAR = "Pa$$" + "walnut"
DASHED = "Maple-" + "River-" + "88"
WORDS = "purple " + "monkey " + "dishwasher"
ONE = "marmal" + "ade"


class PasswordsInPlainSentences(Home):
    """Jonathan, 23 Dec 2026: "hold until it can't show a password." A line that may hold one is not printed."""

    def check(self, text, value, marker):
        self.put(".claude/state/lanes/jonathan-goal-2026-12-22.md", text + "\n")
        code, out = self.ask(marker)
        self.assertEqual(code, 0, text)                          # still found: he did say something there
        self.assertIn("jonathan-goal-2026-12-22.md:", out)
        for part in value.split():
            self.assertNotIn(part, out, text)
        self.assertIn("hidden", out)

    def test_a_sentence_that_says_it_is_a_password(self):
        for n, (text, value) in enumerate((("the wifi password is %s", WORDS), ("the router passphrase is now %s ok", WORDS),
                                           ("use %s to sign in", WORDS), ("my login is sam and %s", ONE), ("pw %s", ONE),
                                           ("the PIN is %s", "48" + "21"), ("the gate code is %s", "73" + "915"),
                                           ("the secret word is %s", ONE), ("get into the router with %s", WORDS),
                                           ("to unlock it say %s", ONE), ("%s is the code", "48" + "21"), ("%s is our gate code", "73" + "915"),
                                           ("the recovery phrase is %s", WORDS), ("p/w %s", ONE))):
            self.check("walrus%s " % AZ[n] + text % value, value, "walrus%s" % AZ[n])

    def test_a_sentence_with_no_hint_but_a_value_shaped_like_a_password(self):
        for n, value in enumerate((MIXED, BANG, SHORT, DOLLAR, DASHED)):
            for m, text in enumerate(("I changed it to %s this morning", "just type %s when the router asks", "%s", "it is (%s).")):
                self.check("heron%s%s\n" % (AZ[n], AZ[m]) + text % value, value, "heron%s%s" % (AZ[n], AZ[m]))

    def test_the_value_on_another_line_than_the_word_password(self):
        for n, text in enumerate(("the new password is below\n%s", "the new password is below\n\n%s", "%s\nthat one is the password",
                                  "%s\n\nthat one is the password")):
            self.check("otter%s\n\n" % AZ[n] + text % WORDS, WORDS, "purple")

    def test_a_paste_sent_with_a_message_about_a_password(self):
        self.typed({"display": "here is the password [Pasted text #1]", "timestamp": 1797900000000,
                    "pastedContents": {"1": {"content": "walrus " + WORDS}}})
        out = self.ask("walrus")[1]
        self.assertIn("== pasted (1 found", out)
        self.assertNotIn("monkey", out)

    def test_the_short_message_right_after_one_about_a_password(self):
        self.typed({"display": "I will send the password next", "timestamp": 1797900000000, "sessionId": "s1"},
                   {"display": WORDS, "timestamp": 1797900001000, "sessionId": "s1"})
        out = self.ask("purple")[1]
        self.assertIn("history.jsonl:2", out)
        self.assertNotIn("monkey", out)

    def test_searching_for_another_word_on_the_line_does_not_show_it(self):
        self.check("publish the walrus page, password %s, on Friday" % ONE, ONE, "publish")

    def test_more_ways_of_saying_it(self):
        for n, text in enumerate(("pass: %s", "pass = %s", "my pass is %s", "the pins are %s", "the keys are %s", "passkey %s",
                                  "the code is %s", "my code was %s", "the door code %s", "the combo is %s", "the webhook %s")):
            self.check("lynx%s " % AZ[n] + text % WORDS, WORDS, "lynx%s" % AZ[n])

    def test_numbers_and_symbols(self):
        for n, (text, value) in enumerate((("I changed it to %s this morning", "48#2" + "1!7"), ("the door is %s", "48" + "21"),
                                           ("%s opens the gate", "73" + "915"), ("alarm: %s", "60" + "43"))):
            self.check("vole%s " % AZ[n] + text % value, value, "vole%s" % AZ[n])

    def test_a_bare_number_a_slashed_value_and_two_more_labels(self):
        slashed = "Q7x" + "2m/dor"
        for n, (text, value) in enumerate((("type %s when it asks", "48" + "21"), ("use %s there", slashed),
                                           ("code: %s", WORDS), ("pass - %s", WORDS))):
            self.check("crow%s " % AZ[n] + text % value, value, "crow%s" % AZ[n])

    def test_a_key_or_password_label_joined_to_another_word(self):
        for n, text in enumerate(("apikey is %s", "api_key is %s", "my apikeys are %s", "db_pwd %s", "wifi_pin %s", "ssh_key %s")):
            self.check("toad%s " % AZ[n] + text % WORDS, WORDS, "toad%s" % AZ[n])

    def test_a_value_cut_into_short_pieces_by_slashes(self):
        pieces = "aB3" + "/x9Q/k2M"
        for n, text in enumerate(("type %s there", "type /%s there", "open https://example.com/%s now")):
            self.check("swan%s " % AZ[n] + text % pieces, pieces, "swan%s" % AZ[n])

    def test_the_value_typed_in_the_same_message_as_a_paste_about_a_password(self):
        self.typed({"display": "purple monkey dishwasher ok [Pasted text #1 +5 lines]", "timestamp": 1797900000000, "sessionId": "s1",
                    "pastedContents": {"1": {"content": "Send me the password."}}})
        out = self.ask("purple")[1]
        self.assertIn("history.jsonl:", out)
        self.assertNotIn("monkey", out)

    def test_a_paste_kept_in_the_side_cache_is_judged_and_one_that_is_gone_hides(self):
        self.put(".claude/paste-cache/aaa111.txt", "Send me the password.")
        self.put(".claude/paste-cache/bbb222.txt", "a build log")
        for key, hidden in (("aaa111", True), ("gone333", True), ("bbb222", False)):
            self.typed({"display": "[Pasted text #1 +5 lines]", "timestamp": 1797900000000, "sessionId": "s1",
                        "pastedContents": {"1": {"type": "text", "contentHash": key}}},
                       {"display": WORDS, "timestamp": 1797900001000, "sessionId": "s1"})
            out = self.ask("purple")[1]
            self.assertIn("history.jsonl:", out, key)
            self.assertEqual("monkey" not in out, hidden, key)

    def test_numbers_joined_by_slashes_outside_a_link_or_a_rooted_path(self):
        value = "ab/" + "123/cd"
        self.check("moth " + "type %s there" % value, value, "moth")

    def test_a_value_inside_a_link_or_a_lone_slash_word(self):
        for n, text in enumerate(("open https://example.com/reset/%s now", "open https://example.com/a?x=%s now", "type /%s there")):
            self.check("newt%s " % AZ[n] + text % MIXED, MIXED, "newt%s" % AZ[n])

    def test_the_value_typed_before_or_two_messages_after_or_after_a_paste(self):
        t = 1797900000000
        for name, rows in (("before", [{"display": WORDS}, {"display": "that was the password"}]),
                           ("after", [{"display": "the password comes next"}, {"display": "ok"}, {"display": WORDS}]),
                           ("paste", [{"display": "[Pasted text #1]", "pastedContents": {"1": {"content": "Send me the password."}}},
                                      {"display": WORDS}])):
            self.typed(*[dict(r, timestamp=t + i * 1000, sessionId="s1") for i, r in enumerate(rows)])
            out = self.ask("purple")[1]
            self.assertIn("history.jsonl:", out, name)
            self.assertNotIn("monkey", out, name)

    def test_a_copy_that_hides_less_does_not_replace_one_that_hides_more(self):
        said = SHORT + "x\n" + WORDS
        self.typed({"display": said, "timestamp": 1797900000000, "sessionId": "other"},
                   {"display": "the password comes next", "timestamp": 1797900300000, "sessionId": "s1"},
                   {"display": said, "timestamp": 1797900600000, "sessionId": "s1"})
        out = self.ask("purple")[1]
        self.assertIn("== typed (1 found", out)
        self.assertNotIn("monkey", out)

    def test_ordinary_answers_are_still_shown(self):
        lines = ["Yes, merge 614 after PR#496 on 2026-12-23 at 10:45.", "8. 726: yes on the new terms, both faults fixed.",
                 "Ship Drupal 11.4.15 to NCC-74656 before the 31st.", "Make the 7-day trial obvious, answers-46, page 48.",
                 "Keep C: over 15GB, v2.1 in ~/repos/hub/rules/jonathan.md by 3:05am.",
                 "See https://github.com/TortoiseWolfe/Claude_Commandz/pull/614 for ScriptHammer and GitHub.",
                 "614: yes for Sunday 27 December 2026, 80%+ done, $20 is fine, card #242, tests pass now.",
                 "Put it in /tmp/notes and ~/lanes/2026-12-22-pr-fixes."]
        for n, text in enumerate(lines):
            self.put(".claude/state/lanes/jonathan-goal-2026-12-22.md", "ibis%s %s\n" % (AZ[n], text))
            out = self.ask("ibis%s" % AZ[n])[1]
            self.assertIn(text, out)
            self.assertNotIn("hidden", out)


if __name__ == "__main__":
    unittest.main()
