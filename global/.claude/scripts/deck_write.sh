#!/bin/bash
# deck_write.sh: the template for the co-op Deck write wrapper that each lane folder keeps a copy of (the hub runs it; lanes never do).
# Use when: the hub writes, queues or drains a co-op Deck card change from a lane folder (a lane copies this file there).
# usage: bash deck_write.sh BOARD <action args as for deck_write.py: create --stack "Title" --title T --description D | comment --card N --text T>
#        bash deck_write.sh queue BOARD <action args>      store one write; the drain posts it 9 AM to 9 PM Eastern, exit 3 "NOT POSTED YET"
#        bash deck_write.sh reorder snapshot|sort-by-id|restore --board B ...    card order inside each column (hub only); see deck_write.py reorder
#        bash deck_write.sh queue-status | drain [--dry-run] [--verbose] | log | bump BOARD:CARD ...    queue tools, no board or env of their own
# `reorder` is a subcommand too: its verb comes first, then --env and --prefix, then the caller's options (--board B, --dry-run, --out, --from);
# it gets a longer timeout because a real run pauses between requests.
# Why the first word is looked at: deck_write.py takes its subcommands (queue, queue-status, drain, log, bump) only as its FIRST argument and
# `queue` wants --env and --prefix AFTER it. Putting --env first made `queue` read as a board, so it never queued and every write posted at once,
# at any hour (hub item, 15 Dec 2026). Credentials stay in the repo .env, named here and never printed.
# Overrides, for tests only: DECK_WRITE_PY (the script to run), DECK_ENV_FILE, DECK_REPO.
REPO="${DECK_REPO:-/home/TurtleWolfe/repos/Chattanooga-Digital}"
ENVF="${DECK_ENV_FILE:-$REPO/.env}"
PY="${DECK_WRITE_PY:-/home/TurtleWolfe/.claude/scripts/deck_write.py}"
PREFIX="NEXTCLOUD_PROD"
cd "$REPO" || exit 1
case "$1" in
  queue)
    shift; B="$1"; shift
    exec timeout 60 python3 "$PY" queue --env "$ENVF" --prefix "$PREFIX" "$B" "$@" ;;
  reorder)
    shift; V="$1"; shift
    exec timeout 900 python3 "$PY" reorder "$V" --env "$ENVF" --prefix "$PREFIX" "$@" ;;
  queue-status|drain|log|bump)
    exec timeout 60 python3 "$PY" "$@" ;;
  *)
    B="$1"; shift
    exec timeout 60 python3 "$PY" --env "$ENVF" --prefix "$PREFIX" --board "$B" "$@" ;;
esac
