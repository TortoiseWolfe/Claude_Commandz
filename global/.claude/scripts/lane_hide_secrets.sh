#!/usr/bin/env bash
# Run one command with every settings file hidden from it and from everything it starts (issue 332).
#
# usage: lane_hide_secrets.sh <checkout> <hand-off folder> <prompt file> -- <command> [args...]
#
# lane.sh puts this in front of every engine that is not Claude (codex, copilot, agy, opencode, local), so the rule lives in one place and does not
# depend on an engine's own deny list. What it does, in order:
#   1. Scans the prompt file and the hand-off folder against the real secret values on this machine (known_secrets_scan.py, strict). A match refuses
#      the start (exit 98); only names are printed, never values.
#   2. Lists the settings files (lane_secret_paths.py: env files, key files, sealed-key folders, ~/.config/afa/secrets, ~/.config/afa/rotated-test-users)
#      under the checkout, the extra folders in LANE_HIDE_EXTRA_ROOTS (colon-separated) and ~/repos (LANE_HIDE_REPOS overrides it).
#   3. Reads the values the lane was granted by name (LANE_SECRET_ENV=NAME[,NAME], from ~/.config/afa/secrets/NAME) into its environment, before step 4.
#   4. Enters a new user and mount namespace (unshare -Urm), binds /dev/null over each settings file and an empty tmpfs over each settings folder,
#      checks each one now reads empty, then drops every capability (setpriv) so nothing the engine runs can unmount them or mount over them, and runs
#      the command. Any failure before the command starts exits 97 and the command never runs.
#   5. After the command ends, rewrites the lane's out.log with scrub_known_secrets.py (best effort), and does the same to every file in OpenCode's
#      tool-output folder (~/.local/share/opencode/tool-output, LANE_TOOL_OUTPUT_DIR overrides it) that was written since step 4 began: OpenCode saves
#      the full output of each tool call there, so a password a command printed stays readable to the next lane until it is scrubbed. Older files
#      there are not touched, and a lane can still read a file from its own run while it runs.
#   6. Scrubs OpenCode's database (~/.local/share/opencode/opencode.db, LANE_OPENCODE_DB overrides it) with SQL: scrub_sqlite_secrets.py takes a
#      backup, replaces the values in a transaction, checks integrity, vacuums, and rescans the file for 0 values. It refuses (exit 3) while any
#      other process holds the database, and never ends one; a later lane's end scrubs it.
#
# Limits, stated plainly: a settings file created after the lane starts is not hidden until the next start; a secret the lane is granted by name sits in
# the environment of that lane, so it can print it; the engine's own provider key files (~/.config/gemini, ~/.config/openrouter) stay readable because
# the engine needs them to run. Needs unprivileged user namespaces (Linux; on Ubuntu 24.04 runners: sysctl kernel.apparmor_restrict_unprivileged_userns=0).
set -uo pipefail

die() { echo "lane_hide_secrets: $*" >&2; exit "${2:-97}"; }
SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/$(basename "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SELF")"

# The write-scope lists may come in files (one path a line) instead of variables, so a long list never makes the start command too long. A listed file that
# cannot be read ends the start: a scope that silently came out empty would mean no scope.
if [ -n "${LANE_WRITE_ROOTS_FILE:-}" ] && [ -z "${LANE_WRITE_ROOTS:-}" ]; then
  # Each list must be a plain file, not a link or a folder: lists the engine could have swapped for something else must never read as "no scope".
  [ -f "$LANE_WRITE_ROOTS_FILE" ] && [ ! -L "$LANE_WRITE_ROOTS_FILE" ] && [ -s "$LANE_WRITE_ROOTS_FILE" ] || die "the write-scope list $LANE_WRITE_ROOTS_FILE is missing, empty or not a plain file; the lane is not started"
  LANE_WRITE_ROOTS="$(paste -sd: -- "$LANE_WRITE_ROOTS_FILE" 2>/dev/null)" || die "cannot read the write-scope list $LANE_WRITE_ROOTS_FILE; the lane is not started"
  [ -n "$LANE_WRITE_ROOTS" ] || die "the write-scope list $LANE_WRITE_ROOTS_FILE came out empty; the lane is not started"
  export LANE_WRITE_ROOTS
  if [ -n "${LANE_WRITE_RO_FILE:-}" ] && [ -z "${LANE_WRITE_RO:-}" ]; then
    [ -f "$LANE_WRITE_RO_FILE" ] && [ ! -L "$LANE_WRITE_RO_FILE" ] || die "the write-scope list $LANE_WRITE_RO_FILE is missing or not a plain file; the lane is not started"
    LANE_WRITE_RO="$(paste -sd: -- "$LANE_WRITE_RO_FILE" 2>/dev/null)" || die "cannot read the write-scope list $LANE_WRITE_RO_FILE; the lane is not started"
    export LANE_WRITE_RO
  fi
fi

if [ "${1:-}" = --inner ]; then
  # Inside the namespace, as the mapped root, before the command starts.
  shift
  listfile="$1"; shift
  [ "${1:-}" = -- ] && shift
  [ $# -ge 1 ] || die "no command"
  paths=()
  while IFS= read -r -d '' entry; do paths+=("$entry"); done <"$listfile"
  for entry in ${paths[@]+"${paths[@]}"}; do
    kind="${entry:0:1}"; path="${entry:1}"
    if [ "$kind" = D ]; then
      mount -t tmpfs -o mode=0555,size=4k tmpfs "$path" 2>/dev/null || die "cannot hide folder $path"
      [ -z "$(ls -A -- "$path" 2>/dev/null)" ] || die "folder still shows files after hiding: $path"
    else
      mount --bind /dev/null "$path" 2>/dev/null || die "cannot hide file $path"
      [ ! -s "$path" ] || die "file still has content after hiding: $path"
    fi
  done
  # Write scope (issue 540): LANE_WRITE_ROOTS=a:b:c makes every real mount read-only and the listed folders read-write again, so an engine that
  # cannot nest its own sandbox under the capability drop (Codex) is still confined to those folders. LANE_WRITE_RO=a:b re-protects paths inside
  # a writable folder (the engine's own config and credentials) read-only; LANE_BIND_RO=src=dst:src=dst shows a read-only view of src at dst (a file
  # that must exist for the engine but must not change). Runs after the hiding above, which the remount below keeps in place (a bind of /dev/null stays
  # a mount of its own and is made read-only like the rest).
  # ssh reaches GitHub only (Jonathan, 23 Dec 2026: "a password, key or token never reaches a lane's screen, log, report, card or message"). Nothing can
  # mask what an engine in here reads on a server, so it does not get to one. scp, sftp, rsync, git and docker -H ssh:// all start this same ssh.
  sshdir="$listfile.ssh"
  while IFS= read -r real; do
    [ -n "$real" ] || continue
    mount --bind "$real" "$sshdir/real" 2>/dev/null && mount --bind "$sshdir/ssh" "$real" 2>/dev/null || die "cannot limit ssh to GitHub; the lane is not started"
    cmp -s "$real" "$sshdir/ssh" || die "the ssh limit did not take hold; the lane is not started"
  done < <(for d in ${PATH//:/ } /usr/bin /usr/local/bin; do [ ! -x "$d/ssh" ] || readlink -f -- "$d/ssh"; done | sort -u)
  if [ -n "${LANE_WRITE_ROOTS:-}" ]; then
    mount --make-rprivate / 2>/dev/null || die "cannot make the mounts private for the write scope"
    while IFS= read -r mp; do
      mp="$(printf '%b' "$mp")"
      # /dev itself, /dev/pts (terminals) and /dev/shm (replaced by a private one below) are left alone; every other mount under /dev (/dev/mqueue,
      # /dev/hugepages) is shared with the host's other processes and is made read-only like the rest.
      case "$mp" in /proc|/proc/*|/dev|/dev/pts|/dev/pts/*|/dev/shm|/dev/shm/*) continue;; esac
      # Fail closed: a mount that cannot be made read-only would leave a path writable outside the scope, so the lane does not start.
      [ -e "$mp" ] || continue  # listed in the mount table but not reachable by path in this namespace (a closed room's leftover): nothing can be written through it
      ro_err="$(mount -o remount,bind,ro "$mp" 2>&1)" || die "cannot make $mp read-only for the write scope ($ro_err); the lane is not started"
    done < <(awk '{print $5}' /proc/self/mountinfo | sort -u)
    # /dev/shm is shared memory the host's other processes use too: the command gets a fresh private one, so it can neither read nor write theirs.
    if [ -d /dev/shm ]; then
      mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /dev/shm 2>/dev/null || die "cannot give the command a private /dev/shm; the lane is not started"
    fi
    IFS=: read -r -a wroots <<<"$LANE_WRITE_ROOTS"
    for wr in ${wroots[@]+"${wroots[@]}"}; do
      [ -n "$wr" ] && [ -d "$wr" ] || continue
      mount --rbind "$wr" "$wr" 2>/dev/null && mount -o remount,bind,rw "$wr" 2>/dev/null || die "cannot make $wr writable inside the write scope"
    done
    # The scope must hold: a new file in the home folder has to be refused (when the home folder is not itself a write root), or the lane does not start.
    home_in_root=0
    for wr in ${wroots[@]+"${wroots[@]}"}; do
      case "$HOME/" in "$wr"/*) [ -n "$wr" ] && home_in_root=1 ;; esac
    done
    if [ "$home_in_root" = 0 ] && ( : >"$HOME/.lane-scope-probe-$$" ) 2>/dev/null; then
      rm -f "$HOME/.lane-scope-probe-$$"; die "the write scope did not take hold (home folder still writable)"
    fi
  fi
  # Inside the namespace the user is root and system files look foreign, which makes ssh refuse /etc/ssh/ssh_config.d; point it at the user's own config.
  : "${GIT_SSH_COMMAND:=ssh -F $HOME/.ssh/config}"; export GIT_SSH_COMMAND
  if [ -n "${LANE_WRITE_ROOTS:-}" ] && [ -n "${LANE_WRITE_RO:-}" ]; then
    IFS=: read -r -a wro <<<"$LANE_WRITE_RO"
    for ro in ${wro[@]+"${wro[@]}"}; do
      [ -e "$ro" ] || continue
      # --rbind: the hide-mounts under a protected folder (a checkout's .codex/.env) must come along, or the folder would show the real file again.
      mount --rbind "$ro" "$ro" 2>/dev/null && mount -o remount,bind,ro "$ro" 2>/dev/null || die "cannot protect $ro inside the write scope"
    done
  fi
  if [ -n "${LANE_WRITE_ROOTS:-}" ] && [ -n "${LANE_BIND_RO:-}" ]; then
    IFS=: read -r -a wbind <<<"$LANE_BIND_RO"
    for pair in ${wbind[@]+"${wbind[@]}"}; do
      src="${pair%%=*}"; dst="${pair#*=}"
      [ -e "$src" ] && [ -e "$dst" ] || die "cannot show $src read-only at $dst: one of them is missing"
      mount --bind "$src" "$dst" 2>/dev/null && mount -o remount,bind,ro "$dst" 2>/dev/null || die "cannot show $src read-only at $dst"
    done
  fi
  # Read the mount table back: every mount that is not inside a write root (and not /proc or /dev) must now be read-only, or the lane does not start.
  if [ -n "${LANE_WRITE_ROOTS:-}" ]; then
    # Two mounts can sit on one path (the later one hides the earlier): only the visible, last one counts.
    declare -A topopts=()
    while read -r _ _ _ _ mp opts _; do topopts["$(printf '%b' "$mp")"]="$opts"; done </proc/self/mountinfo
    for mp in "${!topopts[@]}"; do
      opts="${topopts[$mp]}"
      case "$mp" in /proc|/proc/*|/dev|/dev/pts|/dev/pts/*|/dev/shm|/dev/shm/*) continue;; esac
      [ -e "$mp" ] || continue  # same skip as above: not reachable by path in this namespace
      inside=0
      for wr in ${wroots[@]+"${wroots[@]}"}; do
        [ -n "$wr" ] && case "$mp/" in "$wr"/*) inside=1 ;; esac
      done
      [ "$inside" = 1 ] && continue
      case ",$opts," in *,ro,*) ;; *) die "the write scope left $mp writable; the lane is not started" ;; esac
    done
  fi
  # No capabilities and no new ones: the command cannot umount what was hidden above or mount over it.
  exec setpriv --bounding-set=-all --inh-caps=-all --no-new-privs "$@"
fi

[ $# -ge 4 ] || die "usage: lane_hide_secrets.sh <checkout> <hand-off folder> <prompt file> -- <command> [args...]"
checkout="$1"; hand="$2"; prompt="$3"; shift 3
[ "${1:-}" = -- ] || die "usage: lane_hide_secrets.sh <checkout> <hand-off folder> <prompt file> -- <command> [args...]"
shift
[ -d "$checkout" ] || die "not a folder: $checkout"
for tool in unshare setpriv mount python3; do command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed; the lane is not started"; done

# 1. Scan what is about to reach the provider.
scan_err="$(mktemp)"; scan_out="$(mktemp)"; listfile="$(mktemp)"
mkdir -m 700 "$listfile.ssh" && : >"$listfile.ssh/real" && {
  printf '#!/usr/bin/env bash\nreal=%q\n' "$listfile.ssh/real"
  cat <<'WRAP'
# Put over ssh by lane_hide_secrets.sh, inside this lane only. ssh itself says which host the arguments and the config lead to.
[ "$*" != -V ] || exec "$real" -V
# In here root's files are nobody's, and then ssh reads none of /etc/ssh ("Bad owner or permissions") and goes nowhere, not to GitHub either. So where it
# cannot work out the arguments it gets the user's own config by name, as the Codex start does. A -F of the caller comes later and holds.
base=()
"$real" -G "$@" >/dev/null 2>&1 || { base=(-F "$HOME/.ssh/config"); [ -f "$HOME/.ssh/config" ] || base=(-F /dev/null); }
host="$("$real" "${base[@]}" -G "$@" 2>/dev/null | awk '$1 == "hostname" {print tolower($2); exit}')"
via="$("$real" "${base[@]}" -G "$@" 2>/dev/null | awk '$1 ~ /^proxy(command|jump)$/ && $2 != "none" {print; exit}')"
# ssh keeps the first value it meets for an option, so these hold over the caller's and the config's. -S, -J and -W are not options of that kind:
# they are read back below, where -G has worked out all of them together.
only=(-o "HostName=$host" -o CanonicalizeHostname=no -o ProxyCommand=none -o ControlMaster=no -o ControlPath=none -o PermitLocalCommand=no -o KnownHostsCommand=none -o ForwardAgent=no)
case "$host" in
  github.com|ssh.github.com)
    if [ -z "$via" ] && all="$("$real" "${base[@]}" "${only[@]}" -G "$@" 2>/dev/null)" && awk -v want="$host" '
         $1 == "hostname" && tolower($2) == want {named = 1}
         $1 ~ /^(proxycommand|proxyjump|controlpath)$/ && $2 != "none" {other = 1}
         END {exit !(named && !other)}' <<<"$all"; then
      exec "$real" "${base[@]}" "${only[@]}" "$@"
    fi ;;
esac
echo "ssh: refused in this lane. What this engine reads on a server cannot be masked, so it may reach GitHub only. Give the step to a Claude lane." >&2
exit 97
WRAP
} >"$listfile.ssh/ssh" && chmod 755 "$listfile.ssh/ssh" || die "cannot write the ssh limit; the lane is not started"
trap 'rm -f "$scan_err" "$scan_out" "$listfile"; rm -rf "$listfile.ssh"' EXIT
scan_targets=()
[ -e "$prompt" ] && scan_targets+=("$prompt")
[ -d "$hand" ] && scan_targets+=("$hand")
if [ ${#scan_targets[@]} -gt 0 ]; then
  python3 -I "$SCRIPT_DIR/known_secrets_scan.py" --strict --repos "${LANE_SCAN_REPOS:-$HOME/repos}" "${scan_targets[@]}" >"$scan_out" 2>"$scan_err"
  rc=$?
  if [ "$rc" = 1 ]; then
    cat "$scan_out" >&2
    die "a real secret value is in the prompt or the hand-off folder (names above); the lane is not started" 98
  elif [ "$rc" != 0 ]; then
    # Exit 2 with this message means this machine has no env file values at all, so there is nothing that could leak.
    if [ "$rc" = 2 ] && grep -q 'nothing to check against' "$scan_err"; then :; else
      cat "$scan_err" >&2
      die "the secret scan could not run (exit $rc); the lane is not started" 98
    fi
  fi
fi

# 2. What to hide.
roots=("$checkout")
IFS=: read -r -a extra <<<"${LANE_HIDE_EXTRA_ROOTS:-}"
for r in ${extra[@]+"${extra[@]}"}; do [ -n "$r" ] && roots+=("$r"); done
[ -d "${LANE_HIDE_REPOS:-$HOME/repos}" ] && roots+=("${LANE_HIDE_REPOS:-$HOME/repos}")
python3 -I "$SCRIPT_DIR/lane_secret_paths.py" hide "${roots[@]}" >"$listfile" || die "could not list the settings files; the lane is not started"
# The ssh limit is a program, and an engine could start another copy of ssh. So the keys go as well: every private key in ~/.ssh but the ones ssh would
# use for GitHub, and the agent, which holds keys for any host.
if [ -d "$HOME/.ssh" ]; then
  sshconf=(); [ ! -f "$HOME/.ssh/config" ] || sshconf=(-F "$HOME/.ssh/config")
  forgithub="$(ssh ${sshconf[@]+"${sshconf[@]}"} -G git@github.com 2>/dev/null | awk '$1 == "identityfile" {sub(/^[^ ]+ /, ""); print}' || true)"
  while IFS= read -r -d '' key; do
    grep -qa -m1 -- '-----BEGIN [A-Z ]*PRIVATE KEY-----' "$key" 2>/dev/null || continue
    keep=0
    while IFS= read -r used; do
      [ -n "$used" ] && [ "$(readlink -f -- "${used/#\~/$HOME}")" = "$(readlink -f -- "$key")" ] && keep=1
    done <<<"$forgithub"
    [ "$keep" = 1 ] || printf 'F%s\0' "$(readlink -f -- "$key")" >>"$listfile"
  done < <(find "$HOME/.ssh" -maxdepth 2 \( -type f -o -type l \) -print0 2>/dev/null)
fi
if [ -n "${SSH_AUTH_SOCK:-}" ] && [ -S "$SSH_AUTH_SOCK" ]; then printf 'F%s\0' "$(readlink -f -- "$SSH_AUTH_SOCK")" >>"$listfile"; fi
unset SSH_AUTH_SOCK SSH_AGENT_PID

# 3. Secrets the lane is granted by name, read before anything is hidden.
if [ -n "${LANE_SECRET_ENV:-}" ]; then
  IFS=, read -r -a names <<<"$LANE_SECRET_ENV"
  for n in "${names[@]}"; do
    [[ "$n" =~ ^[A-Z][A-Z0-9_]*$ ]] || die "LANE_SECRET_ENV name is not a plain variable name: $n"
    f="${KNOWN_SECRETS_DIR:-$HOME/.config/afa/secrets}/$n"
    [ -f "$f" ] || die "no secret file for $n; the lane is not started"
    export "$n=$(<"$f")"
  done
fi

# 3b. What a push made for the lane (step 4b) will trust, recorded NOW, before the lane's command runs. The lane runs as this same user (an opencode
# lane has no write scope), so anything on disk it can write it could change during its run; only what was true before it started is trusted.
# An empty value means "could not read it", and step 4b then refuses.
pin_trusted="${LANE_TRUSTED_PREPUSH:-$HOME/repos/hub/git-hooks/pre-push}"
pin_ks="${LANE_KNOWN_SECRETS_SCAN:-$HOME/.claude/scripts/known_secrets_scan.py}"
pin_hook_sha=""; pin_ks_sha=""; pin_remote=""
if [ -n "$hand" ] && [ -d "$checkout" ]; then
  [ -f "$pin_trusted" ] && [ ! -L "$pin_trusted" ] && pin_hook_sha="$(sha256sum 2>/dev/null <"$pin_trusted" | cut -d' ' -f1)"
  [ -f "$pin_ks" ] && [ ! -L "$pin_ks" ] && pin_ks_sha="$(sha256sum 2>/dev/null <"$pin_ks" | cut -d' ' -f1)"
  pin_remote="$(git -C "$checkout" config --get remote.origin.url 2>/dev/null || true)"
fi
# The other files the push reads outside the checkout: the known-secrets ignore list, the user-level and system git config and the ssh config (a changed
# one could add a credential helper or an ssh command that runs outside the sandbox, or silence the scanner; files they include are not followed). One line each: the path, and its hash, or absent / link.
pin_deps_sig() {
  local f
  for f in "${KNOWN_SECRETS_IGNORE:-$HOME/.config/known-secrets/ignore.txt}" "$HOME/.gitconfig" "${XDG_CONFIG_HOME:-$HOME/.config}/git/config" /etc/gitconfig \
           "$HOME/.ssh/config" /etc/ssh/ssh_config; do
    # A link is recorded by where it points AND by the hash of what it points at (the hash follows the link); a file that exists but cannot be
    # hashed records "unreadable", which the comparison treats like any other change from "readable".
    if [ -L "$f" ]; then printf '%s link:%s %s\n' "$f" "$(readlink -- "$f")" "$(sha256sum 2>/dev/null <"$f" | cut -d' ' -f1)"
    elif [ -f "$f" ]; then printf '%s %s\n' "$f" "$(sha256sum 2>/dev/null <"$f" | cut -d' ' -f1)"
    else printf '%s absent\n' "$f"; fi
  done
}
pin_deps="$(pin_deps_sig)"

# 4. Run the command with the settings files hidden.
started="$(mktemp)"; touch -d '1 second ago' "$started"
trap 'rm -f "$scan_err" "$scan_out" "$listfile" "$started"; rm -rf "$listfile.ssh"' EXIT
# With a write scope (issue 540) the command also gets its own process-id space and a fresh /proc: otherwise /proc/<pid of any process the same user runs
# outside>/root/... would reach the hidden files and the folders the scope made read-only. Exit codes still pass through unshare --fork.
if [ -n "${LANE_WRITE_ROOTS:-}" ]; then
  unshare -Urm --pid --fork --kill-child --mount-proc "$SELF" --inner "$listfile" -- "$@"
else
  unshare -Urm "$SELF" --inner "$listfile" -- "$@"
fi
rc=$?
# A failure to set up shows as exit 97 or 98 from the inner step; the command's own exit code passes through.

# 4b. A push the lane asked for (issue 395). Inside the namespace the settings files read empty, so the pre-push hook's known-secrets check
# (known_secrets_scan.py --strict) has no values to compare against and refuses with "nothing to check against": the check cannot run there, and a
# check that cannot run must never count as clean. So the lane does not push. It creates an empty file named push-request in its hand-off folder and
# finishes; HERE, outside the namespace, the same pre-push check runs with the real values visible. Nothing is skipped or loosened, and nothing the
# lane could write is trusted, because the checkout's .git (config, hooks) is writable by the lane and this step runs outside its sandbox:
#   - only the existence of a plain file is read (never its text); the branch pushed is the checkout's own current branch;
#   - main, master and a detached HEAD are refused;
#   - the repo-local git config (local and worktree scope) may hold only the plain keys a clone has (core.*, remote.origin.url/fetch, branch.*, user.*);
#     any other key (core.fsmonitor, core.sshCommand, credential.helper, url.*.insteadOf, include.path, alias.*, ...) refuses the push; a config
#     that cannot be listed refuses it too;
#   - the push goes to the remote address read BEFORE the lane started (step 3b), handed to git directly and to gh as -R, and it must be a GitHub
#     address (LANE_PUSH_REMOTE_RE overrides the pattern, for the test): a lane cannot send its branch to another repository;
#   - the hub's hook, the known-secrets scanner it runs, the ignore list and the user and system git config are hashed before the lane starts and
#     must hash the same at push time, so a lane that rewrote them (it runs as this user) gets a refusal, not a push through a weakened check.
#     Not covered: a process the lane leaves running after its command ends could still race the checks (an engine with a write scope, issue 540,
#     has its own process space that ends with the command; an opencode lane has none);
#   - the pre-push hook must be a plain file whose sha256 equals the hub's own copy (hub/git-hooks/pre-push, LANE_TRUSTED_PREPUSH overrides the path);
#     a private copy of that verified file is the ONLY hook the push runs (-c core.hooksPath=<private folder>), so a hook, or a reference-transaction
#     hook, the lane planted in .git/hooks never runs;
#   - the push is a plain `git push` with no --no-verify, so a hook that refuses (a real secret, a scanner that cannot run) refuses the push;
#   - the one-line outcome goes to $hand/push-result and the end of out.log (only when those are plain files, never through a link): PUSHED, or
#     "PUSH FOR HUB: ..." so the hub can tell "the check could not run" from "a secret was found".
push_for_lane() {
  local res="$hand/push-result" branch hook_rel hook hp pr_n push_out push_rc trusted priv bad cfg slug remote_url
  rm -f -- "$res"
  say() {
    ( set -C; printf '%s\n' "$1" >"$res" ) 2>/dev/null || true  # noclobber: never written through a link someone put there after the rm
    if [ -f "$hand/out.log" ] && [ ! -L "$hand/out.log" ]; then printf '\nlane_hide_secrets: %s\n' "$1" >>"$hand/out.log"; fi
    echo "lane_hide_secrets: $1" >&2
  }
  [ -f "$hand/push-request" ] && [ ! -L "$hand/push-request" ] || { say "PUSH FOR HUB: push-request is not a plain file; nothing pushed"; return; }
  branch="$(git -C "$checkout" symbolic-ref -q --short HEAD 2>/dev/null)" || branch=""
  case "$branch" in
    "") say "PUSH FOR HUB: $checkout has no branch checked out; nothing pushed"; return ;;
    main|master) say "PUSH FOR HUB: $checkout is on $branch and a lane never pushes there; nothing pushed"; return ;;
  esac
  # The hook, the scanner it runs and the remote were recorded before the lane started (step 3b); a lane that changed any of them during its run is refused.
  [ -n "$pin_hook_sha" ] && [ -n "$pin_ks_sha" ] || { say "PUSH FOR HUB: could not read the hub's pre-push hook or its known-secrets scanner before the lane started; nothing pushed"; return; }
  [ -f "$pin_trusted" ] && [ ! -L "$pin_trusted" ] && [ "$(sha256sum 2>/dev/null <"$pin_trusted" | cut -d' ' -f1)" = "$pin_hook_sha" ] || { say "PUSH FOR HUB: the hub's pre-push hook changed or vanished while the lane ran; nothing pushed"; return; }
  [ -f "$pin_ks" ] && [ ! -L "$pin_ks" ] && [ "$(sha256sum 2>/dev/null <"$pin_ks" | cut -d' ' -f1)" = "$pin_ks_sha" ] || { say "PUSH FOR HUB: the known-secrets scanner changed or vanished while the lane ran; nothing pushed"; return; }
  [ "$(pin_deps_sig)" = "$pin_deps" ] || { say "PUSH FOR HUB: the known-secrets ignore list or a git config file changed while the lane ran; nothing pushed"; return; }
  # The repo-local config may hold only the keys a clone has. (--name-only: the values are never read.) A config that cannot be listed is a refusal,
  # never a pass: a checkout always lists at least its core.repositoryformatversion, with a tab after the scope.
  cfg="$(git -C "$checkout" config --show-scope --list --name-only 2>/dev/null)" || cfg=""
  case "$cfg" in *$'\t'*) ;; *) say "PUSH FOR HUB: could not list the repo config of $checkout; nothing pushed"; return ;; esac
  bad="$(printf '%s\n' "$cfg" | awk -F'\t' '
    $1 == "local" || $1 == "worktree" {
      k = tolower($2)
      if (k ~ /^core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode)$/) next
      if (k ~ /^extensions\.worktreeconfig$/) next
      if (k ~ /^remote\.origin\.(url|fetch)$/) next
      if (k ~ /^branch\..+\.(remote|merge|rebase|vscode-merge-base)$/) next
      if (k ~ /^user\.(name|email)$/) next
      if (k ~ /^merge\.graphify\.(name|driver)$/) next
      print $2
    }' | head -n 3 | tr '\n' ' ')"
  [ -z "$bad" ] || { say "PUSH FOR HUB: the repo config in $checkout holds key(s) a push from outside the sandbox does not trust ($bad); nothing pushed"; return; }
  # The push goes to the address recorded before the lane started, passed to git directly: what the lane may have put in remote.origin.url since
  # is never used, so a lane cannot send its branch to another repository.
  remote_url="$pin_remote"
  [[ "$remote_url" =~ ${LANE_PUSH_REMOTE_RE:-^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)} ]] || { say "PUSH FOR HUB: remote origin of $checkout (as it was when the lane started) is not a GitHub address; nothing pushed"; return; }
  slug="$(printf '%s' "$remote_url" | sed -E 's#^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)##; s#\.git$##; s#/$##')"
  [[ "$slug" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || slug=""
  trusted="$pin_trusted"
  hook_rel="$(git -C "$checkout" rev-parse --git-path hooks/pre-push 2>/dev/null)" || hook_rel=""
  case "$hook_rel" in /*) hook="$hook_rel" ;; *) hook="$checkout/$hook_rel" ;; esac
  [ -n "$hook_rel" ] && [ -f "$hook" ] && [ ! -L "$hook" ] || { say "PUSH FOR HUB: $checkout has no plain pre-push hook file; a push with no check is never made here"; return; }
  [ -f "$trusted" ] && [ ! -L "$trusted" ] || { say "PUSH FOR HUB: the hub's own pre-push hook ($trusted) is missing, so the checkout's hook cannot be verified; nothing pushed"; return; }
  [ "$(sha256sum <"$hook" | cut -d' ' -f1)" = "$(sha256sum <"$trusted" | cut -d' ' -f1)" ] || { say "PUSH FOR HUB: the pre-push hook in $checkout is not the hub's copy; nothing pushed"; return; }
  priv="$(mktemp -d)" || { say "PUSH FOR HUB: could not make a private hook folder; nothing pushed"; return; }
  install -m 700 -- "$trusted" "$priv/pre-push" || { rm -rf -- "$priv"; say "PUSH FOR HUB: could not copy the pre-push hook; nothing pushed"; return; }
  push_out="$(timeout 900 git -C "$checkout" -c "core.hooksPath=$priv" -c core.fsmonitor=false push "$remote_url" "refs/heads/$branch:refs/heads/$branch" 2>&1)"; push_rc=$?
  rm -rf -- "$priv"
  if [ "$push_rc" != 0 ]; then
    say "PUSH FOR HUB: pushing $branch was refused or failed (exit $push_rc) with the check running outside the sandbox: $(printf '%s' "$push_out" | tail -n 3 | tr '\n' ' ' | cut -c1-400)"
    return
  fi
  # The hook's own verdict lines ("pre-push: known secrets clean ...") are the proof the check ran.
  if [ -f "$hand/out.log" ] && [ ! -L "$hand/out.log" ]; then printf '%s\n' "$push_out" >>"$hand/out.log"; fi
  say "PUSHED $branch (the pre-push check ran outside the sandbox, with the real secret values visible)"
  # The pull request is opened on the repository the push went to (-R), never on whatever the checkout's remotes say now.
  if [ -n "$slug" ] && command -v gh >/dev/null 2>&1; then
    pr_n="$(cd "$checkout" && gh pr list -R "$slug" --head "$branch" --state open --json number -q '.[0].number' 2>/dev/null || true)"
    if [ -z "$pr_n" ]; then
      pr_n="$(cd "$checkout" && gh pr create -R "$slug" --fill --head "$branch" 2>/dev/null | tail -n 1 || true)"
      [ -z "$pr_n" ] || say "PUSHED $branch; pull request $pr_n"
    fi
  fi
}
if [ -n "$hand" ] && { [ -e "$hand/push-request" ] || [ -L "$hand/push-request" ]; }; then
  push_for_lane
fi

# 5. Scrub the run's log.
if [ -f "$hand/out.log" ]; then
  python3 -I "$SCRIPT_DIR/scrub_known_secrets.py" --min-age 0 --repos "${LANE_SCAN_REPOS:-$HOME/repos}" "$hand/out.log" >/dev/null 2>&1 || true
fi
# Tool-output files the run wrote (OpenCode keeps each tool call's full output there).
tool_out="${LANE_TOOL_OUTPUT_DIR:-$HOME/.local/share/opencode/tool-output}"
if [ -d "$tool_out" ]; then
  find "$tool_out" -type f -newer "$started" -print0 2>/dev/null |
    xargs -0 -r python3 -I "$SCRIPT_DIR/scrub_known_secrets.py" --min-age 0 --repos "${LANE_SCAN_REPOS:-$HOME/repos}" >&2 ||
    echo "lane_hide_secrets: WARNING the tool-output scrub failed; check $tool_out for secret values" >&2
fi

# 6. OpenCode's database (~/.local/share/opencode/opencode.db, LANE_OPENCODE_DB overrides it) keeps every message and tool result of every session.
# scrub_sqlite_secrets.py replaces the values with SQL, inside a transaction, after a backup, and only when no other process holds the database
# (exit 3: the last lane to end scrubs it). It never ends a process.
oc_db="${LANE_OPENCODE_DB:-$HOME/.local/share/opencode/opencode.db}"
if [ -f "$oc_db" ]; then
  python3 -I "$SCRIPT_DIR/scrub_sqlite_secrets.py" --repos "${LANE_SCAN_REPOS:-$HOME/repos}" "$oc_db" >&2
  db_rc=$?
  case "$db_rc" in
    0) ;;
    3) echo "lane_hide_secrets: an OpenCode process is alive or holds $oc_db; the last lane to end scrubs it" >&2 ;;
    *) echo "lane_hide_secrets: WARNING the database scrub failed (exit $db_rc); check $oc_db for secret values" >&2 ;;
  esac
fi
exit "$rc"
