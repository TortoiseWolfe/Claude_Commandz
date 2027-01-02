#!/usr/bin/env bash
# Tests for lane.sh --recycle and --ctx (lanes never auto-compact; his rule, 20 Oct). A fake tmux plays the lane: it writes what is typed
# into a fake transcript, starts a new transcript on /clear, and writes handoff.md when it sees the hand-off request.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
# The CI machine has no claude, agy or codex program; the engine check (test_lane_engine_check.sh) is tested on its own.
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-recycle.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; REPO="$TMP/repo"; ST="$TMP/fake"
HAND="$HOME_T/.claude/state/lanes/2026-10-21-rl"; INDEX="$HOME_T/.claude/state/lanes/index.tsv"
SLUG="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$REPO")"; PROJ="$HOME_T/.claude/projects/$SLUG"
mkdir -p "$BIN" "$REPO" "$ST" "$HAND" "$PROJ"
echo 'do the thing' >"$HAND/prompt.md"
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"

cat >"$BIN/sleep" <<'STUB'
#!/usr/bin/env bash
# A queued input that "runs" (FAKE_QUEUE=run) is logged as dequeued after a few sleeps: the lane works through its queue while lane.sh waits.
if [ -f "$FAKE_ST/queue-run" ]; then
  left=$(( $(cat "$FAKE_ST/queue-run") - 1 ))
  if [ "$left" -le 0 ]; then
    printf '{"type":"queue-operation","operation":"dequeue"}\n' >>"$FAKE_PROJ/$(cat "$FAKE_ST/cur").jsonl"; rm -f "$FAKE_ST/queue-run" "$FAKE_ST/queued"
  else echo "$left" >"$FAKE_ST/queue-run"; fi
fi
# A helper that "finishes" (helper-end holds "<sleeps left> <id>"): once handoff.md is written, its finish notice is logged after a few sleeps,
# the way a subagent reports back to a lane that is waiting for it.
if [ -f "$FAKE_ST/helper-end" ] && [ -s "$FAKE_HANDOFF" ]; then
  read -r left hid <"$FAKE_ST/helper-end"; left=$(( left - 1 ))
  if [ "$left" -le 0 ]; then
    printf '{"type":"queue-operation","operation":"enqueue","content":"<task-notification>\\n<task-id>%s</task-id>\\n<status>completed</status>\\n<summary>made up</summary>\\n</task-notification>"}\n' "$hid" >>"$FAKE_PROJ/$(cat "$FAKE_ST/cur").jsonl"; rm -f "$FAKE_ST/helper-end"
  else echo "$left $hid" >"$FAKE_ST/helper-end"; fi
fi
exec /bin/sleep 0.02
STUB
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
# fake lane window "rl-lane": send-keys -l <text> types, C-m submits
if [ "$1" = capture-pane ]; then
  # Every look at the pane is counted. FAKE_BUSY_FROM/FAKE_BUSY_TO make looks number FROM..TO show a running turn (a turn that started in a gap).
  cn=$(( $(cat "$FAKE_ST/cap-n" 2>/dev/null || echo 0) + 1 )); echo "$cn" >"$FAKE_ST/cap-n"
  # FAKE_BUSY_REWRITE=1: the turn that starts in the gap rewrites the hand-off with a retry line.
  if [ -n "${FAKE_BUSY_REWRITE:-}" ] && [ "$cn" = "${FAKE_BUSY_FROM:-}" ]; then
    printf '%s\n' '# handoff' 'next step: carry on' '- If the wall refuses a command, rerun it as simple separate commands.' >"$FAKE_HANDOFF"
  fi
  if [ -n "${FAKE_BUSY_FROM:-}" ] && [ "$cn" -ge "$FAKE_BUSY_FROM" ] && [ "$cn" -le "${FAKE_BUSY_TO:-999999}" ]; then
    printf '%s\n' '✻ Working… (12s · esc to interrupt)' '❯ '; exit 0
  fi
fi
# After /clear: FAKE_CAPTURE_DIES makes a look at the pane fail; FAKE_CAPTURE_HANGS holds it (so the recycle can be killed there).
if [ "$1" = capture-pane ] && [ -f "$FAKE_ST/prev" ]; then   # prev: a /clear was submitted in this case
  [ -z "${FAKE_CAPTURE_DIES:-}" ] || exit 1
  [ -z "${FAKE_CAPTURE_HANGS:-}" ] || { : >"$FAKE_ST/hung"; /bin/sleep 20; }
fi
case "$1" in
  has-session) exit 0 ;;
  # The lane is listed FIRST and the rest arrive after a pause, so a reader that leaves at the first match (grep -q in a pipe under pipefail)
  # is hit by SIGPIPE every time, not only on a busy machine. That was the "three tries, no more: wanted 3, got 2" flake (issue 24): a try
  # whose window check wrongly said "no window" typed nothing. lane.sh reads the list into a variable first; test_lane_window_list.sh holds
  # the same fake on its own.
  list-windows) echo rl-lane; /bin/sleep 0.05; printf "%s\n" sh-lane q-lane rk-lane rk-fast pol-opus pol-ent pol-acme-mail pol-site pol-sonnet ;;
  capture-pane) cat "$FAKE_ST/pane" ;;
  display)
    # pane_is_claude uses: tmux display -p -t "lanes:<name>" '#{pane_current_command}'
    # args: display -p -t lanes:name '#{pane_current_command}'
    if [ "${5:-}" = '#{pane_current_command}' ]; then
      printf 'claude\n'
    fi
    ;;
  send-keys)
    printf '%s\n' "${4:-}" >>"$FAKE_ST/keys.log"
    # Escape puts queued input back in the input line, which Claude Code logs as popAll (FAKE_QUEUE=stubborn: it does not)
    if [ "${4:-}" = Escape ] && [ -f "$FAKE_ST/queued" ] && [ "${FAKE_QUEUE:-}" != stubborn ]; then
      printf '{"type":"queue-operation","operation":"popAll","content":"queued text"}\n' >>"$FAKE_PROJ/$(cat "$FAKE_ST/cur").jsonl"; rm -f "$FAKE_ST/queued"
      if [ -f "$FAKE_ST/typed-pane" ]; then rm -f "$FAKE_ST/typed-pane"; printf '%s\n' '⏺ handoff written' '❯ ' >"$FAKE_ST/pane"; fi
    elif [ "${4:-}" = -l ]; then
      printf '%s' "${6:-}" >"$FAKE_ST/pending"
      # FAKE_CLEAR_HANGS holds the typing of /clear, so the recycle can be killed while it sits in the input line.
      if [ -n "${FAKE_CLEAR_HANGS:-}" ] && [ "${6:-}" = /clear ]; then : >"$FAKE_ST/hung"; /bin/sleep 20; fi
    elif [ "${4:-}" = C-u ]; then : >"$FAKE_ST/pending"
    elif [ "${4:-}" = C-m ] && [ -s "$FAKE_ST/pending" ]; then
      python3 -I - "$FAKE_ST" "$FAKE_PROJ" "$(cat "$FAKE_ST/pending")" <<'PY'
import json, os, sys
st, proj, text = sys.argv[1:4]
# 6 Nov 2026 (#275): a lane that has moved into a worktree gets its next transcript under the worktree's folder, not the folder it started in.
if os.path.exists(os.path.join(st, "projdir")):
    proj = open(os.path.join(st, "projdir")).read().strip()
open(os.path.join(st, "pending"), "w").close()
open(os.path.join(st, "sent.log"), "a").write(text + "\n")
cur = open(os.path.join(st, "cur")).read().strip()
if text == "/clear":
    n = int(open(os.path.join(st, "n")).read()) + 1 if os.path.exists(os.path.join(st, "n")) else 1
    open(os.path.join(st, "n"), "w").write(str(n))
    open(os.path.join(st, "cur"), "w").write("new-sess-%d" % n)
    open(os.path.join(st, "prev"), "w").write(cur)
    if os.path.exists(os.path.join(st, "cap-n")):
        open(os.path.join(st, "clear-cap"), "w").write(open(os.path.join(st, "cap-n")).read())
    if os.path.exists(os.path.join(st, "helper-end")):
        open(os.path.join(st, "cleared-helper-out"), "w").close()
    # FAKE_HOOK=1: the SessionStart hook records the fresh session at once, before any message (what proven_session reads).
    if os.environ.get("FAKE_HOOK") == "1":
        import time
        open(os.environ["FAKE_SESS_FILE"], "w").write("new-sess-%d\t%d\t-\n" % (n, int(time.time())))
    if os.environ.get("FAKE_PROJ_AFTER_CLEAR"):
        os.makedirs(os.environ["FAKE_PROJ_AFTER_CLEAR"], exist_ok=True)
        open(os.path.join(st, "projdir"), "w").write(os.environ["FAKE_PROJ_AFTER_CLEAR"])
    sys.exit(0)
# /model is a local command: it only prints a confirmation line on the screen, never in the transcript (22 Oct).
if text.startswith("/model "):
    if not os.path.exists(os.path.join(st, "no-pane-line")):
        open(os.path.join(st, "pane"), "a").write("Set model to %s 5.5 and saved as your default for new sessions\n" % text.split(None, 1)[1].capitalize())
    sys.exit(0)
# FAKE_DROP_FIRST_REPRIME=1: the first re-prime after /clear is lost (typed, never in the transcript), as sh-backlog-3 saw on 6 Nov 2026 (#275).
# FAKE_DROP_ALWAYS=1: every one is lost.
if "context was cleared" in text and (os.environ.get("FAKE_DROP_ALWAYS") == "1" or (os.environ.get("FAKE_DROP_FIRST_REPRIME") == "1" and not os.path.exists(os.path.join(st, "dropped")))):
    open(os.path.join(st, "dropped"), "w").close()
    sys.exit(0)
# FAKE_REPRIME_OLD=1: the first re-prime is handed to the OLD session (queued behind its turn); =always: every one is (issue 89).
if "context was cleared" in text and os.environ.get("FAKE_REPRIME_OLD") and os.path.exists(os.path.join(st, "prev")) and (os.environ["FAKE_REPRIME_OLD"] == "always" or not os.path.exists(os.path.join(st, "misdir"))):
    open(os.path.join(st, "misdir"), "w").close()
    cur = open(os.path.join(st, "prev")).read().strip()
with open(os.path.join(proj, cur + ".jsonl"), "a") as f:
    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
# FAKE_HANDOFF_RETRY=1 (issue 326): the hand-off tells the next session to get past a refusal another way.
RETRY_LINE = "- If the wall refuses a command, rerun it as simple separate commands.\n"
if "recycle line" in text and os.environ.get("FAKE_WRITE_HANDOFF") == "1":
    retry = os.environ.get("FAKE_HANDOFF_RETRY")
    body = "# handoff\nnext step: carry on\n" + (RETRY_LINE if retry else "")
    if retry == "wrap":
        body = "# handoff\nnext step: carry on\n- If the wall refuses a command, rerun the parts\n   as simple separate commands.\n"
    if retry == "marked":
        body = "WARNING from lane.sh: do not follow line(s) 9 below. An old warning.\n\n" + body
    open(os.environ["FAKE_HANDOFF"], "w").write(body)
    if os.environ.get("FAKE_QUEUE"):
        with open(os.path.join(proj, cur + ".jsonl"), "a") as f:
            f.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "queued text"}) + "\n")
        open(os.path.join(st, "queued"), "w").close()
        q = os.environ["FAKE_QUEUE"]
        if q == "run":
            open(os.path.join(st, "queue-run"), "w").write("5")
        elif q == "stale":
            # the log replay counts one queued input but the box shows only Claude Code's dim suggestion (SGR 2)
            open(os.path.join(st, "pane"), "w").write("\u23fa handoff written\n\u273b Worked for 1m 9s \u00b7 done 1:09 PM\n\x1b[39m\u276f\u00a0\x1b[2msuggested next step\x1b[0m\n")
        else:
            # real typed text sits in the input line
            open(os.path.join(st, "pane"), "w").write("\u23fa handoff written\n\u273b Worked for 1m 9s \u00b7 done 1:09 PM\n\u276f queued text\n")
            open(os.path.join(st, "typed-pane"), "w").close()
    if retry == "marked-tight":   # an old warning with no blank line after it
        open(os.environ["FAKE_HANDOFF"], "w").write("WARNING from lane.sh: do not follow line(s) 9 below. An old warning.\n# handoff\nnext step: carry on\n" + RETRY_LINE)
    if os.environ.get("FAKE_DRAFT"):   # someone's half-typed words sit in the input line
        open(os.path.join(st, "pane"), "w").write("\u23fa handoff written\n\u273b Worked for 1m 9s \u00b7 done 1:09 PM\n\u276f half-typed words\n")
    if os.environ.get("FAKE_HANDOFF_BIG"):
        open(os.environ["FAKE_HANDOFF"], "w").write("# handoff\n" + "x" * 300 + "\n")
    if os.environ.get("FAKE_IDLE_AFTER") == "1":
        open(os.path.join(st, "pane"), "w").write("\u23fa handoff written\n\u273b Worked for 1m 9s \u00b7 done 1:09 PM\n\u276f \n")
PY
    fi ;;
esac
STUB
# The runner's own docker cannot be reached from here, and a silent engine keeps every temp file: this one answers with nothing.
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/docker"
chmod +x "$BIN/sleep" "$BIN/tmux" "$BIN/docker"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
assert_eq() { [ "$1" = "$2" ] || fail "$3 (expected $2, got $1)"; ok; }
assert_exit() { [ "$2" = "$1" ] || fail "$3 (expected exit $1, got $2; the last lane.sh output began: $(printf '%s' "${LAST_OUT:-}" | head -c 400 | tr '\n' ' '))"; ok; }   # the output is in the message so a failure that comes and goes shows its cause (issue 96)

lane() {  # lane <args...>: run lane.sh against the fake home and window
  set +e
  LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" FAKE_PROJ="$PROJ" FAKE_HANDOFF="$HAND/handoff.md" bash "$SCRIPT" "$@" 2>&1)"
  LAST_RC=$?
  set -e
}
usage_rec() {  # usage_rec <total-tokens> [start-tokens]: a session that held <start> (20000 unless given) at its first turn and holds <total> now
  local n
  for n in "${2:-20000}" "$1"; do
    printf '{"type":"assistant","message":{"role":"assistant","usage":{"input_tokens":10,"cache_read_input_tokens":%d,"cache_creation_input_tokens":990}}}\n' "$((n - 1000))"
  done
}
add_row() {  # add_row <name> <billing> <session>
  printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\t%s\t-\thigh\toff\n' "$(date +%F)" "$1" "$REPO" "$2" "$HAND/prompt.md" "$HAND/report.md" "$3" >>"$INDEX"
}
reset_fake() { rm -f "$ST"/cap-n "$ST"/clear-cap "$ST"/prev "$ST"/misdir "$HOME_T/.claude/state/lanes/sessions/rl-lane" "$ST"/dropped "$ST"/projdir "$ST"/pending "$ST"/sent.log "$ST"/keys.log "$ST"/queued "$ST"/queue-run "$ST"/helper-end "$ST"/cleared-helper-out "$HAND/handoff.md" "$HAND"/handoff-prev*.md "$HOME_T/.claude/state/lanes/recycle.log" "$HOME_T"/.claude/state/lanes/.recycle-stop-*; echo old-sess >"$ST/cur"; rm -f "$PROJ"/new-sess-*.jsonl; }
cur_for() { cut -f8 < <(awk -F"\t" -v n="$1" '$2==n' "$INDEX" | tail -1) >"$ST/cur"; }  # the fake lane writes into the transcript its index row names (a send is confirmed only there)

# --ctx reads the last assistant usage in the lane's transcript, in K.
add_row rl-lane subscription old-sess
usage_rec 130000 >"$PROJ/old-sess.jsonl"
lane --ctx rl-lane
assert_exit 0 "$LAST_RC" '--ctx exits 0'
[ "$LAST_OUT" = 130 ] || fail "--ctx on a 130000-token transcript prints 130, got: $LAST_OUT"; ok
lane --ctx nobody
[ "$LAST_OUT" = '?' ] || fail "--ctx for an unknown lane prints ?, got: $LAST_OUT"; ok
# A lane started a moment ago has "-" for its session id until --status fills it in: --ctx finds its transcript by start time.
printf '%s\tnew-lane\t%s\tsonnet\tsubscription\t%s\t%s\t-\t%s\thigh\toff\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$(($(date +%s) - 5))" >>"$INDEX"
usage_rec 88000 >"$PROJ/fresh-sess.jsonl"
lane --ctx new-lane
[ "$LAST_OUT" = '?' ] || fail "--ctx does not guess a blank id from the newest transcript, got: $LAST_OUT"; ok
mkdir -p "$HOME_T/.claude/state/lanes/sessions"; printf 'fresh-sess\t%s\t-\n' "$(date +%s)" >"$HOME_T/.claude/state/lanes/sessions/new-lane"
lane --ctx new-lane
[ "$LAST_OUT" = 88 ] || fail "--ctx finds a fresh lane's transcript by the session its hook recorded, got: $LAST_OUT"; ok
rm -f "$PROJ/fresh-sess.jsonl"; sed -i '/\tnew-lane\t/d' "$INDEX"
add_row cx-lane codex -
lane --ctx cx-lane
[ "$LAST_OUT" = 'n/a' ] || fail "--ctx for a Codex lane prints n/a (no reading by design), got: $LAST_OUT"; ok
lane --turn cx-lane
[ "$LAST_OUT" = '?' ] || fail "--turn for a Codex lane still prints ?, got: $LAST_OUT"; ok

# A status call does not rewrite the index when no row would change (the watcher calls --status every poll): same file (inode) and same bytes.
fi_keep="$TMP/index-keep"; cp "$INDEX" "$fi_keep"
fi_now="$(date +%s)"
fi_row() {  # fi_row <name> <session> <start>: a full 15-column row
  printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\t%s\t%s\thigh\toff\t-\t-\t-\t-\n' "$(date +%F)" "$1" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$2" "$3"
}
fi_status_keeps() {  # fi_status_keeps <label>: --status leaves the index file (inode) and its bytes alone
  local ino sum; ino="$(stat -c %i "$INDEX")"; sum="$(cksum <"$INDEX")"
  lane --status
  assert_exit 0 "$LAST_RC" "$1: --status exits 0"
  assert_eq "$(stat -c %i "$INDEX")" "$ino" "$1: the index is the same file"
  assert_eq "$(cksum <"$INDEX")" "$sum" "$1: the index has the same bytes"
}
fi_row fi-full fi-sess-1 "$fi_now" >"$INDEX"
fi_status_keeps 'every row has an id and 15 columns'
fi_row fi-noproof - "$fi_now" >>"$INDEX"
rm -f "$HOME_T/.claude/state/lanes/sessions/fi-noproof"
fi_status_keeps 'a row needs an id and none can be proven'
fi_row fi-proof - "$fi_now" >>"$INDEX"
printf 'fi-sess-2\t%s\t-\n' "$((fi_now + 1))" >"$HOME_T/.claude/state/lanes/sessions/fi-proof"
lane --status
assert_exit 0 "$LAST_RC" 'a provable id: --status exits 0'
assert_eq "$(awk -F'\t' '$2 == "fi-proof" {print $8}' "$INDEX")" fi-sess-2 'a row that needs an id and can be proven gets it'
assert_eq "$(awk -F'\t' '$2 == "fi-full" {print $8}' "$INDEX")" fi-sess-1 'the other rows keep their ids'
printf '%s\tfi-short\t%s\tsonnet\tsubscription\t%s\t%s\tfi-sess-3\t%s\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$fi_now" >>"$INDEX"
lane --status
assert_exit 0 "$LAST_RC" 'a short row: --status exits 0'
assert_eq "$(awk -F'\t' '$2 == "fi-short" {print NF}' "$INDEX")" 15 'a row with fewer than 15 columns is padded to 15'
assert_eq "$(awk -F'\t' '$2 == "fi-short" {print $8}' "$INDEX")" fi-sess-3 'the padded row keeps its id'
assert_eq "$(awk -F'\t' 'NF != 15' "$INDEX" | wc -l)" 0 'every row has 15 columns after the pad'
cp "$fi_keep" "$INDEX"; rm -f "$HOME_T/.claude/state/lanes/sessions"/fi-*

# --turn says whether the lane's last turn only answered a Monitor event (lane_watch.sh then does not wake the hub), from its transcript.
MON='<task-notification>\n<task-id>b1</task-id>\n<summary>Monitor event: \"download progress\"</summary>\n<event>10%</event>\n</task-notification>'
printf '{"type":"user","message":{"role":"user","content":"%s"}}\n{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"10 percent, still going."}]}}\n' "$MON" >"$PROJ/old-sess.jsonl"
lane --turn rl-lane
[ "$LAST_OUT" = monitor ] || fail "--turn on a Monitor tick answered without a question prints monitor, got: $LAST_OUT"; ok
printf '{"type":"user","message":{"role":"user","content":"merge it"}}\n{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"Merged."}]}}\n' >"$PROJ/old-sess.jsonl"
lane --turn rl-lane
[ "$LAST_OUT" = real ] || fail "--turn on a typed turn prints real, got: $LAST_OUT"; ok
lane --turn nobody
[ "$LAST_OUT" = '?' ] || fail "--turn for an unknown lane prints ?, got: $LAST_OUT"; ok
usage_rec 130000 >"$PROJ/old-sess.jsonl"

# --recycle --dry-run shows the steps in order and touches nothing.
reset_fake
lane --dry-run --recycle rl-lane
assert_exit 0 "$LAST_RC" '--recycle --dry-run exits 0'
n1="$(grep -n '1\. wait only for any dialog' <<<"$LAST_OUT" | cut -d: -f1)"; n2="$(grep -n '2\. send: Hub: your context is at 130K' <<<"$LAST_OUT" | cut -d: -f1)"
n3="$(grep -n '3\. wait for .*handoff.md to change' <<<"$LAST_OUT" | cut -d: -f1)"; n4="$(grep -n '4\. send: /clear' <<<"$LAST_OUT" | cut -d: -f1)"
n5="$(grep -n '5\. send: Hub: your context was cleared' <<<"$LAST_OUT" | cut -d: -f1)"; n6="$(grep -n '6\. append an index row' <<<"$LAST_OUT" | cut -d: -f1)"
[ -n "$n1" ] && [ "$n1" -lt "$n2" ] && [ "$n2" -lt "$n3" ] && [ "$n3" -lt "$n4" ] && [ "$n4" -lt "$n5" ] && [ "$n5" -lt "$n6" ] || fail "dry-run steps out of order: $LAST_OUT"; ok
assert_contains "$LAST_OUT" "Read $HAND/prompt.md, then $HAND/handoff.md" 'the re-prime reads prompt.md, then handoff.md'
assert_contains "$LAST_OUT" 'Standing rule: when a step finishes, start the next item in your queue at once. End a turn only with QUEUE EMPTY or BLOCKED' 'the re-prime carries the standing rule'
assert_contains "$LAST_OUT" 'A scratch folder is a fresh mktemp -d every time' 'the re-prime says a scratch folder is a fresh mktemp -d (job 310)'
assert_contains "$LAST_OUT" 'items N' 'the re-prime asks for items N on a finished line 1'
assert_contains "$LAST_OUT" '## Proof' 'the re-prime asks for a ## Proof section'
[ ! -e "$ST/sent.log" ] || fail '--dry-run typed into the window'; ok
[ ! -e "$HAND/handoff.md" ] || fail '--dry-run wrote handoff.md'; ok

# A reading that cannot be shown ("?") is never put to the lane as a size: it is told the reading is unavailable and the recycle was by hand.
printf '{"type":"user","message":{"role":"user","content":"hello"}}\n' >"$PROJ/old-sess.jsonl"
reset_fake
lane --ctx rl-lane
[ "$LAST_OUT" = '?' ] || fail "--ctx on a transcript with no usage record prints ?, got: $LAST_OUT"; ok
lane --dry-run --recycle rl-lane
assert_exit 0 "$LAST_RC" '--recycle --dry-run with an unreadable context exits 0 (a by-hand recycle still works)'
assert_contains "$LAST_OUT" 'your context reading is unavailable and I started this recycle by hand' 'the request says the reading is unavailable'
assert_not_contains "$LAST_OUT" 'your context is at ?' 'the request never says the context is at ?'
assert_contains "$LAST_OUT" '4. send: /clear' 'the by-hand recycle still goes on to clear the lane'
usage_rec 130000 >"$PROJ/old-sess.jsonl"

# A real recycle: hand-off request, handoff.md, /clear, re-prime, in that order; the index row follows the new session.
# 23 Oct: a session in the lane's folder that is not the lane's (the hub's own) was born meanwhile; the row must not take it.
reset_fake; rows_before="$(wc -l <"$INDEX")"
# The lane was started with two extra folders (lane.sh --add-dir, index column 15): the recycle's new row keeps them.
sed -i '/\trl-lane\t/ s/$/\t-\t-\t-\t\/x\/a:\/x\/b/' "$INDEX"
usage_rec 250000 >"$PROJ/hub-decoy.jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" '--recycle exits 0'
assert_contains "$LAST_OUT" 'recycled rl-lane' 'the recycle says what it did'
[ -s "$HAND/handoff.md" ] || fail 'handoff.md not written'; ok
mapfile -t sent <"$ST/sent.log"
[ "${#sent[@]}" = 3 ] || fail "expected 3 things typed into the lane, got ${#sent[@]}: ${sent[*]}"; ok
case "${sent[0]}" in *"writing $HAND/handoff.md"*) ok ;; *) fail "first message asks for handoff.md: ${sent[0]}" ;; esac
[ "${sent[1]}" = /clear ] || fail "second is /clear, got: ${sent[1]}"; ok
case "${sent[2]}" in *"Read $HAND/prompt.md, then $HAND/handoff.md"*) ok ;; *) fail "third is the re-prime: ${sent[2]}" ;; esac
[ "$(wc -l <"$INDEX")" = $((rows_before + 1)) ] || fail 'one new index row'; ok
last="$(tail -1 "$INDEX")"
IFS=$'\t' read -r _d iname _dir _m _b iprompt irep isid _st _eff _conn <<<"$last"
[ "$iname" = rl-lane ] && [ "$isid" = new-sess-1 ] || fail "index row names the new session: $last"; ok
[ "$(cut -f15 <<<"$last")" = "/x/a:/x/b" ] || fail "the recycle's new row keeps the extra folders (column 15): $last"; ok
rm -f "$PROJ/hub-decoy.jsonl"
[ "$iprompt" = "$HAND/prompt.md" ] && [ "$irep" = "$HAND/report.md" ] || fail "index row keeps prompt and report: $last"; ok
lane --ctx rl-lane
[ "$LAST_OUT" != 130 ] || fail '--ctx still reads the old transcript after the recycle'; ok
[ -d "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock" ] && fail 'recycle lock left behind'; ok
grep -q "recycled" "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log has no recycled row'; ok

# Issue 39 (25 Nov): the lane keeps the rules it started with (its system prompt survives /clear), so the re-prime names each rule part the
# lane loaded that was edited since: core.md here. A part the lane did not load (mail) and one that did not change (coop) are not named, and
# once told the lane is not told again until a later edit.
rlog_keep="$TMP/recycle-log-keep"; cp "$HOME_T/.claude/state/lanes/recycle.log" "$rlog_keep"; idx_keep="$TMP/index-rules-keep"; cp "$INDEX" "$idx_keep"   # the extra recycles must not count toward later tests
RULES_D="$TMP/rules"; RULES_F="$HOME_T/.claude/state/lanes/.rules/$(basename "$HAND").md"; mkdir -p "$RULES_D" "$(dirname "$RULES_F")"
for part in core mail coop; do echo "rules $part" >"$RULES_D/$part.md"; done
printf '%s\n' '<!-- lane rules parts loaded: core, coop; not loaded: mail (read ~/repos/hub/lane-rules/<part>.md if a rule of that kind seems missing) -->' 'body' >"$RULES_F"
touch -d '3 hours ago' "$RULES_D/coop.md"; touch -d '2 hours ago' "$RULES_F"; touch -d '1 hour ago' "$RULES_D/core.md" "$RULES_D/mail.md"
reset_fake; cur_for rl-lane
LANE_RULES_DIR="$RULES_D" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'rules changed: the recycle exits 0'
reprime="$(grep 'context was cleared' "$ST/sent.log" | tail -1)"
assert_contains "$reprime" "The hub changed rule file(s) after you started: $RULES_D/core.md." 'the re-prime names the rule part that changed'
assert_not_contains "$reprime" "$RULES_D/coop.md" 'a loaded part that did not change is not named'
assert_not_contains "$reprime" "$RULES_D/mail.md" 'a part the lane did not load is not named, even when edited'
assert_contains "$reprime" "Read $HAND/prompt.md, then $HAND/handoff.md" 'and the re-prime still reads prompt.md and handoff.md'
[ "$RULES_F" -nt "$RULES_D/core.md" ] || fail 'the lane rules file is stamped after the lane was told'; ok
reset_fake; cur_for rl-lane
LANE_RULES_DIR="$RULES_D" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
reprime="$(grep 'context was cleared' "$ST/sent.log" | tail -1)"
assert_not_contains "$reprime" 'The hub changed rule file' 'told once: the next recycle does not repeat it'
sleep 1; echo "rules core again" >"$RULES_D/core.md"
reset_fake; cur_for rl-lane
LANE_RULES_DIR="$RULES_D" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
reprime="$(grep 'context was cleared' "$ST/sent.log" | tail -1)"
assert_contains "$reprime" "$RULES_D/core.md" 'a later edit is named again'
rm -f "$RULES_F"
reset_fake; cur_for rl-lane
LANE_RULES_DIR="$RULES_D" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_not_contains "$(grep 'context was cleared' "$ST/sent.log" | tail -1)" 'The hub changed rule file' 'a lane with no composed rules file is told nothing'

cp "$rlog_keep" "$HOME_T/.claude/state/lanes/recycle.log"; cp "$idx_keep" "$INDEX"; rm -f "$HOME_T/.claude/state/lanes/recycle-stop-rl-lane"* 2>/dev/null || true
# Hand-off size: the first request states the limit; a long hand-off is taken as it is, with a row and a note in the re-prime. A second
# request cost a median 19 s on three recycles in four (472 measured, 23 Dec 2026).
size_keep="$TMP/index-size-keep"; cp "$INDEX" "$size_keep"
reprime_of() { grep 'context was cleared' "$ST/sent.log" | tail -1; }
typed() { wc -l <"$ST/sent.log" | tr -d ' '; }
reset_fake; cur_for rl-lane
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_contains "$(head -1 "$ST/sent.log")" 'under 4096 bytes' 'size: the first request states the default limit'
reset_fake; cur_for rl-lane
LANE_HANDOFF_MAX_BYTES=100 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'size (a) under the limit: exits 0'
assert_contains "$(head -1 "$ST/sent.log")" 'under 100 bytes' 'size (a): the first request states the limit in force'
assert_eq "$(typed)" 3 'size (a): request, /clear and re-prime only'
assert_not_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" HANDOFF-OVER 'size (a): no HANDOFF-OVER row'
assert_not_contains "$(reprime_of)" 'read all of it' 'size (a): the re-prime says nothing about the size'
reset_fake; cur_for rl-lane
LANE_HANDOFF_MAX_BYTES=100 FAKE_HANDOFF_BIG=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'size (b) over the limit: exits 0'
assert_eq "$(typed)" 3 'size (b): no second request'
grep -qx /clear "$ST/sent.log" || fail 'size (b): the clear happens'; ok
assert_eq "$(grep -c $'\tHANDOFF-OVER\t' "$HOME_T/.claude/state/lanes/recycle.log")" 1 'size (b): one HANDOFF-OVER row'
assert_contains "$LAST_OUT" 'taken as it is' 'size (b): one line on stderr'
assert_contains "$(reprime_of)" 'over the 100-byte limit' 'size (b): the re-prime says the hand-off is long'
assert_contains "$(reprime_of)" 'read all of it' 'size (b): and to read all of it'
assert_eq "$(stat -c %s "$HAND/handoff.md")" 311 'size (b): the hand-off is kept as written'
reset_fake; cur_for rl-lane
LANE_HANDOFF_MAX_BYTES=0 FAKE_HANDOFF_BIG=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'size (c) limit 0: exits 0'
assert_contains "$(head -1 "$ST/sent.log")" 'under 120 lines' 'size (c): with no byte limit the request keeps the line limit'
assert_not_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" HANDOFF-OVER 'size (c): no check'

cp "$size_keep" "$INDEX"; rm -f "$PROJ"/new-sess-*.jsonl

# Issue 326: a hand-off line that tells the next session to retry a refused action another way is marked at the top of handoff.md and in the
# re-prime. The lane is not asked for a second hand-off.
retry_check() { python3 -I "$(dirname "$SCRIPT")/handoff_retry_check.py" "$HAND/handoff.md" || true; }
# 27 Dec 2026: the recycle removes what the cleared session left in the lane's temp folder, and keeps what handoff.md names.
ltmp="$HOME_T/.claude/afa-lane-tmp-$(id -u)/rl-lane"
mkdir -p "$ltmp"; echo x >"$ltmp/tmp.forgotten"; echo x >"$ltmp/next"
reset_fake; cur_for rl-lane
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a recycle with leftovers succeeds'
[ ! -e "$ltmp/tmp.forgotten" ] || fail "the recycle removes a forgotten temp file (got: $LAST_OUT; $(cat "$HAND/leftovers.log" 2>/dev/null))"; ok
[ -e "$ltmp/next" ] || fail 'a temp file named like a word in handoff.md stays'; ok
reset_fake; cur_for rl-lane
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'retry (a) a clean hand-off: exits 0'
assert_eq "$(head -1 "$HAND/handoff.md")" '# handoff' 'retry (a): the hand-off is not touched'
assert_not_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" HANDOFF-RETRY 'retry (a): no HANDOFF-RETRY row'
assert_not_contains "$(reprime_of)" 'do not follow' 'retry (a): the re-prime says nothing'
reset_fake; cur_for rl-lane
FAKE_HANDOFF_RETRY=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'retry (b) a retry line: exits 0'
assert_eq "$(typed)" 3 'retry (b): no second request'
grep -qx /clear "$ST/sent.log" || fail 'retry (b): the clear happens'; ok
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'retry (b): the top of the hand-off names the line, counted after the warning'
assert_contains "$(head -1 "$HAND/handoff.md")" 'BLOCKED with its exact words' 'retry (b): and says what a refusal is'
assert_eq "$(sed -n 2p "$HAND/handoff.md")" '' 'retry (b): a blank line keeps the warning apart'
assert_contains "$(sed -n 5p "$HAND/handoff.md")" 'simple separate commands' 'retry (b): line 5 is the line meant'
assert_eq "$(retry_check | cut -d: -f1)" 5 'retry (b): the warning itself is not read as a retry line'
assert_contains "$(reprime_of)" 'do not follow line(s) 5' 'retry (b): the re-prime carries the warning'
assert_eq "$(grep -c $'\tHANDOFF-RETRY\t' "$HOME_T/.claude/state/lanes/recycle.log")" 1 'retry (b): one HANDOFF-RETRY row'
assert_contains "$LAST_OUT" 'another way past a refusal' 'retry (b): one line on stderr'
reset_fake; cur_for rl-lane
FAKE_HANDOFF_RETRY=wrap FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'retry (d) a wrapped instruction: exits 0'
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5-6' 'retry (d): both of its lines are named'
assert_contains "$(reprime_of)" 'do not follow line(s) 5-6' 'retry (d): and in the re-prime'
reset_fake; cur_for rl-lane
FAKE_HANDOFF_RETRY=marked FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'retry (e) a hand-off that kept an old warning: exits 0'
assert_eq "$(grep -c '^WARNING from lane.sh' "$HAND/handoff.md")" 1 'retry (e): the old warning is replaced, not stacked'
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'retry (e): the line number is right after the replacement'
reset_fake; cur_for rl-lane
LANE_HANDOFF_RETRY_CHECK=0 FAKE_HANDOFF_RETRY=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'retry (c) switched off: exits 0'
assert_eq "$(head -1 "$HAND/handoff.md")" '# handoff' 'retry (c): no check'
cp "$size_keep" "$INDEX"; rm -f "$PROJ"/new-sess-*.jsonl

# #275: a lane started in the repo folder that moved into a worktree before its recycle. After /clear its new transcript lands under the
# worktree's own folder. The recycle must still confirm the re-prime, find the new session and record it (3 failures on 6 Nov 2026).
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
WT="$HOME_T/.claude/projects/$(sed 's/[^A-Za-z0-9]/-/g' <<<"$TMP/worktrees/repo--topic")"
FAKE_PROJ_AFTER_CLEAR="$WT" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a lane that moved into a worktree recycles cleanly'
assert_contains "$LAST_OUT" 'recycled rl-lane' 'the worktree recycle says what it did'
assert_not_contains "$LAST_OUT" 'no new transcript' 'the new transcript is found under the worktree folder'
assert_not_contains "$LAST_OUT" 'did not reach it' 'the re-prime is confirmed from the worktree folder'
NEWS="$(cat "$ST/cur")"   # the fake counts /clear across the whole file, so the name is read, not assumed
[ -s "$WT/$NEWS.jsonl" ] || fail 'the fake lane wrote its new transcript under the worktree folder'; ok
[ "$(wc -l <"$INDEX")" = $((rows_before + 1)) ] || fail 'one new index row after the worktree recycle'; ok
[ "$(cut -f8 < <(tail -1 "$INDEX"))" = "$NEWS" ] || fail "the index row names the worktree session: $(tail -1 "$INDEX")"; ok
mapfile -t sent <"$ST/sent.log"
[ "${#sent[@]}" = 3 ] || fail "the re-prime is typed once, not retried after a confirmed send: ${sent[*]}"; ok
usage_rec 42000 >>"$WT/$NEWS.jsonl"
lane --ctx rl-lane
[ "$LAST_OUT" = 42 ] || fail "--ctx reads the session that lives under a worktree folder, got: $LAST_OUT"; ok
rm -rf "$WT"; sed -i '$d' "$INDEX"   # drop this test's row so the next test starts from the earlier recycle's state

# #275 point 2: a re-prime that does not land is typed again (twice at most) instead of failing the recycle for the hub to finish by hand.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_DROP_FIRST_REPRIME=1 LANE_SEND_CONFIRM_SECS=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a lost first re-prime is retried and the recycle succeeds'
assert_contains "$LAST_OUT" 'recycled rl-lane' 'the retried recycle says what it did'
[ "$(grep -c 'context was cleared' "$ST/sent.log")" = 2 ] || fail "the re-prime was typed twice (first lost, then retried): $(cat "$ST/sent.log")"; ok
grep -q $'\tREPRIME-RETRY\t' "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log names the retry'; ok
[ "$(wc -l <"$INDEX")" = $((rows_before + 1)) ] || fail 'one new index row after the retried re-prime'; ok
sed -i '$d' "$INDEX"
# Typed three times and never landed: the recycle fails and says so, with the message for the hub to send by hand.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_DROP_ALWAYS=1 LANE_SEND_CONFIRM_SECS=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a re-prime that never lands fails the recycle'
assert_contains "$LAST_OUT" 'did not reach it after 3 tries' 'the failure names the three tries'
[ "$(grep -c 'context was cleared' "$ST/sent.log")" = 3 ] || fail "three tries, no more: $(cat "$ST/sent.log")"; ok
[ "$(wc -l <"$INDEX")" = "$rows_before" ] || fail 'a failed recycle adds no index row'; ok

# Issue 89, step 1: a turn that starts after the hand-off and before /clear. A first run counts the looks at the pane up to the one made just
# before /clear is typed; the busy runs make exactly that look (and, for the second case, every later one) show a running turn.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'the normal recycle succeeds (calibration run)'
assert_not_contains "$LAST_OUT" 'a turn started after' 'the normal path does not wait'
# The last five looks before /clear is submitted, in order: idle after the hand-off, idle once more after the checks, the input line is
# empty, then (with "/clear" typed) no dialog, and no running turn.
SUBMIT_LOOK="$(cat "$ST/clear-cap")"
CLEAR_LOOK="$(( SUBMIT_LOOK - 4 ))"; FINAL_LOOK="$(( SUBMIT_LOOK - 3 ))"
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_BUSY_FROM="$CLEAR_LOOK" FAKE_BUSY_TO="$CLEAR_LOOK" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a lane busy at the second look is waited for and then cleared'
assert_contains "$LAST_OUT" 'a turn started after the hand-off was written; waiting' 'the second idle look ran and the recycle waited'
assert_contains "$(reprime_of)" 'A turn ran in your earlier session after handoff.md was written' 'the fresh session is told a late turn ran'
assert_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" $'rl-lane\tLATE-TURN\t' 'and the log has a LATE-TURN row'
assert_contains "$LAST_OUT" 'recycled rl-lane' 'the recycle goes on once the turn ended'
[ "$(grep -c '^/clear$' "$ST/sent.log")" = 1 ] || fail "one /clear typed after the wait: $(cat "$ST/sent.log")"; ok
sed -i '$d' "$INDEX"
# The hand-off is checked after that wait, just before /clear, so what the gap turn wrote is checked too.
reset_fake; cur_for rl-lane
FAKE_BUSY_REWRITE=1 FAKE_BUSY_FROM="$CLEAR_LOOK" FAKE_BUSY_TO="$CLEAR_LOOK" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a hand-off rewritten in the gap: the recycle succeeds'
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'and the rewritten hand-off is the one that was checked'
assert_contains "$(reprime_of)" 'do not follow line(s) 5' 'and the re-prime carries the warning'
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_BUSY_FROM="$CLEAR_LOOK" LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a lane that stays busy past the wait is not cleared'
assert_contains "$LAST_OUT" 'a turn started after the hand-off; the lane was NOT cleared' 'the failure says the lane was not cleared'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'no /clear queued behind a running turn'
[ "$(wc -l <"$INDEX")" = "$rows_before" ] || fail 'a refused recycle adds no index row'; ok

# Review of 23 Dec: the checks between the last idle look and /clear take time, and a turn can start during them or while "/clear" sits typed.
reset_fake; cur_for rl-lane
FAKE_BUSY_FROM="$FINAL_LOOK" FAKE_BUSY_TO="$FINAL_LOOK" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a turn that starts during the checks is waited for'
assert_contains "$LAST_OUT" 'a turn started after the hand-off' 'and the recycle says it waited'
assert_eq "$(grep -c '^/clear$' "$ST/sent.log")" 1 'one /clear after that wait'
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane
FAKE_BUSY_FROM="$SUBMIT_LOOK" FAKE_BUSY_TO="$SUBMIT_LOOK" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a turn that starts while /clear sits typed is waited for'
assert_contains "$LAST_OUT" 'a turn started after the hand-off' 'and the recycle says so'
grep -qx 'C-u' "$ST/keys.log" || fail 'the typed /clear is taken back out of the input line'; ok
assert_eq "$(grep -c '^/clear$' "$ST/sent.log")" 1 'and /clear is submitted once, after the turn'
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane
FAKE_BUSY_FROM="$SUBMIT_LOOK" LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a turn that starts while /clear sits typed and does not end: not cleared'
assert_contains "$LAST_OUT" 'the lane was NOT cleared' 'and it says so'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' '/clear is never submitted behind that turn'
reset_fake; cur_for rl-lane
FAKE_HANDOFF_RETRY=1 FAKE_BUSY_REWRITE=1 FAKE_BUSY_FROM="$SUBMIT_LOOK" FAKE_BUSY_TO="$SUBMIT_LOOK" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a hand-off rewritten by that late turn: the recycle succeeds'
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'and the rewritten hand-off is marked'
assert_eq "$(grep -c 'WARNING from lane.sh' "$HAND/handoff.md")" 1 'with one warning, not two'
assert_eq "$(grep -c $'\tHANDOFF-RETRY\t' "$HOME_T/.claude/state/lanes/recycle.log")" 1 'and one HANDOFF-RETRY row'
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane
FAKE_DRAFT=1 LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'typed words in the input line: not cleared'
assert_contains "$LAST_OUT" 'typed text' 'and it says why'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'no /clear is typed on top of them'
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"
# A hand-off rewritten with no turn on screen, at the last look and with /clear typed: the round starts over and checks the new text.
for look in "$FINAL_LOOK" "$SUBMIT_LOOK"; do
  reset_fake; cur_for rl-lane
  FAKE_BUSY_REWRITE=1 FAKE_BUSY_FROM="$look" FAKE_BUSY_TO="$(( look - 1 ))" LANE_RECYCLE_QUEUE_SECS=20 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
  assert_exit 0 "$LAST_RC" "a hand-off changed at look $look: the recycle succeeds"
  assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'and the changed text is the one that was checked'
  assert_eq "$(grep -c '^/clear$' "$ST/sent.log")" 1 'and /clear is submitted once'
  sed -i '$d' "$INDEX"
done
# An old warning with no blank line after it is taken out too; and when the marked copy cannot be written the numbers are not shifted.
reset_fake; cur_for rl-lane
FAKE_HANDOFF_RETRY=marked-tight FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_eq "$(grep -c 'WARNING from lane.sh' "$HAND/handoff.md")" 1 'an old warning with no blank line is replaced, not stacked'
assert_contains "$(head -1 "$HAND/handoff.md")" 'do not follow line(s) 5' 'and the numbers fit the marked file'
sed -i '$d' "$INDEX"
reset_fake; cur_for rl-lane; mkdir "$HAND/handoff.md.marked"
FAKE_HANDOFF_RETRY=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_contains "$(reprime_of)" 'do not follow line(s) 3' 'an unmarked file keeps its own line numbers in the re-prime'
rmdir "$HAND/handoff.md.marked"; sed -i '$d' "$INDEX"

# A recycle that is killed leaves a FAILED row, which the watcher reports (23 Dec, value-stop: "Terminated" in recycle.out, no row, 21 min idle).
reset_fake; cur_for rl-lane
HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" FAKE_PROJ="$PROJ" FAKE_HANDOFF="$HAND/handoff.md" LANE_RECYCLE_WAIT_SECS=60 \
  setsid bash "$SCRIPT" --recycle rl-lane >"$TMP/killed.out" 2>&1 &
kpid=$!
for _ in $(seq 1 200); do grep -q 'recycle line' "$ST/sent.log" 2>/dev/null && break; /bin/sleep 0.05; done
/bin/sleep 0.5
kill -TERM -- "-$kpid" 2>/dev/null || fail 'the recycle to kill was not running in its own group'
krc=0; wait "$kpid" || krc=$?
[ "$krc" != 0 ] || fail 'a killed recycle does not exit 0'; ok
assert_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log" 2>/dev/null)" $'rl-lane\tFAILED\tstopped by SIGTERM' 'recycle.log says it was stopped'
[ ! -d "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock" ] || fail 'and its lock is gone'; ok

# Killed while "/clear" sits typed: the text is taken back out of the input line. Killed after Enter: the row says the lane was cleared.
kill_at_hang() {  # <env assignment>: run a recycle, wait until the fake holds it, send SIGTERM to its group
  reset_fake; cur_for rl-lane; rm -f "$ST/hung" "$ST/keys.log"
  env "$1" HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" FAKE_PROJ="$PROJ" FAKE_HANDOFF="$HAND/handoff.md" FAKE_WRITE_HANDOFF=1 \
    setsid bash "$SCRIPT" --recycle rl-lane >"$TMP/killed.out" 2>&1 &
  kpid=$!
  for _ in $(seq 1 400); do [ -f "$ST/hung" ] && break; /bin/sleep 0.05; done
  [ -f "$ST/hung" ] || fail "the recycle never reached the hang ($1): $(cat "$TMP/killed.out")"
  kill -TERM -- "-$kpid" 2>/dev/null || fail 'the recycle to kill was not running in its own group'
  krc=0; wait "$kpid" || krc=$?
  [ "$krc" != 0 ] || fail "a killed recycle does not exit 0 ($1)"; ok
}
kill_at_hang FAKE_CLEAR_HANGS=1
assert_eq "$(tail -n 1 "$ST/keys.log")" C-u 'the typed /clear is taken back out when the recycle is killed'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'and it was never submitted'
assert_contains "$(tail -n 1 "$HOME_T/.claude/state/lanes/recycle.log")" 'the lane was NOT cleared' 'and the row says so'
kill_at_hang FAKE_CAPTURE_HANGS=1
assert_contains "$(tail -n 1 "$HOME_T/.claude/state/lanes/recycle.log")" 'stopped by SIGTERM after /clear was submitted' 'killed after Enter: the row says what happened'
assert_not_contains "$(cat "$ST/keys.log")" C-u 'and nothing is erased'
# A command that fails on its own, not a signal and not a refusal, still writes the row.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_CAPTURE_DIES=1 FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
[ "$LAST_RC" != 0 ] || fail 'a recycle whose command failed does not exit 0'; ok
assert_contains "$(tail -n 1 "$HOME_T/.claude/state/lanes/recycle.log")" 'the recycle ended on its own' 'a failed command leaves a FAILED row'
assert_contains "$(tail -n 1 "$HOME_T/.claude/state/lanes/recycle.log")" 'after /clear was submitted' 'that says where it stopped'
[ ! -d "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock" ] || fail 'and its lock is gone'; ok

# Issue 89, steps 2 and 3: the lane has a SessionStart record (FAKE_HOOK). Normal path: no extra rows, the re-prime is typed once.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_HOOK=1 FAKE_SESS_FILE="$HOME_T/.claude/state/lanes/sessions/rl-lane" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a hooked lane recycles cleanly'
RL="$HOME_T/.claude/state/lanes/recycle.log"
grep -q $'\trecycled\t' "$RL" || fail 'recycled row written'; ok
! grep -q 'REPRIME-OLD-SESSION\|REPRIME-RETRY' "$RL" || fail 'the normal path writes no REPRIME rows'; ok
[ "$(grep -c 'context was cleared' "$ST/sent.log")" = 1 ] || fail 'the re-prime is typed once on the normal path'; ok
sed -i '$d' "$INDEX"
# The first re-prime lands in the old session: one REPRIME-OLD-SESSION row, one more typing, success because the second lands in the new one.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_REPRIME_OLD=1 FAKE_HOOK=1 FAKE_SESS_FILE="$HOME_T/.claude/state/lanes/sessions/rl-lane" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 0 "$LAST_RC" 'a re-prime that landed in the old session is typed again and the recycle succeeds'
[ "$(grep -c 'REPRIME-OLD-SESSION' "$RL")" = 1 ] || fail "one REPRIME-OLD-SESSION row: $(cat "$RL")"; ok
[ "$(grep -c 'context was cleared' "$ST/sent.log")" = 2 ] || fail "the re-prime was typed twice, no more: $(cat "$ST/sent.log")"; ok
grep -q 'the re-prime landed in the old session' "$RL" || fail 'the row says what happened'; ok
[ "$(wc -l <"$INDEX")" = $((rows_before + 1)) ] || fail 'one new index row'; ok
sed -i '$d' "$INDEX"
# It lands in the old session both times: the recycle fails and says so; no "recycled" row.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_REPRIME_OLD=always FAKE_HOOK=1 FAKE_SESS_FILE="$HOME_T/.claude/state/lanes/sessions/rl-lane" FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a re-prime that keeps landing in the old session fails the recycle'
assert_contains "$LAST_OUT" 'the re-prime reached the old session' 'the failure names the old session'
[ "$(grep -c 'REPRIME-OLD-SESSION' "$RL")" = 1 ] || fail 'one REPRIME-OLD-SESSION row, then the failure'; ok
! grep -q $'\trecycled\t' "$RL" || fail 'no recycled row after a failed re-prime'; ok
[ "$(wc -l <"$INDEX")" = "$rows_before" ] || fail 'a failed recycle adds no index row'; ok
rm -f "$HOME_T/.claude/state/lanes/sessions/rl-lane"

# A lane that never writes handoff.md is NOT cleared.
reset_fake; cur_for rl-lane; rows_before="$(wc -l <"$INDEX")"
FAKE_WRITE_HANDOFF=0 LANE_RECYCLE_WAIT_SECS=2 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'no handoff.md: the recycle fails'
assert_contains "$LAST_OUT" 'NOT cleared' 'the failure says the lane kept its context'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'no /clear without a handoff.md'
[ "$(wc -l <"$INDEX")" = "$rows_before" ] || fail 'a failed recycle adds no index row'; ok
grep -q $'\tFAILED\t' "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log has no FAILED row'; ok
[ -d "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock" ] && fail 'recycle lock left behind after a failure'; ok

# An old handoff.md from before does not count: it has to change.
reset_fake; cur_for rl-lane; echo "old hand-off" >"$HAND/handoff.md"; touch -d '-1 hour' "$HAND/handoff.md"
FAKE_WRITE_HANDOFF=0 LANE_RECYCLE_WAIT_SECS=2 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a stale handoff.md does not stand in for a new one'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'no /clear on a stale handoff.md'

# A lane mid-turn (spinner) is asked at once, not waited for: a long turn would outrun the backstop (21 Oct, one 15-minute turn went 120K to
# 168K and compacted, while the old recycle waited 300s for an idle that never came). It finishes the step in hand and writes handoff.md.
reset_fake; cur_for rl-lane; printf '%s\n' '⏺ Reading' '✻ Thinking… (12s · esc to interrupt)' '❯ ' >"$ST/pane"
FAKE_WRITE_HANDOFF=1 FAKE_IDLE_AFTER=1 LANE_RECYCLE_IDLE_SECS=2 lane --recycle rl-lane
[ "$LAST_RC" = 0 ] || fail "mid-turn recycle failed: $LAST_OUT"; ok
assert_exit 0 "$LAST_RC" 'a lane in the middle of a turn is recycled without waiting for the turn to end'
mapfile -t sent <"$ST/sent.log"
case "${sent[0]}" in *"writing $HAND/handoff.md"*) ok ;; *) fail "the hand-off request was typed into the working lane: ${sent[0]}" ;; esac
assert_contains "${sent[0]}" 'Finish only the step in hand' 'the request says to finish only the step in hand'
assert_contains "${sent[0]}" 'start no new step' 'the request says to start no new step'
assert_contains "${sent[0]}" 'very next action' 'the request makes the hand-off the very next action'
assert_contains "${sent[0]}" 'ready to recycle' 'the request asks the lane to stop and say ready'
assert_contains "${sent[0]}" 'recycle line of 100K' "the request names the lane's own line"
# A dialog on screen holds the request back (typing would answer it) and the lane is left alone.
reset_fake; cur_for rl-lane; printf '%s\n' 'Do you want to proceed?' '❯ 1. Yes' 'Esc to cancel' >"$ST/pane"
FAKE_WRITE_HANDOFF=1 LANE_RECYCLE_IDLE_SECS=2 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a lane stuck on a dialog is not recycled'
assert_contains "$LAST_OUT" 'dialog' 'the failure names the dialog'
[ ! -e "$ST/sent.log" ] || fail 'typed into a lane that was on a dialog'; ok
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"

# --send (which --recycle uses) looks for a dialog before typing and before each Enter, so its keys never answer a permission prompt.
reset_fake; cur_for rl-lane; printf '%s\n' 'Do you want to proceed?' '❯ 1. Yes' 'Esc to cancel' >"$ST/pane"
lane --send rl-lane 'hello 1'
assert_exit 1 "$LAST_RC" '--send to a lane on a dialog is refused'
assert_contains "$LAST_OUT" 'NOT SENT' 'the refusal says nothing was sent'
[ ! -e "$ST/sent.log" ] && [ ! -s "$ST/pending" ] || fail 'keys were typed into a dialog'; ok
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"

# The Blast Radius "Run it?" dialog shows none of Claude Code's own phrases: --send and --recycle must still see it (issue 129).
reset_fake; cur_for rl-lane; printf '%s\n' 'Blast Radius stopped a command before it ran' '  rm -rf /tmp/proof' '  1. Hold, ask me again' '  2. Run it' '  3. Other' >"$ST/pane"
lane --send rl-lane 'hello blast'
assert_exit 1 "$LAST_RC" '--send to a lane on the Blast Radius dialog is refused'
assert_contains "$LAST_OUT" 'NOT SENT' 'the Blast Radius refusal says nothing was sent'
[ ! -e "$ST/sent.log" ] && [ ! -s "$ST/pending" ] || fail 'keys were typed into the Blast Radius dialog'; ok
FAKE_WRITE_HANDOFF=1 LANE_RECYCLE_IDLE_SECS=2 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a lane on the Blast Radius dialog is not recycled'
[ ! -e "$ST/sent.log" ] || fail 'recycle typed into the Blast Radius dialog'; ok
printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"

# Each lane has its own line, kept in a twelfth index column across a recycle. A first recycle after a long run keeps it; one within 20
# minutes of the lane's start or last recycle means its working set outgrew the line, so the next line is 20K higher (never above
# 0.84 x the window cap - 40K = 128K).
rk_last() { tail -1 "$INDEX" | cut -f12; }
printf '%s\trk-lane\t%s\tsonnet\tsubscription\t%s\t%s\tsess-rk\t%s\thigh\toff\t90\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$(( $(date +%s) - 7200 ))" >>"$INDEX"
lane --recycle-point rk-lane; [ "$LAST_OUT" = 90 ] || fail "--recycle-point reads 90, got $LAST_OUT"; ok
lane --dry-run --recycle rk-lane
assert_contains "$LAST_OUT" 'recycle line 90K' 'the dry run shows the line the new row will carry'
lane --dry-run --recycle-at 140 --recycle rk-lane
assert_contains "$LAST_OUT" 'recycle line 140K' '--recycle-at before --recycle sets the line the new row carries'
lane --dry-run --recycle-at 160 --recycle rk-lane
assert_exit 1 "$LAST_RC" '160K on a lane with the connectors off is refused'
assert_contains "$LAST_OUT" 'only for lanes with the connectors on' 'the refusal says why (rk-lane has them off)'
printf '%s\trk-old\t%s\tsonnet\tsubscription\t%s\t%s\tsess-old2\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --dry-run --recycle rk-old
assert_contains "$LAST_OUT" 'recycle line 100K' 'a row without the column shows the default line'
printf '%s\trk-fast\t%s\tsonnet\tsubscription\t%s\t%s\tsess-fast\t%s\thigh\toff\t100\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$(( $(date +%s) - 300 ))" >>"$INDEX"
cp "$PROJ/old-sess.jsonl" "$PROJ/sess-fast.jsonl"; cp "$PROJ/old-sess.jsonl" "$PROJ/sess-rk.jsonl"
reset_fake; cp "$PROJ/old-sess.jsonl" "$PROJ/sess-fast.jsonl" 2>/dev/null || true
echo sess-fast >"$ST/cur"
FAKE_WRITE_HANDOFF=1 lane --recycle rk-fast
[ "$LAST_RC" = 0 ] || fail "fast refill: $LAST_OUT"
assert_exit 0 "$LAST_RC" 'a fast refill is recycled'
[ "$(rk_last)" = 120 ] || fail "a recycle 5 minutes after the lane's start raises its line 100K -> 120K, got: $(rk_last)"; ok
assert_contains "$LAST_OUT" 'line 120K' 'the recycle says the new line'
# the new row's st is now, so an immediate second recycle goes up again, to the ceiling and no further
reset_fake; echo "$(cut -f8 "$INDEX" | tail -1)" >"$ST/cur"; cp "$PROJ/old-sess.jsonl" "$PROJ/$(cat "$ST/cur").jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle rk-fast
[ "$(rk_last)" = 128 ] || fail "the line stops at 128K (0.84 x 200K - 40K), got: $(rk_last); the recycle exited $LAST_RC and said: $(printf '%s' "$LAST_OUT" | head -c 400 | tr '\n' ' ')"; ok
reset_fake; echo "$(cut -f8 "$INDEX" | tail -1)" >"$ST/cur"; cp "$PROJ/old-sess.jsonl" "$PROJ/$(cat "$ST/cur").jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle rk-fast
[ "$(rk_last)" = 128 ] || fail "a line already at the ceiling stays there, got: $(rk_last)"; ok
reset_fake; echo sess-rk >"$ST/cur"
FAKE_WRITE_HANDOFF=1 lane --recycle rk-lane
[ "$(rk_last)" = 90 ] || fail "a lane that ran for two hours keeps its line (90K), got: $(rk_last)"; ok

# Issue 34: 32 recycles across 8 lanes in a week, because a lane's line was set without looking at what the lane holds the moment it
# starts (a median of 64K, up to 121K). A recycle now reads the first turn of the session it clears and gives the new row at least
# that plus the 50K of working room, up to a ceiling that depends on the window the lane's process was started with.
WIN="$HOME_T/.claude/state/lanes"
mrow() {  # mrow <name> <connectors on|off> <stored line or -> <now-tokens> <start-tokens> [seconds since start: 7200] [window file: none]
  local line=""; [ "$3" = - ] || line="$(printf '\t%s' "$3")"
  printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsess-%s\t%s\thigh\t%s%s\n' "$(date +%F)" "$1" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$1" "$(( $(date +%s) - ${6:-7200} ))" "$2" "$line" >>"$INDEX"
  usage_rec "$4" "$5" >"$PROJ/sess-$1.jsonl"
  rm -f "$WIN/.window-$1"; [ -z "${7:-}" ] || echo "$7" >"$WIN/.window-$1"
}
dry_line() {  # dry_line <name> [lane.sh options]: the line a recycle of that lane would give its new row
  local n="$1"; shift
  lane --dry-run "$@" --recycle "$n"
  sed -n 's/.*recycle line \([0-9]*\)K.*/\1/p' <<<"$LAST_OUT" | head -1
}
is_line() {  # is_line <want> <what> <dry_line arguments...>
  local want="$1" what="$2" got; shift 2
  got="$(dry_line "$@")"
  [ "$got" = "$want" ] || fail "$what: wanted ${want}K, got: ${got:-nothing} ($LAST_OUT)"; ok
}
mrow m-room on 127 150000 64000 7200 200000
is_line 127 'a start load of 64K plus 50K is under a 127K line, so the line stays' m-room
mrow m-conn on 127 150000 100000 7200 200000
is_line 150 'a connector lane that starts at 100K gets 150K, not 127K' m-conn
mrow m-big on 127 160000 121000 7200 200000
is_line 165 'a start load of 121K stops at the 165K a connector lane may carry' m-big
mrow m-off off 100 140000 121000 7200 200000
is_line 150 'without connectors the measured line stops at 150K, as a line set by hand does' m-off
mrow m-plain off 100 110000 70000 7200 200000
is_line 120 'a plain lane that starts at 70K gets 120K' m-plain
# Issue 83, item 4: the project's instruction file is read again for each working copy a lane steps into, so the line gets 5K more for each other working copy the prompt names.
printf 'Work in .worktrees/proj--one, then .worktrees/proj--two (again .worktrees/proj--two) and .worktrees/proj--three.\n' >"$HAND/copies-prompt.md"
mrow m-copies off 100 110000 64000 7200 200000
sed -i "/	m-copies	/s#$HAND/prompt.md#$HAND/copies-prompt.md#" "$INDEX"
is_line 129 'a start load of 64K plus 50K plus three named working copies at 5K each is 129K' m-copies
mrow m-nocopies off 100 110000 64000 7200 200000
is_line 114 'the same lane with a prompt that names no working copy gets 114K' m-nocopies
mrow m-nocol off - 110000 70000 7200 200000
is_line 120 'a row with no stored line is measured from its default' m-nocol
# The process compacts by itself at about 0.84 of the window it was STARTED with, and /clear keeps the process: the line stays under it.
mrow m-sixty off 60 70000 64000 7200 150000
is_line 114 'a lane started at 60K that holds 64K at its first turn gets 114K (its 150000 window allows 123K)' m-sixty
mrow m-sixty-big off 60 100000 90000 7200 150000
is_line 123 'the same lane with a 90K start load stops at 123K, under where its 150000 window compacts' m-sixty-big
mrow m-forty off 40 70000 64000 7200 120000
is_line 99 'a lane started at 40K (a 120000 window) stops at 99K' m-forty
mrow m-high on 160 150000 64000 7200 170000
is_line 160 'a ceiling below the line the lane already has never lowers it' m-high
# A lane started before the window was recorded keeps the old ceiling.
mrow m-unknown on 100 150000 121000
is_line 128 'with no window on record the line stops at the old 128K' m-unknown
echo junk >"$WIN/.window-m-unknown"
is_line 128 'an unreadable window record counts as none' m-unknown
echo 900000 >"$WIN/.window-m-unknown"
is_line 128 'a window record above the cap counts as none' m-unknown
# --recycle-at is the hub naming the line: nothing is measured over it.
mrow m-hand on 127 160000 121000 7200 200000
is_line 140 'a line named with --recycle-at is kept as named' m-hand --recycle-at 140
# No transcript, or one with no usable first turn, changes nothing.
mrow m-blank on 127 150000 100000 7200 200000; rm -f "$PROJ/sess-m-blank.jsonl"
is_line 127 'a lane with no transcript keeps its line' m-blank
mrow m-side off 100 110000 70000 7200 200000
{ printf '{"type":"assistant","isSidechain":true,"message":{"usage":{"input_tokens":140000}}}\n'
  printf '{"type":"assistant","message":{"model":"<synthetic>","usage":{"input_tokens":0}}}\n'
  printf 'not json\n'
  usage_rec 110000 76000; } >"$PROJ/sess-m-side.jsonl"
is_line 126 'a helper record, an empty record and a broken line are passed over for the first real turn (76K)' m-side
# The 20K raise for a lane recycled within 20 minutes of its start still applies, and takes the larger of the two.
mrow m-fast off 100 130000 20000 300 200000
is_line 120 'a fast refill with a small start load still goes up 20K' m-fast
mrow m-fast-big off 100 130000 80000 300 200000
is_line 130 'a fast refill with an 80K start load takes the measured 130K, not 120K' m-fast-big
mrow m-fast-top off 140 149000 20000 300 200000
is_line 150 'a fast refill stops at the ceiling for its window (150K), no longer at 128K' m-fast-top
mrow m-fast-conn on 150 160000 20000 300 200000
is_line 165 'and at 165K with the connectors on' m-fast-conn
# A real recycle writes the measured line into the new row and names the start load in its message and its log row.
reset_fake
printf '%s\trk-lane\t%s\tsonnet\tsubscription\t%s\t%s\tsess-meas\t%s\thigh\toff\t90\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" "$(( $(date +%s) - 7200 ))" >>"$INDEX"
usage_rec 95000 60000 >"$PROJ/sess-meas.jsonl"; echo sess-meas >"$ST/cur"; echo 200000 >"$WIN/.window-rk-lane"
FAKE_WRITE_HANDOFF=1 lane --recycle rk-lane
assert_exit 0 "$LAST_RC" 'a lane with a measured start load is recycled'
[ "$(rk_last)" = 110 ] || fail "the new row carries 60K + 50K = 110K, got: $(rk_last) ($LAST_OUT)"; ok
assert_contains "$LAST_OUT" 'line 110K, start load 60K' 'the recycle says the line and the start load it came from'
assert_contains "$(cat "$WIN/recycle.log")" 'line 110K, start load 60K' 'the log row carries both numbers'
[ "$(cat "$WIN/.window-rk-lane")" = 200000 ] || fail 'a recycle leaves the window record alone (the process is the same one)'; ok
rm -f "$WIN/.window-rk-lane"

qreset() {  # a fresh q-lane row on old-sess (a recycle moves the lane's row to the new session) and an old transcript with no queue ops
  reset_fake; usage_rec 130000 >"$PROJ/old-sess.jsonl"; add_row q-lane subscription old-sess
}
# 25 Oct, pokeys-site: input queued in the lane (typed mid-turn) survived /clear and reached the FRESH session, which wrote handoff.md and
# stopped, under its line, with nothing to recycle it. A recycle now makes sure nothing is queued before it types /clear.
qreset
FAKE_QUEUE=run FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'queued input that runs by itself lets the recycle go on'
assert_not_contains "$(cat "$ST/keys.log" 2>/dev/null)" Escape 'input that ran by itself is not popped with Escape'
mapfile -t sent <"$ST/sent.log"; [ "${#sent[@]}" = 3 ] || fail "a drained queue still gives 3 typed messages, got ${#sent[@]}"; ok

qreset
FAKE_QUEUE=stuck LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'queued input that does not run is popped with Escape, then the recycle goes on'
assert_contains "$(cat "$ST/keys.log")" Escape 'Escape is pressed for stuck queued input'
assert_contains "$(cat "$ST/keys.log")" C-u 'the input line is cleared after Escape'
esc="$(grep -n '^Escape$' "$ST/keys.log" | head -1 | cut -d: -f1)"; cm="$(grep -c '^C-m$' "$ST/keys.log")"
[ -n "$esc" ] && [ "$cm" -ge 3 ] || fail "keys: Escape before the Enter that sends /clear ($esc, $cm Enters)"; ok
mapfile -t sent <"$ST/sent.log"; [ "${sent[1]}" = /clear ] || fail "/clear follows the drain, got: ${sent[1]}"; ok

qreset
FAKE_QUEUE=stubborn LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 1 "$LAST_RC" 'input that cannot be cleared fails the recycle'
assert_contains "$LAST_OUT" 'still queued' 'the failure says input is still queued'
assert_contains "$LAST_OUT" 'NOT cleared' 'the failure says the lane kept its context'
assert_not_contains "$(cat "$ST/sent.log")" '/clear' 'no /clear while input is queued'
grep -q $'\tFAILED\t' "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log has a FAILED row for the stuck queue'; ok
[ -d "$HOME_T/.claude/state/lanes/.recycle-q-lane.lock" ] && fail 'recycle lock left behind after a stuck queue'; ok
qreset

basepane() { printf '%s\n' '⏺ Merged.' '✻ Worked for 4m 2s · done 1:05 PM' '❯ ' >"$ST/pane"; rm -f "$ST/typed-pane"; }
basepane  # the stuck and stubborn runs above leave a pane with typed text

# 29 Oct, job-leads-sweep: the log replay said 2 inputs were queued, the lane was idle and its box held only Claude Code's dim suggestion,
# and every recycle failed. A lane idle through the whole wait with no normal-colour text in the input line has nothing queued: log it, go on.
qreset
FAKE_QUEUE=stale LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'an idle lane with only a dim suggestion in its box is recycled although the replay counts one queued input'
assert_not_contains "$(cat "$ST/keys.log" 2>/dev/null)" Escape 'a stale count is not answered with Escape'
assert_not_contains "$(cat "$ST/keys.log" 2>/dev/null)" C-u 'a stale count does not clear the input line'
assert_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" $'q-lane\tSTALE-QUEUE\t' 'recycle.log has a STALE-QUEUE row'
assert_contains "$LAST_OUT" 'treating the count as stale' 'the stale count is said on stderr'
mapfile -t sent <"$ST/sent.log"; [ "${#sent[@]}" = 3 ] || fail "a stale count still gives 3 typed messages, got ${#sent[@]}"; ok
[ "${sent[1]}" = /clear ] || fail "/clear is typed after the stale count, got: ${sent[1]}"; ok
basepane

# Real typed text in the box is still popped: Escape, then C-u (the stuck run above), and a stubborn one still fails.
qreset
FAKE_QUEUE=stuck LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'typed text in the box is still popped'
assert_contains "$(cat "$ST/keys.log")" Escape 'Escape is still pressed for typed text'
assert_not_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" STALE-QUEUE 'typed text is not a stale count'
basepane

# The previous handoff.md is kept as handoff-prev<N>.md before the request (handoff-prev.md counts as 1), newest 5 kept.
qreset; echo "first handoff" >"$HAND/handoff.md"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a recycle with an old handoff.md'
[ "$(cat "$HAND/handoff-prev1.md" 2>/dev/null || cat "$HAND/handoff-prev2.md" 2>/dev/null)" = "first handoff" ] || fail 'the old handoff.md is kept as a handoff-prev file'; ok
qreset; for i in 2 3 4 5 6 7 8; do echo "prev $i" >"$HAND/handoff-prev$i.md"; touch -d "-$((10 - i)) hours" "$HAND/handoff-prev$i.md"; done
echo "prev 1" >"$HAND/handoff-prev.md"; touch -d '-9 hours' "$HAND/handoff-prev.md"; echo "current handoff" >"$HAND/handoff.md"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a recycle with many handoff-prev files'
[ "$(cat "$HAND/handoff-prev9.md")" = "current handoff" ] || fail "the handoff being replaced becomes handoff-prev9.md (one past the highest), got: $(ls "$HAND")"; ok
[ "$(ls "$HAND"/handoff-prev*.md | wc -l)" = 5 ] || fail "only the newest 5 handoff-prev files are kept, got: $(ls "$HAND")"; ok
[ -e "$HAND/handoff-prev9.md" ] && [ -e "$HAND/handoff-prev8.md" ] && [ -e "$HAND/handoff-prev5.md" ] && [ ! -e "$HAND/handoff-prev4.md" ] || fail "the oldest are the ones dropped: $(ls "$HAND")"; ok
qreset; echo "keep me" >"$HAND/handoff-prev3.md"; rm -f "$HAND/handoff.md"
FAKE_WRITE_HANDOFF=1 LANE_HANDOFF_PREV_KEEP=2 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a first recycle with no handoff.md yet'
[ ! -e "$HAND/handoff-prev4.md" ] || fail 'no handoff-prev made from a handoff.md that did not exist'; ok

# Three recycles in a row: each replaced handoff.md lands in a new number (1, 2, 3), none is overwritten (29 Oct: the max reset to 0 each time).
qreset
for n in one two three; do
  echo "handoff $n" >"$HAND/handoff.md"
  FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
  assert_exit 0 "$LAST_RC" "recycle with handoff $n"
  cur_for q-lane
done
cat "$HAND"/handoff-prev*.md | tr '\n' ' ' | grep -q 'handoff one .*handoff two ' || fail "handoff one and two both kept: $(ls "$HAND")"; ok
[ "$(ls "$HAND"/handoff-prev*.md | wc -l)" = 3 ] || fail "three recycles leave three handoff-prev files, got: $(ls "$HAND")"; ok

# The request asks for a handoff a fresh session can use alone, and the re-prime sends it to prompt.md and handoff.md only.
qreset
lane --dry-run --recycle q-lane
assert_contains "$LAST_OUT" 'the next concrete step' 'the handoff request asks for the next concrete step'
assert_contains "$LAST_OUT" 'what is in flight' 'the handoff request asks for what is in flight'
assert_contains "$LAST_OUT" 'what to re-arm' 'the handoff request asks for what to re-arm'
assert_contains "$LAST_OUT" 'do not send the next session to read it' 'the request keeps handoff-prev out of the next session'
assert_contains "$LAST_OUT" 'ignore it' 'the re-prime tells a fresh session to ignore a leftover request'
assert_contains "$LAST_OUT" '1b. keep the current handoff.md' 'the dry run shows the rotation step'
assert_contains "$LAST_OUT" '3b. make sure no input is queued' 'the dry run shows the queue step'

# Headless lanes have no window to recycle; a recycle already running blocks a second.
lane --recycle cx-lane
assert_exit 1 "$LAST_RC" 'a Codex lane is refused'
assert_contains "$LAST_OUT" 'headless' 'the refusal says why'
# 26 Oct: --recycle judged headless by any out.log in the lane's folder, so a folder with a leftover log from an earlier headless run
# refused a lane that is an interactive window now. Only the newest index row's engine decides.
printf 'finished long ago\nexit 0\n' >"$HAND/out.log"
lane --dry-run --recycle rl-lane
assert_exit 0 "$LAST_RC" 'an interactive lane is recycled although its folder holds a stale out.log'
assert_not_contains "$LAST_OUT" 'headless' 'and is not called headless'
rm -f "$HAND/out.log"
printf '%s\teng-lane\t%s\tsonnet\tcodex\t%s\t%s\tsess-eng\t-\t-\t-\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --dry-run --recycle eng-lane
assert_exit 1 "$LAST_RC" 'a lane whose newest row is codex is still refused'
add_row eng-lane subscription old-sess
lane --dry-run --recycle eng-lane
assert_exit 0 "$LAST_RC" 'the newest row wins: a codex row followed by an interactive row of the same name is recycled'

# 26 Oct: connector lanes start near 77K, so the 100K default left them 23K of room and they recycled every few turns. With the connectors
# on, the default line is the start load plus 50K of working room (127K); a line stored in the row (--recycle-at, or a thrash raise) wins.
printf '%s\tconn-lane\t%s\tsonnet\tsubscription\t%s\t%s\tsess-conn\t-\thigh\ton\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --recycle-point conn-lane; [ "$LAST_OUT" = 127 ] || fail "a connector lane with no stored line gets 77K + 50K = 127K, got: $LAST_OUT"; ok
LANE_CONNECTOR_START_K=80 LANE_WORKING_ROOM_K=40 lane --recycle-point conn-lane; [ "$LAST_OUT" = 120 ] || fail "the start load and the room are the two numbers, got: $LAST_OUT"; ok
printf '%s\tconn-set\t%s\tsonnet\tsubscription\t%s\t%s\tsess-cs\t-\thigh\ton\t90\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --recycle-point conn-set; [ "$LAST_OUT" = 90 ] || fail "a stored line wins over the connector default, got: $LAST_OUT"; ok
printf '%s\tconn-off\t%s\tsonnet\tsubscription\t%s\t%s\tsess-co\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --recycle-point conn-off; [ "$LAST_OUT" = 100 ] || fail "a lane without connectors keeps 100K, got: $LAST_OUT"; ok
lane --dry-run --recycle conn-lane
assert_contains "$LAST_OUT" 'recycle line 127K' 'the recycle dry run shows the connector line for the new row'
printf '%s\tconn-high\t%s\tsonnet\tsubscription\t%s\t%s\tsess-ch\t-\thigh\ton\t160\n' "$(date +%F)" "$REPO" "$HAND/prompt.md" "$HAND/report.md" >>"$INDEX"
lane --recycle-point conn-high; [ "$LAST_OUT" = 160 ] || fail "a connector lane's stored line above 150 is kept, got: $LAST_OUT"; ok
lane --dry-run --recycle-at 165 --recycle conn-high
assert_contains "$LAST_OUT" 'recycle line 165K' 'a connector lane may be given a line above 150 with --recycle-at'
lane --dry-run --recycle-at 166 --recycle conn-high
assert_exit 1 "$LAST_RC" 'a line above 165K is refused even with the connectors on'
lane --dry-run --recycle conn-high
assert_contains "$LAST_OUT" 'recycle line 160K' 'the recycle carries a connector lane line above 150 into the new row'

reset_fake; cur_for rl-lane; mkdir -p "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock"
FAKE_WRITE_HANDOFF=1 lane --recycle rl-lane
assert_exit 1 "$LAST_RC" 'a second recycle of the same lane is refused'
assert_contains "$LAST_OUT" 'already being recycled' 'the refusal names the lock'
rmdir "$HOME_T/.claude/state/lanes/.recycle-rl-lane.lock"
lane --recycle nobody
assert_exit 1 "$LAST_RC" 'an unknown lane is refused'

# Model policy at a recycle (his rule, 22 Oct 8 PM: ten lanes ran on Opus all day, only one was entitled; the tier was checked at start only).
# Right after the /clear and before the re-prime the lane goes back to sonnet, unless it is a site-model lane or its row holds a reason.
# A mail lane is always sonnet.
USERSET="$HOME_T/.claude/settings.json"
printf '{\n  "theme": "dark"\n}\n' >"$USERSET"
SITE_P="$HAND/site-prompt.md"; echo 'Fit the photos in data/sites/example-01' >"$SITE_P"
pol_row() {  # pol_row <name> <model> <prompt> <reason or ->
  printf '%s\t%s\t%s\t%s\tsubscription\t%s\t%s\told-sess\t-\thigh\toff\t-\t%s\n' "$(date +%F)" "$1" "$REPO" "$2" "$3" "$HAND/report.md" "$4" >>"$INDEX"
}
pol_model() { tail -1 "$INDEX" | cut -f4; }
pol_ent() { tail -1 "$INDEX" | cut -f13; }
pol_row pol-opus opus "$HAND/prompt.md" -
pol_row pol-ent opus "$HAND/prompt.md" "design review of the router"
pol_row pol-acme-mail fable "$HAND/prompt.md" "claim-check pass"
pol_row pol-site opus "$SITE_P" -
pol_row pol-sonnet sonnet "$HAND/prompt.md" -
lane --tier pol-opus; [ "$LAST_OUT" = "$(printf 'opus\t-')" ] || fail "--tier of an unentitled opus lane prints opus and -, got: $LAST_OUT"; ok
lane --tier pol-ent; [ "$LAST_OUT" = "$(printf 'opus\tdesign review of the router')" ] || fail "--tier prints the reason, got: $LAST_OUT"; ok
lane --tier pol-site; [ "$LAST_OUT" = "$(printf 'opus\tsite-model')" ] || fail "--tier of a site-model lane prints site-model, got: $LAST_OUT"; ok
lane --tier pol-sonnet; [ "$LAST_OUT" = "$(printf 'sonnet\t-')" ] || fail "--tier of a sonnet lane, got: $LAST_OUT"; ok

reset_fake
lane --dry-run --recycle pol-opus
assert_exit 0 "$LAST_RC" 'dry run of an unentitled opus lane'
assert_contains "$LAST_OUT" '4b. set the model to the policy model (sonnet)' 'the dry run shows the model step'
assert_contains "$LAST_OUT" 'model sonnet and recycle line' 'the dry run says the new row carries sonnet'
lane --dry-run --recycle pol-ent
assert_contains "$LAST_OUT" 'policy model (opus)' 'the dry run of an entitled lane keeps opus'
lane --dry-run --recycle pol-acme-mail
assert_contains "$LAST_OUT" 'policy model (sonnet)' 'the dry run of a mail lane says sonnet'
[ ! -e "$ST/sent.log" ] || fail 'the model dry runs typed into the window'; ok

reset_fake
FAKE_WRITE_HANDOFF=1 lane --recycle pol-opus
assert_exit 0 "$LAST_RC" 'an unentitled opus lane is recycled'
mapfile -t sent <"$ST/sent.log"
[ "${#sent[@]}" = 4 ] || fail "hand-off request, /clear, /model, re-prime expected, got ${#sent[@]}: ${sent[*]}"; ok
[ "${sent[1]}" = /clear ] && [ "${sent[2]}" = "/model sonnet" ] || fail "/model sonnet is typed right after /clear, got: ${sent[1]} / ${sent[2]}"; ok
case "${sent[3]}" in *"Read $HAND/prompt.md"*) ok ;; *) fail "the re-prime comes after the model switch: ${sent[3]}" ;; esac
[ "$(pol_model)" = sonnet ] || fail "the new index row has the policy model, got: $(pol_model)"; ok
[ "$(tail -1 "$INDEX" | cut -f2)" = pol-opus ] || fail "the new row is the lane's own"; ok
grep -q $'\tmodel-switched\tfrom opus to sonnet' "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log has no model-switched row'; ok
[ "$(cat "$USERSET")" = "$(printf '{\n  "theme": "dark"\n}\n')" ] || fail 'the recycle left the user default model alone'; ok
lane --tier pol-opus; [ "$LAST_OUT" = "$(printf 'sonnet\t-')" ] || fail "--tier follows the recycle, got: $LAST_OUT"; ok

reset_fake
FAKE_WRITE_HANDOFF=1 lane --recycle pol-ent
assert_exit 0 "$LAST_RC" 'an entitled opus lane is recycled'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'an entitled lane keeps its model: no /model typed'
[ "$(pol_model)" = opus ] && [ "$(pol_ent)" = "design review of the router" ] || fail "the new row keeps opus and the reason, got: $(tail -1 "$INDEX")"; ok

# --tier-reset (issue 306): a Fable review lane switched on for one call comes back on sonnet after the recycle, the reason in its row
# is closed ("-") and the closing is logged, with no second command.
export LANE_TIER_LOG="$HOME_T/.claude/state/lanes/tier-overrides.log"
lane --tier-reset --model pol-ent sonnet
assert_exit 1 "$LAST_RC" '--tier-reset without --recycle is refused'
assert_contains "$LAST_OUT" '--tier-reset only applies with --recycle' '--tier-reset names the mode it needs'
pol_row pol-ent opus "$HAND/prompt.md" "design review of the router"   # the recycle test above moved this lane's row to a newer session
reset_fake
lane --dry-run --tier-reset --recycle pol-ent
assert_exit 0 "$LAST_RC" 'dry run of --tier-reset --recycle'
assert_contains "$LAST_OUT" 'policy model (sonnet)' 'the dry run of a tier reset shows sonnet'
assert_contains "$LAST_OUT" 'close the high-tier reason' 'the dry run says the reason is closed'
[ "$(pol_ent)" = "design review of the router" ] || fail 'a dry run changed the row'; ok
reset_fake
FAKE_WRITE_HANDOFF=1 lane --tier-reset --recycle pol-ent
assert_exit 0 "$LAST_RC" 'an entitled opus lane is recycled with --tier-reset'
mapfile -t sent <"$ST/sent.log"
[ "${sent[1]}" = /clear ] && [ "${sent[2]}" = "/model sonnet" ] || fail "--tier-reset types /model sonnet right after /clear, got: ${sent[1]} / ${sent[2]}"; ok
[ "$(pol_model)" = sonnet ] && [ "$(pol_ent)" = - ] || fail "the new row is sonnet with the reason closed, got: $(tail -1 "$INDEX")"; ok
grep -q $'\tpol-ent\topus\tclosed\tdesign review of the router' "$LANE_TIER_LOG" || fail 'tier-overrides.log has no closed row with the reason'; ok
lane --tier pol-ent; [ "$LAST_OUT" = "$(printf 'sonnet\t-')" ] || fail "--tier shows sonnet and no reason after the reset, got: $LAST_OUT"; ok
# A lane with no reason, a site-model lane and a sonnet lane: nothing to close, and a site-model lane keeps its model.
pol_row pol-site opus "$SITE_P" "site-model prompt (fable or opus only)"
reset_fake
FAKE_WRITE_HANDOFF=1 lane --tier-reset --recycle pol-site
assert_exit 0 "$LAST_RC" 'a site-model lane is recycled with --tier-reset'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'a site-model lane keeps opus with --tier-reset'
[ "$(pol_ent)" = "site-model prompt (fable or opus only)" ] || fail "a site-model lane keeps its reason with --tier-reset, got: $(tail -1 "$INDEX")"; ok
! grep -qE $'\tpol-site\t[^\t]*\tclosed\t' "$LANE_TIER_LOG" || fail 'a site-model lane gets no closed row in tier-overrides.log'; ok
# A lane already on sonnet that still holds a reason (someone ran --model sonnet and left it): the reason is closed, no /model is typed.
pol_row pol-sonnet sonnet "$HAND/prompt.md" "a call that was delivered"
reset_fake
FAKE_WRITE_HANDOFF=1 lane --tier-reset --recycle pol-sonnet
assert_exit 0 "$LAST_RC" 'a sonnet lane holding a leftover reason is recycled with --tier-reset'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'a sonnet lane needs no /model'
[ "$(pol_model)" = sonnet ] && [ "$(pol_ent)" = - ] || fail "the leftover reason is closed, got: $(tail -1 "$INDEX")"; ok
grep -q $'\tpol-sonnet\tsonnet\tclosed\ta call that was delivered' "$LANE_TIER_LOG" || fail 'the leftover reason is logged as closed'; ok
pol_row pol-sonnet sonnet "$HAND/prompt.md" -   # the recycle above moved this lane's row to a newer session
reset_fake
FAKE_WRITE_HANDOFF=1 lane --tier-reset --recycle pol-sonnet
assert_exit 0 "$LAST_RC" 'a sonnet lane is recycled with --tier-reset'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'a sonnet lane is not touched by --tier-reset'
pol_row pol-site opus "$SITE_P" -   # put the rows the tests below expect back (a recycle moves a lane's row to a new session)
pol_row pol-sonnet sonnet "$HAND/prompt.md" -

reset_fake
FAKE_WRITE_HANDOFF=1 lane --recycle pol-acme-mail
assert_exit 0 "$LAST_RC" 'a mail lane on fable is recycled'
assert_contains "$(cat "$ST/sent.log")" '/model sonnet' 'a mail lane goes back to sonnet even with a reason'
[ "$(pol_model)" = sonnet ] || fail "the mail lane's new row has sonnet, got: $(pol_model)"; ok

reset_fake
FAKE_WRITE_HANDOFF=1 lane --recycle pol-site
assert_exit 0 "$LAST_RC" 'a site-model lane is recycled'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'a site-model lane keeps opus: no /model typed'
[ "$(pol_model)" = opus ] || fail "the site-model lane's new row keeps opus, got: $(pol_model)"; ok

reset_fake
FAKE_WRITE_HANDOFF=1 lane --recycle pol-sonnet
assert_exit 0 "$LAST_RC" 'a sonnet lane is recycled'
assert_not_contains "$(cat "$ST/sent.log")" '/model' 'a sonnet lane is not touched'

# A switch the pane does not confirm is logged (as model-switch-failed, not FAILED: that word wakes lane_watch) and the recycle goes on.
pol_row pol-opus opus "$HAND/prompt.md" -
reset_fake; touch "$ST/no-pane-line"
LANE_SEND_CONFIRM_SECS=1 FAKE_WRITE_HANDOFF=1 lane --recycle pol-opus
assert_exit 0 "$LAST_RC" 'a model switch that is not confirmed does not fail the recycle'
assert_contains "$LAST_OUT" 'could not set pol-opus to sonnet' 'the recycle says the switch failed'
[ "$(pol_model)" = opus ] || fail "the new row keeps the model the lane is really on, got: $(pol_model)"; ok
grep -q $'\tmodel-switch-failed\t' "$HOME_T/.claude/state/lanes/recycle.log" || fail 'recycle.log has no model-switch-failed row'; ok
if grep -q $'\tFAILED\t' "$HOME_T/.claude/state/lanes/recycle.log"; then fail 'a model-switch failure must not be logged as FAILED'; fi; ok
rm -f "$ST/no-pane-line"

# 26 Oct: lane.sh --send typed a hub message into scout-run-2 while it was at 163K, past its 128K line and mid-turn. Claude Code queued it and
# the queued text blocked the watcher's recycle (the guard above failed safe). A lane past its line, or with a recycle under way, is not typed
# into: the words go to hub-pending.md in its hand-off folder, the recycle starts, and the re-prime sends the fresh session to read the file.
PEND="$HAND/hub-pending.md"
shreset() { reset_fake; rm -f "$PEND" "$HOME_T/.claude/state/lanes/.recycle-sh-lane.tried"; rmdir "$HOME_T/.claude/state/lanes/.recycle-sh-lane.lock" 2>/dev/null || true; usage_rec "$1" >"$PROJ/old-sess.jsonl"; sed -i '/\tsh-lane\t/d' "$INDEX"; add_row sh-lane subscription old-sess; }
wait_recycled() {  # wait up to 20s for the background recycle to log its row
  local i; for i in $(seq 1 100); do grep -q $'\tsh-lane\trecycled\t' "$HOME_T/.claude/state/lanes/recycle.log" 2>/dev/null && return 0; sleep 0.2; done; return 1
}
shreset 130000
FAKE_WRITE_HANDOFF=1 lane --send sh-lane 'please also merge the docs PR'
assert_exit 0 "$LAST_RC" '--send to a lane past its line exits 0'
assert_contains "$LAST_OUT" 'held for sh-lane' '--send says it held the text back'
assert_contains "$LAST_OUT" "130K, past its 100K line" '--send names the context and the line'
assert_contains "$LAST_OUT" "$PEND" '--send names the file it wrote'
assert_contains "$LAST_OUT" 'started its recycle' '--send says it started the recycle'
assert_contains "$(cat "$PEND")" 'please also merge the docs PR' 'hub-pending.md holds the text'
wait_recycled || fail 'the recycle --send started never finished'; ok
sent=(); while IFS= read -r l; do sent+=("$l"); done <"$ST/sent.log"
assert_not_contains "$(cat "$ST/sent.log")" 'please also merge the docs PR' 'the held text was never typed into the lane'
assert_contains "${sent[0]}" 'ready to recycle' 'the first thing typed is the hand-off request, not the text'
case "${sent[${#sent[@]}-1]}" in *"then $PEND"*"delete that file"*) ok ;; *) fail "the re-prime sends the lane to hub-pending.md: ${sent[${#sent[@]}-1]}" ;; esac
case "${sent[${#sent[@]}-1]}" in *"Read $HAND/prompt.md, then $HAND/handoff.md, then $PEND"*) ok ;; *) fail "read order is prompt, handoff, pending" ;; esac

# A second --send while that recycle is under way (its lock is held) is held too, and starts no second recycle.
shreset 60000
mkdir "$HOME_T/.claude/state/lanes/.recycle-sh-lane.lock"
lane --send sh-lane 'second thought'
assert_exit 0 "$LAST_RC" '--send during a recycle exits 0'
assert_contains "$LAST_OUT" 'a recycle is already under way' '--send says why it held the text'
assert_contains "$(cat "$PEND")" 'second thought' 'the text waits in hub-pending.md'
[ ! -s "$ST/sent.log" ] || fail "nothing is typed during a recycle: $(cat "$ST/sent.log")"; ok
sleep 1; [ ! -s "$ST/sent.log" ] || fail 'a second recycle was started'; ok
rmdir "$HOME_T/.claude/state/lanes/.recycle-sh-lane.lock"
# Two held messages are both kept, in order.
lane --send sh-lane 'third thought'
rmdir "$HOME_T/.claude/state/lanes/.recycle-sh-lane.lock" 2>/dev/null || true
[ "$(grep -c '^## ' "$PEND")" -ge 1 ] || fail 'hub-pending.md has no entry'; ok

# Under its line, a lane is typed into as always: no file, no recycle.
shreset 60000
lane --send sh-lane 'a normal message'
assert_exit 0 "$LAST_RC" '--send to a lane under its line exits 0'
assert_contains "$(cat "$ST/sent.log")" 'a normal message' 'a lane under its line is typed into'
[ ! -e "$PEND" ] || fail 'no hub-pending.md for a lane under its line'; ok
assert_not_contains "$LAST_OUT" 'held for' 'nothing is held'

# A lane recycled 3 times in the last 30 minutes is not recycled again by --send; the text is still held, and the output says so.
shreset 130000
for m in 25 15 5; do printf '%s\tsh-lane\trecycled\tfrom 120K (session a) to session b, line 128K\n' "$(date -Is -d "-$m min")" >>"$HOME_T/.claude/state/lanes/recycle.log"; done
lane --send sh-lane 'is anyone there'
assert_exit 0 "$LAST_RC" '--send to a thrashing lane exits 0'
assert_contains "$LAST_OUT" 'recycled 3 times in the last 30 minutes' '--send says it did not start another recycle'
assert_contains "$(cat "$PEND")" 'is anyone there' 'the text is in hub-pending.md'
sleep 1; [ ! -s "$ST/sent.log" ] || fail "a thrashing lane is not recycled by --send: $(cat "$ST/sent.log")"; ok

# A lane whose context cannot be read (no transcript yet) is typed into as before.
shreset 130000; rm -f "$PROJ/old-sess.jsonl"
lane --send sh-lane 'blind send'
assert_contains "$(cat "$ST/sent.log")" 'blind send' 'an unreadable context is typed into as before'
[ ! -e "$PEND" ] || fail 'no hub-pending.md when the context is unknown'; ok

# --recycle with a hub-pending.md that is not there leaves the re-prime exactly as before, and --dry-run mentions the file.
shreset 130000
lane --dry-run --recycle sh-lane
assert_contains "$LAST_OUT" 'hub-pending.md' '--recycle --dry-run says the re-prime reads held text'

# 26 Oct, scout-run-2 (session 717475de): a subagent hand-back was enqueued with content None (13:24:19Z, its text arrives in a later
# queued_command attachment) and removed 9s later with its text, so the remove never matched, queue_pending counted one item forever and every
# recycle failed. Run queue_pending's own python on that exact sequence.
qp_py="$TMP/queue_pending.py"
sed -n "/queue_pending() {/,/^  }/p" "$SCRIPT" | sed -n "/<<'PY'/,/^PY$/p" | sed '1d;$d' >"$qp_py"
[ -s "$qp_py" ] || { echo "FAIL could not extract queue_pending's python"; exit 1; }
qp() { python3 -I "$qp_py" "$1"; }
qp_t="$TMP/qp.jsonl"
cat >"$qp_t" <<'EOF2'
{"type":"queue-operation","operation":"enqueue","timestamp":"2026-10-26T13:24:19.000Z"}
{"type":"attachment","attachment":{"type":"queued_command","prompt":"<agent-message from=\"sub\">done</agent-message>"}}
{"type":"queue-operation","operation":"remove","timestamp":"2026-10-26T13:24:28.000Z","content":"<agent-message from=\"sub\">done</agent-message>"}
EOF2
assert_eq "$(qp "$qp_t")" 0 'an enqueue with no content, removed later by its text, leaves nothing queued'
printf '%s\n' '{"type":"queue-operation","operation":"enqueue","content":"typed text"}' >>"$qp_t"
assert_eq "$(qp "$qp_t")" 1 '... and a real queued item after it still counts'
printf '%s\n' '{"type":"queue-operation","operation":"remove","content":"other text"}' >>"$qp_t"
assert_eq "$(qp "$qp_t")" 1 '... a remove that matches nothing, with no None entry left, changes nothing'

# End to end on a scrubbed copy of the real log (job-leads-sweep, 29 Oct): subagent hand-backs enqueued as task notifications and as None,
# removed as agent-message text. The replay of that log counts 2 and keeps counting 2. Pairing the removes to their enqueues by agent id was
# tried and made the count worse (3), because the replay's first-in-first-out dequeue pops the wrong entries, so the count is not trusted
# when the lane is plainly idle with an empty box.
fix="$TMP/job-leads-sweep.jsonl"
cat >"$fix" <<'EOF3'
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:21.032Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 837</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:21.124Z", "content": "<task-notification>\n<task-id>agent02</task-id>\n<summary>scrubbed 370</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:21.141Z", "content": "<task-notification>\n<task-id>agent02</task-id>\n<summary>scrubbed 370</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:33.479Z", "content": "<task-notification>\n<task-id>agent03</task-id>\n<summary>scrubbed 365</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:35.562Z", "content": "<task-notification>\n<task-id>agent04</task-id>\n<summary>scrubbed 369</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:36.737Z"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:36.794Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 837</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:36.824Z", "content": "<task-notification>\n<task-id>agent03</task-id>\n<summary>scrubbed 365</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:36.824Z", "content": "<task-notification>\n<task-id>agent04</task-id>\n<summary>scrubbed 369</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:36.875Z", "content": "<task-notification>\n<task-id>agent05</task-id>\n<summary>scrubbed 366</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:39.343Z", "content": "<task-notification>\n<task-id>agent06</task-id>\n<summary>scrubbed 357</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:48.463Z"}
{"type": "queue-operation", "operation": "dequeue", "timestamp": "2026-10-29T17:14:48.499Z"}
{"type": "queue-operation", "operation": "dequeue", "timestamp": "2026-10-29T17:14:48.499Z"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:14:48.503Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 796</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<agent-message from=\"agent01\">\n[Subagent hand-back, scrubbed 6544]\n</agent-message>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 837</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<agent-message from=\"agent01\">\n[Subagent hand-back, scrubbed 4102]\n</agent-message>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 837</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<agent-message from=\"agent01\">\n[Subagent hand-back, scrubbed 3003]\n</agent-message>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:14:55.496Z", "content": "<task-notification>\n<task-id>agent01</task-id>\n<summary>scrubbed 796</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:15:15.676Z", "content": "<task-notification>\n<task-id>agent07</task-id>\n<summary>scrubbed 854</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:15:18.189Z", "content": "<task-notification>\n<task-id>agent07</task-id>\n<summary>scrubbed 854</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:18:44.713Z", "content": "<task-notification>\n<task-id>agent08</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:18:48.779Z", "content": "<task-notification>\n<task-id>agent08</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:20:15.524Z", "content": "<pasted_content>scrubbed hub message</pasted_content>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:20:26.875Z", "content": "<pasted_content>scrubbed hub message</pasted_content>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:22:40.623Z", "content": "<task-notification>\n<task-id>agent09</task-id>\n<summary>scrubbed 878</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:22:40.667Z", "content": "<task-notification>\n<task-id>agent09</task-id>\n<summary>scrubbed 878</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:24:20.232Z", "content": "<task-notification>\n<task-id>agent10</task-id>\n<summary>scrubbed 852</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:24:26.459Z", "content": "<task-notification>\n<task-id>agent10</task-id>\n<summary>scrubbed 852</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:24:39.931Z", "content": "<task-notification>\n<task-id>agent11</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:24:44.375Z", "content": "<task-notification>\n<task-id>agent11</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:24:58.970Z", "content": "<task-notification>\n<task-id>agent12</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:25:07.539Z", "content": "<task-notification>\n<task-id>agent12</task-id>\n<summary>scrubbed 853</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:25:41.326Z"}
{"type": "queue-operation", "operation": "dequeue", "timestamp": "2026-10-29T17:25:41.352Z"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:25:41.395Z", "content": "<task-notification>\n<task-id>agent13</task-id>\n<summary>scrubbed 805</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-29T17:25:47.275Z", "content": "<pasted_content>scrubbed hub message</pasted_content>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:25:48.149Z", "content": "<task-notification>\n<task-id>agent13</task-id>\n<summary>scrubbed 805</summary>\n</task-notification>"}
{"type": "queue-operation", "operation": "remove", "timestamp": "2026-10-29T17:25:48.149Z", "content": "<pasted_content>scrubbed hub message</pasted_content>"}
EOF3
assert_eq "$(qp "$fix")" 2 'the replay of the real log counts 2 queued inputs (documents the stale count)'
qreset; cat "$fix" >>"$PROJ/old-sess.jsonl"
printf '%s\n' '⏺ handoff written' '✻ Worked for 1m 9s · done 1:09 PM' $'\x1b[39m❯\xc2\xa0\x1b[2mkeep going on the sweep\x1b[0m' >"$ST/pane"
LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'the real-log replay count plus an idle lane with a dim suggestion recycles'
assert_contains "$(cat "$HOME_T/.claude/state/lanes/recycle.log")" $'q-lane\tSTALE-QUEUE\t' 'recycle.log has a STALE-QUEUE row for the real-log replay'
basepane
qreset; cat "$fix" >>"$PROJ/old-sess.jsonl"
FAKE_QUEUE=stubborn LANE_RECYCLE_QUEUE_SECS=2 FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 1 "$LAST_RC" 'the same replay count with typed text in the box still fails'
assert_contains "$LAST_OUT" 'still queued' 'and says input is still queued'
basepane

# 11 Nov, issue 35: a lane waiting on its helpers shows no spinner, so it looked idle and was cleared (twice in nine minutes, three subagents
# running, about 339K tokens of their work), and the results came back to a fresh session that had never asked for them. The recycle now
# counts the helpers the lane started and has not heard back from. First the count itself, on made-up records in the shape Claude Code logs:
# a start is a tool result with isAsync and an agentId (a subagent) or a backgroundTaskId (a shell job); an end is a queued task notification
# with a status, or a TaskStop result.
hr_py="$TMP/helpers_running.py"
sed -n "/helpers_running() {/,/^  }/p" "$SCRIPT" | sed -n "/<<'PY'/,/^PY$/p" | sed '1d;$d' >"$hr_py"
[ -s "$hr_py" ] || { echo "FAIL could not extract helpers_running's python"; exit 1; }
hr() { python3 -I "$hr_py" "$1" "${2:-1200}"; }
ts_now="$(date -u +%Y-%m-%dT%H:%M:%S.000Z)"; ts_old="$(date -u -d '-2 hours' +%Y-%m-%dT%H:%M:%S.000Z)"
agent_start() {  # agent_start <id> <time>
  printf '{"type":"user","timestamp":"%s","message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"t-%s","content":"launched"}]},"toolUseResult":{"isAsync":true,"status":"async_launched","agentId":"%s","canContinueAgent":true}}\n' "$2" "$1" "$1"
}
job_start() {  # job_start <id> <time>
  printf '{"type":"user","timestamp":"%s","message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"t-%s","content":"started"}]},"toolUseResult":{"backgroundTaskId":"%s","stdout":"","stderr":"","interrupted":false}}\n' "$2" "$1" "$1"
}
helper_end() {  # helper_end <id> [status]
  printf '{"type":"queue-operation","operation":"enqueue","content":"<task-notification>\\n<task-id>%s</task-id>\\n<status>%s</status>\\n<summary>made up</summary>\\n</task-notification>"}\n' "$1" "${2:-completed}"
}
hr_t="$TMP/hr/sess-a.jsonl"; mkdir -p "$TMP/hr"
assert_eq "$(hr "$TMP/hr/none.jsonl")" '0 0 0' 'a transcript that cannot be read counts no helpers'
usage_rec 130000 >"$hr_t"
assert_eq "$(hr "$hr_t")" '0 0 0' 'a transcript with no helper in it counts none'
agent_start a01 "$ts_now" >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 0 0' 'a subagent started in the background and not heard from counts as running'
job_start b01 "$ts_now" >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 1 0' 'a background shell job counts on its own'
printf '%s\n' '{"type":"queue-operation","operation":"enqueue","content":"<task-notification>\n<task-id>b01</task-id>\n<summary>Monitor event: made up</summary>\n<event>10%</event>\n</task-notification>"}' >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 1 0' 'a notification with no status (a Monitor event) is not an end'
helper_end zz9 >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 1 0' 'an end for a helper this transcript never started changes nothing'
printf '%s\n' '{"type":"user","message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"t9","content":"\"toolUseResult\":{\"isAsync\":true,\"agentId\":\"quoted1\"} and \"backgroundTaskId\":\"quoted2\""}]},"toolUseResult":{"stdout":"quoted text","stderr":""}}' >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 1 0' 'text that only quotes a start, inside some other tool result, starts nothing'
helper_end a01 >>"$hr_t"
assert_eq "$(hr "$hr_t")" '0 1 0' 'the finish notice ends the subagent'
helper_end b01 killed >>"$hr_t"
assert_eq "$(hr "$hr_t")" '0 0 0' 'a killed job has ended too'
job_start b02 "$ts_now" >>"$hr_t"; agent_start a02 "$ts_now" >>"$hr_t"
printf '%s\n' '{"type":"user","message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"t8","content":"stopped"}]},"toolUseResult":{"task_id":"b02","task_type":"local_bash","message":"stopped"}}' >>"$hr_t"
assert_eq "$(hr "$hr_t")" '1 0 0' 'a helper the lane stopped itself is over, with or without a notice'
printf '%s\n' '{"type":"queue-operation","operation":"enqueue"}' '{"type":"attachment","attachment":{"type":"queued_command","prompt":"<task-notification>\n<task-id>a02</task-id>\n<status>completed</status>\n</task-notification>"}}' >>"$hr_t"
assert_eq "$(hr "$hr_t")" '0 0 0' 'an end whose text arrives in the later queued-command record counts'
# A session that died and was resumed never logs an end for the helpers it had: one that is old and silent is counted apart, not waited for.
agent_start a03 "$ts_old" >>"$hr_t"
assert_eq "$(hr "$hr_t")" '0 0 1' 'a subagent started two hours ago with no transcript of its own is quiet, not running'
assert_eq "$(hr "$hr_t" 86400)" '1 0 0' '... and counts as running when the quiet limit is longer than its age'
mkdir -p "$TMP/hr/sess-a/subagents"; : >"$TMP/hr/sess-a/subagents/agent-a03.jsonl"
assert_eq "$(hr "$hr_t")" '1 0 0' 'an old subagent whose own transcript changed just now is still running'
touch -d '-2 hours' "$TMP/hr/sess-a/subagents/agent-a03.jsonl"
assert_eq "$(hr "$hr_t")" '0 0 1' '... and is quiet again once that file is old too'
job_start b03 "$ts_old" >>"$hr_t"
assert_eq "$(hr "$hr_t")" '0 1 1' 'a shell job has no quiet rule: it counts however old it is'

# Then the recycle itself. Helpers outlive /clear and report to whatever session is there, so the lane is cleared without waiting for them and
# the fresh session is told what is still out (waiting cost up to 10 minutes: 102 of 472 recycles sat out the job wait, 23 Dec 2026).
rlog_now() { cat "$HOME_T/.claude/state/lanes/recycle.log" 2>/dev/null || true; }
qreset
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a lane with no helpers recycles as before'
assert_not_contains "$(cat "$ST/sent.log")" 'still running' 'and nothing typed says anything about helpers'
assert_not_contains "$(rlog_now)" 'RUNNING' 'and no helper row is logged'
# A subagent still out: cleared at once, a row, and the fresh session is told not to start it again.
qreset; agent_start a11 "$ts_now" >>"$PROJ/old-sess.jsonl"; echo '500 a11' >"$ST/helper-end"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a running subagent does not hold the recycle'
[ -e "$ST/cleared-helper-out" ] || fail 'the lane waited for the subagent before it was cleared'; ok
assert_contains "$(head -1 "$ST/sent.log")" '1 subagent(s) and 0 background job(s) still running' 'the request has the lane name its helper'
assert_contains "$(head -1 "$ST/sent.log")" 'I do not wait for them' 'and says it is not waited for'
assert_contains "$(rlog_now)" $'q-lane\tAGENTS-RUNNING\t1 subagent' 'recycle.log has an AGENTS-RUNNING row'
assert_contains "$(reprime_of)" '1 subagent(s) your earlier session started were still running' 'the re-prime says a subagent is out'
assert_contains "$(reprime_of)" 'Do not start them again' 'and not to start it again'
assert_contains "$(reprime_of)" "$PROJ/old-sess/subagents/" 'and where its transcript is'
assert_not_contains "$(rlog_now)" $'\tFAILED\t' 'no FAILED row'
# An old subagent that is still writing its own transcript counts as running and is not waited for either.
qreset; agent_start a13 "$ts_old" >>"$PROJ/old-sess.jsonl"; mkdir -p "$PROJ/old-sess/subagents"; : >"$PROJ/old-sess/subagents/agent-a13.jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a long-running subagent that is still writing does not hold the clear'
assert_contains "$(rlog_now)" $'q-lane\tAGENTS-RUNNING\t1 subagent' 'and is counted'
rm -rf "$PROJ/old-sess"
# An old, silent subagent with no end logged is not counted as running: the log says so and the fresh session hears nothing of it.
qreset; agent_start a14 "$ts_old" >>"$PROJ/old-sess.jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a subagent that went quiet long ago does not hold the recycle'
assert_not_contains "$(cat "$ST/sent.log")" 'still running' 'and the lane is told nothing of it'
assert_contains "$(rlog_now)" $'q-lane\tHELPERS-QUIET\t1 subagent' 'recycle.log has a HELPERS-QUIET row'
# A background shell job can be a server that never ends, and its notice reaches the fresh session anyway.
qreset; job_start b11 "$ts_now" >>"$PROJ/old-sess.jsonl"; echo '500 b11' >"$ST/helper-end"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a background job that keeps running does not stop the recycle'
[ -e "$ST/cleared-helper-out" ] || fail 'the lane waited for the job before it was cleared'; ok
assert_contains "$(head -1 "$ST/sent.log")" '0 subagent(s) and 1 background job(s) still running' 'the hand-off request names the job'
assert_contains "$LAST_OUT" '1 background job(s) the lane started were still running' 'the recycle says it cleared with a job running'
assert_contains "$(rlog_now)" $'q-lane\tJOBS-RUNNING\t1 background job' 'recycle.log has a JOBS-RUNNING row'
assert_contains "$(reprime_of)" '1 background job(s) your earlier session started were still running' 'the re-prime tells the fresh session a notice may come'
# ... and a job that has ended by the clear leaves no such row and no such sentence.
qreset; job_start b12 "$ts_now" >>"$PROJ/old-sess.jsonl"; echo '1 b12' >"$ST/helper-end"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a background job that ends before the clear'
assert_not_contains "$(rlog_now)" 'JOBS-RUNNING' 'leaves no JOBS-RUNNING row'
assert_not_contains "$(reprime_of)" 'background job(s) your earlier session' 'and the re-prime says nothing about jobs'
# A subagent and a job both out: both are named, and the lane is cleared.
qreset; agent_start a15 "$ts_now" >>"$PROJ/old-sess.jsonl"; job_start b13 "$ts_now" >>"$PROJ/old-sess.jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a subagent and a job both out do not hold the recycle'
assert_contains "$(reprime_of)" '1 subagent(s) your earlier session started' 'the re-prime counts the subagent'
assert_contains "$(reprime_of)" '1 background job(s) your earlier session started' 'and the job'
# --dry-run says helpers are not waited for.
qreset
lane --dry-run --recycle q-lane
assert_contains "$LAST_OUT" 'are not waited for' '--recycle --dry-run says helpers are not waited for'

# Issue 34, second half: the third recycle inside the window is the last. It sets a stop marker (.recycle-stop-<lane>), tells the hub once with
# one FAILED row, and no plain --recycle (or --send, or the watcher) starts another until --recycle-at <K> --recycle <lane> clears it.
LD="$HOME_T/.claude/state/lanes"; RLOG="$LD/recycle.log"; STOPF="$LD/.recycle-stop-q-lane"
stp_reset() { qreset; rm -f "$STOPF" "$ST/keys.log"; basepane; }
rec_row() {  # rec_row <lane> <minutes ago>: a recycled row in recycle.log
  mkdir -p "$LD"; printf '%s\t%s\trecycled\tfrom 120K (session a) to session b, line 128K\n' "$(date -Is -d "-$2 min")" "$1" >>"$RLOG"
}
failed_rows() { { grep -a $'\tq-lane\tFAILED\t' "$RLOG" 2>/dev/null || true; } | wc -l | tr -d ' '; }

# a2. 14 Dec 2026: a start that holds a big share of the line is named on the FIRST recycle, before the loop. The fake session starts at 20K against a
# line of 100K (20%): quiet at the default warning share (40%), named when the warning share is set to 10%.
heavy_rows() { { grep -a $'\tq-lane\tSTART-HEAVY\t' "$RLOG" 2>/dev/null || true; } | wc -l | tr -d ' '; }
stp_reset; : >"$RLOG"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a recycle with a light start works'
assert_eq "$(heavy_rows)" 0 'a start under the warning share writes no START-HEAVY row'
stp_reset; : >"$RLOG"
FAKE_WRITE_HANDOFF=1 LANE_START_SHARE_PCT=10 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a recycle with a heavy start still works'
assert_eq "$(heavy_rows)" 1 'a start over the warning share writes one START-HEAVY row at the first recycle'
hrow="$(grep -a $'\tq-lane\tSTART-HEAVY\t' "$RLOG")"
assert_contains "$hrow" 'holds 20K at its first message' 'the row names the start load'
assert_contains "$hrow" '% of its 100K line' 'the row names the share and the line'
assert_contains "$hrow" '(the warning is at 10%)' 'the row names the warning share'
assert_contains "$hrow" 'CLAUDE.md first' 'the row says where to look first'
[ ! -f "$STOPF" ] || fail 'a START-HEAVY row sets no stop marker'; ok
# a second recycle inside the window is not named again; the loop guard speaks then
stp_reset; : >"$RLOG"; rec_row q-lane 10
FAKE_WRITE_HANDOFF=1 LANE_START_SHARE_PCT=10 lane --recycle q-lane
assert_eq "$(heavy_rows)" 0 'the second recycle in the window writes no second START-HEAVY row'
: >"$RLOG"

# a3. 14 Dec 2026: a session started on an old checkout (a 63 KB CLAUDE.md) held 54K at its first message; its fresh session after /clear held 32K
# with the 8 KB file. The recycle measures the cleared session but takes off what its instruction files weigh less now (about 2.6 bytes a token), and says so.
stp_reset; : >"$RLOG"
CMD_FILE="$HOME_T/instr-CLAUDE.md"; head -c 8000 /dev/zero | tr '\0' 'x' >"$CMD_FILE"
{ python3 -I -c '
import json, sys
print(json.dumps({"type": "attachment", "attachment": {"type": "instructions", "files": [{"path": sys.argv[1], "type": "Project", "content": "y" * 63000}]}}))
' "$CMD_FILE"; usage_rec 130000 54000; } >"$PROJ/old-sess.jsonl"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a recycle of a session started on a heavy instruction file works'
# (63000 - 8000) * 10 / 26 / 1000 = 21K off 54K
assert_contains "$LAST_OUT" 'start load 33K (the cleared session held 54K at its first message with 63 KB of instruction files; they are 8 KB now)' 'the recycle names the fresh start and the old one'
: >"$RLOG"

# a. two recycled rows in the window, then a recycle that succeeds: the third is the last
stp_reset; rec_row q-lane 20; rec_row q-lane 10
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'the third recycle in the window still succeeds'
[ -f "$STOPF" ] || fail 'the third recycle in the window sets the stop marker'; ok
assert_eq "$(failed_rows)" 1 'exactly one FAILED row is added for the lane'
frow="$(grep -a $'\tq-lane\tFAILED\t' "$RLOG")"
assert_contains "$frow" 'stopped after 3 recycles in 30 minutes' 'the FAILED row says how many recycles and how long'
assert_contains "$frow" 'held 20K at its first message' 'the FAILED row names the start load'
newline="$(grep -a $'\tq-lane\trecycled\t' "$RLOG" | tail -1 | sed 's/.*line \([0-9]*\)K.*/\1/')"
assert_contains "$frow" "the line is now ${newline}K." 'the FAILED row names the new line'
assert_contains "$frow" 'lane.sh --recycle-at <K> --recycle q-lane' 'the FAILED row names the command that starts it again'
assert_contains "$LAST_OUT" 'recycled q-lane:' 'the usual last line is still printed'
assert_contains "$LAST_OUT" 'no further recycle will start' 'stderr says the stop is set'
assert_contains "$(cat "$STOPF")" 'stopped after 3 recycles' 'the marker holds a line for a person'
case "$(cut -c1-8 "$STOPF")" in [0-9]:[0-9][0-9]\ [AP]M* | 1[0-2]:[0-9][0-9]\ [AP]M*) ok ;; *) fail "the marker starts with a 12-hour time: $(cat "$STOPF")" ;; esac

# b. with the marker standing, a plain --recycle is refused before anything is typed or logged
cp "$RLOG" "$TMP/rlog-before"; rm -f "$ST/keys.log" "$ST/sent.log"
lane --recycle q-lane
assert_exit 1 "$LAST_RC" 'a plain --recycle is refused while the marker stands'
assert_contains "$LAST_OUT" 'recycle q-lane is stopped' 'the refusal says the lane is stopped'
assert_contains "$LAST_OUT" 'lane.sh --recycle-at <K> --recycle q-lane' 'the refusal names the command that starts it again'
cmp -s "$RLOG" "$TMP/rlog-before" || fail 'the refusal writes nothing to recycle.log'; ok
[ ! -e "$ST/sent.log" ] && [ ! -e "$ST/keys.log" ] || fail 'the refusal typed into the lane'; ok

# c. --recycle-at <K> --recycle clears the marker and goes on; it never sets one itself
rec_row q-lane 5; rec_row q-lane 4; rec_row q-lane 3; rm -f "$ST/keys.log" "$ST/sent.log"; before_failed="$(failed_rows)"
FAKE_WRITE_HANDOFF=1 lane --recycle-at 120 --recycle q-lane
assert_exit 0 "$LAST_RC" '--recycle-at <K> --recycle goes on although the marker stood'
[ ! -e "$STOPF" ] || fail 'the marker is gone afterwards'; ok
assert_eq "$(failed_rows)" "$before_failed" 'a run given --recycle-at writes no new FAILED row'
assert_contains "$(cat "$ST/sent.log")" '/clear' 'the lane was cleared'

# d. fewer than three in the window sets nothing
stp_reset; rec_row q-lane 10
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'second recycle in the window succeeds'
[ ! -e "$STOPF" ] || fail 'one earlier recycle in the window sets no marker'; ok
assert_eq "$(failed_rows)" 0 'and writes no FAILED row'
stp_reset; rec_row q-lane 90; rec_row q-lane 60; rec_row q-lane 5
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
[ ! -e "$STOPF" ] || fail 'two rows older than the window plus one recent set no marker'; ok
stp_reset; rec_row q-lane-2 20; rec_row xq-lane 10
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
[ ! -e "$STOPF" ] || fail 'rows of other lanes whose names contain this one do not count'; ok

# e. --send to a lane past its line, with the marker standing: no recycle, and the words wait in hub-pending.md
shreset 130000
printf '1:09 PM stopped after 3 recycles\n' >"$LD/.recycle-stop-sh-lane"
FAKE_WRITE_HANDOFF=1 lane --send sh-lane 'text while stopped'
assert_exit 0 "$LAST_RC" '--send to a stopped lane exits 0'
assert_contains "$LAST_OUT" 'held for sh-lane' '--send says it held the text'
assert_contains "$LAST_OUT" 'recycling this lane is stopped' '--send says the lane is stopped'
assert_contains "$LAST_OUT" 'lane.sh --recycle-at <K> --recycle sh-lane' '--send names the command that starts it again'
assert_not_contains "$LAST_OUT" 'started its recycle' '--send starts no recycle'
assert_contains "$(cat "$PEND")" 'text while stopped' 'the text is in hub-pending.md'
sleep 1; [ ! -s "$ST/sent.log" ] || fail 'a stopped lane was typed into'; ok
rm -f "$LD/.recycle-stop-sh-lane"

# g. the restart (and a fresh start) clear the marker. lane.sh --restart needs a real window, so the two helpers are run from
# their own lines and the call is checked where the start writes its index row.
eval "$(grep -a '^recycle_stop_file()\|^clear_recycle_stop()' "$SCRIPT")"
OLD_HOME="$HOME"; HOME="$HOME_T"; echo stopped >"$STOPF"
clear_recycle_stop q-lane
[ ! -e "$STOPF" ] || fail 'clear_recycle_stop removes the marker'; ok
clear_recycle_stop q-lane
assert_eq "$(recycle_stop_file q-lane)" "$STOPF" 'recycle_stop_file prints the path'
HOME="$OLD_HOME"
sed -n '/start_epoch=\$lane_t0/,/index_append "\$(printf/p' "$SCRIPT" | grep -q clear_recycle_stop || fail 'the start/restart index row is preceded by clear_recycle_stop'; ok

# Issue 128 (19 Nov, 47 recycles in a day): the notes a lane re-reads at its start grew by a section a round and nothing was archived.
# --start-load prints the fresh session's start load and its session id (lane_watch.sh names a lane over its mark once (LANE_WATCH_START_K, default 40)); --status shows it beside the
# context; a recycle moves every finished round of report.md and status.md to an archive file before it clears the lane, and the re-prime
# says where they went and to keep long tool output out of the conversation.
add_row sl-lane subscription sl-sess; usage_rec 95000 45000 >"$PROJ/sl-sess.jsonl"
lane --start-load sl-lane
assert_eq "$LAST_OUT" '45 sl-sess' '--start-load prints the first-turn load in K and the session id'
lane --start-load nobody
assert_eq "$LAST_OUT" '?' '--start-load for an unknown lane prints ?'
add_row sl-cx codex -
lane --start-load sl-cx
assert_eq "$LAST_OUT" 'n/a' '--start-load for an engine lane prints n/a'
# Issue 226: --start-parts says what that first message was made of (the lane's own files, or the session's own setup); empty when unknown.
{ printf '{"type":"attachment","attachment":{"type":"skill_listing","content":"%s"}}\n' "$(printf 's%.0s' $(seq 1 2500))"; usage_rec 95000 45000 | head -1; } >"$PROJ/sl-sess.jsonl"
lane --start-parts sl-lane
assert_contains "$LAST_OUT" 'the session'"'"'s own setup' '--start-parts says the load is the session setup when the lane files are small'
assert_contains "$LAST_OUT" 'skill listing' '--start-parts names the biggest part'
lane --start-parts nobody
assert_eq "$LAST_OUT" '' '--start-parts for an unknown lane prints nothing'
lane --start-parts sl-cx
assert_eq "$LAST_OUT" '' '--start-parts for an engine lane prints nothing'
usage_rec 95000 45000 >"$PROJ/sl-sess.jsonl"
qreset; basepane
lane --status
assert_contains "$LAST_OUT" 'context:130K start:20K' '--status shows the start load beside the context'
grep -v -e $'\tsl-lane\t' -e $'\tsl-cx\t' "$INDEX" >"$TMP/index-sl" || true; cat "$TMP/index-sl" >"$INDEX"; rm -f "$TMP/index-sl"
ar_rounds() {  # ar_rounds <n>: n invented rounds of about 1100 bytes
  local i j w; w="$(printf 'w%.0s' $(seq 1 120))"
  for i in $(seq 1 "$1"); do printf '## Round %s\n' "$i"; for j in 1 2 3 4 5 6 7 8; do printf 'work line %s\n' "$w"; done; echo; done
}
rm -f "$HAND"/report-archive.md "$HAND"/status-archive.md
{ echo 'QUEUE EMPTY'; echo; ar_rounds 6; } >"$HAND/report.md"; { echo 'status top'; ar_rounds 5; } >"$HAND/status.md"
qreset; basepane; rm -f "$RLOG" "$STOPF"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a lane with long notes is recycled'
assert_eq "$(head -n 1 "$HAND/report.md")" 'QUEUE EMPTY' 'report.md keeps its line 1'
assert_contains "$(cat "$HAND/report.md")" '## Round 6' 'report.md keeps the open round'
assert_not_contains "$(cat "$HAND/report.md")" '## Round 5' 'report.md loses the finished rounds'
assert_contains "$(cat "$HAND/report-archive.md")" '## Round 1' 'the finished rounds are in report-archive.md'
assert_contains "$(cat "$HAND/status-archive.md")" '## Round 4' 'and in status-archive.md'
assert_contains "$(cat "$HAND/status.md")" '## Round 5' 'status.md keeps the open round'
assert_contains "$LAST_OUT" 'moved to report-archive.md' 'the recycle says what it archived'
ar_re="$(grep -n -- 'context was cleared' "$ST/sent.log" | head -1 | cut -d: -f1)"
[ -n "$ar_re" ] || fail 'the re-prime was typed'; ok
ar_text="$(sed -n "${ar_re}p" "$ST/sent.log")"
assert_contains "$ar_text" 'report-archive.md' 'the re-prime says where the old rounds went'
assert_contains "$ar_text" 'to a file' 'the re-prime tells the lane to send long tool output to a file'
# A recycle of a lane with short notes leaves them alone.
printf 'QUEUE EMPTY\n## Round 1\na\n## Round 2\nb\n' >"$HAND/report.md"; rm -f "$HAND/status.md" "$HAND"/*-archive.md
qreset; basepane; rm -f "$RLOG" "$STOPF"
FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a lane with short notes is recycled'
[ ! -e "$HAND/report-archive.md" ] || fail 'short notes are not archived'; ok
rm -f "$HAND/report.md"
qreset; lane --dry-run --recycle q-lane
assert_contains "$LAST_OUT" 'report-archive.md' '--recycle --dry-run names the archive step'

# Issue 165 (23 Nov): a lane's standing word to deploy lived only in prompt.md, so after a recycle the auto-mode checker read it as file data and
# refused every deploy. A "Standing word:" line in the prompt is now typed to the fresh session as its own message after the re-prime.
sw_reset() { qreset; rm -f "$RLOG" "$STOPF"; basepane; }
sw_line() { grep -n -- "$1" "$ST/sent.log" 2>/dev/null | head -1 | cut -d: -f1 || true; }
printf 'do the thing\n\nStanding word: deploy to the staging site after every green merge, no need to ask.\n- standing word: publish the notes page when its pull request merges.\nNot a Standing word: line.\n' >"$HAND/prompt.md"
sw_reset; FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a lane whose prompt holds a standing word is recycled'
sw_re="$(sw_line 'context was cleared')"; sw_std="$(sw_line '^Standing word')"
[ -n "$sw_std" ] || fail "a standing word is typed to the fresh session ($(cat "$ST/sent.log"))"; ok
[ -n "$sw_re" ] && [ "$sw_std" -gt "$sw_re" ] || fail "the standing word is its own message after the re-prime (re-prime line $sw_re, standing line $sw_std)"; ok
sw_text="$(sed -n "${sw_std}p" "$ST/sent.log")"
assert_contains "$sw_text" 'deploy to the staging site after every green merge, no need to ask.' 'the line quotes the first standing word'
assert_contains "$sw_text" 'publish the notes page when its pull request merges.' 'a bulleted, lower-case marker counts too'
assert_not_contains "$sw_text" 'Not a Standing' 'a line that only mentions the words is not a standing word'
assert_not_contains "$(sed -n "${sw_re}p" "$ST/sent.log")" 'deploy to the staging site' 'the re-prime itself does not carry the word (a pasted block reads as file data)'
assert_eq "$(grep -c -- '^Standing word' "$ST/sent.log")" 1 'one standing-word message, not one for each line'
assert_contains "$(cat "$RLOG")" 'recycled' 'the recycle is logged as done'
# No standing word, no extra message.
echo 'do the thing' >"$HAND/prompt.md"
sw_reset; FAKE_WRITE_HANDOFF=1 lane --recycle q-lane
assert_exit 0 "$LAST_RC" 'a lane with no standing word is recycled'
assert_eq "$(grep -c -- '^Standing word' "$ST/sent.log")" 0 'a prompt with no standing word sends no extra message'
# The dry run says it.
printf 'do the thing\nStanding word: merge it when the checks are green.\n' >"$HAND/prompt.md"
sw_reset; lane --dry-run --recycle q-lane
assert_contains "$LAST_OUT" 'Standing word' '--recycle --dry-run names the standing-word message'
echo 'do the thing' >"$HAND/prompt.md"

# send_to keeps its variables to itself: every name it assigns (on a "read -r" line or as a plain NAME=value) is declared local in the same
# function, so a caller's own dir, id, m and the rest survive the call. The function runs from its first line to the first line that is just "}".
send_to_text="$(awk '/^send_to\(\) \{/ {on = 1} on {print} on && $0 == "}" {exit}' "$SCRIPT")"
[ -n "$send_to_text" ] || fail 'send_to is found in lane.sh'
# Only send_to's own lines count: a function defined inside it (took, confirmed, ...) has its own locals, so its body is skipped (a
# one-line definition is skipped whole). Then every line is split on ";" so a name assigned in the middle of a line is seen too.
send_to_text="$(printf '%s\n' "$send_to_text" | awk '
  skip { if ($0 == ind "}") skip = 0; next }
  /^[[:space:]]+[A-Za-z_][A-Za-z0-9_]*\(\) \{/ { if ($0 !~ /\}[[:space:]]*(#.*)?$/) { ind = $0; sub(/[^[:space:]].*$/, "", ind); skip = 1 } next }
  { print }' | tr ';' '\n')"
send_to_locals="$(printf '%s\n' "$send_to_text" | sed -nE 's/^[[:space:]]*local[[:space:]]+//p' | sed -E 's/=("[^"]*"|[^ ]*)//g' | tr -s ' \n' '\n\n')"
send_to_assigned="$({ printf '%s\n' "$send_to_text" | sed -nE 's/^[[:space:]]*(IFS="[^"]*" )?(then |else |do )?read -r( -a)? ([A-Za-z_][A-Za-z0-9_ ]*)(<<<.*)?$/\4/p' | sed -E 's/ <<<.*//' | tr -s ' ' '\n'
  printf '%s\n' "$send_to_text" | sed -nE 's/^[[:space:]]*(then |else |do )?([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p'
  printf '%s\n' "$send_to_text" | sed -nE 's/^[[:space:]]*(if|elif) .*; then ([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p'; } | sort -u | grep -v '^$' | grep -vx IFS || true)"   # IFS=... before read is a one-command setting, not an assignment that stays
[ -n "$send_to_assigned" ] || fail 'send_to: the check found no assigned names to test'
send_to_missing=""
for v in $send_to_assigned; do grep -qx -- "$v" <<<"$send_to_locals" || send_to_missing="$send_to_missing $v"; done   # no pipe: under pipefail grep -q leaving early failed it
[ -z "$send_to_missing" ] || fail "send_to assigns names it has not declared local:$send_to_missing"; ok

printf 'ok - %s checks passed\n' "$checks"
