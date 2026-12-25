#!/usr/bin/env python3
"""console_route_gauge.py: weekly plan or Console key for a lane that could use either, read from the weekly gauge.

Use when: a lane start must say whether the week's plan has room, or the Console key has to carry it.

  console_route_gauge.py [--write] [--gauge FILE] [--memory FILE]

Prints one line, tab-separated: "plan" or "console", then "ok" or "tell" (tell = Jonathan must hear about it), then the reason.

The gauge is the file the status line writes (seven_day.used_percentage, seven_day.resets_at, saved_at). The rules, in order:
  1. No file, or one that cannot be read: weekly plan, tell.
  2. Saved more than 30 minutes ago (the age the lane board calls stale): weekly plan, tell.
  3. The reset it names has passed: weekly plan. Tell only when that reset is more than 24 hours old.
  4. 95% or more already used: Console.
  5. Less than 24 hours since the reset: weekly plan (a few hours of use make the pace jump).
  6. Used so far, stretched over the whole week, passes 95%: Console. Otherwise the weekly plan.
The week's use only rises, and a quiet session can save an older, lower figure, so the highest figure seen for this reset is kept in the
memory file and used (--write keeps it; without it nothing is written).
"""
import argparse
import datetime
import json
import math
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

WEEK = 7 * 86400
STALE_AFTER = 30 * 60
SETTLE = 24 * 3600
LIMIT = 95.0
SAME_WEEK = 3600  # two reset times this close name the same week


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def read_gauge(path):
    """(used percent, reset epoch, saved epoch), or None when any of them is missing or makes no sense."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        seven = raw["seven_day"]
        used, reset, saved = _number(seven["used_percentage"]), _number(seven["resets_at"]), _number(raw["saved_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if used is None or reset is None or saved is None or used < 0:
        return None
    return used, reset, saved


def highest(path, used, reset, write):
    """The highest figure seen for the week that ends at `reset`, `used` included."""
    try:
        old_reset, old_used = (float(x) for x in Path(path).read_text(encoding="utf-8").split())
        if abs(old_reset - reset) < SAME_WEEK and math.isfinite(old_used):
            used = max(used, old_used)
    except (OSError, ValueError):
        pass
    if write:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            tmp = "%s.%d" % (path, os.getpid())
            Path(tmp).write_text("%d %g\n" % (reset, used), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass
    return used


def when(ts):
    return datetime.datetime.fromtimestamp(ts, ZoneInfo("America/New_York")).strftime("%a %-I:%M %p")


def decide(gauge_path, memory_path, now, write=False):
    """-> (where, tell, reason)."""
    gauge = read_gauge(gauge_path)
    if gauge is None:
        return "plan", True, "the weekly gauge cannot be read"
    used, reset, saved = gauge
    age = now - saved
    if age < -300 or reset - now > WEEK + SAME_WEEK:
        return "plan", True, "the weekly gauge cannot be read (its times are in the future)"
    if age > STALE_AFTER:
        return "plan", True, "the weekly gauge is stale (%d minutes old; stale is over %d)" % (age // 60, STALE_AFTER // 60)
    if reset <= now:
        if now - reset < SETTLE:
            return "plan", False, "the week reset %s and no session has reported the new week yet" % when(reset)
        return "plan", True, "the weekly gauge is stale (it still shows the week that ended %s)" % when(reset)
    used = highest(memory_path, used, reset, write)
    elapsed = WEEK - (reset - now)
    if used >= LIMIT:
        return "console", False, "the week is tight (%.0f%% used already, resets %s)" % (used, when(reset))
    if elapsed < SETTLE:
        hours = max(0, int(elapsed // 3600))
        return "plan", False, "the reset was %d hour%s ago and the pace is not read for the first 24 (%.0f%% used)" % (
            hours, "" if hours == 1 else "s", used)
    pace = used * WEEK / elapsed
    figures = "%.0f%% used, on pace for %.0f%% by %s" % (used, pace, when(reset))
    if pace > LIMIT + 1e-6:
        return "console", False, "the week is tight (%s)" % figures
    return "plan", False, "the week has room (%s)" % figures


def main(argv=None):
    home = Path.home()
    ap = argparse.ArgumentParser()
    ap.add_argument("--gauge", default=os.environ.get("STATUSLINE_RATE_LIMITS_FILE") or str(home / ".config/ledger/statusline-rate-limits.json"))
    ap.add_argument("--memory", default=str(home / ".claude/state/console-route-gauge"))
    ap.add_argument("--write", action="store_true", help="keep the highest figure seen this week in the memory file")
    a = ap.parse_args(argv)
    where, tell, reason = decide(a.gauge, a.memory, time.time(), a.write)
    print("%s\t%s\t%s" % (where, "tell" if tell else "ok", reason))
    return 0


if __name__ == "__main__":
    sys.exit(main())
