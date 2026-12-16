#!/usr/bin/env python3
"""lane_board_console.py: what the Console key has been asked to carry (dollars today and this week, lanes on it now), for the lane board's Console Key gauge.

Use when: the Console Key gauge must say how much work sits on that key, not only that it answers (Jonathan, 11 Dec 2026: "Console Key just says ok, not how much has been delegated to it").

The gauge used to say "ok" and nothing else. This reads two things and adds them to it:
  - dollars today and this week, from the cost report the hub already has (console_cost_all.py, which holds the key itself; this file never
    reads, prints or passes a key, it only runs that script and parses the amounts in its output), cached an hour;
  - how many lanes that are working right now bill the Console key (the billing column of index.tsv, copied onto each lane record).
A failed cost read leaves the lane count and puts the reason on the line itself (the worker key's answer and the cost key's answer are two
different keys and the line names each); it never invents a number. No model reads anything here.
Tests: tests/test_lane_board_console.py (a fake cost script, made-up lanes)."""
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
INTERVAL = 3600
LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+\S+\s+\$([0-9][0-9,]*(?:\.[0-9]+)?)\s*$")
SCRIPT = Path.home() / ".claude" / "scripts" / "console_cost_all.py"


def week_start(now_ts):
    """The Monday (Eastern) of the week that holds now_ts, as YYYY-MM-DD."""
    day = datetime.fromtimestamp(now_ts, EASTERN).date()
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


def _reason(code):
    """The short reason for an HTTP answer: 401 and 403 are the key itself, anything else is the report."""
    if not code:
        return "the cost report failed"
    return ("cost key refused (HTTP %s)" if code.group(1) in ("401", "403") else "the cost report failed (HTTP %s)") % code.group(1)


def run_costs(since, script=None, runner=None):
    """-> (stdout, None) or (None, short reason). The script's stderr is read only for an HTTP code; no text from it is kept."""
    script = Path(script) if script else SCRIPT
    if not script.is_file():
        return None, "the cost report script is missing"
    try:
        r = (runner or subprocess.run)([sys.executable, "-I", str(script), since], capture_output=True, text=True, timeout=90, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None, "the cost report did not answer"
    if r.returncode == 2 and "no cost key" in (r.stderr or ""):
        return None, "no cost key on this machine"
    if r.returncode:
        blob = (r.stdout or "") + (r.stderr or "")
        return None, _reason(re.search(r"\b(401|403|429|5\d\d)\b", blob))
    if "HTTP Error" in (r.stdout or "") or "authentication_error" in (r.stdout or ""):
        return None, _reason(re.search(r"\b(401|403|429|5\d\d)\b", r.stdout))
    return r.stdout, None


def spend(now_ts, cache, full=False, script=None, runner=None):
    """-> {today, week, as_of, error}; cached an hour, a failed read keeps the last good numbers and says so."""
    store = cache.setdefault("console_spend", {}) if isinstance(cache, dict) else {}
    since = week_start(now_ts)
    good = isinstance(store.get("week"), (int, float)) and store.get("since") == since
    checked = store.get("checked_at")
    if not full and isinstance(checked, (int, float)) and 0 <= now_ts - checked < INTERVAL and (good or store.get("error")):
        return {k: store.get(k) for k in ("today", "week", "as_of", "error")}
    today = datetime.fromtimestamp(now_ts, timezone.utc).date().isoformat()
    out, why = run_costs(since, script, runner)
    if out is not None:
        day, week = parse_costs(out, today, since)
        store.clear()
        store.update({"today": day, "week": week, "since": since, "as_of": now_ts, "checked_at": now_ts, "error": ""})
    elif good:
        store.update({"checked_at": now_ts, "error": why})
    else:
        store.clear()
        store.update({"today": None, "week": None, "since": since, "as_of": None, "checked_at": now_ts, "error": why})
    return {k: store.get(k) for k in ("today", "week", "as_of", "error")}


def lanes_on_key(lanes):
    """Names of the working lanes whose billing is the Console key."""
    return sorted(l.get("name", "") for l in lanes or [] if l.get("billing") == "console" and l.get("group") == "working")


def money(value):
    return "$%.2f" % value if isinstance(value, (int, float)) else "?"


def when(ts):
    return datetime.fromtimestamp(ts, EASTERN).strftime("%a %-d %b, %-I:%M %p ET") if isinstance(ts, (int, float)) else ""


def load(now_ts, cache, lanes, console, full=False, script=None, runner=None):
    """Add `load`, `text` and `tip` to the gauge's console dict (None stays None)."""
    if not isinstance(console, dict):
        return console
    sp = spend(now_ts, cache, full=full, script=script, runner=runner)
    names = lanes_on_key(lanes)
    n = len(names)
    lane_text = "%d lane%s on it now" % (n, "" if n == 1 else "s")
    head = "worker key " + ("OK" if console.get("ok") else str(console.get("status_word", "?")).upper())
    if isinstance(sp.get("today"), (int, float)):
        text = "%s · today %s · this week %s · %s" % (head, money(sp["today"]), money(sp["week"]), lane_text)
    else:
        text = "%s · spend: %s · %s" % (head, sp.get("error") or "not read yet", lane_text)
    tip = ["Console worker key (the daily check): " + ("the last check passed" if console.get("ok") else "the last check said " + str(console.get("status_word"))),
           "Last probe: %s%s" % (when(console.get("as_of")), " (old)" if console.get("stale") else "")]
    if isinstance(sp.get("today"), (int, float)):
        tip.append("Spent today %s, this week %s (cost report, UTC days, as of %s)" % (money(sp["today"]), money(sp["week"]), when(sp.get("as_of"))))
    else:
        tip.append("Spend (cost key): " + (sp.get("error") or "not read yet"))
    tip.append("Lanes billing it now: " + (", ".join(names[:8]) + (" and %d more" % (n - 8) if n > 8 else "") if names else "none"))
    out = dict(console)
    out.update({"today": sp.get("today"), "week": sp.get("week"), "spend_error": sp.get("error") or "", "lanes_now": n,
                "text": text, "tip": "\n".join(tip)})
    return out
