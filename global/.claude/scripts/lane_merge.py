#!/usr/bin/env python3
"""Lane merge: the one narrow merge a lane may run. Checks everything, squash-merges one pull request, writes the roll-up line.

  python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO            check everything, then squash-merge, then write the roll-up line
  python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO --check    check everything and print the verdict; merge nothing, write nothing

This exact form is the only one the permission allow rule covers, and the file refuses to run without -I (isolated mode).
It loads merge_gate.py from its own folder by path, never from the current folder or PYTHONPATH.

-R is required. There is no flag or environment variable that skips a check, widens the merge or picks another merge method.
It refuses (one line starting "REFUSED: ", exit 1), in this order, when:
  1. the repo is on the own-review list, or is not on the list of repos we merge in (a missing list refuses too, and so does
  a line there that does not name its owner in full), 2. the pull request is not open, is a draft or conflicts,
  3. merge_gate.py does not say GREEN, or says STALE (the checks started before the base branch moved, unless what the base gained touches nothing this
  pull request depends on; Job 317), 4. the CI (continuous integration, the automatic checks) logs show any skipped,
  deselected (unless another job of the run used the opposite pytest -m marker filter and passed exactly that many), expected-fail, rerun or todo test (or a shell test file's "N checks passed, M failed" with M above 0), or show no
  test summary at all (the shell parts' "shell tests run: N" with N of at least 1 and "N checks passed, 0 failed" count as one), or a repo's counting job
  (COUNT_LINE_JOBS) shows fewer count lines than listed for it or a tests/ step of it prints none, or a log cannot be fetched, or a job whose
  log shows no test summary is not one of the known non-test jobs (gitleaks, email-guard, shell, a roll-up job whose log lists the jobs it needs as "<job>: success" and each of them shows a test summary, one of a repo's own listed non-test jobs, or a build-only job: the workflow file at the checked commit shows that job with only set-up steps and install, audit or compile commands, no test command),
  5. the diff touches a database migration or a deploy step, or anything under .github/ (a change to the CI itself can make
  its own checks pass); old names count too, so a renamed or deleted file is seen, 6. the branch moved while it was checked,
  7. gh itself will not merge (branch protection that needs a review ends here).
On Claude_Commandz, whether main reads locked or not, narrow_lock.py adds two gates after these (a sorter that lets through only tested
scripts, boards, reports, docs, tests and new guards, and a separate model reviewer that must pass the diff) and records what went in
alone; when main is locked it takes the lock off for the one merge and puts it back. So on that one repo this file does call a model.
The merge is pinned to the commit that was checked (--match-head-commit), so what was checked is what merges.
The two lists are private files, one pattern per line (OWNER/REPO or OWNER/*, any letter case, # starts a comment):
merge-repos.txt names the repos we merge in, and everything else is refused; own-review-repos.txt names repos that keep
their own review, and it wins when a repo is on both. Nobody here merges in an own-review repo, not a lane and not the hub
(the refusal says so; own-review-merge-guard.py in the hooks folder refuses the plain gh commands for every session).
What it cannot see: a known non-test job and a build-only job (read from the workflow at the checked commit; only a plain list of set-up and install, audit or compile commands counts) pass on their green badge alone, and so does a check that is not an Actions job
(no log to read), as long as one other job shows a summary. Each is named after "no test summary in:" or "not readable:".
After the merge it re-reads the pull request, and only then appends one line to <state dir>/merge-rollup-YYYY-MM-DD.md.
Exit codes: 0 = merged (or, with --check, would merge); 1 = refused or not confirmed.
Fixed in the file, never read from the environment: the gh program (gh on the PATH), the two lists
(/usr/local/lib/afa-merge/own-review-repos.txt and merge-repos.txt when that root-owned folder exists, else
~/.config/afa/own-review-repos.txt and ~/.config/afa/merge-repos.txt) and the state folder (~/.claude/state). The tests load
this file as a module and set those four names. MERGE_GATE_NOW pins only the time printed in the roll-up line.
"""
import argparse
import contextlib
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys
from typing import NoReturn

import importlib.util


def _load_beside(name):
    """Load name.py from the folder that holds this file (symlinks followed), not from sys.path or the current folder."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


merge_gate = _load_beside("merge_gate")
narrow_lock = _load_beside("narrow_lock")

LOCK_DIR = "/usr/local/lib/afa-merge"
RUN_FORM = "python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO"

FIELDS = "number,title,state,mergeable,mergeCommit,statusCheckRollup,url,isDraft,headRefOid,baseRefName"
REPO_RX = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

# Fixed on purpose: nothing in the environment can point this script at another gh, another list or another state folder.
# The tests load this file as a module and set these four names; running the file itself always uses the values below.
GH_PROGRAM = "gh"
# The root-owned folder LOCK_DIR (issue 474) holds the two lists and this script once a person has locked them; with no such
# folder at import the old home-folder paths stay in use. There is no environment variable for the folder.
_LOCKED = os.path.isdir(LOCK_DIR)


def _lock_problem():
    """Why the locked folder cannot be trusted (issue 66), or None. It must belong to root and be closed to group and others."""
    if not _LOCKED:
        return None
    try:
        st = os.stat(LOCK_DIR)
    except OSError as e:
        return "%s cannot be read (%s)" % (LOCK_DIR, type(e).__name__)
    if st.st_uid != 0 or st.st_mode & 0o022:
        return "%s is not owned by root or can be written by group or others, so the lists in it cannot be trusted" % LOCK_DIR
    return None


LOCK_UNSAFE = _lock_problem()
OWN_REVIEW_PATH = LOCK_DIR + "/own-review-repos.txt" if _LOCKED else "~/.config/afa/own-review-repos.txt"
MERGE_REPOS_PATH = LOCK_DIR + "/merge-repos.txt" if _LOCKED else "~/.config/afa/merge-repos.txt"
STATE_DIR = "~/.claude/state"


class Refused(Exception):
    pass


def refuse(why) -> NoReturn:
    raise Refused(why)


def gh(args, timeout=120):
    """(exit code, stdout, stderr). A gh that cannot run gives exit code 127."""
    try:
        r = subprocess.run([GH_PROGRAM] + args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", "cannot run gh: %s" % e
    return r.returncode, r.stdout, r.stderr


def read_pr(number, repo):
    rc, out, err = gh(["pr", "view", str(number), "--json", FIELDS, "-R", repo], 60)
    if rc != 0:
        return None, (err.strip() or out.strip() or "gh failed")
    try:
        return json.loads(out), ""
    except ValueError:
        return None, "gh gave something that is not JSON"


# ---- 1. the two repo lists ---------------------------------------------------------------------------------------------

def own_review_path():
    return os.path.expanduser(OWN_REVIEW_PATH)


def merge_repos_path():
    return os.path.expanduser(MERGE_REPOS_PATH)


def read_patterns(path, what):
    """The patterns in one list file: one per line, blank lines and # comments left out. A file that cannot be read refuses."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        refuse("%s not found at %s; the hub merges this one" % (what, path))
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def check_repo(repo):
    """Refuse unless the repo is named on the list of repos we merge in, and is not on the own-review list. Both lists must exist."""
    if LOCK_UNSAFE:
        refuse("%s; a person with root fixes the folder first" % LOCK_UNSAFE)
    low = repo.lower()
    for pat in read_patterns(own_review_path(), "own-review list"):
        if fnmatch.fnmatchcase(low, pat.lower()):
            refuse("this repo keeps its own review process (it matches %r on the own-review list): nobody here merges in it, "
                   "not a lane and not the hub; ask for a review the way that repo's own team does" % pat)
    path = merge_repos_path()
    allowed = False
    for pat in read_patterns(path, "list of repos we merge in"):
        owner = pat.split("/")[0]
        # The owner is always written out. A line such as */* would let every repo through, which is what this list is here to stop.
        if pat.count("/") != 1 or not owner or any(ch in owner for ch in "*?["):
            refuse("the list of repos we merge in at %s holds %r, which does not name its owner in full (OWNER/REPO or OWNER/*); "
                   "the hub merges this one" % (path, pat))
        if fnmatch.fnmatchcase(low, pat.lower()):
            allowed = True
    if not allowed:
        refuse("this repo is not on the list of repos we merge in (%s); the hub merges this one" % path)


# ---- 2. pull request state ---------------------------------------------------------------------------------------------

def check_state(pr):
    state = (pr.get("state") or "").upper()
    if state != "OPEN":
        refuse("the pull request is %s, not OPEN; nothing to merge" % (state or "in an unknown state"))
    if pr.get("isDraft"):
        refuse("the pull request is a draft; mark it ready for review first, or ask the hub")
    if (pr.get("mergeable") or "").upper() == "CONFLICTING":
        refuse("the branch conflicts with its base; rebase it, then try again")
    if not pr.get("headRefOid"):
        refuse("gh did not report the head commit, so the merge cannot be pinned; the hub checks this one")


# ---- 4. skips read from the CI logs ------------------------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STAMP = re.compile(r"^\s*\d{4}-\d\d-\d\dT[\d:.]+Z\s?")
COUNT_WORD = re.compile(r"(\d+)\s+([a-z]+)", re.I)
JOB_URL = re.compile(r"/job/(\d+)\s*$")

# A pytest count is a number and one or more words: "3501 passed", and also "227 subtests passed".
PYTEST_COUNT = r"\d+ [a-z]+(?: [a-z]+)*"
PYTEST_BARE = re.compile(r"^[=\s]*(%s(?:, %s)*)\s+in\s+[\d.:]+s" % (PYTEST_COUNT, PYTEST_COUNT), re.I)
PYTEST_BAR = re.compile(r"^=+\s*(%s(?:, %s)*)\s*=*\s*$" % (PYTEST_COUNT, PYTEST_COUNT), re.I)
PYTEST_RESULT = {"passed", "failed", "skipped", "deselected", "xfailed", "xpassed", "error", "errors", "rerun"}
PYTEST_UNCLEAN = {"skipped", "deselected", "xfailed", "xpassed", "rerun"}
JEST = re.compile(r"^\s*Tests?:\s+.*\btotal\b", re.I)
VITEST = re.compile(r"^\s*Tests?(?:\s+Files)?\s{2,}.*\(\d+\)\s*$|^\s*Tests?(?:\s+Files)?\s+\d+ \w+.*\(\d+\)\s*$")
PLAYWRIGHT_UNCLEAN = re.compile(r"^\s*(\d+) (skipped|flaky|did not run|interrupted)\s*$")
PLAYWRIGHT_PASS = re.compile(r"^\s*\d+ passed \(.*\)\s*$")
NODE = re.compile(r"^\s*(?:#|ℹ)\s*(tests|pass|fail|cancelled|skipped|todo)\s+(\d+)\s*$")
PHP_COUNT = re.compile(r"\b(Skipped|Incomplete|Risky): (\d+)")
PHP_SUMMARY = re.compile(r"^\s*(OK \(\d+ tests?|Tests: \d+, Assertions: \d+|OK, but incomplete, skipped, or risky tests!)")
PHP_BUT = re.compile(r"OK, but incomplete, skipped, or risky tests!")
TAP_SKIP = re.compile(r"^\s*ok \d+\b.*#\s*skip", re.I)
TAP_PLAN = re.compile(r"^\s*1\.\.\d+\s*$")
GO_SKIP = re.compile(r"^\s*--- SKIP:")
GO_SUMMARY = re.compile(r"^\s*(ok|FAIL)\s+\S+\s+[\d.]+s|^\s*--- PASS:")
# The "shell part N" jobs of this repo (issue 207): a test file prints "55 checks passed, 0 failed", and the workflow's own loop prints
# "shell tests run: 18" once it is done. Each line is a whole line of its own, so a workflow comment echoed into the log never matches.
SHELL_CHECKS = re.compile(r"^\s*(\d+) checks passed, (\d+) failed\s*$")
SHELL_RAN = re.compile(r"^\s*shell tests run: (\d+)\s*$")
# cd-nextcloud's own test files print "17 passed, 0 failed" (no pytest "in 1.2s"), and its link check prints "59 links checked, 0 broken".
# Read for the repos listed here only, so such a line proves nothing anywhere else. Whole lines only; a failed, broken or skipped count
# above zero is unclean, and a count of zero is no summary. One job runs several test files, so one count line proves only one of them:
# each job that prints counts is listed with the number it must show (read from the job's log, 23 Dec 2026), and a step that runs a file
# under tests/ must print a count of its own. A new count-printing job is refused until it is listed; a job that gains a test file can
# have its number raised here.
COUNT_LINE_JOBS = {"chattanooga-digital/cd-nextcloud": {
    "python and php scripts compile, offline tests pass": 4,
    "relative links in the docs resolve": 1,
}}
STEP_START = re.compile(r"^##\[group\]Run (.*)$")
TEST_FILE = re.compile(r"(?<![\w.-])tests/[\w./-]+")
COUNT_LINES = (re.compile(r"^\s*(\d+) passed, (\d+) failed(?:, (\d+) skipped)?\s*$"),
               re.compile(r"^\s*(\d+) links checked, (\d+) broken\s*$"))
# pa11y-ci (ScriptHammer's "accessibility" job, issue 527). Its last line is "✔ 5/5 URLs passed"; each URL gets " > <url> - N errors" and the
# run opens with "Running Pa11y on N URLs:". pa11y-ci has no skip state, so a clean X/X with X of at least 1 proves nothing was left out. A run of
# 0 URLs, a "0/0", any X below Y, a "✘" line or a URL with errors is unclean; a log with none of these lines is no summary at all.
PA11Y_SUMMARY = re.compile(r"^\s*([✔✘])\s+(\d+)/(\d+) URLs passed\s*$")
PA11Y_RUNNING = re.compile(r"^\s*Running Pa11y on (\d+) URLs?:\s*$")
PA11Y_URL = re.compile(r"^\s*> \S+ - (\d+) errors?\s*$")

# Jobs that are known not to print a test summary (a secret scan, a mail check, a shell lint). Any other job whose log shows
# no summary refuses, because a test job that ran nothing looks the same as a lint job. Compared in lower case, whole name.
QUIET_JOBS = frozenset({"gitleaks", "email-guard", "shell"})

# Non-test jobs of one repo only, so a test job with the same name somewhere else still has to show its summary. Keys and names in
# lower case. A name counts only when it is the one check of that name on the pull request.
# ScriptHammer (read from .github/workflows and every job log of its PR 1599, 22 Dec 2026): a secrets-present check, a change
# detector, two builds, two static checks and five roll-up verdicts, none of which runs a test suite. When the first two switch work
# off, the jobs they switch off show as SKIPPED, which refuses before any log is read, so a quiet job here hides no skipped test.
REPO_QUIET_JOBS = {"tortoisewolfe/scripthammer": frozenset({
    "is a supabase project configured?",
    "does this change need e2e?",
    "build the app once for every shard",
    "build with band overlay",
    "validate component structure",
    "live auth config matches the repo",
    "auth config drift result",
    "component structure result",
    "conformance result",
    "signup mailer result",
    "e2e (local) result",
}),
    # cd-nextcloud (read from .github/workflows/pr-checks.yml, 22 Dec 2026): a shell lint and a YAML and compose file check.
    "chattanooga-digital/cd-nextcloud": frozenset({
        "shellcheck (errors)",
        "stack file is valid yaml and a valid compose file",
    })}

# A roll-up (gate) job runs no tests: it only checks that the jobs it needs ended in success, and prints one line such as
# "pytest suite: success; pytest hooks: success; pytest leak: success" (scripts-tests.yml's "pytest"). It may be quiet only when its log has that
# line, every result on it is success, and every job it names showed a test summary in this same pull request. A name with no
# check of its own may be a matrix: the checks named "<name> <one word>" stand for it, at least one, each with a summary (issue 354). A lone job
# that ran nothing, or one that names a job with no summary, is still refused. Any job name may roll up; the names come from the
# log line, in lower case, never from a list here.
ROLLUP_PAIR = r"[A-Za-z0-9][A-Za-z0-9 ._()/-]*: [a-z]+"
ROLLUP_LINE = re.compile(r"^%s(?:; %s)*$" % (ROLLUP_PAIR, ROLLUP_PAIR))


# A build-only job (a compile, an install, an audit) prints no test summary either, and no list of names can keep up with the
# repos we merge in (harmonic-egg's "infrastructure — compile" was refused on 14 Dec 2026 although it only installs and compiles).
# So the workflow file at the checked commit decides: the job must be the only one of its display name in .github/workflows, hold no
# job-level `uses:` and no `container`/`services` trick, use only plain set-up actions, and every `run:` command must match BUILD_RUN.
# Anything this small reader does not recognise (a flow-style steps list, an anchor, a shell pipe, a ${{ }} expression) says "not
# build-only", so the old refusal stands. A pull request cannot change this file and still merge here: anything under .github/ is refused.
SETUP_ACTIONS = ("actions/checkout", "actions/setup-node", "actions/setup-python", "actions/setup-go", "actions/setup-java",
                 "actions/cache", "actions/upload-artifact", "actions/download-artifact")
BUILD_RUN = [re.compile(p + r"$") for p in (
    r"npm (?:ci|install)(?: --[a-z-]+(?:=[\w./-]+)?)*",
    r"npm audit(?: --[a-z-]+(?:[= ][\w./-]+)?)*",
    r"(?:npx(?: --no-install)? )?tsc(?: (?:--[A-Za-z]+|-p \.|-p [\w./-]+|[\w./-]+\.json))*",
    r"python3? -m pip install(?: (?:-r [\w./-]+|--[a-z-]+|[\w./=-]+))+",
    r"pip install(?: (?:-r [\w./-]+|--[a-z-]+|[\w./=-]+))+",
    r"go build(?: [\w./-]+)*",
    r"cargo (?:build|check|fetch)(?: --[a-z-]+)*",
)]
# The workspace heal step (harmonic-egg, 14 Dec 2026, in every job of its ci.yml): hands root-owned files in the runner's workspace back
# from an alpine container. It runs no test and builds nothing, but it holds `$`, quotes and a pipe, so BUILD_RUN can never match it, and
# it kept "infrastructure - compile" (PR 714, 20 Dec 2026) refused as an unknown job. It is recognised by its exact text, never by the
# step's name: the whole `run:` block must be these three lines, so a test command added to the block, or a changed container command,
# is not this step.
HEAL_STEP = re.compile(
    r'if \[ -d "\$GITHUB_WORKSPACE" \] && find "\$GITHUB_WORKSPACE" -not -user "\$\(id -u\)" -print -quit \| grep -q \.; then\n'
    r'docker run --rm -v "\$GITHUB_WORKSPACE:/w" alpine:[0-9.]+ chown -R "\$\(id -u\):\$\(id -g\)" /w\n'
    r'fi')
WORKFLOW_FILES_MAX = 40
WORKFLOW_BYTES_MAX = 300000


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def workflow_jobs(text):
    """{job display name in lower case: [job facts]} read from one workflow file, or None when the file is not in the plain shape this
    reader knows. A job fact is a dict: uses_job (bool), odd (bool: container, services or a flow-style steps list), steps: [{"uses": text or
    None, "run": [command lines]}]. Two jobs with one display name give a list of two."""
    lines = text.splitlines()
    code = "\n".join(re.sub(r"(?:^|\s)#.*$", "", l) for l in lines)   # comments hold words like *deploys* that are not YAML
    if "\t" in text or re.search(r"(?m)^\s*(?:---|\.\.\.)\s*$", code.lstrip("\n").split("\n", 1)[-1]) or re.search(r"(?m)(?:^|[:\s])[&*][A-Za-z_]", code):
        return None   # a tab, a second document, an anchor or an alias: not the plain shape this reader knows
    jobs_at = next((i for i, l in enumerate(lines) if l.rstrip() == "jobs:"), None)
    if jobs_at is None:
        return None
    body = [(i, l) for i, l in enumerate(lines[jobs_at + 1:], jobs_at + 1) if l.strip() and not l.lstrip().startswith("#")]
    out = {}
    cur = None  # (job id, [(lineno, line)])
    blocks = []
    key_ind = None
    for i, l in body:
        ind = _indent(l)
        if ind == 0:
            break  # the next top-level key ends `jobs:`
        if key_ind is None:
            key_ind = ind
        if ind == key_ind:
            if not re.match(r"^[A-Za-z0-9_-]+:\s*$", l.strip()):
                return None
            cur = (l.strip()[:-1], [])
            blocks.append(cur)
        elif cur is not None:
            cur[1].append(l)
        else:
            return None
    for job_id, jl in blocks:
        facts = parse_job(jl)
        if facts is None:
            return None
        name = (facts.pop("name") or job_id).strip().lower()
        out.setdefault(name, []).append(facts)
    return out


def parse_job(jl):
    """The facts of one job from its indented lines (see workflow_jobs), or None when a line is not in the shape the reader knows."""
    if not jl:
        return None
    pind = min(_indent(l) for l in jl)
    facts = {"name": None, "uses_job": False, "odd": False, "steps": []}
    i = 0
    n = len(jl)
    while i < n:
        l = jl[i]
        ind = _indent(l)
        if ind != pind:
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", l.strip())
        if not m:
            return None
        key, val = m.group(1), m.group(2)
        if key == "name" and val and not val.startswith(("|", ">")):
            facts["name"] = _unquote(val.split(" #")[0])
        elif key == "uses":
            facts["uses_job"] = True
        elif key in ("container", "services", "strategy"):
            facts["odd"] = True   # a matrix renames the check, and a container or a service can carry the test run
        elif key == "steps":
            if val:
                facts["odd"] = True   # `steps: [..]` or an anchor: not the plain list this reader knows
            else:
                j = i + 1
                chunk = []
                while j < n and (jl[j].strip() == "" or _indent(jl[j]) > pind or (_indent(jl[j]) == pind and jl[j].lstrip().startswith("- "))):
                    chunk.append(jl[j])
                    j += 1
                steps = parse_steps(chunk)
                if steps is None:
                    facts["odd"] = True
                else:
                    facts["steps"] = steps
                i = j
                continue
        i += 1
    return facts


def parse_steps(chunk):
    steps = []
    cur = None
    dash_ind = None
    k = 0
    lines = chunk
    while k < len(lines):
        l = lines[k]
        if not l.strip() or l.lstrip().startswith("#"):
            k += 1
            continue
        ind = _indent(l)
        body = l.strip()
        if body.startswith("- "):
            if dash_ind is None:
                dash_ind = ind
            if ind == dash_ind:
                cur = {"uses": None, "run": [], "keys_at": ind + 2}
                steps.append(cur)
                body = body[2:].strip()
                key_ind = dash_ind + 2
            else:
                k += 1
                continue
        else:
            if cur is None:
                return None
            key_ind = cur["keys_at"]
            if ind != key_ind:
                k += 1
                continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", body)
        if not m:
            return None
        key, val = m.group(1), m.group(2)
        if key == "uses":
            cur["uses"] = _unquote(val.split(" #")[0])
        elif key == "run":
            if val[:1] in "|>":
                block = []
                k += 1
                while k < len(lines) and (not lines[k].strip() or _indent(lines[k]) > key_ind):
                    block.append(lines[k].strip())
                    k += 1
                cur["run"].extend(block)
                continue
            if val[:1] in "&*[{" or not val:
                return None
            cur["run"].append(_unquote(val))
        k += 1
    return steps


def build_commands_only(run_lines):
    """True when every command in a `run:` block is a plain install, audit or compile command (BUILD_RUN)."""
    text = []
    for raw in run_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        text.append(line)
    joined = " ".join(l[:-1].strip() if l.endswith("\\") else l + " &&" for l in text).rstrip("&").strip()
    if not joined:
        return False
    if any(c in joined for c in "|;`$<>(){}\"'") or "||" in joined or " #" in joined:
        return False
    parts = [p.strip() for p in joined.split("&&") if p.strip()]
    return bool(parts) and all(any(rx.match(part) for rx in BUILD_RUN) for part in parts)


def is_workspace_heal(run_lines):
    """True when the whole `run:` block is the workspace heal step (HEAL_STEP), comment lines aside."""
    text = "\n".join(l.strip() for l in run_lines if l.strip() and not l.strip().startswith("#"))
    return HEAL_STEP.fullmatch(text) is not None


def job_is_build_only(facts):
    if facts["uses_job"] or facts["odd"] or not facts["steps"]:
        return False
    ran_a_command = False
    for step in facts["steps"]:
        if step["uses"] is not None:
            if step["run"] or not step["uses"].split("@")[0] in SETUP_ACTIONS:
                return False
            continue
        if step["run"] and is_workspace_heal(step["run"]):
            continue
        if not step["run"] or not build_commands_only(step["run"]):
            return False
        ran_a_command = True
    return ran_a_command


def build_only_jobs(repo, head, names):
    """The subset of `names` (lower case check names) that the workflow files at commit `head` show as build-only jobs."""
    rc, out, _ = gh(["api", "repos/%s/contents/.github/workflows?ref=%s" % (repo, head)], 60)
    if rc != 0:
        return set()
    try:
        listing = json.loads(out)
        files = [f["path"] for f in listing if f.get("type") == "file" and str(f.get("path", "")).endswith((".yml", ".yaml"))]
    except (ValueError, TypeError, KeyError, AttributeError):
        return set()
    if not files or len(files) > WORKFLOW_FILES_MAX:
        return set()
    seen = {}
    for path in files:
        rc, text, _ = gh(["api", "-H", "Accept: application/vnd.github.raw", "repos/%s/contents/%s?ref=%s" % (repo, path, head)], 60)
        if rc != 0 or len(text) > WORKFLOW_BYTES_MAX:
            return set()   # a workflow we cannot read could be the one that holds the name: refuse as before
        found = workflow_jobs(text)
        if found is None:
            continue   # a file this reader cannot parse names no job it vouches for
        for name, facts in found.items():
            seen.setdefault(name, []).extend(facts)
    return {n for n in names if len(seen.get(n, [])) == 1 and job_is_build_only(seen[n][0])}


ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")


def rollup_names(text):
    """The job names a roll-up log line lists, or None when the log has no such line or a result on it is not success.
    Only the gate's own printed line counts: not an indented line, and not a line whose names are environment variables. A gate log
    starts with its `env:` block ("  SUITE_RESULT: success"), which has the same shape and is not a job name (issue 103)."""
    for raw in text.splitlines():
        cleaned = clean_line(raw)
        if cleaned[:1].isspace():
            continue
        line = cleaned.strip()
        if not ROLLUP_LINE.match(line):
            continue
        pairs = [part.rsplit(": ", 1) for part in line.split("; ")]
        if any(ENV_KEY.match(name.strip()) for name, _ in pairs):
            continue
        if all(result == "success" for _, result in pairs):
            return [name.strip().lower() for name, _ in pairs]
    return None


def clean_line(raw):
    return STAMP.sub("", ANSI.sub("", raw)).rstrip("\r")


def count_report(text):
    """(count lines with a count above zero, [test files whose own step printed none]) for one job log of a repo in COUNT_LINE_JOBS."""
    counted = 0
    silent = []
    test, had = None, False  # the test file the current step runs, and whether that step has printed a count yet
    for raw in text.splitlines():
        line = clean_line(raw)
        step = STEP_START.match(line)
        if step:
            if test and not had:
                silent.append(test)
            named = TEST_FILE.search(step.group(1))
            test, had = named.group(0) if named else None, False
            continue
        m = next(filter(None, (rx.match(line) for rx in COUNT_LINES)), None)
        if m and int(m.group(1)) > 0:
            counted += 1
            had = True
    if test and not had:
        silent.append(test)
    return counted, silent


def scan_log(text, totals=None, counts_too=False):
    """(summaries seen, [(skip count, line)] for every line with a skip-like count above zero).
    With a dict as `totals`, a pytest "N deselected" is not counted as unclean here: the dict gets "passed" and "deselected", each the
    largest count on any pytest summary line of this log (a workflow often prints the same summary twice, once by pytest and once by its
    own "tail -1", so adding lines up would double it). check_logs then decides whether the deselected tests ran in another job."""
    summaries = 0
    skips = []
    if totals is not None:
        totals.update(passed=0, deselected=0)
    for raw in text.splitlines():
        line = clean_line(raw)
        if not line.strip():
            continue
        found = 0
        saw = False
        m = PYTEST_BARE.match(line) or PYTEST_BAR.match(line)
        if m:
            counts = [(int(part.split()[0]), set(part.lower().split()[1:])) for part in m.group(1).split(", ")]
            if any(words & PYTEST_RESULT for _, words in counts):
                saw = True
                unclean = PYTEST_UNCLEAN - {"deselected"} if totals is not None else PYTEST_UNCLEAN
                found += sum(n for n, words in counts if words & unclean)
                if totals is not None:
                    for n, words in counts:
                        for key in ("passed", "deselected"):
                            if words == {key}:
                                totals[key] = max(totals[key], n)
        if JEST.match(line) or VITEST.match(line):
            saw = True
            found += sum(int(n) for n, w in COUNT_WORD.findall(line) if w.lower() in ("skipped", "todo"))
        m = PLAYWRIGHT_UNCLEAN.match(line)
        if m:
            saw = True
            found += int(m.group(1))
        if PLAYWRIGHT_PASS.match(line):
            saw = True
        m = NODE.match(line)
        if m:
            saw = True
            if m.group(1) in ("skipped", "todo", "cancelled"):
                found += int(m.group(2))
        if PHP_SUMMARY.match(line) or PHP_COUNT.search(line):
            saw = True
            found += sum(int(n) for _, n in PHP_COUNT.findall(line))
            if PHP_BUT.search(line):
                found += 1
        if TAP_SKIP.match(line):
            saw = True
            found += 1
        if TAP_PLAN.match(line):
            saw = True
        if GO_SKIP.match(line):
            saw = True
            found += 1
        if GO_SUMMARY.match(line):
            saw = True
        m = SHELL_CHECKS.match(line)
        if m:
            # Proven only with at least one check and no failure; any failure counts as unclean, so the pull request is refused. An empty
            # count ("0 checks passed, 0 failed") is not a summary, so a test job that ran nothing still refuses.
            if int(m.group(2)) > 0:
                saw = True
                found += int(m.group(2))
            elif int(m.group(1)) > 0:
                saw = True
        m = SHELL_RAN.match(line)
        if m and int(m.group(1)) > 0:
            saw = True
        m = next(filter(None, (rx.match(line) for rx in COUNT_LINES)), None) if counts_too else None
        if m:
            done, *bad = (int(g or 0) for g in m.groups())
            if sum(bad):
                saw = True
                found += sum(bad)
            elif done > 0:
                saw = True
        m = PA11Y_SUMMARY.match(line)
        if m:
            done, total = int(m.group(2)), int(m.group(3))
            if m.group(1) == "✔" and done == total and total > 0:
                saw = True
            else:
                found += max(total - done, 1)
        m = PA11Y_RUNNING.match(line)
        if m and int(m.group(1)) == 0:
            found += 1
        m = PA11Y_URL.match(line)
        if m:
            found += int(m.group(1))
        if saw:
            summaries += 1
        if found > 0:
            skips.append((found, line.strip()))
    return summaries, skips


MARKER_ARG = re.compile(r"""(?<![\w.-])-m\s+(?:'([^']+)'|"([^"]+)"|([A-Za-z_]\w*))""")
MARKER_NAME = re.compile(r"^(?:not )?[A-Za-z_]\w*$")


def marker_filter(text):
    """The one pytest "-m" marker expression a job's log shows, or None when it shows none or more than one, or one that is not a plain
    marker name or "not <name>". `python3 -m pytest` is not a marker filter, so a "-m" that follows "python" is left out."""
    found = set()
    for raw in text.splitlines():
        line = clean_line(raw)
        for m in MARKER_ARG.finditer(line):
            if re.search(r"python[\d.]*\s*$", line[:m.start()]):
                continue
            expr = " ".join((m.group(1) or m.group(2) or m.group(3)).split())
            found.add(expr)
    if len(found) != 1:
        return None
    expr = found.pop()
    return expr if MARKER_NAME.match(expr) else None


def opposite_filter(expr):
    return expr[4:] if expr.startswith("not ") else "not " + expr


def unmatched_deselect(runs):
    """runs: [(job name, marker filter or None, passed, deselected)] for the pytest jobs of one pull request. Returns (name, deselected) of
    the first job whose deselected tests are not proved to have run elsewhere, or None. A deselect is proved only when another job of the
    same run used the opposite -m filter and passed exactly that many tests (its skips were refused already), and one job vouches for one other."""
    vouched = set()
    for i, (name, expr, passed, deselected) in enumerate(runs):
        if not deselected:
            continue
        match = None
        if expr:
            for j, (_, other, other_passed, _d) in enumerate(runs):
                if j != i and j not in vouched and other == opposite_filter(expr) and other_passed == deselected:
                    match = j
                    break
        if match is None:
            return name, deselected
        vouched.add(match)
    return None


def job_log(repo, job_id):
    """One Actions job's log. A job log carries colour codes, and gh refuses to print those unless it is told it may."""
    path = "repos/%s/actions/jobs/%s/logs" % (repo, job_id)
    rc, out, err = gh(["api", "--allow-escape-sequences", path], 180)
    if rc != 0 and "unknown flag" in err:
        rc, out, err = gh(["api", path], 180)  # an older gh has no such flag and prints the log as it is
    return rc, out, err


def check_logs(repo, pr):
    """Read every Actions job log. Returns (job log count, [checks that cannot be read], [jobs whose log shows no test summary])."""
    jobs = 0
    unreadable = []
    quiet = []
    quiet_logs = []  # (name, log) per quiet job, so two jobs with one name never share a log
    summarized = set()
    runs = []  # (job name, -m marker filter, passed, deselected) per job, for the deselect check below
    name_count = {}  # how many checks carry each lower-case name; a roll-up may name only a job that is the one job of its name
    ran = False
    for item in pr.get("statusCheckRollup") or []:
        name = merge_gate.name_of(item)
        name_count[name.strip().lower()] = name_count.get(name.strip().lower(), 0) + 1
        m = JOB_URL.search(item.get("detailsUrl") or "") if item.get("__typename") != "StatusContext" else None
        if not m:
            unreadable.append(name)
            continue
        rc, out, err = job_log(repo, m.group(1))
        if rc != 0:
            refuse("could not fetch the CI log for job %r (%s); zero skips is not proven; the hub checks this one"
                   % (name, (err.strip() or "gh failed")[:200]))
        jobs += 1
        totals = {}
        count_jobs = COUNT_LINE_JOBS.get(repo.lower())
        seen, skips = scan_log(out, totals, counts_too=count_jobs is not None)
        runs.append((name, marker_filter(out), totals["passed"], totals["deselected"]))
        if skips:
            n, line = skips[0]
            refuse("job %r shows %d skipped or unclean test(s): %r; fix the skip, or the hub decides this one" % (name, n, line[:200]))
        if count_jobs is not None:
            counted, silent = count_report(out)
            need = count_jobs.get(name.strip().lower())
            if silent:
                refuse("job %r ran %s and that step printed no count above zero, so zero skips is not proven; the hub checks this one"
                       % (name, silent[0]))
            if need is None and counted:
                refuse("job %r prints count lines but how many it must show is not recorded (COUNT_LINE_JOBS), so zero skips is not "
                       "proven; the hub checks this one" % name)
            if need is not None and counted < need:
                refuse("job %r shows %d of %d count lines, so zero skips is not proven; if the branch is behind main, update it so CI "
                       "runs again, or the hub checks this one" % (name, counted, need))
        if seen:
            ran = True
            summarized.add(name.strip().lower())
        else:
            quiet.append(name)
            quiet_logs.append((name, out))
    bad = unmatched_deselect(runs)
    if bad:
        refuse("job %r shows %d deselected test(s) that no other job of this run is proved to have run (it needs a job with the opposite -m "
               "marker filter that passed exactly that many); fix the filter, or the hub decides this one" % bad)
    if not ran:
        refuse("could not find a test summary in the CI logs, so zero skips is not proven; the hub checks this one")

    def part_proved(part):
        # a check with exactly this name wins; only when there is none do its matrix legs ("<part> 0", "<part> 1"; one word after the
        # name) stand for it, and then there must be at least one and every one must be the only check of its name with a summary (issue 354)
        if name_count.get(part):
            return part in summarized and name_count[part] == 1
        legs = [n for n in name_count if n.startswith(part + " ") and " " not in n[len(part) + 1:].strip()]
        return bool(legs) and all(n in summarized and name_count[n] == 1 for n in legs)

    def rolls_up(log, own_name):
        parts = rollup_names(log)
        return bool(parts) and own_name.strip().lower() not in parts and all(part_proved(part) for part in parts)

    of_repo = REPO_QUIET_JOBS.get(repo.lower(), frozenset())

    def known_quiet(name):
        low = name.strip().lower()
        return low in QUIET_JOBS or (low in of_repo and name_count.get(low) == 1)

    unknown = [name for name, log in quiet_logs if not known_quiet(name) and not rolls_up(log, name)]
    if unknown and pr.get("headRefOid"):
        # a build-only job (the workflow at the checked commit shows no test command in it) is quiet on purpose
        build_only = build_only_jobs(repo, pr["headRefOid"], {n.strip().lower() for n in unknown})
        unknown = [n for n in unknown if n.strip().lower() not in build_only]
    if unknown:
        refuse("job %r is green but its log shows no test summary, and it is not a known non-test job (%s); it may be a test "
               "job that ran nothing, so zero skips is not proven; the hub checks this one"
               % (unknown[0], ", ".join(sorted(QUIET_JOBS | of_repo))))
    return jobs, unreadable, quiet


# ---- 5. the diff ---------------------------------------------------------------------------------------------------------

DEPLOY_WORDS = ("deploy", "release", "publish")
DEPLOY_FILES = {"deploy.sh", "deploy.yml", "procfile", "fly.toml", "vercel.json", "netlify.toml", "eas.json"}
TEST_DIRS = {"tests", "test", "__tests__"}
CI_RULE = "a file under .github/, where the workflows, actions and scripts the checks run on live"
ADDED_RULES = [
    (re.compile(r"_update_\d{4,}", re.I), "a Drupal update function (_update_ then 4 or more digits)"),
    (re.compile(r"_post_update_", re.I), "a Drupal post-update function"),
    (re.compile(r"function\s+\w*_deploy_\w+", re.I), "a Drupal deploy function"),
    (re.compile(r"hook_update_N", re.I), "hook_update_N"),
    (re.compile(r"CREATE\s+TABLE", re.I), "CREATE TABLE"),
    (re.compile(r"ALTER\s+TABLE", re.I), "ALTER TABLE"),
    (re.compile(r"DROP\s+TABLE", re.I), "DROP TABLE"),
    (re.compile(r"DROP\s+COLUMN", re.I), "DROP COLUMN"),
]


def path_rule(path):
    """The rule a changed path trips, or ''."""
    p = path.strip().lower()
    parts = p.split("/")
    dirs, base = parts[:-1], parts[-1]
    in_tests = any(d in TEST_DIRS for d in dirs)
    if any(d in ("migrations", "migration") for d in dirs):
        return "a folder named migrations"
    if base.endswith(".sql"):
        return "a .sql file"
    if p.endswith("prisma/schema.prisma"):
        return "the Prisma schema"
    if "alembic" in dirs:
        return "an alembic folder"
    if "db/migrate/" in "/" + p:
        return "a db/migrate folder"
    if base.endswith((".install", ".post_update.php", ".deploy.php")):
        return "a Drupal install, post-update or deploy file"
    if p.startswith(".github/workflows/") and any(w in base for w in DEPLOY_WORDS):
        return "a deploy, release or publish workflow"
    if parts[0] == ".github" and dirs:
        return CI_RULE
    if base in DEPLOY_FILES:
        return "a deploy file (%s)" % base
    if any(d in ("deploy", ".deploy") for d in dirs):
        return "a deploy folder"
    if not in_tests and re.match(r"^(docker-)?compose.*\.ya?ml$", base):
        return "a compose file"
    if not in_tests and base.startswith("dockerfile"):
        return "a Dockerfile"
    return ""


def patch_rule(patch):
    """(file, rule, line) for the first added patch line that trips a rule, or None."""
    current = "?"
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            current = line.rsplit(" b/", 1)[-1]
        elif line.startswith("+") and not line.startswith("+++"):
            for rx, name in ADDED_RULES:
                if rx.search(line):
                    return current, name, line[:120]
    return None


def unquote(name):
    """git puts a path with unusual characters in double quotes, with backslash escapes; give back the plain path."""
    name = name.strip()
    if len(name) >= 2 and name.startswith('"') and name.endswith('"'):
        inner = name[1:-1]
        try:
            return inner.encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
        except (UnicodeError, ValueError):
            return inner
    return name


def side(name):
    """The path from one side of a file header ("a/x", "b/x" or /dev/null), or ''."""
    name = unquote(name.split("\t")[0])
    if name == "/dev/null":
        return ""
    return name[2:] if name[:2] in ("a/", "b/") else name


def patch_paths(patch):
    """Every path named in the patch's file headers, old names and new, in order and once each.

    The list of changed files gives only the new names, so a migration that is renamed away or deleted would pass unseen.
    Only the header of each file is read (from its "diff --git" line to its first "@@"), never the changed lines themselves."""
    found = []
    in_header = False
    for line in patch.splitlines():
        got = []
        if line.startswith("diff --git "):
            in_header = True
            rest = line[len("diff --git "):]
            half = (len(rest) - 1) // 2
            if len(rest) % 2 == 1 and rest[half] == " " and side(rest[:half]) == side(rest[half + 1:]):
                got.append(side(rest[:half]))
        elif line.startswith("@@"):
            in_header = False
        elif in_header:
            for lead in ("rename from ", "rename to ", "copy from ", "copy to "):
                if line.startswith(lead):
                    got.append(unquote(line[len(lead):]))
            if line.startswith(("--- ", "+++ ")):
                got.append(side(line[4:]))
            m = re.match(r"^Binary files (.+) and (.+) differ$", line)
            if m:
                got += [side(m.group(1)), side(m.group(2))]
        for path in got:
            if path and path not in found:
                found.append(path)
    return found


def check_diff(number, repo):
    rc, names, err = gh(["pr", "diff", str(number), "-R", repo, "--name-only"], 120)
    if rc != 0 or not names.strip():
        refuse("could not read the list of changed files (%s); the hub checks this one" % ((err.strip() or "empty list")[:200]))
    rc, patch, err = gh(["pr", "diff", str(number), "-R", repo], 180)
    if rc != 0 or not patch.strip():
        refuse("could not read the patch (%s); the hub checks this one" % ((err.strip() or "empty patch")[:200]))
    where = "this change touches a database migration or a deploy step; the hub decides this one"
    paths = [p.strip() for p in names.splitlines() if p.strip()]
    for path in paths + [p for p in patch_paths(patch) if p not in paths]:
        rule = path_rule(path)
        if rule == CI_RULE:
            refuse("this change edits the CI itself; the hub merges this one (file %s, rule: %s)" % (path, rule))
        if rule:
            refuse("%s (file %s, rule: %s)" % (where, path, rule))
    hit = patch_rule(patch)
    if hit:
        refuse("%s (file %s, rule: added line with %s: %r)" % (where, hit[0], hit[1], hit[2]))
    return patch


# ---- the whole run -------------------------------------------------------------------------------------------------------

def facts(repo, pr, c, jobs, unreadable, quiet):
    title = " ".join((pr.get("title") or "").split())
    names = ", ".join(c["pass"])
    text = "%s PR %s (%s)" % (repo, pr.get("number"), title)
    detail = "%d checks: %s; 0 skipped, read from %d job logs" % (len(c["pass"]), names, jobs)
    unseen = "; not readable: %s; no test summary in: %s" % (", ".join(unreadable) or "none", ", ".join(quiet) or "none")
    return text, detail, unseen


def _gate_gh_lines(args):
    """merge_gate.gh_lines through THIS file's fixed gh: merge_gate reads the GH environment variable, and nothing in the environment may point the lock at another gh."""
    rc, out, err = gh(args, 120)
    if rc != 0:
        return None
    return [ln for ln in out.splitlines() if ln.strip()]


def check_fresh(pr, repo):
    """Job 317, 17 Dec 2026: refuse a head whose checks started before its base branch moved, the rule merge_gate.py applies (STALE). A base that moved only in
    files this pull request does not depend on is let through (merge_gate's relieve, the same one, through this file's gh); what cannot be told stays stale."""
    base = pr.get("baseRefName") or "main"
    rc, out, err = gh(["api", "repos/%s/commits/%s" % (repo, base), "--jq", '.sha + " " + .commit.committer.date'], 60)
    tip = out.split()
    if rc != 0 or len(tip) != 2:
        refuse("could not read the base branch %s to see whether the checks are stale (%s)" % (base, (err.strip() or out.strip() or "no answer")[:200]))
    stale = merge_gate.stale_line(pr, tip[0], tip[1])
    if not stale:
        return
    merge_gate.gh_lines = _gate_gh_lines
    note, why = merge_gate.relieve(repo, pr, tip[0])
    if note:
        return
    refuse("%s%s" % (stale, "; " + why if why else ""))


def run(number, repo, check_only):
    if not REPO_RX.match(repo):
        refuse("-R must look like OWNER/REPO")
    check_repo(repo)
    state_dir = os.path.expanduser(STATE_DIR)
    # narrow_lock.py's gates hold for its repo whatever the lock reads; the lock itself only decides whether a window is opened.
    gated = narrow_lock.applies(repo)
    locked = gated and narrow_lock.locked_now(gh, repo, state_dir)
    pr, why = read_pr(number, repo)
    if pr is None:
        refuse("could not read the pull request (%s)" % why[:200])
    check_state(pr)
    word, line, c, _ = merge_gate.verdict(pr)
    if word != "GREEN":
        refuse("the checks are not green (%s); wait or fix, then try again" % line)
    check_fresh(pr, repo)
    jobs, unreadable, quiet = check_logs(repo, pr)
    patch = check_diff(number, repo)
    head = pr["headRefOid"]
    if gated:
        if pr.get("baseRefName") != "main":
            refuse("this pull request does not merge into main; the hub decides this one")
        passed, files = narrow_lock.gate(gh, repo, number, head, patch)
    # The diff was read after the checks. Read the pull request once more: if its head moved in between, the diff that was
    # read may belong to a commit whose checks were never looked at.
    again, why = read_pr(number, repo)
    if again is None:
        refuse("could not read the pull request a second time (%s); the hub checks this one" % why[:200])
    if again.get("headRefOid") != head:
        refuse("the branch moved while it was being checked (head was %s, now %s); wait for the new checks, then try again"
               % (head[:8], (again.get("headRefOid") or "unknown")[:8]))
    if again.get("baseRefName") != pr.get("baseRefName"):
        refuse("the base branch was changed while the pull request was being checked; run it again")
    if gated:
        # the review takes minutes: what it was shown must still be what is there, and the checks still green
        if check_diff(number, repo) != patch or narrow_lock.pr_files(gh, repo, number) != files:
            refuse("the diff or the file list changed while it was being reviewed; run it again")
        if merge_gate.verdict(again)[0] != "GREEN":
            refuse("the checks stopped being green while it was being reviewed; wait, then try again")
    text, detail, nr = facts(repo, pr, c, jobs, unreadable, quiet)
    if gated:
        detail += "; went in alone, separate reviewer passed: %s" % passed
    if check_only:
        print("WOULD MERGE %s head %s on green (%s%s)" % (text, head[:8], detail, nr))
        return 0
    merge = ["pr", "merge", str(number), "-R", repo, "--squash", "--delete-branch", "--match-head-commit", head]
    url = pr.get("url") or "https://github.com/%s/pull/%s" % (repo, number)
    day = datetime.date.today()
    with narrow_lock.window(gh, repo, state_dir) if locked else contextlib.nullcontext():
        if gated:
            narrow_lock.record(state_dir, url, pr.get("title"), "trying", day)
        rc, out, err = gh(merge, 180)
    refused = "gh would not merge: %s" % (err.strip() or out.strip() or "no message")
    if rc != 0 and not gated:
        refuse(refused)
    # Read the pull request whatever gh returned: an error can follow a merge that happened.
    after, why = read_pr(number, repo)
    oid = ((after or {}).get("mergeCommit") or {}).get("oid") or ""
    merged = bool(after) and (after.get("state") or "").upper() == "MERGED" and bool(oid)
    if gated and merged:
        narrow_lock.record(state_dir, url, pr.get("title"), "in", day)
    elif gated and after and rc not in (0, 127):   # 127: gh timed out or did not run, so GitHub may still be merging
        narrow_lock.record(state_dir, url, pr.get("title"), "out", day)
    if rc != 0 and not merged:
        refuse(refused)
    if not merged:
        print("MERGE NOT CONFIRMED: gh said the merge went through but the pull request does not show MERGED with a merge commit; "
              "look at it by hand. The roll-up line was not written.")
        return 1
    note = "- %s %s squash-merged %s on green (%s; lane_merge.py)." % (
        merge_gate.clock(), text, oid[:8], detail)
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, "merge-rollup-%s.md" % datetime.date.today().isoformat())
    with open(path, "a", encoding="utf-8") as f:
        f.write(note + "\n")
    print(note)
    print(nr.lstrip("; "))
    print("MERGED")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("pr", type=int)
    ap.add_argument("-R", "--repo", required=True)
    ap.add_argument("--check", action="store_true", help="check everything and print the verdict; merge nothing, write nothing")
    a = ap.parse_args(argv)
    try:
        return run(a.pr, a.repo, a.check)
    except (Refused, narrow_lock.Stop) as e:
        print("REFUSED: %s" % e)
        return 1


if __name__ == "__main__":
    if not sys.flags.isolated:
        print("REFUSED: run it as: %s (-I keeps a stray file or a PYTHON variable from changing what runs)" % RUN_FORM)
        sys.exit(2)
    sys.exit(main())
