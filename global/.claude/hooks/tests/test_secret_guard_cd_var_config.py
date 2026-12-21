"""test_secret_guard_cd_var_config.py: direct tests of secret-guard's _cd_target_var_under_config (issue 48).

Use when: you change how rule G reads a cd target that has a variable inside a path under the config folder (cd ~/.config/$a/gmail). The corpus
(test_guard_corpus.py) proves the whole hook; these prove the reading of each target word on its own.
"""
import importlib.util
import os
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_cdvar", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


@pytest.mark.parametrize("target", [
    "~/.config/$a/gmail",  # the variable can name afa
    "~/.config/$a",
    "~/.config/${a}/gmail",
    "~/.config/a$b/gmail",  # a start of afa, then a variable
    "~/.config/afa/$g",
    "~/.config/afa/g$x",
    "$HOME/.config/$a/gmail",
    "${HOME}/.config/$a/gmail",
    os.path.expanduser("~") + "/.config/$a/gmail",
    "~/.config//$a/gmail",  # a doubled slash, a . part and a .. part must not hide the config folder (security review of the first version)
    "~/.config//afa/$g",
    "~/./.config/$a/gmail",
    "~//.config/$a",
    "~/.config/./afa/$g",
    "~/x/../.config/$a/gmail",
    "~/.config/afa/../$a",
    "$HOME/./.config/$a",
])
def test_a_variable_that_can_name_the_token_folder_is_read(target):
    assert sg._cd_target_var_under_config(target) is True


@pytest.mark.parametrize("target", [
    "~/.config/afa/gmail",  # no variable: the written-out pattern's own case
    "~/.config/other/$x",  # the literal part cannot start afa
    "~/.config/z$a",
    "~/.config/afa/zz$x",  # cannot complete gmail
    "~/.config/afa/other/$x",
    "~/.cache/$a/gmail",
    "~/repos/$p",  # not under the config folder
    "$d",
    "$d/gmail",
    "~/$a/afa",
    "/tmp/work/$x",
    "",
])
def test_other_targets_are_left_alone(target):
    assert sg._cd_target_var_under_config(target) is False
