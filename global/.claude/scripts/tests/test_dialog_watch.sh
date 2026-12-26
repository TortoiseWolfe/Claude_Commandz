#!/usr/bin/env bash
# Tests for dialog_watch.sh: one alert per waiting box, none for a box answered sooner, a second box alerts again, the hub watcher's own wake still
# fires, and no key is ever sent. tmux, the tray, the chat and the hub inbox are fakes; no watcher runs and nothing sleeps.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dialog-watch.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/state" "$TMP/panes" "$TMP/home"

cat > "$TMP/bin/tmux" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE/tmux.log"
case "$1" in
  list-windows) [ -f "$FAKE/no-tmux" ] && exit 1; for f in "$FAKE"/panes/*; do [ -e "$f" ] && basename "$f"; done; exit 0 ;;
  capture-pane) cat "$FAKE/panes/${4#lanes:}" ;;
  *) exit 1 ;;
esac
EOF
cat > "$TMP/tray.py" <<'EOF'
import os, sys
open(os.environ["FAKE"] + "/tray.log", "a").write(" | ".join(sys.argv[1:]) + "\n")
sys.exit(1 if os.path.exists(os.environ["FAKE"] + "/tray-down") else 0)
EOF
cat > "$TMP/chat.py" <<'EOF'
import os, sys
text = sys.stdin.read().strip() if sys.argv[1:] == ["queue", "add"] else ""
open(os.environ["FAKE"] + "/chat.log", "a").write(" ".join(sys.argv[1:]) + " | " + text + "\n")
sys.exit(1 if os.path.exists(os.environ["FAKE"] + "/chat-down") else 0)
EOF
cat > "$TMP/record" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE/inbox.log"
EOF
chmod +x "$TMP/bin/tmux" "$TMP/record"

export FAKE="$TMP" PATH="$TMP/bin:$PATH" HOME="$TMP/home" LANE_RECYCLE_DIR="$TMP/state" LANE_WATCH_TRAY="$TMP/tray.py"
export DIALOG_WATCH_DISPATCH="$TMP/chat.py" LANE_WATCH_RECORD="$TMP/record" LANE_WATCH_PROCLIST=""
unset DIALOG_WATCH_NOHUB_MIN DIALOG_WATCH_HUB_MIN

box=$(printf '%s\n' '⏺ Bash(rm -rf /srv/secret-target)' '  Blast Radius stopped a command' '  Run it?' '  1. Run it' '  2. Hold, ask me again')
working=$(printf '%s\n' '⏺ Running the tests' '  esc to interrupt')

failures=0
ok() { local label=$1; shift; if "$@"; then echo "ok   $label"; else echo "FAIL $label"; failures=$((failures + 1)); fi; }
reset() { rm -rf "$TMP/state" "$TMP/panes"; mkdir -p "$TMP/state" "$TMP/panes"; rm -f "$TMP"/*.log "$TMP/no-tmux" "$TMP/tray-down" "$TMP/chat-down"; }
pane() { printf '%s\n' "$2" > "$TMP/panes/$1"; }
up() { printf '%s %s\n' "$(( $(date +%s) - $2 * 60 ))" "$(( $(date +%s) - ${3:-120} ))" > "$TMP/state/.dialogtell-$1"; }  # up <lane> <minutes> [secs since last seen]
pass() { bash "$HERE/dialog_watch.sh" > "$TMP/out" 2>&1; }
lines() { if [ -f "$TMP/$1" ]; then grep -c . "$TMP/$1"; else echo 0; fi; }
posts() { if [ -f "$TMP/chat.log" ]; then grep -c '^queue add' "$TMP/chat.log"; else echo 0; fi; }
told() { [ "$(lines tray.log)" = "$1" ] && [ "$(posts)" = "$1" ]; }

reset; pane alpha "$box"; pass
ok "a box seen for the first time starts a clock and tells nobody" bash -c '[ -s "$1/state/.dialogtell-alpha" ] && [ ! -e "$1/tray.log" ] && [ ! -e "$1/chat.log" ]' _ "$TMP"

reset; pane alpha "$box"; up alpha 4; pass
ok "no hub watcher: a box up 4 minutes is told once, by notification and chat" told 1
ok "it names the lane and the minutes" grep -q 'alpha (4 min)' "$TMP/tray.log"
ok "it writes one Hub: line in the hub inbox" bash -c '[ "$(grep -c "^inbox Hub: .*alpha (4 min)" "$1")" = 1 ]' _ "$TMP/inbox.log"
ok "nothing from the screen is repeated" bash -c '! grep -q "secret-target\|rm -rf" "$1"/tray.log "$1"/chat.log "$1"/inbox.log' _ "$TMP"
pass; pass
ok "the same box is not told again" bash -c '[ "$(grep -c "^queue add" "$1/chat.log")" = 1 ] && [ "$(grep -c . "$1/tray.log")" = 1 ] && [ "$(grep -c . "$1/inbox.log")" = 1 ]' _ "$TMP"
ok "with no watcher, a later pass retries a post that did not land" grep -q '^queue pump' "$TMP/chat.log"

pane alpha "$working"; pass
ok "an answered box clears its marks" bash -c '! ls "$1"/state/.dialog*-alpha >/dev/null 2>&1' _ "$TMP"
pane alpha "$box"; up alpha 5; pass
ok "a second box on the same lane is told again" told 2

reset; pane alpha "$box"; up alpha 2; pass
ok "a box up 2 minutes is not told" told 0
pane alpha "$working"; pass
ok "a box answered before the line is never told" told 0

reset; pane alpha "$box"; up alpha 8
LANE_WATCH_PROCLIST="123 bash /home/x/.claude/scripts/lane_watch.sh --max-min 60" pass
ok "with a hub watcher running, 8 minutes is left to the hub" told 0
up alpha 11; LANE_WATCH_PROCLIST="123 bash /home/x/.claude/scripts/lane_watch.sh --max-min 60" pass
ok "with a hub watcher running, 11 minutes is told" told 1

reset; pane alpha "$box"; up alpha 4; LANE_WATCH_PROCLIST="123 bash /home/x/.claude/scripts/dialog_watch.sh" pass
ok "dialog_watch.sh itself is not counted as a hub watcher" told 1

reset; pane alpha "$box"; pane beta "$box"; up alpha 6; up beta 7; pass
ok "two waiting boxes make one message naming both" bash -c '[ "$(grep -c . "$1/tray.log")" = 1 ] && grep -q "alpha (6 min), beta (7 min)" "$1/tray.log"' _ "$TMP"

reset; pane alpha "$box"; up alpha 60 3600; pass
ok "a mark from before a long gap starts a new clock" told 0

reset; pane alpha "$box"; up alpha 4; : > "$TMP/tray-down"; : > "$TMP/chat-down"; pass; rc=$?
ok "neither way to him works: the pass fails and does not mark the box told" bash -c '[ "$2" != 0 ] && [ ! -e "$1/state/.dialogtold-alpha" ]' _ "$TMP" "$rc"
rm -f "$TMP/tray-down" "$TMP/chat-down"; pass
ok "the next pass reaches him" test -e "$TMP/state/.dialogtold-alpha"
ok "the hub inbox got one line across both passes" bash -c '[ "$(grep -c . "$1")" = 1 ]' _ "$TMP/inbox.log"

reset; pane alpha "$box"; up alpha 12; : > "$TMP/state/.dialogtold-gone"; pass
ok "a closed lane's marks are removed" test ! -e "$TMP/state/.dialogtold-gone"
ok "it leaves the watcher's own marks alone" bash -c '[ ! -e "$1/state/.dialogsince-alpha" ] && [ ! -e "$1/state/.dialogstuck-alpha" ]' _ "$TMP"
# The watcher's check, run after the alert, still wakes the hub for the same box.
printf '%s\n' "$(( $(date +%s) - 12 * 60 ))" > "$TMP/state/.dialogsince-alpha"
wake=$(bash -c '. "$1/lane_watch.sh"; dialog_stuck_check alpha "$2"' _ "$HERE" "$box")
ok "the hub watcher still wakes for a box Jonathan was told about" grep -q '^stuck on a dialog: alpha ' <<<"$wake"

reset; : > "$TMP/no-tmux"; : > "$TMP/state/.dialogtold-alpha"; pass; rc=$?
ok "no lanes session: exits quietly and keeps the marks" bash -c '[ "$2" = 0 ] && [ -e "$1/state/.dialogtold-alpha" ]' _ "$TMP" "$rc"

reset; pane alpha "$box"; up alpha 30; pass
ok "tmux is only ever listed and read, never sent a key" bash -c '! grep -qv "^list-windows \|^capture-pane " "$1"' _ "$TMP/tmux.log"

[ "$failures" = 0 ] || { echo "$failures failed"; cat "$TMP/out"; exit 1; }
echo "all dialog_watch tests passed"
