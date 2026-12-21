"""test_secret_guard_script_var_position.py: direct tests of secret-guard's _feeds_shell reading of `python3 $NAME/file.py` (issue 49).

Use when: you change how rule G reads a script file named through a variable (_runs_script_file, _literal_vars_before). The variable counts as the folder it was
assigned to only when an unquoted top-level assignment stands in an earlier command of the same text, joined to the call by ; a newline or &&. Anywhere else (after
the call, in a subshell, in a function body, behind a pipe or an &, in quoted text) the word is still something else and the call is judged strictly. The first
reading is the one that matches bash; the issue says the old reading was never a way to a token read, so these pin the tidier one without loosening anything.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_scriptvar", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

VARS = {"S": "/abs/folder"}


def feeds(text, literal_vars=VARS):
    return sg._feeds_shell(text, scripts=True, literal_vars=literal_vars)


@pytest.mark.parametrize("text", [
    "S=/abs/folder; python3 -I $S/tool.py",
    "S=/abs/folder\npython3 -I $S/tool.py",
    "S=/abs/folder && python3 -I $S/tool.py",
    "S=/abs/folder; echo hi; python3 -I ${S}/tool.py",
    "export S=/abs/folder; python3 -I $S/tool.py",
    "A=1 S=/abs/folder; python3 -I $S/tool.py",
    "python3 -I /abs/folder/tool.py",  # a literal path needs no variable at all
])
def test_assignment_before_the_call_is_read(text):
    assert feeds(text) is False


@pytest.mark.parametrize("text", [
    "python3 -I $S/tool.py; S=/abs/folder",  # after the call
    "python3 -I $S/tool.py && S=/abs/folder",
    "S=/abs/folder | python3 -I $S/tool.py",  # the two sides of a pipe are separate shells
    "S=/abs/folder & python3 -I $S/tool.py",  # a background assignment never reaches this shell
    "S=/abs/folder || python3 -I $S/tool.py",  # (the call runs only when the assignment failed)
    "(S=/abs/folder; python3 -I $S/tool.py)",  # in a subshell
    "f() { S=/abs/folder; }; python3 -I $S/tool.py",  # in a function body
    "if true; then S=/abs/folder; fi; python3 -I $S/tool.py",  # inside a compound command
    "echo 'x; S=/abs/folder'; python3 -I $S/tool.py",  # in quoted text
    "echo \"S=/abs/folder\"; python3 -I $S/tool.py",
    "python3 -I $S/tool.py",  # no assignment in the text at all
])
def test_assignment_anywhere_else_is_not_read(text):
    assert feeds(text) is True


def test_a_variable_the_text_does_not_assign_once_is_not_in_the_map():
    # the caller's map (_literal_path_vars) already leaves these out; the position reading adds to that, it never widens it
    assert feeds("S=/abs/folder; python3 -I $S/tool.py", literal_vars={}) is True
