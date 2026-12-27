#!/usr/bin/env bash
# Tests for the agy worktree creation in lane.sh. A start for agy (or codex, opencode, copilot)
# in a repo's main checkout now creates its own worktree under ~/repos/.worktrees/<repo>--<lane>
# on branch lane/<lane> from origin's default branch (or local main). A linked worktree is reused.
# The hub repo (~/repos) is left alone. Real git repos are made in a temporary folder.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-agywt.XXXXXX")"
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

# ---- dry-run: agy in a main checkout creates worktree plan ---------------------------------------------------
lane --dry-run --engine agy onboard "$MAIN" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/onboard' 'dry-run shows the worktree add command'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard' 'dry-run names the worktree folder'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# folder inside the checkout maps to same worktree plus sub-path
lane --dry-run --engine agy onboard "$MAIN/src/deep" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a subfolder of main checkout (dry-run) succeeds'
assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/onboard' 'dry-run shows the worktree add command for subfolder'
assert_contains "$LAST_OUT" '.worktrees/own-app--onboard/src/deep' 'dry-run maps subfolder to worktree plus sub-path'
[ ! -e "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'dry-run does not create the worktree'; ok

# ---- real start: creates worktree, branch, leaves main checkout clean ----------------------------------------
lane --engine agy onboard "$MAIN" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy real start in main checkout succeeds'
assert_contains "$LAST_OUT" 'own worktree: '"$HOME_T"'/repos/.worktrees/own-app--onboard (branch lane/onboard from main); the main checkout '"$MAIN"' is not touched' 'real start creates worktree and prints message'
[ -d "$HOME_T/repos/.worktrees/own-app--onboard" ] || fail 'worktree folder was created'; ok
[ "$(cat "$MAIN/.git/worktrees/own-app--onboard/afa-lane")" = onboard ] || fail 'worktree is marked as this lane'\''s'; ok
[ -d "$HOME_T/repos/.worktrees/own-app--onboard/.git" ] || [ -f "$HOME_T/repos/.worktrees/own-app--onboard/.git" ] || fail 'worktree has git dir'; ok
# main checkout stays on original branch
main_branch="$(git -C "$MAIN" rev-parse --abbrev-ref HEAD)"
[ "$main_branch" = "main" ] || fail "main checkout stayed on main branch (got $main_branch)"; ok
# main checkout has clean status
git -C "$MAIN" status --porcelain | grep -q . && fail 'main checkout has unclean status' || ok

# starting the same lane again reuses the worktree
lane --engine agy onboard "$MAIN" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'second start of same lane reuses worktree'
assert_contains "$LAST_OUT" 'own worktree: '"$HOME_T"'/repos/.worktrees/own-app--onboard (branch lane/onboard from main, reused); the main checkout '"$MAIN"' is not touched' 'reuse prints reused message'
# no second worktree add (the folder already existed)
# we can't easily assert "no second add" but the reused message confirms it

# ---- allowed: linked worktree and non-repo folder ------------------------------------------------------------
lane --dry-run --engine agy onboard "$WT" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a linked worktree is allowed'
assert_not_contains "$LAST_OUT" 'own worktree:' 'linked worktree prints no own worktree line'

lane --dry-run --engine agy onboard "$WT/src" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a folder inside a linked worktree is allowed'
assert_not_contains "$LAST_OUT" 'own worktree:' 'folder in linked worktree prints no own worktree line'

lane --dry-run --engine agy onboard "$PLAIN" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a folder that is not in a git repo is allowed'
assert_not_contains "$LAST_OUT" 'own worktree:' 'non-repo folder prints no own worktree line'

# other engines that run commands are not refused for main checkout (they also get worktrees now)
for e in codex copilot opencode; do
  lane --dry-run --engine "$e" "o-$e" "$MAIN" sonnet "$P"
  assert_exit 0 "$LAST_RC" "--engine $e in main checkout (dry-run) succeeds"
  assert_contains "$LAST_OUT" 'own worktree: would run git -C '"$MAIN"' worktree add -b lane/o-'"$e" "--engine $e dry-run shows worktree creation"
done

# Claude lanes are untouched
lane --dry-run --claude-because "needs a live service" onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'a Claude start with a reason in a main checkout is not touched by the worktree rule'
assert_not_contains "$LAST_OUT" 'own worktree:' 'Claude lanes print no own worktree line'

printf 'ok: %s checks\n' "$checks"