#!/bin/bash
# Run the afa-mods plugin tests in a container instead of on the host (Docker first).
#
# The tests need the `claude-code/testing` module, which only exists inside the Claude Code program,
# so the container borrows the host's `claude` program (mounted read-only) and runs `claude plugin test`
# on a copy of this folder. No sign-in is used or needed: the container gets a throwaway HOME.
#
# Usage:  mods/afa-mods/scripts/test-in-docker.sh [container-name]
# Prints the test output; the last lines are the pass and fail counts. Exit code is the test run's.
# The first run pulls the ubuntu:24.04 image if it is not there already.
set -euo pipefail
NAME="${1:-afa-mods-plugin-test}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLAUDE_BIN="$(readlink -f "$(command -v claude)")"
[ -x "$CLAUDE_BIN" ] || { echo "test-in-docker.sh: no claude program found on this machine" >&2; exit 2; }
RUN=(docker run --rm --name "$NAME"
  --cpus 2 --memory 2g
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined
  -v "$CLAUDE_BIN":/usr/local/bin/claude:ro -v "$HERE":/src/afa-mods:ro -w /src
  ubuntu:24.04 bash -c 'export HOME="$(mktemp -d)"; cp -r /src/afa-mods /tmp/afa-mods; claude plugin test /tmp/afa-mods 2>&1')
if [ -x "$HOME/.claude/scripts/docker-heavy.sh" ]; then
  exec timeout 900 "$HOME/.claude/scripts/docker-heavy.sh" --light -- "${RUN[@]}"
fi
exec timeout 900 "${RUN[@]}"
