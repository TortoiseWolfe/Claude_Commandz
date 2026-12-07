#!/usr/bin/env bash
# Proves the OS lock for the no-AI wall in a throwaway container: root installs it for a made-up user, then the kernel's refusals, the managed hook, the
# sandbox (layer 1: Claude Code's own sandbox runtime, bubblewrap underneath, run with the managed file's sandbox block), the corpus replay and the undo are
# checked as that user. Docker only; nothing touches the host's ~/.claude, /usr/local or /etc.
# The image is node:22 (Debian, with python3) because the sandbox runtime is an npm package; bubblewrap needs the two security options to make its namespaces.
# Usage: bash run_wall_lock_docker.sh      (from a checkout; the checkout is mounted read-only)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
NAME="wall-lock-proof-$$"
timeout 900 docker run --rm --name "$NAME" --security-opt seccomp=unconfined --security-opt apparmor=unconfined -v "$REPO":/w:ro -w /w node:22 \
  bash /w/global/.claude/scripts/tests/wall_lock_docker_inner.sh
