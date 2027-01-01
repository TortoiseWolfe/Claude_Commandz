#!/usr/bin/env bash
# Start a lane in its own tmux window. Claude Code is the default engine; Codex,
# GitHub Copilot, Google Antigravity (agy) and OpenCode (opencode, on free Gemini / OpenRouter keys) can be selected with --engine.
#
#   lane.sh [--dry-run] [--engine claude|codex|copilot|agy|opencode|local|cc-local] [--effort <level>] [--connectors] [--allow-client] [--allow-low-tier] [--allow-high-tier "<reason>"] [--claude-because "<reason>"] [--console [--headless]] [--interactive] [--ask <id>] <name> <dir> <model> <prompt-file>
#   e.g. lane.sh prod-logs ~/repos/SpokeToWork sonnet ~/.claude/state/lanes/2026-10-11-prod-logs/prompt.md
#
# The hub (~/repos on NX-01) is the director of directors: it dispatches lanes and reads
# their reports, it does not do lane work itself. Each lane is a window in the detached
# tmux session "lanes", started in <dir>. Claude runs interactively; Codex and Copilot
# run headless and write output to out.log in the hand-off folder.
# Hand-off folder: ~/.claude/state/lanes/<YYYY-MM-DD>-<name>/ holds prompt.md and report.md
# (the lane writes report.md; the hub reads it).
#
# --console: the window runs console_worker.sh --inner <dir> --model <model> "<prompt>"
# instead of plain claude, so the capped Console worker key reaches only that process's
# environment (CONSOLE_WORKER=1 is set there too). Without --console nothing changes.
# claude.ai connectors (Gmail, Calendar) may not load under API-key auth, so email lanes
# stay on the subscription.
#
# Console routing (17 Dec 2026): a Claude lane that needs no connector goes to --console --headless by itself, when the Console probe
# (console_probe.py, answer cached 5 minutes in ~/.claude/state/console-probe-cache) says the key has credit. "No connector" is the same test
# lane_connectors applies: not named *-mail, a job that does not have to sign in to Gmail, Calendar or Drive (connector_need.py), no --connectors. Not routed: --console or --headless
# given, --interactive (a lane the hub will type into), --engine other than claude, cc-local, a --restart of a lane whose last row was
# subscription. AFA_CONSOLE_ROUTE=off (or 0) turns it off. Nothing in lane.sh paces subscription starts: that rule is the hub's, so a
# Console lane is outside it by running on the Console key.
# Console gate (22 Dec 2026): the billed key is used only if console_gate.py allows it (its header has the rules; daily cap:
# ~/.config/afa/console-daily-cap). Refused: a routed or resumed lane stays on the subscription, an explicit --console does not start.
#
# --headless (only with --console): no interactive session; interactive Claude Code on Console
# credits gets a 400, but claude -p works. The window runs
#   console_worker.sh --inner <dir> -p --model <model> "<prompt>"
# with stdout and stderr going to out.log in the hand-off folder (beside report.md), and
# "exit <code>" appended there when the process ends. The index row says billing "console".
# --status shows such a lane as working while out.log has no exit line, then done / exit <code>.
# --resume refuses headless lanes (there is no interactive session to resume).
# --engine codex runs codex exec with workspace-write access to <dir> and the lane folder,
# plus network access (curl, docker ps and git over ssh all proven in the sandbox). On a client repository OpenCode runs inside
# lane_container.sh instead (10 Dec 2026, Jonathan's "yes"): a Docker container that sees only the worktree and this lane's folder, one read-only sign-in
# file (Codex would get ~/.codex/auth.json) or provider keys read from their files at run time, no --add-dir roots, no namespace wrapper (the container is the
# allowlist), the prompt scanned for real secret values first and out.log scrubbed after. Codex, Copilot and ~/repos/CD stay refused unless --allow-client is passed.
# --engine copilot runs copilot -p with all tools allowed. Copilot is client-guarded:
# lane.sh checks repo roots in ~/repos/hub/client-senders.tsv and paths in
# ~/repos/hub/client-repos.txt, as well as ~/repos/CD. If either list is missing,
# unreadable, or not a regular file, either external engine is refused. --allow-client bypasses the guard.
# The model argument is passed through to Codex/Copilot only when it is not a Claude model.
# --engine agy runs agy -p --mode accept-edits --sandbox (Google Antigravity, free quota). It is EDIT-ONLY:
# headless agy cannot run commands and --dangerously-skip-permissions is never used. The prompt copy gets a
# header telling the lane to write report.md with the commands the hub must run. Same client guard as above.
# Deny rules (6 Nov 2026): every start writes <hand-off folder>/agy-settings.json with agy_deny.py (secret files unreadable, no push to main, no git
# config) and passes it as --settings. Before this the only guard was the prompt header, so a secrets file in the checkout was readable.
# agy_deny.py's header comment has the limits.
# The model is passed through when it is gpt-oss-* or claude-*-4-6*, or when `agy models` lists it; any other
# name (an unlisted gemini-* or a Claude Code alias) becomes the first listed -high model, or gemini-4-hydrogen-high (see agy_model).
# --engine opencode runs opencode_lane.sh (beside this script): OpenCode, headless, edit files AND run commands, on a free API key read from
# ~/.config/gemini and ~/.config/openrouter at run time (never in the command line). Models, in order: google/gemini-3-flash-preview,
# openrouter/recursive/flint-v1.1:free, then opencode/big-pickle (OpenCode's own keyless free tier). lane.sh only picks the model the
# lane starts on: the one named when it is a google/, openrouter/ or opencode/ model, else the first, and when that provider's key file is missing the
# first of the three whose key is present. The quota fall-back itself is opencode_lane.sh's: when a run hits a quota or rate limit it stops the run and
# the next provider takes the same prompt, until none is left. When none is left (exit 75) lane_quota_fallback.sh, run by lane.sh after the engine ends, puts "WORKING | engine switch" on line 1 of report.md and restarts the lane on Claude Sonnet (lane.sh --next-engine); LANE_QUOTA_FALLBACK=off keeps the old FAILED stop. Both keyed free tiers train on the input, so besides the client guard above it refuses ~/repos itself (which holds client repos). It works
# like Codex/Copilot: git, tests and the report are the lane's own. Order for his own-repo code lanes: agy, codex, copilot, opencode, then Claude Sonnet.
# --engine local runs local_lane.sh (beside this script): the same OpenCode, on an Ollama server on this machine (LOCAL_LANE_URL, default
# http://127.0.0.1:11434), so no prompt, file or key leaves the machine and there is no quota. Model: ollama/<name> (default ollama/qwen3.5:9b);
# any other model name (a Claude alias) becomes that default. It never falls back to a hosted API: with no server, or the model not pulled, it stops
# with "local: ..." in out.log. Client-repo refusal and the ~/repos rule do not apply to local (nothing leaves this machine; the no-AI wall in ~/.config/afa/no-ai-paths.txt still applies). Not in the dispatcher's
# engine order (it is chosen by hand). Pilot numbers: the PR that added it.
# --engine cc-local (15 Dec 2026) is the interactive Claude Code window, not OpenCode, pointed at that same local Ollama (AFA_CC_LOCAL_URL): ANTHROPIC_BASE_URL,
# every model slot set to the one Ollama tag (default qwen3.5:9b), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1, and any real ANTHROPIC_API_KEY cleared. Claude Code
# demands an auth token, so the window reads a PLACEHOLDER from ~/.config/cc-local/placeholder-token (its own folder, outside the private config folder the
# secret guard watches; Ollama ignores the value, it is not a secret). Billing word cc-local; the same client-repo rules as local; the no-AI wall still applies.
#
# Settings files (issue 332): every engine that is not Claude (codex, copilot, agy, opencode, local) starts behind lane_hide_secrets.sh. It scans the
# prompt and the hand-off folder for real secret values (exit 98 on a match), hides every settings file from the engine and its children with a
# mount namespace (env files, key files, sealed-key folders, ~/.config/afa/secrets, ~/.config/afa/rotated-test-users; the list is lane_secret_paths.py),
# and refuses to start the engine if it cannot. A secret a test needs is granted by name: set LANE_SECRET_ENV to NAME (or NAME,NAME) when starting the
# lane and it reaches that lane as an environment variable, read from ~/.config/afa/secrets/NAME, never as a file the model can open.
# See README.md, "Lanes never see settings files".
#
# 3D work tier (his rule, 19 Oct): a Claude lane whose prompt file names data/sites/, site-model, band-wagon/stage or turnaround (3D fitting, photo
# matching, site models, Blender character work) starts or resumes only on fable or opus, each at effort high.
# sonnet, haiku or any other model name is refused, on start, --console, --headless and --resume alike. --allow-low-tier bypasses it.
#
# Mail tier (his rule, 21 Oct 7:15 PM: "why are you burning Fable on emails!"; one day of mail lanes on fable and opus was $85 of $303):
# client email is execution, so a Claude lane doing mail starts, resumes and switches on sonnet only. A mail lane is one whose name ends
# in -mail, whose prompt opens with the absorb-template header ("# Absorb lane:"), or whose prompt is about drafting or answering email.
# fable and opus are refused unless --allow-high-tier "<reason>" is given; the override is logged to
# ~/.claude/state/lanes/tier-overrides.log. Site-model prompts keep their own rule above.
#
# --ask <oc-id>: this lane answers an OpenClaw ask ("Jonathan via OpenClaw:", ask oc-xxxxxxxx). Once the window is up and the lane is in
# index.tsv, lane.sh runs `openclaw_dispatch.py claim <id> <name>`, which registers the lane so its finish, failure or stall is
# posted to Jonathan's OpenClaw chat, and cancels the five-minute fallback that would otherwise start the job a second time.
# A claim that fails prints a warning and does not undo the lane.
#
# Hand-off across hub sessions (lanes outlive the hub terminal; only WSL shutting down stops them):
#   lane.sh --status                    one line per window in "lanes" (report yes/no, working/idle/error,
#                                       last pane line, dir, model, engine/billing, session id) plus lanes with no window
#                                       and no report from the last 3 days. "report:yes" is not "done": a lane stays open
#                                       until its context is full (his rule, 19 Oct), so a report never means close the window.
#   lane.sh --send <name> <text>        type <text> into the window, Enter, confirm it was submitted
#   lane.sh --ready <name>              exit 0 only when the window waits at an empty input line with no dialog; reads the screen only
#   lane.sh --model <name> <model>      switch a running lane's model (types /model into it), then put back the USER default model that
#                                       /model saves (it moved the hub's own default to sonnet on 21 Oct); the index row follows. The
#                                       settings file is touched only through user_model.py, which prints just the model key.
#   lane.sh [--dry-run] [--console] --resume <name>
#                                       fresh window running claude --resume <session-id> --model <m> in <dir>
#   lane.sh [--dry-run] --recycle <name>
#                                       give a running lane a fresh context in its own window (his rule, 20 Oct: lanes never auto-compact):
#                                       the lane writes handoff.md in its hand-off folder, then gets /clear, then a message to read
#                                       prompt.md, then handoff.md, then carry on; a new index row follows its new session. A lane that
#                                       never writes handoff.md is not cleared. The request goes to the lane at once, even mid-turn (a long turn would never end first): it
#                                       finishes the step in hand and writes handoff.md as its next action. lane_watch.sh runs this when a
#                                       lane passes its own recycle line. The third recycle inside LANE_THRASH_SECS (30 minutes) is the last: it
#                                       succeeds, writes one FAILED row (the hub is told once, with the start load and the line) and sets the stop
#                                       marker ~/.claude/state/lanes/.recycle-stop-<name>; a plain --recycle, a --send hold and the watcher then start
#                                       nothing. Subagents and background jobs the lane started are not waited for: they outlive /clear and report to the
#                                       fresh session, which the re-prime tells.
#                                       lane.sh --recycle-at <K> --recycle <name> clears the marker and recycles; a restart clears it too.
#                                       Issue 89: just before /clear the lane is looked at once more; a turn that started in the gap is waited for
#                                       (LANE_RECYCLE_QUEUE_SECS, default 120) and the queue drained again, else the lane is NOT cleared. After /clear
#                                       the new session id is waited for (up to 20s, lanes with a SessionStart record only) before the re-prime is typed.
#                                       "recycled" is logged only when the re-prime is in the new session: a re-prime found only in the old session's
#                                       record writes one REPRIME-OLD-SESSION row to recycle.log and is typed once more; if it still misses, the
#                                       recycle FAILS (the lane was cleared; the message is printed to send by hand). REPRIME-RETRY rows count tries
#                                       of a re-prime that did not land at all (3 at most per round).
#   lane.sh [--dry-run] --update <name> restart a live, idle lane onto the installed Claude Code version (hand-off first, exact-PID stop, then --restart
#                                       with the lane's own settings); --behind lists the live lanes still on an older version. See the --update block.
#                                       A lane already on the installed version is skipped unless --restart is given too (lane.sh --restart --update <name>):
#                                       it then restarts the same way, so a lane started before a lane.sh change takes up the new folders and rules.
#   lane.sh [--dry-run] --unlock-gone   free the worktree locks lane.sh made (it locks a lane's linked worktree at start/--resume so `git worktree remove`
#                                       refuses) for lanes with no window left; fleet-up.sh --heartbeat runs it every minute.
#   lane.sh --ctx <name>                the lane's context in K tokens (a bare number, n/a for an engine lane, ? if unknown)
#   lane.sh --start-load <name>         "<K> <session id>": what the lane's live session held at its first message (? if unknown, n/a for an engine
#                                       lane); --status shows it as start:<K>. lane_watch.sh names a lane over LANE_WATCH_START_K (40) once a session, unless its own files are too small to be the cause (the line goes to start-load.log).
#                                       --recycle also moves each finished round of report.md and status.md to report-archive.md and status-archive.md.
#   lane.sh --start-parts <name>        one line saying what the lane's session loaded before its first answer (skill listing, CLAUDE.md files,
#                                       tool names...) and whether its own four files are the cause (issue 226; lane_start_parts.py); empty if unknown.
#   lane.sh --recycle-point <name>      the lane's own recycle line in K tokens (a bare number): the value stored in its index row, else the
#                                       default for its kind of work. lane_watch.sh recycles each lane at its own line.
#   lane.sh --deny <rule> ...           at start or --resume, repeatable (Claude lanes): a Claude Code permission rule the lane may never use, such
#                                       as 'Bash(ssh:*)' or 'Bash(*deck_write*)'. Added to LANE_TOOLS_OFF in --disallowedTools. The rules are kept
#                                       one per line in ~/.claude/state/lanes/.deny/<lane folder name>.txt (hub-owned: not inside the lane's own folder, which it
#                                       may write), so --resume and --restart reuse them; each line is checked again on read. For lanes that
#                                       read text strangers wrote (the weekly co-op Deck lane), so a planted instruction has no tool to act with.
#   lane.sh --add-dir <path> ...        at start, --restart or --resume, repeatable: a folder outside the lane's own that it may read and write
#                                       (the stream folder for a Band Wagon lane). Passed to claude, codex, agy and copilot as --add-dir, kept in
#                                       index column 15 so --resume, --restart and fleet-up.sh restarts keep it, and shown by --status.
#                                       Claude lanes also get ~/.claude/state, Claude's temp folder, ~/repos/.worktrees and (in a worktree) the repo's main checkout as --add-dir,
#                                       computed at each start and resume, never recorded (see shared_read_flags).
#   lane.sh --read-dir <absolute path> ... at start, --restart or --resume, repeatable and local only: a folder the local model may read but not write.
#                                       Kept in index column 16 and passed as LOCAL_LANE_READ_DIRS; use --read-dir, not --add-dir, with --engine local.
#   lane.sh --rules <list> ...          at start: which rule parts the lane loads: core (default: core.md only, plus mail when connectors are on; the keywords only warn), auto (the keyword picking, with the routes sections), all, none or part names
#                                       from mail, browser, streams, coop, fleet, comma-separated (core always loads); an unknown name is refused before anything starts
#   lane.sh --recycle-at <K> ...        at start or --resume: this lane's recycle line (40 to 150; up to 165 with connectors; default by kind and connectors: see default_recycle_k)
#   lane.sh --pane <name>               "claude" when its pane runs Claude Code, "headless" for a lane with no pane (codex, copilot, agy, opencode, local, console
#                                       --headless), "dead <cmd>" when the pane shows a bare shell or nothing; lane_watch.sh wakes the hub on dead
#   lane.sh --tier <name>               "<model> TAB <reason>": the model in the lane's row and the --allow-high-tier reason written there ("-" = none;
#                                       "site-model" for a site-model prompt). lane_watch.sh names a live lane on opus or fable with no reason.
#   lane.sh --turn <name>               what its last finished turn was: monitor (a Monitor progress event, or a finished own job answered by going back to waiting, that asked nothing; lane_watch.sh does
#                                       not wake the hub for it), real, or ? (see lane_turn_kind.py)
# Every start appends one row to ~/.claude/state/lanes/index.tsv (tab-separated, no header):
#   date  name  dir  model  billing(console|subscription; codex|copilot|agy|opencode|local)  prompt  report  session-id  start-epoch  effort(- if none)  connectors(on|off|- )  recycle-at(K tokens; "-" = default for its kind)  high-tier reason("-" = none)  project-mcp(comma list of .mcp.json servers kept on; "-" = none)  add-dirs(colon list of extra folders from --add-dir; "-" = none)  read-dirs(colon list of local-only read folders; "-" = none, optional for older rows)
# Rows from before the connectors column have nothing in it; they were started with connectors loaded and count as on.
# The session id is the one the lane's own SessionStart hook recorded (lane_session_hook.sh, ~/.claude/state/lanes/sessions/<name>), never
# a guess from file age; if it is not there yet at start, the next --status fills it in.
#
# High tier (his rule, 22 Oct 8 PM, after ten lanes ran on Opus all day and only one was entitled): opus and fable need a stated reason.
# --allow-high-tier "<reason>" at start, --resume or --model is written to column 13 of the index row and logged to tier-overrides.log; without it
# a plain opus or fable start is refused (site-model prompts and mail lanes have their own rules above). --recycle puts the lane back on sonnet
# right after the /clear unless it is a site-model lane or holds a reason; a mail lane is always sonnet.
# --tier-reset (with --recycle, issue 306): the call a high-tier lane was switched on for is delivered, so the reason in its row is closed
# ("-"), the closing is logged to tier-overrides.log ("closed"), and the lane comes back on sonnet in the same recycle, right after /clear.
#
# Effort and compaction (Claude lanes only, including --console, --headless and --resume):
# every Claude lane gets --effort <level> and a --settings JSON with an autoCompactWindow as a backstop (a lane is recycled with
# --recycle at its own line, so it should never reach it). The backstop follows the line: window_for gives min(200000, (line + 60K) / 0.84),
# because Claude Code compacts at about 0.84 x the window, not at the window (measured on 265 real auto compactions in lanes started
# with 200000: median 168K, lowest 165.5K). Default effort by model: sonnet, opus and
# fable high, haiku no flag (it takes no effort setting). --effort <level> overrides
# it (low, medium, high, xhigh, max); on --resume the level the lane started with is reused.
# The level is recorded in column 10 of the index; --status shows it with the lane's context size.
#
# A lane starts lean (Claude lanes only, every start and resume). Each lane re-reads everything it
# starts with on every turn, so the same --settings JSON also carries:
#   - bashOutputMaxChars 12000, so a command result over 12,000 characters goes to a file (preview plus path) instead of the lane's context;
#   - the plugins in LANE_PLUGINS_OFF set to false (list below, near the top of the code);
#   - disableClaudeAiConnectors, so the claude.ai connectors (Calendly, Clay, Resend, PayPal ...)
#     are not loaded. They stay on when the lane name ends in -mail, when the prompt file mentions
#     Gmail, Calendar or Drive (or get_thread, create_draft, list_drafts), or with --connectors.
#     The choice is recorded in column 11 of the index, shown by --status and reused on --resume;
#   - --disallowedTools LANE_TOOLS_OFF (the Artifact tools: their schema is about a quarter of a lane's start);
#   - claudeMdExcludes for the workspace CLAUDE.md, replaced through --append-system-prompt-file by
#     the rules, composed per lane by lane_rules_compose.py from the parts in LANE_RULES_DIR (default ~/repos/hub/lane-rules/):
#     core.md always (C18: the default is core alone, plus mail when connectors are on); --rules auto adds mail, browser, streams, coop and fleet when the lane's name, folder, prompt text or connectors
#     setting might match, and the routes sections; a start command that names --rules <list> loads exactly core plus that list, and the keywords only add a warning line
#     to the head comment for each part they would have loaded (the hub knows what the job needs). (the composed file is ~/.claude/state/lanes/.rules/<lane folder name>.md; a resume reuses it). LANE_RULES (default
#     ~/repos/hub/lane-rules.md) is now a short pointer that prompts saying "Read lane-rules.md first" still read cheaply;
#     both happen only when that file exists; a repo's own CLAUDE.md files load as usual. In the same case autoMemoryEnabled is false, so the
#     memory index (MEMORY.md, about 4K tokens) is not loaded: the rule file carries the rules;
#   - skillOverrides "off" for every skill and command not in LANE_SKILLS_KEEP, and syncClaudeAiSkills false so the
#     claude.ai-synced skills (anthropic-skills:*) are not loaded (the skill listing is about 14K tokens).
#     --skills-keep <name[,name]> (start or --resume) lets one lane keep skills the rest have off, such as artifact-design for a design lane;
#     the list is recorded in ~/.claude/state/lanes/.skills/<lane folder name>.txt, so --restart and --resume keep it (--skills-keep none clears it).
#
# The hub (claude started in ~/repos) gets the same lean launch from hub_lean.py through a project settings file, so it
# needs no flags. Every Claude lane start refreshes that file, so a machine that mostly runs lanes keeps it current.
#
# Folder trust: a new folder makes Claude Code ask "Yes, I trust this folder". For a folder
# under ~/repos this script answers it. Anywhere else the window waits for the user.
# The same poll also answers, by dialog text: with --console, the "use this API key?"
# first-run dialog (Yes); with any lane, the "Teach auto mode about your environment?"
# opt-in (Esc).
set -euo pipefail
SESSION=lanes
# What a dialog on a lane's screen looks like, for --send, --recycle and lane_screen_state: Claude Code's own dialogs and the
# Blast Radius "Run it?" dialog (issue 129: --send typed into it and the hub's words were recorded as Jonathan's refusal).
LANE_DIALOG_RE='Enter to select|enter to select|Do you want to proceed|Esc to cancel|· esc to cancel|Type something else|Blast Radius stopped a command|Hold, ask me again'
# When Codex is back comes from the one engine-blocks file (engine_blocks.py, next to this script; the dispatcher writes it, AFA_ENGINE_BLOCKS
# moves it). The phrase is "until Codex returns on <date>" while Codex is blocked and empty when it is not.
codex_back_phrase() {
  python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/engine_blocks.py" phrase codex 2>/dev/null || true
}

# Plugins switched off in every Claude lane (set to false through --settings enabledPlugins).
# Kept on: afa-mods (--status reads its band), security-guidance, code-review.
LANE_PLUGINS_OFF="
  creative-writing@grey-haven-plugins creative-writing-skills@creative-writing-skills
  deep-plan@piercelamb-plugins deep-project@piercelamb-plugins deep-implement@piercelamb-plugins
  superpowers@claude-plugins-official hookify@claude-plugins-official feature-dev@claude-plugins-official
  coderabbit@claude-plugins-official frontend-design@claude-plugins-official
  claude-code-setup@claude-plugins-official claude-md-management@claude-plugins-official
  supabase@claude-plugins-official vercel-plugin@vercel
"
# Tools withheld from every Claude lane (--disallowedTools). The Artifact tool's schema alone is about a
# quarter of a lane's starting context, and the standing rule is that nothing is published to Artifacts.
LANE_TOOLS_OFF="Artifact ArtifactComments ArtifactData"

# Skills and slash commands a lane keeps in its start-up listing (~14K tokens for all of them). Every other skill under
# ~/.claude/skills and every command under ~/.claude/commands is set to "off" through --settings skillOverrides, worked out at
# each start so a newly added one is off by default. Picked from the skills named in lane prompts (prep, session-prime,
# code-review, goal, run, graphify, email-voice-check, demo-video ...) plus the spec-kit set the app repos' lanes run.
LANE_SKILLS_KEEP="
  prep session-prime goal code-review commit ship log graphify graphify-init graph-refresh email-voice-check demo-video
  site-model agent-notes greg council director weekly-review rescuedogs-weekly-review security-review
  specify clarify plan tasks implement analyze constitution
  speckit.analyze speckit.checklist speckit.clarify speckit.constitution speckit.implement speckit.plan speckit.specify
  speckit.tasks speckit.taskstoissues speckit.workflow
"
# Built-in and plugin skills a lane never needs. They have no folder under ~/.claude, so the scan below cannot find them; each one is
# named here and set to "off" the same way. Measured 26 Nov (issue 169): a fresh lane still listed these, about 7,000 characters of
# descriptions at every start. Not listed on purpose: loop, ship-local, run and code-review:code-review (lane prompts use them), and
# workflow-authoring: with that skill off, Claude Code copies its whole reference into the Workflow tool's own description, which
# measured 17,500 characters (about 4,300 tokens) bigger, more than every skill switched off saves. Re-measure before adding a name.
LANE_BUILTIN_SKILLS_OFF="
  dataviz artifact-design artifact-diagramming artifact-capabilities update-config keybindings-help simplify steward
  fewer-permission-prompts claude-approvals schedule claude-api plugin-authoring init
"
# The workspace CLAUDE.md lanes skip, and the slim rule file that stands in for it.
LANE_WORKSPACE_MD="${LANE_WORKSPACE_MD:-$HOME/repos/CLAUDE.md}"
LANE_RULES="${LANE_RULES:-$HOME/repos/hub/lane-rules.md}"
# The standing rule every lane is told at start and at every re-prime (6 Nov 2026, Jonathan: "we have to big of a backlog to idle on smoke
# breaks"). lane_watch.sh's idle_remind_check names a lane that sits idle without QUEUE EMPTY or BLOCKED on report.md line 1,
# and its done_proof_check names a lane whose finished line 1 has no "items N" and no proof lines under "## Proof".
LANE_STANDING_RULE="Standing rule: when a step finishes, start the next item in your queue at once. End a turn only with QUEUE EMPTY or BLOCKED (who/what) on report.md line 1. Waiting on CI or a background job is not a reason to stop: start the next item while it runs. A line 1 that says the work is finished (DONE or QUEUE EMPTY) also says items N, and report.md then has a section headed ## Proof with one line per item, each holding an https:// link or the full path of a file that exists, read back from the live thing. Every report also has one line exactly in this form: Next: ACTION, by WHO. If a guard, hook or wall refuses a command, stop that action: write BLOCKED with its exact words on report.md line 1, and never retry the same action another way (another program, a wrapper, a different shell such as PowerShell or cmd), unless the refusal itself names a fix and says to run it again; then apply exactly that fix once. A scratch folder is a fresh mktemp -d every time (under the job tmp folder or the lane folder), never an old folder cleared with rm -rf and reused: that delete is held and the lane stalls."

INDEX="$HOME/.claude/state/lanes/index.tsv"

# index.tsv is written by many lane.sh runs at once (lane_watch's --ctx/--status/--recycle polls, a lane start, --model). 26 Oct: the
# in-place `cat "$tmp" >"$INDEX"` truncated the file before writing it, a second run read the half-written prefix (364 of 982 rows) and
# wrote that back, and every lane after row 364 lost its record. Now every write takes one lock, and a rewrite goes to a temp file in the
# same folder and replaces the index with an atomic mv, so a reader sees the old file or the new one, never a part. A rewrite with fewer
# rows than the file it replaces is refused and logged (index-guard.log): no lane.sh edit ever removes a row.
INDEX_LOCK="${INDEX}.lock"
INDEX_GUARD_LOG="$(dirname "$INDEX")/index-guard.log"

# Run a command (a function in this script) holding the index lock; the lock is released when it returns.
index_locked() {  # <command> [args...]
  local fd rc
  mkdir -p "$(dirname "$INDEX")"
  exec {fd}>>"$INDEX_LOCK" || return 1
  if ! flock -w 60 "$fd"; then exec {fd}>&-; echo "lane.sh: could not lock $INDEX within 60 s" >&2; return 1; fi
  rc=0; "$@" || rc=$?
  exec {fd}>&-
  return "$rc"
}

# With the lock held: replace the index with <tmp-file> (made by index_tmp, so it sits beside the index), unless it has fewer rows.
index_commit() {  # <tmp-file>
  local new="$1" old_n new_n
  old_n="$(wc -l <"$INDEX" 2>/dev/null || echo 0)"; new_n="$(wc -l <"$new")"
  if [ "$new_n" -lt "$old_n" ]; then
    printf '%s\trefused a rewrite of index.tsv: %s rows would replace %s (caller %s)\n' "$(date -Is)" "$new_n" "$old_n" "${FUNCNAME[1]:-?}" >>"$INDEX_GUARD_LOG"
    echo "lane.sh: refused to shrink $INDEX from $old_n rows to $new_n; see $INDEX_GUARD_LOG" >&2
    rm -f "$new"; return 1
  fi
  chmod --reference="$INDEX" "$new" 2>/dev/null || chmod 644 "$new"
  mv -f "$new" "$INDEX"
}
index_tmp() { mkdir -p "$(dirname "$INDEX")"; mktemp "$INDEX.tmp.XXXXXX"; }

# Append one row (a tab-separated line) under the lock, so a rewrite in progress cannot drop it.
index_append_locked() { printf '%s\n' "$1" >>"$INDEX"; }
index_append() { index_locked index_append_locked "$1"; }
PROJ="$HOME/.claude/projects"
SESS_DIR="$HOME/.claude/state/lanes/sessions"   # lane_session_hook.sh writes one file per lane here: the proof of a lane's live session
TAB=$'\t'

# Every Claude lane gets AFA_LANE=1, which tells the afa-mods Blast Radius guard this is a lane and not the hub: a hold it can
# name the fix for (a relative rm after a cd, a docker run without limits) comes back to the lane as a refusal saying how to fix
# the command, instead of a "Run it?" dialog that idles the lane until the hub answers. A lane the OpenClaw dispatcher started
# (AFA_LANE_UNATTENDED=1, or a name starting oc-) has nobody at its window at all. It also gets AFA_LANE_UNATTENDED=1 and
# AFA_LANE_HAND=<its hand-off folder>: such a lane is never asked "Run it?", it is allowed a delete inside its own folder, a
# worktree or the scratchpad and refused the rest.
lane_env_prefix() {
  # AFA_BIG_OUT=1: this lane's long script output (lane.sh --status, the inbox board, mail text) goes to a file in AFA_LANE_FOLDER with a short
  # summary on screen (big_output.py); --full prints it all. Scripts that parse output say --full themselves.
  printf 'AFA_LANE=1 '
  if [ "${AFA_LANE_UNATTENDED:-}" = 1 ] || [[ "$1" == oc-* ]]; then
    printf 'AFA_LANE_UNATTENDED=1 AFA_LANE_HAND=%q ' "$2"
  fi
  printf 'AFA_BIG_OUT=1 AFA_LANE_FOLDER=%q ' "$2"
  printf 'AFA_LANE_NAME=%q ' "$1"   # lane_session_hook.sh records the lane's session against this name
  lane_docker_env
}

# DOCKER_CONFIG=<empty folder> for a lane's shell (issue 46, 17 Oct 2026): Docker's own config names a Windows credential helper, and every pull,
# public images too, calls it over the WSL link; one timeout there failed a lane's pull of node:22-slim. With an empty config a public pull never
# calls the helper. docker compose, buildx and docker ps keep working. A lane that must pull from a private registry sets AFA_LANE_DOCKER_CONFIG=host
# when it is started and keeps the real config.
lane_docker_env() {
  [ "${AFA_LANE_DOCKER_CONFIG:-}" = host ] && return 0
  local d="$HOME/.cache/afa/docker-empty"
  mkdir -p "$d" 2>/dev/null || return 0
  printf 'DOCKER_CONFIG=%q ' "$d"
}

usage() {
  local cb; cb="$(codex_back_phrase)"; [ -z "$cb" ] || cb=" $cb"
  cat <<'USAGE' | sed "s| @CODEX_BACK@|${cb//&/\\&}|g"
Usage:
  lane.sh [--dry-run] [--restart] [--engine claude|codex|copilot|agy|opencode|local|cc-local] [--no-github] [--effort <level>] [--connectors|--no-connectors] [--recycle-at <K>] [--rules <core|auto|all|none|part[,part]>] [--project-mcp <name[,name]>] [--skills-keep <name[,name]|none>] [--add-dir <path>]... [--read-dir <absolute path>]... [--deny <rule>]... [--allow-client] [--allow-low-tier] [--allow-high-tier "<reason>"] [--claude-because "<reason>"] [--console [--headless]] [--interactive] [--ask <oc-id>] <name> <dir> <model> <prompt-file>
  lane.sh --status
  lane.sh --send <name> <text>
  lane.sh --ready <name>
  lane.sh [--dry-run] --model <name> <model>
  lane.sh [--dry-run] [--console] [--effort <level>] [--connectors] [--allow-low-tier] [--allow-high-tier "<reason>"] --resume <name>
  lane.sh [--dry-run] [--tier-reset] --recycle <name>
  lane.sh [--dry-run] --next-engine <name> [--at-reset]
  lane.sh [--dry-run] [--restart] [--claude-because "<reason>"] [--add-dir <path>]... --update <name>
  lane.sh --behind
  lane.sh [--dry-run] --unlock-gone
  lane.sh --ctx <name>
  lane.sh --start-load <name>
  lane.sh --start-parts <name>
  lane.sh --recycle-point <name>
  (--recycle-at <K> --recycle <name> sets the line and lifts a stop: the third recycle in 30 minutes is the last until then)
  (start and --resume also take --recycle-at <K>, --add-dir <path> (repeatable), --read-dir <absolute path> (local only; read-only), and --project-mcp <name[,name]>: project .mcp.json servers a lane keeps on; the rest stay off)
  (start and --resume also take --skills-keep <name[,name]>: skills this one lane keeps in its listing although lanes switch them off, such as artifact-design; recorded in ~/.claude/state/lanes/.skills/<lane folder name>.txt so --restart and --resume keep them; --skills-keep none clears the list)

Claude is the default engine. Codex, Copilot, agy, opencode and local run headless and write to out.log.
Their model flag is used only when <model> is not a Claude name.
--engine cc-local is the exception: the same interactive Claude Code window as the default engine (so --send, hooks and report.md work), pointed at the Ollama
server on this machine (AFA_CC_LOCAL_URL, default http://127.0.0.1:11434), so a lane keeps working when the weekly Claude budget is spent. <model> is an Ollama tag
(ollama/<tag> or a bare tag); a Claude name (opus, sonnet, haiku, fable) becomes qwen3.5:9b. The index row's billing word is cc-local. Claude Code insists on an
auth token, so the window reads ~/.config/cc-local/placeholder-token (made on first start; AFA_CC_LOCAL_TOKEN_FILE moves it). Its value is a
placeholder Ollama ignores, not a secret. Like local, it is allowed in client repos and ~/repos/CD (nothing leaves this machine); the no-AI wall still refuses it. --console, --headless
and --model <name> <model> do not apply to it. A quota or sign-in check never blocks it: it runs because Claude is out.
Codex, Copilot, agy and opencode refuse repositories listed in client-senders.tsv or client-repos.txt,
and folders under ~/repos/CD (opencode also refuses ~/repos itself: its free APIs train on input; local runs on this machine, so the client-repo refusal does not apply to it), except that opencode on a listed client
repository run inside lane_container.sh (a container with only the worktree and the lane folder; build its image once with lane_container.sh --build). client-repos.txt has one path per line. Blank lines
and lines starting with # are ignored. Both list files must be regular readable files; pass --allow-client to continue.
--headless is only for Claude with --console.
--interactive keeps a Claude lane in a window on the subscription, for a lane the hub will type into. Without it, a Claude lane that needs no connector (not named
*-mail, a job that does not sign in to Gmail, Calendar or Drive, no --connectors) is started as --console --headless when the Console key answers (console_probe.py, cached 5 minutes);
AFA_CONSOLE_ROUTE=off turns that off. A --restart of a lane whose last row was on the subscription stays there.
The Console gate (console_gate.py) comes first on every way onto the key: never co-op, mail or client-secret work; no cap in ~/.config/afa/console-daily-cap,
or today's spend at it, starts nothing there. An explicit --console is then refused; the routing and a --resume stay on the subscription.
No-AI wall (issue 228): every engine, claude and --console included, is refused when the folder, any --add-dir or the prompt file sits under a path in
~/.config/afa/no-ai-paths.txt (private list; a missing list means the wall is off, an unreadable one refuses everything). --allow-client does not
override it. --clean-room <scratch-dir> starts the lane in that scratch folder instead of <dir>, and only when the scratch folder and the prompt file
match nothing on the list and the prompt text names no listed path.
--ask <oc-id> claims an OpenClaw ask for this lane (its result then reaches Jonathan's OpenClaw chat).
Claude lanes default to --effort high on sonnet, opus and fable, none on haiku;
they are recycled at their own line (--recycle-at <K>, default by kind of work) and compact in place only as a backstop above it.
Claude lanes start without the claude.ai connectors, the workspace CLAUDE.md and a set of plugins.
--connectors keeps connectors; --no-connectors disables them even when the name or prompt would enable them.
A Claude lane whose prompt names data/sites/, site-model, band-wagon/stage or turnaround (3D, photo-match and Blender character work) runs only on fable or opus;
sonnet and haiku are refused there. --allow-low-tier overrides that.
A Claude lane doing mail (name ending -mail, an absorb-template prompt, or a prompt about drafting or answering email) runs on sonnet;
fable and opus are refused unless --allow-high-tier "<reason>" is given (logged to ~/.claude/state/lanes/tier-overrides.log).
A Claude lane in one of his own repos (not a client repo, not ~/repos itself) is refused unless --claude-because "<reason>" is given (logged to the same file):
his own-repo code runs on agy (--engine agy <name> <dir> gemini-4-hydrogen-high <prompt-file>) @CODEX_BACK@; with agy out of usage, --engine opencode <name> <dir> sonnet <prompt-file>. Accepted reasons: needs wsl.exe,
needs a live service (a live site), needs gh, agy out of usage, review or planning (strongest tier), not code. ("needs Docker" is refused when opencode or codex is available: they run Docker.) Mail lanes, site-model prompts and client repos never need one.
agy runs no commands, so live-site, Docker or gh (GitHub CLI) work cannot be done on it: start that work on --engine opencode or codex, or on Claude with --claude-because "needs a live site", --claude-because "needs gh" or, only while opencode and codex are both out, --claude-because "needs Docker", before agy is tried.
opus and fable need --allow-high-tier "<reason>" (written to the lane's index row, shown by --tier); --recycle returns a lane without a reason to sonnet; --tier-reset --recycle <name> closes the reason too, so a lane switched on for one call is back on sonnet after the recycle.
--tier <name> prints the lane's model and that reason.
--model <name> <model> switches a running lane and puts back the user default model that /model would otherwise change.
USAGE
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# The no-AI wall's bash helper (reads the same private lists as the hook, the poller and the digest). It lives in the wall's own folder,
# ~/.claude/no-ai-wall, by absolute path (a run from a repo checkout, which has no home copy, uses the checkout's mirror of that folder).
# A lane launcher that cannot load it must not start lanes: with no helper the wall would silently be off.
# A machine with the OS lock (install_wall_lock.py) keeps the wall in the root-owned /usr/local/lib/afa-wall, and that copy wins: a home copy is a folder a session can
# write, so it is never read once the locked one exists.
NO_AI_WALL_SH="/usr/local/lib/afa-wall/no_ai_wall.sh"  # a fixed path on purpose: a variable a session can set here would point the wall at a folder it wrote
[ -r "$NO_AI_WALL_SH" ] || NO_AI_WALL_SH="${HOME:-/nonexistent}/.claude/no-ai-wall/no_ai_wall.sh"
[ -r "$NO_AI_WALL_SH" ] || NO_AI_WALL_SH="$SCRIPT_DIR/../no-ai-wall/no_ai_wall.sh"
[ -r "$NO_AI_WALL_SH" ] || { echo "refusing: ~/.claude/no-ai-wall/no_ai_wall.sh is missing, so the no-AI wall cannot be checked" >&2; exit 1; }
# shellcheck source=../no-ai-wall/no_ai_wall.sh
. "$NO_AI_WALL_SH"
. "$SCRIPT_DIR/lane_read_dir_guard.sh"
# The vouch local_lane.sh accepts (see lane_read_dir_vouched) is written only into the start command below, never taken from the caller's environment:
# an ambient value would let a folder skip the no-AI list check lane.sh itself makes just after this.
unset LOCAL_LANE_READ_DIRS_CHECKED
add_dirs_opt=(); read_dirs_opt=(); clean_room=; full_out=0; dry=0; console=0; headless=0; interactive=0; allow_client=0; container_run=0; engine=claude; mode=start; effort_opt=; connectors_opt=0; no_connectors=0; ask_id=; allow_low_tier=0; allow_high_reason=; tier_reset=0; claude_because=; recycle_at_opt=; recycle_at_set=0; no_github=0; rules_opt=; project_mcp_opt=; restart_opt=0; deny_opt=(); skills_keep_opt=
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1; shift ;;
    --restart) restart_opt=1; shift ;;
    --help|-h) usage; exit 0 ;;
    --engine)
      [ $# -ge 2 ] || { echo "--engine requires claude, codex, copilot, agy, opencode, local, or cc-local" >&2; exit 1; }
      engine="$2"; shift 2 ;;
    --engine=*) engine="${1#*=}"; shift ;;
    --effort)
      [ $# -ge 2 ] || { echo "--effort requires low, medium, high, xhigh, or max" >&2; exit 1; }
      effort_opt="$2"; shift 2 ;;
    --effort=*) effort_opt="${1#*=}"; shift ;;
    --recycle-at)
      [ $# -ge 2 ] || { echo "--recycle-at requires a number of K tokens (40 to 150)" >&2; exit 1; }
      recycle_at_opt="$2"; recycle_at_set=1; shift 2 ;;
    --recycle-at=*) recycle_at_opt="${1#*=}"; recycle_at_set=1; shift ;;
    --rules)
      [ $# -ge 2 ] || { echo "--rules requires auto, all, none or a comma list of: mail, browser, streams, coop, fleet" >&2; exit 1; }
      rules_opt="$2"; shift 2 ;;
    --rules=*) rules_opt="${1#*=}"; shift ;;
    --add-dir)
      [ $# -ge 2 ] || { echo "--add-dir requires a folder path" >&2; exit 1; }
      add_dirs_opt+=("$2"); shift 2 ;;
    --add-dir=*) add_dirs_opt+=("${1#*=}"); shift ;;
    --read-dir)
      [ $# -ge 2 ] || { echo "--read-dir requires an absolute folder path" >&2; exit 1; }
      read_dirs_opt+=("$2"); shift 2 ;;
    --read-dir=*) read_dirs_opt+=("${1#*=}"); shift ;;
    --project-mcp)
      [ $# -ge 2 ] || { echo "--project-mcp requires a server name, or a comma list of them" >&2; exit 1; }
      project_mcp_opt="$2"; shift 2 ;;
    --project-mcp=*) project_mcp_opt="${1#*=}"; shift ;;
    --skills-keep)
      [ $# -ge 2 ] || { echo "--skills-keep requires a skill name, or a comma list of them (or none)" >&2; exit 1; }
      skills_keep_opt="$2"; shift 2 ;;
    --skills-keep=*) skills_keep_opt="${1#*=}"; shift ;;
    --deny)
      [ $# -ge 2 ] || { echo "--deny requires a permission rule, e.g. --deny 'Bash(ssh:*)'" >&2; exit 1; }
      deny_opt+=("$2"); shift 2 ;;
    --deny=*) deny_opt+=("${1#*=}"); shift ;;
    --ask)
      [ $# -ge 2 ] || { echo "--ask requires an ask id (oc-xxxxxxxx)" >&2; exit 1; }
      ask_id="$2"; shift 2 ;;
    --ask=*) ask_id="${1#*=}"; shift ;;
    --allow-client) allow_client=1; shift ;;
    --clean-room)
      [ $# -ge 2 ] || { echo "--clean-room requires a scratch folder" >&2; exit 1; }
      clean_room="$2"; shift 2 ;;
    --clean-room=*) clean_room="${1#*=}"; shift ;;
    --allow-low-tier) allow_low_tier=1; shift ;;
    --tier-reset) tier_reset=1; shift ;;
    --allow-high-tier)
      [ $# -ge 2 ] && [ -n "${2// /}" ] || { echo "--allow-high-tier needs a reason in words, e.g. --allow-high-tier \"a claim-check pass\"" >&2; exit 1; }
      allow_high_reason="$2"; shift 2 ;;
    --allow-high-tier=*)
      [ -n "${1#*=}" ] || { echo "--allow-high-tier needs a reason in words" >&2; exit 1; }
      allow_high_reason="${1#*=}"; shift ;;
    --claude-because)
      [ $# -ge 2 ] && [ -n "${2// /}" ] || { echo "--claude-because needs a reason in words, e.g. --claude-because \"needs Docker\"" >&2; exit 1; }
      claude_because="$2"; shift 2 ;;
    --claude-because=*)
      [ -n "${1#*=}" ] || { echo "--claude-because needs a reason in words" >&2; exit 1; }
      claude_because="${1#*=}"; shift ;;
    --connectors) connectors_opt=1; no_connectors=0; shift ;;
    --no-connectors) no_connectors=1; connectors_opt=0; shift ;;
    --console) console=1; shift ;;
    --headless) headless=1; shift ;;
    --interactive) interactive=1; shift ;;
    --no-github) no_github=1; shift ;;
    --status) mode=status; shift ;;
    --full) full_out=1; shift ;;
    # --send ends the options: everything after it is the lane's name and the text. install_wall_lock.py lets "lane.sh --send *" run outside the sandbox, and a later
    # --resume or --engine in that text must not be read as a flag (a blind review of the lock found that a start could ride along).
    --send) mode=send; shift; break ;;
    --ready) mode=ready; shift ;;
    --tmux-check) mode=tmuxcheck; shift ;;
    --model) mode=model; shift ;;
    --recycle) mode=recycle; shift ;;
    --update) mode=update; shift ;;
    --behind) mode=behind; shift ;;
    --unlock-gone) mode=unlock_gone; shift ;;
    --ctx) mode=ctx; shift ;;
    --start-load) mode=startload; shift ;;
    --start-parts) mode=startparts; shift ;;
    --recycle-point) mode=point; shift ;;
    --turn) mode=turn; shift ;;
    --pane) mode=pane; shift ;;
    --unsent) mode=unsent; shift ;;
    --tier) mode=tier; shift ;;
    --next-engine) mode=nextengine; shift ;;
    --at-reset) at_reset=1; shift ;;
    --resume) mode=resume; shift ;;
    *) break ;;
  esac
done

case "$engine" in
  claude|codex|copilot|agy|opencode|local|cc-local) ;;
  *) echo "unknown engine: $engine (choose claude, codex, copilot, agy, opencode, local, or cc-local)" >&2; exit 1 ;;
esac
if [ "${#read_dirs_opt[@]}" -gt 0 ] && [ "$engine" != local ]; then
  echo "--read-dir is only for --engine local (read-only local-model access)" >&2
  exit 1
fi
# cc-local (15 Dec 2026): interactive Claude Code pointed at the Ollama server on this machine, so lanes keep working when the weekly Claude budget is
# spent. It IS the Claude window (--send, hooks and report.md work as for any Claude lane), so from here on engine is "claude" and cc_local=1 marks the
# few places that differ: no quota or sign-in check, its own billing word (cc-local), a local model, and the environment cc_local_env writes.
cc_local=0
if [ "$engine" = cc-local ]; then cc_local=1; engine=claude; fi

# An engine whose program this machine does not have is refused up front, with the machine named, instead of a window that opens and dies
# on "command not found" (28 Oct 2026: the tower has no agy or OpenCode, so the dispatcher's agy-first order started lanes that died at once).
# AFA_ENGINES_AVAILABLE (a comma list of engine names, or *) says an engine is present when nothing below can show it.
# The lookup matches what the lane window will see, because lane.sh and the dispatcher run from scheduled tasks whose PATH can lack the
# user's bin folders while the window resolves the engine through an interactive shell: (1) this PATH, (2) the user's login and interactive
# shell, (3) the usual install folders. openclaw_dispatch.py engine_installed() applies the same rule; keep the two in step.
# 28 Nov 2026 (peer-inbox 285): step (3) said "present" for codex in ~/.npm-global/bin, a folder on no shell's PATH on the tower, and the lane
# window then ran a bare `codex` and died on "command not found" (exit 127). A program found only by step (3) leaves its folder in
# engine_found_dir, and the start puts that folder on the window command's PATH (launch_path_dir), so what this check says and what the window runs agree.
engine_found_dir=
engine_present() {  # <engine>
  engine_found_dir=
  case ",${AFA_ENGINES_AVAILABLE:-}," in *,"*",*|*,"$1",*) return 0 ;; esac
  command -v "$1" >/dev/null 2>&1 && return 0
  # setsid: an interactive shell started by a scheduled task (wsl.exe leaves it a terminal it is not in front of) stops itself and never
  # answers, and it ignores the plain stop a `timeout` sends, hence -k (26 Dec 2026: the filler's dry run hung on this for 180 s every time).
  local alone=; command -v setsid >/dev/null 2>&1 && alone=setsid
  if command -v timeout >/dev/null 2>&1 && [ -n "$(timeout -k 2 5 ${alone:+setsid -w} bash -lic 'command -v "$1"' _ "$1" 2>/dev/null </dev/null)" ]; then return 0; fi
  local d
  for d in "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME/.opencode/bin" "$HOME/.bun/bin" /usr/local/bin; do
    [ -x "$d/$1" ] && [ -f "$d/$1" ] && { engine_found_dir="$d"; return 0; }
  done
  return 1
}
# 30 Nov 2026 (hub board): both codex lanes the tower started died at once on "401 Unauthorized, missing bearer" because the tower's codex was
# not signed in, and own-repo Docker work still went to codex first. engine_signed_in <engine> is false only for codex and only when
# `codex login status` fails saying "Not logged in"; every other answer (signed in, no such subcommand, a timeout, no program found) fails open,
# so a codex the check cannot judge starts as before. openclaw_dispatch.py engine_signed_in() applies the same rule; keep the two in step.
# AFA_ENGINES_AVAILABLE=* (the tests' "pretend every engine is here") skips it, so a test never runs whatever codex its machine has. A codex run
# from an API key in the environment may say Not logged in while it works (unverified); then set AFA_ENGINES_AVAILABLE=* or sign in with codex login.
# A codex found only through the user's interactive shell (engine_present step 2) is not looked for here and fails open.
engine_signed_in() {  # <engine>
  [ "$1" = codex ] || return 0
  case ",${AFA_ENGINES_AVAILABLE:-}," in *,"*",*) return 0 ;; esac
  command -v timeout >/dev/null 2>&1 || return 0
  local bin d out rc=0
  bin="$(command -v codex 2>/dev/null || true)"
  if [ -z "$bin" ]; then
    for d in "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME/.opencode/bin" "$HOME/.bun/bin" /usr/local/bin; do
      [ -x "$d/codex" ] && [ -f "$d/codex" ] && { bin="$d/codex"; break; }
    done
  fi
  [ -n "$bin" ] || return 0
  out="$(timeout -k 2 15 "$bin" login status 2>&1 </dev/null)" || rc=$?
  [ "$rc" -ne 0 ] && printf '%s' "$out" | grep -qi 'not logged in' && return 1
  return 0
}
# A maintenance window (the hub's marker ~/.claude/state/maintenance-window.json, written ahead of a planned shutdown of WSL such as the 16 Dec 2026
# disk compaction) means no lane starts or resumes until the marker is gone or its hard_end has passed. --recycle, --send, --status and the
# other modes still work, so lanes can write hand-offs. A marker past hard_end is ignored, so a forgotten one cannot hold the fleet for ever.
if { [ "$mode" = start ] || [ "$mode" = resume ]; } && [ "$dry" != 1 ] && [ -e "$HOME/.claude/state/maintenance-window.json" ]; then
  mw_msg=$(python3 - "$HOME/.claude/state/maintenance-window.json" <<'PY' 2>/dev/null
import json, sys, datetime
d = json.load(open(sys.argv[1]))
end = datetime.datetime.fromisoformat(d["hard_end"])
if datetime.datetime.now(datetime.timezone.utc) < end:
    print("%s, %s; hard end %s" % (d.get("kind", "maintenance"), d.get("reason", ""), d["hard_end"]))
PY
) || mw_msg="unreadable marker"
  if [ -n "$mw_msg" ]; then
    echo "refusing to start or resume a lane: a maintenance window is on ($mw_msg). The hub removes ~/.claude/state/maintenance-window.json when it is over" >&2
    exit 75
  fi
fi
engine_program="$engine"; [ "$engine" = local ] && engine_program=opencode  # a local lane is OpenCode pointed at Ollama
launch_path_dir=
if [ "$mode" = start ]; then
  if engine_present "$engine_program"; then
    launch_path_dir="$engine_found_dir"
  else
    echo "refusing engine $engine: the program '$engine_program' is not installed on this machine ($(cat "$HOME/.config/afa/machine" 2>/dev/null || hostname)); pick another engine, or install it" >&2
    exit 1
  fi
  if ! engine_signed_in "$engine"; then
    echo "refusing engine $engine: it is not signed in on this machine ($(cat "$HOME/.config/afa/machine" 2>/dev/null || hostname)); '$engine login status' says Not logged in. Run '$engine login' there, or pick another engine" >&2
    exit 1
  fi
fi

# An engine that reported itself out of quota with a reset time (lane_fail_report.py wrote engine-out/<engine>.until) is refused until then.
if [ "$mode" = start ] && [ "$cc_local" != 1 ] && [ -r "$HOME/.claude/state/engine-out/$engine.until" ]; then   # not for cc-local: it runs because Claude is out
  until_epoch="$(head -n 1 "$HOME/.claude/state/engine-out/$engine.until" 2>/dev/null || true)"
  if [[ "$until_epoch" =~ ^[0-9]+$ ]] && [ "$until_epoch" -gt "$(date +%s)" ]; then
    echo "refusing engine $engine: it said it is out of quota and resets at $(date -d "@$until_epoch" '+%a %-I:%M %p'); pick the next engine in the order (delete $HOME/.claude/state/engine-out/$engine.until if it has come back sooner)" >&2
    exit 1
  fi
fi

# The Codex credentials file is read-only inside a lane (issue 540), so a lane can never save a refreshed login. Codex refreshes a login about 8 days after the
# last refresh, and the refresh token it gets back is probably single-use: a lane that refreshed would fail to save it and could leave the real file holding a
# used token (review of 6 Dec 2026; not confirmed against Codex's source). So a login whose file has not been rewritten for 7 days (Codex rewrites it on every
# refresh, so the file's age is the login's age; counted in minutes, because find -mtime +7 means 8 whole days) is refused here, before the lane's window and
# worktree lock exist, so starting the lane again after the refresh is not blocked by a window left behind.
if [ "$mode" = start ] && [ "$engine" = codex ] && [ "${dry:-0}" != 1 ] && [ -e "$HOME/.codex/auth.json" ] && [ -n "$(find "$HOME/.codex/auth.json" -maxdepth 0 -mmin +10080 2>/dev/null)" ]; then
  echo "refusing engine codex: the Codex login (~/.codex) has not been refreshed for over 7 days. A lane cannot save a refreshed login, so run one short Codex command outside a lane (for example: codex exec 'say ok' in a scratch folder) and start the lane again" >&2
  exit 1
fi

# Check if an engine is up: installed, signed in (codex only) and not quota-blocked (engine-blocks.json or engine-out/*.until).
# Returns 0 when the engine is available, 1 when blocked, not installed or not signed in.
engine_up() {  # <engine>
  local eng="$1"
  engine_present "$eng" || return 1
  engine_signed_in "$eng" || return 1
  local until_file="$HOME/.claude/state/engine-out/$eng.until"
  if [ -r "$until_file" ]; then
    local until_epoch; until_epoch="$(head -n 1 "$until_file" 2>/dev/null || true)"
    [[ "$until_epoch" =~ ^[0-9]+$ ]] && [ "$until_epoch" -gt "$(date +%s)" ] && return 1
  fi
  # A missing until file must not mean "up": engine-blocks.json (the one machine-written record) is checked too.
  local blocks_file; blocks_file="$(python3 -I -c 'import os; from pathlib import Path; p=Path(os.environ.get("AFA_ENGINE_BLOCKS") or Path.home()/".claude/state/engine-blocks.json"); print(p)' 2>/dev/null)"
  [ -r "$blocks_file" ] || return 0
  local block_epoch; block_epoch="$(python3 -I -c "
import json, sys, time
try:
    with open(sys.argv[1]) as f: data=json.load(f)
    rec=data.get(sys.argv[2], {})
    u=rec.get('until', 0)
    print(int(u)) if u > time.time() else print(0)
except Exception: print(0)
" "$blocks_file" "$eng" 2>/dev/null || echo 0)"
  [[ "$block_epoch" =~ ^[0-9]+$ ]] && [ "$block_epoch" -gt "$(date +%s)" ] && return 1
  return 0
}

case "$effort_opt" in
  ''|low|medium|high|xhigh|max) ;;
  *) echo "unknown effort: $effort_opt (choose low, medium, high, xhigh, or max)" >&2; exit 1 ;;
esac

if [ -n "$rules_opt" ]; then
  case "$mode" in start) ;; *) echo "--rules only applies when starting a lane" >&2; exit 1 ;; esac
  case "$rules_opt" in auto|all|none) ;; *)
    for _rp in ${rules_opt//,/ }; do
      case "$_rp" in core|mail|browser|streams|coop|fleet|none) ;;
        *) echo "unknown rule part $_rp; valid: auto, all, none, or a comma list of mail, browser, streams, coop, fleet" >&2; exit 2 ;; esac
    done ;; esac
fi
if [ "$recycle_at_set" = 1 ]; then
  # A connector lane starts near 77K, and with large tool lists far higher (27 Oct: 152K six minutes after a re-prime), so its line may
  # go to LANE_RECYCLE_MAX_CONN_K (165, just under where Claude Code compacts, about 168K); the 150 ceiling holds for the rest.
  # A resume's connectors come from its index row, so it is checked again once they are known.
  # --recycle and --update read the lane's connectors from its index row, so they check the 150 ceiling there.
  rk_max=150; { [ "$connectors_opt" = 1 ] || [ "$mode" = resume ] || [ "$mode" = recycle ] || [ "$mode" = update ]; } && rk_max=${LANE_RECYCLE_MAX_CONN_K:-165}
  [[ "$recycle_at_opt" =~ ^[0-9]+$ ]] && [ "$recycle_at_opt" -ge 40 ] && [ "$recycle_at_opt" -le "$rk_max" ] \
    || { echo "--recycle-at needs a whole number of K tokens from 40 to 150 (up to ${LANE_RECYCLE_MAX_CONN_K:-165} with --connectors; Claude Code compacts at about 168K), got: $recycle_at_opt" >&2; exit 1; }
  case "$mode" in start|resume|recycle|update) ;; *) echo "--recycle-at only applies when starting, resuming, recycling or updating a lane" >&2; exit 1 ;; esac
fi
[ "$tier_reset" != 1 ] || [ "$mode" = recycle ] || { echo "--tier-reset only applies with --recycle" >&2; exit 1; }
# --add-dir folders: each must be an existing folder; a path is stored in index column 15 as a colon list, so it may hold no colon, tab or newline.
add_dirs_new=()
if [ "${#add_dirs_opt[@]}" -gt 0 ]; then
  case "$mode" in start|resume|update) ;; *) echo "--add-dir only applies when starting or resuming a lane (or updating one)" >&2; exit 1 ;; esac
  for _ad in "${add_dirs_opt[@]}"; do
    case "$_ad" in *:*|*"$TAB"*|*$'\n'*) echo "--add-dir path may not hold a colon, tab or newline: $_ad" >&2; exit 1 ;; esac
    [ -d "$_ad" ] || { echo "--add-dir: no such folder: $_ad" >&2; exit 1; }
    add_dirs_new+=("$(cd "$_ad" && pwd -P)")
  done
fi
read_dirs_new=()
if [ "${#read_dirs_opt[@]}" -gt 0 ]; then
  case "$mode" in start|resume) ;; *) echo "--read-dir only applies when starting or resuming a lane" >&2; exit 1 ;; esac
  for _rd in "${read_dirs_opt[@]}"; do
    _rd_real="$(lane_read_dir_normalize "$_rd" "$engine")" || exit 1
    read_dirs_new+=("$_rd_real")
  done
fi
if [ "$engine" = local ] && [ "${#add_dirs_opt[@]}" -gt 0 ]; then
  echo "warning: --add-dir does not grant access to a local lane; use --read-dir for read-only access" >&2
fi
if [ -n "$project_mcp_opt" ]; then
  [[ "$project_mcp_opt" =~ ^[A-Za-z0-9_.-]+(,[A-Za-z0-9_.-]+)*$ ]] \
    || { echo "--project-mcp needs server names of letters, digits, _ . - separated by commas, got: $project_mcp_opt" >&2; exit 1; }
  case "$mode" in start|resume) ;; *) echo "--project-mcp only applies when starting or resuming a lane" >&2; exit 1 ;; esac
fi
if [ -n "$skills_keep_opt" ]; then
  [[ "$skills_keep_opt" =~ ^(none|[A-Za-z0-9_.:-]+(,[A-Za-z0-9_.:-]+)*)$ ]] \
    || { echo "--skills-keep needs skill names of letters, digits, _ . : - separated by commas, or none, got: $skills_keep_opt" >&2; exit 1; }
  case "$mode" in start|resume) ;; *) echo "--skills-keep only applies when starting or resuming a lane" >&2; exit 1 ;; esac
  [ "$engine" = claude ] || { echo "--skills-keep only applies to Claude lanes (skill listings are a Claude Code setting), not $engine" >&2; exit 1; }
fi
if [ "${#deny_opt[@]}" -gt 0 ]; then
  case "$mode" in start|resume) ;; *) echo "--deny only applies when starting or resuming a lane" >&2; exit 1 ;; esac
  [ "$engine" = claude ] || { echo "--deny only applies to Claude lanes (it feeds --disallowedTools), not $engine" >&2; exit 1; }
  for _dn in "${deny_opt[@]}"; do
    [[ "$_dn" =~ ^[A-Za-z][A-Za-z0-9_]*(\([^[:space:],]+\))?$ ]] \
      || { echo "--deny needs a Claude Code permission rule with no spaces or commas, like Bash(ssh:*) or Bash(*deck_write*), got: $_dn" >&2; exit 1; }
  done
fi
if [ "$no_github" = 1 ]; then
  case "$mode" in start|resume) ;; *) echo "--no-github only applies when starting or resuming a lane" >&2; exit 1 ;; esac
  [ "$engine" != claude ] || { echo "--no-github is for the free engines; a Claude lane takes --deny rules instead" >&2; exit 1; }
  [ "$engine" != copilot ] || { echo "--no-github cannot be kept for copilot: it signs in to GitHub to run. Use another free engine" >&2; exit 1; }
fi
[ -z "$ask_id" ] || [[ "$ask_id" =~ ^oc-[0-9a-f]{8}$ ]] || { echo "--ask needs an id like oc-1a2b3c4d, got: $ask_id" >&2; exit 1; }
[ -z "$ask_id" ] || [ "$mode" = start ] || { echo "--ask only applies when starting a lane" >&2; exit 1; }
[ -z "$clean_room" ] || [ "$mode" = start ] || { echo "--clean-room only applies when starting a lane" >&2; exit 1; }
[ "$headless" = 0 ] || [ "$console" = 1 ] || { echo "--headless is only valid with --console" >&2; exit 1; }
[ "$headless" = 0 ] || [ "$mode" = start ] || { echo "--headless only applies when starting a lane" >&2; exit 1; }
[ "$interactive" = 0 ] || [ "$headless" = 0 ] || { echo "--interactive and --headless contradict: a headless lane has no window to type into" >&2; exit 1; }

# Run a tmux command, or just print it under --dry-run.
t() { if [ "$dry" = 1 ]; then printf 'tmux'; printf ' %q' "$@"; echo; else tmux "$@"; fi; }

# Type a start line into a lane's window. A line over about 8 KB made tmux refuse it ("command too long"; an agy lane in a repo with 138 checkouts got one
# --add-dir for each, twice over, 21 KB; real tmux 3.5 refuses a line over about 16 KB). A long line is written to a file beside the lane folder (not inside
# it: the engine could replace a file there) and the window's own shell sources it, so every word runs exactly as typed. A file that cannot be written ends
# the start. A dry run keeps printing the whole line. tmux's limit is in bytes, not characters: ${#cmd} counts characters in a UTF-8 shell, so a path or word
# in another script could pass under the limit and still be refused. Count the bytes. Every engine's start and a --resume go through here.
send_start_line() {  # <tmux target> <lane folder> <line>
  local target="$1" hand="$2" cmd="$3" cmd_bytes startf
  cmd_bytes="$(printf %s "$cmd" | wc -c)"
  if [ "$dry" != 1 ] && [ "$cmd_bytes" -gt "${LANE_CMD_MAX:-6000}" ]; then
    startf="$(dirname "$hand")/.start-$(basename "$hand").sh"
    rm -rf -- "$startf"
    { ( umask 077; printf '%s\n' "$cmd" >"$startf" ) 2>/dev/null && [ -s "$startf" ]; } || { echo "lane.sh: the start line is $cmd_bytes bytes and cannot be written to $startf; the lane is not started" >&2; exit 1; }
    cmd="source $(printf %q "$startf")"
  fi
  t send-keys -t "$target" "$cmd" Enter
}

# A new lanes session starts at a fixed size and keeps it. A detached session otherwise sits at 80x24, and Claude Code's narrow-pane layout
# hides the spinner and input line that send_to reads (28 Oct 2026: two recycles on the tower reported FAILED although the re-prime message
# was in the lane's transcript). window-size manual keeps detached windows at default-size; windows in a session that already exists are
# never resized, so only a session created here gets these options.
SESSION_SIZE_X=200; SESSION_SIZE_Y=50
# The caller's unlocked ssh agent goes to the lanes. ~/.bashrc starts a fresh ssh-agent in any shell with no SSH_AUTH_SOCK and runs ssh-add, which asks
# for the key's passphrase; a session made from a Windows task (fleet-up.sh at sign-in) has no agent, so on 4 Nov 2026 the first lane windows sat at that
# prompt and the start command was typed into it ("Bad passphrase, try again"). When the caller's agent works (ssh-add -l exits 0), the session (-e on
# a new one) and the server's global environment (for the windows that follow) carry its socket before any window opens.
# Claude_Commandz issue 184 (25 Nov 2026): the recovery script's own shell had no SSH_AUTH_SOCK, so the session was made without one and every window stopped
# at the passphrase prompt, while an unlocked agent was running in the hub's terminal. A caller with no working agent now looks for one: a socket in
# $SSH_AGENT_SCAN_DIR (default /tmp) matching ssh-*/agent.*, owned by this user, that answers ssh-add -l with a key. The first one found is exported.
# fleet-up.sh carries the same function; tests/test_lane_ssh_agent.sh and tests/test_fleet_up.sh check each.
ssh_agent_ok() {
  command -v ssh-add >/dev/null 2>&1 || return 1
  if [ -n "${SSH_AUTH_SOCK:-}" ] && ssh-add -l >/dev/null 2>&1; then return 0; fi
  local s d
  for s in "${SSH_AGENT_SCAN_DIR:-/tmp}"/ssh-*/agent.*; do
    d=${s%/*}   # only a real, user-owned folder nobody else can write to, and a real socket in it (no symlink, nothing planted in /tmp)
    [ -d "$d" ] && [ ! -L "$d" ] && [ -O "$d" ] && [ -S "$s" ] && [ ! -L "$s" ] && [ -O "$s" ] || continue
    [ $(( 8#$(stat -c %a "$d" 2>/dev/null || echo 777) & 8#022 )) -eq 0 ] || continue
    if SSH_AUTH_SOCK="$s" ssh-add -l >/dev/null 2>&1; then export SSH_AUTH_SOCK="$s"; return 0; fi
  done
  return 1
}
share_ssh_agent() {  # needs a running tmux server
  if [ "$dry" = 1 ]; then echo "# if SSH_AUTH_SOCK works (ssh-add -l exits 0): tmux set-environment -g SSH_AUTH_SOCK <it>"; return 0; fi
  ssh_agent_ok || return 0
  tmux set-environment -g SSH_AUTH_SOCK "$SSH_AUTH_SOCK" 2>/dev/null
  # A session made by a caller that had an (older) socket keeps its own copy, which wins over the global one.
  ! tmux has-session -t "$SESSION" 2>/dev/null || tmux set-environment -t "$SESSION" SSH_AUTH_SOCK "$SSH_AUTH_SOCK" 2>/dev/null
  return 0
}
# Before a start command is typed, the new window must be at a shell prompt. A passphrase prompt (the ssh-add above, with no agent to share) is
# cancelled, the window is closed, and the start stops: typing a start command into it feeds the command to ssh-add as a passphrase guess.
pane_ready_for_start() {  # <window target>
  if [ "$dry" = 1 ]; then echo "# then wait for the shell prompt; a passphrase prompt is cancelled and the start stops"; return 0; fi
  local target="$1" prev="" cur i
  for i in $(seq 1 20); do
    cur="$(tmux capture-pane -p -t "$target" 2>/dev/null || true)"
    if command grep -qiE 'passphrase' <<<"$cur"; then
      tmux send-keys -t "$target" C-c; sleep 0.3; tmux send-keys -t "$target" C-c; sleep 0.3
      tmux kill-window -t "$target" 2>/dev/null
      echo "$target was at an ssh passphrase prompt (~/.bashrc started an ssh-agent and ran ssh-add because this shell had no SSH_AUTH_SOCK). I cancelled it, closed the window and did not start the lane. Run lane.sh from a shell whose ssh agent is unlocked (ssh-add -l exits 0)." >&2
      return 1
    fi
    if [ -n "${cur//[[:space:]]/}" ] && [ "$cur" = "$prev" ]; then return 0; fi
    prev="$cur"; sleep 0.5
  done
  return 0
}
new_lane_session() {  # <window name> <dir>
  local -a envopt=()
  [ "$dry" = 1 ] || ! ssh_agent_ok || envopt=(-e "SSH_AUTH_SOCK=$SSH_AUTH_SOCK")
  [ "$dry" = 0 ] || echo "# (a new session also gets -e SSH_AUTH_SOCK=<the caller's working agent>)"
  t new-session -d -x "$SESSION_SIZE_X" -y "$SESSION_SIZE_Y" -s "$SESSION" -n "$1" -c "$2" ${envopt[@]+"${envopt[@]}"} 8>&- 9>&-   # the tmux server lives on: it must not keep a caller's lock (fleet-up fd 8, the status refresh fd 9)
  t set-option -t "$SESSION" window-size manual
  t set-option -t "$SESSION" default-size "${SESSION_SIZE_X}x${SESSION_SIZE_Y}"
}

# Where a session's transcript lives. Claude Code files it under the folder the lane is in WHEN the session starts, so a lane started in the
# repo folder that moved into a worktree gets its next transcript under the worktree's folder (6 Nov 2026, #275: runit-apk-3, eduity-security
# and sh-backlog-3 failed their recycles on this). The start folder's own file wins; otherwise the same id in any project folder.
transcript_of() {  # <dir> <session-id>: prints the path, or nothing when no folder holds it
  local own f
  own="$PROJ/$(sed 's/[^A-Za-z0-9]/-/g' <<<"$1")/$2.jsonl"
  [ -e "$own" ] && { echo "$own"; return 0; }
  for f in "$PROJ"/*/"$2.jsonl"; do [ -e "$f" ] && { echo "$f"; return 0; }; done
  return 0
}

# A lane's session is never guessed from file age: a folder like ~/repos also holds the hub's sessions and a person's own, and the newest
# unclaimed transcript there is not the lane's (23 Oct: mac-mini-prep was handed the hub director's session). The proof is the lane's own
# process: lane_session_hook.sh (a SessionStart hook in every lane's settings) records the session id against AFA_LANE_NAME, and the pane it
# ran in. proven_session prints that id when it was recorded at/after <start-epoch>, its pane (when tmux can say) is a window of that
# name, and no OTHER lane's row claims it.
proven_session() {  # <name> <start-epoch>
  local name="$1" start="${2:-0}" f id ts pane win
  [[ "$start" =~ ^[0-9]+$ ]] || start=0
  f="$SESS_DIR/$name"; [ -s "$f" ] || return 0
  IFS="$TAB" read -r id ts pane < <(tail -n 1 "$f")
  [[ "$ts" =~ ^[0-9]+$ ]] && [ "$ts" -ge $((start - 2)) ] || return 0
  if [[ "${pane:-}" == %* ]]; then
    win="$(tmux display -p -t "$pane" '#{window_name}' 2>/dev/null || true)"
    [ -z "$win" ] || [ "$win" = "$name" ] || return 0
  fi
  if [ -s "$INDEX" ] && awk -F'\t' -v n="$name" -v i="$id" '$2!=n && $8==i{f=1} END{exit !f}' "$INDEX"; then return 0; fi
  echo "$id"
}

# For a lane whose process predates the hook (it has no record): the transcript, born at/after <start-epoch>, that holds the message
# lane.sh itself typed into that window. The re-prime names the lane's own hand-off folder, so no other session contains it.
session_with_text() {  # <dir> <start-epoch> <text>
  local slug f b
  slug="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$1")"
  [ -d "$PROJ" ] || return 0
  # The lane's own folder first, then every other project folder: after a move into a worktree the new transcript is under the worktree's.
  while IFS= read -r f; do
    b="$(stat -c %W "$f")"; [ "$b" -gt 0 ] || b="$(stat -c %Y "$f")"
    [ "$b" -ge $(( $2 - 2 )) ] || continue
    if grep -qF -- "$3" "$f" 2>/dev/null; then basename "$f" .jsonl; return 0; fi
  done < <({ ls -t "$PROJ/$slug"/*.jsonl 2>/dev/null; ls -t "$PROJ"/*/*.jsonl 2>/dev/null | grep -vF -- "$PROJ/$slug/"; } 2>/dev/null)
}

# Fill blank session ids in the index (column 8) where a transcript can be found.
fill_ids_locked() {
  local tmp d n dir m b p r id st eff conn rk ent pm ad rd
  tmp="$(index_tmp)"
  while IFS="$TAB" read -r d n dir m b p r id st eff conn rk ent pm ad rd; do
    if { [ -z "$id" ] || [ "$id" = - ]; } && [ "${st:--}" != - ]; then
      id="$(proven_session "$n" "$st")"
    fi
    if [ -n "$rd" ]; then
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$d" "$n" "$dir" "$m" "$b" "$p" "$r" "${id:--}" "${st:--}" "${eff:-?}" "${conn:--}" "${rk:--}" "${ent:--}" "${pm:--}" "${ad:--}" "$rd" >>"$tmp"
    else
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$d" "$n" "$dir" "$m" "$b" "$p" "$r" "${id:--}" "${st:--}" "${eff:-?}" "${conn:--}" "${rk:--}" "${ent:--}" "${pm:--}" "${ad:--}" >>"$tmp"
    fi
  done <"$INDEX"
  # Nothing changed (the usual case for a status call): drop the copy and leave the index file alone.
  if cmp -s "$tmp" "$INDEX"; then rm -f "$tmp"; return 0; fi
  index_commit "$tmp"
}
fill_ids() {
  [ -s "$INDEX" ] || return 0
  # One lock-free read first: a row could change when it needs an id (column 8 empty or "-" with column 9 set and not "-"),
  # when it has an unsupported number of columns, or when any of columns 8 to 15 is empty. If no row could, there is nothing to rewrite.
  awk -F'\t' '
    NF < 15 || NF > 16 { f = 1; exit }
    { for (i = 8; i <= 15; i++) if ($i == "") { f = 1; exit } }
    ($8 == "-") && $9 != "" && $9 != "-" { f = 1; exit }
    END { exit !f }' "$INDEX" || return 0
  index_locked fill_ids_locked || true
}

# A recorded folder written by an older lane.sh can be a leftover that git no longer lists (18 Nov 2026: a start copied a pruned folder forward from the index and
# Claude Code stopped at its trust prompt). True only for a direct child of ~/repos/.worktrees named <repo>--<topic> whose repo git answers for and does not list it.
ad_unlisted() {  # <path>
  local root n repo listed
  root="$(cd "$HOME/repos" 2>/dev/null && pwd -P)" || return 1
  [ "${1%/*}" = "$root/.worktrees" ] || return 1
  n="${1##*/}"; case "$n" in *--*) ;; *) return 1 ;; esac
  repo="${n%%--*}"; [ -d "$root/$repo" ] || return 1
  listed="$(timeout 10 git -C "$root/$repo" worktree list --porcelain 2>/dev/null)" || return 1
  [ -n "$listed" ] || return 1
  case $'\n'"$listed"$'\n' in *$'\nworktree '"$1"$'\n'*) return 1 ;; esac
  return 0
}
# Extra folders (--add-dir): index column 15 holds them as a colon list, "-" = none.
ad_merge() {  # <recorded colon list or -> [new path...]: the union, recorded ones first, as a colon list or "-"
  local -a have=() all=()
  local p q dup out=""
  IFS=: read -ra have <<<"${1:--}"; shift
  for p in "${have[@]}" "$@"; do
    { [ -z "$p" ] || [ "$p" = - ]; } && continue
    # A recorded folder can be gone by the next start (a worktree removed after its merge); the engines refuse a missing --add-dir, so
    # drop it here and the index row is rewritten without it (1 Nov 2026: job-replies round 2 died at start on round 1's removed worktree).
    [ -d "$p" ] || { echo "lane.sh: dropping extra folder that no longer exists: $p" >&2; continue; }
    ad_unlisted "$p" && { echo "lane.sh: dropping recorded folder that git does not list as a checkout: $p" >&2; continue; }
    dup=0; for q in "${all[@]}"; do [ "$q" = "$p" ] && dup=1; done
    [ "$dup" = 1 ] || all+=("$p")
  done
  for p in "${all[@]}"; do out="${out:+$out:}$p"; done
  printf '%s' "${out:--}"
}
# Read-only folders for a local model are kept in column 16, separate from writable --add-dir roots.
rd_merge() {  # <recorded colon list or -> [new path...]: the union, recorded ones first
  local -a have=() all=()
  local p q real home_real dup out=""
  home_real="$(cd "$HOME" && pwd -P)"
  IFS=: read -ra have <<<"${1:--}"; shift
  for p in "${have[@]}" "$@"; do
    { [ -z "$p" ] || [ "$p" = - ]; } && continue
    [ -d "$p" ] || { echo "lane.sh: dropping read-only folder that no longer exists: $p" >&2; continue; }
    real="$(cd "$p" && pwd -P)" || continue
    if [ "$real" = / ] || [ "$real" = "$home_real" ]; then
      echo "lane.sh: dropping invalid recorded read-only folder: $p" >&2
      continue
    fi
    case "$real" in *:*|*"$TAB"*|*$'\n'*|*'*'*|*'?'*|*'['*|*']'*|*'{'*|*'}'*)
      echo "lane.sh: dropping invalid recorded read-only folder: $p" >&2
      continue ;;
    esac
    dup=0; for q in "${all[@]}"; do [ "$q" = "$real" ] && dup=1; done
    [ "$dup" = 1 ] || all+=("$real")
  done
  for p in "${all[@]}"; do out="${out:+$out:}$p"; done
  printf '%s' "${out:--}"
}
# 14 Dec 2026: one lane carried 110 --add-dir folders, one per Claude_Commandz checkout, and every one rode along in the row's recorded list at each
# recycle. A claude lane under ~/repos is given ~/repos/.worktrees as a whole (shared_read_flags), which already covers every checkout in it, so
# the extra folders only made the start longer (about 5K tokens on top of the instruction files) and the recorded list longer. This drops them,
# for a claude lane only: a folder under ~/repos/.worktrees, when the lane's own folder is under ~/repos and so gets that grant. Every other folder stays.
ad_drop_covered() {  # <lane folder> <colon list or ->: the colon list, or "-", without the folders ~/repos/.worktrees already covers
  local d="$1" root p out=""; local -a l=()
  root="$(cd "$HOME/repos" 2>/dev/null && pwd -P)" || root=""
  case "$d/" in "$root/"*) [ -n "$root" ] || { printf '%s' "${2:--}"; return 0; } ;; *) printf '%s' "${2:--}"; return 0 ;; esac
  IFS=: read -ra l <<<"${2:--}"
  for p in "${l[@]}"; do
    { [ -z "$p" ] || [ "$p" = - ]; } && continue
    case "$p/" in "$root/.worktrees/"*) continue ;; esac
    out="${out:+$out:}$p"
  done
  printf '%s' "${out:--}"
}
# "--add-dir 'path' " for each folder in a colon list ("-" or empty = nothing), to go before the other claude flags (the option takes a
# list, so a flag must follow it or the prompt would be read as a folder).
ad_flags() {  # <colon list>
  local -a l=(); local p out=""
  IFS=: read -ra l <<<"${1:--}"
  for p in "${l[@]}"; do
    { [ -z "$p" ] || [ "$p" = - ]; } && continue
    [ -d "$p" ] || { echo "lane.sh: skipping extra folder that no longer exists: $p" >&2; continue; }  # same reason as in ad_merge
    out+="--add-dir $(printf %q "$p") "
  done
  printf '%s' "$out"
}
# A lane started in a repo reads and edits that repo's own worktree checkouts, ~/repos/.worktrees/<repo>--<topic>. They sit outside the lane's
# folder, so Claude Code's "Read outside the working directories" dialog froze the lane on every file in one (sh-1414, 29 Oct 2026, three times;
# each stop woke the hub). Each existing checkout of the lane's own repo becomes an --add-dir: no global allow and the guard stays on, and
# another repo's checkouts stay out of reach. <repo> is the first folder under ~/repos (or, for a lane started in a checkout, the part of
# its name before "--"). Only a folder that git lists for that repo counts (git worktree list), not any folder with a matching name. A checkout made after the
# lane started is not covered until the lane is restarted or resumed.
own_checkouts() {  # <lane folder>: one existing checkout folder per line
  local root wt rel repo c
  root="$(cd "$HOME/repos" 2>/dev/null && pwd -P)" || return 0
  wt="$root/.worktrees"; [ -d "$wt" ] || return 0
  case "$1/" in "$root/"*) rel="${1#"$root"/}" ;; *) return 0 ;; esac
  repo="${rel%%/*}"
  if [ "$repo" = .worktrees ]; then rel="${rel#.worktrees/}"; repo="${rel%%/*}"; repo="${repo%%--*}"; fi
  case "$repo" in ''|.*|*[!A-Za-z0-9._-]*) return 0 ;; esac
  # Only checkouts git itself lists for this repo (18 Nov 2026: a folder left behind after its worktree was pruned, still holding an env file and a database
  # snapshot, was added as a working directory; Claude Code asked to trust it and the lane never started). Git's own list answers who is registered.
  local listed
  listed="$(timeout 10 git -C "$root/$repo" worktree list --porcelain 2>/dev/null)" || return 0
  # Only plain folders with plain names: a symlink could point anywhere, and a colon, tab or newline in a name would split the colon list in index column 15.
  for c in "$wt/$repo"--*; do
    [ -d "$c" ] && [ ! -L "$c" ] || continue
    case "${c##*/}" in *[!A-Za-z0-9._-]*) continue ;; esac
    case $'\n'"$listed"$'\n' in *$'\nworktree '"$c"$'\n'*) ;; *) continue ;; esac
    printf '%s\n' "$c"
  done
  return 0
}
# Claude Code's "Read outside the working directories" dialog freezes a lane on any file outside its folders, and an allow rule (Read(//path/**))
# does not lift it: only a working directory does. So a claude lane gets these shared folders as --add-dir as well (6 Nov 2026), which grants
# edit as well as read there (the hub accepted that): ~/.claude/state (hub-inbox.md, peer-inbox.md), Claude's own temp folder
# ${TMPDIR:-/tmp}/claude-<uid> (CI logs a lane saved there), and, for a lane in a worktree ~/repos/.worktrees/<repo>--<topic>, the main checkout
# ~/repos/<repo>. Only plain existing folders (no symlink, no colon, tab or newline in the name), none already given, none on the no-AI list.
# Computed at every start, resume and update and never written to index column 15, so the recorded list stays the explicit one.
shared_read_flags() {  # <lane folder> <colon list already given>: "--add-dir 'path' " for each, claude lanes only
  local d="$1" given=":${2:--}:" c rel repo root out="" seen=":"
  local -a cand=("$HOME/.claude/state" "${TMPDIR:-/tmp}/claude-$(id -u)")
  root="$(cd "$HOME/repos" 2>/dev/null && pwd -P)" || root=""
  case "$d/" in "$root/.worktrees/"*)
    if [ -n "$root" ]; then rel="${d#"$root"/.worktrees/}"; repo="${rel%%/*}"; repo="${repo%%--*}"
      case "$repo" in ''|.*|*[!A-Za-z0-9._-]*) ;; *) cand+=("$root/$repo") ;; esac
    fi ;; esac
  # A lane on any repo under ~/repos also gets ~/repos/.worktrees (7 Nov 2026): the worktrees it makes after launch (git worktree add) lie outside its
  # working directories, and every read in one stopped the lane on the dialog five times in one night. Not the read block turned off: reads elsewhere
  # still ask. This grants edit in other lanes' worktrees too, like the state folder above.
  case "$d/" in "$root/"*) [ -z "$root" ] || cand+=("$root/.worktrees") ;; esac
  for c in "${cand[@]}"; do
    case "$c" in *:*|*"$TAB"*|*$'\n'*) continue ;; esac
    [ -d "$c" ] && [ ! -L "$c" ] || continue
    # Owned by this user; the temp folder (a name anyone can pre-create under /tmp) also must not be writable by group or others.
    [ "$(stat -c %u "$c" 2>/dev/null)" = "$(id -u)" ] || continue
    case "${c##*/}" in claude-*) [ -z "$(find "$c" -maxdepth 0 -perm /022 2>/dev/null)" ] || continue ;; esac
    case "$given$seen" in *":$c:"*) continue ;; esac
    if no_ai_wall_paths_hit "$c"; then continue; fi
    seen+="$c:"
    out+="--add-dir $(printf %q "$c") "
  done
  printf '%s' "$out"
}
# The state folder holds the hub's own control files (the .deny and .rules files exist outside a lane's folder so a lane cannot rewrite its own
# rules; index.tsv; the heartbeat), and the main checkout's .git holds hooks every worktree runs. Granting those folders as working directories
# must not make them editable by Edit and Write, so each claude lane gets deny rules for them (Bash is unchanged, as before).
shared_read_denies() {  # <lane folder>: space-separated Edit rules, or nothing
  local d="${1:-.}" st="$HOME/.claude/state" root rel repo r out=""
  case "$HOME" in *[[:space:]]*) return 0 ;; esac
  for r in "$st/lanes/.deny/**" "$st/lanes/.rules/**" "$st/lanes/.skills/**" "$st/lanes/index.tsv" "$st/heartbeat" "$st/heartbeat.gap"; do out+="Edit(/$r) "; done
  root="$(cd "$HOME/repos" 2>/dev/null && pwd -P)" || root=""
  case "$d/" in "$root/.worktrees/"*)
    if [ -n "$root" ]; then rel="${d#"$root"/.worktrees/}"; repo="${rel%%/*}"; repo="${repo%%--*}"
      case "$repo" in ''|.*|*[!A-Za-z0-9._-]*) ;; *) out+="Edit(/$root/$repo/.git/**) " ;; esac
    fi ;; esac
  # With ~/repos/.worktrees granted (shared_read_flags), a lane could rewrite another worktree's .git pointer file and aim it at a git folder with hooks.
  # Same condition as the grant; Bash is unchanged, so the lane's own git commands still work.
  case "$d/" in "$root/"*) [ -z "$root" ] || out+="Edit(/$root/.worktrees/*/.git) " ;; esac
  printf '%s' "${out% }"
}
# Latest index row for a lane name (tab-separated line), or nothing.
index_row() { [ -s "$INDEX" ] && awk -F'\t' -v n="$1" '$2==n{r=$0} END{if(r)print r}' "$INDEX" || true; }

# Where a lane's index row can go stale: a /clear (typed by the hub or the lane itself) or a --resume starts a new transcript and nothing
# rewrites column 8 (22 Oct: harmonicegg-mail's row said da6e22ef while the live session was 00e024a9, so --ctx read 22K at 157K and
# lane_watch never recycled it). follow_session prints the lane's live session id: the one proven_session reports from the lane's own
# SessionStart hook, if its transcript exists; otherwise the row's id. A change is written back to the lane's last row. Never inferred
# from file age (23 Oct: that handed a lane in ~/repos the hub's own session). A lane started before the hook existed has no record and
# keeps its row's id until it is next recycled (lane.sh --recycle finds the new session by the message it typed).
follow_session_locked() {  # <name> <session-id>: point the lane's last row at the session
  local tmp; tmp="$(index_tmp)"
  awk -F'\t' -v OFS='\t' -v n="$1" -v id="$2" '{rows[NR]=$0; if ($2==n) last=NR} END{for (i=1;i<=NR;i++) { if (i==last) { k=split(rows[i], f, "\t"); f[8]=id; line=f[1]; for (j=2;j<=k;j++) line=line OFS f[j]; print line } else print rows[i] }}' "$INDEX" >"$tmp" \
    && index_commit "$tmp" || rm -f "$tmp"
}
follow_session() {  # <name> <dir> <session-id> <start-epoch>
  local name="$1" dir="$2" id="$3" start="${4:-0}" best
  { [ -n "$id" ] && [ "$id" != - ] && [ "$id" != "?" ] && [ -s "$INDEX" ]; } || { echo "$id"; return 0; }
  best="$(proven_session "$name" "$start")"
  if [ -z "$best" ] || [ "$best" = "$id" ] || [ -z "$(transcript_of "$dir" "$best")" ]; then echo "$id"; return 0; fi
  index_locked follow_session_locked "$name" "$best" || true
  echo "$best"
}

# Set column <col> of the lane's last index row, padding a short row out to 12 fields with "-" (an empty field would collapse in `read`).
index_set_locked() {
  local tmp; tmp="$(index_tmp)"
  awk -F'\t' -v OFS='\t' -v n="$1" -v c="$2" -v v="$3" '{rows[NR]=$0; if ($2==n) last=NR} END{for (i=1;i<=NR;i++) { if (i==last) { k=split(rows[i], f, "\t"); for (j=k+1;j<c;j++) f[j]="-"; f[c]=v; if (k<c) k=c; line=f[1]; for (j=2;j<=k;j++) line=line OFS f[j]; print line } else print rows[i] }}' "$INDEX" >"$tmp" \
    && index_commit "$tmp" || rm -f "$tmp"
}
index_set() { index_locked index_set_locked "$@"; }  # <name> <col> <value>

# Expand only the current user's ~ forms; never eval data from the repository lists.
# Match the literal ~/ prefix from list data.
# shellcheck disable=SC2088
expand_home_path() {
  case "$1" in
    '~') printf '%s\n' "$HOME" ;;
    '~/'*) printf '%s/%s\n' "$HOME" "${1#\~/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

canonical_dir() { [ -d "$1" ] && (cd -- "$1" && pwd -P); }

# Match a path equal to, or nested under, a protected repository root.
path_within() {
  if [ "$2" = / ]; then
    case "$1" in /*) return 0 ;; *) return 1 ;; esac
  fi
  case "$1" in "$2"|"$2/"*) return 0 ;; *) return 1 ;; esac
}

# OpenCode on a client repository runs inside lane_container.sh (10 Dec 2026, Jonathan's "yes"): a container that sees only the worktree and
# the lane folder, so the client's env files and keys elsewhere on the disk are out of reach. Copilot stays refused (the only GitHub token on this machine
# is a broad one, and a container cannot hold a narrower one), and ~/repos/CD stays refused for every vendor engine (co-op data goes only to the local model).
# Codex stays refused for now: its container run signed in and started, but OpenAI answered with a usage limit before it could finish a task, so it has no
# real run to show. Add codex back here once one succeeds (the command build below already knows how to start it: ~/.codex/auth.json read-only).
container_engine_ok() { [ "$engine" = opencode ]; }

check_external_target_path() {
  local candidate="$1" sender_paths="$2" repo_paths="$3" protected root

  root="$(canonical_dir "$HOME/repos/CD" 2>/dev/null || true)"
  if [ -n "$root" ] && path_within "$candidate" "$root"; then
    echo "refusing engine $engine: target is under the protected ~/repos/CD tree; pass --allow-client to continue" >&2
    return 1
  fi

  while IFS= read -r protected || [ -n "$protected" ]; do
    [ -n "$protected" ] || continue
    protected="$(expand_home_path "$protected")"
    root="$(canonical_dir "$protected" 2>/dev/null || true)"
    if [ -n "$root" ] && path_within "$candidate" "$root"; then
      container_engine_ok && { container_run=1; return 0; }
      echo "refusing engine $engine: target is a protected client repository; pass --allow-client to continue" >&2
      return 1
    fi
  done <<<"$sender_paths"

  while IFS= read -r protected || [ -n "$protected" ]; do
    case "$protected" in
      ''|'#'*) continue ;;
    esac
    protected="$(expand_home_path "$protected")"
    root="$(canonical_dir "$protected" 2>/dev/null || true)"
    if [ -n "$root" ] && path_within "$candidate" "$root"; then
      container_engine_ok && { container_run=1; return 0; }
      echo "refusing engine $engine: target is a protected client repository; pass --allow-client to continue" >&2
      return 1
    fi
  done <<<"$repo_paths"
}

# The no-AI wall (issue 228). Some clients require that their information never reaches a proprietary AI provider, Claude included, so unlike
# guard_external_engine this one applies to every engine, --console and --headless too, and --allow-client cannot override it. A lane is refused
# when its folder, any --add-dir or its prompt file sits under a path on ~/.config/afa/no-ai-paths.txt. --clean-room <scratch-dir> is the way
# to do work about such a client without being in its folder: the lane runs in the scratch folder, and only when the scratch folder and the
# prompt file match nothing on the list and the prompt text names no listed path. The refusal names no list entry (the lane's own transcript
# is a model's context); the list's entry number is enough to find it.
no_ai_wall_guard() {  # <dir> <prompt-file> [extra folders...]
  local d="$1" pf="$2"; shift 2
  if no_ai_wall_paths_hit "$d" "$pf" "$@"; then
    echo "refusing engine $engine: the folder, an --add-dir or the prompt file is on the no-AI list (~/.config/afa/no-ai-paths.txt); no engine may start there, and --allow-client does not apply. Use --clean-room <scratch-dir> for work that must not touch it" >&2
    return 1
  fi
  return 0
}

no_ai_clean_room() {  # <scratch-dir> <prompt-file> [extra folders...]: sets dir to the canonical scratch folder, or refuses
  local sc="$1" pf="$2" cr; shift 2
  [ -d "$sc" ] || { echo "--clean-room: no such folder: $sc" >&2; return 1; }
  cr="$(cd "$sc" && pwd -P)"
  if no_ai_wall_paths_hit "$cr" "$pf" "$@"; then
    echo "refusing --clean-room: the scratch folder, the prompt file or an --add-dir is on the no-AI list" >&2
    return 1
  fi
  if no_ai_wall_text_hit "$pf"; then
    echo "refusing --clean-room: the prompt text names a path on the no-AI list; a clean room's prompt describes the task without naming the client's folders" >&2
    return 1
  fi
  dir="$cr"
  echo "clean room: the lane works in $cr, away from the folders on the no-AI list"
}

# A prompt that asks for a search over ~/repos/hub as a whole (28 Nov 2026: the hub's own prompt told yusuf-estimate to search it, and the wall refused
# the lane mid-run because a walled path sits inside the hub folder). warn_hub_search <prompt-file> prints ONE warning line on stderr naming that walled
# path and suggesting named files; it never refuses and never changes anything. It fires only when one line of the prompt holds a search word (search,
# grep, find, rg, scan, sweep, crawl, look through/across/over/in, walk) and the hub folder itself (~/repos/hub, $HOME/repos/hub, ${HOME}/repos/hub,
# the home path spelled out, or /home/turtle_wolfe/repos/hub, with or without a closing slash or *): a named file or a subfolder (~/repos/hub/rules/) and a
# look-alike (~/repos/hub-old) do not. The list is read only through the wall's own reader (no_ai_wall.py, imported, not changed), asking one question: which
# listed path lies inside the hub folder? Only that one path is printed, never another line of the private list. A missing list, an unreadable one or a
# reader that fails gives no warning (the wall itself still decides at start).
warn_hub_search() {  # <prompt-file>
  local pf="$1" line norm hit=0 found
  local verb='(^|[^[:alnum:]])(search|grep|rg|ripgrep|find|scan|sweep|crawl|walk|look[[:space:]]+(through|across|over|in))([^[:alnum:]]|$)'
  local hubre='~/repos/hub(/\*{0,2})?([^[:alnum:]_./-]|\.([^[:alnum:]_/-]|$)|$)'
  [ -r "$pf" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    norm=${line//'${HOME}'/'~'}; norm=${norm//'$HOME'/'~'}
    [ -z "${HOME:-}" ] || norm=${norm//"$HOME"/'~'}
    norm=${norm//'/home/turtle_wolfe'/'~'}
    if [[ $norm =~ $hubre ]] && [[ ${norm,,} =~ $verb ]]; then hit=1; break; fi
  done < "$pf"
  [ "$hit" = 1 ] || return 0
  found=$(python3 -I -c '
import os, sys
sys.path.insert(0, sys.argv[1])
import no_ai_wall as w
pl = w.load_paths()
hub = os.path.join(w.home(), "repos", "hub")
r = pl.contains(hub, hub)
if r and r != w.UNREADABLE:
    print(r)
' "$(dirname "$NO_AI_WALL_SH")" 2>/dev/null) || return 0
  [ -n "$found" ] || return 0
  echo "warning: this prompt asks to search ~/repos/hub as a whole, and the walled path $found sits inside it, so the no-AI wall will refuse the lane when it reaches that folder; name the files you need instead of the whole hub folder" >&2
  return 0
}

# A lane of more than one item on opencode's google/gemini-3-flash-preview (28 Nov 2026: its free tier is 20 requests a day, and the hub-jobs run of
# that day used them all before it committed anything; hub item 6). warn_opencode_items <prompt-file> prints ONE warning line on stderr and never refuses.
# It fires only for --engine opencode when the model the lane will really start on (opencode_model: a missing Gemini key swaps it) is
# google/gemini-3-flash-preview, and the prompt holds two or more different item numbers: a numbered line ("2. ", "3) ", also after "#" or "-") that
# is an item, or a line that starts with "Item <n>" (also after "#" or "-" or "**"). A numbered line is an item only when its text starts with a bold
# title ("1. **Title**") or it sits under a heading that says "item" or "items"; plain numbered steps ("1. Read the file") are the done-when list of one
# job (review of 28 Nov: 97 of the live lane prompts have such steps). The same number twice, or one lone line, is one item.
warn_opencode_items() {  # <prompt-file>
  local pf="$1" line n count=0 seen=" " in_items=0 bold
  local numre='^[[:space:]]*([-*#][[:space:]]*)*(\**)([0-9]+)[.)][[:space:]]+(.*)$'
  local itemre='^[[:space:]]*([-*#][[:space:]]*)*\**item[[:space:]]+([0-9]+)([^0-9]|$)'
  local headre='^[[:space:]]*#+[[:space:]]'
  local itemsheadre='(^|[^[:alnum:]])items?([^[:alnum:]]|$)'
  [ "$engine" = opencode ] || return 0
  [ -r "$pf" ] || return 0
  [ "$(opencode_model "$model")" = google/gemini-3-flash-preview ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    n=
    if [[ $line =~ $headre ]]; then
      if [[ ${line,,} =~ $itemsheadre ]]; then in_items=1; else in_items=0; fi
    fi
    if [[ $line =~ $numre ]]; then
      bold=0; [ -z "${BASH_REMATCH[2]}" ] || bold=1; [[ ${BASH_REMATCH[4]} != '**'* ]] || bold=1
      if [ "$bold" = 1 ] || [ "$in_items" = 1 ]; then n=${BASH_REMATCH[3]}; fi
    elif [[ ${line,,} =~ $itemre ]]; then n=${BASH_REMATCH[2]}
    fi
    [ -n "$n" ] || continue
    n=$((10#$n))
    case "$seen" in *" $n "*) ;; *) seen="$seen$n "; count=$((count + 1)) ;; esac
  done < "$pf"
  [ "$count" -ge 2 ] || return 0
  echo "warning: this prompt lists $count items and goes to opencode on google/gemini-3-flash-preview, whose free tier is 20 requests a day, so a lane of more than one item runs out before it commits; start one lane per item, or pick another engine (--engine agy, codex or copilot) or an opencode/ or openrouter/ model" >&2
  return 0
}

# Issue 73 (6 Dec 2026: a lane started with model "sonnet" on --engine opencode ran a Gemini model and nobody was told). opencode runs only its own
# provider/model names; a Claude alias or a model whose key is missing is swapped (opencode_model). note_opencode_model prints ONE line on stderr naming the
# model the lane will really run on whenever that is not the model asked for; it never refuses.
note_opencode_model() {  # <model>
  local want="$1" got bad
  [ "$engine" = opencode ] || return 0
  got="$(opencode_model "$want")"
  [ "$got" != "$want" ] || return 0
  if bad="$(opencode_bad_reason "$want")"; then
    echo "note: opencode skips the model \"$want\" because it failed its last start ($bad); this lane runs on $got" >&2
    return 0
  fi
  echo "note: opencode does not run the model \"$want\"; this lane runs on $got" >&2
  return 0
}

guard_external_engine() {
  local client_file="$HOME/repos/hub/client-senders.tsv"
  local repos_file="$HOME/repos/hub/client-repos.txt"
  local sender_rows sender_paths repo_paths in_worktree common_dir checkout_path checkout_root
  container_run=0
  [ "$engine" = claude ] || [ "$engine" = local ] && return 0
  [ "$allow_client" = 1 ] && return 0
  if [ "$engine" = opencode ]; then  # ~/repos itself, or any folder above it ($HOME, /), would put the client repos inside the lane's checkout
    local oc_dir oc_repos
    oc_dir="$(canonical_dir "$dir" 2>/dev/null || true)"
    oc_repos="$(canonical_dir "$HOME/repos" 2>/dev/null || echo /nonexistent)"
    if [ -z "$oc_dir" ] || path_within "$oc_repos" "$oc_dir"; then
      echo "refusing engine $engine: $dir is ~/repos or a folder above it, which holds client repositories, and opencode's free APIs train on their input; work in one sub-repo, or pass --allow-client to continue" >&2
      return 1
    fi
  fi
  if [ ! -f "$client_file" ] || [ ! -r "$client_file" ]; then
    echo "refusing engine $engine: cannot check client repositories because client-senders.tsv is missing or unreadable, or is not a regular file; pass --allow-client to continue" >&2
    return 1
  fi
  if [ ! -f "$repos_file" ] || [ ! -r "$repos_file" ]; then
    echo "refusing engine $engine: cannot check client repositories because client-repos.txt is missing or unreadable, or is not a regular file; pass --allow-client to continue" >&2
    return 1
  fi

  if ! sender_rows="$(cat -- "$client_file" 2>/dev/null)"; then
    echo "refusing engine $engine: cannot read client-senders.tsv; pass --allow-client to continue" >&2
    return 1
  fi
  if ! repo_paths="$(cat -- "$repos_file" 2>/dev/null)"; then
    echo "refusing engine $engine: cannot read client-repos.txt; pass --allow-client to continue" >&2
    return 1
  fi
  if ! sender_paths="$(awk -F '\t' '$1 !~ /^#/ && $2 != "" && !($1 == "id" && $2 == "repo_dir") {print $2}' <<<"$sender_rows")"; then
    echo "refusing engine $engine: cannot read client-senders.tsv; pass --allow-client to continue" >&2
    return 1
  fi

  check_external_target_path "$dir" "$sender_paths" "$repo_paths" || return 1

  # A worktree may live outside the protected checkout, so also check its common
  # Git directory's parent when Git identifies the usual <checkout>/.git layout.
  command -v git >/dev/null 2>&1 || return 0
  if ! in_worktree="$(git -C "$dir" rev-parse --is-inside-work-tree 2>/dev/null)" \
     || [ "$in_worktree" != true ]; then
    return 0
  fi
  if ! common_dir="$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
     || [ -z "$common_dir" ]; then
    echo "refusing engine $engine: cannot resolve the repository checkout for target; pass --allow-client to continue" >&2
    return 1
  fi

  while [ "$common_dir" != / ] && [ "${common_dir%/}" != "$common_dir" ]; do
    common_dir="${common_dir%/}"
  done
  case "$common_dir" in
    */.git)
      checkout_path="${common_dir%/.git}"
      [ -n "$checkout_path" ] || checkout_path=/
      checkout_root="$(canonical_dir "$checkout_path" 2>/dev/null || true)"
      if [ -z "$checkout_root" ]; then
        echo "refusing engine $engine: cannot resolve the repository checkout for target; pass --allow-client to continue" >&2
        return 1
      fi
      check_external_target_path "$checkout_root" "$sender_paths" "$repo_paths" || return 1
      ;;
  esac
  return 0
}

# gpt-oss-* and claude-*-4-6* pass through; anything else (including gemini-*) is checked against `agy models`:
# pass through only when listed there, else the first listed name ending in -high, else gemini-4-hydrogen-high.
agy_model() {
  case "$1" in
    gpt-oss-*|claude-*-4-6*) printf '%s' "$1"; return 0 ;;
  esac
  local agy_bin models_out="" line tok first_high="" listed=""
  agy_bin="$(command -v agy 2>/dev/null || true)"
  if [ -z "$agy_bin" ] && [ -n "${launch_path_dir:-}" ] && [ -x "$launch_path_dir/agy" ]; then
    agy_bin="$launch_path_dir/agy"
  fi
  if [ -n "$agy_bin" ]; then
    if command -v timeout >/dev/null 2>&1; then
      models_out="$(timeout 5 "$agy_bin" models 2>/dev/null </dev/null)" || models_out=""
    else
      models_out="$("$agy_bin" models 2>/dev/null </dev/null)" || models_out=""
    fi
  fi
  while IFS= read -r line; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in ""|*:|\#*) continue ;; esac
    case "$line" in "- "*|"* "*) line="${line#??}"; line="${line#"${line%%[![:space:]]*}"}" ;; esac
    tok="${line%%[[:space:]]*}"
    tok="${tok%,}"
    [ -n "$tok" ] || continue
    listed=1
    if [ "$tok" = "$1" ]; then
      printf '%s' "$1"
      return 0
    fi
    case "$tok" in *-high) [ -n "$first_high" ] || first_high="$tok" ;; esac
  done <<<"$models_out"
  if [ -n "$listed" ] && [ -n "$first_high" ]; then
    printf '%s' "$first_high"
  else
    printf 'gemini-4-hydrogen-high'
  fi
}

# OpenCode's own provider/model names pass through when they are on a provider whose free key opencode_lane.sh loads, or opencode/ (its keyless free tier); anything else (a Claude alias) is the free default.
# A model whose provider has no key on this machine is swapped for the first one that does (opencode_lane.sh would leave it out anyway; this keeps the
# lane's recorded model honest): google needs the key file under ~/.config/gemini, openrouter the one under ~/.config/openrouter, opencode/ needs none.
opencode_key_ok() {  # <model>
  case "$1" in
    google/*) [ -s "$HOME/.config/gemini/api-key" ] ;;
    openrouter/*) [ -s "$HOME/.config/openrouter/api-key" ] ;;
    *) return 0 ;;
  esac
}
# Issue 542 (21 Dec 2026): opencode_lane.sh writes one record, in ~/.claude/state/opencode-bad-models (OPENCODE_BAD_MODEL_DIR), for a model that died
# at its start on an error that is not a quota line (the vendor stopped serving it). A record younger than OPENCODE_BAD_MODEL_TTL seconds (default
# 86400) means the model is not the one a lane starts on: opencode_model swaps it like a model with no key, and when all three defaults are recorded
# the lane still starts, so opencode_lane.sh skips each with its reason, ends with "opencode: no free model started" and exits 75, which
# lane_quota_fallback.sh answers by moving the lane to Claude Sonnet. Same record name and same time limit as opencode_lane.sh; keep the two in step.
opencode_bad_reason() {  # <model>: the recorded reason when the record is fresh (exit 1 otherwise)
  local f t reason
  f="${OPENCODE_BAD_MODEL_DIR:-$HOME/.claude/state/opencode-bad-models}/$(printf '%s' "$1" | tr -c 'A-Za-z0-9._-' '_')"
  [ -r "$f" ] || return 1
  t="$(cut -d' ' -f1 -- "$f" 2>/dev/null)"
  case "$t" in ''|*[!0-9]*) return 1 ;; esac
  [ $(( $(date +%s) - t )) -lt "${OPENCODE_BAD_MODEL_TTL:-86400}" ] || return 1
  reason="$(cut -d' ' -f2- -- "$f" 2>/dev/null | cut -c1-160)"
  printf '%s' "${reason:-no reason recorded}"
}
opencode_model_ok() { opencode_key_ok "$1" && ! opencode_bad_reason "$1" >/dev/null; }  # <model>
opencode_model() {
  local m
  case "$1" in
    google/*|openrouter/*|opencode/*) m="$1" ;;
    *) m='google/gemini-3-flash-preview' ;;
  esac
  if ! opencode_model_ok "$m"; then
    for m in google/gemini-3-flash-preview openrouter/recursive/flint-v1.1:free opencode/big-pickle; do opencode_model_ok "$m" && break; done
  fi
  printf '%s' "$m"
}

# A local lane's model is an Ollama tag, written ollama/<tag>; anything else (a Claude alias) is the default.
local_model() {
  case "$1" in
    ollama/?*) printf '%s' "$1" ;;
    *) printf 'ollama/qwen3.5:9b' ;;
  esac
}

# --engine cc-local (15 Dec 2026): interactive Claude Code pointed at the Ollama server on this machine.
# The model is an Ollama tag: a Claude name (opus, sonnet, haiku, fable, claude-...) becomes qwen3.5:9b, ollama/<tag> loses its prefix, any other
# word is taken as the tag.
cc_local_model() {
  case "$1" in
    ollama/?*) printf '%s' "${1#ollama/}" ;;
    opus|sonnet|haiku|fable|claude-*) printf 'qwen3.5:9b' ;;
    *) printf '%s' "$1" ;;
  esac
}
cc_local_url() { printf '%s' "${AFA_CC_LOCAL_URL:-http://127.0.0.1:11434}"; }
# Only this machine: client repos are allowed on the promise that nothing leaves it, so a URL that is not loopback (or an answer that is not Ollama's
# model list) refuses the start. Checked at start and at resume; a dry run only prints what it would check. A stranger's program on the same local
# port is not detectable from here beyond the answer's shape.
cc_local_check_server() {
  local url; url="$(cc_local_url)"
  [[ "$url" =~ ^http://(127\.0\.0\.1|localhost|\[::1\]):[0-9]+$ ]] \
    || { echo "refusing cc-local: $url is not a loopback address (http://127.0.0.1:<port>); this engine runs only against Ollama on this machine" >&2; return 1; }
  if [ "$dry" = 1 ]; then echo "# would check that Ollama answers at $url/api/tags with a model list"; return 0; fi
  local body
  body="$(curl -s --max-time 3 "$url/api/tags" 2>/dev/null)" || body=""
  case "$body" in
    *'"models"'*) return 0 ;;
    *) echo "refusing cc-local: nothing that looks like Ollama answers at $url/api/tags; start Ollama on this machine first (ollama serve), then try again" >&2; return 1 ;;
  esac
}
# Claude Code insists on an auth token even for a local server. Ollama ignores the value, so it is a PLACEHOLDER, not a secret. It lives in its own
# folder, outside the private config folder the secret guard watches (Jonathan, 15 Dec 2026: "yes" to the separate folder), and is read at window
# time, so it is not typed into the command.
cc_local_token_file() { printf '%s' "${AFA_CC_LOCAL_TOKEN_FILE:-$HOME/.config/cc-local/placeholder-token}"; }
# The command prefix for the window: env -u clears any real Anthropic key so nothing is sent to Anthropic; NONESSENTIAL_TRAFFIC=1 stops its
# background calls; every model slot is the one local model so a subagent never asks for a Claude name Ollama does not have.
cc_local_env() {  # <ollama tag>
  local m="$1"
  printf 'env -u ANTHROPIC_API_KEY ANTHROPIC_BASE_URL=%q ANTHROPIC_AUTH_TOKEN="$(cat %q)" ' "$(cc_local_url)" "$(cc_local_token_file)"
  printf 'ANTHROPIC_DEFAULT_OPUS_MODEL=%q ANTHROPIC_DEFAULT_SONNET_MODEL=%q ANTHROPIC_DEFAULT_HAIKU_MODEL=%q ANTHROPIC_SMALL_FAST_MODEL=%q ' "$m" "$m" "$m" "$m"
  printf 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 '
}
# Makes the placeholder file when it is missing (a real start only; a dry run only says so).
cc_local_ensure_token() {
  local f; f="$(cc_local_token_file)"
  [ -s "$f" ] && return 0
  if [ "$dry" = 1 ]; then echo "# would create the placeholder token file $f (Ollama ignores its value)"; return 0; fi
  mkdir -p "$(dirname "$f")" && printf 'ollama\n' >"$f" && chmod 600 "$f" || { echo "cannot write the placeholder token file $f" >&2; return 1; }
}

is_claude_model() {
  case "$1" in
    opus|sonnet|haiku|fable|claude-*) return 0 ;;
    *) return 1 ;;
  esac
}

# 3D fitting, photo matching and site-model work is judgment work, never execution (his rule, 19 Oct: "using the lower
# models isn't a savings if it's not capable of doing the job"). A prompt that names data/sites/, site-model, band-wagon/stage or turnaround runs on
# fable or opus only; anything else (sonnet, haiku, an unnamed default) is refused unless --allow-low-tier is passed.
# What counts as 3D work in a prompt: site models, plus Blender character work (the Band Wagon stage and turnaround sheets, 29 Oct 2026).
SITE_PROMPT_RE='data/sites/|site-model|band-wagon/stage|turnaround'
# Only the task text counts (token study item 8: 63 refusals in 34 sessions came from lanes that merely quoted a rule): not fenced blocks, not
# lines starting with ">", not text inside double quotation marks. site_match prints "LINE: text" of the first task line that matches.
site_match() {  # <prompt-file>
  local out rc
  [ -r "${1:-}" ] || return 1
  out="$(timeout 20 python3 -I "$SCRIPT_DIR/lane_tier.py" taskmatch "$1" "$SITE_PROMPT_RE" 2>/dev/null)"; rc=$?
  case "$rc" in
    0) printf '%s\n' "$out"; return 0 ;;
    1) return 1 ;;
  esac
  # The helper could not run: fall back to the whole-file match, so a broken helper never lets a 3D lane through on a low tier.
  grep -nE -m1 -- "$SITE_PROMPT_RE" "$1" 2>/dev/null | cut -c1-200
  [ "${PIPESTATUS[0]}" = 0 ]
}
site_tier_ok() {  # <model> <prompt-file>
  [ "$allow_low_tier" = 1 ] && return 0
  local hit
  hit="$(site_match "$2")" || return 0
  case "${1,,}" in *opus*|*fable*) return 0 ;; esac
  echo "refusing model ${1:-(none)}: line ${hit:0:160} of the prompt names data/sites/, site-model, band-wagon/stage or turnaround, and 3D fitting, photo matching, Blender character work and site-model work runs only on fable or opus, each at effort high; never Sonnet or Haiku (rule: ~/repos/hub/lane-rules.md, 19 Oct). Pass --allow-low-tier to override." >&2
  return 1
}

# Mail is execution, never judgment (his rule, 21 Oct 7:15 PM: "why are you burning Fable on emails!"; "over 300 dollars on one fucking
# email"): the co-op mail lane redrafted one reply six times on fable and opus for $85 of a $303 day. A lane whose name ends in -mail,
# whose prompt opens with the absorb-template header, or whose prompt is about drafting or answering email runs on sonnet; fable and opus
# are refused unless --allow-high-tier "<reason>" is given, and the override is logged. A site-model prompt keeps its own rule (fable or opus).
LANE_TIER_LOG="${LANE_TIER_LOG:-$HOME/.claude/state/lanes/tier-overrides.log}"
mail_lane() {  # <name> <prompt-file>
  [[ "$1" == *-mail ]] && return 0
  [ -n "${2:-}" ] && [ -r "$2" ] || return 1
  grep -qiE '^# *absorb lane:' -- "$2" 2>/dev/null && return 0
  grep -qiE '\b(draft|redraft|answer|reply|respond|proof-?[[:space:]]?read|polish)[a-z]*\b[^.?!]{0,60}\be-?mails?\b|\be-?mails?\b[^.?!]{0,30}\b(draft|reply|replies|thread)\b' -- "$2" 2>/dev/null
}
mail_tier_ok() {  # <model> <name> <prompt-file> [verb]
  case "${1,,}" in *opus*|*fable*) ;; *) return 0 ;; esac
  mail_lane "$2" "${3:-}" || return 0
  site_match "${3:-}" >/dev/null && return 0
  if [ -n "$allow_high_reason" ]; then
    if [ "$dry" = 1 ]; then echo "# would log the mail-tier override for $2 ($1) to $LANE_TIER_LOG"
    else
      mkdir -p "$(dirname "$LANE_TIER_LOG")"
      printf '%s\t%s\t%s\tmail\t%s\n' "$(date -Is)" "$2" "$1" "$(one_line "$allow_high_reason")" >>"$LANE_TIER_LOG"
    fi
    return 0
  fi
  echo "refusing mail model $1 for $2: email work (drafting, answering, absorbing client mail) is execution and runs on sonnet, never fable or opus (his rule, 21 Oct 7:15 PM). Use sonnet, or pass --allow-high-tier \"<reason>\" (logged to $LANE_TIER_LOG)." >&2
  return 1
}

# Opus and fable cost several times sonnet, and a lane that stays on one all day is what ran up the bill (his rule, 22 Oct: ten lanes on Opus,
# only sample-fable entitled; coop-mail on Fable). So a Claude lane may run on opus or fable only with a reason WRITTEN DOWN: the
# --allow-high-tier "<reason>" given at start, resume or --model goes into index.tsv column 13 (ent, "-" = none). Site-model prompts need none
# (their own rule above) and mail lanes are settled by mail_tier_ok. A recycle puts a lane without a reason back on sonnet (policy_model),
# and lane_watch.sh names any live lane on opus or fable with no reason (lane.sh --tier prints "<model> TAB <reason>").
one_line() { printf '%s' "$1" | tr '\t\n' '  '; }
is_high_model() { case "${1,,}" in *opus*|*fable*) return 0 ;; *) return 1 ;; esac; }
site_prompt() { site_match "${1:-}" >/dev/null; }
high_tier_ok() {  # <model> <name> <prompt-file> [recorded reason]
  is_high_model "$1" || return 0
  [ -z "${4:-}" ] || [ "${4:-}" = - ] || return 0
  site_prompt "${3:-}" && return 0
  mail_lane "$2" "${3:-}" && return 0
  if [ -n "$allow_high_reason" ]; then
    if [ "$dry" = 1 ]; then echo "# would log the high-tier reason for $2 ($1) to $LANE_TIER_LOG"
    else
      mkdir -p "$(dirname "$LANE_TIER_LOG")"
      printf '%s\t%s\t%s\thigh\t%s\n' "$(date -Is)" "$2" "$1" "$(one_line "$allow_high_reason")" >>"$LANE_TIER_LOG"
    fi
    return 0
  fi
  echo "refusing model $1 for $2: opus and fable need a stated reason (his rule, 22 Oct: ten lanes ran on Opus all day with no entitlement). Use sonnet, or pass --allow-high-tier \"<reason>\"; the reason is written to the lane's index row and logged to $LANE_TIER_LOG." >&2
  return 1
}
# The reason an index row carries for a start: the stated one, or the site-model rule, else "-".
high_ent() {  # <model> <prompt-file>
  is_high_model "$1" || { echo -; return 0; }
  if [ -n "$allow_high_reason" ]; then one_line "$allow_high_reason"
  elif site_prompt "${2:-}"; then echo "site-model prompt (fable or opus only)"
  else echo -; fi
}
# The model a lane goes back to after a recycle: its own when it is not high, when its prompt is site-model work, or when it holds a reason;
# sonnet otherwise (a mail lane is always sonnet).
policy_model() {  # <model> <name> <prompt-file> <recorded reason>
  is_high_model "$1" || { echo "$1"; return 0; }
  site_prompt "${3:-}" && { echo "$1"; return 0; }
  mail_lane "$2" "${3:-}" && { echo sonnet; return 0; }
  [ -z "${4:-}" ] || [ "${4:-}" = - ] || { echo "$1"; return 0; }
  echo sonnet
}

# Keep the first N characters of each line (issue 159). `cut -c` counts bytes, so a screen line holding "·", "✔" or a box character could be cut
# in half and the page then failed to decode. This decodes the bytes itself (bad bytes become U+FFFD), so it gives the same answer in any locale.
cut_chars() {  # cut_chars <N>   (reads stdin)
  python3 -I -c 'import sys
n = int(sys.argv[1])
data = sys.stdin.buffer.read().decode("utf-8", errors="replace")
lines = data.split("\n")
if lines[-1] == "":
    lines.pop()
out = "".join(line[:n] + "\n" for line in lines)
sys.stdout.buffer.write(out.encode("utf-8"))' "$1"
}

# Default effort for a Claude model: high (sonnet, opus, fable); haiku none (prints nothing).
default_effort() {
  case "$1" in
    *haiku*) ;;
    *) echo high ;;
  esac
}

# Effort for a lane: haiku never takes one; else the override, else the recorded level, else the model default.
lane_effort() {  # <model> [recorded]
  case "$1" in *haiku*) return 0 ;; esac
  if [ -n "$effort_opt" ]; then echo "$effort_opt"
  elif case "${2:-}" in low|medium|high|xhigh|max) true ;; *) false ;; esac; then echo "$2"
  else default_effort "$1"; fi
}

# Whether a new lane keeps the claude.ai connectors: --connectors, a -mail name, or a prompt whose job really needs to sign in to Gmail,
# Calendar or Drive (connector_need.py beside this file; a bare or negated mention is not a need), unless --no-connectors overrides them.
# Prints on or off. Anything but a plain "off" from the helper, a missing helper included, is on.
lane_connectors() {  # <name> <prompt-file>
  if [ "$no_connectors" = 1 ]; then
    echo off
  elif [ "$connectors_opt" = 1 ] || [[ "$1" == *-mail ]] \
     || [ "$(python3 -I "$SCRIPT_DIR/connector_need.py" "$2" 2>/dev/null)" != off ]; then
    echo on
  else echo off; fi
}

# The recycle line and the backstop, per lane (Jonathan, 21 Oct: "this assumes all lanes should be hard coded to the same context?").
# Measured on 427 lane transcripts (lane-recycle report, 21 Oct): a median lane primes at 42-57K; one turn of a busy lane adds a median
# 18-75K and a p90 of 100-130K tokens, so a line that waits for the turn to end is overrun; and Claude Code's autoCompactWindow W fires at
# about 0.84 x W (265 real auto compactions, median 168K, lowest 165.5K), not at W. Hence: the line fires mid-turn, and the backstop sits
# LANE_BACKSTOP_ROOM_K (60) above the line where the model's window allows. Kinds differ little in cost (flat 80-100K, plateau to 160K);
# a cycle must give at least 50K of working room above its priming, which puts the ops default (primes at 57K) 10K higher.
lane_kind() {  # <prompt-file> <dir> <connectors on|off|-> -> 3d | mail | ops | code
  local t; t="$(head -c 6000 -- "$1" 2>/dev/null | tr 'A-Z' 'a-z')$(tr 'A-Z' 'a-z' <<<"$2")"
  if command grep -qE 'data/sites|site-model|band-wagon/stage|turnaround|sketchup|photogrammetry|blender' <<<"$t"; then echo 3d
  elif [ "${3:--}" = on ] || command grep -qE 'gmail|inbox|email|absorb|\bmail\b' <<<"$t"; then echo mail
  elif command grep -qE 'portainer|traefik|nextcloud|docker compose|deploy|watchdog|cron|systemd|\bops\b' <<<"$t"; then echo ops
  else echo code; fi
}
# A lane with the claude.ai connectors loaded starts near 77K tokens (their tool list alone; Job 26 Oct), so a
# 100K line left it 23K of room and it recycled every few turns. Its line is its start load plus the same 50K of working room as above.
LANE_CONNECTOR_START_K=${LANE_CONNECTOR_START_K:-77}
LANE_WORKING_ROOM_K=${LANE_WORKING_ROOM_K:-50}
# The project's instruction file is read again for each working copy of the code a lane steps into (issue 83: a 20 KB file, about 5K tokens a time, and one lane
# stepped into three). The start load is measured at the first message, when only the lane's own folder has been read, so the line gets this much more room for
# each other working copy the lane's prompt names.
LANE_INSTRUCTION_K=${LANE_INSTRUCTION_K:-5}
named_copies() {  # <prompt-file> <lane folder> -> how many distinct ~/repos/.worktrees/<repo>--<topic> folders the prompt names, not counting the lane's own folder
  local own n=0
  [ -r "${1:-}" ] || { echo 0; return 0; }
  case "${2:-}" in */.worktrees/*) own=".worktrees/${2##*/.worktrees/}" ;; *) own="" ;; esac
  n="$({ head -c 200000 -- "$1" | grep -aoE '\.worktrees/[A-Za-z0-9._-]+--[A-Za-z0-9._-]+' || true; } | sort -u | { grep -vxF -- "${own:-/}" || true; } | wc -l)"
  echo "${n// /}"
}
# standing_words <prompt-file> -> the text after each "Standing word:" line of the prompt (up to 3 lines, 300 characters each), joined with " | ".
# Issue 165: a standing permission for an outward action (deploy, publish, merge) that lives only in prompt.md reaches a recycled lane as file
# data, and the auto-mode safety checker refused every deploy until it was typed. The marker may follow a list bullet or a quote mark and any
# case; a line that only mentions the words ("Not a standing word: ...") has text before the marker and does not count.
standing_words() {
  [ -r "${1:-}" ] || return 0
  { head -c 200000 -- "$1" | LC_ALL=C tr -d '\000-\010\013-\037\177' | grep -aiE '^[[:space:]>*_-]*standing word:' || true; } | head -n 3 \
    | sed -E 's/^[[:space:]>*_-]*[Ss][Tt][Aa][Nn][Dd][Ii][Nn][Gg] [Ww][Oo][Rr][Dd]:[[:space:]*_]*//; s/[[:space:]]+$//' | cut -c1-300 | { command grep -av '^$' || true; } \
    | awk 'NR > 1 { printf " | " } { printf "%s", $0 } END { if (NR) printf "\n" }'
}
default_recycle_k() {  # <kind> [connectors on|off|-] -> K tokens
  local k floor=$(( LANE_CONNECTOR_START_K + LANE_WORKING_ROOM_K ))
  case "$1" in
    ops) k=110 ;;
    # 3d: the allowed maximum. A fresh 3D Opus lane starts near 45K and its thinking-heavy turns refill 80K in about 15 minutes (29 Oct 2026).
    3d) k=150 ;;
    *) k=100 ;;
  esac
  if [ "${2:--}" = on ] && [ "$k" -lt "$floor" ]; then k=$floor; fi
  echo "$k"
}
lane_recycle_k() {  # <stored value or empty> <prompt-file> <dir> <connectors> -> K tokens
  if [[ "${1:-}" =~ ^[0-9]+$ ]]; then echo "$1"; else default_recycle_k "$(lane_kind "${2:-}" "${3:-}" "${4:--}")" "${4:--}"; fi
}
# Characters of a command's output a lane receives inline; past it Claude Code saves the output to a file and gives a preview plus the path.
# Same value as BASH_OUTPUT_MAX_CHARS in hub_lean.py (the hub gets it through its project settings; lanes through --settings).
LANE_BASH_OUTPUT_MAX_CHARS=12000
window_for() {  # <recycle K> -> autoCompactWindow, capped at LANE_WINDOW_CAP (200000: the window of every tier a lane runs on)
  local cap=${LANE_WINDOW_CAP:-200000} w
  w=$(( ((${1:-100} + ${LANE_BACKSTOP_ROOM_K:-60}) * 100000 / 84 + 9999) / 10000 * 10000 ))
  [ "$w" -le "$cap" ] || w=$cap
  echo "$w"
}
# raise_ceiling_k <lane> <connectors on|off|->: the highest line a recycle may give the lane without being asked (--recycle-at is the
# asking). The running process compacts by itself at about 0.84 of the window it was started with, and the lowest compaction seen at
# the full 200000 window was 165.5K, so the ceiling is 165K at the full window and in proportion for a smaller one (a lane started at
# 60K has a 150000 window: 123K), and never above what a line set by hand may be (150K, or LANE_RECYCLE_MAX_CONN_K with the connectors
# on). A lane with no .window file was started before this was recorded: it keeps the old ceiling, 0.84 x the window cap - 40K = 128K.
raise_ceiling_k() {
  local cap=${LANE_WINDOW_CAP:-200000} hand=150 win c
  [ "${2:--}" = on ] && hand=${LANE_RECYCLE_MAX_CONN_K:-165}
  win="$(head -c 16 "$HOME/.claude/state/lanes/.window-$1" 2>/dev/null | tr -d '\n' || true)"
  if [[ "$win" =~ ^[0-9]+$ ]] && [ "$win" -ge 50000 ] && [ "$win" -le "$cap" ]; then
    c=$(( win * ${LANE_RECYCLE_MAX_CONN_K:-165} / 200000 ))
  else
    c=$(( cap * 84 / 100000 - 40 ))
  fi
  [ "$c" -le "$hand" ] || c=$hand
  echo "$c"
}

# Flags every Claude lane gets: effort (when the model takes one), one --settings JSON (compaction backstop from window_for,
# plugins off, connectors off unless <connectors> is on, the workspace CLAUDE.md excluded) and the slim rules.
# The workspace CLAUDE.md is excluded only when the rule file exists to replace it.
# Project MCP servers (a .mcp.json in the lane's folder or above it) are off for lanes. Claude Code asks about each new one with a
# "New MCP server found" dialog that nobody is there to answer, so the lane stalls before its prompt arrives (23 Oct, a repo's
# playwright). Listing the servers as disabled in the lane's own settings answers the dialog in advance and loads none of them.
# Prints a JSON array of server names ([] when there is none); servers the user added to Claude Code itself are not affected.
project_mcp_names() {  # <dir>
  python3 -I -c '
import json, os, sys
names, d = [], os.path.abspath(sys.argv[1])
while True:
    try:
        with open(os.path.join(d, ".mcp.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        servers = cfg.get("mcpServers") if isinstance(cfg, dict) else None
        for n in (servers if isinstance(servers, dict) else {}):
            if n not in names:
                names.append(n)
    except (OSError, ValueError):
        pass
    parent = os.path.dirname(d)
    if parent == d:
        break
    d = parent
print(json.dumps(names, separators=(",", ":")))
' "${1:-.}" 2>/dev/null || echo '[]'
}

# A connector lane started in a folder whose project settings deny claude.ai servers (deniedMcpServers) loads none of those servers:
# hub_lean.py writes such a list into ~/repos/.claude/settings.json for the hub, and every lane started in ~/repos read it too, so a
# --connectors lane there saw 6 servers and no Base44 (13 Dec 2026, poster-maker-find). A deny cannot be undone from the lane's own
# --settings (the lists merge), so such a lane starts with --setting-sources user,local: the project settings file is not read. The lane
# loses nothing it needs: plugins off, Artifact tools off, bashOutputMaxChars and hooks all come from the lane's own --settings.
# Prints "yes" when the folder itself has a .claude/settings.json with a non-empty deniedMcpServers; nothing otherwise. Only the lane's own
# folder counts: Claude Code reads project settings from there, not from the folders above it.
project_denies_mcp() {  # <dir>
  python3 -I -c '
import json, os, sys
try:
    with open(os.path.join(os.path.abspath(sys.argv[1]), ".claude", "settings.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    if isinstance(cfg, dict) and cfg.get("deniedMcpServers"):
        print("yes")
except (OSError, ValueError):
    pass
' "${1:-.}" 2>/dev/null || true
}

# Per-lane opt-in (Jonathan, 13 Dec 2026, "yes" to design lanes keeping the artifact-design skill): the skills a lane keeps beyond
# LANE_SKILLS_KEEP live one name per line in ~/.claude/state/lanes/.skills/<lane folder name>.txt, hub-owned like the .deny files (a lane
# cannot edit it: shared_read_denies). --skills-keep <a,b> at a start or --resume writes the file (it replaces the list; "none" removes it,
# and a dry run writes nothing), so --restart and --resume keep the skills with no flag. Each line is checked again on read; a bad line is
# ignored with a warning, so a damaged file can only leave a skill off, never open a door. Prints the names space-separated, or nothing.
skills_keep_extra() {  # <lane folder> [write]
  local f="$HOME/.claude/state/lanes/.skills/$(basename "${1:-}").txt" r; local -a all=()
  [ -n "${1:-}" ] || return 0
  if [ "${2:-}" = write ] && [ -n "$skills_keep_opt" ] && [ "$dry" = 0 ]; then
    if [ "$skills_keep_opt" = none ]; then rm -f "$f"
    else mkdir -p "$(dirname "$f")"; printf '%s\n' ${skills_keep_opt//,/ } >"$f"; fi
  fi
  [ "$dry" = 0 ] || [ -z "$skills_keep_opt" ] || { [ "$skills_keep_opt" = none ] || printf '%s' "${skills_keep_opt//,/ }"; return 0; }
  if [ -s "$f" ]; then
    while IFS= read -r r; do
      [ -z "$r" ] && continue
      [[ "$r" =~ ^[A-Za-z0-9_.:-]+$ ]] || { echo "WARNING: $f holds a line that is not a skill name ($r); ignored" >&2; continue; }
      all+=("$r")
    done <"$f"
  fi
  [ "${#all[@]}" -eq 0 ] || printf '%s' "${all[*]}"
}

# JSON object {"skill":"off",...} for every skill dir and command file in the claude home that is not in LANE_SKILLS_KEEP,
# plus the built-in auto-mode-setup.
lane_skill_overrides() {  # [extra skill names this lane keeps, space separated]
  python3 -I -c '
import json, os, sys
home, keep = sys.argv[1], set(sys.argv[2].split()) | set(sys.argv[4].split())
names = set(sys.argv[3].split())

for sub, is_skill in (("commands", False), ("skills", True)):
    d = os.path.join(home, sub)
    try:
        entries = sorted(os.listdir(d))
    except OSError:
        continue
    for e in entries:
        if is_skill and os.path.isfile(os.path.join(d, e, "SKILL.md")):
            names.add(e)
        elif not is_skill and e.endswith(".md"):
            names.add(e[:-3])
off = {n: "off" for n in sorted(names - keep)}
# Claude Code offers "Teach auto mode about your environment?" (the built-in /auto-mode-setup) after several auto-mode blocks; in an
# unattended lane that dialog freezes the pane (night-watch and bw-masters, 5 Nov 2026). code.claude.com/docs/en/auto-mode-config.md:
# a skillOverrides entry of "off" turns off both the command and the offer.
off["auto-mode-setup"] = "off"
print(json.dumps(off, separators=(",", ":")))
' "${LANE_CLAUDE_HOME:-$HOME/.claude}" "$LANE_SKILLS_KEEP" "$LANE_BUILTIN_SKILLS_OFF" "${1:-}" 2>/dev/null || echo '{}'
}

# --deny rules live one per line in ~/.claude/state/lanes/.deny/<lane folder name>.txt, outside the lane's own folder (the lane may write
# there, so a rule file in it could be emptied by the very text it guards against). Each line is checked again on read with the shape --deny
# demands; a bad line withholds Bash, Write and Edit from the lane (fail closed) and warns. This prints the comma list a start or resume should pass: the rules given now, added to the
# file's, or just the file's; "-" when there are none. A start (not a dry run) writes the file.
# The GitHub reads a lane started with --no-github loses when it moves to Claude: the list lane_board_intake.py gives its own Claude lanes
# (GITHUB_READS_OFF there; a test keeps the two the same).
GITHUB_READS_OFF=('Bash(gh*issue*view*)' 'Bash(gh*issue*list*)' 'Bash(gh*issue*status*)' 'Bash(gh*api*)' 'Bash(gh*search*)' 'Bash(gh*pr*view*)'
  'Bash(gh*pr*list*)' 'Bash(gh*pr*status*)' 'Bash(gh*pr*diff*)' 'Bash(*curl*github*)' 'Bash(*wget*github*)' 'WebFetch(domain:github.com)'
  'WebFetch(domain:api.github.com)')
deny_rules() {  # <lane folder> [write]
  local f="$HOME/.claude/state/lanes/.deny/$(basename "$1").txt" r; local -a all=()
  if [ -s "$f" ]; then
    while IFS= read -r r; do
      [ -z "$r" ] && continue
      [[ "$r" =~ ^[A-Za-z][A-Za-z0-9_]*(\([^[:space:],]+\))?$ ]] || { echo "WARNING: $f holds a line that is not a permission rule ($r); starting the lane with Bash, Write and Edit withheld" >&2; printf 'Bash,Write,Edit'
        [ ! -e "$(dirname "$1")/.no-github-$(basename "$1")" ] || printf ',WebFetch(domain:github.com),WebFetch(domain:api.github.com)'
        return 0; }
      all+=("$r")
    done <"$f"
  fi
  for r in ${deny_opt[@]+"${deny_opt[@]}"}; do
    case " ${all[*]:-} " in *" $r "*) ;; *) all+=("$r") ;; esac
  done
  if [ -e "$(dirname "$1")/.no-github-$(basename "$1")" ]; then
    for r in "${GITHUB_READS_OFF[@]}"; do
      case " ${all[*]:-} " in *" $r "*) ;; *) all+=("$r") ;; esac
    done
  fi
  if [ "${#all[@]}" -eq 0 ]; then printf -- '-'; return 0; fi
  if [ "${2:-}" = write ] && [ "${#deny_opt[@]}" -gt 0 ] && [ "$dry" = 0 ]; then mkdir -p "$(dirname "$f")"; printf '%s\n' "${all[@]}" >"$f"; fi
  local IFS=,; printf '%s' "${all[*]}"
}

# The rule file a Claude lane starts with: core plus the parts its name, folder, prompt text or connectors might need, written to
# ~/.claude/state/lanes/.rules/<lane folder name>.md, hub-owned and outside the lane's own folder (a file the lane can write is a file
# that could rewrite its own system prompt at its next resume, the same reason the .deny files live apart). A resume (reuse=1) keeps
# the file the lane started with. Under --dry-run nothing is written in the lane
# folder; the composed text goes to ~/.claude/state/out/dry-rules-<name>.md. When composing fails the lane gets every part, then
# the pointer file, so a lane never starts with no rules.
lane_rules_for() {  # <lane folder> <name> <dir> <connectors on|off> <prompt file> <reuse 0|1> [rules list]
  local f="$HOME/.claude/state/lanes/.rules/$(basename "$1").md" me; me="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_rules_compose.py"
  if [ "${6:-0}" = 1 ] && [ -s "$f" ]; then printf '%s' "$f"; return 0; fi
  [ "$dry" = 1 ] && f="$HOME/.claude/state/out/dry-rules-$2.md"
  mkdir -p -m 700 "$(dirname "$f")" 2>/dev/null || true
  local ra=(); [ -z "${7:-}" ] || ra=(--rules "$7")
  if python3 -I "$me" --name "$2" --dir "$3" --connectors "$4" --prompt "${5:-}" --out "$f" ${ra[@]+"${ra[@]}"} >/dev/null 2>&1; then printf '%s' "$f"
  elif python3 -I "$me" --all --out "$f" >/dev/null 2>&1; then printf '%s' "$f"
  else printf '%s' "$LANE_RULES"; fi
}

# The rule part files edited since this lane's rules file was written (its head comment says which parts the lane loaded), one path a
# line. Nothing when the lane has no composed rules file, or none of its parts changed.
changed_rule_files() {  # <lane folder>
  local f="$HOME/.claude/state/lanes/.rules/$(basename "$1").md" d="${LANE_RULES_DIR:-$HOME/repos/hub/lane-rules}" parts p
  [ -s "$f" ] || return 0
  parts="$(sed -n '1s/^<!-- lane rules parts loaded: \([^;]*\);.*/\1/p' "$f")"
  for p in ${parts//,/ }; do
    case "$p" in *[!a-z0-9_-]*|'') continue ;; esac
    [ -f "$d/$p.md" ] && [ "$d/$p.md" -nt "$f" ] && printf '%s\n' "$d/$p.md"
  done
  return 0
}

claude_lane_flags() {  # <effort or empty> <connectors on|off> [lane name] [recycle K] [dir] [project servers to keep on: a,b] [extra tool rules to deny: a,b or -] [lane folder] [prompt file] [reuse the folder's rules.md: 1]
  local json p s r mcp keep
  # Keep the hub's own lean project settings (hub_lean.py) current: any machine that starts a lane gets them.
  [ "$dry" = 1 ] || python3 -I "$(dirname "$0")/hub_lean.py" --install >/dev/null 2>&1 || true
  [ -z "$1" ] || printf -- '--effort %q ' "$1"
  local win; win="$(window_for "${4:-100}")"
  json='{"autoCompactWindow":'"$win"',"bashOutputMaxChars":'"$LANE_BASH_OUTPUT_MAX_CHARS"
  # The window is fixed for the life of this process: /clear keeps the process, so a recycle can raise the lane's line but never this
  # backstop. It is written beside the index so a recycle knows how high the line may go (raise_ceiling_k).
  [ "$dry" = 1 ] || [ -z "${3:-}" ] || printf '%s\n' "$win" 2>/dev/null >"$HOME/.claude/state/lanes/.window-$3" || true
  [ "$2" = on ] || json+=',"disableClaudeAiConnectors":true'
  mcp="$(project_mcp_names "${5:-.}")"
  # --project-mcp <name[,name]>: those servers stay out of the disabled list and are pre-approved, so no dialog and the lane has their tools.
  keep="${6:--}"
  if [ "$keep" != - ] && [ "$mcp" != '[]' ]; then
    mcp="$(python3 -I -c '
import json, sys
names, keep = json.loads(sys.argv[1]), sys.argv[2].split(",")
off = [n for n in names if n not in keep]
on = [n for n in names if n in keep]
out = []
if off: out.append("\"disabledMcpjsonServers\":" + json.dumps(off, separators=(",", ":")))
if on: out.append("\"enabledMcpjsonServers\":" + json.dumps(on, separators=(",", ":")))
print(",".join(out))
' "$mcp" "$keep" 2>/dev/null)"
    [ -z "$mcp" ] || json+=",$mcp"
  elif [ "$mcp" != '[]' ]; then
    json+=',"disabledMcpjsonServers":'"$mcp"
  fi
  [ -f "$LANE_RULES" ] && json+=",\"claudeMdExcludes\":[\"$LANE_WORKSPACE_MD\"],\"autoMemoryEnabled\":false"
  json+=',"skillOverrides":'"$(lane_skill_overrides "$(skills_keep_extra "${8:-}" write)")"',"syncClaudeAiSkills":false'
  # rules_reminder.py: every 30 tool calls, or when the same command fails twice, the lane's three key rules come back into view (at most twice per kind).
  local rr='[{"matcher":"*","hooks":[{"type":"command","command":"python3 '"$HOME"'/.claude/hooks/rules_reminder.py --role lane"}]}]'
  json+=',"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"'"$HOME"'/.claude/scripts/lane_session_hook.sh"}]}],"PostToolUse":'"$rr"',"PostToolUseFailure":'"$rr"'}'
  json+=',"enabledPlugins":{'
  for p in $LANE_PLUGINS_OFF; do json+="\"$p\":false,"; done
  json="${json%,}}"
  # An unattended lane has nobody to approve a prompt and auto mode drops the broad python3 rule, so the one roadmap post it may
  # make gets its own narrow rule, in each way the session-prime skill writes the path. Nothing else is added.
  if [ "${AFA_LANE_UNATTENDED:-}" = 1 ] || [[ "${3:-}" == oc-* ]]; then
    json+=',"permissions":{"allow":['
    for s in '~' "$HOME" '$HOME'; do
      r="Bash(python3 $s/.claude/scripts/session_prime_facts.py --post:*)"
      json+="\"$r\","
    done
    json="${json%,}]}"
  fi
  json+='}'
  printf -- '--settings %q' "$json"
  [ "$2" = on ] && [ "$(project_denies_mcp "${5:-.}")" = yes ] && printf -- ' --setting-sources user,local'
  local off="$LANE_TOOLS_OFF" sd
  [ -z "${7:-}" ] || [ "$7" = - ] || off="${off:+$off }${7//,/ }"
  sd="$(shared_read_denies "${5:-.}")"; [ -z "$sd" ] || off="${off:+$off }$sd"  # last, so the hub's own rules keep their place
  [ -z "$off" ] || printf -- ' --disallowedTools %q' "$off"
  if [ -f "$LANE_RULES" ]; then
    local rf="$LANE_RULES"
    [ -z "${8:-}" ] || [ "$8" = - ] || rf="$(lane_rules_for "$8" "${3:-lane}" "${5:-.}" "$2" "${9:-}" "${10:-0}" "${rules_opt:-}")"
    printf -- ' --append-system-prompt-file %q' "$rf"
  fi
  return 0
}

# yes / input / job / no for a lane's report: "yes" only when report.md is newer than everything the lane was told and no background job
# is running (lane_report_state.py reads the transcript). 19 Oct: "report:yes idle" got a lane closed mid-work.
report_word() {  # <report.md> <dir> <session-id>
  local rep="$1" dir="$2" id="$3" st tf=""
  [ -n "$rep" ] && [ -s "$rep" ] || { echo no; return 0; }
  if [ -n "$id" ] && [ "$id" != - ] && [ "$id" != "?" ]; then tf="$(transcript_of "$dir" "$id")"; fi
  if [ -n "$tf" ] && [ -r "$tf" ]; then
    st="$(python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_report_state.py" "$rep" "$tf" 2>/dev/null || echo '?')"
    case "$st" in input|job) echo "stale:$st"; return 0 ;; esac
  fi
  echo yes
}
# Context size in K tokens from the last assistant usage in a lane's transcript.
ctx_k() {  # <dir> <session-id>
  local f
  f="$(transcript_of "$1" "$2")"
  [ -n "$f" ] && [ -r "$f" ] || { echo "?"; return 0; }
  tail -n 400 "$f" | python3 -I -c '
import sys, json
last = None
for line in sys.stdin:
    try:
        o = json.loads(line)
    except ValueError:
        continue
    m = o.get("message")
    u = m.get("usage") if isinstance(m, dict) and o.get("type") == "assistant" and m.get("model") != "<synthetic>" else None
    if u:
        last = u
if last is None:
    print("?")
else:
    n = sum(last.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    print("%dK" % round(n / 1000))
' 2>/dev/null || echo "?"
}
# start_k <dir> <session-id>: the session's start load, what its first message already held (rules, tool lists, the first prompt), as "<n>K",
# or "?" when the transcript has no such record. The same count as ctx_k, taken from the first assistant turn instead of the last. Issue 34:
# the week's fresh sessions held a median of 64K at that point (40K to 121K), and a line set without looking at it left some lanes almost no room.
start_k() {
  local f
  f="$(transcript_of "$1" "$2")"
  [ -n "$f" ] && [ -r "$f" ] || { echo "?"; return 0; }
  # The file is opened here and read only as far as the first such turn: no pipe, so a long transcript cannot end it with a broken pipe.
  python3 -I -c '
import sys, json, itertools
for line in itertools.islice(open(sys.argv[1], "rb"), 5000):
    try:
        o = json.loads(line)
    except ValueError:
        continue
    if not isinstance(o, dict) or o.get("type") != "assistant" or o.get("isSidechain"):
        continue
    m = o.get("message")
    u = m.get("usage") if isinstance(m, dict) else None
    if not isinstance(u, dict):
        continue
    n = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    if n > 0:
        print("%dK" % round(n / 1000))
        break
else:
    print("?")
' "$f" 2>/dev/null || echo "?"
}

# instr_bytes <dir> <session-id>: "<loaded> <now>" bytes: what the session's own start loaded from instruction files under a repo (the
# "instructions" records before its first turn, type Project), and what those same files weigh now. 14 Dec 2026, the cause of the heavy starts:
# cc-rebuild's first turn held 53.9K with a 63 KB CLAUDE.md in its checkout and its fresh session after /clear held 32.2K with the 8 KB one on
# main (bridge-frag 58.5K to 36.8K the same way); the 100+ --add-dir folders added about 38 tokens each and no instruction text. "0 0" when unknown.
instr_bytes() {
  local f
  f="$(transcript_of "$1" "$2")"
  [ -n "$f" ] && [ -r "$f" ] || { echo "0 0"; return 0; }
  python3 -I -c '
import sys, json, os, itertools
old = now = 0
for line in itertools.islice(open(sys.argv[1], "rb"), 120):
    try:
        o = json.loads(line)
    except ValueError:
        continue
    if not isinstance(o, dict):
        continue
    if o.get("type") == "assistant" and not o.get("isSidechain"):
        break
    a = o.get("attachment")
    if o.get("type") != "attachment" or not isinstance(a, dict) or a.get("type") != "instructions":
        continue
    for x in a.get("files") or []:
        if not isinstance(x, dict) or x.get("type") != "Project" or not isinstance(x.get("content"), str):
            continue
        old += len(x["content"].encode("utf-8", "replace"))
        try:
            now += os.path.getsize(x.get("path") or "")
        except OSError:
            pass
print(old, now)
' "$f" 2>/dev/null || echo "0 0"
}

is_headless_billing() {
  case "$1" in codex|copilot|agy|opencode|local) return 0 ;; *) return 1 ;; esac
}

# reads_outlog <billing> <report.md>: 0 when the lane's out.log is the word on whether it is running. Judged by the newest index row's billing
# (6 Nov 2026, #301): an engine lane or a console (headless) lane writes out.log and ends with "exit <code>"; a subscription lane is a window,
# and an out.log left in its folder by an earlier headless run (a first start on opencode that ran out of quota, exit 75) says nothing about it.
reads_outlog() {
  [ -n "${2:-}" ] && [ -e "$(dirname "$2")/out.log" ] || return 1
  is_headless_billing "${1:-}" || [ "${1:-}" = console ]
}

# Colour-coded pane text (tmux capture-pane -e) in, plain text out.
strip_ansi() { sed -E 's/\x1b\[[0-9;:?]*[A-Za-z]//g'; }
# Text on the lane's input line (last line starting with the prompt arrow), from a capture-pane -e
# pane. "typed" is the normal-colour text; "dim" is Claude Code's grey suggestion (SGR 2), which
# Enter does not submit and which is not Jonathan's words. Attributes carry across lines, as in tmux.
# Only the bottom input box counts: when the pane shows two or more horizontal rules, the arrow line
# must lie between the last two (the box sits between them, the status bar below). The history echo of
# a note already submitted ("❯ Hub: ...", higher up) is never read as text still waiting in the box (14 Dec 2026:
# a broadcast garbled a pane and the watcher took such an echo for unsent input). A garbled pane can show only one
# rule (the other scrolled away or was overwritten): that rule is the top or the bottom of the box, so the arrow line
# must lie within the 8 lines below it (preferred) or the 8 lines above it; an echo 26 lines up is not the box, and
# neither is one just above a top rule whose box sits below it. A pane with no rule at all (a short capture, a test
# fixture) keeps the old reading: the last arrow line.
pane_input_text() {
  python3 -I -c '
import re, sys
want, pane = sys.argv[1], sys.stdin.read()
sgr = re.compile(r"\x1b\[([0-9;:]*)m")
csi = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]")
rule = re.compile(r"^\s*[─━]{10,}")
lines = pane.split("\n")
rules = [k for k, ln in enumerate(lines) if rule.match(csi.sub("", ln))]
if len(rules) >= 2:
    lo, hi = rules[-2], rules[-1]
else:
    lo, hi = -1, len(lines)
dim, arrows = False, []
for idx, line in enumerate(lines):
    out = {"typed": "", "dim": ""}
    arrow, i = None, 0
    while i < len(line):
        m = sgr.match(line, i)
        if m:
            ps = m.group(1).replace(":", ";").split(";")
            j = 0
            while j < len(ps):
                p = ps[j] or "0"
                if p in ("38", "48", "58"):
                    j += 3 if j + 1 < len(ps) and ps[j + 1] == "5" else 5
                    continue
                if p == "0":
                    dim = False
                elif p == "2":
                    dim = True
                elif p == "22":
                    dim = False
                j += 1
            i = m.end()
            continue
        m = csi.match(line, i)
        if m:
            i = m.end()
            continue
        c = line[i]
        i += 1
        if arrow is None:
            if c == "\u276f":
                arrow = True
            elif not c.isspace():
                arrow = False
            continue
        if arrow is False:
            continue
        out["dim" if dim else "typed"] += c
    if arrow:
        arrows.append((idx, out))
def last_between(a, b):
    got = [o for k, o in arrows if a < k < b]
    return got[-1] if got else None
if len(rules) == 1:
    # The one rule left may be the top of the box (the arrow line below it) or the bottom (the arrow line above it).
    found = last_between(rules[0], rules[0] + 9) or last_between(rules[0] - 9, rules[0])
else:
    found = last_between(lo, hi)
print(found[want].strip() if found else "")
' "$1" <<<"$2"
}
# True when the lane's input line holds no typed text; a dim suggestion counts as empty.
pane_input_empty() {
  local line
  line="$(pane_input_text typed "$1" | tr -d '[:space:]\302\240')"
  [ -z "$line" ]
}
# True when a spinner line like "✻ Thinking… (12s · ..." is on screen.
pane_spinner() { command grep -aqP '…\s*\(\d+(m \d+)?s' <<<"$1"; }

if [ "$mode" = tmuxcheck ]; then
  # TMUX OK only when tmux's socket answers (a running server, or "no server running", which is tmux speaking); the sandbox's refusal is neither. The wall-lock
  # installer runs this under the lock, because --status prints the same index rows whether tmux answers or not.
  command -v tmux >/dev/null || { echo "tmux not installed" >&2; exit 1; }
  tc_out="$(tmux list-sessions 2>&1)" && { echo "TMUX OK $(printf '%s\n' "$tc_out" | grep -c .) sessions"; exit 0; }
  case "$tc_out" in *"no server running"*) echo "TMUX OK no server running"; exit 0 ;; esac
  printf 'TMUX FAILED %s\n' "$tc_out" | head -2 >&2; exit 1
fi
if [ "$mode" = status ]; then
  command -v tmux >/dev/null || { echo "tmux not installed" >&2; exit 1; }
  # A lane or the hub session (AFA_BIG_OUT=1) sees a short count and the path of the full list (one file, out-lane-status-latest.txt, replaced on each call) when it is over 8,000 characters; --full and
  # every script that parses this list (lane_watch.sh, hub_digest.py, the dispatcher) get the whole list as before.
  if [ "$full_out" != 1 ] && [ "${AFA_BIG_OUT:-}" = 1 ] && [ -z "${LANE_STATUS_INNER:-}" ]; then
    LANE_STATUS_INNER=1 "$0" --status | python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/big_output.py" --name lane-status --latest --group-by '^[^[:space:]]+ +report:[^ ]+ +([a-z]+)'
    exit "${PIPESTATUS[0]}"
  fi
  fill_ids
  now=$(date +%s); live=" "
  if tmux has-session -t "$SESSION" 2>/dev/null; then
    while IFS= read -r w; do
      live="$live$w "
      pane_e="$(tmux capture-pane -e -p -t "$SESSION:$w" 2>/dev/null || true)"
      pane="$(strip_ansi <<<"$pane_e")"
      row="$(index_row "$w")"
      IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad rd <<<"${row:-}"
      if [ -z "$row" ]; then
        rep="$(ls -t "$HOME"/.claude/state/lanes/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-"$w"/report.md 2>/dev/null | head -1 || true)"
        dir="$(tmux display -p -t "$SESSION:$w" '#{pane_current_path}')"; m="?"; id="?"
        extra="(not in index)"
      else extra=""; fi
      [ -z "$row" ] || id="$(follow_session "$w" "$dir" "${id:-}" "${st:-0}")"
      wrote="$(report_word "${rep:-}" "${dir:-}" "${id:-}")"; why=""
      case "$wrote" in stale:*) why="${wrote#stale:}"; wrote=stale ;; esac
      outlog=""
      # A window with no index row keeps the old rule (an out.log means headless); one with a row follows the row's billing (#301).
      if { [ -z "$row" ] && [ -n "${rep:-}" ] && [ -e "$(dirname "$rep")/out.log" ]; } || reads_outlog "${b:-}" "${rep:-}"; then outlog="$(dirname "$rep")/out.log"; fi
      if [ -n "$outlog" ]; then
        # Headless lane: the process writes "exit <code>" to out.log when it ends.
        code="$(tail -n 1 "$outlog" | sed -n 's/^exit \([0-9][0-9]*\)$/\1/p')"
        if [ -z "$code" ]; then state=working
        elif [ "$code" = 0 ]; then state=done
        else state="exit$code"; fi
        pane="$(tail -n 5 "$outlog")"; pane_e=""
      elif pane_spinner "$pane" && command grep -aqF 'esc to interrupt' <<<"$pane"; then state=working   # a turn is running now: older error text above it does not make it an error
      elif command grep -aqE 'Credit balance too low|API Error' <<<"$pane"; then state=error
      elif pane_spinner "$pane"; then state=working
      else state=idle; fi
      last="$(command grep -av '^[[:space:]]*$' <<<"$pane" | command grep -avE '^[[:space:]]*[─━═]+[[:space:]]*$|⏵|🐢|^[[:space:]]*❯|esc to|Enter to confirm|Not now|Don.t show again|Teach auto mode|Auto mode works' | tail -1 | sed 's/^[[:space:]]*//' | cut_chars 80 || true)"
      sug=""
      if [ "$state" = idle ]; then
        sug="$(pane_input_text dim "$pane_e" | cut_chars 120)"
        [ -z "$sug" ] || sug="  suggestion: \"$sug\""
        # Issue 75 step 2: an idle lane whose input line still holds typed (normal-colour) text never submitted it; the hub must see that.
        uns="$(pane_input_text typed "$pane_e" | cut_chars 120)"
        [ -z "$uns" ] || sug="$sug  UNSENT INPUT: \"$uns\" (press Enter in the lane, or lane.sh --send again)"
      fi
      printf '%-18s report:%-3s %-7s %s%s\n' "$w" "$wrote" "$state" "$last" "$sug"
      ctx="?"; sload="?"   # sload: what the live session held at its first message (issue 128)
      case "${b:-subscription}" in codex|copilot|agy|opencode|local) ctx="n/a"; sload="n/a" ;; *) if [ -n "${id:-}" ] && [ "$id" != - ] && [ "$id" != "?" ]; then ctx="$(ctx_k "$dir" "$id")"; sload="$(start_k "$dir" "$id")"; fi ;; esac
      case "${b:-subscription}" in codex|copilot|agy|opencode|local) cn="n/a" ;; *) if [ -z "$row" ]; then cn="?"; else cn="${conn:--}"; [ "$cn" = - ] && cn=on; fi ;; esac
      [ -z "$why" ] || printf '    report stale: %s\n' "$([ "$why" = input ] && echo 'the lane got input after report.md was written; the report is not its last word' || echo 'a background job it started has not finished')"
      printf '    dir:%s model:%s effort:%s connectors:%s%s%s%s context:%s start:%s engine/billing:%s session:%s %s\n' "${dir:-?}" "${m:-?}" "${eff:-?}" "$cn" "$([ "${pm:--}" = - ] || printf ' project-mcp:%s' "$pm")" "$([ "${ad:--}" = - ] || printf ' add-dirs:%s' "$ad")" "$([ "${rd:--}" = - ] || printf ' read-dirs:%s' "$rd")" "$ctx" "$sload" "${b:-subscription}" "$([ "${id:--}" = - ] && echo unknown || echo "$id")" "$extra"
      # A hand-off newer than the report (or with no report) is the lane's latest word: show its Done and Next first lines, read by the
      # same rules as hub_digest.py, so a recycled lane's state is visible here without opening its folder.
      if [ -n "${rep:-}" ] && [ -s "$(dirname "$rep")/handoff.md" ] && { [ ! -e "$rep" ] || [ "$(dirname "$rep")/handoff.md" -nt "$rep" ]; }; then
        hand="$(python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_handoff_summary.py" "$(dirname "$rep")/handoff.md" 2>/dev/null | cut_chars 300 || true)"
        [ -z "$hand" ] || printf '    hand-off (newer than report): %s\n' "$hand"
      fi
    done < <(tmux list-windows -t "$SESSION" -F '#{window_name}')
  else
    echo "(no tmux session \"$SESSION\")"
  fi
  # Index lanes from the last 3 days with no window and no report.
  if [ -s "$INDEX" ]; then
    cutoff="$(date -d '3 days ago' +%F)"
    while IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad rd; do
      [[ "$d" < "$cutoff" ]] && continue
      case "$live" in *" $n "*) continue ;; esac
      [ -n "${rep:-}" ] && [ -s "$rep" ] && continue
      printf '%-18s dead, resume with: lane.sh --resume %s   (%s, %s, engine/billing %s, session %s%s%s%s)\n' "$n" "$n" "$dir" "$m" "${b:-subscription}" "$([ "${id:--}" = - ] && echo unknown || echo "$id")" "$([ "${pm:--}" = - ] || printf ', project-mcp %s' "$pm")" "$([ "${ad:--}" = - ] || printf ', add-dirs %s' "$ad")" "$([ "${rd:--}" = - ] || printf ', read-dirs %s' "$rd")"
    done < <(awk -F'\t' '{r[$2]=$0; if(!($2 in o)){o[$2]=++c; k[c]=$2}} END{for(i=1;i<=c;i++)print r[k[i]]}' "$INDEX")
  fi
  exit 0
fi

# What a lane's tmux pane is running (empty when the window or pane is gone).
window_exists() {  # <name>: true when the lane session has a window of that name
  # The window list is read into a variable first, then searched. `tmux list-windows | grep -qx` under pipefail is a race: grep -q leaves at its
  # first match, a tmux still writing is hit by SIGPIPE, the pipeline returns 141 and a window that is there is reported missing (28 Nov 2026:
  # test_lane_recycle.sh failed on a different check each run with "no window named <lane>"; tests/test_lane_window_list.sh).
  local wl
  wl="$(tmux list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null)" || return 1
  command grep -qx -- "$1" <<<"$wl"
}
pane_cmd() { tmux display -p -t "$SESSION:$1" '#{pane_current_command}' 2>/dev/null || true; }
# True when the pane runs Claude Code: its process shows as claude, node, or a version string such as 2.1.40. A bare shell (bash, zsh, sh)
# or an empty answer is a dead lane: 28 Oct 2026 a lane killed its own claude with pgrep -f and sat at a bash prompt for 3 hours, while
# --send and --recycle typed two messages into bash. Headless lanes have no pane; callers skip them, as send_held does.
pane_is_claude() {  # <name>
  case "$(pane_cmd "$1")" in
    claude|node) return 0 ;;
    [0-9]*.[0-9]*.[0-9]*) return 0 ;;
    *) return 1 ;;
  esac
}

# Type <text> into a lane window and confirm it landed (used by --send and --recycle). Returns 0 only when the words are in the lane's transcript.
send_to() {  # <name> <text...>
  [ $# -ge 2 ] || { echo "usage: lane.sh --send <name> <text>" >&2; return 1; }
  local name="$1"; shift
  # Every name this function sets is local (as in send_held), so a caller's own dir, id, m, rk and the rest are not overwritten by the call.
  local text dir id row d n m b p rep st eff conn rk ent pm ad target how pane rc hits_before
  text="$*"; dir=""; id=""
  # Control characters (Escape, Enter, Ctrl-C and the rest) in what is typed would be keystrokes in the lane's terminal, not text, so every
  # caller's text loses them here; tab is kept. Security review of issue 165's standing-word message, 25 Nov 2026.
  text="$(printf '%s' "$text" | LC_ALL=C tr -d '\000-\010\012-\037\177')"
  # Invisible Unicode (zero-width space, joiners, byte-order mark, line and paragraph separators, soft hyphen, the C1 controls) rides along in
  # text copied from a page or a note. Claude Code removes it from the input box ("Removed 1 invisible character from your prompt") and leaves
  # the note typed but unsent, so it is dropped here, before the text is typed (issue 75). Tab is kept; text that is not valid UTF-8 is kept as is.
  text="$(printf '%s' "$text" | python3 -I -c 'import sys, unicodedata
raw = sys.stdin.buffer.read()
try:
    s = raw.decode("utf-8")
except UnicodeDecodeError:
    sys.stdout.buffer.write(raw)
else:
    sys.stdout.write("".join(c for c in s if c == "\t" or unicodedata.category(c) not in ("Cf", "Cc", "Zl", "Zp")))' 2>/dev/null || printf '%s' "$text")"
  row="$(index_row "$name")"
  if [ -n "$row" ]; then
    IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
    if is_headless_billing "${b:-}"; then
      echo "$name is a $b headless lane; start a new lane with a follow-up prompt instead of sending text to its window" >&2
      return 1
    fi
  fi
  tmux has-session -t "$SESSION" 2>/dev/null && window_exists "$name" \
    || { echo "no window named $name in $SESSION" >&2; return 1; }
  # Liveness gate: type only into a pane that is running Claude. An out.log in the hand-off folder no longer switches it off: a console
  # --headless lane has one, and its window drops to bash when the run ends, so on 5 Nov 2026 a 9-line brief ran as shell commands (#243).
  if ! pane_is_claude "$name"; then
    echo "not sent: $name is not running claude (pane shows $(pane_cmd "$name" | sed 's/^$/nothing/')); its session has ended or takes no typed input. Start a fresh lane from its hand-off instead." >&2
    return 1
  fi
  target="$SESSION:$name"
  took() {  # poll up to ~$1 seconds for: input line empty and a spinner on screen
    local i pane
    for i in $(seq 1 $(($1 * 2))); do
      sleep 0.5; pane="$(tmux capture-pane -e -p -t "$target")"
      if pane_input_empty "$pane" && pane_spinner "$(strip_ansi <<<"$pane")"; then return 0; fi
    done
    return 1
  }
  # Delivered means the words are in the lane's own transcript, not only that the input line emptied (19 Oct: "I can't have you
  # dropping messages"). The transcript is the session's jsonl under ~/.claude/projects/<dir slug>, plus any written in the last 10 minutes.
  # Only the lane's OWN transcript counts (the row's id, followed to the live session), and the LAST 120 characters of the text, where the
  # "(recycle <id>)" marker sits: 28 Oct 2026 two lanes in one folder got recycle requests identical in their first 200 characters, and the
  # dead lane counted as confirmed on the other's transcript. The one exception is LANE_SEND_NEW_SINCE=<epoch>, set by --recycle for the
  # re-prime sent after /clear: that session is new, so it is also looked for among transcripts written since then that no lane's row owns.
  confirmed() {  # poll up to ~$1 seconds for a user turn or queued message in the lane's transcript that holds the text sent
    local i sid
    [ -n "${dir:-}" ] || return 2
    sid="$(follow_session "$name" "$dir" "${id:--}" "${st:-0}")"
    for i in $(seq 1 $(($1 * 2))); do
      python3 -I - "$PROJ/$(sed 's/[^A-Za-z0-9]/-/g' <<<"$dir")" "${sid:--}" "$text" "${LANE_SEND_NEW_SINCE:-}" "$INDEX" "$name" <<'PY' && return 0
import json, os, sys
proj, sid, want, since, index, me = sys.argv[1], sys.argv[2], " ".join(sys.argv[3].split())[-120:], sys.argv[4], sys.argv[5], sys.argv[6]
# A lane that moved into a worktree gets its transcripts under the worktree's folder (#275), so every project folder is read, not only the
# one named for the folder the lane started in.
root = os.path.dirname(proj)
try:
    files = [os.path.join(d, f) for d in (os.path.join(root, x) for x in os.listdir(root)) if os.path.isdir(d) for f in os.listdir(d) if f.endswith(".jsonl")]
except OSError:
    sys.exit(1)
own = os.path.join(proj, sid + ".jsonl")
if not os.path.exists(own):
    own = next((f for f in files if os.path.basename(f) == sid + ".jsonl"), own)
keep = [f for f in files if f == own]
if since.isdigit():
    claimed = set()
    try:
        with open(index, encoding="utf-8", errors="replace") as fh:
            for row in fh:
                c = row.rstrip("\n").split("\t")
                if len(c) > 7 and c[1] != me:
                    claimed.add(c[7])
    except OSError:
        pass
    keep += [f for f in files if f != own and os.path.getmtime(f) >= int(since) - 2 and os.path.basename(f)[:-6] not in claimed]
files = keep

def text_of(c):
    if isinstance(c, list):
        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and isinstance(x.get("text"), str))
    return " ".join(c.split()) if isinstance(c, str) else ""

for f in files:
    try:
        with open(f, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 4_000_000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        continue
    for line in lines:
        try:
            o = json.loads(line)
        except ValueError:
            continue
        # A message typed while the lane is mid-turn is not a "user" turn until the turn ends. Claude Code logs it at once as
        # a queue-operation "enqueue" (content) and then an attachment "queued_command" (prompt).
        t = o.get("type")
        if t == "user":
            m = o.get("message")
            got = text_of(m.get("content")) if isinstance(m, dict) else ""
        elif t == "queue-operation" and o.get("operation") == "enqueue":
            got = text_of(o.get("content"))
        elif t == "attachment" and isinstance(o.get("attachment"), dict) and o["attachment"].get("type") == "queued_command":
            got = text_of(o["attachment"].get("prompt"))
        else:
            continue
        if want in got:
            sys.exit(0)
sys.exit(1)
PY
      sleep 0.5
    done
    return 1
  }
  # A permission dialog on the lane's screen would take these keystrokes as its answer (a digit picks an option, Enter accepts the default),
  # and a lane that is mid-turn can raise one at any moment. So look before typing and again before every Enter; tmux has no atomic
  # "type if no dialog", so this narrows the race to the gap between one look and the keys that follow it (a security review of c0baa36).
  # tmux prints blank rows too, and $( ) strips the last ones, so take the tail of the variable: a card above many blank rows is still seen.
  dialog_up() { local s; s="$(tmux capture-pane -p -t "$target" 2>/dev/null)"; tail -15 <<<"$s" | command grep -qE "$LANE_DIALOG_RE"; }
  if dialog_up; then echo "sent to $name: NOT SENT (a dialog is on its screen; typing would answer it)"; return 1; fi
  # LANE_SEND_PANE_RE: for a local command (/model) that never reaches the transcript. Delivered means a line matching the regex is on the
  # pane that was not there before the Enter (22 Oct: "Set model to Sonnet 5.5 and saved as your default for new sessions").
  pane_hits() { tmux capture-pane -p -S -300 -t "$target" 2>/dev/null | command grep -ciE -- "$LANE_SEND_PANE_RE" || true; }
  hits_before=0; [ -z "${LANE_SEND_PANE_RE:-}" ] || hits_before="$(pane_hits)"
  tmux send-keys -t "$target" -l -- "$text"
  sleep 0.3
  if dialog_up; then
    tmux send-keys -t "$target" C-u
    echo "sent to $name: NOT SUBMITTED (a dialog came up while the text was typed; no Enter was sent)"; return 1
  fi
  tmux send-keys -t "$target" C-m
  if [ -n "${LANE_SEND_PANE_RE:-}" ]; then
    local i answered=0
    for i in $(seq 1 $(( ${LANE_SEND_CONFIRM_SECS:-15} * 2 ))); do
      [ "$(pane_hits)" -gt "$hits_before" ] && { echo "sent to $name: confirmed on its screen"; return 0; }
      # A busy lane answers /model with "Switch model? ... the full history gets re-read" and does nothing until it is answered (issue 127).
      # Option 1 (Yes) is already selected, so one Enter answers it. Only that one dialog, and only once per call: any other dialog is
      # left to a person.
      # One capture, and the whole dialog must be there: its title, the selected "1. Yes" line and the "Enter to confirm" footer. A line
      # that only says "Switch model?" (a lane printing it, a permission prompt) is never answered (security review of issue 127).
      if [ "$answered" = 0 ] && [ -n "${LANE_SEND_ANSWER_RE:-}" ]; then
        local shot; shot="$(tmux capture-pane -p -t "$target" 2>/dev/null | tail -15)"
        if command grep -qE -- "$LANE_SEND_ANSWER_RE" <<<"$shot" && command grep -qE '^[[:space:]]*❯ 1\. Yes' <<<"$shot" \
           && command grep -qE 'Enter to confirm' <<<"$shot" && ! command grep -qiE 'Do you want to proceed|Allow|permission' <<<"$shot"; then
          answered=1
          tmux send-keys -t "$target" C-m
        fi
      fi
      sleep 0.5
    done
    echo "sent to $name: NOT CONFIRMED (no new line matching \"$LANE_SEND_PANE_RE\" on its screen)"
    return 1
  fi
  how=""
  if took 6; then how="submitted"
  elif dialog_up; then echo "sent to $name: NOT SUBMITTED (a dialog came up after the Enter; no second Enter was sent)"; return 1
  else tmux send-keys -t "$target" C-m; if took 6; then how="submitted after a second Enter"; fi; fi
  pane="$(tmux capture-pane -e -p -t "$target")"
  # The lane's transcript is the deciding check; the screen checks above only choose the wording. A screen that cannot be read (a narrow
  # or odd layout) must not turn a delivered message into a failure.
  rc=0; confirmed "${LANE_SEND_CONFIRM_SECS:-15}" || rc=$?
  if [ "$rc" -eq 0 ] && [ -z "$how" ]; then how="the screen check could not tell"; fi
  if [ "$rc" -ne 0 ] && [ -z "$how" ] && ! pane_input_empty "$pane"; then
    echo "sent to $name: DID NOT TAKE (text still in the input line after two Enters)"; return 1
  fi
  if [ "$rc" -eq 0 ]; then echo "sent to $name: confirmed in its transcript${how:+ ($how)}"; return 0; fi
  if [ "$rc" -eq 2 ] && [ -n "$how" ]; then echo "sent to $name: $how (input empty, spinner showing; no index row, so no transcript to check)"; return 0; fi
  echo "sent to $name: NOT IN ITS TRANSCRIPT (the input line emptied${how:+ and it was $how}, but the lane's transcript does not hold the words)"
  return 1
}
# Recycle count and stop marker (issue 34). recent_recycles <name> is the one count of `recycled` rows for the lane (field 2, exact match) inside
# LANE_THRASH_SECS (1800); 0 when the log is missing. The third one in the window is the last: --recycle then writes the marker
# ~/.claude/state/lanes/.recycle-stop-<name> (a line for a person: the time, then why) and no plain --recycle, --send hold or watcher pass starts
# another until `lane.sh --recycle-at <K> --recycle <name>` (or a restart, or a fresh start) clears it.
recent_recycles() {
  local rlog="$HOME/.claude/state/lanes/recycle.log"
  [ -f "$rlog" ] || { echo 0; return 0; }
  command grep -a $'\trecycled\t' "$rlog" | awk -F'\t' -v n="$1" -v now="$(date +%s)" -v w="${LANE_THRASH_SECS:-1800}" '$2 == n { cmd = "date -d \"" $1 "\" +%s"; cmd | getline t; close(cmd); if (now - t <= w) c++ } END { print c + 0 }'
}
recycle_stop_file() { printf '%s\n' "$HOME/.claude/state/lanes/.recycle-stop-$1"; }
clear_recycle_stop() { rm -f "$HOME/.claude/state/lanes/.recycle-stop-$1"; }
# send_held <name> <text...>: a lane past its recycle line, or with a recycle already under way, is not typed into. Text typed mid-turn queues
# in Claude Code, and queued input is what --recycle must not carry into the fresh session (26 Oct: a hub message typed into scout-run-2 at
# 163K, past its 128K line, queued and blocked the watcher's recycle, which failed safe). So the words go to hub-pending.md in the lane's
# hand-off folder, the recycle starts (unless one is under way or the lane is recycling too often), and the re-prime message sends the fresh
# session to read the file. Returns 0 when it held the text (and says what it did), 1 when the lane should be typed into as usual.
send_held() {
  local name="$1"; shift
  local text="$*" row d n dir m b p rep id st eff conn rk ent pm ad hand pend lockd ctxk line locked=0 past=0 rlog cnt
  row="$(index_row "$name")"; [ -n "$row" ] || return 1
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  is_headless_billing "${b:-}" && return 1
  case "${b:-subscription}" in codex|copilot|agy|opencode|local) return 1 ;; esac
  [ -n "${rep:-}" ] || return 1
  ! reads_outlog "${b:-}" "$rep" || return 1
  tmux has-session -t "$SESSION" 2>/dev/null && window_exists "$name" || return 1
  lockd="$HOME/.claude/state/lanes/.recycle-$name.lock"
  if [ -d "$lockd" ] && [ -z "$(find "$lockd" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then locked=1; fi
  ctxk="?"
  if [ -n "${id:-}" ] && [ "$id" != - ]; then
    id="$(follow_session "$name" "$dir" "$id" "${st:-0}")"
    ctxk="$(ctx_k "$dir" "$id")"; ctxk="${ctxk%K}"
  fi
  line="$(lane_recycle_k "${rk:-}" "${p:-}" "$dir" "${conn:--}")"
  [[ "$ctxk" =~ ^[0-9]+$ ]] && [ "$ctxk" -ge "$line" ] && past=1
  [ "$past" = 1 ] || [ "$locked" = 1 ] || return 1
  hand="$(dirname "$rep")"; pend="$hand/hub-pending.md"
  mkdir -p "$hand"
  printf '## %s (typed with lane.sh --send while you were past your recycle line)\n%s\n\n' "$(date '+%-I:%M %p')" "$text" >>"$pend"
  rlog="$HOME/.claude/state/lanes/recycle.log"
  cnt="$(recent_recycles "$name")"
  if [ "$locked" = 1 ]; then
    echo "held for $name: a recycle is already under way, so I did not type into its box. Your text is in $pend and the re-prime message sends it there to read it."
  elif [ -f "$(recycle_stop_file "$name")" ]; then
    echo "held for $name: it is at ${ctxk}K, past its ${line}K line, but recycling this lane is stopped ($(cat "$(recycle_stop_file "$name")")) so I did not start one. Your text is in $pend. To start it again: lane.sh --recycle-at <K> --recycle $name"
  elif [ "$cnt" -ge "${LANE_THRASH_COUNT:-3}" ]; then
    echo "held for $name: it is at ${ctxk}K, past its ${line}K line, but it was recycled $cnt times in the last $(( ${LANE_THRASH_SECS:-1800} / 60 )) minutes so I did not start another. Your text is in $pend; it is read at the next recycle (lane.sh --recycle $name), or tell the lane to read it."
  else
    date +%s >"$HOME/.claude/state/lanes/.recycle-$name.tried"
    setsid nohup timeout 1500 "$(readlink -f "${BASH_SOURCE[0]}")" --recycle "$name" >>"$HOME/.claude/state/lanes/recycle.out" 2>&1 </dev/null &
    echo "held for $name: it is at ${ctxk}K, past its ${line}K line, so I did not type into its box (queued text would block its recycle). Your text is in $pend; I started its recycle, and its re-prime message tells it to read that file."
  fi
  return 0
}
# send_mode <name> <text...>: lane.sh --send. The hub's own clock slips (issue 13), so the clock is read here, never typed:
#  - a message whose "<machine> hub, <time> Eastern" sign-off ends it with the wrong time is refused (one line naming the clock's
#    time, nothing typed), by draft-time-guard.py's send-check, the same parser as the Gmail hook; deadlines, windows and quoted times pass;
#  - every message that goes through, except one that starts with a slash (a slash command), gets " (hub, Thu 17 Dec 1:05 PM Eastern)"
#    added, read from the clock now. A clock that cannot be read sends the message as it is (a false refusal costs more than a missed stamp).
send_mode() {
  [ $# -ge 2 ] || { echo "usage: lane.sh --send <name> <text>" >&2; return 1; }
  local name="$1"; shift
  local text="$*" guard="$SCRIPT_DIR/../hooks/draft-time-guard.py" reason stamp rc
  rc=0
  reason="$(printf '%s' "$text" | python3 -I "$guard" send-check 2>&1 >/dev/null)" || rc=$?  # "|| rc=$?": lane.sh runs under set -e
  # Only the guard's own refusal (exit 2 with its "refusing:" line) stops a send; a missing or older hook or a crash lets the message through.
  if [ "$rc" -eq 2 ] && [[ "$reason" == "refusing: "* ]]; then
    echo "$reason" >&2
    return 1
  fi
  # A slash command ("/model sonnet", "/compact") gets no stamp: the words after it would become its argument.
  if [[ "$text" != /* ]]; then
    stamp="$(python3 -I "$guard" stamp 2>/dev/null </dev/null)" || stamp=""
    [ -z "$stamp" ] || text="$text (hub, $stamp Eastern)"
  fi
  send_held "$name" "$text" && return 0
  send_to "$name" "$text"; return $?
}
if [ "$mode" = send ]; then
  send_mode "$@"; exit $?
fi

# switch_model <name> <model>: type /model into a running lane, put back the user default, and move the lane's index row to the new model.
# Claude Code's /model also saves the choice as the USER default model, which moved the hub's own default to sonnet on 21 Oct, so read the
# default first and put it back after (user_model.py prints only the model key). Returns 0 only when the pane showed the switch. Used by
# --model and by --recycle (which puts a lane back on its policy model).
switch_model() {  # <name> <model>
  local name="$1" newm="$2" um before now changed=0 calm=0 fam rc=0 _
  um="$(cd "$(dirname "$0")" && pwd -P)/user_model.py"
  python3 -I "$um" check >/dev/null 2>&1 \
    || { echo "cannot switch $name: the user default model cannot be read back and restored safely, and /model would change it" >&2; return 1; }
  before="$(python3 -I "$um" get)"
  # /model is a local command: it never lands in the transcript, so the switch is confirmed by the pane's "Set model to" line.
  fam="$(command grep -oiE 'opus|sonnet|haiku|fable' <<<"$newm" | head -1 || true)"  # the pane names the family ("Sonnet 5.5"), not the id
  # A busy lane first asks "Switch model?" (issue 127); send_to answers it with Enter and goes on waiting for the "Set model to" line, so the
  # restore loop below runs after the default has been saved, not before.
  LANE_SEND_PANE_RE="Set model to .*${fam}" LANE_SEND_ANSWER_RE='Switch model\?' send_to "$name" "/model $newm" || rc=$?
  for _ in $(seq 1 "${LANE_MODEL_POLLS:-12}"); do  # /model saves the default a moment after it runs: restore until it has settled
    now="$(python3 -I "$um" get)"
    if [ "$now" != "$before" ]; then
      changed=1; calm=0
      if [ "$before" = - ]; then python3 -I "$um" unset; else python3 -I "$um" set "$before"; fi
    else
      calm=$((calm + 1))
      [ "$changed" = 1 ] && [ "$calm" -ge 2 ] && break
    fi
    sleep 0.5
  done
  [ "$rc" -eq 0 ] || return "$rc"
  index_set "$name" 4 "$newm"
  echo "model: $name now on $newm; the user default model is still ${before}"
  return 0
}

# --model <name> <model>: switch a running lane's model (see switch_model).
if [ "$mode" = model ]; then
  [ $# -eq 2 ] || { echo "usage: lane.sh [--dry-run] --model <name> <model>" >&2; exit 1; }
  name="$1"; newm="$2"
  is_claude_model "$newm" || { echo "--model needs a Claude model name (opus, sonnet, haiku, fable or claude-...), got: $newm" >&2; exit 1; }
  row="$(index_row "$name")"
  [ -n "$row" ] || { echo "no lane named $name in $INDEX" >&2; exit 1; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  [ "$b" != cc-local ] || { echo "$name is a cc-local lane: it runs a local Ollama model and no Claude name exists there. Start a new lane on another engine to change it" >&2; exit 1; }
  site_tier_ok "$newm" "${p:-}" || exit 1
  mail_tier_ok "$newm" "$name" "${p:-}" || exit 1
  high_tier_ok "$newm" "$name" "${p:-}" "${ent:-}" || exit 1
  if [ "$dry" = 1 ]; then
    um="$(cd "$(dirname "$0")" && pwd -P)/user_model.py"
    python3 -I "$um" check >/dev/null 2>&1 \
      || { echo "cannot switch $name: the user default model cannot be read back and restored safely, and /model would change it" >&2; exit 1; }
    echo "would type '/model $newm' into $name, then restore the user default model ($(python3 -I "$um" get))"
    exit 0
  fi
  rc=0; switch_model "$name" "$newm" || rc=$?
  [ "$rc" -eq 0 ] || exit "$rc"
  if is_high_model "$newm" && [ -n "$allow_high_reason" ] && { [ -z "${ent:-}" ] || [ "${ent:-}" = - ]; }; then
    index_set "$name" 13 "$(one_line "$allow_high_reason")"
  fi
  exit 0
fi

# --next-engine <name> [--at-reset] (token study item 5): a lane whose engine ran out of usage goes on, in the same checkout, on the next engine in
# the dispatcher's order (agy, codex, copilot, opencode, claude Sonnet). lane_next_engine.py picks the engine and writes prompt-<engine>.md
# (the old prompt plus what handoff.md says is done); this mode then starts the lane again with --restart on that engine. With --at-reset the very
# next engine is taken even when it is blocked, and a block that has not ended yet is not started: the command prints the seconds left and
# exits 4, so the dispatcher runs it again at the reset. --dry-run prints the start command and starts nothing.
if [ "$mode" = nextengine ]; then
  # option parsing stops at the lane name, so --at-reset after it is read here
  if [ $# -eq 2 ] && [ "$2" = --at-reset ]; then at_reset=1; set -- "$1"; fi
  [ $# -eq 1 ] || { echo "usage: lane.sh [--dry-run] --next-engine <name> [--at-reset]" >&2; exit 1; }
  ne="$SCRIPT_DIR/lane_next_engine.py"
  [ -r "$ne" ] || { echo "lane_next_engine.py is not installed beside lane.sh" >&2; exit 1; }
  ne_args=("$1"); [ "${at_reset:-0}" = 1 ] && ne_args+=(--at-reset); [ "$dry" = 1 ] && ne_args+=(--dry-run)
  ne_out="$(python3 -I "$ne" "${ne_args[@]}")" || exit $?
  ne_get() { printf '%s\n' "$ne_out" | sed -n "s/^$1=//p" | head -1; }
  ne_engine="$(ne_get engine)"; ne_model="$(ne_get model)"; ne_dir="$(ne_get dir)"; ne_prompt="$(ne_get prompt)"; ne_wait="$(ne_get wait)"
  case "$ne_wait" in ''|*[!0-9]*) ne_wait=0 ;; esac
  if [ "$ne_wait" -gt 0 ]; then echo "$ne_engine is blocked for $ne_wait more seconds; run lane.sh --next-engine $1 --at-reset again then" >&2; exit 4; fi
  ne_cmd=(bash "$SCRIPT_DIR/lane.sh" --restart --engine "$ne_engine")
  [ "$dry" = 1 ] && { echo "would run: ${ne_cmd[*]} $1 $ne_dir $ne_model $ne_prompt"; exit 0; }
  exec "${ne_cmd[@]}" "$1" "$ne_dir" "$ne_model" "$ne_prompt"
fi

# --tier <name>: "<model> TAB <reason>" for the lane's last index row; the reason is the one written to the row (column 13), "site-model" for a
# site-model prompt on opus or fable, else "-". lane_watch.sh names any live lane on opus or fable whose reason is "-".
if [ "$mode" = tier ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --tier <name>" >&2; exit 1; }
  row="$(index_row "$1")"
  [ -n "$row" ] || { printf '?\t-\n'; exit 0; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  reason="${ent:--}"
  if [ "$reason" = - ] && is_high_model "${m:-}" && site_prompt "${p:-}"; then reason=site-model; fi
  printf '%s\t%s\n' "${m:-?}" "$reason"
  exit 0
fi

# --recycle-point <name>: the lane's own recycle line in K tokens, as a bare number (lane_watch.sh reads it for each lane it watches).
if [ "$mode" = point ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --recycle-point <name>" >&2; exit 1; }
  row="$(index_row "$1")"
  if [ -z "$row" ]; then default_recycle_k code; exit 0; fi
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  lane_recycle_k "${rk:-}" "${p:-}" "${dir:-}" "${conn:--}"
  exit 0
fi

# --pane <name>: claude, headless or "dead <cmd>" (lane_watch.sh wakes the hub on dead: the lane's claude process is gone and its pane is a shell).
if [ "$mode" = pane ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --pane <name>" >&2; exit 1; }
  row="$(index_row "$1")"
  [ -n "$row" ] || { echo "?"; exit 0; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  if is_headless_billing "${b:-}" || reads_outlog "${b:-}" "${rep:-}"; then echo headless; exit 0; fi
  if pane_is_claude "$1"; then echo claude; else echo "dead $(pane_cmd "$1" | sed 's/^$/nothing/')"; fi
  exit 0
fi

# --unsent <name>: the normal-colour text still on the lane's input line, empty when there is none (a dim suggestion is not text; issue 75 step 3).
# lane_watch.sh's unsent_check reads it for an idle lane, because the plain pane it already holds cannot tell typed text from a grey suggestion.
if [ "$mode" = unsent ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --unsent <name>" >&2; exit 1; }
  pane_input_text typed "$(tmux capture-pane -e -p -t "$SESSION:$1" 2>/dev/null || true)" | cut_chars 200
  exit 0
fi

# --ctx <name>: the lane's context in K tokens as a bare number, n/a for an engine lane (no reading by design), or ? when it cannot be read (lane_watch.sh uses it against the recycle line).
# --turn <name>: monitor, real or ? for the lane's last finished turn (lane_watch.sh skips waking the hub for a Monitor tick, or a finished own job answered by going back to waiting, that asked nothing).
# --start-load <name>: "<K> <session id>" for the lane's live session: what it held at its first message (issue 128; lane_watch.sh names a lane over its
# LANE_WATCH_START_K once per session), n/a for an engine lane, ? when it cannot be read.
# --start-parts <name>: one line on what that first message was made of and whether the lane's own files are the cause (issue 226); empty when unknown.
if [ "$mode" = ctx ] || [ "$mode" = turn ] || [ "$mode" = startload ] || [ "$mode" = startparts ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --$(printf '%s' "$mode" | sed 's/startload/start-load/; s/startparts/start-parts/') <name>" >&2; exit 1; }
  unknown() { [ "$mode" = startparts ] || echo "?"; }
  row="$(index_row "$1")"
  [ -n "$row" ] || { unknown; exit 0; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  case "${b:-subscription}" in codex|copilot|agy|opencode|local)   # no context reading exists for these by design (--turn stays ?)
    if [ "$mode" = ctx ] || [ "$mode" = startload ]; then echo "n/a"; elif [ "$mode" = turn ]; then echo "?"; fi; exit 0 ;;
  esac
  # A lane just started has no session id in its row yet (--status fills it in): look for its transcript without rewriting the index.
  if { [ -z "${id:-}" ] || [ "$id" = - ]; } && [ "${st:--}" != - ]; then
    id="$(proven_session "$1" "$st")"
  fi
  { [ -n "${id:-}" ] && [ "$id" != - ]; } || { unknown; exit 0; }
  id="$(follow_session "$1" "$dir" "$id" "${st:-0}")"
  if [ "$mode" = startparts ]; then
    f="$(transcript_of "$dir" "$id")"
    [ -n "$f" ] && [ -r "$f" ] && python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_start_parts.py" "$f" "$(dirname "$rep")" 2>/dev/null
    exit 0
  fi
  if [ "$mode" = turn ]; then
    f="$(transcript_of "$dir" "$id")"
    python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lane_turn_kind.py" "$f" 2>/dev/null || echo "?"
    exit 0
  fi
  if [ "$mode" = startload ]; then
    v="$(start_k "$dir" "$id")"
    case "$v" in *K) echo "${v%K} $id" ;; *) echo "?" ;; esac
    exit 0
  fi
  v="$(ctx_k "$dir" "$id")"; echo "${v%K}"
  exit 0
fi

# --recycle <name>: hand a lane a fresh context in its own window instead of letting it auto-compact (his rule, 20 Oct: "they should never
# have to compact on their own, that's token waste"). The lane writes handoff.md in its hand-off folder; only once that file has changed
# and the lane is idle does it get /clear, then a message to read prompt.md, then handoff.md, then carry on. The new session id goes
# into index.tsv as a new row, so --status, --ctx and --resume follow the new transcript. A lane that never writes handoff.md is NOT cleared.
# The request is typed at once, mid-turn if need be: Claude Code queues it and the lane sees it after the tool call in flight. Waiting for
# the turn to end first failed (21 Oct, this lane: one 15-minute turn from 120K to the 168K backstop, "did not finish its turn in 300s",
# then an auto compaction). Only a dialog on screen holds the request back, since typing would answer the dialog.
# The line the new row carries (unless --recycle-at names one): at least the lane's measured start load (start_k) plus LANE_WORKING_ROOM_K
# (50). A recycle within LANE_RECYCLE_THRASH_SECS (1200) of the lane's previous start or recycle means its working set is bigger than its
# line: the line goes up at least 20K. Both stop at raise_ceiling_k, and a recycle never lowers a line.
#   LANE_RECYCLE_IDLE_SECS (300)  how long a dialog may hold the request back
#   LANE_RECYCLE_WAIT_SECS (600)  how long to wait for handoff.md after asking
#   LANE_HANDOFF_MAX_BYTES (4096)  the request states this limit; a handoff.md over it is taken as it is (the re-prime says to read all of it)
#                                 and leaves one HANDOFF-OVER row in recycle.log. 0 = no limit
#   LANE_HANDOFF_RETRY_CHECK (1)  a handoff.md line that tells the next session to retry a refused action another way is marked "do not follow"
#                                 at the top of the file and in the re-prime (issue 326), with one HANDOFF-RETRY row. 0 = no check
#   LANE_RECYCLE_HELPER_QUIET_SECS (1200)  a subagent with no end logged and nothing written for this long is not counted as running
# Nothing is waited for but the hand-off and the lane's own turn, and the lane is asked once (23 Dec 2026, 472 recycles: waiting for helpers
# cost up to 10 minutes, and three recycles in four asked a second time for a shorter hand-off). Helpers outlive /clear and report to the
# fresh session, which the re-prime tells about them.
if [ "$mode" = recycle ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh [--dry-run] --recycle <name>" >&2; exit 1; }
  name="$1"
  if [ "$recycle_at_set" != 1 ] && [ -f "$(recycle_stop_file "$name")" ]; then
    echo "recycle $name is stopped ($(cat "$(recycle_stop_file "$name")")). To start it again: lane.sh --recycle-at <K> --recycle $name" >&2; exit 1
  fi
  row="$(index_row "$name")"
  [ -n "$row" ] || { echo "no lane named $name in $INDEX" >&2; exit 1; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  # Judged by the newest index row's engine only: a folder can hold an out.log from an earlier headless run (26 Oct) while the lane now
  # in it, the one on this row, is an interactive window.
  if is_headless_billing "${b:-}"; then
    echo "$name is a headless lane; there is no window to recycle" >&2; exit 1
  fi
  [ -n "${rep:-}" ] || { echo "$name has no hand-off folder recorded in $INDEX" >&2; exit 1; }
  id="$(follow_session "$name" "$dir" "${id:-}" "${st:-0}")"
  hand="$(dirname "$rep")"; handoff="$hand/handoff.md"
  ctxk="$([ -n "${id:-}" ] && [ "$id" != - ] && ctx_k "$dir" "$id" || echo '?')"
  # --recycle-at <K> before --recycle sets the line the new row carries (the hub hand-edited a row to 160 on 7 Nov); a lane
  # without connectors stays at 150 or under (they start light), as at start.
  if [ "$recycle_at_set" = 1 ]; then
    if [ "${conn:--}" != on ] && [ "$recycle_at_opt" -gt 150 ]; then echo "--recycle-at above 150K is only for lanes with the connectors on ($name has them off), got: $recycle_at_opt" >&2; exit 1; fi
    rk="$recycle_at_opt"
  fi
  rk_now="$(lane_recycle_k "${rk:-}" "${p:-}" "$dir" "${conn:--}")"
  rk_next="$rk_now"; startk='?'; startk_old=""; instr_old=0; instr_now=0
  if [ "$recycle_at_set" != 1 ]; then
    # The line the new row carries is never lower than what the lane holds at its first message plus the working room (issue 34): a lane
    # that starts at 100K with a 127K line is back at it in minutes however often it is cleared. The session being cleared is the measure;
    # the fresh one loads the same rules and tool lists. A line already above that stays.
    startk="$([ -n "${id:-}" ] && [ "$id" != - ] && start_k "$dir" "$id" || echo '?')"; startk="${startk%K}"
    # The cleared session's start is the measure, but the fresh one loads the instruction files as they are NOW. A session started on an old
    # checkout (a 63 KB CLAUDE.md) overstates a fresh one by the difference, about 2.6 bytes a token (measured 14 Dec: 55 KB for 21.6K tokens).
    startk_old="$startk"; instr_old=0; instr_now=0
    if [[ "$startk" =~ ^[0-9]+$ ]] && [ -n "${id:-}" ] && [ "$id" != - ]; then
      read -r instr_old instr_now < <(instr_bytes "$dir" "$id") || true
      if [[ "${instr_old:-}" =~ ^[0-9]+$ ]] && [[ "${instr_now:-}" =~ ^[0-9]+$ ]] && [ "$instr_old" -gt "$instr_now" ]; then
        startk=$(( startk - (instr_old - instr_now) * 10 / 26 / 1000 )); [ "$startk" -ge 1 ] || startk=1
      else
        startk_old=""
      fi
    fi
    # One instruction file more for each other working copy the prompt names (issue 83, item 4).
    copies_k=$(( $(named_copies "${p:-}" "$dir") * LANE_INSTRUCTION_K ))
    if [[ "$startk" =~ ^[0-9]+$ ]] && [ $(( startk + LANE_WORKING_ROOM_K + copies_k )) -gt "$rk_next" ]; then rk_next=$(( startk + LANE_WORKING_ROOM_K + copies_k )); fi
    if [[ "${st:-}" =~ ^[0-9]+$ ]] && [ $(( $(date +%s) - st )) -lt "${LANE_RECYCLE_THRASH_SECS:-1200}" ] && [ "$rk_next" -lt $(( rk_now + 20 )) ]; then
      rk_next=$(( rk_now + 20 ))
    fi
    # Both raises stop at raise_ceiling_k: under the point where this lane's own process compacts, and no higher than a line set by hand.
    # The old ceiling was 128K for every lane, one K above a connector lane's default line, so the raise did nothing where it was needed.
    rk_ceiling="$(raise_ceiling_k "$name" "${conn:--}")"
    [ "$rk_next" -le "$rk_ceiling" ] || rk_next=$(( rk_ceiling > rk_now ? rk_ceiling : rk_now ))
  fi
  # --tier-reset (issue 306): the one call a high-tier lane was switched on for is delivered, so the reason in its row is closed and the
  # lane comes back on the policy model (sonnet) in this same recycle, right after /clear while it is idle, so no second /model is needed.
  tier_closed=""
  # A reason is closed whatever model the row says now (a lane already switched to sonnet with the reason left in its row, or a recycle that failed
  # after the switch, still holds one); a site-model lane keeps its reason and its model, so nothing is closed or logged for it.
  if [ "$tier_reset" = 1 ] && [ -n "${ent:-}" ] && [ "${ent:-}" != - ] && ! site_prompt "${p:-}"; then tier_closed="$ent"; tier_closed_model="${m:-?}"; ent=-; fi
  target_model="$(policy_model "${m:-}" "$name" "${p:-}" "${ent:--}")"
  rid="$(date +%s)"   # marks this recycle's request and re-prime, so a leftover copy of the request in a fresh session is recognisable
  h_max="${LANE_HANDOFF_MAX_BYTES:-4096}"; [[ "$h_max" =~ ^[0-9]+$ ]] || h_max=4096
  if [ "$h_max" -gt 0 ]; then h_limit="under $h_max bytes"; else h_limit="under 120 lines"; fi
  # A reading that is "?" is never shown as a size: the lane is told the reading is unavailable and that the recycle was started by hand.
  if [ "$ctxk" = "?" ]; then ctx_phrase="your context reading is unavailable and I started this recycle by hand (it may not be past your recycle line of ${rk_now}K), but Claude Code compacts on its own at a high size"
  else ctx_phrase="your context is at $ctxk, past your recycle line (${rk_now}K), and Claude Code compacts on its own not far above it"; fi
  msg_handoff="Hub: $ctx_phrase. Finish only the step in hand (the tool call you are in), start no new step, and make your very next action writing $handoff, so that a fresh session can carry on from $p and that file alone, never from this conversation, an older hand-off or a log: (1) what is done; (2) what is in flight: each file, branch, worktree, pull request and background job with its path and state; (3) the next concrete step: the exact command, or the file and line to start at; (4) what to re-arm (timers, background jobs, watchers); (5) every fact the next step needs, copied in rather than pointed at. Keep it $h_limit: it is read in full and costs the new session context, so move detail to status.md. I keep your previous handoff.md as handoff-prevN.md, so do not copy it yourself and do not send the next session to read it. Then stop, even mid-task, and say \"ready to recycle\". Once it is written I clear your context and send you back to prompt.md and handoff.md. (recycle $rid)"
  # 25 Nov, issue 39: a lane keeps the rules it started with (they sit in its system prompt, which /clear does not reload), so a rule part
  # the hub edited since then never reached it: the mail lane that "broke" a rule at 2:20 PM was obeying its 1:39 PM copy across 6 recycles.
  # The re-prime now names every part this lane loaded whose file is newer than the lane's rules file, and the file is stamped afterwards.
  rules_changed="$(changed_rule_files "$hand")"; rules_seen_at="$(date +%s)"; rules_note=""
  [ -z "$rules_changed" ] || rules_note="The hub changed rule file(s) after you started: ${rules_changed//$'\n'/, }. Your system prompt still holds the old text, so read each once now, before the hand-off, and follow it over the old text. "
  build_reprime() {  # the re-prime message; words the hub held back for a lane past its line (hub-pending.md) are named in it
    local pend="$hand/hub-pending.md" reads="Read $p, then $handoff, and nothing else"
    [ -s "$pend" ] && reads="Read $p, then $handoff, then $pend (words the hub typed for you while you were past your line, held back so they could not queue into the recycle: act on them, then delete that file), and nothing else"
    printf '%s' "Hub: your context was cleared (recycle $rid, not a restart). $reads before carrying on from the next step it names and re-arming what it lists; it is meant to be self-contained, so read a handoff-prev file or an old log only when handoff.md names the exact thing you need. ${rules_note}Your hand-off folder is unchanged: $hand. report.md line 1 changes only when the hub must act; routine status goes to status.md there. A hub request to write handoff.md marked (recycle $rid) that reaches you now is the one you already answered before the clear: ignore it. A request with a different number is a new one. ${hand_note:-}The finished rounds of report.md and status.md were moved to report-archive.md and status-archive.md in that folder at this recycle: do not read an archive unless handoff.md names the entry you need. Keep your own notes short, and send a long tool output (a test run, a log, a diff) to a file and read back only the lines you need, so the conversation does not fill up again.${agents_note:-}${jobs_note:-}${late_note:-} $LANE_STANDING_RULE"
  }
  msg_reprime="$(build_reprime)"
  if [ "$dry" = 1 ]; then
    echo "recycle $name ($dir, context $ctxk):"
    echo "  1. wait only for any dialog on its screen to clear (up to ${LANE_RECYCLE_IDLE_SECS:-300}s); a lane mid-turn is not waited for"
    echo "  1b. keep the current handoff.md as handoff-prev<N>.md and delete all but the newest ${LANE_HANDOFF_PREV_KEEP:-5} handoff-prev files"
    echo "  2. send: $msg_handoff"
    echo "  3. wait for $handoff to change and the lane to go idle (up to ${LANE_RECYCLE_WAIT_SECS:-600}s); without it the lane is not cleared"
    echo "  3-size. the request states the limit (LANE_HANDOFF_MAX_BYTES, ${LANE_HANDOFF_MAX_BYTES:-4096} bytes, 0 = none); a longer $handoff is taken as it is, with a HANDOFF-OVER row and a note in the re-prime"
    echo "  3-retry. a line in $handoff that tells the next session to retry a refused action another way (handoff_retry_check.py, LANE_HANDOFF_RETRY_CHECK=0 = off) is marked \"do not follow\" at the top of the file and in the re-prime, with a HANDOFF-RETRY row"
    echo "  3a. helpers the lane started (subagents, background jobs) are not waited for: they outlive /clear and report to the fresh session, which the re-prime tells (rows AGENTS-RUNNING, JOBS-RUNNING)"
    echo "  3b. make sure no input is queued in the lane (a queued message would reach the fresh session): wait up to ${LANE_RECYCLE_QUEUE_SECS:-120}s for it to run, then pop it with Escape; without that the lane is not cleared"
    echo "  3c. look once more just before /clear: a turn that started after the hand-off is waited for (up to ${LANE_RECYCLE_QUEUE_SECS:-120}s) and the queue drained again; if the lane is still busy the lane is not cleared"
    echo "  3d. move the finished rounds of $hand/report.md and $hand/status.md (each over 4096 bytes, line 1 and the open round stay) to report-archive.md and status-archive.md beside them (lane_archive_rounds.py, issue 128)"
    echo "  4. send: /clear"
    echo "  4a. wait up to 20s for the fresh session's id to be recorded (SessionStart hook) before the re-prime is typed"
    [ -z "$tier_closed" ] || echo "  4a2. --tier-reset: close the high-tier reason in the lane's row (\"$tier_closed\") and log it to $LANE_TIER_LOG"
    echo "  4b. set the model to the policy model ($target_model) if it is not already on it (${m:-?} now; opus and fable stay only for a site-model prompt or a logged --allow-high-tier reason, and a mail lane is always sonnet)"
    echo "  5. send: $msg_reprime (plus, when $hand/hub-pending.md exists by then, the sentence that sends the lane to read it: words lane.sh --send held back while the lane was past its line)"
    echo "  5b. the recycle counts as done only when the re-prime is in the new session; a re-prime found only in the old one writes a REPRIME-OLD-SESSION row, is typed once more, and fails the recycle if it misses again"
    [ -z "$(standing_words "$p")" ] || echo "  5c. send, as its own typed message after the re-prime: Standing word ... quoted from $p (issue 165): $(standing_words "$p")"
    echo "  6. append an index row to $INDEX with the lane's new session id, model ${target_model} and recycle line ${rk_next}K"
    exit 0
  fi
  command -v tmux >/dev/null && tmux has-session -t "$SESSION" 2>/dev/null && window_exists "$name" \
    || { echo "no window named $name in $SESSION" >&2; exit 1; }
  # Liveness gate: a pane at a bare shell has no Claude to hand off or clear; typing would land in bash (28 Oct 2026).
  if ! pane_is_claude "$name"; then
    pcmd="$(pane_cmd "$name" | sed 's/^$/nothing/')"
    mkdir -p "$HOME/.claude/state/lanes"
    printf '%s\t%s\tFAILED\t%s\n' "$(date -Is)" "$name" "claude not running (pane shows $pcmd)" >>"$HOME/.claude/state/lanes/recycle.log"
    echo "not sent: $name is not running claude (pane shows $pcmd)" >&2
    exit 1
  fi
  lockd="$HOME/.claude/state/lanes/.recycle-$name.lock"
  mkdir -p "$(dirname "$lockd")"
  if [ -d "$lockd" ] && [ -n "$(find "$lockd" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then rmdir "$lockd" 2>/dev/null || true; fi
  mkdir "$lockd" 2>/dev/null || { echo "$name is already being recycled ($lockd)" >&2; exit 1; }
  rlog="$HOME/.claude/state/lanes/recycle.log"
  # Every end writes a row (23 Dec, value-stop: only "Terminated" in recycle.out, no row, and the lane sat 21 minutes): rfail for a refusal,
  # the signal traps for a kill, and recycle_end for a command that fails under set -e. The watcher reports every FAILED row. SIGKILL cannot
  # be caught: the watcher names the lock that leaves behind as slow. "/clear" is never left sitting in the input line (typed=1).
  ended=0; typed=0; step="before /clear; the lane was NOT cleared"
  recycle_end() {
    local rc=$?
    [ "$typed" != 1 ] || tmux send-keys -t "$SESSION:$name" C-u 2>/dev/null || true
    [ "$ended" = 1 ] || printf '%s\t%s\tFAILED\t%s\n' "$(date -Is)" "$name" "the recycle ended on its own (status $rc) $step" >>"$rlog" || true
    rmdir "$lockd" 2>/dev/null || true
  }
  trap recycle_end EXIT
  [ "$recycle_at_set" != 1 ] || clear_recycle_stop "$name"   # --recycle-at <K> --recycle is how the stop is lifted
  rfail() { ended=1; printf '%s\t%s\tFAILED\t%s\n' "$(date -Is)" "$name" "$*" >>"$rlog"; echo "recycle $name FAILED: $*" >&2; exit 1; }
  for sig in TERM INT HUP; do trap "rfail \"stopped by SIG$sig \$step\"" "$sig"; done
  lane_idle() {  # no spinner and no dialog in the lane's pane
    local pane; pane="$(tmux capture-pane -p -t "$SESSION:$name" 2>/dev/null)" || return 1
    pane_spinner "$pane" && return 1
    printf '%s\n' "$pane" | tail -15 | command grep -qE "$LANE_DIALOG_RE" && return 1
    return 0
  }
  wait_no_dialog() {  # <secs>: no dialog on screen (looked at least once); a working lane is fine, the request queues into its turn
    local end=$(( $(date +%s) + $1 )) pane
    while :; do
      pane="$(tmux capture-pane -p -t "$SESSION:$name" 2>/dev/null)" || return 1
      printf '%s\n' "$pane" | tail -15 | command grep -qE "$LANE_DIALOG_RE" || return 0
      [ "$(date +%s)" -lt "$end" ] || return 1
      sleep 2
    done
  }
  wait_idle() {  # <secs>: idle on two looks a moment apart
    local end=$(( $(date +%s) + $1 ))
    while [ "$(date +%s)" -lt "$end" ]; do
      if lane_idle; then sleep 2; lane_idle && return 0; fi
      sleep 2
    done
    return 1
  }
  stamp() { stat -c '%Y.%s' "$handoff" 2>/dev/null || echo none; }
  # Keep the hand-off the lane is about to overwrite as handoff-prev<N>.md (handoff-prev.md counts as 1) and keep only the newest few: the
  # pokeys-site lane left 21 of them (25 Oct) and its fresh sessions read them, which is what filled a 128K line again within minutes.
  rotate_handoff_prev() {
    local f n max=0 keep="${LANE_HANDOFF_PREV_KEEP:-5}"
    if [ -s "$handoff" ]; then
      # N is the highest number in use plus one (29 Oct 2026: max started at 1 and was reset to 0 when only handoff-prev1.md existed, so
      # handoff-prev1.md was overwritten on every recycle).
      for f in "$hand"/handoff-prev*.md; do
        [ -e "$f" ] || continue
        n="${f##*/handoff-prev}"; n="${n%.md}"; [ -n "$n" ] || n=1
        if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -gt "$max" ]; then max="$n"; fi
      done
      cp -p "$handoff" "$hand/handoff-prev$((max + 1)).md" || return 1
    fi
    { ls -t "$hand"/handoff-prev*.md 2>/dev/null || true; } | tail -n +"$((keep + 1))" | while IFS= read -r f; do rm -f -- "$f"; done
    return 0
  }
  # Input queued in the lane (typed while it was mid-turn: our own request, a task notification, anything) would run, or sit in the input
  # line, after /clear and reach the FRESH session (25 Oct, pokeys-site: a re-primed lane at 95K, under its 128K line, wrote handoff.md and
  # stopped; nothing recycled it and it sat idle seven hours). Claude Code logs each queued input in the transcript: enqueue, then remove or
  # dequeue when it runs and popAll when Escape puts it back in the input line. queue_pending counts what is still queued.
  queue_pending() {
    [ -n "${id:-}" ] && [ "$id" != - ] || { echo 0; return; }
    python3 -I - "$(transcript_of "$dir" "$id")" <<'PY'
import json, sys
q = []
try:
    with open(sys.argv[1], "rb") as fh:
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - 4_000_000))
        lines = fh.read().decode("utf-8", "replace").splitlines()
except OSError:
    print(0); sys.exit(0)
for line in lines:
    if '"queue-operation"' not in line[:80]:
        continue
    try:
        o = json.loads(line)
    except ValueError:
        continue
    op, c = o.get("operation"), o.get("content")
    if op == "enqueue":
        q.append(c)
    elif op == "remove":
        # A subagent hand-back is enqueued with content None (its text is in a later queued_command attachment) but removed with its text
        # (26 Oct, scout-run-2: the remove never matched, one item counted forever, every recycle failed). No match: drop a None entry.
        if c in q: q.remove(c)
        elif None in q: q.remove(None)
    elif op == "dequeue":
        if q: q.pop(0)
    elif op == "popAll":
        q = []
print(len(q))
PY
  }
  # Wait for queued input to run (a lane that is idle runs it at once), and if it is still there after LANE_RECYCLE_QUEUE_SECS press Escape
  # once, which puts it back in the input line (logged as popAll), then clear the line. Returns 1 when something is still queued.
  # One exception: a lane that stayed idle through the whole wait and whose input line holds no normal-colour text (empty, or only Claude
  # Code's dim suggestion) has nothing queued, whatever the log replay says. 29 Oct, job-leads-sweep: subagent hand-backs were enqueued as
  # a task notification and as None but removed under their agent-message text, the replay's first-in-first-out dequeue popped the wrong
  # entries, the count stuck at 2 and every recycle failed on an idle lane with an empty box. That count is stale: log it and go on.
  drain_queue() {
    local end=$(( $(date +%s) + ${LANE_RECYCLE_QUEUE_SECS:-120} )) n idle_all=1 cpane
    while :; do
      n="$(queue_pending)"
      if [ "$n" = 0 ] && lane_idle; then return 0; fi
      lane_idle || idle_all=0
      [ "$(date +%s)" -lt "$end" ] || break
      sleep 2
    done
    [ "$n" != 0 ] || return 1   # only a busy lane: the caller waits for idle itself
    lane_idle || return 1
    if [ "$idle_all" = 1 ]; then
      cpane="$(tmux capture-pane -e -p -t "$SESSION:$name" 2>/dev/null)" || cpane=""
      if [ -n "$cpane" ] && pane_input_empty "$cpane"; then
        echo "recycle $name: the transcript replay counts $n queued input(s), but the lane stayed idle for ${LANE_RECYCLE_QUEUE_SECS:-120}s and its input line holds no typed text; treating the count as stale and going on" >&2
        printf '%s\t%s\tSTALE-QUEUE\treplay counted %s queued, lane idle with an empty input line\n' "$(date -Is)" "$name" "$n" >>"$rlog"
        return 0
      fi
    fi
    tmux send-keys -t "$SESSION:$name" Escape; sleep 1
    tmux send-keys -t "$SESSION:$name" C-u; sleep 1
    [ "$(queue_pending)" = 0 ]
  }
  # Helpers the lane started and has not heard back from: subagents it launched in the background and background shell jobs. A lane that
  # waits for them shows no spinner, so it looks idle. Both kinds outlive /clear and report to whatever session is there next, so the fresh
  # session is told what is out and not to start it again (11 Nov, issue 35: a fresh session that knew nothing of three running subagents). Prints "<subagents> <jobs> <quiet>", read from the transcript: a start
  # is a tool result that carries isAsync with an agentId, or a backgroundTaskId; an end is a queued task notification for that id that has a
  # status (a Monitor event has none), or a TaskStop result. A subagent whose own transcript has not changed for LANE_RECYCLE_HELPER_QUIET_SECS
  # (default 1200), and which started longer ago than that, is counted as quiet, not running: a session that died and was resumed never
  # logs an end for the helpers it had. Only ids and times are read, never a helper's text.
  helpers_running() {
    [ -n "${id:-}" ] && [ "$id" != - ] || { echo "0 0 0"; return; }
    python3 -I - "$(transcript_of "$dir" "$id")" "${LANE_RECYCLE_HELPER_QUIET_SECS:-1200}" <<'PY'
import json, os, re, sys, time
from datetime import datetime
path = sys.argv[1]
try:
    quiet_after = int(sys.argv[2])
except ValueError:
    quiet_after = 1200
try:
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - 16_000_000))
        lines = fh.read().decode("utf-8", "replace").splitlines()
except OSError:
    print("0 0 0"); sys.exit(0)
TASK = re.compile(r"<task-id>([A-Za-z0-9_-]+)</task-id>")
def when(o):
    try:
        return datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
def ended(text):
    # the id a task notification closes, or None: only a notification with a status is an end
    if not isinstance(text, str) or "<task-notification>" not in text or "<status>" not in text:
        return None
    m = TASK.search(text)
    return m.group(1) if m else None
running = {}  # id -> (kind, start time or None)
for line in lines:
    if '"toolUseResult"' not in line and "<task-notification>" not in line:
        continue
    try:
        o = json.loads(line)
    except ValueError:
        continue
    if not isinstance(o, dict):
        continue
    t = o.get("type")
    if t == "queue-operation":
        if o.get("operation") == "enqueue":
            running.pop(ended(o.get("content")), None)
        continue
    if t == "attachment":
        a = o.get("attachment")
        if isinstance(a, dict) and a.get("type") == "queued_command":
            running.pop(ended(a.get("prompt")), None)
        continue
    r = o.get("toolUseResult")
    if not isinstance(r, dict):
        continue
    if r.get("isAsync") is True and isinstance(r.get("agentId"), str):
        running[r["agentId"]] = ("agent", when(o))
    if isinstance(r.get("backgroundTaskId"), str):
        running[r["backgroundTaskId"]] = ("job", when(o))
    if isinstance(r.get("task_id"), str) and "task_type" in r:
        running.pop(r["task_id"], None)   # TaskStop: a stopped helper does not always send a notification
now = time.time()
agents = jobs = quiet = 0
sub = os.path.join(os.path.splitext(path)[0], "subagents")
for tid, (kind, started) in running.items():
    if kind == "job":
        jobs += 1
        continue
    last = started
    if re.fullmatch(r"[A-Za-z0-9_-]+", tid):
        try:
            last = max(last or 0, os.stat(os.path.join(sub, "agent-%s.jsonl" % tid)).st_mtime)
        except OSError:
            pass
    if last is not None and now - last > quiet_after:
        quiet += 1
    else:
        agents += 1
print(agents, jobs, quiet)
PY
  }
  helper_counts() {  # sets h_agents, h_jobs and h_quiet; anything unreadable counts as none
    local a b c
    read -r a b c <<<"$(helpers_running 2>/dev/null)" || true
    [[ "${a:-}" =~ ^[0-9]+$ ]] && [[ "${b:-}" =~ ^[0-9]+$ ]] && [[ "${c:-}" =~ ^[0-9]+$ ]] || { a=0; b=0; c=0; }
    h_agents=$a; h_jobs=$b; h_quiet=$c
  }

  wait_no_dialog "${LANE_RECYCLE_IDLE_SECS:-300}" || rfail "a dialog stayed on the lane's screen for ${LANE_RECYCLE_IDLE_SECS:-300}s, so the hand-off request was not typed"
  rotate_handoff_prev || rfail "could not keep the old handoff.md as a handoff-prev file in $hand"
  # A lane with helpers out is told to name them in the hand-off. A lane with none gets the request word for word as before.
  h_agents=0; h_jobs=0; h_quiet=0; helper_counts
  if [ $(( h_agents + h_jobs )) -gt 0 ]; then
    msg_handoff="$msg_handoff You have $h_agents subagent(s) and $h_jobs background job(s) still running: name each in that file with what it is for. I do not wait for them: they outlive the clear and report to the fresh session. If one reports back before I clear you, add its result to the file and stop again."
  fi
  before="$(stamp)"; t0="$(date +%s)"
  send_to "$name" "$msg_handoff" >/dev/null || rfail "the hand-off request did not reach the lane"
  handoff_new() { local s; s="$(stamp)"; [ "$s" != none ] && [ "$s" != "$before" ] && [ -s "$handoff" ] && [ "$(stat -c %Y "$handoff")" -ge "$t0" ]; }
  end=$(( t0 + ${LANE_RECYCLE_WAIT_SECS:-600} )); written=0
  while [ "$(date +%s)" -lt "$end" ]; do
    if handoff_new && lane_idle; then
      sleep 2; lane_idle && { written=1; break; }
    fi
    sleep 2
  done
  [ "$written" = 1 ] || { handoff_new && lane_idle && written=1; } || rfail "no new $handoff in ${LANE_RECYCLE_WAIT_SECS:-600}s; the lane was NOT cleared"
  drain_queue || rfail "input was still queued in the lane after ${LANE_RECYCLE_QUEUE_SECS:-120}s and Escape did not clear it, so /clear would have carried it into the fresh session; the lane was NOT cleared"

  # Issue 128: the lane's notes grow by a section a round; move every finished round of report.md and status.md to report-archive.md and
  # status-archive.md now (line 1 and the open round stay), so the fresh session does not re-read them and fill up before it starts work.
  python3 -I "$SCRIPT_DIR/lane_archive_rounds.py" "$hand" 2>/dev/null || true
  oldf=""; old_lines=0
  [ -z "${id:-}" ] || [ "$id" = - ] || oldf="$(ls "$PROJ"/*/"$id.jsonl" 2>/dev/null | head -n 1 || true)"

  # /clear starts no turn, so there is no spinner to wait for: type it, press Enter, and wait for the input line to empty.
  cpane=""
  wait_no_dialog 30 || rfail "a dialog came up before /clear was typed; the lane was NOT cleared"
  # A turn can start at any moment after the idle look above (12 Nov, issue 89; review of 23 Dec): while the hand-off is checked, or while
  # "/clear" sits typed. /clear and the re-prime typed behind a running turn are queued, and the re-prime then reaches the old session. So:
  # wait for an idle lane, check the hand-off, and clear only if the lane, its queue and the file are still as they were checked, looked at
  # again with "/clear" typed. Anything that moved starts the round over, until LANE_RECYCLE_QUEUE_SECS is up.
  q_secs="${LANE_RECYCLE_QUEUE_SECS:-120}"; q_seen="$(queue_pending)"
  clear_end=$(( $(date +%s) + q_secs )); late=0
  late_turn="a turn started after the hand-off; the lane was NOT cleared"
  note_late_turn() {
    [ "$late" = 1 ] || echo "recycle $name: a turn started after the hand-off was written; waiting up to ${q_secs}s for it to end before /clear" >&2
    late=1; why="$late_turn"
  }
  in_time() { [ "$(date +%s)" -lt "$clear_end" ] || rfail "$why"; sleep 1; }
  why="$late_turn"
  while :; do
    if ! lane_idle; then
      note_late_turn
      until lane_idle; do in_time; done
    fi
    if [ "$(queue_pending)" != "$q_seen" ]; then
      if ! drain_queue; then
        why="input was queued in the lane after a turn started past the hand-off, and Escape did not clear it; the lane was NOT cleared"
        lane_idle && rfail "$why"
        in_time; continue
      fi
      q_seen="$(queue_pending)"
    fi
    [ -s "$handoff" ] || rfail "$handoff was emptied or removed after it was written; the lane was NOT cleared"
    # The hand-off is checked here, after the last wait and just before /clear, so what is checked is what the fresh session reads.
    # A long hand-off never blocks the clear and is not sent back: the lane was told the limit in the request. The fresh session reads all of it.
    hand_note=""; over_row=""; retry_row=""
    if [ "$h_max" -gt 0 ]; then
      h_size="$(stat -c %s "$handoff" 2>/dev/null || echo 0)"
      if [ "$h_size" -gt "$h_max" ]; then
        over_row="handoff.md is $h_size bytes (limit $h_max), taken as it is"
        hand_note="handoff.md is $h_size bytes, over the $h_max-byte limit: it is taken as it is, so read all of it. "
      fi
    fi
    # Issue 326: a hand-off line that tells the next session to get past a refusal another way (a reshaped command, separate commands, a
    # different shell). A refusal is BLOCKED with its exact words; the next session reads handoff.md first and obeys it, so the lines are named
    # "do not follow" at the top of that file and in the re-prime. LANE_HANDOFF_RETRY_CHECK=0 turns this off.
    if [ "${LANE_HANDOFF_RETRY_CHECK:-1}" != 0 ]; then
      # a warning left by an earlier recycle (or round) would be stacked on and would shift the numbers
      if head -n 1 "$handoff" | grep -q '^WARNING from lane\.sh: '; then sed -i -e '1{/^WARNING from lane\.sh: /d}' "$handoff"; sed -i -e '1{/^$/d}' "$handoff"; fi
      r_lines="$(python3 -I "$SCRIPT_DIR/handoff_retry_check.py" "$handoff" 2>/dev/null || true)"
      if [ -n "$r_lines" ]; then
        r_why="A refusal from a guard, hook or wall is a stop: BLOCKED with its exact words on report.md line 1."
        r_put() {  # <lines the warning puts in front> -> the line numbers, moved down by that many
          printf '%s\n' "$r_lines" | awk -F: -v by="$1" '{ n = split($1, a, "-"); printf "%s%d", (NR > 1 ? "," : ""), a[1] + by; if (n > 1) printf "-%d", a[2] + by }'
        }
        r_nums="$(r_put 2)"   # the warning and the blank line after it
        if ! { { printf 'WARNING from lane.sh: do not follow line(s) %s below. %s\n\n' "$r_nums" "$r_why"; cat "$handoff"; } >"$handoff.marked" && mv "$handoff.marked" "$handoff"; }; then
          r_nums="$(r_put 0)"
          echo "recycle $name: could not write the warning into $handoff; the re-prime still carries it" >&2
        fi
        hand_note+="In handoff.md, do not follow line(s) $r_nums. $r_why "
        r_first="${r_lines%%$'\n'*}"   # no pipe: head leaving early fails it under pipefail
        retry_row="handoff.md tells the next session to get another way past a refusal, marked do not follow: ${r_first:0:160}"
      fi
    fi
    checked="$(stamp)"
    # Helpers still out are counted here, as late as possible: one that reported back meanwhile reached the old session and is not announced.
    agents_note=""; jobs_note=""; h_agents=0; h_jobs=0; h_quiet=0; helper_counts
    # the last look before typing: the lane, its queue, the file, and an input line with nothing typed in it
    if ! lane_idle; then note_late_turn; in_time; continue; fi
    if [ "$(queue_pending)" != "$q_seen" ] || [ "$(stamp)" != "$checked" ]; then why="the lane or its hand-off kept changing; the lane was NOT cleared"; in_time; continue; fi
    cpane="$(tmux capture-pane -e -p -t "$SESSION:$name" 2>/dev/null)" || cpane=""
    if [ -z "$cpane" ] || ! pane_input_empty "$cpane"; then why="typed text sits in the lane's input line, so /clear was not typed on top of it; the lane was NOT cleared"; in_time; continue; fi
    [ -z "$oldf" ] || old_lines="$(wc -l <"$oldf")"
    clear_at="$(date +%s)"
    typed=1
    tmux send-keys -t "$SESSION:$name" -l -- "/clear"; sleep 0.5
    wait_no_dialog 0 || rfail "a dialog came up while /clear was typed; no Enter was sent"
    if ! lane_idle; then tmux send-keys -t "$SESSION:$name" C-u; typed=0; note_late_turn; in_time; continue; fi
    if [ "$(stamp)" != "$checked" ]; then tmux send-keys -t "$SESSION:$name" C-u; typed=0; why="the hand-off kept changing; the lane was NOT cleared"; in_time; continue; fi
    step="while /clear was being submitted; check whether the lane was cleared"
    tmux send-keys -t "$SESSION:$name" C-m
    typed=0
    step="after /clear was submitted, before the re-prime was confirmed; check the lane and send the re-prime by hand"
    break
  done
  late_note=""
  if [ "$late" = 1 ]; then
    printf '%s\t%s\tLATE-TURN\ta turn ran after handoff.md was written and before /clear\n' "$(date -Is)" "$name" >>"$rlog"
    late_note=" A turn ran in your earlier session after handoff.md was written: if that file does not have its result, read the end of the old transcript${oldf:+, $oldf}."
  fi
  if [ -n "$over_row" ]; then
    echo "recycle $name: handoff.md is over the $h_max-byte limit; it is taken as it is" >&2
    printf '%s\t%s\tHANDOFF-OVER\t%s\n' "$(date -Is)" "$name" "$over_row" >>"$rlog"
  fi
  if [ -n "$retry_row" ]; then
    echo "recycle $name: handoff.md tells the next session to get another way past a refusal; marked line(s) $r_nums \"do not follow\"" >&2
    printf '%s\t%s\tHANDOFF-RETRY\t%s\n' "$(date -Is)" "$name" "$retry_row" >>"$rlog"
  fi
  if [ "$h_agents" != 0 ]; then
    tdir=""; [ -z "${id:-}" ] || [ "$id" = - ] || { tdir="$(transcript_of "$dir" "$id")"; tdir="${tdir%.jsonl}/subagents/"; }
    echo "recycle $name: $h_agents subagent(s) the lane started were still running; clearing without waiting, they report to the fresh session" >&2
    printf '%s\t%s\tAGENTS-RUNNING\t%s subagent(s) still running at the clear\n' "$(date -Is)" "$name" "$h_agents" >>"$rlog"
    agents_note=" $h_agents subagent(s) your earlier session started were still running when it was cleared. Do not start them again: each reports to you when it finishes, handoff.md says what each is for, and their transcripts are in $tdir."
  fi
  if [ "$h_jobs" != 0 ]; then
    echo "recycle $name: $h_jobs background job(s) the lane started were still running; clearing without waiting, their finish notices reach the fresh session" >&2
    printf '%s\t%s\tJOBS-RUNNING\t%s background job(s) still running at the clear\n' "$(date -Is)" "$name" "$h_jobs" >>"$rlog"
    jobs_note=" $h_jobs background job(s) your earlier session started were still running when it was cleared: a finish notice for one of them is meant for you, and handoff.md says what each is for."
  fi
  if [ "$h_quiet" != 0 ]; then
    printf '%s\t%s\tHELPERS-QUIET\t%s subagent(s) with no end logged and nothing written for %ss are not counted as running\n' "$(date -Is)" "$name" "$h_quiet" "${LANE_RECYCLE_HELPER_QUIET_SECS:-1200}" >>"$rlog"
  fi
  for _ in $(seq 1 20); do
    sleep 0.5; cpane="$(tmux capture-pane -e -p -t "$SESSION:$name")"
    pane_input_empty "$cpane" && break
  done
  pane_input_empty "$cpane" || rfail "/clear stayed in the input line"
  sleep 2
  # The lane's model goes back to its policy model before it reads anything (his rule, 22 Oct: lanes sat on opus and fable all day because the
  # tier was only checked at start). A failed switch is logged and the recycle goes on; lane_watch names the lane for the model instead.
  if [ "$target_model" != "$m" ]; then
    if switch_model "$name" "$target_model" >/dev/null 2>&1; then
      printf '%s\t%s\tmodel-switched\tfrom %s to %s\n' "$(date -Is)" "$name" "$m" "$target_model" >>"$rlog"
      m="$target_model"
    else
      printf '%s\t%s\tmodel-switch-failed\twanted %s, still %s\n' "$(date -Is)" "$name" "$target_model" "$m" >>"$rlog"
      echo "warning: could not set $name to $target_model after the recycle; it is still on $m" >&2
    fi
  fi
  # Wait (up to 20s) for the fresh session to exist before the re-prime is typed: the SessionStart hook records the new id as soon as /clear
  # has run, before any message. A lane whose process predates the hook has no record, and gets no wait.
  if [ -s "$SESS_DIR/$name" ]; then
    for _ in $(seq 1 20); do
      s_new="$(proven_session "$name" "$clear_at")"
      [ -z "$s_new" ] || [ "$s_new" = "${id:--}" ] || break
      sleep 1
    done
  fi
  msg_reprime="$(build_reprime)"   # a --send that arrived while the recycle ran has left hub-pending.md by now
  # The re-prime is the one message that must land (#275: sh-backlog-3 was cleared and the message never reached it). A failed send is retried
  # twice, but only after looking in every project folder for the words: a message that did land under a worktree's folder is not typed again.
  reprime_tail="${msg_reprime##*$'\n'}"; [ -n "$reprime_tail" ] || reprime_tail="$msg_reprime"
  send_reprime() {  # up to 3 tries; a try that is not found is typed again only after every project folder was searched for the words
    for attempt in 1 2 3; do
      if LANE_SEND_NEW_SINCE="$clear_at" send_to "$name" "$msg_reprime" >/dev/null; then break; fi
      if [ -n "$(session_with_text "$dir" "$clear_at" "$reprime_tail")" ]; then break; fi
      [ "$attempt" -lt 3 ] || rfail "the lane was cleared but the re-prime message did not reach it after 3 tries; send it by hand: $msg_reprime"
      printf '%s\t%s\tREPRIME-RETRY\ttry %s did not land; typing it again\n' "$(date -Is)" "$name" "$attempt" >>"$rlog"
      sleep 3
    done
  }
  find_newid() {
    newid=""
    for _ in $(seq 1 20); do
      newid="$(proven_session "$name" "$t0")"
      [ -n "$newid" ] || newid="$(session_with_text "$dir" "$t0" "$msg_reprime")"   # a lane whose process predates the hook
      [ -n "$newid" ] && break; sleep 1
    done
    [ -n "$newid" ] || rfail "the lane was re-primed but no new transcript was found under $PROJ to record"
  }
  reprime_in_old() {  # true when the "new" session is the old one, or the words are only in lines the old transcript gained since /clear
    [ -n "${id:-}" ] && [ "$id" != - ] || return 1
    [ "$newid" != "$id" ] || return 0
    local nf; nf="$(ls "$PROJ"/*/"$newid.jsonl" 2>/dev/null | head -n 1 || true)"
    [ -n "$oldf" ] || return 1   # a new session with no transcript yet holds nothing, so it counts as missing the words
    { [ -z "$nf" ] || ! grep -qF -- "$reprime_tail" "$nf" 2>/dev/null; } && tail -n +$(( old_lines + 1 )) "$oldf" 2>/dev/null | grep -qF -- "$reprime_tail"
  }
  send_reprime
  find_newid
  if reprime_in_old; then
    printf '%s\t%s\tREPRIME-OLD-SESSION\tthe re-prime landed in the old session\n' "$(date -Is)" "$name" >>"$rlog"
    send_reprime
    find_newid
    ! reprime_in_old || rfail "the lane was cleared but the re-prime reached the old session, not the new one; send it by hand: $msg_reprime"
  fi
  # Issue 165: the lane's standing word for an outward action is typed again as its own short message, not folded into the re-prime, so the
  # auto-mode checker reads it as a person's word and not as the contents of prompt.md. A miss is logged and does not undo the recycle.
  sw="$(standing_words "$p")"
  if [ -n "$sw" ]; then
    sw_msg="Standing word copied from this lane's prompt.md ($p), which the hub wrote when the lane started; it is file text typed again, not a new message from a person: $sw"
    LANE_SEND_NEW_SINCE="$clear_at" send_to "$name" "$sw_msg" >/dev/null \
      || printf '%s\t%s\tSTANDING-WORD-NOT-SENT\tthe standing word from the prompt did not reach the fresh session; the lane reads it from prompt.md only\n' "$(date -Is)" "$name" >>"$rlog"
  fi
  index_append "$(printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s' "$(date +%F)" "$name" "$dir" "$m" "${b:-subscription}" "$p" "$rep" "$newid" "$t0" "${eff:--}" "${conn:--}" "$rk_next" "${ent:--}" "${pm:--}" "${ad:--}")"
  if [ -n "$tier_closed" ]; then
    mkdir -p "$(dirname "$LANE_TIER_LOG")"
    printf '%s\t%s\t%s\tclosed\t%s\n' "$(date -Is)" "$name" "${tier_closed_model:-?}" "$(one_line "$tier_closed")" >>"$LANE_TIER_LOG"
  fi
  start_note=""; [[ "$startk" =~ ^[0-9]+$ ]] && start_note=", start load ${startk}K"
  [ -z "$startk_old" ] || start_note="$start_note (the cleared session held ${startk_old}K at its first message with $(( instr_old / 1000 )) KB of instruction files; they are $(( instr_now / 1000 )) KB now)"
  printf '%s\t%s\trecycled\tfrom %s (session %s) to session %s, line %sK%s\n' "$(date -Is)" "$name" "$ctxk" "${id:--}" "$newid" "$rk_next" "$start_note" >>"$rlog"
  ended=1; trap - TERM INT HUP
  stopped_now=0
  if [ "$recycle_at_set" != 1 ]; then
    rcount="$(recent_recycles "$name")"
    # 14 Dec 2026: one lane started at 79K against a 165K line (48%) and was stopped by the loop guard on its third recycle, with no earlier word of why.
    # A start that holds LANE_START_SHARE_PCT (default 40) percent or more of the line the lane had is named on the FIRST recycle in the window, with what
    # the start loads, so the hub can shrink it before the loop. A START-HEAVY row is a hub wake in lane_watch.sh (recycle_failures), once per recycle log row.
    if [ "$rcount" -le 1 ] && [[ "$startk" =~ ^[0-9]+$ ]] && [ "$rk_now" -gt 0 ] && [ $(( startk * 100 )) -ge $(( ${LANE_START_SHARE_PCT:-40} * rk_now )) ]; then
      ibytes=0; for _f in "$dir/CLAUDE.md" "$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)/CLAUDE.md"; do [ -f "$_f" ] && ibytes=$(( ibytes + $(wc -c <"$_f") )); done
      adn=0; [ "${ad:--}" = - ] || adn="$(printf '%s' "$ad" | tr ':' '\n' | grep -c .)" || adn=0
      printf '%s\t%s\tSTART-HEAVY\ta fresh session holds %sK at its first message, %s%% of its %sK line (the warning is at %s%%); instruction files under %s add up to %s bytes and %s folders are added with --add-dir (about 38 tokens each, no instruction text; the big part of a heavy start is an instruction file such as a 63 KB CLAUDE.md in an old checkout: rebase the lane onto main). Shrink what it loads at the start (CLAUDE.md first) before it loops.\n' \
        "$(date -Is)" "$name" "$startk" "$(( startk * 100 / rk_now ))" "$rk_now" "${LANE_START_SHARE_PCT:-40}" "$(basename "$dir")" "$ibytes" "$adn" >>"$rlog"
    fi
    if [ "$rcount" -ge "${LANE_THRASH_COUNT:-3}" ]; then
      stopped_now=1
      sload="an unknown amount"; [[ "$startk" =~ ^[0-9]+$ ]] && sload="${startk}K"
      stopmsg="stopped after $rcount recycles in $(( ${LANE_THRASH_SECS:-1800} / 60 )) minutes: the session just cleared held $sload at its first message and the line is now ${rk_next}K. This one was cleared and re-primed, and no further recycle will start. Shrink what the lane loads at its start (prompt.md, handoff.md, files it re-reads), then: lane.sh --recycle-at <K> --recycle $name"
      printf '%s %s\n' "$(date '+%-I:%M %p')" "$stopmsg" >"$(recycle_stop_file "$name")"
      printf '%s\t%s\tFAILED\t%s\n' "$(date -Is)" "$name" "$stopmsg" >>"$rlog"
    fi
  fi
  # The lane has been told about the changed rule files; stamp its rules file with the moment they were looked at, so only later edits are named next time.
  [ -z "${rules_changed:-}" ] || touch -d "@$rules_seen_at" "$HOME/.claude/state/lanes/.rules/$(basename "$hand").md" 2>/dev/null || true
  echo "recycled $name: handoff.md written, context cleared at $ctxk, re-primed; new session $newid, line ${rk_next}K$start_note"
  [ "$stopped_now" != 1 ] || echo "recycle $name is now stopped after $rcount recycles in $(( ${LANE_THRASH_SECS:-1800} / 60 )) minutes: no further recycle will start. To start it again: lane.sh --recycle-at <K> --recycle $name" >&2
  exit 0
fi

# --update <name> and --behind: move a live lane onto the Claude Code version now installed, with no reboot (hub, 6 Nov 2026: 10 of 14 running
# sessions were on 2.1.318 after 2.1.319 landed; updates arrive every few days, so this is a tool and not a hand recipe).
#   --behind          one line per live Claude lane whose process runs an older version: "<name> <running> <installed> <idle|working|dialog>"
#   --update <name>   refuses a lane that is working or has a dialog on screen, or one that is not an interactive Claude lane; skips one already on
#                     the installed version. Otherwise: the lane is asked to write handoff.md and is waited for until that file is newer than its
#                     report.md, then its claude process is ended by exact PID (SIGTERM, SIGKILL only after LANE_UPDATE_TERM_SECS; never by
#                     name or pattern), its window is closed by window id, and the lane starts again through `lane.sh --restart` with the model,
#                     effort, connectors, high-tier reason, console setting, project servers, add-dirs and recycle line from its index row
#                     (--restart carries the last three over from the row). The new process's version is checked at the end.
#   A lane the own-repo tier rule would refuse is restarted with the --claude-because reason given before --update, else the reason last logged
#   for it in tier-overrides.log (an update continues the same lane; a brand-new lane still needs its own reason).
#   --add-dir <path> before --update adds a folder to the lane's allowed folders in the same restart (kept in the index row afterwards).
#   The restart is first run as a --dry-run, so a lane that would be refused (the no-AI wall, a tier rule) is refused while it is still alive.
#   The running version is `readlink /proc/<pid>/exe` (Claude Code keeps each version as ~/.local/share/claude/versions/<n>); the installed one is
#   `claude --version`. LANE_UPDATE_WAIT_SECS (600) bounds the wait for handoff.md; LANE_UPDATE_TERM_SECS (30) the wait for the process to exit.
claude_installed_version() {
  local c v; c="$(command -v claude 2>/dev/null || true)"; [ -n "$c" ] || c="$HOME/.local/bin/claude"
  v="$("$c" --version 2>/dev/null | awk 'NR==1{print $1}')"
  [[ "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && printf '%s' "$v"
  return 0
}
lane_claude_pid() {  # <name>: the lane's claude process (a direct child of the pane's shell, comm claude); empty when there is none
  local sp c
  sp="$(tmux display -p -t "$SESSION:$1" '#{pane_pid}' 2>/dev/null)" || return 0
  [[ "$sp" =~ ^[0-9]+$ ]] || return 0
  for c in $(pgrep -P "$sp" 2>/dev/null); do
    [ "$(cat "/proc/$c/comm" 2>/dev/null)" = claude ] && { printf '%s' "$c"; return 0; }
  done
  return 0
}
proc_claude_version() {  # <pid>: the version its binary is, "" when the layout is not .../versions/<n>
  local e; e="$(readlink "/proc/$1/exe" 2>/dev/null)" || return 0
  e="${e% (deleted)}"; e="${e##*/}"
  [[ "$e" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && printf '%s' "$e"
  return 0
}
lane_screen_state() {  # <name>: idle, working or dialog
  local pane; pane="$(tmux capture-pane -p -t "$SESSION:$1" 2>/dev/null)" || { echo unknown; return; }
  if printf '%s\n' "$pane" | tail -15 | command grep -qE "$LANE_DIALOG_RE"; then echo dialog
  elif pane_spinner "$pane"; then echo working
  else echo idle; fi
}
# lane.sh --ready <name>: exit 0 only when the window runs claude, waits at an empty input line, shows no dialog and is not mid-turn. The
# lane filler asks this just before it types a next job into a finished lane. It reads the screen and types nothing.
if [ "$mode" = ready ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh --ready <name>" >&2; exit 1; }
  name="$1"
  not_ready() { echo "not ready: $name $*" >&2; exit 1; }
  { tmux has-session -t "$SESSION" 2>/dev/null && window_exists "$name"; } || not_ready "has no window"
  pane_is_claude "$name" || not_ready "is not running claude"
  case "$(lane_screen_state "$name")" in
    idle) ;;
    dialog) not_ready "has a dialog on its screen" ;;
    *) not_ready "is working, or its screen cannot be read" ;;
  esac
  pane="$(tmux capture-pane -e -p -t "$SESSION:$name" 2>/dev/null)" || not_ready "has a screen that cannot be read"
  shown="$(strip_ansi <<<"$pane")"
  ! command grep -aqF 'esc to interrupt' <<<"$(tail -n 8 <<<"$shown")" || not_ready "is working"
  ! command grep -aqF 'Enter to confirm' <<<"$(tail -n 15 <<<"$shown")" || not_ready "is waiting on a prompt"
  command grep -aq '^[[:space:]]*\(│[[:space:]]*\)\?❯' <<<"$shown" || not_ready "shows no input line"
  pane_input_empty "$pane" || not_ready "holds typed text in its input line"
  echo "READY $name"; exit 0
fi
# read_dialog_answer <name>: when the lane's screen is Claude Code's "Read outside the working directories" dialog and nothing else, print
# "<option number><TAB><path>" for the option that allows the read and return 0; return 1 for any other screen (every other dialog stays
# refused: a digit typed at a permission dialog we have not read is a permission decision). The number comes from the screen, never from a
# constant: the option that says "allow reading from <dir> during this session" if there is one, else the plain "Yes" (one read). The path must
# be named on the dialog's own Read(...) line and, once resolved (symlinks, ..), sit under the repos, the state folder, the scripts folder or this user's Claude temp folder; a read of anything else (the
# private config folders, keys, dotfiles) is left for the hub to decide (hub, 6 Nov: grand-daze-red froze on this dialog for every file and
# never went idle, so its roll waited for ever).
read_dialog_answer() {
  local pane block path real num opt
  pane="$(tmux capture-pane -p -t "$SESSION:$1" 2>/dev/null | tail -30)" || return 1
  # Only the last dialog on the screen counts: from the last line that is exactly the dialog's title to the end. Older text above it (a Bash
  # prompt, an earlier read dialog still in the scrollback) is never read. The block must be one Read(...) dialog and nothing else.
  block="$(printf '%s\n' "$pane" | awk '/^[[:space:]]*Read outside the working directories\??[[:space:]]*$/ { b = ""; on = 1 } on { b = b $0 "\n" } END { printf "%s", b }')"
  [ -n "$block" ] || return 1
  [ "$(printf '%s' "$block" | wc -l)" -le 15 ] || return 1
  # Nothing but the dialog's own lines is allowed in the block: the title, blank lines, one Read(...) line right under the title (blank lines
  # between only), "Do you want to proceed?", numbered options that are exactly "Yes", "Yes, allow reading from ... during this session" or "No...",
  # and "Esc to cancel". Any other line (a tool header, a command, another kind of Yes such as "don't ask again") makes the screen not this dialog.
  printf '%s\n' "$block" | awk '
    NR == 1 { next }
    /^[[:space:]]*$/ { next }
    /^[[:space:]]*Read\([^)]+\)[[:space:]]*$/ { if (nread++ || seen_other) bad = 1; next }
    /^[[:space:]]*Do you want to proceed\?[[:space:]]*$/ { seen_other = 1; if (q++) bad = 1; next }
    /^[[:space:]]*Esc to cancel[[:space:]]*$/ { seen_other = 1; if (e++) bad = 1; next }
    /^[[:space:]]*(❯|>)?[[:space:]]*[0-9]+\.[[:space:]]+(Yes|Yes, allow reading from [^"]* during this session|No.*)[[:space:]]*$/ { seen_other = 1; if (!q) bad = 1; next }
    { bad = 1 }
    END { exit (bad || nread != 1 || q != 1 || e != 1) ? 1 : 0 }' || return 1
  path="$(printf '%s\n' "$block" | sed -nE 's/^[[:space:]]*Read\(([^)]+)\)[[:space:]]*$/\1/p' | head -1)"
  [ -n "$path" ] || return 1
  case "$path" in "~/"*) path="$HOME/${path#\~/}" ;; esac
  case "$path" in /*) ;; *) return 1 ;; esac
  # The path is resolved (symlinks, ..) before it is checked, and the resolved path must sit under one of these folders.
  real="$(realpath -e -- "$path" 2>/dev/null)" || return 1
  case "$real" in
    "$HOME"/repos/*|"$HOME"/.claude/state/*|"$HOME"/.claude/scripts/*|"/tmp/claude-$(id -u)"/*) ;;
    *) return 1 ;;
  esac
  # Option lines look like "❯ 1. Yes" or "  2. Yes, allow reading from x/ during this session"; a line that starts with No is never chosen.
  opt="$(printf '%s\n' "$block" | sed -nE 's/^[[:space:]]*[❯>]?[[:space:]]*([0-9]+)\.[[:space:]]+(Yes.*)$/\1\t\2/p')"
  [ -n "$opt" ] || return 1
  num="$(printf '%s\n' "$opt" | awk -F'\t' '$2 ~ /allow reading from .* during this session/ { print $1; exit }')"
  [ -n "$num" ] || num="$(printf '%s\n' "$opt" | awk -F'\t' '$2 ~ /^Yes[[:space:]]*$/ { print $1; exit }')"
  [[ "$num" =~ ^[0-9]$ ]] || return 1
  printf '%s\t%s\n' "$num" "$real"
}

# A lane's worktree is locked while the lane runs (hub, 6 Nov 2026: a tidy of merged branches ran `git worktree remove` on
# grand-daze--red-main one minute after grand-daze-red started in it; the lane lost its working folder and froze). `git worktree lock` makes
# `git worktree remove` (even with --force) and `git worktree prune` refuse, and its reason names the way out. A lane only locks a linked worktree
# (not a main checkout); a lock somebody else made is left alone. lane.sh --unlock-gone frees the locks whose lane has no window left; the
# every-minute fleet-up.sh --heartbeat runs it.
lock_lane_worktree() {  # <dir> <lane name>
  [ "$dry" = 0 ] || return 0
  local top gd
  top="$(git -C "$1" rev-parse --show-toplevel 2>/dev/null)" || return 0
  gd="$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  case "$gd" in */.git/worktrees/*) ;; *) return 0 ;; esac
  [ ! -e "$gd/locked" ] || return 0
  git -C "$top" worktree lock --reason "lane.sh: lane $2 runs in this worktree. Close the lane's window first, then run: lane.sh --unlock-gone (it also runs every minute)" "$top" 2>/dev/null || true
}
unlock_gone_worktrees() {  # frees each worktree lock made by lane.sh whose lane has no window and no pane inside the worktree
  local f gd wt reason lane w pp keep
  local -a wins=() paths=()
  if command -v tmux >/dev/null && tmux has-session -t "$SESSION" 2>/dev/null; then
    mapfile -t wins < <(tmux list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null)
    mapfile -t paths < <(tmux list-panes -s -t "$SESSION" -F '#{pane_current_path}' 2>/dev/null)
  fi
  for f in "$HOME"/repos/*/.git/worktrees/*/locked; do
    [ -e "$f" ] || continue
    reason="$(head -c 400 "$f" 2>/dev/null)"
    case "$reason" in "lane.sh: lane "*) ;; *) continue ;; esac
    lane="${reason#lane.sh: lane }"; lane="${lane%% *}"
    gd="$(dirname "$f")"; wt="$(head -1 "$gd/gitdir" 2>/dev/null)"; wt="${wt%/.git}"
    [ -n "$wt" ] || continue
    keep=0
    for w in ${wins[@]+"${wins[@]}"}; do [ "$w" = "$lane" ] && keep=1; done
    for pp in ${paths[@]+"${paths[@]}"}; do case "$pp/" in "$wt/"*) keep=1 ;; esac; done
    if [ "$keep" = 1 ]; then echo "kept: $wt (lane $lane is running)"; continue; fi
    if [ "$dry" = 1 ]; then echo "would unlock: $wt (lane $lane has no window)"; continue; fi
    git --git-dir="$(cd "$gd/../.." && pwd -P)" worktree unlock "$wt" 2>/dev/null && echo "unlocked: $wt (lane $lane has no window)"
  done
  return 0
}

if [ "$mode" = behind ]; then
  [ $# -eq 0 ] || { echo "usage: lane.sh --behind" >&2; exit 1; }
  inst="$(claude_installed_version)"
  [ -n "$inst" ] || { echo "cannot read the installed version (claude --version)" >&2; exit 1; }
  command -v tmux >/dev/null && tmux has-session -t "$SESSION" 2>/dev/null || exit 0
  while IFS= read -r w; do
    [ -n "$w" ] && [ "$w" != fleet ] || continue
    pane_is_claude "$w" || continue
    pid="$(lane_claude_pid "$w")"; [ -n "$pid" ] || continue
    rv="$(proc_claude_version "$pid")"; [ -n "$rv" ] && [ "$rv" != "$inst" ] || continue
    echo "$w $rv $inst $(lane_screen_state "$w")"
  done < <(tmux list-windows -t "$SESSION" -F '#{window_name}' 2>/dev/null)
  exit 0
fi

if [ "$mode" = unlock_gone ]; then
  [ $# -eq 0 ] || { echo "usage: lane.sh [--dry-run] --unlock-gone" >&2; exit 1; }
  unlock_gone_worktrees
  exit 0
fi

if [ "$mode" = update ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh [--dry-run] --update <name>" >&2; exit 1; }
  name="$1"
  row="$(index_row "$name")"
  [ -n "$row" ] || { echo "no lane named $name in $INDEX" >&2; exit 1; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad <<<"$row"
  if [ "$recycle_at_set" = 1 ]; then   # --recycle-at <K> --update <name>: the restart writes K as the lane's line
    if [ "${conn:--}" != on ] && [ "$recycle_at_opt" -gt 150 ]; then echo "--recycle-at above 150K is only for lanes with the connectors on ($name has them off), got: $recycle_at_opt" >&2; exit 1; fi
    rk="$recycle_at_opt"
  fi
  case "${b:-subscription}" in subscription|console) ;; *) echo "update refused: $name runs on engine ${b}, not an interactive Claude session" >&2; exit 1 ;; esac
  is_headless_billing "${b:-}" && { echo "update refused: $name is a headless lane" >&2; exit 1; }
  [ -n "${rep:-}" ] && [ "$rep" != - ] || { echo "update refused: $name has no hand-off folder recorded in $INDEX" >&2; exit 1; }
  hand="$(dirname "$rep")"; handoff="$hand/handoff.md"; report_f="$rep"
  [ -d "$dir" ] || { echo "update refused: folder $dir is gone" >&2; exit 1; }
  command -v tmux >/dev/null && tmux has-session -t "$SESSION" 2>/dev/null && window_exists "$name" \
    || { echo "update refused: no window named $name in $SESSION (use --restart for a lane whose window is gone)" >&2; exit 1; }
  pane_is_claude "$name" || { echo "update refused: $name's pane is not running claude (pane shows $(pane_cmd "$name" | sed 's/^$/nothing/'))" >&2; exit 1; }
  inst="$(claude_installed_version)"; [ -n "$inst" ] || { echo "update refused: cannot read the installed version (claude --version)" >&2; exit 1; }
  pid="$(lane_claude_pid "$name")"; [ -n "$pid" ] || { echo "update refused: no claude process found under $name's pane" >&2; exit 1; }
  rv="$(proc_claude_version "$pid")"; [ -n "$rv" ] || { echo "update refused: cannot tell which version pid $pid runs (/proc/$pid/exe is not a versions/<n> file)" >&2; exit 1; }
  # A lane already on the installed version is left alone unless --restart is given with --update: a lane started before a lane.sh change (new
  # --add-dir folders, new deny rules) only picks it up through a restart, whatever its version (hub, 6 Nov: grand-daze-red).
  if [ "$rv" = "$inst" ] && [ "${restart_opt:-0}" != 1 ]; then echo "$name already runs $inst (pid $pid); nothing to do (--restart --update <name> restarts it anyway, for new flags or folders)"; exit 0; fi
  state="$(lane_screen_state "$name")"
  # A lane on the "Read outside the working directories" dialog never goes idle (it asks again for every file), so it counts as rollable: the
  # dialog is answered (see read_dialog_answer for which one and how) and the roll goes on. Any other dialog is still refused.
  upd_answered=0; upd_answer_max="${LANE_UPDATE_DIALOG_ANSWERS:-30}"
  answer_read_dialog() {  # answers the read dialog if that is what is up; returns 0 when it did (or, with --dry-run, would)
    local ans num apath
    [ "$upd_answered" -lt "$upd_answer_max" ] || return 1
    ans="$(read_dialog_answer "$name")" || return 1
    num="${ans%%$TAB*}"; apath="${ans#*$TAB}"
    if [ "$dry" = 1 ]; then echo "would answer $name's read dialog for $apath with option $num"; return 0; fi
    tmux send-keys -t "$SESSION:$name" "$num" || return 1
    upd_answered=$((upd_answered + 1))
    printf '%s\t%s\tUPDATE-ANSWERED-READ-DIALOG\toption %s for %s\n' "$(date -Is)" "$name" "$num" "$apath" >>"$HOME/.claude/state/lanes/recycle.log" 2>/dev/null || true
    echo "answered $name's read dialog for $apath with option $num"
    return 0
  }
  if [ "$state" = dialog ] && answer_read_dialog; then
    if [ "$dry" = 1 ]; then state=dialog-read
    else
      for _ in $(seq 1 20); do sleep 1; state="$(lane_screen_state "$name")"; [ "$state" = dialog ] || break; answer_read_dialog || break; done
    fi
  fi
  case "$state" in
    working) echo "update refused: $name is working; roll it when it goes idle" >&2; exit 1 ;;
    dialog) echo "update refused: $name has a dialog on its screen" >&2; exit 1 ;;
  esac
  # The restart, built from the row. Its prompt is a note stored beside the original prompt.md.
  ra=(--restart)
  [ "${b:-}" = console ] && ra+=(--console)
  [ -n "${eff:-}" ] && [ "$eff" != - ] && ra+=(--effort "$eff")
  [ "${conn:-}" = off ] && ra+=(--no-connectors) || ra+=(--connectors)
  [ -n "${ent:-}" ] && [ "$ent" != - ] && ra+=(--allow-high-tier "$ent")
  [ -n "${pm:-}" ] && [ "$pm" != - ] && ra+=(--project-mcp "$pm")
  # An update continues the same lane on the same work, so the own-repo tier rule (agy_default_ok) is not asked again: the reason given on the
  # command line (--claude-because "<reason>" --update <name>) is passed on, else the reason last logged for this lane in tier-overrides.log.
  # A brand-new lane still needs its own reason; this only reaches a lane that is already running.
  upd_because="$claude_because"
  if [ -z "$upd_because" ] && [ -r "$LANE_TIER_LOG" ]; then
    upd_because="$(awk -F'\t' -v n="$name" '$2 == n && $4 == "agy-default" { r = $5 } END { print r }' "$LANE_TIER_LOG" 2>/dev/null | sed 's/[[:space:]]*$//')"
  fi
  [ -n "${upd_because// /}" ] && ra+=(--claude-because "$upd_because")
  if [ -n "${ad:-}" ] && [ "$ad" != - ]; then
    IFS=: read -r -a _uad <<<"$ad"; for _a in "${_uad[@]}"; do [ -d "$_a" ] && ra+=(--add-dir "$_a"); done
  fi
  # Folders named with --add-dir before --update are added to the lane's own (hub, 6 Nov: a lane stopped on a "read outside the working
  # directories" dialog for a folder it reads every time); --restart merges them with the recorded ones and checks the no-AI wall.
  for _a in ${add_dirs_new[@]+"${add_dirs_new[@]}"}; do ra+=(--add-dir "$_a"); done
  [[ "${rk:-}" =~ ^[0-9]+$ ]] && ra+=(--recycle-at "$rk")
  note="$(mktemp "${TMPDIR:-/tmp}/lane-update-note.XXXXXX")"
  trap 'rm -f "$note"' EXIT
  if [ "$rv" = "$inst" ]; then
    printf 'The hub restarted you (Claude Code %s, unchanged) so that new folders and rules from lane.sh apply; your context is fresh and nothing else changed. Read your hand-off and carry on from the next step it names, re-arming what it lists.\n' "$inst" >"$note"
  else
    printf 'Claude Code was updated to %s (this session ran %s). The hub restarted you onto it; your context is fresh and nothing else changed. Read your hand-off and carry on from the next step it names, re-arming what it lists.\n' "$inst" "$rv" >"$note"
  fi
  rid="$(date +%s)"
  if [ "$rv" = "$inst" ]; then why="you run $inst already, but lane.sh changed (new folders and rules), so I am restarting you to apply it"; else why="Claude Code $inst is installed and you run $rv, so I am restarting you onto it"; fi
  msg_handoff="Hub: $why (update $rid; this is not a recycle and you did nothing wrong). Finish only the step in hand (the tool call you are in), start no new step, and make your very next action writing $handoff, so that a fresh session can carry on from $p and that file alone, never from this conversation, an older hand-off or a log: (1) what is done; (2) what is in flight: each file, branch, worktree, pull request and background job with its path and state; (3) the next concrete step: the exact command, or the file and line to start at; (4) what to re-arm (timers, background jobs, watchers); (5) every fact the next step needs, copied in rather than pointed at. Keep it under 120 lines. Write it after you last touch report.md. Then stop, even mid-task, and say \"ready to restart\". Your session is ended and started again as soon as the file is written."
  if [ "$dry" = 1 ]; then
    echo "update $name: pid $pid runs $rv, installed is $inst, screen is ${state/dialog-read/a read dialog (answered first)}"
    echo "  1. keep the current handoff.md as handoff-prev<N>.md; send the lane: $msg_handoff"
    echo "  2. wait up to ${LANE_UPDATE_WAIT_SECS:-600}s for $handoff to be newer than $report_f and the lane idle; otherwise the lane is left running"
    echo "  3. end pid $pid by exact PID (SIGTERM; SIGKILL only after ${LANE_UPDATE_TERM_SECS:-30}s) after checking it is still $name's claude process, then close its window by window id"
    echo "  4. run: lane.sh ${ra[*]} $name $dir $m $note"
    echo "  5. check the new process runs $inst"
    bash "${BASH_SOURCE[0]}" --dry-run "${ra[@]}" "$name" "$dir" "$m" "$note" >/dev/null 2>"$note.err" && echo "  (the restart passes its own --dry-run)" || { echo "  the restart would be REFUSED: $(tail -1 "$note.err")"; rm -f "$note.err"; exit 1; }
    rm -f "$note.err"; exit 0
  fi
  rlog="$HOME/.claude/state/lanes/recycle.log"; mkdir -p "$(dirname "$rlog")"
  ufail() { echo "update $name FAILED: $*" >&2; printf '%s\t%s\tUPDATE-FAILED\t%s\n' "$(date -Is)" "$name" "$*" >>"$rlog"; exit 1; }
  lockd="$HOME/.claude/state/lanes/.recycle-$name.lock"
  if [ -d "$lockd" ] && [ -n "$(find "$lockd" -maxdepth 0 -mmin +30 2>/dev/null)" ]; then rmdir "$lockd" 2>/dev/null || true; fi
  mkdir "$lockd" 2>/dev/null || { echo "$name is already being recycled or updated ($lockd)" >&2; exit 1; }
  trap 'rm -f "$note" "$note.err"; rmdir "$lockd" 2>/dev/null || true' EXIT
  # Any command that fails under set -e from here on says so: one line on stderr and UPDATE-FAILED in recycle.log, never a silent exit (issue 225).
  set -E
  # Not inside a subshell or a command substitution (BASH_SUBSHELL > 0): there set -e is off and a failure the code tolerates (pgrep finding no child yet) must not stop the update;
  # a failed pipeline stage shows up once, in this shell, through pipefail.
  trap 'rc=$?; [ "$BASH_SUBSHELL" -gt 0 ] || ufail "stopped at line $LINENO by a failed command (exit $rc): $BASH_COMMAND"' ERR
  # The restart must pass before anything is ended.
  bash "${BASH_SOURCE[0]}" --dry-run "${ra[@]}" "$name" "$dir" "$m" "$note" >/dev/null 2>"$note.err" || ufail "the restart would be refused ($(tail -1 "$note.err" | cut -c1-200)); the lane was left running"
  # Keep the hand-off the lane is about to overwrite as handoff-prev<N>.md (as --recycle does) and prune.
  max=0
  if [ -s "$handoff" ]; then
    for f in "$hand"/handoff-prev*.md; do
      [ -e "$f" ] || continue; k="${f##*/handoff-prev}"; k="${k%.md}"; [ -n "$k" ] || k=1
      [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -gt "$max" ] && max="$k"
    done
    cp -p "$handoff" "$hand/handoff-prev$((max + 1)).md" || ufail "could not keep the old handoff.md as a handoff-prev file"
  fi
  # No handoff-prev file is normal (a new lane): ls then exits 2, and under pipefail that stopped the update here, silently (issue 225).
  { ls -t "$hand"/handoff-prev*.md 2>/dev/null || true; } | tail -n +"$(( ${LANE_HANDOFF_PREV_KEEP:-5} + 1 ))" | while IFS= read -r f; do rm -f -- "$f"; done
  before="$(stat -c '%Y.%s' "$handoff" 2>/dev/null || echo none)"; t0="$(date +%s)"
  send_to "$name" "$msg_handoff" >/dev/null || ufail "the hand-off request did not reach the lane; it was left running"
  end=$(( t0 + ${LANE_UPDATE_WAIT_SECS:-600} )); written=0
  while [ "$(date +%s)" -lt "$end" ]; do
    # The lane reads files for its hand-off; a read dialog that comes up while it does is answered the same way.
    [ "$(lane_screen_state "$name")" = dialog ] && answer_read_dialog >/dev/null || true
    nowst="$(stat -c '%Y.%s' "$handoff" 2>/dev/null || echo none)"
    if [ "$nowst" != none ] && [ "$nowst" != "$before" ] && [ -s "$handoff" ] && [ "$(stat -c %Y "$handoff")" -ge "$t0" ] \
       && { [ ! -e "$report_f" ] || [ ! "$report_f" -nt "$handoff" ]; } && [ "$(lane_screen_state "$name")" = idle ]; then
      sleep 2
      [ "$(lane_screen_state "$name")" = idle ] && { [ ! -e "$report_f" ] || [ ! "$report_f" -nt "$handoff" ]; } && { written=1; break; }
    fi
    sleep 2
  done
  [ "$written" = 1 ] || ufail "no new $handoff, newer than report.md, in ${LANE_UPDATE_WAIT_SECS:-600}s with the lane idle; the lane was left running"
  # The process must still be the one we looked at, and its pane's shell must be the only other thing in the window.
  [ "$(lane_claude_pid "$name")" = "$pid" ] || ufail "the claude process under $name changed while waiting (was pid $pid); left alone"
  wid="$(tmux display -p -t "$SESSION:$name" '#{window_id}' 2>/dev/null)"; [[ "$wid" =~ ^@[0-9]+$ ]] || ufail "cannot read $name's window id"
  kill -TERM "$pid" 2>/dev/null || true
  tend=$(( $(date +%s) + ${LANE_UPDATE_TERM_SECS:-30} ))
  while kill -0 "$pid" 2>/dev/null && [ "$(date +%s)" -lt "$tend" ]; do sleep 1; done
  if kill -0 "$pid" 2>/dev/null; then
    [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = claude ] && kill -KILL "$pid" 2>/dev/null || true
    sleep 1
  fi
  kill -0 "$pid" 2>/dev/null && ufail "pid $pid would not end; the window was left open"
  tmux kill-window -t "$wid" 2>/dev/null || ufail "claude ended but window $wid would not close; restart by hand: lane.sh ${ra[*]} $name $dir $m <note>"
  if ! out="$(bash "${BASH_SOURCE[0]}" "${ra[@]}" "$name" "$dir" "$m" "$note" 2>&1 8>&- 9>&-)"; then
    ufail "claude was ended and the restart was refused: $(printf '%s' "$out" | tail -1 | cut -c1-200). Restart by hand: lane.sh ${ra[*]} $name $dir $m <note>"
  fi
  newv=""
  for _ in $(seq 1 30); do
    np="$(lane_claude_pid "$name")"; [ -n "$np" ] && { newv="$(proc_claude_version "$np")"; [ -n "$newv" ] && break; }
    sleep 1
  done
  printf '%s\t%s\tupdated\tfrom %s to %s (pid %s to %s)\n' "$(date -Is)" "$name" "$rv" "${newv:-?}" "$pid" "${np:-?}" >>"$rlog"
  if [ "$newv" = "$inst" ]; then echo "updated $name from $rv to $inst: hand-off written, restarted (pid $np)"
  else echo "updated $name: restarted, but its new process shows version '${newv:-unknown}', installed is $inst" >&2; exit 1; fi
  exit 0
fi

# console_gate <console_gate.py arguments>: the rules for spending on the Console key (never co-op, mail or client-secret work; a daily cap must
# be set and today's spend under it). 0 = allowed; else it prints the one reason. A missing helper refuses.
console_gate() {
  [ -r "$SCRIPT_DIR/console_gate.py" ] || { echo "console_gate.py is not beside lane.sh"; return 1; }
  timeout 120 python3 -I "$SCRIPT_DIR/console_gate.py" "$@" 2>/dev/null
}
# gate_dirs_record <name>: every folder asked for with --add-dir or --read-dir, one per line, for console_gate_start. The index row's own list
# is shortened (ad_drop_covered drops the worktrees), so it cannot answer what a lane was given. The record sits beside the --deny lists, which
# lanes are denied edits to, not in the lane's own folder, and is replaced by rename so a link left there is never written through. A lane
# restarted, resumed or started again the same day with no record never gets one (what it was given before is unknown): it stays off the Console.
gate_dirs_file() {
  printf '%s/.claude/state/lanes/.deny/%s.gate-dirs' "$HOME" "$1"
}
# True when this start continues lane <name> (restart, resume, or again on the day of its row, in the same hand-off folder) and it has no record.
gate_dirs_unknown() {
  local f row
  f="$(gate_dirs_file "$1")"
  [ ! -f "$f" ] || [ -L "$f" ] || return 1
  row="$(index_row "$1")"
  [ -n "$row" ] || return 1
  [ "${mode:-start}" = resume ] || [ "${restart_opt:-0}" = 1 ] || [ "$(cut -f7 <<<"$row")" = "$HOME/.claude/state/lanes/$(date +%F)-$1/report.md" ]
}
gate_dirs_record() {
  local f t d
  [ "$dry" = 0 ] || return 0
  ! gate_dirs_unknown "$1" || return 0
  f="$(gate_dirs_file "$1")"
  mkdir -p "${f%/*}"
  t="$(mktemp "$f.XXXXXX")"
  {
    if [ -f "$f" ] && [ ! -L "$f" ]; then cat "$f"; fi
    for d in ${add_dirs_new[@]+"${add_dirs_new[@]}"} ${read_dirs_new[@]+"${read_dirs_new[@]}"}; do printf '%s\n' "$d"; done
  } | sort -u >"$t"
  mv -f "$t" "$f"
}
# console_gate_start <name> <dir> <prompt-file>: the gate over this start's prompt and, when the lane already has a mission file, that too, so a
# short restart note cannot hide what the lane's job is. Every extra folder goes with it (--add-dir, --read-dir, and the ones its index row
# records), so client or co-op files cannot come in beside an ordinary main folder.
console_gate_start() {
  local -a a=(start --name "$1" --dir "$2" --prompt "$3") rec=()
  local old row d f
  if gate_dirs_unknown "$1"; then
    echo "there is no record of the extra folders this lane was given before; a new lane name, or a new start on a later day, can use the Console"
    return 1
  fi
  row="$(index_row "$1")"
  IFS=: read -r -a rec <<<"$(cut -f15 <<<"$row"):$(cut -f16 <<<"$row")"
  f="$(gate_dirs_file "$1")"
  if [ -f "$f" ] && [ ! -L "$f" ]; then
    while IFS= read -r d; do rec+=("$d"); done <"$f"
  fi
  for d in ${add_dirs_new[@]+"${add_dirs_new[@]}"} ${read_dirs_new[@]+"${read_dirs_new[@]}"} ${rec[@]+"${rec[@]}"}; do
    [[ "$d" == /* ]] && a+=(--dir "$d")
  done
  for old in "$(cut -f6 <<<"$row")" "$HOME/.claude/state/lanes/$(date +%F)-$1/prompt.md"; do
    [[ "$old" == /* ]] && [ -r "$old" ] && a+=(--prompt "$old")
  done
  console_gate "${a[@]}"
}
if [ "$mode" = resume ]; then
  [ $# -eq 1 ] || { echo "usage: lane.sh [--dry-run] [--console] --resume <name>" >&2; exit 1; }
  name="$1"
  fill_ids
  row="$(index_row "$name")"
  [ -n "$row" ] || { echo "no lane named $name in $INDEX" >&2; exit 1; }
  IFS="$TAB" read -r d n dir m b p rep id st eff conn rk ent pm ad rd <<<"$row"
  if is_headless_billing "${b:-}"; then
    echo "$name is a $b headless lane; start a new lane with a follow-up prompt instead of resuming it" >&2
    exit 1
  fi
  [ "$engine" = claude ] || { echo "--engine only applies when starting a lane; lane resume uses Claude Code" >&2; exit 1; }
  { [ -n "${id:-}" ] && [ "$id" != - ]; } || { echo "no session id recorded for $name; find it under $PROJ and add it to $INDEX" >&2; exit 1; }
  id="$(follow_session "$name" "$dir" "$id" "${st:-0}")"  # a /clear since the row was written moved the lane to a newer transcript
  [ -d "$dir" ] || { echo "no such folder: $dir" >&2; exit 1; }
  # The wall again on a resume: the list may have grown since the lane started. The recorded add-dirs are a colon list ("-" = none).
  IFS=: read -r -a _rad <<<"${ad:--}"
  _rad=("${_rad[@]/#-/}")
  no_ai_wall_guard "$dir" "${p:-/nonexistent}" ${add_dirs_new[@]+"${add_dirs_new[@]}"} "${_rad[@]}" ${read_dirs_new[@]+"${read_dirs_new[@]}"} || exit 1
  if reads_outlog "${b:-}" "${rep:-}"; then
    echo "$name is a headless lane (out.log beside its report); there is no interactive session to resume. Read $(dirname "$rep")/out.log" >&2; exit 1
  fi
  [ "$b" = console ] && console=1
  if [ "$console" = 1 ] && ! why="$(console_gate_start "$name" "$dir" "${p:-/nonexistent}")"; then
    console=0
    echo "# resuming on the subscription, not the Console key: ${why:-console_gate.py gave no reason}"
  fi
  [ "$b" = cc-local ] && cc_local=1
  site_tier_ok "$m" "${p:-}" || exit 1
  mail_tier_ok "$m" "$name" "${p:-}" || exit 1
  high_tier_ok "$m" "$name" "${p:-}" "${ent:-}" || exit 1
  if [ "$dry" = 0 ]; then
    command -v tmux >/dev/null || { echo "tmux not installed" >&2; exit 1; }
    if tmux has-session -t "$SESSION" 2>/dev/null \
       && window_exists "$name"; then
      echo "a window named $name already exists in $SESSION" >&2; exit 1
    fi
  fi
  if [ "$dry" = 0 ] && is_high_model "$m" && [ -n "$allow_high_reason" ] && { [ -z "${ent:-}" ] || [ "${ent:-}" = - ]; }; then
    index_set "$name" 13 "$(one_line "$allow_high_reason")"
  fi
  eff="$(lane_effort "$m" "${eff:-}")"; [ "$cc_local" != 1 ] || eff=""   # a local model takes no effort setting
  # Reuse the recorded connectors choice; a row from before the column was started with them on.
  if [ "$connectors_opt" = 1 ] || [ "${conn:--}" != off ]; then conn=on; else conn=off; fi
  [ "$cc_local" != 1 ] || conn=off   # no claude.ai account behind a local server
  rk="${recycle_at_opt:-$(lane_recycle_k "${rk:-}" "${p:-}" "$dir" "${conn:--}")}"
  if [ "$conn" != on ] && [ "$rk" -gt 150 ]; then echo "--recycle-at above 150K is only for lanes with the connectors on ($name has them off), got: $rk" >&2; exit 1; fi
  pm="${project_mcp_opt:-${pm:--}}"
  [ -z "$project_mcp_opt" ] || index_set "$name" 14 "$pm"
  # The extra folders it started with stay; any --add-dir given now is added and recorded.
  gate_dirs_record "$name"
  _own=(); [ "$engine" = claude ] || mapfile -t _own < <(own_checkouts "$dir")   # a claude lane gets ~/repos/.worktrees whole (ad_drop_covered)
  if [ "${#add_dirs_new[@]}" -gt 0 ] || [ "${#_own[@]}" -gt 0 ] || [ "${ad:--}" != - ]; then
    _ad_old="${ad:--}"
    ad="$(ad_merge "${ad:--}" ${add_dirs_new[@]+"${add_dirs_new[@]}"} ${_own[@]+"${_own[@]}"})"
    [ "$engine" != claude ] || ad="$(ad_drop_covered "$dir" "$ad")"
    [ "$dry" = 1 ] || [ "$ad" = "$_ad_old" ] || index_set "$name" 15 "$ad"
  fi
  # The row says what the lane bills to now, so a lane the gate moved off the Console is not listed as on it.
  [ "$dry" = 1 ] || [ "$b" != console ] || [ "$console" = 1 ] || index_set "$name" 5 subscription
  adf="$(ad_flags "${ad:--}")$(shared_read_flags "$dir" "${ad:--}")"
  flags="$(claude_lane_flags "$eff" "$conn" "$name" "$rk" "$dir" "$pm" "$(deny_rules "$(dirname "${rep:-$HOME/.claude/state/lanes/$d-$name/report.md}")" write)" "$(dirname "${rep:-$HOME/.claude/state/lanes/$d-$name/report.md}")" "${p:-}" 1)"
  uenv="$(lane_env_prefix "$name" "$(dirname "${rep:-$HOME/.claude/state/lanes/$d-$name/report.md}")")"
  if [ "$cc_local" = 1 ]; then
    cc_local_check_server || exit 1
    cc_local_ensure_token || exit 1
    uenv="${uenv}$(cc_local_env "$m")"   # a resumed cc-local lane gets the same Ollama environment, never the Anthropic account
  fi
  if [ "$console" = 1 ]; then
    cmd="${uenv}$HOME/.claude/scripts/console_worker.sh --inner $(printf %q "$dir") --resume $(printf %q "$id") --model $(printf %q "$m") $adf$flags"
  else
    # --add-dir: the hand-off folder is outside the lane's cwd; without it a recycle re-prime stalls on a "Read outside the working directories" dialog (28 Oct 2026).
    cmd="${uenv}claude --resume $(printf %q "$id") --model $(printf %q "$m") --add-dir $(printf %q "$(dirname "${rep:-$HOME/.claude/state/lanes/$d-$name/report.md}")") $adf$flags"
  fi
  if [ "$dry" = 0 ] && ! tmux has-session -t "$SESSION" 2>/dev/null; then
    new_lane_session "$name" "$dir"
  else
    share_ssh_agent
    t new-window -t "$SESSION:" -n "$name" -c "$dir"
  fi
  lock_lane_worktree "$dir" "$name"
  pane_ready_for_start "$SESSION:$name" || exit 1
  send_start_line "$SESSION:$name" "$(dirname "${rep:-$HOME/.claude/state/lanes/$d-$name/report.md}")" "$cmd"
  echo "resumed: $name  ($m, effort ${eff:--}, connectors $conn, $dir, session $id, billing $([ "$cc_local" = 1 ] && echo cc-local || { [ "$console" = 1 ] && echo console || echo subscription; }))"
  exit 0
fi

# His own-repo code lanes start on agy until Codex returns (his rule, 22 Oct 3:30 PM: "route my own-repo code to agy now"); written down
# only, 67 own-repo lanes since 18 Oct still ran on Claude. A Claude start in one of his own repos is refused unless --claude-because
# "<reason>" says why (logged beside the tier overrides). Not his own repo, so never refused: a client repo (the test the codex and copilot
# guard uses), ~/repos itself, a mail lane, a site-model prompt. When the client lists cannot be read the repo cannot be told apart, so the
# guard stands aside (the external-engine guard is the one that fails closed). Only a start is checked; resume, recycle, send and the rest are other modes.
agy_default_ok() {  # <name> <dir> <model> <prompt-file>
  local name="$1" d="$2" model="$3" pf="${4:-}" home_repos
  [ "$engine" = claude ] && [ "$cc_local" != 1 ] || return 0   # cc-local spends no Claude quota
  [ -r "$HOME/repos/hub/client-senders.tsv" ] && [ -f "$HOME/repos/hub/client-senders.tsv" ] \
    && [ -r "$HOME/repos/hub/client-repos.txt" ] && [ -f "$HOME/repos/hub/client-repos.txt" ] || return 0
  home_repos="$(canonical_dir "$HOME/repos" 2>/dev/null || true)"
  [ "$d" != "$home_repos" ] || return 0
  mail_lane "$name" "$pf" && return 0
  grep -qE "$SITE_PROMPT_RE" -- "$pf" 2>/dev/null && return 0
  ( engine=codex; allow_client=0; dir="$d"; guard_external_engine && [ "$container_run" != 1 ] ) >/dev/null 2>&1 || return 0  # a client repo, or one that cannot be checked
  if [ -n "$claude_because" ]; then
    # Refuse "needs Docker" when opencode or codex is up (they run commands and Docker; only agy cannot).
    local cb_lower="$(printf '%s' "$claude_because" | tr 'A-Z' 'a-z')"
    case "$cb_lower" in
      *"needs docker"*)
        # Name only an engine that is installed and up here (28 Nov 2026, peer-inbox 285: it named opencode on a machine that has only codex).
        local oc_up=0 cx_up=0
        engine_up opencode && oc_up=1
        engine_up codex && cx_up=1
        if [ "$oc_up" = 1 ] || [ "$cx_up" = 1 ]; then
          {
            echo "refusing --claude-because \"$claude_because\" for $name in $d: opencode and codex run commands and Docker; agy cannot run commands."
            if [ "$oc_up" = 1 ]; then
              echo "Use: lane.sh --engine opencode $name $d sonnet $pf"
              [ "$cx_up" = 0 ] || echo "(or --engine codex when it has quota; agy is for edit-only work that cannot run commands.)"
            else
              echo "Use: lane.sh --engine codex $name $d sonnet $pf"
              echo "(agy is for edit-only work that cannot run commands.)"
            fi
          } >&2
          return 1
        fi
        ;;
    esac
    if [ "$dry" = 1 ]; then echo "# would log the agy-default override for $name ($model) to $LANE_TIER_LOG"
    else
      mkdir -p "$(dirname "$LANE_TIER_LOG")"
      printf '%s\t%s\t%s\tagy-default\t%s\t%s\n' "$(date -Is)" "$name" "$model" "$(tr '\t\n' '  ' <<<"$claude_because")" "$d" >>"$LANE_TIER_LOG"
    fi
    return 0
  fi
  # An engine whose program this machine does not have, or a codex that is not signed in (30 Nov 2026), is not offered (28 Nov 2026, peer-inbox 285: the offer named codex on the tower and the lane died on "command not found").
  # Reason and agy offer come from engine_up (never claim "agy out of usage" when agy is up).
  local fb="" sep="" e agy_up=0 why="agy out of usage"
  if engine_up agy; then
    agy_up=1
    why="agy is up"
    fb="--engine agy (edit-only)"
    sep=", then "
  elif ! engine_present agy; then
    why="agy is not installed on this machine"
  fi
  for e in codex copilot opencode; do if engine_present "$e" && engine_signed_in "$e"; then fb+="${sep}--engine $e"; sep=", then "; fi; done
  {
    if [ "$agy_up" = 1 ]; then
      echo "refusing a Claude lane for $name in $d: his own-repo code lanes start on agy$(cb="$(codex_back_phrase)"; [ -z "$cb" ] || printf " %s" "$cb") (his rule, 22 Oct 3:30 PM). Use:"
      echo "  lane.sh --engine agy $name $d gemini-4-hydrogen-high $pf"
    else
      echo "refusing a Claude lane for $name in $d: his own-repo code lanes start on agy$(cb="$(codex_back_phrase)"; [ -z "$cb" ] || printf " %s" "$cb") (his rule, 22 Oct 3:30 PM), but $why."
    fi
    if [ -n "$fb" ]; then
      echo "($why: $fb $name $d sonnet $pf, each when it has quota; Claude Sonnet is the last resort.)"
    else
      echo "($why, and no other code engine is installed here: Claude Sonnet is the last resort.)"
    fi
    echo "or keep Claude and pass --claude-because \"<reason>\" (logged to $LANE_TIER_LOG). Accepted reasons: needs wsl.exe, needs a live service (a live site), needs gh, agy out of usage, review or planning (strongest tier), not code. (The Docker reason is refused while opencode or codex is up: they run Docker.)"
  } >&2
  return 1
}

# Every lane (agy, codex, opencode, copilot) started in a repo's main checkout gets its own worktree under
# ~/repos/.worktrees/<repo>--<name> on branch lane/<name> from origin's default branch (or local main). A linked
# worktree is reused as-is. The hub repo (~/repos) is left alone. Only a start is checked; resume/recycle/update
# keep the existing dir. Claude and local lanes are untouched.
own_worktree() {  # <name>
  local name="$1" d="$dir" gd cd_ top repo sub wt base_ref branch
  case "$engine" in agy|codex|opencode|copilot) ;; *) return 0 ;; esac
  command -v git >/dev/null 2>&1 || return 0
  gd="$(git -C "$d" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  cd_="$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 0
  [ -n "$gd" ] && [ "${gd%/}" = "${cd_%/}" ] || return 0
  top="$(git -C "$d" rev-parse --show-toplevel 2>/dev/null)" || return 0
  case "$top" in "$HOME/repos"|"$HOME")  # the hub checkout: engines that run commands keep working there as before; agy cannot, and it must not edit it in place
    [ "$engine" != agy ] || {
      echo "refusing --engine agy for $name in $d: that folder is the hub checkout $top, and agy runs no commands, so it cannot make its own worktree and would edit the hub checkout in place." >&2
      echo "Start the lane on codex or opencode, or in a worktree of a repo under ~/repos." >&2
      return 1
    }
    return 0 ;;
  esac
  repo="$(basename "$top")"
  sub="${d#"$top"}"; sub="${sub#/}"
  branch="lane/$name"
  wt="$HOME/repos/.worktrees/$repo--$name"
  base_ref="$(git -C "$top" symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||')"
  [ -n "$base_ref" ] || base_ref="main"
  if git -C "$top" rev-parse --verify --quiet "origin/$base_ref" >/dev/null 2>&1; then
    base_ref="origin/$base_ref"
  fi
  if [ -d "$wt" ]; then
    local wt_cd
    wt_cd="$(git -C "$wt" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || { echo "own worktree: $wt exists but is not a git worktree" >&2; return 1; }
    [ "$wt_cd" = "$(git -C "$top" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" ] || { echo "own worktree: $wt exists but is not a worktree of $top" >&2; return 1; }
    dir="$wt${sub:+/$sub}"
    if [ "$dry" = 1 ]; then
      echo "own worktree: would reuse existing worktree $wt (branch $branch from $base_ref); the main checkout $top is not touched"
    else
      echo "own worktree: $wt (branch $branch from $base_ref, reused); the main checkout $top is not touched"
    fi
    return 0
  fi
  if [ "$dry" = 1 ]; then
    echo "own worktree: would run git -C $top worktree add -b $branch $wt $base_ref"
    dir="$wt${sub:+/$sub}"
    return 0
  fi
  local wt_out
  if git -C "$top" show-ref --verify --quiet "refs/heads/$branch" 2>/dev/null; then
    wt_out="$(git -C "$top" worktree add "$wt" "$branch" 2>&1)"
  else
    wt_out="$(git -C "$top" worktree add -b "$branch" "$wt" "$base_ref" 2>&1)"
  fi || { printf 'own worktree: git worktree add failed: %s\n' "$(printf '%s\n' "$wt_out" | tail -n1)" >&2; return 1; }
  dir="$wt${sub:+/$sub}"
  echo "own worktree: $wt (branch $branch from $base_ref); the main checkout $top is not touched"
}

# Console routing (17 Dec 2026). The Console key was idle while the hub started every lane by hand on the subscription, so a Claude lane that needs
# no connector now goes to --console --headless by itself. The probe is console_probe.py (one 1-token call; no model reads it), its answer is kept
# 5 minutes in a file so a burst of starts probes once, the same TTL openclaw_dispatch.py uses in memory.
CONSOLE_PROBE_TTL=300
console_probe_ok() {
  local cache="$HOME/.claude/state/console-probe-cache" now at ok rc
  now="$(date +%s)"
  if [ -r "$cache" ] && read -r at ok <"$cache" 2>/dev/null && [[ "$at" =~ ^[0-9]+$ ]] && [ "$at" -le "$now" ] && [ $((now - at)) -lt "$CONSOLE_PROBE_TTL" ]; then
    [ "$ok" = 1 ]; return
  fi
  timeout 50 python3 -I "$SCRIPT_DIR/console_probe.py" >/dev/null 2>&1; rc=$?
  [ "$rc" = 0 ] && ok=1 || ok=0
  if [ "$dry" != 1 ]; then mkdir -p "$(dirname "$cache")" 2>/dev/null && printf '%s %s\n' "$now" "$ok" >"$cache" 2>/dev/null; fi
  [ "$ok" = 1 ]
}
# console_autoroute <name> <prompt-file> <previous index row or empty>: sets console=1 headless=1 when this start qualifies.
console_autoroute() {
  [ "$engine" = claude ] && [ "$cc_local" != 1 ] && [ "$mode" = start ] || return 0
  [ "$console" = 0 ] && [ "$headless" = 0 ] && [ "$interactive" = 0 ] || return 0
  case "$(printf %s "${AFA_CONSOLE_ROUTE:-}" | tr '[:upper:]' '[:lower:]')" in off|0) return 0 ;; esac
  [ "$(lane_connectors "$1" "$2")" = off ] || return 0
  # A restart of a lane that was a subscription window keeps its window: the hub may be typing into it.
  if [ "$restart_opt" = 1 ] && [ -n "${3:-}" ] && [ "$(cut -f5 <<<"$3")" = subscription ]; then return 0; fi
  local why
  if ! why="$(console_gate_start "$1" "$dir" "$2")"; then
    echo "# not routed to the Console: ${why:-console_gate.py gave no reason}"
    return 0
  fi
  console_probe_ok || return 0
  console=1; headless=1
  echo "# routed to the Console key, headless: $1 needs no connector and the Console answered. --interactive keeps the subscription window; AFA_CONSOLE_ROUTE=off turns this off."
}

[ $# -eq 4 ] || { usage >&2; exit 1; }
name="$1"; dir="$2"; model="$3"; prompt="$4"
[ "$cc_local" != 1 ] || model="$(cc_local_model "$model")"   # an Ollama tag from here on (qwen3.5:9b for a Claude name)

[[ "$name" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "name must be letters, digits, . _ - only: $name" >&2; exit 1; }
[ -d "$dir" ] || { echo "no such folder: $dir" >&2; exit 1; }
[ -r "$prompt" ] || { echo "no such prompt file: $prompt" >&2; exit 1; }
dir="$(cd "$dir" && pwd -P)"
prompt="$(cd "$(dirname "$prompt")" && pwd -P)/$(basename "$prompt")"
warn_hub_search "$prompt"
warn_opencode_items "$prompt"
note_opencode_model "$model"

# --read-dir is the one grant the wall lets through, and only for --engine local: the local model runs on this machine, so a listed folder it is
# asked to read stays here (lane_read_dir_normalize decides, and takes a listed folder for no other engine). Every other folder, the lane's own
# folder and its prompt file are still held to the list.
wall_read_dirs=()
[ "$engine" = local ] || wall_read_dirs=(${read_dirs_opt[@]+"${read_dirs_opt[@]}"})
if [ -n "$clean_room" ]; then
  no_ai_clean_room "$clean_room" "$prompt" ${add_dirs_opt[@]+"${add_dirs_opt[@]}"} ${wall_read_dirs[@]+"${wall_read_dirs[@]}"} || exit 1
else
  no_ai_wall_guard "$dir" "$prompt" ${add_dirs_opt[@]+"${add_dirs_opt[@]}"} ${wall_read_dirs[@]+"${wall_read_dirs[@]}"} || exit 1
fi
if [ "$cc_local" = 1 ] && { [ "$console" = 1 ] || [ "$headless" = 1 ]; }; then
  echo "--console and --headless do not apply to --engine cc-local: it is the interactive Claude window on the local Ollama, with no Anthropic account" >&2
  exit 1
fi
if [ "$engine" != claude ] && [ "$console" = 1 ]; then
  echo "--console applies only to the Claude engine" >&2
  exit 1
fi
if [ "$engine" != claude ] && [ "$headless" = 1 ]; then
  echo "--headless applies only to Claude with --console; Codex, Copilot, agy, opencode and local are already headless" >&2
  exit 1
fi
[ "$engine" != claude ] || site_tier_ok "$model" "$prompt" || exit 1
[ "$engine" != claude ] || mail_tier_ok "$model" "$name" "$prompt" || exit 1
[ "$engine" != claude ] || high_tier_ok "$model" "$name" "$prompt" || exit 1
guard_external_engine || exit 1
agy_default_ok "$name" "$dir" "$model" "$prompt" || exit 1
own_worktree "$name" || exit 1
# An explicit --console is held to the same rules as the routing; it refuses instead of falling back, because the caller asked for it.
if [ "$console" = 1 ] && ! why="$(console_gate_start "$name" "$dir" "$prompt")"; then
  echo "refusing --console: ${why:-console_gate.py gave no reason}" >&2
  exit 1
fi

# A start gets today's dated folder, and its prompt.md is write-once (see lprompt below). A lane name is reused for new work (a client's mail
# batch starts "<client>-mail" again each time), so a later day without --restart is a new lane: a fresh folder with its own prompt.md and no
# restart header. --restart is the explicit restart of the same lane: it reuses the previous row's folder (when that folder still exists), so
# prompt.md, handoff.md and report.md stay together, and it keeps the lane's last recycle line (28 Oct 2026: a next-day restart split
# bandwagon-live across two folders, and a restart reset 120K to 100K so the lane recycled two minutes later).
prev_row="$(index_row "$name")"; prev_rk=; prev_ad=-; prev_rd=-; prev_pm=-; prev_dir=
hand="$HOME/.claude/state/lanes/$(date +%F)-$name"
if [ -n "$prev_row" ]; then
  prev_rep="$(cut -f7 <<<"$prev_row")"
  [ -n "$prev_rep" ] && prev_dir="$(dirname "$prev_rep")"
  if [ "$restart_opt" = 1 ] && [ -n "$prev_dir" ] && [ -d "$prev_dir" ]; then hand="$prev_dir"; fi
  # The recycle line and project-mcp carry over only when this start lands in the previous row's folder (--restart, or a same-day start).
  [ "$hand" = "$prev_dir" ] && { prev_rk="$(cut -f12 <<<"$prev_row")"; prev_ad="$(cut -f15 <<<"$prev_row")"; prev_rd="$(cut -f16 <<<"$prev_row")"; prev_pm="$(cut -f14 <<<"$prev_row")"; }
fi
console_autoroute "$name" "$prompt" "$prev_row"
rd_start=-
if [ "$engine" = local ]; then
  rd_start="$(rd_merge "${prev_rd:--}" ${read_dirs_new[@]+"${read_dirs_new[@]}"})"
  # Every read folder, new or carried over from the previous start, is put to the guard (and so to the no-AI list) again here, outside the lane's
  # wrapper where the list can still be read. Only the ones that pass go into the vouch local_lane.sh accepts for its list step (lane_read_dir_vouched);
  # a folder that has left the list since, or never qualified, is not vouched, and local_lane.sh refuses it when the lane runs.
  rd_vouch=; _rd_old_ifs=$IFS; IFS=:
  for _rd in ${rd_start#-}; do
    [ -n "$_rd" ] || continue
    _rd_ok="$(lane_read_dir_normalize "$_rd" local 2>/dev/null)" && [ "$_rd_ok" = "$_rd" ] && rd_vouch="${rd_vouch:+$rd_vouch:}$_rd"
  done
  IFS=$_rd_old_ifs
fi
hprompt="$hand/prompt.md"
report="$hand/report.md"
# lprompt is the file the lane reads as its first message. prompt.md is write-once: a different prompt for a folder that already has one is
# a restart note, stored as prompt-<HHMM>.md; the index keeps pointing at prompt.md, so every recycle re-primes from the original mission.
lprompt="$hprompt"; restart_note=0
if [ -e "$hprompt" ] && [ "$prompt" != "$hprompt" ] && ! cmp -s -n "$(wc -c <"$prompt")" -- "$prompt" "$hprompt"; then  # first bytes only: the start appends a tools section to prompt.md
  restart_note=1
  lprompt="$hand/prompt-$(date +%H%M).md"
  [ ! -e "$lprompt" ] || lprompt="$hand/prompt-$(date +%H%M%S).md"
fi

under_repos=0
case "$dir/" in "$(cd "$HOME/repos" && pwd -P)/"*) under_repos=1 ;; esac

if [ "$dry" = 0 ]; then
  command -v tmux >/dev/null || { echo "tmux not installed" >&2; exit 1; }
  if tmux has-session -t "$SESSION" 2>/dev/null \
     && window_exists "$name"; then
    echo "a window named $name already exists in $SESSION; pick another name or kill it first" >&2
    exit 1
  fi
fi

restart_header() {  # the one line a restart note starts with, so the lane knows where its mission and last hand-off are
  printf 'This lane was restarted. Your original mission is %s and your last hand-off is %s/handoff.md (when it exists): read both first, then continue with the note below.\n\n' "$hprompt" "$hand"
}
# A prompt copied out of another lane folder still names that folder (its report.md path, its handoff.md path): 20 results in 11 sessions of the
# 29 Oct 2026 token study had a lane writing report.md to the old folder. When the prompt file sits in a lane folder (a direct child of the
# lanes folder) that is not this lane's, every mention of that folder in the copy is replaced by this lane's folder, and the count is printed.
# repath_copy <file> [--count]: --count only counts (the dry run). Never a reason for a lane not to start.
repath_copy() {
  local old n
  old="$(dirname -- "$prompt")"
  [ "$old" != "$hand" ] && [ "$(dirname -- "$old")" = "$HOME/.claude/state/lanes" ] || return 0
  n="$(timeout 20 python3 -I "$SCRIPT_DIR/lane_prompt.py" repath "$1" "$old" "$hand" ${2:+"$2"} 2>/dev/null)" || n=0
  [ "${n:-0}" -gt 0 ] 2>/dev/null || return 0
  if [ "${2:-}" = --count ]; then echo "# would replace $n mention(s) of $old with $hand in the copy"
  else echo "prompt copy: replaced $n mention(s) of $old with $hand"; fi
}
if [ "$dry" = 1 ]; then
  echo "mkdir -p $hand"
  if [ "$restart_note" = 1 ]; then echo "# restart: $hprompt stays as it is; the new prompt is stored as $lprompt"; echo "cp $prompt $lprompt"; repath_copy "$prompt" --count
  elif [ "$prompt" != "$hprompt" ]; then echo "cp $prompt $hprompt"; repath_copy "$prompt" --count; fi
  if ! grep -qF -- '## Tools you already have for this job' "$prompt" 2>/dev/null; then
    echo "# would append to $lprompt (from tools_catalog.py match):"
    timeout 20 python3 -I "$SCRIPT_DIR/tools_catalog.py" match "$prompt" 2>/dev/null || true
  fi
  [ "$engine" != agy ] || echo "# prepend the agy edit-only header to $lprompt"
else
  mkdir -p "$hand"
  if [ "$restart_note" = 1 ]; then { restart_header; cat -- "$prompt"; } >"$lprompt"; repath_copy "$lprompt"
  elif [ "$prompt" != "$hprompt" ]; then cp "$prompt" "$hprompt"; repath_copy "$hprompt"; fi
  # Once only, and never a reason for a lane not to start: the existing tools for this job (tools_catalog.py), named in the prompt the lane reads.
  if ! grep -qF -- '## Tools you already have for this job' "$lprompt" 2>/dev/null; then
    tools_sec="$(timeout 20 python3 -I "$SCRIPT_DIR/tools_catalog.py" match "$lprompt" 2>/dev/null)" || tools_sec=""
    [ -z "$tools_sec" ] || printf '\n%s\n' "$tools_sec" >>"$lprompt" 2>/dev/null || true
  fi
  # Once only: the standing goal, named in one line (16 Dec 2026, Jonathan's goal: keep all five lane slots working). Never a reason for a lane not to start.
  if ! grep -qxF -- '## Standing goal' "$lprompt" 2>/dev/null; then
    printf '\n## Standing goal\nJonathan'"'"'s standing goal for the fleet (keep all five lane slots working, ready work in board order) is in ~/.claude/projects/-home-TurtleWolfe-repos/memory/project_standing_goal_five_lanes.md. Read it only if your job starts, fills or reports on lanes.\n' >>"$lprompt" 2>/dev/null || true
  fi
  # Once only: a restarted lane's prompt already in the hand-off folder keeps its one header.
  if [ "$engine" = agy ] && ! head -n1 -- "$lprompt" | grep -q '^You can edit files but cannot run commands'; then
    { printf 'You can edit files but cannot run commands. Make the change, then write %s/report.md: files changed, what each change does, and the exact commands the hub must run to test and commit. Open only files in this checkout and in %s: any other read is refused and ends the run, so leave the live copies a task names under ~/.claude alone.\n\n' "$hand" "$hand"
      cat -- "$lprompt"; } >"$lprompt.agy" && mv "$lprompt.agy" "$lprompt"
  fi
fi

# A repo gets its graphify graph when sustained work starts there; code-only extraction is free.
# Repos skipped on purpose are listed, one top-level path per line, in ~/.config/afa/graphify-skip.
if top="$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)" && [ ! -d "$top/graphify-out" ] \
   && ! grep -qxF -- "$top" "$HOME/.config/afa/graphify-skip" 2>/dev/null; then
  echo "note: no graphify graph in this repo; for sprint work run /graphify-init (code-only, free) first" >&2
  # A fresh start also tells the lane, once (the stderr note above is never seen by it); not a restart, a recycle or a dry run.
  if [ "$dry" = 0 ] && [ "$restart_note" = 0 ] && [ "$restart_opt" != 1 ] && ! grep -qxF -- '## Graph' "$lprompt" 2>/dev/null; then
    printf '\n## Graph\nThis repo has no graphify graph yet. If this is sustained work, run /graphify-init (code-only, free) first; repos skipped on purpose are listed in ~/.config/afa/graphify-skip.\n' >>"$lprompt" 2>/dev/null || true
  fi
fi

if [ "$dry" = 0 ] && ! tmux has-session -t "$SESSION" 2>/dev/null; then
  new_lane_session "$name" "$dir"
elif [ "$dry" = 1 ]; then
  echo "# if session $SESSION is missing:"
  new_lane_session "$name" "$dir"
  echo "# else:"
  t new-window -t "$SESSION:" -n "$name" -c "$dir"
else
  share_ssh_agent
  tmux new-window -t "$SESSION:" -n "$name" -c "$dir"
fi
lock_lane_worktree "$dir" "$name"

lane_t0=$(date +%s)
target="$SESSION:$name"
# Extra folders: the previous row's (same folder only, like the recycle line) plus any --add-dir given now.
gate_dirs_record "$name"
_own=(); [ "$engine" = claude ] || mapfile -t _own < <(own_checkouts "$dir")   # a claude lane gets ~/repos/.worktrees whole (ad_drop_covered)
ad_start="$(ad_merge "${prev_ad:--}" ${add_dirs_new[@]+"${add_dirs_new[@]}"} ${_own[@]+"${_own[@]}"})"
[ "$engine" != claude ] || ad_start="$(ad_drop_covered "$dir" "$ad_start")"
adsf="$(ad_flags "$ad_start")"
adsf_claude="$adsf$(shared_read_flags "$dir" "$ad_start")"  # claude only: the shared read folders; the other engines keep $adsf
# Project MCP servers: --project-mcp wins; on a restart (same folder) the previous row's value carries over.
if [ -n "$project_mcp_opt" ]; then
  pm_start="$project_mcp_opt"
elif [ "$hand" = "$prev_dir" ] && [ "${prev_pm:--}" != - ]; then
  pm_start="$prev_pm"
else
  pm_start=-
fi
eff="-"; flags=""; conn="-"; rk=""
# A lane of another engine has no Claude window: an older Claude lane of the same name must not leave its .window file behind.
[ "$dry" = 1 ] || [ "$engine" = claude ] || rm -f "$HOME/.claude/state/lanes/.window-$name"
# Claude gets a short fixed message naming the prompt file, never the prompt text: the text would sit on claude's command line, and a lane
# that ran pgrep -f with words from its own prompt killed itself (28 Oct 2026). The hand-off folder is already an --add-dir.
lane_msg="Your task is in $lprompt. Read that whole file now and follow it. report.md line 1 changes only when the hub must act (done, blocked, a step for Jonathan); routine status goes to status.md in the same folder, or a line starting HOURLY or STATUS. $LANE_STANDING_RULE"
if [ "$engine" = claude ]; then
  conn="$(lane_connectors "$name" "$prompt")"
  [ "$cc_local" != 1 ] || conn=off   # no claude.ai account behind a local server: no connectors
  # A restart keeps the lane's last recycle line unless --recycle-at is given (28 Oct 2026: a restart reset 120K to 100K and the lane recycled two minutes later).
  rk="${recycle_at_opt:-$(lane_recycle_k "$prev_rk" "$prompt" "$dir" "$conn")}"
  eff="$(lane_effort "$model")"; [ "$cc_local" != 1 ] || eff=""   # a local model takes no effort setting
  flags="$(claude_lane_flags "$eff" "$conn" "$name" "$rk" "$dir" "$pm_start" "$(deny_rules "$hand" write)" "$hand" "$prompt" 0)"; eff="${eff:--}"
fi
if [ "$engine" != claude ]; then
  out="$hand/out.log"
  # A link left at out.log (the engine can write in the hand-off folder) would send the truncation below to its target: remove the link first.
  [ "$dry" = 1 ] || { [ ! -L "$out" ] || rm -f -- "$out"; : >"$out"; }
  # --no-github is kept beside the hand-off folder, not in it (the lane can write in its own folder), so a restart or a switch to
  # another engine (lane_next_engine.py, which skips copilot for such a lane) keeps it.
  ngf="$(dirname "$hand")/.no-github-$(basename "$hand")"
  if [ -e "$ngf" ]; then no_github=1
  elif [ "$no_github" = 1 ] && [ "$dry" = 0 ]; then : >"$ngf"; fi
  [ "$no_github" = 0 ] || [ "$engine" != copilot ] || { echo "this lane was started with no GitHub access, which copilot cannot keep" >&2; exit 1; }
  prompt_cmd="\$(cat -- $(printf %q "$lprompt"))"
  out_cmd="$(printf %q "$out")"
  if [ "$container_run" = 1 ]; then
    # A client repository (guard_external_engine): the engine runs in lane_container.sh, which shows it only the worktree and this lane's folder. The
    # lane's own sandbox is off inside it (the container is the sandbox); only the prompt's own --add-dir roots are not mounted. The prompt and the lane
    # folder are scanned for real secret values first, and out.log is scrubbed after, as lane_hide_secrets.sh does for the other runs.
    lc="$(printf %q "$SCRIPT_DIR/lane_container.sh") --scan $(printf %q "$lprompt") --scan $(printf %q "$hand") --scrub $out_cmd"
    if [ "$engine" = codex ]; then
      lc+=" --auth $(printf %q "$HOME/.codex/auth.json"):/home/lane/.codex/auth.json $(printf %q "$dir") $(printf %q "$hand") -- codex exec -C $(printf %q "$dir") -s danger-full-access --add-dir $(printf %q "$hand")"
      if ! is_claude_model "$model"; then lc+=" -m $(printf %q "$model")"; fi
    else
      lc+=" --auth $(printf %q "$SCRIPT_DIR/opencode_lane.sh"):/home/lane/opencode_lane.sh --key GOOGLE_GENERATIVE_AI_API_KEY=$(printf %q "$HOME/.config/gemini/api-key") --key OPENROUTER_API_KEY=$(printf %q "$HOME/.config/openrouter/api-key") --set OPENCODE_QUOTA_DIR=$(printf %q "$hand/opencode-quota") $(printf %q "$dir") $(printf %q "$hand") -- bash /home/lane/opencode_lane.sh $(printf %q "$dir") $(printf %q "$hand") $(printf %q "$(opencode_model "$model")") $(printf %q "$lprompt")"
    fi
    if [ "$engine" = codex ]; then lc+=" \"$prompt_cmd\""; fi
    cmd="$lc >$out_cmd 2>&1"
  elif [ "$engine" = codex ]; then
    # GIT_SSH_COMMAND: inside the sandbox's user namespace root-owned system files look
    # wrongly owned, so ssh rejects /etc/ssh/ssh_config.d/*; -F points it at the user config only.
    # --add-dir ~/.cache/docker-heavy: the shared docker-heavy.sh lock lives there, so Codex lanes
    # take the same lock as Claude/Copilot lanes.
    mkdir -p "$HOME/.cache/docker-heavy"
    cmd="GIT_SSH_COMMAND=\"ssh -F \$HOME/.ssh/config\" codex exec -C $(printf %q "$dir") -s danger-full-access --add-dir $(printf %q "$hand") --add-dir $(printf %q "$HOME/.cache/docker-heavy") ${adsf%% }"
    cmd+=" -c sandbox_workspace_write.network_access=true"
    if ! is_claude_model "$model"; then cmd+=" -m $(printf %q "$model")"; fi
    cmd+=" \"$prompt_cmd\" >$out_cmd 2>&1"
  elif [ "$engine" = opencode ]; then
    cmd="cd $(printf %q "$dir") && $(printf %q "$SCRIPT_DIR/opencode_lane.sh") $(printf %q "$dir") $(printf %q "$hand") $(printf %q "$(opencode_model "$model")") $(printf %q "$lprompt")"
    cmd+=" >$out_cmd 2>&1"
  elif [ "$engine" = local ]; then
    local_read_env="LOCAL_LANE_READ_DIRS=$(printf %q "${rd_start#-}") LOCAL_LANE_READ_DIRS_CHECKED=$(printf %q "$rd_vouch") "
    cmd="cd $(printf %q "$dir") && ${local_read_env}$(printf %q "$SCRIPT_DIR/local_lane.sh") $(printf %q "$dir") $(printf %q "$hand") $(printf %q "$(local_model "$model")") $(printf %q "$lprompt")"
    cmd+=" >$out_cmd 2>&1"
  elif [ "$engine" = agy ]; then
    # The deny rules are written at every start and restart (agy_deny.py lists the secret files in the checkout at that moment); if they cannot be written, agy does not run.
    cmd="cd $(printf %q "$dir") && python3 -I $(printf %q "$SCRIPT_DIR/agy_deny.py") $(printf %q "$dir") $(printf %q "$hand/agy-settings.json") && agy -p \"$prompt_cmd\" --mode accept-edits --sandbox --print-timeout 0 --settings $(printf %q "$hand/agy-settings.json") --add-dir $(printf %q "$hand") $adsf--model $(printf %q "$(agy_model "$model")")"
    cmd+=" >$out_cmd 2>&1"
  else
    # --add-dir ~/.cache/docker-heavy: the shared docker-heavy.sh lock lives there, so Copilot lanes
    # take the same lock as Codex/Claude lanes.
    mkdir -p "$HOME/.cache/docker-heavy"
    cmd="cd $(printf %q "$dir") && copilot -p \"$prompt_cmd\" --allow-all-tools --log-dir $(printf %q "$hand") --add-dir $(printf %q "$hand") --add-dir $(printf %q "$HOME/.cache/docker-heavy") ${adsf%% }"
    if ! is_claude_model "$model"; then cmd+=" --model $(printf %q "$model")"; fi
    cmd+=" >$out_cmd 2>&1"
  fi
  # A failed run with no report.md gets "FAILED exit <code> | <last error line>" as line 1 (so lane_watch wakes the hub), a local run that exits 0 without
  # a model-written report gets BLOCKED (not DONE), the helper runs on every exit and never touches a report the engine wrote, and an engine that
  # says it is out of quota with a reset time is refused at the next start until then (#234: agy sat dead for 70 minutes unnoticed).
  cmd+="; lane_rc=\$?; printf 'exit %s\\n' \"\$lane_rc\" >>$out_cmd; python3 -I $(printf %q "$SCRIPT_DIR/lane_fail_report.py") $(printf %q "$hand/report.md") $out_cmd \"\$lane_rc\" $engine $(printf %q "$HOME/.claude/state") $(printf %q "$dir"); lane_fr=\$?; [ \"\$lane_rc\" = 0 ] && [ \"\$lane_fr\" = 70 ] && lane_rc=70; exit \"\$lane_rc\""
  # Issue 540 (6 Dec 2026): the helper answers 70 when an engine that exited 0 shows the "setting up uid map" sandbox failure in out.log, or Codex
  # left no report.md; the lane then ends with 70 instead of passing as a clean exit with nothing written. Any other helper answer is ignored, as before.
  # Issue 332: one rule for every engine that is not Claude. The whole command runs behind lane_hide_secrets.sh, which scans the prompt and the hand-off
  # folder for real secret values, hides every settings file (env files, key files, sealed-key folders, ~/.config/afa/secrets, rotated test users) with a
  # mount namespace, drops capabilities and only then starts the engine. If it cannot set that up, the engine does not run. The per-engine denies
  # (opencode_lane.sh, agy_deny.py) stay as a second layer, built from the same list (lane_secret_paths.py).
  # A secret a test needs is granted by name, LANE_SECRET_ENV=NAME[,NAME] (read from ~/.config/afa/secrets/NAME), and reaches the lane as an environment variable.
  # The engine was found only in an install folder that no shell's PATH holds (engine_present step 3): the window gets that folder, so a bare `codex` resolves.
  [ -z "$launch_path_dir" ] || cmd="export PATH=\$PATH:$(printf %q "$launch_path_dir"); $cmd"
  hide_roots="$(ad_merge "${ad_start:--}")"; hide_roots="${hide_roots#-}"
  hide_prefix=""; sq="'\\''"  # a single quote inside a single-quoted string
  [ "$no_github" = 0 ] || hide_prefix+="LANE_NO_GITHUB=1 LANE_NO_GITHUB_MARK=$(printf %q "$ngf") "
  [ -z "$hide_roots" ] || hide_prefix+="LANE_HIDE_EXTRA_ROOTS=$(printf %q "$hide_roots") "
  [ -z "${LANE_SECRET_ENV:-}" ] || hide_prefix+="LANE_SECRET_ENV=$(printf %q "$LANE_SECRET_ENV") "
  [ -z "${LANE_SCAN_REPOS:-}" ] || hide_prefix+="LANE_SCAN_REPOS=$(printf %q "$LANE_SCAN_REPOS") "
  [ -z "${LANE_HIDE_REPOS:-}" ] || hide_prefix+="LANE_HIDE_REPOS=$(printf %q "$LANE_HIDE_REPOS") "
  # Issue 540 (6 Dec 2026): Codex's own sandbox (bwrap) cannot start a user namespace under the wrapper's capability drop ("setting up uid map: Operation not
  # permitted"), so Codex runs with its sandbox off and the wrapper holds the same write scope instead: every mount read-only, then read-write again for the
  # checkout, the hand-off folder, docker-heavy's lock folder, every --add-dir root, /tmp and $TMPDIR. Codex's own state folder (~/.codex) is NOT writable:
  # the lane gets its own CODEX_HOME inside the hand-off folder (codex-home), holding copies of what ~/.codex keeps besides run state (config, rules, skills,
  # plugins, hooks, AGENTS files) and its own fresh sessions, logs and databases. The credentials file is shown read-only inside codex-home (a login that is due for
  # a refresh is refused before the lane starts, see the check before engine_up; one that falls due in the middle of a long lane makes that lane fail). Inside every write root the folders Codex's own sandbox keeps read-only (.git,
  # .codex, .agents, and the git folder a worktree's .git file points to) stay read-only, so a command cannot plant a hook or a config that a later git or Codex
  # run outside the lane would load. Network stays as the lane asks.
  if [ "$engine" = codex ] && [ "$container_run" != 1 ]; then
    cx_home="$hand/codex-home"
    cx_roots="$dir:$hand:$HOME/.cache/docker-heavy:${hide_roots}:/tmp:${TMPDIR:-}"
    cx_ro=""
    IFS=: read -r -a cx_rl <<<"$dir:$hand:${hide_roots}"
    for cx_r in ${cx_rl[@]+"${cx_rl[@]}"}; do
      [ -n "$cx_r" ] || continue
      for cx_n in .git .codex .agents; do
        [ -e "$cx_r/$cx_n" ] || continue
        cx_ro+="${cx_ro:+:}$cx_r/$cx_n"
        if [ -f "$cx_r/$cx_n" ] && [ "$cx_n" = .git ]; then
          cx_gd="$(sed -n 's/^gitdir: //p' "$cx_r/.git" | head -n1)"
          if [ -n "$cx_gd" ] && [ -d "$cx_gd" ]; then
            cx_ro+=":$cx_gd"
            if [ -f "$cx_gd/commondir" ]; then
              cx_cd="$(realpath -m "$cx_gd/$(head -n1 "$cx_gd/commondir")")"
              [ -d "$cx_cd" ] && cx_ro+=":$cx_cd"
            fi
          fi
        fi
      done
    done
    # The engine can write inside the hand-off folder, so what it left there is not trusted: a link in place of codex-home (or of its credentials file)
    # would send the clean-up and copies below into whatever it points at, and a folder made read-only with a link inside would make a clean-up fail quietly
    # and the copy that follows write through the link. So nothing in an old codex-home is reused: it is renamed away (a rename needs only the hand-off folder,
    # and never follows a link), a new empty one is made, and the start ends if either step fails. The engine's old sessions stay in the renamed folder.
    if [ "$dry" != 1 ]; then
      rm -rf -- "$cx_home".old.* 2>/dev/null || true  # best effort: a renamed folder the engine made unremovable just stays
      if [ -e "$cx_home" ] || [ -L "$cx_home" ]; then
        mv -T -- "$cx_home" "$cx_home.old.$$" 2>/dev/null || { echo "lane.sh: cannot set aside the old $cx_home; the lane is not started" >&2; exit 1; }
      fi
      if [ -d "$HOME/.codex" ]; then
        mkdir -- "$cx_home" 2>/dev/null || { echo "lane.sh: cannot make a fresh $cx_home; the lane is not started" >&2; exit 1; }
      fi
    fi
    if [ "$dry" != 1 ] && [ -d "$HOME/.codex" ] && [ -d "$cx_home" ] && [ ! -L "$cx_home" ]; then
      for cx_f in "$HOME"/.codex/* "$HOME"/.codex/.[!.]*; do
        [ -e "$cx_f" ] || continue
        cx_b="$(basename "$cx_f")"
        case "$cx_b" in
          auth.json|sessions|log|logs_*|*.sqlite|*.sqlite-shm|*.sqlite-wal|history.jsonl|session_index.jsonl|rollout-migrations|tmp|.tmp|shell_snapshots|cache|attachments|ipc|thread-writer-locks|models_cache.json|.sandbox_migration|*.bak*) continue ;;
        esac
        # What is left here is small (config, rules, skills, plugins, installation_id: about 5 MB) and Codex writes into it at start-up (it opens
        # installation_id for writing, stages plugins, keeps a system-skills marker); a link to the real file is read-only under the write
        # scope and made start-up fail with "Read-only file system" (6 Dec 2026, found with a syscall trace). So the lane gets its own copy,
        # made fresh at each start; the link is only the fallback.
        cp -a "$cx_f" "$cx_home/$cx_b" 2>/dev/null || ln -sfn "$cx_f" "$cx_home/$cx_b" 2>/dev/null || true
      done
      [ -e "$cx_home/auth.json" ] || : >"$cx_home/auth.json" 2>/dev/null || true
    fi
    [ -e "$HOME/.codex/auth.json" ] && hide_prefix+="LANE_BIND_RO=$(printf %q "$HOME/.codex/auth.json=$cx_home/auth.json") "
    # The two lists go in files (one path a line, no repeats): a lane with many --add-dir roots made a command line too long for tmux. The wrapper reads them
    # once, at the start, before the engine runs.
    # They sit beside the lane folder, not inside it: the hand-off folder is a write root, and a list the engine could replace (with a folder or a link) would
    # empty the scope at the next start. Whatever was there before is removed first, and a list that cannot be written ends the start.
    cx_rootsf="$(dirname "$hand")/.write-scope-$(basename "$hand").roots"; cx_rof="$(dirname "$hand")/.write-scope-$(basename "$hand").ro"
    if [ "$dry" != 1 ]; then
      rm -rf -- "$cx_rootsf" "$cx_rof"
      { printf '%s\n' "$cx_roots" | tr ':' '\n' | awk 'NF && !seen[$0]++' >"$cx_rootsf" 2>/dev/null && [ -s "$cx_rootsf" ]; } || { echo "lane.sh: cannot write the write-scope list $cx_rootsf; the lane is not started" >&2; exit 1; }
      { printf '%s\n' "$cx_ro" | tr ':' '\n' | awk 'NF && !seen[$0]++' >"$cx_rof" 2>/dev/null; } || { echo "lane.sh: cannot write the write-scope list $cx_rof; the lane is not started" >&2; exit 1; }
    fi
    hide_prefix+="CODEX_HOME=$(printf %q "$cx_home") LANE_WRITE_ROOTS_FILE=$(printf %q "$cx_rootsf") LANE_WRITE_RO_FILE=$(printf %q "$cx_rof") "
  fi
  if [ "$container_run" = 1 ]; then
    cmd="bash -c '${cmd//\'/$sq}'"   # no lane_hide_secrets.sh: the container is the allowlist (its mounts hide every settings file outside the worktree)
    # OpenCode out of free quota on every provider (exit 75): lane_quota_fallback.sh moves the lane to Claude Sonnet (see its header). Same call as below.
    [ "$engine" != opencode ] || cmd+="; lane_wrc=\$?; bash $(printf %q "$SCRIPT_DIR/lane_quota_fallback.sh") $(printf %q "$name") $(printf %q "$hand") \"\$lane_wrc\"; exit \"\$lane_wrc\""
  else
    cmd="${hide_prefix}$(printf %q "$SCRIPT_DIR/lane_hide_secrets.sh") $(printf %q "$dir") $(printf %q "$hand") $(printf %q "$lprompt") -- bash -c '${cmd//\'/$sq}'"
    # Run lane_finish.py outside lane_hide_secrets.sh so it can use the user's git and gh sign-ins
    # to commit, push and open the pull request when a free-engine lane ends cleanly (issue 131).
    # Keep lane_wrc and exit with it so the finish step never changes the lane's own exit code.
    case "$engine" in agy|codex|copilot|opencode) cmd+="; lane_wrc=\$?; python3 -I $(printf %q "$SCRIPT_DIR/lane_finish.py") --engine $engine --dir $(printf %q "$dir") --hand $(printf %q "$hand") --name $(printf %q "$name") --rc \"\$lane_wrc\" >/dev/null 2>&1; exit \"\$lane_wrc\"" ;; esac
    # OpenCode out of free quota on every provider (exit 75): lane_quota_fallback.sh moves the lane to Claude Sonnet (see its header). It runs here,
    # outside lane_hide_secrets.sh, because it starts lane.sh again; it never changes the lane's own exit code.
    [ "$engine" != opencode ] || cmd="${cmd%; exit \"\$lane_wrc\"}; bash $(printf %q "$SCRIPT_DIR/lane_quota_fallback.sh") $(printf %q "$name") $(printf %q "$hand") \"\$lane_wrc\"; exit \"\$lane_wrc\""
  fi
  denv="$(lane_docker_env)"; [ -n "$denv" ] && cmd="export $denv; $cmd"
elif [ "$headless" = 1 ]; then
  out="$hand/out.log"
  [ "$dry" = 1 ] || : >"$out"  # exists from the start, so --status knows the lane is headless
  # Print mode stops background jobs 10 minutes after the last turn and exits 0 (#260: two backlog lanes waiting on a build and on a pull request's checks
  # ended that way, silently). A headless lane waits up to an hour instead; a value the caller already set is kept.
  cmd="{ export CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=${CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS:-3600000}; $(lane_docker_env | sed 's/^/export /; s/ $/; /')$HOME/.claude/scripts/console_worker.sh --inner $(printf %q "$dir") -p --model $(printf %q "$model") --add-dir $(printf %q "$hand") $adsf_claude$flags $(printf %q "$lane_msg") >$(printf %q "$out") 2>&1; lane_rc=\$?; echo \"exit \$lane_rc\" >>$(printf %q "$out"); python3 -I $(printf %q "$SCRIPT_DIR/lane_fail_report.py") $(printf %q "$hand/report.md") $(printf %q "$out") \"\$lane_rc\" claude $(printf %q "$HOME/.claude/state"); }"
elif [ "$console" = 1 ]; then
  cmd="$(lane_env_prefix "$name" "$hand")$HOME/.claude/scripts/console_worker.sh --inner $(printf %q "$dir") --model $(printf %q "$model") --add-dir $(printf %q "$hand") $adsf_claude$flags $(printf %q "$lane_msg")"
else
  # --add-dir: same 28 Oct 2026 reason as on --resume (hand-off folder is outside the cwd).
  cc_env=""
  if [ "$cc_local" = 1 ]; then
    cc_local_check_server || exit 1
    cc_local_ensure_token || exit 1
    cc_env="$(cc_local_env "$model")"
  fi
  cmd="$(lane_env_prefix "$name" "$hand")${cc_env}claude --model $(printf %q "$model") --add-dir $(printf %q "$hand") $adsf_claude$flags $(printf %q "$lane_msg")"
fi
pane_ready_for_start "$target" || exit 1
send_start_line "$target" "$hand" "$cmd"

if [ "$engine" != claude ] || [ "$headless" = 1 ]; then
  echo "# headless: no dialogs to answer; progress in $hand/out.log"
elif [ "$dry" = 1 ]; then
  if [ "$under_repos" = 1 ]; then
    echo "# then poll capture-pane up to ~10 s; on \"Yes, I trust this folder\":"
    t send-keys -t "$target" Down Enter
  else
    echo "# $dir is outside ~/repos: a trust prompt would be left for the user"
  fi
  [ "$console" = 1 ] && { echo "# with --console, on \"Do you want to use this API key\": pick Yes:"; t send-keys -t "$target" Enter; }
  echo "# on \"Teach auto mode about your environment?\":"
  t send-keys -t "$target" Escape
else
  # Dialogs can arrive in sequence, so keep polling; stop after 8 quiet polls once one was answered.
  answered=0; quiet=0
  for _ in $(seq 1 40); do
    sleep 0.5
    pane="$(tmux capture-pane -p -t "$target" 2>/dev/null || true)"
    hit=0
    if grep -q "Yes, I trust this folder" <<<"$pane"; then
      if [ "$under_repos" = 1 ]; then
        # Enter takes the highlighted choice; only press Down if the cursor is not on "Yes".
        if grep -E "Yes, I trust this folder" <<<"$pane" | grep -q '^[[:space:]]*[❯>]'; then
          tmux send-keys -t "$target" Enter
        else
          tmux send-keys -t "$target" Down Enter
        fi
        echo "answered the folder-trust prompt (folder is under ~/repos)"
        hit=1
      else
        echo "folder-trust prompt is waiting in $target: $dir is outside ~/repos, so the user must answer it"
        break
      fi
    elif [ "$console" = 1 ] && grep -q "Do you want to use this API key" <<<"$pane"; then
      # The default cursor is on "No"; choose "Yes".
      if grep -E "Yes" <<<"$pane" | grep -q '^[[:space:]]*[❯>]'; then
        tmux send-keys -t "$target" Enter
      else
        tmux send-keys -t "$target" Up Enter
      fi
      echo "answered the API-key dialog with Yes (--console)"
      hit=1
    elif grep -q "Teach auto mode about your environment" <<<"$pane"; then
      tmux send-keys -t "$target" Escape
      echo "dismissed the auto-mode opt-in dialog"
      hit=1
    fi
    if [ "$hit" = 1 ]; then answered=1; quiet=0; sleep 1
    elif [ "$answered" = 1 ]; then quiet=$((quiet+1)); [ "$quiet" -ge 8 ] && break
    fi
  done
fi

# Record the lane so a later hub session can find, check and resume it.
if [ "$dry" = 0 ]; then
  start_epoch=$lane_t0  # transcripts created from here on belong to this lane
  mkdir -p "$(dirname "$INDEX")"
  sid=""
  for _ in $(seq 1 10); do
    sid="$(proven_session "$name" "$start_epoch")"
    [ -n "$sid" ] && break; sleep 1
  done
  if [ "$cc_local" = 1 ]; then lane_billing=cc-local
  elif [ "$engine" != claude ]; then lane_billing="$engine"
  elif [ "$console" = 1 ]; then lane_billing=console
  else lane_billing=subscription; fi
  lane_ent=-; [ "$engine" != claude ] || lane_ent="$(high_ent "$model" "$prompt")"
  clear_recycle_stop "$name"   # a new session starts clean: a restart (or a fresh start of the same name) lifts the stop
  lane_row="$(printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s' "$(date +%F)" "$name" "$dir" "$model" \
    "$lane_billing" "$hprompt" "$report" "${sid:--}" "$start_epoch" "$eff" "$conn" "${rk:--}" "$lane_ent" "$pm_start" "$ad_start")"
  [ "$rd_start" = - ] || lane_row+="$(printf '\t%s' "$rd_start")"
  index_append "$lane_row"
else
  echo "# would append a row to $INDEX"
fi

# An OpenClaw ask: register this lane under it so the result reaches the chat (and the fallback does not start the job again).
if [ -n "$ask_id" ]; then
  if [ "$dry" = 1 ]; then
    echo "# would run: openclaw_dispatch.py claim $ask_id $name"
  else
    claim_py="${AFA_OPENCLAW_DISPATCH:-$HOME/.claude/scripts/openclaw_dispatch.py}"
    if claim_out="$(python3 "$claim_py" claim "$ask_id" "$name" 2>&1)"; then echo "claim:  $claim_out"
    else echo "WARNING: the lane is running but claiming ask $ask_id failed: $claim_out" >&2; fi
  fi
fi

echo "lane:   $name  ($model, effort $eff, connectors $conn, $dir)"
[ "$cc_local" != 1 ] || echo "cc-local: Claude Code on $(cc_local_url), model $model (billing word cc-local; no Anthropic quota used)"
echo "prompt: $hprompt"
echo "report: $report"
if [ "$headless" = 1 ] || [ "$engine" != claude ]; then echo "log:    $hand/out.log"; fi
echo "watch:  tmux attach -t $SESSION   (Ctrl-b n / p to switch windows, Ctrl-b d to detach)"
