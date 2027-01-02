#!/usr/bin/env bash
# fleet-up.sh: the fleet's "what state of recovery, when" script. Idempotent; the same file runs on both machines and does only
# what this machine's own files say (machine name from ~/.config/afa/machine, never a literal).
#
#   fleet-up.sh --heartbeat   every minute, from a job that already runs every minute (peer_poll.sh on the tower, muse_poll.sh on
#                             NX-01): stamps ~/.claude/state/heartbeat (line 1 epoch seconds, line 2 local time), keeps
#                             ~/.claude/state/lanes/live.tsv (the lanes' tmux windows right now), and, only when an earlier run saw a
#                             battery (state/battery.present), checks the battery. A stamp older than 5 minutes is first copied to
#                             state/heartbeat.gap, so the gap is still known when this job runs before the sign-in run.
#   fleet-up.sh               at sign-in and every 15 minutes (Windows task, windows/AFA-TowerKeeper.xml). If the heartbeat is older than
#                             5 minutes, Windows has booted since the last run, or the "lanes" tmux session is gone while live.tsv held
#                             lanes, it writes ~/.claude/state/recovery/<date>-<time>.md: when the machine went down (last heartbeat),
#                             why (Windows events 41 with the stop code and power-button fields, 6008 previous shutdown, 1074 planned
#                             restart with who and why, and the battery or UPS when one is present), when Windows started, when the user
#                             signed in, then each thing it brings back with its time:
#                               - the tmux session "lanes" at the fixed size (lane.sh creates it with the first restarted lane)
#                               - each dead lane whose handoff.md is FRESH, started fresh with lane.sh --restart (never --resume: a
#                                 restart reads prompt.md and handoff.md, so it does not carry the old context). The hand-off folder is
#                                 the dated one (~/.claude/state/lanes/<YYYY-MM-DD>-<name>/), found as the dirname of column 7 (report.md)
#                                 of the lane's last row in lanes/index.tsv. FRESH means written up to 3 hours (FLEET_HANDOFF_HOURS)
#                                 before the stop (the last heartbeat; the boot time when no heartbeat gap is known) or later, and
#                                 not followed by a report.md more than 10 minutes newer (the lane kept working after writing it). Every
#                                 other dead lane is recorded as "not restarted: handoff from <date>; the hub decides": 4 Nov 2026, a
#                                 reboot would have restarted 16 lanes at once, most from hand-offs of 29 Oct to 2 Nov (cost, and finished
#                                 work done twice); only the hand-offs the hub asked for before the stop are meant to come back by themselves.
#                                 With no unlocked ssh agent (ssh-add -l fails in every agent socket) a dead lane is NOT restarted: its new window
#                                 would stop at the key's passphrase prompt (issue 184). The lanes go to state/fleet-up.pending (a line a lane: name, TAB, the epoch
#                                 the machine went down, so a retry judges that lane's hand-off against its own outage), the record carries a STEP FOR
#                                 JONATHAN line ("run: ssh-add"), and every later run retries them quietly (no record, no inbox line) until an agent works.
#                               - long jobs in ~/.config/afa/services.tsv (see examples/services.tsv.example)
#                                 A job in a Docker container (columns 6 and 7) counts as up only when it has stayed Running over a minute with its RestartCount
#                                 not climbing and no empty bind mount; otherwise it is removed and recreated, never `docker start`ed (30 Nov 2026).
#                               - a lane's scratch folder under /tmp/claude-<uid> that another user (root) owns is renamed aside (<name>.foreign-<time>; a rename
#                                 needs only the top folder, which we own, so no sudo) and Claude Code makes a fresh one; the record names it. When the top
#                                 folder /tmp/claude-<uid> itself is not ours the lane is not restarted and the record names the chown to run. 30 Nov 2026:
#                                 two lane folders came back root-owned after the 29 Nov boot; the root writer was not found (no container, script or boot
#                                 job of ours mounts or makes /tmp/claude-<uid>), so a root-owned folder is now handled instead of refused
#                             It adds one line to this machine's inbox (peer-inbox.md off NX-01, hub-inbox.md on NX-01) so /prep shows it.
#                             The record reaches the other machine only through the notes route, which here makes Gmail drafts and never
#                             sends, so it cannot run unattended; the other machine reads its peer's heartbeat instead (below).
#                             The peer's heartbeat is read only when ~/.config/afa/peers names a target for it (examples/peers.example).
#   Battery (Win32_Battery; a UPS shows up there): when one reports it is discharging, log it to state/ups.log, send each live lane
#   "write handoff.md now", and write a PAUSE file into each folder listed in ~/.config/afa/pause-dirs so graphics renders stop. When
#   power returns it removes only the PAUSE files it wrote. Shutting down is left to Windows' own low-battery setting. With no battery
#   on the machine this is silent, and it switches on by itself the first time a battery appears.
#
#   --dry-run (or FLEET_DRY=1): print what would happen; start, send and write nothing outside the record on stdout.
#   Two guards learned on 4 Nov 2026. (1) The full run's lock is a file nothing else can hold: the tmux server this script starts (and any
#   service it starts) inherited the lock's file descriptor and held it for six days, so every 15-minute run exited at once and no
#   record was written; children now start with the descriptor closed, and the lock file has a new name. (2) A heartbeat.gap left from an
#   outage a full run had already recorded is dropped, not reported again as the latest outage: the gap counts only when it is newer
#   than state/fleet-up.seen, the time of the last full run.
# Test hooks: POWERSHELL, TMUX_BIN, LANE_SH, FLEET_NOW (epoch seconds), FLEET_HANDOFF_HOURS, and HOME (everything lives under it).
set -u
dry=${FLEET_DRY:-0}; mode=full
for a in "$@"; do
  case "$a" in
    --dry-run) dry=1 ;;
    --heartbeat) mode=heartbeat ;;
    --battery) mode=battery ;;
    *) echo "usage: fleet-up.sh [--heartbeat|--battery] [--dry-run]" >&2; exit 2 ;;
  esac
done

CONF="$HOME/.config/afa"
STATE="$HOME/.claude/state"
LANES="$STATE/lanes"
POWERSHELL=${POWERSHELL:-powershell.exe}
TMUX_BIN=${TMUX_BIN:-tmux}
LANE_SH=${LANE_SH:-$HOME/.claude/scripts/lane.sh}
SESSION=lanes
SIZE_X=200; SIZE_Y=50   # the fixed size lane.sh gives a new session (lane.sh new_lane_session)
now=${FLEET_NOW:-$(date +%s)}
machine=$(tr -d ' \r\n' <"$CONF/machine" 2>/dev/null); machine=${machine:-unknown}
mkdir -p "$STATE" "$LANES"

pretty() { date -d "@$1" '+%a %-d %b %-I:%M %p'; }
clock() { date -d "@$1" '+%-I:%M:%S %p'; }
iso_epoch() { date -d "$1" +%s 2>/dev/null; }   # a local "2026-10-28T14:05:11" -> epoch
atomic_write() { local f=$1 t; t=$(mktemp "$f.XXXXXX") && cat >"$t" && mv -f "$t" "$f"; }
log_ups() { if [ "$dry" = 1 ]; then echo "ups: $1"; return 0; fi; printf '%s\t%s\n' "$(date -d "@$now" '+%F %T')" "$1" >>"$STATE/ups.log"; }

# Names of long jobs in services.tsv (they are managed there, never restarted as lanes).
service_names() { [ -r "$CONF/services.tsv" ] && awk -F'\t' '!/^#/ && NF>=1 && $1!=""{print $1}' "$CONF/services.tsv"; }
is_service() { service_names | grep -qxF -- "$1"; }

lane_windows() {  # the lanes' tmux windows that are lanes (have an index row) and are not long jobs
  "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null || return 0
  "$TMUX_BIN" list-windows -t "$SESSION" -F '#W' 2>/dev/null | while read -r w; do
    [ -n "$w" ] || continue
    is_service "$w" && continue
    [ -s "$LANES/index.tsv" ] && awk -F'\t' -v n="$w" '$2==n{f=1} END{exit !f}' "$LANES/index.tsv" && echo "$w"
  done
}

# ---- Windows queries (one PowerShell call each; empty when PowerShell is not reachable) ----
ps_run() { timeout -k 5 90 "$POWERSHELL" -NoProfile -NonInteractive -Command "$1" 2>/dev/null 8>&- 9>&- | tr -d '\r'; }

battery_line() {  # BATT=<status>|<charge percent>|<name>, or nothing when the machine has no battery
  ps_run '$b = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1; if ($b) { "BATT=$($b.BatteryStatus)|$($b.EstimatedChargeRemaining)|$($b.Name)" }' | grep '^BATT=' | head -1
}

battery_check() {
  local line status charge name
  line=$(battery_line)
  if [ -z "$line" ]; then rm -f "$STATE/battery.present"; return 0; fi
  if [ ! -e "$STATE/battery.present" ]; then log_ups "battery found: ${line#BATT=} (battery watch is now on)"; fi
  [ "$dry" = 1 ] || printf '%s\n' "$line" | atomic_write "$STATE/battery.present"
  IFS='|' read -r status charge name <<<"${line#BATT=}"
  if [ "$status" = 1 ]; then   # 1 = discharging: running on battery
    if [ ! -e "$STATE/battery.discharging" ]; then
      log_ups "discharging at ${charge:-?}% ($name): asking live lanes for a hand-off, pausing renders"
      [ "$dry" = 1 ] || printf '%s\n' "$now" >"$STATE/battery.discharging"
      local w
      for w in $(lane_windows); do
        if [ "$dry" = 1 ]; then echo "would send $w: write handoff.md now"
        else timeout -k 5 60 "$LANE_SH" --send "$w" "Power is on battery. Finish only the step in hand and write handoff.md now." >>"$STATE/fleet-up.log" 2>&1 8>&- 9>&- \
          && log_ups "sent hand-off request to $w" || log_ups "could not reach $w"; fi
      done
      if [ -r "$CONF/pause-dirs" ]; then
        local d
        while read -r d; do
          case "$d" in ''|'#'*) continue ;; esac
          d=${d/#\~/$HOME}
          [ -d "$d" ] || continue
          if [ "$dry" = 1 ]; then echo "would write $d/PAUSE"; continue; fi
          if [ ! -e "$d/PAUSE" ]; then
            printf 'paused by fleet-up.sh at %s: the machine is on battery\n' "$(pretty "$now")" >"$d/PAUSE" \
              && printf '%s\n' "$d/PAUSE" >>"$STATE/battery.discharging" && log_ups "paused renders in $d"
          fi
        done <"$CONF/pause-dirs"
      fi
    fi
  elif [ -e "$STATE/battery.discharging" ]; then
    log_ups "power is back (status $status, ${charge:-?}%): lifting the pauses this script wrote"
    if [ "$dry" != 1 ]; then
      tail -n +2 "$STATE/battery.discharging" | while read -r p; do [ -n "$p" ] && rm -f -- "$p"; done
      rm -f "$STATE/battery.discharging"
    fi
  fi
}

# Claude_Commandz issue 184 (25 Nov 2026): this script runs from a Windows task with no SSH_AUTH_SOCK, so it must find an unlocked agent itself: a socket in
# $SSH_AGENT_SCAN_DIR (default /tmp) matching ssh-*/agent.*, owned by this user, that answers ssh-add -l with a key; the first is exported. Same function as
# ssh_agent_ok in lane.sh. With none, the dead lanes are written to $STATE/fleet-up.pending and every later full run retries them (quietly, with no new record) until an agent is unlocked.
ssh_agent_ok() {
  command -v ssh-add >/dev/null 2>&1 || return 1
  if [ -n "${SSH_AUTH_SOCK:-}" ] && timeout -k 2 10 ssh-add -l >/dev/null 2>&1 8>&- 9>&-; then return 0; fi
  local s d
  for s in "${SSH_AGENT_SCAN_DIR:-/tmp}"/ssh-*/agent.*; do
    d=${s%/*}   # only a real, user-owned folder nobody else can write to, and a real socket in it (no symlink, nothing planted in /tmp)
    [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ] && [ -S "$s" ] && [ ! -L "$s" ] && [ -O "$s" ] || continue
    [ $(( 8#$(stat -c %a "$d" 2>/dev/null || echo 777) & 8#022 )) -eq 0 ] || continue
    if SSH_AUTH_SOCK="$s" timeout -k 2 10 ssh-add -l >/dev/null 2>&1 8>&- 9>&-; then export SSH_AUTH_SOCK="$s"; return 0; fi
  done
  return 1
}

inbox_add() {  # <text>: one line in this machine's inbox
  local line inbox
  line=$(printf -- '- [ ] %s | %s' "$(date -d "@$now" '+%F %H:%M')" "${1:0:400}")
  if [ "$machine" = NX-01 ]; then inbox="$STATE/hub-inbox.md"; else inbox="$STATE/peer-inbox.md"; fi
  if [ "$dry" = 1 ]; then echo "would add to $inbox: $line"; return 0; fi
  ( flock -w 30 7 && printf '%s\n' "$line" >>"$inbox" ) 7>>"$STATE/hub-inbox.lock"
}

# Issue 713 (26 Dec 2026): lanes parked for a later run stayed parked for over an hour after the key was unlocked, because the full run had stopped
# running. The every-minute heartbeat notes when it first saw parked lanes with an unlocked agent, and 20 minutes later writes one inbox line.
# state/fleet-up.unlocked: line 1 that time, line 2 "told" once the line is written. Removed when nothing is parked or no agent is unlocked.
parked_check() {
  local mark="$STATE/fleet-up.unlocked" have l t left="" since="" told=""
  if [ -s "$STATE/fleet-up.pending" ]; then
    have=" $(lane_windows | tr '\n' ' ')"
    while IFS=$'\t' read -r l t; do [ -n "$l" ] && [[ "$have" != *" $l "* ]] && left+="$l "; done <"$STATE/fleet-up.pending"
  fi
  if [ -z "$left" ] || ! ssh_agent_ok; then rm -f "$mark"; return 0; fi
  [ -r "$mark" ] && { read -r since; read -r told; } <"$mark"
  [[ "$since" =~ ^[0-9]+$ ]] || { since=$now; told=""; printf '%s\n' "$since" | atomic_write "$mark"; }
  [ -z "$told" ] && ((now - since >= 1200)) || return 0
  inbox_add "Fleet: lanes still not restarted $(( (now - since) / 60 )) minutes after an ssh key was unlocked on $machine: ${left% }. The restart run is not getting to them; check the AFA FleetUp task and ~/.claude/state/fleet-up.log"
  printf '%s\ntold\n' "$since" | atomic_write "$mark"
}

# ---- heartbeat (every minute) ----
if [ "$mode" = battery ]; then battery_check; exit 0; fi
if [ "$mode" = heartbeat ]; then
  if [ -r "$STATE/heartbeat" ]; then
    last=$(head -1 "$STATE/heartbeat")
    if [[ "$last" =~ ^[0-9]+$ ]] && ((now - last > 300)) && [ ! -e "$STATE/heartbeat.gap" ]; then
      cp "$STATE/heartbeat" "$STATE/heartbeat.gap"   # the stamp from before the gap; fleet-up.sh reads it at sign-in
    fi
  fi
  printf '%s\n%s\n' "$now" "$(date -d "@$now" -Is)" | atomic_write "$STATE/heartbeat"
  if "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null; then lane_windows | atomic_write "$LANES/live.tsv"; fi
  # Free the worktree locks lane.sh put on lanes that have no window any more (a running lane's worktree stays locked against `git worktree remove`).
  if compgen -G "$HOME/repos/*/.git/worktrees/*/locked" >/dev/null && [ -x "$LANE_SH" ]; then
    timeout -k 5 30 bash "$LANE_SH" --unlock-gone >/dev/null 2>&1 8>&- 9>&- || true
  fi
  [ -e "$STATE/battery.present" ] && battery_check
  parked_check
  exit 0
fi

# ---- full run ----
# fd 8 (this script's own lock) and fd 9 (openclaw_status_refresh.sh's lock, inherited from the 15-minute task) are closed (8>&- 9>&-) on everything
# started below: a child that keeps either holds that lock after this script exits. 4 Nov 2026: the tmux server started here kept fd 9, and
# from then on every refresh run found the lock taken and exited silently, so the hub digest was not rebuilt for 17 hours.
exec 8>"$STATE/fleet-up.run.lock"; flock -n 8 || exit 0
LOGF="$STATE/fleet-up.log"

hb_epoch=""; [ -r "$STATE/heartbeat" ] && hb_epoch=$(head -1 "$STATE/heartbeat")
gap_epoch=""; [ -r "$STATE/heartbeat.gap" ] && gap_epoch=$(head -1 "$STATE/heartbeat.gap")
seen_epoch=""; [ -r "$STATE/fleet-up.seen" ] && seen_epoch=$(head -1 "$STATE/fleet-up.seen")
if [[ "$gap_epoch" =~ ^[0-9]+$ ]] && [[ "$seen_epoch" =~ ^[0-9]+$ ]] && ((gap_epoch < seen_epoch)); then
  # This outage ended before the last full run, which already looked at it. Drop it.
  [ "$dry" = 1 ] || { rm -f "$STATE/heartbeat.gap"; printf '%s fleet-up: dropped a stale heartbeat.gap (%s, before the last run at %s)\n' "$(date -d "@$now" '+%F %T')" "$gap_epoch" "$seen_epoch" >>"$LOGF"; }
  gap_epoch=""
fi
down_epoch=""
if [[ "$gap_epoch" =~ ^[0-9]+$ ]]; then down_epoch=$gap_epoch
elif [[ "$hb_epoch" =~ ^[0-9]+$ ]] && ((now - hb_epoch > 300)); then down_epoch=$hb_epoch; fi
hours=24
[[ "$down_epoch" =~ ^[0-9]+$ ]] && hours=$(( (now - down_epoch) / 3600 + 2 ))

read -r -d '' PS_ALL <<'PSEOF'
$os = Get-CimInstance Win32_OperatingSystem
"BOOT=" + $os.LastBootUpTime.ToString("s")
$ex = Get-Process explorer -ErrorAction SilentlyContinue | Sort-Object StartTime | Select-Object -First 1
if ($ex) { "LOGON=" + $ex.StartTime.ToString("s") }
$since = (Get-Date).AddHours(-__HOURS__)
Get-WinEvent -FilterHashtable @{LogName="System"; Id=41,6008,1074; StartTime=$since} -ErrorAction SilentlyContinue | ForEach-Object {
  $e = $_
  if ($e.Id -eq 41) {
    $d = @{}; ([xml]$e.ToXml()).Event.EventData.Data | ForEach-Object { $d[$_.Name] = $_."#text" }
    "EVT=" + $e.TimeCreated.ToString("s") + "|41|stop code " + $d["BugcheckCode"] + ", power-button time " + $d["PowerButtonTimestamp"] + ", sleep in progress " + $d["SleepInProgress"]
  } elseif ($e.Id -eq 1074) {
    $p = $e.Properties
    "EVT=" + $e.TimeCreated.ToString("s") + "|1074|planned restart or shutdown by " + $p[6].Value + " with " + $p[0].Value + ": " + $p[4].Value + ", reason " + $p[2].Value + ", comment " + $p[5].Value
  } else {
    "EVT=" + $e.TimeCreated.ToString("s") + "|6008|" + (($e.Message -replace "\s+"," ").Trim())
  }
}
$b = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1
if ($b) { "BATT=" + $b.BatteryStatus + "|" + $b.EstimatedChargeRemaining + "|" + $b.Name }
PSEOF
win=$(ps_run "${PS_ALL//__HOURS__/$hours}")

boot_iso=$(printf '%s\n' "$win" | sed -n 's/^BOOT=//p' | head -1)
logon_iso=$(printf '%s\n' "$win" | sed -n 's/^LOGON=//p' | head -1)
# Only Windows' own answer is compared with the stored stamp. When Windows does not answer (the query timed out or the
# bridge was down), keep the stored stamp: the Linux start time (uptime -s) is a different clock and would read as a reboot.
# uptime -s is used only when nothing is stored yet, so the very first run still has a stamp to remember.
prev_boot=""; [ -r "$STATE/fleet-up.boot" ] && prev_boot=$(cat "$STATE/fleet-up.boot")
booted=0; [ -n "$prev_boot" ] && [ -n "$boot_iso" ] && [ "$prev_boot" != "$boot_iso" ] && booted=1
[ -n "$boot_iso" ] || boot_iso=$prev_boot
[ -n "$boot_iso" ] || boot_iso=$(uptime -s 2>/dev/null | tr ' ' 'T')
lanes_gone=0
if [ -s "$LANES/live.tsv" ] && ! "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null; then lanes_gone=1; fi

# A quiet heartbeat alone is not an outage. 30 Nov 2026: the tower was thrashing (load 48-58, 1.5 GB free), the one-minute task launches
# (MultipleInstances=IgnoreNew) came late or were skipped, the stamp aged past 300 s, and a recovery record called a machine that had
# been up since the evening before "down". When Windows has not rebooted, the lanes session is still there and this Linux machine
# started BEFORE the last stamp, nothing restarted: log it and go on. A restart, a changed Windows boot or a gone session still count.
vm_boot_epoch=${FLEET_BOOT_EPOCH:-$(awk '/^btime/{print $2}' /proc/stat 2>/dev/null)}
if [[ "$down_epoch" =~ ^[0-9]+$ ]] && [ "$booted" = 0 ] && [ "$lanes_gone" = 0 ] && [[ "$vm_boot_epoch" =~ ^[0-9]+$ ]] && ((vm_boot_epoch < down_epoch)); then
  if [ "$dry" != 1 ]; then
    rm -f "$STATE/heartbeat.gap"
    printf '%s fleet-up: heartbeat quiet %s s but the machine has been up since %s, no restart: not an outage\n' "$(date -d "@$now" '+%F %T')" "$((now - down_epoch))" "$(date -d "@$vm_boot_epoch" '+%F %T')" >>"$LOGF"
  fi
  down_epoch=""
fi

battery_check   # keeps battery.present current, and acts when a battery is discharging

# The other machine's heartbeat, only when ~/.config/afa/peers names a target for it.
peer_note=""
if [ -r "$CONF/peers" ]; then
  while read -r pname ptarget _; do
    case "$pname" in ''|'#'*) continue ;; esac
    [ "$pname" = "$machine" ] && continue
    pe=$(timeout -k 5 15 ssh -o BatchMode=yes -o ConnectTimeout=5 "$ptarget" 'head -1 .claude/state/heartbeat' 2>/dev/null 8>&- 9>&- | tr -d '\r')
    if [[ "$pe" =~ ^[0-9]+$ ]]; then
      if ((now - pe > 600)); then peer_state="silent since $(pretty "$pe")"; else peer_state="alive"; fi
    else peer_state="not reachable"; fi
    peer_note="$pname heartbeat: $peer_state"
    prevp=""; [ -r "$STATE/peer-heartbeat.state" ] && prevp=$(cat "$STATE/peer-heartbeat.state")
    if [ "$peer_state" != "$prevp" ] && { [ "$peer_state" != alive ] || [ -n "$prevp" ]; }; then
      peer_changed="$pname: $peer_state"
    fi
    [ "$dry" = 1 ] || printf '%s' "$peer_state" >"$STATE/peer-heartbeat.state"
  done <"$CONF/peers"
fi

incident=0
{ [ -n "$down_epoch" ] || [ "$booted" = 1 ] || [ "$lanes_gone" = 1 ]; } && incident=1
pending_file="$STATE/fleet-up.pending"

remember() {   # keep what the next run compares against
  [ "$dry" = 1 ] && return 0
  [ -n "$boot_iso" ] && printf '%s' "$boot_iso" >"$STATE/fleet-up.boot"
  printf '%s\n' "$now" >"$STATE/fleet-up.seen"   # the last full run; a heartbeat.gap older than this was already looked at
  if "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null; then lane_windows | atomic_write "$LANES/live.tsv"; fi
}

# Claude_Commandz issue 344 (30 Nov 2026): the 12:00 PM run was killed by its 150-second limit part way through the lane restarts, and because the record and
# the inbox line were written last, it left neither, and the lanes it had not reached (sound-gate) were never started. Now the record is written before the
# first restart and rewritten after every step, the lanes still to start are kept in fleet-up.pending as the run goes (so a kill of any kind leaves the
# list), and this marker file names the record of a run that has not finished. A marker found at the start of the next run means the earlier run was
# killed without a chance to speak: it gets its inbox line here, and the lanes in fleet-up.pending are retried below.
cut_marker="$STATE/fleet-up.running"
if [ -s "$cut_marker" ] && [ "$dry" != 1 ]; then
  cut_rec=$(head -1 "$cut_marker"); rm -f "$cut_marker"
  left=""; [ -s "$pending_file" ] && left=" Lanes it had not reached: $(cut -f1 "$pending_file" | tr '\n' ' ')"
  if [ -f "$cut_rec" ] && grep -q '^- Run state: in progress' "$cut_rec"; then
    printf '%s\n' "- Run state: cut short (the run ended without finishing, found by the next run at $(pretty "$now"))" >>"$cut_rec"
  fi
  inbox_add "Recovery on $machine: an earlier recovery run was cut short before it finished.${left} They are retried now | record: $cut_rec"
fi

# Lanes an earlier run could not restart for want of an unlocked agent (issue 184): retry them on this run, but stay silent (no record, no
# inbox line) while there is still no agent, so a locked key does not write a record every run.
# The pending file has one line a lane: <name><TAB><epoch the machine went down when the lane was parked>. Each lane keeps its own stop, so a hand-off
# is judged against the outage it belongs to and never against a later one.
pending_prune() {   # drop parked lanes that already have a window (started by hand); remove the file when none are left
  [ -s "$pending_file" ] || return 0
  local have l t keep=""
  have=" $(lane_windows | tr '\n' ' ')"
  while IFS=$'\t' read -r l t; do [ -n "$l" ] && [[ "$have" != *" $l "* ]] && keep+="$l"$'\t'"$t"$'\n'; done <"$pending_file"
  if [ -n "$keep" ]; then printf '%s' "$keep" >"$pending_file"; else rm -f "$pending_file"; fi
}
pure_retry=0   # this run exists only to retry parked lanes: no boot, no stale heartbeat, no missing session
if [ "$incident" = 0 ] && [ "$dry" != 1 ]; then pending_prune; fi
if [ "$incident" = 0 ] && [ -s "$pending_file" ] && [ "$dry" != 1 ]; then
  if ssh_agent_ok; then incident=1; pure_retry=1
  else
    remember
    if [ -n "${peer_changed:-}" ]; then inbox_add "Fleet: $peer_changed (read over the home network by fleet-up.sh)"; fi
    exit 0
  fi
fi
declare -A pstop=()   # lane name -> the stop epoch it was parked with
if [ -s "$pending_file" ]; then
  while IFS=$'\t' read -r l t; do [ -n "$l" ] && [[ "$t" =~ ^[0-9]+$ ]] && pstop[$l]=$t; done <"$pending_file"
fi

# A service that runs in a Docker container may name it (column 6). "Up" is then not enough: Docker's restart policy can start a container at
# boot before Docker Desktop has mounted the host folders, and the container crash-loops on an empty bind mount while `docker inspect` still says
# Running (stream-push-run, 29 Nov 2026: 144 restarts, called "already running"). A container counts as up only when it has been Running for over a
# minute, its RestartCount has not climbed since the last run (state/fleet-up.restartcounts), and no bind mount is empty inside it while the host
# folder has files. container_health prints "ok", "absent" (no such container), "down" (not Running), "noanswer" (docker did not answer within its
# limit: nothing is removed or started on a guess) or "bad: <why>".
CONTAINER_MIN_UP=${FLEET_CONTAINER_MIN_UP:-60}
restartcounts="$STATE/fleet-up.restartcounts"
saved_restarts() { awk -F'\t' -v n="$1" '$1==n{print $2}' "$restartcounts" 2>/dev/null | tail -1; }
save_restarts() {  # <name> <count>: keep one line a container
  [ "$dry" = 1 ] && return 0
  { grep -v "^$1"$'\t' "$restartcounts" 2>/dev/null; printf '%s\t%s\n' "$1" "$2"; } | atomic_write "$restartcounts"
}
container_health() {  # <container>
  local c=$1 info running started count was se up mounts src dst first
  info=$(timeout -k 5 20 docker inspect -f '{{.State.Running}}|{{.State.StartedAt}}|{{.RestartCount}}' "$c" 2>/dev/null 8>&- 9>&-)
  case $? in 0) ;; 124|137) echo "noanswer"; return ;; *) echo absent; return ;; esac
  IFS='|' read -r running started count <<<"$info"
  count=${count:-0}; was=$(saved_restarts "$c"); save_restarts "$c" "$count"
  [ "$running" = true ] || { echo down; return; }
  se=$(iso_epoch "$started"); [ -n "$se" ] || se=$now
  up=$((now - se))
  if [ "$up" -le "$CONTAINER_MIN_UP" ]; then echo "bad: up only ${up}s (needs over ${CONTAINER_MIN_UP}s), restart count $count"; return; fi
  if [ -n "$was" ] && [ "$count" -gt "$was" ] 2>/dev/null; then echo "bad: restart count climbed from $was to $count since the last run"; return; fi
  mounts=$(timeout -k 5 20 docker inspect -f '{{range .Mounts}}{{if eq .Type "bind"}}{{.Source}}|{{.Destination}}{{"\n"}}{{end}}{{end}}' "$c" 2>/dev/null 8>&- 9>&-)
  case $? in 124|137) echo "noanswer"; return ;; esac
  while IFS='|' read -r src dst; do
    [ -n "$src" ] && [ -d "$src" ] && [ -n "$(ls -A "$src" 2>/dev/null | head -1)" ] || continue
    first=$(timeout -k 5 20 docker exec "$c" ls -A "$dst" 2>/dev/null 8>&- 9>&-)
    case $? in 124|137) echo "noanswer"; return ;; esac
    if [ -z "$first" ]; then echo "bad: bind mount $src is empty inside the container at $dst (the host folder has files)"; return; fi
  done <<<"$mounts"
  echo ok
}

SERVICE_CHECK_LIMIT=${FLEET_SERVICE_CHECK_LIMIT:-60}
SERVICE_LIMIT=${FLEET_SERVICE_LIMIT:-300}
# The commands are passed in AFA_CMD, not on the command line: a check that looks for a process with pgrep -f must not find the limit around it.
check_services() {  # plain_only=1: only jobs that name no container (column 6)
  if [ -r "$CONF/services.tsv" ]; then   # name, enabled (1 or 0), working folder, check command, start command, [container name or -], [recreate command]
    while IFS=$'\t' read -r sname senabled sdir scheck sstart scont srecreate; do
      case "$sname" in ''|'#'*) continue ;; esac
      if [ "${plain_only:-0}" = 1 ] && [ -n "${scont:-}" ] && [ "$scont" != - ]; then continue; fi
      sdir=${sdir/#\~/$HOME}
      chealth=""
      if [ -n "${scont:-}" ] && [ "$scont" != - ]; then chealth=$(container_health "$scont"); fi
      if [ "$chealth" = noanswer ]; then note_back "service $sname: docker did not answer about container $scont; left alone this run"; continue; fi
      if [ -n "$scheck" ] && (cd "$sdir" 2>/dev/null && AFA_CMD="$scheck" timeout -k 5 "$SERVICE_CHECK_LIMIT" bash -c 'eval "$AFA_CMD"' >/dev/null 2>&1 8>&- 9>&-); then
        case "$chealth" in
          bad:*) ;;   # the check passed but the container is crash-looping or has an empty mount: treat it as down
          *) note_back "service $sname: already running"; continue ;;
        esac
      fi
      if [ "$senabled" != 1 ]; then note_back "service $sname: down, left alone (disabled in services.tsv; it waits for Jonathan's word)"; continue; fi
      case "$chealth" in bad:*) note_back "service $sname: container $scont is not really up (${chealth#bad: })" ;; esac
      if [ -n "$chealth" ] && [ "$chealth" != ok ]; then
        # A container never comes back with `docker start`: that reuses the bind mounts it was created with, empty ones included. Recreate it.
        if [ -z "${srecreate:-}" ] || [ "$srecreate" = - ]; then
          note_back "service $sname: container $scont is ${chealth%%:*} and services.tsv has no recreate command (column 7); left alone, because docker start would reuse its mounts"; continue
        fi
        if [ "$dry" = 1 ]; then echo "would remove container $scont and recreate service $sname in $sdir: $srecreate"; continue; fi
        [ "$chealth" = absent ] || timeout -k 5 60 docker rm -f "$scont" >>"$LOGF" 2>&1 8>&- 9>&-
        save_restarts "$scont" 0
        if (cd "$sdir" 2>&1 && AFA_CMD="$srecreate" timeout -k 10 "$SERVICE_LIMIT" bash -c 'eval "$AFA_CMD"') >>"$LOGF" 2>&1 8>&- 9>&-; then note_back "service $sname: container $scont recreated"; else note_back "service $sname: recreate command failed (see fleet-up.log)"; fi
        continue
      fi
      if [ "$dry" = 1 ]; then echo "would start service $sname in $sdir: $sstart"; continue; fi
      if (cd "$sdir" 2>&1 && AFA_CMD="$sstart" timeout -k 10 "$SERVICE_LIMIT" bash -c 'eval "$AFA_CMD"') >>"$LOGF" 2>&1 8>&- 9>&-; then note_back "service $sname started"; else note_back "service $sname: start command failed (see fleet-up.log)"; fi
    done <"$CONF/services.tsv"
  fi
}

# A long job can die with the machine still up, or in a restart this script does not call an outage (27 Dec 2026: Linux was restarted on
# purpose, the lanes were brought back by hand-run code, and the co-op's test runner loop stayed dead). So every full run with nothing else
# to do checks the plain jobs too. Jobs that name a container are left to the recovery run: it may remove a container, which is not for a
# quiet machine. It speaks only when it did something or could not, and repeats no inbox line.
quiet_jobs() {
  local said="" was=""
  note_back() {
    case "$1" in *': already running'|*'disabled in services.tsv'*) return 0 ;; esac
    said+="$1; "
    printf '%s fleet-up: %s\n' "$(date -d "@$now" '+%F %T')" "$1" >>"$LOGF"
  }
  plain_only=1 check_services
  [ "$dry" = 1 ] && return 0
  [ -r "$STATE/fleet-up.jobs" ] && was=$(cat "$STATE/fleet-up.jobs")
  if [ -n "$said" ] && [ "$said" != "$was" ]; then inbox_add "Fleet: long jobs on $machine: ${said%; }"; fi
  printf '%s' "$said" >"$STATE/fleet-up.jobs"
}

if [ "$incident" = 0 ]; then
  remember
  quiet_jobs
  if [ -n "${peer_changed:-}" ]; then inbox_add "Fleet: $peer_changed (read over the home network by fleet-up.sh)"; fi
  exit 0
fi

# ---- something went down: bring it back and write the record ----
rec_dir="$STATE/recovery"
if [ "$dry" = 1 ]; then rec_dir=$(mktemp -d); trap 'rm -rf "$rec_dir"' EXIT; else mkdir -p "$rec_dir"; fi
rec="$rec_dir/$(date -d "@$now" '+%F-%H%M').md"
[ -e "$rec" ] && rec="$rec_dir/$(date -d "@$now" '+%F-%H%M%S').md"
back=()   # "time | what" lines, in the order they happened
skipped=()   # lanes this run chose not to restart, each with its reason (they also get an inbox line)
rec_live=0   # 1 once the record is on disk and is rewritten after every step
run_state="in progress"
note_back() { back+=("$(clock "${FLEET_NOW:-$(date +%s)}") | $1"); [ "$rec_live" = 1 ] && write_record; return 0; }
skip_back() { skipped+=("$1"); note_back "$1"; }

why=""
while IFS= read -r l; do
  case "$l" in EVT=*) ev=${l#EVT=}; et=${ev%%|*}; rest=${ev#*|}; eid=${rest%%|*}; etx=${rest#*|}
    ee=$(iso_epoch "$et"); [ -n "$ee" ] && et=$(pretty "$ee")
    why+="- Windows event $eid at $et: $etx"$'\n' ;;
  esac
done <<<"$win"
[ -n "$why" ] || why=$'- No Windows stop event (41, 6008, 1074) in the look-back window; the cause is unknown (Windows may not have been reachable from here).\n'
battery_txt=$(printf '%s\n' "$win" | sed -n 's/^BATT=//p' | head -1)

record_body() {  # the whole record as it stands now, on stdout
  echo "# Recovery on $machine, $(pretty "$now")"
  echo
  if [ -n "$down_epoch" ]; then echo "- Went down: last heartbeat $(pretty "$down_epoch")."
  elif [ "$pure_retry" = 1 ]; then echo "- Retry: lanes parked on an earlier run (for want of an unlocked ssh agent, or because that run was cut short) were retried on this run; nothing new went down."
  else echo "- Went down: the heartbeat was not stale; a boot or a missing lanes session was found instead."; fi
  if [ -n "$boot_iso" ]; then be=$(iso_epoch "$boot_iso"); echo "- Windows started: $( [ -n "$be" ] && pretty "$be" || echo "$boot_iso" )."; fi
  if [ -n "$logon_iso" ]; then le=$(iso_epoch "$logon_iso"); echo "- Signed in (desktop shell started): $( [ -n "$le" ] && pretty "$le" || echo "$logon_iso" )."
  else echo "- Signed in: no signed-in desktop was found yet."; fi
  if [ -n "$battery_txt" ]; then IFS='|' read -r bs bc bn <<<"$battery_txt"; echo "- Battery or UPS: $bn, status $bs, ${bc:-?}% charge (status 1 = discharging, 2 = on mains)."
  else echo "- Battery or UPS: none reported by Windows."; fi
  [ -n "$peer_note" ] && echo "- $peer_note."
  echo
  echo "## Why (Windows events)"
  printf '%b' "$why"
  echo
  echo "## Brought back"
  if [ "${#back[@]}" -eq 0 ]; then echo "- Nothing needed bringing back."; else for b in "${back[@]}"; do echo "- $b"; done; fi
  echo
  echo "- Run state: $run_state"
}
write_record() {  # rewrite the record file whole and atomically, so a kill at any moment leaves a readable one
  record_body >"$rec.tmp" && mv -f "$rec.tmp" "$rec"
}

# When the machine stopped: the last heartbeat; failing that, when Windows started; failing that, now.
stop_epoch=$down_epoch
if ! [[ "$stop_epoch" =~ ^[0-9]+$ ]]; then stop_epoch=$(iso_epoch "$boot_iso" 2>/dev/null); fi
[[ "$stop_epoch" =~ ^[0-9]+$ ]] || stop_epoch=$now
fresh_secs=$(( ${FLEET_HANDOFF_HOURS:-3} * 3600 ))
mtime() { stat -c %Y -- "$1" 2>/dev/null; }

scratch_not_ours() {  # <lane folder> <hand-off folder>: print the first scratch path under /tmp/claude-<uid> that another user owns, else nothing
  # Claude names a lane's scratch folder after its working folder with "/", "." and "_" turned into "-". Check the top folder and both candidates,
  # two levels deep. FLEET_TMP and FLEET_OWNER_UID are test hooks.
  local root="${FLEET_TMP:-/tmp}/claude-$(id -u)" uid=${FLEET_OWNER_UID:-$(id -u)} d m hit
  [ -d "$root" ] || return 0
  hit=$(find "$root" -maxdepth 0 ! -uid "${FLEET_TOP_UID:-$uid}" -print -quit 2>/dev/null)
  for d in "$1" "$2"; do
    [ -n "$hit" ] && break
    m="$root/$(printf '%s' "$d" | tr '/._' '---')"
    [ -d "$m" ] && hit=$(find "$m" -maxdepth 2 ! -uid "$uid" -print -quit 2>/dev/null)
  done
  printf '%s' "$hit"
}

scratch_move_aside() {  # <path found by scratch_not_ours>: rename the lane folder holding it aside and print where it went; print nothing when it cannot be done
  # Only a folder one level under /tmp/claude-<uid> moves, and only while that top folder is ours (renaming needs write on the top folder, nothing more).
  # FLEET_TMP, FLEET_OWNER_UID (every folder below the top is foreign) and FLEET_TOP_UID (who owns the top) are test hooks.
  local root="${FLEET_TMP:-/tmp}/claude-$(id -u)" top_uid=${FLEET_TOP_UID:-$(id -u)} rel m dest
  case "$1" in "$root"/*) ;; *) return 0 ;; esac
  [ -z "$(find "$root" -maxdepth 0 ! -uid "$top_uid" -print 2>/dev/null)" ] || return 0
  rel=${1#"$root"/}; m="$root/${rel%%/*}"
  dest="$m.foreign-$(date +%s)"
  [ "$dry" = 1 ] && { printf '%s' "$dest"; return 0; }
  mv -T -- "$m" "$dest" 2>/dev/null && printf '%s' "$dest"
  return 0
}

restart_lane() {  # <name>: start it fresh from its hand-off, when the hand-off is fresh
  local name=$1 row dir model billing eff conn recyc rep ent pmcp adirs hand args ad hm rm_
  row=$(awk -F'\t' -v n="$name" '$2==n{r=$0} END{if(r)print r}' "$LANES/index.tsv" 2>/dev/null)
  [ -n "$row" ] || { skip_back "lane $name: not restarted, no index row"; return; }
  IFS=$'\t' read -r _ _ dir model billing _ rep _ _ eff conn recyc ent pmcp adirs <<<"$row"
  # The hand-off folder is dated (<YYYY-MM-DD>-<name>): it is the folder of the report.md named in column 7 (lane.sh --restart finds it the same way).
  if [ -n "${rep:-}" ] && [ "$rep" != - ]; then hand=$(dirname "$rep"); else hand="$LANES/$name"; fi
  [ -s "$hand/handoff.md" ] || { skip_back "lane $name: not restarted, no handoff.md in $hand"; return; }
  hm=$(mtime "$hand/handoff.md"); hm=${hm:-0}
  rm_=$(mtime "$hand/report.md"); rm_=${rm_:-0}
  # a lane parked for want of an ssh agent is judged against the stop it was parked with (an overnight outage is over 3 hours); every other lane against this run's
  if ((hm < ${pstop[$name]:-$stop_epoch} - fresh_secs)); then
    skip_back "lane $name: not restarted: handoff from $(pretty "$hm"); the hub decides"; return
  fi
  if ((rm_ > hm + 600)); then
    skip_back "lane $name: not restarted: handoff from $(pretty "$hm"), but report.md moved on at $(pretty "$rm_"); the hub decides"; return
  fi
  case "$billing" in console|subscription) ;; *) skip_back "lane $name: not restarted, it ran on engine $billing (start it by hand)"; return ;; esac
  [ -d "$dir" ] || { skip_back "lane $name: not restarted, folder $dir is gone"; return; }
  # Claude Code keeps a scratch folder a lane under /tmp/claude-<uid>. After the 29 Nov 2026 boot two of them were owned by root (the cause was
  # not found), and a lane over a root-owned folder cannot write there and stops at its first tool call. Refuse, and say what to run.
  local bad; bad=$(scratch_not_ours "$dir" "$hand")
  local aside tries=0
  while [ -n "$bad" ] && [ "$dry" != 1 ] && ((tries++ < 3)); do   # the folder of the lane's own dir and the one of its hand-off dir can both be foreign
    aside=$(scratch_move_aside "$bad"); [ -n "$aside" ] || break
    note_back "lane $name: its scratch folder was owned by another user ($bad); moved to $aside, Claude Code makes a fresh one"
    bad=$(scratch_not_ours "$dir" "$hand")
  done
  if [ -n "$bad" ]; then
    skip_back "lane $name: not restarted, $bad is not owned by $(id -un) (Claude Code could not write its scratch files there). Fix, then the next run restarts it: sudo chown -R $(id -un):$(id -gn) $bad"; return
  fi
  local note; note=$(mktemp "$rec_dir/.restart-note.XXXXXX")
  printf 'The machine restarted at %s after a power or Windows stop. Read your hand-off and carry on from the next step it names.\n' "$(pretty "$now")" >"$note"
  args=(--restart --claude-because "restart after the machine went down; same engine as before")
  [ -n "${eff:-}" ] && [ "$eff" != - ] && args+=(--effort "$eff")
  [ "${conn:-}" = off ] && args+=(--no-connectors) || args+=(--connectors)
  [ -n "${ent:-}" ] && [ "$ent" != - ] && args+=(--allow-high-tier "$ent")
  [ -n "${pmcp:-}" ] && [ "$pmcp" != - ] && args+=(--project-mcp "$pmcp")
  if [ -n "${adirs:-}" ] && [ "$adirs" != - ]; then   # extra folders the lane started with (lane.sh --add-dir, index column 15)
    local -a adl=(); IFS=: read -ra adl <<<"$adirs"
    for ad in "${adl[@]}"; do [ -d "$ad" ] && args+=(--add-dir "$ad"); done
  fi
  if [ "$dry" = 1 ]; then echo "would run: $LANE_SH ${args[*]} $name $dir $model $note"; rm -f "$note"; return; fi
  if timeout --foreground -k 10 "$LANE_LIMIT" "$LANE_SH" "${args[@]}" "$name" "$dir" "$model" "$note" >"$note.out" 2>&1 8>&- 9>&-; then
    note_back "lane $name restarted fresh from its hand-off (model $model)"
    [ -e "$slow_file" ] && { grep -vxF -- "$name" "$slow_file" >"$slow_file.tmp"; mv -f "$slow_file.tmp" "$slow_file"; }
  else
    case $? in
      124|137)
        if grep -qxF -- "$name" "$slow_file" 2>/dev/null; then
          skip_back "lane $name: not restarted, lane.sh did not finish within $LANE_LIMIT s twice and was stopped; start it by hand"
        else
          printf '%s\n' "$name" >>"$slow_file"; again+=("$name")
          skip_back "lane $name: not restarted, lane.sh did not finish within $LANE_LIMIT s and was stopped; one more try on the next run"
        fi ;;
      *) skip_back "lane $name: lane.sh refused: $(tail -1 "$note.out" | cut -c1-160)" ;;
    esac
  fi
  cat "$note.out" >>"$LOGF"
  rm -f "$note" "$note.out"
}

dead=(); parked=0
if [ -s "$LANES/live.tsv" ]; then
  have=" $(lane_windows | tr '\n' ' ')"
  while read -r l; do [ -n "$l" ] && [[ "$have" != *" $l "* ]] && dead+=("$l"); done <"$LANES/live.tsv"
fi
if [ -s "$pending_file" ] && [ "$dry" != 1 ]; then   # earlier skipped lanes that are still not in a window
  have=" $(lane_windows | tr '\n' ' ')"
  while IFS=$'\t' read -r l _; do [ -n "$l" ] && [[ "$have" != *" $l "* ]] && [[ " ${dead[*]:-} " != *" $l "* ]] && dead+=("$l"); done <"$pending_file"
fi
# fleet-up.pending is not deleted here: a kill before the loop rewrites it would lose lanes parked earlier that are not in live.tsv (review of issue 344).
if [ "${#dead[@]}" -gt 0 ] && [ "$dry" != 1 ] && ! ssh_agent_ok; then
  for l in "${dead[@]}"; do printf '%s\t%s\n' "$l" "${pstop[$l]:-$stop_epoch}"; done >"$pending_file"
  parked=${#dead[@]}
  note_back "STEP FOR JONATHAN: no unlocked ssh agent on this machine (ssh-add -l exits non-zero in every agent socket). ${#dead[@]} dead lane(s) (${dead[*]}) were NOT restarted, because each new window would stop at the key's passphrase prompt. Open a terminal and run: ssh-add. The next run restarts them."
  dead=()
fi
if [ "$dry" != 1 ] && [ "$parked" = 0 ] && [ "${#dead[@]}" -eq 0 ]; then rm -f "$pending_file"; fi   # nothing to start and nothing parked: the old list is stale

# The record is on disk before the first restart (issue 344), and the list of lanes still to start is kept in fleet-up.pending while the loop runs, so a run
# that is killed at any point (the 150-second limit in openclaw_status_refresh.sh, a Windows task stop, a reboot) leaves a readable record, a marker the next
# run turns into an inbox line, and every lane it never reached for the next run to start. A SIGTERM or SIGINT is answered at once with the inbox line.
budget=${FLEET_BUDGET:-150}   # seconds this run spends before it stops starting lanes and leaves the rest for the next run
if [ "$dry" != 1 ]; then
  printf '%s\n' "$rec" >"$cut_marker"   # the marker first: a kill between the two still leaves the next run something to report
  rec_live=1; write_record
  cut_short() {
    trap - TERM INT HUP
    run_state="cut short (this run was stopped before it finished; lanes it had not reached are kept in fleet-up.pending for the next run)"
    note_back "this run was stopped by a signal (its time limit) before it finished"
    local sk=""; [ "${#skipped[@]}" -gt 0 ] && sk=" Lanes left alone: $(printf '%s; ' "${skipped[@]}")"
    inbox_add "Recovery on $machine: the recovery run was stopped before it finished, ${#back[@]} thing(s) done so far; lanes it had not reached are retried on the next run.${sk} | record: $rec"
    rm -f "$cut_marker"
    exit 143
  }
  trap cut_short TERM INT HUP
fi
# One lane start has its own limit, below the run's budget, so a start that hangs cannot keep the lanes behind it waiting run after run.
LANE_LIMIT=${FLEET_LANE_LIMIT:-120}
again=()                              # lanes whose start timed out once: kept for one more run
slow_file="$STATE/fleet-up.slow"      # their names, so the second timeout gives up
pend_write() {  # <lane>...: the lanes still to start (the file is gone when none are left)
  [ "$dry" = 1 ] && return 0
  set -- "$@" ${again[@]+"${again[@]}"}
  if [ "$#" -eq 0 ]; then rm -f "$pending_file"; return 0; fi
  local x; for x in "$@"; do printf '%s\t%s\n' "$x" "${pstop[$x]:-$stop_epoch}"; done | atomic_write "$pending_file"
}
if [ "${#dead[@]}" -gt 0 ]; then
  loop_start=$SECONDS   # the budget counts from the first lane, not from the script's start (a hung Windows call before it must not use it up), and the first lane always starts
  for ((i = 0; i < ${#dead[@]}; i++)); do
    l=${dead[$i]}; [ -n "$l" ] || continue
    rest=("${dead[@]:i}")
    if ((i > 0 && SECONDS - loop_start >= budget)); then
      note_back "time budget of ${budget} s used up: ${#rest[@]} lane(s) not started yet (${rest[*]}); they are kept for the next run"
      pend_write "${rest[@]}"
      break
    fi
    pend_write "${rest[@]}"
    restart_lane "$l"
    rest=("${dead[@]:i+1}")
    pend_write ${rest[@]+"${rest[@]}"}
  done
fi

if "$TMUX_BIN" has-session -t "$SESSION" 2>/dev/null; then
  note_back "tmux session $SESSION is up ($(( ${#dead[@]} + parked )) dead lane(s) found$([ "$parked" -gt 0 ] && echo ", $parked parked for want of an ssh agent"))"
elif [ "$dry" = 1 ]; then echo "would create tmux session $SESSION at ${SIZE_X}x${SIZE_Y}"
else
  envopt=(); ssh_agent_ok && envopt=(-e "SSH_AUTH_SOCK=$SSH_AUTH_SOCK")
  "$TMUX_BIN" new-session -d -x "$SIZE_X" -y "$SIZE_Y" -s "$SESSION" -n fleet -c "$HOME" ${envopt[@]+"${envopt[@]}"} 8>&- 9>&- \
    && "$TMUX_BIN" set-option -t "$SESSION" window-size manual \
    && "$TMUX_BIN" set-option -t "$SESSION" default-size "${SIZE_X}x${SIZE_Y}" \
    && note_back "tmux session $SESSION created at ${SIZE_X}x${SIZE_Y}, window-size manual" \
    || note_back "tmux session $SESSION could not be created"
fi

check_services

# ---- the record ----
# The record was written before the first restart and again after every step (write_record); this is its last rewrite.
if [ "$dry" = 1 ]; then run_state=finished; record_body; exit 0; fi
run_state=finished
if [ -s "$pending_file" ]; then run_state="finished for now (lanes still to start are kept for the next run: $(cut -f1 "$pending_file" | tr '\n' ' '))"; fi
write_record
rm -f "$STATE/heartbeat.gap"
remember
if [ -n "$down_epoch" ]; then down_txt="down since $(pretty "$down_epoch")"; elif [ "$pure_retry" = 1 ]; then down_txt="retry of lanes an earlier run had not restarted (no ssh agent then, its time budget or a stop)"; else down_txt="restart found"; fi
held=""; [ -s "$pending_file" ] && held=". Kept for the next run: $(cut -f1 "$pending_file" | tr '\n' ' ')"
inbox_add "Recovery on $machine: $down_txt, ${#back[@]} thing(s) checked or brought back${held} | record: $rec"
if [ "${#skipped[@]}" -gt 0 ]; then   # every lane left alone gets its reason in the inbox too, not only in the record (issue 344)
  sk=$(printf '%s; ' "${skipped[@]}")
  inbox_add "Fleet: ${#skipped[@]} lane(s) NOT restarted after the stop on $machine: ${sk%; } | record: $rec"
fi
trap - TERM INT HUP; rm -f "$cut_marker"   # last: a kill anywhere above still leaves the marker for the next run
exit 0
