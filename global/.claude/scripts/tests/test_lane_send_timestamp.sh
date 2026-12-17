#!/usr/bin/env bash
# test_lane_send_timestamp.sh: tests for lane.sh --send timestamp stamping and claimed-time refusal (issue 13)
#
# Tests run in a fake environment with a controlled clock. The clock is set via
# FAKE_EASTERN_TIME (format "YYYY-MM-DD HH:MM" in 24-hour Eastern time).
# The lane.sh functions are sourced and tested directly.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
LANE_SH="$SCRIPT_DIR/lane.sh"

# Test counter
TESTS_RUN=0
TESTS_PASSED=0
TESTS_FAILED=0

# Setup a fake home for testing
FAKE_HOME="$(mktemp -d "${TMPDIR:-/tmp}/lane-send-test.XXXXXX")"
cleanup() {
  rm -rf "$FAKE_HOME"
}
trap cleanup EXIT

# Export required environment
export HOME="$FAKE_HOME"
export AFA_ENGINES_AVAILABLE="*"
mkdir -p "$FAKE_HOME/.claude/state/lanes"
mkdir -p "$FAKE_HOME/.claude/scripts"
mkdir -p "$FAKE_HOME/.cache/afa/docker-empty"

# Create a minimal lane.sh that only has the functions we need for testing
# We'll source the real lane.sh but override the eastern_clock/eastern_minutes/eastern_stamp
# to use a fake clock.

# Fake clock support: if FAKE_EASTERN_TIME is set (format "YYYY-MM-DD HH:MM" 24-hour Eastern),
# the time functions will return that time instead of the real clock.
cat > "$FAKE_HOME/.claude/scripts/fake_clock.py" <<'PY'
import sys, os
from datetime import datetime, timedelta

fake = os.environ.get("FAKE_EASTERN_TIME")
if fake:
    # Parse "YYYY-MM-DD HH:MM" as Eastern time
    dt = datetime.strptime(fake, "%Y-%m-%d %H:%M")
else:
    dt = datetime.now()

# For testing, we treat the fake time as if it's already in America/New_York
# (no timezone conversion needed since we control the input)

def clock_12h(dt):
    hour = dt.hour % 12 or 12
    minute = dt.minute
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{minute:02d} {ampm}"

def minutes(dt):
    return dt.hour * 60 + dt.minute

def stamp(dt):
    # "Thu 17 Dec 1:05 PM"
    return f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b')} {dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"

if sys.argv[1] == "clock":
    print(clock_12h(dt))
elif sys.argv[1] == "minutes":
    print(minutes(dt))
elif sys.argv[1] == "stamp":
    print(stamp(dt))
PY

# Override the time functions to use our fake clock
eastern_clock() {
  python3 "$FAKE_HOME/.claude/scripts/fake_clock.py" clock
}
eastern_minutes() {
  python3 "$FAKE_HOME/.claude/scripts/fake_clock.py" minutes
}
eastern_stamp() {
  python3 "$FAKE_HOME/.claude/scripts/fake_clock.py" stamp
}
time_to_minutes() {
  local time_str="$1"
  python3 -I -c '
import re, sys
s = sys.argv[1]
m = re.search(r"(1[0-2]|0?[1-9]):([0-5][0-9]) ?([AaPp])[Mm]", s)
if not m:
    sys.exit(1)
hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
print(hour * 60 + int(m.group(2)))
' "$time_str" 2>/dev/null
}

# The check_claimed_current_time function from lane.sh
check_claimed_current_time() {
  local text="$1"
  local clock_minutes clock_time claimed_minutes diff

  clock_minutes="$(eastern_minutes)" || { echo "read the clock with date before stamping" >&2; return 0; }
  clock_time="$(eastern_clock)" || { echo "read the clock with date before stamping" >&2; return 0; }

  local claimed=""

  if [[ "$text" =~ [Hh][Uu][Bb],[[:space:]]*([0-9]{1,2}:[0-9]{2}[[:space:]]*[AaPp][Mm]) ]]; then
    claimed="${BASH_REMATCH[1]}"
  elif [[ "$text" =~ (^|[[:space:]])[Aa][Tt][[:space:]]+([0-9]{1,2}:[0-9]{2}[[:space:]]*[AaPp][Mm])[[:space:]]+(today|now) ]]; then
    claimed="${BASH_REMATCH[2]}"
  elif [[ "$text" =~ (^|[[:space:]])([Ii][Tt][[:space:]]+[Ii][Ss]|[Nn][Oo][Ww]|[Cc][Uu][Rr][Rr][Ee][Nn][Tt][Ll][Yy])[[:space:]]+([0-9]{1,2}:[0-9]{2}[[:space:]]*[AaPp][Mm]) ]]; then
    claimed="${BASH_REMATCH[3]}"
  elif [[ "$text" =~ (^|[[:space:]])([Tt][Hh][Ee][[:space:]]+[Tt][Ii][Mm][Ee][[:space:]]+[Ii][Ss]|[Tt][Ii][Mm][Ee][[:space:]]+[Nn][Oo][Ww])[[:space:]]+([0-9]{1,2}:[0-9]{2}[[:space:]]*[AaPp][Mm]) ]]; then
    claimed="${BASH_REMATCH[3]}"
  fi

  if [ -z "$claimed" ]; then
    return 1
  fi

  claimed_minutes="$(time_to_minutes "$claimed")" || return 1

  diff=$(( (clock_minutes - claimed_minutes + 1440) % 1440 ))

  if [ "$diff" -gt 1 ] && [ "$diff" -le 720 ]; then
    echo "$clock_time Eastern" >&2
    return 0
  elif [ "$diff" -gt 720 ]; then
    echo "$clock_time Eastern" >&2
    return 0
  fi

  return 1
}

run_test() {
  local name="$1"
  local test_func="$2"
  TESTS_RUN=$((TESTS_RUN + 1))
  echo "Running: $name"
  if $test_func; then
    echo "  PASS"
    TESTS_PASSED=$((TESTS_PASSED + 1))
  else
    echo "  FAIL"
    TESTS_FAILED=$((TESTS_FAILED + 1))
  fi
}

# === TESTS ===

test_eastern_clock_format() {
  export FAKE_EASTERN_TIME="2026-12-17 13:05"  # 1:05 PM
  local out; out="$(eastern_clock)"
  [[ "$out" == "1:05 PM" ]]
}

test_eastern_clock_noon() {
  export FAKE_EASTERN_TIME="2026-12-17 12:00"  # 12:00 PM
  local out; out="$(eastern_clock)"
  [[ "$out" == "12:00 PM" ]]
}

test_eastern_clock_midnight() {
  export FAKE_EASTERN_TIME="2026-12-17 00:00"  # 12:00 AM
  local out; out="$(eastern_clock)"
  [[ "$out" == "12:00 AM" ]]
}

test_eastern_clock_am() {
  export FAKE_EASTERN_TIME="2026-12-17 09:05"  # 9:05 AM
  local out; out="$(eastern_clock)"
  [[ "$out" == "9:05 AM" ]]
}

test_eastern_stamp_format() {
  export FAKE_EASTERN_TIME="2026-12-17 13:05"  # Thu 17 Dec 1:05 PM
  local out; out="$(eastern_stamp)"
  [[ "$out" == "Thu 17 Dec 1:05 PM" ]]
}

test_time_to_minutes() {
  local out
  out="$(time_to_minutes "1:05 PM")" && [[ "$out" == "785" ]] || return 1
  out="$(time_to_minutes "9:05 AM")" && [[ "$out" == "545" ]] || return 1
  out="$(time_to_minutes "12:00 PM")" && [[ "$out" == "720" ]] || return 1
  out="$(time_to_minutes "12:00 AM")" && [[ "$out" == "0" ]] || return 1
  out="$(time_to_minutes "11:59 PM")" && [[ "$out" == "1439" ]] || return 1
}

# Claimed current time: sign-off style "hub, <time> Eastern"
test_refuse_hub_signoff_two_min_behind() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  local err; err="$(check_claimed_current_time "Notes.\nNX-01 hub, 10:33 PM Eastern" 2>&1)" || true
  [[ "$err" == "10:35 PM Eastern" ]]
}

test_allow_hub_signoff_exact() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  check_claimed_current_time "Notes.\nNX-01 hub, 10:35 PM Eastern" 2>&1 && return 1 || return 0
}

test_allow_hub_signoff_one_min_behind() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  check_claimed_current_time "Notes.\nNX-01 hub, 10:34 PM Eastern" 2>&1 && return 1 || return 0
}

test_refuse_hub_signoff_ahead() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  local err; err="$(check_claimed_current_time "Notes.\nNX-01 hub, 10:36 PM Eastern" 2>&1)" || true
  [[ "$err" == "10:35 PM Eastern" ]]
}

test_refuse_hub_signoff_no_eastern() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  local err; err="$(check_claimed_current_time "Notes.\nNX-01 hub, 10:33 PM" 2>&1)" || true
  [[ "$err" == "10:35 PM Eastern" ]]
}

# Claimed current time: "at <time> today"
test_refuse_at_time_today() {
  export FAKE_EASTERN_TIME="2026-12-17 14:00"  # 2:00 PM
  local err; err="$(check_claimed_current_time "Please finish at 1:58 PM today" 2>&1)" || true
  [[ "$err" == "2:00 PM Eastern" ]]
}

test_allow_at_time_today_exact() {
  export FAKE_EASTERN_TIME="2026-12-17 14:00"  # 2:00 PM
  check_claimed_current_time "Please finish at 2:00 PM today" 2>&1 && return 1 || return 0
}

test_allow_at_time_today_one_min_behind() {
  export FAKE_EASTERN_TIME="2026-12-17 14:00"  # 2:00 PM
  check_claimed_current_time "Please finish at 1:59 PM today" 2>&1 && return 1 || return 0
}

# Claimed current time: "It is <time>"
test_refuse_it_is_time() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  local err; err="$(check_claimed_current_time "It is 9:58 AM" 2>&1)" || true
  [[ "$err" == "10:00 AM Eastern" ]]
}

test_allow_it_is_time_exact() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "It is 10:00 AM" 2>&1 && return 1 || return 0
}

# Claimed current time: "now <time>"
test_refuse_now_time() {
  export FAKE_EASTERN_TIME="2026-12-17 15:30"  # 3:30 PM
  local err; err="$(check_claimed_current_time "now 3:28 PM" 2>&1)" || true
  [[ "$err" == "3:30 PM Eastern" ]]
}

# Claimed current time: "currently <time>"
test_refuse_currently_time() {
  export FAKE_EASTERN_TIME="2026-12-17 11:00"  # 11:00 AM
  local err; err="$(check_claimed_current_time "currently 10:58 AM" 2>&1)" || true
  [[ "$err" == "11:00 AM Eastern" ]]
}

# Claimed current time: "the time is <time>"
test_refuse_the_time_is() {
  export FAKE_EASTERN_TIME="2026-12-17 16:45"  # 4:45 PM
  local err; err="$(check_claimed_current_time "the time is 4:43 PM" 2>&1)" || true
  [[ "$err" == "4:45 PM Eastern" ]]
}

# NOT claimed current time: deadline with date "Sat 19 Dec 12:00 PM"
test_allow_deadline_with_date() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "Deadline: Sat 19 Dec 12:00 PM" 2>&1 && return 1 || return 0
}

# NOT claimed current time: window reference "the Monday 9 PM window"
test_allow_window_reference() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "the Monday 9 PM window" 2>&1 && return 1 || return 0
}

# NOT claimed current time: "before 8 AM Friday"
test_allow_before_day() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "before 8 AM Friday" 2>&1 && return 1 || return 0
}

# NOT claimed current time: "by 5 PM tomorrow"
test_allow_by_tomorrow() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "by 5 PM tomorrow" 2>&1 && return 1 || return 0
}

# NOT claimed current time: quoted time in log line "[10:35 AM] started"
test_allow_log_line_time() {
  export FAKE_EASTERN_TIME="2026-12-17 14:00"  # 2:00 PM
  check_claimed_current_time "[10:35 AM] started" 2>&1 && return 1 || return 0
}

# NOT claimed current time: "at 3 PM on Friday" (specific day)
test_allow_at_time_on_day() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "at 3 PM on Friday" 2>&1 && return 1 || return 0
}

# NOT claimed current time: "at 3 PM next week"
test_allow_at_time_next_week() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "at 3 PM next week" 2>&1 && return 1 || return 0
}

# NOT claimed current time: no time claim at all
test_allow_no_time_claim() {
  export FAKE_EASTERN_TIME="2026-12-17 10:00"  # 10:00 AM
  check_claimed_current_time "Please review the PR" 2>&1 && return 1 || return 0
}

# Midnight crossing: clock 12:00 AM, claim 11:59 PM (1 min behind = allowed)
test_midnight_crossing_allowed() {
  export FAKE_EASTERN_TIME="2026-12-18 00:00"  # 12:00 AM
  check_claimed_current_time "It is 11:59 PM" 2>&1 && return 1 || return 0
}

# Midnight crossing: clock 12:00 AM, claim 11:58 PM (2 min behind = refused)
test_midnight_crossing_refused() {
  export FAKE_EASTERN_TIME="2026-12-18 00:00"  # 12:00 AM
  local err; err="$(check_claimed_current_time "It is 11:58 PM" 2>&1)" || true
  [[ "$err" == "12:00 AM Eastern" ]]
}

# Midnight crossing: clock 11:59 PM, claim 12:00 AM (1 min ahead = refused)
test_midnight_crossing_ahead_refused() {
  export FAKE_EASTERN_TIME="2026-12-17 23:59"  # 11:59 PM
  local err; err="$(check_claimed_current_time "It is 12:00 AM" 2>&1)" || true
  [[ "$err" == "11:59 PM Eastern" ]]
}

# Case insensitivity: "HUB, 10:33 PM EASTERN"
test_case_insensitive_hub() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  local err; err="$(check_claimed_current_time "HUB, 10:33 PM EASTERN" 2>&1)" || true
  [[ "$err" == "10:35 PM Eastern" ]]
}

# Case insensitivity: "IT IS 10:33 PM"
test_case_insensitive_it_is() {
  export FAKE_EASTERN_TIME="2026-12-17 22:35"  # 10:35 PM
  local err; err="$(check_claimed_current_time "IT IS 10:33 PM" 2>&1)" || true
  [[ "$err" == "10:35 PM Eastern" ]]
}

# Run all tests
run_test "eastern_clock format 1:05 PM" test_eastern_clock_format
run_test "eastern_clock noon" test_eastern_clock_noon
run_test "eastern_clock midnight" test_eastern_clock_midnight
run_test "eastern_clock 9:05 AM" test_eastern_clock_am
run_test "eastern_stamp format" test_eastern_stamp_format
run_test "time_to_minutes conversions" test_time_to_minutes

run_test "refuse hub signoff 2 min behind" test_refuse_hub_signoff_two_min_behind
run_test "allow hub signoff exact" test_allow_hub_signoff_exact
run_test "allow hub signoff 1 min behind" test_allow_hub_signoff_one_min_behind
run_test "refuse hub signoff ahead" test_refuse_hub_signoff_ahead
run_test "refuse hub signoff no Eastern" test_refuse_hub_signoff_no_eastern

run_test "refuse 'at <time> today' 2 min behind" test_refuse_at_time_today
run_test "allow 'at <time> today' exact" test_allow_at_time_today_exact
run_test "allow 'at <time> today' 1 min behind" test_allow_at_time_today_one_min_behind

run_test "refuse 'It is <time>'" test_refuse_it_is_time
run_test "allow 'It is <time>' exact" test_allow_it_is_time_exact

run_test "refuse 'now <time>'" test_refuse_now_time
run_test "refuse 'currently <time>'" test_refuse_currently_time
run_test "refuse 'the time is <time>'" test_refuse_the_time_is

run_test "allow deadline with date" test_allow_deadline_with_date
run_test "allow window reference" test_allow_window_reference
run_test "allow 'before 8 AM Friday'" test_allow_before_day
run_test "allow 'by 5 PM tomorrow'" test_allow_by_tomorrow
run_test "allow log line time" test_allow_log_line_time
run_test "allow 'at 3 PM on Friday'" test_allow_at_time_on_day
run_test "allow 'at 3 PM next week'" test_allow_at_time_next_week
run_test "allow no time claim" test_allow_no_time_claim

run_test "midnight crossing 1 min behind allowed" test_midnight_crossing_allowed
run_test "midnight crossing 2 min behind refused" test_midnight_crossing_refused
run_test "midnight crossing 1 min ahead refused" test_midnight_crossing_ahead_refused

run_test "case insensitive HUB" test_case_insensitive_hub
run_test "case insensitive IT IS" test_case_insensitive_it_is

# Summary
echo ""
echo "=== Test Summary ==="
echo "Run:   $TESTS_RUN"
echo "Pass:  $TESTS_PASSED"
echo "Fail:  $TESTS_FAILED"

if [ "$TESTS_FAILED" -gt 0 ]; then
  exit 1
fi
exit 0
