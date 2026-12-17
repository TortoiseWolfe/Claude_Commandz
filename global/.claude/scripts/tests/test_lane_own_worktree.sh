#!/usr/bin/env bash
# Tests for the own worktree creation in lane.sh for codex, opencode, copilot.
# These engines now get their own worktree under ~/repos/.worktrees/<repo>--<lane>
# on branch lane/<lane> from origin's default branch (or local main), same as agy.
# A linked worktree is reused. The hub repo (~/repos) is left alone.
# Real git repos are made in a temporary folder; everything runs with --dry-run.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-ownwt.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"
MAIN="$HOME_T/repos/own-app"; WT="$HOME_T/repos/.worktrees/own-app--topic"; PLAIN="$HOME_T/repos/plain-folder"
mkdir -p "$BIN" "$HOME_T/repos/hub" "$HOME_T/repos/.worktrees" "$PLAIN" "$LANES"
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
mkdir -p "$MAIN/src/deep"
g -C "$MAIN" init -q
printf 'x\n' >"$MAIN/src/deep/a.txt"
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
: >"$TMP/none.txt"   # an empty no-AI list: the wall is on and lists nothing
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" NO_AI_PATHS_FILE="$TMP/none.txt" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

P="$TMP/code.md"; printf 'Fix the lint errors in the header component.\n' >"$P"

# ---- codex ----------------------------------------------------------------------------------------------------
lane --dry-run --engine codex onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'codex in main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/onboard' 'codex dry-run shows worktree creation'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard' 'codex dry-run names the worktree folder'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# folder inside checkout maps to same worktree plus sub-path
lane --dry-run --engine codex onboard "$MAIN/src/deep" sonnet "$P"
assert_exit 0 "$LAST_RC" 'codex in subfolder of main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard/src/deep' 'codex maps subfolder to worktree plus sub-path'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# ---- opencode -------------------------------------------------------------------------------------------------
lane --dry-run --engine opencode onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'opencode in main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/onboard' 'opencode dry-run shows worktree creation'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard' 'opencode dry-run names the worktree folder'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# folder inside checkout maps to same worktree plus sub-path
lane --dry-run --engine opencode onboard "$MAIN/src/deep" sonnet "$P"
assert_exit 0 "$LAST_RC" 'opencode in subfolder of main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard/src/deep' 'opencode maps subfolder to worktree plus sub-path'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# ---- copilot --------------------------------------------------------------------------------------------------
lane --dry-run --engine copilot onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'copilot in main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/onboard' 'copilot dry-run shows worktree creation'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard' 'copilot dry-run names the worktree folder'
# copilot dry-run command contains --add-dir for docker-heavy folder
# the command goes through tmux send-keys, so spaces are backslash-escaped; look for the pieces
assert_contains "$LAST_OUT" 'copilot' 'copilot dry-run prints the copilot command'
assert_contains "$LAST_OUT" '--add-dir' 'copilot dry-run has --add-dir'
assert_contains "$LAST_OUT" "$HOME_T/.cache/docker-heavy" 'copilot dry-run includes the docker-heavy folder'
# copilot dry-run command does NOT contain the git common dir
assert_not_contains "$LAST_OUT" '--add-dir '"$MAIN"'/.git' 'copilot dry-run does not add git dir'
# copilot dry-run command starts with cd <the worktree>
assert_contains "$LAST_OUT" "cd"'\ '"$HOME_T/repos/.worktrees/own-app--onboard" 'copilot dry-run starts in the worktree'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# folder inside checkout maps to same worktree plus sub-path
lane --dry-run --engine copilot onboard "$MAIN/src/deep" sonnet "$P"
assert_exit 0 "$LAST_RC" 'copilot in subfolder of main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard/src/deep' 'copilot maps subfolder to worktree plus sub-path'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# ---- local and Claude engines are untouched -------------------------------------------------------------------
# --engine local prints no own worktree: line and keeps the folder
lane --dry-run --engine local onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'local in main checkout (dry-run) succeeds'
assert_not_contains "$LAST_OUT" 'own worktree:' 'local prints no own worktree line'

# claude (default engine) prints no own worktree: line and keeps the folder
lane --dry-run --claude-because "needs a live service" onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'claude in main checkout (dry-run) succeeds'
assert_not_contains "$LAST_OUT" 'own worktree:' 'claude prints no own worktree line'

# ---- refusal: existing folder that is not a worktree ---------------------------------------------------------
# Create a plain folder at the worktree location
mkdir -p "$HOME_T/repos/.worktrees/own-app--onboard-x"
lane --dry-run --engine codex onboard-x "$MAIN" sonnet "$P"
assert_exit 1 "$LAST_RC" 'codex refuses when worktree folder exists as plain folder'
assert_contains "$LAST_OUT" 'own worktree: '"$HOME_T"'/repos/.worktrees/own-app--onboard-x exists but is not a git worktree' 'refusal names the conflict'
[ -d "$HOME_T/repos/.worktrees/own-app--onboard-x" ] || fail 'plain folder still exists'; ok

# Clean up for next test
rm -rf "$HOME_T/repos/.worktrees/own-app--onboard-x"

# linked worktree and non-repo folder are used as given with no own worktree: line
for e in codex opencode copilot; do
  lane --dry-run --engine "$e" onboard "$WT" sonnet "$P"
  assert_exit 0 "$LAST_RC" "--engine $e in linked worktree is allowed"
  assert_not_contains "$LAST_OUT" 'own worktree:' "--engine $e linked worktree prints no own worktree line"

  lane --dry-run --engine "$e" onboard "$PLAIN" sonnet "$P"
  assert_exit 0 "$LAST_RC" "--engine $e in non-repo folder is allowed"
  assert_not_contains "$LAST_OUT" 'own worktree:' "--engine $e non-repo prints no own worktree line"
done

# ---- the hub checkout (~/repos is itself a repo): agy is refused as before; engines that run commands keep working there -------
HUBTOP="$HOME_T/repos"
g -C "$HUBTOP" init -q
printf 'x\n' >"$HUBTOP/hub/note.txt"
g -C "$HUBTOP" add hub/note.txt
g -C "$HUBTOP" commit -q -m hub
lane --dry-run --engine agy onboard-hub "$HUBTOP/hub" sonnet "$P"
assert_exit 1 "$LAST_RC" 'agy is refused in the hub checkout'
assert_contains "$LAST_OUT" 'that folder is the hub checkout' 'agy hub refusal says why'
for e in codex opencode; do
  lane --dry-run --engine "$e" onboard-hub "$HUBTOP/hub" sonnet "$P"
  assert_exit 0 "$LAST_RC" "--engine $e in the hub checkout still works"
  assert_not_contains "$LAST_OUT" 'own worktree:' "--engine $e in the hub checkout makes no own worktree"
done

printf 'ok: %s checks\n' "$checks"