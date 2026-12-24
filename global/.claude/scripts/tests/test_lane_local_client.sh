#!/usr/bin/env bash
# Client folders and the engines whose tool output cannot be masked (Jonathan, 23 Dec 2026: "a password, key or token never reaches a lane's screen, log,
# report, card or message"):
# - codex, copilot, agy, opencode and local are refused on repos in client-senders.tsv, client-repos.txt, under ~/repos/CD, their linked worktrees, and any
#   folder that holds one; as the lane's folder, as --add-dir, as --read-dir, and as a folder kept from the previous start. --allow-client changes nothing.
# - claude still starts there: its hooks mask what every tool returns.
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

# 1. Refused on every client folder, with and without --allow-client; a folder of our own still starts.
OWN="$HOME_T/repos/own-repo"; mkdir -p "$OWN" "$OWN/docs"
ln -s "$SENDER_REPO" "$TMP/link-to-client"
for eng in codex copilot agy opencode local; do
  lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "own-$eng" "$OWN" sonnet "$PROMPT"
  assert_exit 0 "$LAST_RC" "$eng starts in a folder of our own"
  for target in "$SENDER_REPO" "$LISTED_REPO" "$LISTED_REPO/sub" "$CD_REPO" "$PROTECTED_WT" "$TMP/worktrees" "$TMP/link-to-client" "$HOME_T/repos" "$HOME_T"; do
    lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "blk-$eng" "$target" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is refused on $target"
    assert_contains "$LAST_OUT" "refusing engine $eng" "$eng refusal names the engine on $target"
    lane "$NO_AI_EMPTY" --dry-run --engine "$eng" --allow-client "allow-$eng" "$target" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is refused on $target with --allow-client"
    assert_contains "$LAST_OUT" 'its output cannot be masked' "$eng: the refusal of $target says why"
  done
  for target in "$SENDER_REPO" "$CD_REPO" "$PROTECTED_WT" "$TMP/worktrees" "$HOME_T/repos"; do
    lane "$NO_AI_EMPTY" --dry-run --allow-client --engine "$eng" --add-dir "$target" "add-$eng" "$OWN" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is refused with $target as --add-dir"
  done
done
lane "$NO_AI_EMPTY" --dry-run --engine local --read-dir "$SENDER_REPO" rd-local "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'local is refused with a client folder as --read-dir'
for target in "$SENDER_REPO" "$LISTED_REPO" "$CD_REPO" "$PROTECTED_WT"; do
  lane "$NO_AI_EMPTY" --dry-run --engine claude ok-claude "$target" sonnet "$PROMPT"
  assert_not_contains "$LAST_OUT" 'its output cannot be masked' "claude is not refused by this check on $target"
done

# 1b. The checkouts of a repo inside a client's folder, one moved by hand, and a client's repo whose checkouts cannot be listed.
NESTED="$CD_REPO/inner/app"; mkdir -p "$NESTED" "$TMP/nested" "$TMP/moved" "$TMP/plain"
git -C "$NESTED" init -q
git -C "$NESTED" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m start
git -C "$NESTED" worktree add -q -b nested-topic "$TMP/nested/app-topic"
git -C "$NESTED" worktree add -q -b moved-topic "$TMP/moved-before"
mv "$TMP/moved-before" "$TMP/moved/app-moved"
git -C "$NESTED" worktree prune --expire now
git -C "$OWN" init -q
git -C "$OWN" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m start
git -C "$OWN" worktree add -q -b own-topic "$TMP/plain/own-topic"
for eng in codex local; do
  for target in "$TMP/nested" "$TMP/nested/app-topic" "$TMP/moved" "$TMP/moved/app-moved"; do
    lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "nest-$eng" "$target" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is refused on $target, which is or holds a checkout of a repo inside a client's folder"
    assert_contains "$LAST_OUT" "refusing engine $eng" "$eng: the refusal of $target names the engine"      # an older check may speak first
  done
  lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "plain-$eng" "$TMP/plain" sonnet "$PROMPT"
  assert_exit 0 "$LAST_RC" "$eng starts on a folder that holds a checkout of our own repo"
done
mv "$NESTED/.git/HEAD" "$TMP/HEAD.aside"
lane "$NO_AI_EMPTY" --dry-run --engine codex unlisted "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'codex is refused when the checkouts of a client repo cannot be listed'
assert_contains "$LAST_OUT" 'cannot list the checkouts' 'the refusal says what could not be listed'
mv "$TMP/HEAD.aside" "$NESTED/.git/HEAD"

# 2. A folder kept from the previous start is checked again: the row of an earlier start holds a client folder.
PREV="$HOME_T/.claude/state/lanes/$(date +%F)-kept"; mkdir -p "$PREV"
for col in 15 16; do
  awk -v c="$col" -v d="$SENDER_REPO" -v own="$OWN" -v rep="$PREV/report.md" 'BEGIN { for (i = 1; i <= 16; i++) f[i] = "-"; f[2] = "kept"; f[3] = own; f[7] = rep; f[c] = d;
    for (i = 1; i <= 16; i++) printf "%s%s", f[i], (i < 16 ? "\t" : "\n") }' >"$HOME_T/.claude/state/lanes/index.tsv"
  for eng in codex local; do
    lane "$NO_AI_EMPTY" --dry-run --engine "$eng" kept "$OWN" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng is refused when column $col of the previous row holds a client folder"
    assert_contains "$LAST_OUT" 'its output cannot be masked' "$eng: the refusal of the kept folder says why"
  done
done
rm -f "$HOME_T/.claude/state/lanes/index.tsv"

# 3. A missing client list refuses each of them.
for list in client-repos.txt client-senders.tsv; do
  mv "$HOME_T/repos/hub/$list" "$TMP/$list.aside"
  for eng in codex copilot agy opencode local; do
    lane "$NO_AI_EMPTY" --dry-run --allow-client --engine "$eng" "nolist-$eng" "$OWN" sonnet "$PROMPT"
    assert_exit 1 "$LAST_RC" "$eng fails closed when $list is missing"
  done
  mv "$TMP/$list.aside" "$HOME_T/repos/hub/$list"
done

# 3b. A client folder that cannot be looked into (here a link that points at itself) refuses each of them; one that is not on this disk does not.
cp "$HOME_T/repos/hub/client-repos.txt" "$TMP/client-repos.aside"
printf '%s\n' "$TMP/not-on-this-disk" >>"$HOME_T/repos/hub/client-repos.txt"
lane "$NO_AI_EMPTY" --dry-run --engine codex gone-codex "$OWN" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" 'codex still starts on our own folder when a client folder is not on this disk'
ln -s "$TMP/around" "$TMP/around"
printf '%s\n' "$TMP/around" >>"$HOME_T/repos/hub/client-repos.txt"
for eng in codex copilot agy opencode local; do
  lane "$NO_AI_EMPTY" --dry-run --engine "$eng" "around-$eng" "$OWN" sonnet "$PROMPT"
  assert_exit 1 "$LAST_RC" "$eng is refused when a client folder cannot be looked into"
  assert_contains "$LAST_OUT" 'cannot look into the client folder' "$eng: the refusal says which folder cannot be looked into"
done
cp "$TMP/client-repos.aside" "$HOME_T/repos/hub/client-repos.txt"

# 3c. A client folder that is a part of a larger repository is found in each checkout of it, from below as well; the rest of such a checkout is ours.
BIG="$HOME_T/repos/big"; mkdir -p "$BIG/theirs/deep" "$BIG/ours"
touch "$BIG/theirs/deep/f" "$BIG/ours/f"
git -C "$BIG" init -q && git -C "$BIG" add -A && git -C "$BIG" -c user.name=t -c user.email=t@example.com commit -qm x
git -C "$BIG" worktree add -q "$HOME_T/repos/.worktrees/big--x" -b x
mkdir -p "$HOME_T/repos/broken/sub"; printf 'gitdir: %s\n' "$TMP/no-such-repo" >"$HOME_T/repos/broken/.git"
printf '%s\n' "$BIG/theirs" >>"$HOME_T/repos/hub/client-repos.txt"
n=0
for folder in "$HOME_T/repos/.worktrees/big--x/theirs/deep" "$HOME_T/repos/.worktrees/big--x/theirs" "$HOME_T/repos/.worktrees/big--x" "$BIG/theirs/deep" "$HOME_T/repos/broken/sub"; do
  n=$((n + 1))
  lane "$NO_AI_EMPTY" --dry-run --allow-client --engine codex "part-$n" "$folder" sonnet "$PROMPT"
  assert_exit 1 "$LAST_RC" "codex is refused on ${folder#"$HOME_T"/repos/}"
  assert_contains "$LAST_OUT" 'its output cannot be masked' "the refusal on ${folder#"$HOME_T"/repos/} says why"
done
lane "$NO_AI_EMPTY" --dry-run --engine codex part-ours "$HOME_T/repos/.worktrees/big--x/ours" sonnet "$PROMPT"
case "$LAST_OUT" in *'its output cannot be masked'*) assert_exit 0 1 'the part of the checkout that is ours is not taken for the client'"'"'s' ;; esac
cp "$TMP/client-repos.aside" "$HOME_T/repos/hub/client-repos.txt"

# 4. The no-AI wall still refuses local (even with --allow-client).
lane "$NO_AI_WALL" --dry-run --engine local lo-wall "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'local is refused on a no-AI path'
assert_contains "$LAST_OUT" 'refusing engine local' 'no-AI refusal names local'
assert_contains "$LAST_OUT" 'no-AI list' 'no-AI refusal names the no-AI list'

lane "$NO_AI_WALL" --dry-run --allow-client --engine local lo-wall-override "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'local on a no-AI path is still refused with --allow-client'
assert_contains "$LAST_OUT" 'no-AI list' 'no-AI refusal with --allow-client still names the no-AI list'

# 5. The help says so.
HELP_OUT="$(HOME="$HOME_T" bash "$SCRIPT" --help)"
assert_contains "$HELP_OUT" 'opencode and local refuse repositories' 'help says which engines refuse client repositories'
assert_contains "$HELP_OUT" '--allow-client does not change that' 'help says --allow-client does not open them'

printf 'ok - %s checks passed\n' "$checks"
