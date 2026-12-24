#!/usr/bin/env bash
# Tests for lane.sh --add-dir and local-only --read-dir. The options repeat, are kept in their index columns so restarts and resumes retain
# them, and --status shows them. A fake HOME and a fake tmux that logs what is typed hold everything: nothing here touches a live lane.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/../lane_read_dir_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
# The CI machine has no claude, agy or codex program; the engine check (test_lane_engine_check.sh) is tested on its own.
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-adddir.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"; WORK="$HOME_T/repos/proj"
STREAM="$HOME_T/repos/stream folder"; OTHER="$HOME_T/repos/other"; SECRET_ROOT="$TMP/credential-root"
mkdir -p "$BIN" "$WORK" "$LANES" "$STREAM" "$OTHER" "$SECRET_ROOT/.ssh" "$HOME_T/repos/readable-repo" "$HOME_T/Documents"
mkdir -p "$HOME_T/.claude" "$HOME_T/.config" "$HOME_T/.gnupg" "$HOME_T/.aws" "$HOME_T/repos/readable-repo"
ln -s "$SECRET_ROOT/.ssh" "$HOME_T/.ssh"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) [ -n "${FAKE_WINDOWS:-}" ] && printf '%s\n' $FAKE_WINDOWS; exit 0 ;;
  capture-pane) printf 'ready\n' ;;
  send-keys) [ "${5:-}" = Enter ] && printf "%s\n" "${4:-}" >>"$FAKE_KEYS" || true ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"
KEYS="$TMP/keys.log"; : >"$KEYS"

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
lane() { lists "$@"; set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
ad_of() { awk -F'\t' -v n="$1" '$2==n{r=$15} END{print r}' "$LANES/index.tsv"; }
rd_of() { awk -F'\t' -v n="$1" '$2==n{r=$16} END{print r}' "$LANES/index.tsv"; }
last_cmd() { tail -n 1 "$KEYS"; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }

printf 'Mission one.\n' >"$TMP/p1.md"
printf 'Restart note.\n' >"$TMP/p2.md"

# 1. Two --add-dir options: both reach claude, before the other flags, the prompt stays last; the row holds them as a colon list.
lane --add-dir "$STREAM" --add-dir "$OTHER" bw "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a start with two --add-dir works ($LAST_OUT)"; ok
c="$(last_cmd)"
has "$c" "--add-dir $(printf %q "$STREAM") --add-dir $OTHER " "both folders go to claude, each before a flag"
has "$c" "$LANES/$(date +%F)-bw" "the hand-off folder is still added"
[ "$(ad_of bw)" = "$STREAM:$OTHER" ] || fail "column 15 holds both folders, got $(ad_of bw)"; ok
case "$c" in *'follow'*'it.'*) ok ;; *) fail "the fixed message naming the prompt file is still the last argument: $c" ;; esac

# 2. No option: nothing extra, column 15 is "-".
lane plain "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a plain start works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" "$STREAM" "a plain start adds no folder"
[ "$(ad_of plain)" = - ] || fail "column 15 is - without the option, got $(ad_of plain)"; ok

# 3. Bad paths are refused, and --equals form works.
lane --add-dir "$TMP/nope" bad "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "no such folder" "a missing folder is refused"
mkdir -p "$TMP/a:b"
lane --add-dir "$TMP/a:b" bad "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "may not hold a colon" "a path with a colon is refused"
lane --add-dir="$OTHER" eq "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] && [ "$(ad_of eq)" = "$OTHER" ] || fail "--add-dir=<path> works ($LAST_OUT)"; ok

# 4. A dry run shows the folders and writes no row.
cp "$LANES/index.tsv" "$TMP/index.before"
lane --dry-run --add-dir "$OTHER" dry "$WORK" sonnet "$TMP/p1.md"
has "$LAST_OUT" "--add-dir\\ $OTHER" "the dry run shows the extra folder (the dry run prints the command quoted)"
cmp -s "$LANES/index.tsv" "$TMP/index.before" || fail "a dry run adds no index row"; ok

# 5. Other engines take it on their command lines (the folder is also what a restart passes on).
for eng in codex copilot agy; do
  lane --dry-run --allow-client --engine "$eng" --add-dir "$OTHER" "e-$eng" "$WORK" sonnet "$TMP/p1.md"
  case "$LAST_OUT" in *"--add-dir $OTHER"*|*"--add-dir\\ $OTHER"*) ok ;; *) fail "$eng gets --add-dir: $LAST_OUT" ;; esac
done

# 5b. Local lanes get read-only folders through LOCAL_LANE_READ_DIRS, keep them on restart, and refuse them for other engines.
lane --engine local --read-dir "$STREAM" --read-dir "$OTHER" loc "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a local lane with read-only folders starts ($LAST_OUT)"; ok
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$(printf %q "$STREAM:$OTHER") " "local receives the colon list as LOCAL_LANE_READ_DIRS"
[ "$(rd_of loc)" = "$STREAM:$OTHER" ] || fail "column 16 holds local read folders, got $(rd_of loc)"; ok
lane --restart --engine local loc "$WORK" sonnet "$TMP/p2.md"
[ "$LAST_RC" = 0 ] || fail "a local restart works ($LAST_OUT)"; ok
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$(printf %q "$STREAM:$OTHER") " "a local restart keeps the recorded read folders"
[ "$(rd_of loc)" = "$STREAM:$OTHER" ] || fail "a local restart keeps column 16, got $(rd_of loc)"; ok
READ_LATER="$HOME_T/repos/read-later"
mkdir -p "$READ_LATER"
lane --restart --engine local --read-dir "$READ_LATER" loc "$WORK" sonnet "$TMP/p2.md"
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$(printf %q "$STREAM:$OTHER:$READ_LATER") " "a local restart merges a new read folder"
[ "$(rd_of loc)" = "$STREAM:$OTHER:$READ_LATER" ] || fail "a local restart records the merged folders, got $(rd_of loc)"; ok
LOCAL_LANE_READ_DIRS="$OTHER" lane --engine local ambient "$WORK" sonnet "$TMP/p1.md"
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS='\\'''\\''" "a local lane without --read-dir does not inherit an unrecorded ambient read grant"
lane --dry-run --engine copilot --read-dir "$OTHER" no-read "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "only for --engine local" "--read-dir is refused for another engine"
lane --dry-run --engine local --add-dir "$OTHER" local-add "$WORK" sonnet "$TMP/p1.md"
has "$LAST_OUT" "use --read-dir" "--add-dir with a local engine names --read-dir in its warning"

# 5c. Read-only grants refuse system roots, the home and its ancestors, and credential folders even through symlinks.
for protected in / /etc /root /mnt /usr /var; do
  [ -d "$protected" ] || fail "expected protected system folder exists: $protected"
  lane --dry-run --engine local --read-dir "$protected" deny-system "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] && has "$LAST_OUT" "refusing read folder" "--read-dir refuses system root $protected"
done
for protected in "$HOME_T" "$TMP"; do
  lane --dry-run --engine local --read-dir "$protected" "deny-home-${protected##*/}" "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] && has "$LAST_OUT" "refusing read folder" "--read-dir refuses home folder/ancestor $protected"
done
for credential in .ssh .claude .config .gnupg .aws .kube .docker .local .password-store .azure .terraform.d .mozilla; do
  [ "$credential" = .ssh ] || mkdir -p "$HOME_T/$credential"
  lane --dry-run --engine local --read-dir "$HOME_T/$credential" "deny-${credential#.}" "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] && has "$LAST_OUT" "refusing read folder" "--read-dir refuses protected home folder $credential"
done
lane --dry-run --engine local --read-dir "$SECRET_ROOT" deny-credential-parent "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "refusing read folder" "--read-dir refuses a folder containing a symlinked credential folder"
ln -s "$HOME_T/.ssh" "$TMP/ssh-alias"
lane --dry-run --engine local --read-dir "$TMP/ssh-alias" deny-credential-alias "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "refusing read folder" "--read-dir refuses a symlink to a protected credential folder"
lane --engine local --read-dir "$HOME_T/repos/readable-repo" repo-read "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a repository folder under ~/repos is allowed ($LAST_OUT)"; ok
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$HOME_T/repos/readable-repo " "a repository under ~/repos reaches the local lane"
normalized="$(HOME="$HOME_T" TMPDIR="$TMP" lane_read_dir_normalize "$HOME_T/repos/readable-repo")"
[ "$normalized" = "$HOME_T/repos/readable-repo" ] || fail "the read-dir guard accepts a repo under ~/repos, got $normalized"; ok
if refused="$(HOME="$HOME_T" TMPDIR="$TMP" lane_read_dir_normalize "$HOME_T/Documents" 2>&1)"; then
  fail "the read-dir guard refuses folders outside its allowed roots"
fi
has "$refused" "must be under ~/repos or the lane scratch folder" "the read-dir guard refuses ~/Documents"

# 5d. A folder on the no-AI list (call notes, the kind kept under ~/meetings) is readable by a LOCAL lane only. The fixture is a temp folder, outside
# ~/repos and the scratch folder, with a fake list; no real call file is read or copied. The reader is the wall's own (no_ai_wall.sh).
CALLS="$TMP/meetings/chattanooga-digital"; LISTED="$CALLS/2026-12-15-sysadmin"
mkdir -p "$LISTED/notes"
printf 'fixture text, not a real call\n' >"$LISTED/notes/fixture.txt"
NOAI_LIST="$TMP/no-ai-paths.txt"; printf '%s\n' "$LISTED" >"$NOAI_LIST"
WALL_SH="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../no-ai-wall" && pwd -P)/no_ai_wall.sh"
normalize_with_list() {  # <list file> <folder> [engine]: the guard's answer with the wall's reader loaded and that list in force
  ( export HOME="$HOME_T" TMPDIR="$TMP" NO_AI_PATHS_FILE="$1" NO_AI_QUIET=1; . "$WALL_SH"; lane_read_dir_normalize "$2" ${3:+"$3"} ) 2>&1
}
set +e
got="$(normalize_with_list "$NOAI_LIST" "$LISTED" local)"; rc=$?
[ "$rc" = 0 ] && [ "$got" = "$LISTED" ] || fail "a local lane may read a folder on the no-AI list (rc $rc: $got)"; ok
got="$(normalize_with_list "$NOAI_LIST" "$LISTED/notes" local)"; rc=$?
[ "$rc" = 0 ] && [ "$got" = "$LISTED/notes" ] || fail "a local lane may read a folder under a listed one (rc $rc: $got)"; ok
for eng in "" claude codex copilot agy opencode; do
  got="$(normalize_with_list "$NOAI_LIST" "$LISTED" $eng)"; rc=$?
  [ "$rc" != 0 ] || fail "the guard refuses a no-AI folder for engine '${eng:-none named}' (it accepted it)"
  has "$got" "must be under ~/repos or the lane scratch folder" "the guard refuses a no-AI folder for engine '${eng:-none named}'"
done
got="$(normalize_with_list "$NOAI_LIST" "$TMP/meetings" claude)"; rc=$?
[ "$rc" != 0 ] || fail "a hosted engine still refuses the meetings folder itself"; ok
got="$(normalize_with_list "$NOAI_LIST" "$TMP/meetings" local)"; rc=$?
[ "$rc" != 0 ] || fail "local does not read the folder above the listed one: only what the list names"; has "$got" "must be under ~/repos or the lane scratch folder" "local does not read the folder above the listed one: only what the list names"
got="$(normalize_with_list "$NOAI_LIST" "$HOME_T/Documents" local)"; rc=$?
[ "$rc" != 0 ] || fail "local still refuses ~/Documents, a folder outside every allowed root and off the list"; has "$got" "must be under ~/repos or the lane scratch folder" "local still refuses ~/Documents, a folder outside every allowed root and off the list"
printf 'not a path\n' >"$TMP/bad-list.txt"
got="$(normalize_with_list "$TMP/bad-list.txt" "$LISTED" local)"; rc=$?
[ "$rc" != 0 ] || fail "an unreadable list does not make a folder readable ($got)"; ok
got="$(normalize_with_list "$TMP/absent-list.txt" "$LISTED" local)"; rc=$?
[ "$rc" != 0 ] || fail "a missing list does not make a folder readable ($got)"; ok
# The real list names call FILES by glob, never the call's folder. A folder that holds a listed file is readable by a local lane; a sibling
# folder with no listed file in it is not; a hosted engine refuses both.
FILE_LIST="$TMP/no-ai-files.txt"; printf '%s\n' "$CALLS/*/fixture-notes.txt" >"$FILE_LIST"
printf 'fixture text, not a real call\n' >"$LISTED/fixture-notes.txt"
mkdir -p "$CALLS/2026-12-16-other"; printf 'x\n' >"$CALLS/2026-12-16-other/plain.txt"
got="$(normalize_with_list "$FILE_LIST" "$LISTED" local)"; rc=$?
[ "$rc" = 0 ] && [ "$got" = "$LISTED" ] || fail "a local lane may read a folder holding a listed file (rc $rc: $got)"; ok
got="$(normalize_with_list "$FILE_LIST" "$CALLS/2026-12-16-other" local)"; rc=$?
[ "$rc" != 0 ] || fail "a folder with no listed file in it is not readable for local ($got)"; ok
for eng in "" claude codex copilot agy opencode; do
  got="$(normalize_with_list "$FILE_LIST" "$LISTED" $eng)"; rc=$?
  [ "$rc" != 0 ] || fail "a folder holding a listed file is refused for engine '${eng:-none named}'"
  has "$got" "must be under ~/repos or the lane scratch folder" "a folder holding a listed file is refused for engine '${eng:-none named}'"
done
# The namespace case. Inside the lane's wrapper (unshare -Urm) the machine's real root is unmapped, so the wall reader calls its root-owned list copy
# "not owned by root" and answers "listed" for every path, the probe included: the list cannot be asked. The stand-in below is that reader. A folder
# lane.sh checked before the start arrives in LOCAL_LANE_READ_DIRS_CHECKED and passes the list step; nothing else does.
normalize_in_namespace() {  # <vouch list or -> <folder> [engine]
  ( export HOME="$HOME_T" TMPDIR="$TMP"; no_ai_wall_paths_hit() { return 0; }
    [ "$1" = - ] || export LOCAL_LANE_READ_DIRS_CHECKED="$1"
    . "$WALL_SH_GUARD"; lane_read_dir_normalize "$2" ${3:+"$3"} ) 2>&1
}
WALL_SH_GUARD="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)/lane_read_dir_guard.sh"
got="$(normalize_in_namespace - "$LISTED" local)"; rc=$?
[ "$rc" != 0 ] || fail "in the wrapper, with a reader that fails closed and no vouch, the listed folder is refused ($got)"; ok
got="$(normalize_in_namespace "$LISTED" "$LISTED" local)"; rc=$?
[ "$rc" = 0 ] && [ "$got" = "$LISTED" ] || fail "in the wrapper, a folder lane.sh vouched for passes the list step (rc $rc: $got)"; ok
got="$(normalize_in_namespace "$LISTED:$OTHER" "$LISTED" local)"; rc=$?
[ "$rc" = 0 ] && [ "$got" = "$LISTED" ] || fail "a vouch list of several folders vouches for each (rc $rc: $got)"; ok
got="$(normalize_in_namespace "$LISTED" "$LISTED/notes" local)"; rc=$?
[ "$rc" != 0 ] || fail "a vouch is for the exact folder: a folder under it is not vouched ($got)"; ok
got="$(normalize_in_namespace "$LISTED" "$CALLS" local)"; rc=$?
[ "$rc" != 0 ] || fail "a vouch is for the exact folder: the folder above it is not vouched ($got)"; ok
got="$(normalize_in_namespace "$LISTED" "$HOME_T/Documents" local)"; rc=$?
[ "$rc" != 0 ] || fail "a vouch for one folder does not open ~/Documents ($got)"; has "$got" "must be under ~/repos or the lane scratch folder" "a vouch for one folder does not open ~/Documents"
# Every other check still runs on a vouched folder: system folders, the home folder, credential folders.
for protected in /etc /usr "$HOME_T" "$HOME_T/.ssh" "$HOME_T/.claude" "$HOME_T/.config"; do
  [ -d "$protected" ] || continue
  got="$(normalize_in_namespace "$protected" "$protected" local)"; rc=$?
  [ "$rc" != 0 ] || fail "a vouch does not make $protected readable ($got)"; ok
done
# A hosted engine, or none named, ignores the vouch.
for eng in "" claude codex copilot agy opencode; do
  got="$(normalize_in_namespace "$LISTED" "$LISTED" $eng)"; rc=$?
  [ "$rc" != 0 ] || fail "a vouch is ignored for engine '${eng:-none named}' ($got)"
  has "$got" "must be under ~/repos or the lane scratch folder" "a vouch is ignored for engine '${eng:-none named}'"
done
set -e
# Through lane.sh: the local lane starts with the listed folder as a read folder; the same request is refused for each hosted engine.
NOAI_LANE() { NO_AI_PATHS_FILE="$NOAI_LIST" lane "$@"; }
NOAI_LANE --engine local --read-dir "$LISTED" loc-noai "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "lane.sh starts a local lane that reads a folder on the no-AI list ($LAST_OUT)"; ok
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$(printf %q "$LISTED") " "the local lane is handed the no-AI folder as a read folder"
[ "$(rd_of loc-noai)" = "$LISTED" ] || fail "column 16 records the no-AI read folder, got $(rd_of loc-noai)"; ok
NOAI_LANE --restart --engine local loc-noai "$WORK" sonnet "$TMP/p2.md"
[ "$LAST_RC" = 0 ] || fail "a restart keeps reading the no-AI folder ($LAST_OUT)"; ok
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS=$(printf %q "$LISTED") " "a restart keeps the recorded no-AI read folder"
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS_CHECKED=$(printf %q "$LISTED") " "lane.sh vouches, in the start command, for the listed folder it checked"
# The vouch comes only from lane.sh's own check: an ambient value is dropped, and a restart whose folder has left the list vouches for nothing.
LOCAL_LANE_READ_DIRS_CHECKED="$HOME_T/Documents" NOAI_LANE --dry-run --engine local --read-dir "$HOME_T/Documents" loc-ambient "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] || fail "an ambient LOCAL_LANE_READ_DIRS_CHECKED does not open ~/Documents for lane.sh ($LAST_OUT)"; ok
printf '%s\n' "$TMP/some-other-folder" >"$TMP/no-ai-moved.txt"
NO_AI_PATHS_FILE="$TMP/no-ai-moved.txt" lane --restart --engine local loc-noai "$WORK" sonnet "$TMP/p2.md"
has "$(last_cmd)" "LOCAL_LANE_READ_DIRS_CHECKED='\\'''\\''" "a restart whose folder has left the no-AI list vouches for nothing"
NOAI_LANE --dry-run --engine local --read-dir "$CALLS" loc-noai-parent "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] || fail "local refuses the folder above the listed one"; has "$LAST_OUT" "refusing read folder" "local refuses the folder above the listed one"
NOAI_LANE --dry-run --engine local --read-dir "$HOME_T/Documents" loc-docs "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] || fail "lane.sh still refuses ~/Documents for a local lane"; has "$LAST_OUT" "must be under ~/repos or the lane scratch folder" "lane.sh still refuses ~/Documents for a local lane"
NOAI_LANE --dry-run --engine local loc-noai-dir "$LISTED" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] || fail "a local lane may not WORK in a listed folder: only read it"; has "$LAST_OUT" "no-AI list" "a local lane may not WORK in a listed folder: only read it"
for eng in claude codex copilot agy opencode; do
  NOAI_LANE --dry-run --allow-client --engine "$eng" --read-dir "$LISTED" "noai-$eng" "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] || fail "$eng refuses --read-dir on a no-AI folder ($LAST_OUT)"; has "$LAST_OUT" "only for --engine local" "$eng refuses --read-dir on a no-AI folder"
  NOAI_LANE --dry-run --allow-client --engine "$eng" --add-dir "$LISTED" "noai-add-$eng" "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] || fail "$eng refuses --add-dir on a no-AI folder ($LAST_OUT)"; has "$LAST_OUT" "no-AI list" "$eng refuses --add-dir on a no-AI folder"
  NOAI_LANE --dry-run --allow-client --engine "$eng" --read-dir "$CALLS" "noai-parent-$eng" "$WORK" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 1 ] || fail "$eng refuses the meetings folder itself ($LAST_OUT)"; has "$LAST_OUT" "only for --engine local" "$eng refuses the meetings folder itself"
done

# A non-empty request that normalizes to no folders must still produce read-only OpenCode permissions.
LOCAL_BIN="$TMP/local-bin"; LOCAL_HAND="$TMP/local-hand"; SCRATCH="$TMP/claude-$(id -u)"
mkdir -p "$LOCAL_BIN" "$LOCAL_HAND" "$SCRATCH"; chmod 700 "$SCRATCH"
cat >"$LOCAL_BIN/curl" <<'STUB'
#!/usr/bin/env bash
printf '{"models":[{"name":"qwen3:8b-ctx16k"}]}'
STUB
cat >"$LOCAL_BIN/opencode" <<'STUB'
#!/usr/bin/env bash
cp "$OPENCODE_CONFIG" "$STUB_DIR/opencode.json"
STUB
chmod +x "$LOCAL_BIN/curl" "$LOCAL_BIN/opencode"
LOCAL_LANE_READ_DIRS=: HOME="$HOME_T" TMPDIR="$TMP" STUB_DIR="$TMP" PATH="$LOCAL_BIN:/usr/bin:/bin" \
  bash "$(dirname "$SCRIPT")/local_lane.sh" "$WORK" "$LOCAL_HAND" ollama/qwen3:8b-ctx16k "$TMP/p1.md" >"$TMP/local.out" 2>"$TMP/local.err" \
  || fail "a non-empty read-dir request with no normalized folders must not fail open ($(cat "$TMP/local.err"))"
has "$(cat "$TMP/local.out")" "read-only mode" "an empty normalized request still announces read-only mode"
python3 - "$TMP/opencode.json" <<'PY' || fail "an empty normalized request must retain deny-by-default permissions"
import json, sys
with open(sys.argv[1]) as f:
    config = json.load(f)
assert config["permission"]["*"] == "deny"
PY

# 6. --resume keeps the folders; a new --add-dir on the resume is added and recorded.
printf '2026-10-28\tres\t%s\tsonnet\tsubscription\t%s\t%s\tsess-1\t1700000000\thigh\toff\t100\t-\t-\t%s\n' "$WORK" "$LANES/res/prompt.md" "$LANES/res/report.md" "$STREAM" >>"$LANES/index.tsv"
lane --resume res
[ "$LAST_RC" = 0 ] || fail "--resume works ($LAST_OUT)"; ok
has "$(last_cmd)" "--add-dir $(printf %q "$STREAM") " "--resume passes the recorded folder"
lane --resume --add-dir "$OTHER" res
has "$(last_cmd)" "--add-dir $OTHER " "--resume passes a folder given now"
[ "$(ad_of res)" = "$STREAM:$OTHER" ] || fail "--resume records the union, got $(ad_of res)"; ok
lane --resume res
has "$(last_cmd)" "--add-dir $OTHER " "the next --resume still has the added folder"

# 7. --restart keeps them (same day, same folder), and adds a new one.
lane --restart bw "$WORK" sonnet "$TMP/p2.md"
[ "$LAST_RC" = 0 ] || fail "--restart works ($LAST_OUT)"; ok
[ "$(ad_of bw)" = "$STREAM:$OTHER" ] || fail "--restart keeps the folders, got $(ad_of bw)"; ok
has "$(last_cmd)" "--add-dir $(printf %q "$STREAM") " "a restart passes the kept folder"
mkdir -p "$TMP/third"
lane --restart --add-dir "$TMP/third" --add-dir "$STREAM" bw "$WORK" sonnet "$TMP/p2.md"
[ "$(ad_of bw)" = "$STREAM:$OTHER:$TMP/third" ] || fail "--restart adds a new folder once, got $(ad_of bw)"; ok

# 8. --add-dir with a mode that starts nothing is refused.
lane --status --add-dir "$STREAM"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "only applies when starting or resuming" "--add-dir with --status is refused"

# 9. --status shows the folders of a live lane (and shows nothing for a lane without any).
FAKE_WINDOWS="bw plain loc" lane --status
has "$LAST_OUT" "add-dirs:$STREAM:$OTHER:$TMP/third" "--status shows the extra folders"
[ "$(grep -c 'add-dirs:' <<<"$LAST_OUT")" = 1 ] || fail "only the lane with folders shows add-dirs"; ok
has "$LAST_OUT" "read-dirs:$STREAM:$OTHER:$READ_LATER" "--status shows local read-only folders"
[ "$(rd_of loc)" = "$STREAM:$OTHER:$READ_LATER" ] || fail "status preserves column 16, got $(rd_of loc)"; ok

# 8. A recorded folder that is gone by the next start is dropped, not passed on: the engines refuse a missing --add-dir and the lane dies
#    at start (1 Nov 2026, job-replies round 2 on round 1's removed worktree).
rmdir "$TMP/third"
lane --restart bw "$WORK" sonnet "$TMP/p2.md"
[ "$LAST_RC" = 0 ] || fail "--restart with a removed folder still works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" "$TMP/third" "a removed folder is not passed on a restart"
has "$(last_cmd)" "--add-dir $(printf %q "$STREAM") " "the folders that still exist are passed"
[ "$(ad_of bw)" = "$STREAM:$OTHER" ] || fail "the index drops the removed folder, got $(ad_of bw)"; ok
has "$LAST_OUT" "no longer exists: $TMP/third" "the restart says which folder it dropped"
rmdir "$OTHER"
lane --resume res
[ "$LAST_RC" = 0 ] || fail "--resume with a removed folder still works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" "--add-dir $OTHER " "a removed folder is not passed on a resume"

# 10. A lane started in a repo gets that repo's own worktree checkouts (~/repos/.worktrees/<repo>--<topic>) as --add-dir, and nothing else
#     (29 Oct 2026: sh-1414 froze three times on "Read outside the working directories" for files in its own checkout). Another repo's
#     checkouts, a repo whose name merely starts the same, and a folder outside ~/repos get none.
WT="$HOME_T/repos/.worktrees"
# 18 Nov 2026: only checkouts git lists for the repo count, so these are real worktrees of a real repo. proj--stale is the leftover kind: a plain folder with a
# matching name whose .git file points at a checkout that was pruned (it must never become a working directory).
mkdir -p "$WT" "$WT/projx--other" "$WT/elsewhere--c" "$TMP/outside"
G() { git -c user.name=t -c user.email=t@example.test -C "$WORK" "$@"; }
G init -q; G commit -q --allow-empty -m init
G worktree add -q -b ta "$WT/proj--topic-a"; G worktree add -q -b tb "$WT/proj--topic-b"
mkdir -p "$WT/proj--stale"; printf 'gitdir: %s/proj--gone/.git/worktrees/x\n' "$WT" >"$WT/proj--stale/.git"
lane wt "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a start in a repo with checkouts works ($LAST_OUT)"; ok
c="$(last_cmd)"
# 14 Dec 2026: a claude lane gets ~/repos/.worktrees whole (below), which covers every checkout in it, so the checkouts are not listed one by one (one lane carried 110 of
# them, and every recycle recorded them again). The other engines have no such grant and keep one --add-dir per checkout (the codex check further down).
hasnt "$c" "--add-dir $WT/proj--topic-a" "a claude lane does not list each checkout of its repo"
hasnt "$c" "--add-dir $WT/proj--topic-b" "...any of them"
hasnt "$c" "projx--other" "a repo whose name starts the same is not matched"
hasnt "$c" "elsewhere--c" "another repo's checkout is not added"
hasnt "$c" "proj--stale" "a leftover folder that git no longer lists is not added"
# 7 Nov 2026: the hub reversed the old rule "the whole .worktrees folder is never added". A path given to --add-dir must exist, so a worktree the lane makes after
# launch can only be covered by its parent folder; before this every read in one stopped the lane on the "outside the working directories" dialog.
has "$c" "--add-dir $WT " "the .worktrees folder is added, so worktrees made after launch read without the dialog"
[ "$(printf '%s' "$c" | grep -o -- "--add-dir $WT " | wc -l)" = 1 ] || fail "the .worktrees folder is added once ($c)"; ok
has "$c" "$LANES/$(date +%F)-wt" "the hand-off folder is still added"
[ "$(ad_of wt)" = - ] || fail "column 15 holds no checkouts for a claude lane, got $(ad_of wt)"; ok
lane --add-dir "$STREAM" wt2 "$WORK/" sonnet "$TMP/p1.md"
[ "$(ad_of wt2)" = "$STREAM" ] || fail "an explicit --add-dir stays and no checkouts follow it, got $(ad_of wt2)"; ok
mkdir -p "$WORK/sub"
lane wt3 "$WORK/sub" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "--add-dir $WT/proj--topic-a" "a lane started in a folder inside the repo lists no checkout"
has "$(last_cmd)" "--add-dir $WT " "...but gets the whole .worktrees folder"
lane wt4 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "--add-dir $WT/proj--topic-b" "a lane started in a checkout lists no other checkout"
has "$(last_cmd)" "--add-dir $WT " "...but gets the whole .worktrees folder, which covers them"
hasnt "$(last_cmd)" "elsewhere--c" "...and not another repo's"
lane out "$TMP/outside" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] && hasnt "$(last_cmd)" "$WT" "a lane outside ~/repos gets no checkout"
[ "$(ad_of out)" = - ] || fail "column 15 is - outside ~/repos, got $(ad_of out)"; ok
lane --dry-run --allow-client --engine codex dry "$WORK" sonnet "$TMP/p1.md"
has "$LAST_OUT" "$WT/proj--topic-a" "a codex lane, with no .worktrees grant, still gets each checkout of its repo"
has "$LAST_OUT" "$WT/proj--topic-b" "...every one of them"
hasnt "$LAST_OUT" "projx--other" "...and not a repo whose name starts the same"
hasnt "$LAST_OUT" "proj--stale" "...nor a leftover folder git no longer lists"
# a checkout made after the lane started is picked up by --resume, and a removed one is dropped
G worktree add -q -b tl "$WT/proj--late"; G worktree remove --force "$WT/proj--topic-b"
printf '2026-11-04\twtr\t%s\tsonnet\tsubscription\t%s\t%s\tsess-2\t1700000000\thigh\toff\t100\t-\t-\t%s\n' "$WORK" "$LANES/wtr/prompt.md" "$LANES/wtr/report.md" "$WT/proj--topic-a:$WT/proj--topic-b" >>"$LANES/index.tsv"
lane --resume wtr
[ "$LAST_RC" = 0 ] || fail "--resume with a new checkout works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" "--add-dir $WT/proj--late" "--resume lists no checkout made since the start (the .worktrees folder covers it)"
hasnt "$(last_cmd)" "topic-b" "--resume drops a removed checkout"
has "$(last_cmd)" "--add-dir $WT " "--resume still passes the .worktrees folder"
[ "$(ad_of wtr)" = - ] || fail "the recorded checkouts are dropped from the index, got $(ad_of wtr)"; ok
# 18 Nov 2026: a list an older lane.sh recorded can hold a leftover folder that still exists but that git no longer lists; it is dropped from the start line and from column 15
printf '2026-11-04\twts\t%s\tsonnet\tsubscription\t%s\t%s\tsess-3\t1700000000\thigh\toff\t100\t-\t-\t%s\n' "$WORK" "$LANES/wtr/prompt.md" "$LANES/wtr/report.md" "$WT/proj--stale:$WT/proj--topic-a" >>"$LANES/index.tsv"
lane --resume wts
[ "$LAST_RC" = 0 ] || fail "--resume with a recorded leftover folder works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" "proj--stale" "--resume drops a recorded folder that git does not list"
hasnt "$(last_cmd)" "--add-dir $WT/proj--topic-a" "--resume does not list a recorded checkout the .worktrees folder covers"
hasnt "$(ad_of wts)" "proj--stale" "the index row is rewritten without the leftover folder"
# a symlink and a name with a colon are never added (the colon would split the list in column 15)
ln -s "$TMP/outside" "$WT/proj--link"; G worktree add -q -b tc "$WT/proj--co:lon"
lane wtq "$WORK" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "proj--link" "a symlinked checkout is not added"
hasnt "$(last_cmd)" "co:lon" "a checkout with a colon in its name is not added"
rm -f "$WT/proj--link"; G worktree remove --force "$WT/proj--co:lon"
# the HOME of a lane with no ~/repos/.worktrees at all is untouched
rm -rf "$WT"
lane nowt "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] && [ "$(ad_of nowt)" = - ] || fail "no .worktrees folder: nothing added"; ok

# 11. A claude lane also gets the shared read folders (Claude Code's read block is lifted only by a working directory): ~/.claude/state, the Claude temp
# folder, and the main checkout of the repo when the lane runs in a worktree. Computed at each start/resume, never written to column 15; other engines get none.
TMPC="$TMP/tmpdir"; mkdir -p "$TMPC/claude-$(id -u)" "$WT/proj--topic-a" "$WORK"
shared() { lists "$@"; set +e; LAST_OUT="$(HOME="$HOME_T" TMPDIR="$TMPC" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
shared sh1 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "start in a worktree works ($LAST_OUT)"; ok
c="$(last_cmd)"
has "$c" "--add-dir $HOME_T/.claude/state " "the state folder (hub and peer inboxes) is added"
has "$c" "--add-dir $TMPC/claude-$(id -u) " "Claude's temp folder is added"
has "$c" "--add-dir $WORK " "a lane in a worktree gets the repo's main checkout"
has "$c" "--add-dir $WT " "a lane gets ~/repos/.worktrees, so worktrees it makes later read without the dialog (7 Nov 2026)"
[ "$(ad_of sh1)" = - ] || fail "column 15 holds nothing recorded, got $(ad_of sh1)"; ok
shared sh2 "$WORK" sonnet "$TMP/p1.md"
c="$(last_cmd)"
has "$c" "--add-dir $HOME_T/.claude/state " "a lane in the main checkout gets the state folder"
hasnt "$c" "--add-dir $WORK " "...but not its own folder again"
has "$c" "--add-dir $WT " "a lane in the main checkout gets ~/repos/.worktrees too"
shared --add-dir "$HOME_T/.claude/state" sh3 "$WORK" sonnet "$TMP/p1.md"
c="$(last_cmd)"
[ "$(printf '%s' "$c" | grep -o -- "--add-dir $HOME_T/.claude/state " | wc -l)" = 1 ] || fail "a folder already given is not added twice ($c)"; ok
# --resume adds them too, and still records nothing
printf '2026-11-04\tsh4\t%s\tsonnet\tsubscription\t%s\t%s\tsess-4\t1700000000\thigh\toff\t100\t-\t-\t-\n' "$WT/proj--topic-a" "$LANES/sh4/prompt.md" "$LANES/sh4/report.md" >>"$LANES/index.tsv"
shared --resume sh4
[ "$LAST_RC" = 0 ] || fail "--resume works ($LAST_OUT)"; ok
has "$(last_cmd)" "--add-dir $HOME_T/.claude/state " "--resume adds the state folder"
has "$(last_cmd)" "--add-dir $WORK " "--resume adds the main checkout"
has "$(last_cmd)" "--add-dir $WT " "--resume adds ~/repos/.worktrees"
[ "$(ad_of sh4)" = "-" ] || [ "$(ad_of sh4)" = "$WT/proj--topic-a" ] || fail "--resume leaves column 15 to the checkouts, got $(ad_of sh4)"; ok
# the other engines get none of them
for eng in codex agy copilot; do
  shared --dry-run --allow-client --engine "$eng" "sh5-$eng" "$WT/proj--topic-a" sonnet "$TMP/p1.md"
  [ "$LAST_RC" = 0 ] || fail "$eng dry run works ($LAST_OUT)"; ok
  hasnt "$LAST_OUT" "--add-dir $WT " "$eng gets no worktrees folder"; hasnt "$LAST_OUT" "--add-dir $HOME_T/.claude/state " "$eng gets no state folder"; hasnt "$LAST_OUT" "claude-$(id -u)" "$eng gets no temp folder"
done
# a symlink, a missing folder and a folder on the no-AI list are left out
mkdir -p "$HOME_T/.claude/no-ai-wall"
printf 'no_ai_wall_paths_hit() { case "$1" in *claude-*) return 0 ;; *) return 1 ;; esac; }\nno_ai_wall_text_hit() { return 1; }\n' >"$HOME_T/.claude/no-ai-wall/no_ai_wall.sh"
shared sh6 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
c="$(last_cmd)"; hasnt "$c" "claude-$(id -u)" "a folder on the no-AI list is left out"; has "$c" "--add-dir $HOME_T/.claude/state " "...the others stay"
rm -rf "$HOME_T/.claude/no-ai-wall"
rm -rf "$TMPC/claude-$(id -u)"; ln -s "$TMP/outside" "$TMPC/claude-$(id -u)"
shared sh7 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "claude-$(id -u)" "a symlinked temp folder is left out"
rm -f "$TMPC/claude-$(id -u)"
shared sh8 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "claude-$(id -u)" "a missing temp folder is left out"

# the shared folders are not a way around the hub's control files: Edit/Write are denied on them (Bash is unchanged), and the main checkout's .git too
shared sh9 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
c="$(last_cmd)"
has "$c" "--disallowedTools" "a claude lane carries deny rules"
has "$c" "Edit\\(/$HOME_T/.claude/state/lanes/.deny/\\*\\*\\)" "the .deny files cannot be edited"
has "$c" "Edit\\(/$HOME_T/.claude/state/lanes/.rules/\\*\\*\\)" "the .rules files cannot be edited"
has "$c" "Edit\\(/$HOME_T/.claude/state/lanes/index.tsv\\)" "the lane index cannot be edited"
has "$c" "Edit\\(/$WORK/.git/\\*\\*\\)" "the main checkout's .git (hooks) cannot be edited from a worktree lane"
has "$c" "Edit\\(/$WT/\\*/.git\\)" "with the worktrees folder granted, no worktree's .git pointer file can be edited"
# a temp folder others can write to, or one owned by someone else's mode, is left out
mkdir -p "$TMPC/claude-$(id -u)"; chmod 777 "$TMPC/claude-$(id -u)"
shared sh10 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" "--add-dir $TMPC/claude-$(id -u) " "a world-writable temp folder is left out"
chmod 700 "$TMPC/claude-$(id -u)"
shared sh11 "$WT/proj--topic-a" sonnet "$TMP/p1.md"
has "$(last_cmd)" "--add-dir $TMPC/claude-$(id -u) " "a private temp folder is added"

printf 'ok: %s checks\n' "$checks"
