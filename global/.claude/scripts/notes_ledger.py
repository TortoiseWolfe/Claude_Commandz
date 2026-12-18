#!/usr/bin/env python3
"""The hub board's ledger: a state word for every open item, a stale view, work orders and an at-risk check. No model, no network
unless a line names a GitHub pull request or commit (and then only `gh`, with --no-net to turn that off).

  notes_ledger.py counts [--stale-days 10]           lines by owner, state and age, characters and a token estimate; never prints line text
  notes_ledger.py stale  [--stale-days 10]          the open items older than that with no change since (the default `open` read hides them)
  notes_ledger.py ledger [--owner P] [--state S,S] [--write FILE]  one line per fresh open item: id, state, due, evidence
  notes_ledger.py order  [--match S] [--owner P] [--state S,S] [--include-stale] [--limit N]
                                                     ONE block per open item: state, the decision already made, the deadline, the evidence
  notes_ledger.py risk                               one escalation line per at-risk item (empty output = nothing at risk)
  notes_ledger.py expire [--days 7] [--job-days N] [--close] [--show-done] [--close-done] [--close-id ID --reason WHY]
                                                      routine machine lines (ScoutJob check-ins, new-job-mail lines, recovery and wake notes) with no
                                                      person's words, client, money or dated event in them, older than N days and not marked "[keep]".
                                                      A dry run counts them by kind; --close ticks them "[x]" and appends " (expired YYYY-MM-DD)".
                                                      Every other open line stays; the dry run lists those older than 30 days, and --close-id ticks one
                                                      of them with " (closed YYYY-MM-DD: WHY)". Never deletes text; --close and --close-id take hub-inbox.lock.
                                                      --close-done (issue 29, 4 Dec 2026) also ticks the open lines this script already calls DONE from
                                                      checked facts (a lane whose report line 1 starts DONE or QUEUE EMPTY, a named pull request that
                                                      merged, a "done" note), appending " (closed YYYY-MM-DD: done, <the evidence>)"; a "[keep]" line stays.
                                                      --job-days N (issue 19; env HUB_JOB_EXPIRE_DAYS; 0 = off, the default): any other open "Job:" line
                                                      untouched for more than N days also expires, unless it is marked "[keep]", names a person, a client,
                                                      money or a dated event (the words the routine lines are also held by), or shows live work (a deadline,
                                                      a date, a pull request or issue number, a wait or park, a lane, an owner, money words), in the line or
                                                      in its notes. The dry run is the page that lists what would close, counted as "old Job line".
  notes_ledger.py job-mail-sweep [--dry-run] [--mail-index PATH]
                                                      checks each open "Job: N new job mail in ..." line against the mail index and ticks lines
                                                      whose message IDs are all marked handled. --dry-run prints counts only (lines open, lines
                                                      would be ticked). --mail-index overrides the mail_index.py path (default from MAIL_INDEX_PY
                                                      env or ~/repos/hub/scripts/mail_index.py).

Common flags: --inbox F  --lanes-dir D  --now "YYYY-MM-DD HH:MM" (tests)  --no-net

A state is set by this script from facts it can check, never by a note and never by a model. Unknown stays QUEUED.
  QUEUED    the default; the only state a note can create. A line that says "being built" changes nothing.
  STARTED   a lane folder exists for it, or a pull request / commit it names exists on GitHub.
  BLOCKED   that lane's report.md line 1 says BLOCKED or STEP-FOR-JONATHAN.
  DONE      that lane's report.md line 1 starts DONE or QUEUE EMPTY, a named pull request merged, or the item has a "done" note.
            (The line stays on the board until someone ticks it; the ledger says "close it".)
  AT-RISK   still QUEUED with a deadline (due: ...) that has passed, or is closer than the margin.
How an item names its evidence (all of it is looked up, none of it is believed):
  lane <name>  /  lane: <name>  /  the dated lane folder name   -> ~/.claude/state/lanes/<date>-<name>/ and its report.md line 1
  owner/repo#123  or  https://github.com/owner/repo/pull/123      -> gh pr view
  owner/repo@<commit>                                              -> gh api, the commit exists
A deadline is "due: 2026-11-07 1:00 PM", "due: 2026-11-07 13:00", "due: 1 PM" (the day the line was queued) or "due: 2026-11-08"
(a date alone means 5:00 PM that day). The margin is SHORT_MARGIN_H hours before a deadline that was set under a day ahead, LONG_MARGIN_H
hours before any other.

The board is read, never written (the `ledger --write` file is a separate snapshot), with one exception: `expire --close` and `expire --close-id` tick lines. Nothing here moves or deletes a line.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from hub_inbox_archive import split_blocks  # noqa: E402
from report_line import FINISHED  # noqa: E402  (the one list of the states that say a lane is finished)

HOME = Path(os.environ.get("HOME", str(Path.home())))
STALE_DAYS = 10
EVIDENCE_OLD_H = 24
# The design proposed 3 hours. Jonathan's own example (queued, due 1 PM, checked at 9 AM) has to flag at 9 AM, and 3 hours would flag it at
# 10 AM, three hours before an ear-check that needs the morning, so the short margin is 4. The hub can change the number here.
SHORT_MARGIN_H = 4
LONG_MARGIN_H = 24
OWNERS = ["Waiting on Hatch", "Waiting on tower", "Waiting on NX-01", "Waiting on NCC-74656", "Waiting on William", "Waiting on Greg", "Job", "Client mail", "Client alert",
          "Client talk", "Question", "Hub"]

HEAD = re.compile(r"^- \[(?P<box>[ x])\] (?P<day>\d{4}-\d\d-\d\d)(?: (?P<hm>\d\d:\d\d))?(?: \| (?P<rest>.*))?$")
NOTE_DATE = re.compile(r"\d{4}-\d\d-\d\d")
LANE_REF = re.compile(r"\blane[ :=]+(?P<n>[a-z0-9][a-z0-9_-]{2,})", re.I)
LANE_DIR_REF = re.compile(r"\b(?P<n>\d{4}-\d\d-\d\d-[a-z0-9][a-z0-9_-]+)\b")
PR_REF = re.compile(r"(?:\b(?P<r1>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<n1>\d+)\b|github\.com/(?P<r2>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(?P<n2>\d+))")
COMMIT_REF = re.compile(r"\b(?P<r>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@(?P<sha>[0-9a-f]{7,40})\b")
DUE = re.compile(r"\bdue:?\s+(?:(?P<d>\d{4}-\d\d-\d\d)(?:[ T]+|\b))?(?:(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?P<ap>[ap]\.?m\.?)?)?", re.I)


class Item:
    def __init__(self, block):
        self.block = block
        self.head = block[0].rstrip("\n")
        m = HEAD.match(self.head)
        self.ok = bool(m)
        self.open = bool(m) and m.group("box") == " "
        self.created = None
        self.owner = "other"
        self.text = self.head
        if m:
            hm = m.group("hm") or "00:00"
            try:
                self.created = datetime.strptime(m.group("day") + " " + hm, "%Y-%m-%d %H:%M")
            except ValueError:
                self.created = None
            self.text = m.group("rest") or ""
            for o in OWNERS:
                if self.text.startswith(o + ":"):
                    self.owner = o
                    break
        self.notes = [ln.rstrip("\n") for ln in block[1:]]
        self.id = hashlib.sha1(self.head.encode("utf-8", "replace")).hexdigest()[:8]

    def full_text(self):
        return " ".join([self.text] + [n.strip() for n in self.notes])

    def last_touch(self):
        """The latest date on the head or on the first 30 characters of a note; None when the head has no readable date."""
        if self.created is None:
            return None
        best = self.created.date()
        for n in self.notes:
            d = NOTE_DATE.search(n[:30])
            if d:
                try:
                    v = datetime.strptime(d.group(0), "%Y-%m-%d").date()
                except ValueError:
                    continue
                best = max(best, v)
        return best

    def is_stale(self, today, days):
        t = self.last_touch()
        return t is not None and (today - t).days > days

    def done_note(self):
        # "  - done ...", "  - 2026-11-06 done: ..." or "  - 2026-11-06 10:00 done ..." (an optional date and time before the word)
        return any(re.match(r"\s+-\s*(?:\d{4}-\d\d-\d\d(?:\s+\d\d:\d\d)?\s+)?done\b", n, re.I) for n in self.notes)

    def decision(self):
        for n in self.notes:
            m = re.match(r"\s+-\s*(?:\d{4}-\d\d-\d\d[ \d:]*:?\s*)?decision:?\s*(.+)", n, re.I)
            if m:
                return m.group(1).strip()
        return None


def read_items(path):
    p = Path(os.path.realpath(path))
    if not p.exists():
        return []
    lines = p.read_text(errors="replace").splitlines(keepends=True)
    _, blocks = split_blocks(lines)
    return [it for it in (Item(b) for b in blocks) if it.ok and it.open]


# ---- evidence -------------------------------------------------------------------------------------------------------------------

def lane_folders(lanes_dir):
    try:
        return sorted(p for p in Path(lanes_dir).iterdir() if p.is_dir())
    except OSError:
        return []


def find_lane(item, folders):
    """-> the lane folder this item names, or None. The newest folder wins when a name was reused on several days."""
    text = item.full_text()
    names = set()
    for m in LANE_REF.finditer(text):
        names.add(m.group("n").lower())
    wanted = []
    for f in folders:
        base = f.name.lower()
        short = re.sub(r"^\d{4}-\d\d-\d\d-", "", base)
        if short in names or base in names:
            wanted.append(f)
    for m in LANE_DIR_REF.finditer(text):
        for f in folders:
            if f.name.lower() == m.group("n").lower() and f not in wanted:
                wanted.append(f)
    return sorted(wanted, key=lambda f: f.name)[-1] if wanted else None


def report_line1(folder):
    rp = folder / "report.md"
    try:
        for ln in rp.read_text(errors="replace").splitlines():
            if ln.strip():
                return ln.strip(), rp.stat().st_mtime
    except OSError:
        pass
    return None, None


def lane_state(line1):
    if line1 is None:
        return "STARTED", "lane folder exists, no report yet"
    up = line1.upper().lstrip("# *`")
    if up.startswith(FINISHED):
        return "DONE", "report line 1: " + line1[:60]
    if up.startswith("BLOCKED") or up.startswith("STEP-FOR-JONATHAN"):
        return "BLOCKED", "report line 1: " + line1[:60]
    return "STARTED", "report line 1: " + line1[:60]


def gh_resolver(kind, repo, ref):
    """-> 'merged' | 'open' | 'closed' | 'exists' | None. Any failure is None (the item stays QUEUED)."""
    try:
        if kind == "pr":
            r = subprocess.run(["gh", "pr", "view", ref, "-R", repo, "--json", "state"], capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                return None
            return {"MERGED": "merged", "OPEN": "open", "CLOSED": "closed"}.get(json.loads(r.stdout).get("state"))
        r = subprocess.run(["gh", "api", "repos/%s/commits/%s" % (repo, ref), "--jq", ".sha"], capture_output=True, text=True, timeout=15)
        return "exists" if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WD = r"(?:(?P<wd>mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
_MON = r"(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?![a-z])\.?"
_TIME = r"(?:,?\s+(?:at\s+|by\s+)?(?:(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*)?(?P<ap>[ap]\.?m\.?)(?![a-z]))?"
# "due Sat 7 Nov 6 PM ET", "due Thu 5 Nov AM", "due Nov 7, 6:30 pm": the free-text form the tower's lines use (no separate deadline field).
DUE_WORDS = [
    re.compile(r"\bdue:?\s+" + _WD + r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r"(?:,?\s+(?P<y>\d{4}))?" + _TIME, re.I),
    re.compile(r"\bdue:?\s+" + _WD + _MON + r"\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?(?!\d)(?:,?\s+(?P<y>\d{4}))?" + _TIME, re.I),
]


def parse_due_words(item):
    """-> a datetime or None for a written-out date. A bare AM means noon, a bare PM or no time means 5:00 PM (the numeric form's own
    default), the zone letters are ignored because both machines keep Eastern time, and a weekday that does not match its date means no
    deadline (a wrong deadline is worse than none)."""
    if item.created is None:
        return None
    for rx in DUE_WORDS:
        for m in rx.finditer(item.full_text()):
            mon = MONTHS.index(m.group("mon").lower()[:3]) + 1
            year = int(m.group("y")) if m.group("y") else item.created.year
            try:
                day = datetime(year, mon, int(m.group("day")))
                if not m.group("y") and day < item.created - timedelta(days=60):
                    day = day.replace(year=year + 1)
            except ValueError:
                continue
            if m.group("wd") and WEEKDAYS[day.weekday()] != m.group("wd").lower()[:3]:
                continue
            h, mi, ap = m.group("h"), m.group("m"), m.group("ap")
            if ap is None:
                hour, minute = 17, 0
            elif h is None:
                hour, minute = (12, 0) if ap[0].lower() == "a" else (17, 0)
            else:
                hour, minute = int(h), int(mi or 0)
                if hour > 12 or hour < 1 or minute > 59:
                    continue
                hour = hour % 12 + (12 if ap[0].lower() == "p" else 0)
            return day.replace(hour=hour, minute=minute)
    return None


def parse_due(item):
    """-> a datetime or None. The first numeric "due" in the line and its notes; when that gives none, a written-out date."""
    return parse_due_numeric(item) or parse_due_words(item)


def parse_due_numeric(item):
    m = DUE.search(item.full_text())
    if not m:
        return None
    d, h, mi, ap = m.group("d"), m.group("h"), m.group("m"), m.group("ap")
    if d is None and h is None:
        return None
    try:
        day = datetime.strptime(d, "%Y-%m-%d").date() if d else (item.created.date() if item.created else None)
    except ValueError:
        return None
    if day is None:
        return None
    if h is None:
        return datetime(day.year, day.month, day.day, 17, 0)
    hour, minute = int(h), int(mi or 0)
    if ap:
        hour = hour % 12 + (12 if ap[0].lower() == "p" else 0)
    elif mi is None:
        # A bare number is not a time ("due 3 things", "due 2026-11-08 12 items"): a date alone keeps its 5:00 PM, no date means no deadline.
        return datetime(day.year, day.month, day.day, 17, 0) if d else None
    if hour > 23 or minute > 59:
        return None
    return datetime(day.year, day.month, day.day, hour, minute)


def evaluate(item, now, folders, resolver, net=True):
    """-> dict(state, evidence, age_h, due). Facts only; nothing here reads what a note claims."""
    state, evidence, mtime = "QUEUED", "no lane, pull request or commit found for it", None
    if item.done_note():
        state, evidence = "DONE", "the item has a done note"
    else:
        lane = find_lane(item, folders)
        if lane is not None:
            line1, mtime = report_line1(lane)
            state, why = lane_state(line1)
            evidence = "lane %s: %s" % (lane.name, why)
            if mtime is None:
                try:
                    mtime = lane.stat().st_mtime
                except OSError:
                    mtime = None
        elif net:
            text = item.full_text()
            for m in PR_REF.finditer(text):
                repo, num = m.group("r1") or m.group("r2"), m.group("n1") or m.group("n2")
                got = resolver("pr", repo, num)
                if got == "merged":
                    state, evidence = "DONE", "%s#%s merged" % (repo, num)
                    break
                if got == "open":
                    state, evidence = "STARTED", "%s#%s is open" % (repo, num)
            if state == "QUEUED":
                for m in COMMIT_REF.finditer(text):
                    if resolver("commit", m.group("r"), m.group("sha")):
                        state, evidence = "STARTED", "commit %s@%s exists" % (m.group("r"), m.group("sha")[:7])
                        break
    age_h = None
    if mtime is not None:
        age_h = max(0, int((now.timestamp() - mtime) // 3600))
        if age_h >= EVIDENCE_OLD_H:
            evidence += " (evidence %d h old)" % age_h
    due = parse_due(item)
    if state == "QUEUED" and due is not None:
        short = item.created is not None and (due - item.created) < timedelta(days=1)
        margin = timedelta(hours=SHORT_MARGIN_H if short else LONG_MARGIN_H)
        if due - now <= margin:
            state = "AT-RISK"
            evidence = "still queued, " + evidence
    return {"state": state, "evidence": evidence, "age_h": age_h, "due": due}


# ---- output ---------------------------------------------------------------------------------------------------------------------

def t12(dt):
    return dt.strftime("%a %-d %b %-I:%M %p")


def left(due, now):
    secs = int((due - now).total_seconds())
    if secs <= 0:
        return "overdue by %s" % hours_words(-secs)
    return "%s left" % hours_words(secs)


def hours_words(secs):
    h = secs // 3600
    if h >= 48:
        return "%d days" % (h // 24)
    if h >= 1:
        return "%d h" % h
    return "%d min" % max(1, secs // 60)


def short(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def context(a):
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M") if a.now else datetime.now().replace(second=0, microsecond=0)
    items = read_items(a.inbox)
    seen = {i.id for i in items}
    for extra in getattr(a, "extra_inbox", None) or []:  # a second list file (the tower's peer-inbox.md); a repeated line counts once
        for i in read_items(extra):
            if i.id not in seen:
                seen.add(i.id)
                items.append(i)
    folders = lane_folders(a.lanes_dir)
    return now, items, folders


def fresh(items, now, days):
    return [i for i in items if not i.is_stale(now.date(), days)]


def cmd_counts(a):
    now, items, folders = context(a)
    chars = sum(len("".join(i.block)) for i in items)
    stale = [i for i in items if i.is_stale(now.date(), a.stale_days)]
    fresh_items = [i for i in items if i not in stale]
    print("open items: %d (%d characters, about %d tokens if read whole)" % (len(items), chars, chars // 4))
    sc = sum(len("".join(i.block)) for i in stale)
    print("  fresh: %d (%d characters, about %d tokens)" % (len(fresh_items), chars - sc, (chars - sc) // 4))
    print("  stale (older than %d days, no change since): %d (%d characters, about %d tokens)" % (a.stale_days, len(stale), sc, sc // 4))
    by = {}
    for i in items:
        by[i.owner] = by.get(i.owner, 0) + 1
    print("by owner: " + ", ".join("%s %d" % (k, v) for k, v in sorted(by.items(), key=lambda kv: -kv[1])))
    st = {}
    for i in items:
        e = evaluate(i, now, folders, gh_resolver, net=not a.no_net)
        st[e["state"]] = st.get(e["state"], 0) + 1
    print("by state: " + ", ".join("%s %d" % (k, v) for k, v in sorted(st.items())))
    buckets = [("0-7 days", 0, 7), ("8-14 days", 8, 14), ("15-30 days", 15, 30), ("31+ days", 31, 10 ** 6)]
    ages = {b[0]: 0 for b in buckets}
    undated = 0
    for i in items:
        t = i.last_touch()
        if t is None:
            undated += 1
            continue
        d = (now.date() - t).days
        for name, lo, hi in buckets:
            if lo <= d <= hi:
                ages[name] += 1
    print("by days since last change: " + ", ".join("%s %d" % (k, v) for k, v in ages.items()) + (", undated %d" % undated if undated else ""))
    return 0


def cmd_stale(a):
    now, items, _ = context(a)
    n = 0
    for i in items:
        if i.is_stale(now.date(), a.stale_days):
            n += 1
            print("%s %s | untouched since %s | %s" % (i.id, i.created.strftime("%Y-%m-%d") if i.created else "?", i.last_touch(), short(i.text, 160)))
    if n == 0:
        print("no stale open items (older than %d days with no change)" % a.stale_days)
    return 0


# Routine machine lines: what a script writes with no person's words in it. An allowlist, so a new kind of line is kept until someone
# adds its shape here. Each is (label for the dry run, pattern for the text after the date).
ROUTINE_KINDS = [
    ("ScoutJob check-in", re.compile(r"^Job: ScoutJob check-in\b"), False),
    ("new job mail", re.compile(r"^Job: \d+ new job mail in\b"), False),
    # A recovery note says when the machine went down ("down since Sat 7 Nov 6:05 PM"): a date in the past, not a dated event to keep.
    ("Recovery on", re.compile(r"^Recovery on \S"), True),
    ("wake note", re.compile(r"^(?:Job: )?Wake(?:-up)? note\b", re.I), True),
]
# Anything that carries a person's words, a client, money or a dated event keeps a line open even when its shape is routine.
PROTECT = re.compile(
    r"Jonathan|\[MUSE>|\bMUSE\b|\bGail\b|\bGreg\b|\bWilliam\b|\bAngel\b|\bGloria\b|Harmonic Egg|\bco-?op\b|\bclient|Eduity|Chattanooga"
    r"|\$|\binvoice|\brefund|\bpay(?:ment|ments|ed|s)?\b|\bprice|\bbudget|\bdue:?\s|\bwindow\b", re.I)
DATED_EVENT = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\.? \d{1,2} [A-Z][a-z]{2}", re.I)
LIST_DAYS = 30
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_ORD = r"(?:st|nd|rd|th)?"
_FULL_MONTH = r"(?:January|February|March|April|June|July|August|September|Sept|October|November|December)"
_DAY = r"(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs?)?|Fri|Sat(?:ur)?|Sun)(?:day)?"
# Every shape that says a "Job:" line is live work, searched in the line AND in the notes under it (issue 19, blind re-reviews of 405). Each is (label, pattern).
# Anything not listed here and not marked [keep] still expires once it is old, so the list errs toward keeping. One test per label.
JOB_LIVE = [
    ("deadline", re.compile(r"deadline|\bdue\b|\bETA\b|\bASAP\b|\bEO[DW]\b|\bend of (?:the )?(?:day|week|month|year)\b", re.I)),
    ("date", re.compile(
        r"\b\d{4}-\d\d-\d\d\b"
        r"|\b" + _MONTH + r"\.? \d{1,2}" + _ORD + r"\b"            # Dec 31, Dec. 31, Dec 22nd
        r"|\b\d{1,2}" + _ORD + r" " + _MONTH + r"\b"              # 31 Dec, 22nd Dec
        r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"                      # 12/22, 12/22/2026
        r"|\b" + _FULL_MONTH + r"\b"                              # in December
        r"|\b" + _DAY + r"s?\b"                                   # by Friday
        r"|\b(?:today|tonight|tomorrow|yesterday|(?:next|this|last) (?:week|month|weekend|quarter|year))\b"
        r"|\b\d{1,2}(?::\d\d)?\s?[ap]m\b", re.I)),                # at 5pm, 9:30 am
    ("pull request or issue number", re.compile(r"#\d+|\b(?:PR|pull request|issue|ticket|card)s?\s*#?\d+|/(?:pull|issues)/\d+|\bcommit\s+[0-9a-f]{7,40}\b", re.I)),
    ("waiting", re.compile(
        r"\bwait(?:s|ed|ing)?\b|\bawait(?:s|ed|ing)?\b|\bpark(?:s|ed|ing)?\b|\bon hold\b|\bhold(?:s|ing)?\b|\bheld\b|\bblock(?:s|ed|ing|er|ers)?\b"
        r"|\bpending\b|\bpaused?\b|\bstuck\b|\bdefer(?:s|red|ring)?\b|\bsnooze[ds]?\b|\buntil\b|\bonce\b|\bdepends?\b|\bdependen\w+\b|\bfollow[- ]?ups?\b"
        r"|\bneeds? (?:an? |the |his |her |their )?(?:ok|approval|answer|reply|decision|review|yes|go-ahead|input)\b|\bin (?:progress|flight|review)\b", re.I)),
    # Money stays open (blind re-review 3 of 405): PROTECT holds only $, invoice, refund, pay, price and budget, so a purchase or a top-up had no hold of its own.
    ("money", re.compile(
        r"\bmoney\b|\bcosts?\b|\bbuy(?:s|ing)?\b|\bbought\b|\bpurchas\w*|\btop[- ]?ups?\b|\bcredits?\b|\bsubscri\w*|\bfees?\b|\bdollars?\b|\bspen[dt]\w*"
        r"|\brenew\w*|\bpaid\b|\bcharg(?:e|es|ed|ing)\b|\bbilling\b|\bbill(?:s|ed)?\b|\bbucks\b|\bcash\b|\bfund(?:s|ed|ing)?\b", re.I)),
    ("lane", re.compile(r"\blanes?\b", re.I)),
    ("owner", re.compile(r"\bown(?:er|ers|ed|s)?\b|\bassign(?:ed|ee|s)?\b|\bnx-\d+|\bncc-\d+|(?<!\w)@\w+", re.I)),
]
NOTE_STAMP = re.compile(r"^\s*[-*]?\s*\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d)?\s*[:|-]?\s*")


def live_work_label(item):
    """The label of the first live-work shape in an open Job line or in the notes under it, else None. A note's own leading date stamp
    ("- 2026-10-21 ...") is how a note is written, so it is cut off before the search: only the words after it count."""
    texts = [item.text] + [NOTE_STAMP.sub("", n) for n in item.notes]
    for label, rx in JOB_LIVE:
        if any(rx.search(t) for t in texts):
            return label
    return None


def env_days(name, default):
    """The whole number in the environment variable `name`, else `default` (a word or an empty value is ignored with a note on standard
    error, so one bad value does not stop every subcommand)."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        print("notes_ledger: %s=%r is not a whole number; using %s" % (name, raw, default), file=sys.stderr)
        return default


def hit_phrase(hits, days, job_days):
    """What the close and the dry run say they took: routine lines by their age, and old Job lines by theirs."""
    routine = sum(1 for i in hits if routine_kind(i) is not None)
    jobs = len(hits) - routine
    parts = []
    if routine or not jobs:
        parts.append("%d routine line(s) older than %d days" % (routine, days))
    if jobs:
        parts.append("%d old Job line(s) older than %d days" % (jobs, job_days))
    return " and ".join(parts)


def routine_kind(item):
    """The label of the routine shape an open line has, else None. A [keep] mark or protected words anywhere in the line or its
    notes (it is the whole block that is read) means None: such a line is not routine."""
    if not item.ok or not item.open:
        return None
    full = item.full_text()
    if "[keep]" in full or PROTECT.search(full):
        return None
    for label, rx, may_name_a_past_date in ROUTINE_KINDS:
        if rx.match(item.text):
            return None if DATED_EVENT.search(full) and not may_name_a_past_date else label
    return None


def age_days(item, now):
    t = item.last_touch()
    return None if t is None else (now.date() - t).days


def expirable(item, now, days):
    """A routine line nobody has touched for more than `days` days."""
    age = age_days(item, now)
    return routine_kind(item) is not None and age is not None and age > days


OLD_JOB_LABEL = "old Job line"


def old_job(item, now, job_days):
    """Issue 19: any other open "Job:" line (nobody ever closes one) that nobody has touched for more than `job_days` days. Off when
    job_days is 0 or less. Held back by the same marks as a routine line: "[keep]" anywhere in its block, a person's words, a client, money
    or a dated event, and also by anything that says the work is still live (the JOB_LIVE list: a deadline, a date, a pull request or issue
    number, a wait, park, hold or block, a lane, an owner), read in the line and in every note under it. A line the ledger already calls
    routine is not counted twice."""
    if job_days <= 0 or not item.ok or not item.open or not item.text.startswith("Job:"):
        return False
    full = item.full_text()
    if "[keep]" in full or PROTECT.search(full) or DATED_EVENT.search(full):
        return False
    if LANE_REF.search(full) or LANE_DIR_REF.search(full) or PR_REF.search(full) or COMMIT_REF.search(full):
        return False
    if live_work_label(item) is not None:
        return False
    age = age_days(item, now)
    return age is not None and age > job_days and routine_kind(item) is None


def lock_board(board_path):
    """Take hub-inbox.lock beside the board, the same lock the recorder and the archive take. -> the open file, or None when another
    writer still holds it after HUB_LOCK_WAIT seconds (default 60)."""
    wait = float(os.environ.get("HUB_LOCK_WAIT", 60))
    f = open(Path(board_path).with_name("hub-inbox.lock"), "a")
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(0.2)


def rewrite_board(p, pre, items, marks):
    """Write the board back with `marks` ({item: text to append}) ticked [x]; nothing is deleted. One temp file, one replace."""
    out = list(pre)
    for it in items:
        b = it.block
        if it in marks:
            head = b[0].rstrip("\r\n")
            end = b[0][len(head):]
            b = ["- [x] " + head[6:] + marks[it] + end] + b[1:]
        out.extend(b)
    tmp = p.with_name(p.name + ".expire.tmp")
    tmp.write_text("".join(out))
    os.replace(tmp, p)


def done_hits(a, now, items, routine):
    """-> [(item, evaluation)] of the open lines the ledger calls DONE from checked facts, minus [keep] lines and lines the routine
    expiry already takes. Asks GitHub only about a pull request a line names (--no-net turns that off)."""
    folders = lane_folders(a.lanes_dir)
    out = []
    for i in items:
        if not (i.ok and i.open) or i in routine or "[keep]" in i.full_text():
            continue
        e = evaluate(i, now, folders, gh_resolver, net=not a.no_net)
        if e["state"] == "DONE":
            out.append((i, e))
    return out


def cmd_expire(a):
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M") if a.now else datetime.now().replace(second=0, microsecond=0)
    today = now.strftime("%Y-%m-%d")
    p = Path(os.path.realpath(a.inbox))
    if not p.exists():
        print("no board at %s" % a.inbox)
        return 0
    if a.close_id is not None and not (a.reason or "").strip():
        print("--close-id needs --reason: say why the line is closed", file=sys.stderr)
        return 2
    held = None
    if a.close or a.close_id is not None:
        held = lock_board(p)
        if held is None:
            print("hub-inbox is locked by another writer", file=sys.stderr)
            return 1
    try:
        # Read after the lock is held, so a writer that finished just before sees its lines kept.
        lines = p.read_text(errors="replace").splitlines(keepends=True)
        pre, blocks = split_blocks(lines)
        items = [Item(b) for b in blocks]
        if a.close_id is not None:
            hit = [i for i in items if i.ok and i.open and i.id == a.close_id]
            if not hit:
                print("no open line with id %s" % a.close_id, file=sys.stderr)
                return 2
            reason = " ".join(a.reason.split())
            rewrite_board(p, pre, items, {hit[0]: " (closed %s: %s)" % (today, reason)})
            print("closed %s: %s" % (a.close_id, short(hit[0].text, 100)))
            return 0
        hits = [i for i in items if expirable(i, now, a.days) or old_job(i, now, a.job_days)]
        done = done_hits(a, now, items, hits) if (a.close_done or a.show_done) else []
        if a.close_done and not a.close:
            marks = {i: " (closed %s: done, %s)" % (today, e["evidence"]) for i, e in done}
            if marks:
                rewrite_board(p, pre, items, marks)
            print("closed %d line(s) the ledger calls DONE (closed %s)" % (len(marks), today))
            return 0
        if a.close:
            marks = {i: " (expired %s)" % today for i in hits}
            if a.close_done:
                marks.update({i: " (closed %s: done, %s)" % (today, e["evidence"]) for i, e in done})
            if marks:
                rewrite_board(p, pre, items, marks)
            print("closed %s (expired %s)" % (hit_phrase(hits, a.days, a.job_days), today))
            if a.close_done:
                print("closed %d line(s) the ledger calls DONE (closed %s)" % (len(done), today))
            return 0
        if hits:
            kinds = {}
            for i in hits:
                k = kinds.setdefault(routine_kind(i) or OLD_JOB_LABEL, [0, i.created])
                k[0] += 1
                k[1] = min(k[1], i.created)
            print("%s would expire (dry run, nothing changed; close them with: expire --close):" % hit_phrase(hits, a.days, a.job_days))
            for label, (n, oldest) in sorted(kinds.items()):
                print("  %d x %s, oldest %s" % (n, label, oldest.strftime("%Y-%m-%d")))
        else:
            print("no routine lines older than %d days" % a.days)
        if done:
            print("%d open line(s) the ledger already calls DONE would close with: expire --close-done" % len(done))
            for i, e in done:
                print("  %s | %s | %s" % (i.id, short(i.text, 100), e["evidence"]))
        doneset = {i for i, _ in done}
        waiting = [i for i in items if i.ok and i.open and i not in hits and i not in doneset and (age_days(i, now) or 0) > a.list_days]
        waiting.sort(key=lambda i: i.last_touch())
        print("%d open line(s) older than %d days that never close on their own (a person closes each: expire --close-id ID --reason \"why\"):"
              % (len(waiting), a.list_days))
        for i in waiting:
            print("%s | %s | %s" % (i.id, i.last_touch(), short(i.text, 150)))
        return 0
    finally:
        if held is not None:
            held.close()


def pick(items, a, now):
    out = items if a.include_stale else fresh(items, now, a.stale_days)
    if a.owner:
        out = [i for i in out if i.text.lower().startswith(a.owner.lower())]
    if getattr(a, "match", None):
        out = [i for i in out if a.match.lower() in i.full_text().lower()]
    return out


def judged(a):
    """-> (now, [(item, evaluation)]) for the items picked by the flags, narrowed by --state (a comma list of state words)."""
    now, items, folders = context(a)
    want = {w.strip().upper() for w in (a.state or "").split(",") if w.strip()}
    out = []
    for i in pick(items, a, now):
        e = evaluate(i, now, folders, gh_resolver, net=not a.no_net)
        if not want or e["state"] in want:
            out.append((i, e))
    return now, out


def cmd_ledger(a):
    now, judged_items = judged(a)
    rows = []
    for i, e in judged_items:
        due = "due %s (%s)" % (t12(e["due"]), left(e["due"], now)) if e["due"] else "no deadline"
        rows.append("%s %-8s %s | %s | %s | %s" % (i.id, e["state"], i.owner, short(i.text, 70), due, short(e["evidence"], 80)))
    text = "\n".join(rows) + ("\n" if rows else "")
    if a.write:
        tmp = Path(a.write).with_name("." + Path(a.write).name + ".tmp")
        tmp.write_text("# Notes ledger, made %s by notes_ledger.py (a snapshot; the board is the record)\n%s" % (t12(now), text))
        os.replace(tmp, a.write)
        print("wrote %d line(s) to %s" % (len(rows), a.write))
    else:
        sys.stdout.write(text or "no open items\n")
    return 0


def cmd_order(a):
    now, chosen = judged(a)
    if a.limit:
        chosen = chosen[: a.limit]
    if not chosen:
        print("no open items match")
        return 0
    for i, e in chosen:
        print("[%s] %s  STATE: %s" % (i.owner, i.id, e["state"]))
        print("  item: %s" % short(i.text, 300))
        print("  decision already made: %s" % (short(i.decision(), 200) if i.decision() else "none recorded on the line"))
        print("  deadline: %s" % ("%s (%s)" % (t12(e["due"]), left(e["due"], now)) if e["due"] else "none on the line"))
        print("  evidence: %s" % e["evidence"])
        if e["state"] == "DONE":
            print("  note: the evidence says this is finished; the line is still open on the board, so close it")
        print()
    return 0


def cmd_risk(a):
    now, items, folders = context(a)
    n = 0
    for i in fresh(items, now, a.stale_days):
        e = evaluate(i, now, folders, gh_resolver, net=not a.no_net)
        if e["state"] == "AT-RISK":
            n += 1
            print("AT-RISK %s [%s] %s | due %s, %s | %s" % (i.id, i.owner, short(i.text, 90), t12(e["due"]), left(e["due"], now), e["evidence"]))
    return 0


def cmd_job_mail_sweep(a):
    """Check open 'Job: N new job mail in ...' lines against the mail index and tick handled ones."""
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M") if a.now else datetime.now().replace(second=0, microsecond=0)
    p = Path(os.path.realpath(a.inbox))
    if not p.exists():
        print("no board at %s" % a.inbox)
        return 0

    # Read all open items
    lines = p.read_text(errors="replace").splitlines(keepends=True)
    pre, blocks = split_blocks(lines)
    items = [Item(b) for b in blocks]

    # Find open "Job: N new job mail in ..." lines
    job_mail_items = []
    for i in items:
        if i.ok and i.open and i.text.startswith("Job:") and re.match(r"Job: \d+ new job mail in\b", i.text):
            job_mail_items.append(i)

    if not job_mail_items:
        if a.dry_run:
            print("job-mail-sweep: 0 open job-mail lines, 0 would be ticked")
        else:
            print("job-mail-sweep: no open job-mail lines")
        return 0

    # Build a set of handled message IDs from the mail index TSV
    # The mail index is at ~/.claude/state/mail-index.tsv (or --mail-index path)
    # But the --mail-index arg points to mail_index.py, so we need to find the TSV
    mail_index_py = Path(a.mail_index)
    mail_index_tsv = mail_index_py.parent.parent / "state" / "mail-index.tsv"
    # If mail_index.py is at ~/repos/hub/scripts/mail_index.py, TSV is at ~/.claude/state/mail-index.tsv
    # But it could also be at the same directory level
    if not mail_index_tsv.exists():
        mail_index_tsv = Path.home() / ".claude" / "state" / "mail-index.tsv"

    if not mail_index_tsv.exists():
        print("job-mail-sweep: mail index TSV not found at %s" % mail_index_tsv, file=sys.stderr)
        return 1

    handled_ids = set()
    try:
        raw = mail_index_tsv.read_text(encoding="utf-8", errors="replace").splitlines()
        if raw:
            # Skip header line
            for line in raw[1:]:
                cells = line.split("\t")
                if len(cells) >= 8:
                    msg_id = cells[0]
                    handled = cells[7]  # handled column
                    if handled and handled.strip():
                        handled_ids.add(msg_id)
    except OSError as e:
        print("job-mail-sweep: failed to read mail index TSV: %s" % e, file=sys.stderr)
        return 1

    # For each job-mail line, extract message IDs and check if all are handled
    to_tick = []
    for i in job_mail_items:
        # Extract IDs from the end of the line (after last "|")
        parts = i.text.split("|")
        if len(parts) >= 2:
            ids_str = parts[-1].strip()
            ids = ids_str.split()
            # Check if all IDs are in handled_ids
            if ids and all(id in handled_ids for id in ids):
                to_tick.append(i)

    if a.dry_run:
        print("job-mail-sweep: %d open job-mail lines, %d would be ticked" % (len(job_mail_items), len(to_tick)))
        return 0

    if not to_tick:
        print("job-mail-sweep: no lines to tick")
        return 0

    # Tick the lines
    held = lock_board(p)
    if held is None:
        print("hub-inbox is locked by another writer", file=sys.stderr)
        return 1
    try:
        # Re-read after lock
        lines = p.read_text(errors="replace").splitlines(keepends=True)
        pre, blocks = split_blocks(lines)
        items = [Item(b) for b in blocks]
        # Re-find the items to tick (by id)
        to_tick_ids = {i.id for i in to_tick}
        marks = {}
        for i in items:
            if i.id in to_tick_ids:
                marks[i] = " (closed %s: job-mail handled)" % now.strftime("%Y-%m-%d")
        if marks:
            rewrite_board(p, pre, items, marks)
            print("job-mail-sweep: ticked %d line(s)" % len(marks))
        return 0
    finally:
        held.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("cmd", choices=["counts", "stale", "ledger", "order", "risk", "expire", "job-mail-sweep"])
    ap.add_argument("--inbox", default=os.environ.get("HUB_INBOX") or os.environ.get("MUSE_INBOX") or str(HOME / ".claude/state/hub-inbox.md"))
    ap.add_argument("--lanes-dir", default=str(HOME / ".claude/state/lanes"))
    ap.add_argument("--stale-days", type=int, default=env_days("HUB_STALE_DAYS", STALE_DAYS))
    ap.add_argument("--now", help="YYYY-MM-DD HH:MM (tests)")
    ap.add_argument("--no-net", action="store_true", help="do not ask GitHub about pull requests or commits")
    ap.add_argument("--owner")
    ap.add_argument("--match")
    ap.add_argument("--state", help="only these states, comma list: QUEUED,STARTED,DONE,BLOCKED,AT-RISK")
    ap.add_argument("--include-stale", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--write")
    ap.add_argument("--days", type=int, default=env_days("HUB_EXPIRE_DAYS", 7), help="expire: age in days for a routine line (default 7)")
    ap.add_argument("--job-days", type=int, default=env_days("HUB_JOB_EXPIRE_DAYS", 0),
                    help="expire: also expire any other open \"Job:\" line untouched for more than this many days (0, the default, is off); [keep] and protected words still hold a line")
    ap.add_argument("--list-days", type=int, default=LIST_DAYS, help="expire: the dry run lists other open lines older than this (default 30)")
    ap.add_argument("--close", action="store_true", help="expire: tick the listed routine lines (the default is a dry run)")
    ap.add_argument("--close-done", action="store_true", help="expire: also tick the open lines the ledger calls DONE (checked facts only)")
    ap.add_argument("--show-done", action="store_true", help="expire: the dry run also lists the open lines the ledger calls DONE (it may ask GitHub)")
    ap.add_argument("--close-id", help="expire: tick this one open line (its id from the dry run); needs --reason")
    ap.add_argument("--reason", help="expire: why --close-id closes the line")
    # job-mail-sweep options
    ap.add_argument("--dry-run", action="store_true", help="job-mail-sweep: print counts only, do not tick lines")
    ap.add_argument("--mail-index", default=os.environ.get("MAIL_INDEX_PY") or str(HOME / "repos" / "hub" / "scripts" / "mail_index.py"),
                    help="job-mail-sweep: path to mail_index.py")
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "stale": cmd_stale, "ledger": cmd_ledger, "order": cmd_order, "risk": cmd_risk, "expire": cmd_expire, "job-mail-sweep": cmd_job_mail_sweep}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
