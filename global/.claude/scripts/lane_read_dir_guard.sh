#!/usr/bin/env bash

# lane_read_dir_on_no_ai_list <resolved folder>: success only when the no-AI list is readable AND covers this folder: the folder (or one above
# it) is listed, or a file directly inside it is. The real list names call files (a glob such as the one for a call's actions file), not the
# call's folder, so a folder that holds listed files has to count. no_ai_wall_paths_hit also says "listed" when the list cannot be read, so a
# probe path nothing lists tells the two apart: if the probe is "listed" too, the answer is the reader failing and this returns failure.
lane_read_dir_on_no_ai_list() {
  declare -F no_ai_wall_paths_hit >/dev/null 2>&1 || return 1
  # The reader names the listed path on stderr when it matches; here that is the answer being asked for, not a refusal, so it is not shown.
  ! no_ai_wall_paths_hit "/nonexistent-no-ai-probe" 2>/dev/null || return 1
  no_ai_wall_paths_hit "$1" 2>/dev/null && return 0
  local inside=() f
  for f in "$1"/*; do [ -f "$f" ] && inside+=("$f"); done
  [ "${#inside[@]}" -gt 0 ] || return 1
  no_ai_wall_paths_hit "${inside[@]}" 2>/dev/null
}

# lane_read_dir_vouched <resolved folder>: success when lane.sh already put this exact folder through the no-AI list, before the lane started,
# and handed it on in LOCAL_LANE_READ_DIRS_CHECKED (a colon list of resolved folders, set only in the start command lane.sh builds for --engine local).
# Inside the lane's wrapper (a user namespace, lane_hide_secrets.sh) the machine's real root is unmapped, so the wall reader sees its root-owned
# list copy as owned by nobody and fails closed: the list cannot be asked again there. Only the list step is skipped on a vouch; every other check
# in lane_read_dir_normalize (system folders, home, credential folders and files, characters) still runs. An exact match only: a folder that is
# not named in the vouch goes to the list as before.
lane_read_dir_vouched() {
  local v
  [ -n "${LOCAL_LANE_READ_DIRS_CHECKED:-}" ] || return 1
  local IFS=:
  for v in $LOCAL_LANE_READ_DIRS_CHECKED; do [ -n "$v" ] && [ "$v" = "$1" ] && return 0; done
  return 1
}

# lane_read_dir_normalize <absolute folder> [engine]: prints the resolved folder, or refuses with one line on stderr.
# Only the second argument "local" lets a folder that is on the no-AI list (or under a listed one) stand in for the ~/repos and scratch roots:
# the local model runs on this machine and nothing it reads leaves it. Any other engine, or no engine named, keeps the roots rule as it was.
lane_read_dir_normalize() {
  local requested="$1" engine="${2:-}" real home_real repos_real scratch_root scratch_real credential credential_real tab allowed allowed_root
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
  repos_real=""
  [ -d "$home_real/repos" ] && repos_real="$(cd -- "$home_real/repos" && pwd -P)"
  scratch_root="${TMPDIR:-/tmp}/claude-$(id -u)"
  scratch_real=""
  if [ -d "$scratch_root" ] && [ ! -L "$scratch_root" ] \
      && [ "$(stat -c %u "$scratch_root" 2>/dev/null)" = "$(id -u)" ] \
      && [ -z "$(find "$scratch_root" -maxdepth 0 -perm /022 2>/dev/null)" ]; then
    scratch_real="$(cd -- "$scratch_root" && pwd -P)" || return 1
  fi
  allowed=0
  for allowed_root in "$repos_real" "$scratch_real"; do
    [ -n "$allowed_root" ] || continue
    case "$real/" in "$allowed_root/"*) allowed=1; break ;; esac
  done
  if [ "$allowed" = 0 ] && [ "$engine" = local ] && lane_read_dir_vouched "$real"; then allowed=1; fi
  if [ "$allowed" = 0 ] && [ "$engine" = local ] && lane_read_dir_on_no_ai_list "$real"; then allowed=1; fi
  [ "$allowed" = 1 ] || {
    echo "--read-dir: refusing read folder $requested: resolved folder must be under ~/repos or the lane scratch folder" >&2
    return 1
  }
  case "$real" in
    /|/etc|/etc/*|/root|/root/*|/mnt|/mnt/*|/usr|/usr/*|/var|/var/*)
      echo "--read-dir: refusing read folder $requested: protected system folder" >&2; return 1 ;;
  esac
  case "$home_real/" in "$real/"*)
    echo "--read-dir: refusing read folder $requested: home folder or an ancestor" >&2; return 1 ;;
  esac
  for credential in .ssh .claude .config .gnupg .aws .kube .docker .local .password-store .azure .terraform.d .mozilla; do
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
  for credential in .netrc .git-credentials; do
    [ ! -e "$real/$credential" ] || {
      echo "--read-dir: refusing read folder $requested: folder holds credential file $credential" >&2
      return 1
    }
  done
  case "$real" in *:*|*"$tab"*|*$'\n'*|*'*'*|*'?'*|*'['*|*']'*|*'{'*|*'}'*)
    echo "--read-dir: refusing read folder $requested: resolved path has unsupported characters" >&2; return 1 ;;
  esac
  printf '%s\n' "$real"
}
export -f lane_read_dir_normalize
