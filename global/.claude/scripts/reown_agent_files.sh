#!/usr/bin/env bash
# reown_agent_files.sh: the whole step that ends the lane account's claim on files it did not make. Run it in a terminal, as your own login:
#     bash reown_agent_files.sh                 (the step: gives the files back, then finishes the install if the check still lists work, then proves it)
#     bash reown_agent_files.sh --check-only    (no sudo, changes nothing: only the installer's check)
# Why: the lane account was made on user number 1001, which about 11,000 old files in the owner's home already carried (archives unpacked with their numbers
# kept), so they belonged to it. Claude_Commandz pull request 276 makes new accounts pick a free number and makes the check refuse a used one; this script
# is the one-time clean-up for an account made before that.
# What it does, in order:
#   1. sudo find ... -execdir chown -h <you>: every file under your home that the agent owns, except the lanes folder (its own files belong there); no
#      link is followed. This comes first so no file in the checkout below is still the agent's when git reads it
#   2. gets the installer from origin/main of the Claude_Commandz checkout, with git hooks and fsmonitor off, in a private (mode 700) throwaway worktree
#      (REOWN_SRC=<folder> uses a folder instead: tests only); it prints the commit, which is the code `sudo bash` runs in step 3
#   3. the installer's check, with time to read the whole home (--scan-seconds 600). If it ends `AGENT ACCOUNT ready`, steps are left (for example the
#      agent's old grants under ~/repos): it runs `sudo bash install_agent_account.sh` once, which backs up and writes an undo.sh first, then checks again
#   4. ends `== REOWN OK` only when the last check's verdict (its first `AGENT ACCOUNT ...` line) is `AGENT ACCOUNT installed`; any other ending prints
#      the check's own words and exits 1
# Each change before 4 is one command that touches only what is named above; nothing is deleted.
set -uo pipefail
owner=$(id -un)
home=$HOME
agent=${REOWN_AGENT:-afa-agent}
mode=${1:-run}
if [ "$mode" = --check-only ]; then mode=check; else mode=run; fi

lanes="$home/.claude/state/lanes"

# The files the agent owns are given back FIRST: the installer below is fetched with git from a checkout in your home, and a git config or hook file the
# agent owned there could otherwise run as you. The chown uses -execdir, so each file is changed by its own name from inside its own folder: a folder
# swapped for a link while the walk runs cannot send the chown somewhere else. (Close your lanes first; the agent stays out of your files while they are closed.)
if [ "$mode" = run ]; then
  echo "== giving back to $owner the files owned by $agent (sudo asks for your password)"
  sudo find -P "$home" -xdev -path "$lanes" -prune -o -user "$agent" -execdir chown -h "$owner" {} + || { echo "== the chown failed; stop here and read the line above"; exit 1; }
  echo "== still owned by $agent outside the lanes folder: $(find -P "$home" -xdev -path "$lanes" -prune -o -user "$agent" -print 2>/dev/null | wc -l)"
fi

# git with no hooks and no helper programs: what runs as root below is code from origin/main of the checkout, so git must run nothing else
safe_git() { git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c protocol.ext.allow=never "$@"; }
cleanup() { [ -n "${parent:-}" ] && { safe_git -C "$repo" worktree remove --force "$parent/wt" >/dev/null 2>&1; rm -rf "$parent"; }; }
if [ -n "${REOWN_SRC:-}" ]; then
  src=$REOWN_SRC
else
  repo=${REOWN_REPO:-$home/repos/Claude_Commandz}
  parent=$(mktemp -d /tmp/reown-check.XXXXXX) || { echo "== could not make a private folder; nothing has been changed"; exit 1; }   # mode 700, yours alone: nobody can plant anything on the path
  trap cleanup EXIT
  safe_git -C "$repo" fetch -q origin main || { echo "== could not fetch main; nothing has been changed"; exit 1; }
  safe_git -C "$repo" worktree add -q --detach "$parent/wt" origin/main || { echo "== could not check main out; nothing has been changed"; exit 1; }
  src=$parent/wt
  echo "== using Claude_Commandz main at $(safe_git -C "$src" rev-parse --short HEAD): this is the code that runs as root below"
fi
py="$src/global/.claude/scripts/install_agent_account.py"
sh_installer="$src/global/.claude/scripts/install_agent_account.sh"

check() {  # check <label>: prints the check's words (its steps that are not done, and its verdict); sets verdict to its last line
  local out
  out=$(python3 -I "$py" --owner "$owner" --user "$agent" --scan-seconds 600 2>&1)
  echo "== $1"
  printf '%s\n' "$out" | grep -v ': done$' | cut -c1-900
  # the verdict is the first "AGENT ACCOUNT ..." line; reminders for a person (WSL restart, claude login) can follow it
  verdict=$(printf '%s\n' "$out" | grep -m1 '^AGENT ACCOUNT' || printf '%s\n' "$out" | tail -n 1)
}

check "installer check (no sudo)"
case "$verdict" in
  "AGENT ACCOUNT ready"*)
    if [ "$mode" = check ]; then echo "== check only: the install still has steps left; run without --check-only to finish them"; exit 0; fi
    echo "== steps are left: finishing the install (sudo asks again; a backup and undo.sh are written first)"
    sudo bash "$sh_installer" || { echo "== the install did not finish; its own words are above, and it undid itself"; exit 1; }
    check "installer check after the install (no sudo)" ;;
esac
case "$verdict" in
  "AGENT ACCOUNT installed"*) echo "== REOWN OK: $verdict"; exit 0 ;;
  *) echo "== NOT DONE: the last line of the check is: $verdict"; exit 1 ;;
esac
