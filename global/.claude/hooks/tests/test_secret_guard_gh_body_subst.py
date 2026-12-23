"""test_secret_guard_gh_body_subst.py: a `gh issue edit|create|comment --body "$(cat <<'EOF' ... EOF` + `)"` note is text, not a read of the file its prose names (guard-328, the hub's 21 Dec job line).

Use when: you change _without_data_heredoc_bodies in secret-guard.py. The stdin form (`--body-file - <<'EOF'`) was already allowed; this is the other way to write the same note.
Every command here is built from pieces so this file does not trip the live hook when it is read or run.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_ghbody", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

SETTINGS = "~/.claude/" + "settings" + ".json"
NL = chr(10)


def note(head, body="Changed " + SETTINGS + " to add a hook; the file was only edited, never printed.", tag="EOF", tail=')"'):
    return head + " --body \"$(cat <<'" + tag + "'" + NL + body + NL + tag + NL + tail


@pytest.mark.parametrize("command", [
    note("gh issue edit 5 -R o/r"),
    note("gh issue comment 5 -R o/r"),
    note("gh issue create -R o/r --title t"),
    note("gh issue edit 5 -R o/r", body="view " + SETTINGS + " and sort the list"),  # words that are also a reader's name
    note("gh issue edit 5 -R o/r", tag="END"),
    "cd ~/repos" + NL + note("gh issue edit 5 -R o/r"),
])
def test_a_quoted_heredoc_note_in_a_body_substitution_is_text(command):
    assert sg.prints_sensitive(command) is None


@pytest.mark.parametrize("command", [
    note("gh issue edit 5 -R o/r", tail=')" && cat ' + SETTINGS),  # a second command after the closing line
    note("gh issue edit 5 -R o/r", tail=')"' + NL + "cat " + SETTINGS),
    note("gh issue edit 5 -R o/r", tail=""),  # no closing line
    note("gh issue edit 5 -R o/r", tail=")") + NL + "cat " + SETTINGS,
    note("gh api -X PATCH repos/o/r/issues/5"),  # gh api is not one of the posting forms
    note("gh issue edit 5 -R $REPO"),  # a variable in the words before --body
    note("gh pr edit 5 -R o/r"),
    note("cat " + SETTINGS + NL + "gh issue edit 5 -R o/r"),
    # a body line that starts with the tag but is not exactly it ends the note early in some bash versions, and a decoy tag and closing line then follow the read
    note("gh issue edit 5 -R o/r", body="text" + NL + "EOF)\"" + NL + "cat " + SETTINGS + NL + "EOF" + NL + ")\"", tail="x"),
    note("gh issue edit 5 -R o/r", body="text" + NL + "EOF )\"" + NL + "cat " + SETTINGS + NL + "EOF", tail=")\""),
    "gh issue edit 5 -R o/r --body \"$(cat " + SETTINGS + ")\"",  # no heredoc: the substitution reads the file
    "gh issue edit 5 -R o/r --body \"$(cat <<EOF" + NL + "x" + NL + "EOF" + NL + ')"' + NL + "cat " + SETTINGS,  # an unquoted tag
])
def test_anything_else_still_reads_the_whole_text(command):
    assert sg.prints_sensitive(command) is not None
