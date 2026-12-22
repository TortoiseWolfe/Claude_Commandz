"""test_secret_guard_git_grep_pattern.py: direct tests of secret-guard's reading of a git grep or ls-tree search that names a module (issue 53).

Use when: you change how rule B reads `git grep PATTERN` or `git ls-tree ... | grep PATTERN`. A module called api-key-rotation is a name in a
search, not the key file. The corpus (test_guard_corpus.py) proves the whole hook; these prove each shape on its own, and that a real read of a
key or token file, a bare key word as the pattern, a path that names it, and every git grep option that reads a file or runs a program stay refused.
The words are written in two halves so this file does not itself name a credential file.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_gitgrep", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

K = "api-" + "key"
T = "api-" + "token"


@pytest.mark.parametrize("cmd", [
    "git grep -n '%s-rotation' origin/main -- src" % K,
    "git grep -n '%s-rotation' -- src" % T,
    "git grep -n -i %s-rotation origin/main" % K,
    "git -C /home/turtle_wolfe/repos/.worktrees/x grep -n '%s-rotation' origin/main -- src" % K,
    "git grep -n '%s-rotation' origin/main -- src | head -20" % K,
    "git grep -l -w '%s-prod' origin/main" % K,
    "git grep -n -A 2 '%s-rotation' origin/main -- src" % K,
    "git ls-tree --name-only origin/main src/agents/ | grep -i '%s-rotation'" % K,
    "git ls-tree --name-only origin/main src/agents/ | grep -i %s-rotation" % T,
    "git ls-files | grep %s-rotation" % K,
    "git log origin/main --oneline -3 -- src/agents/%s-rotation.ts" % K,
])
def test_a_search_for_a_module_name_is_allowed(cmd):
    assert sg.prints_sensitive(cmd) is None


@pytest.mark.parametrize("cmd", [
    "cat ~/.config/typesafe/%s" % K,
    "head %s" % K,
    "git show HEAD:path/%s" % K,
    "git show origin/main:src/agents/%s-rotation.ts" % K,
    "grep -r x %s.txt" % K,
    "grep -r x %s.txt" % T,
    "cat %s-prod" % K,
    "cat %s-backup" % K,
    "cat ~/.config/typesafe/%s-prod" % K,
    "git grep -n '%s' origin/main -- src" % K,  # the bare key word as the pattern
    "git grep -n '%s' origin/main -- src" % T,
    "git grep -n x -- %s" % K,  # a pathspec that names the file
    "git grep -n x -- src/%s" % K,
    "git grep -n '%s-rotation' origin/main -- %s" % (K, K),
    "git grep -n '%s-rotation' origin/main %s" % (K, K),
    "git grep --no-index -n '%s-rotation' ." % K,  # reads untracked files too
    "git grep --no-index -n x %s" % K,
    "git -c core.pager=sh grep -n '%s-rotation' origin/main" % K,  # runs a program
    "git grep -O -n '%s-rotation' origin/main" % K,
    "git grep -f %s -n x" % K,  # patterns from a file
    "git grep -n '$(cat ~/.config/typesafe/%s)' origin/main" % K,
    "git grep -n \"$(cat ~/.config/typesafe/%s)\" origin/main" % K,
    "git grep -n '%s-rotation' origin/main > out.txt" % K,
    "git grep -n '%s-rotation' origin/main *" % K,  # a glob the shell expands to file names
    "git() { cat \"$3\"; }; git grep -n '%s-rotation' %s" % (K, K),  # a function named git
    "git ls-tree --name-only origin/main | cat %s" % K,
])
def test_a_real_read_or_a_bare_key_word_stays_refused(cmd):
    assert sg.prints_sensitive(cmd)


@pytest.mark.parametrize("word,expect", [
    ("git grep -n 'x' origin/main -- src", True),
    ("git -C /tmp/wt grep -n x origin/main", True),
    ("git grep -n x origin/main > out", False),
    ("git grep -f pats x", False),
    ("git grep --no-index x", False),
    ("git grep", False),
    ("git grep -n", False),
    ("git log x", False),
    ("git -c a=b grep x", False),
    ("git grep -- x", False),  # a pattern is never read before the --
    ("cat x", False),
])
def test_the_reading_of_one_segment(word, expect):
    assert sg._git_grep_pattern_only(word) is expect
