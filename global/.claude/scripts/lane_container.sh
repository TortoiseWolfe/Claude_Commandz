#!/usr/bin/env bash
# Run one engine command (codex, copilot or opencode) in a Docker container that can see only the lane's worktree and the lane's own folder.
# Use when: a free cloud engine (codex, copilot, opencode) must work on a client repository, or any repository you want it kept off the rest of the disk; lane.sh calls it for those runs.
#
# usage: lane_container.sh [--image IMG] [--name NAME] [--lane LANE] [--auth SRC:DEST]... [--env NAME]... [--key NAME=FILE]... [--set NAME=VALUE]...
#                          [--scan PATH]... [--scrub FILE]... [--network NET] [--dry-run]
#                          <checkout> <lane folder> -- <command> [args...]
#        lane_container.sh --build              build the engine image (codex, copilot and opencode, versions pinned); goes through docker-heavy.sh
#        lane_container.sh --print-dockerfile   print the Dockerfile this script builds from (no file to install beside the script)
#
# Why (Jonathan, 10 Dec 2026, "yes"): lane.sh refused codex, copilot and opencode on client repositories because Codex's sandbox reads the whole
# disk and Copilot with --allow-all-tools has no sandbox, so an engine aimed at a client repo could read client env files and keys and send them to
# another vendor. The fix written down on 12 Oct, container isolation, is this script. The container is the allowlist; lane_hide_secrets.sh (a denylist
# of settings files under a mount namespace) cannot be used for it, because the Docker daemon makes the mounts, outside that namespace.
#
# What the container sees (all at the same paths as on the host, so a prompt that names a path still works):
#   <checkout>      read-write: the lane's worktree. Settings files in it (lane_secret_paths.py: env files, key files, sealed-key folders) are covered with
#                   an empty file or an empty read-only tmpfs.
#   <lane folder>   read-write: out.log, report.md, the prompt. Must sit under ~/.claude/state/lanes/.
#   the git folder  when <checkout> is a linked worktree, the main checkout's .git folder (read-write, so the engine can commit), with its hooks folder
#                   and config file laid read-only over it (an empty read-only tmpfs where hooks does not exist yet), plus the worktree's own .git file
#                   read-only: a hook or a config planted there would run later, outside the container. Committed history and branches of that repository
#                   stay readable (a stash too): the container hides files outside the worktree, not what the repository itself holds.
#   one sign-in     each --auth SRC:DEST is one regular file, mounted read-only. Codex: ~/.codex/auth.json.
#   a few variables --env NAME forwards a variable from this script's own environment (the value never appears in a command line; a provider key for
#                   opencode); --key NAME=FILE reads the file into this script's own environment first and forwards it the same way; --set NAME=VALUE
#                   sets a fixed, non-secret one. A --key file that is missing or empty is skipped (opencode_lane.sh leaves a provider with no key out).
# Before the container starts, --scan PATH checks a prompt file or a folder against the real secret values on this machine (known_secrets_scan.py,
# strict, the same check lane_hide_secrets.sh makes; a match ends the start with exit 98, names only). After it ends, --scrub FILE rewrites a log with
# those values masked (scrub_known_secrets.py, best effort).
# Nothing else: no ~/.config, ~/.ssh, ~/.claude, ~/.codex, env files elsewhere, other repositories, the Docker socket or the rest of the disk. The home
# folder inside is an empty tmpfs; the root file system is read-only; every capability is dropped; no new privileges; memory, processes and run time are capped.
#
# Limits, stated plainly: the network is Docker's default bridge (the engine must reach its vendor); nothing inside can push (no ssh keys, no tokens), run
# Docker or reach the host's other folders, so the lane commits and the hub pushes; a model can still print what it reads in the worktree to its vendor,
# which is why the worktree of a no-AI-wall folder never gets here (lane.sh's wall check runs first, for every engine). Exit codes: 96 Docker is not
# answering or the image is missing, 97 a refusal of this script (a path outside the rules, a settings list it could not read), 2 usage.
#
# Env: LANE_ENGINE_IMAGE (default afa-lane-engines:1), LANE_CONTAINER_MEM (default 4g), LANE_CONTAINER_TIMEOUT (seconds, default 21600),
#      LANE_CONTAINER_NETWORK (default bridge).
set -uo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
IMAGE="${LANE_ENGINE_IMAGE:-afa-lane-engines:1}"
CHOME=/home/lane   # the home folder inside the container

die() { echo "lane_container: $*" >&2; exit "${2:-97}"; }
usage() { sed -n '3,6p' "$0" >&2; exit 2; }

print_dockerfile() {
  cat <<'DOCKERFILE'
FROM node:22-bookworm-slim
# git: the engine commits in the worktree. python3: opencode_lane.sh and the repos' own scripts. ripgrep: the engines search with it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates python3 ripgrep \
 && rm -rf /var/lib/apt/lists/*
# The same versions the tower runs (10 Dec 2026). A new version is a change to this file, tested by tests/run_lane_container_docker.sh.
RUN npm install -g @openai/codex@0.159.3 @github/copilot@1.0.124 opencode-ai@1.19.4 \
 && npm cache clean --force
LABEL org.afa.lane-engines="1"
DOCKERFILE
}

if [ "${1:-}" = --print-dockerfile ]; then print_dockerfile; exit 0; fi
if [ "${1:-}" = --build ]; then
  command -v docker >/dev/null 2>&1 || die "docker is not installed" 96
  hv="$HOME/.claude/scripts/docker-heavy.sh"; [ -x "$hv" ] || hv="$SELF_DIR/docker-heavy.sh"
  [ -x "$hv" ] || die "docker-heavy.sh not found (image builds go through it)" 96
  tmpd="$(mktemp -d "${TMPDIR:-/tmp}/lane-container-build.XXXXXX")" || die "cannot make a build folder" 96
  print_dockerfile >"$tmpd/Dockerfile"
  "$hv" --timeout 1800 --tag lane-engines-build -- docker build -t "$IMAGE" "$tmpd"; rc=$?
  rm -rf -- "$tmpd"
  exit "$rc"
fi

auths=(); envs=(); keys=(); sets=(); scans=(); scrubs=(); net="${LANE_CONTAINER_NETWORK:-bridge}"; name=""; lane="${AFA_LANE_NAME:-}"; dry=0
while [ $# -gt 0 ]; do
  case "$1" in
    --image) [ $# -ge 2 ] || usage; IMAGE="$2"; shift 2 ;;
    --name) [ $# -ge 2 ] || usage; name="$2"; shift 2 ;;
    --lane) [ $# -ge 2 ] || usage; lane="$2"; shift 2 ;;
    --auth) [ $# -ge 2 ] || usage; auths+=("$2"); shift 2 ;;
    --env) [ $# -ge 2 ] || usage; envs+=("$2"); shift 2 ;;
    --set) [ $# -ge 2 ] || usage; sets+=("$2"); shift 2 ;;
    --key) [ $# -ge 2 ] || usage; keys+=("$2"); shift 2 ;;
    --scan) [ $# -ge 2 ] || usage; scans+=("$2"); shift 2 ;;
    --scrub) [ $# -ge 2 ] || usage; scrubs+=("$2"); shift 2 ;;
    --network) [ $# -ge 2 ] || usage; net="$2"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    --) shift; break ;;
    -*) usage ;;
    *) break ;;
  esac
done
[ $# -ge 3 ] || usage
checkout_in="$1"; hand_in="$2"; shift 2
[ "$1" = -- ] || usage
shift
[ $# -ge 1 ] || usage

canon() { local d; d="$(cd -- "$1" 2>/dev/null && pwd -P)" || return 1; printf '%s\n' "$d"; }
under() { case "$1" in "$2"|"$2/"*) return 0 ;; *) return 1 ;; esac; }   # $1 is $2 or inside it
related() { under "$1" "$2" || under "$2" "$1"; }
plain() { case "$1" in *[,:\"\'\\]*|*$'\n'*) return 1 ;; esac; return 0; }   # a path that can sit in a --mount value

home_real="$(canon "$HOME")" || die "HOME is not a folder"
checkout="$(canon "$checkout_in")" || die "checkout $checkout_in is not a folder"
hand="$(canon "$hand_in")" || die "lane folder $hand_in is not a folder"
plain "$checkout" && plain "$hand" || die "a path with a comma, colon, quote or backslash cannot be mounted: $checkout $hand"

# The checkout is never the home folder, a folder above it, ~/repos (which holds every client repository) or a folder above that, and never touches
# the folders that hold sign-ins and keys.
[ "$checkout" != / ] || die "refusing the checkout /"
under "$home_real" "$checkout" && die "refusing the checkout $checkout: it is the home folder or a folder above it"
under "$home_real/repos" "$checkout" && die "refusing the checkout $checkout: it is ~/repos or a folder above it, which holds client repositories"
for d in .ssh .config .gnupg .aws .docker .claude .codex .copilot .local .npm-global .nvm; do
  related "$checkout" "$home_real/$d" && die "refusing the checkout $checkout: it touches ~/$d"
done
# The lane folder is strictly inside ~/.claude/state/lanes/ (the one place under ~/.claude the container may write).
case "$hand" in "$home_real/.claude/state/lanes/"?*) ;; *) die "refusing the lane folder $hand: it must be inside ~/.claude/state/lanes/" ;; esac
under "$hand" "$checkout" && die "refusing: the lane folder is inside the checkout"
under "$checkout" "$hand" && die "refusing: the checkout is inside the lane folder"

command -v docker >/dev/null 2>&1 || die "docker is not installed" 96
if [ "$dry" != 1 ]; then
  timeout -k 5 10 docker info >/dev/null 2>&1 || die "the Docker engine did not answer in 10 seconds" 96
  timeout -k 5 20 docker image inspect "$IMAGE" >/dev/null 2>&1 || die "the image $IMAGE is not built on this machine; run: lane_container.sh --build" 96
fi

uid="$(id -u)"; gid="$(id -g)"
[ -n "$name" ] || name="afa-lane-$(basename "$hand" | tr -c 'A-Za-z0-9_.-' '-' | cut -c1-60)-$$"
name="$(printf '%s' "$name" | tr -c 'A-Za-z0-9_.-' '-')"

args=(run --rm --init --name "$name" --user "$uid:$gid" --network "$net"
      --read-only --cap-drop ALL --security-opt no-new-privileges
      --memory "${LANE_CONTAINER_MEM:-4g}" --pids-limit 1024
      --tmpfs "$CHOME:rw,nosuid,mode=1777,size=2g" --tmpfs "/tmp:rw,nosuid,mode=1777,size=2g"
      -e "HOME=$CHOME" -e "TMPDIR=/tmp" -e "XDG_CONFIG_HOME=$CHOME/.config" -e "XDG_DATA_HOME=$CHOME/.local/share" -e "XDG_CACHE_HOME=$CHOME/.cache"
      -w "$checkout"
      --mount "type=bind,src=$checkout,dst=$checkout"
      --mount "type=bind,src=$hand,dst=$hand")
[ -z "$lane" ] || args=(run --label "afa.lane=$lane" "${args[@]:1}")   # lane_leftovers.py removes a lane's containers by this

# The git folder of a linked worktree lives in the main checkout. Mount that .git folder only (never the main checkout's files).
gitdirs=()
if [ -f "$checkout/.git" ]; then
  gd="$(sed -n 's/^gitdir: //p' "$checkout/.git" | head -n1)"
  [ -n "$gd" ] && [ -d "$gd" ] || die "the worktree's .git file does not name a git folder"
  gd="$(canon "$gd")" || die "cannot resolve the worktree's git folder"
  common="$gd"
  if [ -f "$gd/commondir" ]; then common="$(canon "$gd/$(head -n1 "$gd/commondir")")" || die "cannot resolve the common git folder"; fi
  plain "$common" || die "the git folder path cannot be mounted: $common"
  # Only a real linked-worktree layout is accepted: <X>/.git/worktrees/<name> whose common folder is <X>/.git. A .git file pointing at any other
  # folder (one the engine could have written) is refused, because host git would run its hooks and config.
  [ "$(basename "$common")" = .git ] || die "the worktree's common git folder is not a .git folder: $common"
  case "$gd" in "$common"/worktrees/*) ;; *) die "the worktree's git folder is not under $common/worktrees" ;; esac
  under "$home_real" "$common" && die "refusing the git folder $common"
  if ! under "$common" "$checkout"; then
    args+=(--mount "type=bind,src=$common,dst=$common"); gitdirs+=("$common")
  fi
  # The worktree's own .git file stays read-only so the engine cannot point it at a git folder it wrote. Inside the shared git folder the other
  # worktrees' folders go read-only (a rewritten commondir, gitdir or config.worktree there would steer host git later); this worktree's own folder
  # goes back read-write on top (HEAD, index and logs change when it commits) with its three pointer/config files read-only again. A file that
  # does not exist yet gets /dev/null laid over its spot, so the engine cannot create one.
  args+=(--mount "type=bind,src=$checkout/.git,dst=$checkout/.git,readonly")
  if ! under "$common" "$checkout"; then
    [ -d "$common/worktrees" ] && args+=(--mount "type=bind,src=$common/worktrees,dst=$common/worktrees,readonly")
    args+=(--mount "type=bind,src=$gd,dst=$gd")
    for f in commondir gitdir config.worktree; do
      plain "$gd/$f" || die "the git folder path cannot be mounted: $gd/$f"
      args+=(--mount "type=bind,src=$([ -f "$gd/$f" ] && printf '%s' "$gd/$f" || printf /dev/null),dst=$gd/$f,readonly")
    done
    # A commondir file in the common folder itself would make git treat it as a linked worktree and follow the file: cover its spot too.
    for f in commondir config.worktree; do
      args+=(--mount "type=bind,src=$([ -f "$common/$f" ] && printf '%s' "$common/$f" || printf /dev/null),dst=$common/$f,readonly")
    done
  fi
elif [ -d "$checkout/.git" ]; then
  # The main checkout itself: its other worktrees' folders, commondir and config.worktree are read-only as well.
  g="$checkout/.git"
  args+=(--mount "type=bind,src=$g,dst=$g")  # a mount point cannot be renamed or replaced from inside the container
  if [ -d "$g/worktrees" ]; then args+=(--mount "type=bind,src=$g/worktrees,dst=$g/worktrees,readonly"); else args+=(--tmpfs "$g/worktrees:ro,size=4k"); fi
  for f in commondir config.worktree; do
    plain "$g/$f" || die "the git folder path cannot be mounted: $g/$f"
    args+=(--mount "type=bind,src=$([ -f "$g/$f" ] && printf '%s' "$g/$f" || printf /dev/null),dst=$g/$f,readonly")
  done
  gitdirs+=("$g")
fi
for g in ${gitdirs[@]+"${gitdirs[@]}"}; do
  # Hooks and config are never writable, even when the folder does not exist yet (an empty read-only tmpfs goes over it).
  if [ -d "$g/hooks" ]; then args+=(--mount "type=bind,src=$g/hooks,dst=$g/hooks,readonly"); else args+=(--tmpfs "$g/hooks:ro,size=4k"); fi
  [ -f "$g/config" ] && args+=(--mount "type=bind,src=$g/config,dst=$g/config,readonly")
  # A submodule's git folder holds its own hooks and config that host git would run: modules/ is read-only too (an empty read-only tmpfs when absent).
  if [ -d "$g/modules" ]; then args+=(--mount "type=bind,src=$g/modules,dst=$g/modules,readonly"); else args+=(--tmpfs "$g/modules:ro,size=4k"); fi
done

# Settings files inside the worktree: an empty file over each file, an empty read-only tmpfs over each folder. If the list cannot be read the run does
# not start.
masks=0
if [ "${LANE_CONTAINER_NO_MASK:-0}" != 1 ]; then
  lsp="$SELF_DIR/lane_secret_paths.py"; [ -f "$lsp" ] || lsp="$HOME/.claude/scripts/lane_secret_paths.py"
  [ -f "$lsp" ] || die "lane_secret_paths.py not found: the settings files in the worktree cannot be listed"
  hidelist="$(python3 -I "$lsp" hide "$checkout" | tr '\0' '\n'; exit "${PIPESTATUS[0]}")" || die "lane_secret_paths.py could not list the settings files in $checkout"
  while IFS= read -r ent; do
    [ -n "$ent" ] || continue
    p="${ent#?}"
    plain "$p" || die "a settings file name that cannot be mounted: refusing the run"
    case "${ent:0:1}" in
      F) args+=(--mount "type=bind,src=/dev/null,dst=$p,readonly") ;;
      D) args+=(--tmpfs "$p:ro,size=4k") ;;
      *) die "unreadable line from lane_secret_paths.py" ;;
    esac
    masks=$((masks + 1))
    [ "$masks" -le 400 ] || die "more than 400 settings files in the worktree: refusing the run"
  done <<<"$hidelist"
fi

# Sign-in: one regular file each, read-only. Its folder inside is a small tmpfs owned by the lane's user, so the engine can still write beside it.
declare -A made_dirs=()
for a in ${auths[@]+"${auths[@]}"}; do
  src="${a%%:*}"; dst="${a#*:}"
  [ -n "$src" ] && [ -n "$dst" ] && [ "$src" != "$a" ] || die "--auth wants SRC:DEST, got something else"
  [ -f "$src" ] && [ ! -L "$src" ] || die "the sign-in $src is not a regular file"
  case "$dst" in "$CHOME/"?*) ;; *) die "a sign-in goes under $CHOME inside the container" ;; esac
  plain "$src" && plain "$dst" || die "a sign-in path that cannot be mounted"
  dd_="$(dirname "$dst")"
  if [ "$dd_" != "$CHOME" ] && [ -z "${made_dirs[$dd_]:-}" ]; then
    args+=(--tmpfs "$dd_:rw,nosuid,mode=700,uid=$uid,gid=$gid,size=256m"); made_dirs[$dd_]=1
  fi
  args+=(--mount "type=bind,src=$src,dst=$dst,readonly")
done

for e in ${envs[@]+"${envs[@]}"}; do
  [[ "$e" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || die "--env wants a variable name"
  [ -n "${!e:-}" ] && args+=(-e "$e")   # the value stays in this process's environment; docker reads it from there
done
for k in ${keys[@]+"${keys[@]}"}; do
  kn="${k%%=*}"; kf="${k#*=}"
  [[ "$kn" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && [ "$kf" != "$k" ] && [ -n "$kf" ] || die "--key wants NAME=FILE"
  if [ -f "$kf" ] && [ -s "$kf" ] && [ -r "$kf" ]; then
    export "$kn=$(cat -- "$kf")"; args+=(-e "$kn")
  fi
done
for s in ${sets[@]+"${sets[@]}"}; do
  [[ "$s" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || die "--set wants NAME=VALUE"
  args+=(-e "$s")
done

# Who the engine's commits are by: the machine's git name; the email only when it is a GitHub no-reply address (an email address never goes to a vendor).
gname="$(git config --global user.name 2>/dev/null || true)"; gmail="$(git config --global user.email 2>/dev/null || true)"
case "$gmail" in *@users.noreply.github.com) ;; *) gmail="lane@example.invalid" ;; esac
[ -n "$gname" ] || gname="lane"
args+=(-e "GIT_AUTHOR_NAME=$gname" -e "GIT_COMMITTER_NAME=$gname" -e "GIT_AUTHOR_EMAIL=$gmail" -e "GIT_COMMITTER_EMAIL=$gmail"
       -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e "GIT_CONFIG_VALUE_0=*")

args+=("$IMAGE" "$@")

if [ "$dry" = 1 ]; then
  printf 'docker'; printf ' %q' "${args[@]}"; printf '\n'
  exit 0
fi

# The scan runs before anything starts, as lane_hide_secrets.sh's does.
if [ ${#scans[@]} -gt 0 ]; then
  scan_py="$SELF_DIR/known_secrets_scan.py"; [ -f "$scan_py" ] || scan_py="$HOME/.claude/scripts/known_secrets_scan.py"
  [ -f "$scan_py" ] || die "known_secrets_scan.py not found: the prompt cannot be checked for secret values" 98
  scan_out="$(mktemp)"; scan_err="$(mktemp)"
  python3 -I "$scan_py" --strict --repos "${LANE_SCAN_REPOS:-$HOME/repos}" "${scans[@]}" >"$scan_out" 2>"$scan_err"; src=$?
  if [ "$src" = 1 ]; then cat "$scan_out" >&2; rm -f "$scan_out" "$scan_err"; die "a real secret value is in the prompt or the hand-off folder (names above); the lane is not started" 98
  elif [ "$src" != 0 ] && ! { [ "$src" = 2 ] && grep -q 'nothing to check against' "$scan_err"; }; then
    cat "$scan_err" >&2; rm -f "$scan_out" "$scan_err"; die "the secret scan could not run (exit $src); the lane is not started" 98
  fi
  rm -f "$scan_out" "$scan_err"
fi

cleanup() { timeout -k 5 20 docker rm -f "$name" >/dev/null 2>&1 || true; }
trap 'cleanup; exit 143' TERM INT HUP
timeout --foreground -k 30 "${LANE_CONTAINER_TIMEOUT:-21600}" docker "${args[@]}" </dev/null
rc=$?
cleanup
if [ ${#scrubs[@]} -gt 0 ]; then
  scrub_py="$SELF_DIR/scrub_known_secrets.py"; [ -f "$scrub_py" ] || scrub_py="$HOME/.claude/scripts/scrub_known_secrets.py"
  for f in "${scrubs[@]}"; do [ -f "$scrub_py" ] && [ -f "$f" ] && python3 -I "$scrub_py" --min-age 0 "$f" >/dev/null 2>&1; done
fi
exit "$rc"
