#!/usr/bin/env bash
# DONE line 1 with only a /pull/new/ branch page (not a real PR) should wake the hub and ask the lane to rewrite.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$rl_hand"
printf '%s' "none" > "$JOB_FILE"
printf '%s\n' "$idle_pane" > "$RC_PANE"

# /pull/new/ branch page on DONE line 1: wakes hub and asks lane to rewrite.
rl_reset; rm -f "$rl_dir"/.reportseen-* "$rl_dir"/.doneprurl-* "$rl_dir"/.doneproof-*; : > "$SEND_LOG"; echo 50 > "$CTX_FILE"
( sleep 1; printf '%s\n' "DONE opened branch page https://github.com/TortoiseWolfe/Claude_Commandz/pull/new/lane/hub-tool-fixes" > "$rl_hand/report.md" ) &
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 8 bash "$SCRIPT" --max-min 5 rl > "$TMP/prnew-out" 2>&1 ) || true
if grep -q 'done without real PR URL: rl' "$TMP/prnew-out"; then
  echo "ok   DONE line with /pull/new/ link wakes hub"
else
  echo "FAIL DONE /pull/new/ should wake: $(cat "$TMP/prnew-out")"; failures=$((failures + 1))
fi
if grep -q 'real PR link' "$SEND_LOG" && grep -q 'pull/<number>' "$SEND_LOG"; then
  echo "ok   lane asked to rewrite with real PR link"
else
  echo "FAIL rewrite message missing: $(cat "$SEND_LOG")"; failures=$((failures + 1))
fi

# same line again: no repeat wake
: > "$SEND_LOG"
( sleep 1; touch "$rl_hand/report.md" ) &
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 8 bash "$SCRIPT" --max-min 5 rl > "$TMP/prnew-out2" 2>&1 ) || true
if grep -q 'done without real PR URL' "$TMP/prnew-out2"; then
  echo "FAIL repeated /pull/new/ wake: $(cat "$TMP/prnew-out2")"; failures=$((failures + 1))
else
  echo "ok   same DONE /pull/new/ line does not wake again"
fi

# real PR link: no wake
rm -f "$rl_dir"/.doneprurl-* "$rl_dir"/.doneproof-*
: > "$SEND_LOG"
( sleep 1; printf '%s\n' "DONE PR opened https://github.com/TortoiseWolfe/Claude_Commandz/pull/479 items 0" > "$rl_hand/report.md"; printf '\n## Proof\n- none\n' >> "$rl_hand/report.md" ) &
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 8 bash "$SCRIPT" --max-min 5 rl > "$TMP/prreal-out" 2>&1 ) || true
if grep -q 'done without real PR URL' "$TMP/prreal-out" || grep -q 'WAKE-REASON done-bad-pr-url' "$TMP/prreal-out"; then
  echo "FAIL real PR link should not wake: $(cat "$TMP/prreal-out")"; failures=$((failures + 1))
else
  echo "ok   real /pull/<number> link does not wake"
fi
if grep -q 'pull/new/ branch page' "$SEND_LOG"; then
  echo "FAIL real PR link sent bad-pr rewrite: $(cat "$SEND_LOG")"; failures=$((failures + 1))
else
  echo "ok   real PR link sends no bad-pr rewrite"
fi

if [ "$failures" -gt 0 ]; then
  echo "FAIL $failures case(s)"
  exit 1
fi
echo "ok   all done-pr-url cases passed"
