# CLAUDE.md

Instructions for Claude Code when working inside the `Claude_Commandz` repository.

## Purpose

This repo is a **disaster-recovery backup**, not a live source of truth. It mirrors four things:

1. `~/.claude/commands/` — user-level global slash commands
2. `~/.claude/{workflows,agents,skills,scripts,hooks}/` — saved Workflow scripts, tiered subagents, user skills, helper scripts and hook scripts (selected files; see "Public repo" below)
3. `~/.claude/` dotfiles — `settings.json`, `statusline-command.sh`, etc.
4. Each `~/repos/<project>/.claude/commands/` — per-project slash commands

If the machine dies, this repo is how everything above gets restored.

## Structure invariant (do not violate)

Every backed-up file lives at its **original relative path** under one of three roots:

```
global/.claude/<dir>/<file>           mirrors  ~/.claude/<dir>/<file>
                                      <dir> = commands | workflows | agents | skills | scripts | hooks | no-ai-wall
global/dotfiles/<file>                mirrors  ~/.claude/<file>    (selected files)
repos/<name>/.claude/commands/<file>  mirrors  ~/repos/<name>/.claude/commands/<file>
```

A new `~/.claude/<dir>/` gets backed up as `global/.claude/<dir>/`, never under `dotfiles/` or a
renamed folder. Skills keep their whole folder (`skills/<name>/SKILL.md` plus anything beside it).

Restore is always a direct `cp -a` with no path rewriting. Because of this:

- **Do not flatten.** Don't move files up a level "for convenience."
- **Do not rename.** The filename is the slash-command name — renaming breaks restore.
- **Do not reorganize by category** (e.g., `speckit/`, `wireframe/`). Category grouping destroys the mirror and makes restore bespoke per file.
- **Do not dedupe across repos.** Two files with the same name (e.g., `prep-operator.md` in `ScriptHammer` vs `TurtleWolfe`) usually have different contents — they are per-project customizations.

## The no-AI wall has its own folder, and a person installs it

`global/.claude/no-ai-wall/` mirrors `~/.claude/no-ai-wall/` for five files only: `no_ai_wall.py`, `no_ai_wall.sh`, `no-ai-wall-guard.py`, `secret_resolve.py` (authored in `global/.claude/hooks/`, copied from there by the installer) and `wall_cleanup.py` (the wall's own cleanup command: it moves files that do not belong in that folder into `~/.claude/state/no-ai-wall-strays/`, never deletes, and takes no path).
Sessions are refused any change there, to the no-AI list and to settings files, and to nothing else in scripts or hooks. The one exception is the cleanup command, which a session may run: it moves only stray files out.
`install.sh` and `smoke.py` sit beside them in the repo but are never copied live, and `install_global.py` does not touch this folder.
`scripts/install_wall_lock.py` (the OS lock: the five files go to the root-owned `/usr/local/lib/afa-wall` and the hook to `/etc/claude-code/managed-settings.json`; tests in `tests/test_install_wall_lock.py`, `tests/test_no_ai_wall_lock.py`, Docker proof `tests/run_wall_lock_docker.sh`) is a person's install with sudo, like the wall itself: never run by a session, always run out of a named merged commit (the README command fetches the installer from GitHub at that full commit id; the five files are read from the checkout with every git object hashed again; backup and `undo.sh` live in root's `/var/lib/afa-wall-backups`; the managed hook names `/usr/bin/python3` by its absolute path), and it needs no `cp` line in the refresh list (`install_scripts.py` copying it into `~/.claude/scripts` is harmless: that copy is never the one sudo runs). Once it is installed, `no-ai-wall/install.sh` refuses to run and the live `~/.claude/no-ai-wall` is gone. See README.md, "Locking the wall with the operating system".
The install is a person-only step, run in a terminal and never by a session (README.md, "Installing the no-AI wall"). Do not add a `cp` line for it to the refresh list.

## Authoring rule

**Do not write new slash commands in this repo.** Commands are authored in their source location:

- Global commands → edit `~/.claude/commands/<name>.md`, then sync into `global/.claude/commands/`
- Project commands → edit `~/repos/<project>/.claude/commands/<name>.md`, then sync into `repos/<project>/.claude/commands/`

If the user asks for a new command, create it in the source location first, then refresh this backup.

## Refresh workflow

The full refresh list, and the per-script notes (which scripts are authored here, their tests, and how each one is installed), live in `REFRESH.md`. Read it before you refresh backups, before you edit a script that says "authored here", and before you install anything. It is not loaded at the start of a session, on purpose: at 63 KB it was the largest part of the start-up load of every lane working in this repo.

The short form, when the user says "back up commands", "refresh backups", or similar: re-sync each tracked file from its live location into its mirror path, review `git status`, drop the intentional exclusions below, and commit. For a script authored here, edit the repo copy and install it with `install_scripts.py` (the one command in README.md) or the `cp` line REFRESH.md gives for that script. Never copy a live file over an authored one.

## Public repo

`TortoiseWolfe/Claude_Commandz` is **public**. Anything that names a client, a client's people or
a private mailbox stays out, even when it lives in a backed-up folder:

- `~/.claude/workflows/rescuedogs-weekly-review.js`, `~/.claude/skills/greg/`, `~/.claude/hooks/greg-inbox.sh*`
- Keys and tokens never come here (`~/.config/typesafe/api-key`, OpenClaw tokens). `jev_precheck.py` reads its key at run time.

Before adding a new file from those folders, read it for names, addresses and client details first.

Those private items ARE backed up, in the private hub repo `TortoiseWolfe/workspace` (`~/repos`),
under `hub/claude-private/` at the same mirror paths, along with `~/.claude/plans/` and every
project's `memory/`. Refresh there with `hub/scripts/sync-private.sh`.

## Exclusions (intentional)

- **`mercor-*` commands in `good_prompt_bad_prompt`** — ephemeral evaluation tooling, not worth preserving. If they reappear after a refresh, delete them before committing.
- **Repos without `.claude/commands/`** — not represented. Currently: `ada-stair-generator`, `ScanDo`, `Template-Library`, `GrimGlow_planning`, `HR24`, `Trinam_23`, `RedWood-Blog`, `nextjs-tutorial`, `sandbox*`, `SpokeToWork` (app, as opposed to `-Business-Development`).

## Unknown files

If you see a file in `repos/<name>/` that you don't recognize, **do not delete it**. It is almost certainly a command from a project you haven't explored this session. Ask before removing anything.

## Related docs

- `README.md` (this repo) — human-facing restore procedure
- `/home/TurtleWolfe/repos/CLAUDE.md` — workspace overview of all projects

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
