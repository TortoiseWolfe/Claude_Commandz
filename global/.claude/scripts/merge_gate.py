#!/usr/bin/env python3
"""Merge gate for one pull request: count its checks and skips, and print the verdict, the roll-up line and the merge command. No model.

The standing rule: a PR merges on green only when every check passed, none is pending, and nothing was skipped. Counting that by
eye from `gh pr checks` is how a pending check or a skipped job gets called green. This counts it the same way every time.
It never merges anything; a lane's safety check refuses `gh pr merge`, so the hub runs the command this prints.

  merge_gate.py PR [-R OWNER/REPO] [--allow-stale]     (default repo: the one the current folder belongs to, as gh decides)

Prints, in order:
  1. the verdict line:  GREEN 2/2 skips 0        or   PENDING 1/2 ...  /  RED ...  /  SKIPS ...  /  STALE: ...  /  NEEDS-EAR: ...  /  CONFLICT  /  NO CHECKS  /  MERGED  /  CLOSED
  2. the roll-up line:  <h:mm AM> | repo | title (#n) | merge sha | checks | skips      (sha says "not merged yet" until the PR is merged)
  3. only when GREEN and open: the merge command to put under "Hub merges" in report.md

Stale base (issue 310): checks that pass are not enough if the base branch moved after they started, because the result may not hold
against the base as it is now. When the verdict would be GREEN, the gate reads the base branch's tip (one gh api call) and compares its
commit time with the earliest start time among the checks. A tip newer than the checks, or checks with no start time, prints
  STALE: checks started <time>, <base> is now <sha> (<time>); update the branch and let CI run again
and exits 1 with no merge command. --allow-stale lets a docs-only change through (the hub's call; GREEN prints, with a note that it was
passed).
The merge race (hub, 30 Nov 2026): a moved base is STALE only when a commit that landed after the checks started touches something the
pull request depends on: a file the PR changes, a test named for one of its files (test_foo.* covers foo.*, test_foo_bar.* covers foo.*),
the file a test the PR changes covers, or CI and test-harness files (.github/, ci*.sh, Dockerfile, compose files, conftest.py, pyproject.toml,
package.json and friends, and any helper beside the tests that is not a test itself, like tmpdirs.py or *_common.sh). Otherwise it is GREEN
with a "note:" line naming the commits, and the merge command prints. A STALE line then adds a "why:" line naming the commit, the file and
the reason. It stays STALE as before when it cannot tell: the checks have no start time, GitHub will not list the PR's files or the commits,
a full page of 100 commits came back, or a commit changes 300 files or more. A related name is a guess from file names, so a test that
imports a file under another name is not seen; the shell and pytest checks of the next push catch that. A base that cannot be read exits 2. The commit time is the tip's committer date, so a tip pushed late with an old date is not seen, and re-running every job after the base moved gives fresh start times, so that prints GREEN.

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


HARNESS_NAMES = {"ci.sh", "makefile", "dockerfile", "conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml",
                 "package.json", "package-lock.json", "requirements.txt", "docker-compose.yml", "docker-compose.yaml",
                 "compose.yml", "compose.yaml"}
TEST_DIRS = {"tests", "test", "__tests__"}
LIST_PAGE = 100   # a full page of commits may be cut short, so it cannot be trusted
MANY_FILES = 300  # GitHub lists at most this many files for one commit


def is_test(path):
    parts = path.lower().split("/")
    base = parts[-1]
    return (base.startswith(("test_", "test-")) or "_test." in base or ".test." in base or ".spec." in base
            or any(p in TEST_DIRS for p in parts[:-1]))


def subject_key(path):
    """The name a test or a file is known by: test_lane_watch_x.sh and lane_watch.sh both give 'lane_watch'-style keys; - and . count as _."""
    stem = path.rsplit("/", 1)[-1].lower().rsplit(".", 1)[0]
    stem = stem.replace("-", "_").replace(".", "_")
    for pre in ("test_",):
        if stem.startswith(pre):
            stem = stem[len(pre):]
    for suf in ("_test", "_spec"):
        if stem.endswith(suf):
            stem = stem[:-len(suf)]
    return stem


def harness(path):
    low = path.lower()
    parts = low.split("/")
    base = parts[-1]
    if parts[0] == ".github" or base in HARNESS_NAMES or base.startswith("dockerfile"):
        return True
    if base.startswith("ci") and base.rsplit(".", 1)[-1] in ("sh", "py", "yml", "yaml"):
        return True
    # a helper beside the tests (tmpdirs.py, lane_watch_common.sh, a fake server, a run_*.sh) is run by every test around it
    return any(p in TEST_DIRS for p in parts[:-1]) and not base.startswith(("test_", "test-"))


def related(a, b):
    """True when test and subject names say one covers the other (test_foo_bar.sh covers foo.sh and foo_bar.sh)."""
    ka, kb = subject_key(a), subject_key(b)
    if not ka or not kb:
        return False
    for t, s in ((ka, kb), (kb, ka)):
        if t == s or t.startswith(s + "_"):
            return True
    return False


def relation(pr_paths, path):
    """Why a file changed on the base branch matters to a pull request (a short phrase), or None when it does not."""
    if path in pr_paths:
        return "a file this pull request changes"
    if harness(path):
        return "CI or test-harness files"
    t = is_test(path)
    for p in pr_paths:
        if (t or is_test(p)) and related(path, p):
            return "a test this pull request runs" if t else "a file a test of this pull request covers"
    return None


def gh_lines(args):
    """Lines of what gh api printed, or None (after saying why on stderr) when it failed."""
    gh = os.environ.get("GH", "gh")
    try:
        r = subprocess.run([gh] + args, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("cannot run gh: %s" % e, file=sys.stderr)
        return None
    if r.returncode != 0:
        print("gh could not read %s: %s" % (args[1] if len(args) > 1 else "?", r.stderr.strip() or "no answer"), file=sys.stderr)
        return None
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def relieve(repo, pr):
    """The base moved since the checks started. (note, None) when every commit since touches nothing this pull request depends on,
    (None, why) otherwise; (None, None) when it cannot be told, which stays STALE (the old rule)."""
    starts = [t for t in (when(it.get("startedAt")) for it in pr.get("statusCheckRollup") or []) if t]
    if not starts:
        return None, None
    began = min(starts)
    base = pr.get("baseRefName") or "main"
    mine = gh_lines(["api", "--paginate", "repos/%s/pulls/%s/files" % (repo, pr.get("number")), "--jq",
                     ".[] | .filename, (.previous_filename // empty)"])
    if not mine:
        return None, None
    margin = (began - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    listed = gh_lines(["api", "repos/%s/commits?sha=%s&since=%s&per_page=%d" % (repo, base, margin, LIST_PAGE), "--jq",
                       '.[] | .sha + " " + .commit.committer.date + " " + (.commit.message | split("\\n")[0])'])
    if listed is None or len(listed) >= LIST_PAGE:
        return None, None
    newer = []
    for ln in listed:
        parts = ln.split(None, 2)
        d = when(parts[1]) if len(parts) > 1 else None
        if d is None:
            return None, None
        if d > began:
            newer.append((parts[0], parts[2] if len(parts) > 2 else ""))
    if not newer:
        return None, None
    seen = set(mine)
    for sha, title in newer:
        got = gh_lines(["api", "repos/%s/commits/%s" % (repo, sha), "--jq",
                        '(.files | length | tostring), (.files[] | .filename, (.previous_filename // empty))'])
        if not got:
            return None, None
        try:
            if int(got[0]) >= MANY_FILES:
                return None, "why: commit %s changes too many files for GitHub to list, so it cannot be ruled out" % sha[:8]
        except ValueError:
            return None, None
        for path in got[1:]:
            what = relation(seen, path)
            if what:
                return None, "why: commit %s (%s) changes %s, which is %s" % (sha[:8], title[:60], path, what)
    names = "; ".join("%s %s" % (sha[:8], title[:60]) for sha, title in newer)
    return ("note: %s moved after the checks started (%s), but none of those commits touches a file this pull request changes, "
            "a test it runs, or CI and test-harness files" % (base, names)), None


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
    a = ap.parse_args(argv)
    pr = fetch(a.pr, a.repo)
    if pr is None:
        return 2
    repo = repo_of(pr, a.repo)
    word, line, c, total = verdict(pr)
    stale_note = ""
    if word == "GREEN":
        tip = fetch_base(repo, pr.get("baseRefName") or "main")
        if tip is None:
            return 2
        stale = stale_line(pr, *tip)
        if stale and a.allow_stale:
            stale_note = "note: --allow-stale was given; %s" % stale[len("STALE: "):]
        elif stale:
            stale_note, why = relieve(repo, pr)
            if not stale_note:
                word, line = "STALE", stale
                stale_note = why or ""
    if word == "GREEN":
        ear = sound_block(repo, pr)
        if ear:
            word, line = "NEEDS-EAR", ear
    print(line)
    if stale_note:
        print(stale_note)
    print(rollup_line(repo, pr, c, total))
    if word == "GREEN":
        print("gh pr merge %d -R %s --squash --delete-branch" % (a.pr, repo))
    return 0 if word in ("GREEN", "MERGED") else 1


if __name__ == "__main__":
    sys.exit(main())
