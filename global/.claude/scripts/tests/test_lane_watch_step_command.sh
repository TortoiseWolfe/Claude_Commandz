#!/usr/bin/env bash
# Tests for lane_watch.sh, part: a STEP-FOR-JONATHAN whose ! command is too long or chains commands is sent back (step_command_check, issue 41).
# 30 Nov 2026: a lane gave Jonathan a 120-character "! git -C ... && python3 ..." line and the hub relayed it; his words: "you should already know
# that's too long" (first said 21 Nov: "way too long"). The command is the ! word to its closing quote, backtick or bracket, or, when none opened it,
# to the first ", " / " then " / " and " / " in a "; over 40 characters, or holding &&, ; or |, is sent back once per distinct line 1.
# Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir"
printf 'import sys\nsys.exit(0)\n' > "$TMP/fake_music_card_check.py"; export MUSIC_CARD_CHECK="$TMP/fake_music_card_check.py"
# lane_watch.sh starts the board's tick in the background; this test only reads the send log, so the tick is a no-op here.
printf 'import sys\nsys.exit(0)\n' > "$TMP/fake_lane_board.py"; export LANE_BOARD_SCRIPT="$TMP/fake_lane_board.py"

sent_cmd() { grep -q "^rl	Hub: line 1 of your report.md gives Jonathan a ! command that is too long" "$SEND_LOG"; }
sc_try() { # sc_try <report line 1> <out>
  rm -f "$rl_dir"/.stepcmd-*
  su_watch "$1" "$2"
}

LONG='STEP-FOR-JONATHAN type ! git -C /home/example/repos/Claude_Commandz fetch -q origin main && python3 install_scripts.py in a terminal, then read RESULT: PASS'
sc_try "$LONG" "$TMP/sc-out1"
if sent_cmd && grep -q '^step command too long: rl' "$TMP/sc-out1" && grep -q 'chains commands' "$SEND_LOG"; then
  echo "ok   a long chained ! command is named and the lane is sent back"
else echo "FAIL long chained: send=$(cat "$SEND_LOG") out=$(cat "$TMP/sc-out1")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN type `!bash ~/.local/bin/wall-install` in a terminal, then read RESULT: PASS' "$TMP/sc-out2"
if ! sent_cmd; then echo "ok   a short named command in backticks passes"
else echo "FAIL short named: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN run !guard-install in a terminal, then read RESULT: PASS' "$TMP/sc-out3"
if ! sent_cmd; then echo "ok   a short unquoted command passes (prose after the comma is not read as the command)"
else echo "FAIL short unquoted: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN type `!bash a.sh; bash b.sh` then read RESULT: PASS' "$TMP/sc-out4"
if sent_cmd && grep -q 'chains commands' "$SEND_LOG"; then echo "ok   a short command that chains with a semicolon is sent back"
else echo "FAIL semicolon chain: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN type "!cat x | grep y" then read RESULT: PASS' "$TMP/sc-out5"
if sent_cmd; then echo "ok   a pipe counts as chaining"
else echo "FAIL pipe: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN type `!bash /home/example/repos/Claude_Commandz/global/.claude/scripts/some_long_installer_name.sh` then read RESULT: PASS' "$TMP/sc-out6"
if sent_cmd && grep -q 'characters' "$SEND_LOG"; then echo "ok   one long command with no chaining is sent back for its length"
else echo "FAIL long single: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'STEP-FOR-JONATHAN open https://example.com/page and click Approve; done when it says approved | saved' "$TMP/sc-out7"
if ! sent_cmd; then echo "ok   a step with no ! command is left alone, whatever punctuation it holds"
else echo "FAIL no command: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

sc_try 'DONE shipped, run !bash a.sh && bash b.sh and read RESULT: PASS' "$TMP/sc-out8"
if ! sent_cmd; then echo "ok   only a STEP-FOR-JONATHAN line is read"
else echo "FAIL non-step: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

# Once per distinct line 1: a watcher started again on the same report says nothing more.
sc_try "$LONG" "$TMP/sc-out9"
: > "$SEND_LOG"
su_again "$TMP/sc-out10"
if ! sent_cmd; then echo "ok   the same line 1 is not sent back twice"
else echo "FAIL repeated: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -f "$su_rep"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch step-command tests passed"
