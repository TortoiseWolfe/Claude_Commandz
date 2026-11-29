#!/usr/bin/env bash
# Tests for the agy main-checkout refusal in lane.sh (peer-inbox Job 274: on 28 Nov 2026 the onboarding lane on agy wrote 7 files straight into the
# scripthammer-stage-play main checkout, because agy runs no commands and so cannot make its own worktree). A start with an engine that cannot make
# a worktree (agy) is refused when its folder is inside a repo's main checkout, and the message names the fix. A linked worktree, a folder that is not
# in a git repo, and every engine that runs commands are never refused. Real git repos are made in a temporary folder; everything runs with --dry-run.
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
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

P="$TMP/code.md"; printf 'Fix the lint errors in the header component.\n' >"$P"

# ---- refused: agy in a main checkout, or any folder inside one ---------------------------------------------------------------------------
lane --dry-run --engine agy onboard "$MAIN" gemini-3.8-flash-high "$P"
assert_exit 1 "$LAST_RC" 'agy in a main checkout is refused'
assert_contains "$LAST_OUT" 'refusing --engine agy for onboard' 'the refusal names the engine and the lane'
assert_contains "$LAST_OUT" "main checkout of $MAIN" 'the refusal names the checkout'
assert_contains "$LAST_OUT" 'runs no commands' 'the refusal says why'
assert_contains "$LAST_OUT" "git -C $MAIN worktree add -b <branch>" 'the refusal names the worktree recipe'
assert_contains "$LAST_OUT" '.worktrees/own-app--<topic>' 'the recipe uses the worktree folder naming'
assert_contains "$LAST_OUT" '--claude-because' 'the refusal names the Claude override'
assert_not_contains "$LAST_OUT" 'mkdir -p' 'a refused lane makes no hand-off folder'
# Peer-inbox line 273: agy runs nothing, so live-site, Docker and gh work belongs elsewhere; the refusal says so before the starter tries agy again.
assert_contains "$LAST_OUT" 'live-site, Docker or gh' 'the refusal names live-site, Docker and gh work as work agy cannot do'
assert_contains "$LAST_OUT" '--claude-because "needs a live site"' 'the refusal offers the live-site reason'
assert_contains "$LAST_OUT" '--claude-because "needs gh"' 'the refusal offers the gh reason'
assert_contains "$LAST_OUT" '"needs Docker" only while opencode and codex are both out' 'the refusal keeps the Docker rule: opencode and codex run Docker'
lane --help
assert_contains "$LAST_OUT" 'live-site, Docker or gh' 'the usage names live-site, Docker and gh work up front'
assert_contains "$LAST_OUT" '--claude-because "needs a live site"' 'the usage names the live-site reason'
assert_contains "$LAST_OUT" 'needs gh' 'the usage lists the gh reason'
lane --dry-run --engine agy onboard "$MAIN/src/deep" gemini-3.8-flash-high "$P"
assert_exit 1 "$LAST_RC" 'agy in a folder inside a main checkout is refused'
lane --engine agy onboard "$MAIN" gemini-3.8-flash-high "$P"
assert_exit 1 "$LAST_RC" 'a real (not dry-run) agy start in a main checkout is refused'
[ ! -e "$LANES/$(date +%F)-onboard" ] || fail 'a refused real start made a hand-off folder'; ok

# ---- allowed ------------------------------------------------------------------------------------------------------------------------------
lane --dry-run --engine agy onboard "$WT" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a linked worktree is allowed'
assert_not_contains "$LAST_OUT" 'refusing' 'and prints no refusal'
lane --dry-run --engine agy onboard "$WT/src" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a folder inside a linked worktree is allowed'
lane --dry-run --engine agy onboard "$PLAIN" gemini-3.8-flash-high "$P"
assert_exit 0 "$LAST_RC" 'agy in a folder that is not in a git repo is allowed'
for e in codex copilot opencode; do
  lane --dry-run --engine "$e" onboard "$MAIN" sonnet "$P"
  assert_not_contains "$LAST_OUT" 'runs no commands' "--engine $e (it runs commands) is not refused for the main checkout"
done
lane --dry-run --claude-because "needs a live service" onboard "$MAIN" sonnet "$P"
assert_exit 0 "$LAST_RC" 'a Claude start with a reason in a main checkout is not touched by the agy rule'

printf 'ok: %s checks\n' "$checks"
