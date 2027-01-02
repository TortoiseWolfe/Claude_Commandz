#!/usr/bin/env bash
# draft_link.sh <draftId>: build a Gmail draft link that opens in the right account, print it, and put it on Jonathan's clipboard.
#
# Use when: a lane or the hub hands Jonathan a Gmail draft to open (never build the compose link by hand: run draft_link.sh <draftId> and paste the link it prints).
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
#   Read-only against Gmail (draft-raw and whoami); it never creates, edits, sends or deletes a draft.
#   Exit codes: 0 = printed and copied; 1 = usage (not exactly one argument); 2 = draft cannot be read, has no messageId or is not labelled DRAFT;
#   3 = gmail_api.py whoami failed; when the copy fails the link is still printed and the exit code is clip_put.sh's own (1 no text, 2 clipboard did not
#   hold the text, 3 PowerShell unreachable), so a 3 from the copy step is told apart from the whoami 3 by the line on stderr.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# gmail_api.py is run with python3: the live copy is not marked executable (17 Dec 2026: a direct call died with "Permission denied" and the script reported "cannot read draft").
GMAIL_RUN=(python3 "$SCRIPT_DIR/gmail_api.py")
CLIP_PUT="$SCRIPT_DIR/clip_put.sh"

# Refuse to run from a lane: only the hub puts things on the clipboard.
# A lane is any run with AFA_LANE=1, from a lane state dir, or from a lane worktree (name contains -lane- / ends -lane).
if [ "${AFA_LANE:-}" = "1" ]; then
    echo "draft_link.sh: only the hub puts things on the clipboard; run this from the hub, not a lane" >&2
    exit 4
fi
case "$PWD" in
    "$HOME/.claude/state/lanes"|"$HOME/.claude/state/lanes/"*)
        echo "draft_link.sh: only the hub puts things on the clipboard; run this from the hub, not a lane" >&2
        exit 4
        ;;
    */.worktrees/*-lane-*|*/.worktrees/*-lane)
        echo "draft_link.sh: only the hub puts things on the clipboard; run this from the hub, not a lane" >&2
        exit 4
        ;;
esac

if [ "$#" -ne 1 ]; then
    echo "usage: draft_link.sh <draftId>" >&2
    exit 1
fi

DRAFT_ID="$1"

# Read the draft; gmail_api.py draft-raw prints "messageId: ..." and "labels: ..."
set +e
RAW_OUT="$("${GMAIL_RUN[@]}" draft-raw "$DRAFT_ID" 2>&1)"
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
ACCOUNT="$("${GMAIL_RUN[@]}" whoami 2>&1 | head -1)"
RC=$?
set -e
if [ $RC -ne 0 ] || [ -z "$ACCOUNT" ] || [ "${ACCOUNT#*@}" = "$ACCOUNT" ]; then
    echo "draft_link.sh: cannot determine Gmail account" >&2
    exit 3
fi

# Build the link with ?authuser= so it opens in the correct account
LINK="https://mail.google.com/mail/?authuser=$ACCOUNT#drafts?compose=$MESSAGE_ID"

# Print the link to stdout
printf '%s\n' "$LINK"

# Put it on the clipboard (clip_put.sh prints CLIPBOARD OK ... on success, or an error line on stderr)
"$CLIP_PUT" "$LINK" >&2
