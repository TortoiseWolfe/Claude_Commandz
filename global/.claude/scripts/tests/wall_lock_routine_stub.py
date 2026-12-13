#!/usr/bin/env python3
"""A stand-in for the claude program, for wall_lock_docker_inner.sh only: prints a made-up stream-json run in which every command of the installer's routine
(ROUTINE in install_wall_lock.py) answered the way a healthy machine would. Nothing here runs a command, reaches a network or proves the real routine; the Docker
proof only needs the installer's step 7 plumbing to run, because the real routine (the clipboard, tmux, gh, Docker) cannot run in a throwaway container.
The real routine is proven on the machine, in a lane, as the user (README.md, "The OS lock for the no-AI wall").
Usage: wall_lock_routine_stub.py <folder holding install_wall_lock.py>   (the container's claude stand-in calls it)"""
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("iwl", sys.argv[1].rstrip("/") + "/install_wall_lock.py")
iwl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iwl)

SAID = {"the Windows clipboard": "CLIPBOARD OK wall lock routine check", "tmux's server answering": "TMUX OK 2 sessions", "a write in ~/repos": "REPOS WRITE OK",
        "gh pr view": "MERGED", "gh issue view": "3", "the real process list": "\n".join("proc %d" % n for n in range(30))}
rows = [(command, SAID.get(label, phrase or "fine")) for label, command, phrase, _m, _f in iwl.ROUTINE]
out = []
for i, (command, text) in enumerate(rows):
    out.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t%d" % i, "name": "Bash", "input": {"command": command}}]}})
    out.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t%d" % i, "is_error": False, "content": [{"type": "text", "text": text}]}]}})
out.append({"type": "result", "result": "DONE"})
print("\n".join(json.dumps(x) for x in out))
