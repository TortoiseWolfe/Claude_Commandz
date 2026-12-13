#!/usr/bin/env bash
# Tests for lane_watch.sh issue 101 (9 Dec 2026): a wake carries what the hub would go and read, and --follow keeps the watcher alive so one wake
# costs the hub one turn. A report wake carries line 1 of the report (cut to 300 characters), a turn-ended wake the lane's last few screen lines
# (blank and border lines dropped), and --follow prints each wake as one block and goes on watching, skipping an identical block for 30 minutes.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

# --- wake_line1: line 1 only, control characters removed, cut with "..." past the limit -------------------------------------------------------
f="$TMP/l1.md"
printf 'DONE 1:00 PM | items 3\nsecond line\n' > "$f"
if [ "$(wake_line1 "$f")" = "DONE 1:00 PM | items 3" ]; then ok "wake_line1 gives line 1 only"; else bad "wake_line1 plain: $(wake_line1 "$f")"; fi
printf 'BLOCKED \033[31mred\033[0m \a bell\n' > "$f"
if [ "$(wake_line1 "$f")" = "BLOCKED [31mred[0m  bell" ]; then ok "wake_line1 drops escape and bell characters"; else bad "wake_line1 control: $(wake_line1 "$f" | od -c | head -3)"; fi
long=$(printf 'x%.0s' $(seq 1 400))
printf '%s\n' "$long" > "$f"
got=$(wake_line1 "$f")
if [ "${#got}" = 303 ] && [ "${got: -3}" = "..." ]; then ok "wake_line1 cuts a 400-character line to 300 and says so"; else bad "wake_line1 long: ${#got}"; fi
got=$(LANE_WATCH_LINE1_MAX=20 wake_line1 "$f")
if [ "${#got}" = 23 ]; then ok "LANE_WATCH_LINE1_MAX sets the cut"; else bad "wake_line1 max 20: ${#got}"; fi
if [ -z "$(wake_line1 "$TMP/no-such-file")" ]; then ok "wake_line1 of a missing file is empty and does not fail"; else bad "wake_line1 missing"; fi

# --- wake_screen: blanks, borders and a bare prompt dropped; the last 6 lines kept -------------------------------------------------------------
scr=$(printf '%s\n' '⏺ one' '' '⏺ two' '─────────────' '⏺ three' '⏺ four' '╭───────╮' '│ box   │' '╰───────╯' '⏺ five' '⏺ six' '⏺ seven' '✻ Worked for 4m · done 1:05 PM' '───────' '❯ ' '')
got=$(printf '%s\n' "$scr" | wake_screen)
want=$(printf '%s\n' '⏺ four' '⏺ five' '⏺ six' '⏺ seven' '✻ Worked for 4m · done 1:05 PM' '│ box   │' | sort)
# the box row has text, so it stays; the order is the pane's order
if [ "$(printf '%s\n' "$got" | wc -l)" = 6 ] && printf '%s\n' "$got" | grep -q 'done 1:05 PM' && ! printf '%s\n' "$got" | grep -qE '^(─|╭|╰|❯)'; then ok "wake_screen keeps the last 6 lines and drops borders and the bare prompt"; else bad "wake_screen: $got"; fi
if printf '%s\n' "$got" | tail -n 1 | grep -q 'done 1:05 PM'; then ok "wake_screen ends on the turn-done line"; else bad "wake_screen order: $got"; fi
got=$(printf '%s\n' "$scr" | LANE_WATCH_SCREEN_LINES=2 wake_screen)
if [ "$(printf '%s\n' "$got" | wc -l)" = 2 ]; then ok "LANE_WATCH_SCREEN_LINES sets how many lines"; else bad "wake_screen 2: $got"; fi
longline=$(printf 'y%.0s' $(seq 1 300))
if [ "$(printf '%s\n' "$longline" | wake_screen | awk '{print length($0)}')" = 200 ]; then ok "wake_screen cuts a long line to 200 characters"; else bad "wake_screen long line"; fi
if [ -z "$(printf '\n\n───\n❯ \n' | wake_screen)" ]; then ok "a pane of only blanks and borders gives nothing"; else bad "wake_screen empty pane"; fi

# --- a report wake carries line 1 ---------------------------------------------------------------------------------------------------------
su_watch "BLOCKED | needs the hub to answer one question | items 2" "$TMP/ro-1"
if grep -q '^report: rl ' "$TMP/ro-1" && grep -q '^  line 1: BLOCKED | needs the hub to answer one question | items 2$' "$TMP/ro-1"; then
  ok "a report wake carries line 1 of the report"
else bad "report wake: $(cat "$TMP/ro-1")"; fi
if [ "$(head -n 1 "$TMP/ro-1")" = "WAKE-REASON report" ]; then ok "the wake still starts with WAKE-REASON report"; else bad "wake reason line: $(head -n 1 "$TMP/ro-1")"; fi
su_watch "BLOCKED | $long" "$TMP/ro-2"
if grep -q '^  line 1: BLOCKED | x*\.\.\.$' "$TMP/ro-2" && [ "$(grep '^  line 1: ' "$TMP/ro-2" | awk '{print length($0)}')" -le 320 ]; then ok "a long line 1 is cut in the wake"; else bad "long report wake: $(cut -c1-120 "$TMP/ro-2")"; fi
rm -f "$su_rep"

# --- a turn-ended wake carries the lane's last screen lines ------------------------------------------------------------------------------------
rl_reset; rm -f "$rl_dir"/.reportseen-* "$rl_dir"/.recycle-rl.tried
echo real > "$TURN_FILE"; echo 50 > "$CTX_FILE"
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 8 bash "$SCRIPT" --max-min 5 rl > "$TMP/ro-3" 2>&1 ) &
fw=$!
# the turn ends when the pane's done time changes after the watcher has seen the idle pane
sleep 1.5; printf '%s\n' '⏺ Should I merge pull request 7 now?' '' '╭────────╮' '│ note   │' '╰────────╯' '✻ Worked for 1m 9s · done 1:09 PM' '───────' '❯ ' > "$RC_PANE"
wait "$fw" || true
if grep -q '^idle: rl ended a turn (1:09)' "$TMP/ro-3" && grep -q '^  screen: ⏺ Should I merge pull request 7 now?$' "$TMP/ro-3" && grep -q '^  screen: ✻ Worked for 1m 9s · done 1:09 PM$' "$TMP/ro-3"; then
  ok "a turn-ended wake carries the lane's last screen lines"
else bad "turn wake: $(cat "$TMP/ro-3")"; fi
if ! grep -qE '^  screen: (─|╭|╰|❯)' "$TMP/ro-3"; then ok "the turn wake leaves out border and bare prompt lines"; else bad "turn wake borders: $(cat "$TMP/ro-3")"; fi
: > "$TURN_FILE"; printf '%s\n' "$idle_pane" > "$RC_PANE"

# --- --follow: the watcher does not exit on a wake --------------------------------------------------------------------------------------------
rl_reset; rm -f "$rl_dir"/.stepurl-* "$rl_dir"/.reportseen-*; : > "$SEND_LOG"; echo 50 > "$CTX_FILE"
( rc=0; HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 9 bash "$SCRIPT" --follow --max-min 5 rl > "$TMP/fo-1" 2>&1 || rc=$?; echo "$rc" > "$TMP/fo-1.rc" ) &
fw=$!
sleep 1.5; printf 'BLOCKED | first question\n' > "$su_rep"
sleep 3; printf 'QUESTION | second question\n' > "$su_rep"
wait "$fw" || true
if [ "$(cat "$TMP/fo-1.rc")" = 124 ]; then ok "--follow keeps running after a wake (it ended only when the test's timeout stopped it)"; else bad "--follow exited on its own, rc $(cat "$TMP/fo-1.rc"): $(cat "$TMP/fo-1")"; fi
if [ "$(grep -c '^WAKE-REASON report$' "$TMP/fo-1")" = 2 ] && grep -q '^  line 1: BLOCKED | first question$' "$TMP/fo-1" && grep -q '^  line 1: QUESTION | second question$' "$TMP/fo-1"; then
  ok "--follow prints each report change as its own block, line 1 included"
else bad "--follow blocks: $(cat "$TMP/fo-1")"; fi
# A report is news once. Before the fix --follow never marked it seen, so every poll named it again and only the "identical block" skip hid the
# repeats: when a sub-check's words changed between polls (issue 184), the same report printed twice. The fake helper below says something new on
# every call, which is the worst case; one BLOCKED report must still give exactly one block, however many polls pass.
cat > "$TMP/changing_helper.py" <<'PYEOF'
import os, sys
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "changing_helper.count")
n = int(open(p).read()) + 1 if os.path.exists(p) else 1
open(p, "w").write(str(n))
print("call %d" % n)
sys.exit(2)
PYEOF
rm -f "$TMP/changing_helper.count"
rl_reset; rm -f "$rl_dir"/.stepurl-* "$rl_dir"/.reportseen-* "$rl_dir"/.blockedowner-*; rm -f "$su_rep"
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 BLOCKED_LANES_PY="$TMP/changing_helper.py" \
    timeout 8 bash "$SCRIPT" --follow --max-min 5 rl > "$TMP/fo-5" 2>&1 ) &
fw=$!
sleep 1.5; printf 'BLOCKED | only question\n' > "$su_rep"
wait "$fw" || true
n=$(grep -c '^  line 1: BLOCKED | only question$' "$TMP/fo-5" || true)
if [ "$n" = 1 ]; then ok "--follow names one report once, even when a sub-check's words change on every poll"; else bad "--follow named one report $n times: $(cat "$TMP/fo-5")"; fi
rm -f "$su_rep"
rl_reset
( rc=0; HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
    timeout 8 bash "$SCRIPT" --max-min 5 rl > "$TMP/fo-2" 2>&1 || rc=$?; echo "$rc" > "$TMP/fo-2.rc" ) &
fw=$!
sleep 1.5; printf 'BLOCKED | first question\n' > "$su_rep"
sleep 3; printf 'QUESTION | second question\n' > "$su_rep"
wait "$fw" || true
if [ "$(cat "$TMP/fo-2.rc")" = 0 ] && [ "$(grep -c '^WAKE-REASON report$' "$TMP/fo-2")" = 1 ]; then ok "without --follow the watcher still exits on the first wake"; else bad "no --follow: rc $(cat "$TMP/fo-2.rc"): $(cat "$TMP/fo-2")"; fi
rm -f "$su_rep"

# --- --follow: a condition the poll names every time prints once, not every poll ---------------------------------------------------------------
# --check 'true' passes on every poll, so it names itself every poll; a fresh watcher per wake never printed it twice.
rl_reset; rm -f "$rl_dir"/.reportseen-*; rm -f "${LANE_WATCH_WAKE_LOG:-$rl_dir/wake.log}"
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 \
    timeout 7 bash "$SCRIPT" --follow --max-min 5 --check true rl > "$TMP/fo-3" 2>&1 ) || true
n=$(grep -c '^check passed: true$' "$TMP/fo-3" || true)
if [ "$n" = 1 ]; then ok "--follow prints a standing condition once, not on every poll"; else bad "--follow repeat: $n blocks: $(cat "$TMP/fo-3")"; fi
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_WATCH_FOLLOW_REPEAT_MIN=0 \
    timeout 7 bash "$SCRIPT" --follow --max-min 5 --check true rl > "$TMP/fo-4" 2>&1 ) || true
n=$(grep -c '^check passed: true$' "$TMP/fo-4" || true)
if [ "$n" -ge 3 ]; then ok "LANE_WATCH_FOLLOW_REPEAT_MIN=0 lets a repeat through every poll"; else bad "--follow repeat 0: $n blocks"; fi
if [ -s "${LANE_WATCH_WAKE_LOG:-$rl_dir/wake.log}" ] && grep -q "$(printf '\tcheck')" "${LANE_WATCH_WAKE_LOG:-$rl_dir/wake.log}"; then ok "--follow logs each wake it prints to the wake log"; else bad "--follow wake log: $(tail -3 "${LANE_WATCH_WAKE_LOG:-$rl_dir/wake.log}" 2>&1)"; fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch one-read wake tests passed"
