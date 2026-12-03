#!/usr/bin/env bash
# scratch_tree.sh REPO REF DEST [PATH...]: copy a tree out of git into a scratch folder.
#
# Use when: you would otherwise type "git archive REF | tar -x -C $D" with a shell variable to look at a file or folder as it is on a branch or
# commit. This is one plain command with literal absolute paths.
#
# Usage: scratch_tree.sh /abs/path/to/repo origin/main /tmp/claude-UID/.../tree [rel/path ...]
#   REPO  absolute, its realpath under $HOME/repos/ (a repo or a worktree), a git work tree.
#   REF   letters digits . _ / - only, starting with a letter or digit, and it must name a commit.
#   DEST  absolute; its folder's realpath under /tmp/claude-UID/; DEST must not exist or be an empty folder, never a symlink.
#   PATH  relative, letters digits _ . / : - only, no .. segment, no leading / or -. None given: the whole tree.
# Prints "copied <n> files from <short sha> to DEST". A check failing: one line "REFUSED <reason>" on stderr, exit 64.
set -u

refuse() {
  echo "REFUSED $*" >&2
  exit 64
}

[ "$#" -ge 3 ] || refuse "usage: scratch_tree.sh REPO REF DEST [PATH...]"
repo=$1
ref=$2
dest=$3
shift 3

[ -n "${HOME:-}" ] || refuse "HOME is not set"
[[ $repo == /* ]] || refuse "REPO is not absolute"
[ -d "$repo" ] || refuse "REPO is not a folder"
real_repo=$(realpath -- "$repo") || refuse "REPO cannot be resolved"
real_home_repos=$(realpath -- "$HOME/repos" 2>/dev/null) || refuse "no \$HOME/repos folder"
case $real_repo in
  "$real_home_repos"/?*) ;;
  *) refuse "REPO is not under \$HOME/repos/" ;;
esac
[ "$(git -C "$real_repo" rev-parse --is-inside-work-tree 2>/dev/null)" = "true" ] || refuse "REPO is not a git work tree"

[[ $ref =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || refuse "REF has a bad shape"
sha=$(git -C "$real_repo" rev-parse --verify --quiet "$ref^{commit}") || refuse "REF is not a commit in REPO"

[[ $dest == /* ]] || refuse "DEST is not absolute"
[[ $dest =~ ^[A-Za-z0-9_./:@+-]+$ ]] || refuse "DEST has an unusual character"
[ ! -L "$dest" ] || refuse "DEST is a symlink"
dest_parent=$(realpath -- "$(dirname -- "$dest")") 2>/dev/null || refuse "DEST folder does not exist"
uid=$(id -u)
case $dest_parent in
  /tmp/claude-"$uid"/*) ;;
  *) refuse "DEST folder is not under /tmp/claude-$uid/" ;;
esac
if [ -e "$dest" ]; then
  [ -d "$dest" ] || refuse "DEST exists and is not a folder"
  [ -z "$(ls -A -- "$dest")" ] || refuse "DEST is not empty"
fi

for p in "$@"; do
  [ -n "$p" ] || refuse "a PATH is empty"
  [[ $p =~ ^[A-Za-z0-9_./:-]+$ ]] || refuse "a PATH has a character outside A-Z a-z 0-9 _ . / : -"
  case $p in
    /* | -*) refuse "a PATH starts with / or -" ;;
  esac
  case "/$p/" in
    */../*) refuse "a PATH has a .. segment" ;;
  esac
done

mkdir -p -- "$dest" || refuse "cannot make DEST"
git -C "$real_repo" archive --format=tar "$sha" -- "$@" | tar -x --no-same-owner -C "$dest"
rcs=("${PIPESTATUS[@]}")
if [ "${rcs[0]}" -ne 0 ] || [ "${rcs[1]}" -ne 0 ]; then
  echo "scratch_tree.sh: git archive or tar failed" >&2
  exit 1
fi
n=$(find "$dest" -type f | wc -l | tr -d ' ')
echo "copied $n files from $(git -C "$real_repo" rev-parse --short "$sha") to $dest"
