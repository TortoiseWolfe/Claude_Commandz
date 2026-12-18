#!/usr/bin/env python3
"""deadlines.py: the one durable list of grant, contest and hackathon dates (hub/deadlines.tsv), the hub digest's Deadlines section and the wake check that reads it.

  deadlines.py [--file F] add <id> "<due ISO or ->" "<name>" <kind> <owner> "<next step>" "<source>" [--check-by YYYY-MM-DD] [--force]
  deadlines.py [--file F] set <id> state|owner|due|next_step|check_by "<value>"
  deadlines.py [--file F] list [--all]
  deadlines.py [--file F] board [--repo OWNER/REPO] [--print]

board renders every open contest, grant, hackathon, campaign and application row into the body of one pinned issue ("Deadlines: contests, grants, applications"
on TortoiseWolfe/workspace; created once, found by title after that): name, closes, prep-by (closes minus 14 days), owner, state of prep, and the steps only Jonathan can take
with the day each became ready. A row's prep is READY when its next step carries the marker [READY] (any case); inside 14 days without it the row is LATE PREP, in the digest and on the
board. The day a step of his became ready is kept in ~/.claude/state/deadline-his-steps.tsv (the first day board saw that step on that row). Running board twice with no change leaves the
issue alone (the body is compared first). add and set run it last; a failed GitHub call there prints a warning and never fails them. --print shows the body and makes no network call.

A step is Jonathan's own when the owner is Jonathan, or when the row's next step carries the marker [Jonathan] (any case, spaces inside the brackets allowed): "Lane films; [Jonathan] uploads".
Only a Jonathan step under 3 hours out raises NEEDS JONATHAN NOW. His name anywhere else in a row someone else owns is not a marker.

muse_poll_record.sh deadline runs these (add also queues the "Job: DEADLINE <id> due ..." line). hub_digest.py imports read_deadlines, deadline_lines and
wake_events from here. No model. The only network call is a client row's `gh issue view` for each issue its next step names, at 2 days out or nearer (10 second timeout, once per issue per digest build); the clock is passed in, so tests use a fixed one. Every day count is in Eastern time (a UTC due time or a
change of clock cannot shift the day). Spec: the lane folder 2026-11-30-contest-deadlines/spec.md.

Use when: a grant, contest, hackathon or pitch has a date and nobody must be allowed to forget it (30 Nov 2026: Hack4Hack closed at 1:29 PM and the date lived only in Hatch's chat).
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
ET = ZoneInfo("America/New_York")
DEFAULT_PATH = HOME / "repos/hub/deadlines.tsv"
DEFAULT_WAKE_STATE = HOME / ".claude/state/deadline-wake.tsv"
DEFAULT_HIS_STATE = HOME / ".claude/state/deadline-his-steps.tsv"
COLUMNS = ["id", "due", "name", "kind", "owner", "next_step", "source", "state", "check_by"]
KINDS = ("grant", "contest", "hackathon", "pitch", "fellowship", "application", "campaign", "internal", "client")
STATES = ("open", "done", "dropped")
SETTABLE = ("state", "owner", "due", "next_step", "check_by")
ID_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SHOW_DAYS = 14
LINE_MAX = 219              # "under 220 characters"
SOON_MINUTES = 180          # a Jonathan step this close to its due time needs him now
REPEAT_SECONDS = 1800       # and wakes the hub every 30 minutes
FAR_DAYS = 400              # add refuses a date farther out than this without --force
CONTEST_CHECK_DAYS = 35
READY_MARK = re.compile(r"\[\s*ready\s*\]", re.IGNORECASE)   # in a next step: the prep for the row is finished
PREP_KINDS = ("contest", "grant", "hackathon", "campaign", "application")   # the kinds that have prep: the board lists them, LATE PREP is raised for them
PREP_DAYS = 14               # prep is done this many days before a row closes
LATE_PREP = "LATE PREP"
BOARD_TITLE = "Deadlines: contests, grants, applications"
BOARD_REPO = "TortoiseWolfe/workspace"
JONATHAN_MARK = re.compile(r"\[\s*jonathan\s*\]", re.IGNORECASE)   # in a next step: the step after it is his, whoever owns the row
HOLD_OWNERS = ("jonathan", "hatch", "hub")   # owned only through an open inbox line, never through a lane name
UNOWNED, NEEDS_HIM = "UNOWNED", "NEEDS JONATHAN NOW"
TITLE = "Deadlines (next 14 days; hub/deadlines.tsv; owner and next step for each)"
MISSING = "Deadlines: hub/deadlines.tsv missing, create it from the seed"
PULL_FIRST = "Deadlines: hub/deadlines.tsv is on origin/main but not in this checkout; pull first (git pull in ~/repos), then it is there"
WARN_TIERS = ("PASSED", "TODAY", "DAY BEFORE", "2 DAYS", "7 DAYS")   # these name who owns the step; AHEAD is only visible
ALWAYS_WAKE = ("PASSED", "TODAY", "DAY BEFORE", "2 DAYS")             # a new tier of these wakes the hub owned or not; 7 DAYS only when unowned
ISSUE_REF_RX = re.compile(r"(?<![\w./-])(?:(?P<owner>[A-Za-z0-9_.-]+)/)?(?P<repo>[A-Za-z0-9_.-]+)#(?P<number>[1-9][0-9]*)\b")


# ----- reading ------------------------------------------------------------------------------------------------------------------------

def parse_due(text):
    """ISO time with an offset -> aware datetime. Anything else raises ValueError (a due time with no offset is never guessed)."""
    t = text.strip()
    if t[-1:] in ("Z", "z"):
        t = t[:-1] + "+00:00"
    d = datetime.fromisoformat(t)
    if d.tzinfo is None:
        raise ValueError("due has no UTC offset (write it like 2026-11-30T13:29-05:00)")
    return d


def parse_day(text):
    return date.fromisoformat(text.strip())


def _validate(row, seen):
    """Why this row cannot be used, or ''. Sets row['_due'] and row['_check'] when they parse."""
    rid = row["id"]
    if not ID_RX.match(rid):
        return "id %r is not a short slug (a-z, 0-9, dashes)" % rid[:40]
    if rid in seen:
        return "id %s is used twice" % rid
    seen.add(rid)
    if row["state"] not in STATES:
        return "%s: state %r is not open, done or dropped" % (rid, row["state"][:20])
    row["_due"] = row["_check"] = None
    if row["due"]:
        try:
            row["_due"] = parse_due(row["due"])
        except ValueError as exc:
            return "%s: due %r does not read (%s)" % (rid, row["due"][:30], exc)
    if row["check_by"]:
        try:
            row["_check"] = parse_day(row["check_by"])
        except ValueError:
            return "%s: check_by %r is not YYYY-MM-DD" % (rid, row["check_by"][:20])
    if row["state"] == "open" and not row["due"] and not row["check_by"]:
        return "%s: an open row needs a due time or a check_by day" % rid
    return ""


def read_deadlines(path=None):
    """-> None when the file is missing, else one dict per data row: the columns, '_n' (line number in the file) and '_bad' (why it cannot
    be used, or ''). A bad row never stops the others."""
    p = Path(path) if path else DEFAULT_PATH
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rows, header, seen = [], None, set()
    for n, line in enumerate(raw.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cells = line.rstrip("\r").split("\t")
        if header is None:
            header = [c.strip().lower() for c in cells]
            lack = [c for c in COLUMNS if c not in header and c != "check_by"]
            if lack:
                return [{"_n": n, "_bad": "the header lacks the column(s) " + ", ".join(lack), "id": "", "state": ""}]
            continue
        row = {c: "" for c in COLUMNS}
        for c, v in zip(header, cells):
            if c in row:
                row[c] = v.strip()
        row["_n"] = n
        row["_bad"] = _validate(row, seen)
        rows.append(row)
    return rows


# ----- the clock ----------------------------------------------------------------------------------------------------------------------

def _aware(now):
    return now if now.tzinfo else now.astimezone()   # a naive clock is this machine's local time


def _et(now):
    return now.astimezone(ET)


def days_left(due, now):
    """Calendar days from today to the due day, both read in Eastern time."""
    return (due.astimezone(ET).date() - _et(now).date()).days


def when_text(due):
    d = due.astimezone(ET)
    return "%s %d %s %d:%02d %s ET" % (d.strftime("%a"), d.day, d.strftime("%b"), d.hour % 12 or 12, d.minute, "AM" if d.hour < 12 else "PM")


def day_text(day):
    return "%s %d %s" % (day.strftime("%a"), day.day, day.strftime("%b"))


def tier_of(days, passed):
    if passed or days < 0:
        return "PASSED"
    if days == 0:
        return "TODAY"
    if days == 1:
        return "DAY BEFORE"
    if days == 2:
        return "2 DAYS"
    if days <= 7:
        return "7 DAYS"
    if days <= SHOW_DAYS:
        return "AHEAD"
    return None


# ----- ownership ----------------------------------------------------------------------------------------------------------------------

STAMP = re.compile(r"^- \[ \] (?:\d{4}-\d\d-\d\d \d\d:\d\d \| )?")
OWNER_LINE = re.compile(r"(?i)^(?:job|question|waiting on [^:|]*):")


def _open_step_lines(text):
    """The open Job, Question and Waiting on lines of a board text (a bare line with no checkbox counts as open; a ticked one never does)."""
    out = []
    for line in (text or "").splitlines():
        if not line or line[0].isspace() or line.startswith("- [x]"):
            continue
        body = STAMP.sub("", line, count=1) if line.startswith("- [ ]") else line
        if OWNER_LINE.match(body):
            out.append(body)
    return out


def _has_id(line, rid):
    return re.search(r"(?<![\w-])" + re.escape(rid) + r"(?![\w-])", line) is not None


MACHINE_TAGS = ("nx-01", "ncc-74656")   # the two machines; an owner like "sh-1566 (NCC-74656)" names a lane on that machine
OWNER_TAG = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")


def this_machine():
    """This machine's tag, lower case: $AFA_MACHINE, else ~/.config/afa/machine, else '' (unknown)."""
    name = os.environ.get("AFA_MACHINE")
    if name is None:
        try:
            name = (Path.home() / ".config" / "afa" / "machine").read_text()
        except OSError:
            name = ""
    return name.strip().lower()


def _split_owner(owner):
    """'sh-1566 (NCC-74656)' -> ('sh-1566', 'ncc-74656'); an owner with no machine tag -> (owner, '')."""
    m = OWNER_TAG.match(owner)
    if m and m.group(2).strip() in MACHINE_TAGS:
        return m.group(1).strip(), m.group(2).strip()
    return owner, ""


def on_other_machine(row, machine=None):
    """True when the row's owner carries the other machine's tag ('he-mail (NX-01)' seen from the tower). A row with no tag, or this machine's, is not."""
    _name, tag = _split_owner(row["owner"].strip().lower())
    mine = this_machine() if machine is None else machine.strip().lower()
    return bool(tag and mine and tag != mine)


def is_owned(row, live_lanes, step_lines, machine=None):
    rid, owner = row["id"], row["owner"].strip().lower()
    owner, _tag = _split_owner(owner)
    if on_other_machine(row, machine):
        return True   # a lane on the other machine owns it; this machine cannot see that lane, so it must not wake the hub
    for line in step_lines:
        if _has_id(line, rid) and not re.match(r"(?i)job: DEADLINE " + re.escape(rid) + r"\b", line):   # the queued notice is not a step
            return True
    if owner and owner not in HOLD_OWNERS:
        for lane in live_lanes:
            low = str(lane).lower()
            if low == owner or owner in low:
                return True
    return False


def _jonathan_step(row):
    """True when the step is his own: the owner is Jonathan (a machine tag after the name is ignored), or the next step carries the marker [Jonathan].
    His name anywhere else in a row owned by someone else (a quote, a standing order, "ask Jonathan for ...") is not his step."""
    owner, _tag = _split_owner(row["owner"].strip().lower())   # the tag list is lower-case, as is_owned and on_other_machine read it
    return owner.strip() == "jonathan" or JONATHAN_MARK.search(row["next_step"]) is not None


def prep_ready(row):
    """True when the row's next step carries the marker [READY] (any case): the prep is finished."""
    return READY_MARK.search(row["next_step"]) is not None


def late_prep(row, days):
    """True for a prep kind, days from today to its due day (0 or more), inside PREP_DAYS and with no [READY] marker."""
    return row["kind"] in PREP_KINDS and 0 <= days <= PREP_DAYS and not prep_ready(row)


def his_step_text(row):
    """The step only Jonathan can take, or ''. When he owns the row it is the whole next step; otherwise the words after the [Jonathan] marker."""
    if not _jonathan_step(row):
        return ""
    owner, _tag = _split_owner(row["owner"].strip().lower())
    step = row["next_step"]
    mark = JONATHAN_MARK.search(step)
    if owner.strip() != "jonathan" and mark:
        step = step[mark.end():]
    return _clean(step.strip(" :;-"))


# ----- the section --------------------------------------------------------------------------------------------------------------------

def _trim(text, width):
    return text if len(text) <= width else text[: max(width - 3, 0)] + "..."


def _line(head, name, owner, nxt, flag):
    """One line, under 220 characters: the next step gives way first, then the name, then the owner."""
    tail = " | " + flag if flag else ""
    widths = [len(name), len(owner), len(nxt)]
    floors = [25, 20, 30]

    def build():
        return "%s%s | owner: %s | next: %s%s" % (head, _trim(name, widths[0]), _trim(owner, widths[1]), _trim(nxt, widths[2]), tail)

    for i in (2, 0, 1):   # next, name, owner
        over = len(build()) - LINE_MAX
        if over > 0:
            widths[i] = max(floors[i], widths[i] - over)
    out = build()
    return out if len(out) <= LINE_MAX else out[: LINE_MAX - 3] + "..."


def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _client_parts(row, cache):
    refs = []
    for match in ISSUE_REF_RX.finditer(row["next_step"]):
        owner = match.group("owner") or "TortoiseWolfe"
        repo = match.group("repo")
        number = match.group("number")
        shown = (owner + "/" if match.group("owner") else "") + repo + "#" + number
        key = owner + "/" + repo + "#" + number
        if not any(existing[0] == key for existing in refs):
            refs.append((key, shown))

    opened, unchecked = [], False
    for key, shown in refs:
        if key not in cache:
            owner_repo, number = key.rsplit("#", 1)
            try:
                result = subprocess.run(
                    ["gh", "issue", "view", number, "--repo", owner_repo, "--json", "state", "--jq", ".state"],
                    capture_output=True, text=True, timeout=10,
                )
                state = result.stdout.strip().upper() if result.returncode == 0 else ""
                cache[key] = state if state in ("OPEN", "CLOSED") else None
            except (OSError, subprocess.SubprocessError, ValueError):
                cache[key] = None
        state = cache[key]
        if state == "OPEN":
            opened.append(shown)
        elif state is None:
            unchecked = True

    parts = []
    if opened:
        parts.append("PARTS OPEN: " + " ".join(opened))
    if unchecked:
        parts.append("PARTS UNCHECKED")
    return parts


def evaluate(rows, now, live_lanes, open_inbox_text, part_cache=None, machine=None):
    """-> (bad_lines, items). An item is a dict of one shown open row: id, kind ('dated' or 'check'), tier, owned, flag, when, next, line, sort."""
    bad, items = [], []
    now = _aware(now)
    steps = _open_step_lines(open_inbox_text)
    today = _et(now).date()
    for row in rows:
        if row.get("_bad"):
            bad.append("- BAD ROW %d: %s" % (row["_n"], _clean(row["_bad"])))
            continue
        if row["state"] != "open":
            continue
        owned = is_owned(row, live_lanes, steps, machine)
        other = on_other_machine(row, machine)
        name, owner, nxt = _clean(row["name"]), _clean(row["owner"]) or "nobody", _clean(row["next_step"])
        due = row["_due"]
        if due is not None:
            days = days_left(due, now)
            minutes = int((due - now).total_seconds() // 60)
            tier = tier_of(days, due <= now)
            if tier is None:
                continue
            flag = None
            if tier in WARN_TIERS:
                flag = "" if owned else UNOWNED
                # Issue 318: a row the other machine's lane holds is that machine's to chase; only an untagged row or this machine's own raises NEEDS JONATHAN NOW.
                if tier != "PASSED" and 0 <= minutes < SOON_MINUTES and _jonathan_step(row) and not other:
                    flag = NEEDS_HIM
            when = when_text(due)
            extra = ""
            if tier == "TODAY":
                extra = " (in %d h %d min)" % (minutes // 60, minutes % 60)
            elif tier == "PASSED":
                extra = " (confirm it was handled or mark dropped)"
            elif tier in ("7 DAYS", "AHEAD"):
                extra = " (in %d days)" % days
            head = "- %s %s%s %s: " % (tier, when, extra, row["id"])
            parts = _client_parts(row, part_cache) if part_cache is not None and row["kind"] == "client" and tier in ("2 DAYS", "DAY BEFORE", "TODAY", "PASSED") else []
            late = tier != "PASSED" and late_prep(row, days)   # inside 14 days with the prep not READY: the same line that would say PASSED a few days later says LATE PREP now
            render_flag = " | ".join(value for value in (LATE_PREP if late else "", flag or "", *parts) if value)
            items.append({"id": row["id"], "kind": "dated", "tier": tier, "owned": owned, "other_machine": other, "flag": flag or "", "when": when, "next": nxt,
                          "minutes": minutes, "parts": parts, "late_prep": late, "line": _line(head, name, owner, nxt, render_flag),
                          "sort": (0 if tier == "PASSED" else 1, due.timestamp())})
        elif row["_check"] is not None and row["_check"] <= today:
            flag = "" if owned else UNOWNED
            when = "check_by " + day_text(row["_check"])
            head = "- CHECK %s %s: " % (when, row["id"])
            items.append({"id": row["id"], "kind": "check", "tier": "CHECK", "owned": owned, "flag": flag, "when": when, "next": nxt,
                          "minutes": 0, "line": _line(head, name, owner, nxt, flag),
                          "sort": (2, datetime(row["_check"].year, row["_check"].month, row["_check"].day, tzinfo=timezone.utc).timestamp())})
    items.sort(key=lambda i: i["sort"])
    return bad, items


def on_origin_main(path=None):
    """True when origin/main already holds the deadlines file, read from the local copy of origin/main (git ls-tree: no network, no fetch).
    False for anything else: no git, no origin/main, the file not in that tree, a folder that does not exist. 30 Nov 2026: the tower's digest said
    "create it from the seed" while seed c13b5b4 sat on origin, not pulled."""
    p = Path(path or DEFAULT_PATH)
    try:
        r = subprocess.run(["git", "-C", str(p.parent), "ls-tree", "--name-only", "origin/main", "--", "./" + p.name],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def deadline_lines(rows, now, live_lanes, open_inbox_text, pull_first=False):
    """The lines of the Deadlines section. Client issue states are checked once per ref in this digest build.
    pull_first: the caller found the file on origin/main (on_origin_main), so a missing file means "pull", not "create"."""
    if rows is None:
        return [PULL_FIRST if pull_first else MISSING]
    bad, items = evaluate(rows, now, live_lanes, open_inbox_text, part_cache={})
    return bad + [i["line"] for i in items] or ["- none in the next 14 days"]


# ----- the contest check -------------------------------------------------------------------------------------------------------------

BOARD_LINE = re.compile(r"^- \[[ x]\] (\d{4}-\d\d-\d\d) \d\d:\d\d \| (.*)$")


def contest_check_line(texts, now):
    """The monthly contests-and-grants check Hatch was asked for on 17 Oct: a line when no contests note has come in 35 days. texts: the
    board and its recent archive files. -> the line, or None."""
    latest, first = None, None
    for text in texts:
        for raw in (text or "").splitlines():
            m = BOARD_LINE.match(raw)
            if not m:
                continue
            day = parse_day(m.group(1)) if re.match(r"\d{4}-\d\d-\d\d$", m.group(1)) else None
            if day is None:
                continue
            first = day if first is None or day < first else first
            body = m.group(2)
            if re.match(r"(?i)(?:question|job|hub):", body) and re.search(r"(?i)\bcontests\b", body) and "[CC>MUSE]" not in body:
                latest = day if latest is None or day > latest else latest
    since = latest or first
    if since is None:
        return None
    age = (_et(now).date() - since).days
    if age < CONTEST_CHECK_DAYS:
        return None
    return "Contest check overdue: no [MUSE>CC] contests note in %d days (Hatch's monthly check was asked for on 17 Oct)" % age


# ----- the wake check -----------------------------------------------------------------------------------------------------------------

def wake_events(rows, now, live_lanes, open_inbox_text, woken, machine=None):
    """-> [(line, [(id, key), ...])]: one wake line per row that needs one, with the dedupe keys to record. woken: the set of (id, key) already sent.
    A new tier of 2 DAYS, DAY BEFORE, TODAY or PASSED wakes the hub; 7 DAYS only while nobody owns the step; an unowned row inside 48 hours wakes
    once more under its own key; a Jonathan step under 3 hours wakes every 30 minutes. A row whose owner carries the other machine's tag
    never wakes this machine at any tier: that machine's hub chases it."""
    if not rows:
        return []
    now = _aware(now)
    _bad, items = evaluate(rows, now, live_lanes, open_inbox_text, machine=machine)
    out = []
    slot = int(now.timestamp() // REPEAT_SECONDS)
    for it in items:
        if it["kind"] != "dated" or it["other_machine"]:
            continue
        tier, keys = it["tier"], []
        if tier in ALWAYS_WAKE or (tier == "7 DAYS" and not it["owned"]):
            keys.append(tier)
        if tier in ("2 DAYS", "DAY BEFORE", "TODAY") and not it["owned"]:
            keys.append(tier + "/UNOWNED")
        if it["flag"] == NEEDS_HIM:
            keys.append("J%d" % slot)
        new = [(it["id"], k) for k in keys if (it["id"], k) not in woken]
        if not new:
            continue
        who = it["flag"] if it["flag"] in (UNOWNED, NEEDS_HIM) else "owned"
        out.append(("deadline: %s %s due %s: %s: %s" % (it["id"], tier, it["when"], who, it["next"]), new))
    return out


def read_wake_state(path):
    got = set()
    try:
        for line in Path(path).read_text().splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                got.add((parts[0], parts[1]))
    except OSError:
        pass
    return got


def write_wake_state(path, keys):
    """Append the keys. A state file that cannot be written never stops the wake (it may then repeat)."""
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            for rid, key in keys:
                f.write("%s\t%s\n" % (rid, key))
    except OSError:
        pass


# ----- the board ----------------------------------------------------------------------------------------------------------------------

def _cell(text):
    return _clean(text).replace("|", "/")


def _norm_body(text):
    return "\n".join(line.rstrip() for line in (text or "").replace("\r\n", "\n").strip().splitlines())


def read_his_days(path):
    """-> {(id, step text): 'YYYY-MM-DD'} from the his-step state file (missing or unreadable is empty)."""
    got = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and re.match(r"\d{4}-\d\d-\d\d$", parts[2]):
                got[(parts[0], parts[1])] = parts[2]
    except OSError:
        pass
    return got


def write_his_days(path, days):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for (rid, step), day in sorted(days.items()):
                f.write("%s\t%s\t%s\n" % (rid, step, day))
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def board_rows(rows):
    """The open prep-kind rows that read clean, dated ones first by due time, then the undated ones by check_by."""
    keep = [r for r in rows or [] if not r.get("_bad") and r["state"] == "open" and r["kind"] in PREP_KINDS]
    keep.sort(key=lambda r: (r["_due"] is None, r["_due"].timestamp() if r["_due"] else 0, r["_check"] or date.max, r["id"]))
    return keep


def render_board(rows, now, his_days):
    """-> (body, his): the issue body, and {(id, step): day} for every step of his on it. his_days: the days already recorded; a step not in it is ready as of today."""
    now = _aware(now)
    today = _et(now).date()
    intro = ["Every open contest, grant, hackathon, campaign and application, from the one list (hub/deadlines.tsv). The `deadlines.py board` command rewrites this page: change the list, not the page.",
             "Prep is finished %d days before a row closes. A row inside that window without [READY] in its next step is LATE PREP. A step only Jonathan can take is shown with the day it became ready." % PREP_DAYS,
             ""]
    table = ["| Name | Closes | Prep by | Owner | State of prep | His steps (day ready) |",
             "|---|---|---|---|---|---|"]
    his = {}
    shown = board_rows(rows)
    late = waiting = 0
    for r in shown:
        if r["_due"] is not None:
            days = days_left(r["_due"], now)
            closes = when_text(r["_due"])
            prep_by = day_text(r["_due"].astimezone(ET).date() - timedelta(days=PREP_DAYS))
            if r["_due"] <= now:
                state = "PASSED (confirm it was handled or mark it dropped)"
            elif prep_ready(r):
                state = "READY"
            elif late_prep(r, days):
                state = LATE_PREP
                late += 1
            else:
                state = "in prep"
        else:
            closes = "no date yet (look again %s)" % (day_text(r["_check"]) if r["_check"] else "-")
            prep_by = "-"
            state = "READY" if prep_ready(r) else "no date"
        step = his_step_text(r)
        cell = ""
        if step:
            day = his_days.get((r["id"], step)) or today.isoformat()
            his[(r["id"], step)] = day
            cell = "%s (ready %s)" % (_trim(step, 120), day)
            waiting += 1
        name = "%s (%s)" % (_cell(r["name"]), r["id"])
        table.append("| %s | %s | %s | %s | %s | %s |" % (_trim(name, 140), closes, prep_by, _cell(r["owner"]) or "nobody", state, _cell(cell)))
    if not shown:
        table.append("| none open | | | | | |")
    summary = "Open rows: %d (%d LATE PREP, %d waiting on Jonathan)" % (len(shown), late, waiting)
    lines = intro + ["<details><summary>%s</summary>" % summary, ""] + table + ["", "</details>"]
    unread = [r for r in rows or [] if r.get("_bad")]
    if unread:
        lines += ["", "%d row(s) of the list do not read and are left out; the digest names them." % len(unread)]
    return "\n".join(lines) + "\n", his


class GhIssues:
    """The GitHub side of the board, by the gh command. runner(argv, stdin) -> (returncode, stdout, stderr); tests pass their own, or a whole fake in its place."""

    def __init__(self, repo=BOARD_REPO, runner=None):
        self.repo = repo
        self.runner = runner or self._run

    @staticmethod
    def _run(argv, stdin=None):
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout, r.stderr

    def _gh(self, args, stdin=None):
        rc, out, err = self.runner(["gh"] + args, stdin)
        if rc != 0:
            raise RuntimeError("gh %s %s failed: %s" % (args[0], args[1], _clean(err)[:200] or "exit %d" % rc))
        return out

    def find(self, title):
        """-> (number, body) of the open issue with exactly this title, or None."""
        import json
        listing = json.loads(self._gh(["issue", "list", "--repo", self.repo, "--state", "open", "--limit", "1000", "--json", "number,title"]) or "[]")
        for item in listing:
            if item.get("title") == title:
                body = self._gh(["issue", "view", str(item["number"]), "--repo", self.repo, "--json", "body", "--jq", ".body"])
                return item["number"], body
        return None

    def create(self, title, body):
        url = self._gh(["issue", "create", "--repo", self.repo, "--title", title, "--body-file", "-"], body).strip()
        m = re.search(r"/issues/(\d+)\s*$", url)
        if not m:
            raise RuntimeError("gh issue create printed no issue number")
        return int(m.group(1))

    def edit(self, number, body):
        self._gh(["issue", "edit", str(number), "--repo", self.repo, "--body-file", "-"], body)

    def pin(self, number):
        self._gh(["issue", "pin", str(number), "--repo", self.repo])


def sync_board(path, issues, now=None, his_state=None):
    """Render the board from the list and put it in the pinned issue. -> one line saying what happened. Raises when the list or GitHub cannot be read."""
    rows = read_deadlines(path)
    if rows is None:
        raise RuntimeError("%s does not exist yet" % path)
    now = now or datetime.now(ET)
    state_path = his_state or DEFAULT_HIS_STATE
    known = read_his_days(state_path)
    body, his = render_board(rows, now, known)
    if his != known:
        try:
            write_his_days(state_path, his)
        except OSError as exc:
            sys.stderr.write("deadlines: warning: the day a step of his became ready could not be saved (%s)\n" % exc)
    found = issues.find(BOARD_TITLE)
    if found is None:
        number = issues.create(BOARD_TITLE, body)
        try:
            issues.pin(number)
        except Exception as exc:   # pinning needs triage rights and at most 3 pins; the page is still there
            sys.stderr.write("deadlines: warning: issue %d was created but not pinned (%s)\n" % (number, exc))
        return "board: created issue %d" % number
    number, old = found
    if _norm_body(old) == _norm_body(body):
        return "board: issue %d unchanged" % number
    issues.edit(number, body)
    return "board: updated issue %d" % number


def cmd_board(path, a, issues=None, now=None):
    if a.print_only:
        rows = read_deadlines(path)
        if rows is None:
            return die("board: %s does not exist yet" % path)
        sys.stdout.write(render_board(rows, now or datetime.now(ET), read_his_days(a.his_state))[0])
        return 0
    try:
        print(sync_board(path, issues or GhIssues(a.repo), now, a.his_state))
    except Exception as exc:
        return die("board: %s" % exc)
    return 0


def board_after(path, issues=None, now=None):
    """What add and set run last: keep the issue in step with the list. Only the real list (or an injected issues object) is synced, and nothing here ever fails the caller."""
    if os.environ.get("DEADLINES_NO_BOARD"):
        return
    if issues is None and Path(path).resolve() != DEFAULT_PATH.resolve():
        return
    try:
        sync_board(path, issues or GhIssues(), now, os.environ.get("DEADLINES_HIS_STATE"))
    except Exception as exc:
        sys.stderr.write("deadlines: warning: the board issue was not updated (%s)\n" % _clean(str(exc))[:200])


# ----- writing ------------------------------------------------------------------------------------------------------------------------

def _field(text):
    return _clean(str(text).replace("|", "/"))


def _write_rows(path, rows):
    """Temp file in the same folder, then a rename, so a reader never sees half a file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\t".join(COLUMNS) + "\n")
            for r in rows:
                f.write("\t".join(r.get(c, "") for c in COLUMNS) + "\n")
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _raw_rows(path):
    """The rows as written (a missing file is an empty list). None when the header is unreadable: nothing is rewritten over it."""
    rows = read_deadlines(path) or []
    if rows and "name" not in rows[0]:
        return None
    return rows


def job_line(row):
    due = row["due"]
    if due and due != "-":
        when = when_text(parse_due(due))
    else:
        when = "(no date yet; look again %s)" % day_text(parse_day(row["check_by"]))
    return "Job: DEADLINE %s due %s: %s | next: %s | owner: %s" % (row["id"], when, row["name"], row["next_step"], row["owner"])


def cmd_add(path, a, issues=None, now=None):
    rid = a.id.strip()
    if not ID_RX.match(rid):
        return die("add: the id %r must be a short slug (a-z, 0-9, dashes)" % rid)
    if a.kind not in KINDS:
        return die("add: kind must be one of " + ", ".join(KINDS))
    owner, name, nxt, source = _field(a.owner), _field(a.name), _field(a.next_step), _field(a.source)
    if not (owner and name and nxt):
        return die("add: owner, name and next step are all required")
    due = "" if a.due.strip() in ("", "-") else a.due.strip()
    if due:
        try:
            when = parse_due(due)
        except ValueError as exc:
            return die("add: the due time does not read: %s" % exc)
        if (when - datetime.now(timezone.utc)).days > FAR_DAYS and not a.force:
            return die("add: that date is more than %d days away; if it is right, add --force" % FAR_DAYS)
    if a.check_by:
        try:
            parse_day(a.check_by)
        except ValueError:
            return die("add: --check-by must be YYYY-MM-DD")
    if not due and not a.check_by:
        return die("add: an undated row needs --check-by YYYY-MM-DD (the day someone must look again)")
    existing = _raw_rows(path)
    if existing is None:
        return die("add: the header of %s does not read; fix it by hand first" % path)
    if any(r["id"] == rid for r in existing):
        return die("add: the id %s is already in the list (ids are never reused)" % rid)
    row = {"id": rid, "due": due, "name": name, "kind": a.kind, "owner": owner, "next_step": nxt, "source": source, "state": "open",
           "check_by": a.check_by or ""}
    _write_rows(path, existing + [row])
    print(job_line(row))
    board_after(path, issues, now)
    return 0


def cmd_set(path, a, issues=None, now=None):
    if a.field not in SETTABLE:
        return die("set: field must be one of " + ", ".join(SETTABLE))
    value = _field(a.value)
    if a.field == "state" and value not in STATES:
        return die("set: state must be open, done or dropped")
    if a.field == "due" and value not in ("", "-"):
        try:
            parse_due(value)
        except ValueError as exc:
            return die("set: the due time does not read: %s" % exc)
    if a.field == "check_by" and value:
        try:
            parse_day(value)
        except ValueError:
            return die("set: check_by must be YYYY-MM-DD")
    if a.field == "due" and value == "-":
        value = ""
    rows = _raw_rows(path)
    if rows is None:
        return die("set: the header of %s does not read; fix it by hand first" % path)
    for r in rows:
        if r["id"] == a.id:
            r[a.field] = value
            _write_rows(path, rows)
            print("set %s %s" % (a.id, a.field))
            board_after(path, issues, now)
            return 0
    return die("set: no row with the id %s" % a.id)


def cmd_list(path, a):
    rows = read_deadlines(path)
    if rows is None:
        return die("list: %s does not exist yet" % path)
    for r in rows:
        if r.get("_bad") and not r.get("id"):
            print("BAD ROW %d: %s" % (r["_n"], r["_bad"]))
            continue
        if r["state"] != "open" and not a.all:
            continue
        when = when_text(r["_due"]) if r.get("_due") else ("check_by " + r["check_by"] if r["check_by"] else "no date")
        print("%s | %s | %s | %s | owner: %s | %s" % (r["id"], r["state"], when, r["name"], r["owner"], r["next_step"]))
    return 0


def die(message):
    sys.stderr.write("deadlines: %s\n" % message)
    return 1


def main(argv=None, issues=None, now=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", default=os.environ.get("DEADLINES_FILE") or str(DEFAULT_PATH))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    for n in ("id", "due", "name", "kind", "owner", "next_step", "source"):
        p.add_argument(n)
    p.add_argument("--check-by", dest="check_by", default="")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("set")
    p.add_argument("id")
    p.add_argument("field")
    p.add_argument("value")
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("board")
    p.add_argument("--repo", default=BOARD_REPO)
    p.add_argument("--print", dest="print_only", action="store_true", help="print the issue body and make no network call")
    p.add_argument("--his-state", default=os.environ.get("DEADLINES_HIS_STATE") or str(DEFAULT_HIS_STATE))
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if a.cmd == "list":
        return cmd_list(a.file, a)
    return {"add": cmd_add, "set": cmd_set, "board": cmd_board}[a.cmd](a.file, a, issues, now)


if __name__ == "__main__":
    sys.exit(main())
