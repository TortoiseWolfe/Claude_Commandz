"""test_guard_corpus.py: feeds every case in tests/corpus/cases/ to the three Bash guards and checks the result against the case's label.

Use when: a guard changed (or a refusal was wrong) and you need to know which recorded commands now pass or fail.

The guards are the no-AI wall (global/.claude/no-ai-wall/no-ai-wall-guard.py, copied into a made-up HOME with its three siblings),
secret-guard.py and docker-first-guard.py. Each gets the case as PreToolUse JSON on stdin, with HOME set to a made-up folder that holds a
made-up no-AI list entry and a made-up mail token file. Exit 2 is a refusal, exit 0 an allow. A case's command is only ever fed to a hook as
text; nothing here runs it.

Assertions (no skip, no xfail, no deselect):
  a. expect "refuse": the named guard exits 2.
  b. expect "allow", id not in corpus/known-open.txt: every hook exits 0.
  c. id in known-open.txt: the case has expect "allow", its named guard still exits 2 and every other hook exits 0 (a fixed case must leave the list).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GLOBAL_CLAUDE = HOOKS.parent
CORPUS = Path(__file__).resolve().parent / "corpus"
CASES_DIR = CORPUS / "cases"
KNOWN_OPEN = CORPUS / "known-open.txt"
WALL_FILES = ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "wall_cleanup.py")
KEYS = ("id", "source", "tool", "tool_input", "cwd", "guard", "expect", "why", "issue")
GUARDS = ("wall", "secret-guard", "docker-first")
# Any machine's home folder, written out or in the dashed form Claude Code uses for its project folders.
HOME_SHAPES = re.compile(r"/home/|/Users/|/root/|-home-|-Users-")
TOKEN_SHAPES = (
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
    re.compile(r"xox[abpr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
)
# A run of 32 or more key characters that mixes letters and digits (a random key or hash). A "/" ends a run, so a folder path such as
# /tmp/claude-1000/__SCRATCH__/scratchpad is read segment by segment, and a long all-letter name is not a key.
LONG_RUN = re.compile(r"[A-Za-z0-9+_-]{32,}")


def looks_like_key(run):
    return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)


def load_cases():
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(CASES_DIR.glob("*.json"))]


def load_known_open():
    out = {}
    for line in KNOWN_OPEN.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cid, issue = line.split()
        out[cid] = int(issue)
    return out


CASES = load_cases()
KNOWN = load_known_open()
IDS = [c["id"] for c in CASES]


@pytest.fixture(scope="module")
def made_up_home(tmp_path_factory):
    home = tmp_path_factory.mktemp("corpus-home")
    wall = home / ".claude" / "no-ai-wall"
    wall.mkdir(parents=True)
    for name in WALL_FILES:
        shutil.copy2(GLOBAL_CLAUDE / "no-ai-wall" / name, wall / name)
    afa = home / ".config" / "afa"
    (afa / "gmail").mkdir(parents=True)
    (afa / "no-ai-paths.txt").write_text(str(home / "made-up-private-album") + "\n", encoding="utf-8")
    (afa / "gmail" / "token.json").write_text('{"made_up": true}\n', encoding="utf-8")
    return home


_results = {}


def run_hook(home, hook_argv, case):
    assert case["cwd"].startswith("__HOME__"), "%s: cwd must start with __HOME__" % case["id"]
    cwd = case["cwd"].replace("__HOME__", str(home))
    command = case["tool_input"]["command"].replace("__HOME__", str(home))
    os.makedirs(cwd, exist_ok=True)
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": case["tool"], "tool_input": {"command": command}, "cwd": cwd})
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DOCKER_FIRST_LOG": os.devnull, "PYTHONUTF8": "1"}
    r = subprocess.run([sys.executable, "-I"] + hook_argv, input=payload, capture_output=True, text=True, timeout=120, cwd=str(home), env=env)
    return r.returncode


def run_all(home, case):
    key = (str(home), case["id"])
    if key not in _results:
        hooks = {
            "wall": [str(home / ".claude" / "no-ai-wall" / "no-ai-wall-guard.py")],
            "secret-guard": [str(HOOKS / "secret-guard.py")],
            "docker-first": [str(HOOKS / "docker-first-guard.py")],
        }
        _results[key] = {name: run_hook(home, argv, case) for name, argv in hooks.items()}
    return _results[key]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_case(case, made_up_home):
    codes = run_all(made_up_home, case)
    assert all(c in (0, 2) for c in codes.values()), "a hook crashed or exited oddly: %r" % codes
    cid = case["id"]
    if cid in KNOWN:
        assert case["expect"] == "allow", "known-open case %s must have expect allow" % cid
        assert codes[case["guard"]] == 2, "known-open case %s is no longer refused by %s (%r): remove it from known-open.txt" % (cid, case["guard"], codes)
        others = {k: v for k, v in codes.items() if k != case["guard"]}
        assert all(c == 0 for c in others.values()), "known-open case %s is also refused by another hook: %r" % (cid, others)
    elif case["expect"] == "refuse":
        assert codes[case["guard"]] == 2, "%s should be refused by %s: %r" % (cid, case["guard"], codes)
    else:
        assert case["expect"] == "allow"
        assert all(c == 0 for c in codes.values()), "%s should be allowed by every hook: %r" % (cid, codes)


def test_known_open_entries_are_real():
    by_id = {c["id"]: c for c in CASES}
    for cid in KNOWN:
        assert cid in by_id, "known-open.txt names %s, which has no case file" % cid
        assert by_id[cid]["expect"] == "allow", "known-open case %s must have expect allow" % cid


def test_case_files_are_valid_and_clean():
    assert CASES, "no case files found"
    assert len(set(IDS)) == len(IDS), "duplicate case ids"
    for path in sorted(CASES_DIR.glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        assert path.stem == case["id"], "%s: file name must be the case id" % path.name
        assert set(case) == set(KEYS), "%s: keys must be exactly %r" % (path.name, KEYS)
        assert case["tool"] == "Bash"
        assert case["guard"] in GUARDS and case["expect"] in ("allow", "refuse")
        assert isinstance(case["tool_input"].get("command"), str) and case["tool_input"]["command"]
        assert case["issue"] is None or isinstance(case["issue"], int)
        assert isinstance(case["why"], str) and case["why"] and isinstance(case["source"], str) and isinstance(case["cwd"], str)
        assert case["cwd"].startswith("__HOME__"), "%s: cwd must start with __HOME__" % path.name
        text = path.read_text(encoding="utf-8")
        assert not HOME_SHAPES.search(text), "%s holds a home folder path; write __HOME__" % path.name
        for shape in TOKEN_SHAPES:
            m = shape.search(text)
            assert not m, "%s: text that looks like a token (%s)" % (path.name, shape.pattern)
        keys = [r for r in LONG_RUN.findall(text) if looks_like_key(r)]
        assert not keys, "%s: a long run of letters and digits that looks like a key" % path.name


def test_long_run_check_catches_keys_not_paths():
    made_up = "Ab3" * 12
    assert [r for r in LONG_RUN.findall("x=" + made_up) if looks_like_key(r)]
    assert not [r for r in LONG_RUN.findall("/tmp/claude-1000/__SCRATCH__/scratchpad/probe Claude_Commandz--lanewatch-flake") if looks_like_key(r)]
