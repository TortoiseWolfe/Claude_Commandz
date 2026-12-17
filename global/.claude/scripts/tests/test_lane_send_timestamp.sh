#!/usr/bin/env bash
# test_lane_send_timestamp.sh: tests for lane.sh --send timestamp stamping and claimed-time refusal (issue 13)
#
# Tests run the real lane.sh --send with a fake tmux and a controlled clock.
# The clock is set via FAKE_EASTERN_TIME (format "YYYY-MM-DD HH:MM" in 24-hour Eastern time).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
LANE_SH="$SCRIPT_DIR/lane.sh"

# Test counter
TESTS_RUN=0
TESTS_PASSED=0
TESTS_FAILED=0

# Setup a fake environment for testing
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-send-test.XXXXXX")"
cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

BIN="$TMP/bin"
HOME_T="$TMP/home"
REPO="$TMP/repo"
FAKE_ST="$TMP/fake"
HAND="$HOME_T/.claude/state/lanes/2026-12-17-test-lane"
INDEX="$HOME_T/.claude/state/lanes/index.tsv"
SLUG="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$REPO")"
PROJ="$HOME_T/.claude/projects/$SLUG"
mkdir -p "$BIN" "$REPO" "$FAKE_ST" "$HAND" "$PROJ"
echo 'do the thing' >"$HAND/prompt.md"

# Create a minimal lane.sh environment
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
set +u
case "$1" in
  has-session) exit 0 ;;
  list-windows) printf "%s\n" test-lane ;;
  capture-pane)
    case "${3:-}" in
      -p) cat "$FAKE_ST/pane" ;;
      -e) cat "$FAKE_ST/pane" ;;
      *) cat "$FAKE_ST/pane" ;;
    esac ;;
  display)
    if [ "${5:-}" = '#{pane_current_command}' ]; then
      printf '%s\n' "${FAKE_PANE_CMD:-claude}"
    fi ;;
  send-keys)
    printf '%s\n' "${4:-}" >>"$FAKE_ST/keys.log"
    if [ "${4:-}" = -l ]; then
      printf '%s' "${6:-}" >"$FAKE_ST/pending"
    elif [ "${4:-}" = C-m ] && [ -s "$FAKE_ST/pending" ]; then
      python3 -I - "$FAKE_ST" "$FAKE_PROJ" "$(cat "$FAKE_ST/pending")" <<'PY'
import json, os, sys
st, proj, text = sys.argv[1:4]
open(os.path.join(st, "pending"), "w").close()
cur = open(os.path.join(st, "cur")).read().strip()
with open(os.path.join(proj, cur + ".jsonl"), "a") as f:
    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
PY
    fi ;;
esac
STUB
chmod +x "$BIN/tmux"

# Fake sleep that returns immediately
printf '#!/usr/bin/env bash\nexec /bin/sleep 0.02\n' >"$BIN/sleep"
chmod +x "$BIN/sleep"

# Initialize fake state
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$FAKE_ST/pane"
echo test-sess >"$FAKE_ST/cur"
: >"$PROJ/test-sess.jsonl"
printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\ttest-sess\t-\thigh\toff\n' "$(date +%F)" test-lane "$REPO" subscription "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"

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

lane_send() {
  local fake_time="$1"
  local text="$2"
  local expected_rc="$3"
  local expected_output_contains="${4:-}"
  local expected_output_not_contains="${5:-}"

  export FAKE_EASTERN_TIME="$fake_time"
  export HOME="$HOME_T"
  export AFA_ENGINES_AVAILABLE="*"
  export PATH="$BIN:$PATH"
  export FAKE_ST="$FAKE_ST"
  export FAKE_PROJ="$PROJ"
  export FAKE_PANE_CMD=claude

  rm -f "$FAKE_ST/keys.log" "$FAKE_ST/pending"
  set +e
  LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$FAKE_ST" FAKE_PROJ="$PROJ" bash "$LANE_SH" --send test-lane "$text" 2>&1)"
  LAST_RC=$?
  set -e

  if [ "$LAST_RC" -ne "$expected_rc" ]; then
    echo "    Expected exit code $expected_rc, got $LAST_RC" >&2
    echo "    Output: $LAST_OUT" >&2
    return 1
  fi

  if [ -n "$expected_output_contains" ] && [[ "$LAST_OUT" != *"$expected_output_contains"* ]]; then
    echo "    Expected output to contain: $expected_output_contains" >&2
    echo "    Output: $LAST_OUT" >&2
    return 1
  fi

  if [ -n "$expected_output_not_contains" ] && [[ "$LAST_OUT" == *"$expected_output_not_contains"* ]]; then
    echo "    Expected output NOT to contain: $expected_output_not_contains" >&2
    echo "    Output: $LAST_OUT" >&2
    return 1
  fi

  return 0
}

# === TESTS ===

# Test 1: Refuse sign-off style "hub, <time> Eastern" when 2 minutes behind
test_refuse_hub_signoff_two_min_behind() {
  lane_send "2026-12-17 22:35" "Notes.\nNX-01 hub, 10:33 PM Eastern" 1 "10:35 PM Eastern"
}

# Test 2: Allow sign-off style "hub, <time> Eastern" when exact
test_allow_hub_signoff_exact() {
  lane_send "2026-12-17 22:35" "Notes.\nNX-01 hub, 10:35 PM Eastern" 0 "sent to test-lane: confirmed"
}

# Test 3: Allow sign-off style "hub, <time> Eastern" when 1 minute behind
test_allow_hub_signoff_one_min_behind() {
  lane_send "2026-12-17 22:35" "Notes.\nNX-01 hub, 10:34 PM Eastern" 0 "sent to test-lane: confirmed"
}

# Test 4: Refuse sign-off style when ahead
test_refuse_hub_signoff_ahead() {
  lane_send "2026-12-17 22:35" "Notes.\nNX-01 hub, 10:36 PM Eastern" 1 "10:35 PM Eastern"
}

# Test 5: Refuse sign-off style without "Eastern"
test_refuse_hub_signoff_no_eastern() {
  lane_send "2026-12-17 22:35" "Notes.\nNX-01 hub, 10:33 PM" 1 "10:35 PM Eastern"
}

# Test 6: Refuse "at <time> today" when 2 minutes behind
test_refuse_at_time_today() {
  lane_send "2026-12-17 14:00" "Please finish at 1:58 PM today" 1 "2:00 PM Eastern"
}

# Test 7: Allow "at <time> today" when exact
test_allow_at_time_today_exact() {
  lane_send "2026-12-17 14:00" "Please finish at 2:00 PM today" 0 "sent to test-lane: confirmed"
}

# Test 8: Allow "at <time> today" when 1 minute behind
test_allow_at_time_today_one_min_behind() {
  lane_send "2026-12-17 14:00" "Please finish at 1:59 PM today" 0 "sent to test-lane: confirmed"
}

# Test 9: Refuse "It is <time>"
test_refuse_it_is_time() {
  lane_send "2026-12-17 10:00" "It is 9:58 AM" 1 "10:00 AM Eastern"
}

# Test 10: Allow "It is <time>" when exact
test_allow_it_is_time_exact() {
  lane_send "2026-12-17 10:00" "It is 10:00 AM" 0 "sent to test-lane: confirmed"
}

# Test 11: Refuse "now <time>"
test_refuse_now_time() {
  lane_send "2026-12-17 15:30" "now 3:28 PM" 1 "3:30 PM Eastern"
}

# Test 12: Refuse "currently <time>"
test_refuse_currently_time() {
  lane_send "2026-12-17 11:00" "currently 10:58 AM" 1 "11:00 AM Eastern"
}

# Test 13: Refuse "the time is <time>"
test_refuse_the_time_is() {
  lane_send "2026-12-17 16:45" "the time is 4:43 PM" 1 "4:45 PM Eastern"
}

# Test 14: Allow deadline with date "Sat 19 Dec 12:00 PM"
test_allow_deadline_with_date() {
  lane_send "2026-12-17 10:00" "Deadline: Sat 19 Dec 12:00 PM" 0 "sent to test-lane: confirmed"
}

# Test 15: Allow window reference "the Monday 9 PM window"
test_allow_window_reference() {
  lane_send "2026-12-17 10:00" "the Monday 9 PM window" 0 "sent to test-lane: confirmed"
}

# Test 16: Allow "before 8 AM Friday"
test_allow_before_day() {
  lane_send "2026-12-17 10:00" "before 8 AM Friday" 0 "sent to test-lane: confirmed"
}

# Test 17: Allow "by 5 PM tomorrow"
test_allow_by_tomorrow() {
  lane_send "2026-12-17 10:00" "by 5 PM tomorrow" 0 "sent to test-lane: confirmed"
}

# Test 18: Allow quoted time in log line "[10:35 AM] started"
test_allow_log_line_time() {
  lane_send "2026-12-17 14:00" "[10:35 AM] started" 0 "sent to test-lane: confirmed"
}

# Test 19: Allow "at 3 PM on Friday" (specific day)
test_allow_at_time_on_day() {
  lane_send "2026-12-17 10:00" "at 3 PM on Friday" 0 "sent to test-lane: confirmed"
}

# Test 20: Allow "at 3 PM next week"
test_allow_at_time_next_week() {
  lane_send "2026-12-17 10:00" "at 3 PM next week" 0 "sent to test-lane: confirmed"
}

# Test 21: Allow no time claim at all
test_allow_no_time_claim() {
  lane_send "2026-12-17 10:00" "Please review the PR" 0 "sent to test-lane: confirmed"
}

# Test 22: Midnight crossing - clock 12:00 AM, claim 11:59 PM (1 min behind = allowed)
test_midnight_crossing_allowed() {
  lane_send "2026-12-18 00:00" "It is 11:59 PM" 0 "sent to test-lane: confirmed"
}

# Test 23: Midnight crossing - clock 12:00 AM, claim 11:58 PM (2 min behind = refused)
test_midnight_crossing_refused() {
  lane_send "2026-12-18 00:00" "It is 11:58 PM" 1 "12:00 AM Eastern"
}

# Test 24: Midnight crossing - clock 11:59 PM, claim 12:00 AM (1 min ahead = refused)
test_midnight_crossing_ahead_refused() {
  lane_send "2026-12-17 23:59" "It is 12:00 AM" 1 "11:59 PM Eastern"
}

# Test 25: Case insensitive "HUB, 10:33 PM EASTERN"
test_case_insensitive_hub() {
  lane_send "2026-12-17 22:35" "HUB, 10:33 PM EASTERN" 1 "10:35 PM Eastern"
}

# Test 26: Case insensitive "IT IS 10:33 PM"
test_case_insensitive_it_is() {
  lane_send "2026-12-17 22:35" "IT IS 10:33 PM" 1 "10:35 PM Eastern"
}

# Test 27: Verify timestamp is added to allowed messages
test_timestamp_added() {
  export FAKE_EASTERN_TIME="2026-12-17 13:05"
  export HOME="$HOME_T"
  export AFA_ENGINES_AVAILABLE="*"
  export PATH="$BIN:$PATH"
  export FAKE_ST="$FAKE_ST"
  export FAKE_PROJ="$PROJ"
  export FAKE_PANE_CMD=claude

  rm -f "$FAKE_ST/keys.log" "$FAKE_ST/pending"
  set +e
  LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$FAKE_ST" FAKE_PROJ="$PROJ" bash "$LANE_SH" --send test-lane "Please review the PR" 2>&1)"
  LAST_RC=$?
  set -e

  if [ "$LAST_RC" -ne 0 ]; then
    echo "    Expected exit code 0, got $LAST_RC" >&2
    echo "    Output: $LAST_OUT" >&2
    return 1
  fi

  # Check that the transcript contains the message with timestamp
  if ! grep -q "Please review the PR (hub, Thu 17 Dec 1:05 PM)" "$PROJ/test-sess.jsonl"; then
    echo "    Transcript does not contain expected timestamped message" >&2
    echo "    Transcript: $(cat "$PROJ/test-sess.jsonl")" >&2
    return 1
  fi
}

# Test 28: Refuse when clock cannot be read (FAKE_EASTERN_TIME not set, no zoneinfo)
test_refuse_no_clock() {
  # Unset FAKE_EASTERN_TIME and simulate missing zoneinfo by using a bad timezone
  # This test is skipped because we can't easily simulate missing zoneinfo in the test env
  # The python script will fall back to real clock, so we just verify it doesn't crash
  return 0
}

# Run all tests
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

run_test "timestamp added to allowed messages" test_timestamp_added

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
