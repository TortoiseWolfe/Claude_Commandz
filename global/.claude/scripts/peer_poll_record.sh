#!/usr/bin/env bash
# The only writes the unattended peer notes poller (NCC-74656) may make:
#   peer_poll_record.sh processed <note-id>   -> appends the ID to the handled-notes state file
#   peer_poll_record.sh files <note-id>       -> a note with attached files: skipped by the next checks, NOT recorded as processed
#   peer_poll_record.sh inbox "<one line>"    -> queues a line for Jonathan's next Claude session
#   peer_poll_record.sh ccseen <note-id>     -> an old [MUSE>CC] note was queued for the hub: never queue it twice
#   peer_poll_record.sh own <note-id>         -> a draft this machine wrote itself (to Hatch or NX-01): never listed as a new note again
#   peer_poll_record.sh open [prefix]         -> the open lines of this machine's board (read-only), e.g. open "Waiting on NX-01"
#   peer_poll_record.sh tick "<unique substring>" "<note>" -> ticks the one open line holding that substring, with the answer's draft id in the note
#   peer_poll_record.sh active              -> a note just went out: the poller checks every minute
#                                                again, backing off as the exchange goes quiet
set -euo pipefail
STATE=${PEER_STATE:-$HOME/.claude/state}
case "${1:-}" in
  processed)
    id="${2:?note id}"
    [[ "$id" =~ ^[A-Za-z0-9_-]{6,40}$ ]] || { echo "bad id" >&2; exit 1; }
    grep -qxF "$id" "$STATE/peer-notes-processed.txt" 2>/dev/null || echo "$id" >>"$STATE/peer-notes-processed.txt"
    ;;
  inbox)
    line="${2:?text}"
    line="${line//$'\n'/ }"
    # A line whose last "|" field is a note id is not added if that id is already a field of ANY inbox line: open, ticked ("| done ..."
    # is appended after the id once a line is ticked, so the id is no longer the last field), or moved to the archive folder
    # (hub_inbox_archive.py writes ../hub-inbox-archive/*.md beside the inbox). 25-26 Nov 2026: a ticked "files waiting" line did not
    # stop the same note being queued five times. The id is checked on its own, whatever the rest of the line says.
    # peer-notes-processed.txt is NOT checked here: the handler records "processed" first and queues the line second (step 2, then 3).
    qid=${line:0:400}; qid=${qid##* | }
    if [[ "${line:0:400}" == *" | "*" | "* && "$qid" =~ ^[A-Za-z0-9_-]{6,40}$ ]]; then
      shopt -s nullglob
      files=("$STATE/peer-inbox.md" "$STATE"/hub-inbox-archive/*.md)
      shopt -u nullglob
      for f in "${files[@]}"; do
        [[ -s "$f" ]] || continue
        if awk -v id="$qid" '/^- \[[ x]\] /{n=split($0,a," [|] "); for(i=1;i<=n;i++){x=a[i]; sub(/^[ \t]+/,"",x); sub(/[ \t]+$/,"",x); if(x==id){f=1; exit}}} END{exit !f}' "$f"; then
          echo "already queued: $qid"
          exit 0
        fi
      done
    fi
    # 28 Nov 2026 (Jonathan: "just sending stuff to the hub doesn't mean it gets duplicated on both towers"): the line for a [MUSE>CC] note
    # that sat 30+ minutes said "NX-01 may be down", and the tower hub started NX-01's work while NX-01 was on it. The line now tells the
    # tower to ask NX-01 with a [NCC-74656>NX-01] note and wait; only a confirmed NX-01 outage hands the work over. The instruction goes
    # in front of the id (the id stays the last field, which the duplicate check reads), and a long subject is cut, never the instruction.
    if [[ "$line" == "[MUSE>CC] note unhandled"* && "$line" != *"[NCC-74656>NX-01]"* && "$line" == *" | "* && "${line##* | }" =~ ^[A-Za-z0-9_-]{1,64}$ ]]; then
      mid="ask NX-01 with a [NCC-74656>NX-01] note and wait for its answer; never start the work; only a confirmed NX-01 outage hands it over"
      id_field="${line##* | }"; body="${line% | *}"
      body="${body//(NX-01 may be down)/(NX-01 has not answered it yet)}"
      room=$((400 - ${#mid} - ${#id_field} - 6))
      line="${body:0:$room} | $mid | $id_field"
    fi
    # 1 Dec 2026 (hub job, board line of 1 Dec 10:08): NX-01's 30 Nov question about the 1246 rotation (HTTP 401) sat a day with no lane until its
    # ledger asked. This poller cannot start a lane, so a queued question from NX-01 must say who owns it: the handler writes "lane <name>" (or a
    # dated lane folder) when a lane already holds the work; when it names none, the marker below says the line has no owner and that one is due
    # today, so the hub's morning look and the ledger show it the same day. Only [NX-01>NCC-74656] lines are marked (a Hub: answer line, a note
    # from Hatch and an answer already queued are not questions). The marker avoids the word "lane" followed by a name, which the ledger would read
    # as a lane called that. The id stays the last field; a long subject is cut, never the marker or the id.
    # An owner counts only when the lane it names is a real folder under $STATE/lanes (what notes_ledger.py's find_lane does): the words of the
    # note's own subject ("which lane owns the rotation?") must not pass as one.
    owned=0
    if [[ "$line" == "[NX-01>NCC-74656]"* && "$line" == *" | "* && "${line##* | }" =~ ^[A-Za-z0-9_-]{6,40}$ ]]; then
      while IFS= read -r n; do
        [ -n "$n" ] || continue
        if [ -e "$STATE/lanes/$n" ] || compgen -G "$STATE/lanes/*-$n" >/dev/null; then owned=1; fi
      done < <(grep -oiE '\blane[ :=]+[a-z0-9][a-z0-9_-]{2,}' <<<"${line% | *}" | sed -E 's/^[Ll][Aa][Nn][Ee][ :=]+//' | tr 'A-Z' 'a-z')
      while IFS= read -r n; do
        [ -n "$n" ] || continue
        if [ -e "$STATE/lanes/$n" ]; then owned=1; fi
      done < <(grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}-[A-Za-z0-9][A-Za-z0-9_-]+' <<<"${line% | *}")
    fi
    if [[ "$line" == "[NX-01>NCC-74656]"* && "$line" == *" | "* && "${line##* | }" =~ ^[A-Za-z0-9_-]{6,40}$ && "$owned" = 0 ]]; then
      mid="NO OWNER YET, owner due $(date +%F): the hub gives this a lane-owner today and writes lane=<name> in this line"
      id_field="${line##* | }"; body="${line% | *}"
      room=$((400 - ${#mid} - ${#id_field} - 6))
      line="${body:0:$room} | $mid | $id_field"
    fi
    printf -- '- [ ] %s | %s\n' "$(date '+%F %H:%M')" "${line:0:400}" >>"$STATE/peer-inbox.md"
    ;;
  files)
    # A note that carries files this machine cannot see (the connector read of a draft leaves its attachments out; has-files below asks Gmail's search). Recorded here so the
    # poller does not pick it up again every minute, and NEVER in peer-notes-processed.txt: that file is the read record
    # NX-01's sweep deletes from, and the files would be lost with the note (19 and 23 Nov 2026, issue 143).
    # The name must not match peer-*processed*.txt, which notes_check.py reads as a processed-ids file.
    id="${2:?note id}"
    [[ "$id" =~ ^[A-Za-z0-9_-]{6,40}$ ]] || { echo "bad id" >&2; exit 1; }
    grep -qxF "$id" "$STATE/peer-files-waiting.txt" 2>/dev/null || echo "$id" >>"$STATE/peer-files-waiting.txt"
    ;;
  has-files)
    # has-files <id> [<id with an attachment or Drive link>...]: exit 0 when <id> is in the list, 1 when it is not. The list is what Gmail's own
    # search returned for "has:attachment" / "has:drive" (list_drafts for drafts, search_threads for sent notes): a draft read through the
    # connector leaves its attachments out (proved 27 Nov 2026), so a note's words and the read's fields are never the evidence (issue 232).
    id="${2:?note id}"
    [[ "$id" =~ ^[A-Za-z0-9_-]{6,40}$ ]] || { echo "bad id" >&2; exit 2; }
    shift 2
    for other in "$@"; do [ "$other" = "$id" ] && { echo "files"; exit 0; }; done
    echo "no files"; exit 1
    ;;
  own)
    # own <id>: a draft or note THIS machine wrote (to Hatch or NX-01). The poller drops a listed id found here. It is NOT peer-notes-processed.txt,
    # which NX-01's sweep deletes from: an own draft recorded as processed could be deleted before Hatch reads it (29 Nov 2026, lines 291, 292, 296).
    # The name must not match peer-*processed*.txt, which notes_check.py reads as a processed-ids file.
    id="${2:?note id}"
    [[ "$id" =~ ^[A-Za-z0-9_-]{6,40}$ ]] || { echo "bad id" >&2; exit 1; }
    grep -qxF "$id" "$STATE/peer-own-outgoing.txt" 2>/dev/null || echo "$id" >>"$STATE/peer-own-outgoing.txt"
    ;;
  ccseen)
    id="${2:?note id}"
    [[ "$id" =~ ^[A-Za-z0-9_-]{6,40}$ ]] || { echo "bad id" >&2; exit 1; }
    grep -qxF "$id" "$STATE/peer-muse-cc-seen.txt" 2>/dev/null || echo "$id" >>"$STATE/peer-muse-cc-seen.txt"
    ;;
  active)
    touch "$STATE/peer-active.stamp"
    ;;
  open|tick)
    # Issue 137: a note that answers a question this machine asked closes the wait it was kept open for. Both go through muse_poll_record.sh
    # on this machine's own board ($STATE/peer-inbox.md): "open [prefix]" prints the open lines only, "tick <unique substring> <note>" ticks
    # exactly one of them (a dated backup is kept; no match or two matches ticks nothing and exits 1).
    # Issue 38: a line that asks for work and has no owner yet ("NO OWNER YET", added by inbox above) is ticked only when the tick note names a lane
    # or a Job line, so a request is never closed with nothing behind it (a ticked note's text was later swept from Gmail and lost).
    if [ "$1" = tick ] && [ -n "${2:-}" ]; then
      hit=$(HUB_INBOX="$STATE/peer-inbox.md" bash "$(dirname "$(readlink -f "$0")")/muse_poll_record.sh" open --all --full 2>/dev/null | grep -F -- "$2" | grep -F "NO OWNER YET" || true)
      if [ -n "$hit" ] && ! printf '%s' "${3:-}" | grep -qE 'lane [A-Za-z0-9][A-Za-z0-9_-]*|lane=[A-Za-z0-9]|Job:'; then
        echo "refused: that line asks for work and has no owner; tick it only with a note that names the lane or the Job line holding the work" >&2
        exit 1
      fi
    fi
    HUB_INBOX="$STATE/peer-inbox.md" exec bash "$(dirname "$(readlink -f "$0")")/muse_poll_record.sh" "$@"
    ;;
  *) echo "usage: $0 processed <id> | files <id> | has-files <id> [ids with attachments] | ccseen <id> | own <id> | inbox \"<line>\" | open [prefix] | tick \"<unique substring>\" \"<note>\" | active" >&2; exit 2 ;;
esac
