#!/usr/bin/env bash
# Tests for lane_watch.sh, part 5: a STEP-FOR-JONATHAN whose line 1 names a credential the repo's GitHub secrets already hold is sent back
# (step_secret_check). Hub job, 1 Dec 2026: a lane asked Jonathan to supply a *_KEY that the repo already had as an Actions secret, so his one step
# was a step he did not need to take. A credential is a word ending _KEY, _TOKEN, _SECRET or _PASSWORD (capitals, digits, underscores). The repo is
# the one the line names (github.com/<owner>/<repo> or -R <owner>/<repo>), else the repo of the lane's folder (its git origin). `gh secret list -R
# <repo>` gives names only (a fake gh answers here). Unreadable gh, an unknown repo or a name that is not held: nothing is said (fails open).
# Shared setup: lane_watch_common.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

mkdir -p "$su_dir"
printf 'import sys\nsys.exit(0)\n' > "$TMP/fake_music_card_check.py"; export MUSIC_CARD_CHECK="$TMP/fake_music_card_check.py"
# lane_watch.sh starts the board's tick in the background, and the tick now asks gh for Harmonic Egg's open issues; this test counts every gh call, so the tick is a no-op here.
printf 'import sys\nsys.exit(0)\n' > "$TMP/fake_lane_board.py"; export LANE_BOARD_SCRIPT="$TMP/fake_lane_board.py"
SS_LOG="$TMP/ss-gh-log"; SS_MODE="$TMP/ss-gh-mode"; export SS_LOG SS_MODE
cat > "$TMP/fakebin-rc/gh" <<'SH'
#!/usr/bin/env bash
echo "$*" >> "$SS_LOG"
[ "$1 $2" = "secret list" ] || exit 1
case "$(cat "$SS_MODE" 2>/dev/null)" in
  fail)  echo "HTTP 403: Resource not accessible" >&2; exit 1 ;;
  empty) exit 0 ;;
  *)     printf 'DEPLOY_TOKEN\t2026-11-01T00:00:00Z\nVOICE_API_KEY\t2026-11-02T00:00:00Z\nWEBHOOK_SECRET\t2026-11-03T00:00:00Z\n' ;;
esac
SH
chmod +x "$TMP/fakebin-rc/gh"

# The lane's folder is a real git repo whose origin is a GitHub address (never contacted).
lane_repo="$TMP/lane-repo"; git init -q "$lane_repo"; git -C "$lane_repo" remote add origin https://github.com/acme/site.git
export FAKE_LANE_DIR="$lane_repo"

ss_try() { # ss_try <gh mode> <report line 1> <out>
  printf '%s' "$1" > "$SS_MODE"; : > "$SS_LOG"; rm -f "$rl_dir"/.stepsecret-*
  su_watch "$2" "$3"
}
sent_secret() { grep -q "^rl	Hub: line 1 of your report.md asks Jonathan for a credential" "$SEND_LOG"; }
gh_calls() { wc -l < "$SS_LOG" | tr -d ' '; }

STEP='STEP-FOR-JONATHAN open https://example.com/vault in the fleet Chromium and paste VOICE_API_KEY into the field, done when it says saved'

ss_try held "$STEP" "$TMP/ss-out1"
if sent_secret && grep -q 'VOICE_API_KEY' "$SEND_LOG" && grep -q 'secret list -R acme/site' "$SS_LOG" && grep -q '^step names a credential GitHub already holds: rl' "$TMP/ss-out1" \
   && ! grep -q '2026-11-02' "$TMP/ss-out1" "$SEND_LOG"; then
  echo "ok   a step naming a credential the lane's repo already holds as a secret is named and the lane is sent back (names only)"
else echo "FAIL held secret: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG") out=$(cat "$TMP/ss-out1")"; failures=$((failures + 1)); fi

ss_try held 'STEP-FOR-JONATHAN open https://example.com/vault and paste NEW_THING_KEY, done when it says saved' "$TMP/ss-out2"
if [ "$(gh_calls)" = 1 ] && ! sent_secret; then echo "ok   a credential the repo does not hold is left alone"
else echo "FAIL unheld secret: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi

ss_try held "STEP-FOR-JONATHAN open https://example.com/vault and set VOICE_API_KEY_OLD and XVOICE_API_KEY2 and voice_api_key" "$TMP/ss-out3"
if ! sent_secret; then echo "ok   a longer word, a prefix and lowercase are not read as the held name"
else echo "FAIL look-alike names: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

ss_try held 'STEP-FOR-JONATHAN open https://example.com/vault and paste NEW_THING_KEY,VOICE_API_KEY and ANOTHER_KEY VOICE_API_KEY, done when saved' "$TMP/ss-out3b"
if sent_secret && grep -q 'VOICE_API_KEY' "$SEND_LOG"; then echo "ok   a held name right after another name (comma or one space) is still found"
else echo "FAIL adjacent names: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

ss_try held 'STEP-FOR-JONATHAN open https://github.com/settings/tokens and create DEPLOY_TOKEN, done when listed' "$TMP/ss-out3c"
if grep -q 'secret list -R acme/site' "$SS_LOG" && ! grep -q 'settings/tokens' "$SS_LOG" && sent_secret; then echo "ok   a github.com account page (settings, orgs, apps) is not read as a repo; the lane's own repo is used"
else echo "FAIL account page: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi

ss_try fail "$STEP" "$TMP/ss-out4"
if ! sent_secret && ! grep -q 'credential' "$TMP/ss-out4"; then echo "ok   a gh that cannot read the secrets fails open (the step goes through)"
else echo "FAIL unreadable gh: send=$(cat "$SEND_LOG") out=$(cat "$TMP/ss-out4")"; failures=$((failures + 1)); fi

ss_try empty "$STEP" "$TMP/ss-out5"
if ! sent_secret; then echo "ok   a repo with no secrets is left alone"
else echo "FAIL empty list: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi

ss_try held 'DONE shipped, items 1, VOICE_API_KEY is set in the repo' "$TMP/ss-out6"
if [ "$(gh_calls)" = 0 ] && ! sent_secret; then echo "ok   only a STEP-FOR-JONATHAN line is read (and gh is not even asked)"
else echo "FAIL non-step line: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi

ss_try held 'STEP-FOR-JONATHAN open https://example.com/page and click Approve, done when the page says approved' "$TMP/ss-out7"
if [ "$(gh_calls)" = 0 ] && ! sent_secret; then echo "ok   a step with no credential name never asks gh"
else echo "FAIL no name: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi

ss_try held 'STEP-FOR-JONATHAN open https://github.com/other/thing/settings/secrets/actions and add DEPLOY_TOKEN' "$TMP/ss-out8"
if grep -q 'secret list -R other/thing' "$SS_LOG" && ! grep -q 'acme/site' "$SS_LOG" && sent_secret; then
  echo "ok   a repo named in the line wins over the lane's own folder"
else echo "FAIL repo in line: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi

export FAKE_LANE_DIR=/nowhere
ss_try held "$STEP" "$TMP/ss-out9"
if [ "$(gh_calls)" = 0 ] && ! sent_secret; then echo "ok   a lane folder with no git origin and no repo in the line is left alone (gh not asked)"
else echo "FAIL no repo: send=$(cat "$SEND_LOG") gh=$(cat "$SS_LOG")"; failures=$((failures + 1)); fi
export FAKE_LANE_DIR="$lane_repo"

# Once per distinct line 1: a watcher started again on the same report says nothing more; a rewritten line is checked again.
ss_try held "$STEP" "$TMP/ss-out10"
printf '%s' held > "$SS_MODE"; : > "$SS_LOG"; : > "$SEND_LOG"
su_again "$TMP/ss-out11"
if ! sent_secret; then echo "ok   the same line 1 is not sent back twice"
else echo "FAIL repeated: send=$(cat "$SEND_LOG")"; failures=$((failures + 1)); fi
rm -f "$su_rep"

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch step-secret tests passed"
