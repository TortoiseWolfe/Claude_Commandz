#!/usr/bin/env bash
# Proves install_agent_account.py in a throwaway container: root creates the lane account for a made-up owner "owner", then the real kernel's answers are
# checked as the agent (cannot read the owner's keys, cannot write scripts or hooks, cannot touch the owner repos, can work in its own repos folder and lanes), the second run, the undo and a reinstall.
# Docker only; nothing touches the host's accounts, /etc or ~/.claude. Rootless Docker is not part of this proof (--no-docker): it needs systemd.
# Usage: bash run_agent_account_docker.sh      (from a checkout; the checkout is mounted read-only)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
NAME="agent-account-proof-$$"
timeout 600 docker run --rm --name "$NAME" -v "$REPO":/w:ro -w /w python:3.13 bash /w/global/.claude/scripts/tests/agent_account_docker_inner.sh
