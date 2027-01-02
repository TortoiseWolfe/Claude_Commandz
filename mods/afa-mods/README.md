# afa-mods

Three Claude Code mods in one plugin (Claude Code 2.1.296, early-access function hooks).
No network calls. The only writes go to `~/.claude/state/mods/`.

## What they do

**Hub band.** In a session started in `~/repos`, one line above the prompt:
`/prep not run` until `/prep` has run in the session, then open lanes (rows of
`~/.claude/state/lanes/index.tsv` from the last 3 days whose report is missing or whose
`out.log` has no `exit` line), unticked items in `~/.claude/state/hub-inbox.md`, and
`Client mail: N new` (unticked lines containing `Client mail:` or `Client alert:`).
Counts are read from those private files at run time and refreshed every 5 seconds.

**Token Weather.** From the context percent: clear under 40%, showers 40-60%, storm past 60%.
It adds "hand off and end" past 60% in `~/repos` (the hub rule) and past 80% everywhere.
Shown on the same line above the prompt.

**Blast Radius.** A safety net on Bash. It holds `rm -rf`, `docker system|volume|image prune`,
`docker compose down -v`, `docker volume rm`, `git push --force` / `-f`, and production deploys
(`--prod`, or `redeploy` aimed at production), plus `tmux kill-server` on the default server and
`tmux kill-session` targeting the shared `lanes` session. These tmux holds explain that the command
closes every lane window (the tmux session `lanes`), with no undo; a default-server `kill-server`
also closes every other session and window there. Private tmux sockets and individual `kill-window`
commands are not held. Interactively it lists what the command would
touch and asks `Hold, ask me again` / `2 - Run it` (Hold is first, so a click that only focuses the window or an Enter cannot run the command). In a non-interactive session (`claude -p`, the Console
lanes) it never waits: force pushes and production deploys are denied with a reason, the rest are
allowed, and each verdict is appended to `~/.claude/state/mods/blast-radius.log`.
One force push runs without a dialog: `git push --force-with-lease=BRANCH:SHA [remote [BRANCH | HEAD | HEAD:BRANCH]]`, alone or after
one `cd /full/path &&`, with no quote, variable, wrapper, second command or other option, when git itself says all of this (read-only
`git -C <folder>` questions, any doubt means held): the remote's address is one of TortoiseWolfe's GitHub repositories, the branch is
not the remote's default branch or a default-like name (main, master, trunk, develop, production, prod, stable, release), the lease
commit and the pushed branch exist here, and every commit the push drops is still on another remote-tracking branch of that remote
(that branch is as fresh as the last fetch). A plain `--force`, `-f`, `+refspec`, a lease with no commit, a foreign remote, a delete,
`--mirror` and `--all` stay held. The dropped-commit check reads at most 200 commits.
If the guard itself fails (an exception, or the Run it? dialog breaking) the command is held, the refusal names the cause,
and a `guard failed` line with the same cause is appended to that log. The cause is the failure's kind and message
(`throw: <text>`) read from `next.error`, where the engine records it: the engine does not pass the Error to the catch-all as a
4th argument (checked in `claude plugin test`, 17 Dec 2026; the plugin docs promise only `next.error.kind`). If the engine gives
no message, the cause is just the kind; if it gives neither, the refusal and the log say "cause not given". An unpinned or
unreadable deploy script is an ordinary hold, never a failure.
A read-only search is never a production deploy for the words it looks for: `find` without `-exec`, `-ok`, `-delete` or `-fprint`, `git` with a read-only subcommand (`log`, `grep`, `show`, `diff`, a listing `branch`), `gh search`, a `gh` list or view, and a plain `gh api` GET are judged as what they are, so `gh search code redeploy prod` passes. A deploy script run in the same line, in a pipe or in `$(...)` is still held.
Regenerable caches and paths strictly inside `/tmp`, `$TMPDIR`, or an individual lane's scratch
area are allowed without a prompt and logged as `allowed (own scratch)`.
That includes a path built from variables the command sets itself (`S=/tmp/x; P=$S/prof; rm -rf $P`) and a relative one after a literal
`cd /full/path &&` that starts a list (`cd /tmp/x && rm -rf b481`); the log shows the full path. A `cd` followed by `;`, `||`, a pipe, `&` or a subshell
proves nothing (if it fails the rm runs elsewhere), a variable nothing set or set empty still collapses to nothing, and a path that climbs out with `..` is judged where it lands.

**A session's own folder under `/var/tmp` (issue 803).** The guard remembers each folder this session makes with `mktemp -d`
there: the command printed the path, the path was not there before the command ran, and it is a folder afterwards (no more
paths than there were `mktemp -d` calls). The command that makes the folder has to be only that: `mktemp -d ...`, or
`D=$(mktemp -d ...); echo "$D"`. With anything else beside it, another command could show a folder someone else made. A later recursive delete runs with no prompt when the target is the full plain path
of that folder, or of something inside it, and it is still the same folder (same device and inode). For a path inside that folder (not the folder itself),
the other parts of the command have to be ones that cannot change a path. A command with a heredoc gets no such pass. These still ask:

- a `/var/tmp` folder made with `mkdir`: the guard cannot prove who made it, so use `mktemp -d`;
- a folder made by another session or before the mod loaded, or swapped since for another folder or a link;
- a path built from a variable, a pattern, or a `mktemp` output the guard could not read;
- `/var/tmp` itself, and a delete inside an `ssh` script (nothing on another machine can be proven).

Paths under `/tmp` pass as before, whoever made them, except that one leading out through a link now asks. A link the same
command creates under `/tmp` is not caught.

**A delete named only as text** is not held in two cases (delete holds only). A `grep` for the words behind `xargs`, `env`,
`nice` or `docker exec`, when the command is one pipeline on one line whose output is just shown, with no `#`, `$'` or
escaped quote. A Python log scan: bare `python3` or
`python3 -` with a quoted heredoc marker on the first line, a body that imports only
what a scan needs (`re`, `sys`, `os`, `json`, `pathlib` and the like), names no way to start a program (nor a dunder, `vars`,
the module table or a non-ASCII letter), deletes nothing itself (`unlink`, `rmdir`), has no source-encoding line, imports `os` plainly, uses `os` and `sys` only to look around (`os.path`, `os.walk`, `sys.argv`, `sys.stdin` and the like), and only
show-or-filter commands after it. Anything else is read as written.

A lane the dispatcher started (`AFA_LANE_UNATTENDED=1`, set by `lane.sh`) never waits either: a delete
inside its own folder, a worktree or its scratchpad, by a full path, runs and is logged as
`allowed (lane folder)`; anything else held is refused with a plain reason the lane can act on.
Every lane `lane.sh` starts sets `AFA_LANE=1` (the hub does not). In such a lane three holds whose fix can be named are not a dialog: a
relative `rm -rf` (the refusal says to write the full absolute path, `cd /a/b && rm -rf c` becoming `rm -rf /a/b/c`), an `rm -rf` of a path that goes through a
variable (`rm -rf $S/build`: the refusal says to make a fresh scratch folder with `mktemp -d` each time and never clear and reuse one) and a `docker run`
without limits (it names both fixes, `timeout <secs> docker run --cpus <n> --memory <m> ...` or `~/.claude/scripts/docker-heavy.sh -- docker ...`).
The lane corrects the command and runs it again; the log shows `denied (fix named)`. Every other hold keeps the dialog, and the hub always does.
The text of a python, node or `cat` heredoc is not shell, so its parentheses no longer hide a `cd` from the check above.
A read-only production proof is not held as a deploy (`rexec.sh --prod 'drush status'`, `composer audit`, a `SELECT`, a `curl` GET). The hook
reads the forwarder script itself (small files only; every line must be on an allowlist, exactly one `container_exec`, and the repo's own
`source scripts/portainer-deploy.sh` is the only file it may source) and each remote command (`prodread.ts`), and only at the top level of
the command: before the call only plain assignments (never PATH, HOME, BASH_ENV and the like) or `cd /abs/path` joined by `;`, newline or `&&`,
then the call, then optionally `2>&1`, then optionally one pipe to `tail` or `head` with a number. Anything else, a write, an unreadable or
missing script, a second command, `&`, `tee` or `bash -c`, is held as before (hub: dialog; unattended lane: deny).
Further rules (senior review of #94): a `.` or `..` part anywhere in the script path (a symlink is followed before `..` folds); a forwarder whose first
line is a shebang other than `#!/usr/bin/env bash` or `#!/bin/bash`; any character in the command or the forwarder other than printable ASCII, tab
or newline (bash keeps CR and no-break space that JavaScript trims); and a `portainer-deploy.sh` whose SHA-256 is not in `DEPLOY_PINS`
(`prodread.ts`). The pin list changes only by a reviewed PR, and must change whenever a repo's `scripts/portainer-deploy.sh` does.
The pin is per repo folder (only Chattanooga-Digital counts; Eduity's script has no source guard and defines neither `find_service_container` nor `container_exec`), the forwarder must have exactly one `cd` line and no indented line, and the
deploy path comes from that same line. The pinned script exports every key of the repo's dotenv file, so the hook reads that file's key NAMES only (values are dropped as it reads; nothing is shown
or logged) and holds unless every key is on `DEPLOY_ENV_KEYS` (an allowlist: no `PYTHON*`, `LD_*`, `BASH_ENV`, `PATH`, `*_OVERRIDE` and the like). Values of
allowed keys are not checked. `python3 mods/afa-mods/scripts/check-pins.py` checks the pins and the key list against the real files on this machine (the
plugin tests have no real filesystem); run it after a deploy script or the dotenv file changes, and expect it to fail loudly when proofs have gone back to held.
The deploy script run straight (`timeout 120 scripts/portainer-deploy.sh deployed-commit --prod`, `drift`, `status`) is a read too, when the copy is the
pinned one (same dotenv rule) and the action is read-only in the script's own dispatcher (`dispatch_action`, parsed in `readOnlyActions`): a case line
commented `# read-only`, a usage line saying `READ-ONLY`, plus the builtin `status` (the script marks neither `status` nor `config-get`; adding the
markers there would need a new pin). Wrappers `timeout`, `nice`, `env`, `STACK_NAME=`, `bash` and `sh` are looked through; `--prod`,
`--production` and `--staging` are dropped; one plain operand is allowed only for `config-get`, `state-get` and `logs`. A relative script path needs a
`cd ~/repos/NAME` earlier in the command or the session's own folder (the hook reads the tool event's `cwd`; with none, a relative path is held).
Later commands after such a call (`scripts/portainer-deploy.sh --prod status >/dev/null 2>&1; auth; ...`) are judged on their own. `source` or `.` of the deploy script is always held, for a person to approve
(hub, 26 Oct; it was allowed in #123 to #126 and removed): `source` leaves every function the script defines callable, and `container_exec` with any command can do anything, so no check on the lines
after it can call that read-only. A `trap`, a background job, a function or alias override, `export -f`, `set -a` or a substitution before the direct call also holds (tested in `DEPLOY_SOURCED_HELD`). A bare script name (`portainer-deploy.sh`) is a
PATH lookup for the direct form and is held; only `bash NAME` / `sh NAME`, which read the folder, accept it. One read-only deploy call per command: a second one counts as an earlier non-plain segment and is held. `redeploy`, force-update,
create, delete, `redeploy-destructive`, `backup`, `live-changes`, `dns-check` and any action not in the script stay held. The ALLOWED proofs are in
`prodcall.test.ts` (pin injected); `hooks.test.ts` proves the held side, because the real pin list cannot be injected into the hook.
`hostname NAME` is not a read. Known limits: a `curl` GET can still change state on some endpoints, the file can change between the hook's read and
the run, and with `sh` in front the forwarder's `source` line fails.
`#!/usr/bin/env bash`, the forwarder and the deploy script find `timeout`, `bash`, `python3` and `curl` through PATH, so a lane-writable folder early in
PATH (for example `~/.local/bin`) defeats the check.
The question and every refusal (the lane refusals, the non-interactive denial, and the guard-failure
denial too) say in words what the command does, why it was held, and **what it would touch**: each
path with `(dir, N bytes, ...)`, `(file, N bytes)` or `(not found)`; the branch and remote host of a
force push (never a token); the stopped containers, unused volumes, images and disk use of a prune;
the volumes of a compose stack; the service of a deploy. When the words cannot say, the line reads
`can't tell what this touches: <why>`; it is never empty and never a code fragment. The lines are built in
`src/touches.ts`; `HELD_KINDS` in `src/lib.ts` lists every rule, and `src/touches.test.ts` fails if a rule has no
description or a sample command gives no targets.
A recursive delete sent through `powershell.exe`, `pwsh` or `cmd.exe` from Bash is held under the same `rm -rf` rule (issue 136; 22 Nov a scratch
delete held as `rm -rf "$S"` ran when sent as `Remove-Item -LiteralPath $s -Recurse -Force`): `Remove-Item` and its aliases `ri`, `rm`, `rmdir`, `rd`, `del`
with `-Recurse` (or an abbreviation), `rd`/`rmdir`/`del /s`, and `[System.IO.Directory]::Delete(path, $true)`. It passes only when every target is written
out in full inside a Windows Temp folder (`...\AppData\Local\Temp\x`, `C:\Windows\Temp\x`, `C:\Temp\x`) and, if it has backslashes, was in quotes (bash
drops the backslashes of an unquoted word). A variable, pattern, relative word, `..`, path outside Temp or a flag the check does not know holds, and an
unwatched lane is refused with the reason. Tests: `src/windelete.test.ts` and two in `src/hooks.test.ts`.
A search or print command behind `timeout`, `nohup` or `time` (`timeout 30 grep -n -i "cmd.exe" routes.md`) takes its quoted words as text, not as a launch of
`cmd.exe` (30 Nov, band-tracks: that line was held as a recursive delete). Only that exact shape is let through (`textUnderWrapper` in `src/lib.ts`: the
wrapper's options and one plain duration, then `grep`, `echo`, `cat`, `head`, `tail`, `wc` or `printf`); a variable, a quote, another wrapper such as `env`
or any other command keeps the fail-closed reading, and a real `cmd.exe /c rd /s /q ...` is still held. Tests: the three added to `src/windelete.test.ts`.
An `rm -rf` inside `docker run` or `docker compose run` is read through the container's `-v`, `--volume` and `--mount`
flags (`src/lib.ts`, `mapRmTargets`). A path under a Docker volume (a named one, an anonymous one, tmpfs) is not a
host deletion and is not held; the volume's own data is outside this check, so an `rm` of a volume that holds a database
is not held either. A path under a host folder is shown as that folder ("/w is ~/repos/.worktrees/App--x on this machine") and
judged like a host `rm` of it: held, unless it is own scratch, and a lane nobody watches may do it only inside its own
folder or a worktree. A mount of `~`, `$HOME` or `~/repos` therefore still holds. The source resolves through `~`, `$HOME`,
variables the command sets to a plain path, and `$PWD` after a plain `cd /full/path` (not after a subshell or `pushd`). A source
that does not resolve (`$X`, `$(pwd)`, backticks) still holds and the question names the mount. A path no mount covers, a
climb out of a mount with `..`, and a relative path still hold. Only the options before the image are read, so a `-v` in the
container's own arguments is not a mount. When the list may be incomplete (compose run, `--volumes-from`, a flag not read) a
path no mount covers is held, not assumed to be the container's own scratch. A named volume that `docker volume inspect` reports
as bound to a host folder is judged as that folder; one docker cannot answer for (daemon down, timeout, or a volume it does not know yet, which the same command may make) is held, and every
named volume is asked about, with no cap. A quote left in an option word, or an image word that is not plausible, also marks the
list incomplete, and a source that is not a legal volume name is judged as a folder.
`docker exec` and `podman exec` (14 Dec 2026, agent-e2e: `timeout 200 docker exec agent-e2e-bed bash -c '... rm -rf /run/afa-probe ...'` was held as a delete on this machine) are judged inside the
container. When the command has an `rm`, the hook asks the engine what the container mounts (`docker container inspect`, read only, 10 second limit, the container name is one plain word) and reads
the quoted text through those mounts, the same way a `docker run -v` is read: a path no mount covers is the container's own file and runs; a Docker volume is not a folder here (a local volume made
over a host folder is, as for `docker run`); a path under a bind mount is the host folder the mount comes from and is judged as a host `rm` (held unless it is scratch, listed on the dialog with
its host path, refused with the reason in an unattended lane). A relative path or one built by a variable could land in a mount, so it stays held. The host reading stays, as before, for anything
the check cannot read: a docker option before `exec` such as `-H`, `--privileged`, an option it does not know, a container name that is not a plain word,
a container docker cannot be asked about (stopped, missing, a timeout), a privileged container or one sharing the host's processes, and an answer it does not understand. A symlink inside the
container that leads into a mount is not followed (the check reads text, not the container's files). The engine and the container name are asked about together, so a docker container and a
podman container with the same name are judged by their own mounts. Any other docker or podman word in the command, including one after a path such as `/usr/bin/docker rm`, gives the host reading back.
A `docker run` or `docker compose run` (also podman and docker-compose) with no CPU cap and no `timeout` in front is held with the
one-line fix: add `--cpus N` (and a timeout), as `timeout <secs> docker run --cpus <n> --memory <m> ...`, or run it through `~/.claude/scripts/docker-heavy.sh -- docker ...`
(19 Oct: one uncapped run took 14.6 of 16 cores and the machine stopped answering). A cap is `--cpus`, `--cpu-quota` or
`--cpuset-cpus` among the options before the image, so a `--cpus` the container's own program is given does not count, and its value
must be a real limit (`--cpus 0`, `--cpu-quota -1` and `$X` are not). A timeout is `timeout [options] DURATION` with a positive
duration of at most a day (`timeout 0` is not one). Either a cap or a timeout in front clears it, except a detached run (`-d`, `--detach`), which outlives a timeout and needs a cap. A compose run has no `--cpus` flag, so
its service is read in the compose file the way compose picks it: the `-f` files in order, else the first default file in the folder
(`compose.yaml`, `compose.yml`, `docker-compose.yaml`, `docker-compose.yml`) plus its override file; the last file that says anything
about the service's CPU wins, so `cpus: 0` in an override uncaps it. Only a direct `cpus`, `cpu_quota` or `cpuset` key, or
`deploy.resources.limits.cpus`, with a positive number counts; a `${X}` value, an `include`, `<<:`, `extends` or `!reset` does not. The run stays held when it is unclear: a
relative path or the default files with no plain `cd` before them, `COMPOSE_FILE` (command, environment or the project env file),
`--env-file`, `--profile`, `COMPOSE_PROJECT_DIR`, a `source`, `eval` or `export` before the call, a file or service that cannot be read, or a limit set through an anchor or
`extends`. `docker-heavy.sh` itself, and `docker ps`, `logs`, `inspect`, `stats`, `update` and `exec`, are never held.
A lane nobody watches is refused with the fix and runs it again.
The classifier judges what the command itself would run: it does not match text inside quoted
message text (`echo`, `tmux send-keys`, `git commit -m`), heredoc bodies that only write a file (including
`git commit -m "$(cat <<'EOF' ...)"`), or
files a test runner loads (`claude plugin test` is not a deploy). A word containing `/` is a path, not a flag:
`~/repos/.worktrees/App--prod-lock` is not `--prod`, and `--prod` must be a whole word. When Jonathan refuses and types a
reason under "Type something.", the reason is in the refusal the session reads (only the exact `2 - Run it` label runs). `sh -c`, `ssh host "..."` and a
heredoc fed to `bash` or piped into a shell are still read. Known tradeoff, asked for by the hub: `tmux send-keys` text is treated as
a message, so a deploy command typed into another window that way is not held here; that window's own guard judges it.
If the guard itself throws, the command is denied. The match is best effort (a net, not a shell parser). Existing hooks and permission rules still apply.
Changes load only in new `claude` processes, not in sessions already running.

## Install

```
claude plugin marketplace add TortoiseWolfe/Claude_Commandz
claude plugin install afa-mods@afa-mods --scope user
```

On this machine the marketplace is the local clone (`claude plugin marketplace add ~/repos/Claude_Commandz`),
the marketplace folder is that clone's working tree, so it must be on `main` when you update. Claude Code keeps one copy per
version number under `~/.claude/plugins/cache/`, so an edit that does not raise `version` in `.claude-plugin/plugin.json` is never
installed (0.3.6 stayed in the cache for six later commits). Every change to `src/` raises the version in the same pull request.
To install a merged version: `git -C ~/repos/Claude_Commandz switch main && git -C ~/repos/Claude_Commandz pull --ff-only`, then
`claude plugin marketplace update afa-mods` and `claude plugin update afa-mods@afa-mods`, then open a new terminal (changes load only in new `claude` processes).

## Turn it off

```
claude plugin disable afa-mods     # keep it installed, stop it loading
claude plugin uninstall afa-mods   # remove it
```

## Develop

```
claude plugin validate mods/afa-mods
claude plugin test mods/afa-mods
```

The same tests in a container (Docker first), with the same pass count as the host run:

```
mods/afa-mods/scripts/test-in-docker.sh
```

The tests need the `claude-code/testing` module, which only exists inside the Claude Code program, so the container borrows the
host's `claude` program (mounted read-only, no sign-in needed) on a copy of this folder. A runner with no Claude Code program
installed cannot run them, so CI still lists them in `.github/ci_not_run.tsv`.
