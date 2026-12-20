#!/usr/bin/env bash
# ssh_names.sh: list the names in the SSH folder and the fingerprints of its .pub files, never the contents of any other file; the hub session only, a lane is refused.
#
# Use when: the hub must know whether the private half of a key pair (an AWS key pair, a deploy key) is on this disk, without a private key reaching a model's context. It prints each entry's name and type, the SHA256 and MD5 fingerprints of every .pub file (MD5 is the form AWS shows for an imported key pair), and "has a matching .pub" beside a private name whose .pub is there. It never opens, reads, hashes or runs file(1) or ssh-keygen -y on any file that does not end in .pub (private keys, known_hosts, config, authorized_keys).
#
# Usage: cd ~/repos && ~/.claude/scripts/ssh_names.sh   (no arguments, no options)
# Refused, one line on stderr and exit 64, when AFA_LANE is set (lane.sh sets it in every lane) or when the real current folder is not exactly $HOME/repos
# (a lane folder, a worktree under ~/repos/.worktrees and any other folder are all refused). Nothing is read from $HOME/.ssh before that check passes.
# A .pub that is a symlink is named but not read (a link could lead to a private key). Exit 0 when every .pub gave its fingerprints, 1 when one could not, 2 when there is no ssh folder.
set -u

refuse() {
  echo "ssh_names.sh: refused, $*" >&2
  exit 64
}

[ -z "${AFA_LANE:-}" ] || refuse "a lane (AFA_LANE is set) may not run this; only the hub session in ~/repos may"
[ -n "${HOME:-}" ] || refuse "HOME is not set"
hub=$(cd -- "$HOME/repos" 2>/dev/null && pwd -P) || refuse "there is no \$HOME/repos folder to check the hub against"
here=$(pwd -P) || refuse "the current folder cannot be resolved"
[ "$here" = "$hub" ] || refuse "run it from exactly \$HOME/repos, the hub's folder (this folder is not)"

ssh_dir="$HOME/.ssh"
[ -d "$ssh_dir" ] || { echo "ssh_names.sh: no ssh folder at $ssh_dir"; exit 2; }
command -v ssh-keygen >/dev/null 2>&1 || { echo "ssh_names.sh: ssh-keygen is not installed, so no fingerprints can be shown" >&2; exit 2; }

rc=0
shopt -s dotglob nullglob
echo "ssh_names.sh: names in $ssh_dir (only a .pub file is ever opened)"
for path in "$ssh_dir"/*; do
  name=${path##*/}
  shown=$(printf '%q' "$name")   # control characters in a name cannot reach the terminal raw
  if [ -L "$path" ]; then
    kind="link"
  elif [ -d "$path" ]; then
    kind=dir
  elif [ -f "$path" ]; then
    kind="file"
  else
    kind=other
  fi
  case $name in
    *.pub)
      printf '%-5s %s\n' "$kind" "$shown"
      if [ "$kind" = file ]; then
        # The argument is a .pub name; stdin is closed so nothing can prompt.
        if sha=$(ssh-keygen -lf "$path" </dev/null 2>&1); then
          printf '      SHA256  %s\n' "$sha"
        else
          printf '      SHA256  ssh-keygen could not read this .pub\n'
          rc=1
        fi
        if md5=$(ssh-keygen -E md5 -lf "$path" </dev/null 2>&1); then
          printf '      MD5     %s\n' "$md5"
        else
          printf '      MD5     ssh-keygen could not read this .pub\n'
          rc=1
        fi
      else
        printf '      (a %s, not read)\n' "$kind"
      fi
      ;;
    *)
      if [ "$kind" != dir ] && { [ -e "$path.pub" ] || [ -L "$path.pub" ]; }; then
        printf '%-5s %s  has a matching .pub\n' "$kind" "$shown"
      else
        printf '%-5s %s\n' "$kind" "$shown"
      fi
      ;;
  esac
done
exit "$rc"
