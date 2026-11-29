#!/usr/bin/env bash
# Tests for lane_watch.sh, part 5: a music card that recommends keep-live, drop the build or revert is sent back (step_music_card_check).
# 29 Nov 2026, hub peer-inbox line 282: a music-review lane asked Jonathan "Drop tonight's test build and keep the music that is live ... yes or no?".
# His goal is a pro-sounding track per band member, each composable on its own, mixed; keep-live is the fallback, never the recommended pick.
# When a report changes, the watcher runs music_card_check.py line <report.md> (here a fake, set by MUSIC_CARD_CHECK); REFUSE (exit 1) sends the lane
# back with the helper's words, ERROR (exit 2) tells the hub and does not blame the lane, PASS says nothing. Once per distinct line 1. Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir" "$rc_home/.config/afa"
MC_CALLS="$TMP/mc-calls"
cat > "$TMP/fake_music_card_check.py" <<'PY'
import os, sys
open(os.environ["MC_CALLS"], "a").write(" ".join(sys.argv[1:]) + "\n")
mode = os.environ.get("MC_MODE", "pass")
if mode == "refuse":
    print("REFUSE: the recommended pick is keep-live. His goal is a pro-sounding track per band member; move forward correctly, not back to the live music.")
    sys.exit(1)
if mode == "error":
    print("ERROR: cannot read the report: no such file")
    sys.exit(2)
print("PASS: no music card with a keep-live pick")
PY
export MUSIC_CARD_CHECK="$TMP/fake_music_card_check.py" MC_CALLS
mc_try() { # mc_try <mode> <report line 1> <out>
  export MC_MODE="$1"; : > "$MC_CALLS"; rm -f "$rl_dir"/.musiccard-*
  su_watch "$2" "$3"
}
mc_calls() { wc -l < "$MC_CALLS" | tr -d ' '; }
sent_music() { grep -q "^rl	Hub: line 1 of your report.md puts a music card" "$SEND_LOG"; }

CARD="STEP-FOR-JONATHAN open https://example.com/card in the fleet Chromium; card: Drop tonight's test build and keep the music that is live, yes or no?"

for m in NCC-74656 NX-01; do
  printf '%s\n' "$m" > "$rc_home/.config/afa/machine"
  mc_try refuse "$CARD" "$TMP/mc-out1"
  if [ "$(mc_calls)" = 1 ] && grep -q "^line .*/report.md$" "$MC_CALLS" && grep -q '^music card: rl' "$TMP/mc-out1" && sent_music \
     && grep -q 'pro-sounding track per band member' "$SEND_LOG" && grep -q 'music_card_check.py' "$SEND_LOG"; then
    echo "ok   on $m a keep-live music card is named and the lane is sent back with the helper's words"
  else echo "FAIL music refuse on $m: calls=$(mc_calls) out=$(cat "$TMP/mc-out1") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
done

mc_try refuse "BLOCKED music review, waiting on the hub. Recommended: revert to the approved mix" "$TMP/mc-out2"
if [ "$(mc_calls)" = 1 ] && sent_music; then echo "ok   the check does not depend on the first word of line 1 (a BLOCKED line is checked too)"
else echo "FAIL music on BLOCKED line: calls=$(mc_calls) out=$(cat "$TMP/mc-out2")"; failures=$((failures + 1)); fi

mc_try pass "$CARD" "$TMP/mc-out3"
if [ "$(mc_calls)" = 1 ] && ! grep -q 'music card' "$TMP/mc-out3" && ! sent_music; then echo "ok   a card the helper passes is left alone"
else echo "FAIL music pass: calls=$(mc_calls) out=$(cat "$TMP/mc-out3") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

mc_try error "$CARD" "$TMP/mc-out4"
if [ "$(mc_calls)" = 1 ] && grep -q '^music card check could not run: rl' "$TMP/mc-out4" && grep -q 'no such file' "$TMP/mc-out4" && ! sent_music; then
  echo "ok   a helper that cannot run is named to the hub and the lane is not blamed"
else echo "FAIL music error: calls=$(mc_calls) out=$(cat "$TMP/mc-out4") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

# Once per distinct line 1: a touched report with the same line is not sent back again; a rewritten line is checked again.
export MC_MODE=refuse; : > "$MC_CALLS"; rm -f "$rl_dir"/.musiccard-*
su_watch "$CARD" "$TMP/mc-out5"
: > "$SEND_LOG"; : > "$MC_CALLS"
su_again "$TMP/mc-out6"
if ! sent_music && [ "$(mc_calls)" = 0 ]; then echo "ok   the same line 1, touched again, is not sent back a second time"
else echo "FAIL repeat: calls=$(mc_calls) out=$(cat "$TMP/mc-out6") send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
printf '%s\nbody line two\n' "${CARD/yes or no/yes or no, really}" > "$su_rep"
: > "$MC_CALLS"; su_again "$TMP/mc-out7"
if [ "$(mc_calls)" = 1 ] && sent_music; then echo "ok   a rewritten line 1 that still recommends keep-live is sent back again"
else echo "FAIL rewrite: calls=$(mc_calls) out=$(cat "$TMP/mc-out7")"; failures=$((failures + 1)); fi
rm -f "$su_rep" "$rc_home/.config/afa/machine"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch music card tests passed"
