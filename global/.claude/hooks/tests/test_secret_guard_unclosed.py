"""test_secret_guard_unclosed.py: direct tests of the three functions behind secret-guard's unclosed-expansion check (issues 483 and 499).

Use when: you change _unclosed_expansion, _without_continuations or _expansion_never_closes in secret-guard.py and want to see which shape moved,
without reading a corpus case. The corpus (test_guard_corpus.py) proves the whole hook; these prove each function on its own.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


@pytest.mark.parametrize("seg", [
    "echo hello",
    'echo "$(date)"',
    "echo ${x}",
    "echo $((1 + 2))",
    "echo `date`",
    "echo '${'",  # single quotes: plain letters
    'echo "it\'s ${x}"',  # a single quote inside double quotes is a letter
    "echo $#",  # a dollar-hash is plain text
    "echo ${#x}",
    "printf $'ok\\n'",  # issue 499: a dollar-quote string with no escaped quote
    "printf $'a\\\\' x",  # an escaped backslash, then the real closing quote
    "grep -q hooks f # a lone ` in a comment that ends the segment",  # issue 499
    "grep -q hooks f # a lone ${ in a comment that ends the segment",
    "# a lone ${ here",  # hub review of PR 502: a comment at the very start of a segment (index 0) stops the walk too
    "# a lone ` here",
    "echo '$\\\n{'",  # a backslash-newline inside single quotes is two letters
    "echo $\\\\\n{x",  # an escaped backslash before the line break is no continuation
])
def test_unclosed_expansion_false(seg):
    assert sg._unclosed_expansion(seg) is False


@pytest.mark.parametrize("seg", [
    "echo ${x",
    "echo $(x",
    "echo `x",  # issue 499: an unclosed backtick
    "echo $[1",
    "echo a\\ # ${x",  # a hash after an escaped space is a letter, not a comment (security review of PR 502)
    "echo a\\;#`x",  # likewise after an escaped semicolon
    "echo $(true)# ${x",  # hub blind review of PR 502: a hash after the closer of a substitution is a letter, not a comment
    "echo `true`# ${x",  # likewise after a closing backtick
    "(true)# '\ncat f\necho '",  # automated review of the fix: a `)` that closed no substitution (a subshell) may leave a real comment; the walk cannot tell, so it refuses
    "(true)# a lone ` in a comment after a subshell",  # likewise, even when the comment ends the segment
    "echo $((1))# ${x",  # both closers belong to the arithmetic; the hash is a letter
    "echo ${x:-{y}",  # an inner brace needs its own closer
    'echo "${x"',  # the double quote does not close the brace
    "echo $\\\n{x",  # bash joins the lines first: this is ${
    "echo $'abc",  # a dollar-quote string that never closes
    "echo $'a\\'b'",  # an escaped quote: the splitter pairs quotes differently from bash
    "echo $'\\''",
    "echo $(x # a comment inside a substitution",
    "echo $(case x in a) y;; esac)",
    "true # a quote \"\nthe next line",  # a top-level comment with lines after it
])
def test_unclosed_expansion_true(seg):
    assert sg._unclosed_expansion(seg) is True


@pytest.mark.parametrize("seg", [
    "x=$(cat <<'EOF'\nplain note\nEOF\n)",  # issue 488: a quoted heredoc in a substitution, then the closer
    "x=$(cat <<'EOF'\nnote )\nEOF\n)",  # a closer inside the body closes nothing; the real one follows
    'x=$(cat <<"EOF"\nnote )\nEOF\n)',  # a double-quoted delimiter
    "x=$(cat <<\\EOF\nnote )\nEOF\n)",  # a backslash delimiter
    "x=$(cat <<-'EOF'\n\tnote )\n\tEOF\n)",  # <<- strips leading tabs from the delimiter line
    "x=$(cat <<'EOF')\nbody )\nEOF",  # the heredoc line closes the substitution; the body still starts on the next line (checked with bash 20 Dec: x holds "body )")
    "echo $((1<<2))",  # arithmetic: a digit after the shift, no word
    "echo $(cat <<<word)",  # a here-string reads one word, not a body
])
def test_unclosed_expansion_heredoc_in_substitution_false(seg):
    assert sg._unclosed_expansion(seg) is False


@pytest.mark.parametrize("seg", [
    "x=$(cat <<'EOF'\nnote ) '\nEOF\n)",  # a quote inside a skipped body keeps the refusal (PR 506 probe)
    'x=$(cat <<"EOF"\nnote ) \'\nEOF\n)',  # the same with a double-quoted delimiter
    "x=$(cat <<EOF\nnote )\nEOF\n)",  # an unquoted delimiter: the body expands, so the walk does not place it
    "x=$(cat <<'EOF'\nnote )\n)",  # no delimiter line in this text
    "x=$(cat <<'EOF'\nnote )\nEOF",  # the body is skipped, then the substitution never closes
    "x=$(cat <<'EOF'\nnote )\n  EOF\n)",  # an indented delimiter line is not the delimiter without <<-
    "x=$(cat <<'EOF' <<'END'\nnote )\nEOF\nEND\n)",  # two heredocs on one line: not placed
    "x=$(cat <<'EOF'\na ) \"\nEOF\ncat f\necho \"\n)",  # the body is skipped, then a lone quote swallows the closer
    "echo `cat <<'EOF'\nx\nEOF",
    "x=`cat <<'EOF'\nnote )\nEOF\n`",  # hub blind review of PR 506: bash tracks no heredoc inside a backtick, so a backtick in the body would close it
    "x=`cat <<'EOF'\n\"`\ncat f\necho \"\nEOF\n`",
    "x=`echo $(cat <<'EOF'\nnote )\nEOF\n)`",  # a backtick anywhere in the stack
    "x=$(cat <<'EOF' `a\nnote )\nEOF\n`)",  # a backtick opened on the heredoc line
    "x=$(cat <<'EOF'x\nnote )\nEOF\n)",  # security review of PR 506: the word is EOFx, not EOF
    "x=$(cat <<'EO'F\nnote )\nEOF\n)",  # a quoted part joined to a bare part is one word
    "x=$(cat <<'EOF'\"\"\nnote )\nEOF\n)",
    "x=$(cat <<\\EOF'x'\nnote )\nEOF\n)",
])
def test_unclosed_expansion_heredoc_in_substitution_true(seg):
    assert sg._unclosed_expansion(seg) is True


def test_unclosed_expansion_hash_inside_quotes_is_text():
    assert sg._unclosed_expansion('echo "a # b ${"') is True  # the brace inside the quote still opens
    assert sg._unclosed_expansion("echo 'a # b ${'") is False


@pytest.mark.parametrize("cmd, want", [
    ("", ""),
    ("a b", "a b"),
    ("a \\\n b", "a  b"),  # a continuation is taken out
    ("a\\\n\\\nb", "ab"),  # two in a row
    ('"a\\\nb"', '"ab"'),  # bash joins inside double quotes too
    ("'a\\\nb'", "'a\\\nb'"),  # but not inside single quotes
    ("a\\\\\nb", "a\\\\\nb"),  # an escaped backslash before a line break is no continuation
    ("a\\", "a\\"),  # a trailing lone backslash stays
    ("echo $\\\n{x", "echo ${x"),
    ("echo \\'x\\\ny", "echo \\'xy"),  # an escaped quote does not open a single quote
])
def test_without_continuations(cmd, want):
    assert sg._without_continuations(cmd) == want


def test_expansion_never_closes_empty_and_closed():
    assert sg._expansion_never_closes([], []) is False
    assert sg._expansion_never_closes(["echo a", "echo b"], ["", "\n"]) is False


def test_expansion_never_closes_joins_the_pieces_of_a_substitution():
    # the splitter cuts `n=$(grep -c x f || echo 0)` at the pipe: the first piece ends inside the `$(`
    assert sg._expansion_never_closes(["n=$(grep -c x f ", "", " echo 0)"], ["", "|", "|"]) is False
    assert sg._expansion_never_closes(["n=$(a ", " b)"], ["", "&"]) is False
    assert sg._expansion_never_closes(["n=$(a", "b)"], ["", "\n"]) is False


def test_expansion_never_closes_when_the_end_is_still_open():
    assert sg._expansion_never_closes(["echo ${x", "y"], ["", "\n"]) is True
    assert sg._expansion_never_closes(["echo ok", "echo `x"], ["", ";"]) is True
    # a closed run, then a later open one
    assert sg._expansion_never_closes(["echo $(a)", "echo $(b"], ["", "\n"]) is True


def test_expansion_never_closes_agrees_with_the_splitter():
    cmd = "n=$(grep -c x f || echo 0)\necho $n"
    segs, ops = sg.split_segments_ops(cmd)
    assert sg._expansion_never_closes(segs, ops) is False
    cmd = "echo ${x\necho done"
    segs, ops = sg.split_segments_ops(cmd)
    assert sg._expansion_never_closes(segs, ops) is True
