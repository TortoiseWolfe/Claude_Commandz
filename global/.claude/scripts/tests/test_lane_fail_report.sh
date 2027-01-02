#!/usr/bin/env bash
# Tests for #234 (5 Nov 2026: lane.sh sent a lane to agy while agy was out of quota; the lane died in its first minute with no report.md and nobody
# was told for 70 minutes). A headless lane that exits non-zero with no report.md now gets "FAILED exit <code> | <last error line>" as report line 1,
# and an engine that says when its quota resets is refused at the next start until then. A fake HOME and a fake tmux; nothing here is live.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPTS="$(cd "$(dirname "$0")/.." && pwd -P)"
SCRIPT="$SCRIPTS/lane.sh"; HELPER="$SCRIPTS/lane_fail_report.py"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-failreport.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; STATE="$HOME_T/.claude/state"; OWN="$HOME_T/repos/own-app"; LANES="$STATE/lanes"
mkdir -p "$BIN" "$OWN" "$LANES" "$TMP/h" "$HOME_T/repos/hub"
printf "id\trepo_dir\nacme\t~/repos/client-app\n" >"$HOME_T/repos/hub/client-senders.tsv"
printf "# Client repositories\n" >"$HOME_T/repos/hub/client-repos.txt"
printf '#!/usr/bin/env bash\ncase "$1" in has-session) exit 0 ;; list-windows) exit 0 ;; capture-pane) printf "ready\\n" ;; esac\n' >"$BIN/tmux"
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"
export AFA_ENGINES_AVAILABLE="*"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_eq() { [ "$1" = "$2" ] || fail "$3 (expected: $2; got: $1)"; ok; }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }

# ---- the helper ------------------------------------------------------------------------------------------------------------------------------
H="$TMP/h"
printf 'starting\nError: 429 RESOURCE_EXHAUSTED: quota exceeded. Resets in 91h56m\nexit 3\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 3 agy "$STATE"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 3 | Error: 429 RESOURCE_EXHAUSTED: quota exceeded. Resets in 91h56m' 'a failed lane with no report gets a FAILED line 1'
want=$(( $(date +%s) + 91 * 3600 + 56 * 60 ))
got="$(cat "$STATE/engine-out/agy.until")"
[ "$got" -ge $((want - 5)) ] && [ "$got" -le $((want + 5)) ] || fail "the reset time is about 91h56m from now (got $got, want about $want)"; ok

# A report the lane wrote itself is never touched.
printf 'DONE it worked\n' >"$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 3 agy "$STATE"
assert_eq "$(cat "$H/report.md")" 'DONE it worked' "the lane's own report is left alone"

# An empty report counts as missing; an error with no reset time writes the report and no marker.
: >"$H/report.md"; rm -rf "$STATE/engine-out"
printf 'opencode: boom\nTraceback\nValueError: bad key\nexit 1\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 opencode "$STATE"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 1 | ValueError: bad key' 'an empty report is replaced, and the last error line is the one shown'
[ ! -e "$STATE/engine-out/opencode.until" ] || fail 'no reset time in the log means no marker'; ok

# No out.log at all still writes a report.
rm -f "$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/missing.log" 2 codex "$STATE"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 2 | no output' 'no output at all still gives the watcher something'

# A report.md that is a symlink is never written through.
rm -f "$H/report.md"; echo keep >"$TMP/target"; ln -s "$TMP/target" "$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 codex "$STATE"
assert_eq "$(cat "$TMP/target")" keep 'a symlinked report.md is not written through'
rm -f "$H/report.md"

# #260 (5 Nov 2026): a lane that ends while line 1 of its report still says WORKING left the hub with no news (two lanes ended on Claude Code's
# 10-minute background wait with exit 0). The helper now rewrites that line 1, whatever the exit code, and keeps the rest of the report.
printf 'WORKING 9:27 PM | PR 144 | checks pending\nnotes line\n' >"$H/report.md"
printf 'Background tasks still running 10m after the last turn; stopping them.\nexit 0\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 claude "$STATE"
assert_eq "$(head -1 "$H/report.md")" 'ENDED WHILE WORKING exit 0 | was: WORKING 9:27 PM | PR 144 | checks pending' 'a lane that ends on WORKING gets an ENDED line 1, exit 0 included'
assert_eq "$(sed -n 2p "$H/report.md")" 'notes line' 'the rest of its report is kept'
printf 'WORKING 9:27 PM | x\n' >"$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 claude "$STATE"
assert_eq "$(cat "$H/report.md")" 'ENDED WHILE WORKING exit 1 | was: WORKING 9:27 PM | x' 'a non-zero exit on WORKING gets the same line with its code'
printf 'DONE shipped\n' >"$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 claude "$STATE"
assert_eq "$(cat "$H/report.md")" 'DONE shipped' 'a clean exit with a DONE report is left alone'
rm -f "$H/report.md"; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 claude "$STATE"
[ ! -e "$H/report.md" ] || fail 'a clean exit with no report writes nothing'; ok
rm -rf "$STATE/engine-out"; printf 'quota note\nResets in 5h\nexit 0\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 claude "$STATE"
[ ! -e "$STATE/engine-out/claude.until" ] || fail 'a clean exit never sets a quota marker'; ok

# ---- lane.sh --------------------------------------------------------------------------------------------------------------------------------
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
P="$TMP/p.md"; echo 'Fix the lint errors.' >"$P"

# 4 Dec 2026: a local lane that exits 0 without writing report.md left no line 1 (lane local-proof, commit 057c4e2, found only in out.log), so the
# watcher never woke the hub. A clean process exit is not proof the local model did the work: the missing report gets BLOCKED, while an engine-written
# report is left alone and a non-zero exit still gets FAILED.
G="$TMP/git"; mkdir -p "$G"; git -C "$G" init -q -b feature-x; git -C "$G" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m one
printf 'local: model ollama/qwen3.5:9b on http://127.0.0.1:11434\nexit 0\n' >"$H/out.log"
rm -f "$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 local "$STATE" "$G"
assert_eq "$(head -1 "$H/report.md")" "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines" 'a local exit 0 with no report is BLOCKED, not DONE'
: >"$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 local "$STATE" "$G"
assert_eq "$(head -1 "$H/report.md")" "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines" 'an empty report counts as missing for a local exit 0'
printf 'BLOCKED the engine wrote this\n' >"$H/report.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 local "$STATE" "$G"
assert_eq "$(cat "$H/report.md")" 'BLOCKED the engine wrote this' "a local engine's own report is left alone on exit 0"
rm -f "$H/report.md"; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 local "$STATE" "$TMP/not-a-repo"
assert_eq "$(head -1 "$H/report.md")" "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines" 'a folder git cannot read is still BLOCKED'
rm -f "$H/report.md"; printf 'Question\nNO REPORT: answer in out.log\n' >"$H/prompt.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 local "$STATE" "$G"
assert_eq "$(head -1 "$H/report.md")" "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines" 'a local NO REPORT prompt still cannot claim DONE without a model-written report'

# Issue 97, item 3: a one-shot run whose prompt says NO REPORT is not read as failed or lost. A clean exit with no report gets a DONE one-shot line 1 and a
# Proof line naming out.log, for any engine, and a Codex run is not failed with 70 for leaving no report. Without that prompt line nothing changes.
printf 'answer here\nexit 0\n' >"$H/out.log"
for eng in copilot codex opencode; do
  rm -f "$H/report.md"; printf 'Question for you.\nNO REPORT: the answer goes to out.log.\n' >"$H/prompt.md"
  rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 "$eng" "$STATE" "$G" || rc=$?
  assert_eq "$rc" 0 "a $eng one-shot with NO REPORT in its prompt ends with 0"
  assert_eq "$(head -1 "$H/report.md")" 'DONE one-shot exit 0, no report asked, items 1' "a $eng exit 0 with NO REPORT in the prompt gets a DONE one-shot line 1"
  assert_contains "$(cat "$H/report.md")" "- $H/out.log" "the $eng proof line is the full path of out.log"
done
rm -f "$H/report.md"; printf 'Please write report.md.\n' >"$H/prompt.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 copilot "$STATE" "$G"
[ ! -e "$H/report.md" ] || fail 'a prompt without NO REPORT still leaves a copilot exit 0 alone'; ok
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'a Codex exit 0 with no report and no NO REPORT line is still failed with 70'
printf 'DONE it did the work\n' >"$H/report.md"; printf 'NO REPORT\n' >"$H/prompt.md"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 copilot "$STATE" "$G"
assert_eq "$(cat "$H/report.md")" 'DONE it did the work' 'a report the run wrote itself is left alone even with NO REPORT in the prompt'
rm -f "$H/report.md" "$H/prompt.md"
rm -f "$H/report.md"; printf 'local: no Ollama server answers\nexit 69\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 69 local "$STATE" "$G"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 69 | local: no Ollama server answers' 'a local non-zero exit still gets FAILED'
rm -f "$H/report.md"; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 opencode "$STATE" "$G"
[ ! -e "$H/report.md" ] || fail 'another engine exiting 0 with no report is not given a DONE line'; ok
rm -f "$H/report.md"; rm -rf "$STATE/engine-out"

# Issue 540 (6 Dec 2026): Codex's own sandbox could not start under the secret-hiding wrapper, every command died with "bwrap: setting up uid map:
# Operation not permitted", no report was written, and the lane still exited 0. That log, or a Codex exit 0 with no report, is now a failed lane: line 1
# FAILED exit 70, and the helper itself answers 70 so lane.sh ends the lane with 70.
rm -f "$H/report.md"
printf 'codex\nbwrap: setting up uid map: Operation not permitted\napply_patch failed\nexit 0\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'a uid-map failure at exit 0 makes the helper answer 70'
assert_eq "$(cat "$H/report.md")" "FAILED exit 70 | the engine's sandbox could not start, so it ran no commands: bwrap: setting up uid map: Operation not permitted" 'the uid-map failure with no report gets a FAILED line 1 naming the cause'
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'a second run over the failed report still answers 70'
assert_contains "$(head -1 "$H/report.md")" 'FAILED exit 70' 'a written FAILED report is not rewritten into something else'
printf 'DONE the engine wrote this\n' >"$H/report.md"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'a uid-map failure answers 70 even when a report exists'
assert_eq "$(head -1 "$H/report.md")" "FAILED exit 70 | the engine's sandbox could not start, so it ran no commands: bwrap: setting up uid map: Operation not permitted" "a DONE the engine wrote itself is turned into FAILED on line 1 (its sandbox never ran a command)"
assert_contains "$(cat "$H/report.md")" "(the engine's own line 1 was: DONE the engine wrote this)" "the engine's own line 1 is kept under the new one"
rm -f "$H/report.md"; : >"$H/out.log"
printf 'codex\n>_ OpenAI Codex\nexit 0\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'a Codex exit 0 with no report answers 70'
assert_contains "$(head -1 "$H/report.md")" 'FAILED exit 70 | codex exited 0 but wrote no report.md' 'a silent Codex exit 0 gets a FAILED line 1'
printf 'DONE codex did it\n' >"$H/report.md"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 'a Codex exit 0 with a report is a clean exit'
rm -f "$H/report.md"; rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 copilot "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 'another engine exiting 0 with no report is still not failed'
printf 'bwrap: setting up uid map: Operation not permitted\nexit 3\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 3 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 "a non-zero engine code is never replaced, and the helper stays quiet"
assert_contains "$(head -1 "$H/report.md")" 'FAILED exit 3 |' 'the engine code stays in the FAILED line'
rm -f "$H/report.md"; rm -rf "$STATE/engine-out"
# A good Codex lane that only QUOTES the phrase (in its notes, a ticket, a diff, a shell command it ran) is not failed: only the engine's own line, at the
# start of a line, counts, and only for Codex.
rm -f "$H/report.md"
printf 'codex\nI read issue 540: the error was `bwrap: setting up uid map: Operation not permitted`\n  - bwrap: setting up uid map (quoted in a diff)\n$ grep "setting up uid map" out.log\nexit 0\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || true
printf 'DONE codex did it\n' >"$H/report.md"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 'a good Codex lane that quotes the uid-map phrase mid-line is not failed'
assert_eq "$(cat "$H/report.md")" 'DONE codex did it' 'and its report is left alone'
printf 'codex\n    bwrap: setting up uid map: Operation not permitted\nexit 0\n' >"$H/out.log"
printf 'DONE codex did it\n' >"$H/report.md"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 'an indented line (somebody quoting the message) is not the engine failing'
printf '\033[31mbwrap: setting up uid map: Operation not permitted\033[0m\nexit 0\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 codex "$STATE" "$G" || rc=$?
assert_eq "$rc" 70 'the engine line wrapped in colour codes still fails the lane'
printf 'bwrap: setting up uid map: Operation not permitted\nexit 0\n' >"$H/out.log"
rc=0; python3 -I "$HELPER" "$H/report.md" "$H/out.log" 0 opencode "$STATE" "$G" || rc=$?
assert_eq "$rc" 0 'another engine printing the phrase is not failed by the Codex rule'
rm -f "$H/report.md"; rm -rf "$STATE/engine-out"

# The command a headless lane runs calls the helper after every run, so a clean local exit can be seen.
lane --dry-run --engine agy fr-ok "$OWN" sonnet "$P"
assert_eq "$LAST_RC" 0 'an agy lane starts when no quota marker exists'
assert_contains "$LAST_OUT" 'lane_fail_report.py' 'the lane command calls the failure helper'
case "$LAST_OUT" in *'-eq\ 0\ \]\ \|\|\ python3'*) fail 'the helper must run on a clean exit too' ;; esac; ok
assert_contains "$LAST_OUT" 'lane_rc=\$\?\;\ printf' 'the lane command records the exit code, then calls the helper (tmux send-keys shows it shell-escaped)'
assert_contains "$LAST_OUT" 'lane_fr=\$\?' 'the lane command keeps the helper answer, so exit 70 can end the lane (issue 540)'

# A live quota marker refuses that engine, names the reset time, and leaves other engines alone.
mkdir -p "$STATE/engine-out"; echo $(( $(date +%s) + 3600 )) >"$STATE/engine-out/agy.until"
lane --dry-run --engine agy fr-out "$OWN" sonnet "$P"
assert_eq "$LAST_RC" 1 'an engine out of quota is refused'
assert_contains "$LAST_OUT" 'refusing engine agy: it said it is out of quota and resets at' 'the refusal says why and when'
lane --dry-run --engine opencode fr-oc "$OWN" sonnet "$P"
assert_eq "$LAST_RC" 0 'another engine still starts'

# An expired marker no longer refuses.
echo $(( $(date +%s) - 60 )) >"$STATE/engine-out/agy.until"
lane --dry-run --engine agy fr-back "$OWN" sonnet "$P"
assert_eq "$LAST_RC" 0 'an expired marker is ignored'

# #260: a headless Claude lane waits up to an hour for a background job, not Claude Code's 10 minutes, and the helper runs on every exit.
lane --claude-because "fail report test" --dry-run --console --headless fr-hl "$OWN" sonnet "$P"
assert_eq "$LAST_RC" 0 'a headless Claude lane starts'
assert_contains "$LAST_OUT" 'CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=3600000' 'a headless lane waits an hour for a background job'
assert_contains "$LAST_OUT" 'lane_fail_report.py' 'a headless Claude lane calls the helper when it exits'
CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=1800000 lane --claude-because "fail report test" --dry-run --console --headless fr-hl2 "$OWN" sonnet "$P"
assert_contains "$LAST_OUT" 'CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=1800000' 'a value already set is kept'

# Issue 74, gap 4: a lane whose wrapper refuses to start (lane_hide_secrets.sh exit 97 or 98) ran no engine, so no report.md was written and the hub
# found out only from the exit code. The helper turns the wrapper's own error line into a FAILED line 1.
rm -f "$H/report.md"; printf 'lane_hide_secrets: no secret file for NOPE; the lane is not started\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 97 agy "$STATE"
assert_eq "$(head -1 "$H/report.md")" 'FAILED exit 97 | the engine never started: the secret wrapper refused it (lane_hide_secrets: no secret file for NOPE; the lane is not started)' 'a wrapper start failure (97) gets a FAILED line 1 that says so'
rm -f "$H/report.md"; printf 'lane_hide_secrets: a real secret value is in the prompt or the hand-off folder (names above); the lane is not started\n' >"$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 98 codex "$STATE"
assert_contains "$(head -1 "$H/report.md")" 'FAILED exit 98 | the engine never started: the secret wrapper refused it (lane_hide_secrets: a real secret value' 'a secret found in the prompt (98) is reported the same way'
rm -f "$H/report.md"

# The same through the real command lane.sh builds: the helper sits AFTER the wrapper (outside its write scope), the wrapper's own stderr goes to out.log,
# and when the wrapper refuses to start, running that command leaves the FAILED line in report.md.
for eng in agy codex; do
  LANE_SECRET_ENV=NOPE lane --dry-run --engine "$eng" "fr-97-$eng" "$OWN" sonnet "$P"
  assert_eq "$LAST_RC" 0 "a $eng lane builds its command"
  line="$(printf '%s\n' "$LAST_OUT" | grep '^tmux send-keys' | head -1)"
  eval "words=($line)"; cmdline="${words[4]}"
  wpos="${cmdline%%lane_hide_secrets.sh*}"; fpos="${cmdline%%lane_fail_report.py*}"
  [ "${#wpos}" -lt "${#fpos}" ] || fail "$eng: the failure helper must come after the wrapper in the command"; ok
  inner="${cmdline#*-- bash -c \'}"; inner="${inner%%\' 2>>*}"
  case "$inner" in *lane_fail_report*) fail "$eng: the failure helper must not run inside the wrapper" ;; esac; ok
  assert_contains "$cmdline" '2>>' "$eng: the wrapper's own error lines go to out.log"
done
LANE_SECRET_ENV=NOPE lane --dry-run --engine agy fr-97-run "$OWN" sonnet "$P"
line="$(printf '%s\n' "$LAST_OUT" | grep '^tmux send-keys' | head -1)"; eval "words=($line)"
LDIR="$(printf '%s' "${words[4]}" | grep -o "$LANES/[0-9-]*fr-97-run" | head -1)"
[ -n "$LDIR" ] || fail 'the lane folder is named in the command'; ok
mkdir -p "$LDIR"; rm -f "$LDIR/report.md" "$LDIR/out.log"
set +e; HOME="$HOME_T" PATH="$BIN:$PATH" LANE_SECRET_ENV=NOPE bash -c "${words[4]}" >"$TMP/run97.out" 2>&1; run_rc=$?; set -e
assert_eq "$run_rc" 97 'the command ends with the wrapper refusal code'
assert_eq "$(head -1 "$LDIR/report.md")" 'FAILED exit 97 | the engine never started: the secret wrapper refused it (lane_hide_secrets: no secret file for NOPE; the lane is not started)' 'a wrapper start failure leaves a FAILED report.md'
assert_contains "$(cat "$LDIR/out.log")" 'lane_hide_secrets: no secret file for NOPE' "the wrapper's error line is in out.log"

# Out of the wrapper, out.log is untrusted: the engine can write the hand-off folder. A link, a pipe or a second hard link in its place is never followed,
# neither by the helper (read) nor by the exit line lane.sh appends. Made-up files only.
printf 'made-up-private-line\n' >"$TMP/private.txt"
rm -f "$H/report.md" "$H/out.log"; ln -s "$TMP/private.txt" "$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 agy "$STATE"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 1 | no output' 'an out.log that is a link is read as no output'
rm -f "$H/report.md" "$H/out.log"; ln "$TMP/private.txt" "$H/out.log"
python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 agy "$STATE"
assert_eq "$(cat "$H/report.md")" 'FAILED exit 1 | no output' 'an out.log with a second hard link is read as no output'
rm -f "$H/report.md" "$H/out.log"; mkfifo "$H/out.log"
timeout 20 python3 -I "$HELPER" "$H/report.md" "$H/out.log" 1 agy "$STATE" || fail 'a pipe in place of out.log must not hang the helper'
assert_eq "$(cat "$H/report.md")" 'FAILED exit 1 | no output' 'an out.log that is a pipe is read as no output'
rm -f "$H/report.md" "$H/out.log"
# The exit line: run the tail of the real command with out.log swapped for a link to a made-up file.
run_cmd="${words[4]}"; post="; lane_rc=${run_cmd#*"; lane_rc="}"
printf 'keep\n' >"$TMP/victim.txt"; rm -f "$LDIR/report.md" "$LDIR/out.log"; ln -s "$TMP/victim.txt" "$LDIR/out.log"
HOME="$HOME_T" PATH="$BIN:$PATH" bash -c "(exit 3)$post" >/dev/null 2>&1 || true
assert_eq "$(cat "$TMP/victim.txt")" keep 'the exit line is not appended through a link in place of out.log'
rm -f "$LDIR/out.log" "$LDIR/report.md"; printf 'engine said hi\n' >"$LDIR/out.log"
HOME="$HOME_T" PATH="$BIN:$PATH" bash -c "(exit 3)$post" >/dev/null 2>&1 || true
assert_contains "$(cat "$LDIR/out.log")" 'exit 3' 'the exit line is still appended to a plain out.log'
rm -f "$LDIR/report.md"

# Gap 5: the quota marker lives in the user's state folder, which the write scope makes read-only. Run inside the scope the helper cannot write it; run after
# the wrapper, as lane.sh now does, it can. (A stand-in engine that prints a quota error; made-up folders only.)
if unshare -Urm true 2>/dev/null && command -v setpriv >/dev/null; then
  W="$TMP/scope"; mkdir -p "$W/home/.claude/state" "$W/hand" "$W/co"; : >"$W/prompt.md"
  printf '#!/usr/bin/env bash\necho "Error: 429 RESOURCE_EXHAUSTED: quota exceeded. Resets in 5h"\nexit 3\n' >"$W/engine.sh"; chmod +x "$W/engine.sh"
  scope() { HOME="$W/home" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$W/co" LANE_WRITE_ROOTS="$W/hand" bash "$SCRIPTS/lane_hide_secrets.sh" "$W/co" "$W/hand" "$W/prompt.md" -- "$@"; }
  set +e
  scope bash -c "$W/engine.sh >$W/hand/out.log 2>&1; python3 -I $HELPER $W/hand/report.md $W/hand/out.log 3 codex $W/home/.claude/state $W/co" >/dev/null 2>&1
  [ ! -e "$W/home/.claude/state/engine-out/codex.until" ] || { set -e; fail 'inside the scope the state folder must be read-only (the premise of gap 5)'; }
  scope bash -c "$W/engine.sh >$W/hand/out.log 2>&1" >/dev/null 2>&1
  python3 -I "$HELPER" "$W/hand/report.md" "$W/hand/out.log" 3 codex "$W/home/.claude/state" "$W/co"
  set -e
  ok
  [ -s "$W/home/.claude/state/engine-out/codex.until" ] || fail 'run after the wrapper, the helper writes the quota marker'; ok
fi

echo "ok - $checks checks passed"
