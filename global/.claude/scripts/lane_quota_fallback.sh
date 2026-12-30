#!/usr/bin/env bash
# lane_quota_fallback.sh <lane name> <hand-off folder> <exit code>
#
# Use when: lane.sh --engine opencode ran out of free quota on every provider (opencode_lane.sh printed "opencode: free quota exhausted on every
# provider (...)" and exited 75) and the lane should go on, on Claude Sonnet, instead of dying (20 Dec 2026: the hub-jobs lane died mid-item at
# 8 AM when Gemini's 20 requests a day and OpenRouter's free models both ran out).
#
# lane.sh calls this after the engine's command ends, outside the secret-hiding wrapper. It acts only when ALL of these hold:
#   - the exit code is 75, and out.log in the hand-off folder holds the "free quota exhausted on every provider" line, or (issue 542, 21 Dec 2026)
#     the "no free model started" line opencode_lane.sh prints when every model died at its start (a model the vendor no longer serves); that
#     case has its own words in line 1 ("opencode could not start a free model"), because it is not a quota problem;
#   - LANE_QUOTA_FALLBACK is not "off" (the off switch);
# and then:
#   1. a dry run of `lane.sh --next-engine <name>` must succeed (it picks the next engine in agy, codex, copilot, opencode, claude order; after
#      OpenCode that is Claude Sonnet, unless Claude is blocked). When it does not, line 1 of report.md says so (FAILED, naming why) and nothing starts.
#   2. line 1 of report.md is replaced, but only when it is the FAILED line opencode_lane.sh wrote ("FAILED | opencode exit ..."). A report the lane
#      wrote itself is never touched. The new line 1 is "WORKING | engine switch: opencode is out of free quota on every provider (<models>); this
#      lane continues on Claude Sonnet".
#   3. the same sentence goes to out.log and to the window.
#   4. `lane.sh --next-engine <name>` is started detached, after a short sleep (LANE_QUOTA_FALLBACK_DELAY, default 5 seconds), because the restart
#      closes the window this script runs in. If that start fails, the detached step puts a FAILED line back as line 1.
# Prints nothing and exits 0 when it does not act. Nothing here reads a secret; the models named come from the engine's own out.log line.
# Test overrides: LANE_QUOTA_FALLBACK_LANE_SH (the lane.sh to call), LANE_QUOTA_FALLBACK_DELAY.
set -uo pipefail

if [ "${1:-}" = --start ]; then
  # internal: the detached step. <lane name> <hand> <models text> [quota|nostart]
  name="$2"; hand="$3"; models="$4"; kind="${5:-quota}"
  sleep "${LANE_QUOTA_FALLBACK_DELAY:-5}"
  lane_sh="${LANE_QUOTA_FALLBACK_LANE_SH:-$(cd "$(dirname "$0")" && pwd -P)/lane.sh}"
  if ! bash "$lane_sh" --next-engine "$name" >>"$hand/quota-fallback.log" 2>&1; then
    why="$(tail -n 1 "$hand/quota-fallback.log" 2>/dev/null | cut -c1-160)"
    if [ "$kind" = nostart ]; then failed_what="no free model started"; else failed_what="free quota exhausted on every provider"; fi
    bash "$0" --put-failed "$hand" "$failed_what ($models); the fall-back to Claude did not start: ${why:-no reason printed}"
  fi
  exit 0
fi

# put line 1 back as FAILED, only over our own WORKING line
if [ "${1:-}" = --put-failed ]; then
  hand="$2"; text="$3"; f="$hand/report.md"
  first="$(head -n 1 "$f" 2>/dev/null)"
  case "$first" in "WORKING | engine switch: opencode is out of free quota"*|"WORKING | engine switch: opencode could not start a free model"*) ;; *) exit 0 ;; esac
  tmp="$(mktemp "$hand/.report.XXXXXX")" || exit 0
  { printf 'FAILED | opencode exit 75 | %s\n' "$text"; tail -n +2 "$f"; } >"$tmp" && mv -f -- "$tmp" "$f" || rm -f -- "$tmp"
  exit 0
fi

[ $# -eq 3 ] || { echo "usage: lane_quota_fallback.sh <lane name> <hand-off folder> <exit code>" >&2; exit 0; }
name="$1"; hand="$2"; rc="$3"
[ "$rc" = 75 ] || exit 0
[ "${LANE_QUOTA_FALLBACK:-on}" != off ] || exit 0
out="$hand/out.log"
line="$(grep -a -m 1 -E '^opencode: (free quota exhausted on every provider|no free model started)' "$out" 2>/dev/null)" || exit 0
[ -n "$line" ] || exit 0
# Issue 542: "no free model started" is every model dying at its start (not a quota line); it has its own words so nobody is told it was quota.
case "$line" in
  "opencode: no free model started"*) kind=nostart; what_short="could not start a free model"; what_failed="no free model started" ;;
  *) kind=quota; what_short="is out of free quota on every provider"; what_failed="free quota exhausted on every provider" ;;
esac

models="$(printf '%s' "$line" | sed -n 's/^[^(]*(\(.*\))[^)]*$/\1/p' | tr -c 'A-Za-z0-9/._:@ \n-' '?' | cut -c1-200)"
models="${models:-every free model}"
lane_sh="${LANE_QUOTA_FALLBACK_LANE_SH:-$(cd "$(dirname "$0")" && pwd -P)/lane.sh}"
report="$hand/report.md"
first="$(head -n 1 "$report" 2>/dev/null)"
own_failed=0
case "$first" in "FAILED | opencode exit"*) own_failed=1 ;; esac

# 1. can a next engine start at all?
if ! pre="$(bash "$lane_sh" --dry-run --next-engine "$name" 2>&1)"; then
  why="$(printf '%s\n' "$pre" | tail -n 1 | cut -c1-160)"
  msg="engine switch: opencode $what_short ($models), and the fall-back to Claude cannot start: ${why:-no reason printed}"
  printf '%s\n' "$msg" >>"$out" 2>/dev/null; printf '%s\n' "$msg"
  if [ "$own_failed" = 1 ]; then
    tmp="$(mktemp "$hand/.report.XXXXXX")" && { printf 'FAILED | opencode exit 75 | %s (%s); the fall-back to Claude cannot start: %s\n' "$what_failed" "$models" "${why:-no reason printed}"; tail -n +2 "$report"; } >"$tmp" && mv -f -- "$tmp" "$report" || rm -f -- "${tmp:-}"
  fi
  exit 0
fi

# 2. line 1, only over the FAILED line opencode_lane.sh wrote
msg="engine switch: opencode $what_short ($models); this lane continues on Claude Sonnet"
if [ "$own_failed" = 1 ]; then
  tmp="$(mktemp "$hand/.report.XXXXXX")" && { printf 'WORKING | %s\n' "$msg"; tail -n +2 "$report"; } >"$tmp" && mv -f -- "$tmp" "$report" || rm -f -- "${tmp:-}"
fi

# 3. out.log and the window
printf '%s\n' "$msg" >>"$out" 2>/dev/null
printf '%s\n' "$msg"

# 4. the restart, detached: it closes this window
setsid nohup bash "$0" --start "$name" "$hand" "$models" "$kind" >/dev/null 2>&1 </dev/null &
exit 0
