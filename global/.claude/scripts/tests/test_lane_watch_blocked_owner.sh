#!/usr/bin/env bash
# Tests for lane_watch.sh, part 6: a BLOCKED line 1 with no "Takes it: <who>" is sent back (blocked_owner_check), (the PARKED half is in test_lane_watch_parked.sh).
# 11 Dec 2026, Jonathan: "piling up 23 as blocked isn't progressed,
# what's the pattern here?!" The helper blocked_lanes.py is a fake here (BLOCKED_LANES_PY) and so is the deadlines recorder (LANE_WATCH_RECORD).
# REFUSE (exit 1) sends the lane back once per distinct line 1; ERROR (exit 2) tells the hub and does not blame the lane; PASS says nothing.
# Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir" "$rc_home/.config/afa"
BL_CALLS="$TMP/bl-calls"
REC_CALLS="$TMP/rec-calls"
cat > "$TMP/fake_blocked_lanes.py" <<'PY'
import os, sys
open(os.environ["BL_CALLS"], "a").write(" ".join(sys.argv[1:]) + "\n")
cmd = sys.argv[1]
mode = os.environ.get("BL_MODE", "pass")
if cmd == "check":
    if mode == "refuse":
        print("REFUSE: line 1 starts BLOCKED and is missing \"Moves it: <action>\"")
        sys.exit(1)
    if mode == "error":
        print("ERROR: cannot read the report: no such file")
        sys.exit(2)
    print("PASS")
    sys.exit(0)
if cmd == "parked":
    if mode == "nopark":
        sys.exit(1)
    if mode == "baddate":
        print("PARKED: the date does not read")
        sys.exit(3)
    print("\t".join(["parked-rl-20261209", "2026-12-09T11:00-05:00", "Lane rl is parked until 9 Dec", "hub: restart lane rl from its hand-off"]))
    sys.exit(0)
PY
cat > "$TMP/fake_record.sh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$REC_CALLS"
[ "${REC_ADD_FAILS:-0}" = 1 ] && [ "$1 $2" = "deadline add" ] && exit 1
exit 0
SH
chmod +x "$TMP/fake_record.sh"
export BLOCKED_LANES_PY="$TMP/fake_blocked_lanes.py" BL_CALLS REC_CALLS LANE_WATCH_RECORD="$TMP/fake_record.sh"
bl_try() { # bl_try <mode> <report line 1> <out>
  export BL_MODE="$1"; : > "$BL_CALLS"; : > "$REC_CALLS"; rm -f "$rl_dir"/.blockedowner-* "$rl_dir"/.parked-*
  su_watch "$2" "$3"
}
bl_calls() { wc -l < "$BL_CALLS" | tr -d ' '; }
rec_calls() { wc -l < "$REC_CALLS" | tr -d ' '; }
sent_owner() { grep -q "^rl	Hub: line 1 of your report.md starts BLOCKED but does not say who moves it" "$SEND_LOG"; }

for m in NCC-74656 NX-01; do
  printf '%s\n' "$m" > "$rc_home/.config/afa/machine"
  bl_try refuse "BLOCKED the merge tool refused" "$TMP/bl-out1"
  if [ "$(bl_calls)" = 1 ] && grep -q "^check .*/report.md$" "$BL_CALLS" && grep -q '^blocked line incomplete: rl' "$TMP/bl-out1" && sent_owner \
     && grep -q 'Takes it: <who>' "$SEND_LOG" && grep -q 'Moves it: <the one action' "$SEND_LOG" && grep -q 'Re-check: <a date' "$SEND_LOG" && grep -q 'PARKED until <date>' "$SEND_LOG" && grep -q 'blocked_lanes.py says' "$SEND_LOG"; then
    echo "ok   on $m a BLOCKED line with no owner is named and the lane is sent back with the helper's words"
  else echo "FAIL blocked refuse on $m: calls=$(bl_calls) out=$(cat "$TMP/bl-out1") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
done

bl_try pass "BLOCKED the merge tool refused | Takes it: Jonathan" "$TMP/bl-out2"
if [ "$(bl_calls)" = 1 ] && ! grep -q 'blocked line incomplete' "$TMP/bl-out2" && ! sent_owner; then echo "ok   a BLOCKED line the helper passes is left alone"
else echo "FAIL blocked pass: calls=$(bl_calls) out=$(cat "$TMP/bl-out2") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

bl_try refuse "DONE 2 items | no word about owners" "$TMP/bl-out3"
if [ "$(bl_calls)" = 0 ] && ! sent_owner; then echo "ok   a line 1 that does not start BLOCKED never starts the helper"
else echo "FAIL not blocked: calls=$(bl_calls) out=$(cat "$TMP/bl-out3") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

bl_try error "BLOCKED something" "$TMP/bl-out4"
if [ "$(bl_calls)" = 1 ] && grep -q '^blocked owner check could not run: rl' "$TMP/bl-out4" && grep -q 'no such file' "$TMP/bl-out4" && ! sent_owner; then
  echo "ok   a helper that cannot run is named to the hub and the lane is not blamed"
else echo "FAIL blocked error: calls=$(bl_calls) out=$(cat "$TMP/bl-out4") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

# Once per distinct line 1.
export BL_MODE=refuse; : > "$BL_CALLS"; rm -f "$rl_dir"/.blockedowner-*
su_watch "BLOCKED the merge tool refused" "$TMP/bl-out5"
: > "$SEND_LOG"; : > "$BL_CALLS"
su_again "$TMP/bl-out6"
if ! sent_owner && [ "$(bl_calls)" = 0 ]; then echo "ok   the same line 1, touched again, is not sent back a second time"
else echo "FAIL repeat: calls=$(bl_calls) out=$(cat "$TMP/bl-out6") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
printf '%s\nbody line two\n' "BLOCKED the merge tool refused again" > "$su_rep"
: > "$BL_CALLS"; su_again "$TMP/bl-out7"
if [ "$(bl_calls)" = 1 ] && sent_owner; then echo "ok   a rewritten line 1 that still names no owner is sent back again"
else echo "FAIL rewrite: calls=$(bl_calls) out=$(cat "$TMP/bl-out7")"; failures=$((failures + 1)); fi

rm -f "$su_rep" "$rc_home/.config/afa/machine"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch blocked owner and parked tests passed"
