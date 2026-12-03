#!/usr/bin/env python3
"""guard_corpus_collect.py: stage guard-corpus cases from refusal note files.

Use when: a lane or session wrote refused*.txt notes (a "== Exact command, verbatim ==" block, often with "== Guard words, verbatim ==")
and you want those commands as case files for global/.claude/hooks/tests/corpus/ without copying them by hand.

  python3 guard_corpus_collect.py --out DIR [--home PATH] FILE [FILE ...]

For each "== Exact command, verbatim ==" block (up to the next "== ... ==" heading) it writes one staged case JSON to DIR: the command with the
home folder written as __HOME__, expect "unlabelled", the guard guessed from the guard words (else "unlabelled"), and the guard's own words
kept in "guard_words". A person labels each case (guard, expect, why, issue) and moves it into the corpus by hand.

It prints only counts: files read, cases written, files with no command block. It never runs a command, never prints a command, and refuses
an --out that is inside a git repository, so nothing is staged into a checkout by accident. --home defaults to this account's home.
Exit 0 done, 2 bad arguments or --out refused.
"""
import argparse
import json
import os
import re
import sys

CMD_HEAD = "== Exact command"
WORDS_HEAD = "== Guard words"
HEADING = re.compile(r"^== .* ==\s*$|^== \S.*$")


def inside_git_repo(path):
    """True when path, or the nearest folder above it that exists, is in a git working tree or is a .git folder."""
    p = os.path.realpath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    while True:
        if os.path.exists(os.path.join(p, ".git")) or os.path.basename(p) == ".git":
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


def blocks(text, head):
    """The bodies of every section whose heading starts with head, trailing blank lines removed."""
    out, cur = [], None
    for line in text.split("\n"):
        if line.startswith("== ") and HEADING.match(line):
            if cur is not None:
                out.append(cur)
            cur = [] if line.startswith(head) else None
            continue
        if cur is not None:
            cur.append(line)
    if cur is not None:
        out.append(cur)
    res = []
    for body in out:
        while body and not body[-1].strip():
            body.pop()
        while body and not body[0].strip():
            body.pop(0)
        if body:
            res.append("\n".join(body))
    return res


def guess_guard(words):
    low = words.lower()
    if "no-ai wall" in low or "no-ai-wall" in low:
        return "wall"
    if "secret-guard" in low:
        return "secret-guard"
    if "docker-first" in low or "docker first" in low:
        return "docker-first"
    return "unlabelled"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "note"


def collect(files, out_dir, home):
    read = written = nocmd = 0
    used = set()
    for path in files:
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            nocmd += 1
            continue
        read += 1
        commands = blocks(text, CMD_HEAD)
        if not commands:
            nocmd += 1
            continue
        words_list = blocks(text, WORDS_HEAD)
        words = words_list[0] if words_list else ""
        folder = os.path.basename(os.path.dirname(os.path.realpath(path)))
        base = slug(folder + "-" + os.path.splitext(os.path.basename(path))[0])
        for n, command in enumerate(commands, 1):
            cid = "%s-%d" % (base, n)
            while cid in used or os.path.exists(os.path.join(out_dir, cid + ".json")):
                cid += "-x"
            used.add(cid)
            case = {
                "id": cid,
                "source": folder,
                "tool": "Bash",
                "tool_input": {"command": command.replace(home, "__HOME__")},
                "cwd": "__HOME__",
                "guard": guess_guard(words),
                "expect": "unlabelled",
                "why": "",
                "issue": None,
                "guard_words": words.replace(home, "__HOME__"),
            }
            with open(os.path.join(out_dir, cid + ".json"), "w", encoding="utf-8") as f:
                f.write(json.dumps(case) + "\n")
            written += 1
    return read, written, nocmd


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stage guard-corpus cases from refusal notes.")
    ap.add_argument("--out", required=True, help="folder for the staged case files (not inside a git repo)")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="home path to write as __HOME__")
    ap.add_argument("files", nargs="+")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    if inside_git_repo(args.out):
        print("refused: --out is inside a git repository; stage into a folder outside any checkout", file=sys.stderr)
        return 2
    os.makedirs(args.out, exist_ok=True)
    home = args.home.rstrip("/") or "/"
    read, written, nocmd = collect(args.files, args.out, home)
    print("files read: %d, cases written: %d, files with no command block: %d" % (read, written, nocmd))
    return 0


if __name__ == "__main__":
    sys.exit(main())
