"""deck_board.py marks finished work so the hub digest can count open cards: a done column on its stack header, " | done" on a card
that is done or archived. Deck is replaced by canned answers; nothing here reads a .env file or the network."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import deck_board as db  # noqa: E402

BOARD = {"title": "Operations"}
STACKS = [
    {"title": "Next", "order": 0, "isDoneColumn": False, "cards": [
        {"id": 1, "title": "Open", "order": 0, "assignedUsers": [{"participant": {"uid": "TurtleWolfe"}}], "owner": {"uid": "greg"}},
        {"id": 2, "title": "Ticked", "order": 1, "done": "2026-11-01T10:00:00+00:00", "assignedUsers": [], "owner": {"uid": "greg"}},
        {"id": 3, "title": "Archived", "order": 2, "archived": True, "assignedUsers": [], "owner": {"uid": "greg"}}]},
    {"title": "Review", "order": 1, "isDoneColumn": True, "cards": []},
    {"title": "Done", "order": 2, "isDoneColumn": False, "cards": []},
]


class Marks(unittest.TestCase):
    def run_main(self):
        answers = iter([(200, BOARD), (200, STACKS)])
        out = io.StringIO()
        with mock.patch.object(db, "read_env", return_value={"URL": "https://deck.example", "USER": "u", "PASS": "p"}), \
                mock.patch.object(db, "get", side_effect=lambda *a, **k: next(answers)), redirect_stdout(out):
            rc = db.main(["--env", "x", "--board", "2"])
        self.assertEqual(rc, 0)
        return out.getvalue().splitlines()

    def test_done_and_archived_cards_end_with_done_and_open_ones_do_not(self):
        lines = {l.split(" ")[1]: l for l in self.run_main() if l.startswith("- #")}
        self.assertFalse(lines["#1"].endswith(" | done"))
        self.assertTrue(lines["#2"].endswith(" | done"))
        self.assertTrue(lines["#3"].endswith(" | done"))

    def test_a_done_column_is_marked_on_its_header_and_a_plain_stack_is_not(self):
        heads = [l for l in self.run_main() if l.startswith("## ")]
        self.assertEqual(heads, ["## Next (3)", "## Review (0) [done column]", "## Done (0)"])

    def test_a_due_date_with_an_offset_shows_as_its_eastern_day(self):
        self.assertEqual(db.when("2026-11-11T02:00:00+00:00"), "2026-11-10")   # 9 PM on the 10th, Eastern
        self.assertEqual(db.when("2026-10-31T04:00:00+00:00"), "2026-10-31")
        self.assertEqual(db.when("2026-10-31"), "2026-10-31")
        self.assertEqual(db.when("2026-10-31T09:00:00"), "2026-10-31")   # no offset: the text's own day
        self.assertEqual(db.when(None), "")

    def test_punch_mode_prints_only_steps_in_the_punch_list_section(self):
        board = dict(BOARD)
        stacks = [{"title": "Next", "order": 0, "cards": [
            {"id": 8, "title": "Fixture card", "order": 0, "assignedUsers": [{"participant": {"uid": "TurtleWolfe"}}],
             "description": "Notes before the section.\n## Punch list\n- [x] Ours: first step\n- [ ] Reviewer: open step\n## Notes\nDo not print this."},
            {"id": 9, "title": "No punch list", "order": 1, "assignedUsers": [{"participant": {"uid": "TurtleWolfe"}}],
             "description": "## Punch list archive\n- [ ] Ours: not a list"}]}]
        def run(args):
            answers = iter([(200, board), (200, stacks)])
            out = io.StringIO()
            with mock.patch.object(db, "read_env", return_value={"URL": "https://deck.example", "USER": "u", "PASS": "p"}), \
                    mock.patch.object(db, "get", side_effect=lambda *a, **k: next(answers)), redirect_stdout(out):
                rc = db.main(["--env", "x", "--board", "2", *args])
            self.assertEqual(rc, 0)
            return out.getvalue().splitlines()
        ordinary = run([])
        self.assertFalse(any(line.startswith("    punch:") for line in ordinary))
        lines = run(["--punch"])
        self.assertIn("    punch: [x] Ours: first step", lines)
        self.assertIn("    punch: [ ] Reviewer: open step", lines)
        self.assertIn("    punch: none", lines)
        self.assertFalse(any("Do not print" in line or "not a list" in line for line in lines))

    def test_punch_mode_adds_the_first_next_line_of_the_description(self):
        for text, want in (("Intro\nNext: ask Greg by Fri 18 Dec\nNext: second", "ask Greg by Fri 18 Dec"), ("**Next:** do y", "do y"),
                           ("- Next step: w", "w"), ("Nextcloud: not a plan", ""), ("Next:", ""), (None, "")):
            self.assertEqual(db.next_line(text), want, text)
        stacks = [{"title": "Next", "order": 0, "cards": [
            {"id": 8, "title": "Fixture card", "order": 0, "assignedUsers": [], "description": "Next: ask Greg by 18 Dec"},
            {"id": 9, "title": "No plan", "order": 1, "assignedUsers": [], "description": "Notes only"}]}]
        answers = iter([(200, dict(BOARD)), (200, stacks)])
        out = io.StringIO()
        with mock.patch.object(db, "read_env", return_value={"URL": "https://deck.example", "USER": "u", "PASS": "p"}), \
                mock.patch.object(db, "get", side_effect=lambda *a, **k: next(answers)), redirect_stdout(out):
            db.main(["--env", "x", "--board", "2", "--punch"])
        lines = out.getvalue().splitlines()
        self.assertEqual([l for l in lines if l.startswith("    next:")], ["    next: ask Greg by 18 Dec"])


    def test_punch_mode_names_who_a_card_asks(self):
        for text, want in (("# **ASK FOR ROWAN**\n## **Rowan, can you do it?**", ["Rowan"]),
                           ("## Ask for Sam and Rowan", ["Sam", "Rowan"]), ("### ASK FOR SAM, 28 Dec", ["Sam"]),
                           ("We will ask for help later", []), ("Notes: ASK FOR SAM", []), (None, [])):
            self.assertEqual(db.asked_of(text), want, text)
        stacks = [{"title": "Next", "order": 0, "cards": [
            {"id": 206, "title": "Fixture card", "order": 0, "assignedUsers": [], "description": "Intro\n\n# **ASK FOR ROWAN**\n\n## **One question?**"}]}]
        answers = iter([(200, dict(BOARD)), (200, stacks)])
        out = io.StringIO()
        with mock.patch.object(db, "read_env", return_value={"URL": "https://deck.example", "USER": "u", "PASS": "p"}), \
                mock.patch.object(db, "get", side_effect=lambda *a, **k: next(answers)), redirect_stdout(out):
            db.main(["--env", "x", "--board", "2", "--punch"])
        self.assertIn("    ask: Rowan", out.getvalue().splitlines())

    def test_a_punch_heading_with_a_date_after_a_comma_is_still_the_punch_list(self):
        self.assertEqual(db.punch_steps("## Punch list, 23 Dec\n\n- [ ] Rowan: the price"), [(False, "Rowan", "the price")])


if __name__ == "__main__":
    unittest.main()
