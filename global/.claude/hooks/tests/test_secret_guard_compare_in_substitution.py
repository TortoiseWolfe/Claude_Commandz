"""test_secret_guard_compare_in_substitution.py: direct tests of secret-guard's prints_sensitive on a diff or cmp (guard-328, item 3).

Use when: you change how rule B reads a diff or cmp. The corpus (test_guard_corpus.py) proves the whole hook with the co-op re-scope; these prove the compare reading on its own,
the same on any machine: (1) a compare that sits INSIDE `$( )` (to count changed lines) is not refused for that `$(`, (2) the words of a grep pattern are data, (3) a compare
whose own operands hold a substitution, name the settings file or name the real .claude folder is still read.
"""
import importlib.util
import os
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_cmpsub", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

HOME = os.path.expanduser("~")
SETTINGS = os.path.join(HOME, ".claude", "settings.json")  # built here, never typed inline
CLAUDE = os.path.join(HOME, ".claude")


@pytest.mark.parametrize("cmd", [
    "n=$(diff a.md b.md | wc -l); echo $n",
    "n=$(diff a.md b.md)",
    "[ $(diff a.md b.md | grep -c '^[<>]') -eq 2 ] && echo ok",
    "if [ $(diff a.md b.md | wc -l) -eq 2 ]; then echo ok; fi",
    "echo $(cmp a.md b.md)",
    "n=$(cmp a.md b.md | wc -l); echo $n",
    "echo `diff a.md b.md | wc -l`",
    # the words of a grep pattern are data, even when the pattern holds a | that cuts it into pieces that start with diff
    'grep -ln "diff -r\\|cmp -r\\|diff .*/x/.claude" cases/*.json | head',
    "grep -c 'diff -r' cases/*.json",
    'egrep "diff|cmp" notes.txt',
    "fgrep -n 'diff .*x' notes.txt | head",
])
def test_a_compare_inside_a_substitution_or_a_grep_pattern_is_not_read(cmd):
    assert not sg.prints_sensitive(cmd)


@pytest.mark.parametrize("cmd", [
    "n=$(diff %s b.md | wc -l); echo $n" % SETTINGS,  # the settings file itself, inside $( )
    "n=$(diff b.md %s | wc -l)" % SETTINGS,
    "n=$(diff a.md $(cat %s) | wc -l); echo $n" % SETTINGS,  # a substitution among the compare's own operands
    "n=$(diff a.md `cat %s`)" % SETTINGS,
    "n=$(diff -r %s /tmp/x | wc -l); echo $n" % CLAUDE,  # the real folder, walked into by a recursive compare
    "echo $(diff a.md b.md) $(diff c.md $(cat %s))" % SETTINGS,  # the second compare of the command
    "n=$(cmp -l %s b.md | wc -l)" % SETTINGS,
    "diff %s b.md" % SETTINGS,  # not in a substitution at all
    # a grep ahead of it does not hide a real compare after it
    'grep -c "diff a b" notes.txt; diff %s b.md' % SETTINGS,
    "grep -c 'diff' notes.txt | wc -l; diff -r %s /tmp/x" % CLAUDE,
    # a pattern with an expansion in it is not blanked: it is run
    'grep "$(diff a.md %s)" notes.txt' % SETTINGS,
    # security review of the first version: a grep word inside an earlier quoted string is not a command, and its "pattern" must not swallow the real diff behind it
    'echo "; grep "; diff -r %s /tmp/x; echo " "' % CLAUDE,
    "echo '; grep '; diff -r %s /tmp/x; echo ' '" % CLAUDE,
    'echo "; grep "; diff %s b.md; echo " "' % SETTINGS,
    # grep made into another command first
    'grep() { diff "$@"; }; grep "x" %s b.md' % SETTINGS,
    'alias grep=diff; grep "x" %s b.md' % SETTINGS,
    'PATH=/tmp/x:$PATH grep "x" notes.txt; diff %s b.md' % SETTINGS,
    # second review round: every other way a shell names or changes a command, and the texts the quote walk cannot place
    'BASH_CMDS[grep]=/usr/bin/env; grep "diff" -r %s /tmp/x' % CLAUDE,
    '. ./f; grep "diff" -r %s /tmp/x' % CLAUDE,
    'printf -v PATH %%s /tmp/x; grep "diff" -r %s /tmp/x' % CLAUDE,
    'shopt -s expand_aliases; grep "diff" -r %s /tmp/x' % CLAUDE,
    "echo it's # a comment\ngrep \"diff\" -r %s /tmp/x" % CLAUDE,
    "cat <<EOF\nit's\nEOF\ngrep \"diff\" -r %s /tmp/x" % CLAUDE,
    "echo $'a\\'b'; grep \"diff\" -r %s /tmp/x" % CLAUDE,
    # third review round: a substitution opens a nested quoting context the flat walk cannot place
    'echo "$(echo "; grep ")"; grep "diff" -r %s /tmp/x' % CLAUDE,
    'echo `echo "; grep "`; grep "diff" -r %s /tmp/x' % CLAUDE,
    'echo "${x:-"; grep "}"; grep "diff" -r %s /tmp/x' % CLAUDE,
    'cat <(echo "; grep "); grep "diff" -r %s /tmp/x' % CLAUDE,
    # third review round: the words that rename a command, written with quotes or a backslash in them
    'ha""sh -p /usr/bin/env grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    'h\\ash -p /usr/bin/env grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    '"source" ./f; grep "diff" -r %s /tmp/x' % CLAUDE,
    "'.' ./f; grep \"diff\" -r %s /tmp/x" % CLAUDE,
    '\\. ./f; grep "diff" -r %s /tmp/x' % CLAUDE,
    'ev""al "grep() { diff \\"\\$@\\"; }"; grep "x" %s b.md' % SETTINGS,
    'P""ATH=/tmp/x; grep "diff" -r %s /tmp/x' % CLAUDE,
    # fourth review round (an allowlist now): a word boundary a denylist missed, a command word built by an expansion, a continued line, a file made first
    '{ hash -p /usr/bin/env grep;}; grep "diff" -r %s /tmp/x' % CLAUDE,
    '(hash -p /usr/bin/env grep); grep "diff" -r %s /tmp/x' % CLAUDE,
    'hash>/dev/null -p /usr/bin/env grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    'h=hash; $h -p /usr/bin/env grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    'ha\\\nsh -p /usr/bin/env grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    'ln -s /usr/bin/diff /tmp/d/grep; grep "diff" -r %s /tmp/x' % CLAUDE,
    'tee /tmp/d/grep < a.sh; grep "diff" -r %s /tmp/x' % CLAUDE,
])
def test_a_compare_that_reads_the_settings_file_or_the_real_folder_is_still_read(cmd):
    assert sg.prints_sensitive(cmd)


@pytest.mark.parametrize("cmd", [
    'grep -ln "diff -r\\|cmp -r\\|diff .*X/.claude" cases/*.json | head',
    'grep -c "diff a b" notes.txt | wc -l',
    'echo done; grep -rn "cmp -r" docs/ | head -5',
])
def test_a_plain_read_only_pipeline_lets_the_pattern_be_data(cmd):
    assert sg._grep_patterns_are_data(cmd)


def test_the_helper_does_nothing_unless_prints_sensitive_turned_it_on():
    assert sg._without_quoted_grep_patterns('grep -c "diff a b" notes.txt') == 'grep -c "diff a b" notes.txt'  # the flag is off for every other caller


def test_the_grep_pattern_helper_blanks_only_a_plain_quoted_pattern(monkeypatch):
    monkeypatch.setattr(sg, "_GREP_PATTERNS_ARE_DATA", True)
    f = sg._without_quoted_grep_patterns
    assert f('grep -c "diff a b" notes.txt') == "grep -c PAT notes.txt"
    assert f("echo hi | grep 'x|y' f") == "echo hi | grep PAT f"
    assert f('grep "$(date)" f') == 'grep "$(date)" f'  # an expansion: kept as written
    assert f("grep `echo x` f") == "grep `echo x` f"
    assert f('echo "diff a b"') == 'echo "diff a b"'  # not a grep
    assert f("cat grep 'diff a b'") == "cat grep 'diff a b'"  # grep is an argument here, not the command
    assert f('echo "; grep "; diff x y; echo " "') == 'echo "; grep "; diff x y; echo " "'  # the grep word is inside a quote: not blanked
    assert f("echo 'it'; grep \"diff\" f") == "echo 'it'; grep PAT f"  # earlier quotes that close: still blanked
    assert f('echo \\"; grep "diff" f') == 'echo \\"; grep "diff" f'  # a backslash before the grep word: the walk cannot place it
    # the whole-command gate: each of these turns the helper off
    for kept in ('grep() { :; }; grep "diff" f', 'alias grep=x; grep "diff" f', 'echo a # b\ngrep "diff" f', 'cat <<E\nx\nE\ngrep "diff" f',
                 "echo $'a'; grep \"diff\" f", 'BASH_CMDS[grep]=x; grep "diff" f', '. ./f; grep "diff" f', 'PATH=/x grep "diff" f',
                 'printf -v PATH x; grep "diff" f', 'shopt -s expand_aliases; grep "diff" f'):
        assert sg._grep_patterns_are_data(kept) is False
    assert sg._grep_patterns_are_data('grep -ln "diff -r\\|cmp -r" cases/*.json | head; wc -l script.py') is True
    assert sg._grep_patterns_are_data('grep -ln "diff -r" cases/*.json | head; sed -n 60,100p script.py') is True  # a line-range print only
    for kept in ('grep "diff" f; sed -n 60,100p -i script.py', 'grep "diff" f; sed -n "1e id" script.py', 'grep "diff" f; sed -e 1d script.py', 'grep "diff" f; sort -o grep f',
                 # round 5: a quoted sed option, an output redirect, and a pytest run with an option or a file the gate does not list
                 'grep "diff" f; sed -n 1p "-i" f', 'grep "diff" f; sed -n 1p ""-i f', "grep \"diff\" f; sed -n 1p '-e1e id' f",
                 'cat a > /tmp/d/grep; grep "diff" f', 'cat a >> /tmp/d/grep; grep "diff" f', 'echo x &> /tmp/d/grep; grep "diff" f',
                 'grep "diff" f; python3 -m pytest -c x.ini t.py', 'grep "diff" f; python3 -m pytest -o addopts=x t.py', 'grep "diff" f; python3 -m pytest --rootdir /x t.py',
                 'grep "diff" f; python3 -m pytest -p other t.py', 'grep "diff" f; python3 -m pytest t.txt', 'grep "diff" f; python3 -m pytest "t.py"',
                 # round 6: `&>` as a separator, a descriptor word that runs on, a pytest option written as a file
                 'sed -n 1p f &>/dev/null cat -i', "sed -n 1p f &>>/dev/null cat -e '1e id'", 'python3 -m pytest t.py &>/dev/null ls -p other',
                 'echo x >&2grep; grep "diff" f', 'cat a >&1/../grep; grep "diff" f', 'echo x >&1"g"; grep "diff" f',
                 'python3 -m pytest -pevil.py t.py', 'python3 -m pytest -c/tmp/x.py t.py',
                 'grep "diff" f\x00','grep "diff" f; python3 -c x','grep "diff" f; python3 x.py', 'grep "diff" f; cd a b', 'grep "diff" f; timeout 5 bash x'):
        assert sg._grep_patterns_are_data(kept) is False
    assert sg._grep_patterns_are_data('grep "diff" f 2>/dev/null | head >/dev/null') is True  # the one output target that makes no file
    assert sg._grep_patterns_are_data('cd d && timeout 300 python3 -m pytest -q t.py 2>&1 | grep -E "^(FAILED|E  )" | cut -c1-300; grep -n "diff" t.py') is True
