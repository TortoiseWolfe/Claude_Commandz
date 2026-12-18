#!/usr/bin/env bash
# naked-instruction — catch "go do X" with no link to do it at, and a web address that is not a bold link.
#
# WHY THIS EXISTS. There is already a memory rule saying every manual step gets a deep
# clickable URL. On 2026-09-18 it was broken SIX times in one session -- Ads Manager,
# Cloudflare, Google Analytics, GitHub settings, OpenAI support -- each time drawing the
# same correction from the user, each time answered with an apology and a promise. A rule
# the model keeps agreeing with and keeps breaking is not a rule, it is a wish. This is the
# structural version.
#
# It reads the LAST assistant message at Stop and looks for an instruction to go somewhere
# -- a dashboard path, a Settings arrow, a "go to X" -- with no URL near it. If it finds
# one it says so, and the model gets a chance to add the link before the user has to ask.
# 18 Dec 2026 it also looks for a web address typed as plain text (Jonathan: every link he is
# handed must be clickable and bold, **[words](url)**); fenced blocks, indented lines and
# `inline code` are exempt. The logic is all in naked-instruction.py.
#
# Conventions inherited from greg-inbox.sh and roadmap-drift.sh, each learned the hard way:
#   - additionalContext MUST nest inside hookSpecificOutput, or it is silently dropped and
#     the hook becomes a no-op that looks like it works.
#   - NOT `set -e`: a hook that dies mid-way emits nothing, and silence reads as "clear".
#   - stop_hook_active guards the loop -- without it a Stop hook that nudges can re-fire
#     against its own correction forever.
#   - Reads stdin with a timeout; when stdin is a tty (the self-test) parsing fails and the
#     hook must degrade to silence rather than hang.
#
# Deliberately NOT a blocker. A false positive that stops the turn is worse than the bug it
# guards -- this only adds context.
#
# Kill switch: NAKED_INSTRUCTION=off
# Self-test:   bash ~/.claude/hooks/naked-instruction.sh self-test
# Python tests: python3 -m pytest global/.claude/hooks/tests/test_naked_instruction.py -q -p no:cacheprovider

MODE="${1:-stop}"
[ "${NAKED_INSTRUCTION:-on}" = "off" ] && exit 0

scan() {  # stdin: message text ; prints offending lines, or nothing
  # The scanner lives in its own file ON PURPOSE. Inlining it as `python3 - <<PY`
  # hands python the SCRIPT on stdin, so sys.stdin.read() then returns empty and the
  # hook silently matches nothing -- which is exactly how the first version passed its
  # "quiet" cases and missed every real one.
  python3 "$HOME/.claude/hooks/naked-instruction.py"
}

if [ "$MODE" = "self-test" ]; then
  fail=0
  check() {  # name, expect(fire|quiet), text
    got=$(printf '%s' "$3" | scan)
    if [ "$2" = "fire" ] && [ -z "$got" ]; then echo "  MISS  $1"; fail=1
    elif [ "$2" = "quiet" ] && [ -n "$got" ]; then echo "  FALSE $1 -> $got"; fail=1
    else echo "  ok    $1"; fi
  }
  # Real failures from 2026-09-18.
  check "ads-manager-no-link"  fire  "Ads Manager -> Ads tab -> hover the ad's Status. If it says Not serving, hover to view the reason."
  check "cloudflare-no-link"   fire  "Go to the Cloudflare dashboard and turn off the AI crawler block."
  check "ga-no-link"           fire  "Create a GA4 property in the Google Analytics console, then send me the id."
  check "settings-arrow"       fire  "Settings -> General -> API Keys, then click Create New Key."
  # Must stay quiet.
  check "reporting-not-order"  quiet "I verified in the Ads Manager dashboard that the account reads approved."
  check "plain-prose"          quiet "The campaign served 3,400 impressions in its first hour and then stopped."
  # 18 Dec 2026: a web address must be a bold markdown link.
  check "bare-url"             fire  "The page is at https://example.org/billing now."
  check "unbold-md-link"       fire  "Open [the billing page](https://example.org/billing) now."
  check "bold-md-link"         quiet "Open **[the billing page](https://example.org/billing)** and check the credit balance."
  check "url-in-code-block"    quiet "$(printf 'Run this:\n```\ncurl https://example.org/health\n```\nDone.')"
  [ "$fail" -eq 0 ] && echo "  ALL PASS" || echo "  FAILURES"
  exit "$fail"
fi

# ---------------------------------------------------------------- stop mode --
INPUT=$(timeout 2 cat 2>/dev/null)
ACTIVE=$(printf '%s' "$INPUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("stop_hook_active") is True)
except Exception: print(False)' 2>/dev/null)
[ "$ACTIVE" = "True" ] && exit 0

TRANSCRIPT=$(printf '%s' "$INPUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("transcript_path",""))
except Exception: print("")' 2>/dev/null)
[ -z "$TRANSCRIPT" ] || [ ! -f "$TRANSCRIPT" ] && exit 0

LAST=$(python3 - "$TRANSCRIPT" <<'PY' 2>/dev/null
import json, sys
last = ""
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    try: d = json.loads(line)
    except Exception: continue
    if d.get("type") != "assistant": continue
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list):
        t = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
        if t.strip(): last = t
print(last)
PY
)
[ -z "$LAST" ] && exit 0

HITS=$(printf '%s' "$LAST" | scan)
[ -z "$HITS" ] && exit 0

HITS="$HITS" python3 -c '
import json, os
print(json.dumps({"hookSpecificOutput": {
  "hookEventName": "Stop",
  "additionalContext":
    "naked-instruction: a line below either tells the user to go somewhere with no URL, or shows a web address "
    "that is not a bold clickable link. Both have been corrected repeatedly and there are standing memory rules. "
    "For a place to go, add a deep clickable link, or say plainly that you could not find one and why -- never a UI "
    "breadcrumb on its own. For every web address, write it as **[words that say what the page is](https://...)** "
    "(bold, words, address behind them); a line marked [not a bold link] is one to rewrite that way:\n  " + os.environ["HITS"].replace("\n", "\n  "),
}}))'
