#!/usr/bin/env python3
"""Find where Jonathan already answered something, before asking him again.

Use when: a session is about to ask Jonathan a question, or needs to know where a yes or no he may already have given is saved.

  ask_saved.py WORD... [--max N]       every WORD must be in one saved passage; quote a phrase: ask_saved.py "page 48" publish

Searches, on this machine only:
  answers   ~/.claude/state/lanes/jonathan-goal-*.md   his answers, saved by the hub
  handoff   ~/.claude/state/hub-handoff*.md            the hub's own notes, NOT his words

It prints no saved text: only the date, the file and the line where a passage starts. Open the file at that line to read the words.
So it cannot show a password, however the password is spelled, one made of ordinary words included. Typed and pasted history is
not searched at all: that is where a password gets typed.

Newest first inside each group. A hit is a place to read, never an approval by itself: a decision is his exact words with the date,
time and where he said it. No hit does not prove he never answered. Standard library only, no network.
"""
import argparse
import glob
import os
import re
import sys
import time

DATE = re.compile(r"20\d\d-\d\d-\d\d(?:-\d{4})?")
KINDS = ("answers", "handoff")
PATTERNS = {"answers": ("state", "lanes", "jonathan-goal-*.md"), "handoff": ("state", "hub-handoff*.md")}
NOTE = {"handoff": ": the hub's notes, not his words"}


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        print("ask_saved: could not read %s, so it was not searched" % path, file=sys.stderr)
        return ""


def paragraphs(text):
    """(line number, paragraph) for each run of non-blank lines."""
    block, first = [], 0
    for n, line in enumerate(text.splitlines() + [""], 1):
        if line.strip():
            first = first if block else n
            block.append(line)
        elif block:
            yield first, "\n".join(block)
            block = []


def search(home, words):
    """(kind, date, file:line) for every passage holding all the words, newest first in each group. The saved words stay here:
    nothing returned holds any of them. A passage copied into several files is reported once."""
    wanted = [" ".join(w.lower().split()) for w in words]
    seen, out = set(), []
    for kind in KINDS:
        hits = []
        for path in glob.glob(os.path.join(home, ".claude", *PATTERNS[kind])):
            found = DATE.search(os.path.basename(path))
            when = found.group(0) if found else time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
            for line, block in paragraphs(read(path)):
                flat = " ".join(block.split())
                if all(w in flat.lower() for w in wanted):
                    hits.append((when, path, line, flat))
        for when, path, line, flat in sorted(hits, key=lambda h: (h[0], h[1], -h[2]), reverse=True):
            if flat not in seen:
                seen.add(flat)
                out.append((kind, when, "%s:%d" % (path, line)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ask_saved.py")
    ap.add_argument("words", nargs="+")
    ap.add_argument("--max", type=int, default=8, help="hits shown per group")
    args = ap.parse_args(argv)
    if not all(w.strip() for w in args.words):
        ap.error("an empty word matches everything")
    hits = search(os.path.expanduser("~"), args.words)
    for kind in KINDS:
        group = [h for h in hits if h[0] == kind]
        if not group:
            continue
        print("== %s (%d found, %d shown)%s" % (kind, len(group), min(len(group), args.max), NOTE.get(kind, "")))
        for _, when, where in group[:args.max]:
            print("%s  %s" % (when, where))
    if not hits:
        print("no saved passage holds all of those words (try fewer words; this does not prove he never answered)")
    return 0 if hits else 1


if __name__ == "__main__":
    sys.exit(main())
