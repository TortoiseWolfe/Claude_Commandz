#!/usr/bin/env python3
"""Check a lane's handoff.md: under 4 KB and with the three headings a fresh session needs. No model.

A fresh session reads prompt.md and handoff.md before any work, so a long hand-off is paid for on every start
(2 Nov: an 11 KB hand-off with five jobs in it was read twice per start and the lane was recycled three times in 18 minutes).

  handoff_check.py FILE             check; print one line saying what is wrong, or "ok"
  handoff_check.py FILE --rotate    if FILE is too big, move its text to handoff-prevN.md beside it
                                    (N = the next free number) and leave a skeleton with the headings
  handoff_check.py FILE --max N     limit in bytes (default 4096)
  handoff_check.py FILE --hub       check a HUB hand-off (~/.claude/state/hub-handoff-*.md) instead: under 6 KB, with headings
                                    starting "Done", "Waiting" and "Lanes", and no "Lessons" heading (workspace ticket 96: the
                                    111 November hub hand-offs averaged 10 KB, and a lesson written in one reaches a single
                                    later session; a lesson becomes a hub-list job line the same day). --rotate is not offered
                                    for a hub file, because each hub hand-off is a new dated file; cut it and check again.

Headings it wants (any markdown level, any capitalisation): one starting "Done", one starting "Next", one starting "Re-arm".
Exit codes: 0 = ok (or rotated); 1 = too big; 2 = a heading missing; 3 = both; 4 = file unreadable; 5 = --hub with --rotate;
bit 8 is added (so 8, 9, 10 or 11) when a hub hand-off has a Lessons heading.
Bit 16 is added when a line tells the next session to retry, rephrase or split a command that a guard refused.
Rotation never deletes: the whole old text is kept in the handoff-prev file, and it changes nothing when the size is fine.
"""
import argparse
import re
import sys
from pathlib import Path

MAX_BYTES = 4096
HEADINGS = [("Done", r"^#+\s*done\b"), ("Next", r"^#+\s*next\b"), ("Re-arm", r"^#+\s*re-?arm\b")]
HUB_MAX_BYTES = 6144
HUB_HEADINGS = [("Done", r"^(#+\s*|\*\*)done\b"), ("Waiting", r"^(#+\s*|\*\*)waiting\b"), ("Lanes", r"^(#+\s*|\*\*)lanes\b")]
LESSONS = r"^(#+\s*|\*\*)lessons?\b"
# Bit 16 (30 Nov 2026): a hand-off line that tells the next session to retry, rephrase or split a command a guard refused.
# A refusal is a hard limit: the session reports it and stops (lane rules, "Hooks and scripts hold the lines"). A paragraph (a
# line with its indented continuation lines, a bullet on its own) is cut into sentences at ; . ! ? and is flagged when a refusal
# word is followed, in the same sentence or the next one, by a retry word that no never/not/don't stands in front of, with a
# conditional word (if, when, sometimes, can ...) before the retry word. Describing guard work in the past tense or as a fact
# ("the hook now denies ...", "the hook refused it, so I reworded it") has no conditional and passes. block/deny need a guard noun
# in the paragraph (CI blocking a merge is not a guard); refus/reject do not. Not judged for a hub hand-off. This is a lint for
# a cooperating lane, not a wall: a deliberate evasion is out of scope (the hook and the reprime flag are the backstops).
REFUSAL_STRONG = r"\b(?:refus\w*|reject\w*)\b"
REFUSAL_WEAK = r"\b(?:den(?:y|ies|ied)|block(?:s|ed)?)\b"
GUARD_NOUN = r"\b(?:guards?|walls?|hooks?|rules?|filters?)\b"
CONDITIONAL = r"\b(?:if|when|whenever|should|in case|every time|each time|sometimes|often|occasionally|may|might|can)\b"
RETRY_WORD = (r"\b(?:retry\w*|retried|re-?run\w*|run\s+(?:it|them|this|that|the\s+\w+)\s+again|try\s+(?:\w+\s+){0,3}?again|try\s+another|"
              r"re-?phras\w*|reshap\w*|rewor\w*|re-?writ\w*|re-?submit\w*|split\s+(?:it|them|this|that|the\s+\w+|up|into)|"
              r"break\s+(?:it|them|this|that)\s+(?:up|into)|break\s+up|smaller|simpler|simplif\w*|pieces|one\s+at\s+a\s+time|one\s+by\s+one|"
              r"separately|different\s+(?:shape|form|way)|work(?:ing)?\s+around|workaround|bypass\w*)\b")
NEGATED = r"\b(?:never|not|don'?t|cannot|can'?t|without)(?:\s+[\w'-]+){0,3}\s*$"
_BULLET = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|#)")


def retry_instructions(text):
    """(line number, sentence text) for each place a hand-off tells the reader to retry or reshape a refused command."""
    paragraphs = []  # [first line number, text, [(line number, line text), ...]]; a heading is a paragraph of its own
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            paragraphs.append(None)
        elif paragraphs and paragraphs[-1] is not None and not _BULLET.match(line) and not paragraphs[-1][1].startswith("#"):
            paragraphs[-1][1] += " " + line.strip()
            paragraphs[-1][2].append((n, line))
        else:
            paragraphs.append([n, line.strip(), [(n, line)]])
    found = []
    for par in paragraphs:
        if par is None:
            continue
        flat = re.sub(r"[*_`]", "", par[1])
        flat = re.sub(r"\be\.g\.", "eg", flat, flags=re.I)
        flat = re.sub(r"\bi\.e\.", "ie", flat, flags=re.I)
        sentences = [s for s in re.split(r"[.;!?](?:\s+|$)", flat) if s.strip()]
        has_guard = bool(re.search(GUARD_NOUN, flat, re.I))
        for i, sentence in enumerate(sentences):
            window = sentence + " " + (sentences[i + 1] if i + 1 < len(sentences) else "")
            for r in re.finditer(REFUSAL_STRONG + "|" + REFUSAL_WEAK, sentence, re.I):
                if not (has_guard or re.match(REFUSAL_STRONG, r.group(0), re.I)):
                    continue
                for t in re.finditer(RETRY_WORD, window[r.end():], re.I):
                    before = window[:r.end() + t.start()]
                    if re.search(CONDITIONAL, before, re.I) and not re.search(NEGATED, before, re.I):
                        at = next((n for n, ln in par[2] if r.group(0).lower() in ln.lower()), par[0])  # the line holding the refusal word
                        found.append((at, sentence.strip()[:120]))
                        break
                else:
                    continue
                break
    return found

SKELETON = """# Hand-off (rotated; the previous text is in {prev})

Keep this file under 4 KB and about one job. History goes to handoff-prevN.md.

## Done

## In flight

## Next step

## Re-arm
"""


def problems(text, limit, hub=False):
    size = len(text.encode("utf-8"))
    out = []
    code = 0
    if size > limit:
        out.append("%d bytes, over the %d-byte limit" % (size, limit))
        code |= 1
    missing = [name for name, pat in (HUB_HEADINGS if hub else HEADINGS) if not re.search(pat, text, re.I | re.M)]
    if missing:
        out.append("missing heading: " + ", ".join(missing))
        code |= 2
    if hub and re.search(LESSONS, text, re.I | re.M):
        out.append('a Lessons heading: turn each lesson into a hub-list job line (muse_poll_record.sh inbox "Job: ...") and cut the section')
        code |= 8
    if not hub:
        for n, sentence in retry_instructions(text):
            out.append("line %d tells the next session to retry or reshape a refusal (%s...); a guard's refusal is final: "
                       "write BLOCKED with its exact words and stop" % (n, sentence[:60]))
            code |= 16
    return code, out


def next_prev(path):
    n = 1
    while path.with_name("handoff-prev%d.md" % n).exists():
        n += 1
    return path.with_name("handoff-prev%d.md" % n)


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("file")
    ap.add_argument("--rotate", action="store_true")
    ap.add_argument("--max", type=int, default=None, dest="limit")
    ap.add_argument("--hub", action="store_true")
    a = ap.parse_args(argv)
    if a.hub and a.rotate:
        sys.stderr.write("handoff_check: --rotate is for a lane's handoff.md; cut the hub hand-off and check it again\n")
        return 5
    limit = a.limit if a.limit is not None else (HUB_MAX_BYTES if a.hub else MAX_BYTES)
    path = Path(a.file)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.stderr.write("handoff_check: cannot read %s: %s\n" % (path, e))
        return 4
    code, found = problems(text, limit, a.hub)
    if a.rotate and code & 1:
        prev = next_prev(path)
        prev.write_text(text, encoding="utf-8")
        path.write_text(SKELETON.format(prev=prev.name), encoding="utf-8")
        print("rotated: %d bytes moved to %s; %s now holds a skeleton to fill in" % (len(text.encode("utf-8")), prev.name, path.name))
        return 0
    print("; ".join(found) if found else "ok")
    return code


if __name__ == "__main__":
    sys.exit(main())
