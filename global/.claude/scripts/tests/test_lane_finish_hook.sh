#!/usr/bin/env bash
# Tests for the lane_finish.py hook in lane.sh (issue 131): a --dry-run start in a linked worktree appends the finish step outside
# lane_hide_secrets.sh for agy and codex, and does not append it for local or claude. Real git repos in a temporary HOME; everything runs with --dry-run.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-finish-hook.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"
MAIN="$HOME_T/repos/own-app"; WT="$HOME_T/repos/.worktrees/own-app--topic"
mkdir -p "$BIN" "$HOME_T/repos/hub" "$HOME_T/repos/.worktrees" "$LANES"
printf 'id\trepo_dir\nacme\t~/repos/client-app\n' >"$HOME_T/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/listed-app\n' >"$HOME_T/repos/hub/client-repos.txt"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in has-session) exit 0 ;; list-windows) exit 0 ;; capture-pane) printf 'ready\n' ;; esac
STUB
cat >"$BIN/sleep" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod +x "$BIN/tmux" "$BIN/sleep"
export AFA_ENGINES_AVAILABLE="*"

g() { git -c user.name=t -c user.email=t@example.invalid -c init.defaultBranch=main "$@"; }
mkdir -p "$MAIN/src"
g -C "$MAIN" init -q
printf 'x\n' >"$MAIN/src/a.txt"
g -C "$MAIN" add -A
g -C "$MAIN" commit -q -m first
g -C "$MAIN" worktree add -q -b topic "$WT"
MAIN="$(cd "$MAIN" && pwd -P)"; WT="$(cd "$WT" && pwd -P)"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
assert_exit() { [ "$2" = "$1" ] || fail "$3 (expected exit $1, got $2; output: $LAST_OUT)"; ok; }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
dry_cmd() {
  local line
  line="$(printf '%s\n' "$1" | grep -m1 '^tmux send-keys -t ')"
  line="${line#tmux send-keys -t }"
  line="${line#* }"
  line="${line% Enter}"
  eval "printf '%s' $line"
}

P="$TMP/code.md"; printf 'Fix the lint errors in the header component.\n' >"$P"

# ---- free engines: lane_finish.py is hooked outside lane_hide_secrets.sh -----------------------------------------------------------------
lane --dry-run --engine agy onboard "$WT" gemini-4-hydrogen-high "$P"
assert_exit 0 "$LAST_RC" 'agy dry-run in linked worktree succeeds'
CMD_OUT="$(dry_cmd "$LAST_OUT")"
assert_contains "$CMD_OUT" 'lane_finish.py' 'agy start hooks lane_finish.py'
assert_contains "$CMD_OUT" '--engine agy' 'agy start passes --engine agy to lane_finish.py'

lane --dry-run --engine codex onboard "$WT" sonnet "$P"
assert_exit 0 "$LAST_RC" 'codex dry-run in linked worktree succeeds'
CMD_OUT="$(dry_cmd "$LAST_OUT")"
assert_contains "$CMD_OUT" 'lane_finish.py' 'codex start hooks lane_finish.py'
assert_contains "$CMD_OUT" '--engine codex' 'codex start passes --engine codex to lane_finish.py'

# ---- local and claude: lane_finish.py is not hooked ---------------------------------------------------------------------------------------
lane --dry-run --engine local onboard "$WT" sonnet "$P"
assert_exit 0 "$LAST_RC" 'local dry-run in linked worktree succeeds'
CMD_OUT="$(dry_cmd "$LAST_OUT")"
assert_not_contains "$CMD_OUT" 'lane_finish.py' 'local start does not hook lane_finish.py'

lane --dry-run --engine claude --claude-because "needs a live site" onboard "$WT" sonnet "$P"
assert_exit 0 "$LAST_RC" 'claude dry-run in linked worktree succeeds'
CMD_OUT="$(dry_cmd "$LAST_OUT")"
assert_not_contains "$CMD_OUT" 'lane_finish.py' 'claude start does not hook lane_finish.py'

printf 'ok: %s checks\n' "$checks"
