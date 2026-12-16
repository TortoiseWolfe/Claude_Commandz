#!/usr/bin/env python3
"""show_page.py: put a listen or review page on Jonathan's screen, the one way, and prove it landed.

Usage:
  show_page.py PATH [--file NAME] [--title TEXT] [--port N] [--shot OUT.png] [--no-open] [--wait SECONDS]
      PATH is a folder (served as is) or one file (its folder is served and the file is the page).
      Serves the folder on 127.0.0.1 at a free port (or --port), checks the page answers, opens it in the Windows browser
      (cmd.exe /c start), brings the window forward by title (WScript.Shell AppActivate; the title defaults to the page's <title>),
      and with --shot saves a desktop screenshot (PowerShell CopyFromScreen) to OUT.png so the lane can look at what he sees.
      Prints one line each:  URL <link> | PID <server pid> | OPENED yes | ACTIVATED True or False | SHOT <path>
      Exit 0 all steps ran and the window came forward (ACTIVATED True), 1 the page did not answer, 2 bad arguments, 3 a Windows step failed (the URL line is still printed).
  show_page.py --stop PORT     stops the server this helper started on that port (pid kept in ~/.cache/show-page/PORT.pid).

Use when: a lane or the hub hands Jonathan a page to listen to or look at (an A/B ear page, a review page, a boss page) on the tower.
The link in the STEP-FOR-JONATHAN line is the URL line this prints, so the page it names is the one on his screen.

Why (7 Nov 2026, peer-inbox board): he asked "where am I supposed to hear it"; the hub had no script and built the page by hand,
and when it landed he wrote "finally". Now one command does serve, open, bring forward and screenshot.

A Windows step that WSL could not start (interop error "accept4 failed 110", about 3 tries in 4 under load) is tried again, 4 tries in all, SHOW_PAGE_RETRY_PAUSE
seconds apart (default 1). Before the page is opened, Windows itself is asked for it (cmd.exe curl): when that runs and does not get a 200, the
WSL server is swapped for nginx:alpine in Docker Desktop (docker run -d --rm --name show-page-PORT -p 127.0.0.1:PORT:80, the folder mounted read-only), which
Docker publishes on Windows too, and the helper prints "SERVER docker nginx:alpine (container show-page-PORT)". If Docker cannot do it, it prints
"FALLBACK FAILED (why)", puts the WSL server back and carries on. --stop removes the container. SHOW_PAGE_DOCKER names the docker program (tests set a fake).
Windows steps look for cmd.exe and powershell.exe first in the folder named by SHOW_PAGE_WINDIR (tests put fakes there), then on PATH.
The server is left running for him to use; --stop ends it. Stdlib only. Tests: tests/test_show_page.py.
"""
import argparse
import base64
import html as htmllib
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

PIDDIR = Path(os.environ.get("SHOW_PAGE_PIDDIR") or Path.home() / ".cache" / "show-page")
WIN_SHOT_DIR = "/mnt/c/Users/Public"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def win_exe(name):
    d = os.environ.get("SHOW_PAGE_WINDIR")
    if d and (Path(d) / name).exists():
        return str(Path(d) / name)
    return shutil.which(name)


INTEROP_TRIES = 4
INTEROP_MARKS = ("accept4 failed", "UtilAcceptVsock", "Input/output error", "Exec format error")


def is_interop_failure(returncode, stderr):
    """WSL could not start the Windows program (accept4 error 110 and its kin under load): the program never ran, so trying again is safe."""
    return returncode != 0 and any(m in (stderr or "") for m in INTEROP_MARKS)


def win_run(args, timeout=30):
    """Run one Windows program; return (exit code, stdout). A missing program is (127, '').
    A WSL interop failure (the program never started; about 3 tries in 4 under load) is retried, up to INTEROP_TRIES in all."""
    exe = win_exe(args[0])
    if not exe:
        return 127, ""
    pause = float(os.environ.get("SHOW_PAGE_RETRY_PAUSE", "1.0"))
    r = None
    for attempt in range(INTEROP_TRIES):
        if attempt:
            time.sleep(pause)
        try:
            r = subprocess.run([exe] + args[1:], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, ""
        except OSError as err:   # the interop layer refused to exec it
            if attempt == INTEROP_TRIES - 1:
                return 126, ""
            continue
        if not is_interop_failure(r.returncode, r.stderr):
            break
    return (r.returncode, r.stdout) if r is not None else (126, "")


def windows_reaches(url):
    """Ask Windows itself (cmd.exe curl) for the page. True: it answered 200. False: it ran and the page did not answer. None: could not ask."""
    code, out = win_run(["cmd.exe", "/c", "curl", "-s", "-o", "NUL", "-m", "5", "-w", "%{http_code}", url])
    out = out.strip()
    if re.fullmatch(r"\d{3}", out):
        return out == "200"
    return None


def docker_bin():
    return os.environ.get("SHOW_PAGE_DOCKER") or shutil.which("docker")


def docker_name(port):
    return f"show-page-{port}"


def docker_serve(folder, port):
    """Serve the folder with nginx:alpine on 127.0.0.1:port through Docker Desktop. Returns '' on success, else why not."""
    docker = docker_bin()
    if not docker:
        return "docker is not installed"
    cmd = ["timeout", "120", docker, "run", "-d", "--rm", "--name", docker_name(port), "-p", f"127.0.0.1:{port}:80",
           "-v", f"{folder}:/usr/share/nginx/html:ro", "nginx:alpine"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=130)
    except (OSError, subprocess.TimeoutExpired) as err:
        return f"docker did not run ({err})"
    if r.returncode != 0:
        return "docker run failed: " + " ".join((r.stderr or r.stdout or "").split())[-160:]
    return ""


def docker_remove(port):
    docker = docker_bin()
    if docker:
        try:
            subprocess.run(["timeout", "60", docker, "rm", "-f", docker_name(port)], capture_output=True, timeout=70)
        except (OSError, subprocess.TimeoutExpired):
            pass


def start_server(folder, port):
    """Start python's http.server on 127.0.0.1 in its own session; return the Popen."""
    return subprocess.Popen(
        [sys.executable, "-I", "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(folder)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def record_pid(port, pid):
    PIDDIR.mkdir(parents=True, exist_ok=True)
    (PIDDIR / f"{port}.pid").write_text(str(pid))


def fetch(url, wait):
    """The page's text once it answers, or None after `wait` seconds."""
    end = time.time() + wait
    while True:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if time.time() >= end:
                return None
            time.sleep(0.2)


def page_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(m.group(1))).strip() if m else ""


def ps_quote(text):
    """A PowerShell single-quoted string; the curly quotes PowerShell also treats as quotes are doubled too."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"


def ps_run(script):
    """Run a PowerShell script through -EncodedCommand (base64 of UTF-16LE): no quoting rule of cmd or interop can change it."""
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return win_run(["powershell.exe", "-NoProfile", "-EncodedCommand", enc])


def activate(title):
    code, out = ps_run("Start-Sleep -Milliseconds 1500; (New-Object -ComObject WScript.Shell).AppActivate(" + ps_quote(title) + ")")
    return code, out.strip()


def screenshot(out_path):
    name = f"show_page_{os.getpid()}.png"
    win_path = "C:\\Users\\Public\\" + name
    script = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
              "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
              "$g=[System.Drawing.Graphics]::FromImage($bmp);"
              "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
              "$bmp.Save(" + ps_quote(win_path) + ")")
    src = Path(os.environ.get("SHOW_PAGE_SHOTDIR") or WIN_SHOT_DIR) / name
    src.unlink(missing_ok=True)
    code, _ = ps_run("Start-Sleep -Milliseconds 1500;" + script)
    if code != 0 or not src.exists():
        return False
    try:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), out_path)
    except OSError:
        return False
    return True


def stop(port):
    pidfile = PIDDIR / f"{port}.pid"
    if not pidfile.exists():
        print(f"NO SERVER recorded on port {port}")
        return 1
    recorded = pidfile.read_text().strip()
    if recorded.startswith("docker:"):
        docker_remove(port)
        pidfile.unlink()
        print(f"STOPPED container {recorded[len('docker:'):]}")
        return 0
    pid = int(recorded)
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        cmdline = b""
    killed = False
    if b"http.server" in cmdline and str(port).encode() in cmdline:
        try:
            os.kill(pid, 15)
            killed = True
        except ProcessLookupError:
            pass
    pidfile.unlink()
    print(f"STOPPED {pid}" if killed else f"NOTHING TO STOP: pid {pid} is gone or is not this helper's server; record removed")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="serve a folder, open it on Jonathan's screen, bring it forward, screenshot it")
    ap.add_argument("path", nargs="?")
    ap.add_argument("--file", help="the page inside the folder, when PATH is a folder")
    ap.add_argument("--title", help="window title to bring forward (default: the page's <title>)")
    ap.add_argument("--port", type=int)
    ap.add_argument("--shot", help="save a desktop screenshot here after the page is forward")
    ap.add_argument("--no-open", action="store_true", help="serve and check the page, touch no Windows program")
    ap.add_argument("--wait", type=float, default=10.0, help="seconds to wait for the page to answer")
    ap.add_argument("--stop", type=int, metavar="PORT")
    a = ap.parse_args(argv)
    if a.stop is not None:
        return stop(a.stop)
    if not a.path or not Path(a.path).exists():
        print("show_page.py: PATH must be an existing folder or file", file=sys.stderr)
        return 2
    p = Path(a.path).resolve()
    folder, page = (p.parent, p.name) if p.is_file() else (p, a.file or "")
    if page and not (folder / page).is_file():
        print(f"show_page.py: no page {page} in {folder}", file=sys.stderr)
        return 2
    port = a.port or free_port()
    # a port someone else holds is refused BEFORE our server starts, so no timing decides whose page answers
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as err:
            print(f"SERVER DID NOT START on port {port} ({err.strerror}); nothing was opened")
            return 1
    srv = start_server(folder, port)
    url = f"http://127.0.0.1:{port}/{urllib.parse.quote(page, safe='/')}"
    html = fetch(url, a.wait)
    # the answer must come from OUR server: a port already in use makes the child exit while another server answers
    time.sleep(0.5)
    if srv.poll() is not None:
        print(f"SERVER DID NOT START on port {port} (it exited {srv.returncode}); nothing was opened")
        return 1
    note = ""
    pid_word = str(srv.pid)
    if html is not None and not a.no_open and windows_reaches(url) is False:
        # Windows asked for the page and got nothing (the WSL relay to 127.0.0.1 is down): Docker Desktop publishes its port on Windows itself
        srv.terminate()
        srv.wait()
        why = docker_serve(folder, port)
        if not why and fetch(url, a.wait) is not None and windows_reaches(url) is not False:
            pid_word = f"docker {docker_name(port)}"
            note = f"SERVER docker nginx:alpine (container {docker_name(port)})"
        else:
            why = why or "Windows still cannot reach the page through the container"
            docker_remove(port)
            srv = start_server(folder, port)
            fetch(url, a.wait)
            note = f"FALLBACK FAILED ({why}); the WSL server is back"
    if pid_word.startswith("docker"):
        record_pid(port, f"docker:{docker_name(port)}")
    else:
        record_pid(port, srv.pid)
    print(f"URL {url}")
    print(f"PID {pid_word}")
    if note:
        print(note)
    if html is None:
        print(f"PAGE DID NOT ANSWER within {a.wait:g} seconds: {url}")
        stop(port)
        return 1
    if a.no_open:
        return 0
    rc = 0
    code, _ = win_run(["cmd.exe", "/c", "start", "", url])
    if code == 0:
        print("OPENED yes")
    else:
        print(f"OPEN FAILED (cmd.exe exit {code})")
        return 3
    title = a.title or page_title(html)
    if title:
        code, out = activate(title)
        print(f"ACTIVATED {out or 'unknown'}")
        if code != 0 or out != "True":
            rc = 3
    else:
        print("ACTIVATED skipped (no title)")
    if a.shot:
        if screenshot(a.shot):
            print(f"SHOT {a.shot}")
        else:
            print("SHOT FAILED")
            rc = 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
