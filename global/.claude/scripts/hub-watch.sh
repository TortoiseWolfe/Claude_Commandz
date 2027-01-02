#!/usr/bin/env bash
# Runs the lane watcher again and again and wakes the hub at once only for something that needs it; everything else is
# gathered and handed over at the time given. usage: hub-watch.sh "HH:MM" (24 h, today)
# It also holds the C: drive alarm (under 150000 MiB free). Lanes whose dialogs are left as they are go one name per
# line in ~/.claude/state/hub-watch-ignore.txt.
[ -n "${1:-}" ] || { echo 'usage: hub-watch.sh "HH:MM"' >&2; exit 2; }
end=$(date -d "today $1" +%s) || exit 2; log=$HOME/.claude/state/hub-watch-batch.log; seen=$HOME/.claude/state/hub-watch-seen.txt; : > "$log.now"
ignore=$(grep -vE '^[[:space:]]*(#|$)' "$HOME/.claude/state/hub-watch-ignore.txt" 2>/dev/null | tr -cd 'A-Za-z0-9._\n-' | paste -sd'|' -)
while [ "$(date +%s)" -lt "$end" ]; do
  left=$(( (end - $(date +%s)) / 60 )); [ "$left" -lt 1 ] && left=1; [ "$left" -gt 60 ] && left=60
  t0=$(date +%s)
  out=$("$HOME/.claude/scripts/lane_watch.sh" --max-min "$left" 2>&1)
  printf '## %s\n%s\n' "$(date '+%-I:%M %p')" "$out" | cut -c1-700 >> "$log.now"
  f=$(df -BM --output=avail /mnt/c | tail -1 | tr -dc 0-9)
  if [ "$f" -lt 150000 ]; then echo "C: ALARM $f MiB free"; break; fi
  hot=$(printf '%s\n' "$out" | { if [ -n "$ignore" ]; then grep -vE "dialog: ($ignore)"; else cat; fi; } | grep -E 'WAKE-REASON (dialog|blocked|window-gone|client-talk|docker)|(waiting|stuck) on a dialog|NEEDS JONATHAN yes|520 HEAD [0-9a-f]{7,}.*GREEN yes|OPEN [1-9]|Jonathan via OpenClaw' | head -3)
  # a report line the hub has already seen does not wake it twice
  hot=$(printf '%s\n' "$hot" | while IFS= read -r l; do [ -z "$l" ] && continue
    case "$l" in *"line 1:"*) k=$(printf '%s' "$l" | cksum | cut -d' ' -f1); grep -qx "$k" "$seen" 2>/dev/null && continue; echo "$k" >> "$seen";; esac
    printf '%s\n' "$l"; done)
  if [ -n "$hot" ]; then echo "needs the hub: $hot" | cut -c1-300; break; fi
  [ $(( $(date +%s) - t0 )) -lt 20 ] && sleep 20
done
echo "$(date '+%-I:%M %p'), C: ${f:-?} MiB free"; grep -E '^## |^report:|^WAKE|^waiting|^stuck|^stopped|line 1:|^note:|^done' "$log.now" | cut -c1-210 | tail -14; cat "$log.now" >> "$log"
