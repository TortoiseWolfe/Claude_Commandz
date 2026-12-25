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
time and where he said it. No hit does not prove he never answered. What secret_scrubber.py recognises as a secret is masked.

A line that may hold a password is not printed; the hit still shows its date and place. Hidden, when in doubt: a line with a word such
as password, PIN, login or sign in, and the lines just before and after it; a line with a value shaped like a password; what was pasted
with, or briefly typed after, a message about one. A password made only of ordinary words, with no such word near it, looks like any
other sentence and cannot be told apart. Standard library only, no network.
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

HIDDEN = "[hidden: may hold a password]"
SHORT_REPLY = 8                                             # words: a message this short, near one about a password, is hidden
NEARBY = 3                                                  # how many such messages in a row, before it and after it
# Words that say a password may be near. Wide on purpose.
# The edges are letters only, so db_pwd and wifi_pin count.
STRONG = r"pass[ _-]?(?:word|wd|phrase|code|key)|(?<![a-z])(?:pwd?s?|pws?|p/w|pins?)(?![a-z])"
CUE = re.compile(STRONG + r"|\bpass(?: is\b|\s*[:=]|\s+-\s)|\bcode\s*[:=]|\b(?:the|my|our|his) pass\b|credential|\bcreds\b|(?<![a-z])(?:api)?[ _-]?keys?(?![a-z])|\bcombo\b|combination|webhook|"
                 r"\blog(?:s|ged|ging)?[ -]?[io]n|\bsign(?:s|ed|ing)?[ -]?in\b|secret|token|wi-?fi|unlock|\bget(?:ting)? in(?:to)?\b|"
                 r"\b(?:2fa|otp)\b|\b(?:recovery|seed|backup) (?:phrase|words?|code)|\b(?:door|gate|alarm|access|entry|security|lock) ?code|"
                 r"\b(?:the|my|our) code (?:is|was)\b|\bcode\b\D{0,20}\d{4,}|\d{4,}[^\d\n]{0,12}\bis (?:the|my|our) (?:\w+ )?code\b|"
                 r"\b(?:door|gate|alarm|lockbox)\b[^\n]{0,30}\b\d{3,8}\b|\b\d{3,8}\b[^\n]{0,30}\b(?:door|gate|alarm|lockbox)\b", re.I)
PASTE_CUE = re.compile(STRONG, re.I)                        # pasted text says "token" and "key" all day: only these reach other messages
URL = re.compile(r"https?://[^/?#\s]*", re.I)
PASTED = re.compile(r"\[Pasted text[^\]]*\]")               # the stand-in typed for a paste: not words of the message
TOKENS = re.compile(r"\s+|\]\(")
EDGES = "\"'`*_()[]{}<>.,;:!?"
SYMBOL = re.compile(r"[!@#$%^&*+=?~|\\]")
# Digits or symbols that are plainly something else: a file name, money, a date, an issue number.
# Anything not listed here counts as shaped like a password.
HARMLESS = re.compile(r"(?:[\w.~-]+\.(?:md|py|sh|jsonl?|ya?ml|txt|html|log|tsv|[jt]s|css|png|jpg|mp4)(?::\d+)?|[~$#<>=+]*\d[\d.,:]*[%+kx]*|\d{4}-\d\d-\d\d(?:-[a-z]+)*|"
                      r"[~$]?\d[\d.,:-]*(?:st|nd|rd|th|am|pm|[kmgt]b|ms|s|h|hr|min|d|k|x|px|%)\+?|v\d+(?:\.\d+)*|3d(?:-[a-z]+)?|"
                      r"(?:pr|he|sh|cd|nx|ncc|answers|page|card|ticket|issue|item|step|day|week|top|co)[-#]\d+(?:[-/]\d+)*|"
                      r"\d+-(?:day|week|month|year|hour|minute|second|page|line|step|inch|foot)s?)", re.I)


# A part of a path or link that cannot be a piece of a password: a word without digits, a short number, a date, a file name.
PLAIN = re.compile(r"[A-Za-z_.~-]*|\d{1,3}|\d{4}-\d\d-\d\d(?:-[A-Za-z]+)*|[\w.~-]+\.(?:md|py|sh|jsonl?|ya?ml|txt|html|log|tsv|[jt]s|css)(?::\d+)?")


def pieced(parts, rooted):
    """A path or link: hidden if a part is shaped, or if the parts read as one string are. Only a link or a path with a known start
    is excused from the second test, and only when every part is plainly ordinary."""
    parts = [part for part in parts if part]
    if any(shaped(part) for part in parts):
        return True
    return not (rooted and all(PLAIN.fullmatch(part) for part in parts)) and shaped("".join(parts))


def shaped(token):
    """True for a value that looks like a password: a symbol among letters or digits, letters and digits together, or a bare number
    of four digits or more that is not a year."""
    t = token.strip(EDGES)
    link = URL.match(t)
    if link:                                                 # a link's value may be the password
        return "@" in link.group() or pieced(re.split(r"[/?&=#]+", t[link.end():]), True)
    if "/" in t:                                             # a path too: a slash does not make a value harmless
        return pieced(t.split("/"), t.startswith(("/", "~/", "./", "../")))
    if re.fullmatch(r"\d{4,}", t):
        return not re.fullmatch(r"20[23]\d", t)
    if len(t) < 5 or HARMLESS.fullmatch(t):
        return False
    if SYMBOL.search(t):
        return any(c.isalnum() for c in t)
    return any(c.isdigit() for c in t) and any(c.isalpha() for c in t)


def guarded(text):
    """text, line for line, with each line that may hold a password replaced by HIDDEN. Blank lines stay where they are."""
    lines = text.splitlines()
    full = [i for i, line in enumerate(lines) if line.strip()]
    hide = set()
    for k, i in enumerate(full):
        if CUE.search(lines[i]):
            hide.update(full[max(0, k - 1):k + 2])
        elif any(shaped(t) for t in TOKENS.split(lines[i])):
            hide.add(i)
    return "\n".join(HIDDEN if i in hide else line for i, line in enumerate(lines))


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
        text = read(path)
        shown = dict(paragraphs(guarded(text)))              # same line numbers: the whole file is judged before it is cut up
        for line, block in paragraphs(text):
            yield kind, when, "%s:%d" % (path, line), block, shown[line]


def may_name_a_password(entry, cache):
    """A paste, inline or kept in the side cache. One that cannot be read may name a password."""
    content = entry.get("content")
    if not isinstance(content, str):
        key = str(entry.get("contentHash") or "")
        saved = os.path.join(cache, key + ".txt")
        if not (key.isalnum() and os.path.isfile(saved)):
            return True
        content = read(saved)
    return bool(PASTE_CUE.search(content))


def from_history(path):
    """(kind, when, place, what was said, what may be printed of it)."""
    if not os.path.exists(path):
        return
    rows, sessions = [], {}
    for line, raw in enumerate(read(path).split("\n"), 1):
        try:
            row = json.loads(raw)
            said = [("typed", str(row.get("display", "")))]
            pasted = row.get("pastedContents") or {}
            said += [("pasted", str(v.get("content", ""))) for v in pasted.values() if isinstance(v, dict)]
            when = time.strftime("%Y-%m-%d-%H%M", time.localtime(row["timestamp"] / 1000))
            session = str(row.get("sessionId") or row.get("project"))
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
            continue
        typed = said[0][1]
        spoke = bool(CUE.search(typed))
        sessions.setdefault(session, []).append(len(rows))
        cache = os.path.join(os.path.dirname(path), "paste-cache")
        pasted_one = any(may_name_a_password(v, cache) for v in pasted.values() if isinstance(v, dict))
        short = len(PASTED.sub("", typed).split()) <= SHORT_REPLY
        rows.append((line, when, said, spoke, spoke or pasted_one, short or len(said) > 1, pasted_one, short))
    near = set()                                             # short messages on either side of one about a password: the value itself
    for order in sessions.values():
        for at, i in enumerate(order):
            if not rows[i][4]:
                continue
            for step in (-1, 1):
                for far in range(1, NEARBY + 1):
                    other = at + step * far
                    if not 0 <= other < len(order) or not rows[order[other]][5]:
                        break
                    near.add(order[other])
    for i, (line, when, said, spoke, _, _, pasted_one, short) in enumerate(rows):
        for kind, text in said:
            if not text.startswith(LAUNCH):                  # a paste about a password hides what was typed with it, if short
                hide = i in near or (kind == "pasted" and (spoke or pasted_one)) or (pasted_one and short)
                yield kind, when, "%s:%d" % (path, line), text, HIDDEN if hide else guarded(text)


def passages(home):
    claude = os.path.join(home, ".claude")
    yield from from_files("answers", os.path.join(claude, "state", "lanes", "jonathan-goal-*.md"))
    yield from from_history(os.path.join(claude, "history.jsonl"))
    yield from from_files("handoff", os.path.join(claude, "state", "hub-handoff*.md"))


def search(home, words):
    """Every passage holding all the words, grouped as KINDS and newest first; a passage copied into several files is kept once."""
    wanted = [" ".join(w.lower().split()) for w in words]
    hits = []
    for kind, when, where, text, shown in passages(home):
        low = " ".join(text.split()).lower()
        if all(w in low for w in wanted):
            hits.append((KINDS.index(kind), when, where, text, shown))
    hits.sort(key=lambda h: h[1], reverse=True)
    hits.sort(key=lambda h: h[0])
    seen, out = {}, []
    for rank, when, where, text, shown in hits:
        flat = " ".join(text.split())
        if flat not in seen:
            seen[flat] = len(out)
            out.append((KINDS[rank], when, where, shown))
        else:                                                # what any copy hides, the printed one hides too
            out[seen[flat]] = out[seen[flat]][:3] + (merged(out[seen[flat]][3], shown),)
    return out


def merged(one, two):
    """Two printable forms of the same words, as one that hides every line either of them hides."""
    a, b = one.split("\n"), two.split("\n")
    if HIDDEN not in one + two:
        return one
    if len(a) != len(b):
        return HIDDEN
    return "\n".join(HIDDEN if HIDDEN in (x, y) else x for x, y in zip(a, b))


def snippet(text, words, mask):
    """About WIDTH characters around the first word, on one line. The whole passage is masked before it is cut, three times: with its
    lines apart (the masker reads "password:" at the start of a line), with each value pulled up beside the label above it, then as
    the one line that is printed."""
    apart = mask(text.replace("\r\n", "\n").replace("\r", "\n"))
    beside = mask(re.sub(r"([:=])[ \t]*\n\s*", r"\1 ", apart))
    clean = mask(" ".join(beside.split()))
    clean = re.sub(r"(?:%s ?){2,}" % re.escape(HIDDEN), HIDDEN + " ", clean)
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
