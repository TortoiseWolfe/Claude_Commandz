#!/usr/bin/env python3
"""Search what Jonathan has already said before asking him again.

Use when: a session is about to ask Jonathan a question, or needs the words of a yes or no he may already have given.

  ask_saved.py WORD... [--max N]       every WORD must be in one saved passage; quote a phrase: ask_saved.py "page 48" publish

Searches, on this machine only:
  answers   ~/.claude/state/lanes/jonathan-goal-*.md   his answers, saved by the hub
  typed     ~/.claude/history.jsonl                    what was typed into a session (lane launch lines left out)
  pasted    the same file, each paste on its own       may be someone else's words (hub, client, web page), never an approval
  handoff   ~/.claude/state/hub-handoff*.md            the hub's own notes, NOT his words

Newest first inside each group. A hit is a place to read, never an approval by itself: a decision is his exact words with the date,
time and where he said it. No hit does not prove he never answered. What secret_scrubber.py recognises as a secret is masked; a
password written in running prose may not be. Standard library only, no network.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sys
import time

WIDTH = 320
LAUNCH = "Your task is in "                                  # lane.sh types this into a lane; it is not Jonathan
DATE = re.compile(r"20\d\d-\d\d-\d\d(?:-\d{4})?")
KINDS = ("answers", "typed", "pasted", "handoff")
NOTE = {"pasted": ": may be someone else's words, never an approval", "handoff": ": the hub's notes, not his words"}


def scrubber():
    """secret_scrubber.py from this script's own folder, loaded by path (python3 -I leaves that folder off sys.path)."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "secret_scrubber.py")
    spec = importlib.util.spec_from_file_location("secret_scrubber", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


def from_files(kind, pattern):
    for path in glob.glob(pattern):
        found = DATE.search(os.path.basename(path))
        when = found.group(0) if found else time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
        for line, block in paragraphs(read(path)):
            yield kind, when, "%s:%d" % (path, line), block


def from_history(path):
    if not os.path.exists(path):
        return
    for line, raw in enumerate(read(path).split("\n"), 1):
        try:
            row = json.loads(raw)
            said = [("typed", str(row.get("display", "")))]
            pasted = row.get("pastedContents") or {}
            said += [("pasted", str(v.get("content", ""))) for v in pasted.values() if isinstance(v, dict)]
            when = time.strftime("%Y-%m-%d-%H%M", time.localtime(row["timestamp"] / 1000))
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
            continue
        for kind, text in said:
            if not text.startswith(LAUNCH):
                yield kind, when, "%s:%d" % (path, line), text


def passages(home):
    claude = os.path.join(home, ".claude")
    yield from from_files("answers", os.path.join(claude, "state", "lanes", "jonathan-goal-*.md"))
    yield from from_history(os.path.join(claude, "history.jsonl"))
    yield from from_files("handoff", os.path.join(claude, "state", "hub-handoff*.md"))


def search(home, words):
    """Every passage holding all the words, grouped as KINDS and newest first; a passage copied into several files is kept once."""
    wanted = [" ".join(w.lower().split()) for w in words]
    hits = []
    for kind, when, where, text in passages(home):
        low = " ".join(text.split()).lower()
        if all(w in low for w in wanted):
            hits.append((KINDS.index(kind), when, where, text))
    hits.sort(key=lambda h: h[1], reverse=True)
    hits.sort(key=lambda h: h[0])
    seen, out = set(), []
    for rank, when, where, text in hits:
        flat = " ".join(text.split())
        if flat not in seen:
            seen.add(flat)
            out.append((KINDS[rank], when, where, text))
    return out


def snippet(text, words, mask):
    """About WIDTH characters around the first word, on one line. The whole passage is masked before it is cut, three times: with its
    lines apart (the masker reads "password:" at the start of a line), with each value pulled up beside the label above it, then as
    the one line that is printed."""
    apart = mask(text.replace("\r\n", "\n").replace("\r", "\n"))
    beside = mask(re.sub(r"([:=])[ \t]*\n\s*", r"\1 ", apart))
    clean = mask(" ".join(beside.split()))
    at = clean.lower().find(" ".join(words[0].lower().split()))
    start = max(0, at - WIDTH // 3)
    cut = clean[start:start + WIDTH]
    return ("..." if start else "") + cut + ("..." if start + WIDTH < len(clean) else "")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ask_saved.py")
    ap.add_argument("words", nargs="+")
    ap.add_argument("--max", type=int, default=8, help="hits shown per group")
    args = ap.parse_args(argv)
    if not all(w.strip() for w in args.words):
        ap.error("an empty word matches everything")
    hide = scrubber()
    needles = hide.known_needles()
    hits = search(os.path.expanduser("~"), args.words)
    for kind in KINDS:
        group = [h for h in hits if h[0] == kind]
        if not group:
            continue
        print("== %s (%d found, %d shown)%s" % (kind, len(group), min(len(group), args.max), NOTE.get(kind, "")))
        for _, when, where, text in group[:args.max]:
            print("%s  %s\n  %s" % (when, where, snippet(text, args.words, lambda t: hide.scrub_text(t, needles=needles)[0])))
    if not hits:
        print("no saved passage holds all of: %s (try fewer words; this does not prove he never answered)" % ", ".join(args.words))
    return 0 if hits else 1


if __name__ == "__main__":
    sys.exit(main())
