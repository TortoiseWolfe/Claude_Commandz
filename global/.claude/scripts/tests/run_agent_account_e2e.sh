#!/usr/bin/env bash
# The gate for install_agent_account.py and install_agent_account.sh: runs the REAL install, end to end, on a disposable Debian 12 machine with systemd as
# process 1, podman, uidmap, slirp4netns, fuse-overlayfs and dbus-user-session (what the tower has), and does not pass until
#   1. `sudo bash install_agent_account.sh` as an ordinary login ends `AGENT ACCOUNT OK n/n proved`,
#   2. the backup's undo.sh puts the box back exactly as it was (accounts, subuid, wsl.conf, tmpfiles.d, the owner's tree and ACLs),
#   3. the install runs again from there and ends the same way, and a third run says nothing is left to do,
#   4. the check-only run (no sudo) finishes with a verdict in under 30 seconds and changes nothing,
#   5. after the whole container is restarted (the nearest thing to a WSL start: /run, /tmp and /mnt/wsl come back empty), the door guard closes Docker Desktop's
#      own view of the Windows drive again with no installer run (after_restart.sh; ends `agent account e2e (after a WSL start): N passed, 0 failed`).
# Run it before any change to the installer reaches a person: unit tests with a fake runner did not catch what only a real machine shows.
#
# Usage:  bash run_agent_account_e2e.sh [--rebuild]       (from a checkout; the checkout is mounted read-only; needs Docker and about 10 minutes the first time)
# Prints the inner script's PASS/FAIL lines and ends `agent account e2e: N passed, 0 failed` (exit 0) or a FAIL list (exit 1).
# CI: a hosted runner cannot give a container systemd as process 1 and the kernel features rootless podman needs, so this is the required LOCAL gate. Say so
# in the pull request and paste the last 25 lines of its output there.
# Everything runs in one container and one image (afa-agent-bed); nothing touches the host's accounts, /etc, the home folder or ~/.claude.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
IMAGE=afa-agent-bed:1
NAME="agent-account-e2e-$$"
HEAVY="${AFA_DOCKER_HEAVY:-$HOME/.claude/scripts/docker-heavy.sh}"
heavy() { if [ -x "$HEAVY" ]; then "$HEAVY" "$@"; else shift; "$@"; fi; }   # docker-heavy.sh: <options> -- <docker command>
if [ "${1:-}" = --rebuild ] || ! timeout 30 docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "building $IMAGE (once; the Debian packages are downloaded)"
  heavy --light --timeout 2700 --tag "$NAME-build" -- docker build -t "$IMAGE" "$HERE/agent_account_e2e" || { echo "agent account e2e: the image did not build"; exit 1; }
fi
# the real Claude Code build of whoever runs this, when there is one, so the claude-login proof runs the real program up to the browser sign-in
CLAUDE_MOUNT=()
CLAUDE_REAL="$(readlink -f "$(command -v claude 2>/dev/null)" 2>/dev/null || true)"
[ -n "$CLAUDE_REAL" ] && [ -f "$CLAUDE_REAL" ] && [ "${AFA_BED_NO_REAL_CLAUDE:-0}" != 1 ] && CLAUDE_MOUNT=(-v "$CLAUDE_REAL":/opt/claude-real:ro)
cleanup() { timeout 60 docker rm -f "$NAME" >/dev/null 2>&1; }
trap cleanup EXIT
# systemd as process 1 needs the container's own control-group folder and the right to mount; the capabilities below are the narrowest that boot it and let rootless
# podman make its user namespace
timeout 120 docker run -d --cpus 4 --memory 6g --name "$NAME" --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
  --cap-add SYS_ADMIN --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
  --tmpfs /mnt/wsl:mode=1777 "${CLAUDE_MOUNT[@]}" -v "$REPO":/w:ro "$IMAGE" >/dev/null || { echo "agent account e2e: the bed did not start"; exit 1; }
timeout 1500 docker exec "$NAME" bash /w/global/.claude/scripts/tests/agent_account_e2e/inner.sh; rc1=$?
# the WSL-start phase: restart the whole container (/run, /tmp and /mnt/wsl come back empty, systemd boots again) and prove, with no installer run, that the
# door guard closes Docker Desktop's folder again
timeout 120 docker restart "$NAME" >/dev/null || { echo "agent account e2e: the bed did not restart"; exit 1; }
timeout 300 docker exec "$NAME" bash /w/global/.claude/scripts/tests/agent_account_e2e/after_restart.sh; rc2=$?
[ "$rc1" = 0 ] && [ "$rc2" = 0 ]
