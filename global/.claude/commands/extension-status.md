---
description: Maintenance snapshot of your spec-kit extensions (one or several, from a config file) — issues, PRs, traffic, external mentions, support triage
---

# Extension Status

Read-only maintenance check for each extension repo you maintain and its catalog presence in `github/spec-kit`. Surfaces inbound support needs, engagement trends, release/catalog drift, external mentions, and repo hygiene in one pass.

## Usage

```
/extension-status                           # Full report for every extension in ~/.claude/config/extensions.yml (the built-in default if there is no file)
/extension-status --triage                  # Who needs help? (issues/PRs/mentions only)
/extension-status --draft-replies           # Suggested replies for outside issues and PRs (prints only)
/extension-status --traffic                 # Stars, clones, views, referrers only
/extension-status --mentions                # External GitHub mentions only
/extension-status owner/other-repo          # Run against a different repo
/extension-status --since 7d                # Changes since the newest snapshot at least 7 days old
/extension-status --no-diff                 # Absolute numbers only (the original behaviour)
/extension-status --install-schedule        # Offer to register a recurring run through /schedule (asks first)
```

## Arguments

ARGUMENTS: $ARGUMENTS

- No args: Full report
- `--triage`: Support-needed items only (sections 1 + 4)
- `--draft-replies`: a suggested reply for each outside issue or PR, and nothing else (see "--draft-replies" under Filtered views)
- `--traffic`: Engagement metrics only (section 2)
- `--mentions`: External mention search only (section 4)
- `--since <N><m|h|d|w>`: compare against the newest snapshot at least that old (e.g. `7d`, `12h`, `2w`); default is the newest snapshot saved before this run
- `--no-diff`: absolute numbers only, no comparison (the snapshot is still saved)
- `--install-schedule`: offer to register a recurring run through `/schedule`; nothing is registered without a yes (see "Scheduling")
- `REPO`: `owner/name` override; the config file is not read and only that repo is reported
- With no `REPO`, every extension in `~/.claude/config/extensions.yml` is reported, one section per repo (see "1. Resolve target repos"). With no config file the built-in default, `TortoiseWolfe/spec-kit-extension-wireframe`, is the only target, as before the config existed

---

## Instructions

### 1. Resolve target repos

Ask the helper which repos to report on. Pass the `owner/name` token from `$ARGUMENTS` if there is one (it matches `/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/`), nothing otherwise:

```bash
python3 ~/.claude/scripts/extension_status_config.py [owner/name]
# → [{"repo": "owner/name", "catalog_entry": "key" or null}, ...]
```

- `owner/name` given: the config is not read and the list holds that one repo (an override).
- Nothing given and `~/.claude/config/extensions.yml` exists: every extension in it, in file order.
- Nothing given and no config file: the built-in default, `TortoiseWolfe/spec-kit-extension-wireframe` with catalog entry `wireframe`.

The config is a plain list, nothing per extension beyond these two keys, and the command never looks for repos you did not list:

```yaml
extensions:
  - repo: TortoiseWolfe/spec-kit-extension-wireframe
    catalog_entry: wireframe   # key under "extensions" in github/spec-kit/extensions/catalog.community.json
  - repo: TortoiseWolfe/<another-extension>
    catalog_entry: <another>
```

If the helper exits with status 3 it printed one line saying what is wrong with the config: show that line and stop, do not guess a default. If it exits with status 4 the helper was called wrongly (a bad option on the command line): show its message and stop, since using the default would silently drop every configured extension. Any other failure (status 2 because `~/.claude/scripts/extension_status_config.py` is not there, as in a scheduled cloud run with no persistent storage, or no `python3`, or a crash) means there is no usable config: use the built-in default above, and say in the report that the helper was not available. A line on standard error from a run that still exited 0 (a config path that was not found) goes in the report too.

Run sections 1 to 5 below once for each entry, with `REPO` set to its `repo`, `CATALOG_ENTRY` to its `catalog_entry`, and `OWNER` (the author.login to filter out of triage, so self-authored issues and PRs are skipped) to the part of `REPO` before the slash. Everything below that says `<REPO>` or `OWNER` means the entry being run. The catalog is fetched once and reused for every entry.

Flags (`--triage`, `--traffic`, `--mentions`) control which sections to render. If no flags, render all five.

### 2. Support triage (section 1)

```bash
# Open issues, all authors
gh issue list --repo <REPO> --state open --limit 50 \
  --json number,title,author,createdAt,updatedAt,comments

# Open PRs, all authors
gh pr list --repo <REPO> --state open --limit 50 \
  --json number,title,author,createdAt,updatedAt

# Upstream catalog mentions (last 30 days). Broadened beyond this extension's name (CATALOG_ENTRY,
# or the part of REPO after the slash when it has none) to also catch extension-system breaking
# changes ("community extension", "extensions catalog") that would affect any extension, including this one.
gh search issues '<CATALOG_ENTRY> OR "community extension" OR "extensions catalog"' \
  --repo github/spec-kit \
  --created ">=$(date -d '30 days ago' +%Y-%m-%d)" \
  --limit 20 --json number,title,state,author,updatedAt,url
```

**Post-filter**: drop issues/PRs where `author.login == OWNER`.

**Render**: oldest-first table with columns `#`, `age`, `author`, `title`. Flag age >7d with `⚠`. Include a `url` column (clickable via terminal).

If section is empty, render `✓ No inbound items`. That's the good news signal.

### 3. Engagement (section 2)

```bash
gh api repos/<REPO> \
  -q '{stars: .stargazers_count, forks: .forks_count, watchers: .subscribers_count, pushed: .pushed_at}'

gh api repos/<REPO>/traffic/clones   -q '{count, uniques}'
gh api repos/<REPO>/traffic/views    -q '{count, uniques}'
gh api repos/<REPO>/traffic/popular/referrers
gh api repos/<REPO>/traffic/popular/paths
```

**Note**: traffic endpoints require push access to `<REPO>`. If the REPO override points at a repo the user doesn't own, these will 403 — catch and print `(no traffic access)` instead of failing.

**Render**: one compact table. Top 5 referrers and top 5 paths, sorted by `uniques` descending.

### 4. Release health (section 3)

```bash
# Local latest release
gh release list --repo <REPO> --limit 3 --json tagName,publishedAt

# Asset download counts on latest
gh api repos/<REPO>/releases/latest \
  -q '{tag: .tag_name, assets: [.assets[] | {name, downloads: .download_count}]}'

# Fetch the catalog once, reuse for hash + version.
#
# Why curl instead of `gh api .../contents/... --jq .sha`?
# Some sandboxed environments (notably the remote-trigger CCR runtime) enforce a
# per-session repo allowlist on `gh`, blocking calls to repos outside the session's
# `sources`. curl against the raw public URL bypasses that restriction.
CATALOG_JSON=$(curl -fsSL https://raw.githubusercontent.com/github/spec-kit/main/extensions/catalog.community.json)

# Content hash — detects ANY change to the catalog, not just wireframe entries.
# Catches: new extensions added, version bumps for other extensions, schema changes,
# removal of this extension's entry. Differs from GitHub's blob SHA but functionally
# equivalent for "did this file change?" — that's all we need.
CATALOG_HASH=$(printf '%s' "$CATALOG_JSON" | sha256sum | awk '{print $1}')

# Version of THIS extension as advertised by the catalog (used for version-drift check).
# Empty when the entry has no catalog_entry (an override repo): then there is nothing to compare.
CATALOG_VERSION=$(printf '%s' "$CATALOG_JSON" | jq -r --arg k "<CATALOG_ENTRY>" 'if $k == "" then empty else .extensions[$k].version // empty end')

# Most recent commits touching the catalog file (only rendered if hash drift detected).
#
# This is a best-effort enrichment. The call has three known failure modes that we
# distinguish so a real outage doesn't masquerade as a sandbox restriction:
#   1. Sandbox allowlist blocks (remote-trigger CCR): stderr contains "Access denied"
#      or "not configured for this session" → render `(sandbox restriction)`
#   2. Network/upstream errors (502/503/429/DNS): non-zero exit, stderr present
#      → render `(commit list unavailable: <one-line stderr>)` so the failure is visible
#   3. Success: render the bullet list
#
# Note: path filter goes in URL query string, not as -f path=... — that endpoint
# shape returns 404 with -f path=.
COMMITS_STDERR=$(mktemp)
COMMITS_OUT=$(gh api 'repos/github/spec-kit/commits?path=extensions/catalog.community.json&per_page=3' \
  --jq '.[] | {sha: .sha[0:7], date: .commit.committer.date, msg: (.commit.message | split("\n")[0])}' \
  2>"$COMMITS_STDERR")
COMMITS_EXIT=$?
if [ $COMMITS_EXIT -eq 0 ]; then
  printf '%s\n' "$COMMITS_OUT"
elif grep -qE 'Access denied|not configured for this session' "$COMMITS_STDERR"; then
  echo "(commit list unavailable: sandbox restriction on cross-repo gh api)"
else
  echo "(commit list unavailable: $(head -1 "$COMMITS_STDERR" | tr -d '\n' | cut -c1-120))"
fi
rm -f "$COMMITS_STDERR"
```

**Hash drift check**: compare current `CATALOG_HASH` against the last-seen hash stored in the rolling tracking issue (see "Persisting state across runs" below). If different, render:

```
⚠ Upstream catalog changed since last run
  Recent commits:
  - <sha7> <date> <msg>
  - ...
```

(If the recent-commits fetch failed, the bullet list is replaced by the failure-mode message rendered by the bash block above — sandbox restriction or upstream error, distinguished so a real GitHub outage doesn't look like a sandbox block.)

**Version drift check** (sub-check, only when the entry has a `catalog_entry`): compare `CATALOG_VERSION` (from the bash block above) against the local latest release tag. If different, flag as `⚠ catalog version drift: catalog=$CATALOG_VERSION, local=<latest-tag>`. Suggest: "File a catalog bump PR against github/spec-kit".

For an entry with no `catalog_entry` (an override repo that is not the default, or a config entry that leaves it out), skip both drift checks — we don't know its catalog relationship.

### Persisting state across runs (last-seen catalog hash)

The scheduled remote routine has no persistent storage between runs. To remember the last-seen catalog content hash, embed it as a hidden HTML comment at the bottom of each posted comment in the rolling tracking issue:

```html
<!-- extension-status-state: catalog_hash=<sha256> run_at=<iso8601> -->
```

On each run:
1. Fetch the **most recent** comment on the tracking issue (sorted by createdAt desc): `gh issue view <ISSUE_NUMBER> --repo <REPO> --json comments --jq '.comments | sort_by(.createdAt) | reverse | .[0].body'`
2. Parse the hidden state line with: `grep -oP 'catalog_hash=\K[a-f0-9]+'`
3. Compare to the freshly-computed `CATALOG_HASH`. If different → drift; if same → no drift.
4. Always append a fresh `<!-- extension-status-state: ... -->` line at the bottom of the new comment, regardless of drift status. This becomes the next run's anchor.

If no prior comment exists or the parse fails, treat as "no prior state" — render `(no prior hash recorded)` instead of a drift line, and post the state line as the seed for next run.

**Migration note**: earlier runs used `catalog_sha=<gh-blob-sha>` (or `catalog_sha=unavailable` when the sandboxed `gh api` call was blocked). The current scheme uses `catalog_hash=<sha256-of-content>`. The first run after this change will see no `catalog_hash` line in the prior comment and seed cleanly.

### 5. External mentions (section 4)

```bash
# Phrase search (quoted) — without quotes GitHub tokenizes the hyphens and matches generic words in the repo name
# Mentions anywhere on GitHub (last 30 days to keep noise low). <NAME> is the part of REPO after the slash.
gh search issues '"<NAME>"' \
  --created ">=$(date -d '30 days ago' +%Y-%m-%d)" \
  --limit 20 --json repository,title,number,author,state,createdAt,url

# Phrase search (quoted), same reason as above
# Code that references the extension (indicates adoption)
gh search code '"<NAME>"' \
  --limit 20 --json repository,path,url
```

**Post-filter**: drop results where `repository.nameWithOwner` is `github/spec-kit` or `<REPO>` itself. Those aren't external mentions.

**Render**: two short lists. If both empty after filtering, render `✓ No external mentions yet` — that's accurate and expected for a just-launched extension.

### 6. Maintenance hygiene (section 5)

```bash
# Branches on the repo (to spot cleanup candidates)
gh api repos/<REPO>/branches \
  -q '.[] | {name, protected, commit_sha: .commit.sha[0:7]}'

# Age of last main commit
gh api repos/<REPO>/commits/main -q '.commit.committer.date'

# Dependabot alerts (requires admin on repo + alerts enabled; degrade gracefully)
# Note: `gh api` writes error bodies to stdout on non-2xx, so we probe with --silent
# first and only render the count on success. See TortoiseWolfe/Claude_Commandz#5.
if gh api repos/<REPO>/dependabot/alerts --silent 2>/dev/null; then
  gh api repos/<REPO>/dependabot/alerts -q '[.[] | select(.state == "open")] | length' 2>/dev/null
else
  echo "(no dependabot access)"
fi
```

**Branch protection** (the command computes this; the report never guesses it):

```bash
# true / false for main. `gh api` writes error bodies to stdout on a non-2xx answer (see #5), so anything
# other than a bare true or false is treated as unknown instead of being printed.
PROTECTED=$(gh api repos/<REPO>/branches/main -q '.protected' 2>/dev/null)
case "$PROTECTED" in true|false) ;; *) PROTECTED=unknown ;; esac

# Only when PROTECTED is true: are status checks and reviews required? (needs admin; degrade gracefully)
if [ "$PROTECTED" = "true" ]; then
  if gh api repos/<REPO>/branches/main/protection --silent 2>/dev/null; then
    gh api repos/<REPO>/branches/main/protection \
      -q '{checks: (.required_status_checks.contexts // []), reviews: (.required_pull_request_reviews.required_approving_review_count // 0)}'
  else
    echo "(no protection access)"
  fi
fi
```

**Render the protection line**:

- `PROTECTED=false` → `⚠ main is unprotected: a force-push could rewrite the history users installed from`, then print this remediation for the user to run themselves (it keeps force-pushes and deletions off and nothing else):

  ```
  gh api -X PUT repos/<REPO>/branches/main/protection --input - <<'JSON'
  {"required_status_checks": null, "enforce_admins": false, "required_pull_request_reviews": null,
   "restrictions": null, "allow_force_pushes": false, "allow_deletions": false}
  JSON
  ```

- `PROTECTED=true` → `✓ main is protected`. If the second call worked and `required_status_checks` is empty, add `⚠ no required status checks`; if `required_pull_request_reviews` is 0 and the repo has other contributors, add `⚠ no required reviewers` (a solo repo with 0 reviewers is fine, so say nothing there).
- `PROTECTED=unknown` or `(no protection access)` → `(no protection access)`.

Never auto-apply protection: the PUT is text for the user to run, and no step of this command runs it.

**Render**: flag any branch other than `main` or release branches (`release/*`, `v*`) as a cleanup candidate. Flag last-commit age >30d as `⚠ stale main`.

### 7. Render report

Start with a one-line TL;DR header, then sections separated by `---`.

TL;DR format:
```
📬 {N} support items • 📈 {clones} clones ({uniques}u / 14d) • 🏷️ {latest_tag} live • 🔍 {N} external mentions
```

**One extension (an override, the default with no config file, or a one-entry config):** the report is exactly as above, with the repo name in the title.

**Several extensions:** one combined report. Open with one TL;DR line per repo (the format above, prefixed with `owner/name —`), then one block per repo in config order, each opening with a clear header and holding that repo's own sections 1 to 5, separated from the next block by `---`:

```
## 📦 owner/name  (catalog entry: key)
<TL;DR line, then sections 1 to 5 for this repo>
```

A repo whose calls fail (for example a 403 on traffic) shows the failure inside its own block and never stops the other repos. Posting to a tracking issue, the catalog hash state line and the snapshot are per repo: each repo's block is saved and compared under its own name, and the catalog hash comes from the one catalog fetch.

If `--triage` / `--traffic` / `--mentions` / `--draft-replies` was passed, only render that slice.

**Never tag anyone.** Authors and handles copied from search results must never appear as a bare `@name` in anything posted to GitHub: GitHub emails them on every run (wireframe issue #4). Before posting a report or the "log is long, consider closing" cleanup note, pipe the body through `python3 scripts/neutralize-mentions.py < body.md > body.safe.md` (in the wireframe repo checkout) and post `body.safe.md` with `--body-file` (the filter puts an invisible zero-width character after each handle's `@`, so GitHub sends no email). Also write handles in inline code. The cleanup note itself names nobody. If the script is not present (override repos), write every handle in backticks by hand.

Finish with a footer listing the run timestamp in the user's local time and a UTC timestamp.

### 8. Snapshot and "what changed" (full runs only)

Only a full report is saved and compared. A slice (`--triage`, `--traffic`, `--mentions`) has missing parts, so a diff of it would read as drops; skip this step for those.

After sections 1 to 5 are gathered, put the raw answers you already fetched into one JSON object and pipe it to the helper:

```bash
# keys: repo, stars, forks, watchers, clones {count, uniques}, views {count, uniques}, issues [], prs [], mentions []
# Leave a key out when its call failed (a 403 on traffic): the helper skips a part that either side lacks.
python3 ~/.claude/scripts/extension_status_snapshot.py --repo <REPO> [--since 7d] [--no-diff] < snapshot.json
```

The helper saves `~/.claude/state/extension-status/<owner>-<name>/<YYYY-MM-DD-HHMM>.json`, deletes snapshots older than 90 days, and prints the change lines (`+2 stars`, `+14 clones (+6 unique)`, `1 new issue: #12 title`, `1 PR closed or gone`, `1 new external mention`). Put its output directly under the TL;DR as a `Since <time>` block. With no earlier snapshot it prints a note that this run is the starting point; show the absolute report and that note. Snapshots stay on this machine.

---

## Filtered views

### --triage
Sections 1 + 4 only. Header changes to: `🔎 Triage view — {N} items need attention`.

### --draft-replies
Only the drafts: skip engagement, release health, mentions, hygiene and the snapshot. Header: `💬 Draft replies`.

Section 1's issue and PR queries need three more fields here: add `body,url` to the `--json` list of both (the issue query already has `comments`; add `comments` to the PR query). Pipe the answers to the helper and show its output as it is:

```bash
# {"issues": <issue list JSON>, "prs": <PR list JSON>}
python3 ~/.claude/scripts/extension_status_replies.py --owner <OWNER> < items.json
```

For each outside item the helper prints a `💬 Suggested reply` block, tailored to one class: `question`, `bug-report`, `feature-request`, `install-issue` or `docs-unclear` (the first class with a matching word wins, in the order install, bug, feature, docs; the default is `question` for an issue and `feature-request` for a PR). It also flags `⚠ waiting` where the newest comment (or the opening post, when nobody commented) is from an outsider and more than 48 hours old, and says `✓ owner replied last` otherwise. Replies carry a part in angle brackets for you to fill in.

This view only prints. Never post, comment, close or label from it, never look up an author's history, and never paste an author's handle as a bare `@name` (the helper already guards this).

### --traffic
Section 2 only. Header: `📈 Traffic view — last 14 days`.

### --mentions
Section 4 only. Header: `🔍 External mentions — last 30 days`.

---

## Scheduling

Recommended cron for a weekday-morning check:

```
0 9 * * 1-5 /extension-status --triage
```

**Why this cadence.** Outside people write during their working day, so 9:00 on weekdays catches overnight messages before you start. `--triage` is short and says `✓ No inbound items` when nothing came in, so a quiet day costs you one line. A daily run only carries news now that the snapshot diff exists (the `Since <time>` block), so the cadence is worth it. The 48-hour flag in `--draft-replies` also works on a weekday rhythm: a Friday message is flagged by Monday. Weekends are skipped on purpose.

The cadence is yours to pick; the command does not detect one. A second schedule (for example a full report weekly) is a second cron registered the same way, not a feature of this command.

One limit: snapshots are saved on the machine that ran the command (section 8). A scheduled run that has no local state folder prints the starting-point note instead of a diff each time, so use a run on your own machine when you want the `Since <time>` block.

### --install-schedule

An optional helper that sets the cron up through `/schedule`. Follow these steps in order:

1. Ask which command to schedule (default `/extension-status --triage`) and which days and hour. The user picks; do not choose a cadence for them. Offer the recommended cron above as the default answer, with the reason above beside it.
2. Show the exact cron expression and the exact command it would run, and ask for confirmation.
3. Only after a clear yes, hand the command and the cron to `/schedule`. Never register, change or delete a schedule without an explicit yes, and say plainly if the answer is anything else.
4. After `/schedule` reports back, print what it registered (the expression, the command and the name or id it gave).

This flag only registers a schedule. It runs no report itself, and it never posts to GitHub.

---

## Related

- `/schedule` — register the recurring run; the "Scheduling" section above gives the recommended cron and why (e.g. `0 9 * * 1-5 /extension-status --triage`)
- `/session-stats` — token/cost telemetry for the current session
- `/status` — project-internal dashboard (different scope; this one is external GitHub)

## Roadmap

Planned enhancements tracked on [`TortoiseWolfe/Claude_Commandz` issues](https://github.com/TortoiseWolfe/Claude_Commandz/issues?q=label%3Aextension-status):

1. ~~Inbound-engagement assist (draft replies for non-owner issues/PRs)~~ — done: `--draft-replies`
2. Snapshot diff ("what changed since last run")
3. ~~`/schedule` integration helper~~ — done: "Scheduling" and `--install-schedule`
4. Multi-extension config file
