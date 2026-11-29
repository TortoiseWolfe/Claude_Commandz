#!/usr/bin/env bash
# Tests that lane.sh finds a lane's window however the window list is written (hub item 12, 28 Nov 2026: test_lane_recycle.sh failed on a
# different check each run with "no window named <lane> in lanes"). The cause: lane.sh runs under pipefail and piped `tmux list-windows`
# into `grep -qx`. grep -q leaves at its first match; a tmux (or a stand-in) still writing is then hit by SIGPIPE, the pipeline's status is
# 141, and a window that is there is reported missing. Whether it happens depends on timing, so under load a different check fails each time.
# Here the fake tmux lists the lane FIRST and then keeps writing after a pause, so the early exit of grep happens every time.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-winlist.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"
mkdir -p "$BIN" "$HOME_T/.claude/state/lanes" "$HOME_T/repos"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
# The window list arrives in two writes with a pause between: the lane first, the rest after grep has already read the lane's name.
case "$1" in
  has-session) exit 0 ;;
  list-windows) echo my-lane; /bin/sleep 0.4; echo other-lane; echo third-lane ;;
  display) [ "${5:-}" = '#{pane_current_command}' ] && echo bash ;;
  capture-pane) echo '❯ ' ;;
esac
STUB
chmod +x "$BIN/tmux"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2; got: $1)" ;; *) ok ;; esac; }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

# The lane has an index row (--recycle and --update stop at "no lane named" without one, before they reach the window check) and a hand-off folder.
HAND="$HOME_T/.claude/state/lanes/2026-11-28-my"; mkdir -p "$HAND" "$HOME_T/repos/my-app"
echo 'do the thing' >"$HAND/prompt.md"; : >"$HAND/report.md"
printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\t%s\t-\thigh\toff\n' "$(date +%F)" my-lane "$HOME_T/repos/my-app" subscription "$HAND/prompt.md" "$HAND/report.md" sess-1 \
  >"$HOME_T/.claude/state/lanes/index.tsv"

# Each command finds the window (it then stops at the liveness gate because the fake pane runs bash: that message proves it got past the window check)
lane --send my-lane 'hello'
assert_not_contains "$LAST_OUT" 'no window named' 'send: a listed window is found even when the list is still being written after grep has its match'
assert_contains "$LAST_OUT" 'not running claude' 'send went on to the pane check'
lane --recycle my-lane
assert_not_contains "$LAST_OUT" 'no window named' 'recycle: a listed window is found whatever the write timing'
assert_contains "$LAST_OUT" 'not running claude' 'recycle went on to the pane check'
lane --update my-lane
assert_not_contains "$LAST_OUT" 'no window named' 'update: a listed window is found whatever the write timing'
assert_contains "$LAST_OUT" "pane is not running claude" 'update went on to the pane check'

# A name that is not in the list is still reported missing
lane --send absent-lane 'hello'
assert_contains "$LAST_OUT" 'no window named absent-lane' 'a window that is not listed is still reported missing'

echo "ok: $checks checks"
