#!/usr/bin/env python3
"""Find where Jonathan already answered something, before asking him again.

Use when: a session is about to ask Jonathan a question, or needs to know where a yes or no he may already have given is saved.

  ask_saved.py WORD... [--max N]    every WORD must be a whole word of the same saved passage, in any order and any case
  ask_saved.py WORD... --open N     for a person at a terminal: the same search, then match N in the pager at its line

Searches, on this machine only:
  answers   ~/.claude/state/lanes/jonathan-goal-*.md   his answers, saved by the hub
  handoff   ~/.claude/state/hub-handoff*.md            the hub's own notes, NOT his words

A search prints no saved text and no file or folder name: only a match number, the day the file last changed and the line the
passage starts on. Typed and pasted history is not searched: that is where a password gets typed.

A hit confirms the words you typed. Someone who runs it with guesses learns which whole words sit together in a saved passage,
a password among them if they guess the whole of it; words of a sentence can be found one by one that way. Part of a word never
matches, so a word cannot be spelled out a few letters at a time. Words need 3 letters or digits, and wildcards are refused.

--open does show saved text. It refuses without a terminal, so it does not run into a log by accident. That is not a lock:
whoever can run this can also read the files.

A hit is a place to read, never an approval by itself: a decision is his exact words with the date, time and where he said it.
No hit does not prove he never answered. Standard library only, no network, writes no file.
"""
import argparse
import fnmatch
import os
import re
import stat
import subprocess
import sys
import time

KINDS = ("answers", "handoff")
PLACES = {"answers": (("state", "lanes"), "jonathan-goal-*.md"), "handoff": (("state",), "hub-handoff*.md")}
NOTE = {"handoff": ": the hub's notes, not his words"}
PAGERS = ("/usr/bin/less", "/bin/less")   # fixed places: a PATH or PAGER setting cannot put another program in
EDGES = re.compile(r"^[\W_]+|[\W_]+$")
MIN_LETTERS = 3


def word(text):
    """A word as it is compared: lower case, without the punctuation around it."""
    return EDGES.sub("", text).casefold()


def read(path):
    """(bytes, time last changed) of a plain file. A link, a pipe or a device is an OSError, and none of them can hang this."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a plain file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            return f.read(), info.st_mtime
    finally:
        os.close(fd)


def paragraphs(text):
    """(line number, paragraph) for each run of non-blank lines. Only a newline ends a line, as in an editor or the pager."""
    block, first = [], 0
    for n, line in enumerate(text.split("\n") + [""], 1):
        if line.strip():
            first = first if block else n
            block.append(line)
        elif block:
            yield first, "\n".join(block)
            block = []


def search(home, words):
    """(matches, unread). A match is (kind, day, line, path), newest first in each group; unread counts the files and folders
    that could not be read. A passage copied into several files is reported once."""
    seen, out, unread = set(), [], 0
    for kind in KINDS:
        parts, pattern = PLACES[kind]
        folder = os.path.join(home, ".claude", *parts)
        try:
            names = [n for n in os.listdir(folder) if fnmatch.fnmatchcase(n, pattern)]
        except OSError:
            names, unread = [], unread + 1
        hits = []
        for name in names:
            path = os.path.join(folder, name)
            try:
                data, changed = read(path)
            except OSError:
                unread += 1
                continue
            day = time.strftime("%Y-%m-%d", time.localtime(changed))
            for line, block in paragraphs(data.decode("utf-8-sig", "replace")):
                if words <= {word(w) for w in block.split()}:
                    hits.append((day, path, line, " ".join(block.split())))
        for day, path, line, flat in sorted(hits, key=lambda h: (h[0], h[1], -h[2]), reverse=True):
            if flat not in seen:
                seen.add(flat)
                out.append((kind, day, line, path))
    return out, unread


def show(path, line):
    """Hand the file to the pager on its standard input, so the pager has no name to print and keeps no history."""
    pager = next((p for p in PAGERS if os.access(p, os.X_OK)), None)
    if pager is None:
        print("ask_saved: no pager (less) on this machine", file=sys.stderr)
        return 2
    env = {"TERM": os.environ.get("TERM", "xterm"), "LESSSECURE": "1", "LESSHISTFILE": "-", "LESSCHARSET": "utf-8"}
    return subprocess.run([pager, "+%dg" % line], input=read(path)[0], env=env).returncode


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ask_saved.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("words", nargs="+")
    ap.add_argument("--max", type=int, default=8, help="matches listed per group")
    ap.add_argument("--open", type=int, metavar="N", help="open match N in the pager (needs a terminal)")
    args = ap.parse_args(argv)
    words = set()
    for arg in args.words:
        parts = arg.split()
        if not parts or any("*" in p or "?" in p or sum(c.isalnum() for c in word(p)) < MIN_LETTERS for p in parts):
            ap.error("give whole words of %d or more letters or digits, without wildcards" % MIN_LETTERS)
        words.update(word(p) for p in parts)
    if args.max < 1:
        ap.error("--max starts at 1")
    if args.open is not None and not (sys.stdin.isatty() and sys.stdout.isatty()):
        ap.error("--open shows saved text, so it needs a person at a terminal")
    hits, unread = search(os.path.expanduser("~"), words)
    if unread:
        print("ask_saved: could not read %d saved file(s) or folder(s), so they were not searched" % unread, file=sys.stderr)
    if args.open is not None:
        if not 1 <= args.open <= len(hits):
            ap.error("there is no match with that number")
        return show(hits[args.open - 1][3], hits[args.open - 1][2])
    numbered = list(enumerate(hits, 1))
    for kind in KINDS:
        group = [(n, h) for n, h in numbered if h[0] == kind]
        if not group:
            continue
        print("== %s (%d found, %d shown)%s" % (kind, len(group), min(len(group), args.max), NOTE.get(kind, "")))
        for n, (_, day, line, _) in group[:args.max]:
            print("match %d  %s  line %d" % (n, day, line))
    if hits:
        return 0
    if unread:
        print("nothing found in what could be read; this is not an answer either way")
        return 2
    print("no saved passage holds all of those words (try fewer words; this does not prove he never answered)")
    return 1


def run(argv=None):
    """A traceback can carry a file name or saved text, so only the kind of error is printed."""
    try:
        return main(argv)
    except SystemExit:
        raise
    except BaseException as e:
        print("ask_saved: stopped on %s, so this is not an answer either way" % type(e).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(run())
