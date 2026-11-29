"""Tests for music_card_check.py: a card about music whose recommended pick is keep-live, drop the build or revert is refused
(29 Nov 2026, hub peer-inbox line 282; Jonathan's goal: a pro-sounding track per band member, each composable on its own,
mixed; "move forward correctly, not figure out where to revert to quickly"). All text here is made up except the one card
line the music-review lane really wrote, which the hub quoted. Run: python3 -m pytest tests/test_music_card_check.py -q"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import music_card_check as mcc  # noqa: E402

HELPER = SCRIPTS / "music_card_check.py"
REAL_LINE = "card: Drop tonight's Count Me In test build and keep the music that is live in the game now through the contest, yes or no?"


def cli(*args, stdin=None):
    r = subprocess.run([sys.executable, str(HELPER), *args], input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class Refusal(unittest.TestCase):
    def test_the_real_card_is_refused(self):
        self.assertTrue(mcc.refusal(REAL_LINE, REAL_LINE))

    def test_keep_the_live_music_is_refused(self):
        self.assertTrue(mcc.refusal("Which track should the band game use?", "Keep the live track in the game"))

    def test_stay_and_remain_and_stick_with_live_are_refused(self):
        for verb in ("Stay with", "Remain on", "Stick with", "Leave"):
            with self.subTest(verb=verb):
                self.assertTrue(mcc.refusal("music for the contest", "%s the live music" % verb))

    def test_revert_forms_are_refused(self):
        for pick in ("Revert the mix to the approved one", "Roll back to the previous stems", "Go back to the old track",
                     "Fall back to the approved music", "Back to the last approved mix", "Reverting the song to last week"):
            with self.subTest(pick=pick):
                self.assertTrue(mcc.refusal("Which song mix do we ship?", pick))

    def test_drop_the_build_forms_are_refused(self):
        for pick in ("Drop the test build of the band music", "Scrap tonight's new stems", "Abandon the new tracks",
                     "Shelve the build and ship the old song", "Cancel the new take"):
            with self.subTest(pick=pick):
                self.assertTrue(mcc.refusal("Which music do we ship?", pick))

    def test_message_carries_his_goal_and_the_way_forward(self):
        msg = mcc.refusal(REAL_LINE, REAL_LINE)
        for words in ("pro-sounding", "each band member", "composable on its own", "move forward correctly",
                      "fallback", "worse", "timing", "tails", "tone", "room", "level"):
            self.assertIn(words, msg)


class ReviewHoles(unittest.TestCase):
    """Blind review, 29 Nov 2026: a word that names the new take is not a way forward; ordinary cards are not music cards."""
    def test_a_rebuild_word_that_is_itself_dropped_or_kept_out_is_not_an_escape(self):
        for line in ("Drop tonight's re-recorded stems and keep the live mix, yes or no?",
                     "Drop the rebuild and keep the live music, yes or no?",
                     "Drop the re-composed band music and keep the live track, yes or no?",
                     "Rebuild each track, or keep live? I'd keep the live music"):
            with self.subTest(line=line):
                self.assertTrue(mcc.refusal(line, line))

    def test_ordinary_cards_are_not_music_cards(self):
        for line in ("Revert the docker compose change, yes or no?", "Revert the change, which stems from the old parser, yes or no?",
                     "Revert the deploy and keep the live site, we mixed up the configs, yes or no?"):
            with self.subTest(line=line):
                self.assertFalse(mcc.refusal(line, line))


class Pass(unittest.TestCase):
    def test_move_forward_pick_passes(self):
        pick = "Find out why the latest take sounds worse than the approved one, with numbers, and rebuild each member's track"
        self.assertFalse(mcc.refusal("Music for the band game, which way?", pick))

    def test_live_music_named_as_a_fallback_passes(self):
        pick = "Diagnose why the new mix is worse and rebuild it; the live music stays as the fallback until it passes"
        self.assertFalse(mcc.refusal("Which music do we ship?", pick))

    def test_per_member_and_move_forward_words_pass(self):
        for pick in ("Re-record each member's part and keep the live track meanwhile", "Re-compose the bass track and mix again",
                     "Move forward with the new stems; keep the live music only if the check fails",
                     "Work out the root cause, then rebuild"):
            with self.subTest(pick=pick):
                self.assertFalse(mcc.refusal("Which track plan for the band?", pick))

    def test_not_a_music_card_passes(self):
        self.assertFalse(mcc.refusal("Which deploy do we ship?", "Revert the commit and keep the live site"))
        self.assertFalse(mcc.refusal("Git history", "git revert the merge and drop the build"))

    def test_empty_input_passes(self):
        self.assertFalse(mcc.refusal("", ""))
        self.assertFalse(mcc.refusal("music", ""))


class LinePick(unittest.TestCase):
    def test_pick_is_the_text_after_card_marker(self):
        self.assertEqual(mcc.line_pick("STEP-FOR-JONATHAN card: Keep the live music, yes or no?"), "Keep the live music, yes or no?")

    def test_pick_is_the_text_after_a_recommend_marker(self):
        self.assertEqual(mcc.line_pick("BLOCKED music review. Recommended: revert to the approved mix"), "revert to the approved mix")
        self.assertEqual(mcc.line_pick("Recommendation: roll back"), "roll back")

    def test_no_marker_means_no_pick(self):
        self.assertIsNone(mcc.line_pick("DONE items 3, the music was mixed"))
        self.assertIsNone(mcc.line_pick(""))

    def test_the_first_marker_wins(self):
        self.assertEqual(mcc.line_pick("card: first. card: second"), "first. card: second")


class Cli(unittest.TestCase):
    def test_line_mode_refuses_the_real_card_with_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "report.md"
            f.write_text(REAL_LINE + "\nmore\n")
            code, out = cli("line", str(f))
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("REFUSE"))
        self.assertIn("move forward correctly", out)

    def test_line_mode_reads_only_line_one(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "report.md"
            f.write_text("WORKING music\n" + REAL_LINE + "\n")
            code, out = cli("line", str(f))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("PASS"))

    def test_line_mode_from_stdin(self):
        code, out = cli("line", "-", stdin="card: Diagnose why the new music mix is worse and rebuild it, yes or no?\n")
        self.assertEqual(code, 0, out)

    def test_missing_file_is_an_error_not_a_refusal(self):
        code, out = cli("line", "/nonexistent/report.md")
        self.assertEqual(code, 2)
        self.assertIn("ERROR", out)

    def test_header_has_usage_and_use_when(self):
        head = HELPER.read_text().split('"""')[1]
        self.assertIn("Usage:", head)
        self.assertIn("Use when:", head)


if __name__ == "__main__":
    unittest.main()
