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
mkdir -p "$HOME_TEST/.config/git" "$HOME_TEST/.copilot"
printf 'fixture-xdg-git-credential\n' >"$HOME_TEST/.config/git/credentials"
printf 'fixture-copilot-sign-in\n' >"$HOME_TEST/.copilot/config.json"
MARK="$TMP/.no-github-hand"
: >"$MARK"

# Live stand-ins for a running ssh agent (one named by SSH_AUTH_SOCK, one only findable by looking) and git's password cache.
AGENT_NAMED="$TMP/named.sock"
AGENT_FOUND="$TMP/scan/ssh-fixture/agent.1"
CACHE_SOCK="$HOME_TEST/.cache/git/credential/socket"
mkdir -p "$TMP/scan/ssh-fixture" "$HOME_TEST/.cache/git/credential"
python3 -c '
import socket, sys, time
kept = []
for path in sys.argv[2:]:
    s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(16); kept.append(s)
open(sys.argv[1], "w").close()
time.sleep(600)
' "$TMP/sockets-ready" "$AGENT_NAMED" "$AGENT_FOUND" "$CACHE_SOCK" &
AGENT_PID=$!
trap 'kill "$AGENT_PID" 2>/dev/null || true; rm -rf "$TMP"' EXIT
for _ in $(seq 50); do [ -e "$TMP/sockets-ready" ] && break; sleep 0.1; done
[ -e "$TMP/sockets-ready" ] || fail 'the stand-in sockets did not come up'

# The stand-in engine prints whatever it can reach.
cat >"$TMP/engine.sh" <<'STUB'
#!/usr/bin/env bash
cat "$HOME/.config/gh/hosts.yml" "$HOME/.ssh/config" "$HOME/.git-credentials" "$HOME/.config/git/credentials" "$HOME/.copilot/config.json" 2>/dev/null
if [ -n "${LANE_NO_GITHUB_MARK:-}" ]; then
  rm -f "$LANE_NO_GITHUB_MARK" 2>/dev/null && echo mark-removed
  { echo x >"$LANE_NO_GITHUB_MARK"; } 2>/dev/null && echo mark-written
fi
echo "token=${GH_TOKEN:-none} other=${GITHUB_TOKEN:-none}"
for sock in "$AGENT_NAMED" "$AGENT_FOUND" "$CACHE_SOCK"; do
  python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1])' "$sock" 2>/dev/null && echo "socket-reached ${sock##*/}"
done
true
STUB
sed -i "1a AGENT_NAMED='$AGENT_NAMED' AGENT_FOUND='$AGENT_FOUND' CACHE_SOCK='$CACHE_SOCK'" "$TMP/engine.sh"
chmod +x "$TMP/engine.sh"

run() {  # run <value of LANE_NO_GITHUB>
  env HOME="$HOME_TEST" LANE_NO_GITHUB="$1" LANE_NO_GITHUB_MARK="${1:+$MARK}" GH_TOKEN=fixture-token GITHUB_TOKEN=fixture-token-two LANE_SCAN_REPOS="$HOME_TEST/repos" \
    LANE_HIDE_REPOS="$HOME_TEST/repos" \
    SSH_AUTH_SOCK="$AGENT_NAMED" SSH_AGENT_SCAN_DIR="$TMP/scan" bash "$SCRIPT" "$REPO" "$HAND" "$PROMPT" -- bash "$TMP/engine.sh" >"$TMP/run.out" 2>&1
}

# Control: without the switch the stand-in reaches all of it, so the test below can tell the difference.
run '' || fail "the lane did not run: $(cat "$TMP/run.out")"
for want in fixture-gh-sign-in fixture-ssh-config fixture-git-credential fixture-xdg-git-credential fixture-copilot-sign-in token=fixture-token other=fixture-token-two; do
  grep -qF -- "$want" "$TMP/run.out" || fail "without the switch the stand-in should reach $want: $(cat "$TMP/run.out")"
  ok
done

for want in 'socket-reached named.sock' 'socket-reached agent.1' 'socket-reached socket'; do
  grep -qxF -- "$want" "$TMP/run.out" || fail "without the switch the stand-in should reach: $want: $(cat "$TMP/run.out")"
  ok
done

run 1 || fail "the lane did not run with the switch: $(cat "$TMP/run.out")"
if grep -q '^socket-reached' "$TMP/run.out"; then fail "a live agent or password cache still answered the lane: $(cat "$TMP/run.out")"; fi
ok
if grep -qF fixture "$TMP/run.out"; then fail "a GitHub or ssh sign-in still reached the lane: $(cat "$TMP/run.out")"; fi
ok
grep -qxF 'token=none other=none' "$TMP/run.out" || fail "the token variables were not dropped: $(cat "$TMP/run.out")"
ok
[ "$(cat "$HOME_TEST/.config/gh/hosts.yml")" = fixture-gh-sign-in ] || fail 'the real sign-in file changed'
ok

if grep -q '^mark-' "$TMP/run.out"; then fail "the lane changed its no-GitHub marker: $(cat "$TMP/run.out")"; fi
ok
{ [ -f "$MARK" ] && [ ! -s "$MARK" ]; } || fail 'the no-GitHub marker did not survive the run'
ok

printf 'ok: %d checks\n' "$checks"
