#!/usr/bin/env python3
"""blocked_lanes.py: every lane whose report.md line 1 starts BLOCKED, who takes it, how long it has waited; and the two line-1 checks lane_watch.sh runs on it.

    blocked_lanes.py section [--lanes-dir D] [--now ISO]   the digest's "Blocked lanes" lines (hub_digest.py imports blocked_section from here)
    blocked_lanes.py dropped [--lanes-dir D] [--now ISO]   lanes whose window closed while report line 1 is not DONE and names no holder (or "none"); the digest adds the first 12 under the Blocked lanes section
    blocked_lanes.py hub-rows [--lanes-dir D] [--now ISO]  one line per BLOCKED lane the hub, NX-01 or the tower takes (or "none"): /prep works each one in its own turn (issue 196)
    blocked_lanes.py check REPORT.md                       exit 0 pass; exit 1 REFUSE (line 1 starts BLOCKED and holds no "Takes it: <who>"); exit 2 ERROR
    blocked_lanes.py recheck-due [--lanes-dir D] [--state-dir S] [--now ISO] [--no-mark]   one "blocked re-check: ..." line for BLOCKED lanes whose Re-check date has passed (or 2 days after the report when none is given), once per lane per date
    blocked_lanes.py parked REPORT.md LANE [--now ISO]     line 1 "PARKED until <date>" (or "BLOCKED (... parked until <date> ...)") -> one line
                                                           "<deadline id><TAB><due ISO with offset><TAB><name><TAB><next step>"; exit 1 not a park; exit 3 a park whose date does not read

Use when: nothing looks at a lane once its window closes (Jonathan, 11 Dec 2026: "piling up 23 as blocked isn't progressed, what's the pattern here?!").
The digest lists every blocked lane, never cut short; the watcher sends back a BLOCKED line that names no one; a dated park gets a row in
hub/deadlines.tsv so the date wakes the hub. What a blocked lane waits for and who takes it is read by lane_board_next.py (its patterns, not a
second parser); this file adds only the explicit "Takes it:" label and the folder walk. No model. Nothing from a report is printed except short fields.
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_board_machines as lbm  # noqa: E402
import lane_board_next as lbn  # noqa: E402
from report_line import FINISHED  # noqa: E402  (the one list of the states that say a lane is finished)

ET = ZoneInfo("America/New_York")
LANES_DIR = Path.home() / ".claude/state/lanes"
FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")
OVER_HOURS = 48
STUCK_LIMIT = 10      # more than this many listed lanes blocked over OVER_HOURS: the digest prints a WARNING line and lists those lanes first (Jonathan, 20 Dec 2026: "Warning for a week")
SHOW_DAYS = 14        # the digest lists a BLOCKED line written within this many days; older ones are counted on the head line (--all lists them)
NEXT_SHOWN = 70
TAKES_SHOWN = 45
CLIENT_REPOS = ("chattanooga-digital", "eduity", "harmonic-egg")
CLIENT_NAME = re.compile(r"^(?:coop|cd|he|harmonic-egg|chattanooga)(?:-|$)", re.I)
TAKES = re.compile(r"\bTakes? it\s*:\s*(\S[^|;]*)", re.I)
NO_NAME = re.compile(r"^(?:(?:unknown|nobody|none|n/a|tbd)\b|\?+$|<[^>]*>$)", re.I)
# The "Takes it" words that say the blocked part is dropped: no one takes it because it is dropped. "the hub, after the dropped column" is not one.
DROPPED_PART = re.compile(r"(?:dropped\b|(?:nobody|no one|none)\b.*\bdropped\b)", re.I)


def takes_it(text):
    """The words after "Takes it:" on line 1 (cut at the next | or ;), or '' when line 1 names no one. A placeholder ('unknown', '<who>') is no one."""
    line1 = lbn.line1_of(text)
    m = TAKES.search(line1)
    if not m:
        return ""
    who = re.split(r"\b(?:Moves it|Link|Re-check)\s*:", m.group(1), maxsplit=1)[0]   # the four-label line: "Takes it: X. Moves it: ... Link: ... Re-check: ..."
    who = re.sub(r"\s+", " ", who).strip(" .,-*_`")
    return "" if not who or NO_NAME.match(who) else who


def is_blocked(line1):
    return lbn.first_word(line1) == "BLOCKED"


def index_repos(lanes_dir):
    """{lane name: repo folder name} from the lane index (the last row for a name wins)."""
    out = {}
    try:
        text = (Path(lanes_dir) / "index.tsv").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) > 2 and p[1]:
            out[p[1]] = os.path.basename(p[2].rstrip("/"))
    return out


def is_client(name, repo):
    low = (repo or "").lower()
    return low in CLIENT_REPOS or low.startswith("cd-") or bool(CLIENT_NAME.match(name))


def newest_folders(lanes_dir):
    """{lane name: folder} the newest dated folder per lane name. An older BLOCKED run under a name that was started again is not a blocked lane."""
    best = {}
    try:
        entries = sorted(Path(lanes_dir).iterdir())
    except OSError:
        return best
    for d in entries:
        m = FOLDER.match(d.name)
        if not m or not d.is_dir():
            continue
        best[m.group(2)] = d   # sorted by name, so the later date overwrites the earlier
    return best


def blocked_state(line1, now_ts, ended=False):
    """THE rule for what counts as a blocked lane. The board, the digest and this script all take their answer from here (hub order, 26 Dec 2026:
    the same evening read 22 on the board and 27 in this script). "" = not a blocked lane (line 1 does not start BLOCKED, or the hub marked the lane
    ended); "parked" = the blocked part is dropped ("Takes it: nobody, ... dropped") or parked until a time still ahead; "blocked" = the rest, at any age."""
    if ended or not is_blocked(line1):
        return ""
    takes = TAKES.search(line1)
    if takes and DROPPED_PART.match(re.split(r"\b(?:Moves it|Link|Re-check)\s*:", takes.group(1), maxsplit=1)[0].strip(" .*_`")):
        return "parked"
    now = datetime.fromtimestamp(now_ts, ET)
    due = parked_due(line1, now)
    return "parked" if due is not None and due > now else "blocked"


def row_state(row, now_ts):
    """blocked_state of a board row. A row that already carries the answer (made on the machine that holds the report, from the whole of line 1 and
    that machine's ended list) keeps it; a list from a machine not yet updated carries none, so it is read from the line 1 it sends."""
    if "blocked" in row:
        return row["blocked"] if row["blocked"] in ("blocked", "parked") else ""
    return blocked_state(row.get("report_line1") or "", now_ts)


def lane_rows(lanes_dir=None, now_ts=None, over=None):
    """[row] for every lane (newest folder per name) whose blocked_state is "blocked" or "parked" (the row's "state"), client and co-op first, oldest
    first. A lane the board marked ended (lane_board_next.py set --ended) while that report is the newest is left out."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    now_ts = time.time() if now_ts is None else now_ts
    repos = index_repos(lanes_dir)
    ended = lbn.load_overrides(lanes_dir.parent.parent.parent) if over is None else over
    rows = []
    for name, d in newest_folders(lanes_dir).items():
        rep = d / "report.md"
        try:
            mtime = rep.stat().st_mtime
        except OSError:
            continue
        text = lbn.read_report(str(rep))
        line1 = lbn.line1_of(text)
        o = ended.get(name)
        gone = bool(isinstance(o, dict) and o.get("ended") and abs(float(o.get("as_of") or 0) - mtime) < 2)
        state = blocked_state(line1, now_ts, gone)
        if not state:
            continue
        info = lbn.parse(text)
        said = takes_it(text)
        rows.append({"name": name, "folder": d.name, "age_hours": max((now_ts - mtime) / 3600.0, 0.0), "mtime": mtime,
                     "client": is_client(name, repos.get(name, "")), "takes": said, "who": info["who"], "next": info["next"],
                     "link": info["link"], "line1": line1, "state": state})
    rows.sort(key=lambda r: (not r["client"], r["mtime"], r["name"]))
    return rows


def blocked_rows(lanes_dir=None, now_ts=None, over=None):
    """The blocked lanes of this machine, every age: lane_rows without the parked ones."""
    return [r for r in lane_rows(lanes_dir, now_ts, over) if r["state"] == "blocked"]


def this_machine():
    try:
        return (Path.home() / ".config/afa/machine").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def tower_lanes(lanes_dir, now_ts):
    """The tower's lane rows as the board last read them (state/lane-board/cache.json, so the two cannot differ), or None when there is no lane list.
    None is "not read", never zero."""
    try:
        cache = json.loads((Path(lanes_dir).parent / "lane-board" / "cache.json").read_text(encoding="utf-8"))
        shaped = lbm._shape(cache["machines"][lbm.REMOTE["name"]], now_ts)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return shaped["lanes"] if shaped["state"] in ("fresh", "stale") else None


def safe_name(name):
    """A lane name as it may be printed. A tower name is outside text that goes into the hub's digest: only a name's own characters are kept, so it
    cannot start a line of its own or read as a sentence's punctuation."""
    return re.sub(r"[^A-Za-z0-9._@-]+", " ", str(name)).strip()[:90]


def figures(local, tower, now_ts, here):
    """The three figures and the parked names. local is this machine's (name, state) pairs; tower is the other machine's lane rows or None.
    On the tower itself its own rows are the tower figure and NX-01 publishes no list to read."""
    mine = sum(1 for _, s in local if s == "blocked")
    other = None if tower is None else [r for r in tower if row_state(r, now_ts) == "blocked"]
    parked = [safe_name(n) for n, s in local if s == "parked"]
    if here == lbm.REMOTE["name"]:
        return {"nx01": None, "tower": mine, "total": mine, "tower_names": [], "parked": parked}
    parked += ["%s (tower)" % safe_name(r.get("name", "")) for r in (tower or []) if row_state(r, now_ts) == "parked"]
    return {"nx01": mine, "tower": None if other is None else len(other), "total": mine + len(other or []),
            "tower_names": [safe_name(r.get("name", "")) for r in (other or [])], "parked": parked}


# ----- lanes that closed with the job not done (hub job 5, 14 Dec 2026) ---------------------------------------------------------------------
# A job the hub approved becomes a lane. When its window closes and report.md line 1 is not DONE, the job is dropped unless line 1 names who holds
# it (BLOCKED, PARKED, STEP-FOR-JONATHAN, QUESTION) or says the queue is empty. Nothing else looked at such a lane (memory: a blocked lane closed silently).

# A line 1 that already says who holds it, or that the lane is finished. Finished comes from report_line.FINISHED; first_word reads only the
# first word, so "QUEUE EMPTY" is matched as "QUEUE".
HELD_WORDS = ("BLOCKED", "PARKED", "STEP-FOR-JONATHAN", "QUESTION")
STATED_WORDS = tuple(dict.fromkeys(w.split()[0] for w in FINISHED)) + HELD_WORDS
DROPPED_SHOWN = 12


def window_open(name):
    """True when the lane's tmux window shows a running program or one this does not know (an unknown answer is never a drop); False when it is gone or at a shell."""
    import lane_brief as lb  # late: tmux is only asked for by a caller that wants the live answer
    return lb.pane_alive(lb.pane_command(name)) is not False


def dropped_rows(lanes_dir=None, now_ts=None, is_open=None, days=SHOW_DAYS, over=None):
    """[row] for every lane (newest folder per name, started by lane.sh so it is in the index, written within `days` days) whose window is closed and whose
    report.md line 1 is missing or is not one of STATED_WORDS (a FAILED line, a half-written line, a report never started). Oldest first. A lane the board
    marked ended (lane_board_next.py set --ended) while that report is the newest is left out."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    now_ts = time.time() if now_ts is None else now_ts
    is_open = window_open if is_open is None else is_open
    repos = index_repos(lanes_dir)
    ended = lbn.load_overrides(lanes_dir.parent.parent.parent) if over is None else over
    rows = []
    for name, d in newest_folders(lanes_dir).items():
        if name not in repos:
            continue
        rep = d / "report.md"
        try:
            mtime = rep.stat().st_mtime
        except OSError:
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            text = ""
        else:
            text = lbn.read_report(str(rep))
        if now_ts - mtime > days * 86400:
            continue
        line1 = lbn.line1_of(text)
        if lbn.first_word(line1) in STATED_WORDS:
            continue
        o = ended.get(name)
        if isinstance(o, dict) and o.get("ended") and abs(float(o.get("as_of") or 0) - mtime) < 2:
            continue
        if is_open(name):
            continue
        rows.append({"name": name, "folder": d.name, "age_hours": max((now_ts - mtime) / 3600.0, 0.0), "mtime": mtime, "line1": line1})
    rows.sort(key=lambda r: (r["mtime"], r["name"]))
    return rows


def dropped_lines(rows, shown=DROPPED_SHOWN):
    """[] when nothing was dropped; else a count line and one line per lane (the oldest `shown`), then a "more" line. Line 1 text is the lane's own words, cut short."""
    if not rows:
        return []
    out = ["Dropped lanes (window closed, report line 1 not DONE or held by anyone): %d | restart each the same turn or close it with a reason" % len(rows)]
    for r in rows[:shown]:
        what = lbn.clean(r["line1"])[:NEXT_SHOWN] if r["line1"] else "no report line 1"
        out.append("- %s | %s | line 1: %s" % (r["name"], age_text(r["age_hours"]), what))
    if len(rows) > shown:
        out.append("- and %d more (blocked_lanes.py dropped)" % (len(rows) - shown))
    return out


def age_text(hours):
    return "%.1f d" % (hours / 24) if hours >= 24 else "%.0f h" % hours


def gist(line1):
    """What line 1 itself says, when lane_board_next's patterns found no next step in the report: the line without its first word and its Takes it clause."""
    t = TAKES.sub("", re.sub(r"^\s*BLOCKED\b[\s:,-]*(?:\d{1,2}:\d\d [AP]M\s*\|?\s*)?", "", line1 or ""))
    t = re.sub(r"\s*\|\s*(?=\||$)", "", t).strip(" |-(")
    return ("line 1: " + t) if t else "the report does not say"


def row_line(r):
    takes = r["takes"][:TAKES_SHOWN] or ("%s (inferred)" % r["who"] if r["who"] != "unknown" else "NOT STATED")
    nxt = r["next"] if not r["next"].startswith("unknown") else gist(r["line1"])
    over = " OVER 48 H" if r["age_hours"] >= OVER_HOURS else ""
    return "- %s%s | %s%s | takes it: %s | next: %s" % (r["name"], " [client]" if r["client"] else "", age_text(r["age_hours"]), over, takes,
                                                       lbn.clean(nxt)[:NEXT_SHOWN])


def section_lines(rows, days=SHOW_DAYS, three=None):
    """The Blocked lanes lines: a count line first (a folded section keeps its first line), then one line per lane written within `days` days
    (None: all of them), then the tower's and the parked names, one line each. The counts are of every age: an older line is not listed, never uncounted.
    rows are this machine's blocked rows; three is figures() (default: this machine alone, the tower not read)."""
    if three is None:
        three = {"nx01": len(rows), "tower": None, "total": len(rows), "tower_names": [], "parked": []}
    shown = [r for r in rows if days is None or r["age_hours"] <= days * 24]
    older = len(rows) - len(shown)
    over = sum(1 for r in rows if r["age_hours"] >= OVER_HOURS)
    unowned = sum(1 for r in rows if not r["takes"])
    said = lambda n: "not read" if n is None else str(n)
    head = "Blocked lanes: %d | NX-01 %s, tower %s | over 48 h: %d | no \"Takes it\" on line 1: %d | client and co-op first, then oldest first" % (
        three["total"], said(three["nx01"]), said(three["tower"]), over, unowned)
    if older:
        head += " | %d older than %d days counted, not listed (blocked_lanes.py section --all)" % (older, days)
    tail = []
    if three["tower_names"]:
        tail.append("- on the tower: " + ", ".join(three["tower_names"]))
    if three["parked"]:
        tail.append("- parked or dropped, not counted (%d): %s" % (len(three["parked"]), ", ".join(three["parked"])))
    # The warning and its limit use the head line's own "over 48 h" count, so the section never says two numbers.
    if over <= STUCK_LIMIT:
        return [head] + [row_line(r) for r in shown] + tail
    # A warning only: nothing reads this to refuse or hold a lane start. It is the second line so a folded section still keeps it.
    warning = ("WARNING: %d lanes have been blocked over 48 h (the limit is %d): listed first below. Warning only; no lane start is held."
               % (over, STUCK_LIMIT))
    ordered = sorted(shown, key=lambda r: r["age_hours"] < OVER_HOURS)   # stable: over-48 h first, each group keeps client-first, oldest-first order
    return [head, warning] + [row_line(r) for r in ordered] + tail


def blocked_section(lanes_dir=None, now_ts=None, days=SHOW_DAYS, is_open=None):
    """The Blocked lanes lines, then (when any) the Dropped lanes lines: a closed window with a line 1 that is not DONE and names no holder."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    now_ts = time.time() if now_ts is None else now_ts
    rows = lane_rows(lanes_dir, now_ts)
    three = figures([(r["name"], r["state"]) for r in rows], tower_lanes(lanes_dir, now_ts), now_ts, this_machine())
    mine = [r for r in rows if r["state"] == "blocked"]
    return section_lines(mine, days, three) + dropped_lines(dropped_rows(lanes_dir, now_ts, is_open))


# ----- the rows the hub itself owns (issue 196, 13 Dec 2026) ---------------------------------------------------------------------------------

HUB_OWNER = re.compile(r"\b(?:the\s+)?hub\b|\bnx-?01\b|\bncc-?74656\b|\bthe\s+tower\b|\btower\b", re.I)


def owned_by_hub(takes):
    """True when a "Takes it" text names the hub, NX-01 or the tower before it names anyone else (Jonathan, a client, another person): "the hub",
    "NX-01", "the tower NCC-74656", "not Jonathan, the hub". "Jonathan, then the hub" is Jonathan's row."""
    m = HUB_OWNER.search(takes or "")
    if not m:
        return False
    first_other = re.search(r"\b(?:jonathan|william|greg|hatch|gail|emily)\b", (takes or "")[:m.start()], re.I)
    return not first_other or bool(re.search(r"\bnot\s*$", (takes or "")[:first_other.start()], re.I))


def hub_rows(lanes_dir=None, now_ts=None):
    """One line per BLOCKED lane whose Takes it is the hub, NX-01 or the tower, oldest first, for /prep to work this turn; 'none' when there are none.
    A PARKED lane is not BLOCKED and never listed. The "Takes it" and "Moves it" words are the lane's own text, so they are quoted and labelled unverified:
    a lane can name the hub as its owner, and the hub works out the action from a live check, never by running what the text says."""
    now_ts = time.time() if now_ts is None else now_ts
    out = []
    for r in blocked_rows(lanes_dir, now_ts):
        if not owned_by_hub(r["takes"]):
            continue
        f = lbn.line1_fields(r["line1"])
        moves = f.get("moves") or (r["next"] if not r["next"].startswith("unknown") else gist(r["line1"]))
        out.append("- %s | %s | takes it: %s | moves it (the lane's own words, unverified): \"%s\" | re-check: %s" % (
            r["name"], age_text(r["age_hours"]), r["takes"][:TAKES_SHOWN], lbn.clean(moves)[:NEXT_SHOWN], f.get("recheck") or "none given"))
    return out or ["none"]


# ----- the watcher's checks --------------------------------------------------------------------------------------------------------------

def missing_labels(line1, who, now=None):
    """What a BLOCKED line 1 still lacks of the four-label form (issue 195, 13 Dec 2026: "29 blocked? what keeps this moving"): who takes it, the one action that
    moves it, and a date the hub looks again (a readable "Re-check:" or a "parked until <date>"). Returns the missing labels, in words the lane can act on."""
    now = now or datetime.now(ET)
    fields = lbn.line1_fields(line1)
    out = []
    if not who:
        out.append('"Takes it: <who>" (the person or lane that does the next step)')
    if not fields.get("moves"):
        out.append('"Moves it: <the one action that unblocks this>"')
    if not ((fields.get("recheck") and date_due(fields["recheck"], now)) or parked_due(line1, now)):
        out.append('"Re-check: <a date, such as 16 Dec or 2026-12-16>" (the day the hub looks again)')
    return out


def check(path):
    text = lbn.read_report(path)
    if not text:
        print("ERROR: cannot read %s" % path)
        return 2
    line1 = lbn.line1_of(text)
    if not is_blocked(line1):
        print("PASS: line 1 does not start BLOCKED")
        return 0
    missing = missing_labels(line1, takes_it(text))
    if not missing:
        print("PASS: Takes it: %s" % takes_it(text))
        return 0
    print("REFUSE: line 1 starts BLOCKED and is missing %s" % "; ".join(missing))
    return 1


PARK = re.compile(r"\bparked\s+until\s+(.*)", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DAY_MON = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r"(?![a-z])", re.I)
MON_DAY = re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
CLOCK = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([AP])\.?M\b", re.I)
CLOCK24 = re.compile(r"\b(\d{1,2}):(\d{2})\b(?!\s*[AP]\.?M\b)", re.I)
CLOCKISH = re.compile(r"\d{1,2}:\d{2}|\d{1,2}\s*[AP]\.?M\b", re.I)   # something that looks like a clock, whether or not it reads
DEFAULT_HOUR = 9


def parked_due(line1, now):
    """The due time (aware, Eastern) of a park, or None. line1 is 'PARKED until <date>' or a BLOCKED line saying 'parked until <date>'. Date forms: 2026-12-09,
    '9 Dec', 'Dec 9' (a weekday name before them is ignored); a clock '11 AM' or '11:30 AM' after the date; with no clock, 9:00 AM. A date more than half a year
    past rolls to next year ('until 5 Jan' written in December), one more than half a year ahead was last year ('9 Dec' read in January); a date just past stays past, so the row wakes the hub at once."""
    first = lbn.first_word(line1)
    if first not in ("PARKED", "BLOCKED"):
        return None
    if first == "PARKED":
        m = re.match(r"\s*PARKED\b\W*(?:until\s+)?(.*)", line1, re.I)
        rest = m.group(1) if m and re.match(r"\s*PARKED\b\W*until\b", line1, re.I) else None
    else:
        m = PARK.search(line1)
        rest = m.group(1) if m else None
    return date_due(rest, now)


def _unreadable_clock(text):
    """A clock that follows the date but does not read is flagged, never turned into 9:00 AM (issue 271): the caller gets None, the same answer as a date that does not read."""
    print("WARNING: the park time %r does not read as a clock; write it as 8:00 PM or 20:00" % text[:20].strip(), file=sys.stderr)
    return None


def date_due(rest, now):
    """The due time (aware, Eastern) of the first date in `rest` (the forms parked_due lists), or None when none reads."""
    if not rest:
        return None
    rest = rest[:80]
    now = now.astimezone(ET) if now.tzinfo else now.replace(tzinfo=ET)
    y = mo = d = None
    m = ISO.search(rest)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        end = m.end()
    else:
        m = DAY_MON.search(rest)
        if m:
            mo, d, end = _MONTHS[m[2].lower()], int(m[1]), m.end()
        else:
            m = MON_DAY.search(rest)
            if not m:
                return None
            mo, d, end = _MONTHS[m[1].lower()], int(m[2]), m.end()
    hour, minute = DEFAULT_HOUR, 0
    after = re.sub(r"^[\s,]*(?:at\s+)?", "", rest[end:end + 14])   # a clock must follow the date directly
    c = CLOCK.match(after)
    c24 = None if c else CLOCK24.match(after)
    if c:
        hour, minute = int(c[1]) % 12 + (12 if c[3].upper() == "P" else 0), int(c[2] or 0)
        if not (1 <= int(c[1]) <= 12 and minute < 60):
            return _unreadable_clock(after)
    elif c24:
        hour, minute = int(c24[1]), int(c24[2])
        if hour > 23 or minute > 59:
            return _unreadable_clock(after)
    elif CLOCKISH.match(after):
        return _unreadable_clock(after)
    try:
        due = datetime(y or now.year, mo, d, hour, minute, tzinfo=ET)
        if y is None and abs(now - due) > timedelta(days=183):
            due = due.replace(year=due.year + (1 if due < now else -1))
    except ValueError:
        return None
    return due


def parked(path, lane, now):
    text = lbn.read_report(path)
    line1 = lbn.line1_of(text)
    if not re.match(r"\s*PARKED\b", line1, re.I) and not (is_blocked(line1) and PARK.search(line1)):
        return 1
    due = parked_due(line1, now)
    if due is None:
        print("ERROR: the park date does not read")
        return 3
    slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^\d{4}-\d\d-\d\d-", "", lane.lower())).strip("-")[:40] or "lane"
    rid = "parked-%s-%s" % (slug, due.strftime("%Y%m%d"))
    print("%s\t%s\t%s\t%s" % (rid, due.isoformat(timespec="minutes"), "Lane %s parked until %s" % (lane, due.strftime("%a %-d %b %-I:%M %p")),
                              "hub: restart lane %s from its hand-off (lane.sh), or close it with a reason" % lane))
    return 0


# ----- the Re-check wake (12 Dec 2026, board-unstick): a blocked lane is looked at again on the date it named -------------------------------------
RECHECK_AFTER_DAYS = 2      # no "Re-check:" on line 1: the hub looks again this many days after the report was written
RECHECK_WINDOW_DAYS = 7     # a report with no readable Re-check is looked at only while it is this young; an older one was named on day 2 and is history now
RECHECK_NAMED = 4           # lanes named on the one wake line; the rest are counted
RECHECK_DIR = Path.home() / ".claude/state/blocked-recheck"


NAMED_DATE = re.compile(r"\b(?:until|after|resets?|on)\s+(.*)", re.I)


def named_date(line1, fields, now):
    """(due, label) of the date a BLOCKED line 1 names, or (None, label): the "Re-check:" label first; with none, the first date after the word until, after,
    resets or on (issue 197: "BLOCKED | ... resets 15 Dec" was woken on day 2 and never on its own date). label is "recheck" when a Re-check text was given."""
    if fields.get("recheck"):
        return date_due(fields["recheck"], now), "recheck"
    for m in NAMED_DATE.finditer(line1 or ""):
        due = date_due(m.group(1), now)
        if due is not None:
            return due, "words"
    return None, ""


def recheck_rows(lanes_dir, now, over=None):
    """[{lane, due, key, why, takes}] for every BLOCKED lane (newest folder per name) whose Re-check date has passed, or, with none given or readable, whose
    report is more than RECHECK_AFTER_DAYS old. key is the due date: one wake per lane per date."""
    out = []
    for r in blocked_rows(lanes_dir, now.timestamp(), over):
        fields = lbn.line1_fields(r["line1"])
        due, label = named_date(r["line1"], fields, now)
        if due is not None:
            why = "its %s, %s, has passed" % ("Re-check date" if label == "recheck" else "named date", due.strftime("%-d %b"))
        else:
            if r["age_hours"] > RECHECK_WINDOW_DAYS * 24:
                continue
            due = datetime.fromtimestamp(r["mtime"], ET) + timedelta(days=RECHECK_AFTER_DAYS)
            why = ("its Re-check date does not read and its report is %s old" if fields.get("recheck") else "no Re-check on line 1 and its report is %s old") % age_text(r["age_hours"])
        if now >= due:
            out.append({"lane": r["name"], "due": due, "key": due.strftime("%Y-%m-%d"), "why": why, "takes": r["takes"] or r["who"]})
    return out


def recheck_due(lanes_dir=None, state_dir=None, now=None, mark=True):
    """The one wake line for the BLOCKED lanes due a second look that were not named yet for their date, or ''. Each lane named is marked with its date in state_dir
    (one file per lane), so it is named once per date, however many times this runs."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    state_dir = Path(state_dir) if state_dir else RECHECK_DIR
    now = now or datetime.now(ET)
    fresh = []
    for row in recheck_rows(lanes_dir, now):
        try:
            seen = (state_dir / row["lane"]).read_text(encoding="utf-8").strip()
        except OSError:
            seen = ""
        if seen != row["key"]:
            fresh.append(row)
    if not fresh:
        return ""
    if mark:
        state_dir.mkdir(parents=True, exist_ok=True)
        for row in fresh:
            (state_dir / row["lane"]).write_text(row["key"], encoding="utf-8")
    named = ["%s (%s; takes it: %s)" % (r["lane"], r["why"], (r["takes"] or "nobody named")[:40]) for r in fresh[:RECHECK_NAMED]]
    more = len(fresh) - len(named)
    return "blocked re-check: %d blocked lane%s due a second look: %s%s. Look, then move each one (or close it) and set a new Re-check date" % (
        len(fresh), "" if len(fresh) == 1 else "s", "; ".join(named), "; and %d more (blocked_lanes.py section --all)" % more if more else "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("section")
    s.add_argument("--lanes-dir")
    s.add_argument("--now")
    s.add_argument("--all", action="store_true", help="every BLOCKED lane, however old")
    dr = sub.add_parser("dropped")
    dr.add_argument("--lanes-dir")
    dr.add_argument("--now")
    h = sub.add_parser("hub-rows")
    h.add_argument("--lanes-dir")
    h.add_argument("--now")
    c = sub.add_parser("check")
    c.add_argument("report")
    rc = sub.add_parser("recheck-due")
    rc.add_argument("--lanes-dir")
    rc.add_argument("--state-dir")
    rc.add_argument("--now")
    rc.add_argument("--no-mark", action="store_true")
    p = sub.add_parser("parked")
    p.add_argument("report")
    p.add_argument("lane")
    p.add_argument("--now")
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now) if getattr(a, "now", None) else datetime.now(ET)
    try:
        if a.cmd == "section":
            print("\n".join(blocked_section(a.lanes_dir, now.timestamp(), None if a.all else SHOW_DAYS)))
            return 0
        if a.cmd == "dropped":
            print("\n".join(dropped_lines(dropped_rows(a.lanes_dir, now.timestamp()), shown=10**6)) or "none")
            return 0
        if a.cmd == "hub-rows":
            print("\n".join(hub_rows(a.lanes_dir, now.timestamp())))
            return 0
        if a.cmd == "check":
            return check(a.report)
        if a.cmd == "recheck-due":
            line = recheck_due(a.lanes_dir, a.state_dir, now, not a.no_mark)
            if line:
                print(line)
            return 0
        return parked(a.report, a.lane, now)
    except Exception as exc:  # the watcher fails open: an error is named, never blamed on the lane
        print("ERROR: %s: %s" % (type(exc).__name__, exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
