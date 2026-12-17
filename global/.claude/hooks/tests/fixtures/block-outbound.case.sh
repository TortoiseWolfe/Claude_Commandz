#!/usr/bin/env bash
# CI stand-in for the tower's private ~/.claude/hooks/block-outbound.sh. Here, copied from the live hook: the part that hands Gmail draft
# tools to draft-recipient-guard.py and refuses the send tools, and the command rules after it (mail transfer agents, mail APIs, and the
# read-only-search.py pass for lines that only grep, rg, head, tail or wc). The live hook's long header comment is not.
# install_scripts.py compares the case block below with the live hook's and refuses to install if they differ (tested in test_install_scripts.py).
# test_draft_recipient_guard.py::LiveHook runs whatever is installed at $HOME/.claude/hooks/block-outbound.sh; the CI job installs this file there.
set -uo pipefail

payload="$(timeout 2 cat 2>/dev/null || true)"
[ -n "$payload" ] || exit 0        # cannot parse -> defer to the deny rules

tool="$(printf '%s' "$payload" | timeout 2 python3 -c '
import json,sys
try: print(json.load(sys.stdin).get("tool_name",""))
except Exception: print("")
' 2>/dev/null || true)"

block() {
  echo "BLOCKED: $1" >&2
  exit 2
}

case "$tool" in
  mcp__claude_ai_Gmail__create_draft|mcp__claude_ai_Gmail__update_draft)
    # Fail closed: a missing or crashing guard denies, unlike the send block above.
    guard="$HOME/.claude/hooks/draft-recipient-guard.py"
    if [ ! -f "$guard" ]; then
      echo "BLOCKED: $tool — $guard is missing; drafts to anyone but Jonathan go through gmail_api.py draft-create" >&2
      exit 2
    fi
    printf '%s' "$payload" | timeout 4 python3 "$guard"
    rc=$?
    [ "$rc" -eq 0 ] || exit 2
    ;;
  mcp__claude_ai_Gmail__send_message|mcp__claude_ai_Gmail__reply|mcp__claude_ai_Gmail__forward)
    block "$tool — outbound email" ;;
esac

# The command rules, copied from the live hook (16 Dec 2026, Jonathan: skip the mail-word check for read-only lines). Not compared by
# install_scripts.py (it compares only the case block above); test_block_outbound_commands.py runs this file both ways.
cmd="$(printf '%s' "$payload" | timeout 2 python3 -c '
import json,sys
try: print((json.load(sys.stdin).get("tool_input") or {}).get("command",""))
except Exception: print("")
' 2>/dev/null || true)"

if [ -n "$cmd" ]; then
  # A line that only searches or counts (grep, egrep, fgrep, rg, head, tail, wc, joined by pipes) sends nothing, so naming a mail
  # program in its pattern is fine. read-only-search.py fails closed: if it is missing or unsure, the word checks below run as before.
  ro="$HOME/.claude/hooks/read-only-search.py"
  if [ -f "$ro" ] && printf '%s' "$cmd" | timeout 2 python3 "$ro" 2>/dev/null; then
    exit 0
  fi
  # Anything that hands a message to an MTA.
  printf '%s' "$cmd" | grep -qE '\b(sendmail|msmtp|swaks|mailx|mutt|s-nail)\b' \
    && block "a mail transfer agent"
  # Direct API sends that would bypass the MCP tools entirely.
  printf '%s' "$cmd" | grep -qE 'gmail\.googleapis\.com|api\.resend\.com|api\.mailgun|api\.sendgrid' \
    && block "a direct mail-API call"
fi
exit 0
