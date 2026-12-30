"""test_secret_guard_label_value.py: direct tests of secret-guard's rule A (find_secret) for a value that is a count or a jq interpolation, not a secret (guard-328 item 5).

Use when: you change how find_secret reads NAME=value. A report line such as `pass=3/3` or a jq text `"pass=\\(.passed)/\\(.total)"` has the word pass before an equals
sign, but its value is a score or a jq expression, never a literal secret. The commands are built from pieces so this file does not trip the hook it tests.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_labelvalue", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

P = "pa" + "ss"  # the label word, written in two pieces
BS = "\\"


def interp(path):
    return BS + "(" + path + ")"


@pytest.mark.parametrize("command", [
    "echo '" + P + "=3/3'",
    "echo '" + P + "=15/15 skips=0'",
    "echo " + P + "=100/100",
    "echo " + P + "=100%",
    "gh pr view 5 --json statusCheckRollup --jq '\"" + P + "=" + interp(".passed") + "/" + interp(".total") + "\"'",
    "jq -r '\"" + P + "=" + interp(".passed") + "/" + interp(".total") + " skips=" + interp(".skipped") + "\"' r.json",
    "jq -r '\"" + P + "=" + interp(".checks | map(select(.ok)) | length") + "\"' r.json",
    "jq -r '\"" + P + "=" + interp(".a[0].passed_count") + "\"' r.json",
])
def test_a_score_or_a_jq_interpolation_is_not_a_literal_secret(command):
    assert sg.find_secret(command) is None


@pytest.mark.parametrize("command", [
    "curl -u me:x -d '" + P + "=hunter2hunter2' https://example.org",
    "export " + P + "word=hunter2hunter2",
    "echo " + P + "=" + BS + "(hunter2hunter2" + BS + ")",  # a value that is an escaped paren and a word, not a jq interpolation
    "echo " + P + "=" + BS + "(hunter2hunter2",  # no closing bracket after it
    "echo " + P + "=" + BS + "(.hunter2hunter2" + BS + ")",  # an escaped bracket, not a jq interpolation (the value ends in a backslash)
    "echo " + P + "=" + BS + "(hunter2hunter2)",  # no dot or $ after the bracket: a word, not a jq path
    "echo " + P + "=3/3hunter2hunter2",
    "echo '" + P + "=Tr0ub4dor&3xyz'",
    "echo " + P + "=" + BS + "(hunter2 hunter2)",  # a space inside is not a jq path
])
def test_real_looking_values_are_still_refused(command):
    assert sg.find_secret(command), command
