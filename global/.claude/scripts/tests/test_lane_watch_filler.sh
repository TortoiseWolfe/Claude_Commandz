#!/usr/bin/env bash
# Tests for lane_watch.sh: the free-slot wake (Claude_Commandz issue 211). Every poll runs lane_board_intake.py start-wake; a "filler: ..." line it
# prints wakes the hub with reason code "filler". The check is a fake here (its own tests are tests/test_lane_board_intake.py).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

got=$(wake_classify "filler: 4 lane slot(s) free (1 of 5 working) and 2 ready job(s) have no lane: P0 x #1 y")
if [ "$got" = "filler -" ]; then echo "ok   a filler line maps to the filler code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi
if [ "$(wake_code filler)" = filler ]; then echo "ok   wake_code knows filler"; else echo "FAIL wake_code filler"; failures=$((failures + 1)); fi

fake_check="$TMP/fake-filler.py"
printf 'import os, sys\nsys.stdout.write(open(os.environ["FAKE_FILLER_OUT"]).read() if os.path.exists(os.environ["FAKE_FILLER_OUT"]) else "")\nopen(os.environ["FAKE_FILLER_CALLS"], "a").write("ran\\n")\n' > "$fake_check"
export FAKE_FILLER_OUT="$TMP/filler-out" FAKE_FILLER_CALLS="$TMP/filler-calls"
fl_watch() { # fl_watch <out> [env value for LANE_WATCH_FILLER]
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_FILLER_PY="$fake_check" LANE_WATCH_FILLER="${2:-}" LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
}
: > "$FAKE_FILLER_CALLS"
printf 'filler: 4 lane slot(s) free (1 of 5 working) and 2 ready job(s) have no lane: P0 harmonic-egg #1 fixture outage; P2 harmonic-egg #2 older job\n' > "$FAKE_FILLER_OUT"
fl_watch "$TMP/fl-out1"
if [ "$(head -n 1 "$TMP/fl-out1")" = "WAKE-REASON filler" ] && grep -q '^filler: 4 lane slot(s) free' "$TMP/fl-out1"; then
  echo "ok   a filler line from the check wakes the hub with WAKE-REASON filler"
else echo "FAIL filler wake: $(cat "$TMP/fl-out1")"; failures=$((failures + 1)); fi

# LANE_WATCH_FILLER=off: the check is not even run.
: > "$FAKE_FILLER_CALLS"
fl_watch "$TMP/fl-out2" off
if ! grep -q 'WAKE-REASON filler' "$TMP/fl-out2" && [ ! -s "$FAKE_FILLER_CALLS" ]; then echo "ok   LANE_WATCH_FILLER=off skips the check"
else echo "FAIL off switch: $(head -3 "$TMP/fl-out2")"; failures=$((failures + 1)); fi

# A check that prints nothing wakes nobody, and a missing script is silent.
rm -f "$FAKE_FILLER_OUT"; : > "$FAKE_FILLER_CALLS"
fl_watch "$TMP/fl-out3"
if ! grep -q 'WAKE-REASON filler' "$TMP/fl-out3" && [ -s "$FAKE_FILLER_CALLS" ]; then echo "ok   a quiet check wakes nobody and runs on each poll"
else echo "FAIL quiet: $(head -3 "$TMP/fl-out3")"; failures=$((failures + 1)); fi

[ "$failures" -eq 0 ] || { echo "$failures FAILED"; exit 1; }
echo "all ok"
