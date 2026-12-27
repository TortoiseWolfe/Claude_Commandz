#!/usr/bin/env bash
# run_lane_leftovers_docker.sh: the proof that lane_leftovers.py leaves nothing of a lane's on a real Docker engine, and everything of another's.
# Use when: lane_leftovers.py changed. Not part of CI (CI's test_lane_leftovers.py uses a stand-in engine).
# Two made-up lanes with a random tag each get a labelled container, an unlabelled one that mounts their temp folder, a labelled volume and a
# labelled network, under a throwaway HOME. Everything here is removed by the script under test; nothing else on the engine is named.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
tool="$here/../lane_leftovers.py"
image="${LANE_PROOF_IMAGE:-python:3.13}"
tag="$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')"
a="proof-a-$tag"; b="proof-b-$tag"
export HOME; HOME="$(mktemp -d "${TMPDIR:-/tmp}/lane-proof.XXXXXX")"
export DOCKER_CONFIG="${DOCKER_CONFIG:-$(getent passwd "$(id -u)" | cut -d: -f6)/.docker}"
unset AFA_LANE_TMP_ROOT
mkdir -p "$HOME/.claude/state/lanes"
echo 0 >"$HOME/.claude/state/lanes/.leftovers-since"
printf '2026-12-27\t%s\t/x\n2026-12-27\t%s\t/x\n' "$a" "$b" >"$HOME/.claude/state/lanes/index.tsv"
tool() { timeout 200 python3 -I "$tool" "$@"; }
dk() { timeout 100 docker "$@"; }
trap 'tool close "$a" >/dev/null; tool close "$b" >/dev/null; [ -d "$HOME/.claude" ] && rm -rf "$HOME"' EXIT

bad=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1 ($3)"; else echo "FAIL $1: expected $2, got $3"; bad=1; fi; }
count() {  # count <lane>: "<containers> <volumes> <networks> <temp entries>" of that lane
  local c v n t
  c="$(dk ps -aq --filter "name=^$1-" | wc -l)"
  v="$(dk volume ls -q --filter "label=afa.lane=$1" | wc -l)"
  n="$(dk network ls -q --filter "label=afa.lane=$1" | wc -l)"
  t="$(ls -A "$(tool path "$1")" 2>/dev/null | wc -l)"
  echo "$c $v $n $t"
}

for lane in "$a" "$b"; do
  t="$(tool tmpdir "$lane")" || exit 1
  echo x >"$t/a-file"
  dk run -d --name "$lane-labelled" --label "afa.lane=$lane" --memory 64m --cpus 0.2 "$image" sleep 600 >/dev/null || exit 1
  dk run -d --name "$lane-mounting" --memory 64m --cpus 0.2 -v "$t:/w" "$image" sleep 600 >/dev/null || exit 1
  dk volume create --label "afa.lane=$lane" "$lane-vol" >/dev/null || exit 1
  dk network create --label "afa.lane=$lane" "$lane-net" >/dev/null || exit 1
done
echo "engine reports the bind mount as: $(dk inspect -f '{{range .Mounts}}{{.Source}}{{end}}' "$a-mounting")"
check "lane A before" "2 1 1 1" "$(count "$a")"
check "lane B before" "2 1 1 1" "$(count "$b")"

printf 'keep container %s\n' "$a-labelled" >"$HOME/handoff.md"
tool recycle "$a" --handoff "$HOME/handoff.md"
check "lane A after a recycle keeps what handoff.md names" "1 0 0 0" "$(count "$a")"
check "lane B after A's recycle" "2 1 1 1" "$(count "$b")"

tool close "$a"
check "lane A after close" "0 0 0 0" "$(count "$a")"
[ -e "$(tool path "$a")" ] && { echo "FAIL lane A's temp folder is still there"; bad=1; }
check "lane B after A's close" "2 1 1 1" "$(count "$b")"
tool close "$b"
check "lane B after its own close" "0 0 0 0" "$(count "$b")"
[ "$bad" = 0 ] && echo "run_lane_leftovers_docker: PASSED" || echo "run_lane_leftovers_docker: FAILED"
exit "$bad"
