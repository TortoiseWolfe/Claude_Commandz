#!/usr/bin/env bash
# Tests for peer_poll.sh (the notes poller on the second tower), peer_poll_record.sh and the two prompts.
# 29 Oct 2026, triage items 99 and 129: show windows cap the backoff at 5 minutes, [MUSE>CC] notes that sit
# unhandled 30+ minutes are queued for the hub (never answered), and the claude calls run lean.
# Everything runs in a temp HOME with a fake claude; the real poller, real claude and real mail are never touched.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
D=$(cd -- "$(dirname -- "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
ok()   { printf 'PASS: %s\n' "$1"; }
bad()  { printf 'FAIL: %s\n' "$1" >&2; fails=$((fails+1)); }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

# --- a fake claude: records cwd and arguments, answers the check with $FAKE_CHECK ---
cat >"$T/claude" <<'EOF'
#!/usr/bin/env bash
a="$*"; echo "$PWD|${a//$'\n'/ }" >>"$FAKE_LOG"
case "$*" in *"--model haiku"*) echo "${FAKE_CHECK:-NONE}" ;; *) echo "handled" ;; esac
EOF
chmod +x "$T/claude"

# run_poll <name> [VAR=value ...]: a fresh state folder; prints nothing, leaves $T/<name>/ behind
run_poll() {
  local n=$1; shift
  local R=$T/$n; mkdir -p "$R/home/.claude/state" "$R/home/.config/afa" "$R/lean"
  : >"$R/calls"
  env -i PATH="$PATH" HOME="$R/home" PEER_SCRIPTS="$D" PEER_POLL_LOCK="$R/lock" PEER_CLAUDE="$T/claude" \
    PEER_STATE="$R/home/.claude/state" AFA_LEAN_DIR="$R/lean" FAKE_LOG="$R/calls" \
    PEER_POLL_HOUR=12 PEER_SHOW_WINDOWS="$R/home/.config/afa/show-windows.tsv" "$@" \
    bash "$D/peer_poll.sh" >/dev/null 2>&1
  return 0
}
# Seed a state folder before a run: quiet <minutes> since the last note, last check <minutes> ago.
seed() {  # <name> <quiet-min> <since-check-min>
  local S=$T/$1/home/.claude/state; mkdir -p "$S"
  touch -d "$2 minutes ago" "$S/peer-active.stamp"; touch -d "$3 minutes ago" "$S/peer-poll-last-check.stamp"
}
ran() { [ -s "$T/$1/calls" ]; }

# Quiet 120 min means a 30 min wait. Last check 10 min ago: not due outside a window, due (cap 5 min) inside one.
mkdir -p "$T/a/home/.config/afa"; seed a 120 10
run_poll a
check "outside a show window: 10 min after the last check at 30 min backoff is not due" '! ran a'

mkdir -p "$T/b/home/.config/afa"; seed b 120 10
printf '# comment\n*\t00:00\t23:59\n' >"$T/b/home/.config/afa/show-windows.tsv"
run_poll b
check "inside a show window: the 5 min cap makes it due" 'ran b'
check "show window: the log says so" 'grep -q "show window" "$T/b/home/.claude/state/peer-poll.log"'
check "peer_poll.sh calls the heartbeat write (one tower line, then a publish attempt that cannot stop the poller)" \
  'grep -q "heartbeat write (exit 0)" "$T/b/home/.claude/state/peer-poll.log" && grep -q "heartbeat publish (exit" "$T/b/home/.claude/state/peer-poll.log" && grep -Eq " tower up_hours=[0-9]+ lanes=[0-9]+ mem_free_mb=[0-9]+$" "$T/b/home/.claude/state/heartbeats/tower.txt"'
check "peer_poll.sh also writes and publishes the lane list when lane_board.py is installed (a failure is logged, never stops the poller)" \
  'grep -q "lane list write (exit" "$T/b/home/.claude/state/peer-poll.log" && grep -q "lane list publish (exit" "$T/b/home/.claude/state/peer-poll.log"'

# a scripts folder without lane_board.py: the lane list step is skipped, the heartbeat still goes
mkdir -p "$T/nolb"; for f in "$D"/*; do [ "$(basename "$f")" = lane_board.py ] || ln -s "$f" "$T/nolb/$(basename "$f")"; done
mkdir -p "$T/e/home/.config/afa"; seed e 120 10
printf '*\t00:00\t23:59\n' >"$T/e/home/.config/afa/show-windows.tsv"
run_poll e PEER_SCRIPTS="$T/nolb"
check "without lane_board.py the lane list step is skipped and the heartbeat still publishes" \
  '! grep -q "lane list" "$T/e/home/.claude/state/peer-poll.log" && grep -q "heartbeat publish (exit" "$T/e/home/.claude/state/peer-poll.log"'

mkdir -p "$T/c/home/.config/afa"; seed c 120 3
printf '*\t00:00\t23:59\n' >"$T/c/home/.config/afa/show-windows.tsv"
run_poll c
check "inside a show window: 3 min after the last check is still not due" '! ran c'

mkdir -p "$T/d/home/.config/afa"; seed d 120 10
printf 'Mon,Tue\t19:00\t23:00\n' >"$T/d/home/.config/afa/show-windows.tsv"
run_poll d PEER_POLL_DOW=Wed PEER_POLL_HM=20:00
check "window on other days does not apply" '! ran d'
mkdir -p "$T/d2/home/.config/afa"; seed d2 120 10
printf 'Mon,Tue\t19:00\t23:00\n' >"$T/d2/home/.config/afa/show-windows.tsv"
run_poll d2 PEER_POLL_DOW=Tue PEER_POLL_HM=20:00
check "window on a listed day applies" 'ran d2'
mkdir -p "$T/d3/home/.config/afa"; seed d3 120 10
printf 'Mon,Tue\t19:00\t23:00\n' >"$T/d3/home/.config/afa/show-windows.tsv"
run_poll d3 PEER_POLL_DOW=Tue PEER_POLL_HM=23:30
check "after the window ends it does not apply" '! ran d3'

mkdir -p "$T/e/home/.config/afa"; seed e 120 10
printf '*\t22:00\t02:00\n' >"$T/e/home/.config/afa/show-windows.tsv"
run_poll e PEER_POLL_HM=01:00
check "a window past midnight applies after midnight" 'ran e'
mkdir -p "$T/e2/home/.config/afa"; seed e2 120 10
printf '*\t22:00\t02:00\n' >"$T/e2/home/.config/afa/show-windows.tsv"
run_poll e2 PEER_POLL_HM=23:00
check "a window past midnight applies before midnight" 'ran e2'
mkdir -p "$T/e3/home/.config/afa"; seed e3 120 10
printf '*\t22:00\t02:00\n' >"$T/e3/home/.config/afa/show-windows.tsv"
run_poll e3 PEER_POLL_HM=12:00
check "a window past midnight does not apply at noon" '! ran e3'

mkdir -p "$T/f/home/.config/afa"; seed f 120 10
printf 'garbage line\n*\t25\n' >"$T/f/home/.config/afa/show-windows.tsv"
run_poll f
check "a malformed windows file means no window" '! ran f'

mkdir -p "$T/g/home/.config/afa"; seed g 120 10
printf '*\t00:00\t23:59\n' >"$T/g/home/.config/afa/show-windows.tsv"
run_poll g PEER_POLL_SHOW_CAP=1200
check "PEER_POLL_SHOW_CAP overrides the 5 min cap" '! ran g'

# A short backoff is left alone by the cap (quiet 8 min = 2 min wait; last check 1 min ago: not due even in a window).
mkdir -p "$T/h/home/.config/afa"; seed h 8 1
printf '*\t00:00\t23:59\n' >"$T/h/home/.config/afa/show-windows.tsv"
run_poll h
check "the cap never lengthens a short wait" '! ran h'

# Lean calls: cwd is the lean folder and --disable-slash-commands is passed to both calls.
mkdir -p "$T/i/home/.config/afa"; seed i 120 40
run_poll i FAKE_CHECK="NEW r123456 cc:r789012"
check "check call runs in a lean folder (hub_lean.py or AFA_LEAN_DIR), not in the repos folder" 'grep -q "^$T/i/[^|]*lean|" "$T/i/calls"'
check "both claude calls get --disable-slash-commands" '[ "$(grep -c -- "--disable-slash-commands" "$T/i/calls")" = 2 ]'
check "a plain id in NEW starts the handler (two calls)" '[ "$(wc -l <"$T/i/calls")" = 2 ]'
check "a plain id in NEW marks the exchange live" '[ "$(stat -c %Y "$T/i/home/.claude/state/peer-active.stamp")" -gt "$(date -d "5 minutes ago" +%s)" ]'

mkdir -p "$T/j/home/.config/afa"; seed j 120 40
run_poll j FAKE_CHECK="NEW cc:r789012"
check "a cc-only NEW still starts the handler" '[ "$(wc -l <"$T/j/calls")" = 2 ]'
check "a cc-only NEW does not speed the poll up" '[ "$(stat -c %Y "$T/j/home/.claude/state/peer-active.stamp")" -lt "$(date -d "60 minutes ago" +%s)" ]'

# Issue 249: our own outgoing notes are dropped in code, whatever the model did with the prompt's skip rule.
OWN='[CC>MUSE] NCC-74656: Re game set'
mkdir -p "$T/own1/home/.config/afa"; seed own1 120 40
run_poll own1 FAKE_CHECK="$(printf 'SUBJECT r-111 %s\nSUBJECT r222 [NCC-74656>NX-01] Re: x\nNEW r-111 r222' "$OWN")"
check "own outgoing notes alone: no handler call (check only)" '[ "$(wc -l <"$T/own1/calls")" = 1 ]'
check "own outgoing notes alone: the log says NONE and names the skipped ids" 'grep -q "check (.*): NONE (skipped our own outgoing: r-111 r222)" "$T/own1/home/.claude/state/peer-poll.log"'
check "own outgoing notes alone: the exchange is not marked live" '[ ! -e "$T/own1/home/.claude/state/peer-active.stamp" ] || [ "$(stat -c %Y "$T/own1/home/.claude/state/peer-active.stamp")" -lt "$(date -d "60 minutes ago" +%s)" ]'

mkdir -p "$T/own2/home/.config/afa"; seed own2 120 40
run_poll own2 FAKE_CHECK="$(printf 'SUBJECT r-111 %s\nSUBJECT r333 [MUSE>NCC-74656] Question\nSUBJECT r444 Re: [CC>MUSE] NCC-74656: Re game set\nSUBJECT r555 [CC>MUSE] NCC-74656:no space after the colon\nNEW r-111 r333 r444 r555 r666 cc:r777' "$OWN")"
check "a mix: the handler runs once" '[ "$(wc -l <"$T/own2/calls")" = 2 ]'
check "a mix: only our own outgoing id is dropped (a Hatch note, a Re: answer, an id with no SUBJECT line and a cc: item stay)" \
  '[ "$(grep -- "--model sonnet" "$T/own2/calls" | grep -c "CHECK RESULT[^:]*: NEW r333 r444 r666 cc:r777 ")" = 1 ] && ! grep -- "--model sonnet" "$T/own2/calls" | grep -q "r-111"'
check "a mix: the subject that starts our own tag with no space is still ours" '! grep -- "--model sonnet" "$T/own2/calls" | grep -q "r555"'

mkdir -p "$T/own3/home/.config/afa"; seed own3 120 40
run_poll own3 FAKE_CHECK="$(printf 'Looking at drafts...\nSUBJECT r-111 %s\nNEW r-111' "$OWN")"
check "chatter before the result line is ignored: own note dropped, no handler" '[ "$(wc -l <"$T/own3/calls")" = 1 ]'

# Issue item 17 (29 Nov): our own drafts to Hatch with NO colon after the tower name ("[CC>MUSE] NCC-74656 Band Wagon clips check, Nov 29",
# r9000000000000000006 and r-9000000000000000007) were listed as NEW notes for this machine. They are dropped; real notes from Hatch and NX-01 stay.
mkdir -p "$T/own9/home/.config/afa"; seed own9 120 40
run_poll own9 FAKE_CHECK="$(printf 'SUBJECT r9000000000000000006 [CC>MUSE] NCC-74656 Band Wagon clips check, Nov 29\nSUBJECT r-9000000000000000007 [CC>MUSE] NCC-74656 Band Wagon clips: Switch turntable and still check\nSUBJECT r701 [MUSE>NCC-74656] Band Wagon clips: Switch turntable and still check, Nov 29\nSUBJECT r702 [NX-01>NCC-74656] ledger 2026-11-29\nSUBJECT r703 Re: [CC>MUSE] NCC-74656 Band Wagon clips check\nNEW r9000000000000000006 r-9000000000000000007 r701 r702 r703')"
check "own drafts with no colon: both ids are dropped" '! grep -- "--model sonnet" "$T/own9/calls" | grep -q "r9000000000000000006\|r-9000000000000000007"'
check "own drafts with no colon: the log names both as skipped" 'grep -q "skipped our own outgoing: r9000000000000000006 r-9000000000000000007" "$T/own9/home/.claude/state/peer-poll.log"'
check "own drafts with no colon: a [MUSE>NCC-74656] note, a [NX-01>NCC-74656] note and a Re: answer from Hatch all stay" \
  '[ "$(grep -- "--model sonnet" "$T/own9/calls" | grep -c "CHECK RESULT[^:]*: NEW r701 r702 r703 ")" = 1 ]'

# Line 296 (29 Nov): r9000000000000000006, subject "[CC>MUSE] NCC-74656: ..." (a colon, so the old filter knew it), came back as NEW again because the check
# printed no SUBJECT line for it and an id with no SUBJECT line stays. The handler records such an id as ours (peer_poll_record.sh own), and the poller
# drops a recorded id in code, whatever the check printed. The record is not peer-notes-processed.txt: NX-01's sweep deletes from that one.
mkdir -p "$T/own10/home/.config/afa" "$T/own10/home/.claude/state"; seed own10 120 40
printf 'r9000000000000000006\n' >"$T/own10/home/.claude/state/peer-own-outgoing.txt"
run_poll own10 FAKE_CHECK="$(printf 'NEW r9000000000000000006 r701')"
check "a recorded own id with no SUBJECT line is dropped; a note with none and no record stays" \
  '[ "$(grep -- "--model sonnet" "$T/own10/calls" | grep -c "CHECK RESULT[^:]*: NEW r701 ")" = 1 ] && ! grep -- "--model sonnet" "$T/own10/calls" | grep -q "r9000000000000000006"'
check "the log names the dropped id and the id that had no SUBJECT line" \
  'grep -q "skipped our own outgoing: r9000000000000000006" "$T/own10/home/.claude/state/peer-poll.log" && grep -q "no SUBJECT line for: r701" "$T/own10/home/.claude/state/peer-poll.log"'
mkdir -p "$T/own11/home/.config/afa"; seed own11 120 40
run_poll own11 FAKE_CHECK="$(printf 'SUBJECT r-111111 %s\nNEW r-111111' "$OWN")"
check "an id dropped by its subject is NOT written to the own record (only the handler, which read the draft itself, writes it)" '[ ! -e "$T/own11/home/.claude/state/peer-own-outgoing.txt" ]'
mkdir -p "$T/own12/home/.config/afa"; seed own12 120 40
run_poll own12 FAKE_CHECK="$(printf 'SUBJECT r444444 Re: [CC>MUSE] NCC-74656: Re game set\nNEW r444444')"
check "a Hatch answer (Re: [CC>MUSE] NCC-74656:) stays listed and never lands in the own record" \
  '[ "$(grep -- "--model sonnet" "$T/own12/calls" | grep -c "CHECK RESULT[^:]*: NEW r444444 ")" = 1 ] && [ ! -e "$T/own12/home/.claude/state/peer-own-outgoing.txt" ]'

mkdir -p "$T/own4/home/.config/afa"; seed own4 120 40
run_poll own4 FAKE_CHECK="NEW r-111"
check "no SUBJECT line: the id is kept and handled as before" '[ "$(wc -l <"$T/own4/calls")" = 2 ]'

mkdir -p "$T/own5/home/.config/afa"; seed own5 120 40
run_poll own5 FAKE_CHECK="$(printf 'SUBJECT r-111 "%s"\nNEW r-111' "$OWN")"
check "a quoted subject is still recognised as ours" '[ "$(wc -l <"$T/own5/calls")" = 1 ]'

for v in "indent:  SUBJECT r-111 $OWN" "bullet:- SUBJECT r-111 $OWN" "backtick:\`SUBJECT r-111 $OWN\`" "tab:SUBJECT	r-111	$OWN" "twospace:SUBJECT  r-111  $OWN" \
         "singlequote:SUBJECT r-111 '$OWN'"; do
  n=own_${v%%:*}; mkdir -p "$T/$n/home/.config/afa"; seed "$n" 120 40
  run_poll "$n" FAKE_CHECK="$(printf '%s\nNEW r-111' "${v#*:}")"
  check "a SUBJECT line written with a $n is still read: own note dropped, no handler" '[ "$(wc -l <"$T/$n/calls")" = 1 ]'
done
mkdir -p "$T/own6/home/.config/afa"; seed own6 120 40
run_poll own6 FAKE_CHECK="$(printf 'NEW r-111 cc:r-222\nSUBJECT r-111 %s\nSUBJECT r-222 %s' "$OWN" "$OWN")"
check "SUBJECT lines after the NEW line count, and a cc: item of ours is dropped too" '[ "$(wc -l <"$T/own6/calls")" = 1 ] && grep -q "NONE (skipped our own outgoing: r-111 r-222)" "$T/own6/home/.claude/state/peer-poll.log"'
mkdir -p "$T/own7/home/.config/afa"; seed own7 120 40
run_poll own7 FAKE_CHECK="$(printf 'SUBJECT 1000 %s\nSUBJECT 1e3 [MUSE>NCC-74656] real\nNEW 1e3' "$OWN")"
check "ids are compared as strings: 1000 does not stand for 1e3" '[ "$(wc -l <"$T/own7/calls")" = 2 ]'
mkdir -p "$T/own8/home/.config/afa"; seed own8 120 40
run_poll own8 FAKE_CHECK="$(printf 'SUBJECT r-111 %s\nNEW *' "$OWN")"
check "an item that looks like a glob is kept as an id, not expanded" '[ "$(wc -l <"$T/own8/calls")" = 2 ] && grep -q "check (.*): NEW \*" "$T/own8/home/.claude/state/peer-poll.log"'

mkdir -p "$T/k/home/.config/afa"; seed k 120 40
run_poll k FAKE_CHECK=NONE
check "NONE runs only the check" '[ "$(wc -l <"$T/k/calls")" = 1 ]'

# The record script.
R=$T/rec; mkdir -p "$R"
rec() { PEER_STATE="$R" bash "$D/peer_poll_record.sh" "$@"; }
rec ccseen r789012; rec ccseen r789012
check "ccseen appends the id once" '[ "$(grep -cxF r789012 "$R/peer-muse-cc-seen.txt")" = 1 ]'
check "ccseen refuses a bad id" '! rec ccseen "bad id;rm" 2>/dev/null'
check "ccseen does not touch the processed record" '[ ! -e "$R/peer-notes-processed.txt" ]'
rec own r9000000000000000006; rec own r9000000000000000006
check "own appends the id once, to its own file, never to the processed record" \
  '[ "$(grep -cxF r9000000000000000006 "$R/peer-own-outgoing.txt")" = 1 ] && [ ! -e "$R/peer-notes-processed.txt" ] && [ ! -e "$R/peer-files-waiting.txt" ]'
check "own refuses a bad id" '! rec own "bad id;rm" 2>/dev/null'
rec inbox "[MUSE>CC] note unhandled 30+ min (NX-01 may be down): s | g | r789012"
check "inbox queues the line" 'grep -q "note unhandled 30+ min" "$R/peer-inbox.md"'
# 28 Nov 2026 (Jonathan: "just sending stuff to the hub doesn't mean it gets duplicated on both towers"): the unhandled line led the tower hub
# to start NX-01's work while NX-01 was on it. The line now says to ask NX-01 and wait, and no longer says NX-01 may be down.
check "the unhandled line tells the tower to ask NX-01 with a note" 'grep "r789012" "$R/peer-inbox.md" | grep -q "ask NX-01 with a \[NCC-74656>NX-01\] note"'
check "the unhandled line says wait and never start the work" 'grep "r789012" "$R/peer-inbox.md" | grep -q "wait for its answer" && grep "r789012" "$R/peer-inbox.md" | grep -q "never start the work"'
check "the unhandled line says only a confirmed outage hands it over" 'grep "r789012" "$R/peer-inbox.md" | grep -q "confirmed NX-01 outage"'
check "the unhandled line no longer says NX-01 may be down" '! grep -q "may be down" "$R/peer-inbox.md"'
check "the note id is still the last field" 'grep "r789012" "$R/peer-inbox.md" | grep -q " | r789012\$"'
rec inbox "[MUSE>CC] note unhandled 30+ min (NX-01 may be down): $(printf 'x%.0s' $(seq 1 420)) | gist | r424242"
check "a long subject is cut, never the instruction or the id" 'grep "r424242" "$R/peer-inbox.md" | grep -q "never start the work" && grep "r424242" "$R/peer-inbox.md" | grep -q " | r424242\$"'
rec inbox "[MUSE>CC] note unhandled 30+ min (NX-01 may be down): s | g | r789012"
check "the same note id queued twice writes one line" '[ "$(grep -c "| r789012\$" "$R/peer-inbox.md")" = 1 ]'
check "a repeat says it was already queued" '[ "$(rec inbox "x | y | r789012")" = "already queued: r789012" ]'
rec inbox "another note | what | r555555"
check "a line that is not an unhandled-note line is left as written" '! grep "r555555" "$R/peer-inbox.md" | grep -q "NX-01"'
check "a different id is still queued" '[ "$(grep -c "| r555555\$" "$R/peer-inbox.md")" = 1 ]'
rec inbox "a line with no id field"
rec inbox "a line with no id field"
check "a line with no id-shaped last field is always added" '[ "$(grep -c "a line with no id field" "$R/peer-inbox.md")" = 2 ]'
rec processed r111111
check "processed still works" 'grep -qxF r111111 "$R/peer-notes-processed.txt"'
check "an unknown verb is refused" '! rec nonsense 2>/dev/null'

# The prompts.
need() { grep -qF -- "$2" "$D/$1" && ok "$3" || bad "$3 ($1 lacks: $2)"; }
need peer_poll.check.prompt 'subject:"MUSE>CC"' 'check prompt: looks for [MUSE>CC] notes'
need peer_poll.check.prompt '30 or more minutes' 'check prompt: only old ones'
need peer_poll.check.prompt 'peer-muse-cc-seen.txt' 'check prompt: skips ones already queued'
need peer_poll.check.prompt 'cc:<id>' 'check prompt: marks them cc:<id>'
need peer_poll.check.prompt 'NONE' 'check prompt: NONE verdict kept'
need peer_poll.handle.prompt '"[CC>MUSE] NCC-74656: <topic>" to Hatch' 'handle prompt: the tower writes to Hatch under the [CC>MUSE] tag (Hatch wakes only on it)'
need peer_poll.check.prompt 'starts with "[CC>MUSE] NCC-74656" (a colon after it or none' 'check prompt: skips its own [CC>MUSE] NCC-74656 notes, colon or not (step 3 matches them)'
check "tower prompts no longer tell it to write [NCC-74656>MUSE]" '! grep -q "\"\[NCC-74656>MUSE\] <topic>\"" "$D/peer_poll.handle.prompt"'
need peer_poll.handle.prompt 'NEVER answers one' 'handle prompt: never answers a [MUSE>CC] note'
need peer_poll.handle.prompt 'peer_poll_record.sh ccseen' 'handle prompt: records the cc note as seen'
need peer_poll.handle.prompt 'peer_poll_record.sh own <id>' 'handle prompt: records our own outgoing draft as ours, never as processed'
need peer_poll.handle.prompt 'is Hatch answering this machine: it is a note for this machine, never own' 'handle prompt: a Re: [CC>MUSE] NCC-74656 answer from Hatch is never recorded as own'
need peer_poll.handle.prompt 'no reply, no draft' 'handle prompt: no reply or draft for cc'
need peer_poll.handle.prompt 'Never call label_message' 'handle prompt: no labels'
check "check prompt no longer says to never look for [MUSE>CC]" '! grep -q "Never look for" "$D/peer_poll.check.prompt"'

# Issue 143: a note with attached files is never recorded as processed (NX-01's sweep deletes from that record, and the files
# go with the note: 19 and 23 Nov 2026). The draft read leaves attachments out, so it queues the note for NX-01 instead.
rec files r-9000000000000000008
check "files: records the id in peer-files-waiting.txt" 'grep -qxF r-9000000000000000008 "$R/peer-files-waiting.txt"'
check "files: does NOT touch the processed record" '! grep -q r-9000000000000000008 "$R/peer-notes-processed.txt"'
rec files r-9000000000000000008
check "files: the same id twice is one line" '[ "$(grep -cxF r-9000000000000000008 "$R/peer-files-waiting.txt")" = 1 ]'
check "files: refuses a bad id and writes nothing" '! rec files "bad id;rm" 2>/dev/null && [ "$(wc -l <"$R/peer-files-waiting.txt")" = 1 ]'
check "files: needs an id" '! rec files 2>/dev/null'
check "files: the file name never matches the processed-file glob notes_check.py reads" \
  '! case peer-files-waiting.txt in peer-*processed*.txt) true;; *) false;; esac'
rec inbox "files waiting: ask NX-01 to pull | [MUSE>NCC-74656] six lines, files attached | r-9000000000000000008"
check "files waiting line queues on the peer inbox" 'grep -q "files waiting: ask NX-01 to pull" "$R/peer-inbox.md"'

# 25-26 Nov 2026: note 1a0e000000000005 was queued five times. The real sequence: files <id>, inbox, the hub ticks the line (which appends
# "| done ..." after the id), then the handler sees the note again and runs files <id> and inbox again. One line must stay.
N=1a0e000000000005
rec files $N
rec inbox "files waiting: ask NX-01 to pull | [MUSE>NCC-74656] RouteNote question | $N"
check "replay: the first files + inbox for a new note queues one line" '[ "$(grep -c "| $N" "$R/peer-inbox.md")" = 1 ]'
sed -i "/| $N\$/{s/^- \[ \]/- [x]/;s/\$/ | done 26 Nov: already answered/}" "$R/peer-inbox.md"
check "replay: the tick appended after the id (the id is no longer the last field)" 'grep -q "^- \[x\] .*| $N | done 26 Nov" "$R/peer-inbox.md"'
rec files $N
check "replay: the second inbox after the tick is refused" '[ "$(rec inbox "files waiting: ask NX-01 to pull | [MUSE>NCC-74656] RouteNote question | $N")" = "already queued: $N" ]'
check "replay: still one line for the note" '[ "$(grep -c "| $N" "$R/peer-inbox.md")" = 1 ]'
mkdir -p "$R/hub-inbox-archive"
printf -- '- [x] 2026-11-01 09:00 | old note | what | r-archived-77 | done 2 Nov: ok\n' >"$R/hub-inbox-archive/2026-11.md"
check "dedupe: an id moved to the inbox archive is refused too" '[ "$(rec inbox "old note | what | r-archived-77")" = "already queued: r-archived-77" ]'
check "dedupe: the archive refusal wrote nothing" '! grep -q "r-archived-77" "$R/peer-inbox.md"'
rec processed r-processed-test-456
rec inbox "some note | needs work | r-processed-test-456"
check "dedupe: an id in the processed record is still queued the first time (handler order is processed, then inbox)" \
  '[ "$(grep -c "r-processed-test-456" "$R/peer-inbox.md")" = 1 ]'

# The handler must get the check result and must skip files-waiting ids: in the real log it was told "no check result came" and rebuilt the
# list from Gmail itself, which ignored peer-files-waiting.txt (peer_poll.sh passed only the prompt text).
mkdir -p "$T/hc/home/.config/afa"; seed hc 120 40
run_poll hc FAKE_CHECK="NEW r-abc-123456 cc:r-def-123456"
check "handler call carries the check result line" '[ "$(grep -- "--model sonnet" "$T/hc/calls" | grep -c "NEW r-abc-123456 cc:r-def-123456")" = 1 ]'
need peer_poll.handle.prompt 'peer-files-waiting.txt' 'handle prompt: a note listed in peer-files-waiting.txt is skipped'

check "usage names the files verb" '[ -n "$(rec nonsense 2>&1 | grep "files <id>")" ]'

need peer_poll.handle.prompt 'peer_poll_record.sh files <id>' 'handle prompt: a note with files is recorded with the files verb'
need peer_poll.handle.prompt 'files waiting: ask NX-01 to pull' 'handle prompt: and queued as "files waiting: ask NX-01 to pull"'
need peer_poll.handle.prompt 'Do NOT run peer_poll_record.sh processed for this note' 'handle prompt: never processed for a note with files'
# Issue 232: a note is a note with files only when Gmail's own search (has:attachment / has:drive) returned it, never because its text talks
# about files. The draft read leaves attachments out (proved 27 Nov 2026), so has-files takes the search result's ids.
S=r-9000000000000000004   # the 26 Nov status ask: body names Brass-turntable.mp4 and Brass-still.png, no attachment
check "has-files: the 232 note (talks about files, not in the has:attachment result) gets no files label" '[ "$(rec has-files $S r-111111111111 r-222222222222)" = "no files" ] && ! rec has-files $S r-111111111111 >/dev/null'
check "has-files: an empty search result means no files" '! rec has-files $S >/dev/null'
check "has-files: the same note found by the has:attachment search gets the files label" '[ "$(rec has-files $S r-111111111111 $S)" = "files" ] && rec has-files $S $S >/dev/null'
check "has-files: an id that only contains the note id is not a match" '! rec has-files r-9000000000000000004 r-90000000000000000009 >/dev/null'
check "has-files: refuses a bad id" '! rec has-files "bad id;rm" x 2>/dev/null'
need peer_poll.handle.prompt 'has:attachment OR has:drive' 'handle prompt: evidence is the has:attachment / has:drive search (232)'
need peer_poll.handle.prompt 'peer_poll_record.sh has-files <id>' 'handle prompt: step 1b calls has-files (232)'
need peer_poll.handle.prompt 'and the words of the note never decide' 'handle prompt: the words of a note are never evidence (232)'
need peer_poll.handle.prompt 'treat every note of that run as a note with files' 'handle prompt: a failed search holds the notes (232)'
need peer_poll.handle.prompt 'carries a nextPageToken, treat it as a failed search' 'handle prompt: a full page of search results holds the notes (232)'
need peer_poll.handle.prompt 'subject:"MUSE>NCC-74656"' 'handle prompt: the search is limited to the note subjects (232)'
need peer_poll.handle.prompt 'Only the exact output "no files" releases a note' 'handle prompt: only "no files" releases a note (232)'
check "handle prompt: file names no longer count as files by themselves" '! grep -q "or list file names" "$D/peer_poll.handle.prompt" && ! grep -q "treat it as if it does" "$D/peer_poll.handle.prompt"'
need peer_poll.handle.prompt '(Never for a note with files' 'handle prompt: step 2 points back at the files rule'
check "handle prompt: the files check comes before the processed step" \
  '[ "$(grep -n "^1b. FILES CHECK" "$D/peer_poll.handle.prompt" | cut -d: -f1)" -lt "$(grep -n "^2. Record it" "$D/peer_poll.handle.prompt" | cut -d: -f1)" ]'
need peer_poll.check.prompt 'peer-files-waiting.txt' 'check prompt: skips a note already handed to NX-01 for its files'
need peer_poll.check.prompt 'in neither of those two files' 'check prompt: a note in either file is not NEW'

# Issue 137 (21 Nov 2026: NX-01's answer to the tower's question was recorded as "needs no reply and no work", no wait was ticked, and the hub and a lane
# waited a day and a half on an answer already in hand): a note that ANSWERS a question we asked is work for the hub, in both handle prompts.
need peer_poll.handle.prompt 'it is work for the hub, never "no work"' 'handle prompt (peer): an answer to our question is work for the hub, never "no work" (137)'
need peer_poll.handle.prompt 'peer_poll_record.sh tick' 'handle prompt (peer): the answer ticks the matching wait (137)'
need peer_poll.handle.prompt 'Only a pure acknowledgement' 'handle prompt (peer): only a pure acknowledgement may be recorded with no line (137)'
need muse_poll.handle.prompt 'it is work for the hub, never "no work"' 'handle prompt (muse): an answer to our question is work for the hub, never "no work" (137)'
need muse_poll.handle.prompt 'Only a pure acknowledgement' 'handle prompt (muse): only a pure acknowledgement may be recorded with no line (137)'
check "handle prompts: the old 'answers a question' clause no longer sends the answer to a reply draft" \
  '! grep -q "If it answers a question this machine asked, or asks" "$D/peer_poll.handle.prompt" && ! grep -q "If it answers a question Claude asked, or asks" "$D/muse_poll.handle.prompt"'
# The replay: the tower's board holds "Waiting on NX-01: ScriptHammer production test-user check | <our note id>". peer_poll_record.sh open lists it,
# tick closes exactly that one with the answer's draft id, and the Hub: line is queued once.
R=$T/answer137; mkdir -p "$R/state"
printf -- "- [ ] $(date +%F) 10:00 | Waiting on NX-01: ScriptHammer production test-user check | r111111111111\n- [ ] $(date +%F) 10:05 | Waiting on NX-01: another question | r222222222222\n" >"$R/state/peer-inbox.md"
check "peer_poll_record.sh open lists the open waits, read-only" \
  'PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" open "Waiting on NX-01" | grep -q "ScriptHammer production test-user check"'
check "peer_poll_record.sh tick closes the one matching wait with the answer draft id" \
  'PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" tick "ScriptHammer production test-user check" "answered in r900000000000000010: public value is not live, no rotation" >/dev/null && grep -q "^- \[x\].*ScriptHammer production test-user check.*r900000000000000010" "$R/state/peer-inbox.md" && grep -q "^- \[ \].*another question" "$R/state/peer-inbox.md"'
PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" inbox "Hub: ScriptHammer production test-user check answered | public_value_works false on both accounts, no rotation needed | r900000000000000010" >/dev/null
PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" inbox "Hub: ScriptHammer production test-user check answered | public_value_works false on both accounts, no rotation needed | r900000000000000010" >/dev/null
check "the answer is queued as one Hub: line, even when the note is handled twice" '[ "$(grep -c "^- \[ \].*| Hub: ScriptHammer production test-user check answered" "$R/state/peer-inbox.md")" = 1 ]'
check "peer_poll_record.sh tick with no match changes nothing and says so" \
  '! PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" tick "no such wait" "x" >/dev/null 2>&1; [ "$(grep -c "^- \[x\]" "$R/state/peer-inbox.md")" = 1 ]'

# Issue 35 (31 Oct 2026: a note carrying the owner's directive was filed as processed with nothing acted on): both handle prompts queue a Hub: DIRECTIVE line.
need peer_poll.handle.prompt 'Hub: DIRECTIVE <topic>' 'handle prompt (peer): a note carrying a directive queues a Hub: DIRECTIVE line (35)'
need peer_poll.handle.prompt 'a directive is handled only once that line is queued' 'handle prompt (peer): processed is not enough for a directive (35)'
need muse_poll.handle.prompt 'Hub: DIRECTIVE <topic>' 'handle prompt (muse): a note carrying a directive queues a Hub: DIRECTIVE line (35)'
need muse_poll.handle.prompt 'a directive is handled only once that line is queued' 'handle prompt (muse): processed is not enough for a directive (35)'
check "directive line: a Hub: DIRECTIVE line is queued through the record script and stays open for the hub" \
  'R=$T/dir35; mkdir -p "$R/state"; PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" inbox "Hub: DIRECTIVE tonight order | stop the install after 7 PM | r350000000000000001" >/dev/null && grep -q "^- \[ \].*Hub: DIRECTIVE tonight order" "$R/state/peer-inbox.md"'
# Issue 38: a note that asks for work, with no lane or Job line behind it, is not ticked.
need peer_poll.handle.prompt 'TICKING A WORK REQUEST' 'handle prompt (peer): a work request is ticked only with a lane or Job line (38)'
R=$T/work38; mkdir -p "$R/state"
printf -- "- [ ] $(date +%F) 10:00 | [NX-01>NCC-74656] please redo the capture | needs real work, one line | NO OWNER YET, owner due $(date +%F) | r380000000000000001\n" >"$R/state/peer-inbox.md"
check "tick of a no-owner work request with a note that names no lane is refused and the line stays open" \
  '! PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" tick "please redo the capture" "handled, nothing more to do" >/dev/null 2>&1 && grep -q "^- \[ \].*please redo the capture" "$R/state/peer-inbox.md"'
check "tick of a no-owner work request with a note that names a lane goes through" \
  'PEER_STATE="$R/state" bash "$D/peer_poll_record.sh" tick "please redo the capture" "lane recapture-2 holds it" >/dev/null && grep -q "^- \[x\].*please redo the capture" "$R/state/peer-inbox.md"'

# 1 Dec 2026 (hub job, board line of 1 Dec 10:08): a question from NX-01 sat a day with no lane until its ledger asked. A queued line for a
# [NX-01>NCC-74656] note now carries an owner: either the lane the handler named ("lane <name>" or a dated lane folder) or the marker "NO OWNER
# YET" with the day it must get one. The id stays the last field (the duplicate check reads it), and the 400-character cap cuts the subject first.
OW=$T/owner; mkdir -p "$OW/lanes/2026-11-28-hub-jobs" "$OW/lanes/2026-11-30-band-tracks"
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] Re: rotation 401 | why did the 1246 admin rotation answer HTTP 401 | r-900000000000000011" >/dev/null
check "a question from NX-01 with no lane named is queued with the NO OWNER YET marker" 'grep "r-900000000000000011" "$OW/peer-inbox.md" | grep -q "NO OWNER YET"'
check "the marker line still ends with the note id" '[ "$(grep "r-900000000000000011" "$OW/peer-inbox.md" | sed "s/.* | //")" = "r-900000000000000011" ]'
check "the marker names the day it is due and carries no lane word the ledger could read as a lane name" \
  'l=$(grep "r-900000000000000011" "$OW/peer-inbox.md"); echo "$l" | grep -q "owner due $(date +%F)" && ! echo "$l" | grep -Eiq "\blane[ :=]+[a-z0-9]"'
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] Re: Game PR 394 | update 394 onto main, lane band-tracks has the recapture | r-300000000000000001" >/dev/null
check "a line that names a lane that exists is left as it is" 'grep "r-300000000000000001" "$OW/peer-inbox.md" | grep -q "lane band-tracks" && ! grep "r-300000000000000001" "$OW/peer-inbox.md" | grep -q "NO OWNER YET"'
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] Re: sound gate | check 2026-11-28-hub-jobs for it | r-300000000000000002" >/dev/null
check "a dated lane folder name that exists counts as an owner" 'grep "r-300000000000000002" "$OW/peer-inbox.md" | grep -q "2026-11-28-hub-jobs" && ! grep "r-300000000000000002" "$OW/peer-inbox.md" | grep -q "NO OWNER YET"'
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[MUSE>NCC-74656] Band Wagon clips | daily check | r-300000000000000003" >/dev/null
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "Hub: PR 394 merge blockers answered | NX-01 says 387 first | r-300000000000000004" >/dev/null
check "a note from Hatch and a Hub: answer line are queued and do not get the marker (only questions from NX-01)" \
  '[ "$(grep -cE "r-300000000000000003|r-300000000000000004" "$OW/peer-inbox.md")" = 2 ] && ! grep -E "r-300000000000000003|r-300000000000000004" "$OW/peer-inbox.md" | grep -q "NO OWNER YET"'
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] which lane owns the 1246 rotation? | needs a lane for the fix, lane xy and lane nosuchlane | r-300000000000000006" >/dev/null
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] $(printf 'x%.0s' $(seq 1 420)) | gist | r-300000000000000005" >/dev/null
check "the word lane in the note's own words, or a lane that has no folder, is not an owner" 'grep "r-300000000000000006" "$OW/peer-inbox.md" | grep -q "NO OWNER YET"'
check "a long subject is cut, never the marker or the id, and the line stays within the cap" \
  'l=$(grep "r-300000000000000005" "$OW/peer-inbox.md" | sed "s/^- \[ \] [0-9-]* [0-9:]* | //"); echo "$l" | grep -q "NO OWNER YET" && [ "${l##* | }" = "r-300000000000000005" ] && [ ${#l} -le 400 ]'
PEER_STATE="$OW" bash "$D/peer_poll_record.sh" inbox "[NX-01>NCC-74656] Re: rotation 401 | again | r-900000000000000011" >/dev/null
check "the same note id is still queued once" '[ "$(grep -c "r-900000000000000011" "$OW/peer-inbox.md")" = 1 ]'
check "the handler prompt tells the poller to name the owner lane and says what the marker means" \
  'grep -q "NO OWNER YET" "$D/peer_poll.handle.prompt" && grep -q "lane <name>" "$D/peer_poll.handle.prompt"'

# 3 Dec 2026: the handler may deliver a [NX-01>NCC-74656] order to a lane, through the checked wrapper lane_send.sh and no lane.sh call of its own
# (lane.sh takes the last mode flag, so a "lane.sh --send:*" prefix rule would also let "--send --recycle x" through: PR 457 security review).
check "peer_poll.sh allows lane_send.sh and no lane.sh call" \
  '[ "$(grep -o "Bash(\$S/lane[._a-z]*sh[^)]*)" "$D/peer_poll.sh" | sort -u)" = "Bash(\$S/lane_send.sh:*)" ]'
check "muse_poll.sh allows lane_send.sh and no lane.sh call" \
  '[ "$(grep -o "Bash(\$S/lane[._a-z]*sh[^)]*)" "$D/muse_poll.sh" | sort -u)" = "Bash(\$S/lane_send.sh:*)" ]'
check "peer handler prompt: order delivery rule, confirm text, outside text never forwarded" \
  'grep -q "ORDER DELIVERY" "$D/peer_poll.handle.prompt" && grep -q "confirmed in its transcript" "$D/peer_poll.handle.prompt" && grep -q "never forwarded as an order" "$D/peer_poll.handle.prompt"'
# lane_send.sh: a fake lane.sh beside a copy shows what reaches it and what is refused before it.
mkdir -p "$T/ls"; cp "$D/lane_send.sh" "$T/ls/"; printf '#!/usr/bin/env bash\necho "LANE.SH $*"\n' >"$T/ls/lane.sh"; chmod +x "$T/ls/lane_send.sh" "$T/ls/lane.sh"
check "lane_send.sh passes a plain order as lane.sh --send <name> <text>" \
  '[ "$("$T/ls/lane_send.sh" rec-137 "stop at 7 PM ET")" = "LANE.SH --send rec-137 stop at 7 PM ET" ]'
for bad in "--recycle|go" "-x|go" "a b|go" "rec-137|/clear" "rec-137|!rm x" "rec-137|--model opus" "rec-137|" "rec-137|#note" "rec-137|@file" "rec-137|&bg" "rec-137|?help" "rec-137| leading space" "rec-137| nbsp start" "rec-137|two
lines"; do
  check "lane_send.sh refuses [${bad%%|*}] [${bad#*|}]" '! "$T/ls/lane_send.sh" "${bad%%|*}" "${bad#*|}" >/dev/null 2>&1'
done
check "lane_send.sh refuses one argument and three arguments" '! "$T/ls/lane_send.sh" rec-137 >/dev/null 2>&1 && ! "$T/ls/lane_send.sh" rec-137 a b >/dev/null 2>&1'

# 23 Dec 2026: the lane board lost this tower's lanes at 10 PM, because publishing sat behind the after-hours exit. Publishing calls no
# model, so it runs at every hour; its own stamp keeps it to one round every 10 minutes.
published() { grep -c "$2 publish (exit" "$T/$1/home/.claude/state/peer-poll.log" 2>/dev/null; }
run_poll n PEER_POLL_HOUR=23
check "after hours with no recent note: the heartbeat and the lane list are still published" \
  '[ "$(published n heartbeat)" = 1 ] && [ "$(published n "lane list")" = 1 ]'
check "after hours with no recent note: no model is called" '! ran n'
run_poll n PEER_POLL_HOUR=23
check "a minute later: not published again" '[ "$(published n heartbeat)" = 1 ]'
touch -d "11 minutes ago" "$T/n/home/.claude/state/peer-publish.stamp"
run_poll n PEER_POLL_HOUR=23
check "11 minutes later: published again" '[ "$(published n heartbeat)" = 2 ] && [ "$(published n "lane list")" = 2 ]'
# the heartbeat line is kept current, so an old one means the tower or its poller is down, not that a day has not passed
old="$(date -Iseconds -d "3 hours ago") tower up_hours=1 lanes=0 mem_free_mb=1"
printf '%s\n' "$old" >"$T/n/home/.claude/state/heartbeats/tower.txt"
touch -d "11 minutes ago" "$T/n/home/.claude/state/peer-publish.stamp"
run_poll n PEER_POLL_HOUR=23
check "a heartbeat line 3 hours old is rewritten" '[ "$(cat "$T/n/home/.claude/state/heartbeats/tower.txt")" != "$old" ]'

# The public-repo rule: no mailbox address or home-network IP in anything this test covers.
for f in peer_poll.sh peer_poll.check.prompt peer_poll.handle.prompt peer_poll_record.sh; do
  check "$f: no email address or LAN IP" '! grep -Eq "[A-Za-z0-9._-]+@[A-Za-z0-9-]+\.[a-z]{2,}|192\.168\." "$D/$f"'
done

[ "$fails" = 0 ] && echo "ok - peer poller" || { echo "$fails failed" >&2; exit 1; }
