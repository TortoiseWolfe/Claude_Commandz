#!/usr/bin/env bash
# Client-repo refusal exemption for --engine local (10 Dec 2026):
# - --engine local is allowed on repos in client-senders.tsv, client-repos.txt, under ~/repos/CD, and their linked worktrees.
# - codex, copilot and agy keep the client-repo refusal (--allow-client still lifts it for them); opencode runs client repos in lane_container.sh, ~/repos/CD stays refused.
# - The no-AI wall (~/.config/afa/no-ai-paths.txt) still refuses every engine, including local (even with --allow-client).
# Uses --dry-run and temporary list files inside a closed room; never touches real client repos.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

export AFA_ENGINES_AVAILABLE="*"
export AFA_BIG_OUT=0
unset AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-local-client.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"

BIN="$TMP/bin"
HOME_T="$TMP/home"
PROMPT="$TMP/prompt.md"
NO_AI_EMPTY="$TMP/no-ai-empty.txt"
NO_AI_WALL="$TMP/no-ai-wall.txt"
SENDER_REPO="$HOME_T/repos/client-sender-repo"
LISTED_REPO="$HOME_T/repos/client-listed-repo"
CD_REPO="$HOME_T/repos/CD/nested"
PROTECTED_REPO="$HOME_T/repos/client-wt-repo"
PROTECTED_WT="$TMP/worktrees/client-wt-topic"
WALL_DIR="$TMP/wall/walled-client"

mkdir -p "$BIN" "$HOME_T/repos/hub" "$HOME_T/.claude/state/lanes" \
  "$SENDER_REPO" "$LISTED_REPO/sub" "$CD_REPO" "$PROTECTED_REPO" "$TMP/worktrees" "$WALL_DIR"

printf 'id\trepo_dir\nacme\t~/repos/client-sender-repo\n' >"$HOME_T/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/client-listed-repo\n%s\n' "$PROTECTED_REPO" >"$HOME_T/repos/hub/client-repos.txt"

git -C "$PROTECTED_REPO" init -q
git -C "$PROTECTED_REPO" -c user.name=lane-test -c user.email=lane-test commit --allow-empty -qm initial
git -C "$PROTECTED_REPO" worktree add -q -b client-wt-topic "$PROTECTED_WT"

printf 'Review this safely.\n' >"$PROMPT"
: >"$NO_AI_EMPTY"
printf '%s\n' "$WALL_DIR" >"$NO_AI_WALL"

cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) exit 0 ;;
  capture-pane) printf 'ready\n' ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_exit() { [ "$2" = "$1" ] || fail "$3 (expected exit $1, got $2; output: $LAST_OUT)"; ok; }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }

lane() {
  local wall="${1:-$NO_AI_EMPTY}"; shift
  set +e
  LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" NO_AI_PATHS_FILE="$wall" bash "$SCRIPT" "$@" 2>&1)"
  LAST_RC=$?
  set -e
}

# 1. --engine local passes the client-repo check without --allow-client (senders TSV, repos txt, CD tree, worktree).
for target in "$SENDER_REPO" "$LISTED_REPO" "$LISTED_REPO/sub" "$CD_REPO" "$PROTECTED_WT"; do
  lane "$NO_AI_EMPTY" --dry-run --engine local lo-ok "$target" sonnet "$PROMPT"
  assert_exit 0 "$LAST_RC" "local passes without --allow-client on $target"
  assert_contains "$LAST_OUT" 'local_lane.sh' "local dry-run builds local_lane.sh command for $target"
done

# 2. Missing client lists do not block --engine local (while codex still fails closed).
mv "$HOME_T/repos/hub/client-repos.txt" "$TMP/client-repos.txt.aside"
lane "$NO_AI_EMPTY" --dry-run --engine local lo-nolist "$SENDER_REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" 'local still passes when client-repos.txt is missing'
lane "$NO_AI_EMPTY" --dry-run --engine codex cx-nolist "$SENDER_REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'codex still fails closed when client-repos.txt is missing'
mv "$TMP/client-repos.txt.aside" "$HOME_T/repos/hub/client-repos.txt"

# 3. codex, copilot and agy keep the client-repo refusal on the same folders, lifted only by --allow-client.
#    opencode runs client repos inside lane_container.sh (10 Dec 2026); only ~/repos/CD stays refused for it.
for eng in codex copilot agy opencode; do
  for target in "$SENDER_REPO" "$LISTED_REPO" "$CD_REPO" "$PROTECTED_WT"; do
    if [ "$eng" = opencode ] && [ "$target" != "$CD_REPO" ]; then
      lane "$NO_AI_EMPTY" --dry-run --engine opencode "blk-opencode" "$target" sonnet "$PROMPT"
      assert_exit 0 "$LAST_RC" "opencode runs in the container on $target"
      assert_contains "$LAST_OUT" 'lane_container.sh' "opencode on $target goes through lane_container.sh"
      continue
    fi
    lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "blk-$eng" "$target" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is still refused on $target"
    assert_contains "$LAST_OUT" "refusing engine $eng" "$eng refusal names the engine on $target"
  done
  lane "$NO_AI_EMPTY" --dry-run --engine "$eng" --allow-client "allow-$eng" "$PROTECTED_WT" sonnet "$PROMPT"
  assert_exit 0 "$LAST_RC" "$eng starts on client worktree when --allow-client is passed"
done

# 4. The no-AI wall still refuses local (even with --allow-client).
lane "$NO_AI_WALL" --dry-run --engine local lo-wall "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'local is refused on a no-AI path'
assert_contains "$LAST_OUT" 'refusing engine local' 'no-AI refusal names local'
assert_contains "$LAST_OUT" 'no-AI list' 'no-AI refusal names the no-AI list'

lane "$NO_AI_WALL" --dry-run --allow-client --engine local lo-wall-override "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'local on a no-AI path is still refused with --allow-client'
assert_contains "$LAST_OUT" 'no-AI list' 'no-AI refusal with --allow-client still names the no-AI list'

# 5. Help text reflects that local is exempt from the client-repo refusal.
HELP_OUT="$(HOME="$HOME_T" bash "$SCRIPT" --help)"
assert_not_contains "$HELP_OUT" 'opencode and local refuse repositories' 'help no longer says local refuses client repositories'
assert_contains "$HELP_OUT" 'local runs on this machine' 'help explains why local skips the client-repo refusal'

printf 'ok - %s checks passed\n' "$checks"
