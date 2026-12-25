#!/usr/bin/env bash
# Start a Claude Code session billed to Console credits instead of the Max subscription.
#
#   console_worker.sh <repo-dir> [claude args...]
#   e.g. console_worker.sh ~/repos/ScriptHammer
#        console_worker.sh ~/repos/ada-stair-generator --model haiku
#
# Subagents always bill to whatever their parent bills, so moving work to the Console
# means a separate claude process. Inside tmux this opens a new window named
# console-worker; outside tmux it runs in the current terminal. Sonnet unless --model
# is given.
#
# The key is ~/.config/anthropic/worker-key (mode 600): a key Jonathan created in one
# capped Console workspace. Never the personal org key. It goes into the environment of
# this one process only, never onto a command line where ps could show it.
# claude.ai connectors (Gmail, Calendar) may not load under API-key auth, so email lanes
# stay on the subscription. lane.sh --console starts a hub lane through --inner.
set -euo pipefail
KEY="$HOME/.config/anthropic/worker-key"
# The money rules, for every way in: no daily cap set, today's spend at the cap, or spend that cannot be read starts nothing.
GATE="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/console_gate.py"
refuse() { echo "console_worker: not starting on the Console key: ${1:-console_gate.py did not run}" >&2; exit 1; }
why="$(python3 -I "$GATE" cap 2>&1)" || refuse "$why"

# The folder and wording rules lane.sh asks, so running this by hand is no way round them.
# gate <words> <folder> [claude args...]: every --add-dir folder is checked too; <words>=1 also reads the other arguments.
gate() {
  local words="$1" d="$2" a take=0 why; shift 2
  local dirs=(--dir "$d") said=()
  for a in "$@"; do
    case "$a" in
      --add-dir) take=1; continue ;;
      --add-dir=*) dirs+=(--dir "${a#*=}"); continue ;;
      -*) take=0 ;;
    esac
    if [ "$take" = 1 ] && [ -d "$a" ]; then dirs+=(--dir "$a"); else said+=("$a"); fi
  done
  [ "$words" = 1 ] || said=()
  why="$(printf '%s\n' "${said[@]}" | python3 -I "$GATE" start --name "$(basename -- "$d")" "${dirs[@]}" --prompt /dev/stdin 2>&1)" || refuse "$why"
}

if [ "${1:-}" = "--inner" ]; then
  shift; dir="$1"; shift
  cd "$dir"
  gate 0 "$PWD" "$@"   # folders only: lane.sh has already read the prompt, and its launch line repeats the fleet's own rules
  # A headless session gets a dollar limit: what is left of today's cap, held for this process so no other start gets it too.
  # Claude Code has the limit in print mode only, so an interactive session still has none.
  # claude also runs print mode, with no -p, when its output is not a terminal, and takes -p inside a cluster such as -vcp.
  headless=0
  [ -t 1 ] || headless=1
  for a in "$@"; do
    case "$a" in
      --max-budget-usd|--max-budget-usd=*) refuse "the dollar limit comes from the daily cap, not from --max-budget-usd" ;;
      --print|--print=*) headless=1 ;;
      --*) ;;
      -p*|-[a-zA-Z]*p*) headless=1 ;;
    esac
  done
  if [ "$headless" = 1 ]; then
    usd="$(python3 -I "$GATE" grant --pid $$ 2>&1)" || refuse "$usd"
    set -- --max-budget-usd "$usd" "$@"
  fi
  ANTHROPIC_API_KEY="$(<"$KEY")"
  export ANTHROPIC_API_KEY CONSOLE_WORKER=1
  exec claude "$@"
fi

dir="${1:?usage: console_worker.sh <repo-dir> [claude args...]}"; shift
[ -d "$dir" ] || { echo "no such folder: $dir" >&2; exit 1; }
[ -r "$KEY" ] || { echo "no key at $KEY. Create one in a capped Console workspace and save it there (mode 600)." >&2; exit 1; }
[ "$(stat -c %a "$KEY")" = 600 ] || { echo "$KEY must be mode 600 (chmod 600 $KEY)" >&2; exit 1; }
dir="$(cd "$dir" && pwd)"
gate 1 "$dir" "$@"
args=("$@")
[[ " ${args[*]:-} " == *" --model "* ]] || args=(--model sonnet "${args[@]}")

if [ -n "${TMUX:-}" ]; then
  tmux new-window -n console-worker -c "$dir" "$0" --inner "$dir" "${args[@]}"
  echo "opened tmux window console-worker in $dir"
else
  exec "$0" --inner "$dir" "${args[@]}"
fi
