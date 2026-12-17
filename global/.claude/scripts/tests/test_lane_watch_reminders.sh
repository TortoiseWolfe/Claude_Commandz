#!/usr/bin/env bash
# Tests for lane_watch.sh, part 2 of 3: idle reminder, green, spend alarms, --recycle-once, step without URL, done without proof. Parts 1 and 3: test_lane_watch.sh, test_lane_watch_wakes.sh; shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

# 6 Nov 2026 (Jonathan: "we have to big of a backlog to idle on smoke breaks"): a lane idle 20+ minutes whose report.md line 1 is not
# QUEUE EMPTY or BLOCKED is named again every 20 minutes while it stays idle, across re-armed watchers.
# 4 Dec 2026 (efficiency plan step 3, lane lw-quiet): the reminder is typed into the lane itself (lane.sh --send, logged by the fake in $SEND_LOG) and
# does not wake the hub. "yes" below means the lane was sent the reminder and the hub heard nothing.
reminded() { grep -c '^rl.Hub: you have been idle [0-9]* min and line 1 of your report.md is not QUEUE EMPTY or BLOCKED' "$SEND_LOG" 2>/dev/null || true; }
remind_case() { # remind_case <label> <want yes|no> <idle min> <report line 1> [pane]
  local label=$1 want=$2 got=no
  mkdir -p "$rl_hand"; rl_reset; rm -f "$rl_dir"/.idleremind-*; printf '%s' "none" > "$JOB_FILE"; : > "$SEND_LOG"
  printf '%s\n' "$4" > "$rl_hand/report.md"
  [ -z "${REPORT_TOUCH:-}" ] || touch -d "$REPORT_TOUCH" "$rl_hand/report.md"   # a report written earlier than now
  if [ -n "${5:-}" ]; then printf '%s\n' "$5" > "$RC_PANE"; else job_pane "$3" > "$RC_PANE"; fi
  LANE_WATCH_IDLE_REMIND_MIN="${REMIND_MIN:-20}" rl_watch 95 5 "$TMP/rm-out"
  [ "$(reminded)" -ge 1 ] && got=yes
  grep -q '^idle: ' "$TMP/rm-out" && got=woke   # the hub must not hear of a reminder the lane could be sent
  if [ "$got" = "$want" ]; then echo "ok   $label"; else echo "FAIL $label: want $want, got $got: $(cat "$TMP/rm-out")"; failures=$((failures + 1)); fi
}
remind_case "a lane idle 25 minutes with MERGE on line 1 is sent the reminder" yes 25 "MERGE Claude_Commandz #1 (green)"
if ! grep -q 'WAKE-REASON\|^idle:' "$TMP/rm-out"; then echo "ok   the idle reminder wakes nobody (no WAKE-REASON, no idle: line)"; else echo "FAIL idle reminder woke the hub: $(cat "$TMP/rm-out")"; failures=$((failures + 1)); fi
grep -q 'idle 2[4-6] min' "$SEND_LOG" && echo "ok   the reminder names the idle minutes" || { echo "FAIL remind minutes: $(cat "$SEND_LOG")"; failures=$((failures + 1)); }
: > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out2"
if [ "$(reminded)" = 0 ]; then echo "ok   a re-armed watcher does not remind it again inside the 20 minutes"; else echo "FAIL reminded twice at once: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
done_epoch=$(cut -d' ' -f1 "$rl_dir/.idleremind-rl")
printf '%s %s' "$done_epoch" "$(( $(date +%s) - 21 * 60 ))" > "$rl_dir/.idleremind-rl"; : > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out3"
if [ "$(reminded)" = 1 ] && ! grep -q '^idle:' "$TMP/rm-out3"; then echo "ok   21 minutes after the last reminder, the same idle stretch is reminded again, still without a hub wake"; else echo "FAIL remind not repeated: $(cat "$SEND_LOG") / $(cat "$TMP/rm-out3")"; failures=$((failures + 1)); fi
printf '%s %s' "$done_epoch" "$(( $(date +%s) - 5 * 60 ))" > "$rl_dir/.idleremind-rl"; : > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out4"
if [ "$(reminded)" = 0 ]; then echo "ok   5 minutes after the last reminder, it is not reminded yet"; else echo "FAIL remind too soon: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
# A lane that cannot be reached is the one case the hub hears of.
rm -f "$rl_dir"/.idleremind-*; : > "$SEND_LOG"
FAKE_SEND_EXIT=1 LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out5"
if grep -q '^idle: rl has been idle [0-9]* min and its report line 1 is not QUEUE EMPTY or BLOCKED.*could not be sent' "$TMP/rm-out5" && grep -q '^WAKE-REASON idle-remind' "$TMP/rm-out5"; then echo "ok   a reminder lane.sh could not send wakes the hub (idle-remind)"; else echo "FAIL unsendable reminder did not wake: $(cat "$TMP/rm-out5")"; failures=$((failures + 1)); fi
# A lane that ignores three reminders in the same idle stretch wakes the hub once, then is left alone.
printf '%s %s %s' "$done_epoch" "$(( $(date +%s) - 21 * 60 ))" 3 > "$rl_dir/.idleremind-rl"; : > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out6"
if [ "$(reminded)" = 0 ] && grep -q '^idle: rl .*did not answer 3 reminders' "$TMP/rm-out6"; then echo "ok   after 3 unanswered reminders the hub is woken once"; else echo "FAIL no wake after 3 reminders: $(cat "$SEND_LOG") / $(cat "$TMP/rm-out6")"; failures=$((failures + 1)); fi
printf '%s %s %s' "$done_epoch" "$(( $(date +%s) - 21 * 60 ))" 4 > "$rl_dir/.idleremind-rl"; : > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/rm-out7"
if [ "$(reminded)" = 0 ] && ! grep -q '^idle:' "$TMP/rm-out7"; then echo "ok   after that the lane is neither reminded nor reported again"; else echo "FAIL kept naming after the give-up: $(cat "$SEND_LOG") / $(cat "$TMP/rm-out7")"; failures=$((failures + 1)); fi
remind_case "QUEUE EMPTY on line 1 is left alone" no 90 "QUEUE EMPTY: nothing left in the queue"
remind_case "EMPTY <time> on line 1 (the lane prompts' own wording) is left alone" no 90 "EMPTY 1:30 PM | done: 12 | nothing ready left"
remind_case "a bare EMPTY on line 1 is left alone" no 90 "EMPTY"
remind_case "EMPTY: on line 1 is left alone" no 90 "EMPTY: nothing ready"
remind_case "a word that only starts with EMPTY is still named" yes 90 "EMPTYING the cache now"
remind_case "BLOCKED on line 1 is left alone" no 90 "BLOCKED (hub: needs the Deck token)"
# Issue 19 (8 Nov 2026): a line 1 whose first word names who the lane waits on is waiting, not idle.
remind_case "HUB-ACT on line 1 (waiting on the hub) is left alone" no 90 "HUB-ACT 3:23 AM | the zip is staged, run it in the Sunday window"
remind_case "NEED-HUB on line 1 is left alone" no 90 "NEED-HUB: one merge"
remind_case "READY-FOR-HUB on line 1 is left alone" no 90 "READY-FOR-HUB 2:10 PM | two commands below"
remind_case "STEP-FOR-JONATHAN on line 1 (waiting on a person) is left alone" no 90 "STEP-FOR-JONATHAN https://example.com/page one click"
remind_case "a bare HUB: on line 1 is left alone" no 90 "HUB: merge the pull request below"
remind_case "a word that only starts with HUB (HUBRIS) is still named" yes 90 "HUBRIS is not a status"
remind_case "a word that only contains HUB (GITHUB-PUSH) is still named" yes 90 "GITHUB-PUSH went through"
remind_case "lower-case 'Hub:' is not a status word, so the lane is named" yes 90 "Hub: please merge"
remind_case "HUB only later on the line does not count (WORKING ... HUB-ACT)" yes 90 "WORKING 1:00 PM | HUB-ACT comes later"
# line1_working_until with a fake clock (the midnight cases cannot wait for midnight): the function is lifted out of lane_watch.sh and called directly.
eval "$(sed -n '/^line1_working_until()/,/^}/p' "$SCRIPT")"
wu() { # wu <want busy|named> <label> <line1> <now> <mtime>
  local got=named; line1_working_until "$3" "$(date -d "$4" +%s)" "$(date -d "$5" +%s)" && got=busy
  if [ "$got" = "$1" ]; then echo "ok   $2"; else echo "FAIL $2: want $1, got $got"; failures=$((failures + 1)); fi
}
wu busy "written 11:50 PM, 'about 12:10 AM', at 12:20 AM: busy (past midnight)" "WORKING 11:50 PM | done about 12:10 AM" "2026-12-02 00:20" "2026-12-01 23:50"
wu named "written 11:50 PM, 'about 12:10 AM', at 12:30 AM: named (grace over)" "WORKING 11:50 PM | done about 12:10 AM" "2026-12-02 00:30" "2026-12-01 23:50"
wu named "written 7:00 PM, 'about 7:10 PM', read at 8:00 AM next day: named, not silenced until 7:25 PM" "WORKING 7:00 PM | done about 7:10 PM" "2026-12-02 08:00" "2026-12-01 19:00"
wu busy "written 7:00 PM, 'about 7:10 PM', at 7:20 PM: busy (inside the 15 minute grace)" "WORKING 7:00 PM | done about 7:10 PM" "2026-12-01 19:20" "2026-12-01 19:00"
wu named "written 12:05 AM still carrying 'about 11:50 PM', at 1:00 AM: named, not silenced a day (blind review round 2)" "WORKING 11:30 PM | done about 11:50 PM" "2026-12-02 01:00" "2026-12-02 00:05"
wu named "ETA in capitals counts, at 7:30 PM it is named" "WORKING 7:00 PM | ETA 7:10 PM" "2026-12-01 19:30" "2026-12-01 19:00"
# Peer-inbox 7 Nov (jingles 7:10 and 7:40 PM): WORKING with a finish time ("about H:MM PM") is busy until that time plus 15 minutes, then named.
wf_fut=$(date -d '+30 min' '+%-I:%M %p'); wf_p5=$(date -d '-5 min' '+%-I:%M %p'); wf_p40=$(date -d '-40 min' '+%-I:%M %p')
remind_case "WORKING with a finish time 30 minutes ahead is left alone" no 90 "WORKING 1:00 PM | rendering, done about $wf_fut"
remind_case "WORKING 5 minutes past its finish time is inside the 15 minute grace and left alone" no 90 "WORKING 1:00 PM | expect done about $wf_p5"
REPORT_TOUCH="-60 min" remind_case "WORKING 40 minutes past its finish time is named" yes 90 "WORKING 1:00 PM | expect done about $wf_p40"
remind_case "WORKING until a finish time ahead is left alone" no 90 "WORKING 1:00 PM | busy until $wf_fut"
remind_case "WORKING around a finish time ahead is left alone" no 90 "WORKING 1:00 PM | back around $wf_fut"
remind_case "a deadline 'by <time>' ahead is not a finish time: still named" yes 90 "WORKING 1:00 PM | client wants it by $wf_fut"
remind_case "a word that ends in a finish word (standby <time>) is not a finish time: still named" yes 90 "WORKING 1:00 PM | on standby $wf_fut"
remind_case "'still <time>' (ends in till) is not a finish time: still named" yes 90 "WORKING 1:00 PM | still $wf_fut"
# The finish time is read on the day the report was written, so a stale line from yesterday does not silence the lane today.
REPORT_TOUCH="-25 hours" remind_case "a WORKING line written yesterday whose finish clock time is ahead today is still named" yes 90 "WORKING 1:00 PM | done about $wf_fut"
remind_case "WORKING with only its own stamp (no finish word) is still named" yes 90 "WORKING $wf_p40 | rendering"
remind_case "a finish time on a line that does not start with WORKING is still named" yes 90 "MERGE Claude_Commandz #1 about $wf_fut"
# Issue 230 (27 Nov 2026): WAITING ON at the start of line 1 is waiting, like BLOCKED; a WORKING line 1 is still named.
remind_case "WAITING ON NX-01 on line 1 (stream-push, 26 Nov) is left alone" no 90 "WAITING ON NX-01 | pull the hook, then I carry on"
remind_case "WAITING ON ear_eval2 part 2 on line 1 (album-studio, 27 Nov) is left alone" no 90 "WAITING ON ear_eval2 part 2 (scoring container) | 11:40 PM"
remind_case "a bare WAITING ON on line 1 is left alone" no 90 "WAITING ON"
remind_case "WAITING ON: on line 1 is left alone" no 90 "WAITING ON: the hub's merge"
remind_case "WORKING on line 1 is still named (the idle reminder is not off)" yes 90 "WORKING (building the fix for issue 230)"
remind_case "WAITING UNTIL on line 1 is still named" yes 90 "WAITING UNTIL 7:00 PM | the window opens"
remind_case "a bare WAITING on line 1 is still named" yes 90 "WAITING"
remind_case "WAITING ONE (a longer word) on line 1 is still named" yes 90 "WAITING ONE more test"
remind_case "WAITING ON-DECK (a hyphen joins the word) on line 1 is still named" yes 90 "WAITING ON-DECK pile"
remind_case "lower-case 'waiting on' on line 1 is not a status word, so the lane is named" yes 90 "waiting on NX-01"
remind_case "WAITING ON only later on the line does not count" yes 90 "WORKING | WAITING ON NX-01 later"
# Issue 240 (13 Dec 2026): PARKED at the start of line 1 is a hold with a wake date, so it rests like BLOCKED; look-alikes are still named.
remind_case "PARKED until a date on line 1 is left alone" no 90 "PARKED until 16 Dec 2026 | waiting for the date"
remind_case "a bare PARKED on line 1 is left alone" no 90 "PARKED"
remind_case "PARKEDX (a longer word) on line 1 is still named" yes 90 "PARKEDX until 16 Dec 2026"
remind_case "PARKED-ISH (a hyphen joins the word) on line 1 is still named" yes 90 "PARKED-ISH until 16 Dec 2026"
remind_case "lower-case 'parked' on line 1 is still named" yes 90 "parked until 16 Dec 2026"
remind_case "Hub: PARKED (not at the start) on line 1 is still named" yes 90 "Hub: PARKED until 16 Dec 2026"
# The job-idle check does not read line 1: a lane that says WAITING ON and has sat idle 45 minutes with a job still running is named once for the job
# (no idle-remind line), and not again for the same idle stretch.
mkdir -p "$rl_hand"; rl_reset; rm -f "$rl_dir"/.idleremind-* "$rl_dir"/.jobidle-*; printf '%s' "job" > "$JOB_FILE"
printf '%s\n' "WAITING ON ear_eval2 part 2 (scoring container)" > "$rl_hand/report.md"; job_pane 45 > "$RC_PANE"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/wj-out"
if grep -q '^idle: rl has been idle [0-9]* min with a background job still running' "$TMP/wj-out" && ! grep -q 'report line 1 is not QUEUE EMPTY' "$TMP/wj-out"; then echo "ok   WAITING ON with a stuck job: the job-idle line comes, the idle-remind line does not"; else echo "FAIL WAITING ON with a stuck job: $(cat "$TMP/wj-out")"; failures=$((failures + 1)); fi
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/wj-out2"
if ! grep -q '^idle: rl' "$TMP/wj-out2"; then echo "ok   WAITING ON with a stuck job: the same idle stretch is named once, across a re-armed watcher"; else echo "FAIL WAITING ON job named twice: $(cat "$TMP/wj-out2")"; failures=$((failures + 1)); fi
# Issue 240: the same holds for PARKED: the job-idle check does not read line 1, so a stuck job under a PARKED line is still named once, with no idle reminder.
rm -f "$rl_dir"/.idleremind-* "$rl_dir"/.jobidle-*; : > "$SEND_LOG"; printf '%s\n' "PARKED until 16 Dec 2026 | waiting for the date" > "$rl_hand/report.md"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/wj-out4"
if grep -q '^idle: rl has been idle [0-9]* min with a background job still running' "$TMP/wj-out4" && ! grep -q 'report line 1 is not QUEUE EMPTY' "$TMP/wj-out4"; then echo "ok   PARKED with a stuck job: the job-idle line comes, the idle-remind line does not"; else echo "FAIL PARKED with a stuck job: $(cat "$TMP/wj-out4")"; failures=$((failures + 1)); fi
printf '%s\n' "WORKING (still building)" > "$rl_hand/report.md"; rm -f "$rl_dir"/.idleremind-* "$rl_dir"/.jobidle-*; : > "$SEND_LOG"
LANE_WATCH_IDLE_REMIND_MIN=20 rl_watch 95 5 "$TMP/wj-out3"
if grep -q 'background job still running' "$TMP/wj-out3" && ! grep -q 'report line 1 is not QUEUE EMPTY' "$TMP/wj-out3" && [ "$(reminded)" -ge 1 ]; then echo "ok   a WORKING line 1 with a stuck job: the hub gets the job-idle line, the lane gets the idle reminder"; else echo "FAIL WORKING with a stuck job: $(cat "$TMP/wj-out3")"; failures=$((failures + 1)); fi
printf '%s' "none" > "$JOB_FILE"; rm -f "$rl_dir"/.idleremind-* "$rl_dir"/.jobidle-*
# Issue 13 (6 Nov 2026): DONE with no counted ask is a finished lane.
remind_case "DONE <time>. on line 1 is left alone" no 90 "DONE 2:02 PM. Moved: the pull request merged"
remind_case "DONE ... needs hub 0 is left alone" no 90 "DONE 11:10 AM | checks 1, 2, 4, 5 pass | needs hub 0"
remind_case "DONE ... needs Jonathan 0 is left alone" no 90 "DONE 11:10 AM | needs hub 0 | needs Jonathan 0"
remind_case "a bare DONE on line 1 is left alone" no 90 "DONE"
remind_case "DONE: on line 1 is left alone" no 90 "DONE: all four merged"
remind_case "DONE ... needs Jonathan 2 is still named" yes 90 "DONE 11:10 AM | three merged | needs Jonathan 2"
remind_case "DONE ... needs hub 1 is still named" yes 90 "DONE 11:10 AM | needs hub 1"
remind_case "DONE ... Needs the hub: 3 (capitals, 'the', a colon) is still named" yes 90 "DONE 4:00 PM | Needs the hub: 3"
remind_case "DONE ... needs hub 0 and needs Jonathan 1 is still named" yes 90 "DONE 4:00 PM | needs hub 0 | needs Jonathan 1"
remind_case "a word that only starts with DONE (DONE-ISH) is still named" yes 90 "DONE-ISH, two left"
remind_case "DONEx is still named" yes 90 "DONEx 1:00 PM"
remind_case "lower-case 'Done' is not a status word, so the lane is named" yes 90 "Done with the first half"
LC_ALL=en_US.UTF-8 remind_case "HUB-ACT is still left alone under a UTF-8 locale" no 90 "HUB-ACT 3:23 AM | x" 2>/dev/null
LC_ALL=en_US.UTF-8 remind_case "an accented capital first word is named under a UTF-8 locale" yes 90 "ÉTAT-HUB 3:23 AM | x" 2>/dev/null
remind_case "an empty report.md counts as no QUEUE EMPTY, so the lane is named" yes 40 ""
remind_case "idle only 10 minutes is left alone" no 10 "MERGE Claude_Commandz #1"
remind_case "a lane still working (spinner) is left alone" no 0 "MERGE x" "$(printf '%s\n' '⏺ Waiting' '✻ Thinking… (12s · esc to interrupt)' '✻ Worked for 1m 9s · done 1:09 AM' '❯ ')"
remind_case "a lane stuck on a dialog is left to the dialog check" no 0 "MERGE x" "$(printf '%s\n' '✻ Worked for 1m 9s · done 1:09 AM' 'Do you want to proceed?' 'Esc to cancel')"
REMIND_MIN=0 remind_case "LANE_WATCH_IDLE_REMIND_MIN=0 turns the reminder off" no 90 "MERGE x"
REMIND_MIN=60 remind_case "LANE_WATCH_IDLE_REMIND_MIN raises the line (25 minutes is under 60)" no 25 "MERGE x"
rm -f "$rl_dir"/.idleremind-*; : > "$rl_hand/report.md"; rl_reset
echo "ok   (idle-reminder cases done)"

# Issue 278: a pull request listed under "## Hub merges" in a lane's report, in one of his own repos, whose checks all passed, wakes the hub
# once with a "green:" line. The watcher never merges, and a client repo, a foreign owner or unreadable client lists get no line at all.
# A fake gh answers from $GH_MODE (pass, pending, fail, closed) and logs every call to $GH_LOG.
export GH_MODE="$TMP/gh-mode" GH_LOG="$TMP/gh-log"
cat > "$TMP/fakebin-rc/gh" <<'SH'
#!/usr/bin/env bash
echo "$*" >> "$GH_LOG"
mode=$(cat "$GH_MODE" 2>/dev/null)
case "$1 $2" in
  "pr view") [ "$mode" = closed ] && echo MERGED || echo OPEN ;;
  "pr checks")
    case "$mode" in
      partial) printf 'pytest\tpass\t3m\thttps://x/1\nshell\tpass\t9m\thttps://x/2\n' ;;
      pending) printf 'pytest\tpass\t3m\thttps://x/1\nshell\tpending\t0\thttps://x/2\n' ;;
      fail)    printf 'pytest\tfail\t3m\thttps://x/1\nshell\tpass\t9m\thttps://x/2\n' ;;
      none)    echo "no checks reported on the 'x' branch" ;;
      *)       printf 'pytest\tpass\t3m\thttps://x/1\nshell\tpass\t9m\thttps://x/2\nlint\tskipping\t0\thttps://x/3\n' ;;
    esac ;;
esac
SH
chmod +x "$TMP/fakebin-rc/gh"
# A fake merge_gate.py answers from $GH_MODE too: "partial" is gh listing only the checks that exist so far (2 pass) while the gate expects 8.
cat > "$TMP/fake_merge_gate.py" <<'PY'
import os, sys
mode = open(os.environ["GH_MODE"]).read().strip()
print({"pass": "GREEN 3/3 skips 0", "partial": "PENDING 2/8 skips 0; waiting on: pytest suite, shell part 0", "pending": "PENDING 2/3 skips 0", "skips": "SKIPS 2/3 skips 1"}.get(mode, "RED"))
PY
export LANE_WATCH_MERGE_GATE="$TMP/fake_merge_gate.py"
gr_hub="$rc_home/repos/hub"; mkdir -p "$gr_hub"
printf '# clients\n~/repos/Acme-Client\n' > "$gr_hub/client-repos.txt"
printf 'a@x.test\tBeta-Client\n' > "$gr_hub/client-senders.tsv"
green_case() { # green_case <label> <want yes|no> <mode> <report line> [skip-lists]
  local label=$1 want=$2 got=no
  mkdir -p "$rl_hand"; rl_reset; rm -f "$rl_dir"/.green-*; : > "$GH_LOG"; printf '%s' "$3" > "$GH_MODE"; printf '%s' none > "$JOB_FILE"
  printf 'WORKING 1:00 PM | done: 1\n\n## Hub merges\n%s\n\n## Notes\n- gh pr merge 99 -R TortoiseWolfe/Notes-Only --squash\n' "$4" > "$rl_hand/report.md"
  [ "${5:-}" = nolists ] && mv "$gr_hub/client-repos.txt" "$gr_hub/client-repos.off"
  LANE_WATCH_GREEN_EVERY="${GR_EVERY:-0}" rl_watch 95 5 "$TMP/gr-out"
  [ "${5:-}" = nolists ] && mv "$gr_hub/client-repos.off" "$gr_hub/client-repos.txt"
  grep -q "^green: rl's pull request ${GR_PR:-12} in ${GR_REPO:-TortoiseWolfe/Claude_Commandz} has every check passed" "$TMP/gr-out" && got=yes
  if [ "$got" = "$want" ]; then echo "ok   $label"; else echo "FAIL $label: want $want, got $got: $(cat "$TMP/gr-out")"; failures=$((failures + 1)); fi
}
green_case "all checks passed on his own repo's PR wakes the hub" yes pass '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
grep -q '3 checks, 0 skipped' "$TMP/gr-out" && grep -q -- '--squash --delete-branch (the watcher does not merge)' "$TMP/gr-out" \
  && echo "ok   the line counts the checks and skips, and says the watcher does not merge" || { echo "FAIL green line text: $(cat "$TMP/gr-out")"; failures=$((failures + 1)); }
if ! grep -qE '^pr merge' "$GH_LOG"; then echo "ok   the watcher never ran gh pr merge"; else echo "FAIL watcher merged: $(cat "$GH_LOG")"; failures=$((failures + 1)); fi
LANE_WATCH_GREEN_EVERY=0 rl_watch 95 5 "$TMP/gr-out2"
if ! grep -q '^green:' "$TMP/gr-out2"; then echo "ok   the same PR is named once, across a re-armed watcher"; else echo "FAIL green named twice: $(cat "$TMP/gr-out2")"; failures=$((failures + 1)); fi
green_case "a check still pending is left alone" no pending '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
green_case "2 of 8 checks listed and passing is not green: the gate says PENDING (issue 260)" no partial '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
green_case "a skipped check is not green" no skips '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
green_case "a failed check is left alone" no fail '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
green_case "a PR with no checks is left alone" no none '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
green_case "a PR that is no longer open is left alone" no closed '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash --delete-branch'
GR_REPO=TortoiseWolfe/Acme-Client GR_PR=12 green_case "a client repo gets no line, and gh is not even asked" no pass '- gh pr merge 12 -R TortoiseWolfe/Acme-Client --squash'
if [ ! -s "$GH_LOG" ]; then echo "ok   gh was not called for the client repo"; else echo "FAIL gh called for client: $(cat "$GH_LOG")"; failures=$((failures + 1)); fi
GR_REPO=TortoiseWolfe/beta-client green_case "a client named in client-senders.tsv gets no line (case ignored)" no pass '- gh pr merge 12 -R TortoiseWolfe/beta-client --squash'
GR_REPO=PM-Beer/scout-connector green_case "a repo owned by someone else gets no line" no pass '- gh pr merge 12 -R PM-Beer/scout-connector --squash'
green_case "unreadable client lists get no line (fails closed)" no pass '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash' nolists
green_case "a line outside the Hub merges section is ignored" no pass '- nothing refused so far'
GR_PR=7 green_case "the PR number is found when the flags come first" yes pass '- `gh pr merge -R TortoiseWolfe/Claude_Commandz --squash 7`'
GR_PR=12 GR_REPO=TurtleWolfe/Claude_Commandz green_case "the older account's repos count as his own" yes pass '- gh pr merge #12 --repo TurtleWolfe/Claude_Commandz'
GR_EVERY=off green_case "LANE_WATCH_GREEN_EVERY=off turns it off" no pass '- gh pr merge 12 -R TortoiseWolfe/Claude_Commandz --squash'
rm -f "$rl_dir"/.green-* "$TMP/fakebin-rc/gh"; : > "$rl_hand/report.md"; rl_reset
echo "ok   (green-PR cases done)"

# Green PR sweep (17 Dec 2026, harmonic-egg #674 and #679 sat green for two days): the helper hub_digest.py --green-prs 6 lists the green pull requests open
# over 6 hours (a fake prints them here); the watcher wakes the hub with "green-pr-sweep: ...", and names each pull request at most once per 6 hours.
gs_rows="$TMP/gs-rows"; gs_calls="$TMP/gs-calls"; gs_dir="$TMP/gs-state"; mkdir -p "$gs_dir"
cat > "$TMP/fake-green-sweep.sh" <<'SH'
#!/usr/bin/env bash
echo x >> "$GS_CALLS"; cat "$GS_ROWS"
SH
chmod +x "$TMP/fake-green-sweep.sh"
gs_run() { # gs_run: one short run of the watcher (check_green_sweep is not defined when lane_watch.sh is only sourced); a wake ends it at once, no wake runs to the 6 s timeout; output in $gs_out
  gs_out=$( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_RECYCLE_DIR="$gs_dir" GS_ROWS="$gs_rows" GS_CALLS="$gs_calls" \
    LANE_WATCH_GREEN_SWEEP_PY="$TMP/fake-green-sweep.sh" LANE_WATCH_GREEN_SWEEP_SEC=0 LANE_WATCH_POLL=1 timeout 6 bash "$SCRIPT" --max-min 5 rl 2>&1 ) || true
}
gs_case() { # gs_case <label> <want yes|no>
  local got=no; printf '%s\n' "$gs_out" | grep -q '^green-pr-sweep: TortoiseWolfe/harmonic-egg pull request 674 ' && got=yes
  if [ "$got" = "$2" ]; then echo "ok   $1"; else echo "FAIL $1: want $2, got $got: $gs_out"; failures=$((failures + 1)); fi
}
printf 'TortoiseWolfe/harmonic-egg\t674\t50.2\tpython3 -I /usr/local/lib/afa-merge/lane_merge.py 674 -R TortoiseWolfe/harmonic-egg\n' > "$gs_rows"
rm -f "$gs_dir"/.green-sweep-*; : > "$gs_calls"
gs_run
gs_case "a green pull request open over 6 hours wakes the hub" yes
printf '%s\n' "$gs_out" | head -1 | grep -q '^WAKE-REASON green-pr-sweep' && grep -q 'lane_merge.py 674 -R TortoiseWolfe/harmonic-egg' <<<"$gs_out" && grep -q '50.2 hours' <<<"$gs_out" \
  && echo "ok   the wake has its own code and carries the merge command and the hours" || { echo "FAIL green sweep wake text: $gs_out"; failures=$((failures + 1)); }
gs_run
gs_case "the same pull request is not named again within 6 hours, across a re-armed watcher" no
touch -d '7 hours ago' "$gs_dir"/.green-sweep-TortoiseWolfe-harmonic-egg-674
gs_run
gs_case "it is named again once 6 hours have passed" yes
rm -f "$gs_dir"/.green-sweep-*; : > "$gs_rows"
gs_run
gs_case "no rows, no wake" no
printf 'not a row\nTortoiseWolfe/x\tabc\t9\tcmd\n' > "$gs_rows"
gs_run
[ -z "$gs_out" ] && echo "ok   a row without a pull request number is ignored" || { echo "FAIL junk rows woke: $gs_out"; failures=$((failures + 1)); }
gs_code=$(wake_classify 'green-pr-sweep: TortoiseWolfe/harmonic-egg pull request 674 has had')
[ "$gs_code" = "green-pr-sweep -" ] && echo "ok   the wake line is classified green-pr-sweep" || { echo "FAIL classify: $gs_code"; failures=$((failures + 1)); }
rm -rf "$gs_dir"

# Spend alarm: a lane past the limit today wakes the hub once per lane per day; the ledger is asked no more than every few minutes.
sp_home="$TMP/sp-home"; mkdir -p "$sp_home/.claude/state/lanes"
sp_cmd="$TMP/fake-spend.sh"; sp_calls="$TMP/spend-calls"; sp_args="$TMP/spend-args"; : > "$sp_calls"
cat > "$sp_cmd" <<'SH'
#!/usr/bin/env bash
echo x >> "$SPEND_CALLS"; echo "$*" > "$SPEND_ARGS"
printf '62.48\tacme-mail\tfable\n30.12\tmail-two\tfable+opus\ntotal\t318.11\t79.53\n'
SH
chmod +x "$sp_cmd"
sp_run() { HOME="$sp_home" OPENCLAW_RECONCILE=/nonexistent LANE_SPEND_CMD="$sp_cmd" SPEND_CALLS="$sp_calls" SPEND_ARGS="$sp_args" \
  LANE_WATCH_SPEND_SECS="${1:-0}" bash "$SCRIPT" --max-min 0 2>&1 || true; }
out=$(sp_run)
if printf '%s\n' "$out" | grep -q '^spend: lane acme-mail has cost \$62.48 API-equivalent today (fable), past the \$25 line' \
   && printf '%s\n' "$out" | grep -q '^spend: lane mail-two has cost \$30.12 .*(fable+opus)' && ! printf '%s\n' "$out" | grep -q 'total'; then
  echo "ok   a lane past the limit wakes the hub with its cost and models (the total line is not a lane)"
else echo "FAIL spend wake: $out"; failures=$((failures + 1)); fi
if grep -qx -- '--over 25' "$sp_args"; then echo "ok   the ledger is asked for lanes at or over 25 dollars"; else echo "FAIL spend args: $(cat "$sp_args")"; failures=$((failures + 1)); fi
out=$(sp_run)
if ! printf '%s\n' "$out" | grep -q '^spend:' && [ "$out" = "$(printf 'WAKE-REASON heartbeat\nheartbeat: nothing new in 0 min')" ]; then
  echo "ok   a lane already named today does not wake the hub again"
else echo "FAIL spend named twice: $out"; failures=$((failures + 1)); fi
before=$(wc -l < "$sp_calls")
out=$(sp_run 600)
if [ "$(wc -l < "$sp_calls")" = "$before" ]; then echo "ok   the ledger is not asked again inside LANE_WATCH_SPEND_SECS (a re-armed watcher keeps the spacing)"
else echo "FAIL spend throttle: calls $before -> $(wc -l < "$sp_calls")"; failures=$((failures + 1)); fi
printf '62.48\tacme-mail\tfable\n30.12\tmail-two\tfable+opus\n41.00\tthird\tsonnet\ntotal\t400\t10\n' > "$TMP/fake-out.txt"
printf '#!/usr/bin/env bash\ncat "%s"\n' "$TMP/fake-out.txt" > "$sp_cmd"
out=$(sp_run)
if [ "$(printf '%s\n' "$out" | grep -c '^spend:')" = 1 ] && printf '%s\n' "$out" | grep -q '^spend: lane third has cost \$41.00'; then
  echo "ok   a lane that crosses later in the day is named, the earlier ones are not repeated"
else echo "FAIL spend later crossing: $out"; failures=$((failures + 1)); fi

# Hub spend alarm: the hub past the hub limit today wakes the hub once per day.
hub_sp_home="$TMP/hub-sp-home"; mkdir -p "$hub_sp_home/.claude/state/lanes"
hub_sp_cmd="$TMP/fake-hub-spend.sh"; hub_sp_calls="$TMP/hub-spend-calls"; hub_sp_args="$TMP/hub-spend-args"; : > "$hub_sp_calls"
cat > "$hub_sp_cmd" <<'SH'
#!/usr/bin/env bash
echo x >> "$HUB_SPEND_CALLS"; echo "$*" > "$HUB_SPEND_ARGS"
printf '20.00\tlane-a\tsonnet\nhub\t80.50\topus+sonnet\ntotal\t100.50\t0.00\n'
SH
chmod +x "$hub_sp_cmd"
hub_sp_run() { HOME="$hub_sp_home" OPENCLAW_RECONCILE=/nonexistent LANE_SPEND_CMD="$hub_sp_cmd" SPEND_CALLS="$hub_sp_calls" SPEND_ARGS="$hub_sp_args" \
  HUB_SPEND_CALLS="$hub_sp_calls" HUB_SPEND_ARGS="$hub_sp_args" \
  LANE_WATCH_SPEND_SECS=0 bash "$SCRIPT" --max-min 0 2>&1 || true; }
out=$(HUB_SPEND_LIMIT=75 hub_sp_run)
if printf '%s\n' "$out" | grep -q '^spend: the hub has cost \$80.50 API-equivalent today (opus+sonnet), past the \$75 line' \
   && ! printf '%s\n' "$out" | grep -q '^spend: lane lane-a'; then
  echo "ok   the hub past the limit wakes the hub (a lane under its limit does not)"
else echo "FAIL hub spend wake: $out"; failures=$((failures + 1)); fi
out=$(HUB_SPEND_LIMIT=75 hub_sp_run)
if ! printf '%s\n' "$out" | grep -q '^spend: the hub' && [ "$out" = "$(printf 'WAKE-REASON heartbeat\nheartbeat: nothing new in 0 min')" ]; then
  echo "ok   the hub already named today does not wake the hub again"
else echo "FAIL hub spend named twice: $out"; failures=$((failures + 1)); fi

printf '#!/usr/bin/env bash\nexit 1\n' > "$sp_cmd"; rm -f "$sp_home"/.claude/state/lanes/.spend-alarm-*
out=$(sp_run)
if [ "$out" = "$(printf 'WAKE-REASON heartbeat\nheartbeat: nothing new in 0 min')" ]; then echo "ok   a failing ledger read wakes nobody and stops nothing"; else echo "FAIL spend failure: $out"; failures=$((failures + 1)); fi

# High-tier alarm (22 Oct 8 PM: ten lanes ran on Opus all day, one was entitled): a live lane on opus or fable with no logged reason is
# named once per lane per day, with its model and today's spend. An entitled lane and a sonnet lane are not.
hi_home="$TMP/hi-home"; mkdir -p "$hi_home/.claude/state/lanes" "$hi_home/bin"
hi_lane_sh="$TMP/hi-lane.sh"
cat > "$hi_lane_sh" <<'SH'
#!/usr/bin/env bash
[ "$1" = --tier ] || exit 0
case "$2" in
  hi-open) printf 'opus\t-\n' ;;
  hi-fable) printf 'fable\t-\n' ;;
  hi-ent) printf 'opus\tdesign review of the router\n' ;;
  hi-site) printf 'fable\tsite-model\n' ;;
  hi-sonnet) printf 'sonnet\t-\n' ;;
esac
SH
chmod +x "$hi_lane_sh"
printf '#!/usr/bin/env bash\nprintf "12.50\\thi-open\\topus\\n\\ntotal\\t12.5\\t0\\n"\n' > "$TMP/hi-spend.sh"; chmod +x "$TMP/hi-spend.sh"
printf '%s\n' hi-open hi-fable hi-ent hi-site hi-sonnet > "$TMP/hi-live"
cat > "$TMP/hi-bin-tmux" <<'SH'
#!/usr/bin/env bash
case "$1" in list-windows) cat "$HI_LIVE" ;; esac
SH
mkdir -p "$TMP/hi-bin"; cp "$TMP/hi-bin-tmux" "$TMP/hi-bin/tmux"; chmod +x "$TMP/hi-bin/tmux"
hi_run() { HOME="$hi_home" PATH="$TMP/hi-bin:$PATH" HI_LIVE="$TMP/hi-live" OPENCLAW_RECONCILE=/nonexistent LANE_SH="$hi_lane_sh" LANE_SPEND_CMD="$TMP/hi-spend.sh" \
  LANE_WATCH_SPEND_SECS=99999 LANE_WATCH_POLL=1 timeout 20 bash "$SCRIPT" --max-min 0 hi-open hi-fable hi-ent hi-site hi-sonnet 2>&1 || true; }
out=$(hi_run)
if printf '%s\n' "$out" | grep -q '^tier: lane hi-open is on opus with no logged --allow-high-tier reason, \$12.50 API-equivalent today' \
   && printf '%s\n' "$out" | grep -q '^tier: lane hi-fable is on fable with no logged --allow-high-tier reason, \$0 API-equivalent today'; then
  echo "ok   a live opus or fable lane with no logged reason wakes the hub with its model and today's spend"
else echo "FAIL high-tier wake: $out"; failures=$((failures + 1)); fi
if ! printf '%s\n' "$out" | grep -q 'hi-ent\|hi-site\|hi-sonnet'; then echo "ok   a lane with a reason, a site-model lane and a sonnet lane are not named"
else echo "FAIL high-tier named the wrong lane: $out"; failures=$((failures + 1)); fi
out=$(hi_run)
if ! printf '%s\n' "$out" | grep -q '^tier:'; then echo "ok   a lane already named today is not named again"
else echo "FAIL high-tier named twice: $out"; failures=$((failures + 1)); fi
echo hi-late >> "$TMP/hi-live"
cat > "$hi_lane_sh" <<'SH'
#!/usr/bin/env bash
[ "$1" = --tier ] || exit 0
case "$2" in hi-open) printf 'opus\t-\n' ;; hi-late) printf 'opus\t-\n' ;; esac
SH
out=$(HOME="$hi_home" PATH="$TMP/hi-bin:$PATH" HI_LIVE="$TMP/hi-live" OPENCLAW_RECONCILE=/nonexistent LANE_SH="$hi_lane_sh" LANE_SPEND_CMD="$TMP/hi-spend.sh" \
  LANE_WATCH_SPEND_SECS=99999 LANE_WATCH_POLL=1 timeout 20 bash "$SCRIPT" --max-min 0 hi-open hi-late 2>&1 || true)
if [ "$(printf '%s\n' "$out" | grep -c '^tier:')" = 1 ] && printf '%s\n' "$out" | grep -q '^tier: lane hi-late '; then
  echo "ok   a lane that moves to opus later in the day is named, the earlier one is not repeated"
else echo "FAIL high-tier later lane: $out"; failures=$((failures + 1)); fi

# --recycle-once: the 15-minute Windows task (openclaw_status_refresh.sh) runs one silent pass over every live lane, same line, same
# thrash and queued-input guards as the watcher, and wakes nobody. 26 Oct, scout-run-2 auto-compacted because no watcher was armed.
sleep 3   # let any earlier fake recycle finish
rl_reset; ro_run 130 "$idle_pane"; ro_case "--recycle-once recycles a lane past its line, silently, exit 0" rl
sleep 3; rl_reset; ro_run 100 "$idle_pane"; ro_case "--recycle-once leaves a lane under its line alone" ""
sleep 3; rl_reset; log_row rl 25; log_row rl 15; log_row rl 5; ro_run 130 "$idle_pane"
ro_case "--recycle-once does not recycle a thrashing lane, and says nothing" ""
if [ ! -e "$rl_dir/.thrash-rl" ] && ! ls "$rl_dir"/.thrash-* >/dev/null 2>&1; then echo "ok   ... and leaves no thrash marker, so an armed watcher can still name it"; else echo "FAIL thrash marker left by --recycle-once"; failures=$((failures + 1)); fi
sleep 3; rl_reset; mkdir "$rl_dir/.recycle-rl.lock"; ro_run 130 "$idle_pane"; rmdir "$rl_dir/.recycle-rl.lock"
ro_case "--recycle-once leaves a lane whose recycle is already under way" ""
sleep 3; rl_reset; date +%s > "$rl_dir/.recycle-rl.tried"; ro_run 130 "$idle_pane"
ro_case "--recycle-once honours the retry spacing (a fresh .tried file)" ""
sleep 3; rl_reset; ro_run 130 "$busy_pane"; ro_case "--recycle-once recycles a lane mid-turn too" rl
sleep 3; rl_reset
if grep -q -- '--recycle-once' "$(dirname "$SCRIPT")/openclaw_status_refresh.sh"; then echo "ok   openclaw_status_refresh.sh runs lane_watch.sh --recycle-once"; else echo "FAIL openclaw_status_refresh.sh does not run --recycle-once"; failures=$((failures + 1)); fi

# A STEP-FOR-JONATHAN report with no https:// link wakes the hub ("step without URL: <lane>") and the lane is asked, through lane.sh --send, to
# rewrite line 1 (26 Oct 11:52 AM: a relayed step reached him with no link). A throwaway lane folder stands in for the lane.
su_watch 'STEP-FOR-JONATHAN open the Vercel dashboard and approve the deploy' "$TMP/su-out1"
if grep -q '^step without URL: rl' "$TMP/su-out1" && [ "$(wc -l < "$SEND_LOG")" = 1 ] && grep -q "^rl	Hub: line 1 of your report.md is a STEP-FOR-JONATHAN with no link" "$SEND_LOG" && grep -q 'https://' "$SEND_LOG"; then
  echo "ok   a STEP-FOR-JONATHAN report with no URL wakes the hub and the lane is asked to rewrite line 1"
else echo "FAIL step without URL: out=$(cat "$TMP/su-out1") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
su_watch 'STEP-FOR-JONATHAN open https://vercel.com/acme/site/deployments (fleet Chromium tab "Deployments"), approve; done when it says Ready' "$TMP/su-out2"
if ! grep -q 'step without URL' "$TMP/su-out2" && [ ! -s "$SEND_LOG" ]; then echo "ok   a STEP-FOR-JONATHAN report with an https:// URL is left alone"; else echo "FAIL step with URL flagged: out=$(cat "$TMP/su-out2") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
su_watch "DONE $(date -d '30 min ago' '+%-I:%M %p') shipped, items 0, see the page at none" "$TMP/su-out3"   # a time behind the clock, so this case does not depend on the hour it runs
if ! grep -q 'step without URL' "$TMP/su-out3" && [ ! -s "$SEND_LOG" ]; then echo "ok   an ordinary report with no URL is left alone"; else echo "FAIL ordinary report flagged: out=$(cat "$TMP/su-out3") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
# The same bad line 1 is named once, even across a re-armed watcher (the mark is a file); a rewrite that still has no URL is a new line.
su_watch 'STEP-FOR-JONATHAN click the button' "$TMP/su-out4"
su_again "$TMP/su-out5"
if grep -q '^step without URL' "$TMP/su-out4" && ! grep -q '^step without URL' "$TMP/su-out5" && [ ! -s "$SEND_LOG" ]; then echo "ok   the same bad line is named once, across a re-armed watcher"; else echo "FAIL repeated naming: first=$(cat "$TMP/su-out4") second=$(cat "$TMP/su-out5")"; failures=$((failures + 1)); fi
printf 'STEP-FOR-JONATHAN click the other button\n' > "$su_rep"
su_again "$TMP/su-out6"
# su_again touches the report after the rewrite, so the new line 1 is the one checked
if grep -q '^step without URL' "$TMP/su-out6" && [ "$(wc -l < "$SEND_LOG")" = 1 ]; then echo "ok   a rewrite that still has no URL is named again"; else echo "FAIL rewrite not re-checked: $(cat "$TMP/su-out6")"; failures=$((failures + 1)); fi
# 28 Nov 2026: a localhost page served on the tower and opened on its screen is the right link there (album-studio's boss page was sent back twice).
# On NCC-74656 http://127.0.0.1:<port>/ and http://localhost:<port>/ pass; on NX-01, with no machine file or with an unknown name the https:// rule stands.
su_machine() { mkdir -p "$rc_home/.config/afa"; if [ -n "$1" ]; then printf '%s\n' "$1" > "$rc_home/.config/afa/machine"; else rm -f "$rc_home/.config/afa/machine"; fi; }
su_flagged() { grep -q '^step without URL' "$1"; }
# su_watch writes the report after the watcher starts and assumes no report was there before; here the report is written first, so the watcher sees a changed
# stamp at its first poll and judges the line (a deleted report would wake the watcher on the missing file and end the run before the new line is read).
su_try() { rm -f "$rl_dir"/.stepurl-*; printf '%s\nbody line two\n' "$1" > "$su_rep"; su_again "$2"; }
su_machine NCC-74656
su_try 'STEP-FOR-JONATHAN open http://127.0.0.1:8765/boss.html on the tower screen (fleet Chromium), done when the grid shows' "$TMP/su-out7"
su_try 'STEP-FOR-JONATHAN open http://localhost:8765/boss.html on the tower screen (fleet Chromium), done when the grid shows' "$TMP/su-out8"
su_try 'STEP-FOR-JONATHAN open http://localhost.example.com/boss.html in your browser' "$TMP/su-out9"
su_try 'STEP-FOR-JONATHAN open http://192.168.1.20:8765/boss.html in your browser' "$TMP/su-out10"
su_try 'STEP-FOR-JONATHAN open http://localhost:8765@evil.example/boss.html in your browser' "$TMP/su-out15"   # the real host is what follows the @
if ! su_flagged "$TMP/su-out7" && ! su_flagged "$TMP/su-out8" && su_flagged "$TMP/su-out9" && su_flagged "$TMP/su-out10" && su_flagged "$TMP/su-out15"; then
  echo "ok   on NCC-74656 a http://127.0.0.1 or http://localhost page is a good link, a look-alike host, a user-name trick or a LAN address is not"
else echo "FAIL tower localhost link: 127=$(cat "$TMP/su-out7") localhost=$(cat "$TMP/su-out8") lookalike=$(cat "$TMP/su-out9") lan=$(cat "$TMP/su-out10")"; failures=$((failures + 1)); fi
su_machine NX-01
su_try 'STEP-FOR-JONATHAN open http://127.0.0.1:8765/boss.html on the tower screen' "$TMP/su-out11"
su_try 'STEP-FOR-JONATHAN open http://localhost:8765/boss.html on the tower screen' "$TMP/su-out12"
su_try 'STEP-FOR-JONATHAN open https://vercel.com/acme/site and approve' "$TMP/su-out13"
if su_flagged "$TMP/su-out11" && su_flagged "$TMP/su-out12" && ! su_flagged "$TMP/su-out13"; then
  echo "ok   on NX-01 a localhost link still has no good URL, an https:// one does"
else echo "FAIL NX-01 localhost link: 127=$(cat "$TMP/su-out11") localhost=$(cat "$TMP/su-out12") https=$(cat "$TMP/su-out13")"; failures=$((failures + 1)); fi
su_machine ""
su_try 'STEP-FOR-JONATHAN open http://127.0.0.1:8765/boss.html on the tower screen' "$TMP/su-out14"
if su_flagged "$TMP/su-out14"; then echo "ok   with no machine file a localhost link is not a good URL (the NX-01 rule)"; else echo "FAIL no machine file: $(cat "$TMP/su-out14")"; failures=$((failures + 1)); fi
su_machine ""
# Issue 202 (25 Nov: a terminal step had no page, the lane invented a raw JSON link and Jonathan asked "that page is just a wall of json?"): a step with
# no link passes when it names a command to run, starting with !, and the verdict line to read afterward (RESULT: PASS). Either one alone is sent back.
su_try 'STEP-FOR-JONATHAN run !bash ~/.claude/scripts/launch.sh in a terminal, then read its last printed line: RESULT: PASS' "$TMP/su-out16"
su_try 'STEP-FOR-JONATHAN run !python3 ~/x/run.py and read the last line it prints, VERDICT: OK' "$TMP/su-out17"
su_try 'STEP-FOR-JONATHAN run !bash ~/.claude/scripts/launch.sh in a terminal' "$TMP/su-out18"
su_try 'STEP-FOR-JONATHAN run the launcher in a terminal, then read its last printed line: RESULT: PASS' "$TMP/su-out19"
su_try 'STEP-FOR-JONATHAN: click the button, you do not need to run anything' "$TMP/su-out20"
su_try 'STEP-FOR-JONATHAN run it now! RESULT: PASS' "$TMP/su-out21"
su_try 'STEP-FOR-JONATHAN 7:05 PM | run `!python3 global/.claude/scripts/install_docker_first_guard.py` in a terminal, done when its last line says PASS' "$TMP/su-out22"
su_try 'STEP-FOR-JONATHAN run (!bash ~/x/launch.sh) and read RESULT: PASS' "$TMP/su-out23"
su_try 'STEP-FOR-JONATHAN RESULT: PASS is what you read after you run the launcher' "$TMP/su-out24"
if ! su_flagged "$TMP/su-out16" && ! su_flagged "$TMP/su-out17" && su_flagged "$TMP/su-out18" && su_flagged "$TMP/su-out19" && su_flagged "$TMP/su-out20" && su_flagged "$TMP/su-out21" \
   && ! su_flagged "$TMP/su-out22" && ! su_flagged "$TMP/su-out23" && su_flagged "$TMP/su-out24"; then
  echo "ok   a terminal step with a ! command (plain, in backticks or brackets) and a verdict after it (RESULT: PASS or a bare PASS) passes with no link; a command alone, a verdict alone or first, a colon in the first word and a trailing ! are sent back"
else echo "FAIL terminal step: cmd+verdict=$(cat "$TMP/su-out16") cmd2=$(cat "$TMP/su-out17") cmd-only=$(cat "$TMP/su-out18") verdict-only=$(cat "$TMP/su-out19") colon=$(cat "$TMP/su-out20") bang=$(cat "$TMP/su-out21") backtick=$(cat "$TMP/su-out22") paren=$(cat "$TMP/su-out23") verdict-first=$(cat "$TMP/su-out24")"; failures=$((failures + 1)); fi
# The note a sent-back lane gets names the terminal-step form too, so it is not pushed to invent a link (the issue 202 failure).
su_try 'STEP-FOR-JONATHAN click the button' "$TMP/su-out25"
if grep -q 'command to run starting with !' "$SEND_LOG" && grep -q 'Never invent a link' "$SEND_LOG"; then echo "ok   the send-back note names the terminal-step form (a ! command and a verdict line)"; else echo "FAIL send-back note: $(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -rf "$su_dir" "$rc_home/.config/afa"; rm -f "$rl_dir"/.stepurl-*

# 1 Dec 2026 (hub job): a line 1 that starts READY TO INSTALL must name the command that installs the change (a ! command he types in a terminal, an
# install script, or a cp line); otherwise the watcher names the lane ("ready to install without a command: <lane>") and sends the lane a note, once per
# distinct line 1. Reuses su_watch's setup.
mkdir -p "$su_dir"
ri_try() { rm -f "$rl_dir"/.readyinstall-*; : > "$SEND_LOG"; printf '%s\nbody line two\n' "$1" > "$su_rep"; su_again "$2"; }
ri_flagged() { grep -q '^ready to install without a command: rl' "$1"; }
ri_try 'READY TO INSTALL case 6: pull request 381 merged, CI green, nothing left for the lane' "$TMP/ri-out1"
ri_flag1=0; ri_flagged "$TMP/ri-out1" && [ "$(wc -l < "$SEND_LOG")" = 1 ] && grep -q "^rl	Hub: line 1 of your report.md says READY TO INSTALL" "$SEND_LOG" && ri_flag1=1
ri_try 'READY TO INSTALL case 6: run `! guard-install`, then read the last line, PASS' "$TMP/ri-out2"
ri_try 'READY TO INSTALL pull request 381 merged; run: cp global/.claude/scripts/lane.sh ~/.claude/scripts/ then check lane.sh --help' "$TMP/ri-out3"
ri_try 'READY TO INSTALL pull request 381 merged; python3 -I <(git show origin/main:global/.claude/scripts/install_scripts.py), read its summary' "$TMP/ri-out4"
ri_try 'READY TO INSTALL merged; run !bash ~/x/install.sh and read PASS' "$TMP/ri-out5"
ri_try 'READY TO INSTALL it merged and is a copy of the old file; install it when you have time' "$TMP/ri-out6"
ri_try 'READY TO INSTALLED nothing: STEP' "$TMP/ri-out7"
ri_try 'WORKING on READY TO INSTALL later' "$TMP/ri-out8"
if [ "$ri_flag1" = 1 ] && ! ri_flagged "$TMP/ri-out2" && ! ri_flagged "$TMP/ri-out3" && ! ri_flagged "$TMP/ri-out4" && ! ri_flagged "$TMP/ri-out5" && ri_flagged "$TMP/ri-out6" && ! ri_flagged "$TMP/ri-out7" && ! ri_flagged "$TMP/ri-out8"; then
  echo "ok   READY TO INSTALL with no command is sent back; one naming a ! command, an install script or a cp line passes; the word 'install' alone, READY TO INSTALLED and a line not starting with it are not judged"
else echo "FAIL ready-to-install: 1=$ri_flag1 2=$(cat "$TMP/ri-out2") 3=$(cat "$TMP/ri-out3") 4=$(cat "$TMP/ri-out4") 5=$(cat "$TMP/ri-out5") 6=$(cat "$TMP/ri-out6")"; failures=$((failures + 1)); fi
# Blind review: a cp that copies several files, cp -a src/. dst/, a ! command that is not an install name, and stray prose.
ri_try 'READY TO INSTALL merged; cp global/.claude/scripts/lane_spend.py global/.claude/scripts/hub_digest.py ~/.claude/scripts/ then check' "$TMP/ri-out11"
ri_try 'READY TO INSTALL merged; cp -a global/.claude/skills/demo-video/. ~/.claude/skills/demo-video/ and read the listing' "$TMP/ri-out12"
ri_try 'READY TO INSTALL merged; run !bash ~/x/launch.sh, read PASS' "$TMP/ri-out13"
ri_try 'READY TO INSTALL merged; run (!python3 ~/x/go.py) and read PASS' "$TMP/ri-out14"
ri_try 'READY TO INSTALL done! merged, nothing more for the lane' "$TMP/ri-out15"
ri_try 'READY TO INSTALL merged ! go ahead and install it' "$TMP/ri-out16"
ri_try 'READY TO INSTALL merged; the script install.python is next' "$TMP/ri-out17"
if ! ri_flagged "$TMP/ri-out11" && ! ri_flagged "$TMP/ri-out12" && ! ri_flagged "$TMP/ri-out13" && ! ri_flagged "$TMP/ri-out14" \
   && ri_flagged "$TMP/ri-out15" && ri_flagged "$TMP/ri-out16" && ri_flagged "$TMP/ri-out17"; then
  echo "ok   a multi-file cp, cp -a src/. dst/, a ! command (plain or in parentheses) pass; a stray ! in prose and install.python do not"
else echo "FAIL ready-to-install forms: multi=$(cat "$TMP/ri-out11") cp-a=$(cat "$TMP/ri-out12") bang=$(cat "$TMP/ri-out13") paren=$(cat "$TMP/ri-out14") done!=$(cat "$TMP/ri-out15") spaced=$(cat "$TMP/ri-out16") py=$(cat "$TMP/ri-out17")"; failures=$((failures + 1)); fi
# 2 Dec 2026: the house style puts a space after the ! ("! bash ~/x/go-wall.sh"); the lane's own line 1 was flagged for it.
ri_try 'READY TO INSTALL 425 at 43227a6: Jonathan types ! bash ~/x/go-wall.sh on the tower; read RESULT: PASS' "$TMP/ri-out21"
ri_try 'READY TO INSTALL merged; type ! python3 -I ~/x/go.py and read PASS' "$TMP/ri-out22"
ri_try 'READY TO INSTALL merged; type `! bash $HOME/x/a.sh` and read PASS' "$TMP/ri-out23"
ri_try 'READY TO INSTALL merged; type !bash ~/x/a.sh and read PASS' "$TMP/ri-out24"
ri_try 'READY TO INSTALL Done! The change is merged' "$TMP/ri-out25"
ri_try 'READY TO INSTALL merged ! go ahead and install it' "$TMP/ri-out26"
ri_try 'READY TO INSTALL merged ! The script is ready' "$TMP/ri-out27"
if ! ri_flagged "$TMP/ri-out21" && ! ri_flagged "$TMP/ri-out22" && ! ri_flagged "$TMP/ri-out23" && ! ri_flagged "$TMP/ri-out24" \
   && ri_flagged "$TMP/ri-out25" && ri_flagged "$TMP/ri-out26" && ri_flagged "$TMP/ri-out27"; then
  echo "ok   a ! with one space before its program word and a path passes; !bash with no space passes; 'Done! The' and '! go ahead' are not commands"
else echo "FAIL ready-to-install spaced bang: spaced=$(cat "$TMP/ri-out21") py=$(cat "$TMP/ri-out22") tick=$(cat "$TMP/ri-out23") nospace=$(cat "$TMP/ri-out24") done=$(cat "$TMP/ri-out25") go=$(cat "$TMP/ri-out26") the=$(cat "$TMP/ri-out27")"; failures=$((failures + 1)); fi
# The same bad line is named once, even across a re-armed watcher; the note says what a good line holds.
rm -f "$rl_dir"/.readyinstall-*; : > "$SEND_LOG"; printf 'READY TO INSTALL merged, go\n' > "$su_rep"; su_again "$TMP/ri-out9"; ri_sent=$(cat "$SEND_LOG"); su_again "$TMP/ri-out10"   # su_again empties the send log first, so the first note is kept here
if ri_flagged "$TMP/ri-out9" && ! ri_flagged "$TMP/ri-out10" && [ ! -s "$SEND_LOG" ] && [ "$(printf '%s\n' "$ri_sent" | wc -l)" = 1 ] && printf '%s' "$ri_sent" | grep -q 'names the one command' && printf '%s' "$ri_sent" | grep -q 'verdict'; then
  echo "ok   the same READY TO INSTALL line is named once, and the note says to name the command and the verdict line"
else echo "FAIL ready-to-install repeat: first=$(cat "$TMP/ri-out9") second=$(cat "$TMP/ri-out10") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -rf "$su_dir"; rm -f "$rl_dir"/.readyinstall-*

# 11 Nov 2026: a lane wrote that all 12 of its items were done after 12 minutes when 3 were. A line 1 that says the work is finished (DONE, QUEUE
# EMPTY, EMPTY) must count its items ("items N") and the report must hold N proof lines under "## Proof" (a "- " line with an https:// link or the
# path of a file that exists); otherwise the watcher names the lane ("done without proof: <lane>") and sends the lane a note. Reuses su_watch's setup.
mkdir -p "$su_dir"
dp_file="$TMP/dp-real-file"; : > "$dp_file"
dp_watch() { # dp_watch <whole report text> <out>: the report appears 1.5 s after the watcher starts
  rl_reset; rm -f "$rl_dir"/.doneproof-* "$rl_dir"/.reportseen-* "$su_rep"; : > "$SEND_LOG"; echo 50 > "$CTX_FILE"
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_POLL=1 LANE_RECYCLE_RETRY_SECS=600 \
      timeout 8 bash "$SCRIPT" --max-min 5 rl > "$2" 2>&1 ) &
  suw=$!
  sleep 1.5; printf '%s\n' "$1" > "$su_rep"
  wait "$suw" || true
}
dp_named() { grep -q '^done without proof: rl ' "$1"; }
dp_quiet() { ! grep -q '^done without proof' "$1" && [ ! -s "$SEND_LOG" ]; }
nl=$'\n'
dp_t=$(date -d '30 min ago' '+%-I:%M %p')   # a time behind the clock, so these cases do not depend on the hour they run
dp_watch "QUEUE EMPTY $dp_t | items 3 | all shipped${nl}${nl}## Proof${nl}- https://example.com/one" "$TMP/dp-out1"
if dp_named "$TMP/dp-out1" && [ "$(wc -l < "$SEND_LOG")" = 1 ] && grep -q '## Proof' "$SEND_LOG" && grep -q 'items N' "$SEND_LOG" && grep -q 'line 1 counts 3 items and the report has 1 proof lines' "$TMP/dp-out1"; then
  echo "ok   a finished line 1 counting 3 items with 1 proof line is named and the lane is sent for the proof"
else echo "FAIL done without proof (short): out=$(cat "$TMP/dp-out1") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY $dp_t | items 3 | all shipped${nl}${nl}## Proof${nl}- https://example.com/one${nl}- merged https://example.com/two${nl}- file $dp_file" "$TMP/dp-out2"
if dp_quiet "$TMP/dp-out2"; then echo "ok   items 3 with three proof lines (two links, one existing file) is left alone"; else echo "FAIL full proof flagged: out=$(cat "$TMP/dp-out2") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
dp_watch "DONE $dp_t | all finished${nl}${nl}## Proof${nl}- https://example.com/one${nl}- https://example.com/two${nl}- https://example.com/three${nl}- https://example.com/four" "$TMP/dp-out3"
if dp_named "$TMP/dp-out3" && grep -q 'no item count' "$TMP/dp-out3" && [ "$(wc -l < "$SEND_LOG")" = 1 ]; then echo "ok   DONE with no items word is named (no item count), and 4:30 is not read as 4 items"; else echo "FAIL no item count: out=$(cat "$TMP/dp-out3") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY | items 0 | nothing to do" "$TMP/dp-out4"
if dp_quiet "$TMP/dp-out4"; then echo "ok   items 0 with no proof section is left alone"; else echo "FAIL items 0 flagged: out=$(cat "$TMP/dp-out4") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
dp_ok=1
for dp_line in "BLOCKED $dp_t | needs hub | items 3" "WORKING $dp_t | items 3 | on it" 'STEP-FOR-JONATHAN open https://example.com/page and approve | items 3'; do
  dp_watch "$dp_line" "$TMP/dp-out5"
  dp_quiet "$TMP/dp-out5" || { dp_ok=0; echo "FAIL not a done claim but flagged: $dp_line out=$(cat "$TMP/dp-out5")"; }
done
if [ "$dp_ok" = 1 ]; then echo "ok   BLOCKED, WORKING and STEP-FOR-JONATHAN first lines with no proof are left alone"; else failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY | items 3${nl}## Proof${nl}- /no/such/file/anywhere${nl}- https://example.com/one${nl}- https://example.com/one${nl}- just words, no link or path" "$TMP/dp-out6"
if dp_named "$TMP/dp-out6" && grep -q 'the report has 1 proof lines' "$TMP/dp-out6"; then echo "ok   a missing path, a repeated line and a bare '- ' line do not count (1 of 3)"; else echo "FAIL proof counting: out=$(cat "$TMP/dp-out6")"; failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY | items 2${nl}- https://example.com/above${nl}## Proof${nl}- https://example.com/one${nl}## Other${nl}- https://example.com/two${nl}- https://example.com/three" "$TMP/dp-out7"
if dp_named "$TMP/dp-out7" && grep -q 'the report has 1 proof lines' "$TMP/dp-out7"; then echo "ok   lines above ## Proof and under a later ## Other heading are not counted"; else echo "FAIL section bounds: out=$(cat "$TMP/dp-out7")"; failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY | items 3${nl}## Proof${nl}- https://example.com/one" "$TMP/dp-out8a"
su_again "$TMP/dp-out8b"
printf 'QUEUE EMPTY | items 3\n## Proof\n- https://example.com/one\n- https://example.com/two\n' > "$su_rep"; : > "$SEND_LOG"
su_again "$TMP/dp-out8c"
printf 'QUEUE EMPTY | items 3\n## Proof\n- https://example.com/one\n- https://example.com/two\n- https://example.com/three\n' > "$su_rep"; : > "$SEND_LOG"
su_again "$TMP/dp-out8d"
if dp_named "$TMP/dp-out8a" && grep -q 'the report has 1 proof lines' "$TMP/dp-out8a" && ! grep -q '^done without proof' "$TMP/dp-out8b" && dp_named "$TMP/dp-out8c" && grep -q 'the report has 2 proof lines' "$TMP/dp-out8c" && dp_quiet "$TMP/dp-out8d"; then
  echo "ok   a short report is named once across a re-armed watcher, again when one proof is added and it is still short, and left alone once it reaches its count"
else echo "FAIL re-armed naming: a=$(cat "$TMP/dp-out8a") b=$(cat "$TMP/dp-out8b") c=$(cat "$TMP/dp-out8c") d=$(cat "$TMP/dp-out8d")"; failures=$((failures + 1)); fi
dp_watch "QUEUE EMPTY $dp_t | items 4:30 | done" "$TMP/dp-out9"
if dp_named "$TMP/dp-out9" && grep -q 'no item count' "$TMP/dp-out9"; then echo "ok   items 4:30 is a time, not a count"; else echo "FAIL items 4:30: out=$(cat "$TMP/dp-out9")"; failures=$((failures + 1)); fi
dp_proof6="${nl}${nl}## Proof${nl}- https://example.com/1${nl}- https://example.com/2${nl}- https://example.com/3${nl}- https://example.com/4${nl}- https://example.com/5${nl}- https://example.com/6"
for dp_form in "DONE $dp_t | items 6: shipped it" "DONE $dp_t | items 6:" "DONE $dp_t | items: 6: shipped it"; do
  dp_watch "${dp_form}${dp_proof6}" "$TMP/dp-out9d"
  dp_quiet "$TMP/dp-out9d" || { dp_ok=0; echo "FAIL a colon after the count is not a time (issue 131): $dp_form out=$(cat "$TMP/dp-out9d") send=$(cat "$SEND_LOG")"; }
done
# The wording the hub saw wake it twice on a mail lane: "DONE items 4: ..." with four proof lines (issue 131).
dp_proof4="${nl}${nl}## Proof${nl}- https://example.com/1${nl}- https://example.com/2${nl}- https://example.com/3${nl}- https://example.com/4"
for dp_form in "DONE items 4: shipped it" "DONE $dp_t | items 4: shipped it" "DONE $dp_t | the mail is absorbed, items 4: all four"; do
  dp_watch "${dp_form}${dp_proof4}" "$TMP/dp-out9e"
  dp_quiet "$TMP/dp-out9e" || { dp_ok=0; echo "FAIL four proofs under 'items 4:' must not wake the hub (issue 131): $dp_form out=$(cat "$TMP/dp-out9e") send=$(cat "$SEND_LOG")"; }
done
# Only "items N" is a count, never "item N" (peer-inbox line 279): a lane that wrote "DONE item 12" (the twelfth item of a queue) or
# "DONE item C items 4" was sent back for 12 proof lines. "item 12" is no count (named for "no item count", never "counts 12 items");
# "item C items 4" counts 4; a plain "DONE items 3" counts 3.
dp_item_ok=1
dp_watch "DONE item 12: shipped it${dp_proof4}" "$TMP/dp-out9f"
if dp_named "$TMP/dp-out9f" && grep -q 'no item count' "$TMP/dp-out9f" && ! grep -q 'counts 12 items' "$TMP/dp-out9f"; then :; else dp_item_ok=0; echo "FAIL 'DONE item 12' must not be read as 12 items: out=$(cat "$TMP/dp-out9f")"; fi
dp_watch "DONE item C items 4: shipped it${dp_proof4}" "$TMP/dp-out9g"
dp_quiet "$TMP/dp-out9g" || { dp_item_ok=0; echo "FAIL 'DONE item C items 4' with four proofs must be left alone: out=$(cat "$TMP/dp-out9g") send=$(cat "$SEND_LOG")"; }
# A number after "item" in front of "items N" (the old code counted 12 here and asked for 12 proofs; the real "item C" line already counted 4).
dp_watch "DONE item 12 items 4: shipped it${dp_proof4}" "$TMP/dp-out9j"
dp_quiet "$TMP/dp-out9j" || { dp_item_ok=0; echo "FAIL 'DONE item 12 items 4' with four proofs must be left alone: out=$(cat "$TMP/dp-out9j") send=$(cat "$SEND_LOG")"; }
dp_watch "DONE items 3: shipped it${nl}${nl}## Proof${nl}- https://example.com/1${nl}- https://example.com/2${nl}- https://example.com/3" "$TMP/dp-out9h"
dp_quiet "$TMP/dp-out9h" || { dp_item_ok=0; echo "FAIL 'DONE items 3' with three proofs must be left alone: out=$(cat "$TMP/dp-out9h") send=$(cat "$SEND_LOG")"; }
dp_watch "DONE items 3: shipped it${nl}${nl}## Proof${nl}- https://example.com/1" "$TMP/dp-out9i"
if dp_named "$TMP/dp-out9i" && grep -q 'line 1 counts 3 items and the report has 1 proof lines' "$TMP/dp-out9i"; then :; else dp_item_ok=0; echo "FAIL 'DONE items 3' with one proof must still be named: out=$(cat "$TMP/dp-out9i")"; fi
if [ "$dp_item_ok" = 1 ]; then echo "ok   only 'items N' is a count: 'DONE item 12' is no count, 'DONE item C items 4' counts 4, 'DONE items 3' counts 3"; else failures=$((failures + 1)); fi
dp_watch "DONE BY 5:00 PM | half way" "$TMP/dp-out9b"
dp_watch2_out="$TMP/dp-out9c"; dp_quiet9b=0; dp_quiet "$TMP/dp-out9b" && dp_quiet9b=1
dp_watch "DONE $dp_t | by hand" "$dp_watch2_out"
if [ "$dp_quiet9b" = 1 ] && dp_named "$dp_watch2_out" && grep -q 'no item count' "$dp_watch2_out"; then echo "ok   DONE BY <time> is a target, not a finished line; DONE with a lower-case by later is still named"; else echo "FAIL DONE BY: quiet=$dp_quiet9b out=$(cat "$TMP/dp-out9b") later=$(cat "$dp_watch2_out")"; failures=$((failures + 1)); fi
mkdir -p "$rc_home/dp-dir"; : > "$rc_home/dp-dir/thing"
dp_watch "QUEUE EMPTY | items 2${nl}## Proof${nl}- ~/dp-dir/thing${nl}- see \`$dp_file\`." "$TMP/dp-out10"
if dp_quiet "$TMP/dp-out10"; then echo "ok   a ~/ path under HOME and a backtick-wrapped path both count"; else echo "FAIL ~/ and backtick paths: out=$(cat "$TMP/dp-out10") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -f "$TMP/dp-pwn" "$TMP/dp-pwn2"
dp_watch "QUEUE EMPTY | items 1${nl}## Proof${nl}"'- $(touch '"$TMP/dp-pwn"') and `touch '"$TMP/dp-pwn2"'`' "$TMP/dp-out11"
if [ ! -e "$TMP/dp-pwn" ] && [ ! -e "$TMP/dp-pwn2" ] && dp_named "$TMP/dp-out11"; then echo "ok   a proof line holding \$(...) and a backtick command runs nothing"; else echo "FAIL report text was run: out=$(cat "$TMP/dp-out11")"; failures=$((failures + 1)); fi
rm -rf "$su_dir" "$rc_home/dp-dir" "$dp_file"; rm -f "$rl_dir"/.doneproof-* "$TMP/dp-pwn" "$TMP/dp-pwn2"

# Issue 75 step 3: a lane idle 3+ minutes with text still typed in its input box is named once per idle stretch (the hub is woken with "unsent input").
export UNSENT_FILE="$TMP/unsent"
su_case() { # su_case <label> <want yes|no> <idle min> <typed text> [LANE_WATCH_UNSENT_MIN]
  mkdir -p "$rl_hand"; rl_reset; rm -f "$rl_dir"/.unsent-* "$rl_dir"/.idleremind-*; printf '%s' "none" > "$JOB_FILE"
  printf '%s\n' "QUEUE EMPTY" > "$rl_hand/report.md"; printf '%s' "$4" > "$UNSENT_FILE"; job_pane "$3" > "$RC_PANE"
  LANE_WATCH_UNSENT_MIN="${5:-3}" rl_watch 95 5 "$TMP/su-out"
  got=no; grep -q '^unsent input: rl has been idle [0-9]* min with text still in its input box' "$TMP/su-out" && got=yes
  if [ "$got" = "$2" ]; then echo "ok   $1"; else echo "FAIL $1: want $2, got $got: $(cat "$TMP/su-out")"; failures=$((failures + 1)); fi
}
su_case "an idle lane with typed text in its input box is named" yes 10 "merge it now"
grep -q 'merge it now' "$TMP/su-out" && echo "ok   the line quotes the unsent text" || { echo "FAIL unsent text not quoted: $(cat "$TMP/su-out")"; failures=$((failures + 1)); }
LANE_WATCH_UNSENT_MIN=3 rl_watch 95 5 "$TMP/su-out2"
if ! grep -q '^unsent input:' "$TMP/su-out2"; then echo "ok   the same idle stretch is named once, across a re-armed watcher"; else echo "FAIL unsent named twice: $(cat "$TMP/su-out2")"; failures=$((failures + 1)); fi
su_case "an empty input box (or a dim suggestion) is left alone" no 10 ""
su_case "a lane idle only 1 minute is left alone" no 1 "merge it now"
su_case "LANE_WATCH_UNSENT_MIN=0 turns the check off" no 10 "merge it now" 0
rm -f "$UNSENT_FILE"; unset UNSENT_FILE

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch reminder tests passed"
