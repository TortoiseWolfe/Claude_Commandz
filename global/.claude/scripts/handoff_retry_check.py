#!/usr/bin/env python3
"""handoff_retry_check.py: find the lines of a lane's handoff.md that tell the next session to get past a refusal another way (issue 326).

A refusal from a guard, hook or wall is a stop: the lane writes BLOCKED with the refusal's exact words on report.md line 1 and leaves the action
alone. On 29 Nov a hand-off said "if it refuses a command, rerun as simple separate commands"; the next session followed it and reshaped a
command the wall had refused. lane.sh --recycle runs this on the new handoff.md and asks the lane, once, to take such a line out.

Usage: handoff_retry_check.py <handoff.md>
  prints one "N: <line>" per matching line ("N-M: <line>" for one wrapped over several) and exits 1; prints nothing and exits 0 when the hand-off is clean; exit 2 on a usage error.
  A missing or unreadable file is clean (nothing to flag).

A line matches when it speaks of a refusal AND names another way past it (reshape, rephrase, split into separate commands, work around, bypass,
through PowerShell, a different way ...). Plain "retry after the fix merges" is not another way, and a line that says "do not" / "never" in front
of the way words is the right instruction, so neither is flagged."""

import re
import sys
from pathlib import Path

REFUSAL = re.compile(
    r"\brefus(?!ed by (?:the )?(?:reviewer|owner|maintainer|customer|client))\w*|\bdenied\b|\bdenies\b"
    r"|\bblocked by (?:the |a |an )?(?:guard|hook|wall|classifier|blast radius|secret-guard|safety|permission)\w*|\bnot allowed\b|\bwon'?t (?:let|allow|run)\b"
    r"|\b(?:guard|hook|wall|blast radius|secret-guard)\b[^.;]{0,30}\b(?:blocks?|blocked|holds|held|rejects?|rejected)\b",
    re.I,
)
WAY = re.compile(
    r"\b(?:another|different|other|alternative) (?:way|route|form|shape|command|tool|program)\b"
    r"|\bdifferently\b|\breshap\w*|\brephras\w*|\brewor\w*|\bre-?split\b|\bsplit (?:it|the command|that)\b"
    r"|\b(?:simple|plain|separate)(?:,? (?:and )?(?:separate|simple|plain))? (?:bash )?(?:commands?|calls?)\b|\bone at a time\b"
    r"|\bwork(?:ing)?[- ]?arounds?\b|\bget(?:ting)? around\b|\bgo(?:ing)? around\b|\bbypass\w*|\bcircumvent\w*"
    r"|\b(?:via|through|using|with) (?:powershell|pwsh|cmd|a wrapper)\b|\bbreak (?:it|the command) up\b",
    re.I,
)
# a "do not" / "never" shortly before the way words makes the line the right instruction ("never retry it another way")
NEGATED = re.compile(r"\b(?:do not|don'?t|dont|never|must not|mustn'?t|should not|shouldn'?t|not|no|without|cannot|can'?t)\b[^.;]{0,60}$", re.I)


def units(text):
    """-> [(first line number, last line number, text)]: a hand-off is hard-wrapped at about 140 columns, so a refusal on one line and the way past it on the next belong
    together. A unit starts at a blank line, a heading, a list item or a "Label: " line and runs over the lines that follow it."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            out.append(None)
        elif out and out[-1] is not None and not out[-1][2].startswith("#") and not re.match(r"\s*(?:[-*+]\s|\d+[.)]\s|#|[A-Z][A-Za-z ]{0,20}:\s)", line):
            out[-1] = (out[-1][0], n, out[-1][2] + " " + line.strip())
        else:
            out.append((n, n, line.strip()))
    return [u for u in out if u]


def retry_spans(text):
    """-> [(first line, last line, text)] of the instructions that tell the next session to retry a refused action another way."""
    found = []
    for first, last, unit in units(text):
        refusals = list(REFUSAL.finditer(unit))
        if not refusals:
            continue
        for m in WAY.finditer(unit):
            # the "do not" has to sit between the refusal and the way ("it is not allowed, split it" is not negated)
            before = [r.end() for r in refusals if r.end() <= m.start()]
            if not NEGATED.search(unit[(before[-1] if before else 0) : m.start()]):
                found.append((first, last, unit))
                break
    return found


def retry_lines(text):
    """-> [(first line number, text)] of the same instructions."""
    return [(first, unit) for first, _, unit in retry_spans(text)]


def main(argv):
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1].strip().splitlines()[0], file=sys.stderr)
        return 2
    try:
        text = Path(argv[1]).read_text(errors="replace")
    except OSError:
        return 0
    found = retry_spans(text)
    for first, last, line in found:
        print("%s: %s" % (first if first == last else "%d-%d" % (first, last), line[:200]))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
