#!/usr/bin/env bash
# lane_pause.sh: pause and continue a lane's claude process so it is never left stopped at the terminal.
#
#   lane_pause.sh pause <lane>...      stop each lane's claude (SIGSTOP, its exact PID) and write a record the stuck watcher reads
#   lane_pause.sh continue <lane>...   start it again AND bring it back to the foreground of its window; checks claude is running and owns the
#                                      terminal again, and prints one line per lane. Exit 1 if any lane is still stopped or in the background.
#   lane_pause.sh status [<lane>...]   one line per lane: running, paused (since when) or STOPPED-AT-TERMINAL
#
# Why (23 Dec 2026): the hub paused 15 lanes with a bare `kill -STOP <pid>` (Tue 7:07 AM) and resumed 7 with a bare `kill -CONT <pid>` (Wed 2:11 PM).
# claude runs as a job of the window's shell. When it stops, the shell takes the terminal back and shows "Stopped"; a plain CONT then
# restarts claude as a BACKGROUND job, it reads the terminal, the terminal stops it again ("Stopped (tty input)") and the lane sits at a
# shell prompt for hours. The only way back is `fg` in that shell. continue does that: it types fg into the window (the shell is the one
# reading it), then checks. A lane that someone already CONTinued the old way (state T, shell in front) is fixed by the same command.
#
# Use when: a lane's claude must be paused and resumed (pause for the weekly limit, a power-down, a hold), or a lane sits at a shell prompt
# showing "Stopped". Never `kill -STOP` / `kill -CONT` a lane's claude by hand.
# Tests: tests/test_lane_pause.py (a real shell on a pseudo-terminal, a copy of cat called claude; tmux itself is stubbed).
# Env (for tests): LANE_SESSION (lanes), LANE_PAUSE_TMUX (tmux, may carry -L <socket>), LANE_PAUSE_DIR (~/.claude/state/lane-pauses),
# LANE_PAUSE_WAIT (seconds to wait for a state change, default 8).
set -u
SESSION="${LANE_SESSION:-lanes}"
read -r -a TMUX_CMD <<<"${LANE_PAUSE_TMUX:-tmux}"
PDIR="${LANE_PAUSE_DIR:-$HOME/.claude/state/lane-pauses}"
WAIT="${LANE_PAUSE_WAIT:-8}"

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
t() { "${TMUX_CMD[@]}" "$@"; }
clock() { date +'%-I:%M %p %a %-d %b'; }
state_of() { awk '{print $3}' "/proc/$1/stat" 2>/dev/null || true; }   # stat field 3; comm has no spaces for claude
is_shell() { case "$1" in bash|zsh|sh|dash|fish) return 0 ;; *) return 1 ;; esac; }

# claude_pid <lane>: the exact PID of the claude child of the lane window's shell, or nothing.
claude_pid() {
  local panepid c comm
  panepid=$(t display -p -t "$SESSION:$1" '#{pane_pid}' 2>/dev/null) || return 0
  [ -n "$panepid" ] || return 0
  for c in /proc/[0-9]*; do   # children by /proc (no pgrep needed)
    c=${c#/proc/}
    [ "$(awk '{sub(/^.*\) /, ""); print $2}' "/proc/$c/stat" 2>/dev/null)" = "$panepid" ] || continue
    comm=$(cat "/proc/$c/comm" 2>/dev/null) || continue
    case "$comm" in claude|node|[0-9]*.[0-9]*.[0-9]*) echo "$c"; return 0 ;; esac
  done
}
pane_cmd() { t display -p -t "$SESSION:$1" '#{pane_current_command}' 2>/dev/null || true; }
claude_front() { case "$(pane_cmd "$1")" in claude|node|[0-9]*.[0-9]*.[0-9]*) return 0 ;; *) return 1 ;; esac; }
wait_for() {  # <seconds> <test command...>: poll twice a second
  local n=$(( $1 * 2 )); shift
  while [ "$n" -gt 0 ]; do "$@" && return 0; sleep 0.5; n=$((n - 1)); done
  "$@"
}
running() { local s; s=$(state_of "$1"); [ -n "$s" ] && [ "$s" != T ] && [ "$s" != t ]; }

do_pause() {
  local lane=$1 pid
  pid=$(claude_pid "$lane")
  if [ -z "$pid" ]; then echo "$lane: no claude in its window, nothing to pause"; return 1; fi
  if ! running "$pid"; then echo "$lane: claude $pid is already stopped"; return 0; fi
  mkdir -p "$PDIR"
  printf '%s\t%s\t%s\n' "$pid" "$(date +%s)" "$lane" >"$PDIR/$lane"
  kill -STOP "$pid" && echo "$lane: paused claude $pid at $(clock). Resume with: lane_pause.sh continue $lane (never a bare kill -CONT)"
}

do_continue() {
  local lane=$1 pid cmd
  pid=$(claude_pid "$lane")
  if [ -z "$pid" ]; then
    # claude may be stopped as a job of a shell whose child list pgrep cannot match; report plainly
    echo "$lane: no claude in its window"; rm -f "$PDIR/$lane"; return 1
  fi
  if running "$pid" && claude_front "$lane"; then echo "$lane: claude $pid is running in the foreground, nothing to do"; rm -f "$PDIR/$lane"; return 0; fi
  cmd=$(pane_cmd "$lane")
  # The shell has the terminal (claude was stopped under it): type fg, which continues claude and hands it the terminal back.
  if is_shell "$cmd"; then t send-keys -t "$SESSION:$lane" fg Enter; fi
  wait_for "$WAIT" running "$pid" >/dev/null 2>&1
  if ! running "$pid"; then kill -CONT "$pid" 2>/dev/null; wait_for "$WAIT" running "$pid" >/dev/null 2>&1; fi
  if running "$pid" && wait_for "$WAIT" claude_front "$lane"; then
    echo "$lane: claude $pid is running and has the terminal (checked $(clock))"; rm -f "$PDIR/$lane"; return 0
  fi
  if running "$pid"; then echo "$lane: claude $pid runs but is NOT in the foreground (window shows $(pane_cmd "$lane")): it will stop again at the terminal. Type fg in that window."
  else echo "$lane: claude $pid is still stopped (state $(state_of "$pid"))"; fi
  return 1
}

do_status() {
  local lane=$1 pid s rec
  pid=$(claude_pid "$lane")
  if [ -z "$pid" ]; then echo "$lane: no claude in its window"; return 0; fi
  s=$(state_of "$pid"); rec=""
  [ -f "$PDIR/$lane" ] && rec=" (paused on purpose at $(date -d "@$(cut -f2 "$PDIR/$lane")" +'%-I:%M %p %a'))"
  case "$s" in
    T|t) if is_shell "$(pane_cmd "$lane")"; then echo "$lane: STOPPED-AT-TERMINAL claude $pid$rec; fix: lane_pause.sh continue $lane"; else echo "$lane: paused claude $pid$rec"; fi ;;
    *) if claude_front "$lane"; then echo "$lane: running claude $pid"; else echo "$lane: claude $pid runs in the BACKGROUND of its window; fix: lane_pause.sh continue $lane"; fi ;;
  esac
}

[ $# -ge 1 ] || usage
cmd=$1; shift
case "$cmd" in
  pause|continue) [ $# -ge 1 ] || usage ;;
  status) if [ $# -eq 0 ]; then mapfile -t _all < <(t list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null); set -- "${_all[@]}"; fi ;;
  *) usage ;;
esac
rc=0
for lane in "$@"; do
  case "$lane" in *[!A-Za-z0-9._-]*|'') echo "refused: lane name '$lane' has a character outside A-Z a-z 0-9 . _ -" >&2; rc=1; continue ;; esac
  "do_${cmd}" "$lane" || rc=1
done
exit $rc
