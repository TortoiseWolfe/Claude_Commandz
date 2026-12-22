#!/usr/bin/env python3
"""Does this lane's prompt really need to sign in to Gmail, Calendar or Drive, or does it only mention them?
Use when: lane.sh, openclaw_dispatch.py or console_gate.py decides whether a lane needs the claude.ai connectors.

  connector_need.py <prompt-file>      prints "off" (only mentions, or nothing) or "on<TAB>the words that show the need"

Jonathan, 22 Dec 2026: "a lane whose prompt only mentions Gmail, Calendar or Drive shouldn't be skipped. Skip the ones that really need to
sign in to them." A need is a tool that signs in, something done TO the product ("read the Gmail thread", "upload it to Google Drive",
"check his calendar"), or a thing only a signed-in lane can use ("Gmail draft", "Drive connector"). A negated one does not count
("send no Gmail", "do not change Gmail settings"), and neither does a bare name. A file that cannot be read is "on".
Local file only: no network, stdlib only.
"""
import re
import sys

# lane.sh appends these two sections to every prompt; they name tools and words that say nothing about the job.
ADDED = ("## Tools you already have for this job", "## Standing goal")

# Gmail in any case, but not the domain of an address (someone@gmail.com, mail.gmail.com). "Drive" only with its capital, or as Google's or
# a person's: "drive the browser" and "the C: drive" are other words.
OWNER = r"(?:his|her|my|their|your|jonathan['’]s)(?:\s+own)?"
PRODUCT = (r"(?:(?<![@.\w/-])(?i:gmail)(?!\w|\.com|_)|(?i:google\s+(?:drive|calendar))(?!\w)|(?<![\w/-])Drive(?![\w'’/-])"
           r"|(?<![@.\w/-])(?i:calendars?)(?![\w/-])|(?i:" + OWNER + r"\s+drive)(?!\w))")
VERB = (r"(?i:\b(?:read|search|check|open|list|find|look|fetch|pull|get|download|upload|save|saving|stage|create|creating|put|add|copy|move"
        r"|share|sharing|attach|absorb|scan|update|edit|delete|write|writing|draft|redraft|book|schedule|reply|answer|send|sent|triage"
        r"|label|view|confirm|verify|query|sweep|invite)(?:s|es|d|ed|ing)?\b)")
SIGNS = [
    # a tool that signs in
    r"(?<![\w.])(?:get_thread|get_message|search_threads|create_draft|update_draft|list_drafts|list_events|search_events|create_event"
    r"|update_event|search_files|read_file_content|download_file_content)\b",
    r"\bgmail_api\.py[\s`]+(?:[a-z]+-[a-z-]+|labels\b|whoami\b)",
    # something done to the product
    VERB + r"(?:\W+[\w'’-]+){0,5}?\W+" + PRODUCT,
    # a thing only a signed-in lane can use
    r"(?<![@.\w/-])(?i:gmail)\s+(?i:drafts?|threads?|messages?|ids?|inbox|connector|search|sent|attachments?)\b",
    r"(?:(?i:google\s+drive)|(?<![\w/-])Drive)\s+(?i:connector|file|folder|copy|doc)s?\b",
    r"(?i:\b(?:google\s+)?calendar\s+(?:connector|invites?)\b)",
    r"(?i:\b" + OWNER + r"\s+(?:gmail|google\s+drive|google\s+calendar|calendars?)\b)",
    r"(?m:^# *(?i:absorb lane):)",
]
SIGN_RES = [re.compile(s) for s in SIGNS]
# Where one thought ends. A full stop counts only before a space, so file names and addresses stay whole.
BOUNDARY = re.compile(r"[.;:!?](?=\s|$)|[,()\[\]\n—]|\bbut\b|\bthen\b")
NEGATED = re.compile(r"\b(?:no|not|never|nothing|without|don['’]t|doesn['’]t|cannot|can['’]t|isn['’]t|neither|nor)\b", re.I)
GONE = re.compile(r"^[^.;\n]{0,20}?\b(?:is|are)\s+not\s+available\b", re.I)


def mission(text):
    """The prompt without the sections lane.sh appends to it."""
    out, skip = [], False
    for line in text.splitlines():
        if line.startswith(ADDED):
            skip = True
            continue
        if skip and line.startswith("## "):
            skip = False
        if not skip:
            out.append(line)
    return "\n".join(out)


def need(text):
    """The words that show the job signs in to Gmail, Calendar or Drive, or None."""
    for sign in SIGN_RES:
        for m in sign.finditer(text):
            start = 0
            for b in BOUNDARY.finditer(text, 0, m.start()):
                start = b.end()
            if NEGATED.search(text[start:m.end()]) or GONE.search(text[m.end():m.end() + 60]):
                continue
            return " ".join(m.group(0).split())
    return None


def main(argv):
    try:
        with open(argv[0], encoding="utf-8", errors="replace") as f:
            why = need(mission(f.read()))
    except (OSError, IndexError):
        why = "the prompt cannot be read"
    print("on\t%s" % why if why else "off")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
