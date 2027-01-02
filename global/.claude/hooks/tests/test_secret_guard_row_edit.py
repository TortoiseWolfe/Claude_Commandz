"""secret-guard: editing a row of a board table is not printing a settings file (Jonathan, 24 Dec 2026).

The false alarm: a python heredoc that only replaces text in a note, whose new text NAMES a settings file, was refused as "this would print a
credential-bearing file" when it also said 'ok', checked its match, or ran beside `gh issue view` / `gh issue edit`. Every command here is only
ever handed to the guard as text; nothing runs. Every secret-looking value is made up and assembled from pieces.
"""
import importlib.util
import os
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_row_edit", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


def verdict(cmd):
    sg._GLOB_END.clear()
    return sg.evaluate({"tool_name": "Bash", "tool_input": {"command": cmd}})


@pytest.fixture(autouse=True)
def system_path(monkeypatch):
    """Only the system folders on PATH: a CI runner puts a fresh python3 ahead of the system one, which switches the row-edit allowance off and leaves
    both sides of these tests judging nothing new."""
    monkeypatch.setenv("PATH", "/usr/bin:/bin")


ENV = "." + "env"
SETTINGS = ".claude/" + "settings.json"
NOTE = "/tmp/x/body.md"
VIEW = "gh issue view 308 -R owner/repo --json body --jq .body > " + NOTE
EDIT = "gh issue edit 308 -R owner/repo --body-file " + NOTE


def program(named, *tail, path=NOTE, head=()):
    lines = ["python3 - <<'EOF'", "p = %r" % path, "s = open(p).read()", *head,
             "s = s.replace('| City tiles |', '| City tiles | reads its key from `%s` |')" % named, "open(p, 'w').write(s)", *tail, "EOF"]
    return "\n".join(lines)


NAMED = [ENV + ".local", SETTINGS, "~/.aws/" + "credentials"]


@pytest.mark.parametrize("named", NAMED)
@pytest.mark.parametrize("build", [
    lambda n: program(n),
    lambda n: program(n, "print('ok')"),
    lambda n: program(n, "print('rows', s.count('City tiles'), len(s))"),
    lambda n: program(n, head=("assert s.count('| City tiles |') == 1",)),
    lambda n: program(n, head=("assert '| City tiles |' in s, 'row is gone'",)),
    lambda n: program(n).replace("open(p).read()", "open(p, encoding='utf-8').read()"),
    lambda n: VIEW + "\n" + program(n, "print('ok')") + "\n" + EDIT,
    lambda n: VIEW + "\n" + program(n, head=("assert s.count('| City tiles |') == 1",)) + "\n" + EDIT,
    lambda n: program(n) + "\ngh issue comment 308 --repo owner/repo --body-file " + NOTE,
], ids=["bare", "says-ok", "prints-counts", "assert-count", "assert-in", "encoding", "view-edit", "view-assert-edit", "comment"])
def test_row_edit_goes_through(build, named):
    assert verdict(build(named)) is None


# A file that may hold a secret, read through the very shapes the allowance above opens up.
SECRET_FILES = [ENV, ENV + ".local", "~/" + SETTINGS, "~/.aws/" + "credentials", "~/.netrc", "/srv/key.pem"]


# A python program that names its own source encoding is not the row edit, whatever the rest of it says.
@pytest.mark.parametrize("line", ["# coding: utf-8", "# -*- coding: utf-8 -*-"])
def test_a_source_encoding_line_is_not_the_row_edit(line):
    plain = program(SETTINGS, "print('ok')")
    assert sg._row_edit_shape(plain) is not None
    assert sg._row_edit_shape(plain.replace("<<'EOF'\n", "<<'EOF'\n" + line + "\n")) is None


@pytest.mark.parametrize("body", ["print('ok')\n", "assert 1 == 1\n", "p = '/tmp/x/n.md'\nopen(p, encoding='utf-8').read()\n"])
def test_the_wider_python_is_for_the_row_edit_only(body):
    assert sg._text_edit_only(body, extended=True)
    assert not sg._text_edit_only(body)


@pytest.mark.parametrize("tail", ["2>/dev/null", "2>&1", "| head -3"])
def test_row_edit_beside_a_quiet_redirect_goes_through(tail):
    assert verdict(program(SETTINGS, "print('ok')") + "\ngrep -c 'City tiles$' " + NOTE + " " + tail) is None


@pytest.mark.parametrize("secret", SECRET_FILES)
@pytest.mark.parametrize("build", [
    lambda f: program("x", "print('ok')", path=f),
    lambda f: program("x", "print(s)", path=f),
    lambda f: program("x", "print(s.count('A'))", path=f),
    lambda f: program("x", "assert s.count('A') == 1", path=f),
    lambda f: VIEW + "\n" + program("x", path=f) + "\n" + EDIT,
    lambda f: VIEW + "\n" + program(ENV) + "\ngh issue edit 308 --body-file " + f,
    lambda f: VIEW + "\n" + program(ENV) + "\ngh issue comment 308 -F " + f,
    lambda f: program(ENV) + "\ncat " + f,
    lambda f: VIEW + "\n" + program(f) + "\ncat " + f,
], ids=["ok", "print-all", "count", "assert", "beside-gh", "edit-body-file", "comment-F", "then-cat", "gh-then-cat"])
def test_secret_file_stays_refused(build, secret):
    assert verdict(build(secret)) is not None


# What the program writes (or prints) must not become something the shell runs, and nothing beside it may run or show anything.
ESCAPES = {
    "run-the-note": program(ENV) + "\nbash " + NOTE,
    "cat-a-name-from-the-note": program(ENV) + "\ncat $(head -1 " + NOTE + ")",
    "captured": "x=$(\n" + program(ENV, "print('%s')" % ENV) + "\n)\ncat $x",
    "piped-on": "{\n" + program(ENV, "print('cat %s')" % ENV) + "\n} | sh",
    "gh-writes-a-program": "gh issue view 308 --json body --jq .body > /tmp/x/gh\n" + program(ENV) + "\n" + EDIT,
    "program-writes-a-program-beside-gh": program(ENV, path="/tmp/x/gh") + "\n" + EDIT,
    "jq-reads-the-environment": "gh issue view 308 --json body --jq env > " + NOTE + "\n" + program(ENV) + "\n" + EDIT,
    "gh-env-prefix": "GH_PAGER=" + NOTE + " " + VIEW + "\n" + program(ENV),
    "gh-other-verb": program(ENV) + "\ngh alias set x '!cat " + ENV + "'",
    "gh-extension": program(ENV) + "\ngh extension exec x " + NOTE,
    "print-the-content": VIEW + "\n" + program(ENV, "print(s)"),
    "assert-message-content": program(ENV, "assert False, s"),
    "print-file-keyword": program(ENV, "print('a', file=open(p, 'w'))"),
    "shadow-print": program(ENV, head=("print = open",)),
    "import-os": program(ENV, head=("import os",)),
    "system": program(ENV, "__import__('os').system('cat %s')" % ENV),
    "open-literal": program(ENV, "print(len(open('%s').read()))" % ENV),
    "open-other-keyword": program(ENV).replace("open(p).read()", "open(p, opener=p).read()"),
    "assert-walrus": program(ENV, "assert (p := '%s')" % ENV, "open(p).read()"),
    "note-in-dotdot": VIEW + "\n" + program(ENV, path="/tmp/x/../y.md") + "\n" + EDIT,
}


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_no_way_round(name):
    assert verdict(ESCAPES[name]) is not None


# ---- the other side: every kind of secret the guard refuses, plain, quoted, piped and in a heredoc ----

A = "a1B2" * 10
TOKENS = {
    "github": "gh" + "p_" + A, "github-oauth": "gh" + "o_" + A, "github-pat": "github_" + "pat_" + A,
    "sk": "s" + "k-" + A, "stripe": "sk_" + "live_" + A, "aws-akia": "AK" + "IA" + "ABCD1234EFGH5678", "aws-asia": "AS" + "IA" + "ABCD1234EFGH5678",
    "google": "AI" + "za" + A, "slack": "xox" + "b-" + A, "gitlab": "gl" + "pat-" + A, "twitch": "live_" + "123456_" + A,
    "jwt": "eyJ" + "hbGciOiJIUzI1" + ".eyJzdWIiOiIxMjM0NTY3" + ".abcdefghijklmnop",
    "private-key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "webhook": "https://example.test/api/web" + "hooks/123/" + A, "slack-webhook": "https://hooks.slack." + "com/services/T000/B000/" + A,
}
B = "Zq9x" + "w7Lm2pQr"  # (made up, joined here so no line of this file looks like a real value)
ASSIGNED = {"password": "PASS" + "WORD=hunter2hunter2", "secret": "CLIENT_" + "SECRET=" + B, "token": "API_" + "TOKEN=" + B,
            "password-flag": "--pass" + "word " + B}
LITERAL_FORMS = {
    "plain": lambda v: "tool " + v,
    "quoted": lambda v: 'tool "%s"' % v,
    "single-quoted": lambda v: "tool '%s'" % v,
    "piped": lambda v: "tool " + v + " | head -3",
    "heredoc": lambda v: "cat <<'EOF' > /tmp/x/o.md\n" + v + "\nEOF",
    "python-heredoc": lambda v: "python3 - <<'EOF'\np = '/tmp/x/o.md'\nopen(p, 'w').write('''%s''')\nprint('ok')\nEOF" % v,
    "row-edit": lambda v: VIEW + "\n" + program(v, "print('ok')") + "\n" + EDIT,
}


@pytest.mark.parametrize("kind", sorted({**TOKENS, **ASSIGNED}))
@pytest.mark.parametrize("form", sorted(LITERAL_FORMS))
def test_literal_secret_stays_refused(kind, form):
    assert verdict(LITERAL_FORMS[form]({**TOKENS, **ASSIGNED}[kind])) is not None


FILE_EXAMPLES = {
    ".env": ENV, ".claude.json": "~/.claude" + ".json", "settings": "~/" + SETTINGS, "settings-local": "~/.claude/settings." + "local.json",
    "api-key": "~/.config/x/api-" + "key", "api-token": "~/.config/x/api-" + "token", "hosts.yml": "~/.config/gh/hosts" + ".yml",
    "auth.json": "~/.codex/auth" + ".json", "credentials": "~/.aws/" + "credentials", "pem": "/srv/key" + ".pem", "p8": "/srv/key" + ".p8",
    "ssh": "~/.ssh/id_" + "ed25519", "gateways": "/srv/gateways" + ".json", "mcp-token": "/srv/mcp-" + "token.txt", "aws": "~/.aws/" + "config",
    "netrc": "~/.netrc", "npmrc": "~/.npmrc", "pgpass": "~/.pgpass", "docker": "~/.docker/config" + ".json", "gcloud": "~/.config/gcloud/adc" + ".json",
}
FILE_FORMS = {
    "plain": lambda f: "cat " + f,
    "quoted": lambda f: 'cat "%s"' % f,
    "single-quoted": lambda f: "cat '%s'" % f,
    "piped": lambda f: "cat " + f + " | head -3",
    "shell-heredoc": lambda f: "bash <<'EOF'\ncat " + f + "\nEOF",
    "python-heredoc": lambda f: "python3 - <<'EOF'\nprint(open('%s').read())\nEOF" % f,
    "row-edit": lambda f: program("x", "print('ok')", path=f),
    "beside-row-edit": lambda f: VIEW + "\n" + program(ENV) + "\ncat " + f,
}


@pytest.mark.parametrize("kind", sorted(FILE_EXAMPLES))
@pytest.mark.parametrize("form", sorted(FILE_FORMS))
def test_settings_file_stays_refused(kind, form):
    assert verdict(FILE_FORMS[form](FILE_EXAMPLES[kind])) is not None
