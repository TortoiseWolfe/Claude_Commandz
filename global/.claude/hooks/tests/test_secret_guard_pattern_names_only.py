"""test_secret_guard_pattern_names_only.py: direct tests of secret-guard's reading of a plain grep whose PATTERN names the settings file (guard-328, item 4).

Use when: you change how rule B reads `grep PATTERN [FILE...]`, or `xargs grep -l PATTERN`. A search for the text `.claude/settings.json` in notes, in a
pull request diff or in a list of names is a search for a name; it reads no settings file. The corpus (test_guard_corpus.py) proves the whole hook; these prove each shape
on its own, and that a settings file named as a FILE word, a glob, a redirect, a substitution, -f, -e, -r and every second command stay refused.
The words are written in two halves so this file does not itself name a credential file.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_pattern_names", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

S = ".claude/" + "settings.json"
L = ".claude/" + "settings.local.json"
H = "/home/someone/"


@pytest.mark.parametrize("cmd", [
    "grep -n -A20 '%s' notes/lanes.md" % S,
    "grep -n -A20 '~/%s' notes/lanes.md" % S,
    "grep -n '%s' notes.md" % S,
    "grep -n -A20 '%s' notes/lanes.md notes/b.md" % S,
    "grep -c '%s' notes.md" % S,
    "grep -n '%s' notes.md" % L,
    "grep -Fn '%s' notes.md" % S,
    "grep -l '%s' notes/a.md notes/b.md" % S,
    "ls docs | xargs grep -l '%s'" % S,
    "ls docs | xargs grep -ln '%s'" % S,
    "ls docs | xargs -r grep -ln '%s'" % S,
    "gh pr diff 662 | grep -n -B3 -A3 '%s'" % S,
    "gh pr diff 662 -R TortoiseWolfe/Claude_Commandz | grep -v '%s'" % S,
    "cat notes.md | grep -n '%s'" % S,
    "git log --oneline | grep -i '%s'" % S,
])
def test_a_search_for_the_settings_file_name_is_allowed(cmd):
    assert sg.prints_sensitive(cmd) is None


@pytest.mark.parametrize("cmd", [
    "cat ~/%s" % S,
    "cat %s%s" % (H, S),
    "head -n 5 ~/%s" % S,
    "sed -n 1,20p ~/%s" % S,
    "less ~/%s" % S,
    "grep -n 'model' ~/%s" % S,  # a settings file as a FILE word, whatever the pattern
    "grep -n 'model' %s%s" % (H, S),
    "grep -n '%s' ~/%s" % (S, S),  # the name in the pattern does not excuse the file word
    "grep -n '%s' %s%s" % (S, H, S),
    "grep -n '%s' %s" % (S, S),
    "grep -n '%s' notes.md %s" % (S, S),
    "grep -n '%s' notes.md ~/%s" % (S, L),
    "grep -f ~/%s notes.md" % S,  # patterns read from the file
    "grep -n -e x '%s'" % S,
    "grep -rn '%s' %s.claude" % (S, H),  # recursive over the folder that holds it
    "grep -rn '%s' notes" % S,
    "rg -n '%s' notes" % S,  # rg searches a folder word recursively by default
    "rg -n '%s' %s.claude" % (S, H),
    "echo %s%s | xargs grep -n '%s'" % (H, S, S),
    "printf '%%s' %s%s | xargs -0 grep -n '%s'" % (H, S, S),
    "find %s.claude -name 'x*' | xargs grep -n '%s'" % (H, S),
    "ls docs | xargs grep -n '%s'" % S,
    "rg -n '%s|' %s.claude" % (S, H),  # an empty alternative matches every line of every file under the folder
    "rg -n '%s|x*' %s.claude" % (S, H),
    "grep -E -n '%s|.' notes.md" % S,
    "grep -n '%s.*' notes.md" % S,
    "grep -n '%s\\|' notes.md" % S,
    "grep -E -n '(%s)?' notes.md" % S,
    "grep -n '^%s$' notes.md" % S,
    "grep -n '%s' notes/*.md" % S,  # a glob is expanded into file names that grep would open
    "grep -n '%s' ~/notes.md" % S,
    "grep -n '%s' notes.md > out.txt" % S,
    "grep -n '%s' < %s%s" % (S, H, S),
    "grep -n \"$(cat ~/%s)\" notes.md" % S,
    "grep -n '%s' notes.md; cat ~/%s" % (S, S),  # a second command still reads it
    "grep -n '%s' notes.md && head ~/%s" % (S, S),
    "grep -n '%s' notes.md | xargs cat ~/%s" % (S, S),
    "xargs -I{} grep -n '%s' {}" % S,  # xargs options other than -r and -0
    "xargs sh -c 'grep %s'" % S,
    "alias grep=cat; grep -n '%s' %s%s" % (S, H, S),  # grep made another program
    "grep() { cat \"$@\"; }; grep -n 'x' '%s'" % S,
    "grep -n 'x' '%s'" % S,  # a relative settings file word
    "cmp -l ~/%s other" % S,
    "diff ~/%s other" % S,
    "cat ~/%s <<'EOF'\nnote\nEOF" % S,
    "grep -n '%s' notes.md <<EOF\n$(cat ~/%s)\nEOF" % (S, S),
])
def test_a_read_of_the_settings_file_stays_refused(cmd):
    assert sg.prints_sensitive(cmd), cmd


def test_the_pattern_helper_needs_no_file_word_that_names_a_credential():
    assert sg._grep_pattern_names_only("grep -n '%s' notes.md" % S)
    assert not sg._grep_pattern_names_only("grep -n '%s' ~/%s" % (S, S))
    assert not sg._grep_pattern_names_only("grep -n '%s'" % S + " -f other")
    assert not sg._grep_pattern_names_only("sed -n '/x/p' notes.md")
    assert not sg._grep_pattern_names_only("grep")
    assert not sg._grep_pattern_names_only("grep ''")
