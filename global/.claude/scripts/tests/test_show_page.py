"""Tests for show_page.py: serve a folder, open it on the Windows screen, bring it forward, screenshot it.

The Windows programs are fakes in a temp folder named by SHOW_PAGE_WINDIR, so nothing opens on a real screen.
"""
import os
import re
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "show_page.py"

FAKE_CMD = """#!/bin/bash
echo "cmd $*" >> "$FAKE_LOG"
exit ${FAKE_CMD_EXIT:-0}
"""

FAKE_PS = """#!/bin/bash
echo "ps $*" >> "$FAKE_LOG"
case "$*" in
  *CopyFromScreen*)
    name=$(printf '%s' "$*" | grep -o 'show_page_[0-9]*\\.png' | head -1)
    [ -n "$FAKE_NO_SHOT" ] || printf 'PNG' > "$SHOW_PAGE_SHOTDIR/$name" ;;
  *AppActivate*) echo "${FAKE_ACTIVATED:-True}" ;;
esac
exit 0
"""


@pytest.fixture
def env(tmp_path):
    win = tmp_path / "win"
    win.mkdir()
    for name, body in (("cmd.exe", FAKE_CMD), ("powershell.exe", FAKE_PS)):
        f = win / name
        f.write_text(body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    shots = tmp_path / "shots"
    shots.mkdir()
    e = dict(os.environ, SHOW_PAGE_WINDIR=str(win), SHOW_PAGE_SHOTDIR=str(shots),
             SHOW_PAGE_PIDDIR=str(tmp_path / "pids"), FAKE_LOG=str(tmp_path / "log.txt"))
    e.pop("FAKE_CMD_EXIT", None)
    return e, tmp_path


def run(args, e):
    return subprocess.run([sys.executable, str(SCRIPT)] + args, capture_output=True, text=True, env=e, timeout=60)


def port_of(out):
    return int(re.search(r"URL http://127\.0\.0\.1:(\d+)/", out).group(1))


def make_page(tmp, title="Ear page A/B"):
    d = tmp / "site"
    d.mkdir()
    (d / "index.html").write_text(f"<html><head><title>{title}</title></head><body>hi</body></html>")
    return d


def stop(port, e):
    run(["--stop", str(port)], e)


def test_serves_opens_activates_and_shoots(env):
    e, tmp = env
    d = make_page(tmp)
    shot = tmp / "out" / "desk.png"
    r = run([str(d / "index.html"), "--shot", str(shot)], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert f"URL http://127.0.0.1:{port}/index.html" in r.stdout
        assert "OPENED yes" in r.stdout and "ACTIVATED True" in r.stdout and f"SHOT {shot}" in r.stdout
        assert shot.read_bytes() == b"PNG"
        log = Path(e["FAKE_LOG"]).read_text()
        assert f"cmd /c start  http://127.0.0.1:{port}/index.html" in log
        assert "AppActivate('Ear page A/B')" in log, "the window title is the page's <title>"
        # the server is still up for him to use, and it serves the page
        assert b"hi" in urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=3).read()
    finally:
        stop(port, e)


def test_folder_with_file_and_explicit_title(env):
    e, tmp = env
    d = make_page(tmp)
    r = run([str(d), "--file", "index.html", "--title", "O'Neil review"], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert "AppActivate('O''Neil review')" in Path(e["FAKE_LOG"]).read_text(), "a quote in the title is escaped"
    finally:
        stop(port, e)


def test_no_open_touches_no_windows_program(env):
    e, tmp = env
    d = make_page(tmp)
    r = run([str(d / "index.html"), "--no-open"], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0
        assert not Path(e["FAKE_LOG"]).exists()
    finally:
        stop(port, e)


def test_open_failure_exits_3_and_still_prints_the_url(env):
    e, tmp = env
    e["FAKE_CMD_EXIT"] = "1"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 3
        assert "OPEN FAILED" in r.stdout
    finally:
        stop(port, e)


def test_missing_screenshot_exits_3(env):
    e, tmp = env
    e["FAKE_NO_SHOT"] = "1"
    d = make_page(tmp)
    r = run([str(d / "index.html"), "--shot", str(tmp / "x.png")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 3
        assert "SHOT FAILED" in r.stdout and not (tmp / "x.png").exists()
    finally:
        stop(port, e)


def test_missing_path_and_missing_page_are_usage_errors(env):
    e, tmp = env
    assert run([str(tmp / "nope")], e).returncode == 2
    d = make_page(tmp)
    r = run([str(d), "--file", "gone.html"], e)
    assert r.returncode == 2 and "gone.html" in r.stderr


def test_stop_ends_the_server(env):
    e, tmp = env
    d = make_page(tmp)
    r = run([str(d / "index.html"), "--no-open"], e)
    port = port_of(r.stdout)
    assert run(["--stop", str(port)], e).returncode == 0
    assert run(["--stop", str(port)], e).returncode == 1, "second stop finds nothing recorded"
