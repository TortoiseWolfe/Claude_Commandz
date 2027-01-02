# Claude_Commandz

Disaster-recovery backup of Claude Code slash commands and dotfiles for this machine. If your system dies, clone this repo on the replacement and use the restore procedure below to get every global command, dotfile, and per-project command back into place.

## Layout

Files live at their **original relative path** so restore is always a direct `cp -a` with no path rewriting.

```
Claude_Commandz/
├── README.md                     # this file
├── CLAUDE.md                     # instructions for Claude Code working in this repo
├── global/
│   ├── .claude/commands/         # 73 files — mirror of ~/.claude/commands/, minus email-voice-check.md and weekly-review.md (they name clients: private half)
│   ├── .claude/workflows/        # saved Workflow scripts: director.js (tiered Opus/Haiku/Sonnet); client-specific workflows are kept out of this public repo
│   ├── .claude/agents/           # tiered subagents: shell-proxy, worker-mechanical, worker-builder, reviewer-senior; Explore.md overrides the built-in Explore to run on Sonnet
│   ├── .claude/skills/agent-notes/  # Muse <-> Claude Code note protocol over Gmail
│   ├── .claude/skills/council/      # independent advisors stress-test a decision or diff
│   ├── .claude/skills/game-demo/    # scaffold a playable 3D demo inside a ScriptHammer app
│   ├── .claude/skills/scroll-world/ # scroll-driven 3D world pipeline (see #9)
│   │   # not here: skills/site-model (private half); skills/synced (Anthropic re-syncs it); skills/graphify (reinstall, see Restore)
│   ├── .claude/scripts/          # jev_precheck.py (Jev shadow pre-screen for director.js); muse_jev.py (Jev second opinion on the Muse poller's iffy answers); openclaw_tray.py (4-tool client for the OpenClaw tray MCP); session_to_md.py (scrubbed Markdown export of Claude Code sessions); api-quiet.sh; gated_post.sh; portainer_status.py; email_voice_check.py is in the private half
│   ├── .claude/hooks/            # roadmap-drift.sh; muse-drafts.sh (picks up Muse's notes in the ~/repos session only; state file of handled draft IDs); secret-guard.py; explore-override-drift.sh (+ .ref) warns when built-in Explore changes under agents/Explore.md; context-warn.py warns before hub auto-compaction
│   └── dotfiles/                 # 3 files — .bashrc, settings.json, statusline-command.sh
└── repos/
    ├── ScriptHammer/.claude/commands/                         (23 files)
    ├── TurtleWolfe/.claude/commands/                          (23 files)
    ├── good_prompt_bad_prompt/.claude/commands/               (14 files, mercor-* excluded)
    ├── SpokeToWork---Business-Development/.claude/commands/   (13 files)
    ├── PeerMentor/.claude/commands/                            (8 files)
    ├── TranScripts/.claude/commands/                           (7 files)
    ├── KDG/.claude/commands/                                   (1 file)
    └── drupal-v2-sandbox/.claude/commands/                     (1 file)
```

`context-warn.py` checks the hub transcript on `PostToolUse` and `UserPromptSubmit`, warning once per session at 50%, 60%, and 70% of the auto-compaction window so the session can be handed off before compaction. Register it in `settings.json` with `"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/context-warn.py"}]}]` and `"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/context-warn.py"}]}]`.

**The hand-off gate.** At 35% free on the status line the hub takes on nothing new. `context-warn.py` writes `~/.claude/state/hub-gate.<session>`; while it is there `hub-handoff-guard.py` refuses `Agent`, `Task` and `Workflow`, `lane.sh` refuses start, resume and send, and `lane-watch-guard.py` stops the turn once to ask for the hand-off file, then after every reply prints `/clear` and `/prep`, each on its own line, or says the file is NOT written yet. Once the session has handed off or is gated, `lane_watch.sh` holds its wakes for the next session. Only an emergency gets through: `EMERGENCY`, `OUTAGE`, `SECURITY` or `RELEASE AT RISK` in capitals on a report's first line, a new client alert, `HUB_EMERGENCY="why"` before `lane.sh`, or an Agent description starting `EMERGENCY:`. A report saved again with nothing new wakes nobody. A person installs the whole set with `scripts/install_hub_handoff_guard.py` (its docstring has the one command and the undo). Change the line with `AFA_HANDOFF_GATE_FREE_PCT`.

`coop-scrubber.py` (a `PostToolUse` hook) rewrites a tool's result in a co-op folder so every person's name, email address and phone number is a placeholder before a vendor model reads it; elsewhere it does nothing. The work is in `scripts/coop_scrubber.py`; `scripts/coop_roster_build.py` builds the private roster at run time and prints counts only; `scripts/coop_scrubber_install_presidio.sh` sets up the Presidio venv. The folder patterns, the roster and the venv are private and never come into this repo. Register it with `"PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/coop-scrubber.py"}]}]`. Tests: `scripts/tests/test_coop_scrubber.py`, `test_coop_roster_build.py`, `test_coop_scrubber_hook.py`.

The guard corpus (`global/.claude/hooks/tests/corpus/`, run by `hooks/tests/test_guard_corpus.py`) keeps real commands the no-AI wall, `secret-guard.py` and `docker-first-guard.py` refused or must refuse, one JSON case each, labelled allow or refuse, with `__HOME__` for every home path. The test feeds each case to the three hooks as JSON on stdin (never runs it) in a made-up home: a refuse case must be refused by its named guard, an allow case must pass every hook, and a false refusal not yet fixed is listed in `corpus/known-open.txt` with its issue number (it fails once a fix lands, so the line must go). `scripts/guard_corpus_collect.py` stages cases from refusal notes outside any git repo, printing counts only. Tests: `scripts/tests/test_guard_corpus_collect.py`.

Rule G of `secret-guard.py` (it refuses a command that could read or copy the mail token's folder) asks the operating system before it guesses from a command's words. On every refusal it checks the folder of the mail tool, `~/.config/afa/gmail`, and the one `AFA_GMAIL_DIR` names: when the kernel says this user may not enter it (a folder owned by root with mode 0700), nothing can be read there, so a refusal that came only from reading the command's text (a log loop with `${n// /-}` in it) is lifted for every command, with no parsing of the command at all (six reviews each found a new spelling that beat a text parser, so the kernel is the whole decision). A Gmail send address stays refused everywhere, and a folder that is open, or missing and ours to create, keeps the strict reading. On a machine with no mail token, a person makes the lock with `sudo python3 -I global/.claude/scripts/install_mail_lock.py --apply --owner LOGIN` (check first without sudo; `--undo` takes it back, and the mail tool cannot save a first sign-in token while the lock is on). It leaves alone any folder that is already there and is not its own placeholder (an empty folder of the owner's too: remove that leftover first). A lane account with another home gets the lift only when its own folder is locked too. Tests: `global/.claude/scripts/tests/test_secret_guard_kernel.py` and `test_install_mail_lock.py`.

`output-scrubber.py` (a `PostToolUse` and `PostToolUseFailure` hook) masks secret values (keys, tokens, passwords) in what any tool printed before a model reads them, then runs the co-op scrub above in the same process, so it is registered in place of `coop-scrubber.py`. A hook can only rewrite a call that succeeded, so Bash calls also run through `scripts/shell_scrub_prefix.sh` (set as `CLAUDE_CODE_SHELL_PREFIX` in `settings.json`), which hands each one to `scripts/shell_scrub_wrapper.py` to filter its output at every exit code. The rules live in `scripts/secret_scrubber.py`. Known gaps: a value split across two lines can pass, and a few lines of ordinary code read through the shell get masked (read that file with the Read tool instead). To turn the Bash filter off, create the file `~/.claude/state/shell-scrub-off`; while it exists, every Bash call says on its error stream that its output is not being masked. The `settings.json` line must be one bare absolute path to the script, with no spaces, quotes, `$HOME` or `~`: Claude Code runs the prefix through a shell for Bash calls and hooks, but to start a connector (an MCP server it launches itself) it uses the whole prefix text as the path of one program, so any other form starts no connector. The copy in this repo holds `__HOME__` where the home folder goes, so it carries no username, and the restore steps below fill it in.

`own-review-merge-guard.py` (a `PreToolUse` hook on `Bash`) stops every session from merging in a repo where we are a guest on someone else's team. Those repos are named in a private list, `~/.config/afa/own-review-repos.txt` (one `OWNER/REPO` or `OWNER/*` per line), which never comes into this repo. It refuses `gh pr merge` with any flag, a `gh api` or `curl` write to a merge address, a push to `main` or `master`, and, in any repo, a merge sent as a GraphQL mutation or one whose repo it cannot read. With the list missing it refuses every merge until a person puts the list back. `scripts/lane_merge.py` refuses the same repos. A lane merges with exactly `python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO` (the one permission allow rule `Bash(python3 -I /usr/local/lib/afa-merge/lane_merge.py *)` covers that form only, and the script refuses to run without `-I`); a person installs `lane_merge.py`, `merge_gate.py` and `sound_yes.py` (guard-install), because `list-file-guard.py` stops a session writing, moving or removing them once it is live. The hook reads the command's text only, so a script file or a `gh` alias that merges is not seen; the other team's branch protection is the layer behind it. Register it with `"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/own-review-merge-guard.py", "timeout": 5}]}]`, and copy the file into place before adding that entry.

`list-file-guard.py` (a `PreToolUse` hook on `Bash` and the edit tools) stops a session from changing the two private lists the merge rules read, `~/.config/afa/merge-repos.txt` (repos a lane may merge in) and `~/.config/afa/own-review-repos.txt` (repos nobody here merges in), and from changing its own installed copy. A session runs as the same user as the person, so without it a session could add a repo to the first list or take one off the second. It refuses `Write`, `Edit`, `MultiEdit` and `NotebookEdit` on those files however the path is spelled, and a `Bash` command that names a list file, reaches one through a folder change, a wildcard, a brace word or a symlink, or moves, removes, links, re-permissions or unpacks into the folders that hold them. The text of a commit or pull request message is checked like any other words, so a message that names one of those folders beside a word such as `rm` or `find` goes in a file (`git commit -F`, `gh pr create --body-file`). Reading a list with the `Read` tool stays allowed, and a person edits the lists in a plain terminal. A check that runs longer than 3 seconds is refused, so padding a command does not switch the guard off. It is a tripwire for direct and careless edits, not a wall: a script file that does the edit, or a path built from pieces, is not seen, and the sturdy fix is lists the session's user cannot write. Register it with `"PreToolUse": [{"matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/list-file-guard.py", "timeout": 5}]}]`, and copy the file into place before adding that entry.

`clip-auto.py` (a `Stop` hook, hub session only) puts the reply's last fenced code block on the Windows clipboard through `scripts/clip_put.sh` when that block is a single line, then reads it back; a lane, a block of two or more lines, or no block copies nothing. It also copies nothing that looks like a secret: the line goes through the same checks as `secret-guard.py` (token and key shapes, password assignments, credential paths, real values from the env files), and if those checks, or `scripts/known_secrets_scan.py` (the env-file scanner, which `secret-guard.py` skips without a word when it is missing), cannot be loaded it copies nothing. Only the last non-empty text block of the turn counts, never a fenced line in a user message or a tool result. A helper that hangs is killed with everything it started when its 20-second timeout ends. It writes one result line to `~/.claude/state/clip-auto.log` and never blocks a turn. Install the file first, then a person adds the `Stop` entry from `global/dotfiles/settings.json`. Off switch: `CLIP_AUTO=off`. Tests: `hooks/tests/test_clip_auto.py`.

`ask-card-guard.py` (a `PreToolUse` hook on `AskUserQuestion`, the question card) and `bare-reference.py` (a `Stop` hook) put three habits where they are needed instead of in a rules file a session has to remember. The card guard refuses a card that holds more than one decision, a card whose first option is not "Hold, ask me again" (a click to focus the window picks option 1), a card that names a pull request, issue or card by number without saying what it is and giving its full `https://` address, and a card about a draft, sent mail or a merge when no live lookup ran since the owner's last message. `bare-reference.py` sends a reply back once when it names such an item by number alone, or hides its address in a code block where the terminal will not make it clickable. `unverified-pending.py` (the older `Stop` hook, context only) now also flags a draft or pull request listed as waiting on the owner with no live lookup that turn. The one exception is the Blast Radius "Run it?" dialog of the `afa-mods` plugin: it quotes the held command word for word, so only the reference and live-lookup rules skip it, and only when the card has one question starting "Blast Radius stopped a command before it ran:" and exactly the two options "Hold, ask me again" then "2 - Run it" (the one-decision and Hold-first rules still apply). Install the three files first, then a person adds the two entries from `global/dotfiles/settings.json`. Off switches: `ASK_CARD_GUARD=off`, `BARE_REFERENCE=off`, `UNVERIFIED_PENDING=off`.

`moment-lines.py` puts the rest of those habits on one table instead of one hook each. Every row of a private, tab-separated table (it names clients and repos, so it lives in the private workspace repo at `~/repos/hub/rules/moment-lines.tsv`, never here) says when it fires (the owner's message, a tool call whose name it matches, or a finished reply), whose session it is for (the hub, a lane, or all), a pattern, an optional "unless" pattern, and what to do: add its one line to the model's context once per session, refuse the call the first time, or refuse it every time the "unless" pattern is missing. A reply row sends the reply back once. At most three lines fire per event, and anything it cannot read lets the call through. Adding a habit is one table row; check it with `python3 ~/.claude/hooks/moment-lines.py --check`. A tool row naming a tool the `PreToolUse` matcher does not cover also needs the matcher widened. Install the file first, then a person adds its three entries (`UserPromptSubmit`, `PreToolUse`, `Stop`) from `global/dotfiles/settings.json`. Off switch: `MOMENT_LINES=off`.

**Totals:** 73 global commands + 3 dotfiles + 90 project commands across 8 repos = **166 backed-up files**.

## Restore on a new machine

Clone this repo anywhere, then pick the scenario you need.

### Scenario A — Full restore (global + all repo commands)

```bash
# Global commands and dotfiles
mkdir -p ~/.claude/commands
cp -a global/.claude/commands/. ~/.claude/commands/
cp global/dotfiles/settings.json ~/.claude/settings.json
sed -i "s|__HOME__|$HOME|g" ~/.claude/settings.json   # the shell prefix must be one bare absolute path (see output-scrubber.py above)
cp global/dotfiles/statusline-command.sh ~/.claude/statusline-command.sh
chmod +x ~/.claude/statusline-command.sh
mkdir -p ~/.claude/workflows ~/.claude/agents ~/.claude/skills
cp -a global/.claude/workflows/. ~/.claude/workflows/
cp -a global/.claude/agents/. ~/.claude/agents/
cp -a global/.claude/skills/. ~/.claude/skills/
mkdir -p ~/.claude/scripts && cp -a global/.claude/scripts/. ~/.claude/scripts/   # jev_precheck.py reads its key from ~/.config/typesafe/api-key; openclaw_tray.py reads the tray token at run time (neither backed up)
mkdir -p ~/.claude/hooks && cp -a global/.claude/hooks/. ~/.claude/hooks/
uv tool install graphifyy==0.9.23 && graphify install --platform claude   # graphify is third-party: reinstall it, don't back it up

# All project commands (assumes ~/repos/<name>/ already exists — clone those first)
for d in repos/*/; do
  name=$(basename "$d")
  mkdir -p ~/repos/"$name"/.claude/commands
  cp -a "$d/.claude/commands/." ~/repos/"$name"/.claude/commands/
done
```

### Scenario B — Global only

Use this if you're setting up a new shell environment but don't need the project repos yet.

```bash
mkdir -p ~/.claude/commands
cp -a global/.claude/commands/. ~/.claude/commands/
cp global/dotfiles/settings.json ~/.claude/settings.json
sed -i "s|__HOME__|$HOME|g" ~/.claude/settings.json   # the shell prefix must be one bare absolute path (see output-scrubber.py above)
cp global/dotfiles/statusline-command.sh ~/.claude/statusline-command.sh
chmod +x ~/.claude/statusline-command.sh
mkdir -p ~/.claude/workflows ~/.claude/agents ~/.claude/skills
cp -a global/.claude/workflows/. ~/.claude/workflows/
cp -a global/.claude/agents/. ~/.claude/agents/
cp -a global/.claude/skills/. ~/.claude/skills/
mkdir -p ~/.claude/scripts && cp -a global/.claude/scripts/. ~/.claude/scripts/   # jev_precheck.py reads its key from ~/.config/typesafe/api-key; openclaw_tray.py reads the tray token at run time (neither backed up)
mkdir -p ~/.claude/hooks && cp -a global/.claude/hooks/. ~/.claude/hooks/
uv tool install graphifyy==0.9.23 && graphify install --platform claude   # graphify is third-party: reinstall it, don't back it up
```

### How changes reach main

`main` is protected (set 6 Nov 2026): nothing is pushed to it directly, every change arrives in a pull request, and the `pytest` and `shell`
checks must both pass before it merges. The rule applies to admins too, so an emergency push or a merge on a red check needs the protection
lifted first (repo Settings, Branches).

### Updating a machine that already runs (install after a merge)

Scenarios A and B are for an empty machine: their `cp -a` lines overwrite every file, so on a machine with live files they
would also overwrite a file edited after its last commit, or one that was left older than the repo on purpose. After a merge
use the install script instead. It copies only the files that changed since the last install, and refuses a file whose live
copy matches neither the old nor the new repo version (a live edit), printing its name.

```bash
cd ~/repos/Claude_Commandz && git pull
python3 global/.claude/scripts/install_global.py --dry-run   # what would be copied, what would be refused
python3 global/.claude/scripts/install_global.py             # copy it; the commit is recorded in ~/.claude/state/install-global-commit
python3 global/.claude/scripts/install_global.py --status    # every live file that differs from the repo: "stale" or "live edit"
```

First run on a machine with no record: `--status`, deal with each "live edit" (commit it into the repo, or discard it), then
`--record` (or pass `--from <commit>`). `--include-stale` also reinstalls the stale files `--status` lists. It covers scripts,
hooks, workflows, agents and skills. Tests: `python3 -m pytest global/.claude/scripts/tests/test_install_global.py`.

#### Installing just the scripts, straight from origin/main (`install_scripts.py`)

`install_scripts.py` installs `global/.claude/scripts/` into `~/.claude/scripts/` from what is merged on origin/main. It reads
the files from git, never from a working folder, so a half-edited checkout can't leak into the live scripts. It prints a
per-file summary first (new, changed, same, drift) and asks `Install? [y/N]` before it copies anything. A live file that
matches no earlier repo version is listed as drift and left alone. A script that reads the no-AI wall from
`~/.claude/no-ai-wall/` (lane.sh) is held back, and not copied, while that folder lacks any of the files lane.sh reads from it; the
summary then prints the exact `global/.claude/no-ai-wall/install.sh` command a person runs first (6 Nov: a lane.sh installed
without that folder refused to start any lane). No-AI-wall files and settings files are skipped without
being read. It backs up every file it replaces and writes an `undo.sh` beside the backup under
`~/.claude/state/scripts-install-backups/`; a failure part way puts every file back. A person types the one command:

```bash
( set -e; export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_NO_REPLACE_OBJECTS=1; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; git -c core.hooksPath=/dev/null clone -q --no-checkout https://github.com/TortoiseWolfe/Claude_Commandz.git "$T/r"; python3 -I <(git -C "$T/r" show origin/main:global/.claude/scripts/install_scripts.py) --repo "$T/r" --no-fetch )
```

The command makes a fresh clone of GitHub's repo in a temp folder, with no system or user git config, and runs the installer from that clone only. It never runs git against `~/repos/Claude_Commandz`: a model session can write that clone's config (`core.fsmonitor`, `core.sshCommand`, `include.path`) and its refs, and the command runs as you. The temp folder is removed when the command ends.

Flags: `--dry-run` (summary only), `--yes` (skip the question), `--list-same`, `--strict`, `--repo`, `--home`, `--ref` (a branch or a commit), `--only FILE...` (install just the named files from the scripts folder, with the same backup, undo, drift and wall checks; a name not in the tree at the ref stops the run with exit 2 before anything changes). Last line is
`INSTALL OK ...` or `INSTALL FAILED ... after undoing itself`. Exit codes: 0 for `INSTALL OK` even when a drifted file was left alone
(the last line still says `drift N`, so a `set -e` script that runs the wall installer next reaches it; issue 148), 1 when a file was held back
until the wall is installed (or, with `--strict`, when a file drifted), 2 could not run, 3 not confirmed. Tests: `python3 -m pytest global/.claude/scripts/tests/test_install_scripts.py`.

#### A live file the 7 Dec rebuild left as drift: the adoption tag

The repo was rebuilt on 7 Dec 2026 to take private values out of its public history, so a live script from before that day
matches no commit on `main` and the installer calls it DRIFT. `--only FILE... --adopt-old-history` replaces such a file, but only when
some ref in the clone holds that exact file, and the fresh clone gets only what is on GitHub. The old history itself never goes back
on GitHub. Instead the tag `install-adopt-old-history-2026-11-28` points at one parentless commit that holds just the two drifted
files that mattered, `openclaw_dispatch.py` and `tests/test_openclaw_dispatch.py`, as they were live on 28 Nov 2026 (each
checked by key against the private terms list before it was pushed: no hit). A person takes the one-line command above and adds the two flags just before its closing parenthesis, ending it with:

```bash
--only openclaw_dispatch.py --adopt-old-history )
```

Add `--dry-run` first to see the one line `changed  openclaw_dispatch.py`. Add more files to `--only` for each script a merged pull
request changed (`lane.sh`, `lane_board.py` and the like are plain "changed" and need no flag; only a file listed as DRIFT needs
the tag). The backup and `undo.sh` work as for any install, so the 28 Nov copy can be put back.

### Turning the Docker-first guard on or off (a person runs this, never a session)

Jonathan's rule (18 Nov 2026): "always Docker first! for all our projects". `install_docker_first_guard.py` is a small standalone
installer for that one hook. It is on purpose not part of `install_global.py` or `install_scripts.py`: the public repo was
scrubbed, and a blind repo-wide hook sync could arm other live guards with placeholder text. It does three things; the first two, in order: it
copies `global/.claude/hooks/docker-first-guard.py` to `~/.claude/hooks/`, then merges one `PreToolUse` entry (matcher `Bash`) into
the live settings file. The merge parses the JSON, adds nothing on a second run, keeps the file's own indent, and leaves a file
that is not valid JSON alone. A backup and an `undo.sh` go to `~/.claude/state/docker-first-guard-backups/<stamp>/`. It then proves
the result: `npm --version` must pass and `npm ci` must be refused with the quoted rule. The last line is `PASS ...` or
`FAIL <exact reason>` (after a failure it puts every file back). No exemption file is created; that waits for Jonathan's word.

The same run also refreshes every other hook under `global/.claude/hooks/` (`.py` or `.sh`) that is already live in `~/.claude/hooks/`
and differs from the repo file, so one command installs every fixed guard. Because this step copies other hooks, the protection is the
rules below, not the narrowness of the command. The checkout must stand exactly at `origin/main` (run `git fetch origin main` and check
out `origin/main` first; otherwise the whole step is skipped with a warning). Then git decides, nothing is guessed: the repo file is
clean against `HEAD`, the live copy equals some earlier committed version of that path, the live copy is not a symlink, and the new
file carries no scrub placeholder text (`@example.com`, `REDACTED`, `<redacted`, `PLACEHOLDER`) that the live copy lacks. A hook that
fails a check is skipped with a `SKIPPED` line, never overwritten (a live copy that matches no commit is a live-only edit; today
`muse-drafts.sh` is one). A hook that is not live is never added. Each refreshed hook is backed up first, proved byte-equal and compiled (`bash -n` for `.sh`), and `secret-guard.py` is
also run as Claude Code runs it (`ls -la` passes, a read of the mail token's folder is refused). One failed proof puts everything
back. `--dry-run` lists the refreshes; `--hooks-src none` turns the step off.

```bash
cd ~/repos/Claude_Commandz && git pull
python3 global/.claude/scripts/install_docker_first_guard.py              # install (safe to run again)
python3 global/.claude/scripts/install_docker_first_guard.py --uninstall  # the off switch: entry out, then the file
python3 global/.claude/scripts/install_docker_first_guard.py --dry-run    # say what would change, change nothing
```

Flags: `--home` (default `~/.claude`), `--source`. Exit 0 = PASS, 1 = FAIL after undoing itself, 2 = could not start. The same entry
is mirrored in `global/dotfiles/` and checked by `test_settings_hooks.py`. Tests:
`python3 -m pytest global/.claude/scripts/tests/test_install_docker_first_guard.py`.

### No password or key in a commit or a push (a person runs this, never a session)

A check that runs at `git commit` and again at `git push` in your own repos (accounts TortoiseWolfe and TurtleWolfe, and
repos with no hosted remote). It stops:

- what gitleaks knows by its shape (cloud keys, private keys, tokens);
- any value this machine already holds in an env file under `~/repos`, compared by fingerprint;
- a value written straight after a name like PASSWORD, SECRET, TOKEN or KEY in compose, env, yaml, json and config files,
  placeholder words included (a `${VARIABLE}` or an empty value passes);
- a password written into a web or database address, in any file;
- a `.env` file with values in it.

A refusal names the file, line and kind, never the value. If the check cannot run, nothing is committed or pushed.

```bash
python3 ~/repos/Claude_Commandz/global/.claude/scripts/install_commit_check.py install   # safe to run again
python3 ~/repos/Claude_Commandz/global/.claude/scripts/install_commit_check.py undo      # the off switch
python3 ~/repos/Claude_Commandz/global/.claude/scripts/install_commit_check.py status    # LIVE ON n of n own repos
```

A repo that cannot be covered (say its `.git/config` belongs to another user) does not stop the others: `status`, and the
end of `install`, print a `NOT LIVE` line for it with the reason. `undo` likewise names any repo whose include line it could
not remove, or cannot check, and exits 1. It leaves a `.git/config` owned by another user or group as it is.

It needs a `gitleaks` program on `PATH` or in `~/.local/bin`. One run of `install` points git's global `core.hooksPath`
at the check; each repo's own hooks still run after it. Each of our repos also gets an include line at the end of its
`.git/config`, so a hook setting it has or gains later (husky) cannot switch the check off; a new clone gets the line at its
first checkout or commit. A lane's push from inside `lane_hide_secrets.sh` runs the same check outside the
sandbox. Inside the sandbox the env files are hidden, so there the comparison with known values waits for the push.

**A false alarm** is excused by one reviewed line, printed with the refusal, added to the repo's `.gitleaksignore` and
staged. It covers that one finding in that file only (the line, or the whole of a multi-line key or `.env` file), and stops
counting when any of it changes. An entry gitleaks itself wrote there (`file:rule:line`, with or without the commit in
front) keeps working.

What it does not cover:

- `--no-verify` skips every git hook, so GitHub's push protection is the check on the server side;
- commits made under another account or inside a container, until they are pushed from here;
- a commented-out setting (a line starting `#` or `;`) is not judged by its name;
- items of a list under a secret name (`API_KEYS:` then `- word`) are not judged by that name;
- a commit message, and commits made by `cherry-pick`, `rebase` or `git am`, are first read at push;
- git skips a hook that is deleted or no longer executable, and a `core.hooksPath` in a worktree's own config
  (`extensions.worktreeConfig`) beats the include line;
- a repo made with `git init` that gets its own hook setting before its first commit: run `install` again (`status` shows
  it as NOT LIVE);
- a repo's own `push-to-checkout` or `proc-receive` hook stops running while the check is on.

A tool that writes its hooks into git's hook folder (graphify, git lfs, pre-commit) finds ours there, so run its install
with care. Each commit reads the env files under `~/repos`, which takes some seconds.

Tests: `tests/test_git_secret_hook.py` (a stand-in gitleaks); the proof with the real program and made-up values in a
throwaway home is `python3 global/.claude/scripts/tests/prove_commit_check.py`.

### Installing the no-AI wall (a person runs this, never a session)

The wall's five files (the guard, its module, its shell helper, the resolver `secret_resolve.py` and the cleanup command below) live in `~/.claude/no-ai-wall/`, a folder sessions cannot change, except by running the cleanup command below, which only moves strays out. One command installs them from a named
commit (it reads git, never the working tree or the network), backs up every live file it replaces, moves the hook entry in
`settings.json`, removes the three old copies, and proves the result. It moves only the wall. The usual install step for the other
global files (`install_global.py --include-stale`) runs only if you add `--with-tooling` before the commit; a copy of every stale
file at once is how lane.sh was broken on 6 Nov, so use `install_scripts.py` (above) for those. If the live lane.sh still reads the
old wall folder, the default run refuses and undoes itself:

```bash
bash <(git -C ~/repos/Claude_Commandz show <commit>:global/.claude/no-ai-wall/install.sh) <commit>
```

The last line it prints is `WALL OK <commit> refused <n>/<n> ordinary <n>/<n>`, or `WALL FAILED <reason> after undoing itself`.
The backup folder, `~/.claude/state/no-ai-wall-backups/<date>-<commit>/`, holds `undo.sh`; `bash <that folder>/undo.sh` puts everything back.
Tests: `python3 -m pytest global/.claude/scripts/tests/test_no_ai_wall_install.py`.

#### Cleaning stray files out of the wall's folder

A script can drop a file into `~/.claude/no-ai-wall/` unseen, and no session may write there to take it out. The wall's own
cleanup command does it. It looks only at its own folder, leaves the five wall files alone (and the half-written copy an install makes, named with a dot in front and `.new` at the end, while it is an ordinary file with one name; under that name anything else is a stray), and takes no path or file name from
whoever runs it. A dry run lists what does not belong; `--apply` moves each stray (never deletes it) into
`~/.claude/state/no-ai-wall-strays/<date-time>/` and adds one line per move to `~/.claude/state/no-ai-wall-cleanup.log`
(name, kind, size and, for an ordinary file up to 1 MB, a checksum; never file content). It refuses to move anything when the holding folder or the log is a
link or the wrong kind of thing.

```bash
python3 -I ~/.claude/no-ai-wall/wall_cleanup.py            # dry run: list only
python3 -I ~/.claude/no-ai-wall/wall_cleanup.py --apply    # move the strays
```

On exit 0 or 1 the last line it prints starts with `WALL` (`WALL CLEAN`, or `WALL STRAYS <n> ...`); on exit 2 or 3 it prints nothing on standard output, and the reason (after any notes it held back) goes to the error stream. Exit codes: 0 fine, 1 a warning or a move
that failed, 2 wrong arguments, 3 refused with nothing moved. Tests: `python3 -m pytest global/.claude/scripts/tests/test_wall_cleanup.py`.

#### Vetted counts-only scripts (a person writes the registry, never a session)

A script that moves member data between machines but prints only counts, pass/fail and exit codes (never a row, a dump line or an error text) can be given its data folder (`--out`, `--in`) even when that folder is on the no-AI list, because no model reads what the script writes there. Jonathan, 14 Dec 2026: "if it's not seeing any member data then what's the fucking issue?" The wall reads a private registry, one line per script: `<script path> <sha256 of the file> <subcommand>=<flag>[,<flag>] ...`. The user's copy is `~/.config/afa/no-ai-counts-only.txt` (`NO_AI_COUNTS_FILE` in tests); once the root copy of the list exists, only the root-owned `/etc/claude-code/afa-no-ai-counts-only.txt` counts (a person installs it with sudo, mode 0644, like the list). No file, a bad line or a changed script means no exception.

The exception is narrow. It applies only when the whole command is one bare `/usr/bin/python3 -I <script> [--env V] <subcommand>` followed by `--flag value` pairs, with the script path resolved (no symlink, no `..`), the interpreter an absolute path root owns in a folder only root writes (no PATH lookup), and its sha256 equal to the registry's. Only the value of a flag the registry names for that subcommand is excused (`export=--out`, `restore=--in`); `--report` and every other operand are judged as before. `cat`, `grep`, `cp`, Read, a docker mount, a redirect, a pipe, `;`, `&&`, `bash -c`, `timeout` and a `NAME=value` prefix still refuse the folder. This loosens a guard; the loosening is the registry's lines. Tests: `python3 -m pytest global/.claude/scripts/tests/test_no_ai_wall.py` (class `CountsOnlyScripts`).

#### Locking the wall with the operating system (a person runs this with sudo, never a session)

Jonathan's pick of 4 Dec 2026, "Lock with the OS". Everything above guards the wall's folder by reading each command's text and guessing whether it could change the folder, which is why ordinary commands were refused by mistake. The lock replaces that guess, for the wall's own folder and the managed settings, with the kernel (root owns them). The shell sandbox that would also have let the kernel refuse a listed file to every shell command is OFF BY DESIGN since 13 Dec 2026 (Jonathan's call: under it bwrap showed placeholders for the listed files, and gh and ps failed), so a shell command's reach into a listed file stays the hook's and the deny rules' to refuse. `scripts/install_wall_lock.py` puts the wall's five files in `/usr/local/lib/afa-wall` (owned by root, writable by nobody else) and registers the wall's hook in Claude Code's managed settings file, `/etc/claude-code/managed-settings.json` (also root's), which a session cannot switch off. The wall (`no_ai_wall.kernel_locked()`) finds itself NOT kernel-locked with the sandbox off, on purpose, so its text checks about its own folder (rules W7 and W8) stay on. The no-AI list and the `settings*.json` files keep their text guard: the list is the user's own private file, and the other guard hooks are still registered in `~/.claude/settings.json`.

Two commands, in a terminal, with `<commit>` the merged commit the files come from, written as its full 40 characters (`git rev-parse <commit>` prints it). The installer itself is fetched from GitHub at that commit, not from the local checkout: the install runs as root, and a checkout is a folder a session can write to (a session cannot change a commit GitHub holds). The five wall files are then read from the local checkout, but every object on the way (the commit, each folder, each file) is hashed again and must match its name, and git runs as the user, so a checkout a session changed by hand is refused:

```bash
U=https://raw.githubusercontent.com/TortoiseWolfe/Claude_Commandz/<commit>/global/.claude/scripts/install_wall_lock.py
curl -fsSL "$U" | python3 -I - --commit <commit>               # check only, no sudo, changes nothing
sudo -v && curl -fsSL "$U" | sudo python3 -I - --commit <commit> --apply   # install
```

The check prints one line per fact and ends `LOCK CHECK ready <sha>` (go ahead), `LOCK CHECK installed <sha>` (nothing to do; a managed file that still has the sandbox on is `ready`, so run `--apply` again to switch it off) or `LOCK CHECK problem: <what>`. The install ends `WALL LOCK OK <sha> locked n/n denied n/n` (on a real machine `locked 5/5`: two reads of a listed path, the shell copy into the wall folder, and the two stub checks; in the throwaway folder of the Docker proof `locked 6/6`, because the two test-folder edits take the place of the shell copy and the shell copy there has no real folder to aim at), or `WALL LOCK FAILED <reason> after undoing itself`. It proves the lock before it says OK: the managed hook refuses a listed path and allows ordinary work, a shell copy into the wall folder is refused by the hook, the wall reports itself not kernel-locked (sandbox off, W7 and W8 on), and as the user the kernel refuses every write, rename and delete in the wall folder and the managed file. It then runs the daily routine in a fresh Claude Code session under the lock (one cheap model, each command its own Bash call): `clip_put.sh` with a read-back of the Windows clipboard (this overwrites the Windows clipboard of whoever runs the install), `lane.sh --status` and `--tmux-check` (which says `TMUX OK` only when tmux's server answers), one `lane_watch.sh` pass, `ps_redacted.sh ps aux`, a write in `~/.claude/state`, `~/.claude/state/lanes` and `~/repos`, `gh pr view` and `docker ps`; it judges what each call printed, and any failure undoes the install (`WALL LOCK FAILED the routine does not work under the lock: ...`). The routine runs in an ordinary shell (no sandbox), so it proves gh, ps, docker, tmux and the clipboard work. The excluded-command rows below stay in the managed file but do nothing while the sandbox is off. A few exact forms of four scripts run outside the sandbox (by `~/.claude/scripts/<name>` and by full path): `clip_put.sh`, `lane.sh --status`, `lane.sh --tmux-check` and `lane.sh --send`, `lane_watch.sh --max-min`, `--wake-counts` and `--recycle-once`, and `ps_redacted.sh ps aux` and `ps_redacted.sh ps -eo pid,etime,args`. The sandbox closes the bridge to Windows, tmux's socket and the real process list. Each row is as narrow as its script: a script that runs what it is given (`ps_redacted.sh` with another program, `lane_watch.sh --check`, which `lane_watch.sh` now refuses while the wall lock is installed) has no wide row, and starting a lane stays sandboxed because it can launch engines that run outside Claude Code's sandbox. `~/.claude/scripts` is in the tamper list, so a session cannot change those files, but `lane.sh --send` types into any running lane's tmux window outside the sandbox. The backup and `undo.sh` are in `/var/lib/afa-wall-backups/lock-<date>-<commit>/`, root's folder and root's script (run it with `sudo bash`), because undo runs as root and a session must be able to write nothing it reads. The managed hook starts the interpreter by its absolute path, `/usr/bin/python3`, never a bare `python3` that the user's `PATH` could point at a program of a session's own; the installer's own check reads it back from the managed file. The installer refuses a symlink at `~/.claude`, its `settings.json` or its `no-ai-wall`, and every touch of a path inside the user's folder (reading and writing `settings.json`, removing the old wall folder, and in `undo.sh` the restores) is done as the ordinary user, never as root, so a link a session swaps in while the install runs can only make the user change the user's own files; root never opens a path inside the user's folder (the user packs the old wall folder and reads settings.json, and root keeps the bytes in its own backup folder). Once the lock is installed `no-ai-wall/install.sh` refuses to run (it would put a session-writable copy back), `wall_cleanup.py` has nothing to clean, `lane.sh` reads the locked copy first, and a later wall update is the same `--apply` with a newer commit. A session that was already running when the lock went in still holds the old hook entry in memory, and a hook whose script is gone exits 2, which Claude Code reads as a refusal of every command; so `--apply` leaves one stub, `~/.claude/no-ai-wall/no-ai-wall-guard.py`, that hands the call to the locked wall, and proves it (a listed path refused, a plain read allowed). Such a session keeps working with the wall's own refusals; restart it when convenient, and delete the stub once none is left (`undo.sh` puts the old wall back). Docker (issue 82): `docker *`, `timeout N docker *` for the lengths the lane rules use, and `docker-heavy.sh` (by name, as `~/.claude/scripts/docker-heavy.sh` and by its full path) are on the sandbox's `excludedCommands` list, because the sandbox closes the Docker socket; `docker-heavy.sh` refuses anything after `--` that does not start with `docker`, so naming it opens no more than `docker *` does.

Limits the lock does not remove: it does not clear the read-guard false refusals (issues 499 and 503), which are about `secret-guard.py` and the wall's read checks and not about the wall's folder; a nested `claude --bare` run skips hooks; Claude Code rewrites a user's settings file through a temporary file and a rename, so making one file in a user-owned folder root's is no lock, which is why `settings*.json` stays text-guarded. Tests: `python3 global/.claude/scripts/tests/test_no_ai_wall_lock.py`, `test_install_wall_lock.py`, and the throwaway-container proof `bash global/.claude/scripts/tests/run_wall_lock_docker.sh` (a real root install for a made-up user, the kernel's refusals, the corpus replayed on the locked wall, the undo byte for byte).

### Scenario C — Single repo only

```bash
# Example: restore just ScriptHammer's commands
mkdir -p ~/repos/ScriptHammer/.claude/commands
cp -a repos/ScriptHammer/.claude/commands/. ~/repos/ScriptHammer/.claude/commands/
```

## Coverage

| Repo | Commands | Notes |
|---|---|---|
| ScriptHammer | 23 | SpecKit workflow, `prep-operator`, `fetch-test-results` |
| TurtleWolfe | 23 | Parallel to ScriptHammer, diverged `prep-operator` and `dispatch` |
| good_prompt_bad_prompt | 14 | `prime-*` role variants, `debrief`; `mercor-*` excluded |
| SpokeToWork---Business-Development | 13 | SpecKit + `prep-operator`, `dispatch`, `prime` |
| PeerMentor | 8 | SpecKit only |
| TranScripts | 7 | LinkedIn/Facebook extractors, transcript cleaners |
| KDG | 1 | `prime-interview` |
| drupal-v2-sandbox | 1 | `site-audit` |

**Repos with no `.claude/commands/` directory** (not backed up): `ada-stair-generator`, `ScanDo`, `Template-Library`, `GrimGlow_planning`, `HR24`, `Trinam_23`, `RedWood-Blog`, `nextjs-tutorial`, `sandbox`, `sandbox_b`, `sandbox_oneshot`, `SpokeToWork` (the app — distinct from `SpokeToWork---Business-Development`).

## Exclusions

- **`mercor-*` commands** in `good_prompt_bad_prompt` are intentionally dropped. They are ephemeral evaluation tooling tied to a specific contractor workflow and not worth preserving across machines.

## Lane dispatcher

`global/.claude/scripts/lane.sh` starts work in a named tmux window and keeps a hand-off folder under `~/.claude/state/lanes/` for the prompt, report, and logs.

```bash
lane.sh [--dry-run] [--engine claude|codex|copilot|agy|opencode|local] [--effort <level>] [--connectors|--no-connectors] [--allow-client] [--allow-low-tier] [--console [--headless]] [--interactive] <name> <repo-dir> <model> <prompt-file>
lane.sh --status | --send <name> <text> | [--dry-run] [--console] [--connectors] [--allow-low-tier] --resume <name>
lane.sh --help
```

Claude is the default, so existing calls continue to use Claude Code. `--console` keeps Claude on Console credits, and `--headless` runs Claude without an interactive session. **Console routing (17 Dec 2026):** a Claude start that needs no connector (the name does not end in `-mail`, the prompt has no Gmail, Calendar or Drive words, no `--connectors`) goes to `--console --headless` by itself when `console_probe.py` says the Console key has credit (the answer is cached 5 minutes in `~/.claude/state/console-probe-cache`), and lane.sh prints a `# routed to the Console key` line. `--interactive` keeps a window on the subscription, for a lane the hub will type into; `AFA_CONSOLE_ROUTE=off` turns the routing off; a `--restart` of a lane whose last row was on the subscription stays there. Tests: `tests/test_lane_console_route.sh`. Codex, Copilot, agy, OpenCode and local run headless and save their output in `out.log`; `--status` reports whether each log is still running or has an exit code. `--send` types a message into a live window, and `--resume` resumes a Claude session. Claude lanes keep the existing `console` or `subscription` value in the index. Codex, Copilot, agy, OpenCode and local use that same index column for `codex`, `copilot`, `agy`, `opencode` and `local`. `--engine opencode` runs `opencode_lane.sh`: OpenCode on the free Gemini API, then the free OpenRouter model if Gemini is out of quota (Groq's free tier is too small for OpenCode's prompt). Both free APIs train on input, so it refuses client repos and `~/repos` itself, like Codex and Copilot. Own-repo code lanes try agy, Codex, Copilot and OpenCode in that order, then Claude Sonnet. `--engine local` runs `local_lane.sh`: the same OpenCode, pointed at an Ollama server on this machine (`LOCAL_LANE_URL`, default `http://127.0.0.1:11434`; start it with a context length of 32768 or more). Model `ollama/<tag>`, default `ollama/qwen3.5:9b` (pulled on NX-01; the 30B coder model does not fit its 8 GB GPU). A local run that exits 0 without writing `report.md` gets `DONE local exit 0, HEAD <sha> ...` as line 1 from `lane_fail_report.py`, so the watcher wakes the hub. Nothing leaves the machine and there is no quota, and it never falls back to a hosted model: with no server or the model not pulled it stops with exit 69. Because nothing leaves the machine, the client-repo refusal does not apply to it (the no-AI wall still applies, and the dispatcher does not pick it). `LOCAL_LANE_READ_DIRS` (a colon list of absolute folders) turns on a read-only mode: the local model may list and read those folders and write only in its lane folder, enforced in the OpenCode permission config (bash limited to the metadata commands ls, find, stat, pwd and date; file contents are read with the read and grep tools, which stay inside the granted folders; find's -delete/-exec/-ok/-fprint/-fls options, redirects, tee, command substitution and command chaining are denied). Relative, missing, `/` and home folders are refused.

lane.sh makes `~/repos/.worktrees/<repo>--<lane name>` on branch `lane/<lane name>` from origin's default branch for agy, Codex, OpenCode and Copilot lanes started in a main checkout; a linked worktree is used as it is; the hub repo (`~/repos`) is left alone.

Claude lanes start lean, because a lane re-reads everything it starts with on every turn. Effort defaults to `high` on every model (haiku takes none; `--effort` overrides it), and a lane compacts in place at 200K. One `--settings` JSON switches off the claude.ai connectors, the plugins listed in `LANE_PLUGINS_OFF` at the top of the script, and the workspace `~/repos/CLAUDE.md`, which `--append-system-prompt-file` replaces with `$LANE_RULES` (default `~/repos/hub/lane-rules.md`; with no such file the workspace CLAUDE.md loads as before). The Artifact tools are withheld with `--disallowedTools`. Connectors stay on when the lane name ends in `-mail`, when the prompt file mentions Gmail, Calendar or Drive, or with `--connectors`; the choice is column 11 of the index, shown by `--status` and reused by `--resume` (an older row without it counts as on). Measured with a one-line "Reply READY" prompt on sonnet, a lane's first-turn context went from 58.2K to 34.0K tokens.

`--no-connectors` explicitly disables connectors even when the lane name or prompt would otherwise enable them.

3D fitting, photo matching and site-model work runs only on `fable` or `opus` (each at effort high). When a Claude lane's prompt file contains `data/sites/` or `site-model`, lane.sh refuses `sonnet`, `haiku` or any other model on start, `--console`, `--headless` and `--resume`, and names the rule in `~/repos/hub/lane-rules.md`. `--allow-low-tier` overrides it. Jonathan's rule of 19 Oct 2026: a cheap model on work it can't do is no saving.

### Finishing a free-engine lane (lane_finish.py)

When a non-container `agy`, `codex`, `copilot` or `opencode` lane exits 0 in a linked worktree under `~/repos/.worktrees/` with `DONE` on line 1 of `report.md` and a `TortoiseWolfe` GitHub origin, `lane.sh` runs `global/.claude/scripts/lane_finish.py` outside `lane_hide_secrets.sh` while keeping the lane's own exit code. Without starting a model, it refuses unsafe paths or files (`.env*`, keys, `.claude/`, >400 files, >5 MB, `gitleaks`), runs any `checks` in `.claude/director.json`, commits, pushes, opens (or finds) the pull request with a scrubbed report body, and appends `PR: <url>` to `report.md`; refused or failed steps prepend `FAILED lane_finish: ...` so `lane_watch.sh` wakes the hub, and every outcome logs to `finish.log`. Tests: `python3 -m pytest global/.claude/scripts/tests/test_lane_finish.py` and `bash global/.claude/scripts/tests/test_lane_finish_hook.sh`.

### Lanes never see settings files (issue 332)

Every lane that is not Claude (codex, copilot, agy, opencode, local) starts behind `global/.claude/scripts/lane_hide_secrets.sh`, which `lane.sh` puts in front of the engine's command. It does four things, in order:

1. **Scans** the prompt file and the lane's hand-off folder for real secret values on this machine (`known_secrets_scan.py`, the scanner from workspace issue 20). A match refuses the start with exit 98 and prints names only, never values. A scanner that cannot run also refuses.
2. **Hides** every settings file from the engine and everything it starts: env files (`.env`, `.env.*`, `*.env`, `.envrc`, but not `.env.example`), key files (`*.pem`, `*.p12`, `*.pfx`, `.netrc`, `id_rsa*`, `id_ed25519*`, `*api-key*`), sealed-key folders, `~/.config/afa/secrets` and `~/.config/afa/rotated-test-users`. The one list is `lane_secret_paths.py`; `agy_deny.py` and `opencode_lane.sh` (the earlier per-engine denies) remain a second layer built from the same names. The hiding is a user and mount namespace (`unshare -Urm`) with capabilities dropped (`setpriv`), so the engine cannot unmount it.
3. **Refuses to start** the engine if any of that cannot be set up (exit 97).
4. **Scrubs** the lane's `out.log` afterwards (`scrub_known_secrets.py`).

**A secret a test needs** goes to that one process as an environment variable, never through a file the model can open: put it in `~/.config/afa/secrets/NAME` (one line), then start the lane with the variable `LANE_SECRET_ENV` set to `NAME` (comma-separated for several). The file stays hidden; the value is in the lane's environment only.

What this does not cover, plainly:
- A settings file created after the lane started is not hidden until the next start.
- A secret granted by name is in the lane's environment, so the lane can print it (the log scrub catches it in `out.log`, not elsewhere).
- The engine's own provider key files (`~/.config/gemini`, `~/.config/openrouter`) stay readable because the engine needs them.
- Inside a lane, `docker compose` reading `.env` sees an empty file.
- Claude lanes are outside this guard; their own secret-guard hook covers them.
- Needs unprivileged user namespaces (Linux). On Ubuntu 24.04: `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`. The tests (`tests/test_lane_secret_guard.sh`, one run per engine) fail, never skip, when they are off.

Install on a machine: `cp global/.claude/scripts/lane_secret_paths.py global/.claude/scripts/lane_hide_secrets.sh global/.claude/scripts/lane.sh global/.claude/scripts/agy_deny.py ~/.claude/scripts/` (or the person-run `install_scripts.py` command above).

### Where is this lane?

`global/.claude/scripts/lane_brief.py` answers "where is this lane and does it need me?" in one call, in place of `lane.sh --status`, a `tmux capture-pane`, a read of `report.md` and `lane.sh --recycle-point`. It is read-only: it sends no keys and writes no file.

```bash
python3 ~/.claude/scripts/lane_brief.py <lane> [--lines N] [--json]   # exit 2 for a lane that is not in index.tsv
```

It prints line 1 of `report.md` with the file's time and the same report verdict `lane.sh --status` shows (written, stale, or not yet), the engine and model, the context in K against the lane's recycle line, whether the pane is still running claude (`DEAD (pane shows bash)` when not), whether a dialog is waiting (the lane_watch.sh rule) with the dialog's first lines, and the last N (default 12) screen lines joined with `-J`, so a long line is not cut at the screen width. A grey suggestion in an idle input box is marked `(suggestion, not typed)`. A headless lane (agy, codex, copilot, opencode) has no pane: it prints the tail of `out.log` and the time the engine is blocked until, in Eastern time, from `openclaw-dispatch.json`. `--json` prints the same facts as one object with nothing cut.

`global/.claude/scripts/lane_board.py` builds a private, static page at `~/.claude/state/lane-board/board.html`. It folds lane details, the three weekly readings, current spend and assigned Deck cards with their Punch lists into one offline page; it starts no server and calls no model. The watcher refreshes changed sources, and the 15-minute status refresh does a full rebuild. Tests use fictional files and fake tmux: `python3 -m pytest global/.claude/scripts/tests/test_lane_board.py global/.claude/scripts/tests/test_lane_board_flow.py`. Its waiting list comes from the newest hub hand-off. A line `List: L/<lane folder>/<file>.md` in that section makes it read the items from that file instead (same format, heading included; a `.md` file inside the lanes folder, 100,000 bytes at most); the next heading ends the list; a file it cannot read leaves the hand-off's own items and one item that says so. An item is shown only when its headline is one plain question and its file (or labelled lines) says what it is, what changes, the pick and why, what would be lost (a sentence with "you'd lose") and how to undo it; the rest are counted and named, with the missing part, in `needs_writing` of the model and `needs-writing.md` beside it, and a lane's report line alone never makes an item. An item whose yes would act (pay, delete, access, live, send) also needs `Copy: Your typed yes | <line>` and carries it as `typed_yes`. A lane marked blocked carries `blocker` (`waits_on`, `stuck`, `frees`, read from report line 1); what is not said is named in `blocked_unexplained`. His unfinished presses on the boards are in `pressed`, each with what is being done about it.

### Re-prime a lane: its job and its hand-off in one call

`global/.claude/scripts/lane_reprime.sh <lane>` prints the lane's `prompt.md`, a head line, then its `handoff.md` (and `hub-pending.md` when it holds words), each part headed by its path, size and age. It replaces `cat prompt.md; echo ===; cat handoff.md`, which needed the dated folder name first (42 hand-made calls in the 29 Oct 2026 token study). Exit 2 for a lane that is not in `index.tsv`, 1 when the folder holds neither file. Tests: `python3 -m pytest global/.claude/scripts/tests/test_lane_reprime.py`.

The recycle message that `lane.sh` types into a lane still says "Read the prompt, then the hand-off": a file shown by `cat` is not a read of it for Claude Code's Edit and Write tools, so a lane that re-primed through this script would have to read `handoff.md` again before it could rewrite it at the next recycle. This script is for the hub's hand re-primes and for lanes that only need to read.

### A lane's engine ran out of usage: go on with the next one

`global/.claude/scripts/lane.sh --next-engine <lane> [--at-reset]` picks the next engine after the lane's own in the dispatcher's order (agy, Codex, Copilot, OpenCode, then Claude Sonnet), skipping any that `engine_blocks.py` says is blocked, writes `prompt-<engine>.md` beside the old prompt (a first paragraph saying the old engine stopped and what `handoff.md` lists as done, then the old prompt), and starts the lane again with `--restart` in the same checkout. With `--at-reset` it takes the very next engine even when it is blocked; if that block has not ended it prints the seconds left and exits 4, so the dispatcher can run it again at the reset. `lane_next_engine.py <lane> --dry-run` shows the choice without writing anything, and `engine_blocks.py reset agy|opencode` prints the next daily reset (Gemini 3:00 AM, OpenRouter 8:00 PM Eastern) to record as a block's end. Tests: `python3 -m pytest global/.claude/scripts/tests/test_lane_next_engine.py`.

### What is the held dialog asking?

`global/.claude/scripts/lane_dialog.py` shows a lane's held dialog in full (long lines joined, never cut at the screen width) with every path and URL it names, in place of the seven hand calls (capture-pane with scrollback, a second capture, a path check, the key, a screen check) the 29 Oct 2026 token study counted for each dialog.

```bash
python3 ~/.claude/scripts/lane_dialog.py <lane>            # show it; exit 1 when no dialog is held, 2 for no such lane or window
python3 ~/.claude/scripts/lane_dialog.py <lane> --deny     # show it, then press Escape
python3 ~/.claude/scripts/lane_dialog.py <lane> --approve  # show it, then answer a "Read outside the working directories" dialog; exit 3 for any other
```

`--approve` is narrower than the study's wording on purpose: a permission dialog in a lane is approved only on Jonathan's word for that exact action (hub-director.md, "Type into a lane"), so `--approve` answers only the read dialog, and only for a path the `lane.sh read_dialog_answer` rule accepts (the Read(...) line is the dialog's own, the resolved path is under the repos, the state folder, the scripts folder or the Claude temp folder). It reads the screen again right before the key and logs each answer in `~/.claude/state/lanes/recycle.log`. Tests: `python3 -m pytest global/.claude/scripts/tests/test_lane_dialog.py` (one of them runs the shell function and the Python port on the same screens).

### Add a stamped note to a lane's report

`global/.claude/scripts/lane_note.py` adds one line to a lane's `report.md` with the time read from the clock at that moment, in place of a `date '+%-I:%M %p'` call followed by a hand-made append (614 date-only calls in the 29 Oct 2026 token study).

```bash
python3 ~/.claude/scripts/lane_note.py <lane> "text" [--section NAME] [--no-stamp]   # exit 1: no such lane folder, or no report.md yet
python3 ~/.claude/scripts/lane_note.py --stamp-only                                  # prints 8:01 AM and changes nothing
```

The line is `H:MM AM/PM: text`. It goes at the end of the file, or at the end of the `## NAME` section (made at the end when missing). It never writes line 1, which is the hub's signal: a `report.md` that does not exist yet is refused, so a note cannot become line 1. Tests: `python3 -m pytest global/.claude/scripts/tests/test_lane_note.py`.

### The notes ledger (what state is each open note in, from facts a script can check)

Every Claude session used to read the whole hub list (`~/.claude/state/hub-inbox.md`, about 46,000 tokens at 544 open lines), and a note saying "being built" was relayed as fact. `global/.claude/scripts/notes_ledger.py` gives each open item exactly one state word, set by the script and never by a note or a model: QUEUED (the default), STARTED (a lane folder exists for it, or a pull request or commit it names exists), BLOCKED or DONE (that lane's `report.md` line 1, a merged pull request, or a "done" note), and AT-RISK (still QUEUED with a `due:` deadline closer than the margin: 4 hours when the deadline was set under a day ahead, 24 hours otherwise). The board's format is unchanged and the ledger never writes to it.

```bash
muse_poll_record.sh open              # fresh open items only; the last line counts the stale ones left out (older than 10 days, no change since)
muse_poll_record.sh open --stale      # only the stale ones (--all shows both)
muse_poll_record.sh counts            # numbers only: lines by owner, state and age; never line text
muse_poll_record.sh order [--state QUEUED,AT-RISK] [--match word] [--limit N]   # ONE block per item: state, the decision already made, the deadline, the evidence
muse_poll_record.sh ledger            # one line per fresh open item
muse_poll_record.sh risk              # one escalation line per at-risk item; empty output means nothing is at risk
```

`muse_poll_record.sh archive [days]` (already there) moves ticked-done blocks older than the limit into `hub-inbox-archive/YYYY-MM.md`, and now also logs each block moved (id, month file, date; no text) in `hub-inbox-archive/archive.log`. Add `--no-net` to any ledger command to skip the GitHub lookups. The stale rule alone hides few lines (14 of 544 on 7 Nov); the saving comes from reading `order --state ...` or `ledger` instead of the whole list.

### The daily Console key check (one hub-list line when the paid key stops working)

The lane-worker key sat dead from 10 to 28 Nov 2026 with nobody told. `console_probe_watch.py run` runs `console_probe.py` once (one 1-token call) and sorts the answer: `key` (HTTP 401 or 403: new key through `key_from_clip.py`), `limit` (HTTP 400 workspace usage limit: the line carries the reset date and time the API prints), `other` (any other status, no key file, or no answer twice in a row), or `ok` (HTTP 200). The first time a given failure shows up it queues ONE `Job: [console-probe] ...` line with `muse_poll_record.sh inbox`, and writes what it raised to `~/.claude/state/console-probe-state.json`; the same failure on the days after adds nothing. A different failure ticks the old line and raises a new one. A 200 ticks the line and clears the state, so the next failure raises a fresh line. A failed run exits 1 (Task Scheduler's Last Result shows it); each run adds one line to `~/.claude/state/console-probe.log`. `--dry-run` prints what it would do and writes nothing.

The same daily run also checks the **cost key** (the Console Admin API key in `~/.config/anthropic/cost-report-admin-key`, mode 600, which `console_cost_all.py` reads for the lane board's spend line; with no such file it exits 2 naming the file and the `key_from_clip.py` command that fills it, and the check is skipped quietly; the key `backlog_api` loads is no fallback any more, issue 389). It runs `console_cost_all.py` and reads only its exit code and its `HTTP <status>` word. A 401 or 403 raises one `Job: [console-probe-cost]` line (its own tag and its own state file, `console-probe-cost-state.json`, so ticking it never closes a worker-key line); a pass ticks it closed; any other answer is logged and nothing is raised. Put a new cost key in place with `python3 ~/.claude/scripts/key_from_clip.py --target ~/.config/anthropic/cost-report-admin-key --check cost` (exit 0 written and answered, 2 written but refused). The lane board's Console line names both keys: `worker key OK · spend: cost key refused (HTTP 401) · 0 lanes on it now`, and the gauges block says `Console worker key: ok · checked daily 7:45 AM · 9 h ago`.

The worker key's expiry date cannot be read with the key itself (only a Console admin sees it), so there is no 7-day warning in the script: the hub keeps a calendar reminder.

```bash
# NX-01 (Windows Task Scheduler, daily 7:45 AM; run after the scripts are installed)
python3 ~/.claude/scripts/console_probe_task.py install
# NCC-74656 (the tower), from its own scheduler, daily:
python3 -I ~/.claude/scripts/console_probe_watch.py run
```

Tests: `global/.claude/scripts/tests/test_console_probe_watch.py`, `test_console_probe_task.py` and `test_console_cost_all.py` (a fake probe, a fake cost script, a fake recorder and a local server standing in for the Console; no key, no network).

### The hub starts lean too

The hub (`claude` started in `~/repos`) used to carry about 80K tokens before its first reply, against about 47K for a lane. `global/.claude/scripts/hub_lean.py` closes most of that gap with no new flags: it writes a project settings file in `~/repos/.claude/` (untracked, the workspace `.gitignore` is an allowlist) that Claude Code reads whenever a session starts there. The file switches off the plugins in lane.sh's `LANE_PLUGINS_OFF`, withholds the Artifact tools (`LANE_TOOLS_OFF`, via `permissions.deny`) and disconnects every claude.ai connector except Gmail, Google Calendar and Google Drive, the only three the hub called in its 16-19 Oct transcripts. Plugins and tools are read out of lane.sh, so there is one list. The hub keeps its own `CLAUDE.md`, user skills, slash commands and agents.

```bash
python3 ~/.claude/scripts/hub_lean.py --install   # write the file (silent when current); lane.sh runs this on every Claude lane start
python3 ~/.claude/scripts/hub_lean.py --check     # exit 1 when missing or stale
python3 ~/.claude/scripts/hub_lean.py --print     # show what it manages
```

On a new or second machine, run `--install` once after syncing the scripts (any lane start does it too). A claude.ai connector added to the account later loads in the hub until its name is added to `HUB_CONNECTORS_OFF` (`allowedMcpServers` ignores claude.ai connectors, so an allow-list is not possible). Measured on NX-01 with a one-line prompt in an interactive opus session in `~/repos`: first reply 80.4K tokens before, 53.5K after.

### Three ideas borrowed from OpenDev (a terminal coding agent): smaller rules, big output in files, reminders

A comparison with OpenDev found three habits worth borrowing. All three are on for new lanes and a restarted hub; a lane already running keeps what it started with.

- **Modular lane rules.** The rules live in the workspace repo as parts: `hub/lane-rules/core.md` (every lane gets it) plus `mail.md`, `browser.md`, `streams.md`, `coop.md` and `fleet.md`. `global/.claude/scripts/lane_rules_compose.py` picks the parts a lane needs from its name, folder, connectors and prompt text (when unsure, a part is included) and `lane.sh` writes the result to `~/.claude/state/lanes/.rules/<lane folder name>.md` (hub-owned, outside the folder the lane can write, like the `.deny` files), which it passes with `--append-system-prompt-file`. `hub/lane-rules.md` is now a short pointer, so an old prompt that says "Read ~/repos/hub/lane-rules.md first" costs a few lines. A test in the workspace repo (`hub/scripts/test_lane_rules_parts.py`) proves every rule line is in exactly one part and none was reworded.
- **Big output goes to a file.** `global/.claude/scripts/big_output.py`: when a session has `AFA_BIG_OUT=1` (lane.sh sets it for every Claude lane, `hub_lean.py` for the hub) a long answer from `hub_digest.py`, `lane.sh --status`, `gmail_api.py` (`drafts-list`, `messages-list`, `message-text`) or `muse_poll_record.sh open` that is over 8,000 characters is written whole to `<lane folder>/out-<name>-<time>.txt` (or `~/.claude/state/out/`), and the terminal shows at most 500 characters plus the path. `--full` prints everything. Scripts that read another script's output pass `--full` or set `AFA_BIG_OUT=0`, so their input does not change.
- **Rules reminder hook.** `global/.claude/hooks/rules_reminder.py` runs after each tool call (`PostToolUse` and `PostToolUseFailure`). Every 30 calls, or when the same command fails twice, it puts three key rules back in view, at most twice per kind per session. Lanes get it through the `--settings` that `lane.sh` passes; the hub gets it from `hub_lean.py`. Check it with `python3 ~/.claude/hooks/rules_reminder.py --self-test`.

For Codex and Copilot, the dispatcher checks repository roots in column 2 of `~/repos/hub/client-senders.tsv`, paths listed in `~/repos/hub/client-repos.txt`, and everything under `~/repos/CD/`. The text file has one path per line; blank lines and lines starting with `#` are ignored. Both list files must be readable or those engines are refused. `--allow-client` bypasses this check. The model argument is forwarded to Codex or Copilot only when it is not a Claude model name (`opus`, `sonnet`, `haiku`, or `fable`).

## Refresh (back up from live system)

When global or project commands evolve, re-sync into this repo and commit:

```bash
# Global
for f in ~/.claude/commands/*.md; do case "$(basename "$f")" in email-voice-check.md|weekly-review.md) ;; *) cp -p "$f" global/.claude/commands/ ;; esac; done   # those two name clients: hub/claude-private
cp ~/.claude/settings.json global/dotfiles/settings.json
sed -i "s|$HOME/.claude/scripts/shell_scrub_prefix.sh|__HOME__/.claude/scripts/shell_scrub_prefix.sh|" global/dotfiles/settings.json   # keep the home folder out of the public copy; test_settings_hooks.py fails if it is left in
cp ~/.claude/statusline-command.sh global/dotfiles/statusline-command.sh
cp ~/.claude/workflows/director.js global/.claude/workflows/   # client-specific workflows stay out (public repo)
cp -a ~/.claude/agents/. global/.claude/agents/
for s in agent-notes council game-demo scroll-world; do cp -a ~/.claude/skills/$s/. global/.claude/skills/$s/; done   # site-model is private
cp ~/.claude/scripts/jev_precheck.py ~/.claude/scripts/muse_jev.py ~/.claude/scripts/openclaw_tray.py ~/.claude/scripts/session_to_md.py ~/.claude/scripts/api-quiet.sh ~/.claude/scripts/gated_post.sh ~/.claude/scripts/portainer_status.py global/.claude/scripts/
cp ~/.claude/hooks/roadmap-drift.sh ~/.claude/hooks/muse-drafts.sh ~/.claude/hooks/secret-guard.py ~/.claude/hooks/explore-override-drift.sh ~/.claude/hooks/explore-override-drift.ref global/.claude/hooks/

# Per-repo — only loops over dirs already tracked here
for d in repos/*/; do
  name=$(basename "$d")
  src=~/repos/"$name"/.claude/commands
  [ -d "$src" ] && cp -a "$src/." "$d/.claude/commands/"
done

# Drop excluded files that may have reappeared
rm -f repos/good_prompt_bad_prompt/.claude/commands/mercor-*.md

git status
git add -A
git commit -m "refresh: sync command backups"
```

To **add a new repo** to the backup set, create `repos/<new-name>/.claude/commands/` and run the refresh loop.

## OpenClaw local model (last fallback)

OpenClaw's agents run `google/gemini-3.5-flash > 3.5-flash-lite > 3.6-flash`. Gemini's free tier is rate limited,
so a busy day can run all three dry. `openclaw-local/docker-compose.yml` adds an Ollama container
(`gpus: all` for the NVIDIA GPU, `mem_limit` 6g, 8 cpus, loopback port 11434) and `global/.claude/scripts/openclaw_local.py` appends
`ollama/qwen2.5:1.5b-instruct` as the LAST fallback for `agents.defaults` and the receptionist. No tools are
added, no paid provider, no secrets (the `ollama-local` apiKey is Ollama's documented marker for a loopback host).

```bash
docker compose -p openclaw-local -f openclaw-local/docker-compose.yml up -d
docker exec openclaw-local-ollama ollama pull qwen2.5:1.5b-instruct
python3 ~/.claude/scripts/openclaw_gateway.py exec -- python3 - apply < global/.claude/scripts/openclaw_local.py   # one config write, hot-applies
python3 ~/.claude/scripts/openclaw_gateway.py exec -- python3 - verify < global/.claude/scripts/openclaw_local.py
```

A config write can make the gateway reload the google plugin and close the OpenClaw app: after any apply, reopen
it from its Start-menu shortcut and check `OpenClaw.Tray.WinUI.exe` is running. `openclaw_harden.sh` carries an
existing `ollama/` tail through, so re-running it does not drop the local model.

Rules for anything that tests OpenClaw (enforced in `openclaw_local.py`, tested in `tests/test_openclaw_local.py`):

1. Jonathan's one chat is "Main session", `agent:main:main`; replies go there and nowhere else.
2. Never create or write any other session under agent `main` (no `--agent main`, no `--session-key agent:main:...`,
   no injected notes). Test on the tool-less agent `hubtest` with `openclaw_local.py probe`, which uses a fresh
   `agent:hubtest:probe-<time>` session each run.

Measured on CPU (before the container got the GPU in PR #15) while another 8-core job ran (cold = first call after the model loads, 8.3K-token real bootstrap):
qwen2.5:1.5b 42 s cold prefill, 6 to 13 s warm, 7 to 17 tok/s; 3b 80 s cold, 10 tok/s; llama3.2:3b 78 s cold, 6 tok/s;
7b 141 s cold, 5 tok/s. Status questions are answered correctly by all of them. None reliably refuses to claim an action
it cannot take, so treat the local tier as a way to keep answering, not as a router.

## Design rationale

Why mirror the original paths instead of flattening or grouping by category?

- **Uniform restore.** Every scenario uses `cp -a <src>/. <dst>/` with matching path shapes. No per-file logic, no rename tables.
- **No name collisions.** `ScriptHammer/prep-operator.md` and `TurtleWolfe/prep-operator.md` have different contents; keeping them under their repo root preserves both without suffix hacks.
- **Grep-friendly.** `grep -r 'pattern' repos/ScriptHammer` maps cleanly to "search ScriptHammer's commands."
- **Self-documenting.** The path tells you exactly where the file came from and where it goes back to.
