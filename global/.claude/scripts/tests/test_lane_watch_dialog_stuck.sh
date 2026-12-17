#!/usr/bin/env bash
# Tests for lane_watch.sh, part 8: a lane whose screen shows a guard or permission dialog (the Blast Radius "Run it?" dialog, a Claude Code
# permission prompt) for more than LANE_WATCH_DIALOG_STUCK_MIN minutes (default 10) wakes the hub once (dialog_stuck_check). 16 Dec 2026: a
# Blast Radius dialog sat on a lane's screen for about two hours and nobody was told. The match is lane.sh's own LANE_DIALOG_RE, the text
# `lane.sh --status` and lane_screen_state read. Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

blast_pane=$(printf '%s\n' '⏺ Bash(rm -rf ./build)' '  Blast Radius stopped a command' '  Run it?' '  1. Run it' '  2. Hold, ask me again')
since="$rl_dir/.dialogsince-rl"; stuck="$rl_dir/.dialogstuck-rl"
ds_watch() { # ds_watch <pane> <minutes the dialog has already been up, or none> <out> [stuck-minutes]
  rl_reset; rm -f "$since" "$stuck" "$rl_dir/.dialog-rl"
  printf '%s\n' "$1" > "$RC_PANE"
  [ "$2" = none ] || date -d "-$2 min" +%s > "$since"
  LANE_WATCH_DIALOG_STUCK_MIN="${4:-10}" rl_watch 50 4 "$3"
}
ds_ok() { # ds_ok <label> <test command...>
  local label=$1; shift
  if "$@"; then echo "ok   $label"; else echo "FAIL $label"; failures=$((failures + 1)); fi
}
woke() { grep -q '^stuck on a dialog: rl ' "$1"; }

ds_watch "$blast_pane" 12 "$TMP/ds-out1"
ds_ok "a Blast Radius dialog up 12 minutes wakes the hub, with the minutes" grep -qE '^stuck on a dialog: rl .*1[2-9] min' "$TMP/ds-out1"
ds_ok "the wake carries the dialog's screen lines" grep -q 'screen: .*Blast Radius stopped a command' "$TMP/ds-out1"
ds_ok "the wake is marked, so it is named once" test -e "$stuck"

ds_watch "$blast_pane" 3 "$TMP/ds-out2"
ds_ok "a dialog up only 3 minutes wakes nobody" bash -c '! grep -q "^stuck on a dialog" "$1"' _ "$TMP/ds-out2"
ds_ok "a dialog seen for the first time starts its clock" test -s "$since"

ds_watch "$blast_pane" none "$TMP/ds-out3"
ds_ok "a dialog with no clock yet wakes nobody and starts the clock" bash -c '! grep -q "^stuck on a dialog" "$1" && [ -s "$2" ]' _ "$TMP/ds-out3" "$since"

ds_watch "$blast_pane" 12 "$TMP/ds-out4"
LANE_WATCH_DIALOG_STUCK_MIN=10 rl_watch 50 4 "$TMP/ds-out4b"
ds_ok "a second watcher does not name the same stuck dialog again" bash -c '! grep -q "^stuck on a dialog" "$1"' _ "$TMP/ds-out4b"

printf '%s\n' "$idle_pane" > "$RC_PANE"
LANE_WATCH_DIALOG_STUCK_MIN=10 rl_watch 50 4 "$TMP/ds-out5"
ds_ok "the clock and the mark are cleared when the dialog is gone" bash -c '[ ! -e "$1" ] && [ ! -e "$2" ]' _ "$since" "$stuck"

ds_watch "$busy_pane" 30 "$TMP/ds-out6"
ds_ok "a lane that is only working is never stuck on a dialog" bash -c '! grep -q "^stuck on a dialog" "$1"' _ "$TMP/ds-out6"

permission_pane=$(printf '%s\n' '⏺ Read(/etc/hosts)' '  Do you want to proceed?' '  ❯ 1. Yes' '  Esc to cancel')
ds_watch "$permission_pane" 12 "$TMP/ds-out7"
ds_ok "a Claude Code permission prompt up 12 minutes is named stuck too" woke "$TMP/ds-out7"

ds_watch "$blast_pane" 12 "$TMP/ds-out8" 0
ds_ok "LANE_WATCH_DIALOG_STUCK_MIN=0 turns the wake off" bash -c '! grep -q "^stuck on a dialog" "$1"' _ "$TMP/ds-out8"

ds_watch "$blast_pane" 12 "$TMP/ds-out9" 20
ds_ok "LANE_WATCH_DIALOG_STUCK_MIN raises the line (12 minutes is under 20)" bash -c '! grep -q "^stuck on a dialog" "$1"' _ "$TMP/ds-out9"

# The watcher and lane.sh must read the same dialog text: lane.sh is where the pattern lives.
lane_re=$(sed -nE "s/^LANE_DIALOG_RE='(.*)'\$/\1/p" "$(dirname "$SCRIPT")/lane.sh" | head -1)
watch_re=$(sed -nE "s/^GUARD_DIALOG_RE='(.*)'\$/\1/p" "$SCRIPT" | head -1)
ds_ok "lane_watch.sh's GUARD_DIALOG_RE is lane.sh's LANE_DIALOG_RE" test -n "$lane_re" -a "$lane_re" = "$watch_re"

rm -f "$since" "$stuck" "$rl_dir/.dialog-rl"
[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch dialog-stuck tests passed"
