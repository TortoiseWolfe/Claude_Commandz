"""test_secret_guard_gh_pr_diff.py: direct tests of secret-guard's reading of `gh pr diff` as a compare tool (guard-328 item 6, the hub's saved pull request diffs).

Use when: you change how rule B reads a compare word (diff, cmp, ...). `gh pr diff N` prints a pull request fetched from GitHub; it compares no local file, so a variable, a
glob or an unplaced cd beside it reads no folder. The corpus (test_guard_corpus.py) proves the hub's whole command; these prove each shape on its own.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_ghdiff", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

JOB = "~/.claude/jobs/6b0015d6/tmp/diffs"
SETTINGS = "~/.claude/settings.json"


@pytest.mark.parametrize("command", [
    # the hub's shape: things before the cd, a loop over numbers, the diff saved to a file named by the loop variable
    "head -40 /usr/local/lib/afa-merge/lane_merge.py | cut -c1-200; mkdir -p " + JOB + "; cd " + JOB
    + " && for n in 563 578 593; do gh pr diff $n -R TortoiseWolfe/Claude_Commandz > pr$n.diff 2>/dev/null; done",
    "mkdir -p " + JOB + "; cd " + JOB + " && gh pr diff 563 -R TortoiseWolfe/Claude_Commandz > pr563.diff",
    "head -3 x.py; cd " + JOB + " && gh pr diff 563 -R TortoiseWolfe/Claude_Commandz",
    "cd " + JOB + " && n=563 && gh pr diff $n -R TortoiseWolfe/Claude_Commandz > p.diff",  # a variable the guard cannot place
    "ls; cd " + JOB + " && gh pr diff 5 --patch | head -40",
    "ls; cd " + JOB + " && gh pr diff 5 --name-only",
    "for n in 1 2 3 4 5 6 7 8 9 10 11 12 13; do gh pr diff $n -R o/r > " + JOB + "/p$n.diff; done",  # more names than the loop reader expands
])
def test_a_pull_request_diff_is_not_a_compare_of_local_files(command):
    assert sg.sensitive_in(command) is None


@pytest.mark.parametrize("command", [
    "cat " + SETTINGS,
    "head -40 " + SETTINGS,
    "diff " + SETTINGS + " /tmp/x",
    "cmp -l " + SETTINGS + " /tmp/x",
    "diff -r ~/.claude /tmp/x",
    "ls; cd " + JOB + " && gh pr diff 5 && diff $f /tmp/x",  # a real diff of an unplaced word still fails closed
    "ls; cd " + JOB + " && diff -r . /tmp/x",
    "ls; cd ~/.claude && diff settings.json /tmp/x",
    "gh pr diff 5; diff " + SETTINGS + " /tmp/x",
    "gh pr diff " + SETTINGS,  # gh would name the operand in its error
    "gh pr diff $(cat " + SETTINGS + ")",
    "gh pr diff `cat " + SETTINGS + "`",
    "ls; cd " + JOB + " && gh pr diff <(cat " + SETTINGS + ")",
    "echo gh pr diff; ls; cd " + JOB + " && diff -r . /tmp/x",  # the words gh pr diff in another command's arguments are not a gh command
    "ls; cd " + JOB + " && git pr diff $f",  # not gh
    "ls; cd " + JOB + " && gh diff $f /tmp/x",  # gh has no such command; the word before diff must be pr
    "ls; cd " + JOB + " && gh -R x/y pr diff $f",  # gh's options before pr are not read as gh pr diff
])
def test_real_reads_and_other_compares_still_refuse(command):
    assert sg.sensitive_in(command) is not None
