#!/usr/bin/env bash
# Tests for lane_watch.sh: the stale root-check stamp (check_rootcheck, Claude_Commandz issue 180). 13 Dec 2026: the WSL service jammed, the 15-minute root
# check never ran its 3:15 AM pass, and nothing woke the hub. wsl_root_check.py writes wsl-root-check.last on every run, so a stamp older than 20 minutes means
# the check is not running: the hub is woken once per stale spell with a "rootcheck: ..." line. A machine with no stamp file is silent.
# Shared setup: lane_watch_common.sh. The stamp is a file in the test folder; no real state folder is read.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

got=$(wake_classify "rootcheck: the 15-minute root check has not run for 45 minutes")
if [ "$got" = "rootcheck -" ] && [ "$(wake_code rootcheck)" = rootcheck ]; then echo "ok   a rootcheck line maps to the rootcheck wake code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi

STAMP="$TMP/wsl-root-check.last"
rc_watch() { # rc_watch <out> [stamp file]
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_ROOTCHECK_LAST="${2:-$STAMP}" LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
}
fresh() { printf '3:00 AM | 0 change(s), 0 problem(s)\n' > "$STAMP"; }

# A stamp from a minute ago: nothing happens.
rm -f "$rl_dir"/.rootstale; fresh
rc_watch "$TMP/rc-out1"
if ! grep -q '^rootcheck: ' "$TMP/rc-out1"; then echo "ok   a fresh stamp wakes nobody"; else echo "FAIL fresh: $(cat "$TMP/rc-out1")"; failures=$((failures + 1)); fi

# A stamp 45 minutes old: one wake that names the age and the full Windows restart.
touch -d '45 minutes ago' "$STAMP"
rc_watch "$TMP/rc-out2"
if [ "$(head -n 1 "$TMP/rc-out2")" = "WAKE-REASON rootcheck" ] && grep -q '^rootcheck: the 15-minute root check has not run for 4[0-9] minutes' "$TMP/rc-out2" && grep -q 'full Windows restart' "$TMP/rc-out2"; then
  echo "ok   a stamp 45 minutes old wakes the hub with WAKE-REASON rootcheck and names the Windows restart"
else echo "FAIL stale wake: $(cat "$TMP/rc-out2")"; failures=$((failures + 1)); fi

# Still stale on the next poll: named once.
rc_watch "$TMP/rc-out3"
if ! grep -q '^rootcheck: ' "$TMP/rc-out3"; then echo "ok   the same stale spell is not named again"; else echo "FAIL repeated: $(cat "$TMP/rc-out3")"; failures=$((failures + 1)); fi

# A fresh stamp closes the spell; a new stale stamp is named again.
fresh
rc_watch "$TMP/rc-out4"
if ! grep -q '^rootcheck: ' "$TMP/rc-out4" && [ ! -e "$rl_dir/.rootstale" ]; then echo "ok   a fresh stamp closes the spell"; else echo "FAIL recovery: $(cat "$TMP/rc-out4")"; failures=$((failures + 1)); fi
touch -d '90 minutes ago' "$STAMP"
rc_watch "$TMP/rc-out5"
if grep -q '^rootcheck: the 15-minute root check has not run for' "$TMP/rc-out5"; then echo "ok   a new stale spell after recovery is named again"; else echo "FAIL second spell: $(cat "$TMP/rc-out5")"; failures=$((failures + 1)); fi

# No stamp file at all (a machine that does not run the check): silent.
rm -f "$rl_dir"/.rootstale
rc_watch "$TMP/rc-out6" "$TMP/no-such-stamp"
if ! grep -q '^rootcheck: ' "$TMP/rc-out6"; then echo "ok   a machine with no stamp file is silent"; else echo "FAIL missing stamp: $(cat "$TMP/rc-out6")"; failures=$((failures + 1)); fi

[ "$failures" -eq 0 ] || { echo "$failures FAILED"; exit 1; }
echo "all ok"
