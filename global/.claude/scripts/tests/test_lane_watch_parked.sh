#!/usr/bin/env bash
# Tests for lane_watch.sh, part 7: a "PARKED until <date>" line 1 is added to the hub's deadlines list so the date wakes the hub (parked_wake_check; its own file so no
# earlier report is left in the lane folder). 11 Dec 2026, Jonathan: "piling up 23 as blocked isn't progressed,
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
        print("REFUSE: line 1 starts BLOCKED and has no \"Takes it: <who>\"")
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

# PARKED: the date goes into the deadlines list.
bl_try pass "PARKED until Wed 9 Dec 11 AM | Takes it: the hub" "$TMP/pk-out1"
if [ "$(rec_calls)" = 1 ] && grep -q '^deadline add parked-rl-20261209 2026-12-09T11:00-05:00 Lane rl is parked until 9 Dec internal hub hub: restart lane rl from its hand-off ' "$REC_CALLS" \
   && grep -q '^parked: rl is parked until 2026-12-09T11:00-05:00' "$TMP/pk-out1"; then
  echo "ok   a PARKED line is added to the deadlines list with the hub as owner and the date as due"
else echo "FAIL parked add: rec=$(cat "$REC_CALLS") out=$(cat "$TMP/pk-out1")"; failures=$((failures + 1)); fi

export REC_ADD_FAILS=1
bl_try pass "PARKED until Wed 9 Dec 11 AM" "$TMP/pk-out2"
unset REC_ADD_FAILS
if grep -q '^deadline set parked-rl-20261209 due 2026-12-09T11:00-05:00$' "$REC_CALLS"; then echo "ok   an id already in the list gets its due moved instead"
else echo "FAIL parked set fallback: rec=$(cat "$REC_CALLS")"; failures=$((failures + 1)); fi

bl_try nopark "WORKING 3:05 PM the parked file is read | not a park" "$TMP/pk-out3"
if [ "$(rec_calls)" = 0 ] && ! grep -q '^parked' "$TMP/pk-out3"; then echo "ok   a line that mentions parked but is no park adds nothing"
else echo "FAIL not a park: rec=$(cat "$REC_CALLS") out=$(cat "$TMP/pk-out3")"; failures=$((failures + 1)); fi

bl_try baddate "PARKED until someday" "$TMP/pk-out4"
if [ "$(rec_calls)" = 0 ] && grep -q '^parked with no readable date: rl' "$TMP/pk-out4"; then echo "ok   a park whose date does not read is named to the hub"
else echo "FAIL bad date: rec=$(cat "$REC_CALLS") out=$(cat "$TMP/pk-out4")"; failures=$((failures + 1)); fi

bl_try pass "PARKED until Wed 9 Dec 11 AM" "$TMP/pk-out5"
: > "$REC_CALLS"; su_again "$TMP/pk-out6"
if [ "$(rec_calls)" = 0 ]; then echo "ok   the same PARKED line, touched again, adds no second row"
else echo "FAIL parked repeat: rec=$(cat "$REC_CALLS")"; failures=$((failures + 1)); fi
rm -f "$su_rep" "$rc_home/.config/afa/machine"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch parked tests passed"
