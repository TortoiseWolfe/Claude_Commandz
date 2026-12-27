#!/usr/bin/env bash
# Tests for lane_watch.sh: the wake for a lane waiting on a word from the hub (27 Dec 2026). The line in the report is the real one that sat unseen
# for a day on 26 December. The helper is the real blocked_lanes.py reading a made-up home; no pull request is named, so GitHub is never asked.
# Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

got=$(wake_classify "waiting on the hub: 1 lane over 1 h, oldest first: backlog (20 h)")
if [ "$got" = "blocked-hub-wait -" ]; then echo "ok   a hub wait line maps to the blocked-hub-wait code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi
if [ "$(wake_code blocked-hub-wait)" = blocked-hub-wait ]; then echo "ok   wake_code knows blocked-hub-wait"; else echo "FAIL wake_code blocked-hub-wait"; failures=$((failures + 1)); fi

waiting_dir="$rl_dir/2026-12-26-backlog"; mkdir -p "$waiting_dir"
printf 'QUEUE EMPTY 12:57 PM, waiting on the hub: say no wait\n' > "$waiting_dir/report.md"
touch -d '20 hours ago' "$waiting_dir/report.md"
hw_watch() { # hw_watch <out>
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_RECHECK_SEC=1 LANE_WATCH_POLL=1 \
      timeout 8 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
  reap_tmp_procs
}

hw_watch "$TMP/hw-out1"
if [ "$(head -n 1 "$TMP/hw-out1")" = "WAKE-REASON blocked-hub-wait" ] && grep -q '^waiting on the hub: 1 lane over 1 h, oldest first: backlog (20 h)' "$TMP/hw-out1"; then
  echo "ok   the real line wakes the hub and names the lane"
else echo "FAIL wake: $(cat "$TMP/hw-out1")"; failures=$((failures + 1)); fi
# hub-watch.sh passes on a wake whose reason starts with "blocked"; the code is named so that it needs no change there
if grep -qE 'WAKE-REASON (dialog|blocked|window-gone|client-talk|docker)' "$TMP/hw-out1"; then echo "ok   the wake reason passes hub-watch.sh's filter"; else echo "FAIL filter"; failures=$((failures + 1)); fi

hw_watch "$TMP/hw-out2"
if ! grep -q 'waiting on the hub' "$TMP/hw-out2"; then echo "ok   the same wait wakes the hub only once"; else echo "FAIL woke twice: $(cat "$TMP/hw-out2")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch hub-wait tests passed"
