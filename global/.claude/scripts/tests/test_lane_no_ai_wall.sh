#!/usr/bin/env bash
# The no-AI wall at the lane launcher (issue 228): every engine, claude and --console included, is refused when the folder, an --add-dir or the
# prompt file sits under a listed path, --allow-client does not override it, and --clean-room <scratch> is allowed only when the scratch folder and
# prompt file match nothing and the prompt text names no listed path. Fake folders, a fake HOME and a fake tmux; nothing live is touched.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"
SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-noai.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"
WALL="$TMP/wall/clientA"; OPEN="$TMP/open"; SCRATCH="$TMP/scratch"
mkdir -p "$BIN" "$LANES" "$WALL" "$OPEN" "$SCRATCH" "$HOME_T/.config/afa"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) exit 0 ;;
  capture-pane) printf 'ready\n' ;;
  send-keys) [ "${5:-}" = Enter ] && printf "%s\n" "${4:-}" >>"$FAKE_KEYS" || true ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"
KEYS="$TMP/keys.log"; : >"$KEYS"
PF="$TMP/paths.txt"; printf '%s\n' "$WALL" >"$PF"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lists() {  # an engine whose output cannot be masked needs the client lists to start; the Claude cases here run without them, as before
  mkdir -p "$HOME_T/repos/hub"
  case " $* " in
    *" --engine codex "*|*" --engine copilot "*|*" --engine agy "*|*" --engine opencode "*|*" --engine local "*) : >"$HOME_T/repos/hub/client-senders.tsv"; : >"$HOME_T/repos/hub/client-repos.txt" ;;
    *) rm -f "$HOME_T/repos/hub/client-senders.tsv" "$HOME_T/repos/hub/client-repos.txt" ;;
  esac
}
lane() { lists "$@"; set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" NO_AI_PATHS_FILE="${LIST:-$PF}" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
refused() { [ "$LAST_RC" != 0 ] || fail "$1 (it started: $LAST_OUT)"; has "$LAST_OUT" "no-AI list" "$1 names the list"; }

printf 'Ordinary mission.\n' >"$TMP/p.md"
printf 'Work in %s please.\n' "$WALL" >"$TMP/p-names.md"
printf 'Prompt file that itself is listed.\n' >"$WALL/prompt.md"

# 1. The folder is listed: claude, --console and agy are all refused, under --dry-run too.
lane --dry-run w1 "$WALL" sonnet "$TMP/p.md"; refused "claude in a listed folder"
lane --dry-run --console w1 "$WALL" sonnet "$TMP/p.md"; refused "--console in a listed folder"
lane --dry-run --engine agy w1 "$WALL" sonnet "$TMP/p.md"; refused "agy in a listed folder"
lane --dry-run --engine codex w1 "$WALL" sonnet "$TMP/p.md"; refused "codex in a listed folder"
lane --dry-run --engine local w1 "$WALL" sonnet "$TMP/p.md"; refused "local in a listed folder"
has "$LAST_OUT" "(entry 1)" "the refusal names the list entry by number only"

# 2. A folder under a listed one, --allow-client does not override.
mkdir -p "$WALL/sub"
lane --dry-run --allow-client w1 "$WALL/sub" sonnet "$TMP/p.md"; refused "a subfolder, with --allow-client"
lane --dry-run --allow-client --engine agy w1 "$WALL" sonnet "$TMP/p.md"; refused "agy with --allow-client"
lane --dry-run --allow-client --engine local w1 "$WALL" sonnet "$TMP/p.md"; refused "local with --allow-client"

# 3. --add-dir and the prompt file count too.
lane --dry-run --add-dir "$WALL" w2 "$OPEN" sonnet "$TMP/p.md"; refused "a listed --add-dir"
lane --dry-run w2 "$OPEN" sonnet "$WALL/prompt.md"; refused "a listed prompt file"

# 4. An ordinary folder starts, with the wall on.
lane --dry-run w3 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "an unlisted folder starts ($LAST_OUT)"; ok

# 5. --clean-room: the lane works in the scratch folder, not in <dir>.
lane --dry-run --clean-room "$SCRATCH" w4 "$WALL" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a clean room starts ($LAST_OUT)"; ok
has "$LAST_OUT" "clean room: the lane works in $SCRATCH" "the clean room says where the lane works"
lane --dry-run --clean-room "$WALL" w4 "$OPEN" sonnet "$TMP/p.md"; [ "$LAST_RC" != 0 ] || fail "a listed scratch folder is refused"; ok
lane --dry-run --clean-room "$SCRATCH" w4 "$OPEN" sonnet "$TMP/p-names.md"
[ "$LAST_RC" != 0 ] || fail "a prompt naming a listed path is refused in a clean room"; ok
has "$LAST_OUT" "prompt text names a path" "the prompt-text refusal says why"
lane --dry-run --clean-room "$SCRATCH" w4 "$OPEN" sonnet "$WALL/prompt.md"; [ "$LAST_RC" != 0 ] || fail "a listed prompt file is refused in a clean room"; ok
lane --dry-run --clean-room "$SCRATCH" --add-dir "$WALL" w4 "$OPEN" sonnet "$TMP/p.md"; [ "$LAST_RC" != 0 ] || fail "a listed --add-dir is refused in a clean room"; ok
lane --dry-run --clean-room "$TMP/nonexistent" w4 "$OPEN" sonnet "$TMP/p.md"; [ "$LAST_RC" != 0 ] || fail "a missing scratch folder is refused"; ok
lane --dry-run --clean-room w4 "$OPEN" sonnet "$TMP/p.md"; [ "$LAST_RC" != 0 ] || fail "--clean-room swallowing the lane name is not a start"; ok

# 6. A missing list means the wall is off; an unreadable one refuses everything.
LIST="$TMP/absent.txt" lane --dry-run w5 "$WALL" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "with no list the wall is off ($LAST_OUT)"; ok
printf 'not a path\n' >"$TMP/bad.txt"
LIST="$TMP/bad.txt" lane --dry-run w5 "$OPEN" sonnet "$TMP/p.md"; [ "$LAST_RC" != 0 ] || fail "an unreadable list refuses every start"; ok

# 7. --clean-room is for starting a lane only.
lane --dry-run --clean-room "$SCRATCH" --resume w3; [ "$LAST_RC" != 0 ] || fail "--clean-room with --resume is refused"; ok

# 8. The helper comes from the wall's own folder under HOME, by absolute path; the checkout's mirror is only the fallback, and with neither the launcher refuses.
mkdir -p "$HOME_T/.claude/no-ai-wall"
printf 'no_ai_wall_paths_hit() { return 0; }\nno_ai_wall_text_hit() { return 0; }\n' >"$HOME_T/.claude/no-ai-wall/no_ai_wall.sh"
lane --dry-run w6 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" != 0 ] || fail "the helper in ~/.claude/no-ai-wall is the one that decides (a refuse-all stand-in did not refuse: $LAST_OUT)"; ok
rm -f "$HOME_T/.claude/no-ai-wall/no_ai_wall.sh"
lane --dry-run w6 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "with no home copy the checkout's mirror is used ($LAST_OUT)"; ok
# a lane.sh copied away from its repo mirror, with no helper under HOME either: refused, never started without the wall
mkdir -p "$TMP/lonely/scripts"; cp "$SCRIPT" "$TMP/lonely/scripts/lane.sh"
set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" NO_AI_PATHS_FILE="$PF" bash "$TMP/lonely/scripts/lane.sh" --dry-run w7 "$OPEN" sonnet "$TMP/p.md" 2>&1)"; LAST_RC=$?; set -e
[ "$LAST_RC" != 0 ] || fail "with no helper anywhere the launcher must not start ($LAST_OUT)"; ok
has "$LAST_OUT" "no-ai-wall/no_ai_wall.sh is missing" "the refusal says which file is missing"

# 9. A prompt that asks to search ~/repos/hub as a whole gets one warning line naming the walled path inside it (28 Nov 2026: the hub's own prompt told
# yusuf-estimate to search ~/repos/hub and the wall refused the lane mid-run). A warning only: the start is not refused. Other list lines are never printed.
mkdir -p "$HOME_T/repos/hub/private" "$HOME_T/repos/hub/rules"
HUBLIST="$TMP/hub-paths.txt"; printf '%s\n%s\n' "$WALL" "$HOME_T/repos/hub/private" >"$HUBLIST"
printf 'Please search ~/repos/hub for the estimate rows.\n' >"$TMP/hs-tilde.md"
printf 'Use grep -r on %s/repos/hub to find them.\n' "$HOME_T" >"$TMP/hs-abs.md"
printf 'Find it somewhere in $HOME/repos/hub/ and report.\n' >"$TMP/hs-slash.md"
printf 'Read ~/repos/hub/rules/engines.md and search ~/repos/hub/rules/ for budgets.\n' >"$TMP/hs-named.md"
printf 'The hub (~/repos/hub) decides what ships.\n' >"$TMP/hs-noverb.md"
printf 'Search ~/repos/hub-old for it.\n' >"$TMP/hs-lookalike.md"
LIST="$HUBLIST" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-tilde.md"
[ "$LAST_RC" = 0 ] || fail "a hub-search prompt only warns, it does not refuse ($LAST_OUT)"; ok
has "$LAST_OUT" "warning: this prompt asks to search ~/repos/hub as a whole" "the ~/ form is warned about"
has "$LAST_OUT" "$HOME_T/repos/hub/private" "the warning names the walled path inside the hub folder"
hasnt "$LAST_OUT" "$WALL" "the warning prints no other line of the list"
has "$LAST_OUT" "name the files" "the warning suggests naming the files"
[ "$(printf '%s\n' "$LAST_OUT" | grep -c '^warning: this prompt asks to search')" = 1 ] || fail "exactly one warning line"; ok
LIST="$HUBLIST" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-abs.md"; has "$LAST_OUT" "walled path" "the absolute form is warned about"
LIST="$HUBLIST" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-slash.md"; has "$LAST_OUT" "walled path" "the \$HOME form with a trailing slash is warned about"
for hs in named noverb lookalike; do
  LIST="$HUBLIST" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-$hs.md"
  [ "$LAST_RC" = 0 ] || fail "hs-$hs starts ($LAST_OUT)"; ok
  hasnt "$LAST_OUT" "warning: this prompt asks to search" "hs-$hs (named files, no search word, or another folder) is not warned about"
done
# no walled path inside the hub folder: nothing to warn about; no list at all: nothing either
LIST="$PF" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-tilde.md"; hasnt "$LAST_OUT" "warning: this prompt asks to search" "a list with nothing inside the hub folder gives no warning"
LIST="$TMP/absent.txt" lane --dry-run w8 "$OPEN" sonnet "$TMP/hs-tilde.md"; hasnt "$LAST_OUT" "warning: this prompt asks to search" "no list gives no warning"

# 10. The OS lock (install_wall_lock.py): a complete locked wall folder is read first, then the home copy, then the repo's mirror. lane.sh names the locked folder
#     by a fixed path (no variable a session could set), so the test runs a copy of the tree whose one such line names a made-up folder. Each wall folder holds
#     the real helper plus a marker line saying which copy was sourced.
SRC_TREE="$(dirname "$SCRIPT")/.."
TREE="$TMP/tree"; mkdir -p "$TREE/scripts"
for f in "$SRC_TREE/scripts/"*; do case "$(basename "$f")" in tests|__pycache__) ;; *) cp -R "$f" "$TREE/scripts/" ;; esac; done  # cp -R: the room's user namespace cannot keep owners
cp -R "$SRC_TREE/no-ai-wall" "$SRC_TREE/hooks" "$TREE/"; rm -rf "$TREE/no-ai-wall/tests" "$TREE/hooks/tests" "$TREE/no-ai-wall/__pycache__" "$TREE/hooks/__pycache__"
LOCKED_T="$TMP/locked-wall"
[ "$(grep -c '^NO_AI_WALL_SH="/usr/local/lib/afa-wall/no_ai_wall.sh"' "$TREE/scripts/lane.sh")" = 1 ] || fail "lane.sh names the locked wall folder on exactly one line"; ok
sed -i "s|^NO_AI_WALL_SH=\"/usr/local/lib/afa-wall/no_ai_wall.sh\"|NO_AI_WALL_SH=\"$LOCKED_T/no_ai_wall.sh\"|" "$TREE/scripts/lane.sh"
mk_wall_copy() {  # mk_wall_copy <folder> <marker>
  mkdir -p "$1"
  cp "$SRC_TREE/no-ai-wall/no_ai_wall.sh" "$SRC_TREE/no-ai-wall/no_ai_wall.py" "$SRC_TREE/hooks/secret_resolve.py" "$1/"
  printf 'echo "WALL-COPY-SOURCED %s" >&2\n' "$2" >>"$1/no_ai_wall.sh"
}
OLD_SCRIPT="$SCRIPT"; SCRIPT="$TREE/scripts/lane.sh"
mk_wall_copy "$LOCKED_T" locked
mk_wall_copy "$HOME_T/.claude/no-ai-wall" home
lane --dry-run w10 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "lane starts with a locked wall folder ($LAST_OUT)"; ok
has "$LAST_OUT" "WALL-COPY-SOURCED locked" "the locked wall folder is read when both it and the home copy exist"
hasnt "$LAST_OUT" "WALL-COPY-SOURCED home" "the home copy is not read when the locked folder exists"
rm -rf "$LOCKED_T"
lane --dry-run w10 "$OPEN" sonnet "$TMP/p.md"
has "$LAST_OUT" "WALL-COPY-SOURCED home" "with no locked folder the home copy is read, as before"
hasnt "$LAST_OUT" "WALL-COPY-SOURCED locked" "the locked marker appears only for the locked folder"
rm -rf "$HOME_T/.claude/no-ai-wall"; mk_wall_copy "$LOCKED_T" locked
lane --dry-run w10 "$OPEN" sonnet "$TMP/p.md"
has "$LAST_OUT" "WALL-COPY-SOURCED locked" "the locked folder alone is enough once ~/.claude/no-ai-wall is gone"
lane --dry-run w10 "$WALL" sonnet "$TMP/p.md"; refused "the locked copy still refuses a listed folder"
rm -rf "$LOCKED_T"
lane --dry-run w10 "$WALL" sonnet "$TMP/p.md"; refused "the repo mirror still refuses a listed folder with no locked or home copy"
SCRIPT="$OLD_SCRIPT"

# 11. --read-dir (local only): a LOCAL lane may read a listed folder, or one under it, read-only; no hosted engine may, and nothing else changes.
#     The folders are fixtures under the test's temp folder with the fake list above; no real call or meeting file is read or copied.
mkdir -p "$WALL/calls/2026-12-15-sysadmin"
lane --dry-run --engine local --read-dir "$WALL/calls/2026-12-15-sysadmin" r1 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a local lane may read a folder under a listed one ($LAST_OUT)"; ok
has "$LAST_OUT" "LOCAL_LANE_READ_DIRS=$WALL/calls/2026-12-15-sysadmin" "the local lane is handed the listed folder to read"
lane --dry-run --engine local --read-dir "$WALL" r1 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a local lane may read the listed folder itself ($LAST_OUT)"; ok
lane --dry-run --engine local --read-dir "$WALL/calls" --read-dir "$OPEN" r1 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" != 0 ] || fail "an unlisted folder outside ~/repos is still refused for a local lane, even beside a listed one ($LAST_OUT)"; ok
has "$LAST_OUT" "must be under ~/repos or the lane scratch folder" "the refusal for the unlisted folder says why"
lane --dry-run --engine local --read-dir "$TMP/wall" r1 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" != 0 ] || fail "the folder ABOVE a listed one is not readable: only what the list names ($LAST_OUT)"; ok
lane --dry-run --engine local r1 "$WALL/calls" sonnet "$TMP/p.md"; refused "a local lane may read a listed folder but not work in it"
lane --dry-run --engine local --add-dir "$WALL/calls" r1 "$OPEN" sonnet "$TMP/p.md"; refused "--add-dir on a listed folder is still refused for local"
LIST="$TMP/bad.txt" lane --dry-run --engine local --read-dir "$WALL/calls" r2 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" != 0 ] || fail "an unreadable list does not open a read folder ($LAST_OUT)"; ok
LIST="$TMP/absent.txt" lane --dry-run --engine local --read-dir "$WALL/calls" r2 "$OPEN" sonnet "$TMP/p.md"
[ "$LAST_RC" != 0 ] || fail "with no list at all the folder is just a folder outside ~/repos, and is refused ($LAST_OUT)"; ok
for eng in claude codex copilot agy opencode; do
  lane --dry-run --allow-client --engine "$eng" --read-dir "$WALL/calls" "r-$eng" "$OPEN" sonnet "$TMP/p.md"
  [ "$LAST_RC" != 0 ] || fail "$eng must refuse --read-dir on a listed folder ($LAST_OUT)"; ok
  has "$LAST_OUT" "only for --engine local" "$eng refuses --read-dir for a listed folder"
  lane --dry-run --allow-client --engine "$eng" --read-dir "$TMP/wall" "r-above-$eng" "$OPEN" sonnet "$TMP/p.md"
  [ "$LAST_RC" != 0 ] || fail "$eng must refuse --read-dir on the folder above a listed one ($LAST_OUT)"; ok
  lane --dry-run --allow-client --engine "$eng" --add-dir "$WALL/calls" "r-add-$eng" "$OPEN" sonnet "$TMP/p.md"; refused "$eng with a listed --add-dir"
  lane --dry-run --allow-client --engine "$eng" "r-dir-$eng" "$WALL/calls" sonnet "$TMP/p.md"; refused "$eng started in a listed folder"
done

echo "all $checks checks passed"
