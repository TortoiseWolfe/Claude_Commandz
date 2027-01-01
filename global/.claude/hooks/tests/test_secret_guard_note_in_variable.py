"""test_secret_guard_note_in_variable.py: direct tests of secret-guard's prints_sensitive on a note kept in a variable and posted (guard-328, item 4).

Use when: you change how rule B drops a heredoc body. The hub's refusal of 21 Dec 2026: `body=$(cat <<'EOF' ... EOF` newline `)`, then `gh issue comment N -R OWNER/REPO --body "$body" | tail -1`.
The prose named the settings file and held a dollar-quote string in backticks; nothing read any file. These prove (1) that exact shape is not a print of the settings file and
(2) every way to read the settings file, or to run the variable, beside it still is.
"""
import importlib.util
import os
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_notevar", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

HOME = os.path.expanduser("~")
SETTINGS = os.path.join(HOME, ".claude", "settings.json")  # built here, never typed inline
PROSE = "The live ~/.claude/hooks/secret-guard.py was checked. It never named \".claude/settings.json\" as a file read, and `$'` strings are 33 of 34 harmless.\n"


def note(var="body", tag="'EOF'", text=PROSE, end="EOF"):
    return "%s=$(cat <<%s\n%s%s\n)\n" % (var, tag, text, end)


POST = 'gh issue comment 282 -R TortoiseWolfe/workspace --body "$body"'


@pytest.mark.parametrize("cmd", [
    note() + POST,
    note() + POST + " | tail -1",
    note() + POST + " 2>&1 | tail -1",
    note(tag='"EOF"') + POST,
    note(var="msg") + 'gh issue create -R TortoiseWolfe/workspace --title "x" --body "$msg"',
    note(text=PROSE + "More prose with cmp and diff and sed in it, and a path ~/.claude/settings.json.\n") + POST,
])
def test_a_quoted_note_in_a_variable_posted_by_gh_issue_is_data(cmd):
    assert not sg.prints_sensitive(cmd)


@pytest.mark.parametrize("cmd", [
    # the settings file read on any other line
    note() + POST + "; cat %s" % SETTINGS,
    note() + "cat %s\n" % SETTINGS + POST,
    note() + POST + ' "$(cat %s)"' % SETTINGS,
    note() + 'echo "$(cat %s)"\n' % SETTINGS + POST,
    note() + "head -5 %s\n" % SETTINGS + POST,
    note() + "diff %s b.md\n" % SETTINGS + POST,
    note() + "cmp -l %s b.md\n" % SETTINGS + POST,
    # the variable used any way but one --body of a gh issue post
    note() + 'echo "$body" | bash',
    note() + 'bash -c "$body"',
    note() + 'eval "$body"',
    note() + 'sh <<<"$body"',
    note() + POST + ' --body "$body"',
    note() + POST + '\necho $body',
    note() + 'gh api repos/o/r -f x="$body"',
    note() + 'gh issue comment 1 -R o/r --body "$body$(cat %s)"' % SETTINGS,
    note() + 'gh issue comment 1 -R o/r --body-file %s' % SETTINGS,
    # a note that is not a quoted heredoc is expanded and can run
    note(tag="EOF", text="$(cat %s)\n" % SETTINGS) + POST,
    note(tag="EOF", text="`cat %s`\n" % SETTINGS) + POST,
    # the body is not the whole story: a line before, a line after, or a heredoc that is fed to a program
    "cat %s\n" % SETTINGS + note() + POST,
    note() + POST + "\ncat %s" % SETTINGS,
    "bash <<'EOF'\ncat %s\nEOF" % SETTINGS,
    "python3 - <<'EOF'\nprint(open(%r).read())\nEOF" % SETTINGS,
    "body=$(bash <<'EOF'\ncat %s\nEOF\n)\n%s" % (SETTINGS, POST),
    # a rebinding of the name, or a shell variable that changes how the shell reads
    note(var="PATH") + POST.replace("$body", "$PATH"),
    note(var="IFS") + POST.replace("$body", "$IFS"),
    # the closing line is not a lone paren: more text follows it
    "body=$(cat <<'EOF'\n%sEOF\n) ; cat %s\n%s" % (PROSE, SETTINGS, POST),
    "body=$(cat <<'EOF'\n%sEOF\n)" % PROSE + "; cat %s" % SETTINGS,
    # bash may end a body inside $( ) at `EOF)` or `EOF )`: what follows is then a command, even if a later exact EOF and ) follow
    "body=$(cat <<'EOF'\n%sEOF)\ncat %s\n%sEOF\n)\n%s" % (PROSE, SETTINGS, PROSE, POST),
    "body=$(cat <<'EOF'\n%sEOF )\ncat %s\nEOF\n)\n%s" % (PROSE, SETTINGS, POST),
    "body=$(cat <<'EOF'\n%sEOF; cat %s\nEOF\n)\n%s" % (PROSE, SETTINGS, POST),
])
def test_every_real_read_beside_a_note_in_a_variable_is_still_read(cmd):
    assert sg.prints_sensitive(cmd)
