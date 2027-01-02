#!/usr/bin/env bash
# Client-mail check, shared by the notes poller (muse_poll.sh) and /prep.
#   muse_poll_client_check.sh
# Reads the client senders from the private hub file (hub/client-senders.tsv: client, repo_dir, kind,
# gmail_from), lists every message from those senders in the last two days with gmail_api.py messages-list
# (the Gmail API, metadata only, never a body; no model pass, so IDs can't be garbled), then drops the IDs already absorbed. Prints one line per new message:
#   NEW <message id> | <From> | <Subject> | <Date>
# Only mail a client actually sent counts: the check prints each message's labels, and anything labelled
# DRAFT or SENT (our own drafts and replies, which ride along inside a matched thread) is dropped, as is any
# line with no labels field (fail closed). For kind "payment" senders, mail Gmail files under Promotions
# (CATEGORY_PROMOTIONS) is dropped too: a payment row names the whole domain, which also sends marketing.
# A message also stops being new once an inbox line (open or ticked) carries its ID: it is queued, so the
# handler must not run again for it. client-mail-seen.txt keeps its meaning (absorbed by the hub).
# Co-op list mail counts too (21 Nov 2026): a message whose subject starts with [Advisors] or [Devops] (optionally after Re:/Fwd:), or that
# Gmail matches to the co-op list's List-Id (second query, list:list.chattanooga.digital), comes out as NEW whatever its sender address,
# with the same DRAFT/SENT/label/seen/no-reply drops as any other line. A third query (23 Nov 2026) also takes a message whose To or Cc
# holds an address at a co-op domain, whoever wrote it; the domains come from the private sender file at run time.
# and nothing when there is nothing new. Senders of no-reply@ or noreply@ are skipped UNLESS they match a
# client pattern: matching no-reply senders come out as "NEW <id> ALERT | ..." so the handler queues them, except
# kind "payment" (Gusto), which come out unmarked because their handler step marks the invoice paid. Names live only in the TSV and Gmail; this script
# hold none. Overrides for tests and seeding: MUSE_CLIENT_TSV, MUSE_CLIENT_SEEN, MUSE_CLIENT_INBOX (point at copies; the board is hub-inbox.md now), MUSE_CLIENT_GMAIL (an executable that stands in for gmail_api.py: called as `<it> messages-list <query>`),
# MUSE_CLIENT_ALERT_ISSUES (an executable that stands in for alert_issues.py: called as `<it> <message id>`),
# MUSE_CLIENT_WINDOW (Gmail newer_than value, default 2d), MUSE_CLIENT_PAYIDS (a file that gets the ID of every payment-kind line printed).
set -u
S=$HOME/.claude/scripts
TSV=${MUSE_CLIENT_TSV:-$HOME/repos/hub/client-senders.tsv}
SEEN=${MUSE_CLIENT_SEEN:-$HOME/.claude/state/client-mail-seen.txt}
INBOX=${MUSE_CLIENT_INBOX:-${HUB_INBOX:-${MUSE_INBOX:-$HOME/.claude/state/hub-inbox.md}}}
LOG=$HOME/.claude/state/muse-poll.log
WINDOW=${MUSE_CLIENT_WINDOW:-2d}
# Client mail is NX-01's job only; the second tower exits quietly so the same mail is not absorbed twice.
[[ "$(cat "$HOME/.config/afa/machine" 2>/dev/null)" == NX-01 ]] || exit 0
[[ -r "$TSV" ]] || exit 0
froms=$(awk -F'\t' 'NR>1 && $4!="" {print $4}' "$TSV" | sort -u | paste -sd' ' | sed 's/ / OR /g')
[[ -n "$froms" ]] || exit 0
# Co-op members who write from a personal address never match a sender row (21 Nov 2026, Jonathan: "you're not scanning incoming
# mail closely enough? ... Coop Members both with actionable tasks"). So the query also takes mail whose subject carries a
# co-op list tag ([Advisors], [Devops]) and, in a second query below, every message that carries the co-op list's List-Id.
query="(from:($froms) OR subject:\"[Advisors]\" OR subject:\"[Devops]\") newer_than:$WINDOW -from:me"
list_query="list:list.chattanooga.digital newer_than:$WINDOW -from:me"
# The message list comes straight from the Gmail API (gmail_api.py messages-list, metadata only, never a body):
# no model copies the IDs. If the call fails, say so on stderr (muse_poll.sh logs it) and stop, so a dead token
# can't pass for "nothing new".
export AFA_BIG_OUT=0   # this reads every line of the list: never a summary
if [[ -n "${MUSE_CLIENT_GMAIL:-}" ]]; then lister=("$MUSE_CLIENT_GMAIL" messages-list); else lister=(python3 "$S/gmail_api.py" messages-list); fi
errf=$(mktemp); trap 'rm -f -- "$errf"' EXIT
if ! out=$("${lister[@]}" "$query" 2>"$errf"); then
  printf '%s client check: messages-list failed: %s\n' "$(date '+%F %T')" "$(head -c 300 "$errf" | tr '\n' ' ')" >&2
  exit 1
fi
# The second query: messages the Gmail API says carry the co-op list's List-Id. Their IDs are kept so the loop below can accept them
# whatever the sender address. A failure here is logged and the check goes on with the first query only (the list mail also
# carries its [Advisors] or [Devops] tag in most cases).
listids=""
if lout=$("${lister[@]}" "$list_query" 2>"$errf"); then
  listids=$(printf '%s\n' "$lout" | grep -E '^MSG [0-9a-f]{15,16} \|' | awk '{print $2}')
else
  printf '%s client check: list query failed: %s\n' "$(date '+%F %T')" "$(head -c 300 "$errf" | tr '\n' ' ')" >>"$LOG"
fi
# The third query (23 Nov 2026, Jonathan: "a lot of the coop work is still falling through cracks in the emails"): a message whose To or Cc
# holds an address at a co-op domain counts whoever wrote it, because a member writing from a personal address and copying the co-op
# slipped past the From-only match. The co-op's domains are read at run time from the private sender file (bare-domain rows of a client
# whose name says co-op), so no address lives here. A failure is logged and the check goes on with the other queries.
ccids=""; cout=""
coopdoms=$(awk -F'\t' 'NR>1 && tolower($1) ~ /co-?op/ && $4!="" && $4 !~ /@/ {print tolower($4)}' "$TSV" | sort -u | paste -sd' ' | sed 's/ / OR /g')
if [[ -n "$coopdoms" ]]; then
  cc_query="(to:($coopdoms) OR cc:($coopdoms)) newer_than:$WINDOW -from:me"
  if cout=$("${lister[@]}" "$cc_query" 2>"$errf"); then
    ccids=$(printf '%s\n' "$cout" | grep -E '^MSG [0-9a-f]{15,16} \|' | awk '{print $2}')
  else
    printf '%s client check: to/cc query failed: %s\n' "$(date '+%F %T')" "$(head -c 300 "$errf" | tr '\n' ' ')" >>"$LOG"
    cout=""
  fi
fi
# The queries' lines are read together: a list or Cc message is one more line, deduplicated by ID.
out=$(printf '%s\n%s\n%s\n' "$out" "${lout:-}" "${cout:-}" | grep -E '^MSG ' | awk '!seen[$2]++')
touch "$SEEN"
# Keep only messages from a TSV sender (a thread that matched also holds Jonathan's own replies), and skip
# no-reply bots; then drop what has been absorbed already.
pats=$(awk -F'\t' 'NR>1 && $4!="" {print tolower($4)}' "$TSV")
# kind "payment" senders (Gusto) mail from no-reply addresses but have their own handler step (mark the invoice
# paid), so they are never tagged "Client alert"
paypats=$(awk -F'\t' 'NR>1 && $3=="payment" && $4!="" {print tolower($4)}' "$TSV")
# kind "alerts" senders (a site's security plugin): their scan-findings mail goes to alert_issues.py (GitHub issues).
alertpats=$(awk -F'\t' 'NR>1 && $3=="alerts" && $4!="" {print tolower($4)}' "$TSV")
alerter=()
if [[ -n "${MUSE_CLIENT_ALERT_ISSUES:-}" ]]; then alerter=("$MUSE_CLIENT_ALERT_ISSUES")
elif [[ -r "$S/alert_issues.py" ]]; then alerter=(python3 "$S/alert_issues.py"); fi
# A pattern with @ is one address and must match exactly; a bare domain matches that domain and its subdomains.
sender_is() { local a=$1 p=${2//[[:space:]]/}; [[ -n "$p" ]] || return 1
  if [[ "$p" == *@* ]]; then [[ "$a" == "$p" ]]; else [[ "$a" == *"@$p" || "$a" == *".$p" ]]; fi; }
# A real Gmail message ID is 16 hex characters; a 13-digit internalDate once slipped through as an ID and hid a
# client reply, so a MSG line that fails the ID check is logged, never silently ignored.
printf '%s\n' "$out" | grep '^MSG ' | grep -vE '^MSG [0-9a-f]{15,16} \|' | while IFS= read -r bad; do
  printf '%s client check: dropped malformed line: %s\n' "$(date '+%F %T')" "${bad:0:200}" >>"$LOG"
done
printf '%s\n' "$out" | grep -E '^MSG [0-9a-f]{15,16} \|' | while IFS= read -r line; do
  id=${line#MSG }; id=${id%% *}
  ms=$(( 16#$id >> 20 )); now_ms=$(( $(date +%s) * 1000 ))
  if (( ms > now_ms + 3600000 )) || (( ms + 2592000000 < now_ms )); then
    impl_time=$(date -d "@$(( ms / 1000 ))" '+%F %T' 2>/dev/null || echo "invalid")
    printf '%s client check: dropped implausible id %s (decodes to %s)\n' "$(date '+%F %T')" "$id" "$impl_time" >>"$LOG"
    continue
  fi
  # Labels are the second-to-last field, read from the right so a "|" inside a From or Subject can't move them.
  # Fail closed: the last field must be a hex thread ID and the labels must be label IDs, or a line missing its
  # trailer could hand the Date or Subject in as labels and let a DRAFT or SENT through. Such a line is logged.
  tid=${line##*|}; tid=${tid//[[:space:]]/}
  rest=${line%|*}; labels=${rest##*|}
  labels=$(printf '%s' "$labels" | tr 'a-z' 'A-Z'); labels=${labels//[[:space:]]/}
  if ! [[ "$tid" =~ ^[0-9a-f]{15,16}$ && "$labels" =~ ^[A-Z0-9_]+(,[A-Z0-9_]+)*$ ]]; then
    printf '%s client check: dropped %s: no thread ID or label list at the end of the line\n' "$(date '+%F %T')" "$id" >>"$LOG"
    continue
  fi
  [[ "$labels" == *DRAFT* || "$labels" == *SENT* ]] && continue
  # Match on the bare sender address the Gmail pass prints right after the ID, never on the From header (anyone
  # can put a client's address in a display name, with "|" or "<>" around it). A field that is not one plain
  # address is logged and dropped.
  rest=${line#MSG "$id" |}; addr=${rest%%|*}; addr=$(printf '%s' "$addr" | tr 'A-Z' 'a-z'); addr=${addr//[[:space:]]/}
  if ! [[ "$addr" =~ ^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$ ]]; then
    printf '%s client check: dropped %s: sender field is not one plain address\n' "$(date '+%F %T')" "$id" >>"$LOG"
    continue
  fi
  ok=""; while IFS= read -r p; do sender_is "$addr" "$p" && { ok=1; break; }; done <<<"$pats"
  # Not a listed sender: it still counts as co-op mail when its subject starts with a co-op list tag or Gmail matched it to the
  # co-op list's List-Id (second query). No-reply senders are never taken this way, only by a listed pattern.
  if [[ -z "$ok" && "$addr" != no-reply@* && "$addr" != noreply@* ]]; then
    lsubj=${rest#*|}; lsubj=${lsubj#*|}; lsubj=${lsubj%|*}; lsubj=${lsubj%|*}; lsubj=${lsubj%|*}
    lsubj=$(printf '%s' "$lsubj" | tr 'A-Z' 'a-z'); lsubj=${lsubj#"${lsubj%%[![:space:]]*}"}
    if [[ "$lsubj" =~ ^((re|fwd?):[[:space:]]*)*\[(advisors|devops)\] ]] || grep -qxF "$id" <<<"$listids" || grep -qxF "$id" <<<"$ccids"; then ok=1; fi
  fi
  [[ -n "$ok" ]] || continue
  # The tag sits right after the checked hex ID, before the first "|", so no From, Subject or Date text can fake it.
  tag=""
  pay=""; while IFS= read -r p; do sender_is "$addr" "$p" && { pay=1; break; }; done <<<"$paypats"
  # A payment row often names a whole domain (Gusto's), and that domain also mails marketing. Gmail files that
  # under Promotions, so for payment senders a Promotions message is not a payment notice and is dropped (28 Oct:
  # a promo was queued as client mail).
  [[ -n "$pay" && "$labels" == *CATEGORY_PROMOTIONS* ]] && continue
  if [[ "$addr" == no-reply@* || "$addr" == noreply@* ]]; then
    [[ -n "$pay" ]] || tag=" ALERT"
  fi
  grep -qxF "$id" "$SEEN" && continue
  grep -qF -- "$id" "$INBOX" 2>/dev/null && continue
  # From, Subject and Date pass through as printed (between the address and the labels), for the reader only.
  mid=${rest#*|}; mid=${mid%|*}; mid=${mid%|*}
  # A Wordfence scan-findings alert from an alerts-kind sender becomes GitHub issues (alert_issues.py), here between
  # sessions too, so its findings stop living only in email (4 Nov 2026). Done (exit 0) with nothing serious: the ID is
  # absorbed like any client-seen one and no NEW line prints. A Critical or High finding ("serious: N"), or an alert the
  # script could not finish (exit 2, 3), queues a "Client alert:" line on the inbox, which wakes the hub (issue 795); it
  # prints no NEW line and is not ticked seen. Only if that line can't be written does the NEW line print. The script's
  # own lines go to the log, never a mail body.
  if (( ${#alerter[@]} > 0 )); then
    subj=${mid#*|}; subj=${subj%|*}
    if printf '%s' "$subj" | grep -qiE 'scan finding|problems found on'; then
      isalert=""; while IFS= read -r p; do sender_is "$addr" "$p" && { isalert=1; break; }; done <<<"$alertpats"
      if [[ -n "$isalert" ]]; then
        aout=$(ALERT_ISSUES_TSV="$TSV" "${alerter[@]}" "$id" </dev/null 2>>"$LOG"); arc=$?
        printf '%s\n' "$aout" | while IFS= read -r al; do [[ -n "$al" ]] && printf '%s client check: alert_issues %s: %s\n' "$(date '+%F %T')" "$id" "$al" >>"$LOG"; done
        if (( arc == 0 )) && ! printf '%s\n' "$aout" | grep -q '^serious: [1-9]'; then echo "$id" >>"$SEEN"; continue; fi
        (( arc == 0 )) || printf '%s client check: alert_issues %s exited %s\n' "$(date '+%F %T')" "$id" "$arc" >>"$LOG"
        client=""
        while IFS=$'\037' read -r c p; do sender_is "$addr" "$p" && { client=$c; break; }; done \
          < <(awk -F'\t' 'NR>1 && $3=="alerts" && $4!="" {print $1 "\037" tolower($4)}' "$TSV")
        HUB_INBOX="$INBOX" bash "$(dirname -- "$0")/muse_poll_record.sh" client-mail "Client alert" "$client" "$id" </dev/null >>"$LOG" 2>&1 && continue
        printf '%s client check: could not queue %s, left for the handler\n' "$(date '+%F %T')" "$id" >>"$LOG"
      fi
    fi
  fi
  # MUSE_CLIENT_PAYIDS (muse_poll.sh sets it): a file that collects the IDs of the payment-kind lines printed below, one per line.
  # The poller grants the Gmail message reader and the Gusto script to the handler only when it holds an ID, and the Gusto script
  # refuses any --ref that is not in it (29 Oct hub security call: an injected mail must not steer an unattended pass).
  [[ -n "$pay" && -n "${MUSE_CLIENT_PAYIDS:-}" ]] && printf '%s\n' "$id" >>"$MUSE_CLIENT_PAYIDS"
  printf 'NEW %s%s | %s |%s\n' "$id" "$tag" "$addr" "$mid"
done
