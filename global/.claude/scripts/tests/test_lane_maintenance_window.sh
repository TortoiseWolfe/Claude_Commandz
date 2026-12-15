#!/usr/bin/env bash
# Tests for the maintenance-window marker (16 Dec 2026, the 3 AM disk compaction): while ~/.claude/state/maintenance-window.json exists and its hard_end
# is in the future, lane.sh refuses to start or resume a lane (exit 75) and lane_watch.sh stops telling idle lanes to start the next item. A marker past
# hard_end, a dry run, --recycle, --send and --status are not held. A fake HOME and a fake tmux hold everything: nothing here touches a live lane.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"

SCRIPTS="$(cd "$(dirname "$0")/.." && pwd -P)"
SCRIPT="$SCRIPTS/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-maint.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"; WORK="$HOME_T/repos/proj"; MARK="$HOME_T/.claude/state/maintenance-window.json"
mkdir -p "$BIN" "$WORK" "$LANES"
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

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
marker() { printf '{"kind":"compaction","reason":"test window","hard_end":"%s"}\n' "$1" >"$MARK"; }
printf 'Mission.\n' >"$TMP/p.md"

# 1. A live marker holds a start and a resume, with the reason in the words, and writes no index row.
marker 2099-01-01T00:00:00-05:00
lane held "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 75 ] || fail "a start during a window exits 75, got $LAST_RC ($LAST_OUT)"; ok
has "$LAST_OUT" "maintenance window is on (compaction, test window" "the refusal names the window"
[ ! -s "$LANES/index.tsv" ] || fail "a held start writes no index row"; ok
lane --resume held
[ "$LAST_RC" = 75 ] || fail "a resume during a window exits 75, got $LAST_RC ($LAST_OUT)"; ok

# 2. A dry run, --status and --send are not held.
lane --dry-run held "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a dry run is not held ($LAST_OUT)"; ok
lane --status
[ "$LAST_RC" != 75 ] || fail "--status is not held"; ok
lane --recycle nosuch
[ "$LAST_RC" != 75 ] || fail "--recycle is not held (a lane must still write its hand-off)"; ok

# 3. A marker past hard_end is ignored, so a forgotten file cannot hold the fleet; so is no marker at all.
marker 2020-01-01T00:00:00-05:00
lane free "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a start after hard_end works ($LAST_OUT)"; ok
rm -f "$MARK"
lane free2 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 0 ] || fail "a start with no marker works ($LAST_OUT)"; ok

# 4. lane_watch.sh's maintenance_window_on says yes only for a live marker (the function is cut out of the script and run on its own).
sed -n '/^maintenance_window_on() {/,/^}/p' "$SCRIPTS/lane_watch.sh" >"$TMP/fn.sh"
[ -s "$TMP/fn.sh" ] || fail "lane_watch.sh defines maintenance_window_on"; ok
on() { HOME="$HOME_T" bash -c ". '$TMP/fn.sh'; maintenance_window_on"; }
rm -f "$MARK"
if on; then fail "no marker: the watcher is not in a window"; fi; ok
marker 2099-01-01T00:00:00-05:00
on || fail "a live marker: the watcher is in a window"; ok
marker 2020-01-01T00:00:00-05:00
if on; then fail "a marker past hard_end is ignored"; fi; ok
printf 'not json\n' >"$MARK"
if on; then fail "an unreadable marker does not hold the watcher"; fi; ok
# the idle reminder checks it before anything is sent
grep -q 'maintenance_window_on && return 0' "$SCRIPTS/lane_watch.sh" || fail "idle_remind_check checks the window"; ok

printf 'ok: %s checks\n' "$checks"
