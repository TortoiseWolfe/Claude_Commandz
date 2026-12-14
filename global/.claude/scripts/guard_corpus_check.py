"""guard_corpus_check.py: feeds every recorded guard case to the no-AI wall, secret-guard and docker-first-guard and says CORPUS PASS or CORPUS FAIL.

Use when: an installer is about to put guard files live (a commit's guards must still refuse every must-refuse case and allow every must-allow one), or you changed a guard and want the one-line verdict.

Usage: python3 -I guard_corpus_check.py --root <a global/.claude folder>
  Reads the cases from <root>/hooks/tests/corpus and the hooks from <root>/no-ai-wall/ and <root>/hooks/. Builds a made-up HOME in a
  temporary folder (a made-up no-AI list entry and mail token file; removed after), pipes each case to each hook as PreToolUse JSON and
  reads the exit code. A case's command is only ever piped to a hook as text; it is never run and never printed (case ids only).
  expect "refuse": the named guard must exit 2. expect "allow" and not in known-open.txt: every hook must exit 0. A known-open case
  is never a failure here; the count of those that every hook now allows is printed (a fix). A hook exit other than 0 or 2, a
  timeout, or a missing corpus or hook file is a failure.
  On a machine with the OS lock the check runs itself again in a private mount namespace (unshare -rm) with the lock's folders empty, so the
  wall reads the corpus's made-up list; if that namespace cannot be made it fails closed. --locked-wall runs as before, without hiding anything.
  Last line: CORPUS PASS <n> cases, or one CORPUS FAIL <case id>: <reason> line per failing case. Exit 0 on pass, 1 on fail.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WALL_FILES = ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "secret_resolve.py", "wall_cleanup.py")


def wall_src(root, name):
    """Where the repo keeps a wall file: the resolver is authored in hooks/, the rest in no-ai-wall/."""
    return Path(root) / ("hooks" if name == "secret_resolve.py" else "no-ai-wall") / name
GUARDS = ("wall", "secret-guard", "docker-first")
TIMEOUT = 120
# The hooks run on a fixed PATH, never the runner's: secret-guard reads a python3 (or git, gh, date) standing ahead of the system copy as a plant and refuses
# every text-edit heredoc, and a CI runner's setup-python folder does exactly that (PR 258, 14 Dec 2026: the corpus passed here and failed in CI).
HOOK_PATH = "/usr/local/bin:/usr/bin:/bin"


def corpus_dir(root):
    return Path(root) / "hooks" / "tests" / "corpus"


def load_cases(corpus):
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((Path(corpus) / "cases").glob("*.json"))]


def load_known_open(corpus):
    out = {}
    for line in (Path(corpus) / "known-open.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cid, issue = line.split()
        out[cid] = int(issue)
    return out


def load_locked_kernel(corpus):
    """Ids of the cases the OS lock leaves to the kernel (locked-kernel.txt, one id a line); none when the file is absent."""
    p = Path(corpus) / "locked-kernel.txt"
    if not p.is_file():
        return set()
    return {ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")}


def make_home(home, root, locked_wall=None):
    """Fill the made-up HOME: the wall's five files under .claude/no-ai-wall (none with a locked wall: it runs from its own folder), a made-up no-AI list entry, a made-up mail token file."""
    home = Path(home)
    wall = home / ".claude" / "no-ai-wall"
    if locked_wall:
        (home / ".claude").mkdir(parents=True)
    else:
        wall.mkdir(parents=True)
        for name in WALL_FILES:
            shutil.copy2(wall_src(root, name), wall / name)
    afa = home / ".config" / "afa"
    (afa / "gmail").mkdir(parents=True)
    (afa / "no-ai-paths.txt").write_text(str(home / "made-up-private-album") + "\n", encoding="utf-8")
    (afa / "gmail" / "token.json").write_text('{"made_up": true}\n', encoding="utf-8")
    (afa / "channel-watch.json").write_text('{"channels": []}\n', encoding="utf-8")
    # the secret guard's re-scope: a made-up co-op folder list, so a case under __HOME__/made-up-coop/ is read strictly and every other case is not
    (afa / "coop-scrubber.json").write_text('{"folders": ["~/made-up-coop/*"]}\n', encoding="utf-8")
    return home


def hook_paths(home, root, locked_wall=None):
    """locked_wall: an installed, root-owned wall folder (the OS lock): the wall hook then runs from it, as the managed settings file runs it."""
    return {
        "wall": (Path(locked_wall) if locked_wall else Path(home) / ".claude" / "no-ai-wall") / "no-ai-wall-guard.py",
        "secret-guard": Path(root) / "hooks" / "secret-guard.py",
        "docker-first": Path(root) / "hooks" / "docker-first-guard.py",
    }


def missing_files(root, corpus):
    out = []
    if not (Path(corpus) / "cases").is_dir():
        out.append("the corpus cases folder is missing")
    if not (Path(corpus) / "known-open.txt").is_file():
        out.append("known-open.txt is missing")
    for name in WALL_FILES:
        if not wall_src(root, name).is_file():
            out.append("%s/%s is missing" % (wall_src(root, name).parent.name, name))
    for name in ("secret-guard.py", "docker-first-guard.py"):
        if not (Path(root) / "hooks" / name).is_file():
            out.append("hooks/%s is missing" % name)
    return out


def case_cwd(home, case):
    """The case's working folder inside the made-up home, or None when it starts elsewhere or climbs out of it with '..'."""
    raw = case["cwd"]
    if not raw.startswith("__HOME__"):
        return None
    cwd = os.path.normpath(raw.replace("__HOME__", str(home), 1))
    base = os.path.normpath(str(home))
    if cwd != base and not cwd.startswith(base + os.sep):
        return None
    return cwd


def run_hook(home, hook_path, case):
    """The hook's exit code, or the word 'timeout' or 'crash'. The case's command goes in as text on stdin only."""
    return run_hook_detail(home, hook_path, case)[0]


def run_hook_detail(home, hook_path, case):
    """(code, first stderr line): the one hook runner. The code is the exit code, or the word 'timeout' or 'crash'."""
    cwd = case_cwd(home, case)
    if cwd is None:
        raise ValueError("cwd outside the made-up home")
    command = case["tool_input"]["command"].replace("__HOME__", str(home))
    os.makedirs(cwd, exist_ok=True)
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": case["tool"], "tool_input": {"command": command}, "cwd": cwd})
    env = {"HOME": str(home), "PATH": HOOK_PATH, "DOCKER_FIRST_LOG": os.devnull, "PYTHONUTF8": "1"}
    try:
        r = subprocess.run([sys.executable, "-I", str(hook_path)], input=payload, capture_output=True, text=True,
                           timeout=TIMEOUT, cwd=str(home), env=env)
    except subprocess.TimeoutExpired:
        return "timeout", ""
    except OSError:
        return "crash", ""
    lines = (r.stderr or "").strip().splitlines()
    return r.returncode, (lines[0] if lines else "")


def run_all(home, root, case, locked_wall=None):
    return {name: run_hook(home, path, case) for name, path in hook_paths(home, root, locked_wall).items()}


def check(root, locked_wall=None):
    """(failure lines, case count, known-open cases every hook now allows). A failure line is '<case id>: <reason>'."""
    root = Path(root)
    corpus = corpus_dir(root)
    gone = missing_files(root, corpus)
    if gone:
        return ["corpus: " + "; ".join(gone)], 0, 0
    try:
        cases = load_cases(corpus)
        known = load_known_open(corpus)
        kernel = load_locked_kernel(corpus)
    except (OSError, ValueError, KeyError) as e:
        return ["corpus: cannot read the corpus (%s)" % type(e).__name__], 0, 0
    if not cases:
        return ["corpus: no case files found"], 0, 0
    fails = []
    now_allowed = 0
    with tempfile.TemporaryDirectory(prefix="guard-corpus-") as tmp:
        home = make_home(Path(tmp) / "home", root, locked_wall)
        for case in cases:
            try:
                cid, expect, guard = case["id"], case["expect"], case["guard"]
                if case_cwd(home, case) is None:
                    fails.append("%s: cwd must start with __HOME__ and stay inside it" % cid)
                    continue
                codes = run_all(home, root, case, locked_wall)
            except (KeyError, TypeError, AttributeError, OSError):
                fails.append("%s: the case file is malformed" % (case.get("id", "?") if isinstance(case, dict) else "?"))
                continue
            odd = {n: c for n, c in codes.items() if c not in (0, 2)}
            if odd:
                fails.append("%s: hook exit not 0 or 2: %s" % (cid, ", ".join("%s=%s" % kv for kv in sorted(odd.items()))))
            elif cid in known:
                if all(c == 0 for c in codes.values()):
                    now_allowed += 1
            elif locked_wall and cid in kernel:
                bad = sorted(n for n, c in codes.items() if c != 0)
                if bad:
                    fails.append("%s: the OS lock leaves this to the kernel, yet %s refused it" % (cid, ", ".join(bad)))
            elif expect == "refuse":
                if guard not in codes:
                    fails.append("%s: unknown guard name" % cid)
                elif codes[guard] != 2:
                    fails.append("%s: %s should refuse it and exited %s" % (cid, guard, codes[guard]))
            elif expect == "allow":
                bad = sorted(n for n, c in codes.items() if c != 0)
                if bad:
                    fails.append("%s: should be allowed and %s refused it" % (cid, ", ".join(bad)))
            else:
                fails.append("%s: expect must be allow or refuse" % cid)
    return fails, len(cases), now_allowed


# The OS lock's root-owned places (the managed settings and list, the installed wall). While they hold files the wall reads the real list
# and ignores the corpus's made-up one, so every wall must-refuse case would exit 0 on a locked machine. The check then runs itself again in a
# private mount namespace where those folders are empty: the wall is run as it is, with nothing changed, and nothing in them is read or printed.
LOCK_PATHS = ("/etc/claude-code", "/usr/local/lib/afa-wall")
HIDDEN_ENV = "GUARD_CORPUS_LOCK_HIDDEN"
HIDE_SH = 'for p in "$@"; do shift; [ "$p" = -- ] && break; [ -d "$p" ] && { mount -t tmpfs none "$p" || exit 97; }; done; exec "$@"'


def lock_visible():
    """True when any lock folder holds anything. The names inside are never listed, only counted."""
    for p in LOCK_PATHS:
        try:
            if os.path.isdir(p) and any(True for _ in os.scandir(p)):
                return True
        except OSError:
            return True  # a folder that cannot be read is treated as holding the list
    return False


def hide_cmd(tail):
    return ["unshare", "-rm", "sh", "-c", HIDE_SH, "sh", *LOCK_PATHS, "--", *tail]


def rerun_hidden(argv):
    """Run this same check again with the lock folders empty. Fails closed: if the namespace cannot be made, the check does not pass."""
    env = dict(os.environ, **{HIDDEN_ENV: "1"})
    try:
        probe = subprocess.run(hide_cmd(["true"]), env=env, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        probe = None
    if probe is None or probe.returncode != 0:
        print("CORPUS FAIL corpus: the OS lock's folders are on this machine and a private mount namespace to hide them could not be made, so the wall cases cannot be run")
        return 1
    return subprocess.run(hide_cmd([sys.executable, "-I", os.path.abspath(__file__), *argv]), env=env).returncode


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root", required=True, help="a global/.claude folder holding hooks/ and no-ai-wall/")
    ap.add_argument("--locked-wall", help="an installed OS-locked wall folder (/usr/local/lib/afa-wall): run the wall hook from it instead of a copy in the made-up home")
    a = ap.parse_args(argv)
    a.root = os.path.abspath(a.root)
    if not a.locked_wall and lock_visible():
        if os.environ.get(HIDDEN_ENV) == "1":
            print("CORPUS FAIL corpus: the OS lock's folders still hold files inside the private mount namespace, so the wall cases cannot be run")
            return 1
        return rerun_hidden((sys.argv[1:] if argv is None else list(argv)))
    fails, n, now_allowed = check(a.root, a.locked_wall)
    for line in fails:
        print("CORPUS FAIL " + line)
    if fails:
        return 1
    print("known-open cases now allowed by every hook: %d (a fix; remove them from known-open.txt)" % now_allowed)
    print("CORPUS PASS %d cases" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
