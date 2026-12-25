#!/usr/bin/env bash
# runner_restart.sh: bring the Harmonic Egg CI runner back when it is down, and nothing else. Use when: the \AFA\RunnerRestart task on the tower runs it, or a person proves a start by hand.
# (23 Dec 2026, workspace#310: Jonathan, NX-01 hub terminal, 1:20 PM: "Yes, recreate the tower's restart task before Saturday." The yes covers the runner only.)
#
# What it never does: re-register a runner (that needs a registration token and is beyond the yes), touch Forgejo, Docker images or any co-op job,
# cancel, rerun or requeue a CI run, or kill anything by text (only the exact listener PID whose working directory is the runner folder).
# The old restart rode \AFA\TowerKeeper (openclaw_status_refresh.sh -> he_runner_watch.sh), which does far more and is paused on purpose; this is the small one.
#
#   runner_restart.sh              start the runner if its listener is down; a live listener is left alone (exit 0). This is what the task runs.
#   runner_restart.sh --restart    the proof step: stop a live, idle listener and start it again. Refuses (exit 4) while a Harmonic Egg run is in
#                                  progress or queued, while the runner is busy, or when GitHub cannot be asked. Never run by the task.
#   runner_restart.sh --check      print "up" or "down"; change nothing (exit 1 when down)
#
# RUNNER_DIR and REPO override the folder and repo (tests). Exit: 0 up, 1 down/failed to start, 3 registration deleted (needs a person), 4 refused.
set -u
dir=${RUNNER_DIR:-$HOME/actions-runner-harmonic-egg}
repo=${REPO:-TortoiseWolfe/harmonic-egg}
state=${STATE_DIR:-$HOME/.claude/state/he-runner}
mkdir -p "$state"
log() { echo "$(date -u +%FT%TZ) runner_restart: $*" >> "$state/restart.log"; }
mode=${1:-start}

listener_pids() {  # PIDs of Runner.Listener whose working directory is the runner folder (several runners share the process name)
  local p
  for p in $(pgrep -x Runner.Listener); do
    [ "$(readlink "/proc/$p/cwd" 2>/dev/null)" = "$dir" ] && echo "$p"
  done
}
listener_up() { [ -n "$(listener_pids)" ]; }

start_runner() {
  [ -d "$dir" ] || { log "no runner folder $dir"; return 1; }
  cd "$dir" || return 1
  if tail -5 runner-stdout.log 2>/dev/null | grep -q "registration has been deleted"; then
    log "registration deleted by GitHub; not re-registering (needs a person)"; return 3
  fi
  icu="$dir/icu/root/usr/lib/x86_64-linux-gnu"
  if [ -d "$icu" ]; then export LD_LIBRARY_PATH="$icu"; else unset LD_LIBRARY_PATH; fi
  log "starting the runner in $dir"
  # 9>&- : the runner must not inherit the lock descriptor.
  setsid nohup ./run.sh >> runner-stdout.log 2>&1 < /dev/null 9>&- &
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do sleep 3; listener_up && { log "runner up"; return 0; }; done
  log "runner failed to start"; return 1
}

case $mode in
  --check) if listener_up; then echo up; exit 0; else echo down; exit 1; fi ;;
  --restart)
    for s in in_progress queued; do
      n=$(timeout 40 gh run list -R "$repo" --status "$s" --json databaseId --jq length 2>/dev/null) || n=
      if [ "$n" != 0 ]; then log "refused: $repo runs $s = '${n:-unknown}'"; echo "refused: $repo runs $s = ${n:-unknown}" >&2; exit 4; fi
    done
    busy=$(timeout 40 gh api "repos/$repo/actions/runners" --jq '[.runners[]|select(.name|test("wsl2$"))|.busy]|map(select(.==true))|length' 2>/dev/null) || busy=
    if [ "$busy" != 0 ]; then log "refused: runner busy = '${busy:-unknown}'"; echo "refused: runner busy = ${busy:-unknown}" >&2; exit 4; fi
    for p in $(listener_pids); do log "stopping listener pid $p"; kill -TERM "$p"; done
    for i in 1 2 3 4 5 6 7 8 9 10; do listener_up || break; sleep 2; done
    listener_up && { log "listener did not stop"; echo "listener did not stop" >&2; exit 1; }
    start_runner; exit $? ;;
  start|"")
    listener_up && exit 0
    start_runner; exit $? ;;
  *) sed -n 2,17p "$0"; exit 2 ;;
esac
