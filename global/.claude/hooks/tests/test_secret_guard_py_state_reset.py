"""test_secret_guard_py_state_reset.py: direct tests of secret-guard's _blank_data_args at a separator (issue 50).

Use when: you change how rule G blanks the -c program of a python command. A python command that ends with -c right before a separator has no program; a quoted
word that begins the next statement is that statement's own command word, not python's program text, so it must not be blanked. No false allow was found
(every probe is still refused by other checks); this settles that the reading itself is right, so a spelling the other checks do not see cannot hide behind it.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_pystate", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

WORD = "1+1"  # a text a python program may be: starts nothing, so it is blanked when it really is the program of python -c


def blanked(command):
    out = sg._blank_data_args(command)
    return out is not None and WORD not in out


def test_program_of_python_c_is_still_blanked():
    # the reading this fix must keep: the word right after -c is the program
    assert blanked("python3 -I -c '%s'" % WORD)
    assert blanked('python3 -I -c "%s"' % WORD)


@pytest.mark.parametrize("sep", [";", "&&", "||", "|", "&", "\n", "; ( ", "; { "])
def test_word_after_separator_is_not_the_program(sep):
    assert not blanked("python3 -I -c %s '%s'" % (sep, WORD))
    assert not blanked('python3 -I -c %s "%s"' % (sep, WORD))


def test_word_after_separator_in_a_group_is_not_the_program():
    assert not blanked("(python3 -I -c) ; '%s'" % WORD)
    assert not blanked("(python3 -I -c ; '%s')" % WORD)
