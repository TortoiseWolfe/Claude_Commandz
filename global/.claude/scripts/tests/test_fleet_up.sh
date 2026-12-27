#!/usr/bin/env bash
# Tests for fleet-up.sh with a fake HOME and stub powershell.exe, tmux and lane.sh. Run: bash tests/test_fleet_up.sh
set -u
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pass=0; fail=0
ok() { pass=$((pass + 1)); echo "ok   $1"; }
bad() { fail=$((fail + 1)); echo "FAIL $1"; }
check() { if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }

mkdir -p "$T/bin"
cat >"$T/bin/ps" <<'SH'
#!/usr/bin/env bash
# stub powershell.exe: prints the canned output; "Win32_Battery" only (battery mode) prints just the BATT line
if [[ "$*" != *Win32_OperatingSystem* ]]; then grep '^BATT=' "$FAKE_WIN" 2>/dev/null; else cat "$FAKE_WIN"; fi
SH
cat >"$T/bin/tmux" <<'SH'
#!/usr/bin/env bash
echo "tmux $*" >>"$FAKE_DIR/tmux.log"
case "$1" in
  has-session) [ -e "$FAKE_DIR/session" ] ;;
  list-windows) cat "$FAKE_DIR/windows" 2>/dev/null ;;
  new-session) touch "$FAKE_DIR/session"; ls -l /proc/$$/fd 2>/dev/null | grep -qE 'fleet-up.run.lock|openclaw-status' && echo "tmux new-session" >>"$FAKE_DIR/lock-leak.log"; true ;;
  *) : ;;
esac
SH
cat >"$T/bin/lane.sh" <<'SH'
#!/usr/bin/env bash
echo "lane.sh $*" >>"$FAKE_DIR/lane.log"
echo "${SSH_AUTH_SOCK:-}" >>"$FAKE_DIR/lane.env"
# FAKE_LANE_WINDOWS=1: a restarted lane gets a tmux window (the lane's name is the first argument that starts with 2026-).
[ -n "${FAKE_LANE_WINDOWS:-}" ] && printf '%s\n' "$@" | grep -m1 '^2026' >>"$FAKE_DIR/windows"
# FAKE_KILL_ON=<lane>: this restart kills the fleet-up.sh that started it (signal FAKE_KILL_SIG, default KILL), as the 150-second limit did on 30 Nov 2026.
if [ -n "${FAKE_KILL_ON:-}" ] && printf '%s\n' "$@" | grep -qx "$FAKE_KILL_ON"; then
  # the command substitution that ran this stub is a copy of fleet-up.sh with the same command line: kill the topmost match, the script itself
  p=$$; top=""; while [ "$p" -gt 1 ]; do p=$(awk '{print $4}' "/proc/$p/stat"); tr '\0' ' ' <"/proc/$p/cmdline" | grep -q 'fleet-up.sh' && top=$p; done
  [ -z "$top" ] || kill -"${FAKE_KILL_SIG:-KILL}" "$top"
fi
ls -l /proc/$$/fd 2>/dev/null | grep -qE 'fleet-up.run.lock|openclaw-status' && echo "lane.sh" >>"$FAKE_DIR/lock-leak.log"
[ -n "${FAKE_LANE_FAIL:-}" ] && [ "$FAKE_LANE_FAIL" = "$(printf '%s\n' "$@" | grep -m1 '^2026' )" ] && { echo "refusing: client repo" >&2; exit 1; }
exit 0
SH
cat >"$T/bin/ssh-add" <<'SH'
#!/usr/bin/env bash
# stub ssh-add -l: FAKE_SSH_GOOD=<socket> answers 0 only for that SSH_AUTH_SOCK; unset, every agent answers 0
[ -z "${FAKE_SSH_GOOD:-}" ] || [ "${SSH_AUTH_SOCK:-}" = "$FAKE_SSH_GOOD" ]
SH
chmod +x "$T/bin/"*
export PATH="$T/bin:$PATH"
export SSH_AUTH_SOCK="$T/caller-agent"   # the caller's agent; the stub answers 0 for every agent unless FAKE_SSH_GOOD names one

setup() {  # <machine>
  export HOME; HOME=$(mktemp -d "$T/home-$1-XXXXXX"); export FAKE_DIR; FAKE_DIR=$(mktemp -d "$T/fake-XXXXXX"); export FAKE_WIN="$FAKE_DIR/win"   # mktemp, never $RANDOM: a repeat reuses an old test's files
  mkdir -p "$HOME/.config/afa" "$HOME/.claude/state/lanes" "$FAKE_DIR" "$HOME/work"
  echo "$1" >"$HOME/.config/afa/machine"
  export POWERSHELL="$T/bin/ps" TMUX_BIN="$T/bin/tmux" LANE_SH="$T/bin/lane.sh"
  S=$HOME/.claude/state
}
# FLEET_BOOT_EPOCH is when this Linux machine started; by default it is after every fake clock here, so older tests still see a restart
run() { FLEET_NOW=$NOW FLEET_BOOT_EPOCH=${FLEET_BOOT_EPOCH:-$((NOW + 1))} bash "$HERE/fleet-up.sh" "$@"; }
NOW=1793200000
addlane() {  # <name> [with-handoff] [extra folders, colon list: index column 15]
  # Hand-off folders are dated (<date>-<name>); column 7 of the index row names the folder's report.md. A hand-off is written at HAND_AT
  # (default: 5 minutes before the last heartbeat that setup 3 uses), its report.md at REPORT_AT (default: the same second).
  local d="$S/lanes/2026-10-28-$1" h=${HAND_AT:-$((NOW - 3300))}
  printf '%s\t%s\t%s\t%s\tsubscription\t%s\t%s\tsid\t1\t-\ton\t-\t-\t-\t%s\n' "2026-10-28" "$1" "$HOME/work" sonnet "$d/prompt.md" "$d/report.md" "${3:--}" >>"$S/lanes/index.tsv"
  mkdir -p "$d"
  if [ "${2:-}" = handoff ]; then echo "next step" >"$d/handoff.md"; touch -d "@$h" "$d/handoff.md"; echo "report" >"$d/report.md"; touch -d "@${REPORT_AT:-$h}" "$d/report.md"; fi
}

# 0. setup never hands two tests the same fake HOME (30 Nov 2026, PR 349 run 46523401776: the folders were named with $RANDOM, which repeats now and then over the
# 100-odd setups of one run; a repeat gave 6d a HOME that still held an earlier test's recovery record, `ls recovery/*.md | head -1` read that stale file, and the four
# checks that read $rec failed once in a while). Seeding RANDOM the same way twice makes that repeat certain.
RANDOM=4242; setup NCC-74656; h1=$HOME; d1=$FAKE_DIR
RANDOM=4242; setup NCC-74656; h2=$HOME; d2=$FAKE_DIR
check "setup: two setups with the same random number get different fake HOMEs" '[ "$h1" != "$h2" ]'
check "setup: two setups with the same random number get different fake dirs" '[ "$d1" != "$d2" ]'
check "setup: a fresh fake HOME has no recovery records" '[ -z "$(ls "$h2/.claude/state/recovery" 2>/dev/null)" ]'

# 1. heartbeat: stamp, live.tsv, gap copy
setup NCC-74656
addlane 2026-10-28-alpha handoff; touch "$FAKE_DIR/session"; echo 2026-10-28-alpha >"$FAKE_DIR/windows"
run --heartbeat
check "heartbeat stamps epoch" '[ "$(head -1 $S/heartbeat)" = $NOW ]'
check "heartbeat keeps live.tsv" 'grep -qx 2026-10-28-alpha $S/lanes/live.tsv'
check "no gap file for a fresh stamp" '[ ! -e $S/heartbeat.gap ]'
NOW=$((NOW + 1200)) run --heartbeat
check "stale stamp is copied to heartbeat.gap" '[ "$(head -1 $S/heartbeat.gap)" = 1793200000 ]'
check "heartbeat is the new time" '[ "$(head -1 $S/heartbeat)" = 1793201200 ]'
NOW=$((NOW + 1260)) run --heartbeat
check "a second gap does not overwrite the first gap" '[ "$(head -1 $S/heartbeat.gap)" = 1793200000 ]'

# 1b. heartbeat frees worktree locks lane.sh made (lane.sh --unlock-gone), but only when some worktree lock exists
setup NCC-74656
run --heartbeat
check "no worktree lock: heartbeat does not call lane.sh --unlock-gone" '! grep -q -- "--unlock-gone" "$FAKE_DIR/lane.log" 2>/dev/null'
mkdir -p "$HOME/repos/proj/.git/worktrees/feat"; echo "lane.sh: lane x runs here" >"$HOME/repos/proj/.git/worktrees/feat/locked"
run --heartbeat
check "a worktree lock exists: heartbeat runs lane.sh --unlock-gone" 'grep -qx "lane.sh --unlock-gone" "$FAKE_DIR/lane.log"'

# 2. quiet machine: a fresh heartbeat and an unchanged boot do nothing
setup NCC-74656
printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"
run --heartbeat
NOW=$((NOW + 60)) run
check "first run stores the boot stamp" '[ "$(cat $S/fleet-up.boot)" = 2026-10-28T08:00:00 ]'
check "no incident, no record" '[ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]'
check "no incident, no inbox line" '[ ! -e $S/peer-inbox.md ]'

# 2b. Windows silent (the query timed out): the stored Windows stamp is kept, nothing reads as a reboot (6 Nov 2026: the Linux start time
# replaced the Windows stamp, so the next run saw "a reboot" twice and wrote two records for the 4 Nov boot)
setup NCC-74656
printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"
run --heartbeat
NOW=$((NOW + 60)) run
: >"$FAKE_WIN"   # Windows answers nothing
NOW=$((NOW + 60)) run --heartbeat; NOW=$((NOW + 60)) run
check "silent Windows: stored stamp is unchanged" '[ "$(cat $S/fleet-up.boot)" = 2026-10-28T08:00:00 ]'
check "silent Windows: no record" '[ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]'
printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"   # Windows answers the same stamp again
NOW=$((NOW + 60)) run --heartbeat; NOW=$((NOW + 60)) run
check "same stamp after a silent run: still no record" '[ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]'
check "same stamp after a silent run: no inbox line" '[ ! -e $S/peer-inbox.md ]'
# first ever run with Windows silent still stores a stamp (the Linux start time) so later runs have something to compare
setup NCC-74656
: >"$FAKE_WIN"
run --heartbeat; NOW=$((NOW + 60)) run
check "no stamp and no Windows: the Linux start time is stored" '[ -s $S/fleet-up.boot ]'
check "no stamp and no Windows: no record" '[ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]'

# 3. a crash: gap, dead lanes, services, record, inbox, idempotence
setup NCC-74656
mkdir -p "$HOME/stream"
addlane 2026-10-28-alpha handoff "$HOME/stream"; addlane 2026-10-28-beta; addlane 2026-10-28-cli handoff
printf '2026-10-28-alpha\n2026-10-28-beta\n2026-10-28-cli\n' >"$S/lanes/live.tsv"
printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
cat >"$FAKE_WIN" <<'W'
BOOT=2026-10-28T14:30:00
LOGON=2026-10-28T14:33:00
EVT=2026-10-28T14:30:20|41|stop code 0, power-button time 0, sleep in progress 0
EVT=2026-10-28T14:30:25|6008|The previous system shutdown at 2:05:00 PM was unexpected.
EVT=2026-10-28T13:00:00|1074|planned restart or shutdown by someone with Windows Update: restart, reason Operating System: Upgrade, comment
W
printf 'bandwagon-live\t0\t%s\ttrue\techo no\n' "$HOME/work" >"$HOME/.config/afa/services.tsv"
printf 'renderer\t1\t%s\tfalse\ttouch %s/renderer-started\n' "$HOME/work" "$HOME/work" >>"$HOME/.config/afa/services.tsv"
FAKE_LANE_FAIL=2026-10-28-cli run
rec=$(ls $S/recovery/*.md 2>/dev/null | head -1)
check "a record file exists" '[ -n "$rec" ]'
check "record says when it went down" 'grep -q "Went down: last heartbeat" "$rec"'
check "record has event 41 with stop code and power-button fields" 'grep -q "event 41.*stop code 0, power-button time 0" "$rec"'
check "record has event 6008" 'grep -q "event 6008" "$rec"'
check "record has event 1074 with who and why" 'grep -q "event 1074.*restart or shutdown by someone.*reason Operating System" "$rec"'
check "record has Windows start and sign-in" 'grep -q "Windows started" "$rec" && grep -q "Signed in" "$rec"'
check "record says no battery" 'grep -q "Battery or UPS: none" "$rec"'
check "alpha restarted fresh with --restart" 'grep -q -- "--restart.* 2026-10-28-alpha $HOME/work sonnet" $FAKE_DIR/lane.log'
check "a restart passes the lane's extra folder (--add-dir)" 'grep -q -- "--restart.*--add-dir $HOME/stream 2026-10-28-alpha" $FAKE_DIR/lane.log'
check "restart never uses --resume" '! grep -q -- "--resume" $FAKE_DIR/lane.log'
check "lane with no handoff.md is not restarted" '! grep -q "2026-10-28-beta" $FAKE_DIR/lane.log && grep -q "beta: not restarted, no handoff.md" "$rec"'
check "a refusal from lane.sh lands in the record" 'grep -q "cli: lane.sh refused" "$rec"'
check "tmux session was created at the fixed size" 'grep -q "new-session -d -x 200 -y 50 -s lanes" $FAKE_DIR/tmux.log && grep -q "window-size manual" $FAKE_DIR/tmux.log'
check "disabled service is left alone" 'grep -q "service bandwagon-live: already running\|service bandwagon-live: down, left alone" "$rec"'
check "enabled service is started" '[ -e $HOME/work/renderer-started ] && grep -q "service renderer started" "$rec"'
check "gap file removed" '[ ! -e $S/heartbeat.gap ]'
check "boot stamp updated" '[ "$(cat $S/fleet-up.boot)" = 2026-10-28T14:30:00 ]'
check "one inbox line on the tower" '[ "$(grep -c "^- \[ \] .*Recovery on NCC-74656" $S/peer-inbox.md)" = 1 ]'
check "inbox line has no hub-inbox on the tower" '[ ! -e $S/hub-inbox.md ]'
n=$(ls $S/recovery | wc -l); : >"$FAKE_DIR/lane.log"
NOW=$((NOW + 30)) run
check "second run is idempotent (no new record, no new lane starts)" '[ "$(ls $S/recovery | wc -l)" = "$n" ] && [ ! -s $FAKE_DIR/lane.log ]'

# 3b. disabled service that is down: left alone, named in the record
setup NCC-74656
printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$NOW" >"$S/heartbeat"; touch "$FAKE_DIR/session"
printf 'bandwagon-live\t0\t%s\tfalse\ttouch %s/stream-started\n' "$HOME/work" "$HOME/work" >"$HOME/.config/afa/services.tsv"
printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"
run
rec=$(ls $S/recovery/*.md | head -1)
check "disabled stream stays off and the record says it waits for Jonathan" '[ ! -e $HOME/work/stream-started ] && grep -q "bandwagon-live: down, left alone (disabled" "$rec"'
check "no Windows events: the record says the cause is unknown" 'grep -q "cause is unknown" "$rec"'

# 4. a boot with no gap still records
setup NX-01
printf '%s\n' "$NOW" >"$S/heartbeat"; printf '%s\n' "2026-10-27T08:00:00" >"$S/fleet-up.boot"; touch "$FAKE_DIR/session"
printf '%s\n' "BOOT=2026-10-28T09:00:00" >"$FAKE_WIN"
run
check "boot change alone writes a record" '[ -n "$(ls $S/recovery 2>/dev/null)" ]'
check "NX-01 writes hub-inbox.md, not peer-inbox.md" 'grep -q "Recovery on NX-01" $S/hub-inbox.md && [ ! -e $S/peer-inbox.md ]'

# 5. battery: silent without one, then switches on by itself, pauses, then lifts
setup NCC-74656
addlane 2026-10-28-alpha handoff; touch "$FAKE_DIR/session"; echo 2026-10-28-alpha >"$FAKE_DIR/windows"
mkdir -p "$HOME/render"; printf '# pause list\n%s\n' "$HOME/render" >"$HOME/.config/afa/pause-dirs"
printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"
run --heartbeat; run --heartbeat
check "no battery: no ups.log, no battery.present" '[ ! -e $S/ups.log ] && [ ! -e $S/battery.present ]'
NOW=$((NOW + 60)) run     # the 15-minute run finds no battery either
printf '%s\n' "BOOT=2026-10-28T08:00:00" "BATT=2|100|UPS Battery" >"$FAKE_WIN"
NOW=$((NOW + 60)) run
check "a battery appearing is logged and switches the watch on" 'grep -q "battery found" $S/ups.log && [ -e $S/battery.present ]'
check "on mains nothing is paused" '[ ! -e $HOME/render/PAUSE ]'
printf '%s\n' "BOOT=2026-10-28T08:00:00" "BATT=1|80|UPS Battery" >"$FAKE_WIN"
: >"$FAKE_DIR/lane.log"
NOW=$((NOW + 60)) run --heartbeat
check "discharging: live lane asked for a hand-off" 'grep -q -- "--send 2026-10-28-alpha .*write handoff.md now" $FAKE_DIR/lane.log'
check "discharging: PAUSE written and logged" '[ -e $HOME/render/PAUSE ] && grep -q "discharging at 80%" $S/ups.log'
: >"$FAKE_DIR/lane.log"
NOW=$((NOW + 60)) run --heartbeat
check "still discharging: lane is not asked twice" '[ ! -s $FAKE_DIR/lane.log ]'
printf '%s\n' "BOOT=2026-10-28T08:00:00" "BATT=2|85|UPS Battery" >"$FAKE_WIN"
NOW=$((NOW + 60)) run --heartbeat
check "power back: only our PAUSE is lifted, and it is logged" '[ ! -e $HOME/render/PAUSE ] && grep -q "power is back" $S/ups.log'
mkdir -p "$HOME/render2"; echo mine >"$HOME/render2/PAUSE"; echo "$HOME/render2" >>"$HOME/.config/afa/pause-dirs"
printf '%s\n' "BOOT=2026-10-28T08:00:00" "BATT=1|70|UPS Battery" >"$FAKE_WIN"
NOW=$((NOW + 60)) run --heartbeat
printf '%s\n' "BOOT=2026-10-28T08:00:00" "BATT=2|75|UPS Battery" >"$FAKE_WIN"
NOW=$((NOW + 60)) run --heartbeat
check "a PAUSE someone else wrote is left in place" '[ "$(cat $HOME/render2/PAUSE)" = mine ]'

# 6. dry run writes nothing
setup NCC-74656
printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$NOW" >"$S/heartbeat"
printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"
out=$(run --dry-run)
check "dry run prints the record and writes none" 'echo "$out" | grep -q "# Recovery on NCC-74656" && [ ! -d $S/recovery ] && [ -e $S/heartbeat.gap ]'

# 6b. 4 Nov 2026 reboot: dated hand-off folders, only a fresh hand-off restarts, a stale gap is dropped, no child keeps the run lock
reboot() {  # <name>: one dead lane with a hand-off, a crash with the last heartbeat at NOW-3000
  setup NCC-74656
  addlane "$1" handoff; touch "$FAKE_DIR/session"; echo other >"$FAKE_DIR/windows"; printf '%s\n' "$1" >"$S/lanes/live.tsv"
  printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
  printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
  : >"$FAKE_DIR/lane.log"; run; rec=$(ls $S/recovery/*.md 2>/dev/null | head -1)
}
reboot tut                                     # (a) hand-off written 5 minutes before the stop, in a dated folder
check "a fresh hand-off in a dated folder restarts the lane" 'grep -q -- "--restart.* tut $HOME/work sonnet" $FAKE_DIR/lane.log && grep -q "lane tut restarted fresh" "$rec"'
HAND_AT=$((NOW - 3000 - 4 * 3600)) reboot old  # (b) four hours before the stop: stale
check "a hand-off older than 3 hours before the stop is not restarted" '! grep -q " old " $FAKE_DIR/lane.log && grep -q "lane old: not restarted: handoff from .*; the hub decides" "$rec"'
REPORT_AT=$((NOW - 3300 + 700)) reboot moved   # (c) report.md 700 s newer than the hand-off: the lane carried on after writing it
check "a report.md that moved on after the hand-off is not restarted" '! grep -q " moved " $FAKE_DIR/lane.log && grep -q "lane moved: not restarted: handoff from .*report.md moved on at .*; the hub decides" "$rec"'
REPORT_AT=$((NOW - 3300 + 2)) reboot pair      # (d) report.md 2 s after the hand-off is how a lane writes both: still restarts
check "a report.md 2 s after the hand-off still restarts" 'grep -q -- "--restart.* pair $HOME/work" $FAKE_DIR/lane.log'
FLEET_HANDOFF_HOURS=1 HAND_AT=$((NOW - 3000 - 2 * 3600)) reboot hrs
check "FLEET_HANDOFF_HOURS changes the window" '! grep -q " hrs " $FAKE_DIR/lane.log && grep -q "lane hrs: not restarted: handoff from" "$rec"'

# (e) a heartbeat.gap from before the last full run was already looked at: dropped, no record
setup NCC-74656
touch "$FAKE_DIR/session"; printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
printf '%s\n' "$((NOW - 10))" >"$S/fleet-up.seen"; printf '%s\n' "$((NOW - 5000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
run
check "a stale heartbeat.gap is removed, logged, and writes no record" '[ ! -e $S/heartbeat.gap ] && grep -q "dropped a stale heartbeat.gap" $S/fleet-up.log && { [ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]; }'
check "every full run stamps fleet-up.seen" '[ "$(head -1 $S/fleet-up.seen)" = $NOW ]'
printf '%s\n' "$((NOW + 100))" >"$S/heartbeat.gap"; NOW=$((NOW + 200)) run
check "a gap newer than the last full run is still acted on" '[ -n "$(ls $S/recovery 2>/dev/null)" ]'

# (f) no child keeps the run lock: tmux, lane.sh and a service start all see fd 8 closed (a tmux server that kept it blocked every run for six days)
reboot lk
: >"$FAKE_DIR/lock-leak.log"
printf 'svc\t1\t%s\tfalse\tls -l /proc/self/fd | grep -cE "run.lock|openclaw-status" >%s/svc-fds; true\n' "$HOME/work" "$HOME/work" >"$HOME/.config/afa/services.tsv"
rm -f "$FAKE_DIR/session" "$S/fleet-up.seen"; printf "lk\n" >"$S/lanes/live.tsv"; printf "%s\n" "$((NOW - 3000))" >"$S/heartbeat.gap"; rm -rf "$S/recovery"; : >"$FAKE_DIR/lane.log"
run 9>"$HOME/openclaw-status.run.lock"   # fd 9 is the refresh task's lock, inherited by fleet-up.sh (4 Nov 2026: the tmux server kept it for a day)
check "lane.sh and tmux are started with the run lock closed" '[ -s $FAKE_DIR/lane.log ] && [ ! -s $FAKE_DIR/lock-leak.log ]'
check "a service start command has the run lock closed" '[ "$(cat $HOME/work/svc-fds 2>/dev/null)" = 0 ]'
# (g) the lock is free again once the run ends: a second full run is not turned away
rm -f "$S/fleet-up.seen"; printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; rm -rf "$S/recovery"
run
check "a second full run is not blocked by the first" '[ -n "$(ls $S/recovery 2>/dev/null)" ]'

# 6c. Claude_Commandz issue 184: the recovery task has no SSH_AUTH_SOCK. It finds an unlocked agent itself, and with none it leaves the lanes for a later run.
mksock() { python3 -c 'import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$1"; }
SCAN="$T/scan"; mkdir -p "$SCAN/ssh-aaa" "$SCAN/ssh-bbb" "$SCAN/ssh-ccc"; chmod 700 "$SCAN/ssh-aaa" "$SCAN/ssh-bbb"; chmod 777 "$SCAN/ssh-ccc"
mksock "$SCAN/ssh-aaa/agent.1"; mksock "$SCAN/ssh-bbb/agent.2"; mksock "$SCAN/ssh-ccc/agent.3"
export SSH_AGENT_SCAN_DIR="$SCAN"; saved_sock=$SSH_AUTH_SOCK; unset SSH_AUTH_SOCK
FAKE_SSH_GOOD="$SCAN/ssh-bbb/agent.2" reboot sa    # (a) no SSH_AUTH_SOCK, a locked agent first and an unlocked one second
check "no SSH_AUTH_SOCK: the unlocked agent is found and the lane restarts" 'grep -q -- "--restart.* sa " $FAKE_DIR/lane.log'
check "the restart runs with the unlocked agent's socket" '[ "$(tail -1 $FAKE_DIR/lane.env)" = "$SCAN/ssh-bbb/agent.2" ]'
check "an unlocked agent leaves no pending file" '[ ! -e $S/fleet-up.pending ]'
FAKE_SSH_GOOD="$SCAN/ssh-ccc/agent.3" reboot sc    # (a2) the only unlocked agent sits in a folder others can write to: not used
check "an agent in a world-writable folder is not used" '! grep -q -- "--restart" $FAKE_DIR/lane.log && cut -f1 $S/fleet-up.pending | grep -qx sc'
FAKE_SSH_GOOD=/nowhere reboot sb                   # (b) every agent is locked
check "no unlocked agent: no lane is restarted" '! grep -q -- "--restart" $FAKE_DIR/lane.log'
check "no unlocked agent: the record carries the one step for Jonathan" 'grep -q "STEP FOR JONATHAN: no unlocked ssh agent.*ssh-add" "$rec"'
check "no unlocked agent: the lane is kept for a later run" 'cut -f1 $S/fleet-up.pending | grep -qx sb'
nrec=$(ls $S/recovery | wc -l); : >"$FAKE_DIR/lane.log"
FAKE_SSH_GOOD=/nowhere run
check "still no agent: a later run is silent and keeps the lane" '[ "$(ls $S/recovery | wc -l)" = "$nrec" ] && [ ! -s $FAKE_DIR/lane.log ] && cut -f1 $S/fleet-up.pending | grep -qx sb'
FAKE_SSH_GOOD="$SCAN/ssh-aaa/agent.1" run
check "the agent is unlocked: the next run restarts the lane" 'grep -q -- "--restart.* sb " $FAKE_DIR/lane.log && [ ! -e $S/fleet-up.pending ]'
FAKE_SSH_GOOD="$SCAN/ssh-aaa/agent.1" run
check "and once restarted nothing is retried again" '[ "$(grep -c -- "--restart.* sb " $FAKE_DIR/lane.log)" = 1 ]'
# (c) an overnight outage: the lane's hand-off is fresh against the stop (an hour before it), and the retry 15 minutes later, with no heartbeat gap left, must judge it against that
# stop and not against its own clock (11 hours later)
setup NCC-74656
HAND_AT=$((NOW - 39600 - 3600)) addlane ov handoff; touch "$FAKE_DIR/session"; echo other >"$FAKE_DIR/windows"; printf '%s\n' ov >"$S/lanes/live.tsv"
printf '%s\n' "$((NOW - 39600))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
: >"$FAKE_DIR/lane.log"; FAKE_SSH_GOOD=/nowhere run
check "overnight outage, no agent: the lane is parked with the stop time" '[ "$(cat $S/fleet-up.pending)" = "$(printf "ov\t%s" $((NOW - 39600)))" ] && [ ! -s $FAKE_DIR/lane.log ]'
printf '%s\n' "$((NOW + 870))" >"$S/heartbeat"; : >"$FAKE_DIR/lane.log"
FAKE_SSH_GOOD="$SCAN/ssh-aaa/agent.1" NOW=$((NOW + 900)) run
check "the retry restarts a hand-off that was fresh at the stop, 11 hours earlier" 'grep -q -- "--restart.* ov " $FAKE_DIR/lane.log && [ ! -e $S/fleet-up.pending ]'
check "the retry record says what it is" 'grep -q "^- Retry: lanes parked on an earlier run" $(ls -t $S/recovery/*.md | head -1)'
# (d) a lane parked on an old outage keeps its own stop; a lane from a later outage is judged against the later one, not the old stop
setup NCC-74656
HAND_AT=$((NOW - 3000 - 3600)) addlane pk handoff; HAND_AT=$((NOW - 3000 - 4 * 3600)) addlane nw handoff
touch "$FAKE_DIR/session"; echo other >"$FAKE_DIR/windows"; printf '%s\n' nw >"$S/lanes/live.tsv"
printf 'pk\t%s\n' "$((NOW - 3000 - 5 * 86400))" >"$S/fleet-up.pending"   # parked five days ago
printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
: >"$FAKE_DIR/lane.log"; FAKE_SSH_GOOD="$SCAN/ssh-aaa/agent.1" run
check "a lane from this outage is judged against this outage, not a parked lane's old stop" '! grep -q -- "--restart.* nw " $FAKE_DIR/lane.log && grep -q "lane nw: not restarted: handoff from" $(ls -t $S/recovery/*.md | head -1)'
check "the old parked lane is judged against its own stop (hand-off 5 days newer than that stop is fresh)" 'grep -q -- "--restart.* pk " $FAKE_DIR/lane.log'
# (e) parked lanes that already have a window are dropped quietly and the file goes away
setup NCC-74656; addlane pw
touch "$FAKE_DIR/session"; echo pw >"$FAKE_DIR/windows"; printf '%s\n' pw >"$S/lanes/live.tsv"; printf 'pw\t%s\n' "$((NOW - 100))" >"$S/fleet-up.pending"
printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"; printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
FAKE_SSH_GOOD=/nowhere run
check "a parked lane that is already in a window is dropped, the file removed, no record" '[ ! -e $S/fleet-up.pending ] && { [ ! -d $S/recovery ] || [ -z "$(ls $S/recovery)" ]; }'
unset SSH_AGENT_SCAN_DIR; export SSH_AUTH_SOCK=$saved_sock

# 6b. a container service counts as up only when it has stayed up (29 Nov 2026: stream-push-run crash-looped 144 times on an empty bind mount
# and was called "already running"). A fake docker answers from files: c-<name> (Running|StartedAt|RestartCount), m-<name> (bind mounts),
# x-<name> (what `ls -A` shows inside the container).
cat >"$T/bin/docker" <<'SH'
#!/usr/bin/env bash
echo "docker $*" >>"$FAKE_DIR/docker.log"
case "$1" in
  inspect) n=${@: -1}; [ -e "$FAKE_DIR/c-$n" ] || exit 1
    case "$*" in *State.Running*) cat "$FAKE_DIR/c-$n" ;; *Mounts*) cat "$FAKE_DIR/m-$n" 2>/dev/null ;; esac ;;
  exec) cat "$FAKE_DIR/x-$2" 2>/dev/null; true ;;
  rm) rm -f "$FAKE_DIR/c-${@: -1}" ;;
  start) echo "docker start must never be used" >>"$FAKE_DIR/start-used.log" ;;
esac
SH
chmod +x "$T/bin/docker"
iso() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%S.123456789Z; }
svc_setup() {  # <check> <enabled> <recreate or ->; the container is "ctr"
  setup NCC-74656
  printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$NOW" >"$S/heartbeat"; touch "$FAKE_DIR/session"
  printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"
  if [ "$3" = - ]; then printf 'sp\t%s\t%s\t%s\ttouch %s/plain-started\tctr\n' "$2" "$HOME/work" "$1" "$HOME/work" >"$HOME/.config/afa/services.tsv"
  else printf 'sp\t%s\t%s\t%s\ttouch %s/plain-started\tctr\t%s\n' "$2" "$HOME/work" "$1" "$HOME/work" "$3" >"$HOME/.config/afa/services.tsv"; fi
  : >"$FAKE_DIR/docker.log"
}
lastrec() { ls -t $S/recovery/*.md | head -1; }
# (a) Running but started 5 seconds ago with 144 restarts: the check passes, the container is not up
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 5)))|144" >"$FAKE_DIR/c-ctr"
run
check "crash-looping container: removed and recreated, not called already running" 'grep -q "docker rm -f ctr" $FAKE_DIR/docker.log && [ -e $HOME/work/recreated ] && grep -q "container ctr recreated" "$(lastrec)" && ! grep -q "service sp: already running" "$(lastrec)"'
check "crash-looping container: the record says why" 'grep -q "not really up (up only 5s" "$(lastrec)"'
check "docker start is never used" '[ ! -e $FAKE_DIR/start-used.log ] && [ ! -e $HOME/work/plain-started ]'
# (b) stable for 10 minutes, count steady: already running and untouched
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 600)))|3" >"$FAKE_DIR/c-ctr"; printf 'ctr\t3\n' >"$S/fleet-up.restartcounts"
run
check "stable container is already running and untouched" 'grep -q "service sp: already running" "$(lastrec)" && ! grep -q "docker rm" $FAKE_DIR/docker.log && [ ! -e $HOME/work/recreated ]'
# (c) up for 10 minutes but the restart count climbed since the last run
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 600)))|5" >"$FAKE_DIR/c-ctr"; printf 'ctr\t3\n' >"$S/fleet-up.restartcounts"
run
check "a climbing restart count counts as down: recreated" 'grep -q "restart count climbed from 3 to 5" "$(lastrec)" && [ -e $HOME/work/recreated ]'
check "the new count is saved" 'grep -q "^ctr	0$" $S/fleet-up.restartcounts'
# (d) stable but a bind mount is empty inside while the host folder has files
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 600)))|0" >"$FAKE_DIR/c-ctr"
mkdir -p "$HOME/work/src"; echo f >"$HOME/work/src/file.py"; echo "$HOME/work/src|/w" >"$FAKE_DIR/m-ctr"; : >"$FAKE_DIR/x-ctr"
run
check "empty bind mount inside the container: recreated" 'grep -q "bind mount $HOME/work/src is empty inside the container at /w" "$(lastrec)" && [ -e $HOME/work/recreated ]'
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 600)))|0" >"$FAKE_DIR/c-ctr"
mkdir -p "$HOME/work/src"; echo f >"$HOME/work/src/file.py"; echo "$HOME/work/src|/w" >"$FAKE_DIR/m-ctr"; echo file.py >"$FAKE_DIR/x-ctr"
run
check "bind mount with files inside: left running" 'grep -q "service sp: already running" "$(lastrec)" && [ ! -e $HOME/work/recreated ]'
# (e) no recreate command: never start the old container
svc_setup true 1 -; echo "true|$(iso $((NOW - 5)))|144" >"$FAKE_DIR/c-ctr"
run
check "bad container with no recreate command is left alone and named" 'grep -q "no recreate command" "$(lastrec)" && ! grep -q "docker rm" $FAKE_DIR/docker.log && [ ! -e $FAKE_DIR/start-used.log ] && [ ! -e $HOME/work/plain-started ]'
# (f) disabled service: left alone even when bad
svc_setup true 0 'touch recreated'; echo "true|$(iso $((NOW - 5)))|144" >"$FAKE_DIR/c-ctr"
run
check "disabled service with a bad container is left alone" 'grep -q "service sp: down, left alone" "$(lastrec)" && [ ! -e $HOME/work/recreated ] && ! grep -q "docker rm" $FAKE_DIR/docker.log'
# (g) container gone and the check fails: created, with no rm
svc_setup false 1 'touch recreated'
run
check "an absent container is created, not started" '[ -e $HOME/work/recreated ] && ! grep -q "docker rm" $FAKE_DIR/docker.log && [ ! -e $HOME/work/plain-started ]'
# (h) a stopped container whose check fails: recreated (never docker start)
svc_setup false 1 'touch recreated'; echo "false|$(iso $((NOW - 600)))|0" >"$FAKE_DIR/c-ctr"
run
check "a stopped container is removed and recreated" 'grep -q "docker rm -f ctr" $FAKE_DIR/docker.log && [ -e $HOME/work/recreated ]'
# (i) --dry-run changes nothing
svc_setup true 1 'touch recreated'; echo "true|$(iso $((NOW - 5)))|144" >"$FAKE_DIR/c-ctr"
run --dry-run >"$FAKE_DIR/dry.out"
check "dry run says it would recreate and does nothing" 'grep -q "would remove container ctr and recreate service sp" $FAKE_DIR/dry.out && ! grep -q "docker rm" $FAKE_DIR/docker.log && [ ! -e $HOME/work/recreated ] && [ ! -e $S/fleet-up.restartcounts ]'

# 6c. a lane is not restarted over a scratch folder another user owns (29 Nov 2026: two came back root-owned)
lane_guard_setup() {
  setup NCC-74656; addlane own handoff; touch "$FAKE_DIR/session"; echo other >"$FAKE_DIR/windows"; printf '%s\n' own >"$S/lanes/live.tsv"
  printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
  printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
  export FLEET_TMP; FLEET_TMP=$(mktemp -d "$T/scratch-XXXXXX"); mkdir -p "$FLEET_TMP/claude-$(id -u)"
  LANE_SCRATCH="$FLEET_TMP/claude-$(id -u)/$(printf '%s' "$HOME/work" | tr '/._' '---')"; mkdir -p "$LANE_SCRATCH/sub"
}
lane_guard_setup
FLEET_OWNER_UID=$(( $(id -u) + 1 )) run
check "a lane over a folder it does not own is not restarted" '! grep -q -- "--restart" $FAKE_DIR/lane.log 2>/dev/null'
# with every owner foreign the first path found is the top folder /tmp/claude-<uid> itself
check "the record names the folder and the chown to run" 'grep -q "lane own: not restarted, $FLEET_TMP/claude-$(id -u) is not owned by" "$(lastrec)" && grep -q "sudo chown -R $(id -un):$(id -gn) $FLEET_TMP/claude-$(id -u)" "$(lastrec)"'
# the 29 Nov case: the top folder is ours, the lane's own folder under it is not (FLEET_TOP_UID is the test hook for who owns the top)
lane_guard_setup; : >"$FAKE_DIR/lane.log"
FLEET_OWNER_UID=$(( $(id -u) + 1 )) FLEET_TOP_UID=$(id -u) run
check "a lane over a foreign scratch folder under an owned top folder is restarted" 'grep -q -- "--restart.* own " $FAKE_DIR/lane.log'
check "the foreign scratch folder was renamed aside, not deleted" '[ ! -e "$LANE_SCRATCH" ] && [ -d "$LANE_SCRATCH".foreign-* ] && [ -d "$(echo "$LANE_SCRATCH".foreign-*)/sub" ]'
check "the record names the folder that was moved aside" 'grep -q "lane own: its scratch folder was owned by another user" "$(lastrec)" && grep -q "foreign-" "$(lastrec)"'
lane_guard_setup; : >"$FAKE_DIR/lane.log"
run
check "the same lane over a folder it owns is restarted" 'grep -q -- "--restart.* own " $FAKE_DIR/lane.log'
lane_guard_setup; rmdir "$LANE_SCRATCH/sub" "$LANE_SCRATCH"; : >"$FAKE_DIR/lane.log"
run
check "a lane with no scratch folder yet is restarted" 'grep -q -- "--restart.* own " $FAKE_DIR/lane.log'
unset FLEET_TMP

# 6b. a quiet heartbeat is not an outage when nothing restarted (30 Nov 2026: overload plus IgnoreNew made the stamp late; the machine had been up for hours)
stall_setup() {
  setup NCC-74656
  addlane 2026-10-28-alpha handoff; printf '2026-10-28-alpha\n' >"$S/lanes/live.tsv"; touch "$FAKE_DIR/session"
  printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
  printf '%s\n' "$((NOW - 1500))" >"$S/heartbeat"
}
norec() { [ ! -d "$S/recovery" ] || [ -z "$(ls "$S/recovery")" ]; }
stall_setup; : >"$FAKE_DIR/lane.log"
FLEET_BOOT_EPOCH=$((NOW - 100000)) run
check "stale heartbeat, machine up since before it: no record" 'norec'
check "stale heartbeat, machine up since before it: no inbox line" '[ ! -e $S/peer-inbox.md ]'
check "stale heartbeat, machine up since before it: no lane restarted" '! grep -q -- "--restart" $FAKE_DIR/lane.log 2>/dev/null'
check "stale heartbeat, machine up since before it: the log says why" 'grep -q "no restart: not an outage" $S/fleet-up.log'
stall_setup; printf '%s\n' "$((NOW - 1500))" >"$S/heartbeat.gap"
FLEET_BOOT_EPOCH=$((NOW - 100000)) run
check "a gap file from a stall is removed" '[ ! -e $S/heartbeat.gap ] && norec'
stall_setup
FLEET_BOOT_EPOCH=$((NOW - 600)) run
check "stale heartbeat, machine started after it: a record" '! norec'
stall_setup; rm -f "$FAKE_DIR/session"
FLEET_BOOT_EPOCH=$((NOW - 100000)) run
check "stale heartbeat, lanes session gone: a record" '! norec'
stall_setup; printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"
FLEET_BOOT_EPOCH=$((NOW - 100000)) run
check "stale heartbeat, Windows booted since the last run: a record" '! norec'

# 6d. Claude_Commandz issue 344 (30 Nov 2026): the 12:00 PM run was killed by its time limit part way through the lane restarts. It had written no record and no
# inbox line (both came last), and sound-gate, last in live.tsv, was never started. Now: the record is on disk before the first restart and after every step, the
# lanes still to start are kept in fleet-up.pending, a kill leaves a marker the next run turns into an inbox line, and the next run starts the lanes never reached.
crash344() {  # three lanes with fresh hand-offs, all dead after a crash
  setup NCC-74656
  addlane 2026-10-28-alpha handoff; addlane 2026-10-28-beta handoff; addlane 2026-10-28-cli handoff
  printf '2026-10-28-alpha\n2026-10-28-beta\n2026-10-28-cli\n' >"$S/lanes/live.tsv"
  printf '%s\n' "$((NOW - 3000))" >"$S/heartbeat.gap"; printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
  printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"; touch "$FAKE_DIR/session"
  printf '%s\n' "BOOT=2026-10-28T14:30:00" >"$FAKE_WIN"
}
inbox344() { cat "$S/peer-inbox.md" 2>/dev/null; }
lane_count() { grep -c -- "--restart.*$1 " "$FAKE_DIR/lane.log" 2>/dev/null; }

# a run killed outright (SIGKILL: no handler can run) part way through
crash344
FAKE_LANE_WINDOWS=1 FAKE_KILL_ON=2026-10-28-beta FAKE_KILL_SIG=KILL run >/dev/null 2>&1
rec=$(ls $S/recovery/*.md 2>/dev/null | head -1)
check "killed run: the record is on disk" '[ -n "$rec" ]'
check "killed run: the record has the restart that happened before the kill" 'grep -q "2026-10-28-alpha restarted fresh" "$rec"'
check "killed run: the record says it is still in progress" 'grep -q "^- Run state: in progress" "$rec"'
check "killed run: the marker names the record" '[ "$(cat $S/fleet-up.running)" = "$rec" ]'
check "killed run: the lane it died on and the one it never reached are kept" 'cut -f1 $S/fleet-up.pending | grep -qx 2026-10-28-beta && cut -f1 $S/fleet-up.pending | grep -qx 2026-10-28-cli && ! cut -f1 $S/fleet-up.pending | grep -qx 2026-10-28-alpha'
NOW=$((NOW + 900)); printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"; : >"$FAKE_DIR/lane.log"
FAKE_LANE_WINDOWS=1 run >/dev/null 2>&1
check "next run: an inbox line says the earlier run was cut short and names the lane it never reached" 'inbox344 | grep -q "cut short before it finished.*2026-10-28-cli"'
check "next run: the cut-short record is marked" 'grep -q "^- Run state: cut short" "$rec"'
check "next run: the lane it never reached is started" '[ "$(lane_count 2026-10-28-cli)" = 1 ]'
check "next run: a lane that already has a window is not started twice" '[ "$(lane_count 2026-10-28-alpha)" = 0 ]'
check "next run: the pending file is gone and the marker is removed" '[ ! -e $S/fleet-up.pending ] && [ ! -e $S/fleet-up.running ]'
check "next run: its own record is finished" 'grep -q "^- Run state: finished" "$(ls -t $S/recovery/*.md | head -1)"'
NOW=1793200000

# a run stopped by the time limit (SIGTERM, what timeout sends): it answers at once, with a record and an inbox line
crash344
FAKE_LANE_WINDOWS=1 FAKE_KILL_ON=2026-10-28-beta FAKE_KILL_SIG=TERM run >/dev/null 2>&1
rec=$(ls $S/recovery/*.md 2>/dev/null | head -1)
check "stopped run: the inbox line says it was stopped before it finished" 'inbox344 | grep -q "stopped before it finished"'
check "stopped run: the record says it was cut short" 'grep -q "^- Run state: cut short" "$rec"'
check "stopped run: the lane it never reached is kept for the next run" 'cut -f1 $S/fleet-up.pending | grep -qx 2026-10-28-cli'
check "stopped run: no marker is left behind" '[ ! -e $S/fleet-up.running ]'
check "stopped run: the lane after the stop was not started" '[ "$(lane_count 2026-10-28-cli)" = 0 ]'
crash344; rm -f "$S/lanes/2026-10-28-2026-10-28-beta/handoff.md"
FAKE_LANE_WINDOWS=1 FAKE_KILL_ON=2026-10-28-cli FAKE_KILL_SIG=TERM run >/dev/null 2>&1
check "stopped run with a lane left alone: the inbox line names that lane and its reason" 'inbox344 | grep -q "stopped before it finished.*Lanes left alone: lane 2026-10-28-beta: not restarted, no handoff.md"'

# a run that spends its time budget stops starting lanes and leaves the rest for the next run, with its record and inbox line
crash344
FLEET_BUDGET=0 FAKE_LANE_WINDOWS=1 run >/dev/null 2>&1
rec=$(ls $S/recovery/*.md 2>/dev/null | head -1)
check "budget spent: the first lane is always started, the others are not" '[ "$(lane_count 2026-10-28-alpha)$(lane_count 2026-10-28-beta)$(lane_count 2026-10-28-cli)" = 100 ]'
check "budget spent: the two lanes not started are kept for the next run" '[ "$(cut -f1 $S/fleet-up.pending | sort | tr "\n" " ")" = "2026-10-28-beta 2026-10-28-cli " ]'
check "budget spent: the record says why and names them" 'grep -q "time budget of 0 s used up: 2 lane(s) not started yet" "$rec"'
check "budget spent: the record says it finished for now" 'grep -q "^- Run state: finished for now" "$rec"'
check "budget spent: the inbox has its line" 'inbox344 | grep -q "Recovery on NCC-74656"'
check "budget spent: the inbox line names the lanes kept for the next run" 'inbox344 | grep -q "Kept for the next run: 2026-10-28-beta 2026-10-28-cli"'
NOW=$((NOW + 900)); printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"; : >"$FAKE_DIR/lane.log"
FAKE_LANE_WINDOWS=1 run >/dev/null 2>&1
check "after a spent budget the next run starts the two that were kept" '[ "$(lane_count 2026-10-28-alpha)$(lane_count 2026-10-28-beta)$(lane_count 2026-10-28-cli)" = 011 ]'
check "after a spent budget the pending file is gone" '[ ! -e $S/fleet-up.pending ]'
NOW=1793200000

# the marker is written before the first lane is restarted, so a kill during the first restart is still found next run
crash344
FAKE_LANE_WINDOWS=1 FAKE_KILL_ON=2026-10-28-alpha FAKE_KILL_SIG=KILL run >/dev/null 2>&1
check "first lane killed: the marker exists and names a record" '[ -s $S/fleet-up.running ] && [ -e "$(cat $S/fleet-up.running)" ]'
check "first lane killed: the lane it died on and the two behind it are kept" '[ "$(cut -f1 $S/fleet-up.pending | sort | tr "\n" " ")" = "2026-10-28-alpha 2026-10-28-beta 2026-10-28-cli " ]'
NOW=1793200000

# every lane left alone gets its own inbox line, not only a line in the record
crash344; rm -f "$S/lanes/2026-10-28-2026-10-28-beta/handoff.md"
run >/dev/null 2>&1
check "a skipped lane: the inbox names it and the reason" 'inbox344 | grep -q "1 lane(s) NOT restarted after the stop on NCC-74656: lane 2026-10-28-beta: not restarted, no handoff.md"'
check "a skipped lane: the other two were started" '[ "$(lane_count 2026-10-28-alpha)$(lane_count 2026-10-28-cli)" = 11 ]'
check "a skipped lane: a finished run leaves no marker" '[ ! -e $S/fleet-up.running ]'

# 6e. 27 Dec 2026: a long job that died while nothing counted as an outage stayed dead (the co-op's test runner after a planned restart)
jobs_setup() {  # <enabled> <container or -> <start command>
  setup NCC-74656
  printf '%s\n' "BOOT=2026-10-28T08:00:00" >"$FAKE_WIN"; printf '%s\n' "2026-10-28T08:00:00" >"$S/fleet-up.boot"
  printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"
  printf 'job\t%s\t%s\ttest -e %s/running\t%s\t%s\n' "$1" "$HOME/work" "$HOME/work" "$3" "$2" >"$HOME/.config/afa/services.tsv"
}
jobs_setup 1 - 'touch running'; run
check "quiet machine, dead job: started" '[ -e $HOME/work/running ]'
check "quiet machine, dead job: no recovery record" 'norec'
check "quiet machine, dead job: one inbox line says so" '[ "$(grep -c "service job started" $S/peer-inbox.md)" = 1 ]'
rm -f "$S/peer-inbox.md"; NOW=$((NOW + 60)); printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"; run
check "quiet machine, job running: nothing said" '[ ! -e $S/peer-inbox.md ]'
jobs_setup 0 - 'touch running'; run
check "quiet machine, disabled job: left alone, nothing said" '[ ! -e $HOME/work/running ] && [ ! -e $S/peer-inbox.md ]'
jobs_setup 1 ctr 'touch running'; run
check "quiet machine, job with a container: left to the recovery run" '[ ! -e $HOME/work/running ] && [ ! -e $S/peer-inbox.md ]'
jobs_setup 1 - 'false'; run; NOW=$((NOW + 60)); printf '%s\n' "$((NOW - 30))" >"$S/heartbeat"; run
check "quiet machine, job that cannot start: said once, not every run" '[ "$(grep -c "start command failed" $S/peer-inbox.md)" = 1 ]'
jobs_setup 1 - 'touch running'; run --dry-run >"$FAKE_DIR/dry"
check "quiet machine, dry run: says what it would start and starts nothing" 'grep -q "would start service job" $FAKE_DIR/dry && [ ! -e $HOME/work/running ]'

# 7. bad flag
bash "$HERE/fleet-up.sh" --nope >/dev/null 2>&1; check "unknown flag exits 2" '[ $? = 2 ]'

echo "$pass passed, $fail failed"
[ "$fail" = 0 ]
