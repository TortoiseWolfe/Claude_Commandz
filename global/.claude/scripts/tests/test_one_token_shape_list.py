"""One list of key shapes: redact_view.TOKENS owns it, secret_scrubber, panel_review and portainer_status build on it.

A shape added to the owner reaches every masker that builds on it. The sample keys are put together here from pieces, so no whole key sits in this file.
"""
import importlib.util
import re
import sys
import tempfile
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
# How a regular expression spells each key shape: the owner's own list, so a shape the owner adds or drops changes this scan with it.
# A script outside SPELLS_A_SHAPE that holds one of these is a second list.
SHAPE_SPELLINGS = list(rv.TOKEN_ALTERNATIVES)
SPELLED = re.compile("|".join(re.escape(s) for s in SHAPE_SPELLINGS))
# A near copy keeps a shape's literal start but changes the rest (another length, another character class): "AKIA[0-9A-Z]{16,}" is not the owner's
# text, yet it is a second list. The start of each owner shape is the literal characters before its first pattern character; a line that follows one
# with a character class, an escape or a group is a near copy. Short starts such as "gh" are safe because a bare "gh(" or "gh " does not count.
SHAPE_STARTS = sorted({re.match(r"[A-Za-z0-9_-]+", s).group(0) for s in SHAPE_SPELLINGS})
# A start inside a longer word ("frontdesk-\d" holds "sk-\") is not a key shape: the start must follow a non-word character or a "\b".
NEAR_COPY = re.compile("(?:(?<![A-Za-z0-9_])|(?<=\\\\b))(?:" + "|".join(re.escape(start) for start in SHAPE_STARTS) + r")(?:\[|\\|\(\?)")
# A line that names the owner's list builds on it (panel_review and portainer_status add their own extra shapes that way); it is not a second list.
BUILDS_ON_OWNER = re.compile(r"TOKENS|TOKEN_ALTERNATIVES")
# Shapes the secret-guard hook does not hold yet (it keeps its own list, because a hook runs alone). Named here so the gap is on record.
# The hook's missing Twitch stream key block is filed as its own issue: https://github.com/TortoiseWolfe/Claude_Commandz/issues/425
HOOK_GAPS = ("twitch stream key",)
HOOK_GAPS_CEILING = frozenset({"twitch stream key"})   # the most gaps allowed: HOOK_GAPS may drop names, never gain one

_HOOK = SCRIPTS.parent / "hooks" / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_for_shapes", str(_HOOK))
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def scripts_that_spell_a_key_shape(folder, allowed=SPELLS_A_SHAPE):
    """-> 'file:line' for each script outside `allowed` with a line that spells a key shape out as a pattern, exactly or as a near copy
    (comment lines and lines that build on the owner's list are not counted)."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name in allowed:
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if line.lstrip().startswith("#") or BUILDS_ON_OWNER.search(line):
                continue
            if SPELLED.search(line) or NEAR_COPY.search(line):
                found.append("%s:%d" % (path.name, number))
    return found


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
        self.assertEqual(scripts_that_spell_a_key_shape(SCRIPTS), [])

    def test_the_scan_does_catch_a_planted_list_of_any_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            for index, shape in enumerate(SHAPE_SPELLINGS):
                (Path(folder) / ("copy_%d.py" % index)).write_text("RX = re.compile(r'" + shape + "')\n")
            (Path(folder) / "prose.py").write_text("# AK" + "IA[0-9A-Z]{16} is how the owner spells an AWS id\nx = 1\n")
            (Path(folder) / "owner.py").write_text("RX = re.compile(r'" + SHAPE_SPELLINGS[0] + "')\n")
            found = scripts_that_spell_a_key_shape(folder, allowed=("owner.py",))
            self.assertEqual(sorted(found), sorted("copy_%d.py:1" % i for i in range(len(SHAPE_SPELLINGS))))

    def test_the_scan_catches_a_near_copy_of_every_shape_but_not_a_line_that_builds_on_the_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            for index, start in enumerate(SHAPE_STARTS):   # same start, another length and class: not the owner's text
                (Path(folder) / ("near_%d.py" % index)).write_text("RX = re.compile(r'" + start + r"[A-Z0-9]{8,}')" + "\n")
            (Path(folder) / "builds.py").write_text("RX = re.compile(rv.TOKENS.pattern + r'|" + SHAPE_STARTS[0] + r"[a-z]{6,}')" + "\n")
            (Path(folder) / "plain.py").write_text("gh(1)\nghost = 'sk' + 'in'\nprint('live_' + name)\nprint(AK + 'IA')\n"
                                                   "LANE = r'\\bfrontdesk-\\d{1,2}'\n")   # "frontdesk-\d" holds "sk-\" inside a longer word
            (Path(folder) / "bounded.py").write_text("RX = re.compile(r'\\b" + "sk-" + "[a-z]{8,}')\n")   # a start after \b is still a near copy
            found = scripts_that_spell_a_key_shape(folder, allowed=())
            self.assertEqual(sorted(found), sorted(["bounded.py:1"] + ["near_%d.py:1" % i for i in range(len(SHAPE_STARTS))]))

    def test_a_short_jwt_is_masked_by_the_owner_and_everything_built_on_it(self):
        # secret_scrubber used to keep its own, looser JWT pattern (parts of 8 or more); the owner now holds that minimum, so one list serves all.
        import secret_scrubber as ss
        short = "ey" + "J" + "hbGciOiJI" + "." + "ey" + "J" + "zdWIiOiIx" + "." + "c2lnbmF0dXJl"
        self.assertTrue(rv.TOKENS.search(short))
        self.assertNotIn(short, pr.scrub("provider said " + short))
        self.assertNotIn(short, ps.mask("log line " + short))
        self.assertNotIn(short, ss.scrub_text("the reply said " + short, 1)[0])

    def test_every_owner_shape_has_a_start_the_near_copy_scan_looks_for(self):
        for shape in SHAPE_SPELLINGS:
            self.assertTrue(NEAR_COPY.search(re.match(r"[A-Za-z0-9_-]+", shape).group(0) + "[x]"), shape)

    def test_the_secret_guard_hook_blocks_every_shape_the_owner_masks(self):
        # The hook runs on its own and keeps its own list, so it cannot import the owner; this holds the two together instead.
        missing = [name for name, key in samples().items()
                   if name not in HOOK_GAPS and not any(re.search(rx, key) for _, rx in guard.TOKENS)]
        self.assertEqual(missing, [])

    def test_a_named_hook_gap_is_still_a_gap(self):
        # When the hook learns a gap named in HOOK_GAPS, delete the name there: the list may only shrink.
        still = [name for name in HOOK_GAPS if not any(re.search(rx, samples()[name]) for _, rx in guard.TOKENS)]
        self.assertEqual(sorted(still), sorted(HOOK_GAPS))

    def test_the_hook_gaps_can_only_shrink(self):
        self.assertTrue(set(HOOK_GAPS) <= HOOK_GAPS_CEILING, "a new name in HOOK_GAPS: fix the hook instead of listing the gap")

    def test_every_owner_shape_has_a_sample_and_every_sample_has_an_owner_shape(self):
        # owner -> samples: each alternative in redact_view.TOKEN_ALTERNATIVES must fully match at least one sample,
        # so a shape the owner learns with no sample fails here, and so does a sample whose shape the owner dropped.
        # With the hook test, that closes the chain owner -> samples -> hook.
        keys = list(samples().values())
        no_sample = [a for a in rv.TOKEN_ALTERNATIVES if not any(re.fullmatch(a, k) for k in keys)]
        self.assertEqual(no_sample, [])
        no_owner = [n for n, k in samples().items() if not any(re.fullmatch(a, k) for a in rv.TOKEN_ALTERNATIVES)]
        self.assertEqual(no_owner, [])

    def test_the_owner_list_is_what_the_owner_masks_with(self):
        self.assertEqual(rv.TOKENS.pattern, "|".join(rv.TOKEN_ALTERNATIVES))


if __name__ == "__main__":
    unittest.main()
