"""lane_send.sh refuses to type into a window that shows a question card (19 Dec 2026, lane card-guards).

A card (AskUserQuestion) takes a lone digit key as its answer with no Enter, and Enter alone picks option 1 (lane card-click-test, 23 runs).
So lane_send.sh reads the target window first and, on a card, prints REFUSED and sends nothing.

Every case runs the real lane_send.sh copied beside a fake lane.sh (which only records that it was called), with a fake tmux on PATH whose
capture-pane prints a synthetic screen and whose send-keys is recorded. No real tmux, no real lane, no real transcript. The synthetic
screens carry no real names.
"""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent

CARD = """\
  Ask · Test

  Pick one of these for the throwaway test?
  ❯ 1. Hold, ask me again
       wait
    2. Alpha (Recommended)
       first
    3. Beta
       second
    4. Type something else

  ↑/↓ to navigate · enter to select · esc to cancel
"""

CARD_NO_HOLD = """\
  Ask · Test

  Which colour?
  ❯ 1. Red
    2. Blue (Recommended)
    3. Type something else

  ↑/↓ to navigate · enter to select · esc to cancel
"""

IDLE = """\
⏺ Merged.
✻ Worked for 4m 2s · done
❯
"""

NUMBERED_OUTPUT = """\
⏺ Three things I checked:
  1. The tests passed.
  2. The guard refused the bad case.
  3. The install is a person's step.
❯
"""

# The part of lane.sh a card has to be seen by: the screen-text regex --send and --recycle look at.
LANE_SH = SCRIPTS / "lane.sh"


def _write(path, text, mode=0o755):
    path.write_text(text)
    path.chmod(mode)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.tree = root / "scripts"
        self.bin = root / "bin"
        self.state = root / "state"
        for d in (self.tree, self.bin, self.state):
            d.mkdir()
        (self.tree / "lane_send.sh").write_text((SCRIPTS / "lane_send.sh").read_text())
        (self.tree / "lane_send.sh").chmod(0o755)
        _write(self.tree / "lane.sh", '#!/usr/bin/env bash\nprintf "%s|%s\\n" "$1" "$2" >>"$FAKE_STATE/lane_called"\n')
        _write(self.bin / "tmux", '#!/usr/bin/env bash\n'
                                  'case "$1" in\n'
                                  '  capture-pane) [ -f "$FAKE_STATE/pane" ] || exit 1; cat "$FAKE_STATE/pane"; echo "$*" >>"$FAKE_STATE/captured" ;;\n'
                                  '  send-keys) echo "$*" >>"$FAKE_STATE/keys" ;;\n'
                                  'esac\n')

    def pane(self, text):
        (self.state / "pane").write_text(text)

    def send(self, name="lane-one", text="2 is the digit that would answer a card"):
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", FAKE_STATE=str(self.state))
        return subprocess.run(["bash", str(self.tree / "lane_send.sh"), name, text], capture_output=True, text=True, env=env)

    def called(self):
        p = self.state / "lane_called"
        return p.read_text() if p.exists() else ""

    def keys(self):
        p = self.state / "keys"
        return p.read_text() if p.exists() else ""


class Refuses(Base):
    def test_a_card_is_refused_and_nothing_is_sent(self):
        self.pane(CARD)
        r = self.send()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("REFUSED", r.stderr)
        self.assertIn("question card", r.stderr)
        self.assertEqual(self.called(), "")
        self.assertEqual(self.keys(), "")

    def test_a_card_followed_by_blank_rows_is_still_seen(self):
        # a pane cleared by a recycle: the card sits above 40 blank rows, and tmux prints every row
        self.pane(CARD + "\n" * 40)
        r = self.send()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.called(), "")

    def test_the_window_read_is_the_named_lane(self):
        self.pane(CARD)
        self.send(name="lane-two")
        self.assertIn("-t lanes:lane-two", (self.state / "captured").read_text())

    def test_a_card_without_a_hold_option_is_refused(self):
        self.pane(CARD_NO_HOLD)
        r = self.send()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.called(), "")

    def test_a_card_whose_footer_is_the_only_trace_is_refused(self):
        self.pane("some earlier output\n" + "\n" * 5 + "  ↑/↓ to navigate · enter to select · esc to cancel\n")
        r = self.send()
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_an_order_that_is_one_digit_is_refused_by_the_card_check_not_sent(self):
        self.pane(CARD)
        r = self.send(text="2")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.keys(), "")


class Allows(Base):
    def test_an_idle_window_goes_through_to_lane_sh(self):
        self.pane(IDLE)
        r = self.send()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.called(), "--send|lane-one\n")

    def test_ordinary_numbered_output_is_not_a_card(self):
        self.pane(NUMBERED_OUTPUT)
        r = self.send()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.called(), "--send|lane-one\n")

    def test_no_such_window_goes_through_so_lane_sh_can_say_so(self):
        # the fake tmux fails capture-pane when there is no pane file
        r = self.send()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.called(), "--send|lane-one\n")

    def test_the_old_shape_checks_still_run_first(self):
        self.pane(IDLE)
        r = self.send(text="/clear")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.called(), "")


class LaneShSecondLayer(unittest.TestCase):
    """lane.sh --send, --recycle and the screen-state check look for LANE_DIALOG_RE: it must see a card whatever case the footer is in."""

    def regex(self):
        m = re.search(r"^LANE_DIALOG_RE='([^']*)'", LANE_SH.read_text(), re.M)
        self.assertIsNotNone(m)
        return m.group(1)

    def seen(self, screen):
        tail = "\n".join(screen.splitlines()[-15:])
        return subprocess.run(["grep", "-qE", self.regex()], input=tail, text=True).returncode == 0

    def test_a_card_is_seen_with_and_without_a_hold_option(self):
        self.assertTrue(self.seen(CARD))
        self.assertTrue(self.seen(CARD_NO_HOLD))

    def test_an_idle_window_is_not_a_dialog(self):
        self.assertFalse(self.seen(IDLE))
        self.assertFalse(self.seen(NUMBERED_OUTPUT))

    def test_plain_words_about_esc_are_not_a_dialog(self):
        self.assertFalse(self.seen("The upload is running; press esc to cancel it.\n" + IDLE))

    def dialog_up(self, screen):
        """Run lane.sh's own dialog_up line against a fake tmux that prints `screen`, blank rows and all."""
        line = re.search(r"^ *(dialog_up\(\) \{.*\})$", LANE_SH.read_text(), re.M)
        self.assertIsNotNone(line)
        script = 'tmux() { printf "%%s" "$SCREEN"; }\nLANE_DIALOG_RE=\'%s\'\ntarget=x\n%s\ndialog_up\n' % (self.regex(), line.group(1))
        return subprocess.run(["bash", "-c", script], env={**os.environ, "SCREEN": screen}).returncode == 0

    def test_a_card_above_many_blank_rows_is_still_seen_before_typing(self):
        self.assertTrue(self.dialog_up(CARD + "\n" * 30))
        self.assertFalse(self.dialog_up(IDLE + "\n" * 30))


if __name__ == "__main__":
    unittest.main()
