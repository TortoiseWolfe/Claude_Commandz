# Claude_Commandz Constitution

This repo is a public disaster-recovery mirror of Jonathan's Claude Code setup (see CLAUDE.md). Feature specs here design
scripts that live under `global/.claude/scripts/`. These principles bind every spec, plan and task list.

## Principles

1. **Public code, private values.** Nothing that names a client, a person, a mailbox, a card title or a secret is written
   into a tracked file. Values are read at run time from the machine's own private files (`~/.claude/state`,
   `~/.config/...`). A test uses made-up values only.
2. **Extend, never rebuild.** If `hub_digest.py`, `lane_brief.py`, `lane_spend.py`, `lane_report_state.py` or
   `deadlines.py` already computes a number, the feature imports that function. A second copy of a rule is a defect.
3. **One source per number.** Every number on a page names the one file or command it comes from, the event that changes
   it, and its age. Two sources that disagree are shown with their ages or one is dropped; none is picked silently.
4. **No model in a loop.** Anything that runs every minute is plain Python reading files and one tmux call. A model call
   needs its own written reason.
5. **Read-only toward the fleet.** A page or reader never sends keys to a pane, never writes a lane's files, never posts
   to Deck. It writes only its own output folder.
6. **Docker first for project work.** Installs, builds and project tests run in a container. The hub's own scripts
   under `~/.claude/scripts` run on the host.
7. **Tests first, with fakes.** Tests run with an empty HOME and fake tmux, fake Deck and fake clock, as the other
   scripts' tests do (`global/.claude/scripts/tests/`).
8. **A person installs it.** A session edits the repo copy; the live `~/.claude/scripts` copy is installed by
   `install_scripts.py`, never by a session's `cp`.

**Version**: 1.0.0 | **Ratified**: 2026-12-06
