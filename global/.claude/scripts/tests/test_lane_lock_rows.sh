#!/usr/bin/env bash
# The scripts that install_wall_lock.py lets run outside the sandbox must not become a way to run anything: lane.sh --tmux-check tells a refused socket from a
# working one, lane.sh --send stops reading options after itself, and lane_watch.sh refuses --check while the wall lock's folder exists. A stand-in tmux; nothing real runs.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*" AFA_BIG_OUT=0
unset AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER

DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-lock-rows.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/home/.claude/state/lanes" "$TMP/home/repos/hub"
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

tmux_says() {  # tmux_says <exit code> <text>: a stand-in tmux that prints the text and exits with the code
  printf '#!/bin/sh\nprintf "%%s\\n" "$TMUX_SAYS"\nexit %s\n' "$1" >"$TMP/bin/tmux"; chmod +x "$TMP/bin/tmux"
  export TMUX_SAYS="$2"
}
lane() { set +e; LAST="$(PATH="$TMP/bin:$PATH" HOME="$TMP/home" bash "$DIR/lane.sh" "$@" 2>&1)"; RC=$?; set -e; }

# --tmux-check: a server that answers, no server (tmux speaking), and the sandbox's refusal
tmux_says 0 $'lanes: 3 windows\nother: 1 windows'
lane --tmux-check
[ "$RC" = 0 ] && [ "$LAST" = "TMUX OK 2 sessions" ] || fail "an answering server: rc $RC, $LAST"; ok
tmux_says 1 "no server running on /tmp/tmux-1000/default"
lane --tmux-check
[ "$RC" = 0 ] && [ "$LAST" = "TMUX OK no server running" ] || fail "no server is still tmux answering: rc $RC, $LAST"; ok
tmux_says 1 "error connecting to /tmp/tmux-1000/default (Operation not permitted)"
lane --tmux-check
[ "$RC" = 1 ] && case "$LAST" in *"TMUX OK"*) false ;; *"TMUX FAILED"*"Operation not permitted"*) true ;; *) false ;; esac || fail "a refused socket must not say OK: rc $RC, $LAST"; ok

# --send ends the options: a start or a resume written after it is text, never a flag
tmux_says 1 "no server running"
lane --send nobody "hello" --resume nobody --engine codex --restart
case "$LAST" in *refusing\ engine*|*resum*|*Starting*|*started*) fail "options after --send were read: $LAST" ;; esac; ok
[ "$RC" != 0 ] || fail "a message to a lane that does not exist must not succeed"; ok

# lane_watch.sh --check: refused while the lock's folder exists, on a copy whose lock folder is a test folder
mkdir "$TMP/lock"
sed "s|/usr/local/lib/afa-wall|$TMP/lock|" "$DIR/lane_watch.sh" >"$TMP/lane_watch_copy.sh"
grep -q "$TMP/lock" "$TMP/lane_watch_copy.sh" || fail "the copy was not made"; ok
set +e; OUT="$(HOME="$TMP/home" timeout 20 bash "$TMP/lane_watch_copy.sh" --max-min 1 --check "touch $TMP/ran" 2>&1)"; RC=$?; set -e
[ "$RC" = 1 ] && case "$OUT" in *"--check is refused under the wall lock"*) true ;; *) false ;; esac || fail "--check under the lock: rc $RC, $OUT"; ok
[ ! -e "$TMP/ran" ] || fail "the check text ran"; ok

printf 'ok: %d checks\n' "$checks"
