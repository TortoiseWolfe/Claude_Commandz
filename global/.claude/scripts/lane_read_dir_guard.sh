#!/usr/bin/env bash

lane_read_dir_normalize() {
  local requested="$1" real home_real credential credential_real tab
  tab=$'\t'
  case "$requested" in
    /*) ;;
    *) echo "--read-dir: refusing read folder $requested: an absolute path is required" >&2; return 1 ;;
  esac
  case "$requested" in *:*|*"$tab"*|*$'\n'*|*'*'*|*'?'*|*'['*|*']'*|*'{'*|*'}'*)
    echo "--read-dir: refusing read folder $requested: it may not hold a colon, tab, newline or glob character" >&2; return 1 ;;
  esac
  [ -d "$requested" ] || { echo "--read-dir: refusing read folder $requested: no such folder" >&2; return 1; }
  real="$(cd -- "$requested" && pwd -P)" || { echo "--read-dir: refusing read folder $requested: cannot resolve it" >&2; return 1; }
  home_real="$(cd -- "$HOME" && pwd -P)" || { echo "--read-dir: refusing read folder $requested: cannot resolve the home folder" >&2; return 1; }
  case "$real" in
    /|/etc|/etc/*|/root|/root/*|/mnt|/mnt/*|/usr|/usr/*|/var|/var/*)
      echo "--read-dir: refusing read folder $requested: protected system folder" >&2; return 1 ;;
  esac
  case "$home_real/" in "$real/"*)
    echo "--read-dir: refusing read folder $requested: home folder or an ancestor" >&2; return 1 ;;
  esac
  for credential in .ssh .claude .config .gnupg .aws; do
    credential_real="$home_real/$credential"
    if [ -d "$credential_real" ]; then
      credential_real="$(cd -- "$credential_real" && pwd -P)" || return 1
    fi
    case "$real" in "$credential_real"|"$credential_real"/*)
      echo "--read-dir: refusing read folder $requested: credential folder or a folder inside one" >&2; return 1 ;;
    esac
    case "$credential_real" in "$real"/*)
      echo "--read-dir: refusing read folder $requested: folder containing a credential folder" >&2; return 1 ;;
    esac
  done
  case "$real" in *:*|*"$tab"*|*$'\n'*|*'*'*|*'?'*|*'['*|*']'*|*'{'*|*'}'*)
    echo "--read-dir: refusing read folder $requested: resolved path has unsupported characters" >&2; return 1 ;;
  esac
  printf '%s\n' "$real"
}
