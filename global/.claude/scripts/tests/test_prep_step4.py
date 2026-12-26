"""prep.md step 4 (issue 72): a stalled co-op card is built first; an email comes last and is not a progress report."""
import unittest
from pathlib import Path

PREP = Path(__file__).resolve().parents[2] / "commands" / "prep.md"


class PrepStep4Tests(unittest.TestCase):
    def setUp(self):
        text = PREP.read_text()
        self.step = next(l for l in text.splitlines() if l.startswith("   Then read the page's \"Co-op cards\" section"))

    def test_a_stalled_card_is_built_first(self):
        self.assertIn("Build first: start a lane on the work the card's own text already describes", self.step)

    def test_an_email_comes_last_and_is_not_a_progress_report(self):
        self.assertIn("An email is not a progress report", self.step)
        self.assertIn("never open with a question the card already answers", self.step)

    def test_the_old_three_way_menu_with_email_second_is_gone(self):
        self.assertNotIn("its question asked by email to the named person, or (when it waits on Jonathan)", self.step)


class PrepStep4bTicketTests(unittest.TestCase):
    """Step 4b: a review finding goes on the open ticket for its cause; a new ticket is only for a new cause."""

    def setUp(self):
        self.step = next(l for l in PREP.read_text().splitlines() if "Then run the `rescuedogs-weekly-review` workflow" in l)

    def test_open_tickets_are_searched_before_one_is_opened(self):
        self.assertIn("search the open tickets for the same cause first", self.step)
        self.assertIn("open a new ticket only for a new cause", self.step)

    def test_one_ticket_per_finding_is_gone(self):
        self.assertNotIn("Every finding becomes a GitHub issue", self.step)


if __name__ == "__main__":
    unittest.main()
