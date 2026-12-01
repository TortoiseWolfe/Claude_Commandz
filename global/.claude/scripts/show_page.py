#!/usr/bin/env python3
"""show_page.py: put a listen or review page on Jonathan's screen, the one way, and prove it landed.

Usage:
  show_page.py PATH [--file NAME] [--title TEXT] [--port N] [--shot OUT.png] [--no-open] [--wait SECONDS]
      PATH is a folder (served as is) or one file (its folder is served and the file is the page).
      Serves the folder on 127.0.0.1 at a free port (or --port), checks the page answers, opens it in the Windows browser
      (cmd.exe /c start), brings the window forward by title (WScript.Shell AppActivate; the title defaults to the page's <title>),
      and with --shot saves a desktop screenshot (PowerShell CopyFromScreen) to OUT.png so the lane can look at what he sees.
      Prints one line each:  URL <link> | PID <server pid> | OPENED yes | ACTIVATED True or False | SHOT <path>
      Exit 0 all steps ran, 1 the page did not answer, 2 bad arguments, 3 a Windows step failed (the URL line is still printed).
  show_page.py --stop PORT     stops the server this helper started on that port (pid kept in ~/.cache/show-page/PORT.pid).

Use when: a lane or the hub hands Jonathan a page to listen to or look at (an A/B ear page, a review page, a boss page) on the tower.
The link in the STEP-FOR-JONATHAN line is the URL line this prints, so the page it names is the one on his screen.

Why (7 Nov 2026, peer-inbox board): he asked "where am I supposed to hear it"; the hub had no script and built the page by hand,
and when it landed he wrote "finally". Now one command does serve, open, bring forward and screenshot.

Windows steps look for cmd.exe and powershell.exe first in the folder named by SHOW_PAGE_WINDIR (tests put fakes there), then on PATH.
The server is left running for him to use; --stop ends it. Stdlib only. Tests: tests/test_show_page.py.
"""
import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import time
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


def win_run(args, timeout=30):
    """Run one Windows program; return (exit code, stdout). A missing program is (127, '')."""
    exe = win_exe(args[0])
    if not exe:
        return 127, ""
    try:
        r = subprocess.run([exe] + args[1:], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, ""
    return r.returncode, r.stdout


def start_server(folder, port):
    """Start python's http.server on 127.0.0.1 in its own session; return the pid."""
    p = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(folder)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    PIDDIR.mkdir(parents=True, exist_ok=True)
    (PIDDIR / f"{port}.pid").write_text(str(p.pid))
    return p.pid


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
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


def activate(title):
    code, out = win_run(["powershell.exe", "-NoProfile", "-Command",
                         "Start-Sleep -Milliseconds 1500; (New-Object -ComObject WScript.Shell).AppActivate(" + ps_quote(title) + ")"])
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
    code, _ = win_run(["powershell.exe", "-NoProfile", "-Command", script])
    src = Path(os.environ.get("SHOW_PAGE_SHOTDIR") or WIN_SHOT_DIR) / name
    if code != 0 or not src.exists():
        return False
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), out_path)
    return True


def stop(port):
    pidfile = PIDDIR / f"{port}.pid"
    if not pidfile.exists():
        print(f"NO SERVER recorded on port {port}")
        return 1
    pid = int(pidfile.read_text().strip())
    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        pass
    pidfile.unlink()
    print(f"STOPPED {pid}")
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
    pid = start_server(folder, port)
    url = f"http://127.0.0.1:{port}/{page}"
    html = fetch(url, a.wait)
    print(f"URL {url}")
    print(f"PID {pid}")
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
        if code != 0:
            rc = 3
    if a.shot:
        if screenshot(a.shot):
            print(f"SHOT {a.shot}")
        else:
            print("SHOT FAILED")
            rc = 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
