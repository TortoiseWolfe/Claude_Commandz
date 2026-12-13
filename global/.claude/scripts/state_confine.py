#!/usr/bin/env python3
"""state_confine.py: refuse a file that is not inside ~/.claude/state (library; no command line).

Use when: a script that is allowed to run outside Claude Code's sandbox (a narrow row in install_wall_lock.py's SCRIPT_ROWS, so it can write the
state folder, which the sandbox keeps read-only) takes a file or a folder from its arguments or from a file a session can edit. A row is safe only
when every write the script makes stays inside the state folder; this is the one check for that, so the rule is in one place.

  confined(path)      True when the path, and the folder it sits in, resolve (links followed) to a place inside ~/.claude/state
  require(path, who)  the same, but prints "<who>: <path> is outside ~/.claude/state" and returns False when it is not

The state folder is read from the home folder ($HOME), which a session cannot change for a script that a sandbox row starts (a variable put in
front of an excluded command makes the line stop matching its row, so it runs inside the sandbox again; measured 13 Dec 2026). The tests set HOME to a
throwaway folder."""
import os
import sys


def state_root():
    """The state folder with every link resolved."""
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".claude", "state"))


def _inside(root, path):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def confined(path):
    """True when the file (or folder) and the folder holding it both resolve inside the state folder. A link inside the state folder that points out is refused,
    and so is a path whose parent folder is such a link, because the script writes a new file beside the old one and replaces it."""
    if not path:
        return False
    root = state_root()
    full = os.path.abspath(os.path.expanduser(str(path)))
    return _inside(root, os.path.realpath(full)) and _inside(root, os.path.realpath(os.path.dirname(full)))


def require(path, who):
    if confined(path):
        return True
    print("%s: %s is outside ~/.claude/state; this script writes only there" % (who, path), file=sys.stderr)
    return False
