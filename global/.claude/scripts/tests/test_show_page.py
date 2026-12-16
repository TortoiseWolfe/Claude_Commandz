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

import shutil

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "show_page.py"

FAKE_CMD = """#!/bin/bash
echo "cmd $*" >> "$FAKE_LOG"
case "$*" in
  *curl*)
    # the Windows-side look at the page: 200 once the fake Docker server is up, else FAKE_CURL_CODE (nothing printed when unset)
    if [ -e "$FAKE_DOCKER_UP" ]; then echo 200; elif [ -n "$FAKE_CURL_CODE" ]; then echo "$FAKE_CURL_CODE"; fi
    exit 0 ;;
esac
# FAKE_INTEROP_FAILS=N: the first N tries fail the way a WSL interop hiccup does (accept4 error 110 on stderr, exit 1)
if [ -n "$FAKE_INTEROP_FAILS" ]; then
  n=$(cat "$FAKE_LOG.tries" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$FAKE_LOG.tries"
  if [ "$n" -le "$FAKE_INTEROP_FAILS" ]; then echo "<3>WSL (1) ERROR: UtilAcceptVsock:271: accept4 failed 110" >&2; exit 1; fi
fi
exit ${FAKE_CMD_EXIT:-0}
"""

# a Docker that serves the -v folder on the -p port with python, so the helper can really fetch the page from it
FAKE_DOCKER = """#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$1" in
  run)
    port=$(printf '%s\\n' "$@" | grep -oE '^127\\.0\\.0\\.1:[0-9]+:80$' | cut -d: -f2)
    dir=$(printf '%s\\n' "$@" | grep -oE '^/[^:]+:/usr/share/nginx/html:ro$' | cut -d: -f1)
    [ -z "$FAKE_DOCKER_FAIL" ] || { echo "docker: Error response from daemon: pull access denied" >&2; exit 125; }
    python3 -I -m http.server "$port" --bind 127.0.0.1 --directory "$dir" >/dev/null 2>&1 &
    echo $! > "$FAKE_DOCKER_UP.pid"; : > "$FAKE_DOCKER_UP"; echo fakecontainerid ;;
  rm|stop)
    [ -e "$FAKE_DOCKER_UP.pid" ] && kill "$(cat "$FAKE_DOCKER_UP.pid")" 2>/dev/null; rm -f "$FAKE_DOCKER_UP" "$FAKE_DOCKER_UP.pid" ;;
esac
exit 0
"""

FAKE_PS = """#!/bin/bash
# the helper passes -EncodedCommand <base64 of UTF-16LE>; log the decoded script the way PowerShell would read it
script=$(printf '%s' "$3" | base64 -d | python3 -c 'import sys; sys.stdout.write(sys.stdin.buffer.read().decode("utf-16-le"))')
echo "ps $script" >> "$FAKE_LOG"
case "$script" in
  *CopyFromScreen*)
    name=$(printf '%s' "$script" | grep -o 'show_page_[0-9]*\\.png' | head -1)
    [ -n "$FAKE_NO_SHOT" ] || printf 'PNG' > "$SHOW_PAGE_SHOTDIR/$name" ;;
  *AppActivate*) echo "${FAKE_ACTIVATED:-True}" ;;
esac
exit 0
"""


@pytest.fixture
def tmp_path():
    """Shadows pytest's tmp_path: its pytest-of-<user> folder would stay in the temp folder (test_no_tmp_leak.py fails on that)."""
    d = Path(fresh_dir())
    yield d
    shutil.rmtree(d, ignore_errors=True)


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
    dock = tmp_path / "dockerbin"
    dock.mkdir()
    (dock / "docker").write_text(FAKE_DOCKER)
    (dock / "docker").chmod(0o755)
    e = dict(os.environ, SHOW_PAGE_WINDIR=str(win), SHOW_PAGE_SHOTDIR=str(shots), SHOW_PAGE_RETRY_PAUSE="0",
             SHOW_PAGE_DOCKER=str(dock / "docker"), FAKE_DOCKER_UP=str(tmp_path / "docker-up"),
             SHOW_PAGE_PIDDIR=str(tmp_path / "pids"), FAKE_LOG=str(tmp_path / "log.txt"))
    for k in ("FAKE_CMD_EXIT", "FAKE_NO_SHOT", "FAKE_ACTIVATED", "FAKE_INTEROP_FAILS", "FAKE_CURL_CODE", "FAKE_DOCKER_FAIL"):
        e.pop(k, None)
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


def test_odd_file_name_is_encoded_and_cannot_run_a_second_command(env):
    e, tmp = env
    d = make_page(tmp)
    (d / "a b&c.html").write_text("<title>odd</title>x")
    r = run([str(d / "a b&c.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert f"http://127.0.0.1:{port}/a%20b%26c.html" in r.stdout
        assert "&" not in Path(e["FAKE_LOG"]).read_text().split("cmd ", 1)[1].splitlines()[0]
    finally:
        stop(port, e)


def test_curly_apostrophe_in_title_is_doubled_inside_the_script(env):
    e, tmp = env
    d = make_page(tmp, title="Jonathan\u2019s ear page &amp; mix")
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        log = Path(e["FAKE_LOG"]).read_text()
        assert "AppActivate('Jonathan\u2019\u2019s ear page & mix')" in log, "doubled curly quote, entity decoded"
    finally:
        stop(port, e)


def test_port_already_in_use_is_refused_and_opens_nothing(env):
    e, tmp = env
    d = make_page(tmp)
    r1 = run([str(d / "index.html"), "--no-open"], e)
    port = port_of(r1.stdout)
    try:
        other = tmp / "other"
        other.mkdir()
        (other / "index.html").write_text("<title>other</title>")
        r2 = run([str(other / "index.html"), "--port", str(port)], e)
        assert r2.returncode == 1 and "SERVER DID NOT START" in r2.stdout
        assert not Path(e["FAKE_LOG"]).exists(), "no Windows program ran"
        assert int((tmp / "pids" / f"{port}.pid").read_text()) == int(re.search(r"PID (\d+)", r1.stdout).group(1)), "first server's record kept"
    finally:
        stop(port, e)


def test_activate_false_exits_3(env):
    e, tmp = env
    e["FAKE_ACTIVATED"] = "False"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 3 and "ACTIVATED False" in r.stdout
    finally:
        stop(port, e)


def test_foreign_listener_on_the_port_is_refused_before_any_server_starts(env):
    import socket
    e, tmp = env
    d = make_page(tmp)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        r = run([str(d / "index.html"), "--port", str(port)], e)
    assert r.returncode == 1 and "SERVER DID NOT START" in r.stdout
    assert not (tmp / "pids" / f"{port}.pid").exists()
    assert not Path(e["FAKE_LOG"]).exists()


def test_stop_ends_the_server(env):
    e, tmp = env
    d = make_page(tmp)
    r = run([str(d / "index.html"), "--no-open"], e)
    port = port_of(r.stdout)
    assert run(["--stop", str(port)], e).returncode == 0
    import time
    time.sleep(0.5)
    with pytest.raises(Exception):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=2)
    assert run(["--stop", str(port)], e).returncode == 1, "second stop finds nothing recorded"


def starts(e):
    """How many times the helper asked cmd.exe to start the page."""
    log = Path(e["FAKE_LOG"])
    return len([ln for ln in log.read_text().splitlines() if ln.startswith("cmd /c start")]) if log.exists() else 0


def test_a_wsl_interop_failure_is_retried_until_the_window_opens(env):
    e, tmp = env
    e["FAKE_INTEROP_FAILS"] = "2"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert "OPENED yes" in r.stdout
        assert starts(e) == 3, "two interop failures, then the third try opens it"
    finally:
        stop(port, e)


def test_the_interop_retry_gives_up_after_four_tries(env):
    e, tmp = env
    e["FAKE_INTEROP_FAILS"] = "99"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 3 and "OPEN FAILED" in r.stdout
        assert starts(e) == 4
    finally:
        stop(port, e)


def test_a_failure_that_is_not_interop_is_not_retried(env):
    e, tmp = env
    e["FAKE_CMD_EXIT"] = "1"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 3 and "OPEN FAILED (cmd.exe exit 1)" in r.stdout
        assert starts(e) == 1
    finally:
        stop(port, e)


def test_a_page_windows_cannot_reach_is_served_by_docker_nginx_instead(env):
    e, tmp = env
    e["FAKE_CURL_CODE"] = "000"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert "SERVER docker nginx:alpine (container show-page-%d)" % port in r.stdout
        assert "OPENED yes" in r.stdout
        log = Path(e["FAKE_LOG"]).read_text()
        run_line = [ln for ln in log.splitlines() if ln.startswith("docker run")][0]
        assert f"127.0.0.1:{port}:80" in run_line and f"{d}:/usr/share/nginx/html:ro" in run_line and "nginx:alpine" in run_line
        assert f"--name show-page-{port}" in run_line
        # the page now answers from the container, and --stop removes the container
        assert b"hi" in urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=3).read()
        assert run(["--stop", str(port)], e).returncode == 0
        assert f"docker rm -f show-page-{port}" in Path(e["FAKE_LOG"]).read_text()
    finally:
        stop(port, e)


def test_a_page_windows_reaches_stays_on_the_python_server(env):
    e, tmp = env
    e["FAKE_CURL_CODE"] = "200"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0 and "SERVER docker" not in r.stdout
        assert "docker run" not in Path(e["FAKE_LOG"]).read_text()
    finally:
        stop(port, e)


def test_when_windows_cannot_be_asked_there_is_no_fallback(env):
    e, tmp = env
    d = make_page(tmp)   # the fake cmd.exe prints nothing for the curl look: the helper cannot tell, so it does not swap servers
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0 and "SERVER docker" not in r.stdout
    finally:
        stop(port, e)


def test_a_failed_docker_fallback_puts_the_python_server_back_and_still_opens(env):
    e, tmp = env
    e["FAKE_CURL_CODE"] = "000"
    e["FAKE_DOCKER_FAIL"] = "1"
    d = make_page(tmp)
    r = run([str(d / "index.html")], e)
    port = port_of(r.stdout)
    try:
        assert "FALLBACK FAILED" in r.stdout and "OPENED yes" in r.stdout
        assert b"hi" in urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=3).read()
    finally:
        stop(port, e)


def test_no_open_never_asks_windows_or_docker(env):
    e, tmp = env
    e["FAKE_CURL_CODE"] = "000"
    d = make_page(tmp)
    r = run([str(d / "index.html"), "--no-open"], e)
    port = port_of(r.stdout)
    try:
        assert r.returncode == 0 and not Path(e["FAKE_LOG"]).exists()
    finally:
        stop(port, e)
