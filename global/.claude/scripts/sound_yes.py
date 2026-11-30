#!/usr/bin/env python3
"""sound_yes.py: Jonathan's recorded yes to a sound change, and the questions the merge and publish guards ask of it. No model.

His decision (30 Nov 2026, his card, pick "Yes, gate it"): "Your ear is the last gate for every sound change. Merge and publish
are blocked on both machines until the sound check passes and you say yes to one 8-bar clip captured from the real game."

This file is the one place that knows what that rule needs. merge_gate.py (the hub's merge verdict) and
hooks/sound-gate-guard.py (the refusal on both machines) both import it, so they cannot disagree.

A sound pull request is one that touches what a player hears (REPOS below: the audio folders and the playback code), or the gate
itself. It may merge only when BOTH hold, for the pull request's current head commit:
  1. the "Sound gate" check on that head is green (the script in scripthammer-stage-play that scores the whole mix against the build
     he called fine; ScriptHammer has no such check, so there only his yes counts), and
  2. his yes is on record: one JSON file per head commit, written by the hub with `record` after he heard the 8-bar clip.
A push changes the head, so the old yes stops applying by itself.

The record:   <state>/sound-yes/<owner>--<repo>/<40-character commit>.json   (state = ~/.claude/state; SOUND_YES_DIR replaces the folder)
  {"schema": 1, "kind": "pr" or "state", "repo": "OWNER/REPO", "head": "<40 hex>", "pr": N or null, "said": "yes" or "no",
   "his_words": "<his words, verbatim>", "clip": "<path of the 8-bar clip>", "clip_sha256": "<64 hex>", "heard_build": "<commit he heard as A>",
   "heard_tree": "<sha256 of the head's sound files>", "recorded_by": "hub", "recorded_on": "YYYY-MM-DD"}
It cannot live in the pull request (committing it would change the head it vouches for). "kind": "state" is a yes to a build rather than a
pull request: the live game he called fine, or the merged result when two sound pull requests landed in a row.

Publish. What is published is a checkout's files, not a pull request. `publish-ok` asks whether the sound files of that checkout (HEAD,
nothing uncommitted) match "heard_tree" of some record that says yes: the same yes, read from the same folder. A checkout whose sound
was never heard by him is refused, however green its merge was.

  sound_yes.py record --repo R (--pr N | --state) --head SHA --words TEXT --clip FILE --checkout DIR [--heard-build SHA] [--said yes|no] [--replace]
  sound_yes.py verify --repo R --head SHA [--pr N]      prints YES or NO with the reason; exit 0 / 1
  sound_yes.py show   --repo R --head SHA               prints the record
  sound_yes.py path   --repo R --head SHA               prints where the record lives
  sound_yes.py publish-ok --repo R --checkout DIR [--rev HEAD]

record never takes his words from anywhere but --words, which the hub quotes from his card. It refuses to overwrite a record without
--replace, and for a pull request it reads GitHub first: the head must be the pull request's current head and the Sound gate must be green.
Exit codes: 0 ok, 1 refused or not yes, 2 could not read.
Test hooks: GH names the gh program; SOUND_YES_DIR the record folder.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

SCHEMA = 1
GATE_CHECK = "Sound gate"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REPO_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")

# Guarded repos (lower case). "heard": folders whose files a player hears. "guard": the gate's own files, which need his yes too
# (a gate loosened in a pull request is a loosened ear) but are not part of the published sound. "gate_check": the repo runs the Sound
# gate workflow. "publish": its publish step is `base44 deploy`, which the hook reads; ScriptHammer publishes by merging to main.
REPOS = {
    "tortoisewolfe/scripthammer-stage-play": {
        "heard": ["public/audio", "src/game/sound", "src/game/performance", "src/game/playback", "tools/performance-playback"],
        "guard": ["tools/sound-gate", ".github/workflows/sound-gate.yml"],
        "gate_check": True,
        "publish": True,
    },
    "tortoisewolfe/scripthammer": {
        "heard": ["src/lib/cod/audio"],
        "guard": [],
        "gate_check": False,
        "publish": False,
    },
}


def norm(repo):
    r = (repo or "").strip().lower()
    if not REPO_NAME.match(r):
        raise ValueError("not an OWNER/REPO name: %r" % repo)
    return r


def cfg_of(repo):
    try:
        return REPOS.get(norm(repo))
    except ValueError:
        return None


def yes_root():
    return os.environ.get("SOUND_YES_DIR") or os.path.expanduser("~/.claude/state/sound-yes")


def repo_dir(repo):
    return os.path.join(yes_root(), norm(repo).replace("/", "--"))


def yes_path(repo, head):
    if not HEX40.match(head or ""):
        raise ValueError("a head commit is 40 lower-case hex characters, got %r" % head)
    return os.path.join(repo_dir(repo), head + ".json")


def under(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def sound_files(repo, files):
    """The files of a change that make it a sound change (what is heard, or the gate itself)."""
    cfg = cfg_of(repo)
    if not cfg:
        return []
    folders = cfg["heard"] + cfg["guard"]
    return [f for f in files if any(under(f, d) for d in folders)]


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), ""
    except FileNotFoundError:
        return None, "no record"
    except (OSError, ValueError) as e:
        return None, "the record cannot be read (%s)" % type(e).__name__


def judge(d, repo, head):
    """(True, "") when d is a valid yes for repo at head, else (False, why)."""
    if not isinstance(d, dict) or d.get("schema") != SCHEMA:
        return False, "the record is not a schema %d record" % SCHEMA
    if norm(d.get("repo") or "x/x") != norm(repo):
        return False, "the record is for another repo (%s)" % d.get("repo")
    if d.get("head") != head:
        return False, "the record is for commit %s, not %s" % (str(d.get("head"))[:8], head[:8])
    if d.get("said") != "yes":
        return False, "Jonathan said %r to this commit" % d.get("said")
    words = d.get("his_words")
    if not isinstance(words, str) or not words.strip():
        return False, "the record holds none of his words"
    if d.get("recorded_by") != "hub":
        return False, "the record was not written by the hub"
    sha = d.get("clip_sha256")
    if not isinstance(sha, str) or not HEX64.match(sha):
        return False, "the record names no clip hash"
    clip = d.get("clip")
    if isinstance(clip, str) and os.path.isfile(clip):
        if sha256_file(clip) != sha:
            return False, "the clip file no longer matches the clip he heard"
    return True, ""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_yes(repo, head, pr=None):
    """(True, note) when his yes for this pull request's head is on record, else (False, reason)."""
    try:
        path = yes_path(repo, head)
    except ValueError as e:
        return False, "no yes can be found: %s" % e
    d, why = load(path)
    if d is None:
        return False, "no yes of Jonathan's is recorded for commit %s (%s: %s)" % (head[:8], why, path)
    ok, why = judge(d, repo, head)
    if not ok:
        return False, "his recorded yes for commit %s does not hold: %s (%s)" % (head[:8], why, path)
    if pr is not None and (d.get("kind", "pr") != "pr" or d.get("pr") != pr):
        return False, "the record for commit %s is not for pull request %s (%s)" % (head[:8], pr, path)
    return True, "his yes for commit %s is recorded (%s)" % (head[:8], d.get("recorded_on", "undated"))


def gate_ok(rollup):
    """True when every item called Sound gate in the roll-up is a finished success, and there is at least one."""
    items = [i for i in rollup or [] if (i.get("name") or i.get("context")) == GATE_CHECK]
    if not items:
        return False
    for i in items:
        if i.get("__typename") == "StatusContext" or "context" in i:
            if (i.get("state") or "").upper() != "SUCCESS":
                return False
        elif (i.get("status") or "").upper() != "COMPLETED" or (i.get("conclusion") or "").upper() != "SUCCESS":
            return False
    return True


def gh_run(args, cwd=None):
    gh = os.environ.get("GH", "gh")
    try:
        return subprocess.run([gh] + args, capture_output=True, text=True, timeout=60, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired):
        return None


def pr_files(repo, number, cwd=None):
    """Every file name the pull request changes, or None when GitHub cannot be read."""
    r = gh_run(["api", "--paginate", "repos/%s/pulls/%s/files" % (repo, number), "--jq", ".[].filename"], cwd)
    if r is None or r.returncode != 0:
        return None
    return [line for line in r.stdout.splitlines() if line.strip()]


def merge_block(repo, number, head, rollup, cwd=None, files=None):
    """None when this pull request may merge as far as sound goes; else the reason, in plain words.
    A repo that is not guarded, or a change that touches no sound, is not held."""
    cfg = cfg_of(repo)
    if not cfg:
        return None
    if files is None:
        files = pr_files(repo, number, cwd)
    if files is None:
        return "GitHub would not say which files pull request %s changes, so whether it touches sound is not known" % number
    hit = sound_files(repo, files)
    if not hit:
        return None
    waits = []
    if cfg["gate_check"] and not gate_ok(rollup):
        waits.append("the %s check to pass on its head commit (it has not)" % GATE_CHECK)
    ok, why = read_yes(repo, head, number) if head else (False, "GitHub gave no head commit")
    if not ok:
        waits.append(why)
    if not waits:
        return None
    shown = ", ".join(hit[:3]) + (" and %d more" % (len(hit) - 3) if len(hit) > 3 else "")
    return ("this pull request touches what a player hears (%s). It waits for: %s. Merging and publishing both wait for his ear, "
            "and a sound change is never ordinary maintenance." % (shown, "; and ".join(waits)))


def git_out(checkout, *args):
    try:
        r = subprocess.run(["git", "-C", checkout] + list(args), capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def tree_hash(checkout, rev, repo):
    """sha256 of the listing of the heard files at rev (modes, blob ids and paths), or None when git cannot say."""
    cfg = cfg_of(repo)
    if not cfg:
        return None
    out = git_out(checkout, "ls-tree", "-r", rev, "--", *cfg["heard"])
    return None if out is None else hashlib.sha256(out).hexdigest()


def publish_ok(repo, checkout, rev="HEAD"):
    """(True, note) when the sound files of this checkout are a state he said yes to, else (False, reason)."""
    cfg = cfg_of(repo)
    if not cfg or not cfg.get("publish"):
        return True, "not a guarded publish"
    dirty = git_out(checkout, "status", "--porcelain", "--untracked-files=all", "--", *cfg["heard"])
    if dirty is None:
        return False, "git could not read the checkout, so its sound files cannot be compared"
    if dirty.strip():
        return False, "the checkout has sound files that are not committed, so nobody has listened to what would be published"
    here = tree_hash(checkout, rev, repo)
    if here is None:
        return False, "git could not read the sound files of %s" % rev
    folder = repo_dir(repo)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []
    for n in names:
        d, _ = load(os.path.join(folder, n))
        if isinstance(d, dict) and n == "%s.json" % d.get("head") and judge(d, repo, d.get("head"))[0] and d.get("heard_tree") == here:
            return True, "these sound files are the ones he said yes to at commit %s" % str(d["head"])[:8]
    return False, ("these sound files (fingerprint %s) are not any build he has said yes to; the pull request that changed them needs "
                   "his yes, then a yes on the merged build if it differs" % here[:12])


def record(a):
    try:
        repo = norm(a.repo)
        path = yes_path(repo, a.head)
    except ValueError as e:
        print("refused: %s" % e, file=sys.stderr)
        return 1
    cfg = cfg_of(repo)
    if not cfg:
        print("refused: %s is not a repo the sound gate guards" % repo, file=sys.stderr)
        return 1
    if not (a.words or "").strip():
        print("refused: --words must hold his words, quoted from his card", file=sys.stderr)
        return 1
    if not os.path.isfile(a.clip):
        print("refused: the clip %s is not a file" % a.clip, file=sys.stderr)
        return 1
    if os.path.exists(path) and not a.replace:
        print("refused: a record already exists for this commit (%s); pass --replace to supersede it" % path, file=sys.stderr)
        return 1
    if a.state == (a.pr is not None) or (a.pr is not None and a.pr < 1):
        print("refused: give --pr N for a pull request, or --state for a yes to a build", file=sys.stderr)
        return 1
    if a.pr is not None:
        r = gh_run(["pr", "view", str(a.pr), "-R", repo, "--json", "headRefOid,statusCheckRollup,state"])
        try:
            pr = json.loads(r.stdout) if r is not None and r.returncode == 0 else None
        except ValueError:
            pr = None
        if pr is None:
            print("could not read pull request %s from GitHub" % a.pr, file=sys.stderr)
            return 2
        if pr.get("headRefOid") != a.head:
            print("refused: %s is not the head of pull request %s now (%s); he must hear the build that would merge"
                  % (a.head[:8], a.pr, str(pr.get("headRefOid"))[:8]), file=sys.stderr)
            return 1
        if cfg["gate_check"] and not gate_ok(pr.get("statusCheckRollup")):
            print("refused: the %s check is not green on this head; his ear comes after the sound check, never instead of it" % GATE_CHECK,
                  file=sys.stderr)
            return 1
    tree = tree_hash(a.checkout, a.head, repo)
    if tree is None:
        print("refused: the checkout %s does not hold commit %s" % (a.checkout, a.head[:8]), file=sys.stderr)
        return 1
    rec = {
        "schema": SCHEMA, "kind": "state" if a.state else "pr", "repo": repo, "head": a.head, "pr": a.pr, "said": a.said,
        "his_words": a.words.strip(), "clip": os.path.abspath(a.clip), "clip_sha256": sha256_file(a.clip),
        "heard_build": a.heard_build or "", "heard_tree": tree, "recorded_by": "hub",
        "recorded_on": datetime.date.today().isoformat(),
    }
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    print("recorded %s for %s at %s" % (a.said, repo, a.head))
    print(path)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("record")
    p.add_argument("--repo", required=True)
    p.add_argument("--pr", type=int)
    p.add_argument("--state", action="store_true")
    p.add_argument("--head", required=True)
    p.add_argument("--words", required=True)
    p.add_argument("--clip", required=True)
    p.add_argument("--checkout", required=True)
    p.add_argument("--heard-build", default="")
    p.add_argument("--said", choices=["yes", "no"], default="yes")
    p.add_argument("--replace", action="store_true")
    for name in ("verify", "show", "path"):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True)
        p.add_argument("--head", required=True)
        p.add_argument("--pr", type=int)
    p = sub.add_parser("publish-ok")
    p.add_argument("--repo", required=True)
    p.add_argument("--checkout", required=True)
    p.add_argument("--rev", default="HEAD")
    a = ap.parse_args(argv)
    if a.cmd == "record":
        return record(a)
    if a.cmd == "publish-ok":
        ok, note = publish_ok(a.repo, a.checkout, a.rev)
        print(("YES " if ok else "NO ") + note)
        return 0 if ok else 1
    try:
        path = yes_path(a.repo, a.head)
    except ValueError as e:
        print("NO %s" % e)
        return 1
    if a.cmd == "path":
        print(path)
        return 0
    if a.cmd == "show":
        d, why = load(path)
        if d is None:
            print("NO %s (%s)" % (why, path))
            return 1
        print(json.dumps(d, indent=1, sort_keys=True))
        return 0
    ok, note = read_yes(a.repo, a.head, a.pr)
    print(("YES " if ok else "NO ") + note)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
