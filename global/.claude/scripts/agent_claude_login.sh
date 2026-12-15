#!/usr/bin/env bash
# agent_claude_login.sh: gives the lane account (afa-agent) its own Claude Code, then runs `claude auth login` as that account. Run it in a terminal, as your own login
# (not root, not from a lane):
#     bash agent_claude_login.sh                (the step: installs the program for the account if it is missing, then signs the account in)
#     bash agent_claude_login.sh --no-login     (installs and proves the program, stops before the sign-in)
#     bash agent_claude_login.sh --check-only   (no sudo, changes nothing; exit 0 = the account visibly has this exact version, 4 = it visibly does not,
#                                                3 = CANNOT TELL: the account's home is closed to you without sudo, so it says nothing either way)
# Why: the account is made with no `claude` program: your copy sits under ~/.local/share, which only you can enter, and the account gets no access there, so
# `claude login` as the account ends "command not found".
# What it does, in order (sudo asks for your password once):
#   1. finds your Claude Code (the program your `claude` command runs, or AGENT_CLAUDE_SRC=<file>: tests only), refuses unless it is a regular file you own that
#      nobody else can write, and reads its version and sha256
#   2. copies it to a private (mode 700) folder of yours and installs that copy as the account's own, under the account's own home:
#      ~/.local/share/claude/versions/<version> and a link ~/.local/bin/claude, the way Claude Code's own installer lays it out; nothing under your home is shared
#      with it and no access to your home is added; a copy already there with the same sha256 is left as it is
#   3. proves it: the account runs `claude --version` (from /, the way a lane starts it) and prints your version, the file's sha256 is the same, and the account
#      still cannot read your copy
#   4. runs `claude auth login` as the account on your terminal: it prints a web address; open it in your browser, sign in with the Claude account the lanes
#      should use, paste the code back here. It ends `== CLAUDE LOGIN OK` only when `claude auth status` as the account says it is logged in
# Each change is one command that touches only what is named above; nothing is deleted.
set -uo pipefail
owner=$(id -un)
agent=${AGENT_CLAUDE_USER:-afa-agent}
mode=run
case "${1:-}" in
  --check-only) mode=check ;;
  --no-login) mode=nologin ;;
  "") ;;
  *) echo "usage: bash agent_claude_login.sh [--no-login | --check-only]"; exit 2 ;;
esac
fail() { echo "== NOT DONE: $*"; exit 1; }

[ "$(id -u)" != 0 ] || fail "run this as your own login, not as root"
ahome=$(getent passwd "$agent" | cut -d: -f6)
[ -n "$ahome" ] || fail "there is no account $agent on this machine; run the lane account install first"

# 1. the owner's own program
want=${AGENT_CLAUDE_SRC:-$(command -v claude 2>/dev/null || true)}
[ -n "$want" ] || fail "your own claude command was not found, so there is nothing to give the account"
src=$(readlink -f -- "$want")
[ -f "$src" ] && [ -x "$src" ] || fail "$want does not lead to a program file ($src)"
[ "$(stat -c %U "$src")" = "$owner" ] || fail "$src is not yours: it is owned by $(stat -c %U "$src")"
[ -z "$(find "$src" -maxdepth 0 -perm /022)" ] || fail "$src can be written by others (mode $(stat -c %a "$src"))"
ver=$("$src" --version 2>/dev/null | head -n 1 | cut -d' ' -f1)
case "$ver" in [0-9]*.[0-9]*.[0-9]*) ;; *) fail "your claude did not print a version number (got: ${ver:-nothing})" ;; esac
case "$ver" in *[!0-9.]*) fail "the version looks wrong: $ver" ;; esac
sum=$(sha256sum "$src" | cut -d' ' -f1)
dest="$ahome/.local/share/claude/versions/$ver"
link="$ahome/.local/bin/claude"
echo "== your Claude Code: $src, version $ver, sha256 ${sum:0:16}..."
echo "== it will be installed for $agent at $dest, linked from $link"

if [ "$mode" = check ]; then
  # The account's folders are private: without sudo the owner often cannot look inside them, and then "not found" means "cannot tell", never "not installed".
  # seen <path> walks down from the account's home: 0 = it is there, 1 = we could open every folder above it and it is not there, 2 = a folder above it is closed to us.
  seen() {
    local cur=$ahome part
    for part in $(printf '%s' "${1#"$ahome"/}" | tr / ' '); do
      [ -x "$cur" ] || return 2
      cur="$cur/$part"
      [ -e "$cur" ] || [ -L "$cur" ] || return 1
    done
    return 0
  }
  cannot_tell() {
    echo "== check only: CANNOT TELL. A folder of $agent's under $ahome is closed to you, so without sudo this check cannot see whether $agent has Claude Code. It says nothing about whether it is installed."
    echo "== to find out, run without --check-only (it asks for sudo, skips the copy when $agent already has this exact file, and then signs in if needed), or with --no-login to stop before the sign-in"
    exit 3
  }
  not_there() { echo "== check only: $agent does not have this version ($1); run without --check-only to install it and sign in"; exit 4; }
  seen "$link"; r=$?
  [ "$r" != 2 ] || cannot_tell
  [ "$r" != 1 ] || not_there "no $link"
  [ "$(readlink "$link")" = "$dest" ] || not_there "$link points at $(readlink "$link")"
  seen "$dest"; r=$?
  [ "$r" != 2 ] || cannot_tell
  [ "$r" != 1 ] || not_there "no $dest"
  have=$(sha256sum "$dest" 2>/dev/null | cut -d' ' -f1)
  [ -n "$have" ] || cannot_tell
  [ "$have" = "$sum" ] || not_there "$dest is a different file"
  echo "== check only: $agent already has this version, the same file"
  exit 0
fi

echo "== sudo asks for your password"
sudo -v || fail "sudo did not allow it"
as_agent() { sudo -n -u "$agent" -H -- "$@"; }
tmp=$(mktemp -d /tmp/agent-claude.XXXXXX) || fail "could not make a private folder; nothing has been changed"
trap 'rm -rf -- "$tmp"' EXIT

# 2. install the copy as the account's own
if as_agent test -x "$dest" && [ "$(as_agent sha256sum "$dest" 2>/dev/null | cut -d' ' -f1)" = "$sum" ]; then
  echo "== $agent already has version $ver, the same file; the copy is left as it is"
else
  cp -- "$src" "$tmp/claude" || fail "could not copy $src"
  [ "$(sha256sum "$tmp/claude" | cut -d' ' -f1)" = "$sum" ] || fail "the copy does not match $src (the file changed while it was copied)"
  as_agent mkdir -p "$ahome/.local/share/claude/versions" "$ahome/.local/bin" || fail "could not make the account's folders"
  # written by the account itself, never by root: root never writes a path the account controls (a link it planted could point anywhere)
  as_agent sh -c 'umask 022; rm -f -- "$1"; cat > "$1" && chmod 755 "$1"' _ "$dest.partial" < "$tmp/claude" || fail "could not install the copy"
  as_agent mv -f "$dest.partial" "$dest" || fail "could not put the copy in place"
  echo "== installed $dest"
fi
as_agent ln -sfn "$dest" "$link" || fail "could not link $link"

# 3. proof, run the way a lane starts it: from a folder, as the account, by the full path
got=$(cd / && as_agent "$link" --version 2>&1 | head -n 1 | cut -d' ' -f1)
[ "$got" = "$ver" ] || fail "$agent's claude printed '${got:-nothing}', wanted $ver ($link)"
[ "$(as_agent sha256sum "$dest" | cut -d' ' -f1)" = "$sum" ] || fail "the installed file is not the same file as yours"
if as_agent test -r "$src"; then fail "$agent can read your own copy ($src): the account has access to your home that it must not have"; fi
echo "== proved: $agent runs Claude Code $ver from its own copy, the file is the same, and it cannot read yours"

if [ "$mode" = nologin ]; then echo "== CLAUDE READY: $agent runs Claude Code $ver; the sign-in was not run (run without --no-login)"; exit 0; fi

# 4. the sign-in
if as_agent "$link" auth status --text >/dev/null 2>&1; then
  echo "== $agent is already signed in; nothing to do"
else
  echo "== signing $agent in: claude prints a web address; open it in your browser, sign in with the Claude account the lanes should use, then paste the code here"
  # The account's program runs on its own pseudo-terminal (root starts `script`, then drops to the account with a clean environment and no login profile),
  # so it cannot push keystrokes into your terminal or use your sudo ticket, which belongs to your terminal.
  inner=$(printf '%q ' runuser -u "$agent" -- env -i HOME="$ahome" PATH=/usr/local/bin:/usr/bin:/bin TERM="${TERM:-dumb}" "$link" auth login)
  sudo -n script -q -e -c "$inner" /dev/null || fail "claude auth login did not finish (its own words are above)"
fi
status=$(as_agent "$link" auth status --text 2>&1 | head -n 3)
if as_agent "$link" auth status --text >/dev/null 2>&1; then
  echo "== CLAUDE LOGIN OK: $agent is signed in with Claude Code $ver"
  printf '%s\n' "$status" | sed 's/^/   /'
  exit 0
fi
fail "claude auth status as $agent says it is not signed in: $status"
