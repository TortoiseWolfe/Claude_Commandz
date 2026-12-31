#!/usr/bin/env bash
# A free-engine lane the filler starts gets --no-github: lane_hide_secrets.sh (LANE_NO_GITHUB=1) hides the GitHub and ssh sign-ins from it and
# drops the token variables. Without that, the engine could read any repo, or post, as the owner. Every value here is a made-up fixture.
# It has no skip path: a machine without user namespaces fails here.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
unset LANE_SECRET_ENV LANE_HIDE_EXTRA_ROOTS LANE_HIDE_REPOS LANE_SCAN_REPOS LANE_TOOL_OUTPUT_DIR LANE_NO_GITHUB GH_CONFIG_DIR XDG_CONFIG_HOME

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane_hide_secrets.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-no-github.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

unshare -Urm true 2>/dev/null || fail 'this machine cannot make a user and mount namespace (unshare -Urm); on Ubuntu 24.04 run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0'
command -v setpriv >/dev/null || fail 'setpriv is not installed'

HOME_TEST="$TMP/home"
REPO="$TMP/project"
HAND="$TMP/hand"
PROMPT="$TMP/prompt.md"
mkdir -p "$HOME_TEST/repos" "$HOME_TEST/.config/gh" "$HOME_TEST/.ssh" "$REPO" "$HAND"
printf 'Do the ticket.\n' >"$PROMPT"
printf 'fixture-gh-sign-in\n' >"$HOME_TEST/.config/gh/hosts.yml"
printf 'fixture-ssh-config\n' >"$HOME_TEST/.ssh/config"
printf 'fixture-git-credential\n' >"$HOME_TEST/.git-credentials"

# The stand-in engine prints whatever it can reach.
cat >"$TMP/engine.sh" <<'STUB'
#!/usr/bin/env bash
cat "$HOME/.config/gh/hosts.yml" "$HOME/.ssh/config" "$HOME/.git-credentials" 2>/dev/null
echo "token=${GH_TOKEN:-none} other=${GITHUB_TOKEN:-none}"
STUB
chmod +x "$TMP/engine.sh"

run() {  # run <value of LANE_NO_GITHUB>
  env HOME="$HOME_TEST" LANE_NO_GITHUB="$1" GH_TOKEN=fixture-token GITHUB_TOKEN=fixture-token-two LANE_SCAN_REPOS="$HOME_TEST/repos" \
    LANE_HIDE_REPOS="$HOME_TEST/repos" bash "$SCRIPT" "$REPO" "$HAND" "$PROMPT" -- bash "$TMP/engine.sh" >"$TMP/run.out" 2>&1
}

# Control: without the switch the stand-in reaches all of it, so the test below can tell the difference.
run '' || fail "the lane did not run: $(cat "$TMP/run.out")"
for want in fixture-gh-sign-in fixture-ssh-config fixture-git-credential token=fixture-token other=fixture-token-two; do
  grep -qF -- "$want" "$TMP/run.out" || fail "without the switch the stand-in should reach $want: $(cat "$TMP/run.out")"
  ok
done

run 1 || fail "the lane did not run with the switch: $(cat "$TMP/run.out")"
if grep -qF fixture "$TMP/run.out"; then fail "a GitHub or ssh sign-in still reached the lane: $(cat "$TMP/run.out")"; fi
ok
grep -qxF 'token=none other=none' "$TMP/run.out" || fail "the token variables were not dropped: $(cat "$TMP/run.out")"
ok
[ "$(cat "$HOME_TEST/.config/gh/hosts.yml")" = fixture-gh-sign-in ] || fail 'the real sign-in file changed'
ok

printf 'ok: %d checks\n' "$checks"
