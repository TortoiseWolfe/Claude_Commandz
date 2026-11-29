#!/usr/bin/env bash
# Tests for lane.sh's prompt-copy path fix (29 Oct 2026 token study item 6: 20 results in 11 sessions had a lane writing report.md to the
# folder its prompt was copied from). When the prompt file sits in another lane folder, lane.sh replaces every mention of that folder in the
# copy with the new lane's folder and prints how many it replaced. A fake HOME and a fake tmux hold everything: nothing here touches a live lane.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
# The CI machine has no claude, agy or codex program; the engine check (test_lane_engine_check.sh) is tested on its own.
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-repath.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"; WORK="$HOME_T/repos/proj"
mkdir -p "$BIN" "$WORK" "$LANES"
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
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }

OLD="$LANES/2026-11-27-oldwork"
mkdir -p "$OLD"
cat >"$OLD/prompt.md" <<EOF
# Lane oldwork
Write your report to $OLD/report.md and read $OLD/handoff.md.
A sibling lane keeps $OLD-2/report.md and must stay as it is.
Finished: $OLD.
EOF
TODAY="$(date +%F)"
NEW="$LANES/$TODAY-newwork"

# 1. A dry run says how many mentions it would replace, and writes nothing.
lane --dry-run newwork "$WORK" sonnet "$OLD/prompt.md"
[ "$LAST_RC" = 0 ] || fail "the dry run works ($LAST_OUT)"; ok
has "$LAST_OUT" "would replace 3 mention(s) of $OLD with $NEW" "the dry run counts three mentions"
[ ! -e "$NEW" ] || fail "a dry run makes no folder"; ok

# 2. A real start copies the prompt with the new folder in it, prints the count, and leaves the longer sibling name alone.
lane newwork "$WORK" sonnet "$OLD/prompt.md"
[ "$LAST_RC" = 0 ] || fail "the start works ($LAST_OUT)"; ok
has "$LAST_OUT" "prompt copy: replaced 3 mention(s) of $OLD with $NEW" "the start says how many it replaced"
copy="$(cat "$NEW/prompt.md")"
has "$copy" "Write your report to $NEW/report.md and read $NEW/handoff.md." "report and hand-off paths now name the new folder"
has "$copy" "Finished: $NEW." "a mention at the end of a sentence is replaced"
has "$copy" "$OLD-2/report.md" "a folder whose name only starts with the old one is not touched"
hasnt "$(printf '%s' "$copy" | sed "s|$OLD-2|X|g")" "$OLD" "no other mention of the old folder is left"
grep -qF "$OLD/report.md" "$OLD/prompt.md" || fail "the source prompt still names its own folder"; ok

# 3. A prompt outside the lanes folder is copied as it is: its folder is not a lane folder, so nothing is replaced.
printf 'Work in %s and look in %s/data.\n' "$TMP" "$TMP" >"$TMP/plain.md"
lane plain "$WORK" sonnet "$TMP/plain.md"
[ "$LAST_RC" = 0 ] || fail "a plain start works ($LAST_OUT)"; ok
hasnt "$LAST_OUT" "prompt copy:" "no count is printed for a prompt outside a lane folder"
has "$(cat "$LANES/$TODAY-plain/prompt.md")" "Work in $TMP and look in $TMP/data." "the copy keeps its paths"

# 4. A prompt already in the lane's own folder is not copied, so nothing is replaced.
mkdir -p "$LANES/$TODAY-self"
printf 'Report to %s/report.md\n' "$LANES/$TODAY-self" >"$LANES/$TODAY-self/prompt.md"
lane self "$WORK" sonnet "$LANES/$TODAY-self/prompt.md"
[ "$LAST_RC" = 0 ] || fail "a start from the lane's own folder works ($LAST_OUT)"; ok
hasnt "$LAST_OUT" "prompt copy:" "a prompt already in the lane's folder is not repathed"

# 5. A restart with a prompt from another lane folder stores the restart note with the new folder in it.
printf 'Restart note. Look in %s/report.md\n' "$OLD" >"$OLD/restart.md"
lane --restart newwork "$WORK" sonnet "$OLD/restart.md"
[ "$LAST_RC" = 0 ] || fail "the restart works ($LAST_OUT)"; ok
has "$LAST_OUT" "prompt copy: replaced 1 mention(s) of $OLD with $NEW" "the restart note is repathed too"
note="$(cat "$NEW"/prompt-*.md)"
has "$note" "Look in $NEW/report.md" "the restart note names the new folder"

printf 'ok: %s checks\n' "$checks"
