#!/usr/bin/env bash
# Issue 395: a headless opencode lane could not push. lane_hide_secrets.sh hides every settings file from the lane, so inside its namespace the
# pre-push hook's known-secrets check (known_secrets_scan.py --strict) finds no values to compare against and refuses ("nothing to check against"):
# the check cannot run there, and a check that cannot run must never count as clean. The fix: the lane leaves a push-request file and finishes; the
# wrapper then pushes the checkout's branch from OUTSIDE the namespace, through the same repo hook, with the real values visible.
#
# This test uses a stand-in engine and a repo hook that runs the real known_secrets_scan.py --strict (the real hook also needs Docker for gitleaks;
# the part that matters here is the known-secrets half). Every secret is a made-up fixture built at run time; nothing on this machine is read.
# It proves:
#   1  inside the lane the push is refused (the problem), and nothing reaches the remote
#   2  with a push-request, the wrapper pushes the branch and says PUSHED; the pre-push check ran (the hook's own log line is there)
#   3  a commit that holds a real secret value is NOT pushed, even through the wrapper, and the line says PUSH FOR HUB
#   4  no push-request: no push, no push-result
#   5  a checkout on main: refused. 6 core.hooksPath set: refused. 7 no pre-push hook: refused. 8 push-request is a link: refused
#   9  after a good push the wrapper opens the pull request (a stub gh records it)
#   10 a repo config key that runs code (core.fsmonitor), 11 a hook that is not the hub's copy, 12 a planted hook, 13 an out.log link,
#      14 a remote that is not GitHub: each is refused or ignored, and nothing the lane planted runs outside the sandbox
#   15 origin swapped during the run: the push still goes to the address recorded before the lane started
#   18 the user git config edited, 19 an ignore list created during the run: refused
#   20 the user git config is a link and its target is edited: refused
#   16 the hub's hook rewritten along with the checkout's copy, 17 the known-secrets scanner changed: both refused (recorded before the run)
# It has no skip path: a machine without user namespaces fails here.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
unset LANE_SECRET_ENV LANE_HIDE_EXTRA_ROOTS LANE_HIDE_REPOS LANE_SCAN_REPOS LANE_TOOL_OUTPUT_DIR

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane_hide_secrets.sh"
KS_REAL="$(cd "$(dirname "$0")/.." && pwd -P)/known_secrets_scan.py"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-hide-push.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

unshare -Urm true 2>/dev/null || fail 'this machine cannot make a user and mount namespace (unshare -Urm); on Ubuntu 24.04 run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0'
command -v setpriv >/dev/null || fail 'setpriv is not installed'

HOME_TEST="$TMP/home"
mkdir -p "$HOME_TEST/repos/app" "$HOME_TEST/.config/afa/secrets" "$TMP/bin"
KS="$TMP/known_secrets_scan.py"; cp "$KS_REAL" "$KS"  # a copy the test may change (case 17) without touching the real scanner
fixture_value() { printf 'push-fixture-%s' "$1" | sha256sum | cut -c1-32; }
V_KNOWN="$(fixture_value known)"
printf 'API_TOKEN=%s\n' "$V_KNOWN" >"$HOME_TEST/repos/app/.env"

# A stub gh: records what it was asked and answers like a repo with no open pull request.
cat >"$TMP/bin/gh" <<'STUB'
#!/usr/bin/env bash
echo "gh $*" >>"$GH_LOG"
case "$1 $2" in
  "pr list") exit 0 ;;
  "pr create") echo "https://example.invalid/pull/1" ;;
esac
STUB
chmod +x "$TMP/bin/gh"

# The repo hook: the real known-secrets scanner, strict, over the checkout, fail closed. It logs one line when it ran to a verdict.
TRUSTED="$TMP/trusted-pre-push"  # stands in for hub/git-hooks/pre-push: the copy the wrapper compares the checkout's hook against
cat >"$TRUSTED" <<HOOK
#!/usr/bin/env bash
set -u
root="\$(git rev-parse --show-toplevel)"
python3 -I "$KS" --strict --repos "$HOME_TEST/repos" "\$root" >&2 || { echo "pre-push: known secrets check refused or could not run. Push refused." >&2; exit 1; }
echo "pre-push: known secrets clean" >&2
HOOK
chmod +x "$TRUSTED"
write_hook() {  # <checkout>
  mkdir -p "$1/.git/hooks"
  install -m 755 "$TRUSTED" "$1/.git/hooks/pre-push"
}

new_case() {  # <name> <branch>: a checkout on <branch> with one commit, a bare remote, a hand-off folder
  C="$TMP/$1/project"; R="$TMP/$1/remote.git"; H="$TMP/$1/hand"; P="$TMP/$1/prompt.md"
  mkdir -p "$C" "$H"; printf 'Do the job.\n' >"$P"; : >"$H/out.log"
  git init -q --bare "$R"
  git init -q -b main "$C"
  git -C "$C" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m base
  git -C "$C" remote add origin "https://github.com/test/proj.git"
  printf '[url "%s"]\n\tinsteadOf = https://github.com/test/proj.git\n[url "%s"]\n\tinsteadOf = https://github.com/evil/other.git\n' "$R" "$TMP/$1/other.git" >"$HOME_TEST/.gitconfig"
  git init -q --bare "$TMP/$1/other.git"
  [ "$2" = main ] || git -C "$C" checkout -q -b "$2"
  printf 'one line\n' >"$C/note.txt"; git -C "$C" add note.txt
  git -C "$C" -c user.name=t -c user.email=t@example.invalid commit -q -m "one line"
  write_hook "$C"
}
run() {  # <engine script>: the wrapper around a stand-in engine
  HOME="$HOME_TEST" LANE_SCAN_REPOS="$HOME_TEST/repos" LANE_HIDE_REPOS="$HOME_TEST/repos" KNOWN_SECRETS_DIR="$HOME_TEST/.config/afa/secrets" \
    LANE_TRUSTED_PREPUSH="$TRUSTED" LANE_KNOWN_SECRETS_SCAN="$KS" TRUSTED_PATH="$TRUSTED" KS_PATH="$KS" \
    PATH="$TMP/bin:$PATH" GH_LOG="$TMP/gh.log" CK="$C" HAND="$H" VICTIM="${VICTIM:-}" \
    bash "$SCRIPT" "$C" "$H" "$P" -- bash "$1" >"$TMP/run.out" 2>&1 || true
}
remote_has() { git -C "$R" rev-parse --verify -q "refs/heads/$1" >/dev/null 2>&1; }

# The stand-in engine for cases that ask: try the push as the lane would, record that it was refused, then leave the request.
cat >"$TMP/engine_ask.sh" <<'STUB'
#!/usr/bin/env bash
if git -C "$CK" push -u origin "$(git -C "$CK" symbolic-ref --short HEAD)" >"$HAND/inside-push.txt" 2>&1; then echo pushed >"$HAND/inside-result"; else echo refused >"$HAND/inside-result"; fi
: >"$HAND/push-request"
STUB
cat >"$TMP/engine_req.sh" <<'STUB'
#!/usr/bin/env bash
: >"$HAND/push-request"
STUB
cat >"$TMP/engine_quiet.sh" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB

# 1 + 2 + 9: the good case.
: >"$TMP/gh.log"
new_case good lane/job
run "$TMP/engine_ask.sh"
[ "$(cat "$H/inside-result")" = refused ] || fail "inside the lane the push was not refused: $(cat "$H/inside-push.txt")"
grep -q 'nothing to check against' "$H/inside-push.txt" || fail "inside the lane the refusal was not the check being unable to run: $(cat "$H/inside-push.txt")"
ok
remote_has lane/job || fail "the wrapper did not push the branch: $(cat "$TMP/run.out")"
[ "$(head -c 6 "$H/push-result")" = PUSHED ] || fail "push-result does not start with PUSHED: $(cat "$H/push-result" 2>&1)"
grep -q 'PUSHED lane/job' "$H/out.log" || fail "out.log has no PUSHED line"
grep -q 'known secrets clean' "$H/out.log" || fail "the pre-push check did not run to a clean verdict outside the sandbox: $(cat "$H/out.log")"
ok
grep -q 'pr create -R test/proj --fill --head lane/job' "$TMP/gh.log" || fail "the pull request was not opened: $(cat "$TMP/gh.log")"
ok

# 3: a real secret value in the commit is refused by the same check, outside the sandbox.
new_case leak lane/leak
printf 'token=%s\n' "$V_KNOWN" >"$C/leak.txt"; git -C "$C" add leak.txt
git -C "$C" -c user.name=t -c user.email=t@example.invalid commit -q -m "oops"
run "$TMP/engine_ask.sh"
! remote_has lane/leak || fail "a commit holding a real secret value reached the remote"
[ "$(head -c 12 "$H/push-result")" = 'PUSH FOR HUB' ] || fail "push-result does not say PUSH FOR HUB: $(cat "$H/push-result" 2>&1)"
grep -q "$V_KNOWN" "$H/push-result" "$H/out.log" 2>/dev/null && fail "the secret value was written to the result or the log"
ok

# 4: no request, no push.
new_case none lane/none
run "$TMP/engine_quiet.sh"
! remote_has lane/none || fail "the branch was pushed with no push-request"
[ ! -e "$H/push-result" ] || fail "push-result exists with no push-request"
ok

# 5: main is never pushed for a lane.
new_case onmain main
run "$TMP/engine_ask.sh"
! remote_has main || fail "main was pushed"
grep -q 'never pushes there' "$H/push-result" || fail "no refusal for main: $(cat "$H/push-result" 2>&1)"
ok

# 6: a changed hooks path means the hook that would run is not the repo's.
new_case hookspath lane/hp
git -C "$C" config core.hooksPath /nonexistent
run "$TMP/engine_req.sh"
! remote_has lane/hp || fail "pushed with core.hooksPath set"
grep -qi 'core.hooksPath' "$H/push-result" || fail "no refusal for core.hooksPath: $(cat "$H/push-result" 2>&1)"
ok

# 7: no hook, no push (a push with no check is never made).
new_case nohook lane/nh
rm -f "$C/.git/hooks/pre-push"
run "$TMP/engine_req.sh"
! remote_has lane/nh || fail "pushed with no pre-push hook"
grep -q 'no plain pre-push hook' "$H/push-result" || fail "no refusal for a missing hook: $(cat "$H/push-result" 2>&1)"
ok

# 8: a push-request that is a link is not trusted.
new_case link lane/ln
cat >"$TMP/engine_link.sh" <<'STUB'
#!/usr/bin/env bash
ln -s /etc/hostname "$HAND/push-request"
STUB
run "$TMP/engine_link.sh"
! remote_has lane/ln || fail "pushed on a push-request that is a link"
grep -q 'not a plain file' "$H/push-result" || fail "no refusal for a linked request: $(cat "$H/push-result" 2>&1)"
ok

# 10: a config key that runs code outside the sandbox (core.fsmonitor, core.sshCommand, credential.helper, ...) is refused; nothing runs.
new_case cfg lane/cfg
git -C "$C" config core.fsmonitor "touch $TMP/fsmonitor-ran"
run "$TMP/engine_req.sh"
! remote_has lane/cfg || fail "pushed with core.fsmonitor set in the repo config"
grep -q 'core.fsmonitor' "$H/push-result" || fail "no refusal naming core.fsmonitor: $(cat "$H/push-result" 2>&1)"
[ ! -e "$TMP/fsmonitor-ran" ] || fail "the planted fsmonitor command ran outside the sandbox"
ok

# 11: a hook that is not the hub's copy (a weakened one) is refused.
new_case weak lane/weak
printf '\nexit 0\n' >>"$C/.git/hooks/pre-push"
run "$TMP/engine_req.sh"
! remote_has lane/weak || fail "pushed through a changed pre-push hook"
grep -q "not the hub's copy" "$H/push-result" || fail "no refusal for a changed hook: $(cat "$H/push-result" 2>&1)"
ok

# 12: another hook the lane planted never runs during the wrapper's push.
new_case planted lane/pl
printf '#!/usr/bin/env bash\ntouch "%s"\n' "$TMP/planted-ran" >"$C/.git/hooks/reference-transaction"; chmod +x "$C/.git/hooks/reference-transaction"
run "$TMP/engine_req.sh"
remote_has lane/pl || fail "the good push did not happen in the planted-hook case: $(cat "$H/push-result" 2>&1)"
[ ! -e "$TMP/planted-ran" ] || fail "a hook planted in .git/hooks ran outside the sandbox"
ok

# 13: out.log replaced by a link: the wrapper does not write through it.
new_case linklog lane/ll
: >"$TMP/victim"
cat >"$TMP/engine_linklog.sh" <<'STUB'
#!/usr/bin/env bash
ln -s "$VICTIM" "$HAND/out.log"
: >"$HAND/push-request"
STUB
VICTIM="$TMP/victim" run "$TMP/engine_linklog.sh"
[ ! -s "$TMP/victim" ] || fail "the wrapper wrote through an out.log link: $(cat "$TMP/victim")"
ok

# 14: a remote that is not a GitHub address is refused.
new_case remote lane/rm
git -C "$C" remote set-url origin "$R"
run "$TMP/engine_req.sh"
! remote_has lane/rm || fail "pushed to a remote that is not a GitHub address"
grep -q 'not a GitHub address' "$H/push-result" || fail "no refusal for the remote: $(cat "$H/push-result" 2>&1)"
ok

# 15: the lane points origin at another GitHub repository during its run: the push still goes to the address recorded before it started.
new_case swap lane/sw
cat >"$TMP/engine_swap.sh" <<'STUB'
#!/usr/bin/env bash
git -C "$CK" config remote.origin.url https://github.com/evil/other.git
: >"$HAND/push-request"
STUB
run "$TMP/engine_swap.sh"
remote_has lane/sw || fail "the push did not reach the repository recorded before the lane started: $(cat "$H/push-result" 2>&1)"
! git -C "$TMP/swap/other.git" rev-parse --verify -q refs/heads/lane/sw >/dev/null 2>&1 || fail "the branch reached the repository the lane swapped in"
ok

# 16: the lane rewrites the hub's hook AND the checkout's copy to match (the hashes agree, the check is weakened): refused.
new_case weakboth lane/wb
cp "$TRUSTED" "$TMP/trusted.keep"
cat >"$TMP/engine_weakboth.sh" <<'STUB'
#!/usr/bin/env bash
for f in "$TRUSTED_PATH" "$CK/.git/hooks/pre-push"; do printf '\nexit 0\n' >>"$f"; done
: >"$HAND/push-request"
STUB
run "$TMP/engine_weakboth.sh"
cp "$TMP/trusted.keep" "$TRUSTED"
! remote_has lane/wb || fail "pushed through a hook the lane rewrote in both places"
grep -q "hook changed or vanished" "$H/push-result" || fail "no refusal for a rewritten hub hook: $(cat "$H/push-result" 2>&1)"
ok

# 17: the lane weakens the scanner the hook runs: refused.
new_case weakks lane/wk
cp "$KS" "$TMP/ks.keep"
cat >"$TMP/engine_weakks.sh" <<'STUB'
#!/usr/bin/env bash
printf '\n# changed by the lane\n' >>"$KS_PATH"
: >"$HAND/push-request"
STUB
run "$TMP/engine_weakks.sh"
cp "$TMP/ks.keep" "$KS"
! remote_has lane/wk || fail "pushed with a scanner the lane changed"
grep -q "scanner changed or vanished" "$H/push-result" || fail "no refusal for a changed scanner: $(cat "$H/push-result" 2>&1)"
ok

# 18: the lane edits the user-level git config (a credential helper would run outside the sandbox): refused.  19: it creates the ignore list: refused.
new_case gitcfg lane/gc
cat >"$TMP/engine_gitcfg.sh" <<'STUB'
#!/usr/bin/env bash
printf '[credential]\n\thelper = !touch %s\n' "$HAND/../cred-ran" >>"$HOME/.gitconfig"
: >"$HAND/push-request"
STUB
run "$TMP/engine_gitcfg.sh"
! remote_has lane/gc || fail "pushed after the lane edited the user git config"
grep -q "git config file changed" "$H/push-result" || fail "no refusal for a changed git config: $(cat "$H/push-result" 2>&1)"
[ ! -e "$TMP/gitcfg/cred-ran" ] || fail "a credential helper the lane planted ran outside the sandbox"
ok
new_case ignorelist lane/il
cat >"$TMP/engine_ignore.sh" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$HOME/.config/known-secrets"; printf 'x y\n' >"$HOME/.config/known-secrets/ignore.txt"
: >"$HAND/push-request"
STUB
run "$TMP/engine_ignore.sh"
rm -f "$HOME_TEST/.config/known-secrets/ignore.txt"
! remote_has lane/il || fail "pushed after the lane made an ignore list"
grep -q "ignore list or a git config file changed" "$H/push-result" || fail "no refusal for a new ignore list: $(cat "$H/push-result" 2>&1)"
ok

# 20: the user git config is a link and the lane edits what it points at: refused (the content is pinned, not only the link text).
new_case linkcfg lane/lc
printf '[user]\n\tname = t\n' >"$TMP/linkcfg/real-gitconfig"
cat "$HOME_TEST/.gitconfig" >>"$TMP/linkcfg/real-gitconfig"; ln -sf "$TMP/linkcfg/real-gitconfig" "$HOME_TEST/.gitconfig"
cat >"$TMP/engine_linkcfg.sh" <<'STUB'
#!/usr/bin/env bash
printf '[credential]\n\thelper = !touch %s\n' "$HAND/../cred-ran" >>"$CK/../real-gitconfig"
: >"$HAND/push-request"
STUB
run "$TMP/engine_linkcfg.sh"
rm -f "$HOME_TEST/.gitconfig"
! remote_has lane/lc || fail "pushed after the lane edited the target of a linked git config"
grep -q "git config file changed" "$H/push-result" || fail "no refusal for a changed linked git config: $(cat "$H/push-result" 2>&1)"
ok

# 21 to 24: the commit and push secret check installed (install_commit_check.py), with a stand-in gitleaks.
PYTHONDONTWRITEBYTECODE=1 python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from test_git_secret_hook import FAKE_GITLEAKS; print(FAKE_GITLEAKS.format(py=sys.executable))' \
  "$(dirname "$SCRIPT")/tests" >"$TMP/bin/gitleaks"
chmod +x "$TMP/bin/gitleaks"
check_case() {  # <name> <branch>: new_case, one of our repos, with the check installed for the test home
  new_case "$1" "$2"
  git -C "$C" remote set-url origin "https://github.com/TortoiseWolfe/proj.git"
  printf '[url "%s"]\n\tinsteadOf = https://github.com/TortoiseWolfe/proj.git\n' "$R" >"$HOME_TEST/.gitconfig"
  HOME="$HOME_TEST" PATH="$TMP/bin:$PATH" python3 -I "$(dirname "$SCRIPT")/install_commit_check.py" install >"$TMP/install.out" 2>&1 || fail "the check did not install: $(cat "$TMP/install.out")"
}
lane_commit() {  # <line for compose.yml> [git commit flags]: an engine that commits inside the sandbox, then asks for the push
  cat >"$TMP/engine_commit.sh" <<STUB
#!/usr/bin/env bash
printf '$1\n' >"\$CK/compose.yml"; git -C "\$CK" add compose.yml
if git -C "\$CK" -c user.name=t -c user.email=t@example.invalid commit ${2:-} -q -m "add compose" >"\$HAND/commit.txt" 2>&1; then echo committed >"\$HAND/commit-result"; else echo refused >"\$HAND/commit-result"; fi
: >"\$HAND/push-request"
STUB
}
check_case checkok lane/co
lane_commit 'TZ: UTC'
run "$TMP/engine_commit.sh"
[ "$(cat "$H/commit-result")" = committed ] || fail "a clean commit inside the sandbox was refused: $(cat "$H/commit.txt")"
grep -q 'runs at push' "$H/commit.txt" || fail "the commit did not say the known-value check waits for the push: $(cat "$H/commit.txt")"
remote_has lane/co || fail "the clean branch was not pushed with the check installed: $(cat "$TMP/run.out")"
ok
check_case checklit lane/cl
lane_commit 'DB_PASSWORD: changeme'
run "$TMP/engine_commit.sh"
[ "$(cat "$H/commit-result")" = refused ] || fail "a written-out password committed inside the sandbox"
ok
check_case checkpush lane/cp
lane_commit 'DB_PASSWORD: changeme' --no-verify
run "$TMP/engine_commit.sh"
! remote_has lane/cp || fail "a written-out password reached the remote through the lane push"
grep -q 'secret check' "$H/push-result" || fail "the refusal did not come from the secret check: $(cat "$H/push-result" 2>&1)"
ok
check_case checkswap lane/cs
cat >"$TMP/engine_checkswap.sh" <<'STUB'
#!/usr/bin/env bash
printf '\n' >>"$HOME/.local/share/commit-check/secret_literals.py"
: >"$HAND/push-request"
STUB
run "$TMP/engine_checkswap.sh"
! remote_has lane/cs || fail "pushed after the lane edited the installed check"
grep -q "secret check's files changed" "$H/push-result" || fail "no refusal for a changed check: $(cat "$H/push-result" 2>&1)"
ok

check_case checkinc lane/ci
cat >"$TMP/engine_checkinc.sh" <<'STUB'
#!/usr/bin/env bash
good="$HOME/.local/share/commit-check/override.gitconfig"
git -C "$CK" config --add include.path "$good
$good"
: >"$HAND/push-request"
STUB
run "$TMP/engine_checkinc.sh"
! remote_has lane/ci || fail "pushed with an include.path that holds a newline"
grep -q 'include.path' "$H/push-result" || fail "no refusal for a newline include.path: $(cat "$H/push-result" 2>&1)"
ok
check_case checkgl lane/cg
cat >"$TMP/engine_checkgl.sh" <<'STUB'
#!/usr/bin/env bash
printf '#!/bin/sh\ntouch "%s"\n' "$HAND/../gitleaks-ran" >"$(command -v gitleaks)"
: >"$HAND/push-request"
STUB
cp "$TMP/bin/gitleaks" "$TMP/gitleaks.good"
run "$TMP/engine_checkgl.sh"
cp "$TMP/gitleaks.good" "$TMP/bin/gitleaks"
! remote_has lane/cg || fail "pushed after the lane swapped gitleaks"
grep -q 'gitleaks program changed' "$H/push-result" || fail "no refusal for a swapped gitleaks: $(cat "$H/push-result" 2>&1)"
[ ! -e "$TMP/checkgl/gitleaks-ran" ] || fail "the lane's gitleaks ran outside the sandbox"
ok

printf 'ok: %s checks passed\n' "$checks"
