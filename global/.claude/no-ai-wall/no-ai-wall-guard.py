#!/usr/bin/env python3
"""Claude Code PreToolUse hook: the no-AI wall's thin hook (layer 3 of three; the kernel's Bash sandbox and the root-owned files are the
other two). The rules, W0 to W9, and what it never refuses are listed at the top of no_ai_wall.py in this folder.

stdin: {"tool_name": ..., "tool_input": {...}, "cwd": ...}
deny: reason on stderr naming the rule id, the word that matched and the list entry by number (never by path), exit 2, and one line in
~/.claude/state/no-ai-refusals.log: time, tool, "<rule> entry N", command shape. Never content, never a path.
allow: exit 0. A missing list means the wall is off; a list that exists but cannot be read denies (fail closed).
Fast by design: no network, no model, one small file and a few stat calls. lane.sh shares the reader through no_ai_wall.sh.
"""
import os
import sys

# Nothing but `os` and `sys` (both already loaded by Python itself) is imported before this point. A hook that imported anything else
# from a search path holding a folder a session can write (the working folder, ~/.claude/scripts, PYTHONPATH, the user's site
# folder) would run a planted json.py or re.py inside the wall. Isolated mode (-I) drops the script folder, the working folder,
# PYTHONPATH and the user site from the search path; the standard library is all that is left. Register the hook as
# `python3 -I <this file>` as well, so the first start-up is isolated too.
if not sys.flags.isolated:
    try:
        os.execv(sys.executable, [sys.executable, "-I", os.path.realpath(__file__)] + sys.argv[1:])
    except (OSError, ValueError):  # cannot re-start: keep going, with the search path cut down to the standard library
        _here = os.path.dirname(os.path.realpath(__file__))
        sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != _here and "site-packages" not in p and "dist-packages" not in p]

import json  # noqa: E402  (standard library, imported only after the search path is safe)
import types  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))


def load_wall():
    """The shared module, compiled from its source at an absolute path in this hook's own folder (~/.claude/no-ai-wall, which holds only the
    wall's files and which a session may not write): never found by a search of sys.path, and never looked for anywhere else, so a
    look-alike in ~/.claude/scripts or any other folder cannot stand in for it."""
    path = os.path.join(HERE, "no_ai_wall.py")
    if not os.path.isfile(path):
        raise ImportError("no_ai_wall.py not found beside the hook")
    # Compile the source itself: a cached .pyc planted in __pycache__ is never read, and none is written.
    sys.dont_write_bytecode = True
    with open(path, "rb") as fh:
        code = compile(fh.read(), path, "exec")
    mod = types.ModuleType("no_ai_wall")
    mod.__file__ = path
    exec(code, mod.__dict__)
    return mod


def record_guard_refusal(tool, entry, payload):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "hooks", "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record("no-ai-wall", entry, tool, session_id=payload.get("session_id"))
    except Exception:
        pass


def main():
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        payload = {}
    try:
        w = load_wall()
    except Exception:  # the shared module is gone: stay closed only when a list exists to protect
        home = os.environ.get("HOME") or os.path.expanduser("~")
        lists = ["/etc/claude-code/afa-no-ai-paths.txt", os.environ.get("NO_AI_PATHS_FILE") or os.path.join(home, ".config", "afa", "no-ai-paths.txt")]
        if any(os.path.lexists(p) for p in lists):
            sys.stderr.write("no-ai wall W9: no_ai_wall.py cannot be loaded, so file and shell tools are refused until it is restored\n")
            return 2
        return 0
    try:
        verdict = w.evaluate(payload)
    except Exception as exc:  # a bug in the check must not open the wall
        verdict = (payload.get("tool_name") or "?", "W9", "no-ai wall W9: the check failed (%s), so this call is refused. If this refusal is "
                   "wrong, write BLOCKED with these words; never route around it." % type(exc).__name__)
    if not verdict:
        return 0
    tool, entry, message = verdict
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    try:
        shape = w.command_shape(ti["command"]) if isinstance(ti.get("command"), str) else "-"
    except Exception:
        shape = "?"
    w.log_refusal(tool, entry, shape)
    record_guard_refusal(tool, entry, payload)
    sys.stderr.write(message + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
