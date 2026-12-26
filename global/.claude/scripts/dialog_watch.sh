#!/usr/bin/env bash
# dialog_watch.sh: tell Jonathan when a lane has sat on a "Run it?" or permission box and nobody has answered it.
# Use when: the \AFA\DialogWatch Windows task runs it every 2 minutes on NX-01 (register it with fleet_up_task.py install). Safe to run by hand.
#
# 26 Dec 2026: no hub watcher ran for almost three hours and a lane's box sat 98 minutes, because the check that names a waiting box lives in the
# watcher a hub arms. This is one pass over the lanes tmux session, then exit. It READS screens: it never sends a key and never answers a box.
#   wait: DIALOG_WATCH_NOHUB_MIN minutes (default 3) when no hub watcher runs; DIALOG_WATCH_HUB_MIN (default 10) when one runs, or when that
#         cannot be told, so the hub gets first go.
#   told once per box: a Windows notification and a post in his OpenClaw chat, plus one "Hub:" line in the hub inbox. Never the text on the screen.
#   marks: .dialogtell-<lane> ("<first seen> <last seen>"), .dialoginbox-<lane> and .dialogtold-<lane> in the lanes state folder. They are its own,
#          so the hub watcher's wake for the same box still fires.
# It sources lane_watch.sh for the box pattern and the watcher check, and has its own file name so no check for a running watcher counts it as one.
. "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_watch.sh"

nohub_min=${DIALOG_WATCH_NOHUB_MIN:-3}
[[ "$nohub_min" =~ ^[0-9]+$ ]] || nohub_min=3
hub_min=${DIALOG_WATCH_HUB_MIN:-10}
[[ "$hub_min" =~ ^[0-9]+$ ]] || hub_min=10
tray=${LANE_WATCH_TRAY:-$_lw_dir/openclaw_tray.py}
chat=${DIALOG_WATCH_DISPATCH:-$_lw_dir/openclaw_dispatch.py}
record=${LANE_WATCH_RECORD:-$_lw_dir/muse_poll_record.sh}
# A mark not refreshed for this long is from before a gap (the machine slept or was off), so the box on screen now starts a new clock.
gap_secs=900

mkdir -p "$recycle_dir" 2>/dev/null || true
# No lanes session, or a tmux that does not answer: nothing can be read, so every mark is left as it is.
windows=$(timeout 20 tmux list-windows -t lanes -F '#{window_name}' 2>/dev/null) || exit 0

watcher_running; watcher_rc=$?
limit=$hub_min
[ "$watcher_rc" -ne 1 ] || limit=$nohub_min

for f in "$recycle_dir"/.dialogtell-* "$recycle_dir"/.dialoginbox-* "$recycle_dir"/.dialogtold-*; do
  [ -e "$f" ] || continue
  n=${f##*/}; n=${n#.dialog*-}
  printf '%s\n' "$windows" | grep -qxF -- "$n" || rm -f "$f"
done

now=$(date +%s)
due=() names=() unboxed=() unboxed_names=()
while IFS= read -r l; do
  [[ "$l" =~ ^[A-Za-z0-9._-]+$ ]] || continue
  pane=$(timeout 10 tmux capture-pane -p -t "lanes:$l" 2>/dev/null) || continue
  since="$recycle_dir/.dialogtell-$l" inboxed="$recycle_dir/.dialoginbox-$l" told="$recycle_dir/.dialogtold-$l"
  if ! printf '%s\n' "$pane" | tail -15 | grep -qE "$GUARD_DIALOG_RE"; then
    rm -f "$since" "$inboxed" "$told"; continue
  fi
  first='' last=''
  [ ! -f "$since" ] || read -r first last < "$since"
  if ! [[ "$first" =~ ^[0-9]+$ && "$last" =~ ^[0-9]+$ ]] || [ $(( now - last )) -gt "$gap_secs" ]; then
    first=$now; rm -f "$inboxed" "$told"
  fi
  printf '%s %s\n' "$first" "$now" > "$since" || continue
  mins=$(( (now - first) / 60 ))
  [ "$mins" -ge "$limit" ] && [ ! -e "$told" ] || continue
  due+=("$l (${mins} min)") names+=("$l")
  [ -e "$inboxed" ] || { unboxed+=("$l (${mins} min)"); unboxed_names+=("$l"); }
done <<<"$windows"

joined() { local IFS=,; local s="$*"; printf '%s' "${s//,/, }"; }

if [ ${#due[@]} -gt 0 ]; then
  list=$(joined "${due[@]}")
  reached=0
  timeout 30 python3 "$tray" notify "A lane is waiting on you" "$list" >/dev/null 2>&1 && reached=1
  printf 'A lane is waiting on a box on its screen: %s. Nobody has answered it. Open that lane window on NX-01.\n' "$list" |
    timeout 40 python3 "$chat" queue add >/dev/null 2>&1 && reached=1
  if [ ${#unboxed[@]} -gt 0 ]; then
    if timeout 30 "$record" inbox "Hub: a box has been waiting with nobody answering it: $(joined "${unboxed[@]}"). Jonathan was told by dialog_watch.sh; look at the window." >/dev/null 2>&1; then
      for l in "${unboxed_names[@]}"; do : > "$recycle_dir/.dialoginbox-$l"; done
    fi
  fi
  # Neither way to him worked: leave the box unmarked, so the next pass tries again.
  if [ "$reached" = 1 ]; then
    for l in "${names[@]}"; do : > "$recycle_dir/.dialogtold-$l"; done
  else
    echo "dialog_watch: could not reach Jonathan about: $list (will try again)" >&2
    exit 1
  fi
elif [ "$watcher_rc" -eq 1 ] && compgen -G "$recycle_dir/.dialogtold-*" >/dev/null; then
  # A post that could not land is retried by the hub watcher; with none running, retry it here while a told box is still up.
  timeout 40 python3 "$chat" queue pump >/dev/null 2>&1 || true
fi
exit 0
