#!/usr/bin/env bash
# Tests agent_browser.sh's docker route (issue 27): a headless lane reaches the fleet browser profile through a pinned Playwright container, through
# docker-heavy.sh --light, with the profile mounted and no copy, the lock's own host name, the caller's own user, and nothing run when --print is given.
# Nothing here starts Docker or Chromium: the route is read from --print, and a stub docker-heavy.sh beside a copy of the script records a real run.
# Usage: test_agent_browser_docker.sh [path/to/agent_browser.sh]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="${1:-$(cd "$(dirname "$0")/.." && pwd -P)/agent_browser.sh}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ab-docker.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"
mkdir -p "$HOME" "$TMP/work"
echo "console.log('x')" >"$TMP/work/check.js"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

# 1. --print shows the whole route and runs nothing.
mkdir -p "$HOME/.config/afa/browser"
ln -s "fixture-host-4242" "$HOME/.config/afa/browser/SingletonLock"
out="$(bash "$SCRIPT" docker --print "$TMP/work" check.js one two)"
case "$out" in *"docker-heavy.sh --light --tag agent-browser -- docker run --rm"*) ok ;; *) fail "not run through docker-heavy.sh --light: $out" ;; esac
case "$out" in *"mcr.microsoft.com/playwright:v1.57.0-noble"*) ok ;; *) fail "image is not the pinned one: $out" ;; esac
case "$out" in *"--hostname fixture-host "*) ok ;; *) fail "host name is not the lock's own: $out" ;; esac
case "$out" in *"--user $(id -u):$(id -g)"*) ok ;; *) fail "not the caller's own user: $out" ;; esac
case "$out" in *"-v $HOME/.config/afa/browser:/profile "*) ok ;; *) fail "profile not mounted at /profile: $out" ;; esac
case "$out" in *"-v $(cd "$TMP/work" && pwd -P):/work:ro "*) ok ;; *) fail "script folder not mounted read-only: $out" ;; esac
case "$out" in *"-e AB_CHROME=/ms-playwright/chromium-1200/chrome-linux64/chrome"*) ok ;; *) fail "no AB_CHROME: $out" ;; esac
case "$out" in *"node check.js one two") ok ;; *) fail "script and arguments not passed through: $out" ;; esac
case "$out" in *"-p "*|*"--publish"*|*"--privileged"*) fail "published a port or ran privileged: $out" ;; *) ok ;; esac

# 2. With no lock the host's own name is used.
rm "$HOME/.config/afa/browser/SingletonLock"
out="$(bash "$SCRIPT" docker --print "$TMP/work" check.js)"
case "$out" in *"--hostname $(hostname) "*) ok ;; *) fail "no-lock host name wrong: $out" ;; esac

# 3. A real run goes through docker-heavy.sh (a stub beside a copy of the script records the call).
cp "$SCRIPT" "$TMP/agent_browser.sh"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >"%s/ran.txt"\n' "$TMP" >"$TMP/docker-heavy.sh"
chmod +x "$TMP/docker-heavy.sh"
bash "$TMP/agent_browser.sh" docker "$TMP/work" check.js a
grep -q -- "--light --tag agent-browser -- docker run --rm" "$TMP/ran.txt" || fail "the run did not reach docker-heavy.sh"
ok

# 4. Bad input is refused with a usage line and nothing is run.
rm -f "$TMP/ran.txt"
if bash "$TMP/agent_browser.sh" docker 2>/dev/null; then fail "no arguments passed"; fi
if bash "$TMP/agent_browser.sh" docker "$TMP/work" missing.js 2>/dev/null; then fail "a missing script passed"; fi
if bash "$TMP/agent_browser.sh" docker "$TMP/nowhere" check.js 2>/dev/null; then fail "a missing folder passed"; fi
[ ! -e "$TMP/ran.txt" ] || fail "bad input still ran a job"
ok

printf 'ok: %d checks\n' "$checks"
