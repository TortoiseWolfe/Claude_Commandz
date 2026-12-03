#!/usr/bin/env bash
# docker_test.sh RECIPE WORKTREE WORKDIR OUTFILE TESTPATH...: run a repo's tests in a throwaway Docker container and print three lines.
#
# Use when: you would otherwise type a long "docker run ... sh -c '...'" line, or one with a shell variable, to run a worktree's tests. This is one
# plain command with literal absolute paths, so the guards read it as the routine job it is. The recipe text is fixed in this file; the test paths
# reach the container's shell only as positional parameters, never inside the script text.
#
# Usage: docker_test.sh python-pytest /abs/path/to/worktree rel/workdir /tmp/claude-UID/.../out.txt tests/test_x.py [more paths]
#   RECIPE    python-pytest: python:3.12-slim, git and pytest installed quietly, an empty /box as TMPDIR, no added capabilities.
#             python-pytest-room: the same plus util-linux and, on docker run, --cap-add SYS_ADMIN, seccomp=unconfined and apparmor=unconfined
#             (never --privileged; the mount stays :ro). Use the room recipe for repos whose tests/conftest.py enters closed_room (this repo's
#             own tests); use python-pytest for every other repo.
#   WORKTREE  absolute, no symlink, one level under $HOME/repos/.worktrees/ (a worktree only, never a main checkout). Mounted read-only at /repo.
#   WORKDIR   relative folder inside WORKTREE. TESTPATH: relative, letters digits _ . / : - only, no .. segment, no leading / or -.
#   OUTFILE   absolute; its folder must sit under /tmp/claude-UID/; never a symlink. All the container's output goes there.
# Prints exactly: exit=<code>, the pytest summary line (or "no summary line"), the "left in temp: N" line. Exit code is the container's.
# A check failing: one line "REFUSED <reason>" on stderr, exit 64, docker never called.
set -u

refuse() {
  echo "REFUSED $*" >&2
  exit 64
}

relative_ok() {
  # $1 = the path, $2 = what it is called in the refusal
  local p=$1
  [ -n "$p" ] || refuse "$2 is empty"
  [[ $p =~ ^[A-Za-z0-9_./:-]+$ ]] || refuse "$2 has a character outside A-Z a-z 0-9 _ . / : -"
  case $p in
    /* | -*) refuse "$2 must not start with / or -" ;;
  esac
  case "/$p/" in
    */../*) refuse "$2 has a .. segment" ;;
  esac
}

[ "$#" -ge 5 ] || refuse "usage: docker_test.sh RECIPE WORKTREE WORKDIR OUTFILE TESTPATH..."
recipe=$1
worktree=$2
workdir=$3
outfile=$4
shift 4

caps=()
packages="git"
case $recipe in
  python-pytest) ;;
  python-pytest-room)
    caps=(--cap-add SYS_ADMIN --security-opt seccomp=unconfined --security-opt apparmor=unconfined)
    packages="git util-linux"
    ;;
  *) refuse "unknown recipe (python-pytest or python-pytest-room)" ;;
esac

[ -n "${HOME:-}" ] || refuse "HOME is not set"
[[ $worktree == /* ]] || refuse "WORKTREE is not absolute"
[ -d "$worktree" ] || refuse "WORKTREE is not a folder"
real_wt=$(realpath -- "$worktree") || refuse "WORKTREE cannot be resolved"
[ "$real_wt" = "$worktree" ] || refuse "WORKTREE is not its own realpath (symlink or trailing part)"
[ "$(dirname -- "$worktree")" = "$HOME/repos/.worktrees" ] || refuse "WORKTREE is not directly under \$HOME/repos/.worktrees/"

relative_ok "$workdir" "WORKDIR"
real_wd=$(realpath -- "$worktree/$workdir") 2>/dev/null || refuse "WORKDIR is not a folder in WORKTREE"
[ -d "$real_wd" ] || refuse "WORKDIR is not a folder in WORKTREE"
case $real_wd in
  "$worktree" | "$worktree"/*) ;;
  *) refuse "WORKDIR leaves WORKTREE" ;;
esac

for tp in "$@"; do
  relative_ok "$tp" "TESTPATH"
done

[[ $outfile == /* ]] || refuse "OUTFILE is not absolute"
[[ $outfile =~ ^[A-Za-z0-9_./:@+-]+$ ]] || refuse "OUTFILE has an unusual character"
[ ! -L "$outfile" ] || refuse "OUTFILE is a symlink"
out_parent=$(realpath -- "$(dirname -- "$outfile")") 2>/dev/null || refuse "OUTFILE folder does not exist"
uid=$(id -u)
case $out_parent in
  /tmp/claude-"$uid"/*) ;;
  *) refuse "OUTFILE folder is not under /tmp/claude-$uid/" ;;
esac

base=$(basename -- "$worktree" | tr -d '\n' | tr -c 'A-Za-z0-9_.-' '-' | cut -c1-30)
hex=$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
name="dt-$base-$hex"

# The fixed recipe. TESTPATHs arrive as "$@" and nowhere else.
# shellcheck disable=SC2016
recipe_text='apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq $PKGS >/dev/null 2>&1; pip install -q pytest >/dev/null 2>&1; mkdir -p /box; TMPDIR=/box python3 -m pytest "$@" -q -p no:cacheprovider -rs; rc=$?; echo "left in temp: $(ls -A /box | wc -l)"; exit $rc'

timeout 900 docker run --rm --name "$name" "${caps[@]}" -e PKGS="$packages" -v "$worktree":/repo:ro -w "/repo/$workdir" python:3.12-slim sh -c "$recipe_text" sh "$@" >"$outfile" 2>&1
code=$?

summary=$(grep -E ' in [0-9.]+s( \(.*\))?( =+)?$' "$outfile" 2>/dev/null | tail -n 1)
left=$(grep -E '^left in temp: ' "$outfile" 2>/dev/null | tail -n 1)
echo "exit=$code"
echo "${summary:-no summary line}"
echo "${left:-left in temp: unknown}"
exit "$code"
