#!/usr/bin/env python3
"""music_card_check.py: refuse a music decision card whose recommended pick is keep-live, drop the build or revert.

Usage:
  music_card_check.py line <report.md | ->   read line 1 of a lane report (or stdin); print PASS or REFUSE: <message>; exit 0, 1 (refuse) or 2 (cannot read)
  import music_card_check; music_card_check.refusal(card_text, pick_text)   -> "" (fine) or the message to send back

Use when: a lane or the card hook is about to put a music question in front of Jonathan (lane_watch.sh calls the line mode when a report
changes; ask-card-guard.py calls refusal() before an AskUserQuestion card is shown).

Why (29 Nov 2026, hub peer-inbox line 282): a music-review lane asked "Drop tonight's Count Me In test build and keep the music that is
live in the game now through the contest, yes or no?". Jonathan's goal is a pro-sounding track per band member, each composable on its
own, mixed: "move forward correctly, not figure out where to revert to quickly". Keep-live is the fallback, never the recommended pick.

The rule, written so a test can hold it:
  A card is a music card when its text has a music word (music, song, stem, band, album, audio, jingle, soundtrack; not "stems from"; not
  mix, compose or track, which are everyday words in other cards such as "docker compose").
  Its pick is bad when it has one of: keep / stay / stick / remain / leave within 60 characters of "live"; revert; roll back; go or fall back
  to; "back to the live / old / previous / last / approved"; drop / scrap / abandon / shelve / cancel within 40 characters of build, take,
  part, stem, track or mix. A pick that also says diagnose, find out why, root cause, per member, each member or move forward passes: live
  music named as the fallback while the new take is fixed is fine. Words that name the new take (rebuild, re-record, re-compose) are no
  escape: "Drop the rebuild and keep the live music" is refused.
  Line mode: the pick is the text after the first "card:" or "recommend...:" on line 1; a line with neither marker passes.
Stdlib only. Tests: tests/test_music_card_check.py.
"""
import re
import sys

MUSIC = re.compile(r"\b(?:music|musical|songs?|stems?(?!\s+from\b)|bands?|albums?|audio|jingles?|soundtracks?)\b", re.I)
BAD = [re.compile(p, re.I) for p in (
    r"\b(?:keep|keeps|keeping|stay|stays|staying|stick|sticks|sticking|remain|remains|remaining|leave|leaves|leaving)\b[^.;\n]{0,60}\blive\b",
    r"\brevert\w*",
    r"\broll(?:s|ed|ing)?\s+back\b",
    r"\b(?:go|goes|going|fall|falls|falling)\s+back\s+to\b",
    r"\bback\s+to\s+the\s+(?:live|old|previous|last|approved)\b",
    r"\b(?:drop|drops|dropping|scrap|scraps|scrapping|abandon\w*|shelve\w*|cancel\w*)\b[^.;\n]{0,40}\b(?:builds?|takes?|parts?|stems?|tracks?|mix(?:es)?)\b",
)]
FORWARD = re.compile(r"diagnos\w*|find\s+out\s+why|root\s+cause|per[- ]member|each\s+member|move\s+forward|moving\s+forward", re.I)
MARKER = re.compile(r"\b(?:card|recommend\w*)\s*:\s*(.*)$", re.I)

MESSAGE = (
    "This music card recommends keeping the live music, dropping the build or reverting. That is not what Jonathan wants (29 Nov 2026). "
    "His goal is a pro-sounding track for each band member, each composable on its own, then mixed; he wants you to \"move forward "
    "correctly, not figure out where to revert to quickly\". Keeping the live music is the fallback, never the recommended pick. Find out "
    "why the latest take sounds worse than the one he approved, with numbers against that approved take (timing, tails, tone, room, level, "
    "how the parts sum), fix it, and put the fix as the recommended pick; name the live music only as the fallback."
)


def refusal(card_text, pick):
    """"" when the card is fine, else the message to send back."""
    card_text, pick = card_text or "", pick or ""
    if not pick.strip() or not MUSIC.search(card_text + " " + pick):
        return ""
    if FORWARD.search(pick):
        return ""
    return MESSAGE if any(p.search(pick) for p in BAD) else ""


def line_pick(line):
    """The text after the first card: or recommend...: marker on a report line, or None."""
    m = MARKER.search(line or "")
    return m.group(1).strip() if m else None


def main(argv):
    if len(argv) != 3 or argv[1] != "line":
        print(__doc__.split("Why (")[0].strip(), file=sys.stderr)
        return 2
    try:
        if argv[2] == "-":
            first = sys.stdin.readline()
        else:
            with open(argv[2], encoding="utf-8", errors="replace") as f:
                first = f.readline()
    except OSError as e:
        print("ERROR: cannot read %s: %s" % (argv[2], e.strerror or e))
        return 2
    first = first.rstrip("\r\n")
    pick = line_pick(first)
    msg = refusal(first, pick) if pick is not None else ""
    if msg:
        print("REFUSE: " + msg)
        return 1
    print("PASS: no music card with a keep-live, drop-the-build or revert pick on line 1")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
