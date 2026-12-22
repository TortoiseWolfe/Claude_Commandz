#!/usr/bin/env python3
"""whole-disk-search-guard.py: PreToolUse hook that refuses whole-disk searches (find /, grep -r /, etc.)
which can cause memory starvation by scanning the entire filesystem.

stdin: {"tool_name": "Bash", "tool_input": {"command": "..."}, "cwd": "..."}
deny: reason on stderr naming the rule, exit 2
allow: exit 0

A command is a whole-disk search when:
  - it starts with find, grep, egrep, fgrep, or rg (bare name, no path)
  - the first path argument is /, ~, $HOME, ${HOME}, /mnt, or /media
  - for grep/rg: it uses -r, -R, or --recursive (rg is recursive by default)
  - for find: no -maxdepth 1 or similar limiting flag
"""
import json
import os
import re
import shlex
import sys

WHOLE_DISK_ROOTS = ("/", "~", "$HOME", "${HOME}", "/mnt", "/media")
FIND_CMDS = ("find",)
GREP_CMDS = ("grep", "egrep", "fgrep", "rg")


def is_whole_disk_search(command):
    """Return (True, reason) if command is a whole-disk search, else (False, None)."""
    if not command or not isinstance(command, str):
        return False, None

    # Strip leading whitespace
    command = command.lstrip()
    if not command:
        return False, None

    # Parse the command into tokens, respecting quotes
    try:
        lexer = shlex.shlex(command, posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        # Unbalanced quotes - can't parse safely
        return False, None

    if not tokens:
        return False, None

    base_cmd = os.path.basename(tokens[0])
    args = tokens[1:]

    # Check find commands
    if base_cmd in FIND_CMDS:
        # Find the first path argument (non-flag)
        path_arg = None
        for arg in args:
            if not arg.startswith("-"):
                path_arg = arg
                break
        if path_arg:
            expanded = os.path.expanduser(os.path.expandvars(path_arg))
            normalized = os.path.normpath(expanded)
            for root in WHOLE_DISK_ROOTS:
                root_expanded = os.path.expanduser(os.path.expandvars(root))
                root_normalized = os.path.normpath(root_expanded)
                if normalized == root_normalized or normalized.startswith(root_normalized + os.sep):
                    # Check if find has limiting flags
                    has_limit = any(arg in ("-maxdepth", "-mindepth", "-depth") for arg in args)
                    # maxdepth 1 is a limit, but higher values still search deep
                    maxdepth_1 = False
                    for i, arg in enumerate(args):
                        if arg == "-maxdepth" and i + 1 < len(args):
                            try:
                                if int(args[i + 1]) <= 1:
                                    maxdepth_1 = True
                            except ValueError:
                                pass
                    if not has_limit or not maxdepth_1:
                        return True, f"find searches from whole-disk root: {path_arg}"

    # Check grep/rg commands
    if base_cmd in GREP_CMDS:
        # Check for recursive flag
        is_recursive = False
        if base_cmd == "rg":
            # rg is recursive by default unless --no-recursive or -N
            is_recursive = not any(arg in ("--no-recursive", "-N") for arg in args)
        else:
            # grep/egrep/fgrep: -r, -R, --recursive
            is_recursive = any(arg in ("-r", "-R", "--recursive") for arg in args)

        if is_recursive:
            # Find the path argument (last non-flag, or after pattern)
            pattern_seen = False
            path_arg = None
            for arg in args:
                if arg.startswith("-"):
                    continue
                if not pattern_seen:
                    pattern_seen = True
                    continue
                path_arg = arg
                break

            # If no explicit path, grep searches current directory (not whole-disk)
            # But if path is a whole-disk root, refuse
            if path_arg:
                expanded = os.path.expanduser(os.path.expandvars(path_arg))
                normalized = os.path.normpath(expanded)
                for root in WHOLE_DISK_ROOTS:
                    root_expanded = os.path.expanduser(os.path.expandvars(root))
                    root_normalized = os.path.normpath(root_expanded)
                    if normalized == root_normalized or normalized.startswith(root_normalized + os.sep):
                        return True, f"{base_cmd} -r searches from whole-disk root: {path_arg}"

    return False, None


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0  # Fail open on parse error

    tool = payload.get("tool_name", "")
    if tool != "Bash":
        return 0

    tool_input = payload.get("tool_input") or {}
    command = tool_input.get("command", "")

    is_whole, reason = is_whole_disk_search(command)
    if is_whole:
        sys.stderr.write(f"BLOCKED: whole-disk search refused — {reason}. Use a specific path instead of /, ~, or $HOME.\n")
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
