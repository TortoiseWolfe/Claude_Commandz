#!/usr/bin/env bash
# test_lane_ready.sh: lane.sh --ready says yes only for a lane that waits at an empty input line. The lane filler asks it just before it
# types a next job into a finished lane, so every other screen must be a no, and it must type nothing.
# The screen comes from a fake tmux. No test here skips itself; the file exits 1 when a test fails.

set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"
HOME_T="$TMP/home"
mkdir -p "$BIN" "$HOME_T/.claude/state/lanes"

cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) printf '%s\n' test-lane ;;
  capture-pane) cat "$FAKE_ST/pane" ;;
  display) printf '%s\n' "${FAKE_PANE_CMD:-claude}" ;;
  *) printf '%s\n' "$*" >>"$FAKE_ST/other.log" ;;
esac
STUB
chmod +x "$BIN/tmux"

FAILED=0
RULE='──────────────────────────────────────────'

# screen <lines...>: what the fake window shows.
screen() { printf '%s\n' "$@" >"$TMP/pane"; }

# check <yes|no> <title> <words expected in the answer> [name]
check() {
  local want="$1" title="$2" words="$3" name="${4:-test-lane}" rc=0 out
  out="$(env HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$TMP" AFA_ENGINES_AVAILABLE="*" bash "$SCRIPT_DIR/lane.sh" --ready "$name" 2>&1)" || rc=$?
  if { [ "$want" = yes ] && [ "$rc" = 0 ]; } || { [ "$want" = no ] && [ "$rc" != 0 ]; }; then
    if command grep -qF -- "$words" <<<"$out"; then echo "ok   $title"; return 0; fi
  fi
  echo "FAIL $title: exit $rc, output: $out"; FAILED=$((FAILED + 1))
}

screen '⏺ Done.' "$RULE" '❯ ' "$RULE" '  ⏵⏵ auto mode on'
check yes "an idle lane with an empty input line" "READY test-lane"

screen '⏺ Done.' "$RULE" $'❯\302\240' "$RULE"
check yes "an empty input line that holds only a no-break space" "READY test-lane"

screen '✻ Thinking… (12s · esc to interrupt)' "$RULE" '❯ ' "$RULE" '  esc to interrupt'
check no "a lane in the middle of a turn" "is working"

screen 'Do you want to proceed?' '❯ 1. Yes' '  2. No' 'Esc to cancel'
check no "a lane showing a permission dialog" "dialog"

screen 'Switch model?' '❯ 1. Yes' 'Enter to confirm'
check no "a lane waiting on another prompt" "waiting on a prompt"

screen "$RULE" '❯ half a sentence somebody typed' "$RULE"
check no "a lane with typed text not yet submitted" "typed text"

screen 'Please sign in to continue'
check no "a screen with no input line" "no input line"

screen "$RULE" '❯ ' "$RULE"
FAKE_PANE_CMD=bash check no "a window that dropped to a shell" "not running claude"
check no "a lane with no window" "has no window" other-lane

if [ -e "$TMP/other.log" ]; then echo "FAIL it did more than read the screen: $(cat "$TMP/other.log")"; FAILED=$((FAILED + 1))
else echo "ok   nothing was typed"; fi

echo "Failed: $FAILED  Skipped: 0"
[ "$FAILED" = 0 ]
