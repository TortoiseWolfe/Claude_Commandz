#!/usr/bin/env python3
"""read-only-search.py: is this shell line only searching and counting, so block-outbound.sh may skip its mail-word check?

block-outbound.sh refuses any command line that names a mail program (sendmail, msmtp, swaks, mailx, mutt, s-nail) or a mail API.
That also refused `grep -rn sendmail some/folder`, a plain search that sends nothing. Jonathan, 16 Dec 2026: "let the outbound guard
skip the mail-word check for read-only lines (grep, rg, head, tail, wc). Every send stays refused."

Reads the command on stdin. Exit 0 = the whole line is read-only (the hook skips the word checks). Exit 1 = anything else, or
anything this script could not read with certainty (the hook then runs its word checks as before). It fails closed: an error, an
odd quote, a missing file all mean exit 1.

A line is read-only only when ALL of these hold:
  - it is one line, and has no command substitution, no backtick, no ${ }, no $'..' or $"..", no backslash-newline;
  - every part, split on the pipe sign (a pipe quoted inside a pattern does not split), starts with grep, egrep, fgrep, rg, head,
    tail or wc as a bare name (no path, no env prefix, no xargs, no sudo, no time);
  - there is no other shell operator outside quotes: no && || ; & < > ( ) (the one exception: a trailing 2>/dev/null or 2>&1);
  - no part of rg is --pre or --hostname-bin (those run another program), and no rg argument holds a character bash expands
    ({ } * ? [ ] $ ~), so an option cannot be built after this check by brace, glob or variable expansion.

So `grep -E 'sendmail|msmtp' file | head` passes, and `grep x | sendmail -t`, `grep x && sendmail`, `grep x; sendmail`,
`grep x $(sendmail)` and `grep -l x | xargs sendmail` do not.
"""
import re
import shlex
import sys

READ_ONLY = {"grep", "egrep", "fgrep", "rg", "head", "tail", "wc"}
# The two harmless stderr redirects that lane searches use; each must end at a space, a pipe or the end of the line.
EXPANDS = "{}*?[]$~"
STDERR = re.compile(r"(?<=\s)2>(?:/dev/null|&1)(?=\s|\||$)")


def read_only(cmd):
    if not cmd or "\n" in cmd or "\r" in cmd or "\0" in cmd:
        return False
    # Checked on the raw text, quoted or not: bash still expands these inside double quotes.
    for bad in ("$(", "`", "${", "$'", '$"', "<("):
        if bad in cmd:
            return False
    text = STDERR.sub(" ", cmd)
    lex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""  # a # is only a word character here; a comment hiding a command is read as part of the arguments
    try:
        tokens = list(lex)
    except ValueError:  # unbalanced quote
        return False
    if not tokens:
        return False
    parts, cur = [], []
    for tok in tokens:
        if tok == "|":
            parts.append(cur)
            cur = []
        elif tok and all(ch in "();<>|&" for ch in tok):
            return False  # any other operator, such as && || ; & > < ( )
        else:
            cur.append(tok)
    parts.append(cur)
    for part in parts:
        if not part or part[0] not in READ_ONLY:
            return False
        if part[0] == "rg":
            # rg is the one tool here with an option that runs another program (--pre, --hostname-bin). Bash expands braces, globs and
            # variables AFTER this check, so `rg {--pr,e=x} .` or a glob that matches a file named --pre=x would build the option from
            # pieces. Quoted or not, a token with any expansion character is "not sure" (the hook's word checks then apply as before).
            for a in part[1:]:
                if a.startswith("--pre") or a.startswith("--hostname-bin") or any(ch in a for ch in EXPANDS):
                    return False
    return True


def main():
    try:
        cmd = sys.stdin.read()
        return 0 if read_only(cmd) else 1
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
