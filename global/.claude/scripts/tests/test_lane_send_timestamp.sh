#!/usr/bin/env bash
# test_lane_send_timestamp.sh: lane.sh --send stamps the clock itself and refuses a wrong sign-off time (issue 13, second half).
#
# Every case runs the real `lane.sh --send` (through a symlinked copy of the scripts folder, so lane.sh finds the hook at ../hooks/).
# Only the window-typing step is stubbed: a fake `tmux` that writes what would be typed into a fake transcript.
# The clock reaches the real hook through its --now argument, which only the hook's CLI entry reads. The test's hooks/draft-time-guard.py
# is a two-line wrapper that adds `--now "<fake time>"` and runs the real hook. lane.sh and the hook read no environment variable for the
# clock, and the last tests prove the hook ignores FAKE_EASTERN_TIME.
#
# WHICH SHAPES COUNT AS A CLAIMED CURRENT TIME (the only thing --send may refuse), and why:
#   A sign-off that ENDS the message: "<NX-01 or NCC-74656> hub, <time> Eastern". The hub signs its notes this way and types the time
#   from memory, which is the slip that failed five times. draft-time-guard.py's SIGNOFF_RE and check() decide it (one parser); a time
#   more than 1 minute behind the clock, or any time ahead of it, is refused, and so is a sign-off with no time in it.
# SHAPES THAT ARE NEVER REFUSED, and why:
#   - a deadline or window ("at 5:00 PM today", "Sat 19 Dec 12:00 PM", "the Monday 9 PM window", "before 8 AM Friday", "by 5 PM tomorrow"):
#     it names a time that is meant to differ from the clock;
#   - "It is 12:00 PM Sat 19 Dec", "Window is now 9:00 PM Monday", "now 3:28 PM": a time with a day or window is a plan, and the plain
#     "it is 3:28 PM" has no sign-off, so there is nothing to compare (a false refusal costs more than a missed stamp);
#   - a quoted or older sign-off ('Your report said "NCC-74656 hub, 1:10 PM Eastern"') or one followed by more text: it is somebody's
#     old note, not this message's own signature;
#   - "Tell the hub, 9:00 AM Saturday works": "hub," with no machine name and no "Eastern" is prose;
#   - a log line ("[10:35 AM] started") and a message with no time at all.
# A clock that cannot be read sends the message as it is, without a stamp.
#
# No test here skips itself: the summary prints "Skipped: 0" and the file exits 1 when a test fails.

set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
REAL_HOOK="$(cd "$SCRIPT_DIR/../hooks" && pwd -P)/draft-time-guard.py"

TESTS_RUN=0
TESTS_PASSED=0
TESTS_FAILED=0

TMP="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

# The scripts folder as lane.sh sees it: every file symlinked, hooks/ holding only the clock wrapper, the wall's folder beside it.
TREE="$TMP/tree"
mkdir -p "$TREE/scripts" "$TREE/hooks"
for f in "$SCRIPT_DIR"/*; do
  [ -f "$f" ] && ln -s "$f" "$TREE/scripts/$(basename "$f")"
done
[ -d "$SCRIPT_DIR/../no-ai-wall" ] && ln -s "$(cd "$SCRIPT_DIR/../no-ai-wall" && pwd -P)" "$TREE/no-ai-wall"
LANE_SH="$TREE/scripts/lane.sh"
WRAPPER="$TREE/hooks/draft-time-guard.py"

set_clock() {  # <"YYYY-MM-DD HH:MM" | none>
  # lane.sh runs the hook as `python3 -I <hook> ...`, so the wrapper is a Python file that runs the real hook with --now added.
  printf 'import os, sys\nos.execv(sys.executable, [sys.executable, "-I", %s, *sys.argv[1:], "--now", %s])\n' \
    "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$REAL_HOOK")" \
    "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$1")" >"$WRAPPER"
}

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

# The window-typing step: a fake tmux that appends what is typed to the fake transcript.
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
set +u
case "$1" in
  has-session) exit 0 ;;
  list-windows) printf "%s\n" test-lane ;;
  capture-pane) cat "$FAKE_ST/pane" ;;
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

# A sleep that returns at once.
printf '#!/usr/bin/env bash\nexec /bin/sleep 0.02\n' >"$BIN/sleep"
chmod +x "$BIN/sleep"

printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$FAKE_ST/pane"
echo test-sess >"$FAKE_ST/cur"
mkdir -p "$(dirname "$INDEX")"
printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\ttest-sess\t-\thigh\toff\n' "$(date +%F)" test-lane "$REPO" subscription "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"

run_test() {
  local name="$1" test_func="$2"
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

# send_at <clock> <text>: run the real `lane.sh --send test-lane <text>` with the fake clock. Sets LAST_RC, LAST_OUT; TYPED is the fake transcript.
send_at() {
  set_clock "$1"
  : >"$PROJ/test-sess.jsonl"
  rm -f "$FAKE_ST/keys.log" "$FAKE_ST/pending"
  set +e
  LAST_OUT="$(env -u FAKE_EASTERN_TIME HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$FAKE_ST" FAKE_PROJ="$PROJ" FAKE_PANE_CMD=claude \
    AFA_ENGINES_AVAILABLE="*" bash "$LANE_SH" --send test-lane "$2" 2>&1)"
  LAST_RC=$?
  set -e
  TYPED="$(cat "$PROJ/test-sess.jsonl")"
}

fail() { echo "    $*" >&2; echo "    exit $LAST_RC; output: $LAST_OUT" >&2; echo "    typed: $TYPED" >&2; return 1; }

# must_go <clock> <text>: the message is sent (exit 0, "confirmed"), typed once, and carries the stamp.
must_go() {
  send_at "$1" "$2"
  [ "$LAST_RC" -eq 0 ] || { fail "expected the send to go through"; return 1; }
  [[ "$LAST_OUT" == *"sent to test-lane: confirmed"* ]] || { fail "no 'sent to test-lane: confirmed'"; return 1; }
  [[ "$TYPED" == *"(hub, "* ]] || { fail "typed text carries no hub stamp"; return 1; }
}

# must_refuse <clock> <text> <what the line must say>: exit 1, one line saying the clock's time, nothing typed.
must_refuse() {
  send_at "$1" "$2"
  [ "$LAST_RC" -eq 1 ] || { fail "expected exit 1"; return 1; }
  [[ "$LAST_OUT" == *"$3"* ]] || { fail "refusal does not say '$3'"; return 1; }
  [ "$(printf '%s\n' "$LAST_OUT" | grep -c .)" -eq 1 ] || { fail "refusal is not one line"; return 1; }
  [ -z "$TYPED" ] || { fail "something was typed after the refusal"; return 1; }
  [ ! -s "$FAKE_ST/keys.log" ] 2>/dev/null || { fail "keys were sent after the refusal"; return 1; }
}

NL=$'\n'

# --- the five lines of blind review 2 (clock 2:00 PM): every one must go through ---
test_review_line_1() { must_go "2026-12-17 14:00" "Stand-up is at 5:00 PM today"; }
test_review_line_2() { must_go "2026-12-17 14:00" 'Your report said "NCC-74656 hub, 1:10 PM Eastern"'; }
test_review_line_3() { must_go "2026-12-17 14:00" "Tell the hub, 9:00 AM Saturday works"; }
test_review_line_4() { must_go "2026-12-17 14:00" "Window is now 9:00 PM Monday"; }
test_review_line_5() { must_go "2026-12-17 14:00" "The deadline? It is 12:00 PM Sat 19 Dec"; }

# --- every deadline shape of the task: must go through ---
test_finish_at_today()    { must_go "2026-12-17 14:00" "Please finish at 1:58 PM today"; }  # test 6: a deadline is not refused
test_deadline_with_date() { must_go "2026-12-17 10:00" "Deadline: Sat 19 Dec 12:00 PM"; }
test_monday_window()      { must_go "2026-12-17 10:00" "the Monday 9 PM window"; }
test_before_friday()      { must_go "2026-12-17 10:00" "before 8 AM Friday"; }
test_by_tomorrow()        { must_go "2026-12-17 10:00" "by 5 PM tomorrow"; }
test_log_line()           { must_go "2026-12-17 14:00" "[10:35 AM] started"; }
test_at_on_friday()       { must_go "2026-12-17 10:00" "at 3 PM on Friday"; }
test_no_time_at_all()     { must_go "2026-12-17 10:00" "Please review the PR"; }
test_plain_it_is()        { must_go "2026-12-17 10:00" "It is 9:58 AM"; }
test_now_time()           { must_go "2026-12-17 15:30" "now 3:28 PM"; }
test_older_signoff_then_more() { must_go "2026-12-17 22:35" "NX-01 hub, 10:10 PM Eastern${NL}P.S. thanks for the update"; }

# --- a sign-off that ends the message and is wrong: refused, naming the clock ---
test_signoff_two_behind()  { must_refuse "2026-12-17 22:35" "Notes.${NL}NX-01 hub, 10:33 PM Eastern" "10:35 PM Eastern"; }
test_signoff_ahead()       { must_refuse "2026-12-17 22:35" "Notes.${NL}NX-01 hub, 10:36 PM Eastern" "10:35 PM Eastern"; }
test_signoff_other_machine() { must_refuse "2026-12-17 14:00" "Done.${NL}NCC-74656 hub, 1:10 PM Eastern" "2:00 PM Eastern"; }
test_signoff_with_date()   { must_refuse "2026-12-17 14:00" "Done.${NL}NX-01 hub, Thu 17 Dec 1:10 PM Eastern" "2:00 PM Eastern"; }
test_signoff_no_time()     { must_refuse "2026-12-17 14:00" "Done.${NL}NX-01 hub, TIME Eastern" "2:00 PM Eastern"; }
test_midnight_two_behind() { must_refuse "2026-12-18 00:00" "Done.${NL}NX-01 hub, 11:58 PM Eastern" "12:00 AM Eastern"; }
test_midnight_ahead()      { must_refuse "2026-12-17 23:59" "Done.${NL}NX-01 hub, 12:00 AM Eastern" "11:59 PM Eastern"; }
test_signoff_final_period() { must_refuse "2026-12-17 14:00" "Done.${NL}NX-01 hub, 1:10 PM Eastern." "2:00 PM Eastern"; }
test_quoted_signoff_period() { must_go "2026-12-17 14:00" "Your report said \"NCC-74656 hub, 1:10 PM Eastern\"."; }

# --- a sign-off that is right (exact or one minute behind): goes through ---
test_signoff_exact()        { must_go "2026-12-17 22:35" "Notes.${NL}NX-01 hub, 10:35 PM Eastern"; }
test_signoff_one_behind()   { must_go "2026-12-17 22:35" "Notes.${NL}NX-01 hub, 10:34 PM Eastern"; }
test_midnight_one_behind()  { must_go "2026-12-18 00:00" "Done.${NL}NX-01 hub, 11:59 PM Eastern"; }

# --- the stamp ---
test_stamp_text() {
  must_go "2026-12-17 13:05" "Please review the PR" || return 1
  [[ "$TYPED" == *"Please review the PR (hub, Thu 17 Dec 1:05 PM Eastern)"* ]] || { fail "the transcript lacks the stamped message"; return 1; }
}
test_stamp_morning_and_midnight() {
  must_go "2026-12-18 00:07" "ping" || return 1
  [[ "$TYPED" == *"ping (hub, Fri 18 Dec 12:07 AM Eastern)"* ]] || { fail "midnight hour is not 12:07 AM"; return 1; }
}
test_stamp_beside_a_right_signoff() {
  must_go "2026-12-17 22:35" "Notes.${NL}NX-01 hub, 10:35 PM Eastern" || return 1
  [[ "$TYPED" == *"(hub, Thu 17 Dec 10:35 PM Eastern)"* ]] || { fail "no stamp after a right sign-off"; return 1; }
}
test_slash_command_gets_no_stamp() {
  # "/model sonnet" with a stamp would type "/model sonnet (hub, ...)": the stamp would become the command's argument
  send_at "2026-12-17 13:05" "/model sonnet"
  [ "$LAST_RC" -eq 0 ] || { fail "a slash command must go through"; return 1; }
  [[ "$TYPED" == *"/model sonnet"* ]] || { fail "the slash command was not typed"; return 1; }
  [[ "$TYPED" != *"(hub, "* ]] || { fail "a stamp was added to a slash command"; return 1; }
}
test_signoff_in_brackets_is_refused() { must_refuse "2026-12-17 22:35" "Notes. (NX-01 hub, 10:33 PM Eastern)" "10:35 PM Eastern"; }
test_signoff_in_brackets_right_goes() { must_go "2026-12-17 22:35" "Notes. (NX-01 hub, 10:35 PM Eastern)"; }
test_unreadable_clock_sends_without_stamp() {
  send_at "none" "Please review the PR"
  [ "$LAST_RC" -eq 0 ] || { fail "an unreadable clock must not stop the message"; return 1; }
  [[ "$TYPED" == *"Please review the PR"* ]] || { fail "message was not typed"; return 1; }
  [[ "$TYPED" != *"(hub, "* ]] || { fail "a stamp was added with no clock"; return 1; }
}
test_unreadable_clock_refuses_nothing() {
  send_at "none" "Notes.${NL}NX-01 hub, 3:33 AM Eastern"
  [ "$LAST_RC" -eq 0 ] || { fail "no clock, so nothing can be called wrong"; return 1; }
}

# --- the clock is no environment variable ---
test_lane_ignores_fake_eastern_time() {
  # the wrapper's --now (2:00 PM) wins; an exported FAKE_EASTERN_TIME of 9:00 AM must change nothing
  set_clock "2026-12-17 14:00"
  : >"$PROJ/test-sess.jsonl"; rm -f "$FAKE_ST/keys.log" "$FAKE_ST/pending"
  set +e
  LAST_OUT="$(FAKE_EASTERN_TIME="2026-12-17 09:00" HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$FAKE_ST" FAKE_PROJ="$PROJ" FAKE_PANE_CMD=claude \
    AFA_ENGINES_AVAILABLE="*" bash "$LANE_SH" --send test-lane "Notes.${NL}NX-01 hub, 9:00 AM Eastern" 2>&1)"
  LAST_RC=$?
  set -e
  TYPED="$(cat "$PROJ/test-sess.jsonl")"
  [ "$LAST_RC" -eq 1 ] && [[ "$LAST_OUT" == *"2:00 PM Eastern"* ]] || { fail "FAKE_EASTERN_TIME steered lane.sh --send"; return 1; }
}
test_hook_ignores_fake_eastern_time() {
  # the real hook's clock under FAKE_EASTERN_TIME=2001-01-02 03:04: it must be the real clock (a year that is not 2001) or unreadable, never the fake
  local out
  out="$(FAKE_EASTERN_TIME="2001-01-02 03:04" python3 -I -c 'import importlib.util, sys
spec = importlib.util.spec_from_file_location("dtg", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
now = m.eastern_now()
print("unreadable" if now is None else now.year)' "$REAL_HOOK")" || { echo "    could not load the hook" >&2; return 1; }
  [ "$out" != 2001 ] || { echo "    the live hook's clock followed FAKE_EASTERN_TIME" >&2; return 1; }
}
test_source_has_no_fake_clock_variable() {
  ! grep -q "FAKE_EASTERN_TIME" "$REAL_HOOK" "$SCRIPT_DIR/lane.sh" || { echo "    FAKE_EASTERN_TIME is named in the hook or lane.sh" >&2; return 1; }
}

run_test "five lines of review 2: deadline 'Stand-up is at 5:00 PM today'" test_review_line_1
run_test "five lines of review 2: quoted sign-off" test_review_line_2
run_test "five lines of review 2: 'Tell the hub, 9:00 AM Saturday works'" test_review_line_3
run_test "five lines of review 2: 'Window is now 9:00 PM Monday'" test_review_line_4
run_test "five lines of review 2: 'It is 12:00 PM Sat 19 Dec'" test_review_line_5
run_test "deadline 'finish at 1:58 PM today' goes through" test_finish_at_today
run_test "deadline with a date" test_deadline_with_date
run_test "the Monday 9 PM window" test_monday_window
run_test "before 8 AM Friday" test_before_friday
run_test "by 5 PM tomorrow" test_by_tomorrow
run_test "log line time" test_log_line
run_test "at 3 PM on Friday" test_at_on_friday
run_test "no time at all" test_no_time_at_all
run_test "plain 'It is 9:58 AM' has no sign-off" test_plain_it_is
run_test "'now 3:28 PM' has no sign-off" test_now_time
run_test "an older sign-off followed by more text" test_older_signoff_then_more
run_test "sign-off 2 minutes behind is refused" test_signoff_two_behind
run_test "sign-off ahead is refused" test_signoff_ahead
run_test "NCC-74656 sign-off is checked" test_signoff_other_machine
run_test "sign-off with a date is read for its time" test_signoff_with_date
run_test "sign-off with no time is refused" test_signoff_no_time
run_test "midnight: 2 minutes behind refused" test_midnight_two_behind
run_test "midnight: 1 minute ahead refused" test_midnight_ahead
run_test "sign-off with a final period is checked" test_signoff_final_period
run_test "quoted old sign-off with a final period goes through" test_quoted_signoff_period
run_test "sign-off exact goes through" test_signoff_exact
run_test "sign-off 1 minute behind goes through" test_signoff_one_behind
run_test "midnight: 1 minute behind goes through" test_midnight_one_behind
run_test "stamp text" test_stamp_text
run_test "stamp at 12:07 AM" test_stamp_morning_and_midnight
run_test "stamp beside a right sign-off" test_stamp_beside_a_right_signoff
run_test "a slash command gets no stamp" test_slash_command_gets_no_stamp
run_test "a wrong sign-off in brackets is refused" test_signoff_in_brackets_is_refused
run_test "a right sign-off in brackets goes through" test_signoff_in_brackets_right_goes
run_test "unreadable clock: sent, no stamp" test_unreadable_clock_sends_without_stamp
run_test "unreadable clock: nothing refused" test_unreadable_clock_refuses_nothing
run_test "lane.sh ignores FAKE_EASTERN_TIME" test_lane_ignores_fake_eastern_time
run_test "the live hook ignores FAKE_EASTERN_TIME" test_hook_ignores_fake_eastern_time
run_test "no source names FAKE_EASTERN_TIME" test_source_has_no_fake_clock_variable

echo ""
echo "=== Test Summary ==="
echo "Run:     $TESTS_RUN"
echo "Passed:  $TESTS_PASSED"
echo "Failed:  $TESTS_FAILED"
echo "Skipped: 0"

[ "$TESTS_FAILED" -eq 0 ]
