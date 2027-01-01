#!/usr/bin/env bash
# Tests for the hand-off hold in lane_watch.sh and lane.sh, and for "a report saved again with nothing new wakes nobody" (1 Jan 2027).
# That day the hub showed /clear and /prep at 1:00 PM, re-armed its watcher at 1:00:44, and reports at 1:01, 1:03 and 1:05 pushed the lines
# off the screen.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

state="$rc_home/.claude/state"
lane_dir="$state/lanes/2027-01-01-rl"
mkdir -p "$lane_dir"
export FAKE_LANE_DIR="$lane_dir" LANE_WATCH_DOCKER_STATS=true
report() { printf '%s\n' "$@" > "$lane_dir/report.md"; }
later=0
bump() { later=$((later + 5)); touch -d "+$later sec" "$lane_dir/report.md"; }   # a save is a new mtime even within one second
check() { # check <ok 0/1> <words> [detail]
  if [ "$1" = 0 ]; then echo "ok   $2"; else echo "FAIL $2 ${3:-}"; failures=$((failures + 1)); fi
}
# start <out> <session id>: a watcher in the background; its pid in $wpid.
start() {
  env HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_LOG="$TMP/watcher.log" LANE_WATCH_POLL=1 \
    CLAUDE_CODE_SESSION_ID="$2" timeout 60 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 &
  wpid=$!
}
alive() { kill -0 "$wpid" 2>/dev/null; }
stop() { kill "$wpid" 2>/dev/null || true; wait "$wpid" 2>/dev/null || true; }
ends() { local i; for i in $(seq 1 40); do alive || return 0; sleep 0.5; done; return 1; }

# --- a report saved again with nothing new ---
report 'DONE items 1' '' 'detail one'
start "$TMP/o1" s1; sleep 3
report 'DONE items 1' '' 'detail one, said again another way'; bump; sleep 4
rc=1; alive && [ ! -s "$TMP/o1" ] && rc=0
check $rc "a report saved again with the same line 1 and no new question wakes nobody" "$(cat "$TMP/o1")"
report 'DONE items 1' '' 'Should the old one go too?'; bump
rc=1; ends && grep -q '^report: rl ' "$TMP/o1" && rc=0
check $rc "a new question under the same line 1 wakes" "$(cat "$TMP/o1")"; stop
start "$TMP/o2" s1; sleep 3
report 'BLOCKED hub-handoff-guard said no' '' 'Should the old one go too?'; bump
rc=1; ends && grep -q '^report: rl ' "$TMP/o2" && rc=0
check $rc "a changed line 1 wakes" "$(cat "$TMP/o2")"; stop

# --- the 1 January sequence ---
report 'WORKING on it'
start "$TMP/o3" s1; sleep 3; stop   # the baseline the hub had been shown
: > "$state/hub-handed-off.s1"; : > "$state/hub-gate.s1"; touch -d '-1 min' "$state/hub-handed-off.s1" "$state/hub-gate.s1"
start "$TMP/o4" s1; sleep 3          # the re-arm at 1:00:44
for words in 'DONE items 1' 'BLOCKED a guard said no' 'STEP-FOR-JONATHAN open the page'; do report "$words"; bump; sleep 2; done
rc=1; alive && [ ! -s "$TMP/o4" ] && rc=0
check $rc "after the hand-off three more reports print nothing and the watcher stays up" "$(cat "$TMP/o4")"
report 'EMERGENCY the release is at risk'; bump
rc=1; ends && grep -q '^WAKE-REASON emergency' "$TMP/o4" && rc=0
check $rc "an emergency still wakes the held hub" "$(cat "$TMP/o4")"; stop
start "$TMP/o5" s1; sleep 3
rc=1; alive && [ ! -s "$TMP/o5" ] && rc=0
check $rc "the same emergency is named once" "$(cat "$TMP/o5")"
stop
report 'OUTAGE the site is down'; bump                # written while no watcher runs
start "$TMP/o5b" s1
rc=1; ends && grep -q '^WAKE-REASON emergency' "$TMP/o5b" && rc=0
check $rc "an emergency written between two held watchers wakes the next one" "$(cat "$TMP/o5b")"; stop
start "$TMP/o5" s1; sleep 3
report 'STEP-FOR-JONATHAN open the page'; bump; sleep 2
printf 's2\n' > "$state/hub-current-session"; touch -d '+1 min' "$state/hub-current-session"
rc=1; ends && [ ! -s "$TMP/o5" ] && rc=0
check $rc "a new hub session ends the held watcher without a wake" "$(cat "$TMP/o5")"; stop
# however long the hub was away, the next session's watcher names what waited
touch -d '-2 hour' "$state/lanes/.reportseen-rl"
start "$TMP/o6" s2
rc=1; ends && grep -q '^report: rl ' "$TMP/o6" && grep -q 'STEP-FOR-JONATHAN open the page' "$TMP/o6" && rc=0
check $rc "the next session's watcher names the report that waited" "$(cat "$TMP/o6")"; stop
rc=1; [ ! -e "$state/lanes/.hub-hold" ] && rc=0
check $rc "the hold file is gone once the next session has picked up"

# --- lane.sh takes on nothing new ---
lane_sh_real="$(dirname "$SCRIPT")/lane.sh"
gl_home="$TMP/glhome"; mkdir -p "$gl_home/.claude/state"; : > "$gl_home/.claude/state/hub-gate.s1"
rc=0; out=$(HOME="$gl_home" CLAUDE_CODE_SESSION_ID=s1 bash "$lane_sh_real" --send somelane "new order" 2>&1) || rc=$?
r=1; [ "$rc" = 76 ] && grep -q 'the gate is closed' <<<"$out" && r=0
check $r "lane.sh --send is refused for a gated hub" "rc=$rc $out"
rc=0; out=$(HOME="$gl_home" CLAUDE_CODE_SESSION_ID=s2 bash "$lane_sh_real" --send somelane "new order" 2>&1) || rc=$?
r=1; [ "$rc" != 76 ] && r=0
check $r "another session is not gated" "rc=$rc"
rc=0; out=$(HOME="$gl_home" CLAUDE_CODE_SESSION_ID=s1 HUB_EMERGENCY="release at risk" bash "$lane_sh_real" --send somelane "stop" 2>&1) || rc=$?
r=1; [ "$rc" != 76 ] && grep -q 'release at risk' "$gl_home/.claude/state/hub-gate-emergencies.log" && r=0
check $r "an emergency order goes through and is logged" "rc=$rc $out"

[ "$failures" -eq 0 ] || { echo "$failures FAILED"; exit 1; }
echo "all ok"
