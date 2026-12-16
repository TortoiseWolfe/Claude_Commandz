"""Talk message IDs keep their colon form when marked seen and used as a reply proof."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "muse_poll_record.sh"


class TalkReplyTests(unittest.TestCase):
    def test_talk_id_is_accepted_as_reply_and_ticks_the_matching_line(self):
        talk_id = "talk:room1234:2908"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            inbox = state / "hub-inbox.md"
            inbox.write_text(
                f"- [ ] 2026-12-15 12:00 | Client talk: Example | details | {talk_id}\n"
            )
            env = {
                **os.environ,
                "HOME": tmp,
                "MUSE_STATE": str(state),
                "HUB_INBOX": str(inbox),
            }

            result = subprocess.run(
                [
                    "bash",
                    str(SCRIPT),
                    "client-seen",
                    talk_id,
                    "--reply",
                    talk_id,
                    "--promise",
                    "none",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (state / "client-mail-seen.txt").read_text().splitlines(),
                [talk_id],
            )
            expected_line = (
                f"- [x] 2026-12-15 12:00 | Client talk: Example | details | {talk_id}"
            )
            self.assertIn(expected_line, inbox.read_text())


if __name__ == "__main__":
    unittest.main()
