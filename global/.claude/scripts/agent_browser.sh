#!/usr/bin/env bash
# Fleet browser helper: one Chromium profile that a human signs in to once and headless
# lanes then reuse through Playwright.
#
#   agent_browser.sh login <url>...   visible Chromium on the fleet profile, for a human to sign in
#   agent_browser.sh path             two lines: the chromium executable, then the profile dir
#                                     (for Playwright's launchPersistentContext)
#   agent_browser.sh busy             exit 0 if a Chromium already holds the profile, else 1
#   agent_browser.sh docker [--print] DIR SCRIPT.js [args...]
#                                     the Docker-first route for a headless lane: runs DIR/SCRIPT.js with node inside the pinned Playwright
#                                     image, through docker-heavy.sh --light. DIR (read-only at /work) holds the script and its node_modules
#                                     (playwright-core@1.57.0, installed beforehand inside a throwaway container, never on the host). The
#                                     script gets AB_PROFILE=/profile and AB_CHROME=<the image's Chromium> and opens them with
#                                     launchPersistentContext(AB_PROFILE, {executablePath: AB_CHROME, headless: true, args: ['--no-first-run','--no-sandbox']}).
#                                     --print shows the command and runs nothing. No port is published, the profile is never copied, and the
#                                     files stay owned by you. The image's Chromium (143, build 1200) is the one that wrote the profile, so
#                                     the profile is not migrated; the host's own Chromium may be older and refuse it.
#
# Profile: ~/.config/afa/browser (mode 700, created if missing).
# Chromium: the newest ~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome, launched plain
# (no automation flags) with --no-first-run.
#
# Rules:
#   - Lanes drive the profile headless only after the login window is closed.
#   - Never print cookies or tokens.
#   - Never copy content off a site unless asked.
set -euo pipefail
PROFILE="$HOME/.config/afa/browser"
# Tower (NCC-74656): Chromium libraries unpacked from Debian packages into the home folder (no root there)
CL="$HOME/band-wagon-tower/chromium-libs/root"
if [ -d "$CL" ]; then export LD_LIBRARY_PATH="$CL/usr/lib/x86_64-linux-gnu:$CL/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; fi

chrome() {
  local c
  c="$(ls -d "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux64/chrome 2>/dev/null | sort -V | tail -1 || true)"
  [ -n "$c" ] && [ -x "$c" ] || { echo "no Playwright chromium under ~/.cache/ms-playwright" >&2; exit 1; }
  echo "$c"
}

profile() {
  mkdir -p "$PROFILE"
  chmod 700 "$HOME/.config/afa/browser"
}

# Chromium keeps SingletonLock (a symlink to host-pid) in the profile while it runs.
busy() {
  local lock="$PROFILE/SingletonLock" target pid
  [ -L "$lock" ] || return 1
  target="$(readlink "$lock")"; pid="${target##*-}"
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

# The pinned image, its Chromium, and the host name the profile's SingletonLock was written under (a container with another host name
# refuses a stale lock: "in use by another Chromium process on another computer"). --hostname with the lock's own name needs no file deleted.
AB_IMAGE="${AB_IMAGE:-mcr.microsoft.com/playwright:v1.57.0-noble}"
AB_CONTAINER_CHROME="/ms-playwright/chromium-1200/chrome-linux64/chrome"

lock_host() {
  local lock="$PROFILE/SingletonLock" target
  if [ -L "$lock" ]; then
    target="$(readlink "$lock")"; echo "${target%-*}"
  else
    hostname
  fi
}

docker_route() {
  local print=0 dir script
  if [ "${1:-}" = "--print" ]; then print=1; shift; fi
  [ $# -ge 2 ] || { echo "usage: agent_browser.sh docker [--print] DIR SCRIPT.js [args...]" >&2; exit 1; }
  dir="$1"; script="$2"; shift 2
  [ -d "$dir" ] || { echo "no such folder: $dir" >&2; exit 1; }
  dir="$(cd "$dir" && pwd -P)"
  [ -f "$dir/$script" ] || { echo "no such script: $dir/$script" >&2; exit 1; }
  profile
  local cmd=("$(dirname "$0")/docker-heavy.sh" --light --tag agent-browser -- docker run --rm
    --hostname "$(lock_host)" --user "$(id -u):$(id -g)" -e HOME=/tmp -e AB_PROFILE=/profile -e "AB_CHROME=$AB_CONTAINER_CHROME"
    --ipc=host -v "$PROFILE:/profile" -v "$dir:/work:ro" -w /work "$AB_IMAGE" node "$script" "$@")
  if [ "$print" = 1 ]; then printf '%s\n' "${cmd[*]}"; exit 0; fi
  exec "${cmd[@]}"
}

case "${1:-}" in
  docker)
    shift
    docker_route "$@"
    ;;
  login)
    shift
    [ $# -ge 1 ] || { echo "usage: agent_browser.sh login <url>..." >&2; exit 1; }
    bin="$(chrome)"; profile
    if busy; then echo "a Chromium already holds $PROFILE; close it first" >&2; exit 1; fi
    exec "$bin" --user-data-dir="$PROFILE" --no-first-run "$@"
    ;;
  path)
    chrome; echo "$PROFILE"
    ;;
  busy)
    busy
    ;;
  *)
    echo "usage: agent_browser.sh login <url>... | path | busy | docker [--print] DIR SCRIPT.js [args...]" >&2; exit 1
    ;;
esac
