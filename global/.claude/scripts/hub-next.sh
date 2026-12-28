#!/usr/bin/env bash
# hub-next.sh: while Jonathan is away, open one new hub in a Windows Terminal tab after a hand-off and prove it took over.
# Use when: the hub has written its hand-off file AND a line Jonathan typed says he is away. At his keyboard no hub is
# opened: the hub says the hand-off is ready and waits for /clear and /prep in the same window.
#
#   hub-next.sh <hand-off file> --away "<his words>"             open the new hub, wait until it is up with its watch running
#   hub-next.sh <hand-off file> --away "<his words>" --dry-run   run the refusals, print what would be opened; writes nothing
#   hub-next.sh [<hand-off file>] --test    open a tab that runs a harmless command and closes itself; never starts a hub
#
# Refuses unless the words are a line he typed saying he is away, with nothing typed since (hub_windows.py --away), and
# unless the file is the newest ~/.claude/state/hub-handoff-*.md, was changed in the last 15 minutes and passes
# handoff_check.py --hub; refuses a second hub from the same file. Exit 0 only when the new hub is up AND its watch
# is running (with --test: the tab opened AND closed). Exit 1 = something is missing, so the old hub stays; 2 = refused.
# The hub is started the way restart-all.py starts it, in the tab lanes-back.ps1 opens (wt.exe new-tab ... wsl.exe).
set -u

HERE=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
STATE=${HUB_NEXT_STATE:-$HOME/.claude/state}                       # where the hand-off files are
WORK=$STATE/hub-next                                               # the locks, launch files and test markers
PROJECTS=${HUB_NEXT_PROJECTS:-$HOME/.claude/projects/-home-TurtleWolfe-repos}
REPOS=${HUB_NEXT_REPOS:-/home/TurtleWolfe/repos}
CHECK=${HUB_NEXT_CHECK:-$HOME/.claude/scripts/handoff_check.py}
PS_LIST=${HUB_NEXT_PS:-$HOME/.claude/scripts/ps_redacted.sh}
WT=${HUB_NEXT_WT:-$(command -v wt.exe || compgen -G '/mnt/c/Users/*/AppData/Local/Microsoft/WindowsApps/wt.exe' | head -1)}
WATCH=$HERE/hub-watch.sh
WAIT=${HUB_NEXT_WAIT:-240}
STEP=${HUB_NEXT_STEP:-5}

usage() { echo "usage: hub-next.sh <hand-off file> --away \"<his words>\" [--dry-run] | [<hand-off file>] --test" >&2; exit 2; }
refuse() { echo "REFUSED: $1" >&2; echo "No new hub was opened. The old hub stays." >&2; exit 2; }

file='' away='' dry=0 tst=0
while [ $# -gt 0 ]; do
  case $1 in
    --dry-run) dry=1 ;;
    --test) tst=1 ;;
    --away) [ $# -gt 1 ] || usage; away=$2; shift ;;
    -*) usage ;;
    *) [ -z "$file" ] || usage; file=$1 ;;
  esac
  shift
done
[ -n "$file" ] || [ $tst -eq 1 ] || usage

# Prints why this hand-off file may not open a hub; prints nothing when it may.
why_not() {
  local f newest='' n age out
  f=$(readlink -f -- "$1" 2>/dev/null)
  [ -n "$f" ] && [ -f "$f" ] || { echo "no such file: $1"; return; }
  case $(basename "$f") in hub-handoff-*.md) ;; *) echo "not a hub hand-off file (hub-handoff-*.md): $f"; return ;; esac
  [ "$(dirname "$f")" = "$(readlink -f "$STATE")" ] || { echo "not in $STATE: $f"; return; }
  for n in "$STATE"/hub-handoff-*.md; do
    [ -f "$n" ] || continue
    if [ -z "$newest" ] || [ "$n" -nt "$newest" ]; then newest=$n; fi
  done
  [ "$(readlink -f "$newest")" = "$f" ] || { echo "not the newest hand-off file; the newest is $newest"; return; }
  age=$(( $(date +%s) - $(stat -c %Y "$f") ))
  [ "$age" -le 900 ] || { echo "the file was last changed $(( age / 60 )) minutes ago (the limit is 15): write the hand-off again first"; return; }
  out=$(python3 "$CHECK" --hub "$f" 2>&1) || { echo "handoff_check.py --hub does not pass it: $out"; return; }
  [ -e "$WORK/$(basename "$f").opened" ] && { echo "a new hub was already opened from this file ($WORK/$(basename "$f").opened): look for that hub before removing the lock"; return; }
}

# Open one tab with the command lanes-back.ps1 uses, called straight from here. $1 = tab title, $2 = a script of
# ours for the tab to run (a script file, because wt.exe splits its command line on every semicolon).
open_tab() {
  [ -x "$WT" ] || { echo "no wt.exe at '$WT'" >&2; return 1; }
  chmod +x "$2" || return 1
  (cd /mnt/c 2>/dev/null || true; timeout 60 "$WT" new-tab --title "$1" wsl.exe -d Debian --cd "$REPOS" -- bash -lc "$2")
}

# Words that would be split or read by Windows Terminal or the login shell cannot be in the paths the tab command carries.
plain_path() { case $1 in *[!A-Za-z0-9/._-]*) return 1 ;; *) return 0 ;; esac; }
plain_path "$WORK" && plain_path "$REPOS" && plain_path "$HERE" || refuse "a path has a space or a punctuation mark the tab command cannot carry: $WORK $REPOS $HERE"

if [ $tst -eq 1 ]; then
  if [ -n "$file" ]; then
    why=$(why_not "$file")
    echo "hand-off file: ${why:+would be refused: $why}${why:-would be accepted}"
  fi
  nonce=hubnext-test-$(date +%H%M%S)-$$
  script=$WORK/$nonce.sh done_file=$WORK/$nonce.done
  if [ $dry -eq 1 ]; then echo "would open a test tab running $script (it writes $done_file and closes itself)"; exit 0; fi
  mkdir -p "$WORK" || refuse "cannot make $WORK"
  printf '#!/usr/bin/env bash\n# written by hub-next.sh --test: harmless, starts no hub\necho "hub-next test tab, closing in 15 seconds"\nsleep 15\ndate > %q\nexit 0\n' "$done_file" > "$script"
  open_tab NX-01-hub-test "$script" || { echo "TEST TAB OPENED no | CLOSED no: Windows Terminal did not open (see above)"; exit 1; }
  end=$(( $(date +%s) + 90 ))
  while [ ! -e "$done_file" ] && [ "$(date +%s)" -lt "$end" ]; do sleep 2; done
  [ -e "$done_file" ] || { echo "TEST TAB OPENED no | CLOSED no: the tab never wrote $done_file"; exit 1; }
  closed=no
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    sleep 2
    list=$("$PS_LIST" ps -ww -eo pid=,ppid=,args=) || continue
    printf '%s\n' "$list" | grep -qF "$nonce" || { closed=yes; break; }
  done
  echo "TEST TAB OPENED yes | CLOSED $closed (marker $done_file)"
  [ $closed = yes ]; exit
fi

why=$(why_not "$file")
[ -z "$why" ] || refuse "$why"
file=$(readlink -f -- "$file")
[ -f "$WATCH" ] || refuse "the watch script is missing: $WATCH"
[ -n "$away" ] || refuse "no --away: a new hub opens only when a line he typed says he is away. He is at the keyboard: say the hand-off is ready and wait for /clear and /prep in this window."
why=$(python3 "$HERE/hub_windows.py" --away "$away" --projects "$PROJECTS" 2>&1) || refuse "${why:-hub_windows.py could not check that he is away}"

id=$(cat /proc/sys/kernel/random/uuid)
short=${id:0:8}
base=$(basename "$file")
lock=$WORK/$base.opened
launch=$WORK/$base.launch.sh
# The watch hands over at this time; midnight is as far as it can count.
until_at=$(date -d '+3 hours' +%H:%M)
[ "$(date -d '+3 hours' +%F)" = "$(date +%F)" ] || until_at=23:59
message="/prep You are the new NX-01 hub: the old hub handed off and opened you. Read the hand-off file $file and take over from it. Arm the watch first, before anything else: run this exact command with run_in_background true: bash $WATCH \"$until_at\" . Arm it again each time it returns. Jonathan is away, his words: \"$away\". Do not wait for him. When you hand off and he is still away, name those words to hub-next.sh --away. When he types again, tell him in one line that this window, NX-01-hub, is the one to use and which to close."
# As restart-all.py: with the key loaded, an interactive bash (for his PATH; its ssh-add line then asks nothing).
if ssh-add -l >/dev/null 2>&1; then start="exec bash -ic 'exec \"\$@\"' hub"; else start=exec; fi

if [ $dry -eq 1 ]; then
  echo "DRY RUN: the hand-off file is accepted. Nothing was opened or written."
  echo "would open tab NX-01-hub in $REPOS running: claude --session-id <new> --effort max \"<first message>\""
  echo "first message: $message"
  exit 0
fi

mkdir -p "$WORK" || refuse "cannot make $WORK"
( set -o noclobber; printf 'new hub session %s, opened %s by session %s\n' "$id" "$(date '+%F %T')" "${CLAUDE_CODE_SESSION_ID:-unknown}" > "$lock" ) 2>/dev/null \
  || refuse "a new hub was already opened from this file ($lock)"
{
  echo '#!/usr/bin/env bash'
  echo "# written by hub-next.sh: starts the new hub from $base"
  echo 'unset AFA_LANE CLAUDECODE CLAUDE_CODE_SESSION_ID'
  printf 'cd %q || exit 1\n' "$REPOS"
  printf '%s claude --session-id %s --effort max %q\n' "$start" "$id" "$message"
} > "$launch"
open_tab NX-01-hub "$launch" || { rm -f "$lock"; echo "NEW HUB $short NOT UP | WATCH RUNNING no: Windows Terminal did not open (see above); the lock is taken back, so this can be run again"; exit 1; }

# Is hub-watch.sh running underneath the claude process of the new session?
watch_running() {
  local list
  list=$("$PS_LIST" ps -ww -eo pid=,ppid=,args=) || return 1
  printf '%s\n' "$list" | awk -v id="$id" -v watch="$WATCH" '
    $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ {
      parent[$1] = $2
      if ($3 ~ /(^|\/)claude$/ && index($0, "--session-id " id)) hub = $1
      if ($3 ~ /(^|\/)bash$/ && $4 == watch) running[$1] = 1
    }
    END {
      if (hub == "") exit 1
      for (p in running) { up = p; for (n = 0; n < 40 && up in parent; n++) { up = parent[up]; if (up == hub) exit 0 } }
      exit 1
    }'
}

up=no watching=no
end=$(( $(date +%s) + WAIT ))
while :; do
  [ -f "$PROJECTS/$id.jsonl" ] && up=yes
  [ $up = yes ] && watch_running && watching=yes
  [ $watching = yes ] && break
  [ "$(date +%s)" -lt "$end" ] || break
  sleep "$STEP"
done

if [ $up = yes ] && [ $watching = yes ]; then
  echo "NEW HUB $short UP | WATCH RUNNING yes"
  exit 0
fi
echo "NEW HUB $short $([ $up = yes ] && echo UP || echo 'NOT UP') | WATCH RUNNING $watching"
[ $up = yes ] || echo "missing: no session record $PROJECTS/$id.jsonl after $WAIT seconds"
[ $watching = yes ] || echo "missing: no running $WATCH under the new hub after $WAIT seconds"
echo "The old hub stays. Look at the NX-01-hub tab; the lock $lock stops a second hub until it is removed."
exit 1
