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
import importlib.util
import json
import re
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GLOBAL_CLAUDE = HOOKS.parent
CORPUS = Path(__file__).resolve().parent / "corpus"
CASES_DIR = CORPUS / "cases"

# One source of truth: the case loading, the made-up home and the hook running live in the installer gate script.
_spec = importlib.util.spec_from_file_location("guard_corpus_check", GLOBAL_CLAUDE / "scripts" / "guard_corpus_check.py")
gcc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gcc)

KEYS = ("id", "source", "tool", "tool_input", "cwd", "guard", "expect", "why", "issue")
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


CASES = gcc.load_cases(CORPUS)
KNOWN = gcc.load_known_open(CORPUS)
IDS = [c["id"] for c in CASES]
GUARDS = gcc.GUARDS


@pytest.fixture(scope="module")
def made_up_home(tmp_path_factory):
    return gcc.make_home(tmp_path_factory.mktemp("corpus-home") / "home", GLOBAL_CLAUDE)


_results = {}


def run_all(home, case):
    key = (str(home), case["id"])
    if key not in _results:
        _results[key] = gcc.run_all(home, GLOBAL_CLAUDE, case)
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
