#!/usr/bin/env python3
"""lane_tier.py: finds the words that decide a lane's model tier, in the task text of a prompt only.
Use when: lane.sh must decide whether a prompt is site-model work (3D fitting, Blender character work); lane.sh calls it, and you can run it by hand to see which line would trip the guard.

  lane_tier.py taskmatch FILE REGEX     prints "LINE: text" of the first task line that matches REGEX (a Python regular expression); exit 0
                                        when one does, 1 when none does, 2 when the file or the expression cannot be read.

Task text is the prompt without (token study item 8, 29 Oct 2026: the guard grepped the whole file, so a shell lane that only quoted
"site-model" in its rules was refused 63 times in 34 sessions):
  - fenced blocks (a line opening with three backticks or three tildes, up to the matching fence),
  - lines that start with ">" (a quoted rule),
  - text inside double quotation marks, straight or curly, on one line.
Nothing is written; the file is only read.
"""

import re
import sys

FENCE = re.compile(r"^\s*(```|~~~)")
QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”')


def task_lines(text):
    """Yield (line number, line with quoted text cut out) for every line of task text."""
    fenced = False
    for n, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">"):
            continue
        yield n, QUOTED.sub("", line)


def first_match(text, regex):
    """-> "N: the line as written" for the first task line matching regex, or None."""
    pat = re.compile(regex)
    lines = text.splitlines()
    for n, cleaned in task_lines(text):
        if pat.search(cleaned):
            return "%d: %s" % (n, lines[n - 1].strip())
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3 or argv[0] != "taskmatch":
        print("usage: lane_tier.py taskmatch FILE REGEX", file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        hit = first_match(text, argv[2])
    except (OSError, re.error) as e:
        print("lane_tier: %s" % e, file=sys.stderr)
        return 2
    if hit is None:
        return 1
    print(hit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
