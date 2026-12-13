#!/usr/bin/env bash
# Tests for lane_watch.sh, part 4: a page handed to Jonathan gets a layout check (step_layout_check). Jonathan, 28 Nov 2026: "you should already
# know I hate the one long column". When a report's line 1 is a STEP-FOR-JONATHAN whose link is a page on this machine (a localhost page on the
# tower, or a page on this machine's own name), the watcher runs layout_check.py (here a fake, set by LAYOUT_CHECK) and, when it says FAIL, sends
# the lane back with the measured numbers. The real browser run is tests/run_layout_check_smoke.sh. Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir" "$rc_home/.config/afa"
LC_CALLS="$TMP/lc-calls"
cat > "$TMP/fake_layout_check.py" <<'PY'
import os, sys
open(os.environ["LC_CALLS"], "a").write(sys.argv[1] + "\n")
mode = os.environ.get("LC_MODE", "pass")
if mode == "fail":
    print("FAIL %s: one long column at 1920x1080. content spans only 720 of 1920 px (37%%) across, one narrow column; the page is 5200 px tall (4.8 screens of 1080)" % sys.argv[1])
    sys.exit(1)
if mode == "error":
    print("ERROR %s: the browser container failed (exit 125): no such image" % sys.argv[1])
    sys.exit(2)
print("PASS %s: content spans 1840 of 1920 px (95%%), page is 1.0 screens tall" % sys.argv[1])
PY
export LAYOUT_CHECK="$TMP/fake_layout_check.py" LC_CALLS
machine() { printf '%s\n' "$1" > "$rc_home/.config/afa/machine"; }
lc_try() { # lc_try <machine> <mode> <report line 1> <out>
  machine "$1"; export LC_MODE="$2"; : > "$LC_CALLS"
  su_watch "$3" "$4"
}
lc_calls() { wc -l < "$LC_CALLS" | tr -d ' '; }
sent_layout() { grep -q "^rl	Hub: line 1 of your report.md hands Jonathan a page that is one long column" "$SEND_LOG"; }

host="$(hostname | tr 'A-Z' 'a-z')"
STEP_LOCAL='STEP-FOR-JONATHAN open http://127.0.0.1:8765/boss.html on the tower screen (fleet Chromium), done when the grid shows'

lc_try NCC-74656 fail "$STEP_LOCAL" "$TMP/lc-out1"
if [ "$(lc_calls)" = 1 ] && grep -q '^http://127.0.0.1:8765/boss.html$' "$LC_CALLS" && grep -q '^layout fail: rl' "$TMP/lc-out1" && sent_layout \
   && grep -q '37%' "$SEND_LOG" && grep -q '4.8 screens' "$SEND_LOG" && grep -q 'layout_check.py' "$SEND_LOG"; then
  echo "ok   a one-column localhost page on the tower is named and the lane is sent back with the measured numbers"
else echo "FAIL layout fail on the tower: calls=$(lc_calls) out=$(cat "$TMP/lc-out1") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

lc_try NCC-74656 pass "$STEP_LOCAL" "$TMP/lc-out2"
if [ "$(lc_calls)" = 1 ] && ! grep -q 'layout' "$TMP/lc-out2" && ! sent_layout; then
  echo "ok   a localhost page that uses the width is checked and left alone"
else echo "FAIL layout pass: calls=$(lc_calls) out=$(cat "$TMP/lc-out2") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

lc_try NCC-74656 fail 'STEP-FOR-JONATHAN open https://vercel.com/acme/site/deployments (fleet Chromium tab "Deployments"), approve' "$TMP/lc-out3"
if [ "$(lc_calls)" = 0 ] && ! grep -q 'layout' "$TMP/lc-out3" && ! sent_layout; then
  echo "ok   an outside https page is not layout-checked"
else echo "FAIL outside page checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out3")"; failures=$((failures + 1)); fi

lc_try NCC-74656 fail "DONE shipped, items 0, see http://127.0.0.1:8765/boss.html" "$TMP/lc-out4"
if [ "$(lc_calls)" = 0 ] && ! sent_layout; then echo "ok   only a STEP-FOR-JONATHAN line is layout-checked"
else echo "FAIL non-step line checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out4")"; failures=$((failures + 1)); fi

lc_try NCC-74656 fail 'STEP-FOR-JONATHAN open http://localhost:8765@evil.example/boss.html in your browser' "$TMP/lc-out5"
if [ "$(lc_calls)" = 0 ] && ! sent_layout; then echo "ok   a link with a user-name trick (@) is not read as a localhost page"
else echo "FAIL @ link checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out5")"; failures=$((failures + 1)); fi

lc_try NCC-74656 error "$STEP_LOCAL" "$TMP/lc-out6"
if [ "$(lc_calls)" = 1 ] && grep -q '^layout check could not run: rl' "$TMP/lc-out6" && grep -q 'no such image' "$TMP/lc-out6" && ! sent_layout; then
  echo "ok   a browser that cannot run is named to the hub and the lane is not blamed"
else echo "FAIL layout error: calls=$(lc_calls) out=$(cat "$TMP/lc-out6") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

lc_try NX-01 fail "$STEP_LOCAL" "$TMP/lc-out7"
if [ "$(lc_calls)" = 0 ] && ! sent_layout; then echo "ok   on NX-01 a localhost page is not layout-checked (its own rule already refuses that link)"
else echo "FAIL NX-01 localhost checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out7")"; failures=$((failures + 1)); fi

lc_try NX-01 fail "STEP-FOR-JONATHAN open http://$host:8080/boss.html on the tower screen" "$TMP/lc-out8"
if [ "$(lc_calls)" = 1 ] && grep -q "^http://$host:8080/boss.html$" "$LC_CALLS" && sent_layout; then
  echo "ok   a page on this machine's own name is layout-checked on either machine"
else echo "FAIL own-name page: calls=$(lc_calls) out=$(cat "$TMP/lc-out8") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

lc_try NCC-74656 fail "STEP-FOR-JONATHAN open http://$host.example.com:8080/boss.html" "$TMP/lc-out9"
if [ "$(lc_calls)" = 0 ] && ! sent_layout; then echo "ok   a look-alike host name is not read as this machine"
else echo "FAIL look-alike host checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out9")"; failures=$((failures + 1)); fi

# The same page after a rewrite is checked again (the lane fixed it, or did not).
export LC_MODE=fail; : > "$LC_CALLS"; machine NCC-74656
printf '%s\nbody line two\n' "$STEP_LOCAL" > "$su_rep"
su_again "$TMP/lc-out10"
if [ "$(lc_calls)" = 1 ] && sent_layout; then echo "ok   a touched report is layout-checked again"
else echo "FAIL recheck: calls=$(lc_calls) out=$(cat "$TMP/lc-out10")"; failures=$((failures + 1)); fi
rm -f "$su_rep" "$rc_home/.config/afa/machine"

# 13 Dec 2026 (band-song): a link to an audio or video file is not a page. It is passed over (the helper is never run), and a page link on the same line is still checked.
lc_fresh() { rm -f "$su_rep" "$rl_dir/.reportseen-rl"; lc_try "$@"; }  # (no report and no seen-stamp left from the case before: a stamp of a report that is gone wakes the watcher on an empty report, and it exits before the new line is written)
for ext in mp3 wav ogg flac m4a mp4 webm mov MP3; do
  lc_fresh NCC-74656 fail "STEP-FOR-JONATHAN open http://localhost:8420/clip-hook1-bars17-24.$ext and listen, done when you have said which take" "$TMP/lc-out11"
  if [ "$(lc_calls)" = 0 ] && ! sent_layout; then echo "ok   a .$ext link is not layout-checked"
  else echo "FAIL .$ext link checked: calls=$(lc_calls) out=$(cat "$TMP/lc-out11")"; failures=$((failures + 1)); fi
done
lc_fresh NCC-74656 fail "STEP-FOR-JONATHAN listen to http://127.0.0.1:8420/clip.mp3?t=3 then open http://127.0.0.1:8765/boss.html on the tower screen" "$TMP/lc-out12"
if [ "$(lc_calls)" = 1 ] && grep -q '^http://127.0.0.1:8765/boss.html$' "$LC_CALLS" && sent_layout; then
  echo "ok   an mp3 link beside an html page: the page is still checked"
else echo "FAIL mp3 beside page: calls=$(lc_calls) out=$(cat "$TMP/lc-out12")"; failures=$((failures + 1)); fi
lc_fresh NCC-74656 fail "STEP-FOR-JONATHAN open http://127.0.0.1:8765/mp3/index.html on the tower screen" "$TMP/lc-out13"
if [ "$(lc_calls)" = 1 ] && sent_layout; then echo "ok   a page whose folder is called mp3 is still checked"
else echo "FAIL mp3 folder page: calls=$(lc_calls) out=$(cat "$TMP/lc-out13")"; failures=$((failures + 1)); fi
rm -f "$su_rep" "$rc_home/.config/afa/machine"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch layout tests passed"
