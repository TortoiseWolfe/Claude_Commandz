#!/usr/bin/env bash
# Tests for lane_watch.sh: one watcher at a time (Claude_Commandz issue 543). On 20 Dec 2026 a second process started lane_watch.sh seconds after the hub
# stopped a stray copy, and two watchers wake the hub twice for every report. The watcher now takes its place in the pid file (.lane_watch.pid in the state
# folder, the same file the dead-watcher alarm and the stop hook read) under a short flock, and a second copy prints ONE line and exits 3 while the first lives.
# Only a real watcher takes the place: --recycle-once (the 15-minute scheduled pass) and --wake-counts never do and are never refused.
# Shared setup: lane_watch_common.sh (a fake home with a fake lane.sh and tmux; no real state folder is read).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }
PIDF="$rl_dir/.lane_watch.pid"
spawned=""
stop_all() { local p; for p in $spawned; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true; spawned=""; }
trap 'stop_all; cleanup_tmp' EXIT

# w_run <out> [args...]: one watcher start in the foreground, short-lived by the timeout; the exit code lands in $w_rc.
w_run() {
  local out=$1; shift
  w_rc=0
  HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" OPENCLAW_RECONCILE=/nonexistent LANE_WATCH_POLL=1 LANE_WATCH_SETTLE=0 \
    timeout 20 bash "$SCRIPT" "$@" > "$out" 2>&1 || w_rc=$?
}
# w_bg <out> [args...]: the same, in the background; the process id of the bash that runs the script is read from the pid file by w_wait.
w_bg() {
  local out=$1; shift
  HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" OPENCLAW_RECONCILE=/nonexistent LANE_WATCH_POLL=1 LANE_WATCH_SETTLE=0 \
    timeout 40 bash "$SCRIPT" "$@" > "$out" 2>&1 &
  spawned="$spawned $!"
}
pid_in_file() { cut -d' ' -f1 "$PIDF" 2>/dev/null || true; }
w_wait() { # w_wait: wait until the pid file names a live process; prints its pid
  local n p
  for n in $(seq 1 50); do
    p=$(pid_in_file)
    if [[ "$p" =~ ^[0-9]+$ ]] && kill -0 "$p" 2>/dev/null; then echo "$p"; return 0; fi
    sleep 0.2
  done
  return 1
}

rm -f "$PIDF"

# 1. A first watcher takes its place; a second copy refuses with one line and exit 3 and leaves the first one's file alone.
w_bg "$TMP/o-first" --max-min 5 rl
first=$(w_wait) || { bad "the first watcher never wrote its pid file"; first=0; }
before=$(cat "$PIDF" 2>/dev/null || true)
w_run "$TMP/o-second" --max-min 5 rl
if [ "$w_rc" = 3 ] && [ "$(wc -l < "$TMP/o-second")" = 1 ] && grep -q "already running (pid $first" "$TMP/o-second"; then ok "a second watcher refuses with one line naming the first one's pid, exit 3"
else bad "second start: rc=$w_rc out=$(cat "$TMP/o-second")"; fi
if [ "$(cat "$PIDF")" = "$before" ] && kill -0 "$first" 2>/dev/null; then ok "the refused copy leaves the first watcher and its pid file as they were"
else bad "first watcher disturbed: file '$(cat "$PIDF")' want '$before'"; fi

# 2. --follow and a named lane are refused the same way (the Monitor form is the one the hub arms).
w_run "$TMP/o-follow" --follow --max-min 5
if [ "$w_rc" = 3 ] && grep -q 'already running' "$TMP/o-follow"; then ok "a --follow watcher is refused while one runs"; else bad "follow: rc=$w_rc out=$(cat "$TMP/o-follow")"; fi
w_run "$TMP/o-named" --max-min 5 other-lane
if [ "$w_rc" = 3 ]; then ok "a watcher on other lane names is refused too"; else bad "named: rc=$w_rc out=$(cat "$TMP/o-named")"; fi

# 3. The scheduled recycle pass and --wake-counts are not watchers: they run beside one.
w_run "$TMP/o-once" --recycle-once
if [ "$w_rc" = 0 ] && ! grep -q 'already running' "$TMP/o-once"; then ok "--recycle-once runs beside a watcher"; else bad "recycle-once: rc=$w_rc out=$(cat "$TMP/o-once")"; fi
w_run "$TMP/o-counts" --wake-counts 1
if [ "$w_rc" = 0 ] && ! grep -q 'already running' "$TMP/o-counts"; then ok "--wake-counts runs beside a watcher"; else bad "wake-counts: rc=$w_rc out=$(cat "$TMP/o-counts")"; fi

# 4. When the first one is gone the place is free again.
kill "$first" 2>/dev/null || true; wait 2>/dev/null || true; spawned=""
w_run "$TMP/o-third" --max-min 0 rl
if [ "$w_rc" != 3 ] && ! grep -q 'already running' "$TMP/o-third"; then ok "a watcher starts once the first one has ended"; else bad "after the first ended: rc=$w_rc out=$(cat "$TMP/o-third")"; fi
now=$(pid_in_file)
if [[ "$now" =~ ^[0-9]+$ ]] && [ "$now" != "$first" ]; then ok "the new watcher wrote its own pid"; else bad "pid file after takeover: '$(cat "$PIDF")' first=$first"; fi

# 5. A stale file (a dead pid) and a recycled pid (alive, but another process started at another time) do not hold the place.
printf '%s 1\n' "$(( $$ + 99999 ))" > "$PIDF"
w_run "$TMP/o-stale" --max-min 0 rl
if [ "$w_rc" != 3 ]; then ok "a pid file for a dead process does not block a start"; else bad "stale file blocked: $(cat "$TMP/o-stale")"; fi
sleep 30 & other=$!; spawned="$spawned $other"
printf '%s 1\n' "$other" > "$PIDF"
w_run "$TMP/o-recycled" --max-min 0 rl
if [ "$w_rc" != 3 ]; then ok "a recycled pid (start time does not match) does not block a start"; else bad "recycled pid blocked: $(cat "$TMP/o-recycled")"; fi
kill "$other" 2>/dev/null || true; wait "$other" 2>/dev/null || true
printf '%s %s\n' "$$" "$(process_start_time $$)" > "$PIDF"
w_run "$TMP/o-live" --max-min 0 rl
if [ "$w_rc" = 3 ] && grep -q "already running (pid $$" "$TMP/o-live"; then ok "a live pid with a matching start time holds the place"; else bad "live pid did not block: rc=$w_rc out=$(cat "$TMP/o-live")"; fi

# 6. Two copies started at the same moment: exactly one runs, the other refuses.
rm -f "$PIDF"
w_bg "$TMP/o-race-a" --max-min 5 rl
w_bg "$TMP/o-race-b" --max-min 5 rl
sleep 4
refused=0
for f in "$TMP/o-race-a" "$TMP/o-race-b"; do grep -q 'already running' "$f" && refused=$((refused + 1)); done
alive=0; for p in $spawned; do kill -0 "$p" 2>/dev/null && alive=$((alive + 1)); done
if [ "$refused" = 1 ] && [ "$alive" = 1 ]; then ok "two watchers started together: one runs, one refuses"; else bad "race: refused=$refused alive=$alive a=$(cat "$TMP/o-race-a") b=$(cat "$TMP/o-race-b")"; fi
stop_all

[ "$failures" -eq 0 ] || { echo "$failures FAILED"; exit 1; }
echo "all ok"
