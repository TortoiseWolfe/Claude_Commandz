#!/usr/bin/env python3
"""Get a Nextcloud app password through Login Flow v2: Jonathan opens one link and presses "Grant access"; nobody types or sees the password.

Use when: a Nextcloud server (go.eduity.net, the co-op's own) needs a new sign-in for a script or a lane and an app password would otherwise be made by hand and pasted into an env file.

Usage: nextcloud_login_flow.py --base https://go.eduity.net --env-file ~/repos/Chattanooga-Digital/.env --prefix EDUITY_NEXTCLOUD [--app-name "NX-01 digital-clones Talk reader"] [--timeout-min 20]

    nextcloud_login_flow.py --base <server> --env-file <env file> --prefix <PREFIX> [--app-name <name>] [--timeout-min 20]

Steps, in this order (docs: https://docs.nextcloud.com/server/latest/developer_manual/client_apis/LoginFlow/index.html):
    0. Refuse before any request when the env file is tracked by git (a password must never land in a commit).
    1. POST <base>/index.php/login/v2 with the app name as the User-Agent (Nextcloud shows it as the device name).
    2. Put the login URL on Jonathan's Windows clipboard with clip_put.sh (the URL goes in on standard input, never on a command line)
       and print one line: "Login link on your clipboard: open it, sign in, press Grant access."
    3. Poll the endpoint the server named, with the token, every 5 seconds until 200 (404 means "not yet") or the timeout.
    4. Write <PREFIX>_URL, <PREFIX>_USER and <PREFIX>_APP_PASSWORD into the env file: a key already there is replaced in place,
       a missing key is appended under "# <PREFIX> Nextcloud app password from Login Flow v2, <date>". The file keeps its mode
       (a new file gets 0600) and is replaced atomically.
    5. Read back: one GET <base>/ocs/v2.php/cloud/user?format=json with the new pair. It prints
       "Saved 3 keys; sign-in check: OK (user id length N)" or the HTTP status.

Never printed, never logged, never in a temp file: the login URL, the poll token, anything the poll returns, any value in the env file.
Messages carry only fixed words, counts and HTTP status numbers. The one temporary file is the new copy of the env file itself, made
beside it with mode 0600 and renamed over it (removed again if anything fails first).
The poll endpoint and the server named in the answer must be on the same host as --base; the token and the password are never sent
anywhere else. Redirects are never followed. --base must be https (plain http only for localhost, for tests).

Exit codes: 0 saved and the sign-in check passed; 1 refused or failed before anything was saved (bad arguments, tracked env file,
the server's answer was wrong, an HTTP error); 2 saved, but the sign-in check failed (check the app password in Nextcloud's
security settings); 3 the clipboard did not take the link; 4 timed out waiting for Grant access (nothing saved).
Standard library only.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

CLIP_PUT = os.path.expanduser("~/.claude/scripts/clip_put.sh")
DEFAULT_APP_NAME = "NX-01 digital-clones Talk reader"
POLL_SECONDS = 5
HTTP_TIMEOUT = 30
PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
SAFE_VALUE_RE = re.compile(r"^[A-Za-z0-9_.@:/+=,-]+$")
LOOPBACK = ("localhost", "127.0.0.1", "::1")

_sleep = time.sleep
_now = time.monotonic


class Fail(Exception):
    """A fixed-words failure: str(exception) is safe to print and carries the exit code."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):   # never resend a token or an auth header somewhere else
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def http(method, url, headers=None, data=None):
    """One request. Returns (status, body bytes). A 3xx, 4xx or 5xx is a status, not an exception; a network error is Fail."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with _OPENER.open(req, timeout=HTTP_TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Fail("network error (" + type(e).__name__ + ")")


def origin(url):
    p = urllib.parse.urlsplit(url)
    return (p.scheme.lower(), (p.hostname or "").lower(), p.port or (443 if p.scheme.lower() == "https" else 80))


def check_base(base):
    p = urllib.parse.urlsplit(base)
    if p.scheme not in ("http", "https") or not p.hostname or p.query or p.fragment or p.username or p.password:
        raise Fail("--base must be a plain server address like https://go.eduity.net")
    if p.scheme == "http" and p.hostname.lower() not in LOOPBACK:
        raise Fail("--base must be https")
    return base.rstrip("/")


def same_host(url, base):
    return origin(url) == origin(base)


def env_file_tracked(path):
    """True when git tracks the file. A file outside any repository is not tracked. Git missing or confused: refuse (Fail)."""
    d, name = os.path.split(path)
    d = d or "."
    if not os.path.isdir(d):
        raise Fail("the env file's folder does not exist")
    env = dict(os.environ, LC_ALL="C", LANGUAGE="C")
    try:
        # Fail closed: "not tracked" is only believed when git says "not a git repository" (rev-parse) or exits 1 (ls-files).
        # Any other git trouble (exit 128 for a repository git will not open, a missing git) refuses.
        inside = subprocess.run(["git", "-C", d, "rev-parse", "--is-inside-work-tree"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, timeout=20)
        if inside.returncode != 0:
            if b"not a git repository" in inside.stderr:
                return False
            raise Fail("git would not open the env file's folder; not continuing")
        r = subprocess.run(["git", "-C", d, "ls-files", "--error-unmatch", "--", name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=20)
    except (OSError, subprocess.SubprocessError):
        raise Fail("cannot ask git whether the env file is tracked; not continuing")
    if r.returncode == 0:
        return True
    if r.returncode == 1:   # not in the index
        return False
    raise Fail("git gave an unexpected answer about the env file; not continuing")


def start_flow(base, app_name):
    status, body = http("POST", base + "/index.php/login/v2", {"User-Agent": app_name, "Accept": "application/json"}, b"")
    if status != 200:
        raise Fail(f"could not start the login flow: HTTP {status}")
    try:
        j = json.loads(body)
        token, endpoint, login = j["poll"]["token"], j["poll"]["endpoint"], j["login"]
    except (ValueError, KeyError, TypeError):
        raise Fail("the server's answer to the flow start was not the expected shape")
    if not all(isinstance(x, str) and x for x in (token, endpoint, login)):
        raise Fail("the server's answer to the flow start was not the expected shape")
    if not same_host(endpoint, base) or not same_host(login, base):
        raise Fail("the server named a link on another host; not continuing")
    return token, endpoint, login


def put_on_clipboard(text):
    try:
        r = subprocess.run([CLIP_PUT], input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        raise Fail("the clipboard script could not run", 3)
    if r.returncode != 0:
        raise Fail(f"the clipboard did not take the link (clip_put.sh exit {r.returncode})", 3)


def poll(endpoint, token, app_name, timeout_min):
    deadline = _now() + timeout_min * 60
    data = urllib.parse.urlencode({"token": token}).encode()
    headers = {"User-Agent": app_name, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}
    while True:
        status, body = None, b""
        try:
            status, body = http("POST", endpoint, headers, data)
        except Fail:
            pass   # a network blip: try again until the deadline
        if status == 200:
            try:
                j = json.loads(body)
                server, user, pw = j["server"], j["loginName"], j["appPassword"]
            except (ValueError, KeyError, TypeError):
                raise Fail("the server's final answer was not the expected shape")
            if not all(isinstance(x, str) and x for x in (server, user, pw)):
                raise Fail("the server's final answer was not the expected shape")
            return server, user, pw
        if status is not None and status != 404 and status < 500:
            raise Fail(f"the poll was refused: HTTP {status}")
        if _now() + POLL_SECONDS > deadline:
            raise Fail(f"timed out after {timeout_min:g} minutes without Grant access; nothing saved", 4)
        _sleep(POLL_SECONDS)


def format_value(v):
    if any(c in v for c in "\r\n\0"):
        raise Fail("a value from the server has a line break in it; not writing it", 1)
    if SAFE_VALUE_RE.match(v):
        return v
    if "'" not in v:
        return "'" + v + "'"
    raise Fail("a value from the server cannot be written safely to an env file", 1)


def write_env(path, prefix, values, today=None):
    """Replace or append the keys in the env file atomically, keeping its mode. values: ordered dict key -> value."""
    lines = []
    mode = 0o600
    if os.path.exists(path):
        mode = os.stat(path).st_mode & 0o7777
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        lines = text.splitlines(keepends=True)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
    formatted = {k: f"{k}={format_value(v)}\n" for k, v in values.items()}
    seen = set()
    out = []
    for line in lines:
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        k = m.group(1) if m else None
        if k in formatted:
            if k in seen:
                continue   # a duplicate of a key we already replaced
            seen.add(k)
            out.append(formatted[k])
        else:
            out.append(line)
    missing = [k for k in formatted if k not in seen]
    if missing:
        if out and out[-1].strip():
            out.append("\n")
        out.append(f"# {prefix} Nextcloud app password from Login Flow v2, {(today or date.today()).isoformat()}\n")
        out.extend(formatted[k] for k in missing)
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".env-write-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write("".join(out))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_back(base, user, pw):
    auth = base64.b64encode(f"{user}:{pw}".encode()).decode()
    status, body = http("GET", base + "/ocs/v2.php/cloud/user?format=json",
                        {"OCS-APIRequest": "true", "Accept": "application/json", "Authorization": "Basic " + auth})
    if status != 200:
        raise Fail(f"Saved 3 keys; sign-in check FAILED: HTTP {status}", 2)
    try:
        uid = json.loads(body)["ocs"]["data"]["id"]
        if not isinstance(uid, str) or not uid:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise Fail("Saved 3 keys; sign-in check FAILED: the answer was not the expected shape", 2)
    return len(uid)


def run(args):
    if not PREFIX_RE.match(args.prefix):
        raise Fail("--prefix must be capital letters, digits and underscores, like EDUITY_NEXTCLOUD")
    if args.timeout_min <= 0:
        raise Fail("--timeout-min must be more than 0")
    base = check_base(args.base)
    path = os.path.realpath(os.path.expanduser(args.env_file))
    if os.path.isdir(path):
        raise Fail("--env-file is a folder")
    if env_file_tracked(path):
        raise Fail("REFUSED: the env file is tracked by git; a password must not be written where a commit can take it")
    token, endpoint, login = start_flow(base, args.app_name)
    put_on_clipboard(login)
    print("Login link on your clipboard: open it, sign in, press Grant access.", flush=True)
    print(f"Waiting up to {args.timeout_min:g} minutes for Grant access...", flush=True)
    server, user, pw = poll(endpoint, token, args.app_name, args.timeout_min)
    note = None
    if not same_host(server, base):
        note = "note: the server's answer named another address than --base; used --base"
        server = base
    server = server.rstrip("/")
    p = args.prefix
    write_env(path, p, {f"{p}_URL": server, f"{p}_USER": user, f"{p}_APP_PASSWORD": pw})
    if note:
        print(note, flush=True)
    n = read_back(server, user, pw)
    print(f"Saved 3 keys; sign-in check: OK (user id length {n})")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Nextcloud Login Flow v2 helper: Jonathan presses Grant access, the env file gets the app password.")
    ap.add_argument("--base", required=True, help="the Nextcloud server, like https://go.eduity.net")
    ap.add_argument("--env-file", required=True, help="the env file to write (must not be tracked by git)")
    ap.add_argument("--prefix", required=True, help="key prefix, like EDUITY_NEXTCLOUD")
    ap.add_argument("--app-name", default=DEFAULT_APP_NAME, help="the device name Nextcloud shows")
    ap.add_argument("--timeout-min", type=float, default=20.0, help="minutes to wait for Grant access")
    args = ap.parse_args(argv)
    try:
        run(args)
    except Fail as e:
        print(f"nextcloud_login_flow: {e}", file=sys.stderr)
        return e.code
    except Exception as e:   # no traceback: nothing here may echo a value
        print(f"nextcloud_login_flow: failed ({type(e).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
