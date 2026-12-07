#!/usr/bin/env bash
# Tests for lane_watch.sh --recycle-once restarting a lane that holds its capture for memory (memhold_check). 2 Dec 2026, hub job: on 1 Dec at
# 10 PM notes-brass, notes-chorus and notes-ivory sat idle about 3 hours with their report line 1 saying they waited for memory and a quiet heavy
# slot, while memory was back and docker-heavy.sh --list showed the slot free; nothing woke them until a hub session did. The 15-minute
# --recycle-once pass now sends such a lane one note per idle stretch, with no hub session. Everything it reads is injected: the slot list
# (LANE_WATCH_HEAVY_LIST, a command) and the memory file (LANE_WATCH_MEMINFO). Invented lanes and numbers only.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

export SEND_LOG="$TMP/send.log" FAKE_SEND_EXIT=0
export LANE_WATCH_HEAVY_LIST="$TMP/heavy-list.sh" LANE_WATCH_MEMINFO="$TMP/meminfo"
cat > "$LANE_WATCH_HEAVY_LIST" <<'SH'
#!/usr/bin/env bash
cat "${HEAVY_LIST_FILE:?}"
SH
chmod +x "$LANE_WATCH_HEAVY_LIST"
export HEAVY_LIST_FILE="$TMP/heavy-list.txt"
slot_free() { printf 'heavy slot: free\nlight slot: free\n' > "$HEAVY_LIST_FILE"; }
mem_mb() { printf 'MemTotal:       24000000 kB\nMemFree:          100000 kB\nMemAvailable:   %s kB\n' "$(( $1 * 1024 ))" > "$LANE_WATCH_MEMINFO"; }

mkdir -p "$rl_hand"
mh_case() { # mh_case <label> <want yes|no> <report line 1> <idle min> [pane]
  local label=$1 want=$2 got=no
  rl_reset; rm -f "$rl_dir"/.memhold-*; : > "$SEND_LOG"; : > "$JOB_FILE"
  printf '%s\n' "$3" > "$rl_hand/report.md"
  if [ -n "${5:-}" ]; then printf '%s\n' "$5" > "$RC_PANE"; else job_pane "$4" > "$RC_PANE"; fi
  ro_run 10 "$(cat "$RC_PANE")"
  grep -q "^rl	Hub: .*docker-heavy.sh" "$SEND_LOG" && got=yes
  if [ "$got" = "$want" ]; then echo "ok   $label"; else echo "FAIL $label: want $want, got $got: send=$(cat "$SEND_LOG") out=$ro_out"; failures=$((failures + 1)); fi
}
held="BLOCKED (hub): need a quiet slot with free memory; hub tells me when"

slot_free; mem_mb 20000
mh_case "an idle lane whose line 1 says it waits for memory is sent a note when the slot is free and memory is back" yes "$held" 20
grep -q '20000 MB' "$SEND_LOG" && echo "ok   the note says how much memory is available" || { echo "FAIL note lacks the memory figure: $(cat "$SEND_LOG")"; failures=$((failures + 1)); }
[ -z "$ro_out" ] && echo "ok   the pass stays silent (it wakes nobody)" || { echo "FAIL the pass printed: $ro_out"; failures=$((failures + 1)); }
ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 1 ]; then echo "ok   the same idle stretch is sent one note only, across passes"; else echo "FAIL note sent twice: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
job_pane 15 > "$RC_PANE"; ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 1 ]; then echo "ok   a new reply (new done time) under the same line 1 is not sent a second note"; else echo "FAIL same line 1 nudged again: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
printf '%s\n' "BLOCKED 9:40 AM | $(sed -E 's/^BLOCKED \(hub\)/BLOCKED (hub)/' <<<"$held")" > "$rl_hand/report.md"; ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 2 ]; then echo "ok   a changed line 1 is a new hold and is sent a note"; else echo "FAIL changed line 1 not sent: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
printf '%s\n' "BLOCKED 9:55 AM | $(sed -E 's/^BLOCKED \(hub\)/BLOCKED (hub)/' <<<"$held")" > "$rl_hand/report.md"; job_pane 25 > "$RC_PANE"; ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 2 ]; then echo "ok   a line 1 with only a new time stamp is the same hold"; else echo "FAIL new time stamp nudged again: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
printf '%s\n' "WORKING 10:00 AM | back at it" > "$rl_hand/report.md"; ro_run 10 "$(cat "$RC_PANE")"
printf '%s\n' "$held" > "$rl_hand/report.md"; job_pane 30 > "$RC_PANE"; ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 3 ]; then echo "ok   a lane that moved on and is held again by the same words is sent a note again"; else echo "FAIL moved-on lane not nudged again: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

mh_case "a waiting line 1 that names memory counts too" yes "WAITING ON the heavy slot and memory (Ollama holds 7 GB)" 20
mh_case "line 1 that names a quiet heavy slot, with no word memory, counts" yes "BLOCKED: waiting for a quiet heavy slot" 20
wsl="BLOCKED 9:15 AM | waits for the WSL memory step (40 to about 48 GB) before the local engine can load"
mh_case "a line 1 that waits for a WSL memory step is left alone even with 20000 MB free" no "$wsl" 20
mh_case "a line 1 that names .wslconfig is left alone" no "BLOCKED: memory limit is set in .wslconfig, needs a restart" 20
mh_case "a line 1 naming a GB range is left alone while MemAvailable is under the smallest figure (20000 MB < 40 GB)" no "BLOCKED: need memory, 40 to about 48 GB free and a quiet slot" 20
mh_case "a line 1 naming one GB figure is left alone while MemAvailable is under it (20000 MB < 24 GB)" no "BLOCKED: waiting for 24 GB of memory" 20
mh_case "a line 1 naming a GB figure that MemAvailable covers (20000 MB >= 16 GB) is sent a note" yes "BLOCKED: waiting for 16GB of memory" 20
mem_mb 45000
mh_case "a line 1 naming 40 to about 48 GB is sent a note once MemAvailable reaches 40 GB (45000 MB)" yes "BLOCKED: need memory, 40 to about 48 GB free and a quiet slot" 20
mem_mb 20000
printf 'heavy slot: held by tag album-x since 2026-12-02 16:23 pid 1 in /x: docker run\nlight slot: free\n' > "$HEAVY_LIST_FILE"
mh_case "a held heavy slot sends nothing" no "$held" 20
printf 'heavy slot: free\nlight slot: free\nwaiting: album-y (heavy slot) since 2026-12-02 16:20 pid 2\n' > "$HEAVY_LIST_FILE"
mh_case "a job already waiting for the heavy slot sends nothing (it takes the slot first)" no "$held" 20
slot_free
mem_mb 4000
mh_case "memory under the line (4000 MB of 12288) sends nothing" no "$held" 20
mem_mb 20000
LANE_WATCH_CAP_MEM_MB=30000 mh_case "LANE_WATCH_CAP_MEM_MB raises the line (20000 MB is under 30000)" no "$held" 20
mh_case "a line 1 with no memory or slot word is left alone" no "BLOCKED (NX-01: band-sync voice rule): Chorus stays on hold" 20
mh_case "a WORKING line 1 is left alone" no "WORKING 4:00 PM | memory check running" 20
mh_case "a QUEUE EMPTY line 1 is left alone" no "QUEUE EMPTY | memory freed" 20
mh_case "a lane idle only 3 minutes is left alone" no "$held" 3
mh_case "a lane with a Monitor armed (monitors still running) is left alone" no "$held" 0 "$(printf '%s\n' '⏺ Watching.' "✻ Worked for 1m 9s · done $(date -d '-20 min' '+%-I:%M %p') · 1 monitor still running" '❯ ')"
mh_case "a lane still working (spinner) is left alone" no "$held" 0 "$(printf '%s\n' '⏺ Waiting' '✻ Thinking… (12s · esc to interrupt)' "✻ Worked for 1m 9s · done $(date -d '-20 min' '+%-I:%M %p')" '❯ ')"
LANE_WATCH_MEMHOLD_IDLE_MIN=0 mh_case "LANE_WATCH_MEMHOLD_IDLE_MIN=0 turns it off" no "$held" 20
LANE_WATCH_HEAVY_LIST="$TMP/no-such-command" mh_case "a slot list that cannot be read sends nothing" no "$held" 20
LANE_WATCH_MEMINFO="$TMP/no-such-file" mh_case "a memory file that cannot be read sends nothing" no "$held" 20
printf 'garbled\n' > "$HEAVY_LIST_FILE"
mh_case "a slot list with no 'heavy slot: free' line sends nothing" no "$held" 20
slot_free

# A note that could not be delivered is not marked as sent: the next pass tries again.
rl_reset; rm -f "$rl_dir"/.memhold-*; : > "$SEND_LOG"; printf '%s\n' "$held" > "$rl_hand/report.md"; job_pane 20 > "$RC_PANE"
FAKE_SEND_EXIT=1 ro_run 10 "$(cat "$RC_PANE")"
ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 2 ]; then echo "ok   a failed send is tried again on the next pass"; else echo "FAIL failed send not retried: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
ro_run 10 "$(cat "$RC_PANE")"
if [ "$(wc -l < "$SEND_LOG")" = 2 ]; then echo "ok   a delivered note is not sent again"; else echo "FAIL sent after delivery: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch memhold tests passed"
