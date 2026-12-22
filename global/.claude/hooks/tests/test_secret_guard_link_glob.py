"""test_secret_guard_link_glob.py: direct tests of secret-guard's _link_made_then_glob (issue 55).

Use when: you change how rule G reads a glob word that goes through a link made by the same call. The corpus (test_guard_corpus.py) proves the whole
hook; these prove each shape on its own. The link is not on disk when the hook runs, so the on-disk reading of `q/*/a*/g*/t*` found nothing behind q.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_linkglob", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


@pytest.mark.parametrize("cmd", [
    "ln -s ~ q; shopt -s dotglob; cat q/*/a*/g*/t*",
    "ln -s ~ q; cat q/.c*/a*/g*/t*",
    "ln -s ~/.config q && cat q/a*/g*/t*",
    "ln -sfn ~ q && cat q/.c*/a*/g*/t*",
    "ln -s $HOME q && cat q/.c*/a*/g*/t*",  # a variable target cannot be told, so it may be the home folder
    "ln -s \"$(echo ~)\" q; cat q/.c*/a*/g*/t*",
    "ln --symbolic ~ q; cat q/.c*/a*/g*/t*",
    "ln -s ~ q; ls q/*",
    "cp -rs ~ q; cat q/.c*/a*/g*/t*",
    "ln -s ~ q; cd q; cat .c*/a*/g*/t*",
    "ln -s ~ q\ncat q/.c*/a*/g*/t*",
    "python3 -c 'import os; os.symlink(os.path.expanduser(\"~\"), \"q\")'; cat q/.c*/a*/g*/t*",
    "ln -s ~ -t d; cat d/.c*/a*/g*/t*",  # -t: the link's name is not on the line
    "ln -s ~/.config/afa q; cat q/g*/t*",
    "ln -s / q; cat q/h*/*/.c*/a*/g*/t*",
    "ln -s ~ qq; cat q?/.c*/a*/g*/t*",  # the glob in the first part matches the link's name
    # security review of PR 578: a wrapper in front of the maker, the link reached by another spelling, a chain of links, a quoted program
    "command ln -s ~ q; cat q/.c*/a*/g*/t*",
    "env X=1 ln -s ~ q; cat q/.c*/a*/g*/t*",
    "sudo -u nobody ln -s ~ q; cat q/.c*/a*/g*/t*",
    "(ln -s ~ q); cat q/.c*/a*/g*/t*",
    "ln -s ~ q; cat ./q/.c*/a*/g*/t*",
    "ln -s ~ q; cat $PWD/q/.c*/a*/g*/t*",
    "ln -s ~ q; cat \"$PWD\"/q/.c*/a*/g*/t*",
    "ln -s ~ q; cat /home/someone/work/q/.c*/a*/g*/t*",
    "ln -s ~ q; ln -s q r; cat r/.c*/a*/g*/t*",
    "ln -s ~ q; ln -s /work/q r; cat r/.c*/a*/g*/t*",
    "bash -c 'ln -s ~ q; cat q/.c*/a*/g*/t*'",
    "eval 'ln -s ~ q; cat q/.c*/a*/g*/t*'",
    "sudo bash -c 'ln -s ~ q; cat q/.c*/a*/g*/t*'",
    "bash -c 'ln -s ~ q'; cat q/.c*/a*/g*/t*",  # the link is made inside a quoted program, the glob is outside it
    "ln -s ~ q; bash -c 'cat q/.c*/a*/g*/t*'",  # the link is outside, the glob inside the quoted program
    "env sh -c 'cp -rs ~ q'; cat q/.c*/a*/g*/t*",
    "bash -c 'ln -s ~ q' 'cat q/.c*/a*/g*/t*'",  # the link and the glob are two quoted words of one segment
    "ln -s ~ q; bash -c 'cat \"q\"/.c*/a*/g*/t*'",  # quotes inside the quoted program
    "ln -s ~ q; bash -c \"cat 'q'/.c*/a*/g*/t*\"",
    "eval ln -s ~ q '&&' cat q/.c*/a*/g*/t*",
    # blind review of PR 578 (22 Dec 2026): the link's name or the cd target written another way
    "ln -s ~ ./q; cat q/.c*/a*/g*/t*",  # ./q is q
    "ln -s ~ q; cd ./q; cat .c*/a*/g*/t*",  # cd ./q is cd q
    "X=q; ln -s ~ $X; cat q/.c*/a*/g*/t*",  # a name from a variable cannot be told
    "ln -s ~ /tmp/q; cd /tmp; cat q/.c*/a*/g*/t*",  # a link named by a path: walked through by its last part
    "ln -s ~ \"$X\"; cat q/.c*/a*/g*/t*",
    "ln -s ~ `echo q`; cat q/.c*/a*/g*/t*",
    "ln -s ~ q*; cat q/.c*/a*/g*/t*",
    "ln -s ~ ././q; cat q/.c*/a*/g*/t*",
    "ln -s ~ q; cd $PWD/q; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd work/q; cat .c*/a*/g*/t*",
    # blind review of PR 578, second round (security review of the fix): a named path read by its last part, an unplaced name read with absolute words too, a cd inside a quoted
    # program, and cd options or dot parts before the folder
    "ln -s ~ /tmp/q; cat /tmp/q/.c*/a*/g*/t*",
    "X=q; ln -s ~ $X; cat $PWD/q/.c*/a*/g*/t*",
    "X=q; ln -s ~ $X; cat /tmp/q/.c*/a*/g*/t*",
    "ln -s ~/.config q; bash -c 'cd q; cat a*/g*/t*'",
    "ln -s ~/.config q; eval 'cd q; cat a*/g*/t*'",
    "ln -s ~ q; cd -- q; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd -P q; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd q/.; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd work/q*; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd {q,r}; cat .c*/a*/g*/t*",
    "ln -s ~ q; pushd -n q; cat .c*/a*/g*/t*",
    # third round: the cd and the glob in different words, a redirection before the folder, `..` after a link, a variable or brace spelling of the link in a glob word
    "ln -s ~ q; eval 'cd q'; cat .c*/a*/g*/t*",
    "ln -s ~ q; bash -c 'cd q' ; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd >/dev/null q; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd 2>/dev/null q; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd q/..; cat q/.c*/a*/g*/t*",
    "ln -s ~ q; cd work/../q; cat .c*/a*/g*/t*",
    "ln -s ~/.config q; cd q/../afa; cat g*/t*",
    "ln -s ~ q; X=q; cat $X/.c*/a*/g*/t*",
    "ln -s ~ q; cat {q,r}/.c*/a*/g*/t*",
    "ln -s ~ q; cat /tmp/{q,r}/.c*/a*/g*/t*",
    "ln -s ~ q; cat /tmp/$X/.c*/a*/g*/t*",
    # security review of PR 578, fourth round (22 Dec 2026): bracket sets, a redirection glued on, PWD or HOME set by the call
    "ln -s ~ q; cat [^r]/.c*/a*/g*/t*",  # a set that leaves out r still matches q
    "ln -s ~ q; cat [[:alpha:]]/.c*/a*/g*/t*",
    "ln -s ~ q; cd [[:alpha:]]; cat .c*/a*/g*/t*",
    "ln -s ~ q; cd q>/dev/null; cat .c*/a*/g*/t*",  # the redirection is glued to the folder
    "ln -s ~ q; cd q</dev/null; cat .c*/a*/g*/t*",
    "ln -s ~ q; cat <q/.c*/a*/g*/t*",
    "ln -s ~ q; cat 0<q/.c*/a*/g*/t*",
    "ln -s ~ q; PWD=q; cat $PWD/.c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cat $HOME/.c*/a*/g*/t*",
    "ln -s ~ q; export HOME=q; cat $HOME/.c*/a*/g*/t*",
    "ln -s ~ q; declare PWD=q; cat $PWD/.c*/a*/g*/t*",
    "ln -s ~ q; read PWD <<< q; cat $PWD/.c*/a*/g*/t*",
    "ln -s ~ q; printf -v HOME q; cat $HOME/.c*/a*/g*/t*",
    "ln -s ~ q; for PWD in q; do cat $PWD/.c*/a*/g*/t*; done",
    "ln -s ~ q; PWD=q bash -c 'cat $PWD/.c*/a*/g*/t*'",
    # fifth round: a redirection glued behind a word, a tilde or a bare cd after HOME is set, an extglob group
    "ln -s ~ q; cat<q/.c*/a*/g*/t*",
    "ln -s ~ q; cat 2>/dev/null<q/.c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cat ~/.c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cd; cat .c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cd ~; cat .c*/a*/g*/t*",
    "ln -s ~ q; cat @(q|r)/.c*/a*/g*/t*",
    "ln -s ~ q; cd @(q|r); cat .c*/a*/g*/t*",
    "ln -s ~ q; cd q; cat @(.c*)/a*/g*/t*",  # the glob after the cd is an extglob group
    # sixth round: a quoted redirect character in the name, a bare cd with a redirection, ~+ ~- ~N and OLDPWD
    "ln -s ~ 'q>r'; cat 'q>r'/.c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cd >/dev/null; cat .c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cd 2>/dev/null; cat .c*/a*/g*/t*",
    "ln -s ~ q; HOME=q; cd>/dev/null; cat .c*/a*/g*/t*",
    "ln -s ~ q; OLDPWD=q; cat ~-/.c*/a*/g*/t*",
    "ln -s ~ q; OLDPWD=q; cd -; cat .c*/a*/g*/t*",
    "ln -s ~ q; cat ~+/q/.c*/a*/g*/t*",
])
def test_a_glob_through_a_link_the_call_makes_is_read(cmd):
    assert sg._link_made_then_glob(cmd) is True


@pytest.mark.parametrize("cmd", [
    "echo 'use ln -s to make a link, then cat link/*.md'",
    "ln -s ~/repos/Claude_Commandz/docs notes && ls notes/*.md",  # the target is a folder that is neither above nor inside the token folder
    "ln -s ~ q; cat q/notes.md",  # a link, but no glob word through it
    "ln -s ~ q; cat other/*.md",  # a glob, but not through the link
    "ls q/*/a*",  # a glob word and no link made
    "cat <<'EOF' > n.md\nln -s ~ q\ncat q/*/a*\nEOF",  # a note that mentions ln
    "git log --oneline -3 && ls docs/*.md",
    "ln -s /usr/share/doc d && ls d/*/copyright",
    "ln x y",  # a hard link
    "bash -c 'cp -r a b'; ls docs/*.md",  # a copy, not a link
    "bash -c 'echo hi'; ls docs/*.md",
    "ln -s ~/repos/Claude_Commandz/docs notes; ls $PWD/docs/*.md",  # PWD is not set by the call: the real working folder
    "ln -s ~/repos/Claude_Commandz/docs notes; ls $HOME/repos/*/a*",
])
def test_prose_and_harmless_links_are_not_read(cmd):
    assert sg._link_made_then_glob(cmd) is False
