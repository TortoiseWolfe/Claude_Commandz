#!/usr/bin/env python3
"""Merge gate for one pull request: count its checks and skips, and print the verdict, the roll-up line and the merge command. No model.

The standing rule: a PR merges on green only when every check passed, none is pending, and nothing was skipped. Counting that by
eye from `gh pr checks` is how a pending check or a skipped job gets called green. This counts it the same way every time.
It never merges anything; a lane's safety check refuses `gh pr merge`, so the hub runs the command this prints.

  merge_gate.py PR [-R OWNER/REPO] [--allow-stale] [--ignore-queue]     (default repo: the one the current folder belongs to, as gh decides)

Prints, in order:
  1. the verdict line:  GREEN 2/2 skips 0        or   PENDING 1/2 ...  /  RED ...  /  SKIPS ...  /  STALE: ...  /  NEEDS-EAR: ...  /  WAIT: ...  /  CONFLICT  /  NO CHECKS  /  MERGED  /  CLOSED
  2. the roll-up line:  <h:mm AM> | repo | title (#n) | merge sha | checks | skips      (sha says "not merged yet" until the PR is merged)
  3. only when GREEN and open: the merge command to put under "Hub merges" in report.md

Stale base (issue 310): checks that pass are not enough if the base branch moved after they started, because the result may not hold
against the base as it is now. When the verdict would be GREEN, the gate reads the base branch's tip (one gh api call) and compares its
commit time with the earliest start time among the checks. A tip newer than the checks, or checks with no start time, prints
  STALE: checks started <time>, <base> is now <sha> (<time>); update the branch and let CI run again
and exits 1 with no merge command. --allow-stale lets a docs-only change through (the hub's call; GREEN prints, with a note that it was
passed). A base that cannot be read exits 2. The commit time is the tip's committer date, so a tip pushed late with an old date is not seen, and re-running every job after the base moved gives fresh start times, so that prints GREEN.

One at a time (issue 314, 30 Nov 2026: PR 349 went stale three times as main moved under its CI): when this PR would be GREEN, the gate lists the
open, non-draft, conflict-free pull requests on the same base (one gh call). If another one is green or pending with none skipped, still fresh
against the base, and its checks started first (the lower number on a tie), this prints
  WAIT: pull request #N is ahead of this one ... Merge it first ...
and exits 1 with no merge command, because merging this one first would make that one stale and cost it another full CI run. Run the gate again
after it merges. --ignore-queue skips the check (the hub's call). A list gh cannot read prints one line on stderr and does not hold the merge;
--allow-stale skips the check too, since a PR let through stale has no fresh start to order by. GitHub's own merge queue was not used: this repo's owner is a
personal account (gh api repos/TortoiseWolfe/Claude_Commandz, owner.type "User", checked 30 Nov 2026), and GitHub offers merge queues on organization-owned repos only.

Sound changes (Jonathan, 30 Nov 2026: "Your ear is the last gate for every sound change. Merge and publish are blocked on both machines until
the sound check passes and you say yes to one 8-bar clip captured from the real game"): when the verdict would be GREEN and the PR touches
what a player hears (the folders sound_yes.py lists per repo), it also needs the "Sound gate" check green on its head commit and his recorded
yes for that same head commit (sound_yes.py record). Without both it prints
  NEEDS-EAR: this pull request touches what a player hears (...). It waits for: ...
and exits 1 with no merge command: a sound change is never "ordinary maintenance". A repo or change that touches no sound is untouched by
this. If GitHub will not list the PR's files, or sound_yes.py is missing beside this file, the PR is held (fail closed), never passed.

Exit codes: 0 = GREEN (or already MERGED); 1 = anything else, STALE and NEEDS-EAR included; 2 = could not read the PR or its base branch.
Counting: a check passes when its conclusion is SUCCESS. SKIPPED and NEUTRAL count as skips and block (a skipped job means the suite
did not run). QUEUED, IN_PROGRESS and PENDING are pending. FAILURE, CANCELLED, TIMED_OUT, ACTION_REQUIRED, STARTUP_FAILURE, STALE
and ERROR are failures. Both kinds of status gh reports (check runs and commit statuses) are counted.
Test hooks: GH names the gh program; MERGE_GATE_NOW ("9:05 AM") pins the time.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

PASS = {"SUCCESS"}
SKIP = {"SKIPPED", "NEUTRAL"}
PENDING = {"", "QUEUED", "IN_PROGRESS", "PENDING", "EXPECTED", "WAITING", "REQUESTED"}


def clock():
    forced = os.environ.get("MERGE_GATE_NOW")
    if forced:
        return forced
    return datetime.datetime.now().strftime("%I:%M %p").lstrip("0")


def bucket(item):
    """'pass', 'skip', 'pending' or 'fail' for one statusCheckRollup entry (a check run or a commit status)."""
    if item.get("__typename") == "StatusContext" or "context" in item:
        state = (item.get("state") or "").upper()
        if state == "SUCCESS":
            return "pass"
        return "pending" if state in PENDING else "fail"
    status = (item.get("status") or "").upper()
    conclusion = (item.get("conclusion") or "").upper()
    if status != "COMPLETED":
        return "pending"
    if conclusion in PASS:
        return "pass"
    if conclusion in SKIP:
        return "skip"
    return "pending" if conclusion in PENDING else "fail"


def name_of(item):
    return item.get("name") or item.get("context") or "?"


def count(rollup):
    out = {"pass": [], "skip": [], "pending": [], "fail": []}
    for it in rollup or []:
        out[bucket(it)].append(name_of(it))
    return out


def verdict(pr):
    c = count(pr.get("statusCheckRollup"))
    total = sum(len(v) for v in c.values())
    npass = len(c["pass"])
    tail = "%d/%d skips %d" % (npass, total, len(c["skip"]))
    state = (pr.get("state") or "").upper()
    if state == "MERGED":
        return "MERGED", "MERGED %s" % tail, c, total
    if state == "CLOSED":
        return "CLOSED", "CLOSED without merging", c, total
    if (pr.get("mergeable") or "").upper() == "CONFLICTING":
        return "CONFLICT", "CONFLICT the branch does not merge cleanly", c, total
    if total == 0:
        return "NO CHECKS", "NO CHECKS reported yet", c, total
    if c["fail"]:
        return "RED", "RED %s; failing: %s" % (tail, ", ".join(c["fail"])), c, total
    if c["pending"]:
        return "PENDING", "PENDING %s; waiting on: %s" % (tail, ", ".join(c["pending"])), c, total
    if c["skip"]:
        return "SKIPS", "SKIPS %s; skipped: %s (a skipped job means the suite did not run)" % (tail, ", ".join(c["skip"])), c, total
    return "GREEN", "GREEN %s" % tail, c, total


def rollup_line(repo, pr, c, total):
    oid = ((pr.get("mergeCommit") or {}).get("oid") or "")
    sha = oid[:8] if oid else "not merged yet"
    title = " ".join((pr.get("title") or "").split())
    return "%s | %s | %s (#%s) | %s | %d of %d checks pass | skips %d" % (
        clock(), repo, title, pr.get("number"), sha, len(c["pass"]), total, len(c["skip"]))


def when(text):
    """An ISO time from GitHub ("2026-11-29T10:00:00Z") as an aware datetime, or None when it is missing or unreadable."""
    try:
        d = datetime.datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.year < 1900:   # gh writes a missing time as 0001-01-01T00:00:00Z
        return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def stale_line(pr, base_sha, base_date):
    """The STALE line when the base branch's tip is newer than the earliest start among the PR's checks (or no check says when it started)."""
    starts = [t for t in (when(it.get("startedAt")) for it in pr.get("statusCheckRollup") or []) if t]
    tip = when(base_date)
    base = pr.get("baseRefName") or "the base branch"
    if starts and tip and tip <= min(starts):
        return None
    began = min(starts).strftime("%Y-%m-%dT%H:%M:%SZ") if starts else "at a time GitHub did not report"
    why = "%s is now %s (%s)" % (base, (base_sha or "?")[:8], base_date or "time unknown")
    return "STALE: checks started %s, %s; update the branch and let CI run again" % (began, why)


def fetch_base(repo, base):
    """(sha, committer date) of the base branch's tip through gh api, or None after saying why on stderr."""
    gh = os.environ.get("GH", "gh")
    cmd = [gh, "api", "repos/%s/commits/%s" % (repo, base), "--jq", '.sha + " " + .commit.committer.date']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("cannot run gh: %s" % e, file=sys.stderr)
        return None
    parts = r.stdout.split()
    if r.returncode != 0 or len(parts) != 2:
        print("gh could not read the base branch %s: %s" % (base, r.stderr.strip() or r.stdout.strip() or "no answer"), file=sys.stderr)
        return None
    return parts[0], parts[1]


def fetch(number, repo):
    gh = os.environ.get("GH", "gh")
    cmd = [gh, "pr", "view", str(number), "--json", "number,title,state,mergeable,mergeCommit,statusCheckRollup,url,baseRefName,headRefOid"]
    if repo:
        cmd += ["-R", repo]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("cannot run gh: %s" % e, file=sys.stderr)
        return None
    if r.returncode != 0:
        print("gh could not read the PR: %s" % (r.stderr.strip() or r.stdout.strip()), file=sys.stderr)
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        print("gh gave something that is not JSON", file=sys.stderr)
        return None


def first_start(pr):
    """The earliest start among a pull request's checks, or None when none says when it started."""
    starts = [t for t in (when(it.get("startedAt")) for it in pr.get("statusCheckRollup") or []) if t]
    return min(starts) if starts else None


def fetch_open(repo, base):
    """The open pull requests that target base (a list of dicts), or None after saying why on stderr."""
    gh = os.environ.get("GH", "gh")
    cmd = [gh, "pr", "list", "-R", repo, "--state", "open", "--base", base, "--limit", "100",
           "--json", "number,isDraft,mergeable,statusCheckRollup"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        data = None
    if not isinstance(data, list):
        print("queue check skipped: gh could not list the open pull requests of %s" % repo, file=sys.stderr)
        return None
    return data


def queue_line(repo, pr, tip):
    """The WAIT line when another open pull request is ahead of this one, else None.
    Ahead = open, not a draft, no conflict, checks pending or all green with none skipped, and still fresh against the base (stale_line
    says nothing), and its checks started first (the lower number on a tie). Merging this one first would make that one stale and cost it
    another full CI run; that is how PR 349 went stale three times on 30 Nov 2026. A list gh cannot read does not hold the merge."""
    mine = first_start(pr)
    if mine is None:
        return None
    others = fetch_open(repo, pr.get("baseRefName") or "main")
    ahead = []
    for o in others or []:
        if not isinstance(o, dict) or o.get("number") == pr.get("number") or o.get("isDraft"):
            continue
        if verdict(o)[0] not in ("GREEN", "PENDING") or stale_line(o, *tip):
            continue
        theirs = first_start(o)
        if theirs is not None and (theirs, o.get("number") or 0) < (mine, pr.get("number") or 0):
            ahead.append((theirs, o.get("number") or 0))
    if not ahead:
        return None
    first = min(ahead)[1]
    more = " (%d are ahead; this is the first)" % len(ahead) if len(ahead) > 1 else ""
    return ("WAIT: pull request #%s is ahead of this one%s: its checks started first and are still fresh against %s. Merge it first; "
            "merging this one now would make it stale and cost it another full CI run. Run this again after it merges (--ignore-queue skips this check)"
            % (first, more, pr.get("baseRefName") or "main"))


def sound_block(repo, pr):
    """None when the PR may merge as far as sound goes, else the NEEDS-EAR line. The rules live in sound_yes.py, which the hook shares."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import sound_yes
    except ImportError:
        return ("NEEDS-EAR: sound_yes.py is not installed beside merge_gate.py, so whether this pull request touches sound cannot be checked; "
                "install it (cp global/.claude/scripts/sound_yes.py ~/.claude/scripts/)")
    try:
        why = sound_yes.merge_block(repo, pr.get("number"), pr.get("headRefOid") or "", pr.get("statusCheckRollup"))
    except Exception as e:  # the guard fails closed
        why = "the sound check could not run (%s: %s)" % (type(e).__name__, e)
    return "NEEDS-EAR: %s" % why if why else None


def repo_of(pr, given):
    if given:
        return given
    parts = (pr.get("url") or "").split("/")
    return "/".join(parts[3:5]) if len(parts) >= 5 else "this repo"


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("pr", type=int)
    ap.add_argument("-R", "--repo", default="")
    ap.add_argument("--allow-stale", action="store_true", help="let a pull request through whose base moved after its checks started (docs-only changes)")
    ap.add_argument("--ignore-queue", action="store_true", help="do not wait for an open pull request whose fresh checks started earlier")
    a = ap.parse_args(argv)
    pr = fetch(a.pr, a.repo)
    if pr is None:
        return 2
    repo = repo_of(pr, a.repo)
    word, line, c, total = verdict(pr)
    stale_note = ""
    tip = None
    if word == "GREEN":
        tip = fetch_base(repo, pr.get("baseRefName") or "main")
        if tip is None:
            return 2
        stale = stale_line(pr, *tip)
        if stale and not a.allow_stale:
            word, line = "STALE", stale
        elif stale:
            stale_note = "note: --allow-stale was given; %s" % stale[len("STALE: "):]
    if word == "GREEN":
        ear = sound_block(repo, pr)
        if ear:
            word, line = "NEEDS-EAR", ear
    if word == "GREEN" and not stale_note:
        # not for --allow-stale: a pull request let through stale has no fresh start to order by
        wait = queue_line(repo, pr, tip)
        if wait and not a.ignore_queue:
            word, line = "WAIT", wait
        elif wait:
            stale_note = "note: --ignore-queue was given; %s" % wait[len("WAIT: "):].split(".")[0]
    print(line)
    if stale_note:
        print(stale_note)
    print(rollup_line(repo, pr, c, total))
    if word == "GREEN":
        print("gh pr merge %d -R %s --squash --delete-branch" % (a.pr, repo))
    return 0 if word in ("GREEN", "MERGED") else 1


if __name__ == "__main__":
    sys.exit(main())
