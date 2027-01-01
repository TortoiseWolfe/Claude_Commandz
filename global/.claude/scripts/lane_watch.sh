#!/usr/bin/env bash
# Wake the hub when a lane has something to report, so Jonathan never has to ask for progress.
#
#   lane_watch.sh [--max-min N] [--check 'cmd'] [--follow] [<lane-name>...]
#   --follow            do not exit on a wake: print it (WAKE-REASON first, as always) and keep watching, so one wake costs the hub one turn. Run it
#                       under a Monitor, where each block is one event. An identical block repeats at most every LANE_WATCH_FOLLOW_REPEAT_MIN (30)
#                       minutes; the heartbeat prints every --max-min minutes and the watcher goes on. A report wake carries line 1 of the report
#                       (cut to LANE_WATCH_LINE1_MAX, 300) and a turn-ended wake the lane's last LANE_WATCH_SCREEN_LINES (6) screen lines.
#   lane_watch.sh --wake-counts [DAYS]  wakes per reason code over the last DAYS days (default 7), then exit
#   lane_watch.sh --recycle-once        one silent recycle pass over every live lane, then exit (the 15-minute scheduled task)
#
# Exits (printing one line per event) as soon as any of these happens:
#   - openclaw_dispatch.py open lists an unanswered receptionist question, or a new one is filed. A burst of questions wakes the
#     hub ONCE: it waits until no new question has come for LANE_WATCH_BATCH_QUIET seconds (default 60), at most LANE_WATCH_BATCH_MAX
#     (default 180), then prints the whole list. Each wake after the hub's cache has gone cold costs $1.2 to $1.6 against $0.05 warm.
#   - a watched lane's report.md (newest ~/.claude/state/lanes/<date>-<name>/report.md) is new or changes. EXCEPT a plain WORKING line 1 that
#     is rewritten as another WORKING line (report_quiet; lw-quiet, 4 Dec 2026: 492 report wakes in 7 days, most of them progress notes):
#     that is progress, not news, so it wakes nobody (the seen stamp still moves on). Every other first word still wakes (DONE, QUEUE EMPTY,
#     BLOCKED, STEP-FOR-JONATHAN, QUESTION, READY, MERGED, FAILED and any word a lane makes up for a card), and so does a WORKING line that
#     names STEP-FOR-JONATHAN, BLOCKED, QUESTION or NEED(S)-HUB, a stale one (stale_note) and one with a time ahead of the clock (stamp_ahead_check).
#   - a watched lane ends a turn without a new report (see turn_done_time), i.e. it may be asking the hub. Not a turn that only answered a
#     Monitor progress event and asked nothing (lane.sh --turn says monitor): a lane watching a long download would wake the hub every tick.
#     Nor a turn that began with the lane's own background job finishing and only went back to waiting (its last tool call re-armed a wait, nothing
#     asked; peer-inbox line 298, 30 Nov): the same word, monitor.
#   - a watched lane's report.md line 1 starts STEP-FOR-JONATHAN and has no https:// URL and is not a terminal step (a ! command plus a verdict line such as RESULT: PASS) (step_url_check; the lane is asked to rewrite it)
#   - a watched lane's report.md line 1 is a STEP-FOR-JONATHAN whose ! command is over 40 characters or chains commands with &&, ; or | (step_command_check, issue 41; the lane is sent back
#     once per distinct line 1 to put the work in a short named command in ~/.local/bin and give him only ! <name>)
#   - a watched lane's report.md line 1 is a STEP-FOR-JONATHAN that names a credential (a word ending _KEY, _TOKEN, _SECRET or _PASSWORD) the repo's
#     GitHub secrets already hold (step_secret_check; `gh secret list` names only; the lane is sent back once per distinct line)
#   - a watched lane's report.md line 1 is a STEP-FOR-JONATHAN that names a file or folder on this machine that does not exist (step_path_check; the lane is sent back once
#     per distinct line 1; web addresses, wildcards, placeholders, the home folder alone and another user's /home path are not judged)
#   - a watched lane's report.md line 1 starts READY TO INSTALL and names no command that installs the change (ready_install_check; the lane is
#     sent back once per distinct line 1)
#   - a watched lane's report.md line 1 is a STEP-FOR-JONATHAN whose link is a page on this machine (localhost on the tower, or this machine's own
#     name) and layout_check.py says the page is one long column (step_layout_check; the lane is sent back with the measured numbers)
#   - a watched lane's report.md line 1 holds a music card (a "card:" or "recommend...:" marker and a music word) whose recommended pick is
#     keep-live, drop the build or revert (step_music_card_check; music_card_check.py holds the rule; the lane is sent back once per distinct line 1)
#   - a watched lane's report.md line 1 starts BLOCKED and lacks "Takes it: <who>", "Moves it: <action>" or a readable "Re-check: <date>" (blocked_owner_check; blocked_lanes.py check; the lane is sent back
#     once per distinct line 1) (11 Dec 2026: "piling up 23 as blocked isn't progressed")
#   - a BLOCKED lane's Re-check date has passed, or, with none, its report is 2 days old (check_blocked_recheck; blocked_lanes.py recheck-due; one wake line, code
#     blocked-recheck, once per lane per date)
#   - a watched lane's report.md line 1 says PARKED until <date> (parked_wake_check; the date goes into the hub's deadlines list through
#     muse_poll_record.sh deadline add, so it wakes the hub)
#   - a watched lane's report.md line 1 says the work is finished (DONE, QUEUE EMPTY) without "items N" and one proof line per item under
#     "## Proof" (done_proof_check; the lane is sent for the proof). It counts lines and checks a named file exists; it does not open a link.
#   - a watched lane's report.md line 1 starts with a status word and a time (WORKING 3:05 PM ...) that is more than 2 minutes ahead of the
#     file's modification time (stamp_ahead_check; the lane is sent the correction). Only that fixed place counts; times deeper in the line do not.
#   - a watched lane's tmux window is stuck on a dialog (see dialog_waiting), i.e. it is waiting on the hub. Named ONCE per dialog: a dialog
#     the hub was already told about is skipped by every later poll and re-armed watcher until the pane shows no dialog (then the next is named).
#   - a watched lane's screen has shown a dialog for LANE_WATCH_DIALOG_STUCK_MIN minutes (default 10; 0 = off), the Blast Radius "Run it?" dialog
#     included (dialog_stuck_check): named once per dialog with the screen's last lines, the clock restarts with the next dialog.
#   - a watched lane sits at a live Blast Radius "Run it?" prompt (blast_prompt_check, issue 789): named at once, with the lane and the reasons
#     the command is held, once per prompt. The watcher never answers it. The prompt counts only while its footer is the last line on the pane. The same prompt raised again before a pass saw it gone is not named again.
#   - a watched lane's tmux window disappears
#   - a watched lane's window is still there but its pane is a bare shell (lane.sh --pane says "dead <cmd>"): the claude process is gone.
#     Named once per death ("dead: <lane> (pane shows <cmd>); restart it fresh from its handoff.md"); the mark is cleared when the pane runs
#     claude again. 28 Oct 2026: a lane killed its own claude with pgrep -f, sat at a bash prompt for 3 hours and nothing woke the hub.
#   - a recycle (see below) failed
#   - the hub asked the owner a question in the terminal and he has not answered in LANE_WATCH_UNANSWERED_MIN minutes (default 15; 0 or off
#     disables): unanswered_check names it once, so the question can go to Hatch as one board note (an issue on TortoiseWolfe/workspace)
#   - Jonathan asks from OpenClaw (a new "Jonathan via OpenClaw:" line in hub-inbox.md)
#   - a message of Jonathan's reached no lane and not the hub's list (openclaw_reconcile.py; it files each one with the hub as it wakes)
#   - a post for Jonathan's chat has failed to land for 15 minutes (openclaw_dispatch.py queue check). Every poll also tries the
#     outbox again in the background (queue pump), so a post that failed while Windows could not reach WSL lands once it can.
#   - the WSL-to-Windows bridge cannot be healed or still fails its 10 s probe (wsl_bridge_watchdog.py runs from every poll and raises the alert)
#   - a grant or contest date needs the hub (check_deadlines: hub_digest.py --deadlines-check reads ~/repos/hub/deadlines.tsv; a row wakes the hub once per tier
#     (7 days while nobody owns it, then 2 days, the day before, today, passed), once more when it is inside 48 hours and unowned, and every 30 minutes
#     while a step of Jonathan's is under 3 hours away; "deadline: <id> <tier> due <when>: <owned|UNOWNED|NEEDS JONATHAN NOW>: <next step>")
#   - available memory dropped under 3 GB (check_memory, issue 37; one "memory: ..." line per low spell naming the biggest containers; LANE_WATCH_LOW_MEM_MB changes the line)
#   - the Docker engine has been down for 30 minutes (check_docker: docker_down_watch.py --check probes the engine at most every 2 minutes and prints one
#     "docker: ..." line per outage; Claude_Commandz issue 213)
#   - the weekly budget reading failed (check_calibrate: usage_calibrate.js wrote ok:false to usage-calibrate-status.json; named once per distinct failure)
#   - a lane has cost over $LANE_SPEND_LIMIT (default 25) dollars of API-equivalent spend today (lane_spend.py, from the usage ledger),
#     once per lane per day. 21 Oct: $303 went in one day, $85 on one mail lane redrafting a reply, and nothing said so until night.
#   - a live lane is on opus or fable and its index row holds no --allow-high-tier reason (lane.sh --tier says "<model> TAB -"; a site-model
#     prompt counts as a reason). Named once per lane per day with its model and today's spend. 22 Oct: ten lanes ran on Opus all day, only
#     one was entitled, and the tier was only checked at start. Checked on every poll; a recycle also puts such a lane back on sonnet.
#   - --check 'cmd' exits 0 (an outside condition, e.g. a VOD now returns 404)
#   - --max-min minutes pass (default 45): exits with "heartbeat", so the hub reports even when nothing moved. While every watched lane is
#     idle (no spinner, no dialog, no recycle under way) and no client line is open in hub-inbox.md, the heartbeat
#     is stretched to LANE_WATCH_IDLE_MAX_MIN (default 120) minutes; a lane that starts working puts it back to --max-min. 31 Oct: the
#     tower's 45-minute heartbeat woke the hub at 9:15 AM with nothing new while every lane was idle.
# What does NOT wake the hub (31 Oct 2026, the tower's note "Hub wakes that do nothing"; a wake after the cache has gone cold costs $1.2 to $1.6):
#   - a turn that ends within LANE_WATCH_TURN_GRACE (default 300) seconds of a report.md change: the report is the news, the turn end is the
#     same turn. (PR 175 fixed the pane-redraw repeat; this is the report-then-turn-end double wake.)
#   - a report whose line 1 starts HOURLY or STATUS: routine status. Lanes are told to keep it in status.md, so line 1 changes only when the hub must act.
#   - a fresh session over the start-load mark (LANE_WATCH_START_K, default 40) whose own files are too small to be the cause (issue 226): one row in recycle/start-load.log, no wake.
# A report that lands between a wake and the hub's re-arm is still news: each wake that names a report writes .reportseen-<lane> (the stamp the
# hub was shown) in the lane state folder, and a new watcher starts from it (when it is under LANE_WATCH_SEEN_MAX_SECS, default 1800, old) instead
# of from the moment it starts.
# Which lanes are watched: the names given, or, with none, EVERY live lane (the rows of `lane.sh --status` that are not dead and
# have a tmux window), read again on every poll so a lane started after the watcher began is covered for reports, end of turn and
# stuck dialogs. (18 Oct: armed with no names it watched nothing, and four reports and a stuck dialog sat unseen for hours.)
# Lanes never auto-compact (his rule, 20 Oct): when a watched lane's context passes its OWN recycle line (`lane.sh --recycle-point <lane>`,
# in thousand tokens: set at start with --recycle-at, else the default for its kind of work), the poll starts `lane.sh --recycle <lane>` in
# the background, mid-turn if need be (the lane finishes the step in hand, writes handoff.md, gets /clear and a re-prime message) and logs it
# to ~/.claude/state/lanes/recycle.log. It does not wait for the turn to end: a long turn outruns Claude Code's backstop (21 Oct: one
# 15-minute turn went 120K to 168K and compacted). That wakes nobody. What wakes the hub is a FAILED recycle, a failed update, a recycle or update lock held over LANE_WATCH_SLOW_SECS (default 120), a dead recycle lock, a lane that thrashes and the recycle stop. The check runs on every poll, whatever the lane's last turn did. A lane is tried again after
# LANE_RECYCLE_RETRY_SECS (default 300), counted across re-armed watchers (.recycle-<lane>.tried). LANE_RECYCLE_K, when set, overrides every lane's line (tests, emergencies).
# A lane that keeps refilling its line is not recycled forever: when it has been recycled LANE_THRASH_COUNT (default 3) times inside LANE_THRASH_SECS
# (default 1800), the watcher stops recycling it and wakes the hub ONCE per episode with one line (lane, count, times). 25-26 Oct: pokeys-site
# was recycled every 5 to 7 minutes for hours because each fresh session loaded about 90K of context before it did anything.
# A lane that wrote handoff.md, said "ready to recycle" and was not recycled (its context is under its line, so nothing else will) wakes the hub
# once per handoff.md after LANE_ORPHAN_SECS (default 600) of sitting idle. 26 Oct 1:30 AM: a queued copy of the request reached a freshly
# primed lane at 95K; it wrote handoff.md, stopped, and sat idle until 8:28 AM.
# A lane that has sat idle LANE_WATCH_JOB_IDLE_MIN (default 30) minutes with a background job still running wakes the hub ONCE per idle stretch
# (job_idle_check): "idle: <lane> has been idle N min with a background job still running". A job counts when lane.sh --status --full says so
# ("report stale: a background job it started has not finished", from lane_report_state.py; a job with no word back after 12 hours is
# treated as lost and does not count). Before 5 Nov 2026 (inbox triage item 39) a running job made a lane "fine" indefinitely, so a download or
# CI wait that hung, or a job whose finish notice never arrived, kept the lane idle with nobody asked. The idle time is read from the pane's
# "· done H:MM" line; the mark .jobidle-<lane> in the lane state folder keeps a re-armed watcher from naming the same stretch twice, and a lane
# with no job is not looked up more than once every 5 minutes.
# A lane idle LANE_WATCH_IDLE_REMIND_MIN (default 20) minutes whose report.md line 1 is not QUEUE EMPTY or BLOCKED is REMINDED, in its own window
# (lane.sh --send), every that many minutes while it stays idle; the hub is NOT woken (lw-quiet, 4 Dec 2026: 70 idle-remind wakes in 7 days). The hub is
# woken only when the send fails, and once when the lane has ignored LANE_WATCH_IDLE_REMIND_MAX (default 3) reminders in a row (idle_remind_check; 6 Nov 2026, Jonathan: "we have to big of a backlog to idle on smoke breaks"). Before, the
# "ended a turn without a new report" line came once per ended turn and a lane with a backlog could then sit idle for hours. The standing rule
# every lane is given (lane.sh): finish a step, start the next item; end a turn only with QUEUE EMPTY or BLOCKED (who/what) on line 1.
# Also left alone (line1_rests): WAITING ON at the start (issue 230), a first word that names who the lane waits on (HUB-ACT, NEED-HUB, STEP-FOR-JONATHAN) and DONE with no counted ask.
# Also left alone (line1_working_until, peer-inbox 7 Nov): a line 1 that starts with WORKING and names a finish time after about, until, till, around or ETA (not "by", a deadline word), read on the day the report was written, until that time plus 15 minutes (LANE_WATCH_FINISH_GRACE_MIN).
# A hub-inbox.md line the hub wrote itself wakes nobody (notes_check): the hub runs HUB_INBOX_SELF=1 muse_poll_record.sh inbox "...", which records the
# board line's cksum in hub-inbox-self.sums beside the board (LANE_WATCH_SELF_SUMS overrides); nothing else on the board says who wrote a line, so
# a line without the marker still wakes.
# Every new or changed report is also recorded by the dispatcher's post-reports (nothing goes to his chat; the hub reads the report when this wakes it).
# A report saved again with nothing new wakes nobody (1 Jan 2027): news is a changed line 1, or a line the hub has not been shown that
# says BLOCKED, STEP-FOR-JONATHAN, QUESTION or NEEDS HUB, ends in a question mark, or sits under "## Hub merges" or "## Needs Jonathan".
# The hand-off hold (1 Jan 2027): once this hub session is gated (hub-gate.<id>, written by context-warn.py at 35% free) or has handed
# off (hub-handed-off.<id>), the watcher keeps running but prints nothing and runs none of its checks, so nothing pushes /clear and
# /prep up the hub's screen and nothing is marked as seen: the next session's watcher names it all. Only an emergency wakes: a report
# line 1 with EMERGENCY, OUTAGE, SECURITY or RELEASE AT RISK in capitals, a new client alert line, or the Docker, memory and WSL-bridge
# alarms. The held watcher ends quietly once another hub session has had a prompt (hub-current-session).
# Every wake prints WAKE-REASON <code> as its first line (the existing lines follow unchanged) and appends one tab-separated row (ISO time from
# date -Is, code, lane or -) to $LANE_WATCH_WAKE_LOG (default: wake.log in the lane state folder, $LANE_RECYCLE_DIR); a log that cannot be written
# never stops the wake. The code comes from the first output line, one per kind of wake, from the table in wake_code: report, window-gone, dialog, run-it,
# turn-ended, idle-remind, job-idle, capture-ended, handoff-orphan, step-no-link, done-no-proof, stamp-ahead, pane-dead, stale-lock, slow-lock, context-unknown, start-load, recycle-thrash,
# recycle-failed, update-failed, tier, green-pr, spend, hub-context, unanswered, bridge, outbox, undelivered, ask-open, ask-openclaw, budget-reading,
# client-talk, note, check-passed, heartbeat, deadline, docker, memory, blocked-recheck, green-pr-sweep, unsent-input (other for a line the table does not know). A false wake is counted with
# lane_watch.sh --wake-counts [DAYS] (default 7): the number of wakes per code in that window, most first.
# Run it with the Bash tool's run_in_background; its exit re-invokes the hub, which reports and re-arms it.
# A watcher parses what it reads: no child of it may send long output to a file (big_output.py reads this).
export AFA_BIG_OUT=0
set -u
# Where this script lives, found before any cd (a relative $0 stops resolving once the folder changes).
_lw_dir="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
lane_board_script="${LANE_BOARD_SCRIPT:-$_lw_dir/lane_board.py}"
board_tick() {
  [ -f "$lane_board_script" ] || return 0
  timeout 20 python3 "$lane_board_script" tick "$@" </dev/null >/dev/null 2>&1 9>&- &
  return 0
}
# Leave the folder the watcher was started from. 6 Nov 2026: the hub started it inside a lane worktree, the lane removed the worktree after
# its merge, and the watcher died with "getcwd: cannot access parent directories". Nothing here needs the starting folder.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then cd "${HOME:-/}" 2>/dev/null || cd / || true; fi

# The one table of wake reason codes: wake_code <kind> prints the code of that kind of wake.
wake_code() {
  case "$1" in
    report) echo report ;;           gone) echo window-gone ;;        dialog) echo dialog ;;
    run-it) echo run-it ;;
    turn) echo turn-ended ;;         idle-remind) echo idle-remind ;; job-idle) echo job-idle ;;
    capture-end) echo capture-ended ;;
    handoff) echo handoff-orphan ;;  step-url) echo step-no-link ;;   done-proof) echo done-no-proof ;;
    stamp) echo stamp-ahead ;;       dead) echo pane-dead ;;          lock) echo stale-lock ;;
    slowlock) echo slow-lock ;;
    ctx) echo context-unknown ;;     thrash) echo recycle-thrash ;;   recycle-failed) echo recycle-failed ;;
    start-load) echo start-load ;;
    update-failed) echo update-failed ;; tier) echo tier ;;           green) echo green-pr ;;
    spend) echo spend ;;             hub-context) echo hub-context ;; unanswered) echo unanswered ;;
    bridge) echo bridge ;;           outbox) echo outbox ;;           undelivered) echo undelivered ;;
    ask-open) echo ask-open ;;       ask-openclaw) echo ask-openclaw ;; budget) echo budget-reading ;;
    talk) echo client-talk ;;        note) echo note ;;               check) echo check-passed ;;
    emergency) echo emergency ;;
    heartbeat) echo heartbeat ;;     deadline) echo deadline ;;       docker) echo docker ;;
    memory) echo memory ;;
    unsent) echo unsent-input ;;
    blocked-recheck) echo blocked-recheck ;;
    filler) echo filler ;;
    rootcheck) echo rootcheck ;;
    green-pr-sweep) echo green-pr-sweep ;;
    *) echo other ;;
  esac
}
# wake_classify <first output line>: prints "<code> <lane or ->".
wake_classify() {
  local l=$1 kind=other lane=- re
  case "$l" in
    "report: "*) kind=report; re='^report: ([^ ]+) ' ;;
    "gone: "*) kind=gone; re='^gone: ([^ ]+)' ;;
    "waiting on a dialog: "*) kind=dialog; re='^waiting on a dialog: ([^ ]+)' ;;
    "run-it prompt: "*) kind=run-it; re='^run-it prompt: ([^ ]+) ' ;;
    "idle: "*"ended a turn"*) kind=turn; re='^idle: ([^ ]+) ' ;;
    "idle: "*"background job"*) kind=job-idle; re='^idle: ([^ ]+) ' ;;
    "unsent input: "*) kind=unsent; re='^unsent input: ([^ ]+) ' ;;
    "capture ended: "*) kind=capture-end; re='^capture ended: ([^ ]+) ' ;;
    "idle: "*) kind=idle-remind; re='^idle: ([^ ]+) ' ;;
    "handoff: lane "*) kind=handoff; re='^handoff: lane ([^ ]+) ' ;;
    "step without URL: "*) kind=step-url; re='^step without URL: ([^ ]+) ' ;;
    "done without proof: "*) kind=done-proof; re='^done without proof: ([^ ]+) ' ;;
    "stamp ahead: "*) kind=stamp; re='^stamp ahead: ([^ ]+) ' ;;
    "dead: "*) kind=dead; re='^dead: ([^ ]+) ' ;;
    "stale recycle lock: "*) kind=lock; re='^stale recycle lock: ([^ ]+) ' ;;
    "slow recycle lock: "*) kind=slowlock; re='^slow recycle lock: ([^ ]+) ' ;;
    "context unknown: "*) kind=ctx; re='^context unknown: ([^ ]+) ' ;;
    "start load: "*) kind=start-load; re='^start load: ([^ ]+) ' ;;
    "thrash: lane "*) kind=thrash; re='^thrash: lane ([^ ]+) ' ;;
    "recycle failed: "*) kind=recycle-failed; re='^recycle failed: ([^:]+):' ;;
    "update failed: "*) kind=update-failed; re='^update failed: ([^:]+):' ;;
    "tier: lane "*) kind=tier; re='^tier: lane ([^ ]+) ' ;;
    "green: "*) kind=green; re="^green: ([^ ]+)'s " ;;
    "spend: lane "*) kind=spend; re='^spend: lane ([^ ]+) ' ;;
    "spend: the hub"*) kind=spend; lane=hub ;;
    "hub context: "*) kind=hub-context ;;
    "unanswered: "*) kind=unanswered ;;
    "bridge: "*) kind=bridge ;;
    "outbox: "*) kind=outbox ;;
    "undelivered: "*) kind=undelivered ;;
    "ask: open receptionist"*) kind=ask-open ;;
    "ask: "*) kind=ask-openclaw ;;
    "budget reading failed"*) kind=budget ;;
    "client talk: "*) kind=talk ;;
    "note: "*) kind=note ;;
    "check passed: "*) kind=check ;;
    "emergency: "*) kind=emergency ;;
    "heartbeat: "*) kind=heartbeat ;;
    "deadline: "*) kind=deadline; re='^deadline: ([^ ]+) ' ;;
    "docker: "*) kind=docker ;;
    "memory: "*) kind=memory ;;
    "blocked re-check: "*) kind=blocked-recheck ;;
    "filler: "*) kind=filler ;;
    "rootcheck: "*) kind=rootcheck ;;
    "green-pr-sweep: "*) kind=green-pr-sweep ;;
  esac
  [ -z "${re:-}" ] || { [[ "$l" =~ $re ]] && lane=${BASH_REMATCH[1]}; }
  printf '%s %s\n' "$(wake_code "$kind")" "$lane"
}
# --wake-counts [DAYS]: wakes per code in the window, most first. Rows are: ISO time, code, lane.
wake_counts() {
  local days=${1:-7} cut
  [[ "$days" =~ ^[0-9]+$ ]] || days=7
  cut=$(date -d "-$days days" +%Y-%m-%dT%H:%M:%S)
  awk -F'\t' -v cut="$cut" 'substr($1, 1, 19) >= cut { n[$2]++ } END { for (c in n) printf "%d\t%s\n", n[c], c }' "$wake_log" 2>/dev/null | sort -t$'\t' -k1,1nr -k2,2
}
# The wake log: one row per wake in the lane state folder. Never fails the wake.
wake_log="${LANE_WATCH_WAKE_LOG:-${LANE_RECYCLE_DIR:-$HOME/.claude/state/lanes}/wake.log}"
wake_buf=""   # set once the watch holds its output: 1 when stdout is the held copy, read back through descriptor 4
# wake_exit: every wake path ends here. If the watch printed anything it is a wake. Print WAKE-REASON first, then what was printed, then log the row.
wake_emit() {
  local all first cl code lane
  [ -n "$wake_buf" ] || return 0
  all=$(cat <&4)
  exec 1>&3 3>&- 4<&-
  wake_buf=""
  [ -n "$all" ] || return 0
  first=${all%%$'\n'*}
  cl=$(wake_classify "$first"); code=${cl%% *}; lane=${cl#* }
  printf 'WAKE-REASON %s\n%s\n' "$code" "$all"
  { mkdir -p "$(dirname "$wake_log")" && printf '%s\t%s\t%s\n' "$(date -Is)" "$code" "$lane" >> "$wake_log"; } 2>/dev/null || true
}
wake_exit() { wake_emit; exit 0; }
# --follow (issue 101): the watcher re-arms itself. wake_follow prints the held wake as one block (WAKE-REASON first, as wake_exit does), logs the
# row, and goes on watching, so one wake costs the hub one turn: no exit, so no re-arm turn. Meant for a Monitor, where each block is one event.
# A block identical to the last one printed is skipped for LANE_WATCH_FOLLOW_REPEAT_MIN minutes (default 30): a standing condition the poll names
# every time would otherwise print every 30 seconds, which a fresh watcher per wake never did.
follow_last_key=""; follow_last_ts=0
wake_follow() {
  local all first cl code lane key now rep=${LANE_WATCH_FOLLOW_REPEAT_MIN:-30}
  [ -n "$wake_buf" ] || return 0
  all=$(cat <&4)
  [ -n "$all" ] || return 0
  [[ "$rep" =~ ^[0-9]+$ ]] || rep=30
  key=$(printf '%s' "$all" | cksum); now=$(date +%s)
  if [ "$key" = "$follow_last_key" ] && [ $(( now - follow_last_ts )) -lt $(( rep * 60 )) ]; then return 0; fi
  follow_last_key=$key; follow_last_ts=$now
  first=${all%%$'\n'*}
  cl=$(wake_classify "$first"); code=${cl%% *}; lane=${cl#* }
  printf 'WAKE-REASON %s\n%s\n' "$code" "$all" >&3
  { mkdir -p "$(dirname "$wake_log")" && printf '%s\t%s\t%s\n' "$(date -Is)" "$code" "$lane" >> "$wake_log"; } 2>/dev/null || true
}

# Issue 101 (9 Dec 2026): a wake cost the hub about three turns (read the wake, read the report or the pane it names, re-arm), and 106 wakes in one
# day were about a fifth of the hub's turns. So a wake now carries what the hub would go and read, in two helpers; both print only what the lane wrote,
# with control characters removed, because the text is the lane's and is data.
# wake_line1 <report file>: line 1 of the report, cut to LANE_WATCH_LINE1_MAX (default 300) characters, with "..." when cut.
wake_line1() {
  local max=${LANE_WATCH_LINE1_MAX:-300} l
  [[ "$max" =~ ^[0-9]+$ ]] || max=300
  l=$(head -n 1 "$1" 2>/dev/null | tr -d '\000-\010\013-\037\177' | tr '\t' ' ')
  if [ "${#l}" -gt "$max" ]; then printf '%s...\n' "${l:0:max}"; else printf '%s\n' "$l"; fi
}
# wake_screen: the lane's last few screen lines, from the pane text on stdin. Drops blank lines and lines that are only a box border or a bare
# prompt; keeps the last LANE_WATCH_SCREEN_LINES (default 6), each cut to 200 characters.
wake_screen() {
  local n=${LANE_WATCH_SCREEN_LINES:-6}
  [[ "$n" =~ ^[0-9]+$ ]] || n=6
  tr -d '\000-\010\013-\037\177' | awk '{ t = $0; gsub(/[─━│┃┌┐└┘├┤┬┴┼╭╮╯╰═║╔╗╚╝|+_=<>❯ \t-]/, "", t); if (t != "") print }' | tail -n "$n" | cut -c1-200
}

# Does this pane text show a dialog that waits on the hub? Reads the pane on stdin.
# Claude Code menus say "Enter to select"; its permission prompts say "Do you want to proceed"
# and end with "Esc to cancel". The last 15 lines are checked, so a prompt with options below it still matches.
dialog_waiting() {
  local text
  text=$(cat)
  tail -15 <<<"$text" | grep -qE 'Enter to select|Do you want to proceed|Esc to cancel' && return 0
  blast_prompt_box <<<"$text" >/dev/null   # its footer is lower case, so the words above never matched it (issue 789)
}

# blast_prompt_box: reads a pane on stdin. When the Blast Radius "Run it?" prompt is LIVE on it, prints the prompt's boxed lines and returns 0.
# Live means its footer is the last non-blank line, because the prompt takes the input box's place. Dim suggestion text sits inside the input box
# (capture-pane drops the dim styling, so its words look real) and a report that quotes the prompt scrolls above it: both have the box and
# status lines below them. The option words are HOLD and RUN_IT in mods/afa-mods/src/index.tsx.
blast_prompt_box() {
  awk '
    NF { line[++n] = $0 }
    END {
      if (n < 4 || tolower(line[n]) !~ /enter to select.*esc to cancel/) exit 1
      for (i = n - 1; i >= 1 && i >= n - 8; i--) {
        if (line[i] ~ /[0-9]+\. Hold, ask me again[ \t]*$/) hold = i
        if (line[i] ~ /[0-9]+\. 2 - Run it[ \t]*$/) run = i
      }
      if (!hold || !run) exit 1
      first = hold < run ? hold : run
      if (line[first - 1] !~ /^[ \t]*│[ \t]*Run it\?[ \t]*$/) exit 1
      top = first - 1
      while (top > 1 && line[top - 1] ~ /^[ \t]*│/) top--
      for (i = top; i < first; i++) print line[i]
    }'
}

# blast_prompt_check <lane> <pane>: returns 0 while the pane shows the live prompt, and wakes the hub once for each one. .runit-<lane> holds the
# checksum of the prompt already named; it is removed when a pane that was read shows no prompt. It reads and names only: never a key sent.
blast_prompt_check() {
  local l=$1 pane=$2 mark="$recycle_dir/.runit-$1" box key
  [ -n "$pane" ] || return 1
  if ! box=$(printf '%s\n' "$pane" | blast_prompt_box); then rm -f "$mark"; return 1; fi
  key=$(printf '%s\n' "$box" | cksum | cut -d' ' -f1)
  [ "$(cat "$mark" 2>/dev/null)" != "$key" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s\n' "$key" > "$mark" 2>/dev/null || true
  echo "run-it prompt: $l (a command is held at the Blast Radius \"Run it?\" question and does not run until it is answered; look at its window)"
  # only the plain reasons, never the command lines under them
  printf '%s\n' "$box" | sed -nE 's/^[[:space:]]*│[[:space:]]*- /  held: /p' | head -n 3 | cut -c1-200
  hit=1; other=1
  board_tick --lane "$l"
  return 0
}

# The dialog text lane.sh reads for `--status`, --send, --recycle and lane_screen_state (its LANE_DIALOG_RE): Claude Code's own dialogs plus the
# Blast Radius "Run it?" dialog, which dialog_waiting matches only while the prompt is live (blast_prompt_box). tests/test_lane_watch_dialog_stuck.sh fails if the two strings differ.
GUARD_DIALOG_RE='Enter to select|enter to select|Do you want to proceed|Esc to cancel|· esc to cancel|Type something else|Blast Radius stopped a command|Hold, ask me again'

# dialog_stuck_check <lane> <pane>: a lane whose last 15 screen lines show one of those dialogs for LANE_WATCH_DIALOG_STUCK_MIN minutes (default 10;
# 0 turns it off) wakes the hub once. 16 Dec 2026: a Blast Radius dialog sat on a lane's screen for about two hours and nobody was told.
# .dialogsince-<lane> in $recycle_dir holds the epoch the dialog was first seen; .dialogstuck-<lane> marks that the hub has been told. Both are
# removed when the pane shows no dialog, so the next dialog starts a new clock.
dialog_stuck_check() {
  local l=$1 pane=$2 limit=${LANE_WATCH_DIALOG_STUCK_MIN:-10} since_f="$recycle_dir/.dialogsince-$1" stuck_f="$recycle_dir/.dialogstuck-$1" first now mins
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=10
  if ! printf '%s\n' "$pane" | tail -15 | grep -qE "$GUARD_DIALOG_RE"; then
    rm -f "$since_f" "$stuck_f"; return 0
  fi
  [ "$limit" -gt 0 ] || return 0
  now=$(date +%s)
  first=$(cat "$since_f" 2>/dev/null)
  if ! [[ "$first" =~ ^[0-9]+$ ]]; then
    mkdir -p "$recycle_dir" 2>/dev/null
    printf '%s\n' "$now" > "$since_f" 2>/dev/null || true
    return 0
  fi
  mins=$(( (now - first) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  [ ! -e "$stuck_f" ] || return 0
  : > "$stuck_f"
  echo "stuck on a dialog: $l for ${mins} min (a guard or permission dialog is on its screen and nobody has answered it; look at its window)"
  printf '%s\n' "$pane" | wake_screen | sed 's/^/  screen: /'
  hit=1; other=1
}

# Claude Code's "Read outside the working directories" dialog: prints the path it asks about (or "a file outside its working directories" when
# none is visible) and returns 0; returns 1 for any other pane. Reads the pane on stdin. lane.sh gives each lane its own hand-off folder and its
# repo's worktree checkouts as --add-dir, so this dialog means something else is being read; the hub answers it, and sees the path here.
dialog_read_path() {
  local text path
  text=$(tail -30)
  grep -qiE 'outside the working director' <<<"$text" || return 1
  path=$(sed -nE 's/.*Read\(([^)]+)\).*/\1/p' <<<"$text" | tail -1)
  [ -n "$path" ] || path=$(grep -viE 'outside the working director|Esc to cancel|Enter to select|Do you want' <<<"$text" | grep -oE '(~|/)[A-Za-z0-9._~+@/-]*[A-Za-z0-9._~+@-]' | head -1)
  printf '%s\n' "${path:-a file outside its working directories}"
}

# Return the last completed-turn line visible in this pane.
turn_done_line() {
  # Keep only up to the done time: the tail ("· 5 monitors still running", spaces, a box edge) is redrawn as jobs end.
  tail -15 | sed -nE 's/^(.*· done [0-9]{1,2}:[0-9]{2}( [AP]M)?).*$/\1/p' | tail -1
}

turn_done_time() {
  turn_done_line | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}).*/\1/p'
}

# Recycling: a lane past its recycle line, with no dialog waiting and not already being recycled, is handed to
# `lane.sh --recycle` in the background, whether or not its turn is running. lane.sh holds .recycle-<lane>.lock while it works; the watcher reads that lock and the log.
lane_sh="${LANE_SH:-$HOME/.claude/scripts/lane.sh}"
recycle_dir="${LANE_RECYCLE_DIR:-$HOME/.claude/state/lanes}"
recycle_log="$recycle_dir/recycle.log"
recycle_retry=${LANE_RECYCLE_RETRY_SECS:-300}
# A lock older than LANE_WATCH_LOCK_MAX_MIN minutes (default 30) is dead: its recycle was killed. "Older" means the age in whole minutes (seconds / 60, fraction dropped) is more than the limit, the same rule as find's -mmin +30, so a lock is dead from its 31st minute. The 30 must stay equal to lane.sh's own
# limit (grep "-maxdepth 0 -mmin +30" in lane.sh). A lock whose time cannot be read counts as locked, the safe side. No lock: no process started.
lock_max_min=${LANE_WATCH_LOCK_MAX_MIN:-30}
[[ "$lock_max_min" =~ ^[0-9]+$ ]] || lock_max_min=30
recycle_locked() {
  local t
  [ -d "$recycle_dir/.recycle-$1.lock" ] || return 1
  t=$(stat -c %Y "$recycle_dir/.recycle-$1.lock" 2>/dev/null) || return 0
  [[ "$t" =~ ^[0-9]+$ ]] || return 0
  [ $(( ($(date +%s) - t) / 60 )) -le "$lock_max_min" ]
}
# stale_lock_check <lane> (no subshell: it sets hit and other) names a dead lock once per lock; the mark .stalelock-<lane> holds the lock's
# modification time. The watcher never removes the lock itself.
stale_lock_check() {
  local l=$1 lock="$recycle_dir/.recycle-$1.lock" t age mark="$recycle_dir/.stalelock-$1"
  # No lock folder: a mark left from an earlier dead lock has nothing to guard any more, so it goes.
  [ -d "$lock" ] || { [ -e "$mark" ] && rm -f "$mark"; return 0; }
  t=$(stat -c %Y "$lock" 2>/dev/null) || return 0
  [[ "$t" =~ ^[0-9]+$ ]] || return 0
  age=$(( ($(date +%s) - t) / 60 ))
  [ "$age" -gt "$lock_max_min" ] || return 0
  [ "$(cat "$mark" 2>/dev/null)" = "$t" ] && return 0
  printf '%s' "$t" > "$mark" 2>/dev/null
  echo "stale recycle lock: $l (its recycle lock is $age min old, so that recycle died; the watcher checks the lane again from now; lane.sh --recycle $l clears the lock, or says why it did not)"
  hit=1; other=1
}
# slow_lock_check <lane> (no subshell, as above): a lock not yet dead but held over LANE_WATCH_SLOW_SECS seconds (default 120; 0 = off) is a lane
# standing still behind a recycle or an update. Named once per lock; the mark .slowlock-<lane> holds the lock's modification time.
slow_secs=${LANE_WATCH_SLOW_SECS:-120}
[[ "$slow_secs" =~ ^[0-9]+$ ]] || slow_secs=120
slow_lock_check() {
  local l=$1 lock="$recycle_dir/.recycle-$1.lock" t age mark="$recycle_dir/.slowlock-$1"
  [ -d "$lock" ] || { [ -e "$mark" ] && rm -f "$mark"; return 0; }
  [ "$slow_secs" -gt 0 ] || return 0
  t=$(stat -c %Y "$lock" 2>/dev/null) || return 0
  [[ "$t" =~ ^[0-9]+$ ]] || return 0
  age=$(( $(date +%s) - t ))
  [ "$age" -gt "$slow_secs" ] || return 0
  [ $(( age / 60 )) -le "$lock_max_min" ] || return 0   # dead: stale_lock_check names it
  [ "$(cat "$mark" 2>/dev/null)" = "$t" ] && return 0
  printf '%s' "$t" > "$mark" 2>/dev/null
  echo "slow recycle lock: $l (its recycle or update lock has been held $age s, over the $slow_secs s limit; the lane waits until it ends; $recycle_log may say why)"
  hit=1; other=1
}
# Seconds since the watcher (this one or an earlier one the hub re-armed) last started a recycle for the lane; big if never. Kept in a
# file, not in memory, because the hub re-arms the watcher every few minutes and a retry timer that dies with it never spaces anything.
recycle_tried_age() {
  local m; m=$(cat "$recycle_dir/.recycle-$1.tried" 2>/dev/null)
  [[ "$m" =~ ^[0-9]+$ ]] || { echo 999999; return; }
  echo $(( $(date +%s) - m ))
}
# recycle_line <lane>: the lane's own line in K tokens (LANE_RECYCLE_K overrides it for every lane; 100 if lane.sh cannot say).
recycle_line() {
  local k=${LANE_RECYCLE_K:-}
  [[ "$k" =~ ^[0-9]+$ ]] || k=$("$lane_sh" --recycle-point "$1" 2>/dev/null)
  [[ "$k" =~ ^[0-9]+$ ]] || k=100
  echo "$k"
}
# headless_out_state <lane>: the one test for "has this headless lane already exited", read from index.tsv and the lane's out.log. Prints
#   interactive  the lane's billing is not console, codex, copilot, agy, opencode or local (an interactive window; out.log says nothing about it)
#   exited       headless, and the last line of out.log is "exit <code>"
#   running      headless, out.log has no exit line yet
#   unknown      headless, but the index row has no report or the lane has no out.log
# ctx_unknown_check and recycle_due both use it (19 Dec 2026: a finished console lane over its line was recycled every 12 minutes, each try a FAILED
# row in the recycle log and a hub wake).
headless_out_state() {
  local l=$1 billing report outlog code index_file="$HOME/.claude/state/lanes/index.tsv"
  if [ -f "$index_file" ]; then
    IFS=$'\t' read -r billing report < <(awk -F'\t' -v n="$l" '$2==n {print $5 "\t" $7; exit}' "$index_file" 2>/dev/null)
  else
    billing=; report=
  fi
  case "${billing:-subscription}" in
    console|codex|copilot|agy|opencode|local)
      [ -n "$report" ] && [ -e "$report" ] || { echo unknown; return 0; }
      outlog="$(dirname "$report")/out.log"
      [ -e "$outlog" ] || { echo unknown; return 0; }
      code=$(tail -n 1 "$outlog" 2>/dev/null | sed -n 's/^exit \([0-9][0-9]*\)$/\1/p')
      if [ -n "$code" ]; then echo exited; else echo running; fi ;;
    *) echo interactive ;;
  esac
}
# recycle_due <lane>, the lane's pane on stdin: 0 when its context is at or over its line, a working lane included.
# A headless lane that has exited is never due: there is no window to recycle, and lane.sh --resume refuses it too.
recycle_due() {
  local l=$1 pane c n; pane=$(cat)
  recycle_locked "$l" && return 1
  [ "$(headless_out_state "$l")" = exited ] && return 1
  printf '%s\n' "$pane" | dialog_waiting && return 1
  c=$("$lane_sh" --ctx "$l" 2>/dev/null)
  # Count the readings that came back as exactly a question mark (ctx_unknown_check names the lane); a number or n/a ends the run.
  # In files, so the count survives between polls. Writes nothing to standard output. The pane comes in as a here-string, not a pipeline:
  # a pipeline's writer prints "printf: write error: Broken pipe" into the log when timeout kills the reader first and SIGPIPE is ignored.
  if [ "$c" = "?" ]; then
    n=$(cat "$recycle_dir/.ctxunknown-$l" 2>/dev/null) || n=0
    [[ "$n" =~ ^[0-9]+$ ]] || n=0
    printf '%s' $(( 10#$n + 1 )) > "$recycle_dir/.ctxunknown-$l"
  elif [[ "$c" =~ ^[0-9]+$ ]] || [ "$c" = "n/a" ]; then
    rm -f "$recycle_dir/.ctxunknown-$l" "$recycle_dir/.ctxunknown-$l.named"
  fi
  [[ "$c" =~ ^[0-9]+$ ]] && [ "$c" -ge "$(recycle_line "$l")" ]
}
# Unreadable context. ctx_unknown_check <lane> (no subshell: it sets hit and other) names a lane whose context has read as unknown
# LANE_WATCH_CTX_UNKNOWN (default 10) polls in a row, because recycle_due cannot test its recycle line then. 0 or "off" turns it off.
# The mark .ctxunknown-<lane>.named stops a second naming; recycle_due clears both files when a number or n/a is read.
# Skips headless lanes (console, codex, copilot, agy, opencode, local) that have exited (out.log shows "exit <code>").
ctx_unknown_check() {
  local l=$1 lim=${LANE_WATCH_CTX_UNKNOWN:-10} n mark="$recycle_dir/.ctxunknown-$1.named"
  [[ "$lim" =~ ^[0-9]+$ ]] && [ "$lim" -gt 0 ] || return 0
  case "$(headless_out_state "$l")" in exited|unknown) return 0 ;; esac
  n=$(cat "$recycle_dir/.ctxunknown-$l" 2>/dev/null) || n=0
  [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge "$lim" ] || return 0
  [ -e "$mark" ] && return 0
  : > "$mark"
  echo "context unknown: $l (its context has read as unknown $n times in a row, so its recycle line cannot be checked) -- look at the lane"
  hit=1; other=1
}
# Start load (issue 128). start_load_check <lane> (no subshell: it sets hit and other) names a lane whose fresh session already held more than
# LANE_WATCH_START_K (default 40, above what a lane with nothing of its own loads: 24K in the workspace folder, 33K outside a repo) thousand tokens at its first message, once per session: a lane that starts that full is back at its recycle
# line within minutes however often it is cleared. The wake says what that load was made of (lane.sh --start-parts, issue 226): the lane's own four
# files only when they are the bulk. When --start-parts says the files are too small to be the cause the lane can do nothing about the load, so nobody is
# woken: the line goes to $recycle_dir/start-load.log (one row a session: date, lane, K, the parts line) for the hub to read (issue 226). lane.sh --start-load prints "<K> <session id>", or "?" or "n/a" when there is no reading. The session it named is kept in
# .startload-<lane>. 0 or "off" turns the check off.
start_load_check() {
  local l=$1 lim=${LANE_WATCH_START_K:-40} ans k sess parts mark="$recycle_dir/.startload-$1"
  [[ "$lim" =~ ^[0-9]+$ ]] && [ "$lim" -gt 0 ] || return 0
  ans=$("$lane_sh" --start-load "$l" 2>/dev/null) || return 0
  k=${ans%% *}; sess=${ans#* }
  [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -gt "$lim" ] || return 0
  [ "$(cat "$mark" 2>/dev/null)" = "$sess" ] && return 0
  printf '%s' "$sess" > "$mark"
  parts=$("$lane_sh" --start-parts "$l" 2>/dev/null | head -c 600) || parts=""
  [ -n "$parts" ] || parts="run lane.sh --start-parts $l to see what it loads"
  case "$parts" in *"too small to be the cause"*)
    printf '%s\t%s\t%sK\t%s\n' "$(date '+%F %T')" "$l" "$k" "$parts" >> "$recycle_dir/start-load.log"; return 0 ;;
  esac
  echo "start load: $l (its fresh session held ${k}K at its first message, over the ${lim}K mark: $parts)"
  hit=1; other=1
}
# Thrash guard. recycle_thrash <lane> (no subshell: it sets hit and other) is true, and says so once per episode, when the lane has been
# recycled thrash_count times within thrash_secs by the rows of the recycle log. The marker (.thrash-<lane>) holds the newest recycled stamp
# of the episode it named, so the same episode is not named twice but a later one is. A lane whose stop marker (.recycle-stop-<lane>, written by
# lane.sh when the third recycle in the window succeeded) stands is never recycled by
# the watcher, however old its rows are: it returns 0 at once and says nothing, because the FAILED row lane.sh wrote has told the hub already.
thrash_count=${LANE_THRASH_COUNT:-3}
thrash_secs=${LANE_THRASH_SECS:-1800}
recycle_thrash() {
  local l=$1 quiet=${2:-} now ts e newest='' times='' n=0 mark
  [ ! -e "$recycle_dir/.recycle-stop-$l" ] || return 0
  [ -f "$recycle_log" ] || return 1
  now=$(date +%s)
  while IFS= read -r ts; do
    e=$(date -d "$ts" +%s 2>/dev/null) || continue
    [ $(( now - e )) -le "$thrash_secs" ] || continue
    n=$(( n + 1 )); newest=$ts
    times+="${times:+, }$(date -d "@$e" '+%-I:%M %p')"
  done < <(command grep -a $'\trecycled\t' "$recycle_log" | awk -F'\t' -v n="$l" '$2 == n {print $1}')
  [ "$n" -ge "$thrash_count" ] || return 1
  [ "$quiet" != quiet ] || return 0   # the scheduled pass only holds back: naming it is left to a watcher the hub has armed
  mark="$recycle_dir/.thrash-$l"
  if [ "$(cat "$mark" 2>/dev/null)" != "$newest" ]; then
    printf '%s' "$newest" > "$mark"
    echo "thrash: lane $l was recycled $n times in $(( thrash_secs / 60 )) min ($times); not recycling it again until that window passes. Each fresh session fills its line again, so what it loads at the start (prompt.md, handoff.md, files it re-reads) is too big for the line: read them and shrink them, or recycle it by hand with lane.sh --recycle $l."
    hit=1; other=1
  fi
  return 0
}

# Unseen handoff. orphan_check <lane> <pane> (no subshell: it sets hit and other) names a lane that wrote handoff.md after its last recycle,
# said "ready to recycle", and has sat idle since, with its context under its line so recycle_due will never fire. Once per handoff.md.
orphan_secs=${LANE_ORPHAN_SECS:-600}
orphan_check() {
  local l=$1 pane=$2 rep dir h hm now last ts e c k mark
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0   # still working
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  dir=$(dirname "$rep"); h="$dir/handoff.md"
  hm=$(stat -c %Y "$h" 2>/dev/null) || return 0
  now=$(date +%s)
  [ $(( now - hm )) -ge "$orphan_secs" ] || return 0
  last=0
  if [ -f "$recycle_log" ]; then
    ts=$(command grep -a $'\trecycled\t' "$recycle_log" | awk -F'\t' -v n="$l" '$2 == n {t = $1} END {print t}')
    [ -z "$ts" ] || { e=$(date -d "$ts" +%s 2>/dev/null) && last=$e; }
  fi
  [ "$hm" -gt "$last" ] || return 0
  tmux capture-pane -p -S -120 -t "lanes:$l" 2>/dev/null | command grep -aqi 'ready to recycle' || return 0
  c=$("$lane_sh" --ctx "$l" 2>/dev/null); k=$(recycle_line "$l")
  [[ "$c" =~ ^[0-9]+$ ]] || return 0
  [ "$c" -lt "$k" ] || return 0   # over its line the recycle path takes it
  mark="$recycle_dir/.orphan-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$hm" ] || return 0
  printf '%s' "$hm" > "$mark"
  echo "handoff: lane $l wrote handoff.md at $(date -d "@$hm" '+%-I:%M %p') but was never recycled (context ${c}K, under its ${k}K line) and sits idle; recycle it with lane.sh --recycle $l or tell it to carry on. Named once for this handoff."
  hit=1; other=1
}

# line1_class <report line 1>: THE one table of line-1 words. Prints exactly one class word; every check that reads line 1 asks it (step_url_check,
# line1_done_claim, line1_rests) and none keeps its own list of spellings. Precedence is the order below. LC_ALL=C is set for this function only:
# [A-Z] means the 26 plain capitals on every machine. The first word is capitals joined by hyphens and must end at a character that is not a
# letter, digit, underscore or hyphen, so HUBRIS, DONE-ISH and "Hub: ..." are other, and so is lowercase "queue empty".
#   empty    QUEUE EMPTY at the start, or EMPTY alone, "EMPTY <rest>", "EMPTY:..." or "EMPTY|...". The standing rule's ending, and the end-of-queue line
#            the lane prompts have always asked for (6 Nov 2026: six lanes wrote "EMPTY <time> | ..." and were named every 20 minutes).
#   blocked  BLOCKED at the start (the standing rule's other ending: BLOCKED (who/what)).
#   step     STEP-FOR-JONATHAN at the start. A step for him needs its https:// link (26 Oct 2026, Jonathan: "so you are asking me to do something
#            with out givng me the url to do it, again"); step_url_check asks for it.
#   waiting  a first word with HUB or JONATHAN as one hyphen-joined part (HUB-ACT, NEED-HUB, READY-FOR-HUB), other than step. The hub is woken once
#            by the report itself; naming the lane every 20 minutes woke it for nothing (8 Nov 2026, "HUB-ACT 3:23 AM | ...").
#            Also WAITING ON at the start (capitals, one space, then a character that is not a letter, digit, underscore or hyphen, or the end): the lane says what it waits on, like BLOCKED
#            (issue 230: stream-push "WAITING ON NX-01" on 26 Nov and album-studio "WAITING ON ear_eval2 part 2" on 27 Nov were named every
#            20 minutes). Only the idle reminder reads it; job_idle_check looks at the pane and the job, never at line 1, so a stuck job is
#            still named once. "WAITING UNTIL ...", a bare WAITING, "WAITING ONE" and lowercase "waiting on" stay other.
#   parked   PARKED at the start (capitals, then a character that is not a letter, digit, underscore or hyphen, or the end): "PARKED until <date> | ...",
#            a deliberate hold with a wake date (issue 240: a parked lane was reminded three times in an hour). Rests like BLOCKED in line1_rests;
#            "PARKEDX", lowercase "parked" and "Hub: PARKED" stay other.
#   done     DONE as the whole first word, unless DONE is followed by BY, UNTIL, TILL, DEADLINE, DUE, BEFORE or ETA (stamp_ahead_check's target
#            words): that says when the lane WILL be done, so it is other. 6 Nov 2026: two finished lanes wrote DONE and were named, one after
#            197 minutes, and the hub had to ask each to rewrite the line as QUEUE EMPTY.
#   other    everything else (WORKING, HOURLY, STATUS, HUBRIS, DONE-ISH, "Hub: ...", lowercase "queue empty").
line1_class() {
  local first=$1 w LC_ALL=C
  case "$first" in "QUEUE EMPTY"*|"EMPTY"|"EMPTY "*|"EMPTY:"*|"EMPTY|"*) echo empty; return 0 ;; esac
  case "$first" in "BLOCKED"*) echo blocked; return 0 ;; esac
  [[ $first =~ ^STEP-FOR-JONATHAN([^A-Za-z0-9_-]|$) ]] && { echo step; return 0; }
  [[ $first =~ ^WAITING\ ON([^A-Za-z0-9_-]|$) ]] && { echo waiting; return 0; }
  [[ $first =~ ^PARKED([^A-Za-z0-9_-]|$) ]] && { echo parked; return 0; }
  if [[ $first =~ ^([A-Z]+(-[A-Z]+)*)([^A-Za-z0-9_-]|$) ]]; then
    w=${BASH_REMATCH[1]}
    case "-$w-" in *-HUB-*|*-JONATHAN-*) echo waiting; return 0 ;; esac
    if [ "$w" = DONE ] && [[ ! $first =~ ^DONE\ +(BY|UNTIL|TILL|DEADLINE|DUE|BEFORE|ETA)([^A-Za-z0-9_-]|$) ]]; then echo done; return 0; fi
  fi
  echo other
}

# A step for Jonathan with no link. step_url_check <lane> (no subshell: it sets hit and other) looks at the lane's report.md: when line 1 starts
# with STEP-FOR-JONATHAN and holds no https:// URL, it names the lane to the hub ("step without URL: <lane>") and types a note into the lane
# through lane.sh --send asking it to rewrite line 1 with the URL (or, for a step he runs in a terminal, a ! command and the verdict line to
# read: issue 202, below). Once per distinct line 1, so a lane that rewrites it is checked again.
# 26 Oct 11:52 AM, Jonathan, after a relayed lane step reached him with no link: "so you are asking me to do something with out givng me the
# url to do it, again".
step_url_check() {
  local l=$1 rep first sum mark
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ "$(line1_class "$first")" = step ] || return 0
  case "$first" in *https://*) return 0 ;; esac
  # 28 Nov 2026: on the tower (NCC-74656) a page served on localhost and opened on its screen is the right link, so http://127.0.0.1 and
  # http://localhost pass there (the host word must end at a character that is not part of a host name: localhost.example.com does not).
  # NX-01, a missing machine file and any other name keep the https:// rule.
  if [ "$(cat "$HOME/.config/afa/machine" 2>/dev/null)" = NCC-74656 ] && [[ $first =~ http://(127\.0\.0\.1|localhost)(:[0-9]+)?([^A-Za-z0-9._:@-]|$) ]]; then return 0; fi
  # Issue 202 (25 Nov 2026: a terminal step had no page, the lane invented a raw JSON link, Jonathan: "that page is just a wall of json?"): a step that
  # runs in the terminal passes with no link when it names a command to run, a word starting with ! (as in "run !bash launch.sh", also written
  # in backticks, quotes or brackets), and, after that command, the verdict to read afterward: capitals, a colon, then a capital word (RESULT: PASS)
  # or a bare capital PASS, FAIL or OK (what install_scripts.py and install_docker_first_guard.py print). A command alone, a verdict alone, a
  # verdict before the command and a trailing ! ("run it now!") are sent back.
  local cmd_re=$'(^|[[:space:](`"\'])![A-Za-z./~]' verdict_re='[A-Z]{3,}:[[:space:]]+[A-Z]{2,}|(^|[^A-Za-z0-9_])(PASS|FAIL|OK)([^A-Za-z0-9_]|$)'
  if [[ $first =~ $cmd_re ]] && [[ ${first#*"${BASH_REMATCH[0]}"} =~ $verdict_re ]]; then return 0; fi
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.stepurl-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  printf '%s' "$sum" > "$mark"
  echo "step without URL: $l (line 1 of $rep starts STEP-FOR-JONATHAN and has no https:// link); asked the lane to rewrite it"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md is a STEP-FOR-JONATHAN with no link. Rewrite line 1 so it carries the full https:// URL of the exact page, says which browser (the fleet Chromium and its tab title, or his own) and how he will know it is done; bring the fleet tab to the front first. He cannot act on a step without the URL. A step he runs in a terminal has no page: for that one, line 1 names the command to run starting with ! and the verdict line he reads afterward (for example: run !bash ~/.claude/scripts/launch.sh, then read its last line, RESULT: PASS). Never invent a link for a step that has no page." >/dev/null 2>&1 || true
  hit=1; other=1
}

# Issue 41 (30 Nov 2026: a lane's STEP-FOR-JONATHAN gave him a 120-character "! git -C ... && python3 ..." line and the hub relayed it; Jonathan: "you should
# already know that's too long", first said 21 Nov: "way too long"). step_command_check <lane> (no subshell: it sets hit and other) runs when a report
# changes: when line 1 is a STEP-FOR-JONATHAN with a ! command (the same word step_url_check reads: a ! after the start, a space, a backtick or a quote, then a
# path or letter), the command is read from that ! to the first closing backtick, quote, ) or ], or, when none opened it, to the first ", ", " then ",
# " and " or " in a " (a stamp's | is before the command and is never read). Over 40 characters, or holding &&, ; or |, and the lane is named to the hub
# ("step command too long: <lane>") and typed a note through lane.sh --send: put the work in a short named command in ~/.local/bin (the pattern of
# wall-install and guard-install) and give him only ! <name>. Once per distinct line 1 (mark .stepcmd-<lane>). A line with no ! command is left alone.
step_command_check() {
  local l=$1 rep first rest cmd sum mark len why
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ "$(line1_class "$first")" = step ] || return 0
  local cmd_re=$'(^|[[:space:](`"\'])![[:space:]]?[A-Za-z./~]'
  [[ $first =~ $cmd_re ]] || return 0
  rest=${first#*"${BASH_REMATCH[0]}"}
  cmd="${BASH_REMATCH[0]: -1}$rest"   # the first command character was part of the match; put it back
  case "${BASH_REMATCH[0]}" in *'`'*|*'"'*|*"'"*|*'('*) cmd=${cmd%%[\`\"\'\)\]]*} ;; *) cmd=${cmd%%, *}; cmd=${cmd%% then *}; cmd=${cmd%% and *}; cmd=${cmd%% in a *} ;; esac
  len=${#cmd}; why=""
  [ "$len" -le 40 ] || why="$len characters"
  case "$cmd" in *'&&'*|*';'*|*'|'*) why="${why:+$why, }chains commands" ;; esac
  [ -n "$why" ] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.stepcmd-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s' "$sum" > "$mark"
  echo "step command too long: $l (line 1 of $rep gives him a ! command that is $why); asked the lane to rewrite it"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md gives Jonathan a ! command that is too long to type ($why). Put the work in a short named command in ~/.local/bin (the pattern of wall-install and guard-install), keep the command's own checks and its PASS or FAIL last line, and rewrite line 1 so he only has to type ! <name>. His words: 'you should already know that's too long.'" || true
  hit=1; other=1
}

# 1 Dec 2026 (hub job): a step that asks Jonathan for a credential the repo already holds is a step he does not need to take. step_secret_check <lane>
# (no subshell: it sets hit and other) runs when a report changes: when line 1 is a STEP-FOR-JONATHAN and holds a credential name (a whole word of
# capitals, digits and underscores that ends _KEY, _TOKEN, _SECRET or _PASSWORD), it asks `gh secret list -R <repo>` (names only; the values never
# leave GitHub) and, when the name is one of them, names the lane to the hub ("step names a credential GitHub already holds: <lane>") and types a
# note into the lane through lane.sh --send. The repo is the one line 1 names (a github.com/<owner>/<repo> address or -R <owner>/<repo>), else the
# repo of the lane's folder (the dir: of lane.sh --status, read through its git origin). No repo, no gh answer, a name that is not held: nothing is
# said (fails open). Once per distinct line 1 (mark .stepsecret-<lane>); gh is asked only for a step line that holds a name.
step_secret_check() {
  local l=$1 rep first names name repo="" dir url held sum mark out
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ "$(line1_class "$first")" = step ] || return 0
  # Split into words first, then keep the whole words that look like a credential name (so two names side by side are both found).
  names=$(printf '%s\n' "$first" | LC_ALL=C grep -oE '[A-Za-z0-9_]+' | LC_ALL=C grep -xE '[A-Z][A-Z0-9_]*_(KEY|TOKEN|SECRET|PASSWORD)' | sort -u) || true
  [ -n "$names" ] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.stepsecret-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0   # already sent back for this line: gh is not asked again
  # github.com/settings, /orgs and /apps are account pages, not <owner>/<repo>.
  if [[ $first =~ github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+) ]]; then
    repo=${BASH_REMATCH[1]}/${BASH_REMATCH[2]%.git}   # copied now: the next =~ replaces BASH_REMATCH
    case ${repo%%/*} in settings|orgs|apps|organizations|users|marketplace|login) repo="" ;; esac
  fi
  if [ -n "$repo" ]; then :
  elif [[ $first =~ (-R|--repo)[\ =]+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+) ]]; then repo=${BASH_REMATCH[2]}
  fi
  if [ -z "$repo" ]; then
    dir=$("$lane_sh" --status --full 2>/dev/null | awk -v n="$l" '$1 == n {f = 1; next} f && /^[^[:space:]]/ {exit} f && match($0, /dir:[^[:space:]]+/) {print substr($0, RSTART + 4, RLENGTH - 4); exit}')
    [ -n "$dir" ] && [ -d "$dir" ] || return 0
    url=$(timeout 10 git -C "$dir" remote get-url origin 2>/dev/null) || return 0
    [[ $url =~ github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+) ]] || return 0
    repo=${BASH_REMATCH[1]}/${BASH_REMATCH[2]%.git}
  fi
  repo=${repo%.git}
  out=$(timeout 30 gh secret list -R "$repo" 2>/dev/null) || return 0
  held=""
  for name in $names; do
    printf '%s\n' "$out" | awk -v n="$name" '$1 == n {f = 1} END {exit !f}' && held="$held $name"
  done
  held=${held# }; [ -n "$held" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s' "$sum" > "$mark"
  echo "step names a credential GitHub already holds: $l (line 1 of $rep asks for $held; $repo's GitHub secrets list it); asked the lane to rewrite it"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md asks Jonathan for a credential ($held) that $repo already holds as a GitHub secret (gh secret list -R $repo shows the name). Do not ask him to supply it again: use it from the workflow as \${{ secrets.NAME }}, or, if a run on this machine needs the value, say so on line 1 and the hub will place it. Rewrite line 1 for what he still has to do, or write the result you reached without the step." >/dev/null 2>&1 || true
  hit=1; other=1
}

# 1 Dec 2026 (hub job, board line of 30 Nov 21:29): a step that sends Jonathan to a file or folder that is not there leads nowhere. step_path_check <lane>
# (no subshell: it sets hit and other) runs when a report changes: when line 1 is a STEP-FOR-JONATHAN it looks at every word that is a path on this
# machine (starting ~/, $HOME/, ${HOME}/, this machine's home folder written out, or /home/<name>/ when /home/<name> exists here; a trailing .:!? and a
# :line suffix are dropped) and, when one does not exist, names the lane to the hub ("step names a path that does not exist: <lane>") and types a note
# into the lane through lane.sh --send. Left alone: a line with create, copy, move, install, save, write or download in it (the path is meant to be
# new), a leading ! and a #anchor are dropped from a word, web addresses, a word holding a wildcard, brace, bracket, angle bracket or another variable, the home
# folder alone, and a /home/<name>/ path of a user this machine does not have (the other machine's paths are not judged). Once per distinct line 1
# (mark .steppath-<lane>).
step_path_check() {
  local l=$1 rep first rest tok p missing="" sum mark home=${HOME:-}
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ "$(line1_class "$first")" = step ] || return 0
  [ -n "$home" ] || return 0
  rest=$(printf '%s' "$first" | sed -E 's#[A-Za-z][A-Za-z0-9+.-]*://[^[:space:]]*##g')   # a web address is not a path
  # A step that has Jonathan create, copy, move, install, save or download something names a path that is not there yet on purpose (and some of
  # those files only a person may write): such a line is left alone.
  if grep -Eiq '(^|[^[:alnum:]_])(creat[a-z]*|make|mkdir|touch|sav[a-z]*|writ[a-z]*|download[a-z]*|cp|mv|install[a-z]*|ln|tee)([^[:alnum:]_]|$)|[[:space:]]>>?[[:space:]]*[~/$]' <<<"$rest"; then return 0; fi
  while IFS= read -r tok; do
    p=${tok#!}; p=${p%%#*}
    while [[ $p =~ [.:!?]$ ]]; do p=${p%?}; done
    [[ $p =~ ^(.*):[0-9]+(:[0-9]+)?$ ]] && p=${BASH_REMATCH[1]}
    case $p in "~/"*) p="$home/${p#\~/}" ;; '$HOME/'*) p="$home/${p#\$HOME/}" ;; '${HOME}/'*) p="$home/${p#\$\{HOME\}/}" ;; esac
    case $p in *[\*\?\[\]\{\}\<\>\$\=]*) continue ;; esac
    if [[ $p == "$home"/* ]]; then :
    elif [[ $p =~ ^/home/([A-Za-z0-9._-]+)/ ]] && [ -d "/home/${BASH_REMATCH[1]}" ]; then :
    else continue; fi
    [ "${p%/}" = "$home" ] && continue
    [ -e "$p" ] || missing="$missing $p"
  done < <(printf '%s\n' "$rest" | tr -s ' \t`"'"'"'(),;|' '\n' | grep -E '^!?(~|\$HOME|\$\{HOME\}|/)' | sort -u)
  missing=${missing# }; [ -n "$missing" ] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.steppath-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s' "$sum" > "$mark"
  echo "step names a path that does not exist: $l (line 1 of $rep names $missing); asked the lane to rewrite it"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md names a path that does not exist on this machine ($missing). Jonathan cannot open it. Write the file or folder first, or name the real one, and check it with ls before you ask him to open it; then rewrite line 1. (If he is to create it himself, say so in the line, with create, save or install in it, and it is left alone.)" >/dev/null 2>&1 || true
  hit=1; other=1
}

# 1 Dec 2026 (hub job): a lane that finishes a script change writes READY TO INSTALL on line 1, and the hub relays it. A line with no command
# in it leaves the install to guesswork. ready_install_check <lane> (no subshell: it sets hit and other) looks at line 1 of the lane's report.md:
# when it starts READY TO INSTALL (as whole words) and names no command that installs the change, it names the lane to the hub ("ready to install
# without a command: <lane>") and sends the lane a note, once per distinct line 1 (mark .readyinstall-<lane>). A command is one of: a word
# starting with ! and a program word (as in "run !bash ~/x/install.sh", also in backticks, quotes or parentheses; with one space after the ! the program
# word must be followed by a path, option or variable word: "! bash ~/x/go-wall.sh" passes, "merged ! go ahead" is prose), an install script or guard-install named, a cp line (cp <one or more from words> <to under ~, / or $>),
# or bash, sh or python3 running a file whose name holds "install".
ready_install_check() {
  local LC_ALL=C l=$1 rep first sum mark
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [[ $first =~ ^READY\ TO\ INSTALL([^A-Za-z0-9_-]|$) ]] || return 0
  # (blind review: a cp line may copy several files or use cp -a src/. dst/, so any number of words come before the destination; a ! needs a
  # program word right after it, so a stray "!" in prose is not a command; the script name must end at a non-letter, so install.python is not .py)
  # (house style is "! bash ~/x/go.sh", a space after the !: one blank may follow the !, but then the word after it must be followed by a path, option or
  # variable word, so "merged ! go ahead and install it" is still prose; 2 Dec 2026, the lane's own line 1 was flagged for its space)
  local bang_re=$'(^|[[:space:](`"\'])!([A-Za-z./~]|[[:space:]][A-Za-z./~][^[:space:]]*[[:space:]]+[~./$-])' inst_re='install[_A-Za-z0-9.-]*\.(py|sh)([^A-Za-z0-9]|$)|guard-install|(^|[[:space:]`(])cp([[:space:]]+[^[:space:]]+)+[[:space:]]+[~/$]|(^|[[:space:]`(])(bash|sh|python3)[[:space:]]+[^[:space:]]*install'
  [[ $first =~ $bang_re ]] && return 0
  [[ $first =~ $inst_re ]] && return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.readyinstall-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  printf '%s' "$sum" > "$mark"
  echo "ready to install without a command: $l (line 1 of $rep starts READY TO INSTALL and names no command that installs the change); asked the lane to rewrite it"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md says READY TO INSTALL but names no command that installs the change. Rewrite line 1 so it names the one command that does it (a ! command he types in his terminal, such as !bash ~/x/install.sh, or the install_scripts.py line, or the cp line from the repo's CLAUDE.md for that file) and the verdict line he reads afterward (for example PASS or RESULT: PASS). If the file needs no install (nothing live is changed), say DONE instead." >/dev/null 2>&1 || true
  hit=1; other=1
}

# 28 Nov 2026 (Jonathan: "you should already know I hate the one long column", first said 25 Nov): a page handed to him must use the width of
# his screen. step_layout_check <lane> (no subshell: it sets hit and other) runs when a report changes: when line 1 is a STEP-FOR-JONATHAN and one of
# its links is a page on this machine (http(s)://127.0.0.1, localhost or [::1] on the tower NCC-74656, or this machine's own host name on any machine;
# a link with an @ in it, or a longer name such as localhost.example.com, is not), layout_check.py (its header holds the rule) opens the page at
# 1920x1080 in a headless browser container. FAIL: the lane is sent back with the measured numbers. ERROR (no browser, no image): the hub is told, the
# lane is not blamed. PASS: nothing. LAYOUT_CHECK names the helper (the tests set a fake).
step_layout_check() {
  local l=$1 rep first machine me u h p url="" out rc=0 line
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ "$(line1_class "$first")" = step ] || return 0
  machine=$(cat "$HOME/.config/afa/machine" 2>/dev/null)
  me=$(hostname 2>/dev/null | tr 'A-Z' 'a-z')
  for u in $(printf '%s' "$first" | grep -oE "https?://[^[:space:]<>\"')]+" || true); do
    u=${u%[.,;:]}
    # 13 Dec 2026 (band-song): an audio or video file is not a page (the check measured an mp3 link as "one long column"); a link whose path ends in one is passed over, and
    # another link on the line is still looked at. A link with no such ending whose response is audio/* or video/* is skipped by layout_check.py itself.
    p=${u%%[?#]*}; p=$(printf '%s' "$p" | tr 'A-Z' 'a-z')
    case $p in *.mp3|*.wav|*.ogg|*.flac|*.m4a|*.mp4|*.webm|*.mov) continue ;; esac
    h=${u#*://}; h=${h%%[/?#]*}
    case $h in *@*) continue ;; esac
    h=$(printf '%s' "${h%:[0-9]*}" | tr 'A-Z' 'a-z')
    case $h in
      127.0.0.1|localhost|'[::1]') [ "$machine" = NCC-74656 ] && url=$u ;;
      *) [ -n "$me" ] && { [ "$h" = "$me" ] || [ "$h" = "$me.local" ]; } && url=$u ;;
    esac
    [ -z "$url" ] || break
  done
  [ -n "$url" ] || return 0
  out=$(timeout 240 python3 "${LAYOUT_CHECK:-$HOME/.claude/scripts/layout_check.py}" "$url" 2>&1) || rc=$?
  line=$(printf '%s\n' "$out" | head -n 1)
  case $rc in
    0) return 0 ;;
    1) echo "layout fail: $l (line 1 of $rep links $url; $line); sent the lane back"
       "$lane_sh" --send "$l" "Hub: line 1 of your report.md hands Jonathan a page that is one long column. layout_check.py opened $url at 1920x1080 and measured: [$line] He hates one long column (25 and 28 Nov). Rebuild the page as a grid that uses the width (the shared grid page builder is ear_grid_page.py in the 2026-11-22-album-studio lane folder), run python3 ~/.claude/scripts/layout_check.py $url until it says PASS, then rewrite line 1." >/dev/null 2>&1 || true ;;
    *) echo "layout check could not run: $l (line 1 of $rep links $url; $line)" ;;
  esac
  hit=1; other=1
}

# 29 Nov 2026 (hub peer-inbox line 282): a music card must not recommend keeping the live music, dropping the build or reverting. Jonathan's goal is
# a pro-sounding track per band member, each composable on its own, mixed: "move forward correctly, not figure out where to revert to quickly".
# step_music_card_check <lane> (no subshell: it sets hit and other) runs when a report changes, whatever line 1 starts with: music_card_check.py line
# <report> (its header holds the rule) reads line 1. REFUSE (exit 1): the lane is sent back with the helper's words, once per distinct line 1 (mark
# .musiccard-<lane>). ERROR (exit 2): the hub is told, the lane is not blamed. PASS: nothing. MUSIC_CARD_CHECK names the helper (the tests set a fake).
step_music_card_check() {
  local l=$1 rep first sum mark out rc=0 line
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [ -n "$first" ] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.musiccard-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0   # this line 1 was already sent back
  out=$(timeout 30 python3 "${MUSIC_CARD_CHECK:-$HOME/.claude/scripts/music_card_check.py}" line "$rep" 2>&1) || rc=$?
  line=$(printf '%s\n' "$out" | head -n 1)
  case $rc in
    0) return 0 ;;
    1) printf '%s' "$sum" > "$mark"
       echo "music card: $l (line 1 of $rep recommends keeping the live music, dropping the build or reverting); sent the lane back"
       "$lane_sh" --send "$l" "Hub: line 1 of your report.md puts a music card in front of Jonathan whose recommended pick is wrong. music_card_check.py says: [${line#REFUSE: }] Rewrite line 1 (run python3 ~/.claude/scripts/music_card_check.py line ${rep} until it says PASS)." >/dev/null 2>&1 || true ;;
    *) echo "music card check could not run: $l (line 1 of $rep; $line)" ;;
  esac
  hit=1; other=1
}

# 11 Dec 2026, Jonathan: "piling up 23 as blocked isn't progressed, what's the pattern here?!" Once a lane's window closes nothing looks at it again, so a
# blocked lane must say on line 1 who takes the next step. blocked_owner_check <lane> (no subshell: it sets hit and other) runs when a report changes:
# blocked_lanes.py check <report> reads line 1. REFUSE (exit 1, line 1 starts BLOCKED and lacks Takes it, Moves it or a readable Re-check date; issue 195): the lane is sent back once per distinct
# line 1 (mark .blockedowner-<lane>). ERROR (exit 2): the hub is told, the lane is not blamed. PASS: nothing. BLOCKED_LANES_PY names the helper (tests set a fake).
blocked_owner_check() {
  local l=$1 rep first sum mark out rc=0 line
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [[ $first =~ ^[[:space:]]*BLOCKED ]] || return 0   # only a BLOCKED line 1 is read; the helper is not started for any other report
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.blockedowner-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0   # this line 1 was already sent back
  out=$(timeout 30 python3 -I "${BLOCKED_LANES_PY:-$HOME/.claude/scripts/blocked_lanes.py}" check "$rep" 2>&1) || rc=$?
  line=$(printf '%s\n' "$out" | head -n 1)
  case $rc in
    0) return 0 ;;
    1) printf '%s' "$sum" > "$mark"
       echo "blocked line incomplete: $l (line 1 of $rep starts BLOCKED and lacks a label: ${line#REFUSE: }); sent the lane back"
       "$lane_sh" --send "$l" "Hub: line 1 of your report.md starts BLOCKED but does not say who moves it, what moves it and when the hub looks again. Rewrite line 1 in this form: BLOCKED | <why>. Takes it: <who> (Jonathan, the hub, the tower, Hatch, William, Greg or another lane's name). Moves it: <the one action that unblocks this>. Link: <https page, if there is one>. Re-check: <a date, such as 16 Dec>. If the hold is only waiting for someone's word, use PARKED until <date> instead of BLOCKED. A blocked lane nobody looks at again sits there for days. blocked_lanes.py says: [${line#REFUSE: }]" >/dev/null 2>&1 || true ;;
    *) echo "blocked owner check could not run: $l (line 1 of $rep; $line)" ;;
  esac
  hit=1; other=1
}

# A park with a date has to wake the hub on that date. parked_wake_check <lane> (no subshell: it sets hit and other) runs when a report changes: a line 1
# that says PARKED until <date> (or BLOCKED ... parked until <date>) is read by blocked_lanes.py parked <report> <lane>, which prints one tab-separated row
# (id, due time, name, next step); the row is added to the hub's deadlines list with muse_poll_record.sh deadline add (an id already there gets its due
# moved with deadline set), so the date wakes the hub like any other deadline. Once per distinct line 1 (mark .parked-<lane>). Exit 1 from the helper: not a
# park. Exit 3: the date does not read, the hub is told and the lane is not blamed. The helper and the recorder are set by BLOCKED_LANES_PY and LANE_WATCH_RECORD.
parked_wake_check() {
  local l=$1 rep first sum mark out rc=0 id due name nxt
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [[ ${first,,} == *"parked"* ]] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.parked-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  out=$(timeout 30 python3 -I "${BLOCKED_LANES_PY:-$HOME/.claude/scripts/blocked_lanes.py}" parked "$rep" "$l" 2>&1) || rc=$?
  case $rc in
    0) IFS=$'\t' read -r id due name nxt <<<"$(printf '%s\n' "$out" | head -n 1)"
       printf '%s' "$sum" > "$mark"
       local rec="${LANE_WATCH_RECORD:-$_lw_dir/muse_poll_record.sh}"
       if ! "$rec" deadline add "$id" "$due" "$name" internal hub "$nxt" "lane $l report.md line 1" >/dev/null 2>&1; then
         "$rec" deadline set "$id" due "$due" >/dev/null 2>&1 || true
       fi
       echo "parked: $l is parked until $due; added to the hub's deadlines list as $id so that date wakes the hub" ;;
    1) return 0 ;;
    3) printf '%s' "$sum" > "$mark"
       echo "parked with no readable date: $l (line 1 of $rep says parked but blocked_lanes.py cannot read the date); the hub must restart or close it" ;;
    *) echo "parked check could not run: $l (line 1 of $rep; $(printf '%s\n' "$out" | head -n 1))" ;;
  esac
  hit=1; other=1
}

# done_proof_counts <report file>: prints "CLAIMED PROOFS". CLAIMED is the whole number after the word items on line 1 (never "item N": "DONE item 12" is no count, 28 Nov 2026, peer-inbox line 279) (case-insensitive,
# the word not glued to a letter, digit or underscore before it, the number not followed by a digit; a clock time such as 4:30 is blanked out first, so "items 4:30" is no count while "items 6: done" is 6), or
# none. PROOFS counts the distinct lines of the first "## Proof" section (up to the next "## " line, at most 500 lines of it) that begin "- " and
# hold an https:// link or a word that is an existing absolute path (a leading ~/ becomes $HOME by string replacement; at most 3 such words a line
# are tried, after stripping quotes, brackets, commas, semicolons and a trailing full stop or colon). Nothing in the report is run or evaluated.
done_proof_counts() {
  local LC_ALL=C f=$1 line1 low claimed=none proofs=0 line w n t prev
  local -A seen=()
  line1=$(head -n 1 "$f" 2>/dev/null); line1=${line1%$'\r'}; low=${line1,,}
  # a clock time (digits, colon, digits) is no count: blank each one out first, so "items 4:30" is none but "items 6: shipped" is 6 (issue 131)
  n=0; while [[ $low =~ ([0-9]+:[0-9]+) ]] && [ "$n" -lt 20 ]; do low=${low//"${BASH_REMATCH[1]}"/_}; n=$((n + 1)); done
  if [[ $low =~ (^|[^a-z0-9_])items[\ :]+([0-9]{1,9})([^0-9]|$) ]]; then claimed=$((10#${BASH_REMATCH[2]})); fi
  while IFS= read -r line; do
    line=${line%$'\r'}
    [[ $line == "- "* ]] || continue
    [ -z "${seen[$line]:-}" ] || continue
    if [[ $line =~ https://[^[:space:]] ]]; then seen[$line]=1; proofs=$((proofs + 1)); continue; fi
    n=0
    local -a words=()
    read -ra words <<<"$line"
    for w in "${words[@]}"; do
      prev=
      while [ "$w" != "$prev" ]; do
        prev=$w
        w=${w#[\`\'\"\(\)\[\],;]}; w=${w%[\`\'\"\(\)\[\],;.:]}
      done
      case "$w" in /*|"~/"*) ;; *) continue ;; esac
      n=$((n + 1))
      t=$w; case "$t" in "~/"*) t="$HOME/${t#"~/"}" ;; esac
      if [ "${t//\//}" != "" ] && [ -e "$t" ]; then seen[$line]=1; proofs=$((proofs + 1)); break; fi
      [ "$n" -lt 3 ] || break
    done
  done < <(awk 'BEGIN{s=0;n=0} s==0{ if (substr($0,1,8)=="## Proof") s=1; next } /^## /{exit} {print; if (++n>=500) exit}' "$f" 2>/dev/null)
  printf '%s %s\n' "$claimed" "$proofs"
}

# line1_done_claim <report line 1>: true when line 1 says the work is finished: QUEUE EMPTY at the start, an EMPTY form line1_rests accepts, or
# DONE as the whole first word. BLOCKED, WORKING, HUB and JONATHAN words, HOURLY, STATUS and the rest are false. DONE followed by one of
# stamp_ahead_check's target words in capitals (BY, UNTIL, TILL, DEADLINE, DUE, BEFORE, ETA) says when the lane WILL be done, so it is no claim.
line1_done_claim() {
  case "$(line1_class "$1")" in empty|done) return 0 ;; esac
  return 1
}

# A finished line with nothing to show for it. done_proof_check <lane> (no subshell: it sets hit and other) looks at a changed report.md: when
# line 1 says the work is finished (line1_done_claim) it must also count its items ("items N") and the report must hold at least N proof lines
# under "## Proof". Otherwise it names the lane to the hub ("done without proof: <lane>") and sends the lane a note through lane.sh --send.
# Once per distinct state (line 1 plus the two counts), so a lane that adds a proof is checked again. Only a changed report is checked.
# 11 Nov 2026: a lane wrote that all 12 of its items were done after 12 minutes when 3 were, and nothing checked the claim before the hub
# believed it. This check counts proof lines and checks that a named file exists; it does not open a link, so it catches a bare claim, not a lie.
done_proof_check() {
  local l=$1 rep first counts claimed proofs reason sum mark
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  line1_done_claim "$first" || return 0
  counts=$(done_proof_counts "$rep")
  claimed=${counts%% *}; proofs=${counts##* }
  if [[ $claimed =~ ^[0-9]+$ ]] && [ "$proofs" -ge "$claimed" ]; then return 0; fi
  if [ "$claimed" = none ]; then reason="no item count on line 1"; else reason="line 1 counts $claimed items and the report has $proofs proof lines"; fi
  sum=$(printf '%s %s %s' "$first" "$claimed" "$proofs" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.doneproof-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  printf '%s' "$sum" > "$mark"
  echo "done without proof: $l ($reason; $rep); asked the lane for one proof line per item -- do not count it as done yet"
  "$lane_sh" --send "$l" "Hub: line 1 of your report.md says the work is finished but does not prove it ($reason). Put the words items N on line 1, where N is how many things you finished (items 0 when there was nothing to do), and add a section headed ## Proof to report.md with one line per item, each starting with a hyphen and a space and holding an https:// link or the full path of a file that exists. Read each proof back from the live thing itself (the posted card, the merged commit, the staged draft), not from what a tool answered when you sent it. Then save report.md so it is read again." >/dev/null 2>&1 || true
  hit=1; other=1
}

# A report time that is ahead of the clock. stamp_ahead_check <lane> (no subshell: it sets hit and other) reads the report's own time from ONE fixed
# place, the head of line 1 of the lane's report.md: 1 to 4 status words in capitals (WORKING, QUEUE EMPTY, STEP-FOR-JONATHAN), then separators
# (space , : ; | - and the long dashes), at most one "( ... )" group and "at" or "as of", then the H:MM AM|PM. Anything else before the first time
# (lower-case words, "until", "by", a second group, a time inside the group) means the line has no stamp and is left alone, and so does a target
# word in capitals among the status words (BY, UNTIL, TILL, DEADLINE, DUE, BEFORE, ETA). The stamp is compared with the file's own modification time
# (the clock when the lane wrote it). More than LANE_WATCH_STAMP_SLACK minutes (default 2) ahead, within the next 12 hours: it names the lane to the
# hub ("stamp ahead: <lane> wrote <stamp> at <mtime>") and types the correction into the lane through lane.sh --send, then says whether that send
# worked. A stamp that is behind the clock is left alone (a lane may report work that finished earlier). Once per distinct line 1.
# 6 Nov 2026: a lane wrote "WORKING 8:30 AM" at 8:13 AM; the rule (every time comes from date at the moment of writing) was already in every lane's rules.
# 6 and 11 Nov 2026: false alarms from the first time found anywhere on the line, a schedule time ("nightly 3:17 AM Eastern") and the time of a
# quoted mail deep in the line; each woke the hub and told a correct report to change. Hence the fixed place.
stamp_ahead_check() {
  local l=$1 rep first tok pre h m ap sm mt now_h now_m now_min diff sum mark slack=${LANE_WATCH_STAMP_SLACK:-2} wrote rc msg
  local w='[A-Z][A-Z-]*' sep='( |,|:|;|\||—|–|-)*' grp='\([^()]*\)'
  local re="^ *$w( $w){0,3}$sep($grp$sep)?(at |as of )?((1[0-2]|0?[1-9]):[0-5][0-9] ?[AaPp][Mm])"
  local LC_ALL=C   # [A-Z] means the 26 plain capitals on every machine (under en_US.UTF-8 it also took accented capitals)
  rep=$(report_of "$l"); [ -n "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  [[ $first =~ $re ]] || return 0
  tok=${BASH_REMATCH[6]}   # group 6: the time (1 more words, 2 and 4 separators, 3 the group, 5 at/as of)
  [ -n "$tok" ] || return 0
  # A target word in capitals among the status words ("WAITING UNTIL 7:00 PM", "DONE BY 5:00 PM", "WORKING ETA 7:00 PM") makes the time a
  # target, not the report's own time. Only the words before any "( ... )" group are looked at.
  pre=" ${first%%"$tok"*}"; pre=${pre%%\(*}   # cut at the first "(" so the bracket itself is never the character before a target word
  [[ ! $pre =~ [^A-Z-](BY|UNTIL|TILL|DEADLINE|DUE|BEFORE|ETA)([^A-Z-]|$) ]] || return 0
  h=${tok%%:*}; h=$((10#$h)); m=${tok#*:}; m=$((10#${m:0:2})); ap=${tok: -2}
  case "$ap" in [Pp][Mm]) [ "$h" -eq 12 ] || h=$((h + 12)) ;; *) [ "$h" -ne 12 ] || h=0 ;; esac
  sm=$((h * 60 + m))
  mt=$(stat -c %Y "$rep" 2>/dev/null) || return 0
  read -r now_h now_m < <(date -d "@$mt" '+%-H %-M')
  now_min=$((now_h * 60 + now_m))
  diff=$(( (sm - now_min + 1440) % 1440 ))
  [ "$diff" -gt "$slack" ] && [ "$diff" -lt 720 ] || return 0
  sum=$(printf '%s' "$first" | cksum | cut -d' ' -f1)
  mark="$recycle_dir/.stampahead-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  printf '%s' "$sum" > "$mark"
  wrote=$(date -d "@$mt" '+%-I:%M %p')
  msg="Hub: line 1 of your report.md says $tok, but the clock read $wrote when you wrote it. Rewrite line 1 with python3 ~/.claude/scripts/report_line.py set <your report.md> --state STATE --text TEXT, which stamps the time from the clock itself; a time you type on line 1 is refused. Any other time in a report, hand-off or note comes from date '+%-I:%M %p', never from memory or an estimate. Put the report's own time right after the status word (WORKING 3:05 PM ...); the watcher reads only that place."
  rc=0; "$lane_sh" --send "$l" "$msg" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -eq 0 ]; then
    echo "stamp ahead: $l wrote $tok at $wrote (line 1 of $rep is $diff minutes ahead of the clock); sent the lane its correction"
  else
    echo "stamp ahead: $l wrote $tok at $wrote (line 1 of $rep is $diff minutes ahead of the clock); could NOT send the lane its correction (lane.sh exit $rc)"
  fi
  hit=1; other=1
}

# unsent_check <lane> <pane>: issue 75 step 3 (7 Dec 2026: five lanes sat idle with the hub's note typed in the input box and never submitted, about an
# hour lost). Names a lane that has been idle LANE_WATCH_UNSENT_MIN minutes (default 3; 0 turns it off) with normal-colour text still on its input
# line (lane.sh --unsent; a dim suggestion is not text). Idle means what job_idle_check means. The line is "unsent input: <lane> ..." and comes ONCE
# per idle stretch (mark .unsent-<lane> holds the done epoch). The text itself is not repeated beyond 120 characters.
unsent_check() {
  local l=$1 pane=$2 dl t de now mins limit=${LANE_WATCH_UNSENT_MIN:-3} mark txt
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=3
  [ "$limit" -gt 0 ] || return 0
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0   # still working
  dl=$(printf '%s\n' "$pane" | turn_done_line)
  t=$(printf '%s\n' "$dl" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}( [AP]M)?).*/\1/p')
  [ -n "$t" ] || return 0
  now=$(date +%s)
  de=$(date -d "$t" +%s 2>/dev/null) || return 0
  [ "$de" -le "$now" ] || de=$(( de - 86400 ))
  mins=$(( (now - de) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  mark="$recycle_dir/.unsent-$l"
  [ "$(cat "$mark" 2>/dev/null)" = "$de" ] && return 0
  txt=$("$lane_sh" --unsent "$l" 2>/dev/null | head -c 120)
  [ -n "${txt//[[:space:]]/}" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s' "$de" > "$mark" 2>/dev/null || true
  echo "unsent input: $l has been idle ${mins} min with text still in its input box that was never submitted (\"$txt\"); press Enter in its window, or send the note again with lane.sh --send. Named once for this idle stretch."
  hit=1; other=1
}

# job_idle_check <lane> <pane>: names a lane idle for LANE_WATCH_JOB_IDLE_MIN minutes or more whose background job is still running. Idle
# means no dialog, no spinner, no recycle under way, and a "· done H:MM" line that old (a time of day later than now is yesterday's).
job_idle_check() {
  local l=$1 pane=$2 dl t de now mark prev note mins limit=${LANE_WATCH_JOB_IDLE_MIN:-30}
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=30
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0   # still working
  dl=$(printf '%s\n' "$pane" | turn_done_line)
  t=$(printf '%s\n' "$dl" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}( [AP]M)?).*/\1/p')
  [ -n "$t" ] || return 0
  now=$(date +%s)
  de=$(date -d "$t" +%s 2>/dev/null) || return 0
  [ "$de" -le "$now" ] || de=$(( de - 86400 ))
  mins=$(( (now - de) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  mark="$recycle_dir/.jobidle-$l"
  prev=$(cat "$mark" 2>/dev/null)   # "<done epoch> named" or "<done epoch> nojob <checked epoch>"
  case "$prev" in
    "$de named") return 0 ;;
    "$de nojob "*) [ $(( now - ${prev##* } )) -ge 300 ] || return 0 ;;
  esac
  note=$(stale_note "$l")
  case "$note" in
    *"background job"*)
      printf '%s named' "$de" > "$mark"
      echo "idle: $l has been idle ${mins} min with a background job still running; check the job (read the lane's last screen) and ask it or stop it. Named once for this idle stretch."
      hit=1; other=1 ;;
    *) printf '%s nojob %s' "$de" "$now" > "$mark" ;;
  esac
}

# capture_end_check <lane> <pane>: 2 Dec 2026 (hub job; notes-ivory's cap9 died early under docker-heavy.sh and nothing woke the lane for 30
# minutes, because it had armed no Monitor on the log and the idle reminder waits 20). Names a lane that has sat idle LANE_WATCH_CAP_IDLE_MIN
# (default 5) minutes, whose pane footer shows nothing still running (no Monitor, no shell: "... still running"), and that has a *.log under
# work/ in its hand-off folder (down two levels) which was last written AFTER the lane went idle (its "· done H:MM"), more than
# LANE_WATCH_CAP_QUIET_SECS (default 90) seconds ago, less than 6 hours ago, and that no process holds open. Such a log is a job that ended while
# the lane sat idle: nobody is watching it. One line per log and write time (mark .capend-<lane>, so a re-armed watcher keeps it). The log's
# text is never printed (a capture log can hold anything). LANE_WATCH_CAP_IDLE_MIN=0 turns it off.
capture_end_check() {
  local l=$1 pane=$2 dl t de now mins limit=${LANE_WATCH_CAP_IDLE_MIN:-5} quiet=${LANE_WATCH_CAP_QUIET_SECS:-90} dir f m best="" bestm=0 mark
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=5
  [[ "$quiet" =~ ^[0-9]+$ ]] || quiet=90
  [ "$limit" -gt 0 ] || return 0
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0   # still working
  printf '%s\n' "$pane" | tail -15 | command grep -aqE 'still running' && return 0   # a Monitor or shell is armed
  dl=$(printf '%s\n' "$pane" | turn_done_line)
  t=$(printf '%s\n' "$dl" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}( [AP]M)?).*/\1/p')
  [ -n "$t" ] || return 0
  now=$(date +%s)
  de=$(date -d "$t" +%s 2>/dev/null) || return 0
  [ "$de" -le "$now" ] || de=$(( de - 86400 ))
  mins=$(( (now - de) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  dir=$(lane_dir_of "$l"); [ -n "$dir" ] && [ -d "$dir/work" ] || return 0
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    m=$(stat -c %Y "$f" 2>/dev/null) || continue
    [ "$m" -gt "$de" ] && [ $(( now - m )) -gt "$quiet" ] && [ $(( now - m )) -lt 21600 ] || continue
    [ "$m" -gt "$bestm" ] || continue
    find /proc/[0-9]*/fd -maxdepth 1 -lname "$f" 2>/dev/null | command grep -q . && continue   # a process still holds it open
    best=$f; bestm=$m
  done < <(find "$dir/work" -maxdepth 2 -name '*.log' -type f 2>/dev/null)
  [ -n "$best" ] || return 0
  mark="$recycle_dir/.capend-$l"
  [ "$(cat "$mark" 2>/dev/null)" != "$best $bestm" ] || return 0
  printf '%s %s' "$best" "$bestm" > "$mark"
  echo "capture ended: $l has been idle ${mins} min with no Monitor armed and its log $best stopped changing $(( (now - bestm) / 60 )) min ago with no process holding it; read the end of the log and wake the lane. Named once per log write."
  hit=1; other=1
}

# memhold_check <lane> <pane>: 2 Dec 2026 (hub job). On 1 Dec at 10 PM notes-brass, notes-chorus and notes-ivory sat idle about 3 hours with a
# report.md line 1 that said they waited for memory and a quiet heavy slot, while memory was back and docker-heavy.sh --list showed the slot
# free; nothing woke them until a hub session did. Called only from the 15-minute --recycle-once pass (no hub session needed), it types ONE
# note into such a lane per idle stretch through lane.sh --send. Silent: it prints nothing and wakes nobody. A lane qualifies when it is idle
# LANE_WATCH_MEMHOLD_IDLE_MIN (default 10) minutes (same reading as capture_end_check: no dialog, no spinner, nothing "still running", no
# recycle under way), its line 1 is a BLOCKED or WAITING ON line that names memory, RAM or the (quiet) heavy slot, the heavy slot is free
# (LANE_WATCH_HEAVY_LIST, a command, default "docker-heavy.sh --list": a "heavy slot: free" line and no "waiting:" line for the heavy slot) and
# MemAvailable (LANE_WATCH_MEMINFO, default /proc/meminfo) is at least LANE_WATCH_CAP_MEM_MB (default 12288). Anything unreadable sends nothing.
# The mark .memhold-<lane> holds a checksum of line 1's text (its time stamp left out) and the done epoch, and is written only when the send
# succeeded, so a failed send is tried again on the next pass; since 6 Dec 2026 one unchanged line 1 is nudged once, not once per reply, and a
# lane that moves on (line 1 no longer BLOCKED or WAITING) loses its mark. Skipped, with no note: a line 1 that names a WSL memory step or
# .wslconfig, and a line 1 that names GB figures while MemAvailable is under the smallest of them. LANE_WATCH_MEMHOLD_IDLE_MIN=0 turns it off.
memhold_check() {
  local l=$1 pane=$2 limit=${LANE_WATCH_MEMHOLD_IDLE_MIN:-10} cap=${LANE_WATCH_CAP_MEM_MB:-12288} dl t de now mins rep first cls list kb avail mark need key
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=10
  [[ "$cap" =~ ^[0-9]+$ ]] || cap=12288
  [ "$limit" -gt 0 ] || return 0
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0
  printf '%s\n' "$pane" | tail -15 | command grep -aqE 'still running' && return 0
  dl=$(printf '%s\n' "$pane" | turn_done_line)
  t=$(printf '%s\n' "$dl" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}( [AP]M)?).*/\1/p')
  [ -n "$t" ] || return 0
  now=$(date +%s)
  de=$(date -d "$t" +%s 2>/dev/null) || return 0
  [ "$de" -le "$now" ] || de=$(( de - 86400 ))
  mins=$(( (now - de) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  mark="$recycle_dir/.memhold-$l"
  rep=$(report_of "$l"); [ -n "$rep" ] && [ -f "$rep" ] || return 0
  first=$(head -n 1 "$rep" 2>/dev/null)
  cls=$(line1_class "$first")
  case "$cls" in blocked|waiting) ;; *) rm -f "$mark"; return 0 ;; esac  # a lane that moved on may be held again later by the same words: nudge it again then
  printf '%s\n' "$first" | command grep -qiE 'memory|RAM|quiet (heavy )?slot|heavy slot' || return 0
  # 6 Dec 2026: a hold that waits for a WSL memory step (a .wslconfig change) is not cleared by free memory, and a hold that names GB needs at
  # least that many (local-engine-done: "waits for the WSL memory step (40 to about 48 GB)" was told "the hold is over" at 22 GB, every pass).
  printf '%s\n' "$first" | command grep -qiE '\.?wslconfig|WSL[^|]*(memory|step|setting)' && return 0
  need=$(printf '%s\n' "$first" | command grep -oiE '[0-9]+(\.[0-9]+)?( *(to|-|or) *(about |around |~)?[0-9]+(\.[0-9]+)?)? *GB' | command grep -oE '[0-9]+(\.[0-9]+)?' | sort -n | head -1)
  key=$(printf '%s' "$first" | sed -E 's/ [0-9]{1,2}:[0-9]{2}( [AP]M)? \|/ |/' | cksum | cut -d' ' -f1)  # line 1's text without its time stamp
  [ "$(cut -d' ' -f1 "$mark" 2>/dev/null)" != "$key" ] || return 0  # one unchanged line 1 is nudged once, not once per reply
  list=$(timeout -k 5 20 bash -c "${LANE_WATCH_HEAVY_LIST:-$_lw_dir/docker-heavy.sh --list}" 2>/dev/null) || return 0
  printf '%s\n' "$list" | command grep -q '^heavy slot: free' || return 0
  printf '%s\n' "$list" | command grep '^waiting:' | command grep -q 'heavy slot' && return 0
  kb=$(sed -nE 's/^MemAvailable:[[:space:]]*([0-9]+) kB.*/\1/p' "${LANE_WATCH_MEMINFO:-/proc/meminfo}" 2>/dev/null | head -1)
  [[ "$kb" =~ ^[0-9]+$ ]] || return 0
  avail=$(( kb / 1024 ))
  [ "$avail" -ge "$cap" ] || return 0
  if [ -n "$need" ]; then [ "$avail" -ge "$(awk -v g="$need" 'BEGIN { printf "%d", g * 1024 }')" ] || return 0; fi
  "$lane_sh" --send "$l" "Hub: the heavy slot is free (docker-heavy.sh --list) and $avail MB of memory is available, so the hold your line 1 names is over. Rerun your capture now through ~/.claude/scripts/docker-heavy.sh and set line 1 to WORKING." >/dev/null 2>&1 || return 0
  printf '%s %s' "$key" "$de" > "$mark"
}

# idle_remind_check <lane> <pane>: a lane idle LANE_WATCH_IDLE_REMIND_MIN (default 20) minutes whose report.md line 1 is not QUEUE EMPTY or
# BLOCKED is reminded, in its own window, and again every LANE_WATCH_IDLE_REMIND_MIN minutes while it stays idle. The mark now holds
# "<done epoch> <last sent epoch> <times sent>"; after LANE_WATCH_IDLE_REMIND_MAX (default 3) unanswered reminders the hub is woken once, then the lane is left alone. 6 Nov 2026 (Jonathan: "we have to big of a
# backlog to idle on smoke breaks"): the "ended a turn without a new report" line above comes once per ended turn, so a lane that stopped with
# a backlog still queued sat idle for hours after that one line. A lane may end a turn only with QUEUE EMPTY or BLOCKED (who/what) on line 1
# (the standing rule lane.sh puts in the start and re-prime text); those two are left alone, and so is a line line1_rests accepts. Idle means what job_idle_check means: no dialog,
# no spinner, no recycle under way, and a "· done H:MM" line that old. The mark .idleremind-<lane> holds "<done epoch> <last named epoch>",
# so a re-armed watcher keeps the spacing and a new turn (new done time) starts a new stretch. LANE_WATCH_IDLE_REMIND_MIN=0 turns it off.
#
# line1_rests <report line 1>: true when the line says the lane has nothing to start, so the idle reminder leaves it alone. Six kinds:
#   QUEUE EMPTY or BLOCKED at the start (the standing rule's two endings);
#   EMPTY <time> | ..., what the lane prompts have always asked for as the end-of-queue line (6 Nov: six lanes wrote it and were named every 20 min);
#   WAITING ON at the start (the lane names what it waits on, issue 230), treated like BLOCKED;
#   PARKED at the start (a hold with a wake date, issue 240), treated like BLOCKED;
#   a first word that names who the lane waits on: HUB or JONATHAN as one hyphen-joined part of it (HUB-ACT, NEED-HUB, READY-FOR-HUB,
#     STEP-FOR-JONATHAN). The hub is woken once by the report itself; naming the lane again every 20 minutes woke it for nothing (8 Nov,
#     a lane waiting on "HUB-ACT 3:23 AM | ..." was named at 24 minutes and after);
#   DONE as the whole first word, unless the line still counts an ask ("needs hub 2", "needs Jonathan 1"; a count of 0 is no ask). 6 Nov: two
#     finished lanes that wrote DONE were named, one after 197 minutes, and the hub had to ask each to rewrite the line as QUEUE EMPTY.
# The first word is capitals joined by hyphens and must end at a character that is not a letter, digit, underscore or hyphen, so HUBRIS,
# DONE-ISH and "Hub: ..." are not taken. LC_ALL=C is set for this function only: [A-Z] means the 26 plain capitals on every machine.
line1_rests() {
  local first=$1 low
  case "$(line1_class "$first")" in empty|blocked|step|waiting|parked) return 0 ;; done) ;; *) return 1 ;; esac
  low=${first,,}
  [[ ! $low =~ needs?\ (the\ )?(hub|jonathan):?\ *[1-9] ]]
}

# line1_working_until <report line 1> <now epoch> <report mtime epoch>: true when line 1 starts with the word WORKING and names a finish time after
# about, until, till, around or ETA ("WORKING 7:00 PM | rendering, done about 7:10 PM") and now is before that time plus LANE_WATCH_FINISH_GRACE_MIN
# (default 15) minutes. Such a lane said when it would be back, so the idle reminder leaves it alone until then (peer-inbox 7 Nov 2026: jingles was
# named at 7:10 and 7:40 PM while it worked to its own stated finish). The time is read on the day the report was written (its mtime), the way
# stamp_ahead_check reads a stamp: the finish time is the one nearest the write, within 12 hours either way (a report written 11:50 PM that says "about
# 12:10 AM" means the next day; one rewritten 12:05 AM that still says "about 11:50 PM" means last night), so a stale line never silences a lane
# today. A first time that follows a finish word counts; a lane's own leading stamp does not; "by"
# is a deadline word (as in stamp_ahead_check) and is not a finish word; a line without WORKING first, or with no finish word, is not touched.
line1_working_until() {
  local first grace=${LANE_WATCH_FINISH_GRACE_MIN:-15} t te LC_ALL=C
  first=$1
  local now=$2 mt=$3
  [[ "$grace" =~ ^[0-9]+$ ]] || grace=15
  [[ "$now" =~ ^[0-9]+$ && "$mt" =~ ^[0-9]+$ ]] || return 1
  [[ $first =~ ^WORKING([^A-Za-z0-9_-]|$) ]] || return 1
  [[ $first =~ (^|[^A-Za-z])(about|until|till|around|ETA)[:\ ]+([0-9]{1,2}:[0-9]{2}\ ?[AaPp][Mm]) ]] || return 1
  t=${BASH_REMATCH[3]}
  te=$(date -d "$(date -d "@$mt" +%F) $t" +%s 2>/dev/null) || return 1
  [ "$te" -ge $(( mt - 43200 )) ] || te=$(( te + 86400 ))
  [ "$te" -le $(( mt + 43200 )) ] || te=$(( te - 86400 ))
  [ "$now" -lt $(( te + grace * 60 )) ]
}

# True while the hub's maintenance marker (~/.claude/state/maintenance-window.json, planned shutdown of WSL) exists and its hard_end has not passed.
# lane.sh refuses to start or resume a lane then; the watcher stops telling idle lanes to "start the next item". A marker past hard_end is ignored.
maintenance_window_on() {
  local f="$HOME/.claude/state/maintenance-window.json"
  [ -e "$f" ] || return 1
  python3 - "$f" <<'PY' 2>/dev/null
import json, sys, datetime
d = json.load(open(sys.argv[1]))
sys.exit(0 if datetime.datetime.now(datetime.timezone.utc) < datetime.datetime.fromisoformat(d["hard_end"]) else 1)
PY
}
idle_remind_check() {
  local l=$1 pane=$2 dl t de now mins limit=${LANE_WATCH_IDLE_REMIND_MIN:-20} mark prev rep first pde pnow pn n maxn=${LANE_WATCH_IDLE_REMIND_MAX:-3}
  [[ "$limit" =~ ^[0-9]+$ ]] || limit=20
  [[ "$maxn" =~ ^[0-9]+$ ]] || maxn=3
  [ "$limit" -gt 0 ] || return 0
  maintenance_window_on && return 0   # the reminder says "start the next item"; nothing new starts while a maintenance window is on
  recycle_locked "$l" && return 0
  printf '%s\n' "$pane" | dialog_waiting && return 0
  command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 0   # still working
  dl=$(printf '%s\n' "$pane" | turn_done_line)
  t=$(printf '%s\n' "$dl" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}( [AP]M)?).*/\1/p')
  [ -n "$t" ] || return 0
  now=$(date +%s)
  de=$(date -d "$t" +%s 2>/dev/null) || return 0
  [ "$de" -le "$now" ] || de=$(( de - 86400 ))
  mins=$(( (now - de) / 60 ))
  [ "$mins" -ge "$limit" ] || return 0
  rep=$(report_of "$l")
  first=$(head -n 1 "$rep" 2>/dev/null)
  line1_rests "$first" && return 0
  line1_working_until "$first" "$now" "$(stat -c %Y "$rep" 2>/dev/null)" && return 0
  mark="$recycle_dir/.idleremind-$l"
  prev=$(cat "$mark" 2>/dev/null)   # "<done epoch> <named epoch> <times sent>"
  read -r pde pnow pn <<<"$prev"
  if [ "${pde:-}" = "$de" ] && [ -n "${pnow:-}" ] && [ $(( now - pnow )) -lt $(( limit * 60 )) ]; then return 0; fi
  [ "${pde:-}" = "$de" ] && [[ "${pn:-}" =~ ^[0-9]+$ ]] && n=$((pn + 1)) || n=1
  mkdir -p "$recycle_dir" 2>/dev/null
  printf '%s %s %s' "$de" "$now" "$n" > "$mark" 2>/dev/null || true
  # The reminder goes to the lane itself, not to the hub (lw-quiet, 4 Dec 2026: 70 idle-remind wakes in 7 days, each a re-read of the hub's whole
  # context for a sentence the lane can be told directly). The hub is woken only when the lane cannot be reached, or once, after LANE_WATCH_IDLE_REMIND_MAX
  # reminders (default 3) in the same idle stretch that the lane has not answered; after that the lane is left alone until it does something.
  if [ "$n" -gt "$maxn" ]; then
    [ "$n" -eq $((maxn + 1)) ] || return 0
    echo "idle: $l has been idle ${mins} min and did not answer $maxn reminders sent to the lane itself; its report line 1 is not QUEUE EMPTY or BLOCKED. Look at its window."
    hit=1; other=1; return 0
  fi
  if "$lane_sh" --send "$l" "Hub: you have been idle ${mins} min and line 1 of your report.md is not QUEUE EMPTY or BLOCKED, so you should have a next item. Start the next item in your queue now, or write QUEUE EMPTY or BLOCKED (who/what) on line 1 with python3 ~/.claude/scripts/report_line.py. Named again every ${limit} min while you stay idle." >/dev/null 2>&1; then
    return 0
  fi
  echo "idle: $l has been idle ${mins} min and its report line 1 is not QUEUE EMPTY or BLOCKED, so it should have a next item; the reminder could not be sent to the lane (lane.sh --send failed). Tell it to start the next item in its queue (or to write QUEUE EMPTY or BLOCKED (who/what) on line 1). Named again every ${limit} min while it stays idle."
  hit=1; other=1
}

# green_pr_check <lane>: a pull request named under "## Hub merges" in the lane's report.md (a line holding `gh pr merge <n> ... -R <owner>/<repo>`)
# whose checks have all passed wakes the hub once with "green: ...", so it merges without waiting to be asked (issue 278). The watcher never merges
# itself: the hub keeps the one place where the client-repo rule is applied. Only Jonathan's own repos get the line: the owner must be
# TortoiseWolfe or TurtleWolfe, and the repo's name must not appear in ~/repos/hub/client-repos.txt (the last folder of each path) or in
# column 2 of client-senders.tsv; if either list cannot be read the check says nothing (a client PR must never be called ready by mistake).
# "Green" means `gh pr checks` lists at least one check, none pending, failing or cancelled, the PR is still open, and merge_gate.py (the
# root-owned copy, else ~/.claude/scripts; LANE_WATCH_MERGE_GATE names another) prints GREEN n/n skips 0, so a half-started CI run never counts. The mark
# .green-<lane>-<owner>-<repo>-<n> in $recycle_dir keeps it to one wake per PR, even across re-armed watchers. gh is asked at most once per
# LANE_WATCH_GREEN_EVERY seconds (default 120) per watcher, and LANE_WATCH_GREEN_EVERY=off turns the check off.
green_last=0
green_own_repo() { # green_own_repo <owner/repo>: 0 only for one of his own repos
  local owner=${1%%/*} name=${1##*/} hub="${HOME}/repos/hub" p x
  case "$owner" in TortoiseWolfe|TurtleWolfe) ;; *) return 1 ;; esac
  [ -f "$hub/client-repos.txt" ] && [ -r "$hub/client-repos.txt" ] && [ -f "$hub/client-senders.tsv" ] && [ -r "$hub/client-senders.tsv" ] || return 1
  while IFS= read -r p; do
    p=${p%%#*}; p=${p//[[:space:]]/}; [ -n "$p" ] || continue
    [ "${p##*/}" = "$name" ] && return 1
  done < "$hub/client-repos.txt"
  while IFS=$'\t' read -r _ x _; do
    x=${x##*/}; [ -n "$x" ] && [ "${x,,}" = "${name,,}" ] && return 1
  done < "$hub/client-senders.tsv"
  return 0
}
green_pr_check() {
  local l=$1 every=${LANE_WATCH_GREEN_EVERY:-120} rep line rest tok pr repo mark out total skipped now gate verdict
  [ "$every" = off ] && return 0
  [[ "$every" =~ ^[0-9]+$ ]] || every=120
  now=$(date +%s)
  [ $(( now - green_last )) -ge "$every" ] || return 0
  rep=$(report_of "$l"); [ -n "$rep" ] && [ -f "$rep" ] || return 0
  while IFS= read -r line; do
    [[ "$line" == *"gh pr merge"* ]] || continue
    pr=""; rest=${line#*gh pr merge}
    for tok in $rest; do tok=${tok//[\`\'\".,;:)(]/}; tok=${tok#\#}; if [[ "$tok" =~ ^[0-9]+$ ]]; then pr=$tok; break; fi; done
    repo=""; [[ "$line" =~ (-R|--repo)[\ =]+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+) ]] && repo=${BASH_REMATCH[2]}
    [ -n "$pr" ] && [ -n "$repo" ] || continue
    green_own_repo "$repo" || continue
    mark="$recycle_dir/.green-$l-${repo//\//-}-$pr"
    [ -e "$mark" ] && continue
    green_last=$now
    # skip this turn when GitHub's hourly requests are low or the release is going out (gh_room.py says 75; anything else goes on)
    python3 "$_lw_dir/gh_room.py" check --quiet >/dev/null 2>&1; [ $? -eq 75 ] && continue
    [ "$(timeout 30 gh pr view "$pr" -R "$repo" --json state -q .state 2>/dev/null)" = OPEN ] || continue
    out=$(timeout 30 gh pr checks "$pr" -R "$repo" 2>/dev/null) || true
    [ -n "$out" ] || continue
    printf '%s\n' "$out" | command grep -qiE '(^|[[:space:]])(pending|fail|cancel)|no checks' && continue
    printf '%s\n' "$out" | command grep -qiE '(^|[[:space:]])pass' || continue
    # gh pr checks lists only the check runs that exist so far: jobs that start after an earlier one are missing, so "2 pass, none pending" can
    # be 2 of 8 (issue 260, 14 Dec). The verdict comes from merge_gate.py, which knows the expected set; only its GREEN line wakes the hub.
    gate=${LANE_WATCH_MERGE_GATE:-/usr/local/lib/afa-merge/merge_gate.py}; [ -f "$gate" ] || gate="$HOME/.claude/scripts/merge_gate.py"
    [ -f "$gate" ] || continue
    verdict=$(timeout 90 python3 "$gate" "$pr" -R "$repo" 2>/dev/null | head -1) || true
    [[ "$verdict" =~ ^GREEN\ ([0-9]+)/([0-9]+)\ skips\ 0 ]] && [ "${BASH_REMATCH[1]}" = "${BASH_REMATCH[2]}" ] || continue
    total=${BASH_REMATCH[2]}; skipped=0
    mkdir -p "$recycle_dir" 2>/dev/null
    : > "$mark" 2>/dev/null || true
    echo "green: $l's pull request $pr in $repo has every check passed ($total checks, $skipped skipped) and is listed under Hub merges in its report; it is one of his own repos, so the standing rule is: gh pr merge $pr -R $repo --squash --delete-branch (the watcher does not merge)."
    hit=1; other=1
  done < <(awk '/^## Hub merges/{f=1; next} /^## /{f=0} f' "$rep")
}

# The recycle decision for one lane, shared by the poll loop and the scheduled pass (--recycle-once). recycle_pass <lane> <pane> [quiet]
# returns 0 when the lane is due: it started `lane.sh --recycle` in the background, or it is recycling too often and the thrash guard held
# it back (named to the hub unless quiet). It returns 1 when the lane is not due, was tried a moment ago, or has a recycle under way.
recycle_pass() {
  local l=$1 pane=$2 quiet=${3:-}
  [ "$(recycle_tried_age "$l")" -ge "$recycle_retry" ] || return 1
  recycle_due "$l" <<<"$pane" || return 1
  recycle_thrash "$l" "$quiet" && return 0   # a lane recycled again and again is named to the hub instead
  date +%s > "$recycle_dir/.recycle-$l.tried"
  # The subshell hands the recycle to init: stopping this watcher's Monitor (the hub does at every re-arm) kills all that descends from it,
  # setsid or not, and on 23 Dec that killed value-stop's recycle half way ("Terminated", no log row, the lane sat 21 minutes).
  ( setsid nohup timeout 1500 "$lane_sh" --recycle "$l" >>"$recycle_dir/recycle.out" 2>&1 </dev/null 3>&- 4<&- & )
  return 0
}

# New "FAILED" and "UPDATE-FAILED" rows in the recycle log since the last look (byte offset in $recycle_log_seen).
# The offset lives in a file ($recycle_dir/.recycle-log-seen), so a FAILED row written while no watcher was armed is still reported by the next
# one. 28 Oct 2026: a watcher started after the row and began at the log's end, and the failure was never named. No file (first run): start at the end.
recycle_log_seen_file="$recycle_dir/.recycle-log-seen"
recycle_log_seen=$(cat "$recycle_log_seen_file" 2>/dev/null || true)
[[ "$recycle_log_seen" =~ ^[0-9]+$ ]] || recycle_log_seen=$(stat -c %s "$recycle_log" 2>/dev/null || echo 0)
# Sets recycle_fail_out and update_fail_out (one "lane: reason" per line); called without a subshell so the offset sticks.
recycle_failures() {
  local size rows; recycle_fail_out=''; update_fail_out=''; heavy_out=''
  size=$(stat -c %s "$recycle_log" 2>/dev/null) || return 0
  [ "$size" -gt "$recycle_log_seen" ] || { recycle_log_seen=$size; printf '%s' "$size" > "$recycle_log_seen_file" 2>/dev/null; return 0; }
  rows=$(tail -c +"$((recycle_log_seen + 1))" "$recycle_log")
  recycle_fail_out=$(printf '%s\n' "$rows" | awk -F'\t' '$3 == "FAILED" {print $2 ": " $4}')
  update_fail_out=$(printf '%s\n' "$rows" | awk -F'\t' '$3 == "UPDATE-FAILED" {print $2 ": " $4}')
  # A START-HEAVY row (lane.sh --recycle): the fresh session already holds a big share of the recycle line at its first message, named at the first recycle, before it loops.
  heavy_out=$(printf '%s\n' "$rows" | awk -F'\t' '$3 == "START-HEAVY" {print $2 ": " $4}')
  recycle_log_seen=$size
  printf '%s' "$size" > "$recycle_log_seen_file" 2>/dev/null
}

# Dead-pane alarm. dead_check <lane> (no subshell: it sets hit and other) names a lane whose window is open but whose pane is not running claude
# (lane.sh --pane says "dead <cmd>"), once per death: the mark file .dead-<lane> holds the command shown and is cleared when the pane runs claude
# again. A headless lane, or a lane.sh that cannot say, is never named.
dead_check() {
  local l=$1 st cmd mark="$recycle_dir/.dead-$1"
  st=$("$lane_sh" --pane "$l" 2>/dev/null)
  case "$st" in
    "dead "*)
      [ -e "$mark" ] && return 0
      cmd=${st#dead }
      printf '%s' "$cmd" > "$mark"
      echo "dead: $l (pane shows ${cmd:-nothing}); restart it fresh from its handoff.md"
      hit=1; other=1
      board_tick --lane "$l" ;;
    claude) rm -f "$mark" ;;
  esac
}

# Spend alarm. spend_check sets spend_out (one "<lane>\t<usd>\t<models>" per lane that has newly passed the limit today). It asks the ledger at
# most every LANE_WATCH_SPEND_SECS (default 300; the stamp is a file, so a re-armed watcher keeps the spacing) and names a lane once a day
# (.spend-alarm-<date> in $recycle_dir lists the lanes already named), so a lane that stays over the limit does not wake the hub again.
# Separately, the hub itself has a limit (HUB_SPEND_LIMIT, default 75).
spend_limit=${LANE_SPEND_LIMIT:-25}
hub_limit=${HUB_SPEND_LIMIT:-75}
spend_every=${LANE_WATCH_SPEND_SECS:-300}
spend_cmd=${LANE_SPEND_CMD:-"python3 $_lw_dir/lane_spend.py"}
spend_check() {
  local now last f out hub_out usd n fam col1 col2 col3
  spend_out=''
  now=$(date +%s); last=$(cat "$recycle_dir/.spend-checked" 2>/dev/null)
  [[ "$last" =~ ^[0-9]+$ ]] && [ $(( now - last )) -lt "$spend_every" ] && return 0
  printf '%s' "$now" > "$recycle_dir/.spend-checked"
  f="$recycle_dir/.spend-alarm-$(date +%F)"
  hub_out=$(timeout 90 $spend_cmd 2>/dev/null) || hub_out=''
  if [ -n "$hub_out" ]; then
    while IFS=$'\t' read -r col1 col2 col3; do
      [ "$col1" = hub ] || continue
      usd=$col2; fam=$col3
      [[ "$usd" =~ ^[0-9]+(\.[0-9]+)?$ ]] || continue
      [ "$(awk -v u="$usd" -v l="$hub_limit" 'BEGIN{print (u >= l)}')" = 1 ] || continue
      grep -qxF -- "hub" "$f" 2>/dev/null && continue
      printf 'hub\n' >> "$f"
      spend_out+="hub"$'\t'"$usd"$'\t'"$fam"$'\n'
    done <<<"$hub_out"
  fi
  out=$(timeout 90 $spend_cmd --over "$spend_limit" 2>/dev/null) || out=''
  if [ -n "$out" ]; then
    while IFS=$'\t' read -r col1 col2 col3; do
      usd=$col1; n=$col2; fam=$col3
      [[ "$usd" =~ ^[0-9]+(\.[0-9]+)?$ ]] || continue
      [ -n "$n" ] || continue
      [ "$(awk -v u="$usd" -v l="$spend_limit" 'BEGIN{print (u >= l)}')" = 1 ] || continue
      grep -qxF -- "$n" "$f" 2>/dev/null && continue
      printf '%s\n' "$n" >> "$f"
      spend_out+="$n"$'\t'"$usd"$'\t'"$fam"$'\n'
    done <<<"$out"
  fi
  find "$recycle_dir" -maxdepth 1 -name '.spend-alarm-*' -mtime +3 -delete 2>/dev/null
  return 0
}

# High-tier alarm. high_check <lane> (no subshell: it sets hit and other) names a live lane that is on opus or fable with no logged reason,
# once per lane per day (.high-alarm-<date> in $recycle_dir lists the lanes already named), with today's spend from the ledger.
high_check() {
  local l=$1 model reason f usd
  IFS=$'\t' read -r model reason <<<"$("$lane_sh" --tier "$l" 2>/dev/null)"
  case "${model,,}" in *opus*|*fable*) ;; *) return 0 ;; esac
  [ "${reason:--}" = - ] || return 0
  f="$recycle_dir/.high-alarm-$(date +%F)"
  grep -qxF -- "$l" "$f" 2>/dev/null && return 0
  printf '%s\n' "$l" >> "$f"
  usd=$(timeout 90 $spend_cmd 2>/dev/null | awk -F'\t' -v n="$l" '$2==n{print $1; exit}')
  [[ "$usd" =~ ^[0-9]+(\.[0-9]+)?$ ]] || usd=0
  echo "tier: lane $l is on $model with no logged --allow-high-tier reason, \$$usd API-equivalent today. Set it to sonnet: lane.sh --model $l sonnet (a recycle does this too), or give the reason: lane.sh --allow-high-tier \"<reason>\" --model $l $model. Named once today."
  find "$recycle_dir" -maxdepth 1 -name '.high-alarm-*' -mtime +3 -delete 2>/dev/null
  hit=1; other=1
}

# hub_transcript <projects dir>: prints the hub's own transcript path (nothing if there is none). A lane started in the same folder
# writes its transcript there too, so the newest file can be a lane's. Order: AFA_HUB_SESSION_ID (an override for tests and for a
# watcher started some other way) when <dir>/<id>.jsonl is a file; else CLAUDE_CODE_SESSION_ID (the hub's shell has it and the watcher
# inherits it) the same way; else the newest .jsonl, as before (a watcher started by a scheduled task has no id). An id is used only
# when it matches ^[A-Za-z0-9-]+$, because it becomes part of a path. Limit: after the hub clears its context it has a new id, and a
# watcher armed before the clear still holds the old one until it is re-armed; the old transcript no longer grows, so a hub that
# passes its hand-off line after the clear is missed until the watcher is re-armed (it is re-armed after every wake). One stale
# wake is possible in that time: if the old transcript ends in a question nobody answered, the unanswered check can name it once,
# and if the old transcript was already past the hand-off line with no stamp yet, the hand-off wake can fire once. Each is named
# once only (by the message's uuid, by the session id). The newest-file rule this replaces could read a lane's transcript on any poll.
hub_transcript() {
  local dir=$1 id f m newest="" newest_mtime=0
  for id in "${AFA_HUB_SESSION_ID:-}" "${CLAUDE_CODE_SESSION_ID:-}"; do
    [ -n "$id" ] || continue
    [[ "$id" =~ ^[A-Za-z0-9-]+$ ]] || continue
    if [ -f "$dir/$id.jsonl" ]; then printf '%s\n' "$dir/$id.jsonl"; return 0; fi
  done
  for f in "$dir"/*.jsonl; do
    [ -f "$f" ] || continue
    m=$(stat -c %Y "$f" 2>/dev/null) || continue
    if (( m > newest_mtime )); then newest_mtime=$m; newest=$f; fi
  done
  [ -n "$newest" ] && printf '%s\n' "$newest"
  return 0
}

# Hub context hand-off wake. The hub's transcripts are in ~/.claude/projects/<repo-with-dashes>/*.jsonl.
# Derive the folder from $HOME/repos the way Claude Code does (slashes to dashes). Wake once per session id
# using a stamp file $HOME/.claude/state/hub-handoff-woke.<session-id>. Reads AFA_HANDOFF_K (default 150, at the first natural break and never mid-task; Jonathan raised it from 330K on 11 Nov; auto-compact is at 367K).
# Calls context-warn.py --size <transcript> to get the token count.
hub_handoff_check() {
  local repos_path="${HOME}/repos"
  local project_folder="${repos_path//\//-}"
  # The leading dash stays: /home/x/repos becomes -home-x-repos. AFA_HUB_PROJECTS_DIR overrides (tests).
  local projects_dir="${AFA_HUB_PROJECTS_DIR:-${HOME}/.claude/projects/${project_folder}}"
  [ -d "$projects_dir" ] || return 0
  local newest
  newest=$(hub_transcript "$projects_dir")
  [ -n "$newest" ] || return 0
  local session_id="${newest##*/}"
  session_id="${session_id%.jsonl}"
  local stamp_file="${HOME}/.claude/state/hub-handoff-woke.${session_id}"
  [ -f "$stamp_file" ] && return 0
  local size
  size=$(python3 -I "${HOME}/.claude/hooks/context-warn.py" --size "$newest" 2>/dev/null)
  [[ "$size" =~ ^[0-9]+$ ]] || return 0
  local handoff_k=${AFA_HANDOFF_K:-150}
  [[ "$handoff_k" =~ ^[0-9]+$ ]] && (( handoff_k > 0 )) || handoff_k=150
  if (( size >= handoff_k * 1000 )); then
    local tokens_k=$(( (size + 500) / 1000 ))
    mkdir -p "$(dirname "$stamp_file")" 2>/dev/null
    printf '%s\n' "$(date +%s)" > "$stamp_file"
    echo "hub context: ${tokens_k}K, past the ${handoff_k}K hand-off line. Write the hand-off, run /session-prime, ask for a fresh terminal."
    wake_exit
  fi
}

# Unanswered-question wake. The hub asked the owner something in the terminal and 15 minutes (LANE_WATCH_UNANSWERED_MIN; 0 or "off" turns
# it off) later he has not answered: the question goes to his phone assistant as one board note (an issue on TortoiseWolfe/workspace). Reads only the last 200 lines of
# the hub's own transcript (hub_transcript, same folder as hub_handoff_check). Fires when the last assistant text comes after the last typed user
# message (not a tool_result, not isMeta, not a "<" wrapper), its final paragraph outside fenced code holds a "?" or "your call" /
# "which do you want" / "do you want" / "should I", and it is old enough. A question card (AskUserQuestion) with no tool_result yet
# counts too, timed from the card. Named once per assistant uuid (.unanswered-<uuid> in $recycle_dir).
# Sets hit and other (call it inside the poll loop, after they are reset).
unanswered_check() {
  local min=${LANE_WATCH_UNANSWERED_MIN:-15}
  [ "$min" = off ] && return 0
  [[ "$min" =~ ^[0-9]+$ ]] && (( min > 0 )) || return 0
  local projects_dir="${AFA_HUB_PROJECTS_DIR:-${HOME}/.claude/projects/$(printf '%s' "${HOME}/repos" | tr / -)}"
  [ -d "$projects_dir" ] || return 0
  local newest
  newest=$(hub_transcript "$projects_dir")
  [ -n "$newest" ] || return 0
  local res uuid clock age
  res=$(tail -n 200 "$newest" 2>/dev/null | python3 -I -c '
import sys, json, re, datetime
user_i = asst_i = -1
asst = None
card = None  # (entry, tool_use id) of a question card still waiting for its answer
for i, line in enumerate(sys.stdin):
    try:
        e = json.loads(line)
    except Exception:
        continue
    if not isinstance(e, dict) or e.get("isSidechain"):
        continue
    msg = e.get("message")
    c = msg.get("content") if isinstance(msg, dict) else None
    if e.get("type") == "user" and card and isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == card[1] for b in c):
            card = None
    if e.get("type") == "assistant" and isinstance(c, list):
        for b in c:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                card = (e, b.get("id"))
    if e.get("type") == "user" and not e.get("isMeta"):
        texts = []
        if isinstance(c, str):
            texts = [c]
        elif isinstance(c, list):
            texts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
        texts = [t for t in texts if isinstance(t, str) and t.strip() and not t.lstrip().startswith("<")]
        if texts:
            user_i = i
    elif e.get("type") == "assistant" and isinstance(c, list):
        texts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) and b.get("text").strip()]
        if texts:
            asst_i, asst = i, (e, "\n".join(texts))
def stamp(e):
    try:
        t = datetime.datetime.fromisoformat(str(e.get("timestamp")).replace("Z", "+00:00"))
    except Exception:
        sys.exit(0)
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    age = int((datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() // 60)
    uuid = re.sub(r"[^A-Za-z0-9_-]", "", str(e.get("uuid", "")))
    if not uuid:
        sys.exit(0)
    lt = t.astimezone()
    clock = "%d:%02d %s" % (lt.hour % 12 or 12, lt.minute, "AM" if lt.hour < 12 else "PM")
    print("%s\t%d\t%s" % (uuid, age, clock))
    sys.exit(0)
if card is not None:
    stamp(card[0])  # an open question card counts whatever text came before it
if asst is None or asst_i < user_i:
    sys.exit(0)
e, text = asst
blocks, cur, fenced = [], [], False
for ln in text.splitlines():
    if ln.lstrip().startswith("```"):
        fenced = not fenced
        continue
    if fenced:
        continue
    if ln.strip():
        cur.append(ln)
    elif cur:
        blocks.append(cur); cur = []
if cur:
    blocks.append(cur)
if not blocks:
    sys.exit(0)
last = "\n".join(blocks[-1]).lower()
if not ("?" in last or any(p in last for p in ("your call", "which do you want", "do you want", "should i"))):
    sys.exit(0)
stamp(e)
' 2>/dev/null) || return 0
  [ -n "$res" ] || return 0
  IFS=$'\t' read -r uuid age clock <<<"$res"
  [[ "$age" =~ ^[0-9]+$ ]] && [ -n "$uuid" ] || return 0
  (( age >= min )) || return 0
  [ -e "$recycle_dir/.unanswered-$uuid" ] && return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  : > "$recycle_dir/.unanswered-$uuid"
  find "$recycle_dir" -maxdepth 1 -name '.unanswered-*' -mtime +3 -delete 2>/dev/null
  echo "unanswered: your question to the owner at $clock has had no reply for $age min; send it to Hatch as one board note, an [NX-01>HATCH] issue on TortoiseWolfe/workspace with the Board note form, never a Gmail draft (one question, its link, what yes and no do), then carry on with work that does not need the answer."
  hit=1; other=1
}

# The WSL-to-Windows bridge alert (wsl_bridge_watchdog.py writes it when a heal did not bring the big free memory blocks back or the
# 10 s cmd.exe probe still fails). Prints its text once per change of the file, nothing otherwise. 19 Oct: the bridge went quiet twice
# (5:21 PM and 8:15 PM) with nothing to tell the hub.
bridge_state="${WSL_BRIDGE_STATE:-$HOME/.claude/state/wsl-bridge}"
bridge_alert() {
  local m
  m=$(stat -c %Y "$bridge_state/alert" 2>/dev/null) || return 0
  [ "$m" = "$(cat "$bridge_state/alert.seen" 2>/dev/null)" ] && return 0
  printf '%s' "$m" > "$bridge_state/alert.seen"
  cat "$bridge_state/alert"
}

# The stamp the hub was last shown for a lane's report (see the header). seen_stamp_read <lane> prints it when the file is fresh, else nothing.
seen_max_secs=${LANE_WATCH_SEEN_MAX_SECS:-1800}
seen_stamp_read() {
  local f="$recycle_dir/.reportseen-$1" m
  m=$(stat -c %Y "$f" 2>/dev/null) || return 0
  # Under a hand-off hold no age limit: what was shown before the hold is the baseline, however long the hub was away.
  [ -e "$recycle_dir/.hub-hold" ] || [ $(( $(date +%s) - m )) -le "$seen_max_secs" ] || return 0
  cat "$f" 2>/dev/null
}
seen_stamp_write() { mkdir -p "$recycle_dir" 2>/dev/null; printf '%s' "$2" > "$recycle_dir/.reportseen-$1" 2>/dev/null || true; }
# report_quiet <report line 1>: 0 when line 1 is a plain WORKING line, progress that needs nothing from the hub. Every other first word still wakes
# the hub (DONE, QUEUE EMPTY, BLOCKED, STEP-FOR-JONATHAN, QUESTION, and the lane-made words such as READY, MERGED, FAILED, NEED-HUB, which a lane
# writes when something waits on the hub or Jonathan). A WORKING line that itself names STEP-FOR-JONATHAN, BLOCKED, QUESTION or NEED-HUB is not quiet.
# Efficiency plan step 3, 4 Dec 2026: 494 of 1,000 wakes in 7 days were "report:" and most were a lane rewriting WORKING.
report_quiet() {
  local first=$1 LC_ALL=C
  [[ $first =~ ^WORKING([^A-Za-z0-9_-]|$) ]] || return 1
  [[ ! $first =~ (^|[^A-Za-z0-9_-])(STEP-FOR-JONATHAN|BLOCKED|QUESTION|NEEDS?-HUB)([^A-Za-z0-9_-]|$) ]]
}
# report_key <report.md>: line 1, then every line the hub would act on (see the header).
report_key() {
  awk 'NR == 1 {print; next}
       /^## / {act = ($0 ~ /^## (Hub merges|Needs Jonathan|Proof)/); next}
       (act && NF) || /BLOCKED|STEP-FOR-JONATHAN|QUESTION|NEEDS?-HUB|NEEDS HUB|\?[])*"`]*([[:space:]]|$)/ {print}' "$1" 2>/dev/null |
    sed -E 's/[[:space:]]+/ /g; s/ $//'
}
# report_news <report.md> <lane>: 0 when the report says something the hub has not been shown.
report_news() {
  local k="$recycle_dir/.reportkey-$2" new
  [ -f "$k" ] || return 0
  new=$(printf '%s\n' "$1"; report_key "$1")
  [ "$(head -n 2 <<<"$new")" = "$(head -n 2 "$k")" ] || return 0
  printf '%s\n' "$new" | command grep -vxFf "$k" | command grep -q . && return 0
  return 1
}
report_key_save() { # report_key_save <report.md> <lane>
  [ -f "$1" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null
  { printf '%s\n' "$1"; report_key "$1"; } > "$recycle_dir/.reportkey-$2" 2>/dev/null || true
}
# The hand-off hold. hub_session_id: the hub session this watcher belongs to, or nothing.
hub_state="${AFA_STATE_DIR:-$HOME/.claude/state}"
hub_session_id() {
  local id
  for id in "${AFA_HUB_SESSION_ID:-}" "${CLAUDE_CODE_SESSION_ID:-}"; do
    if [[ "$id" =~ ^[A-Za-z0-9-]+$ ]]; then printf '%s\n' "$id"; return 0; fi
  done
  return 0
}
hub_gated() {
  local id; id=$(hub_session_id)
  [ -n "$id" ] || return 1
  [ -e "$hub_state/hub-gate.$id" ] || [ -e "$hub_state/hub-handed-off.$id" ]
}
# emergency_check <hold start>: prints one "emergency: ..." line for each emergency not yet named. Returns 0 when it printed.
emergency_check() {
  local since=$1 f m line key found=1 seen_file="$recycle_dir/.emergency-seen" inbox="${HUB_INBOX:-$HOME/.claude/state/hub-inbox.md}"
  for f in "$HOME"/.claude/state/lanes/[0-9]*/report.md; do
    m=$(stat -c %Y "$f" 2>/dev/null) || continue
    (( m >= since )) || continue
    line=$(head -n 1 "$f" 2>/dev/null | tr -d '\000-\037\177')
    [[ "$line" =~ (^|[^A-Za-z])(EMERGENCY|OUTAGE|SECURITY|RELEASE\ AT\ RISK)([^A-Za-z.]|\.([^A-Za-z]|$)|$) ]] || continue
    key=$(printf '%s %s' "$f" "$line" | cksum)
    command grep -qxF "$key" "$seen_file" 2>/dev/null && continue
    printf '%s\n' "$key" >> "$seen_file"
    printf 'emergency: %s\n  line 1: %s\n' "$f" "${line:0:300}"; found=0
  done
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    key=$(printf '%s' "$line" | cksum)
    command grep -qxF "$key" "$seen_file" 2>/dev/null && continue
    printf '%s\n' "$key" >> "$seen_file"
    echo "emergency: a new client alert line is in hub-inbox.md; read it in hub-digest.md"; found=0
  done < <(command grep -E '^- \[ \] [^|]*\| Client alert:' "$inbox" 2>/dev/null)
  return $found
}
# routine_report <report.md>: 0 when line 1 starts HOURLY or STATUS (status for the record, not a request for the hub).
routine_report() {
  case "$(head -n 1 "$1" 2>/dev/null)" in HOURLY*|STATUS*) return 0 ;; esac
  return 1
}

# Dead-watcher alarm. A hub watcher is a bash running lane_watch.sh that is not --recycle-once (the same match as hooks/lane-watch-guard.py).
# A watcher writes its pid and process start time to $recycle_dir/.lane_watch.pid when it starts, before it watches anything. That file lives
# in the machine's state folder, not a Claude Code session folder, so it survives /clear. It is found with kill -0 and a start-time check,
# never by reading a process command line (a lane's command line can carry a prompt).
# LANE_WATCH_PROCLIST, when set, stands in for a `pgrep -af lane_watch.sh` listing (tests). LANE_WATCH_LISTING_FAIL=1 stands in for a pgrep
# that could not list processes (tests). watcher_running returns 0 when a watcher runs, 1 when none does, and 2 when the answer is unknown.
process_start_time() { # process_start_time <pid>: field 22 of /proc/<pid>/stat, the clock ticks at which the process started
  local rest
  [ -r "/proc/$1/stat" ] || return 1
  rest=$(<"/proc/$1/stat") || return 1
  # comm (field 2) is in parentheses and may contain spaces, so read the fields after the last ") ".
  rest=${rest##*') '}
  set -- $rest
  [ "$#" -ge 20 ] && printf '%s' "${20}"
}
watcher_running() {
  local pid_file="$recycle_dir/.lane_watch.pid" pid start now out rc recycled
  if [ -f "$pid_file" ]; then
    read -r pid start < "$pid_file" 2>/dev/null || { pid=; start=; }
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      now=$(process_start_time "$pid") || now=
      # An older pid file has no start time; accept the live pid. A recycled pid does not match the stored start time.
      if [ -z "$start" ] || [ -z "$now" ] || [ "$start" = "$now" ]; then return 0; fi
    fi
  fi
  [ "${LANE_WATCH_LISTING_FAIL:-0}" = 1 ] && return 2
  if [ -n "${LANE_WATCH_PROCLIST+x}" ]; then
    out=$LANE_WATCH_PROCLIST
    printf '%s\n' "$out" | sed -E 's/^[0-9]+ //' | command grep -E '^(/usr/bin/|/bin/)?bash [^ ]*/\.claude/scripts/lane_watch\.sh( |$)' | command grep -v -- '--recycle-once' | command grep -q .
    return
  fi
  # Plain pgrep prints pids only, so no command line is read or printed. A watcher and the 15-minute --recycle-once pass share the
  # first pattern; the second call names the pass, so it is never mistaken for a watcher.
  out=$(pgrep -f '^(/usr/bin/|/bin/)?bash [^ ]*/\.claude/scripts/lane_watch\.sh( |$)' 2>/dev/null)
  rc=$?
  [ "$rc" -le 1 ] || return 2
  [ "$rc" -eq 1 ] && return 1
  recycled=$(pgrep -f '^(/usr/bin/|/bin/)?bash [^ ]*/\.claude/scripts/lane_watch\.sh --recycle-once( |$)' 2>/dev/null) || recycled=
  for pid in $out; do
    case " $recycled " in *" $pid "*) continue ;; esac
    return 0
  done
  return 1
}
# hub_watcher_check <open lane count>: called by the scheduled pass. With no lane open, or a watcher running, it clears its marks. With lanes open
# and no watcher for LANE_WATCH_DEAD_SECS (default 600, so two passes 15 minutes apart, not the gap while the hub re-arms), it writes ONE "Hub:" line
# in the hub inbox and sends ONE desktop ping per gap. 30 Oct 7:30 PM: Claude Code's memory reaper killed the tower's watcher and nothing woke the
# hub for 12 hours while a pull request sat ready to merge.
hub_watcher_check() {
  local n=$1 first mark="$recycle_dir/.no-watcher" named="$recycle_dir/.no-watcher-named" now age mins rc
  if [ "${n:-0}" -le 0 ]; then rm -f "$mark" "$named"; return 0; fi
  watcher_running; rc=$?
  if [ "$rc" -eq 0 ]; then rm -f "$mark" "$named"; return 0; fi
  # A listing that failed is not a sighting of "no watcher": leave the marks alone so a normal re-arm gap is never named.
  [ "$rc" -eq 2 ] && return 0
  now=$(date +%s)
  if [ ! -e "$mark" ]; then printf '%s' "$now" > "$mark"; return 0; fi
  first=$(cat "$mark" 2>/dev/null); [[ "$first" =~ ^[0-9]+$ ]] || { printf '%s' "$now" > "$mark"; return 0; }
  age=$(( now - first ))
  [ "$age" -ge "${LANE_WATCH_DEAD_SECS:-600}" ] || return 0
  [ ! -e "$named" ] || return 0
  : > "$named"
  mins=$(( age / 60 ))
  "${LANE_WATCH_RECORD:-$_lw_dir/muse_poll_record.sh}" inbox "Hub: no lane_watch.sh watcher has been running for ${mins} min while ${n} lane(s) are open, so a report, a stuck dialog or a dead lane will not wake the hub. Arm one (lane_watch.sh, in the background). Named once per gap." >/dev/null 2>&1 || true
  timeout 30 python3 "${LANE_WATCH_TRAY:-$_lw_dir/openclaw_tray.py}" notify "Hub watcher is not running" "${n} lane(s) open, no watcher for ${mins} min" >/dev/null 2>&1 || true
}
# A client line open in the hub's inbox: the heartbeat is not stretched while one is.
client_line_open() {
  command grep -qE '^- \[ \] [^|]*\| Client (mail|alert|talk):' "${HUB_INBOX:-$HOME/.claude/state/hub-inbox.md}" 2>/dev/null
}

# When sourced (by the test script), stop here with the functions defined.
# "report stale: ..." when lane.sh --status says the lane's report.md is not its last word (input arrived after it, or a background job is
# still running), else nothing. 19 Oct: a lane was closed on "report:yes idle" while it was mid-work.
# The awk reads every line to the end and never exits early: an early exit closes the pipe while lane.sh is still writing, lane.sh dies of SIGPIPE
# (status 141), and a caller that runs under "set -o pipefail" (the test suite does) takes the whole assignment as failed and stops without a word.
stale_note() {
  "$lane_sh" --status --full 2>/dev/null | awk -v n="$1" '
    $1 == n && $2 == "report:stale" {f = 1; next}
    f && /report stale:/ {sub(/^[[:space:]]+/, ""); print; f = 0; next}
    f && !/^[[:space:]]/ {f = 0}'
}
[[ "${BASH_SOURCE[0]}" != "$0" ]] && return 0

max=45; check=''; recycle_once=0; follow=0
turn_grace=${LANE_WATCH_TURN_GRACE:-300}
idle_max=${LANE_WATCH_IDLE_MAX_MIN:-120}
while [ $# -gt 0 ]; do
  case "$1" in
    --recycle-once) recycle_once=1; shift ;;
    --wake-counts) wake_counts "${2-}"; exit 0 ;;
    --max-min) max=${2-}; shift 2 2>/dev/null || shift $# ;;
    --follow) follow=1; shift ;;
    --check)
      # --check runs its text with bash -c. Once the wall lock is installed this script runs outside the sandbox (install_wall_lock.py), so --check would be a way to run
      # anything there: it is refused while the lock's folder exists. Run the check itself in a sandboxed command instead.
      if [ -d /usr/local/lib/afa-wall ]; then echo "lane_watch.sh: --check is refused under the wall lock (it runs its text outside the sandbox); run the check as its own command" >&2; exit 1; fi
      check=$2; shift 2 ;;
    *) break ;;
  esac
done
# 0 stays allowed: it is the one short pass the tests (and a quick look) start with.
[[ "$max" =~ ^[0-9]+$ ]] || { echo "lane_watch: --max-min needs a whole number of minutes, got: $max" >&2; exit 2; }
max=$((10#$max))   # a leading zero ("08") is decimal, not octal
lanes=("$@")
auto=0; [ ${#lanes[@]} -eq 0 ] && auto=1
start_ts=$(date +%s)
declare -A seen seen_turn recycling
# lane_dir_of <lane>: the lane's hand-off folder, newest report first. lane.sh names it <YYYY-MM-DD>-<lane> (hand=...$(date +%F)-$name),
# so only that exact form matches: a lane "mail" must not read the folder of a lane "other-mail".
lane_dir_of() {
  local f
  f=$(ls -t "$HOME"/.claude/state/lanes/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-"$1"/report.md 2>/dev/null | head -1)
  [ -n "$f" ] && dirname "$f"
  return 0
}
report_of() { local d; d=$(lane_dir_of "$1"); [ -n "$d" ] && echo "$d/report.md"; return 0; }
stamp() { local f; f=$(report_of "$1"); [ -n "$f" ] && stat -c %Y "$f" || echo none; }
watch_lane() { # watch_lane <name> [fresh]: remember its report stamp and last finished turn; fresh = a lane that began after the watcher
  local l=$1 f shown
  seen[$l]=$(stamp "$l")
  shown=$(seen_stamp_read "$l")   # what the hub was last shown, when that was minutes ago: a report since then is still news
  [ -z "$shown" ] || seen[$l]=$shown
  # No report on disk now: whatever is written next is news, even the words a report that is gone once said.
  [ "$(stamp "$l")" != none ] || rm -f "$recycle_dir/.reportkey-$l"
  # No stamp and a report written since a hand-off hold began: the hub was never shown it, so it is still news (a lane that began in the hold).
  if [ -z "$shown" ] && f=$(hold_since) && [ -n "$f" ] && [[ "${seen[$l]}" =~ ^[0-9]+$ ]] && [ "${seen[$l]}" -ge "$f" ]; then seen[$l]=none; fi
  if [ "${2:-}" = fresh ] && f=$(report_of "$l") && [ -n "$f" ] && [ "$(stat -c %Y "$f")" -ge "$start_ts" ]; then
    seen[$l]=none   # its report was written before the first poll saw the lane: still news
  fi
  seen_turn[$l]=$(tmux capture-pane -p -t "lanes:$l" 2>/dev/null | turn_done_line)
  # The baseline for "saved again with nothing new": what is there now, unless a report is already waiting to be named.
  if [ ! -f "$recycle_dir/.reportkey-$l" ] && [ "${seen[$l]}" = "$(stamp "$l")" ]; then report_key_save "$(report_of "$l")" "$l"; fi
}
# hold_since: when the running hand-off hold began (the hold file, else this session's gate or hand-off marker), or nothing.
hold_since() {
  local t id f m
  t=$(sed -n 's/^since=//p' "$recycle_dir/.hub-hold" 2>/dev/null | head -n 1)
  if ! [[ "$t" =~ ^[0-9]+$ ]]; then
    t=; id=$(hub_session_id)
    if [ -n "$id" ]; then
      for f in "$hub_state/hub-gate.$id" "$hub_state/hub-handed-off.$id"; do
        m=$(stat -c %Y "$f" 2>/dev/null) || continue
        if [ -z "$t" ] || (( m < t )); then t=$m; fi
      done
    fi
  fi
  printf '%s' "$t"
}
# The live lanes now: rows of lane.sh --status that start in column one and are not "dead", and that have a tmux window.
live_lanes() {
  local wins; wins=$(tmux list-windows -t lanes -F '#{window_name}' 2>/dev/null) || return 0
  "$lane_sh" --status --full 2>/dev/null | awk '!/^[[:space:]]/ && NF >= 2 && $2 !~ /^dead/ {print $1}' |
    while read -r n; do printf '%s\n' "$wins" | grep -qx "$n" && echo "$n"; done
}
refresh_watched() { # no names given: add the lanes that started since the last poll
  [ "$auto" = 1 ] || return 0
  local n known w
  while read -r n; do
    [ -n "$n" ] || continue
    known=0; for w in "${lanes[@]}"; do [ "$w" = "$n" ] && { known=1; break; }; done
    [ "$known" = 1 ] || { lanes+=("$n"); watch_lane "$n" fresh; }
  done < <(live_lanes)
}
# --recycle-once: the scheduled pass (openclaw_status_refresh.sh runs it from the 15-minute Windows task). One look at every live lane, the same
# recycle decision as the poll loop (its own line, no dialog, no recycle under way, the retry spacing, the thrash guard), then exit. It wakes
# nobody and prints nothing: a recycle that fails is a FAILED row in recycle.log for whichever watcher is armed. It exists because the hub
# arms a watcher only while a session is open: 26 Oct, between two hub sessions nothing was armed and scout-run-2 went 128K to 163K and
# compacted on its own.
if [ "$recycle_once" = 1 ]; then
  open_n=0
  while read -r l; do
    [ -n "$l" ] || continue
    open_n=$(( open_n + 1 ))
    pane=$(tmux capture-pane -p -t "lanes:$l" 2>/dev/null)
    recycle_pass "$l" "$pane" quiet || true
    memhold_check "$l" "$pane" || true
  done < <(live_lanes)
  hub_watcher_check "$open_n"
  exit 0
fi

# One watcher at a time (issue 543). 20 Dec 2026: a process that was not the hub started lane_watch.sh seconds after the hub stopped a stray copy, and
# two watchers wake the hub twice for every report. The place is the pid file (.lane_watch.pid in the state folder, the file the dead-watcher alarm and the
# stop hook read): a starting watcher reads it and takes it inside one short flock on .lane_watch.lock, so two that start together cannot both pass. The lock is held only
# for the check and the write, never while watching, so a child the watcher leaves behind cannot keep it. A pid that is alive with the start time the file names
# is a running watcher (the same test as watcher_running, never a command line); a dead pid or a recycled one is not, and its file is taken over. A second copy
# prints ONE line and exits 3. Only a real watcher takes the place: --recycle-once exited above, --wake-counts and a sourcing test never get here.
# No flock program, or a state folder that cannot be written: the check still runs and the watcher starts (it never fails closed on its own bookkeeping).
claim_watcher_place() { # prints the pid of a running watcher and returns 3, or writes this one's pid and start time and returns 0
  local pf="$recycle_dir/.lane_watch.pid" pid start now have_flock=0
  command -v flock >/dev/null 2>&1 && have_flock=1
  (
    [ "$have_flock" = 1 ] && { flock -w 5 8 || true; }
    if [ -f "$pf" ]; then
      read -r pid start < "$pf" 2>/dev/null || { pid=; start=; }
      if [[ "$pid" =~ ^[0-9]+$ ]] && [ "$pid" != "$$" ] && kill -0 "$pid" 2>/dev/null; then
        now=$(process_start_time "$pid") || now=
        if [ -z "$start" ] || [ -z "$now" ] || [ "$start" = "$now" ]; then printf '%s' "$pid"; exit 3; fi
      fi
    fi
    printf '%s %s\n' "$$" "$(process_start_time $$)" > "$pf" 2>/dev/null || true
    exit 0
  ) 8>"$recycle_dir/.lane_watch.lock" 2>/dev/null
}
mkdir -p "$recycle_dir" 2>/dev/null || true
claim_rc=0
other_watcher=$(claim_watcher_place) || claim_rc=$?
if [ "$claim_rc" = 3 ]; then
  echo "lane_watch.sh: not started, a watcher is already running (pid $other_watcher); two would wake the hub twice. Leave it be, or stop that pid first."
  exit 3
fi
# The lock file could not be opened (unwritable state folder): claim_watcher_place did not run, so write the pid file the old way.
[ "$claim_rc" = 0 ] || printf '%s %s\n' "$$" "$(process_start_time $$)" > "$recycle_dir/.lane_watch.pid" 2>/dev/null || true

# From here the watcher can wake the hub: hold its output in a file and let wake_exit print it behind a WAKE-REASON line (no trap: a watcher killed by a timeout stays as quiet as before).
# Descriptor 3 keeps the real stdout; the background children below close it, so none holds the caller's pipe open.
# The held copy is an unlinked temp file (nothing is left behind when a timeout kills the watcher): descriptor 1 writes it, 4 reads it back.
if wb=$(mktemp "${TMPDIR:-/tmp}/lane-watch-wake.XXXXXX" 2>/dev/null) && exec 4<"$wb"; then
  exec 3>&1 >"$wb"; rm -f "$wb"; wake_buf=1
fi

# A real watcher announces itself before it watches: the pid file is how a later pass (or the Stop hook) finds it without reading a
# command line and without knowing which Claude Code session started it. Starting also ends any gap a previous pass marked, so a watcher
# that ran between two 15-minute passes is never named as missing. A stale file is harmless because watcher_running checks the start time.
rm -f "$recycle_dir/.no-watcher" "$recycle_dir/.no-watcher-named" 2>/dev/null || true
# The watcher's own log (issue 510): one row when a watcher starts and one when it ends because its hub session handed off, so "why was no watcher
# running" is answered from this file and not rebuilt from the wake log and the hand-off files. Never fails the watcher.
watcher_log_file="${LANE_WATCH_LOG:-$recycle_dir/watcher.log}"
watcher_log() { printf '%s\t%s\t%s\n' "$(date -Is)" "$1" "$2" >> "$watcher_log_file" 2>/dev/null || true; }
watcher_log armed "pid $$"
# A hub that has run /handoff touches hub-handed-off.<session id> and answers no more wakes. A watcher that is still running after that spends events
# nobody reads: it marks notes as seen and names a deadline once (19 Dec 4:59 PM and 20 Dec 8:20 AM: the watcher outlived the hand-off by 13 and 21
# minutes). A marker newer than this watcher's start means its session has handed off: end quietly, before any check runs, so every event is still
# unreported for the next session's watcher. An older marker belongs to an earlier session and is ignored.
hub_handed_off_since_start() {
  local f m
  for f in "${AFA_STATE_DIR:-$HOME/.claude/state}"/hub-handed-off.*; do
    [ -e "$f" ] || continue
    m=$(stat -c %Y "$f" 2>/dev/null) || continue
    [ "$m" -gt "$start_ts" ] && return 0
  done
  return 1
}
if [ "$auto" = 1 ]; then
  lanes=()
  while read -r n; do [ -n "$n" ] && { lanes+=("$n"); watch_lane "$n"; }; done < <(live_lanes)
else
  for l in "${lanes[@]}"; do watch_lane "$l"; done
fi
hold_file="$recycle_dir/.hub-hold"
hold_start=0
pickup=0
# Jonathan asking the hub from OpenClaw: openclaw_pickup.py --act touches this file when it files a "Jonathan via OpenClaw:" line
# in hub-inbox.md. It holds only a time and an id, never the message.
ask_wake="$HOME/.claude/state/openclaw-ask.wake"
ask_stamp() { stat -c %Y "$ask_wake" 2>/dev/null || echo none; }
ask_seen=$(ask_stamp)
talk_wake="$HOME/.claude/state/client-tag.wake"
talk_stamp() { stat -c %Y "$talk_wake" 2>/dev/null || echo none; }
talk_seen=$(talk_stamp)
# A session that picks up after a hold starts from what the held one had seen, so an ask or a client tag that landed meanwhile is named.
if [ -e "$hold_file" ] && ! hub_gated; then
  while IFS='=' read -r k v; do case "$k" in ask) ask_seen=$v ;; talk) talk_seen=$v ;; esac; done < "$hold_file"
  pickup=1   # the file stays until a whole pass has named what waited: another check may end this watcher first, and the next one needs it
fi
# A note landing in this machine's own inbox file: peer-inbox.md on any machine but NX-01 (the tower's poller queues the other machine's and
# Hatch's notes there), hub-inbox.md on NX-01. 1 Nov: twelve tower notes sat unseen from 7:45 AM to 3 PM because nothing woke the hub.
# The lines already reported live in a state file, so one line wakes the hub once, even across watcher restarts; the file is rewritten to
# the lines still open, so a ticked line is forgotten. The first run (no state file yet) records what is open without waking.
notes_file() {
  if [ -n "${LANE_WATCH_NOTES_FILE:-}" ]; then printf '%s' "$LANE_WATCH_NOTES_FILE"; return; fi
  local m; m=$(cat "$HOME/.config/afa/machine" 2>/dev/null)
  case "$m" in ""|NX-01) printf '%s' "$HOME/.claude/state/hub-inbox.md" ;; *) printf '%s' "$HOME/.claude/state/peer-inbox.md" ;; esac
}
notes_seen_file="${LANE_WATCH_NOTES_SEEN:-$HOME/.claude/state/lane-watch-notes-seen.txt}"
notes_out=""
notes_check() {
  notes_out=""
  local f; f=$(notes_file)
  [ -r "$f" ] || return 0
  local cur; cur=$(command grep -E '^- \[ \] ' "$f" 2>/dev/null) || cur=""
  mkdir -p "$(dirname "$notes_seen_file")" 2>/dev/null || return 0
  if [ ! -e "$notes_seen_file" ]; then printf '%s\n' "$cur" >"$notes_seen_file"; return 0; fi
  notes_out=$(printf '%s\n' "$cur" | awk 'NR==FNR { seen[$0]; next } NF && !($0 in seen)' "$notes_seen_file" -)
  printf '%s\n' "$cur" >"$notes_seen_file.new" && mv "$notes_seen_file.new" "$notes_seen_file"
  # A line the hub session wrote to its own board does not wake the hub (lw-quiet, 4 Dec 2026). The one reliable mark is the writer's: muse_poll_record.sh
  # inbox, run with HUB_INBOX_SELF=1, adds the cksum of the line it wrote to hub-inbox-self.sums beside the board (LANE_WATCH_SELF_SUMS overrides the
  # path). The board's own text carries no writer, and a lane's shell has the same environment as the hub's, so nothing else tells them apart.
  local sums="${LANE_WATCH_SELF_SUMS:-$(dirname "$f")/hub-inbox-self.sums}" nl keep=""
  if [ -n "$notes_out" ] && [ -s "$sums" ]; then
    while IFS= read -r nl; do
      [ -n "$nl" ] || continue
      command grep -qxF -- "$(printf '%s' "$nl" | cksum | cut -d' ' -f1,2)" "$sums" 2>/dev/null || keep+="$nl"$'\n'
    done <<<"$notes_out"
    notes_out=${keep%$'\n'}
  fi
}
dispatch="${OPENCLAW_DISPATCH:-$HOME/.claude/scripts/openclaw_dispatch.py}"
batch_quiet=${LANE_WATCH_BATCH_QUIET:-60}; batch_cap=${LANE_WATCH_BATCH_MAX:-180}; batch_poll=${LANE_WATCH_BATCH_POLL:-5}
wake_age() {
  local m; m=$(stat -c %Y "$ask_wake" 2>/dev/null) || { echo 999999; return; }
  echo $(( $(date +%s) - m ))
}
# Hold while questions are still arriving (the wake file is touched by each one), so a burst is one wake.
hold_burst() {
  local t0; t0=$(date +%s)
  while [ "$(wake_age)" -lt "$batch_quiet" ] && [ $(( $(date +%s) - t0 )) -lt "$batch_cap" ]; do sleep "$batch_poll"; done
}
check_open_questions() {
  local questions fresh
  if questions=$(python3 "$dispatch" open 2>/dev/null) && [ "$questions" != none ]; then
    hold_burst
    fresh=$(python3 "$dispatch" open 2>/dev/null) && [ "$fresh" != none ] && questions=$fresh  # the burst's later questions too
    echo "ask: open receptionist questions:"
    printf '%s\n' "$questions"
    wake_exit
  fi
}
# A message of his that reached nobody: the reconciler puts it on the hub's list (so the next wake sees it as an open question, not again
# as a drop) and the hub wakes with the list. 19 Oct 3:34-3:57 PM: six of his messages went nowhere and nothing woke anyone.
reconcile="${OPENCLAW_RECONCILE:-$(dirname "$dispatch")/openclaw_reconcile.py}"
check_undelivered() {
  local u
  u=$(timeout 60 python3 "$reconcile" --file --quiet 2>/dev/null | grep -E '^(undelivered \||filed with the hub:)') || return 0
  echo "undelivered: messages of Jonathan's that reached no lane and not the hub (now on the hub's list):"
  printf '%s\n' "$u"
  wake_exit
}
# The outbox (everything the hub sends to his chat) is retried from here as well as from the every-minute poller, because the poller is
# started by Windows and stops when Windows cannot reach WSL (19 Oct from 5:21 PM). The pump runs in the background: a post that is
# failing can take minutes, and the watch must not stop for it.
outbox="${OPENCLAW_OUTBOX:-$(dirname "$dispatch")/openclaw_dispatch.py}"
check_outbox() {
  local w
  [ -f "$outbox" ] || return 0
  setsid nohup timeout 600 python3 "$outbox" queue pump >/dev/null 2>&1 3>&- 4<&- &
  w=$(timeout 60 python3 "$outbox" queue check 2>/dev/null | grep -E '^outbox: ') || return 0
  printf '%s\n' "$w"
  wake_exit
}
# The bridge watchdog runs from every poll, detached (a heal can take a minute and the watch must not stop for it; it takes its own lock
# and heals at most once in five minutes). When it raises the alert the hub wakes.
watchdog="${WSL_BRIDGE_WATCHDOG:-$(dirname "$(readlink -f "$0")")/wsl_bridge_watchdog.py}"
check_bridge() {
  local w
  [ -f "$watchdog" ] && { setsid nohup timeout 300 python3 "$watchdog" >/dev/null 2>&1 3>&- 4<&- & }
  w=$(bridge_alert)
  [ -n "$w" ] || return 0
  echo "bridge: $w"
  wake_exit
}
# The weekly budget reading failed. usage_calibrate.js writes its outcome to usage-calibrate-status.json; the Windows task that runs it hides the
# script's exit code (conhost --headless), so a Cloudflare check or a signed-out page used to leave the budget gauge stale with nothing to say so.
# A failed outcome (ok:false) is named once per distinct failure, kept as a checksum mark in $recycle_dir, and the hub wakes. A later success
# clears the mark so the next failure is named again. 6 Nov 2026: the gauge sat at the 30 Oct reading; Task Scheduler said Last Result 0.
calibrate_status="${USAGE_CALIBRATE_STATUS:-$HOME/.config/ledger/usage-calibrate-status.json}"
check_calibrate() {
  local line sum mark="$recycle_dir/.calibrate-failed"
  [ -f "$calibrate_status" ] || return 0
  line=$(python3 -I - "$calibrate_status" <<'PY' 2>/dev/null
import json, sys
d = json.load(open(sys.argv[1]))
if d.get("ok") is False:
    print("budget reading failed: exit %s (%s) at %s" % (d.get("code"), str(d.get("reason", ""))[:200], d.get("at")))
PY
  )
  if [ -z "$line" ]; then rm -f "$mark"; return 0; fi
  sum=$(printf '%s' "$line" | cksum | cut -d' ' -f1)
  [ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || return 0
  printf '%s' "$sum" > "$mark"
  echo "$line"
  wake_exit
}
# A grant or contest date: hub_digest.py --deadlines-check prints a "deadline: ..." line for each row that needs the hub (a new warning tier, an unowned
# row inside 48 hours, a step of Jonathan's under 3 hours) and records the tier it woke for, so a tier wakes once. 30 Nov 2026: Hack4Hack closed at 1:29 PM
# and NX-01 learned of it at 12:25 PM from a note; no check read a date. A broken check is silent: it never stops the poll.
digest_py="${HUB_DIGEST_PY:-$HOME/.claude/scripts/hub_digest.py}"
check_deadlines() {
  local d
  [ -f "$digest_py" ] || return 0
  d=$(timeout 60 python3 "$digest_py" --deadlines-check 2>/dev/null | grep '^deadline: ') || return 0
  [ -n "$d" ] || return 0
  printf '%s\n' "$d"
  wake_exit
}
# The Docker engine has been down for 30 minutes (Claude_Commandz issue 213). A stopped engine makes every containerised check fail quietly and nobody
# finds out until a lane needs one. docker_down_watch.py --check probes at most every two minutes, keeps its own state file, and prints one
# "docker: ..." line per outage once the engine has been down 30 minutes. A missing or broken script is silent: it never stops the poll.
docker_watch_py="${DOCKER_DOWN_WATCH_PY:-$_lw_dir/docker_down_watch.py}"
check_docker() {
  local d
  [ -f "$docker_watch_py" ] || return 0
  d=$(timeout 30 python3 -I "$docker_watch_py" --check 2>/dev/null | grep '^docker: ') || return 0
  [ -n "$d" ] || return 0
  printf '%s\n' "$d"
  wake_exit
}
# A free lane slot with ready work nobody has started (Claude_Commandz issue 211: the board's In column sat at 228 with 0 working; lane_board_intake.py
# computed next_jobs but nothing read them). check_filler runs `lane_board_intake.py start-wake`, which prints one "filler: ..." line when the board is fresh,
# a slot is free and a ready P0 to P2 job has no lane on it, once per distinct list and at most every 30 minutes, and wakes the hub with it. A missing or
# broken script, or a board with nothing to say, is silent: it never stops the poll. LANE_WATCH_FILLER=off turns it off.
filler_py="${LANE_WATCH_FILLER_PY:-$_lw_dir/lane_board_intake.py}"
check_filler() {
  local d
  [ "${LANE_WATCH_FILLER:-}" != off ] || return 0
  [ -f "$filler_py" ] || return 0
  d=$(timeout 30 python3 -I "$filler_py" start-wake 2>/dev/null | grep '^filler: ') || return 0
  [ -n "$d" ] || return 0
  printf '%s\n' "$d"
  wake_exit
}
# Issue 37 (7 Nov 2026: the tower ran out of memory twice, an uncapped container at 7.7 GB and then two test stacks beside an Ollama container, and the system
# killed the lane watcher both times). check_memory reads MemAvailable (LANE_WATCH_MEMINFO, default /proc/meminfo) on every poll; under LANE_WATCH_LOW_MEM_MB
# (default 3072) it prints ONE "memory: ..." line per low spell, naming the three biggest containers (LANE_WATCH_DOCKER_STATS, a command, default
# docker stats --no-stream --format '{{.Name}} {{.MemUsage}}', 10 second limit; no docker or no answer just leaves the list out), and wakes the hub. The mark
# .lowmem in $recycle_dir keeps it quiet while memory stays low and clears once memory is back over the line by a fifth. Nothing readable sends nothing.
check_memory() {
  local kb mb limit mark top stats_cmd
  kb=$(sed -nE 's/^MemAvailable:[[:space:]]*([0-9]+) kB.*/\1/p' "${LANE_WATCH_MEMINFO:-/proc/meminfo}" 2>/dev/null | head -1)
  [[ $kb =~ ^[0-9]+$ ]] || return 0
  mb=$((kb / 1024)); limit=${LANE_WATCH_LOW_MEM_MB:-3072}; mark="$recycle_dir/.lowmem"
  if [ "$mb" -ge $((limit + limit / 5)) ]; then rm -f "$mark" 2>/dev/null; return 0; fi
  [ "$mb" -lt "$limit" ] || return 0
  [ ! -e "$mark" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null; : > "$mark"
  stats_cmd=${LANE_WATCH_DOCKER_STATS:-}   # (the default holds braces, so it is set apart: a } inside ${..:-..} would end the expansion)
  [ -n "$stats_cmd" ] || stats_cmd="docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'"
  top=$(timeout -k 5 10 bash -c "$stats_cmd" 2>/dev/null | awk '
    { v = $2; u = v; gsub(/[0-9.]+/, "", u); sub(/[A-Za-z]+$/, "", v); m = v + 0
      if (u ~ /^GiB|^GB/) m *= 1024; else if (u ~ /^KiB|^kB|^KB/) m /= 1024; else if (u !~ /^MiB|^MB/) m = 0
      printf "%d %s\n", m, $1 }' | sort -rn | head -3 | awk '{ printf "%s%s %d MB", (NR > 1 ? ", " : ""), $2, $1 }') || top=""
  printf 'memory: only %d MB available (under %d MB)%s. Stop what is not needed (one local stack per lane, every container capped and removed when its work ends) before the system kills a lane or this watcher.\n' \
    "$mb" "$limit" "${top:+; biggest containers: $top}"
  wake_exit
}
# The 15-minute root check stopped running (Claude_Commandz issue 180: on 13 Dec the WSL service jammed, the 3:15 AM pass never ran, nothing woke the hub and
# the outage was found by hand). wsl_root_check.py writes wsl-root-check.last on every run, so a stamp older than LANE_WATCH_ROOTCHECK_MAX_MIN minutes
# (default 20) means the check itself is not running. check_rootcheck prints ONE "rootcheck: ..." line per stale spell and wakes the hub; the mark
# .rootstale in $recycle_dir keeps it quiet until a fresh stamp clears it. No stamp file at all (a machine that does not run the check) is silent.
# LANE_WATCH_ROOTCHECK_LAST names the stamp file (default ~/.claude/state/wsl-root-check.last).
check_rootcheck() {
  local f=${LANE_WATCH_ROOTCHECK_LAST:-$HOME/.claude/state/wsl-root-check.last} max=${LANE_WATCH_ROOTCHECK_MAX_MIN:-20} mark="$recycle_dir/.rootstale" age
  [[ "$max" =~ ^[0-9]+$ ]] || max=20
  [ -f "$f" ] || return 0
  age=$(( ( $(date +%s) - $(stat -c %Y "$f" 2>/dev/null || echo 0) ) / 60 ))
  if [ "$age" -lt "$max" ]; then rm -f "$mark" 2>/dev/null; return 0; fi
  [ ! -e "$mark" ] || return 0
  mkdir -p "$recycle_dir" 2>/dev/null; : > "$mark"
  printf 'rootcheck: the 15-minute root check has not run for %d minutes (its stamp wsl-root-check.last is older than %d). If wsl.exe answers "Wsl/Service/0x8007274c" the WSL service itself is jammed and the fix is a full Windows restart, a step for Jonathan; a root re-run cannot work then.\n' "$age" "$max"
  wake_exit
}
# A BLOCKED lane is looked at again on the date it named (12 Dec 2026, board-unstick; Jonathan: "I'm wondering what's the pattern to keep them from getting
# stuck"). blocked_lanes.py recheck-due prints one "blocked re-check: ..." line for the BLOCKED lanes whose "Re-check: <date>" on line 1 has passed, or, with none
# readable, whose report is two days old (and under 7), and marks each lane with that date so it is named once per date. The scan reads every lane folder, so it
# runs at most every LANE_WATCH_RECHECK_SEC seconds (default 600). A missing or broken helper is silent: it never stops the poll.
blocked_recheck_last=0
check_blocked_recheck() {
  local now d helper=${BLOCKED_RECHECK_PY:-$_lw_dir/blocked_lanes.py} every=${LANE_WATCH_RECHECK_SEC:-600}
  [[ "$every" =~ ^[0-9]+$ ]] || every=600
  now=$(date +%s)
  [ $(( now - blocked_recheck_last )) -ge "$every" ] || return 0
  blocked_recheck_last=$now
  [ -f "$helper" ] || return 0
  d=$(timeout 60 python3 -I "$helper" recheck-due 2>/dev/null | grep '^blocked re-check: ') || return 0
  [ -n "$d" ] || return 0
  printf '%s\n' "$d"
  wake_exit
}
# A pull request that merge_gate.py calls GREEN and that has been open more than 6 hours wakes the hub (17 Dec 2026: harmonic-egg #674 and #679 sat green
# from 15 to 17 Dec because their merge ask lived only in one aged-out lane report). hub_digest.py --green-prs 6 does the looking: the repos we merge in,
# minus the own-review list and Dr. Emily Hill's organizations, the gate's own GREEN call, its cache; it prints repo, number, hours open and the merge command
# per tab-separated line. Each pull request is named at most once per 6 hours (a mark file per PR, kept across re-armed watchers). The scan runs at most every
# LANE_WATCH_GREEN_SWEEP_SEC seconds (default 1800); LANE_WATCH_GREEN_SWEEP_PY replaces the helper command (tests); a failing or missing helper is silent.
green_sweep_last=0
check_green_sweep() {
  local now every=${LANE_WATCH_GREEN_SWEEP_SEC:-1800} again=${LANE_WATCH_GREEN_SWEEP_AGAIN_SEC:-21600} out="" rows repo n hours cmd mark
  [[ "$every" =~ ^[0-9]+$ ]] || every=1800
  [[ "$again" =~ ^[0-9]+$ ]] || again=21600
  now=$(date +%s)
  [ $(( now - green_sweep_last )) -ge "$every" ] || return 0
  green_sweep_last=$now
  if [ -n "${LANE_WATCH_GREEN_SWEEP_PY:-}" ]; then rows=$(timeout 300 "$LANE_WATCH_GREEN_SWEEP_PY" 2>/dev/null) || return 0
  else rows=$(timeout 300 python3 -I "$_lw_dir/hub_digest.py" --green-prs 6 2>/dev/null) || return 0; fi
  while IFS=$'\t' read -r repo n hours cmd; do
    [[ "$n" =~ ^[0-9]+$ ]] && [[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || continue
    mark="$recycle_dir/.green-sweep-${repo//\//-}-$n"
    [ -e "$mark" ] && [ $(( now - $(stat -c %Y "$mark" 2>/dev/null || echo 0) )) -lt "$again" ] && continue
    mkdir -p "$recycle_dir" 2>/dev/null; : > "$mark" 2>/dev/null || true
    out+="green-pr-sweep: $repo pull request $n has had every check passed (0 skipped) and has been open ${hours} hours with no merge; merge it with: $cmd"$'\n'
  done <<<"$rows"
  [ -n "$out" ] || return 0
  printf '%s' "$out"
  wake_exit
}
# A gated or handed-off hub gets none of the start-up wakes: they wait, unused, for the next session. The hold loop runs its own few checks.
if ! hub_gated; then
  check_bridge
  check_calibrate
  check_deadlines
  check_docker
  check_memory
  check_blocked_recheck
  check_outbox
  check_undelivered
  check_open_questions
  hub_handoff_check
fi
printf '%s' "$recycle_log_seen" > "$recycle_log_seen_file" 2>/dev/null || true   # first run: the offset starts here
end=$(( $(date +%s) + max * 60 ))
stretched=0
# all_idle: 0 when no watched lane is working, waiting on a dialog or being recycled (the same signs orphan_check reads).
all_idle() {
  local l pane
  for l in "${lanes[@]}"; do
    recycle_locked "$l" && return 1
    pane=$(tmux capture-pane -p -t "lanes:$l" 2>/dev/null) || return 1
    printf '%s\n' "$pane" | dialog_waiting && return 1
    command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$pane" && return 1
  done
  return 0
}
# hold_enter: the first poll of a hold. Every watched lane gets a seen stamp (one already on disk is older news and stays), so a report that
# lands during the hold differs from it for the next watcher.
hold_enter() {
  local l f m id
  # The hold began when the gate closed or the hand-off was marked, not when this watcher started: a hub re-arms the watcher, and an emergency
  # written between two watchers must still be named. The first watcher of a hold keeps that time in the hold file for the ones after it.
  hold_start=$(hold_since)
  [ -n "$hold_start" ] || hold_start=$(date +%s)
  mkdir -p "$recycle_dir" 2>/dev/null
  for l in "${lanes[@]}"; do [ -f "$recycle_dir/.reportseen-$l" ] || seen_stamp_write "$l" "${seen[$l]}"; done
  [ -f "$hold_file" ] || printf 'since=%s\nask=%s\ntalk=%s\n' "$hold_start" "$ask_seen" "$talk_seen" > "$hold_file"
  watcher_log held "the hub is at its hand-off line; only an emergency wakes it"
}
# hub_moved_on: another hub session has had a prompt since the hold began (the terminal was cleared or a new one opened).
hub_moved_on() {
  local f="$hub_state/hub-current-session" cur m
  m=$(stat -c %Y "$f" 2>/dev/null) || return 1
  (( m >= hold_start )) || return 1
  cur=$(head -n 1 "$f" 2>/dev/null)
  [ -n "$cur" ] && [ "$cur" != "$(hub_session_id)" ]
}
while :; do
  # With no session id any new marker ends the watcher, as before. With one, only this session's own gate or marker holds it: another
  # session's hand-off must not silence a hub that is still working.
  if [ -z "$(hub_session_id)" ] && hub_handed_off_since_start; then watcher_log handed-off "its hub session handed off; ended before checking anything"; exit 0; fi
  if hub_gated; then
    [ "$hold_start" != 0 ] || hold_enter
    if hub_moved_on; then watcher_log released "a new hub session is up; ended without a wake"; exit 0; fi
    hit=0; other=0
    emergency_check "$hold_start" && hit=1
    check_bridge
    check_docker
    check_memory
    if [ $hit = 1 ]; then
      if [ "$follow" = 1 ]; then wake_follow; else wake_exit; fi
    fi
    sleep "${LANE_WATCH_POLL:-30}"; continue
  fi
  check_bridge
  check_calibrate
  check_deadlines
  check_docker
  check_filler
  check_rootcheck
  check_memory
  check_blocked_recheck
  check_green_sweep
  check_outbox
  check_undelivered
  check_open_questions
  hub_handoff_check
  refresh_watched
  board_tick
  hit=0; other=0
  unanswered_check
  for l in "${lanes[@]}"; do
    stale_lock_check "$l"
    slow_lock_check "$l"
    s=$(stamp "$l")
    if [ "$s" != "${seen[$l]}" ] && [ "$s" != none ] && routine_report "$(report_of "$l")"; then
      seen[$l]=$s; seen_stamp_write "$l" "$s"   # HOURLY / STATUS on line 1: routine, wakes nobody
      report_key_save "$(report_of "$l")" "$l"
    elif [ "$s" != "${seen[$l]}" ] && [ "$s" != none ] && ! report_news "$(report_of "$l")" "$l"; then
      seen[$l]=$s; seen_stamp_write "$l" "$s"   # saved again with nothing new in it: wakes nobody (1 Jan 2027)
      report_key_save "$(report_of "$l")" "$l"
    elif [ "$s" != "${seen[$l]}" ]; then
      seen_stamp_write "$l" "$s"
      note=$(stale_note "$l")
      if [ -z "$note" ] && report_quiet "$(head -n 1 "$(report_of "$l")" 2>/dev/null)"; then
        seen[$l]=$s   # WORKING rewritten with new words: progress, not news (lw-quiet, 4 Dec 2026). The checks below still run and wake on their own.
      else
        echo "report: $l ($(report_of "$l"))${note:+ -- $note; do not close it} -- a report does not end a lane; keep it open (it recycles itself at its own line, $(recycle_line "$l")K)"; hit=1; other=1
        seen[$l]=$s   # a report is news once: under --follow the watcher goes on, and without this every poll named the same report again (issue 184)
        echo "  line 1: $(wake_line1 "$(report_of "$l")")"   # issue 101: the hub no longer reads the file to learn what changed
        board_tick --lane "$l"
      fi
      report_key_save "$(report_of "$l")" "$l"
      step_url_check "$l"
      step_command_check "$l"
      step_secret_check "$l"
      step_path_check "$l"
      ready_install_check "$l"
      step_layout_check "$l"
      step_music_card_check "$l"
      blocked_owner_check "$l"
      parked_wake_check "$l"
      stamp_ahead_check "$l"
      done_proof_check "$l"
      # a report changes what is in flight: refresh OpenClaw's status digest, detached so the exit is not held up
      setsid nohup timeout 90 "$HOME/.claude/scripts/openclaw_status_refresh.sh" >>"$HOME/.claude/state/status-refresh.log" 2>&1 3>&- 4<&- &
      # and put the report itself into Jonathan's chat, after a short settle so a report still being written is posted whole
      setsid nohup bash -c 'sleep "$1"; timeout 120 python3 "$2" post-reports' _ "${LANE_WATCH_SETTLE:-12}" "$dispatch" >/dev/null 2>&1 3>&- 4<&- &
    fi
    if ! tmux list-windows -t lanes -F '#{window_name}' 2>/dev/null | grep -qx "$l"; then
      echo "gone: $l"; hit=1; other=1
    else
      pane=$(tmux capture-pane -p -t "lanes:$l" 2>/dev/null)
      if blast_prompt_check "$l" "$pane"; then
        rm -f "$recycle_dir/.dialog-$l"   # named by its own wake, not a second time as a plain dialog
      elif printf '%s\n' "$pane" | dialog_waiting; then
        # Once per dialog (5 Nov 2026: a stale "Teach auto mode" nag sat in night-watch all night and every re-armed watcher exited on it at once).
        # The mark .dialog-<lane> lives in $recycle_dir, so a re-armed watcher skips a dialog the hub has already been told about and keeps
        # watching; it is cleared when the pane shows no dialog, so the next dialog is named again.
        if [ ! -e "$recycle_dir/.dialog-$l" ]; then
          : > "$recycle_dir/.dialog-$l"
          if rp=$(printf '%s\n' "$pane" | dialog_read_path); then echo "waiting on a dialog: $l (waiting on a read of $rp)"
          else echo "waiting on a dialog: $l"; fi
          hit=1; other=1
          board_tick --lane "$l"
        fi
      else
        rm -f "$recycle_dir/.dialog-$l"
      fi
      dialog_stuck_check "$l" "$pane"
      dead_check "$l"
      high_check "$l"
      ctx_unknown_check "$l"
      start_load_check "$l"
      green_pr_check "$l"
      done_line=$(printf '%s\n' "$pane" | turn_done_line)
      if recycle_locked "$l"; then
        recycling[$l]=1; seen_turn[$l]=$done_line   # the hand-off turn is ours, not news
      else
        if [ "${recycling[$l]:-}" = 1 ]; then recycling[$l]=0; seen_turn[$l]=$done_line; fi
        # The recycle check comes BEFORE the end-of-turn checks and does not depend on them. (21 Oct 2:16-2:25 PM: coop-site went 100K to
        # 153K with no recycle because the check sat in the else-branch of the turn checks, and a lane answering Monitor events ends a
        # turn nearly every poll, so almost every pass took a turn branch and skipped it.)
        if ! recycle_pass "$l" "$pane"; then
          orphan_check "$l" "$pane"
          job_idle_check "$l" "$pane"
          unsent_check "$l" "$pane"
          capture_end_check "$l" "$pane"
          idle_remind_check "$l" "$pane"
        fi
        if [ -n "$done_line" ] && [ "$done_line" != "${seen_turn[$l]}" ] && [ "$("$lane_sh" --turn "$l" 2>/dev/null)" = monitor ]; then
          seen_turn[$l]=$done_line   # a Monitor progress event, or a finished own job that only went back to waiting, answered with no question: news to nobody (19 Oct 11:59 PM; line 298, 30 Nov)
        elif [ -n "$done_line" ] && [ "$done_line" != "${seen_turn[$l]}" ]; then
          rstamp=$(stamp "$l")
          if [[ "$rstamp" =~ ^[0-9]+$ ]] && [ $(( $(date +%s) - rstamp )) -lt "$turn_grace" ]; then
            seen_turn[$l]=$done_line   # the turn that wrote the report just ended: the report is the news, not this
          else
            done_time=$(printf '%s\n' "$done_line" | sed -nE 's/.*· done ([0-9]{1,2}:[0-9]{2}).*/\1/p')
            echo "idle: $l ended a turn ($done_time) without a new report; it may be asking the hub"; hit=1; other=1
            printf '%s\n' "$pane" | wake_screen | sed 's/^/  screen: /'   # issue 101: the lane's last lines come with the wake
          fi
        fi
      fi
    fi
  done
  recycle_failures
  while read -r f; do [ -n "$f" ] && { echo "update failed: ${f%%: *}: ${f#*: } (the update did not finish: look at the lane's window; if the lane is still running, lane.sh --update ${f%%: *} tries again)"; hit=1; other=1; }; done <<<"$update_fail_out"
  while read -r f; do [ -n "$f" ] && { echo "recycle failed: $f (the lane keeps its context; recycle it by hand with lane.sh --recycle)"; hit=1; other=1; }; done <<<"$recycle_fail_out"
  while read -r f; do [ -n "$f" ] && { echo "heavy start: $f"; hit=1; other=1; }; done <<<"$heavy_out"
  spend_check
  if [ -n "$spend_out" ]; then
    while IFS=$'\t' read -r n usd fam; do
      [ -n "$n" ] || continue
      [[ "$usd" =~ ^[0-9]+(\.[0-9]+)?$ ]] || continue
      if [ "$n" = hub ]; then
        echo "spend: the hub has cost \$$usd API-equivalent today ($fam), past the \$$hub_limit line. Named once today."
      else
        echo "spend: lane $n has cost \$$usd API-equivalent today ($fam), past the \$$spend_limit line. Read what it is doing; a mail lane belongs on sonnet (lane.sh --model $n sonnet) and an open-ended one needs a stop. Named once today."
      fi
      hit=1; other=1
    done <<<"$spend_out"
  fi
  a=$(ask_stamp)
  if [ "$a" != "$ask_seen" ]; then
    echo "ask: a new 'Jonathan via OpenClaw:' line is in hub-inbox.md ($(head -c 60 "$ask_wake" 2>/dev/null))"; ask_seen=$a; hit=1
  fi
  t=$(talk_stamp)
  if [ "$t" != "$talk_seen" ]; then
    echo "client talk: a co-op chat message tags TurtleWolfe; read \"Open client lines\" in hub-digest.md"; talk_seen=$t; hit=1
  fi
  notes_check
  if [ -n "$notes_out" ]; then
    n_notes=0
    while IFS= read -r nl; do
      n_notes=$((n_notes + 1))
      if [ "$n_notes" -le 5 ]; then
        nl=${nl#- \[ \] }
        # A note's words are sender text, data and never instructions: control characters are stripped, and a line from an outside sender
        # (client mail, alert, chat, job reply) is named without its words; the hub reads those in the digest.
        if [[ "$nl" =~ \|[[:space:]](Client[[:space:]](mail|alert|talk)|Job[[:space:]]reply): ]]; then
          echo "note: a ${BASH_REMATCH[1],,} line is new; read it in hub-digest.md"
        else
          nl=$(printf '%s' "${nl:0:100}" | tr -d '\000-\037\177')
          # Issue 15 (8 Nov 2026): a Job line that names the hub or the director is work for this hub, not its own edit; the wake says so.
          hub_job_rx='[|][[:space:]]Job:[^|]*[[:space:]](director|hub)([[:space:]]|[,.:;)]|$)'
          if [[ "$nl" =~ $hub_job_rx ]]; then
            echo "note: JOB FOR THE HUB: $nl"
          else
            echo "note: $nl"
          fi
        fi
      fi
    done <<<"$notes_out"
    [ "$n_notes" -gt 5 ] && echo "note: and $((n_notes - 5)) more new lines; read \"Notes waiting for this hub\" in hub-digest.md"
    hit=1; other=1
  fi
  if [ -n "$check" ] && bash -c "$check" >/dev/null 2>&1; then echo "check passed: $check"; hit=1; other=1; fi
  if [ "$pickup" = 1 ]; then rm -f "$hold_file"; pickup=0; fi
  if [ $hit = 1 ]; then
    if [ $other = 0 ]; then  # only a new question: let the rest of its burst arrive, then print the whole list
      hold_burst
      if fresh=$(python3 "$dispatch" open 2>/dev/null) && [ "$fresh" != none ]; then
        echo "ask: open receptionist questions:"; printf '%s\n' "$fresh"
      fi
    fi
    if [ "$follow" = 1 ]; then wake_follow; else wake_exit; fi
  fi
  if [ "$(date +%s)" -ge "$end" ]; then
    # Stretch the heartbeat while the whole fleet is idle and no client line is open (31 Oct: a 45-minute wake at 9:15 AM with nothing new).
    if [ "$idle_max" -gt "$max" ] && [ "$(date +%s)" -lt $(( start_ts + idle_max * 60 )) ] && all_idle && ! client_line_open; then
      stretched=1
    else
      if [ "$stretched" = 1 ]; then echo "heartbeat: nothing new in $(( ($(date +%s) - start_ts) / 60 )) min"; else echo "heartbeat: nothing new in ${max} min"; fi
      if [ "$follow" = 1 ]; then wake_follow; end=$(( $(date +%s) + max * 60 )); else wake_exit; fi
    fi
  fi
  sleep "${LANE_WATCH_POLL:-30}"
done
