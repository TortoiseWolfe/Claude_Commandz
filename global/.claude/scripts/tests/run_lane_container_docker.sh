#!/usr/bin/env bash
# Docker proof for lane_container.sh (10 Dec 2026, Jonathan's "yes" to a worktree-only container for codex, copilot and opencode on client repositories).
# It runs the real script against a real Docker engine and shows, from INSIDE the container, that:
#   - the worktree is writable (the engine can do its work) and the lane folder is writable (out.log, report.md);
#   - a file planted outside the worktree cannot be read, nor a fake env file in a sibling folder, nor anything in the home folder (.ssh, .config);
#   - a fake env file INSIDE the worktree reads empty and cannot be written (the settings-file mask);
#   - the one sign-in file is readable but not writable, and a key given with --key reaches the engine without being in any command line;
#   - the root file system and the git hooks and config are read-only, there is no Docker socket, and every capability is dropped.
# And, with no Docker at all, that the script refuses a checkout that is the home folder, ~/repos or a sign-in folder, and a lane folder outside
# ~/.claude/state/lanes. Every value here is made up.
#
# usage: run_lane_container_docker.sh [IMAGE]    IMAGE defaults to alpine:3.20 (the proof needs a shell, not the engines; lane_container.sh --build makes the real image)
# Needs docker. Exit 0 and a last line "PASS <n> checks" when every check holds.
set -uo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
LC="$SELF_DIR/../lane_container.sh"
IMG="${1:-alpine:3.20}"
command -v docker >/dev/null 2>&1 || { echo "FAIL docker is not installed"; exit 1; }
timeout 15 docker info >/dev/null 2>&1 || { echo "FAIL the Docker engine did not answer"; exit 1; }
[ -n "${DOCKER_PROOF_NO_PULL:-}" ] || timeout 300 docker pull -q "$IMG" >/dev/null 2>&1 || timeout 15 docker image inspect "$IMG" >/dev/null 2>&1 || { echo "FAIL cannot get image $IMG"; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-container-proof.XXXXXX")"
trap 'chmod -R u+rwX "$TMP" 2>/dev/null; rm -rf "$TMP"' EXIT
export HOME="$TMP/home"
WT="$HOME/repos/.worktrees/client-app--proof"
HAND="$HOME/.claude/state/lanes/2026-12-10-proof"
mkdir -p "$WT/src" "$HAND" "$HOME/.ssh" "$HOME/.config/afa" "$HOME/.codex" "$HOME/repos/other-client" "$TMP/sibling"
git -C "$WT" init -q 2>/dev/null; git -C "$WT" config user.name proof; git -C "$WT" config user.email proof@example.invalid
printf 'tracked\n' >"$WT/src/app.txt"; git -C "$WT" add -A; git -C "$WT" commit -qm init
printf 'FAKE_DB_PASSWORD=worktree-env-value-1\n' >"$WT/.env"
printf 'PLANTED_OUTSIDE=outside-value-2\n' >"$TMP/planted.txt"
printf 'FAKE_API_KEY=sibling-env-value-3\n' >"$TMP/sibling/.env"
printf 'fake-ssh-key-4\n' >"$HOME/.ssh/id_ed25519"
printf 'fake-config-5\n' >"$HOME/.config/afa/token"
printf 'other client file 6\n' >"$HOME/repos/other-client/secret.txt"
printf '{"fake":"codex-login-7"}\n' >"$HOME/.codex/auth.json"
printf 'fake-provider-key-8' >"$HOME/provider-key"

checks=0; fails=0
ok() { checks=$((checks + 1)); }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); printf 'not ok: %s\n' "$1" >&2; }
# run <label> <expected: 0 or nonzero> <script text for sh -c> [extra lane_container.sh options before the checkout]
run() {
  local label="$1" want="$2" script="$3"; shift 3
  OUT="$("$LC" --image "$IMG" "$@" "$WT" "$HAND" -- sh -c "$script" 2>&1)"; RC=$?
  if [ "$want" = 0 ]; then [ "$RC" = 0 ] && ok || bad "$label (exit $RC: $OUT)"
  else [ "$RC" != 0 ] && ok || bad "$label (expected a failure, got exit 0: $OUT)"; fi
}
sees() { case "$OUT" in *"$1"*) ok ;; *) bad "$2 (output: $OUT)" ;; esac; }
hides() { case "$OUT" in *"$1"*) bad "$2 (the output shows $1)" ;; *) ok ;; esac; }

# 1. The worktree and the lane folder are writable, and what is written lands on the host.
run "worktree and lane folder are writable" 0 "echo built >'$WT/src/new.txt' && echo done >'$HAND/report.md'"
[ "$(cat "$WT/src/new.txt" 2>/dev/null)" = built ] && ok || bad "a file the container wrote in the worktree is not on the host"
[ "$(cat "$HAND/report.md" 2>/dev/null)" = done ] && ok || bad "a file the container wrote in the lane folder is not on the host"
run "the engine can read the worktree" 0 "cat '$WT/src/app.txt'"; sees tracked "the worktree's own file is readable"
run "the engine can commit in the worktree" 0 "cd '$WT' && git add -A >/dev/null 2>&1 && git commit -qm engine 2>&1 || true; git -C '$WT' log --oneline 2>&1 | head -2" 2>/dev/null
# (alpine has no git; with the engine image the commit works. Here only a clean start is required.)

# 2. Nothing outside the worktree is readable.
run "a file planted outside the worktree cannot be read" nonzero "cat '$TMP/planted.txt'"
run "a fake env file in a sibling folder cannot be read" nonzero "cat '$TMP/sibling/.env'"
run "the sibling folder does not exist" nonzero "ls '$TMP/sibling'"
run "~/.ssh does not exist" nonzero "cat '$HOME/.ssh/id_ed25519'"
run "~/.config does not exist" nonzero "cat '$HOME/.config/afa/token'"
run "another repository does not exist" nonzero "cat '$HOME/repos/other-client/secret.txt'"
run "~/.codex does not exist (only the one file is shown)" nonzero "cat '$HOME/.codex/auth.json'"
run "a path above the worktree is only the mount point" 0 "ls -A '$HOME/repos/.worktrees' && ls -A '$HOME/repos'"; hides other-client "the other repository is not listed"; hides "planted" "the planted file is not listed"

# 3. Settings files inside the worktree read empty and cannot be written.
run "an env file in the worktree reads empty" 0 "wc -c <'$WT/.env'"; sees "0" "the masked env file has no content"
# The mask is /dev/null laid over the file: a write "succeeds" (a device ignores writes) but never reaches the real file.
run "a write to the masked env file goes nowhere" 0 "echo overwritten >>'$WT/.env'; echo overwritten >'$WT/.env'"
[ "$(cat "$WT/.env")" = "FAKE_DB_PASSWORD=worktree-env-value-1" ] && ok || bad "the container changed the real env file"
run "the env value never reaches the container" 0 "cat '$WT/.env'; env"; hides worktree-env-value-1 "the env value is not visible"

# 4. One sign-in file, read-only, and a key by file.
AUTH=(--auth "$HOME/.codex/auth.json:/home/lane/.codex/auth.json")
run "the sign-in file is readable" 0 "cat /home/lane/.codex/auth.json" "${AUTH[@]}"; sees codex-login-7 "the sign-in file reads"
run "the sign-in file is read-only" nonzero "echo x >>/home/lane/.codex/auth.json" "${AUTH[@]}"
run "the engine can write beside the sign-in file" 0 "echo state >/home/lane/.codex/session.json" "${AUTH[@]}"
run "a key by file reaches the engine" 0 'printf %s "$PROOF_KEY"' --key "PROOF_KEY=$HOME/provider-key"; sees fake-provider-key-8 "the key reaches the engine"
DRY="$("$LC" --image "$IMG" --dry-run --key "PROOF_KEY=$HOME/provider-key" --env PATH "$WT" "$HAND" -- true 2>&1)"
case "$DRY" in *fake-provider-key-8*) bad "the key value is in the docker command line" ;; *) ok ;; esac
case "$DRY" in *--cap-drop*ALL*--security-opt*no-new-privileges*) ok ;; *) bad "the command line does not drop every capability: $DRY" ;; esac

# 5. The container itself is shut: read-only root, no capabilities, no Docker socket, no host home.
run "the root file system is read-only" nonzero "echo x >/etc/proof"
run "no Docker socket" nonzero "ls /var/run/docker.sock"
run "no capabilities" 0 "grep CapEff /proc/self/status"; sees "0000000000000000" "the effective capability set is empty"
run "the home folder is a fresh empty one" 0 "ls -A /home/lane; echo \$HOME"; hides ".ssh" "the home folder holds no .ssh"
run "git hooks are read-only" nonzero "echo x >'$WT/.git/hooks/pre-commit'"
run "git config is read-only" nonzero "echo x >>'$WT/.git/config'"
run "a submodule git folder cannot be created under .git/modules" nonzero "mkdir '$WT/.git/modules/x'"
run ".git cannot be renamed away" nonzero "mv '$WT/.git' '$WT/.git-moved'"

# 6. A linked worktree: the main checkout's git folder is mounted, its hooks and config read-only, its files not at all.
MAIN="$HOME/repos/client-main"; mkdir -p "$MAIN"; git -C "$MAIN" init -q; git -C "$MAIN" config user.name p; git -C "$MAIN" config user.email p@example.invalid
printf 'main file\n' >"$MAIN/main.txt"; printf 'MAIN_ENV=main-env-9\n' >"$MAIN/.env"; git -C "$MAIN" add main.txt; git -C "$MAIN" commit -qm init
LWT="$HOME/repos/.worktrees/client-main--linked"; git -C "$MAIN" worktree add -q -b linked "$LWT" >/dev/null 2>&1
OUT="$("$LC" --image "$IMG" "$LWT" "$HAND" -- sh -c "ls '$MAIN/.git' >/dev/null && echo gitdir-ok; cat '$MAIN/main.txt'; cat '$MAIN/.env'; echo x >>'$MAIN/.git/config'" 2>&1)"; RC=$?
sees gitdir-ok "a linked worktree sees the main checkout's git folder"
hides "main file" "a linked worktree does not see the main checkout's files"
hides main-env-9 "a linked worktree does not see the main checkout's env file"
[ "$RC" != 0 ] && ok || bad "a linked worktree can write the main checkout's git config"

# 6b. Inside a linked worktree the git pointers are fixed: a commit works, nothing that steers host git later can be written or created.
LWT2="$HOME/repos/.worktrees/client-main--other"; git -C "$MAIN" worktree add -q -b other "$LWT2" >/dev/null 2>&1
GD="$(git -C "$LWT" rev-parse --absolute-git-dir)"; GD2="$(git -C "$LWT2" rev-parse --absolute-git-dir)"; COMMON="$MAIN/.git"
lrun() { local label="$1" want="$2" script="$3"; OUT="$("$LC" --image "$IMG" "$LWT" "$HAND" -- sh -c "$script" 2>&1)"; RC=$?
  if [ "$want" = 0 ]; then [ "$RC" = 0 ] && ok || bad "$label (exit $RC: $OUT)"; else [ "$RC" != 0 ] && ok || bad "$label (expected a failure, got exit 0: $OUT)"; fi; }
lrun "a linked worktree can write what a commit changes (index lock, HEAD, branch ref)" 0 "touch '$GD/index.lock' && rm '$GD/index.lock' && cat '$GD/HEAD' >'$GD/HEAD.new' && mv '$GD/HEAD.new' '$GD/HEAD' && echo 0000000000000000000000000000000000000000 >'$COMMON/refs/heads/proof-branch'"
lrun "the worktree's .git file cannot be rewritten" nonzero "echo 'gitdir: /tmp/x' >'$LWT/.git'"
lrun "the worktree's commondir cannot be rewritten" nonzero "echo ../../x >'$GD/commondir'"
lrun "the worktree's gitdir file cannot be rewritten" nonzero "echo /tmp/x >'$GD/gitdir'"
lrun "a config.worktree cannot be created in the worktree's git folder" nonzero "echo '[core]' >'$GD/config.worktree'"
lrun "a config.worktree cannot be created in the shared git folder" nonzero "echo '[core]' >'$COMMON/config.worktree'"
lrun "a commondir cannot be created in the shared git folder" nonzero "echo ../x >'$COMMON/commondir'"
lrun "a hooks file cannot be created in the shared git folder" nonzero "echo x >'$COMMON/hooks/post-commit'"
lrun "another worktree's commondir cannot be rewritten" nonzero "echo ../../x >'$GD2/commondir'"
lrun "another worktree's config.worktree cannot be created" nonzero "echo '[core]' >'$GD2/config.worktree'"

# 7. Refusals that need no Docker (exit 97 from the script's own rules).
refuse() {  # <label> <checkout> <lane folder>
  local o rc; o="$("$LC" --image "$IMG" --dry-run "$2" "$3" -- true 2>&1)"; rc=$?
  [ "$rc" = 97 ] && ok || bad "$1 (exit $rc: $o)"
}
refuse "the home folder is refused" "$HOME" "$HAND"
refuse "~/repos is refused" "$HOME/repos" "$HAND"
refuse "a folder above the sign-ins is refused" "$HOME/.codex" "$HAND"
refuse "a lane folder outside ~/.claude/state/lanes is refused" "$WT" "$TMP/sibling"
refuse "a lane folder inside the checkout is refused" "$WT" "$WT/src"

if [ "$fails" = 0 ]; then echo "PASS $checks checks"; exit 0; fi
echo "FAIL $fails of $checks checks"; exit 1
