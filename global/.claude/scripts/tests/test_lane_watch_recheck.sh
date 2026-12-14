#!/usr/bin/env bash
# Tests for lane_watch.sh: the BLOCKED re-check wake (12 Dec 2026, board-unstick; Jonathan: "I'm wondering what's the pattern to keep them from getting stuck").
# Every few minutes check_blocked_recheck runs blocked_lanes.py recheck-due; a "blocked re-check: ..." line it prints wakes the hub with reason code
# blocked-recheck, once. The helper is a fake here (BLOCKED_RECHECK_PY; its own tests are tests/test_blocked_lanes.py) and nothing reads a real lane folder.
# Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

got=$(wake_classify "blocked re-check: 1 blocked lane(s) due a second look: band-sync (Re-check date passed)")
if [ "$got" = "blocked-recheck -" ]; then echo "ok   a blocked re-check line maps to the blocked-recheck code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi
if [ "$(wake_code blocked-recheck)" = blocked-recheck ]; then echo "ok   wake_code knows blocked-recheck"; else echo "FAIL wake_code blocked-recheck"; failures=$((failures + 1)); fi

fake="$TMP/fake-blocked-recheck.py"
printf 'import os, sys\nopen(os.environ["FAKE_RC_CALLS"], "a").write(" ".join(sys.argv[1:]) + "\\n")\nif sys.argv[1] == "recheck-due" and os.path.exists(os.environ["FAKE_RC_OUT"]):\n    sys.stdout.write(open(os.environ["FAKE_RC_OUT"]).read())\n' > "$fake"
export FAKE_RC_OUT="$TMP/recheck-out" FAKE_RC_CALLS="$TMP/recheck-calls"
rc_watch() { # rc_watch <out> [script]
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" BLOCKED_RECHECK_PY="${2:-$fake}" LANE_WATCH_RECHECK_SEC=1 LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
  reap_tmp_procs   # a helper the killed watcher had just started must not write into the next case's files
}

# A past Re-check date: the helper prints its one line, the watcher prints it once with WAKE-REASON blocked-recheck first.
: > "$FAKE_RC_CALLS"
printf 'blocked re-check: 1 blocked lane(s) due a second look: band-sync (Re-check 2026-12-10 has passed; takes it: the tower). Look, then set a new Re-check date\n' > "$FAKE_RC_OUT"
rc_watch "$TMP/rc-out1"
n=$(grep -c '^blocked re-check: ' "$TMP/rc-out1" || true)
if [ "$(head -n 1 "$TMP/rc-out1")" = "WAKE-REASON blocked-recheck" ] && [ "$n" = 1 ]; then
  echo "ok   a past Re-check date wakes the hub with one blocked re-check line and WAKE-REASON blocked-recheck"
else echo "FAIL recheck wake (lines=$n): $(cat "$TMP/rc-out1")"; failures=$((failures + 1)); fi
if grep -q '^recheck-due' "$FAKE_RC_CALLS"; then echo "ok   the watcher asks the helper with recheck-due"; else echo "FAIL helper args: $(cat "$FAKE_RC_CALLS")"; failures=$((failures + 1)); fi

# Nothing due: nobody is woken.
: > "$FAKE_RC_OUT"; : > "$FAKE_RC_CALLS"
rc_watch "$TMP/rc-out2"
if ! grep -q 'blocked re-check' "$TMP/rc-out2" && [ -s "$FAKE_RC_CALLS" ]; then echo "ok   an empty answer is asked for and wakes nobody"; else echo "FAIL quiet: $(cat "$TMP/rc-out2")"; failures=$((failures + 1)); fi

# The ask is throttled: a long LANE_WATCH_RECHECK_SEC means one ask in a six-second run (it is not run on every one-second poll).
: > "$FAKE_RC_CALLS"
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" BLOCKED_RECHECK_PY="$fake" LANE_WATCH_RECHECK_SEC=600 LANE_WATCH_POLL=1 \
    timeout 6 bash "$SCRIPT" --max-min 5 rl > "$TMP/rc-out3" 2>&1 ) || true
reap_tmp_procs
if [ "$(wc -l < "$FAKE_RC_CALLS" | tr -d ' ')" = 1 ]; then echo "ok   the scan runs once per interval, not on every poll"; else echo "FAIL throttle: calls=$(cat "$FAKE_RC_CALLS")"; failures=$((failures + 1)); fi

# Text that is not a re-check line never wakes, and a missing helper is skipped without a word.
printf 'Traceback (most recent call last):\n  boom\n' > "$FAKE_RC_OUT"
rc_watch "$TMP/rc-out4"
if ! grep -q 'Traceback' "$TMP/rc-out4"; then echo "ok   a broken helper's output is not passed on as a wake"; else echo "FAIL leaked: $(cat "$TMP/rc-out4")"; failures=$((failures + 1)); fi
rc_watch "$TMP/rc-out5" "$TMP/no-such-helper.py"
if ! grep -q 'blocked re-check' "$TMP/rc-out5"; then echo "ok   a missing helper is skipped without a word"; else echo "FAIL missing helper: $(cat "$TMP/rc-out5")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch blocked-recheck tests passed"
