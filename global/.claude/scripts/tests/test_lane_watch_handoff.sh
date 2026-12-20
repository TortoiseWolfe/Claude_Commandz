#!/usr/bin/env bash
# Tests for lane_watch.sh: a watcher ends quietly when its hub session has handed off (Claude_Commandz issue 510), and writes its own log.
# A hub that ran /handoff touches hub-handed-off.<session id> in the state folder. A marker newer than the watcher's start means its session is
# gone, so it exits before any check runs. An older marker belongs to an earlier session and changes nothing.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

state="$rc_home/.claude/state"
mkdir -p "$state"
ranfile="$TMP/ranfile"
# The probe is the filler check (a fake that prints nothing and records each run), as in test_lane_watch_filler.sh: --check is refused where the wall lock
# folder exists, and the filler check runs on every poll before nothing else needs a lane.
fake_check="$TMP/fake-probe.py"
printf 'import os\nopen(os.environ["FAKE_PROBE_CALLS"], "a").write("ran\\n")\n' > "$fake_check"
export FAKE_PROBE_CALLS="$ranfile"
hw_watch() { # hw_watch <out> <log>: one watcher whose filler check records each run; prints the exit code
  local rc=0
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_LOG="$2" LANE_WATCH_FILLER_PY="$fake_check" LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || rc=$?
  echo "$rc"
}

# (a) a marker from the future (newer than the watcher's start): rc 0 before the timeout, the check never ran, nothing printed, both log rows written.
rm -f "$ranfile" "$state"/hub-handed-off.*
: > "$state/hub-handed-off.s1"; touch -d '+1 hour' "$state/hub-handed-off.s1"
rc=$(hw_watch "$TMP/hw-out-a" "$TMP/watcher-a.log")
if [ "$rc" = 0 ] && [ ! -e "$ranfile" ] && [ ! -s "$TMP/hw-out-a" ] && grep -q "	armed	" "$TMP/watcher-a.log" && grep -q "	handed-off	" "$TMP/watcher-a.log"; then
  echo "ok   a hand-off marker newer than the start ends the watcher quietly before any check, with an armed row and a handed-off row"
else echo "FAIL hand-off exit: rc=$rc ran=$([ -e "$ranfile" ] && echo yes || echo no) out=$(head -3 "$TMP/hw-out-a") log=$(cat "$TMP/watcher-a.log" 2>&1)"; failures=$((failures + 1)); fi

# (b) a marker from an hour ago (an earlier session's): the watcher keeps working until the timeout and the check runs.
rm -f "$ranfile" "$state"/hub-handed-off.*
: > "$state/hub-handed-off.s0"; touch -d '-1 hour' "$state/hub-handed-off.s0"
rc=$(hw_watch "$TMP/hw-out-b" "$TMP/watcher-b.log")
if [ "$rc" = 124 ] && [ -s "$ranfile" ] && grep -q "	armed	" "$TMP/watcher-b.log" && ! grep -q "	handed-off	" "$TMP/watcher-b.log"; then
  echo "ok   an older marker is ignored: the watcher runs its check until the timeout and logs no hand-off"
else echo "FAIL old marker: rc=$rc ran=$([ -s "$ranfile" ] && echo yes || echo no) log=$(cat "$TMP/watcher-b.log" 2>&1)"; failures=$((failures + 1)); fi

# (c) no marker at all: same as (b).
rm -f "$ranfile" "$state"/hub-handed-off.*
rc=$(hw_watch "$TMP/hw-out-c" "$TMP/watcher-c.log")
if [ "$rc" = 124 ] && [ -s "$ranfile" ] && ! grep -q "	handed-off	" "$TMP/watcher-c.log"; then echo "ok   no marker: the watcher runs to the timeout"
else echo "FAIL no marker: rc=$rc log=$(cat "$TMP/watcher-c.log" 2>&1)"; failures=$((failures + 1)); fi

[ "$failures" -eq 0 ] || { echo "$failures FAILED"; exit 1; }
echo "all ok"
