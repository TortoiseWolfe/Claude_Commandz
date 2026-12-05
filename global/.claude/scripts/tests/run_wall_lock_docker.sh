#!/usr/bin/env bash
# Proves the OS lock for the no-AI wall in a throwaway container: root installs it for a made-up user, then the kernel's refusals, the managed hook, the corpus
# replay and the undo are checked as that user. Docker only; nothing touches the host's ~/.claude, /usr/local or /etc.
# Usage: bash run_wall_lock_docker.sh      (from a checkout; the checkout is mounted read-only)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
NAME="wall-lock-proof-$$"
timeout 600 docker run --rm --name "$NAME" -v "$REPO":/w:ro -w /w python:3.12 bash /w/global/.claude/scripts/tests/wall_lock_docker_inner.sh
