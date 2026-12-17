"""One list of key shapes: redact_view.TOKENS owns it, secret_scrubber, panel_review and portainer_status build on it.

A shape added to the owner reaches every masker that builds on it. The sample keys are put together here from pieces, so no whole key sits in this file.
"""
import re
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import panel_review as pr  # noqa: E402
import portainer_status as ps  # noqa: E402
import redact_view as rv  # noqa: E402

# Shapes that only the owner spells out at the start of its own pattern list; a script outside this set that spells one out is a second list.
SPELLS_A_SHAPE = ("redact_view.py", "hub_digest.py")   # hub_digest keeps its own tuned list for public text (its tests pin it)
MARKER = "github" + "_pat_"


def samples():
    """One made-up key per shape the owner masks, built from pieces."""
    tail = "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ7"
    return {
        "github token": "gh" + "p_" + tail + "12345678",
        "github fine-grained": MARKER + tail + "12345678",
        "sk dash": "sk" + "-" + tail + "abcd",
        "stripe live": "sk" + "_live_" + tail,
        "aws id": "AK" + "IA" + "ABCDEFGH12345678",
        "aws temp id": "AS" + "IA" + "ABCDEFGH12345678",
        "google key": "AI" + "za" + tail + "ABCDEFGH1234",
        "slack": "xo" + "xb-" + "1234567890-abcdefghij",
        "gitlab": "glp" + "at-" + tail + "abcd",
        "jwt": "ey" + "J" + "hbGciOiJIUzI1NiJ9" + "." + "ey" + "J" + "zdWIiOiIxMjM0NTY3" + "." + "abcdefghijklmnop",
        "twitch stream key": "live" + "_12345678_" + tail,
    }


class OneTokenShapeListTest(unittest.TestCase):
    def test_the_owner_masks_every_sample(self):
        for name, key in samples().items():
            self.assertTrue(rv.TOKENS.search(key), name)

    def test_every_sample_is_hidden_by_panel_review_and_portainer_status(self):
        for name, key in samples().items():
            self.assertNotIn(key, pr.scrub("provider said: " + key + " is not allowed"), "panel_review: " + name)
            self.assertNotIn(key, ps.mask("log line " + key), "portainer_status: " + name)

    def test_the_two_maskers_keep_what_they_masked_before(self):
        self.assertNotIn("abcdef", pr.scrub("quota hit for gsk_abcdef1234 now"))
        self.assertNotIn("abcdefghijklmnop", ps.mask("key sk_abcdefghijklmnop1234 used"))
        self.assertEqual(pr.scrub("plain words, no key here"), "plain words, no key here")
        self.assertEqual(ps.mask("service web 2/2 running"), "service web 2/2 running")

    def test_a_shape_added_to_the_owner_reaches_both_maskers(self):
        # Both patterns start with the owner's own pattern text, so whatever the owner learns, they learn.
        self.assertTrue(pr.SECRET_LIKE.pattern.startswith(rv.TOKENS.pattern))
        self.assertTrue(ps.TOKEN_SHAPES.pattern.startswith(rv.TOKENS.pattern))

    def test_no_other_script_spells_out_a_key_shape(self):
        found = []
        for path in sorted(SCRIPTS.glob("*.py")):
            if path.name in SPELLS_A_SHAPE:
                continue
            for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                if re.search(re.escape(MARKER) + r"\\w|" + re.escape(MARKER) + r"\[", line):
                    found.append("%s:%d" % (path.name, number))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
