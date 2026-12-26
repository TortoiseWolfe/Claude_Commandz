#!/usr/bin/env python3
"""The engine lookup answers when it runs with a terminal it is not in front of, as under the Windows scheduled task.

26 Dec 2026: lane.sh asks an interactive shell where an engine lives. Started through wsl.exe by the task, that shell stopped itself
waiting for the terminal and ignored `timeout`, so the slot filler's `lane.sh --dry-run` got no answer in 180 seconds, every run.
Here a pseudo-terminal gives the same condition, and the engine sits in a folder only the login shell puts on PATH.
"""
import os
import pty
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import tmpdirs

SCRIPTS = Path(__file__).resolve().parent.parent
ENGINE = "zzfake-engine"
LIMIT = 30   # seconds; a good lookup takes well under one


def _end_session(leader):
    """Kill what is left of the session this test started (a stopped shell stays behind otherwise). Only processes in that session."""
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if os.getsid(int(entry.name)) == leader:
                os.kill(int(entry.name), signal.SIGKILL)
        except OSError:
            pass


def _on_a_terminal(argv, env, result):
    """Run argv under its own pseudo-terminal and return what it wrote to the file `result`, or None when it never finished."""
    pid, master = pty.fork()
    if pid == 0:
        try:
            with open(result, "w") as out:
                code = subprocess.run(argv, env=env, stdout=out, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL).returncode
                out.write("exit %d\n" % code)
        finally:
            os._exit(0)
    end = time.time() + LIMIT
    try:
        while time.time() < end:
            if os.waitpid(pid, os.WNOHANG)[0]:
                return Path(result).read_text()
            time.sleep(0.1)
        return None
    finally:
        _end_session(pid)
        os.close(master)


@pytest.fixture
def home():
    root = Path(tmpdirs.fresh_dir())
    (root / "only-login").mkdir()
    (root / "only-login" / ENGINE).write_text("#!/bin/sh\n")
    (root / "only-login" / ENGINE).chmod(0o755)
    (root / ".bash_profile").write_text('PATH="$HOME/only-login:$PATH"\n')
    return root


def _env(home):
    env = {k: v for k, v in os.environ.items() if k != "AFA_ENGINES_AVAILABLE"}
    env["HOME"] = str(home)
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    return env


def test_lane_sh_finds_an_engine_only_the_login_shell_has(home):
    script = 'eval "$(sed -n \'/^engine_present()/,/^}/p\' "$1")"; engine_present "$2"; echo "found=$? dir=$engine_found_dir"'
    said = _on_a_terminal(["bash", "-c", script, "_", str(SCRIPTS / "lane.sh"), ENGINE], _env(home), home / "out")
    assert said is not None, "the lookup never answered"
    assert said.startswith("found=0 dir=\n"), said   # found by the login shell, not by the fixed folders


def test_the_dispatcher_finds_it_too(home):
    code = "import sys; sys.path.insert(0, sys.argv[1]); import openclaw_dispatch as d; print(d.engine_installed(sys.argv[2]))"
    said = _on_a_terminal([sys.executable, "-c", code, str(SCRIPTS), ENGINE], _env(home), home / "out")
    assert said is not None, "the lookup never answered"
    assert said.startswith("True\n"), said
