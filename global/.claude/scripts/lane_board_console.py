#!/usr/bin/env python3
"""lane_board_console.py: what the Console key has been asked to carry (dollars today and this week, lanes on it now), for the lane board's Console Key gauge.

Use when: the Console Key gauge must say how much work sits on that key, not only that it answers (Jonathan, 11 Dec 2026: "Console Key just says ok, not how much has been delegated to it").

The gauge used to say "ok" and nothing else. This reads two things and adds them to it:
  - dollars today and this week, from the cost report the hub already has (console_cost_all.py, which holds the key itself; this file never
    reads, prints or passes a key, it only runs that script and parses the amounts in its output), cached an hour;
  - how many lanes that are working right now bill the Console key (the billing column of index.tsv, copied onto each lane record).
A failed cost read leaves the lane count and puts the reason on the line itself (the worker key's answer and the Admin key's answer are two
different keys and the line names each); it never invents a number. The cost report takes only an Admin key: with none saved the line says
"needs an Admin key (none saved)"; a saved key that is not an Admin key and that the Console now refuses (HTTP 401 on one plain check) says the old
key no longer works and a new Admin key is needed; a 401 or 403 on an Admin key gets its own wording. The spend check keeps its own checked_at, apart from
the worker probe's age. No model reads anything here.
Tests: tests/test_lane_board_console.py (a fake cost script, made-up lanes)."""
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
INTERVAL = 3600
SPEND_KEYS = ("today", "week", "as_of", "error", "checked_at", "key_source", "key_admin", "key_check")
LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2})\s+\S+\s+\$([0-9][0-9,]*(?:\.[0-9]+)?)\s*$")
SCRIPT = Path.home() / ".claude" / "scripts" / "console_cost_all.py"


def week_start(now_ts):
    """The Monday (Eastern) of the week that holds now_ts, as YYYY-MM-DD."""
    day = datetime.fromtimestamp(now_ts, EASTERN).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def parse_costs(text, today, since):
    """-> (today dollars, week dollars) from the per-hour lines 'YYYY-MM-DDTHH  <workspace>  $x.xx'.
    The report's hour buckets are UTC hours; we sum those whose Eastern date matches today/since."""
    day_total, week_total, seen = 0.0, 0.0, 0
    for raw in (text or "").splitlines():
        m = LINE.match(raw.strip())
        if not m:
            continue
        seen += 1
        amount = float(m.group(2).replace(",", ""))
        bucket_hour_utc = m.group(1)  # "YYYY-MM-DDTHH"
        # Convert UTC hour to Eastern date
        utc_dt = datetime.strptime(bucket_hour_utc, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
        eastern_date = utc_dt.astimezone(EASTERN).date().isoformat()
        if eastern_date >= since:
            week_total += amount
        if eastern_date == today:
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
    """-> {today, week, as_of, error, checked_at, key_source, key_admin}; cached an hour, a failed read keeps the last good numbers and says so.
    checked_at is when the spend check itself last ran (apart from the worker probe's age); key_source and key_admin are the words only."""
    store = cache.setdefault("console_spend", {}) if isinstance(cache, dict) else {}
    since = week_start(now_ts)
    good = isinstance(store.get("week"), (int, float)) and store.get("since") == since
    checked = store.get("checked_at")
    if not full and isinstance(checked, (int, float)) and 0 <= now_ts - checked < INTERVAL and (good or store.get("error")):
        return {k: store.get(k) for k in SPEND_KEYS}
    today = datetime.fromtimestamp(now_ts, EASTERN).date().isoformat()
    out, why, facts = run_costs(since, script, runner)
    keyed = {"key_source": facts.get("source", ""), "key_admin": facts.get("admin", ""), "key_check": facts.get("check", "")}
    if out is not None:
        day, week = parse_costs(out, today, since)
        store.clear()
        store.update({"today": day, "week": week, "since": since, "as_of": now_ts, "checked_at": now_ts, "error": "", **keyed})
    elif good:
        store.update({"checked_at": now_ts, "error": why, **keyed})
    else:
        store.clear()
        store.update({"today": None, "week": None, "since": since, "as_of": None, "checked_at": now_ts, "error": why, **keyed})
    return {k: store.get(k) for k in SPEND_KEYS}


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
        tip.append("Spent today %s, this week %s (cost report, hourly UTC buckets summed by Eastern date, as of %s)" % (money(sp["today"]), money(sp["week"]), when(sp.get("as_of"))))
    else:
        tip.append("Spend (Admin key): " + (sp.get("error") or "not read yet"))
    if sp.get("key_source"):
        tip.append("Key used for spend: %s; an Admin key: %s%s (never the value)" % (
            sp["key_source"], sp.get("key_admin") or "?", "; plain check HTTP " + sp["key_check"] if str(sp.get("key_check") or "").isdigit() else ""))
    if isinstance(sp.get("checked_at"), (int, float)):
        tip.append("Spend last checked: " + when(sp["checked_at"]))
    tip.append("Lanes billing it now: " + (", ".join(names[:8]) + (" and %d more" % (n - 8) if n > 8 else "") if names else "none"))
    out = dict(console)
    out.update({"today": sp.get("today"), "week": sp.get("week"), "spend_error": sp.get("error") or "", "spend_checked_at": sp.get("checked_at"),
                "key_source": sp.get("key_source") or "", "key_admin": sp.get("key_admin") or "", "key_check": sp.get("key_check") or "", "lanes_now": n,
                "text": text, "tip": "\n".join(tip)})
    return out
