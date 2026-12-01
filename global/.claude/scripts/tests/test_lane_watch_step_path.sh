#!/usr/bin/env bash
# Tests for lane_watch.sh, part 6: a STEP-FOR-JONATHAN whose line 1 names a file or folder that does not exist on this machine is sent back
# (step_path_check). Hub job, 1 Dec 2026 (board line of 30 Nov 21:29): a step told Jonathan to open a file the lane had never written, so his one
# step led nowhere. A path is a word that starts with ~/, $HOME/ or the home folder itself, or /home/<name>/ when /home/<name> exists here (a path
# of the other machine is not judged). A web address is never a path. A word with a wildcard, a placeholder or another variable is left alone, and
# so is a path that is only the home folder. Once per distinct line 1.
# Shared setup: lane_watch_common.sh (the watcher runs with HOME=$rc_home).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir"
printf 'import sys\nsys.exit(0)\n' > "$TMP/fake_music_card_check.py"; export MUSIC_CARD_CHECK="$TMP/fake_music_card_check.py"
mkdir -p "$rc_home/pages" "$rc_home/.claude/scripts"
printf 'x\n' > "$rc_home/pages/boss.html"

sp_try() { # sp_try <report line 1> <out>
  rm -f "$rl_dir"/.steppath-*
  su_watch "$1" "$2"
}
sent_path() { grep -q "^rl	Hub: line 1 of your report.md names a path that does not exist" "$SEND_LOG"; }

sp_try 'STEP-FOR-JONATHAN open ~/pages/missing.html in your own browser, done when the boss page shows four columns' "$TMP/sp-out1"
if sent_path && grep -q 'pages/missing.html' "$SEND_LOG" && grep -q '^step names a path that does not exist: rl' "$TMP/sp-out1"; then
  echo "ok   a step naming a ~/ file that does not exist is named and the lane is sent back, with the path"
else echo "FAIL missing ~ path: send=$(cat "$SEND_LOG") out=$(cat "$TMP/sp-out1")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open ~/pages/boss.html in your own browser, done when the boss page shows four columns' "$TMP/sp-out2"
if ! sent_path; then echo "ok   a ~/ file that exists passes"
else echo "FAIL existing path: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try "STEP-FOR-JONATHAN open $rc_home/pages/nope.html and tell me what you see, done when you say so" "$TMP/sp-out3"
if sent_path && grep -q 'pages/nope.html' "$SEND_LOG"; then echo "ok   the home folder written out in full is judged too"
else echo "FAIL full home path: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open $HOME/pages/nope.html and tell me what you see, done when you say so' "$TMP/sp-out3b"
if sent_path; then echo "ok   a \$HOME/ path is judged"
else echo "FAIL HOME var: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN run `! bash ~/.claude/scripts/not_there.sh` then read the last line, RESULT: PASS' "$TMP/sp-out4"
if sent_path && grep -q 'not_there\.sh)' "$SEND_LOG" && ! grep -q 'not_there\.sh`' "$SEND_LOG"; then echo "ok   a path inside backticks (a terminal step) is found, without its backtick or trailing punctuation"
else echo "FAIL backtick path: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open https://example.com/view?f=(~/pages/missing.html) and ~/pages/boss.html, done when both show' "$TMP/sp-out5"
if ! sent_path; then echo "ok   a web address (even one holding a home path after a bracket) is never read as a path"
else echo "FAIL url: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN create ~/.config/afa/new-list.txt with the line acme/site, done when ls shows it' "$TMP/sp-out5b"
if ! sent_path; then echo "ok   a step that has him create the file is not told the file is missing"
else echo "FAIL create: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN run !cp global/.claude/hooks/x.py ~/.claude/hooks/x-first-install.py then read PASS' "$TMP/sp-out5c"
if ! sent_path; then echo "ok   a copy or install destination that is not there yet is left alone"
else echo "FAIL install: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open ~/pages/boss.html. Then ~/pages/boss.html:12 and ~/pages/boss.html#top and ${HOME}/pages/boss.html and !~/pages/boss.html, done when all show' "$TMP/sp-out5d"
if ! sent_path; then echo "ok   a sentence period, a :line suffix, a #anchor, the \${HOME}/ form and a leading ! on an existing file all pass"
else echo "FAIL existing variants: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN run !~/.claude/scripts/not_there_either.sh#x, then read the last line' "$TMP/sp-out5e"
if sent_path && grep -q 'not_there_either.sh' "$SEND_LOG" && ! grep -q 'not_there_either.sh#' "$SEND_LOG"; then echo "ok   a missing path after a leading ! is found, without the ! or the #anchor"
else echo "FAIL bang path: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open ~/pages/*.html and ~/pages/<name>.html and ~/pages/{a,b}.html and ~/$X/y.html, done when it opens' "$TMP/sp-out6"
if ! sent_path; then echo "ok   a wildcard, a placeholder, a brace list and another variable are left alone"
else echo "FAIL wildcard: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open /home/nobody-here-xyz/pages/missing.html, done when it opens' "$TMP/sp-out7"
if ! sent_path; then echo "ok   a /home/<name>/ path of a user this machine does not have is not judged"
else echo "FAIL other user: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open ~ and ~/ and look around, done when you say so' "$TMP/sp-out8"
if ! sent_path; then echo "ok   the home folder alone is not a missing path"
else echo "FAIL home alone: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'DONE shipped, items 1, ~/pages/missing.html was removed' "$TMP/sp-out9"
if ! sent_path; then echo "ok   only a STEP-FOR-JONATHAN line is read"
else echo "FAIL non-step line: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sp_try 'STEP-FOR-JONATHAN open ~/pages/boss.html and ~/pages/gone.html, done when both show' "$TMP/sp-out10"
if sent_path && grep -q 'gone.html' "$SEND_LOG" && ! grep -q 'boss.html' "$SEND_LOG"; then echo "ok   with two paths only the missing one is named"
else echo "FAIL two paths: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

# Once per distinct line 1: a watcher started again on the same report says nothing more; a rewritten line is checked again.
sp_try 'STEP-FOR-JONATHAN open ~/pages/missing.html, done when it opens' "$TMP/sp-out11"
su_again "$TMP/sp-out12"
if ! sent_path; then echo "ok   the same line 1 is not sent back twice"
else echo "FAIL repeated: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -f "$su_rep"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch step-path tests passed"
