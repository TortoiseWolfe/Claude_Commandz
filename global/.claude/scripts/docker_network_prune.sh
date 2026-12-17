#!/usr/bin/env bash
# Daily docker network prune on NX-01: removes networks older than 24h so a future leak cannot fill
# the address pools again. Runs at most once per 24h via a stamp file; logs counts before/after.
# Logs a plain warning when more than 30 networks remain after the prune.
set -euo pipefail

machine=$(cat "$HOME/.config/afa/machine" 2>/dev/null || echo unknown)
if [ "$machine" != NX-01 ]; then
  exit 0
fi

state="$HOME/.claude/state"
mkdir -p "$state"
stamp="$state/docker-network-prune.stamp"

# At most once in 24 hours
if [ -s "$stamp" ] && [ -n "$(find "$stamp" -mmin -1440 2>/dev/null)" ]; then
  exit 0
fi

log() { echo "$(date -u +%FT%TZ) $*" >> "$state/docker-network-prune.log"; }

before=$(docker network ls -q 2>/dev/null | wc -l || echo 0)
docker network prune -f --filter until=24h >/dev/null 2>&1 || true
after=$(docker network ls -q 2>/dev/null | wc -l || echo 0)

log "docker network prune: before=$before after=$after"

if [ "$after" -gt 30 ]; then
  log "WARNING: $after networks remain after prune (threshold 30)"
fi

# Update stamp on success
date +%s > "$stamp"
