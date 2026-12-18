#!/usr/bin/env bash
# Tests for the lane liveness gate (28 Oct 2026: a lane ran pgrep -f on words from its own prompt and killed its claude process; the pane sat at a
# bare bash prompt for 3 hours while lane.sh --send and --recycle typed two messages into bash). --send and --recycle now type nothing into a pane
# that is not running claude, and lane.sh --pane says what a pane holds (lane_watch.sh uses it). A fake tmux plays the lane; nothing here is live.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-liveness.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; REPO="$TMP/repo"; ST="$TMP/fake"
HAND="$HOME_T/.claude/state/lanes/2026-10-29-lv"; INDEX="$HOME_T/.claude/state/lanes/index.tsv"
SLUG="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$REPO")"; PROJ="$HOME_T/.claude/projects/$SLUG"
mkdir -p "$BIN" "$REPO" "$ST" "$HAND" "$PROJ"
echo 'do the thing' >"$HAND/prompt.md"
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"
echo live-sess >"$ST/cur"

printf '#!/usr/bin/env bash\nexec /bin/sleep 0.02\n' >"$BIN/sleep"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) printf "%s\n" lv-lane ;;
  capture-pane) cat "$FAKE_ST/pane" ;;
  display) [ "${5:-}" = '#{pane_current_command}' ] && printf '%s\n' "${FAKE_PANE_CMD-claude}" ;;
  send-keys)
    printf '%s\n' "${4:-}" >>"$FAKE_ST/keys.log"
    if [ "${4:-}" = -l ]; then printf '%s' "${6:-}" >"$FAKE_ST/pending"
    elif [ "${4:-}" = C-m ] && [ -s "$FAKE_ST/pending" ]; then
      python3 -I - "$FAKE_ST" "$FAKE_PROJ" "$(cat "$FAKE_ST/pending")" <<'PY'
import json, os, sys
st, proj, text = sys.argv[1:4]
open(os.path.join(st, "pending"), "w").close()
cur = open(os.path.join(st, "cur")).read().strip()
with open(os.path.join(proj, cur + ".jsonl"), "a") as f:
    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
PY
    fi ;;
esac
STUB
chmod +x "$BIN/sleep" "$BIN/tmux"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
assert_eq() { [ "$1" = "$2" ] || fail "$3 (expected $2, got $1)"; ok; }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" FAKE_PROJ="$PROJ" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
row() {  # row <name> <billing>
  printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\tlive-sess\t-\thigh\toff\n' "$(date +%F)" "$1" "$REPO" "$2" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
}
row lv-lane subscription
: >"$PROJ/live-sess.jsonl"
RLOG="$HOME_T/.claude/state/lanes/recycle.log"

# --send to a pane at a bare shell: nothing typed, exit 1, "not sent:" on stderr.
for sh in bash zsh sh ''; do
  rm -f "$ST/keys.log"
  FAKE_PANE_CMD="$sh" lane --send lv-lane 'hello there'
  assert_eq "$LAST_RC" 1 "--send to a pane showing '${sh:-nothing}' exits 1"
  assert_contains "$LAST_OUT" "not sent: lv-lane is not running claude (pane shows ${sh:-nothing})" "the refusal says what the pane shows ('${sh:-nothing}')"
  [ ! -e "$ST/keys.log" ] || fail "keys were typed into a '${sh:-nothing}' pane"; ok
done

# --send to a pane running claude (as claude, node, or a version string) goes through and lands in the lane's transcript.
for c in claude node 2.1.40; do
  rm -f "$ST/keys.log"
  FAKE_PANE_CMD="$c" lane --send lv-lane "hello there from $c"
  assert_eq "$LAST_RC" 0 "--send to a pane showing $c proceeds"
  assert_contains "$(cat "$PROJ/live-sess.jsonl")" "hello there from $c" "the text reached the lane's transcript ($c)"
done

# Issue 75: invisible Unicode in the text (zero-width space, joiner, word joiner, byte-order mark, line separator, soft hyphen) is dropped before
# typing, because Claude Code strips it from the input box and leaves the note unsent. Visible text, a tab and an accented letter survive.
rm -f "$ST/keys.log"
FAKE_PANE_CMD=claude lane --send lv-lane "$(printf 'inv\xe2\x80\x8bisible\xe2\x80\x8d note\xe2\x81\xa0 with\xef\xbb\xbf gaps\xe2\x80\xa8 and\xc2\xad soft\tcaf\xc3\xa9')"
assert_eq "$LAST_RC" 0 '--send of text with invisible characters proceeds'
got="$(python3 -I -c 'import json,sys; print(json.loads(open(sys.argv[1]).read().splitlines()[-1])["message"]["content"])' "$PROJ/live-sess.jsonl")"
got="${got% (hub, * Eastern)}"  # --send adds the clock stamp (issue 13)
assert_eq "$got" "$(printf 'invisible note with gaps and soft\tcafé')" 'the transcript holds the text with every invisible character removed'

# --recycle on a bash pane: no keys, exit 1, and a FAILED row in recycle.log (tab format: date, name, FAILED, reason).
rm -f "$ST/keys.log" "$RLOG"
FAKE_PANE_CMD=bash lane --recycle lv-lane
assert_eq "$LAST_RC" 1 '--recycle on a bash pane exits 1'
assert_contains "$LAST_OUT" 'not sent: lv-lane is not running claude (pane shows bash)' '--recycle says why on stderr'
[ ! -e "$ST/keys.log" ] || fail 'a recycle typed into a bash pane'; ok
[ "$(awk -F'\t' '{print $2 "|" $3 "|" $4}' "$RLOG")" = 'lv-lane|FAILED|claude not running (pane shows bash)' ] || fail "recycle.log holds the FAILED row, got: $(cat "$RLOG")"; ok
[ ! -d "$HOME_T/.claude/state/lanes/.recycle-lv-lane.lock" ] || fail 'no recycle lock left behind'; ok

# --pane: claude, dead <cmd>, headless.
FAKE_PANE_CMD=claude lane --pane lv-lane; assert_eq "$LAST_OUT" claude '--pane on a claude pane prints claude'
FAKE_PANE_CMD=bash lane --pane lv-lane; assert_eq "$LAST_OUT" 'dead bash' '--pane on a bash pane prints dead bash'
FAKE_PANE_CMD='' lane --pane lv-lane; assert_eq "$LAST_OUT" 'dead nothing' '--pane on an empty pane prints dead nothing'
lane --pane no-such-lane; assert_eq "$LAST_OUT" '?' '--pane on an unknown lane prints ?'
printf '%s\t%s\t%s\tsonnet\tcodex\t%s\t%s\tx\t-\thigh\toff\n' "$(date +%F)" hl-lane "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
FAKE_PANE_CMD=bash lane --pane hl-lane; assert_eq "$LAST_OUT" headless '--pane on a headless (codex) lane prints headless'

# 5 Nov 2026 (#243): a console --headless lane keeps an out.log in its hand-off folder, and its window drops to bash when the run ends. The
# out.log used to switch the gate off, so --send typed a 9-line brief into bash. The gate now looks at the pane alone.
HAND2="$HOME_T/.claude/state/lanes/2026-11-05-hl2"; mkdir -p "$HAND2"; echo 'brief' >"$HAND2/prompt.md"
printf 'The work is done.\nexit 0\n' >"$HAND2/out.log"
printf '%s\t%s\t%s\tsonnet\tconsole\t%s\t%s\tlive-sess\t-\thigh\toff\n' "$(date +%F)" lv-lane "$REPO" "$HAND2/prompt.md" "$HAND2/report.md" >>"$INDEX"
rm -f "$ST/keys.log"
FAKE_PANE_CMD=bash lane --send lv-lane 'Hub, please do this'
assert_eq "$LAST_RC" 1 '--send to a bash pane exits 1 even when the lane folder holds an out.log'
assert_contains "$LAST_OUT" 'not sent: lv-lane is not running claude (pane shows bash)' 'the refusal names the pane program'
assert_contains "$LAST_OUT" 'hand-off' 'the refusal points to a restart from a hand-off'
[ ! -e "$ST/keys.log" ] || fail 'keys were typed into a bash pane because an out.log existed'; ok
# A live interactive lane whose folder still holds an old out.log is unaffected.
FAKE_PANE_CMD=claude lane --send lv-lane 'hello after old out.log'
assert_eq "$LAST_RC" 0 '--send to a claude pane proceeds with an old out.log in the folder'

# 6 Nov 2026 (#301): a lane first started on opencode failed with "exit 75" in its out.log, then the hub restarted it as a live Claude window in
# the same folder. --status read the old out.log and showed "exit75" for a busy lane (six lanes at 1:39 PM), and --pane said "headless", which
# switched the dead-pane check off. The newest index row decides: a subscription row is a window, whatever the folder holds.
HAND3="$HOME_T/.claude/state/lanes/2026-11-06-stale"; mkdir -p "$HAND3"; echo 'brief' >"$HAND3/prompt.md"
printf 'opencode: free quota exhausted on every provider\nexit 75\n' >"$HAND3/out.log"
printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tlive-sess\t-\thigh\toff\n' "$(date +%F)" lv-lane "$REPO" "$HAND3/prompt.md" "$HAND3/report.md" >>"$INDEX"
printf '%s\n' '⏺ Reading' '✻ Thinking… (12s · esc to interrupt)' '❯ ' >"$ST/pane"
lane --status
assert_contains "$LAST_OUT" 'lv-lane' '--status lists the lane'
assert_not_contains "$LAST_OUT" 'exit75' '--status does not show an old exit code for a live subscription lane'
assert_contains "$LAST_OUT" 'working' '--status shows the busy subscription lane as working'
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"
lane --status
assert_contains "$LAST_OUT" 'idle' '--status shows the quiet subscription lane as idle'
# 9 Dec 2026: coop-mail was mid-turn but --status said "error" because an older "API Error: an image ... could not be processed" sat higher on
# the screen. A spinner plus "esc to interrupt" is a turn running now and wins; an error with nothing running is still an error.
printf '%s\n' 'API Error: an image in the conversation could not be processed' '✢ Puzzling… (2m 46s · thinking)' '❯ ' '  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt' >"$ST/pane"
lane --status
assert_contains "$LAST_OUT" 'working' '--status shows a lane with a live turn as working, whatever older error text is above it'
assert_not_contains "$LAST_OUT" ' error ' '--status does not call a live turn an error'
printf '%s\n' '✢ Puzzling… (2m 46s · thinking)' 'API Error: an image in the conversation could not be processed' '❯ ' >"$ST/pane"
lane --status
assert_contains "$LAST_OUT" ' error ' '--status still shows an error when no turn is running'
FAKE_PANE_CMD=claude lane --pane lv-lane; assert_eq "$LAST_OUT" claude '--pane on a live subscription lane with an old out.log prints claude'
FAKE_PANE_CMD=bash lane --pane lv-lane; assert_eq "$LAST_OUT" 'dead bash' '--pane still sees a dead window when an old out.log is in the folder'
# A console (headless) or engine lane still reads its own out.log.
printf '%s\t%s\t%s\tsonnet\tconsole\t%s\t%s\tlive-sess\t-\thigh\toff\n' "$(date +%F)" lv-lane "$REPO" "$HAND3/prompt.md" "$HAND3/report.md" >>"$INDEX"
lane --status
assert_contains "$LAST_OUT" 'exit75' '--status still shows the exit code of a console (headless) lane'
FAKE_PANE_CMD=bash lane --pane lv-lane; assert_eq "$LAST_OUT" headless '--pane still says headless for a console lane'
# --resume refuses a headless lane, but not a subscription window that only has an old out.log beside its report.
lane --dry-run --resume lv-lane
assert_contains "$LAST_OUT" 'is a headless lane' '--resume still refuses a console lane'
printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tlive-sess\t-\thigh\toff\n' "$(date +%F)" lv-lane "$REPO" "$HAND3/prompt.md" "$HAND3/report.md" >>"$INDEX"
lane --dry-run --resume lv-lane
assert_not_contains "$LAST_OUT" 'is a headless lane' '--resume does not call a subscription lane headless because of an old out.log'

echo "ok - $checks checks passed"
