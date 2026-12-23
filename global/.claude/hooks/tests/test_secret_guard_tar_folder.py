"""test_secret_guard_tar_folder.py: direct tests of secret-guard's _tar_folders_inside_word (issue 44).

Use when: you change how rule G reads a tar folder written inside a word (-C/dir, a cluster such as -czfC, the old-style first word cfC). The corpus
(test_guard_corpus.py) proves the whole hook with a real folder tree; these prove the reading of each word on its own, with no file system.
"""
import importlib.util
import shlex
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_tar", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


def folders(command, at, lead="tar"):
    """The (folder, index just past it) pairs the reader finds in the word at index `at` of a tar command."""
    words = shlex.split(command)
    return [(f, after) for f, after, _holder in sg._tar_folders_inside_word(words, at, 0, lead)]


@pytest.mark.parametrize("command, at, expect", [
    ("tar -czf o.tgz -C/home/u/.config/afa/gmail .", 3, [("/home/u/.config/afa/gmail", 4)]),  # the folder glued on
    ("tar -czf o.tgz -C$HOME .config", 3, [("$HOME", 4)]),
    ("tar -czCf /home/u o.tgz .config", 1, [("f", 2)]),  # getopt: C takes the rest of its word, so the folder is "f" and /home/u is a file to pack
    ("tar -cvzC/home/u -f o.tgz x", 1, [("/home/u", 2)]),  # a glued folder after other letters
    ("tar -cC /home/u -f o.tgz x", 1, [("/home/u", 3)]),  # C last in the word takes the next word
    ("tar cCf /home/u o.tgz .config", 1, [("/home/u", 3)]),  # old-style first word
    ("tar cfC o.tgz /home/u .config", 1, [("/home/u", 4)]),
    ("tar cvfC o.tgz /home/u .config", 1, [("/home/u", 4)]),
    ("tar cCCf /a /b o.tgz x", 1, [("/a", 3), ("/b", 4)]),  # every C counts, not only the first
    ("tar csCf s/x/y/ /home/u o.tgz x", 1, [("s/x/y/", 3), ("/home/u", 4)]),  # bsdtar's s takes a value, GNU tar's does not: both readings are kept
])
def test_the_folders_are_found(command, at, expect):
    assert folders(command, at) == expect


@pytest.mark.parametrize("command, at", [
    ("tar -czf o.tgz x", 1),  # no C at all
    ("tar -C /home/u x", 1),  # a lone -C is the loop's own case
    ("tar -czfx x", 1),  # f takes the rest of the word (x): no folder
    ("tar cf o.tgz x", 1),  # old-style without C
    ("tar cCf", 1),  # no word left to be the folder
    ("tar x cCf /home/u", 2),  # the old-style word is the first one only
    ("tar --directory /home/u x", 1),  # a long option is the loop's own case
    ("tar -czfC o.tgz /home/u .config", 1),  # getopt: f takes the rest of its word, "C", as the archive name
])
def test_no_folder_inside_the_word(command, at):
    assert folders(command, at) == []


def test_only_tar_reads_this_way():
    assert folders("zip -C/home/u x", 1, lead="zip") == []
