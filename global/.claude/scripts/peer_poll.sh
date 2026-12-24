#!/usr/bin/env bash
# The always-on half of the notes channel on the second tower (NCC-74656), adapted from muse_poll.sh
# (Claude_Commandz, NX-01) on 2026-10-10.
#
# Windows Task Scheduler runs this every minute ("\AFA\PeerNotesPoll"). Between 08:00 and 22:00 local
# it always runs; after hours only within two hours of a note moving either way. (NX-01 also wakes
# after hours when Jonathan typed within the hour, via hooks/muse-drafts.sh; that hook is off here
# because [MUSE>CC] belongs to NX-01, so this tower has no typing stamp.) How often it actually
# checks scales with use (publishing the heartbeat and lane list is the exception: every hour of the day): right after a note either way it checks every minute; as the exchange
# goes quiet it waits a quarter of the quiet time between checks, up to every 30 minutes, but never
# more than every 5 minutes inside a show window (see below). The clock
# is peer-active.stamp, touched by `peer_poll_record.sh active` whenever a session writes a note,
# and here whenever a note arrives. A tick that isn't due exits before any model runs.
#
# Show windows (29 Oct 2026, triage item 99: the tower missed two URGENT notes at 7:50 PM because its poll had backed off to every 30
# minutes): ~/.config/afa/show-windows.tsv, one window per line, "<days> <HH:MM> <HH:MM>" with days "*" or a comma list (Mon,Tue,...) in
# local time; "#" lines and blanks are ignored. The file is private and may be missing (then there are no windows). Inside a window the
# wait between checks is capped at PEER_POLL_SHOW_CAP seconds (default 300). The hub writes the file; this script only reads it.
#
#   1. A cheap Haiku pass LOOKS for unhandled [NX-01>NCC-74656] or [MUSE>NCC-74656] notes. It also looks for a [MUSE>CC] note that has
#      sat unhandled for 30 minutes or more (NX-01 handles those and normally answers within one of its own polls, so an old one means
#      NX-01 has not answered it, which is not proof that it is down). It lists such a note as cc:<id>. Two machines answering one note has caused trouble before, so this tower
#      NEVER answers a [MUSE>CC] note: the handler only reads it and queues one line in peer-inbox.md for the hub (peer_poll_record.sh adds the standing order: ask NX-01 with a [NCC-74656>NX-01]
#      note and wait, never start the work; only a confirmed NX-01 outage hands it over, 28 Nov 2026), which is what was
#      missing on 29 Oct (triage item 99). peer-muse-cc-seen.txt keeps it from queueing the same note twice.
#   2. Only if there is one, a Sonnet pass HANDLES it: answers read-only with a
#      [NCC-74656>NX-01] or "[CC>MUSE] NCC-74656: <topic>" (Hatch) draft, records the note (no labels: the hosted connector refuses them on drafts), and queues
#      anything needing work or approval in ~/.claude/state/peer-inbox.md.
#
# It cannot send mail, push, deploy, delete, or change settings: the allow and deny lists below
# say so, and print mode denies anything else.
set -u
# Paths come from $HOME (the tower's home is /home/turtle_wolfe); PEER_* variables are for the tests, which never touch the real poller.
S=${PEER_SCRIPTS:-$HOME/.claude/scripts}
[ -x "$S/fleet-up.sh" ] && timeout 100 "$S/fleet-up.sh" --heartbeat >/dev/null 2>&1
H=${PEER_POLL_HOUR:-$(date +%-H)}
exec 9>"${PEER_POLL_LOCK:-/tmp/peer-poll.lock}"
flock -n 9 || exit 0
# Publish this tower's heartbeat and lane list for NX-01's lane board and hub page. No model is called, so this runs at EVERY hour,
# before the after-hours exit below (23 Dec 2026: lanes worked on past 10 PM and the board lost them, because publishing sat behind
# that exit). One round every 30 minutes (PEER_PUBLISH_EVERY seconds; the board calls a list old after 45). The heartbeat line is rewritten once it is an hour old, so an
# old line means this tower or its poller is down. A failure is logged and never stops the poller. The lane list (names, states,
# line 1 of each report) is skipped when lane_board.py is not installed; notes_check.py publishes only what changed.
publish_board() {
  local state=${PEER_STATE:-$HOME/.claude/state} stamp log
  stamp=$state/peer-publish.stamp; log=$state/peer-poll.log
  [[ -e "$stamp" ]] && (($(date +%s) - $(stat -c %Y "$stamp") < ${PEER_PUBLISH_EVERY:-1800} - 15)) && return 0
  mkdir -p "$state/heartbeats" && touch "$stamp"
  timeout 20 python3 -I "$S/machine_heartbeat.py" write "$state/heartbeats/tower.txt" --machine tower --refresh-minutes 60 >>"$log" 2>&1
  echo "$(date '+%F %T') heartbeat write (exit $?)" >>"$log"
  PATH=$HOME/.local/bin:$PATH timeout 60 python3 $S/notes_check.py \
    --publish-file "$state/heartbeats/tower.txt" hub/tower/heartbeat.txt >>"$log" 2>&1
  echo "$(date '+%F %T') heartbeat publish (exit $?)" >>"$log"
  [[ -f "$S/lane_board.py" ]] || return 0
  timeout 60 python3 -I "$S/lane_board.py" export-lanes --out "$state/heartbeats/tower-lanes.json" >>"$log" 2>&1
  echo "$(date '+%F %T') lane list write (exit $?)" >>"$log"
  PATH=$HOME/.local/bin:$PATH timeout 60 python3 $S/notes_check.py \
    --publish-lanes "$state/heartbeats/tower-lanes.json" hub/tower/lanes.json >>"$log" 2>&1
  echo "$(date '+%F %T') lane list publish (exit $?)" >>"$log"
}
publish_board

STATE=${PEER_STATE:-$HOME/.claude/state}
ACTIVE=$STATE/peer-active.stamp
LAST=$STATE/peer-poll-last-check.stamp
now=$(date +%s)
age() { if [[ -e "$1" ]]; then echo $((now - $(stat -c %Y "$1"))); else echo 999999; fi; }
night=""
if ! ((H >= 8 && H < 22)); then
  (($(age "$ACTIVE") <= 7200)) || exit 0
  night="after hours, "
fi
quiet=$(age "$ACTIVE")
want=$((quiet / 4)); ((want < 60)) && want=60; ((want > 1800)) && want=1800
# Inside a show window never wait longer than PEER_POLL_SHOW_CAP (default 300 s).
in_show_window() {
  local f=${PEER_SHOW_WINDOWS:-$HOME/.config/afa/show-windows.tsv} dow hm days from to
  [[ -r "$f" ]] || return 1
  dow=${PEER_POLL_DOW:-$(date +%a)}; hm=${PEER_POLL_HM:-$(date +%H:%M)}
  while read -r days from to _; do
    [[ -n "$days" && "$days" != \#* && "$from" =~ ^[0-9]{1,2}:[0-9]{2}$ && "$to" =~ ^[0-9]{1,2}:[0-9]{2}$ ]] || continue
    [[ "$days" == "*" || ",$days," == *",$dow,"* ]] || continue
    # zero-padded HH:MM compares as text; a window that ends before it starts runs past midnight
    from=$(printf '%02d:%s' "${from%%:*}" "${from##*:}"); to=$(printf '%02d:%s' "${to%%:*}" "${to##*:}")
    if [[ "$from" < "$to" ]]; then [[ ! "$hm" < "$from" && "$hm" < "$to" ]] && return 0
    else [[ ! "$hm" < "$from" || "$hm" < "$to" ]] && return 0; fi
  done <"$f"
  return 1
}
show=""
if in_show_window; then
  cap=${PEER_POLL_SHOW_CAP:-300}
  ((want > cap)) && want=$cap
  show="show window, "
fi
(($(age "$LAST") < want - 15)) && exit 0      # not due yet (15 s allows for scheduler jitter)
mode="${night}${show}quiet $((quiet / 60))m, every $((want / 60))m"
export MUSE_POLL=1                             # our own claude runs don't count as Jonathan typing
touch "$LAST"

CLAUDE=${PEER_CLAUDE:-$HOME/.local/bin/claude}
LOG=$STATE/peer-poll.log
ts() { date '+%F %T'; }

# The claude calls below run in a lean folder, not in ~/repos (same block as muse_poll.sh, 29 Oct 2026 token study; copied here for triage
# item 129): ~/repos/CLAUDE.md, the memory index and the skill list loaded before the first word of every headless call, 45-61K tokens each.
# ~/.claude/state/lean sits outside ~/repos, so none of that loads; hub_lean.py --lean-dir makes it with the hub's lean project settings (Gmail
# stays on) and prints it. --disable-slash-commands drops the skill listing. The prompts name every path absolutely. If hub_lean.py is
# missing or fails, the plain folder still works.
LEAN=$(timeout 30 python3 -I "$S/hub_lean.py" --lean-dir 2>>"$LOG") && [[ -d "$LEAN" ]] || LEAN=${AFA_LEAN_DIR:-$HOME/.claude/state/lean}
mkdir -p "$LEAN" && cd "$LEAN" || exit 1
LEANFLAGS=(--disable-slash-commands)

DENY="Bash(git push:*),Bash(git commit:*),Bash(rm:*),Bash(docker:*),Bash(curl:*),Bash(gh:*),\
Edit(/$HOME/repos/**),Edit(/$HOME/.claude/**),\
Write,Edit,\
mcp__claude_ai_Gmail__delete_draft,mcp__claude_ai_Gmail__trash_message,mcp__claude_ai_Gmail__trash_thread,\
mcp__claude_ai_Gmail__update_draft,mcp__claude_ai_Gmail__mark_message_spam,mcp__claude_ai_Gmail__mark_thread_spam,\
mcp__claude_ai_Gmail__send_message,mcp__claude_ai_Gmail__reply,mcp__claude_ai_Gmail__forward,\
NotebookEdit,WebFetch,WebSearch,Agent,Workflow"

raw=$(timeout 300 "$CLAUDE" -p "$(cat "$S/peer_poll.check.prompt")" --name peer-poll-check --model haiku --max-turns 12 "${LEANFLAGS[@]}" \
  --permission-mode default --disallowedTools "$DENY" \
  --allowedTools "mcp__claude_ai_Gmail__list_drafts,mcp__claude_ai_Gmail__search_threads,Read" 2>>"$LOG")
# The result is the last NEW or NONE line (the old reading, the last line, when there is none).
check=$(printf '%s\n' "$raw" | grep -E '^(NEW|NONE)( |$)' | tail -1)
[[ -n "$check" ]] || check=$(printf '%s\n' "$raw" | tail -1)
# Issue 249: the model does not reliably skip this machine's own outgoing notes ("[CC>MUSE] NCC-74656: ..." to Hatch, "[NCC-74656>..." to NX-01), so
# the same five drafts came back as NEW all night and the handler queued a line each time. The check prints "SUBJECT <id> <subject>" for each
# note it listed; an id whose subject starts that way is dropped here, in code. An id with no SUBJECT line stays (we cannot tell). "Re: [CC>MUSE]
# NCC-74656: ..." is Hatch answering us and starts with "Re:", so it stays. A colon after NCC-74656 is not needed: "[CC>MUSE] NCC-74656 <topic>"
# (two reply drafts, 29 Nov) is ours as well; a note from Hatch or NX-01 starts "[MUSE>NCC-74656]" or "[NX-01>NCC-74656]" and stays.
own=""
if [[ "$check" == NEW* ]]; then
  kept=""
  set -f   # an item is an id, never a glob
  nosubj=""
  for item in ${check#NEW}; do
    # 29 Nov (line 296): a recorded own draft is dropped whatever the check printed. Only the handler writes that record (peer_poll_record.sh own,
    # after it read the draft from Gmail itself): a subject the check typed is never enough to hide an id for good, so the drop by subject below
    # holds for one round only. An id with no SUBJECT line stays (we cannot tell) and the handler decides.
    if [[ "$item" != cc:* ]] && grep -qxF "$item" "$STATE/peer-own-outgoing.txt" 2>/dev/null; then own="$own $item"; continue; fi
    # A SUBJECT line is read the way a model may write it: an indent, a list bullet or a backtick in front, tabs or several spaces between the
    # words. The id is compared as a string (awk would compare two number-looking ids as numbers).
    subj=$(printf '%s\n' "$raw" | awk -v id="${item#cc:}" '
      { s = $0; sub(/^[ \t>*`-]+/, "", s)
        if (s !~ /^SUBJECT[ \t]/) next
        sub(/^SUBJECT[ \t]+/, "", s)
        if (!match(s, /^[^ \t]+/)) next
        tok = substr(s, 1, RLENGTH); rest = substr(s, RLENGTH + 1); gsub(/`/, "", tok); sub(/^[ \t]+/, "", rest)
        if ((tok "") == (id "")) { print rest; exit } }')
    subj=${subj#"${subj%%[![:space:]]*}"}; subj=${subj#[\"\'\`]}
    case "$subj" in
      "[CC>MUSE] NCC-74656"*|"[NCC-74656>"*)   # a colon after the tower name or none: "[CC>MUSE] NCC-74656 <topic>" is ours too
        own="$own ${item#cc:}" ;;
      *) kept="$kept $item"; [[ -n "$subj" ]] || nosubj="$nosubj ${item#cc:}" ;;
    esac
  done
  if [[ -n "$own" ]]; then
    [[ -n "$kept" ]] && check="NEW$kept" || check=NONE
  fi
fi
echo "$(ts) check ($mode): ${check:-<no output>}${own:+ (skipped our own outgoing:$own)}${nosubj:+ (no SUBJECT line for:$nosubj)}" >>"$LOG"
[[ "$check" == NEW* ]] || exit 0
# a note for this machine arrived: the exchange is live. A cc:<id> item alone is only a line queued for the hub, so it does not speed the poll up.
for item in ${check#NEW}; do [[ "$item" == cc:* ]] || { touch "$ACTIVE"; break; }; done

ALLOW="Read,Grep,Glob,\
mcp__claude_ai_Gmail__list_drafts,mcp__claude_ai_Gmail__get_draft,mcp__claude_ai_Gmail__search_threads,\
mcp__claude_ai_Gmail__get_message,mcp__claude_ai_Gmail__get_thread,mcp__claude_ai_Gmail__create_draft,\
Bash($S/peer_poll_record.sh:*),Bash($S/lane_send.sh:*)"
# lane_send.sh (a checked wrapper over lane.sh --send: no lane start, no recycle, no --model, no flag reaches lane.sh) lets the handler hand a [NX-01>NCC-74656] order to a named lane on this
# machine (3 Dec 2026: an order for lane rec-137 died in the queue because the handler could not message a lane).
# The handler is handed the check result: without it the prompt's "check result" did not exist, and the handler rebuilt the list from
# Gmail itself and ignored peer-files-waiting.txt (25-26 Nov 2026: one note queued five times).
HANDLE_PROMPT="$(cat "$S/peer_poll.handle.prompt")

CHECK RESULT (the notes to handle this round, and no others): $check"
timeout 1200 "$CLAUDE" -p "$HANDLE_PROMPT" --name peer-poll-handle --model sonnet --max-turns 40 "${LEANFLAGS[@]}" \
  --permission-mode default --disallowedTools "$DENY" --allowedTools "$ALLOW" >>"$LOG" 2>&1
echo "$(ts) handler finished (exit $?)" >>"$LOG"
# Publish the read record (draft IDs only) so NX-01's sweep can see what this tower has read; this
# replaces the Gmail label. Quiet when nothing changed. A failure is logged and never stops the poller.
PATH=$HOME/.local/bin:$PATH timeout 60 python3 $S/notes_check.py \
  --publish-read "$STATE/peer-notes-processed.txt" hub/tower/peer-notes-processed.txt >>"$LOG" 2>&1
echo "$(ts) read record publish (exit $?)" >>"$LOG"
