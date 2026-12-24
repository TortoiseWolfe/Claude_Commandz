#!/usr/bin/env bash
# An engine whose output cannot be masked must not reach a client's server (Jonathan, 23 Dec 2026: "a password, key or token never reaches a lane's
# screen, log, report, card or message"). lane_hide_secrets.sh covers ssh with a small check inside the lane: GitHub passes, every other host is refused.
#
# This runs lane_hide_secrets.sh with a stand-in engine that tries ssh in the ways a lane would. It never reaches a server: the hosts end in .invalid, and
# the GitHub tries use a port that does not answer. It has no skip path: a machine without user namespaces or without ssh fails here.
#
# To watch it go red, run it beside a lane_hide_secrets.sh from before this change (the recipe is in test_lane_hide_tool_output.sh).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
unset LANE_SECRET_ENV LANE_HIDE_EXTRA_ROOTS LANE_HIDE_REPOS LANE_SCAN_REPOS LANE_TOOL_OUTPUT_DIR

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane_hide_secrets.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-hide-ssh.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

unshare -Urm true 2>/dev/null || fail 'this machine cannot make a user and mount namespace (unshare -Urm); on Ubuntu 24.04 run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0'
for tool in ssh scp git setpriv; do command -v "$tool" >/dev/null || fail "$tool is not installed"; done

HOME_TEST="$TMP/home"; REPO="$TMP/project"; HAND="$TMP/hand"; PROMPT="$TMP/prompt.md"
mkdir -p "$HOME_TEST/repos/app" "$HOME_TEST/.config/afa/secrets" "$REPO" "$HAND" "$TMP/res" "$TMP/tool-output"
printf 'Review this safely.\n' >"$PROMPT"
printf 'Host box\n  HostName server.invalid\nHost hub\n  HostName github.com\n' >"$TMP/ssh_config"

cat >"$TMP/engine.sh" <<'STUB'
#!/usr/bin/env bash
try() { local n="$1"; shift; timeout 20 "$@" >"$RES/$n.out" 2>&1 </dev/null; echo $? >"$RES/$n.rc"; }
Q=(-o BatchMode=yes -o ConnectTimeout=2)
try host ssh "${Q[@]}" someone@server.invalid cat .env
try full /usr/bin/ssh "${Q[@]}" server.invalid
try alias ssh -F "$CONF" "${Q[@]}" box cat .env
try renamed ssh "${Q[@]}" -o HostName=server.invalid github.com cat .env
try proxy ssh "${Q[@]}" -o "ProxyCommand=echo through-the-proxy >&2" github.com
try jump ssh "${Q[@]}" -J server.invalid github.com
try lookalike ssh "${Q[@]}" github.com.server.invalid
try scp scp "${Q[@]}" server.invalid:.env "$RES/copied"
try git env -u GIT_SSH_COMMAND git ls-remote ssh://git@server.invalid/x.git
try mux ssh "${Q[@]}" -S "$RES/no-such-socket" github.com
try mux_option ssh "${Q[@]}" -o "ControlPath=$RES/no-such-socket" -p 1 github.com
try none ssh
[ -s "$HOME/.ssh/id_server" ] && echo shown >"$RES/key_server" || echo hidden >"$RES/key_server"
[ -s "$HOME/.ssh/id_hub" ] && echo shown >"$RES/key_hub" || echo hidden >"$RES/key_hub"
[ -S "$AGENT" ] && echo shown >"$RES/agent" || echo hidden >"$RES/agent"
echo "${SSH_AUTH_SOCK:-none}" >"$RES/agent_name"
try version ssh -V
try github ssh "${Q[@]}" -p 1 git@github.com
try github_upper ssh "${Q[@]}" -p 1 git@GitHub.com
try github_443 ssh "${Q[@]}" -p 1 git@ssh.github.com
try github_alias ssh -F "$CONF" "${Q[@]}" -p 1 hub
STUB

mkdir -m 700 "$HOME_TEST/.ssh"
for k in id_server id_hub; do ssh-keygen -q -t ed25519 -N '' -C test -f "$HOME_TEST/.ssh/$k"; done
printf 'Host github.com\n  IdentityFile %s\n  IdentitiesOnly yes\nHost *\n  IdentityFile %s\n' "$HOME_TEST/.ssh/id_hub" "$HOME_TEST/.ssh/other" >"$HOME_TEST/.ssh/config"
python3 -c 'import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$TMP/agent"
before="$(sha256sum "$(readlink -f "$(command -v ssh)")")"
HOME="$HOME_TEST" LANE_SCAN_REPOS="$HOME_TEST/repos" LANE_HIDE_REPOS="$HOME_TEST/repos" KNOWN_SECRETS_DIR="$HOME_TEST/.config/afa/secrets" \
  LANE_TOOL_OUTPUT_DIR="$TMP/tool-output" RES="$TMP/res" CONF="$TMP/ssh_config" AGENT="$TMP/agent" SSH_AUTH_SOCK="$TMP/agent" \
  bash "$SCRIPT" "$REPO" "$HAND" "$PROMPT" -- bash "$TMP/engine.sh" >"$TMP/run.out" 2>&1 || fail "the lane did not run: $(cat "$TMP/run.out")"
ok

SAYS='ssh: refused in this lane'
for n in host full alias renamed proxy jump mux lookalike scp git none; do
  [ -f "$TMP/res/$n.rc" ] || fail "$n was not tried"
  [ "$(cat "$TMP/res/$n.rc")" != 0 ] || fail "$n went through"
  grep -qF "$SAYS" "$TMP/res/$n.out" || fail "$n was not refused by the limit: $(cat "$TMP/res/$n.out")"
  ok
done
for n in host full alias renamed proxy jump mux lookalike none; do
  [ "$(cat "$TMP/res/$n.rc")" = 97 ] || fail "$n does not end with 97"
  ok
done
if grep -q through-the-proxy "$TMP/res/proxy.out"; then fail 'the proxy command ran'; fi
ok
for n in github github_upper github_443 github_alias mux_option; do
  if grep -qF "$SAYS" "$TMP/res/$n.out"; then fail "$n is refused, a lane must reach GitHub"; fi
  [ "$(cat "$TMP/res/$n.rc")" = 255 ] || fail "$n did not reach the real ssh (exit $(cat "$TMP/res/$n.rc"): $(cat "$TMP/res/$n.out"))"
  ok
done
[ "$(cat "$TMP/res/version.rc")" = 0 ] && grep -q OpenSSH "$TMP/res/version.out" || fail 'ssh -V does not answer'
ok

# The keys and the agent that open other servers are gone; the key for GitHub stays.
for want in "key_server hidden" "key_hub shown" "agent hidden" "agent_name none"; do
  read -r n state <<<"$want"
  [ "$(cat "$TMP/res/$n")" = "$state" ] || fail "$n is $(cat "$TMP/res/$n"), not $state"
  ok
done
[ -s "$HOME_TEST/.ssh/id_server" ] && [ -S "$TMP/agent" ] || fail 'a key or the agent changed outside the lane'
ok

# Outside the lane nothing changed, and nothing is left behind.
[ "$(sha256sum "$(readlink -f "$(command -v ssh)")")" = "$before" ] || fail 'ssh outside the lane changed'
ok
if grep -qF "$SAYS" "$(readlink -f "$(command -v ssh)")"; then fail 'the limit is still over ssh outside the lane'; fi
ok
printf 'ok - %s checks passed\n' "$checks"
