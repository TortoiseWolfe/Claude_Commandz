#!/usr/bin/env bash
# Tests for the "hub wakes that do nothing" fixes in lane_watch.sh (31 Oct 2026, the second PC's note): a turn end right after a report,
# a routine HOURLY/STATUS report, a report that lands between a wake and the re-arm, a dead watcher, and the longer idle heartbeat.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"
export LANE_WATCH_IDLE_REMIND_MIN=0   # these cases are about wakes the hub should not get; the idle reminder has its own cases in test_lane_watch_reminders.sh

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane_watch.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-watch-quiet.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export WSL_BRIDGE_WATCHDOG="$TMP/fake-watchdog.py" WSL_BRIDGE_STATE="$TMP/bridge-state"
printf 'pass\n' > "$WSL_BRIDGE_WATCHDOG"
failures=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; failures=$((failures + 1)); }

# A fake home with one live lane, q, whose pane we control.
H="$TMP/home"; LANES="$H/.claude/state/lanes"; RDIR="$LANES/2026-10-31-q"
mkdir -p "$H/.claude/scripts" "$RDIR" "$TMP/bin"
cat > "$H/.claude/scripts/lane.sh" <<'SH'
#!/usr/bin/env bash
case "$1" in
  --status)
    if [ -e "${STALE_FLAG:-/nonexistent}" ]; then   # a report the lane has gone past (stale_note reads this)
      echo "q  report:stale  idle"; echo "    report stale: the lane got input after report.md was written; the report is not its last word"
    else echo "q  report:no  idle"; fi
    echo "    dir:/x model:sonnet" ;;
  --send) printf '%s\t%s\n' "$2" "$3" >> "${SEND_LOG:-/dev/null}" ;;
  --ctx) echo 10 ;;
  --turn) : ;;
  --recycle-point) echo 120 ;;
esac
SH
chmod +x "$H/.claude/scripts/lane.sh"
cat > "$TMP/bin/tmux" <<'SH'
#!/usr/bin/env bash
case "$1" in
  list-windows) echo q ;;
  capture-pane) cat "$PANE" ;;
esac
SH
chmod +x "$TMP/bin/tmux"
printf 'import sys\nprint("none")\n' > "$TMP/dispatch.py"
export PANE="$TMP/pane" HUB_INBOX="$TMP/hub-inbox.md"
: > "$HUB_INBOX"
pane_done() { printf '%s\n' '⏺ ok' "✻ Worked for 1m 0s · done $1" '❯ ' > "$PANE"; }

# watch <seconds> <max-min> [env...]: run the watcher on lane q; prints its output.
watch() {
  local secs=$1 mx=$2; shift 2
  env HOME="$H" PATH="$TMP/bin:$PATH" OPENCLAW_DISPATCH="$TMP/dispatch.py" OPENCLAW_RECONCILE=/nonexistent LANE_WATCH_POLL=1 LANE_WATCH_SETTLE=0 \
    LANE_WATCH_IDLE_MAX_MIN=0 "$@" timeout "$secs" bash "$SCRIPT" --max-min "$mx" q 2>&1 || true
}
reset() { rm -f "$RDIR/report.md" "$LANES"/.reportseen-q "$LANES"/.recycle-q.* ; : > "$HUB_INBOX"; }

# 1. The turn that wrote the report ends after the hub was shown the report: silent. Past the grace, it wakes.
reset; pane_done "1:05 PM"; echo "DONE all fixed" > "$RDIR/report.md"; touch -d '10 seconds ago' "$RDIR/report.md"
( sleep 2; pane_done "1:09 PM" ) &
out=$(watch 7 5); wait
if ! printf '%s\n' "$out" | grep -q '^idle:'; then ok "a turn ending right after a report wakes nobody"; else bad "turn end after report woke the hub: $out"; fi
reset; pane_done "1:05 PM"; echo "DONE all fixed" > "$RDIR/report.md"; touch -d '20 minutes ago' "$RDIR/report.md"
( sleep 2; pane_done "1:09 PM" ) &
out=$(watch 7 5); wait
if printf '%s\n' "$out" | grep -q '^idle: q ended a turn (1:09)'; then ok "a turn ending long after the report still wakes the hub"; else bad "late turn end stayed silent: $out"; fi
reset; pane_done "1:05 PM"
( sleep 2; pane_done "1:09 PM" ) &
out=$(watch 7 5); wait
if printf '%s\n' "$out" | grep -q '^idle: q ended a turn'; then ok "a turn end with no report at all still wakes the hub"; else bad "turn end with no report stayed silent: $out"; fi

# 2. A report whose line 1 starts HOURLY or STATUS is routine and wakes nobody; anything else wakes.
for first in "HOURLY 3:00 PM all well" "STATUS scanning 40 of 90"; do
  reset; pane_done "1:05 PM"
  ( sleep 2; printf '%s\nmore\n' "$first" > "$RDIR/report.md" ) &
  out=$(watch 6 5); wait
  if ! printf '%s\n' "$out" | grep -q '^report:'; then ok "report line 1 '${first%% *}' is routine and wakes nobody"; else bad "routine report woke the hub: $out"; fi
done
reset; pane_done "1:05 PM"
( sleep 2; printf 'DONE shipped\n' > "$RDIR/report.md" ) &
out=$(watch 6 5); wait
if printf '%s\n' "$out" | grep -q '^report: q '; then ok "a DONE report wakes the hub"; else bad "DONE report did not wake: $out"; fi
if [ -f "$LANES/.reportseen-q" ]; then ok "a shown report writes the seen stamp"; else bad "no seen stamp written"; fi
reset; pane_done "1:05 PM"
( sleep 2; printf 'HOURLY ok\n' > "$RDIR/report.md" ) &
out=$(watch 6 5); wait
( sleep 2; printf 'BLOCKED need a decision\n' > "$RDIR/report.md" ) &
out=$(watch 6 5); wait
if printf '%s\n' "$out" | grep -q '^report: q '; then ok "a routine report followed by a BLOCKED one still wakes"; else bad "BLOCKED after HOURLY missed: $out"; fi

# 2b. 4 Dec 2026 (efficiency plan step 3, lane lw-quiet): a lane rewriting WORKING with new words is progress, not news. The hub is woken for the
# other status words, for a stale line 1 and for a time ahead of the clock, as before.
export SEND_LOG="$TMP/send-log" STALE_FLAG="$TMP/stale-flag"
printf 'import sys\nsys.exit(0)\n' > "$TMP/music-ok.py"; export MUSIC_CARD_CHECK="$TMP/music-ok.py"   # the fake home has no music_card_check.py; a check that cannot run wakes the hub by itself
# Report times come from the clock, never typed: a fixed "1:20 PM" is 693 minutes ahead of a CI runner (UTC) reading 1:47 AM, and the watcher's
# stamp-ahead check rightly woke the hub (5 Dec 2026, PR 510's CI, twice). The old time is 30 minutes back, the new one a minute back: never ahead.
t_old=$(date -d '30 minutes ago' '+%-I:%M %p'); t_new=$(date -d '1 minute ago' '+%-I:%M %p')
wq_case() { # wq_case <label> <first line 1> <new line 1> <want yes|no> [watch env...]
  local label=$1 old=$2 new=$3 want=$4 got=no; shift 4
  reset; pane_done "1:05 PM"; : > "$SEND_LOG"
  printf '%s\nbody\n' "$old" > "$RDIR/report.md"; touch -d '10 minutes ago' "$RDIR/report.md"
  ( sleep 2; printf '%s\nbody changed\n' "$new" > "$RDIR/report.md" ) &
  out=$(watch 6 5 "$@"); wait
  printf '%s\n' "$out" | grep -q '^report: q ' && got=yes
  if [ "$got" = "$want" ]; then ok "$label"; else bad "$label: want wake=$want, got $got: $out"; fi
}
wq_case "WORKING rewritten as WORKING with new words wakes nobody" "WORKING $t_old | step 1 of 5" "WORKING $t_new | step 2 of 5" no
if [ -z "$out" ]; then ok "... the watcher printed nothing at all (no WAKE-REASON)"; else bad "quiet WORKING rewrite printed: $out"; fi
if [ "$(cat "$LANES/.reportseen-q" 2>/dev/null)" = "$(stat -c %Y "$RDIR/report.md")" ]; then ok "... and the seen stamp moves on, so a re-armed watcher stays quiet too"; else bad "seen stamp not written for a quiet rewrite"; fi
out=$(watch 4 5)
if ! printf '%s\n' "$out" | grep -q '^report:'; then ok "... a re-armed watcher does not wake on that rewrite"; else bad "re-armed watcher woke on a quiet rewrite: $out"; fi
wq_case "WORKING <time> | x rewritten as WORKING with no time wakes nobody" "WORKING $t_old | a" "WORKING | b" no
wq_case "a WORKING line that moves to DONE wakes the hub" "WORKING $t_old | a" "DONE shipped, items 0" yes
wq_case "QUEUE EMPTY wakes the hub" "WORKING $t_old | a" "QUEUE EMPTY items 3" yes
wq_case "BLOCKED wakes the hub" "WORKING $t_old | a" "BLOCKED (hub: needs the token)" yes
wq_case "STEP-FOR-JONATHAN wakes the hub" "WORKING $t_old | a" "STEP-FOR-JONATHAN open https://example.com/x and click Approve" yes
wq_case "QUESTION wakes the hub" "WORKING $t_old | a" "QUESTION which of the two" yes
wq_case "a lane-made card word (READY FOR OK card) wakes the hub" "WORKING $t_old | a" "READY FOR OK card: the draft is staged" yes
wq_case "a WORKING line that itself says BLOCKED wakes the hub" "WORKING $t_old | a" "WORKING | BLOCKED on the token, waiting" yes
wq_case "DONE rewritten as DONE with new words still wakes (a finished lane's new word)" "DONE a, items 0" "DONE b, items 0" yes
: > "$STALE_FLAG"
wq_case "a WORKING line whose report is stale still wakes the hub, with the stale note" "WORKING $t_old | a" "WORKING $t_new | b" yes STALE_FLAG="$STALE_FLAG"
if printf '%s\n' "$out" | grep -q 'report stale:'; then ok "... and the stale note rides on the wake line"; else bad "stale note missing: $out"; fi
rm -f "$STALE_FLAG"
ahead=$(date -d '+6 hours' '+%-I:%M %p')
wq_case "a WORKING line with a time 6 hours ahead of the clock is not wake-by-report" "WORKING $t_old | a" "WORKING $ahead | b" no
if printf '%s\n' "$out" | grep -q '^stamp ahead: q ' && grep -q 'but the clock read' "$SEND_LOG"; then ok "... but the time-ahead check wakes the hub and sends the lane its correction"; else bad "stamp-ahead lost on a quiet WORKING line: out=$out send=$(cat "$SEND_LOG")"; fi

# 3. A report that landed between the last wake and the next watcher's start is still news, through the seen stamp.
reset; pane_done "1:05 PM"; echo "DONE a" > "$RDIR/report.md"
old=$(( $(stat -c %Y "$RDIR/report.md") - 100 )); printf '%s' "$old" > "$LANES/.reportseen-q"
out=$(watch 4 5)
if printf '%s\n' "$out" | grep -q '^report: q '; then ok "a report newer than the hub's last-seen stamp wakes the new watcher"; else bad "gap report missed: $out"; fi
reset; pane_done "1:05 PM"; echo "DONE a" > "$RDIR/report.md"
printf '%s' "$old" > "$LANES/.reportseen-q"; touch -d '2 hours ago' "$LANES/.reportseen-q"
out=$(watch 4 5)
if ! printf '%s\n' "$out" | grep -q '^report:'; then ok "a stale seen stamp (2 hours) is ignored"; else bad "stale stamp used: $out"; fi
reset; pane_done "1:05 PM"; echo "DONE a" > "$RDIR/report.md"
printf '%s' "$(stat -c %Y "$RDIR/report.md")" > "$LANES/.reportseen-q"
out=$(watch 4 5)
if ! printf '%s\n' "$out" | grep -q '^report:'; then ok "a report the hub was already shown does not wake the next watcher"; else bad "shown report woke again: $out"; fi

# 4. Dead-watcher check (hub_watcher_check), called by the 15-minute pass.
( source "$SCRIPT"
  recycle_dir="$TMP/wd"; mkdir -p "$recycle_dir"
  export LANE_WATCH_RECORD="$TMP/rec.sh" LANE_WATCH_TRAY="$TMP/tray.py" LANE_WATCH_DEAD_SECS=600
  printf '#!/usr/bin/env bash\necho "$*" >> "%s/rec.log"\n' "$TMP" > "$TMP/rec.sh"; chmod +x "$TMP/rec.sh"
  cat > "$TMP/tray.py" <<PY
import sys
open("$TMP/tray.log", "a").write(" ".join(sys.argv[1:]) + "\\n")
PY
  : > "$TMP/rec.log"; : > "$TMP/tray.log"
  chk() { # chk <label> <want inbox lines> <want pings>
    local a b; a=$(wc -l < "$TMP/rec.log"); b=$(wc -l < "$TMP/tray.log")
    if [ "$a" = "$2" ] && [ "$b" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: inbox lines $a (want $2), pings $b (want $3)"; exit 1; fi
  }
  export LANE_WATCH_PROCLIST=""
  hub_watcher_check 0; chk "no lane open: nothing said" 0 0
  hub_watcher_check 3; chk "lanes open, no watcher, first pass: only marked" 0 0
  [ -e "$recycle_dir/.no-watcher" ] || { echo "FAIL no mark written"; exit 1; }
  printf '%s' "$(( $(date +%s) - 700 ))" > "$recycle_dir/.no-watcher"
  hub_watcher_check 3; chk "no watcher for over 10 minutes: one inbox line and one ping" 1 1
  grep -q '^inbox Hub: no lane_watch.sh watcher' "$TMP/rec.log" || { echo "FAIL inbox line text: $(cat "$TMP/rec.log")"; exit 1; }
  hub_watcher_check 3; chk "... and the same gap is named only once" 1 1
  export LANE_WATCH_PROCLIST="1234 /usr/bin/bash /home/x/.claude/scripts/lane_watch.sh --max-min 45"
  hub_watcher_check 3; chk "a running watcher clears the alarm" 1 1
  [ ! -e "$recycle_dir/.no-watcher" ] && [ ! -e "$recycle_dir/.no-watcher-named" ] || { echo "FAIL marks not cleared"; exit 1; }
  export LANE_WATCH_PROCLIST="1235 bash /home/x/.claude/scripts/lane_watch.sh --recycle-once"
  hub_watcher_check 3; printf '%s' "$(( $(date +%s) - 700 ))" > "$recycle_dir/.no-watcher"; hub_watcher_check 3
  chk "the 15-minute --recycle-once pass does not count as a watcher; a second gap is named again" 2 2

  # 4b. A watcher started before a /clear: the old session id is gone and the process listing can come back empty, but the watcher
  # wrote its pid in the shared state folder. The check must find it and clear the gap.
  export CLAUDE_SESSION_ID=new-session
  unset LANE_WATCH_PROCLIST
  printf '%s %s\n' "$$" "$(process_start_time $$)" > "$recycle_dir/.lane_watch.pid"
  hub_watcher_check 3; chk "a live pid file clears the alarm even when the process listing is empty" 2 2
  [ ! -e "$recycle_dir/.no-watcher" ] && [ ! -e "$recycle_dir/.no-watcher-named" ] || { echo "FAIL marks not cleared by pid file"; exit 1; }
  # A stale pid file (the process is gone) is not a watcher, so the alarm stands.
  printf '%s 0\n' "$(( $$ + 99999 ))" > "$recycle_dir/.lane_watch.pid"
  printf '%s' "$(( $(date +%s) - 700 ))" > "$recycle_dir/.no-watcher"
  LANE_WATCH_PROCLIST="" hub_watcher_check 3; chk "a stale pid file does not hide a missing watcher" 3 3

  # 4c. A listing that failed is unknown, not "no watcher": it must not write a mark or act on an old one.
  rm -f "$recycle_dir/.lane_watch.pid" "$recycle_dir/.no-watcher" "$recycle_dir/.no-watcher-named"
  export LANE_WATCH_LISTING_FAIL=1
  hub_watcher_check 3; chk "a failed process listing is not a missing watcher" 3 3
  [ ! -e "$recycle_dir/.no-watcher" ] || { echo "FAIL failed listing wrote a mark"; exit 1; }
  printf '%s' "$(( $(date +%s) - 700 ))" > "$recycle_dir/.no-watcher"
  hub_watcher_check 3; chk "... and it leaves an old mark alone instead of naming it" 3 3
  [ -e "$recycle_dir/.no-watcher" ] || { echo "FAIL failed listing cleared the mark"; exit 1; }
  unset LANE_WATCH_LISTING_FAIL
  hub_watcher_check 0; chk "no lane open after all that still clears the marks" 3 3
) > "$TMP/wd.out" 2>&1 || true
cat "$TMP/wd.out"; if grep -q '^FAIL' "$TMP/wd.out" || ! grep -q 'second gap is named again' "$TMP/wd.out"; then failures=$((failures + 1)); fi

# 4d. A real watcher writes its pid and start time in the shared state folder, and its start clears a gap mark from an earlier pass.
reset; pane_done "1:05 PM"
: > "$LANES/.no-watcher"; : > "$LANES/.no-watcher-named"
watch 2 5 >/dev/null 2>&1
if [ -s "$LANES/.lane_watch.pid" ] && grep -qE '^[0-9]+( [0-9]+)?$' "$LANES/.lane_watch.pid"; then
  ok "a watcher writes its pid and start time in the shared state folder"
else bad "no pid file written: $(cat "$LANES/.lane_watch.pid" 2>/dev/null)"; fi
if [ ! -e "$LANES/.no-watcher" ] && [ ! -e "$LANES/.no-watcher-named" ]; then
  ok "a starting watcher clears the gap marks from an earlier pass"
else bad "gap marks survived a watcher start"; fi
rm -f "$LANES/.lane_watch.pid"

# 4e. The production path lists pids with plain pgrep, not the redacting lister that could fail and answer "none".
FAKE="$TMP/fake/.claude/scripts"; mkdir -p "$FAKE"
printf '#!/usr/bin/env bash\nsleep 30\n' > "$FAKE/lane_watch.sh"
bash "$FAKE/lane_watch.sh" --max-min 45 & wp=$!
sleep 0.3
( source "$SCRIPT"
  recycle_dir="$TMP/wd3"; mkdir -p "$recycle_dir"
  unset LANE_WATCH_PROCLIST LANE_WATCH_LISTING_FAIL
  watcher_running && echo "ok   plain pgrep finds a real watcher" || { echo "FAIL plain pgrep missed a real watcher"; exit 1; }
) > "$TMP/wd3.out" 2>&1 || true
kill "$wp" 2>/dev/null; wait "$wp" 2>/dev/null || true
cat "$TMP/wd3.out"; if grep -q '^FAIL' "$TMP/wd3.out" || ! grep -q 'plain pgrep finds a real watcher' "$TMP/wd3.out"; then failures=$((failures + 1)); fi

# 5. Longer heartbeat while every lane is idle and no client line is open.
pane_done "1:05 PM"; reset
out=$(watch 5 0 LANE_WATCH_IDLE_MAX_MIN=1)
if [ -z "$out" ]; then ok "idle fleet: the heartbeat is stretched past --max-min"; else bad "idle heartbeat not stretched: $out"; fi
printf '%s\n' '⏺ Reading' '✻ Thinking… (12s · esc to interrupt)' '❯ ' > "$PANE"
out=$(watch 5 0 LANE_WATCH_IDLE_MAX_MIN=1)
if printf '%s\n' "$out" | grep -q '^heartbeat: nothing new in 0 min'; then ok "a working lane keeps the plain heartbeat"; else bad "busy lane stretched the heartbeat: $out"; fi
pane_done "1:05 PM"
echo '- [ ] 2026-10-31 | Client mail: Gail wrote' > "$HUB_INBOX"
out=$(watch 5 0 LANE_WATCH_IDLE_MAX_MIN=1)
if printf '%s\n' "$out" | grep -q '^heartbeat: nothing new in 0 min'; then ok "an open client line keeps the plain heartbeat"; else bad "client line ignored: $out"; fi
: > "$HUB_INBOX"
out=$(watch 5 0 LANE_WATCH_IDLE_MAX_MIN=0)
if printf '%s\n' "$out" | grep -q '^heartbeat: nothing new in 0 min'; then ok "LANE_WATCH_IDLE_MAX_MIN=0 turns the stretch off"; else bad "stretch not switchable: $out"; fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch quiet tests passed"
