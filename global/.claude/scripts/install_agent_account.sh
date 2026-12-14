#!/usr/bin/env bash
# install_agent_account.sh: the one command that sets up the lane account on a Debian machine (the tower): installs the Debian packages the account needs,
# then runs install_agent_account.py --apply and its proof. Use when: a person is setting up the lane account (a model session never runs it; it needs root).
#
#   sudo bash install_agent_account.sh [--token-file FILE] [--no-docker]
#
# Run it from a clean checkout of the repo's main branch (the files in the folder it sits in are what runs as root). Every extra word goes to
# install_agent_account.py, so --user, --owner and --token-file work here too. The owner is the login that ran sudo.
# It ends with `AGENT ACCOUNT OK n/n proved` when it worked, or `AGENT ACCOUNT FAILED ...` after undoing itself. Check first without changing anything:
#   python3 -I install_agent_account.py   (no sudo; it lists every missing package on one line)
set -eu
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$HERE/install_agent_account.py"
if [ "$(id -u)" != 0 ]; then
  echo "AGENT ACCOUNT problem: run this with sudo (sudo bash $0); nothing has been changed" >&2
  exit 1
fi
if [ -z "${SUDO_USER:-}" ] || [ "$SUDO_USER" = root ]; then
  echo "AGENT ACCOUNT problem: run it with sudo from your own login, so it knows whose files the lanes work in; nothing has been changed" >&2
  exit 1
fi
no_docker=()
for a in "$@"; do [ "$a" = --no-docker ] && no_docker=(--no-docker); done
read -r -a pkgs <<< "$(python3 -I "$PY" --print-packages "${no_docker[@]}")"
echo "installing Debian packages: ${pkgs[*]}"
DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
exec python3 -I "$PY" --apply --owner "$SUDO_USER" "$@"
