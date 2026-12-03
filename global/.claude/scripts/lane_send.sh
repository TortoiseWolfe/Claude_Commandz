#!/usr/bin/env bash
# lane_send.sh <lane-name> <order text> | Type one checked order into a running lane through lane.sh --send, refusing anything else. | Use when: an unattended poller handler (peer_poll.sh, muse_poll.sh) must hand a hub order to a named lane.
# The only lane call the unattended notes pollers (peer_poll.sh on the tower, muse_poll.sh on NX-01) may make: it types one order into a
# lane that is running here, and nothing else. lane.sh reads its flags in a loop and the last mode flag wins, so a prefix rule such as
# Bash(lane.sh --send:*) would also let "--send --recycle x" or "--send --model x" through (security review of PR 457, 3 Dec 2026).
# This wrapper fixes the shape in code instead of in a prompt:
#   - exactly two arguments, name then text;
#   - the name is letters, digits, dot, underscore, hyphen, and does not start with a hyphen, so it can never be read as a lane.sh flag;
#   - the text is one line, at most 1500 characters, with no control characters, and does not start with "/" or "!" (a slash command or a
#     shell escape typed into a lane's window), "-" (a flag), and is not empty.
# lane.sh --send then refuses a lane that has no window or is not running claude, and confirms the words in the lane's own transcript.
set -uo pipefail
[ $# -eq 2 ] || { echo "usage: lane_send.sh <lane-name> <order text>   (two arguments; quote the text)" >&2; exit 2; }
name=$1; text=$2
[[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || { echo "refused: lane name must be letters, digits, . _ - and not start with a hyphen" >&2; exit 2; }
[[ "$text" != *$'\n'* && "$text" != *$'\r'* ]] || { echo "refused: the order must be one line" >&2; exit 2; }
[[ ! "$text" =~ [[:cntrl:]] ]] || { echo "refused: the order holds a control character" >&2; exit 2; }
[ "${#text}" -ge 1 ] && [ "${#text}" -le 1500 ] || { echo "refused: the order must be 1 to 1500 characters" >&2; exit 2; }
[[ "$text" =~ [^[:space:]] ]] || { echo "refused: the order is empty" >&2; exit 2; }
trimmed="${text#"${text%%[![:space:]]*}"}"
case "$trimmed" in
  /*|'!'*|-*) echo "refused: an order may not start with / ! or -" >&2; exit 2 ;;
esac
here="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
exec "$here/lane.sh" --send "$name" "$text"
