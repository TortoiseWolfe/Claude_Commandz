#!/usr/bin/env python3
"""lane_board_console.py: the Console Key dial for the lane board: dollars spent today against the daily cap, this week, credit left, and each lane on the key.

Use when: the Console Key gauge must say how much of the cap is used and who is using it, not only that the key answers (Jonathan, 22 Dec 2026:
"Make the tile a real dial on the lane board: spent today as a percentage of my cap, this week's spend, credit left, and the name, job and cost of
each lane on it. Show "idle" when nothing is running, not just "OK". Include how old the numbers are.").

Where each number comes from (no model reads anything here, and this file never reads, prints or passes a key):
  - today and each lane's cost: console_spend.py, an estimate from this PC's Claude Code transcripts at Anthropic's published prices, over the UTC
    day (the day the cost report counts; it starts at 7 PM Eastern in winter). Cached TODAY_SECONDS. If it cannot be told it is None, never $0;
  - the cap: ~/.config/afa/console-daily-cap (console_spend.read_cap); no file means no cap, and nothing new starts on the key;
  - this week: the cost report's days from Monday (UTC) before today (console_cost_all.py, which holds the Admin key itself; cached an hour) plus
    today's estimate. None if either is unknown;
  - credit left: ~/.config/afa/console-credit, one line "<dollars> <YYYY-MM-DD>[ HH:MM+-hh:mm|Z]" with the date it was read. Anything else is "not read";
  - lanes running: the billing column of index.tsv, copied onto each lane record.
A failed cost read leaves the rest and puts the reason on the line itself (the worker key's answer and the Admin key's answer are two different keys
and the line names each). The cost report takes only an Admin key: with none saved the line says "needs an Admin key (none saved)"; a saved key that is
not an Admin key and that the Console now refuses (HTTP 401 on one plain check) says the old key no longer works and a new Admin key is needed; a 401
or 403 on an Admin key gets its own wording.
Tests: tests/test_lane_board_console.py (a fake cost script, a fake estimate, made-up lanes)."""
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import console_spend as cs  # noqa: E402  (today's estimate and the cap)
import lane_board_about as about  # noqa: E402  (a lane's purpose line, and the gate on what may be opened)

EASTERN = ZoneInfo("America/New_York")
INTERVAL = 3600
TODAY_SECONDS = 120            # the estimate reads today's transcripts (a few seconds), so it is not redone on every build
CREDIT_FILE = (".config", "afa", "console-credit")
CREDIT_LINE = re.compile(r"\$?(\d+(?:\.\d+)?|\.\d+)[ \t]+(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}) ?(Z|[+-]\d{2}:?\d{2}))?")
SPEND_KEYS = ("today", "week", "day", "as_of", "error", "checked_at", "key_source", "key_admin", "key_check")
LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+\S+\s+\$([0-9][0-9,]*(?:\.[0-9]+)?)\s*$")
SCRIPT = Path.home() / ".claude" / "scripts" / "console_cost_all.py"


def week_start(now_ts):
    """The Monday (UTC, like the report's day buckets) of the week that holds now_ts, as YYYY-MM-DD."""
    day = datetime.fromtimestamp(now_ts, timezone.utc).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def parse_costs(text, today, since):
    """-> (today dollars, week dollars) from the per-day lines 'YYYY-MM-DD  <workspace>  $x.xx'. The report's day buckets are UTC days."""
    day_total, week_total, seen = 0.0, 0.0, 0
    for raw in (text or "").splitlines():
        m = LINE.match(raw.strip())
        if not m:
            continue
        seen += 1
        amount = float(m.group(2).replace(",", ""))
        if m.group(1) >= since:
            week_total += amount
        if m.group(1) == today:
            day_total += amount
    return (round(day_total, 2), round(week_total, 2)) if seen else (0.0, 0.0)


NEEDS_ADMIN = "needs an Admin key (none saved)"
OLD_KEY_DEAD = "the old key no longer works (HTTP 401): a new Admin key is needed"
NOT_ADMIN = "needs an Admin key (the saved key is not one)"
KEY_FACTS = re.compile(r"^key: source=(admin-key file|none) admin=(yes|no)(?: check=(\d{3}|none))?$", re.M)
HTTP_CODE = re.compile(r"\b(401|403|429|5\d\d)\b")


def key_facts(text):
    """-> {"source": ..., "admin": "yes"|"no"} from the cost script's own 'key:' line, or {} when it printed none. Only those two words are kept."""
    m = KEY_FACTS.search(text or "")
    return {"source": m.group(1), "admin": m.group(2), "check": m.group(3) or ""} if m else {}


def no_admin_reason(facts):
    """Why there is no spend when no Admin key could be sent: no key at all, a key the Console now refuses (HTTP 401 on a plain check), or a key that is not an Admin key."""
    if (facts or {}).get("source") in (None, "", "none"):
        return NEEDS_ADMIN
    return OLD_KEY_DEAD if facts.get("check") == "401" else NOT_ADMIN


def _reason(code, facts=None):
    """The short reason for an HTTP answer. With the Admin key known to be the one sent: 401 = it was refused, 403 = it lacks permission."""
    if not code:
        return "the cost report failed"
    status = code.group(1)
    if (facts or {}).get("admin") == "no":
        return no_admin_reason(facts)
    if status == "401":
        return "Admin key refused (HTTP 401): revoked, expired or another org"
    if status == "403":
        return "Admin key lacks permission (HTTP 403)"
    return "the cost report failed (HTTP %s)" % status


def run_costs(since, script=None, runner=None):
    """-> (stdout, None, facts) or (None, short reason, facts). facts = {"source", "admin"} read from the script's 'key:' line.
    The script's stderr is read only for that line and an HTTP code; no other text from it is kept."""
    script = Path(script) if script else SCRIPT
    if not script.is_file():
        return None, "the cost report script is missing", {}
    try:
        r = (runner or subprocess.run)([sys.executable, "-I", str(script), since], capture_output=True, text=True, timeout=90, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None, "the cost report did not answer", {}
    facts = key_facts(r.stderr)
    if r.returncode == 2 and ("needs an Admin key" in (r.stderr or "") or "no cost key" in (r.stderr or "")):
        facts = facts or {"source": "none", "admin": "no", "check": ""}
        return None, no_admin_reason(facts), facts
    if r.returncode:
        return None, _reason(HTTP_CODE.search((r.stdout or "") + (r.stderr or "")), facts), facts
    if "HTTP Error" in (r.stdout or "") or "authentication_error" in (r.stdout or ""):
        return None, _reason(HTTP_CODE.search(r.stdout), facts), facts
    return r.stdout, None, facts


def spend(now_ts, cache, full=False, script=None, runner=None):
    """The cost report: -> {today, week, day, as_of, error, checked_at, key_source, key_admin}; cached an hour and reread on a new UTC day.
    A failed read keeps the last good numbers of the same week and says so. day is the UTC day the good numbers were read on.
    checked_at is when the spend check itself last ran (apart from the worker probe's age); key_source and key_admin are the words only."""
    store = cache.setdefault("console_spend", {}) if isinstance(cache, dict) else {}
    today_date = datetime.fromtimestamp(now_ts, timezone.utc).date()
    today, since = today_date.isoformat(), week_start(now_ts)
    good = isinstance(store.get("week"), (int, float)) and store.get("since") == since
    checked = store.get("checked_at")
    fresh = isinstance(checked, (int, float)) and 0 <= now_ts - checked < INTERVAL and store.get("tried_day") == today
    if not full and fresh and (good or store.get("error")):
        return {k: store.get(k) for k in SPEND_KEYS}
    # On a Monday ask from the day before too, so the request never starts on a day the report does not have yet.
    ask_from = min(since, (today_date - timedelta(days=1)).isoformat())
    out, why, facts = run_costs(ask_from, script, runner)
    keyed = {"key_source": facts.get("source", ""), "key_admin": facts.get("admin", ""), "key_check": facts.get("check", "")}
    if out is not None:
        day_total, week_total = parse_costs(out, today, since)
        store.clear()
        store.update({"today": day_total, "week": week_total, "day": today, "since": since, "as_of": now_ts, "checked_at": now_ts, "error": "", **keyed})
    elif good:
        store.update({"checked_at": now_ts, "error": why, **keyed})
    else:
        store.clear()
        store.update({"today": None, "week": None, "day": None, "since": since, "as_of": None, "checked_at": now_ts, "error": why, **keyed})
    store["tried_day"] = today
    return {k: store.get(k) for k in SPEND_KEYS}


def today_spend(now_ts, cache, h, full=False, estimate=None):
    """-> {total, lanes {name: dollars}, other, error, at, day}: today's estimate (UTC day), cached TODAY_SECONDS. total None = cannot tell."""
    store = cache.setdefault("console_today", {}) if isinstance(cache, dict) else {}
    day, at = cs.day_start(now_ts), store.get("at")
    if not full and store.get("day") == day and isinstance(at, (int, float)) and 0 <= now_ts - at < TODAY_SECONDS:
        return dict(store)
    try:
        total, lanes, other = (estimate or cs.spend_by_lane)(now_ts, h)
        new = {"total": total, "lanes": dict(lanes), "other": other, "error": ""}
    except cs.Unreadable as e:
        new = {"total": None, "lanes": {}, "other": None, "error": str(e)}
    except Exception as e:  # the board must still draw; the dial goes dark instead
        new = {"total": None, "lanes": {}, "other": None, "error": "the estimate failed (%s)" % type(e).__name__}
    store.clear()
    store.update(new, day=day, at=now_ts)
    return dict(store)


def read_credit(now_ts, h):
    """-> (dollars, when it was read as a timestamp, "as of ...") from the credit file, or (None, None, ""): no file, another shape, or a future date."""
    nothing = (None, None, "")
    try:
        with open(os.path.join(h, *CREDIT_FILE), encoding="utf-8") as f:
            m = CREDIT_LINE.fullmatch(f.read(200).strip())
    except (OSError, UnicodeError):
        return nothing
    if not m:
        return nothing
    amount, date, clock, zone = m.groups()
    try:
        if clock:
            read = datetime.fromisoformat("%sT%s%s" % (date, clock, "+00:00" if zone == "Z" else zone if ":" in zone else zone[:3] + ":" + zone[3:]))
        else:
            read = datetime.fromisoformat(date).replace(tzinfo=EASTERN)
    except ValueError:
        return nothing
    if read.timestamp() > now_ts + 300:
        return nothing
    days = (datetime.fromtimestamp(now_ts, EASTERN).date() - read.astimezone(EASTERN).date()).days
    words = "as of today" if days <= 0 else "as of %d day%s ago" % (days, "" if days == 1 else "s")
    return float(amount), read.timestamp(), words


def lanes_on_key(lanes):
    """Names of the working lanes whose billing is the Console key."""
    return sorted(l.get("name", "") for l in lanes or [] if l.get("billing") == "console" and l.get("group") == "working")


def money(value):
    return "$%.2f" % value if isinstance(value, (int, float)) else "?"


def when(ts):
    return datetime.fromtimestamp(ts, EASTERN).strftime("%a %-d %b, %-I:%M %p ET") if isinstance(ts, (int, float)) else ""


def lane_costs(today, running):
    """-> [{name, usd, running}]: the running lanes first, then the others that spent today, dearest first. usd None = today cannot be told."""
    known = today.get("total") is not None
    spent = today.get("lanes") or {}
    rows = [{"name": n, "usd": round(spent.get(n, 0.0), 2) if known else None, "running": n in running} for n in set(spent) | set(running)]
    return sorted(rows, key=lambda r: (not r["running"], -(r["usd"] or 0.0), r["name"]))


def lane_jobs(names, h):
    """-> {name: job}: the purpose line of each lane's own prompt.md, found through the lane index, for a lane that has finished
    and so has no entry in the board's about file. A prompt on the no-AI list, or with the list unreadable, is not opened."""
    if not names:
        return {}
    rows, gate, jobs = about.index_rows(h), about.Gate(h), {}
    for name in names:
        folder = about.lane_folder(rows.get(name, []))
        prompt = os.path.join(folder, "prompt.md") if folder else ""
        job = about.purpose(about.read(prompt)) if prompt and not gate.listed(prompt) else ""
        if job:
            jobs[name] = job
    return jobs


def load(now_ts, cache, lanes, console, full=False, script=None, runner=None, h=None, estimate=None):
    """-> the gauge's console dict: the worker probe's answer (`console`, None when there is none) plus the money, the lanes, `text` and `tip`."""
    h = h or cs.home()
    console = console if isinstance(console, dict) else {"ok": False, "status_word": "not checked", "as_of": None, "stale": True}
    report = spend(now_ts, cache, full=full, script=script, runner=runner)
    today = today_spend(now_ts, cache, h, full=full, estimate=estimate)
    running = lanes_on_key(lanes)
    n = len(running)
    state = "idle" if not n else "%d lane%s running" % (n, "" if n == 1 else "s")
    total = today.get("total")
    known = isinstance(total, (int, float))
    cap = cs.read_cap(h)
    try:
        cap_at = os.path.getmtime(cs.cap_path(h)) if cap is not None else None
    except OSError:
        cap_at = None
    percent = 100.0 * total / cap if known and cap else None
    # The report's "today" is replaced by the estimate. A report kept from an earlier UTC day misses the days since, so it gives no week.
    week = None
    if known and isinstance(report.get("week"), (int, float)) and report.get("day") == datetime.fromtimestamp(now_ts, timezone.utc).date().isoformat():
        week = round(report["week"] - (report.get("today") or 0.0) + total, 2)
    credit, credit_at, credit_when = read_credit(now_ts, h)
    rows = lane_costs(today, running)
    jobs = lane_jobs([r["name"] for r in rows], h)
    for row in rows:
        if row["name"] in jobs:
            row["job"] = jobs[row["name"]]
    day_began = when(cs.day_start(now_ts))

    head = "worker key " + ("OK" if console.get("ok") else str(console.get("status_word", "?")).upper())
    if not known:
        spent = "today's spend cannot be told"
    elif cap:
        spent = "today %s of %s cap (%d%%)" % (money(total), money(cap), round(percent))
    else:
        spent = "today %s, no cap set" % money(total)
    parts = [head, state, spent]
    if week is not None:
        parts.append("this week " + money(week))
    if report.get("error"):
        parts.append("spend: " + report["error"])

    tip = ["Console worker key (the daily check): " + ("the last check passed" if console.get("ok") else "the last check said " + str(console.get("status_word"))),
           "Last probe: %s%s" % (when(console.get("as_of")) or "never", " (old)" if console.get("stale") else "")]
    if known:
        tip.append("Spent today: %s, an estimate from this PC's transcripts, UTC day since %s, read %s" % (money(total), day_began, when(today.get("at"))))
    else:
        tip.append("Spent today: cannot be told (%s)" % (today.get("error") or "not read"))
    tip.append("Daily cap: %s, set %s. New starts stop when the estimate reaches %s, because the bill runs higher than the estimate"
               % (money(cap), when(cap_at), money(cap / cs.BILL_OVER_ESTIMATE))
               if cap else "Daily cap: not set, so nothing new starts on the key")
    if week is not None:
        tip.append("This week (from Monday, UTC): %s, the cost report as of %s plus today's estimate" % (money(week), when(report.get("as_of"))))
    else:
        tip.append("This week: not known")
    tip.append("Credit left: %s, %s" % (money(credit), credit_when) if credit is not None else "Credit left: not read yet")
    if report.get("error"):
        tip.append("Spend (Admin key): " + report["error"])
    if report.get("key_source"):
        tip.append("Key used for spend: %s; an Admin key: %s%s (never the value)" % (
            report["key_source"], report.get("key_admin") or "?",
            "; plain check HTTP " + report["key_check"] if str(report.get("key_check") or "").isdigit() else ""))
    if isinstance(report.get("checked_at"), (int, float)):
        tip.append("Spend last checked: " + when(report["checked_at"]))
    tip.append("Lanes running on it now: " + (", ".join(running[:8]) + (" and %d more" % (n - 8) if n > 8 else "") if running else "none, idle"))

    out = dict(console)
    out.update({"today": total, "today_at": today.get("at"), "today_error": today.get("error") or "", "day_began": day_began,
                "cap": cap, "cap_at": cap_at, "percent": percent, "week": week, "report_at": report.get("as_of"),
                "credit": credit, "credit_at": credit_at, "credit_when": credit_when,
                "lanes": rows, "other": today.get("other"), "lanes_now": n, "state": state,
                "spend_error": report.get("error") or "", "spend_checked_at": report.get("checked_at"),
                "key_source": report.get("key_source") or "", "key_admin": report.get("key_admin") or "", "key_check": report.get("key_check") or "",
                "text": " · ".join(parts), "tip": "\n".join(tip)})
    return out
