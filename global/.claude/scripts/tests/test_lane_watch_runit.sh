#!/usr/bin/env bash
# Tests for lane_watch.sh: a lane sitting at a live Blast Radius "Run it?" prompt wakes the hub at once, named, once per prompt
# (blast_prompt_check, issue 789). 1 January 2027: a live command sat at the prompt and the lane looked idle. The pane below is the layout a
# real lane showed (a boxed question, three options, a lower-case footer), with a made-up command. Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

rp() { # rp <command shown>: a live prompt
  printf '%s\n' \
    '  │ - an older line quoted higher up' \
    '● Bash(./ship.sh --prod)' \
    '  ⎿  Running…' \
    '────────────────────────────────────────' \
    '  │ Blast Radius stopped a command before it ran:' \
    '  │ - production deploy ships to the live production site. Held because production changes wait for the agreed window.' \
    '  │ It would touch:' \
    "  │ production deploy: $1" \
    '  │ Run it?' \
    '' \
    '  ❯ 1. Hold, ask me again' \
    '    2. 2 - Run it' \
    '    3. Type something else' \
    '' \
    '  ↑/↓ to navigate · enter to select · esc to cancel'
}
first_pane=$(rp './ship.sh --prod one')
second_pane=$(rp './ship.sh --prod two')
below_box=$(printf '%s\n' '────────────' '❯ Run it?' '────────────' '  1:05 PM | 74% free' '  ⏵⏵ auto mode on')
# The input box holds dim suggestion text: capture-pane hands it over as ordinary words.
dim_pane=$(printf '%s\n' '⏺ The build is held.' '✻ Worked for 4m 2s · done 1:05 PM' "$below_box")
# A report that quotes the whole prompt, footer and all, with the input box under it.
quoted_pane=$(printf '%s\n' '⏺ Report: the screen said' "$first_pane" '✻ Worked for 4m 2s · done 1:05 PM' '────────────' '❯ ' '────────────' '  ⏵⏵ auto mode on')

mark="$rl_dir/.runit-rl"
keys_log="$TMP/tmux-other"; export RI_KEYS="$keys_log"
cat > "$TMP/fakebin-rc/tmux" <<'SH'
#!/usr/bin/env bash
case "$1" in
  list-windows) echo rl ;;
  capture-pane) cat "$RC_PANE" ;;
  *) echo "$*" >> "$RI_KEYS" ;;
esac
SH
chmod +x "$TMP/fakebin-rc/tmux"
: > "$keys_log"

ri_watch() { # ri_watch <pane> <out> [seconds]: one watcher on that screen; the mark and what else was told stay as they are
  rl_reset; rm -f "$rl_dir/.dialogsince-rl" "$rl_dir/.dialogstuck-rl"; : > "$SEND_LOG"
  printf '%s\n' "$1" > "$RC_PANE"
  rl_watch 50 "${3:-4}" "$2"
}
ri_ok() { # ri_ok <label> <test command...>
  local label=$1; shift
  if "$@"; then echo "ok   $label"; else echo "FAIL $label"; failures=$((failures + 1)); fi
}
woke() { grep -q '^run-it prompt: rl ' "$1"; }
quiet() { ! grep -qE '^(run-it prompt|waiting on a dialog|stuck on a dialog|idle)' "$1"; }

rm -f "$mark" "$rl_dir/.dialog-rl"
ri_watch "$first_pane" "$TMP/ri-1" 20
ri_ok "a live prompt wakes the watcher and names the lane" woke "$TMP/ri-1"
ri_ok "the wake has a reason of its own" grep -qx 'WAKE-REASON run-it' "$TMP/ri-1"
ri_ok "the wake says why the command is held" grep -q '^  held: production deploy ships to the live production site' "$TMP/ri-1"
ri_ok "only the live box gives reasons" bash -c '! grep -q "older line" "$1"' _ "$TMP/ri-1"
ri_ok "the wake does not repeat the command" bash -c '! grep -q "ship.sh" "$1"' _ "$TMP/ri-1"
ri_ok "it is not also named as a plain dialog" bash -c '! grep -q "^waiting on a dialog" "$1"' _ "$TMP/ri-1"
ri_ok "the prompt is marked" test -s "$mark"

ri_watch "$first_pane" "$TMP/ri-2"
ri_ok "the same prompt on the next pass does not wake it again" quiet "$TMP/ri-2"

ri_watch "$second_pane" "$TMP/ri-3" 20
ri_ok "a new prompt wakes it again" woke "$TMP/ri-3"

ri_watch "$idle_pane" "$TMP/ri-4"
ri_ok "the mark is cleared when the prompt is gone" test ! -e "$mark"
ri_watch "$second_pane" "$TMP/ri-5" 20
ri_ok "the same words asked again after that are a new prompt" woke "$TMP/ri-5"

rm -f "$mark"
ri_watch "$dim_pane" "$TMP/ri-6"
ri_ok "dim suggestion text does not wake it" quiet "$TMP/ri-6"
ri_watch "$quoted_pane" "$TMP/ri-7"
ri_ok "a report that quotes the prompt does not wake it" quiet "$TMP/ri-7"
ri_ok "neither leaves a mark" test ! -e "$mark"

# The other checks (idle reminders, recycling, notes typed into a lane) ask dialog_waiting: the prompt is a dialog to all of them.
ri_ok "the live prompt counts as a dialog" dialog_waiting <<<"$first_pane"
if dialog_waiting <<<"$quoted_pane"; then echo "FAIL a quoted prompt counts as a dialog"; failures=$((failures + 1)); else echo "ok   a quoted prompt is not a dialog"; fi

ri_ok "the watcher never typed into or answered the prompt" bash -c '[ ! -s "$1" ] || ! grep -q "send-keys" "$1"' _ "$keys_log"
ri_ok "and sent the lane nothing" test ! -s "$SEND_LOG"

echo
if [ "$failures" = 0 ]; then echo "test_lane_watch_runit: all checks passed"; else echo "test_lane_watch_runit: $failures FAILED"; exit 1; fi
