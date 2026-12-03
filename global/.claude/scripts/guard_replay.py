#!/usr/bin/env python3
"""guard_replay.py --root GLOBAL_CLAUDE CASE_JSON: feed one recorded call to the three Bash guards of a checkout, the way the corpus does.

Use when: you need to know whether a guard allows or refuses one command (a refusal you hit, a fix you made) and would otherwise write a probe script.

Usage: guard_replay.py --root ABS/global/.claude CASE_JSON
  --root     absolute, its realpath under $HOME/repos/, and it must hold scripts/guard_corpus_check.py.
  CASE_JSON  a file in the corpus case format (hooks/tests/corpus/README.md); its realpath under $HOME/.claude/state/lanes/,
             /tmp/claude-UID/ or ROOT/hooks/tests/corpus/cases/.
Prints one line per hook, "<guard>: allow" or "<guard>: refuse", and for a refusal the hook's first stderr line cut to 300 characters.
It never prints the command itself, but a hook's refusal line may quote part of it. Exit 0 always, except 64 when an argument is refused (one line "REFUSED <reason>" on stderr).
"""
import argparse
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path


def refuse(reason):
    print("REFUSED " + reason, file=sys.stderr)
    sys.exit(64)


def under(path, base):
    return path == base or str(path).startswith(str(base).rstrip(os.sep) + os.sep)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("case")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        sys.exit(64 if e.code else 0)
    home = os.environ.get("HOME")
    if not home:
        refuse("HOME is not set")
    if not os.path.isabs(args.root) or not os.path.isabs(args.case):
        refuse("both paths must be absolute")
    root = Path(os.path.realpath(args.root))
    repos = Path(os.path.realpath(os.path.join(home, "repos")))
    if root == repos or not under(root, repos):
        refuse("--root is not under $HOME/repos/")
    check_py = root / "scripts" / "guard_corpus_check.py"
    if not check_py.is_file():
        refuse("--root has no scripts/guard_corpus_check.py")
    case_path = Path(os.path.realpath(args.case))
    allowed = [Path(os.path.realpath(os.path.join(home, ".claude", "state", "lanes"))),
               Path(os.path.realpath("/tmp/claude-%d" % os.getuid())),
               Path(os.path.realpath(str(root / "hooks" / "tests" / "corpus" / "cases")))]
    if not any(under(case_path, a) for a in allowed):
        refuse("CASE_JSON is not under the lanes folder, /tmp/claude-UID/ or the corpus cases folder")
    if not case_path.is_file():
        refuse("CASE_JSON is not a file")
    try:
        case = json.loads(case_path.read_text(encoding="utf-8"))
        case["tool"], case["tool_input"]["command"], case["cwd"]
    except (OSError, ValueError, KeyError, TypeError):
        refuse("CASE_JSON is not a corpus case")

    spec = importlib.util.spec_from_file_location("guard_corpus_check", check_py)
    gcc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gcc)

    with tempfile.TemporaryDirectory(prefix="cc-replay-") as td:
        fake_home = gcc.make_home(Path(td) / "home", root)
        try:
            paths = gcc.hook_paths(fake_home, root)
            for name, hook in paths.items():
                code, first = gcc.run_hook_detail(fake_home, hook, case)
                if code == 0:
                    print("%s: allow" % name)
                else:
                    word = "refuse" if code == 2 else "refuse (exit %s)" % code
                    print("%s: %s" % (name, word))
                    if first:
                        cmd = case["tool_input"]["command"]
                        for text in (cmd.replace("__HOME__", str(fake_home)), cmd):
                            first = first.replace(text, "[command]")
                        print(first[:300])
        except ValueError:
            refuse("the case's cwd is outside the made-up home")
    return 0


if __name__ == "__main__":
    sys.exit(main())
