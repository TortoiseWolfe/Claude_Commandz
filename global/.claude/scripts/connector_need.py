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
import os
import re
import sys

# lane.sh appends these two sections to every prompt; they name tools and words that say nothing about the job.
TOOLS_HEADING = "## Tools you already have for this job"   # tools_catalog.py match, appended by lane.sh
CLOSING = "The full list is ~/.claude/scripts/TOOLS.md. Write a new helper only when nothing there fits."
GOAL_HEADING = "## Standing goal"                          # and lane.sh's own two lines
GOAL_LINE = ("Jonathan's standing goal for the fleet (keep all five lane slots working, ready work in board order) is in "
             "~/.claude/projects/-home-TurtleWolfe-repos/memory/project_standing_goal_five_lanes.md. Read it only if your job starts, "
             "fills or reports on lanes.")
SAFETY = ("redact_view.py", "scrub_known_secrets.py", "coop_scrubber.py", "secret-guard.py",   # tools_catalog.SAFETY: its fallback
          "ps_redacted.sh", "redact_process.py", "secret_scrubber.py", "output-scrubber.py")    # lines are a path and nothing else

# Gmail in any case, but not the domain of an address (someone@gmail.example.org, mail.gmail.com). "Drive" only with its capital, or as Google's or
# a person's: "drive the browser" and "the C: drive" are other words.
OWNER = r"(?:his|her|my|their|your|jonathan['’]s)(?:\s+own)?"
PRODUCT = (r"(?:(?<![@.\w/-])(?i:gmail)(?!\w|\.com|_)|(?i:google\s+(?:drive|calendar))(?!\w)|(?<![\w/-])Drive(?![\w'’/-])"
           r"|(?<![@.\w/-])(?i:calendars?)(?![\w/-])|(?i:" + OWNER + r"\s+drive)(?!\w))")
VERB = (r"(?i:\b(?:read|search|check|open|list|find|look|fetch|pull|get|download|upload|save|saving|stage|create|creating|put|add|copy|move"
        r"|share|sharing|attach|absorb|scan|update|edit|delete|write|writing|draft|redraft|book|schedule|reply|answer|send|sent|triage"
        r"|label|view|confirm|verify|query|sweep|invite|use|using|sign(?:s|ed|ing)?[\s-]+in(?:to)?|log(?:s|ged|ging)?[\s-]+in(?:to)?"
        r"|make|reschedule|review|summari[sz]e|cancel|accept|decline|go(?:es|ing|ne)?[\s-]+through"
        # the spellings a plain ending does not reach: updating, getting, replied
        r"|(?:updat|creat|sav|shar|writ|mov|delet|mak|stag|schedul|reschedul|triag|invit|summari[sz]|declin)ing"
        r"|(?:get|putt?)ting|(?:repl|cop|quer)(?:ies|ied))"
        r"(?:s|es|d|ed|ing)?\b)")
GAP = r"(?:(?![.;!?](?:\s|$))\W)+"      # between two words of one sentence: a verb does not reach into the next one
SIGNS = [
    # a tool that signs in
    r"(?<!\w)mcp__claude_ai_(?:Gmail|Google_Calendar|Google_Drive)__\w+",      # a connector tool's full name
    r"(?<![\w.])(?:get_thread|get_message|search_threads|create_draft|update_draft|list_drafts|list_events|search_events|create_event"
    r"|update_event|search_files|read_file_content|download_file_content)\b",
    r"\bgmail_api\.py[\s`]+(?:[a-z]+-[a-z-]+|labels\b|whoami\b)",
    # something done to the product
    VERB + r"(?:" + GAP + r"[\w'’-]+){0,5}?" + GAP + PRODUCT,
    # something said to be kept there: "the contract is in Google Drive", "the reply from Gmail"
    r"(?i:\b(?:in|from)\s+(?:" + OWNER + r"\s+|the\s+)?)(?:(?i:gmail|google\s+drive|google\s+calendar)(?!\w|\.com|_)|Drive(?![\w'’/-]))",
    # a thing only a signed-in lane can use
    r"(?<![@.\w/-])(?i:gmail)\s+(?i:drafts?|threads?|messages?|ids?|inbox|connector|search|sent|attachments?)\b",
    r"(?:(?i:google\s+drive)|(?<![\w/-])Drive)\s+(?i:connector|file|folder|copy|doc)s?\b",
    r"(?i:\b(?:google\s+)?calendar\s+(?:connector|invites?)\b)",
    r"(?i:\b" + OWNER + r"\s+(?:gmail|google\s+drive|google\s+calendar|calendars?)\b)",
    r"(?m:^# *(?i:absorb lane):)",
]
SIGN_RES = [re.compile(s) for s in SIGNS]
# Where one thought ends. A full stop counts only before a space, so file names and addresses stay whole. A "no" or "not" also stops at
# "until", "unless", "before" and "without first": "do not reply until you have read the Gmail thread" asks for the read.
BOUNDARY = re.compile(r"[.;:!?](?=\s|$)|[,()\[\]\n—]|(?i:\bbut\b|\bthen\b|\buntil\b|\bunless\b|\bbefore\b|\bwithout\s+first\b)")
NEGATED = re.compile(r"\b(?:no|not|never|nothing|without|don['’]t|doesn['’]t|cannot|can['’]t|isn['’]t|neither|nor)\b", re.I)
REMINDER = re.compile(r"\b(?:(?:do\s+not|don['’]t|never)\s+(?:forget|fail|neglect)\s+to|not\s+only)\b", re.I)
GONE = re.compile(r"^[^.;\n]{0,20}?\b(?:is|are)\s+not\s+available\b", re.I)


def appended(h=None):
    """Every line lane.sh can append to a prompt: the two headings, the catalog's own tool lines and the two fixed sentences."""
    claude = os.path.join(h or os.path.expanduser("~"), ".claude")
    out = {TOOLS_HEADING, CLOSING, GOAL_HEADING, GOAL_LINE}
    out.update("- %s" % os.path.join(claude, d, n) for d in ("scripts", "hooks") for n in SAFETY)
    try:
        with open(os.path.join(claude, "scripts", "TOOLS.md"), encoding="utf-8", errors="replace") as f:
            out.update(x for x in f.read().splitlines() if x.startswith("- /"))
    except OSError:
        pass                              # no catalog: its lines are read as part of the job, which only ever refuses more
    return out


def mission(text, h=None):
    """The prompt without the lines lane.sh appends to it. Only a line that is word for word one of those is dropped, never a whole section,
    so nothing a caller writes can be hidden under a heading (22 Dec 2026, security review)."""
    drop = appended(h)
    return "\n".join(x for x in text.splitlines() if x not in drop)


def unnegated(rx, text):
    """The first match of `rx` whose own thought does not say no to it, or None. "Don't forget to" asks for the thing."""
    at = 0
    while True:
        m = rx.search(text, at)
        if not m:
            return None
        start = 0
        for b in BOUNDARY.finditer(text, 0, m.start()):
            start = b.end()
        if not (NEGATED.search(REMINDER.sub(" ", text[start:m.end()])) or GONE.search(text[m.end():m.end() + 60])):
            return " ".join(m.group(0).split())
        at = m.start() + 1   # a refused match must not swallow the next one: "do not make changes, then search Gmail"


def need(text):
    """The words that show the job signs in to Gmail, Calendar or Drive, or None."""
    for sign in SIGN_RES:
        why = unnegated(sign, text)
        if why:
            return why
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
