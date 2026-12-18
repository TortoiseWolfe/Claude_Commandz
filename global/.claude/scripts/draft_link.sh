#!/usr/bin/env bash
# draft_link.sh <draftId> — build a Gmail draft link that opens in the right account and lands on the clipboard.
#
# Why: Jonathan, 17 Dec 2026, about a Gmail draft the hub handed him:
# "the bigger point is you never put it on my clipboard and when I went to my drafts it wasn't there".
# The hub built the link by hand as https://mail.google.com/mail/u/0/#drafts?compose=<messageId>.
# Two causes: (1) u/0 is whichever Google account his browser signed in first, so the link can open
# another account's drafts; (2) the link never went on his clipboard (rule: any URL he needs goes on
# his clipboard every time with clip_put.sh, read back). Also a lane that restages a draft changes its
# messageId, so a link copied from a hand-off goes stale.
#
# Usage: draft_link.sh <draftId>
#   Reads the draft live with gmail_api.py draft-raw <id> (prints "messageId: ...", "labels: ...").
#   Refuses (exit 2, one line on stderr) when it cannot read it or the message is not labelled DRAFT.
#   Reads the account live with gmail_api.py whoami (first line).
#   Prints https://mail.google.com/mail/?authuser=<account>#drafts?compose=<messageId> on stdout,
#   then runs clip_put.sh with that link (its CLIPBOARD OK or failure line goes to stderr; a failed
#   copy still prints the link and exits with clip_put's code).
#   Exit codes: 0 = printed and copied, 1 = usage / no argument, 2 = draft not found or not a DRAFT,
#   3 = gmail_api.py whoami failed, N = clip_put.sh exit code (N >= 3) when copy fails.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
GMAIL_API="$SCRIPT_DIR/gmail_api.py"
CLIP_PUT="$SCRIPT_DIR/clip_put.sh"

if [ "$#" -ne 1 ]; then
    echo "usage: draft_link.sh <draftId>" >&2
    exit 1
fi

DRAFT_ID="$1"

# Read the draft; gmail_api.py draft-raw prints "messageId: ..." and "labels: ..."
set +e
RAW_OUT="$("$GMAIL_API" draft-raw "$DRAFT_ID" 2>&1)"
RC=$?
set -e
if [ $RC -ne 0 ]; then
    echo "draft_link.sh: cannot read draft $DRAFT_ID" >&2
    exit 2
fi

# Extract messageId
set +e
MESSAGE_ID="$(printf '%s\n' "$RAW_OUT" | grep -E '^messageId: ' | head -1 | sed 's/^messageId: //')"
set -e
if [ -z "$MESSAGE_ID" ]; then
    echo "draft_link.sh: draft $DRAFT_ID has no messageId" >&2
    exit 2
fi

# Check labels for DRAFT
LABELS_LINE="$(printf '%s\n' "$RAW_OUT" | grep -E '^labels: ' | head -1)"
if ! printf '%s\n' "$LABELS_LINE" | grep -q '\bDRAFT\b'; then
    echo "draft_link.sh: draft $DRAFT_ID is not labelled DRAFT (labels: ${LABELS_LINE#labels: })" >&2
    exit 2
fi

# Read the account
set +e
ACCOUNT="$("$GMAIL_API" whoami 2>&1 | head -1)"
RC=$?
set -e
if [ $RC -ne 0 ] || [ -z "$ACCOUNT" ]; then
    echo "draft_link.sh: cannot determine Gmail account" >&2
    exit 3
fi

# Build the link with ?authuser= so it opens in the correct account
LINK="https://mail.google.com/mail/?authuser=$ACCOUNT#drafts?compose=$MESSAGE_ID"

# Print the link to stdout
printf '%s\n' "$LINK"

# Put it on the clipboard (clip_put.sh prints CLIPBOARD OK ... on success, or an error line on stderr)
"$CLIP_PUT" "$LINK" >&2
