#!/usr/bin/env python3
"""Layout check: is the page handed to Jonathan one long column?

Jonathan, 25 Nov and again 28 Nov 2026: "you should already know I hate the one long column". A page a lane hands him (a STEP-FOR-JONATHAN
whose link is a localhost page or a tower page) must use the width of a 1920x1080 screen.

Usage: python3 layout_check.py <url> [--json] [--shot FILE.png]
  Opens the page at 1920x1080 in a headless Chromium inside the Playwright Docker image (host network, so a page on this machine's localhost
  answers), measures it, optionally keeps a screenshot, and judges it. Prints one line first: "PASS ..." or "FAIL ..." (with the measured
  numbers) or "ERROR ...". With --json the last line is one JSON object with the numbers and the verdict.
  Docker Desktop on WSL: its "host network" is the Docker VM's, not WSL's, so the container cannot open a page served on WSL's localhost
  (net::ERR_CONNECTION_REFUSED and the like). For a page on this machine only, the check then copies the page and what it loads from the
  same address (stylesheets, scripts, images, fonts: never a link, never another address) into a folder, gives that folder to a container
  with no network, and the browser answers every request from the copy. Requests the copy lacks are refused. The copy is removed after.
  Exit 0 = pass, 1 = one long column, 2 = could not measure (never a pass). The image is PLAYWRIGHT_IMAGE below (override with
  LAYOUT_CHECK_IMAGE; the matching playwright-core module is installed once into ~/.cache/layout-check by a throw-away container).

The rule (viewport 1920 wide, 1080 tall; every number comes from text lines, images, canvases, videos and frames that are on the page):
  span_width       = from the leftmost to the rightmost such thing (px)
  wide_band_share  = the page is cut into 40 px bands from top to bottom; the share of the bands that hold content (0 to 1) whose content
                     reaches across at least half the width (from its leftmost to its rightmost thing in that band). A row of cards in a
                     grid reaches across even when each card is mostly empty space; a column, or a column with a thin rail, does not.
  scroll_height    = the height of the whole page (px)
  FAIL when span_width < 50% of the viewport width: the content sits in one narrow column, tall or not.
  FAIL when scroll_height > 2 screens (2160 px) AND wide_band_share < 50%: the page scrolls past two screens and most of its rows
       stay inside a narrow strip (one long column, even with a wide header on top).
  Exactly half the width, exactly two screens and exactly half the rows wide pass. A page with no visible content is an error, not a pass.
Reference pages: tests/fixtures/layout_check/grid.html must pass and one_column.html must fail; tests/run_layout_check_smoke.sh runs both
in the real browser.

Also importable: judge(metrics), needs_check(url), this_host().
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

HERE = Path(__file__).resolve().parent
VIEWPORT_WIDTH = 1920
VIEWPORT_HEIGHT = 1080
MIN_SPAN_RATIO = 0.5       # the content (and half of its rows) must reach across at least half the width
MAX_SCREENS = 2            # a page longer than this many screens must also have at least half of its rows reaching across half the width
PLAYWRIGHT_VERSION = "1.57.0"
PLAYWRIGHT_IMAGE = os.environ.get("LAYOUT_CHECK_IMAGE", "mcr.microsoft.com/playwright:v%s-noble" % PLAYWRIGHT_VERSION)
CACHE = Path(os.environ.get("LAYOUT_CHECK_CACHE", str(Path.home() / ".cache" / "layout-check")))
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# What the browser says when the container's network does not reach the page (Docker Desktop on WSL, issue 339).
UNREACHABLE = ("ERR_CONNECTION_REFUSED", "ERR_ADDRESS_UNREACHABLE", "ERR_CONNECTION_TIMED_OUT", "ERR_NETWORK_ACCESS_DENIED", "ERR_NAME_NOT_RESOLVED")
MIRROR_MAX_FILES = 300
MIRROR_MAX_FILE_BYTES = 8 * 1024 * 1024
MIRROR_MAX_BYTES = 40 * 1024 * 1024


class LayoutError(Exception):
    """The page could not be measured, or had nothing to measure."""


class Unreachable(LayoutError):
    """The browser container could not open the address (its network does not reach this machine's localhost)."""


def this_host():
    return socket.gethostname().strip().lower()


def needs_check(url):
    """True for a page on this machine: loopback or this machine's own name, over http(s)."""
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not host:
        return False
    me = this_host()
    return host in LOOPBACK or host == me or host == me + ".local"


MEDIA_EXTENSIONS = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".mp4", ".webm", ".mov")


def is_media_path(url):
    """True when the address's path ends in an audio or video file name (the query and the # part are not read). Such a link is a sound or a film, not a page."""
    try:
        return urlparse(url).path.lower().endswith(MEDIA_EXTENSIONS)
    except ValueError:
        return False


def content_type(url):
    """The Content-Type the address answers a HEAD request with, lower case and without its parameters; "" when it cannot be read (then the page is measured as before)."""
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None  # (a redirect answer is read as it is; the request never leaves the address that was asked)

    try:
        # No proxy from the environment (a local address must not be sent to another machine) and no redirect followed.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "layout-check"})
        with opener.open(req, timeout=5) as r:
            return (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    except Exception:  # (any failure here only means the page is measured as it always was)
        return ""


def is_media(url):
    """An audio or video file by its name or by what it answers: skipped, never measured. The HEAD request is sent only to a page on this machine."""
    if is_media_path(url):
        return True
    return needs_check(url) and content_type(url).startswith(("audio/", "video/"))


def judge(m):
    """The rule, from measured numbers (see the header). Returns {passed, problems, span_ratio, wide_band_share, screens, ...}."""
    vw, vh = float(m["viewport_width"]), float(m["viewport_height"])
    span, wide, tall = float(m["span_width"]), float(m["wide_band_share"]), float(m["scroll_height"])
    if span <= 0 or vw <= 0 or vh <= 0 or not 0 <= wide <= 1:
        raise LayoutError("the page has no visible content to measure")
    span_ratio, screens = span / vw, tall / vh
    problems = []
    if span < MIN_SPAN_RATIO * vw:
        problems.append("content spans only %d of %d px (%d%%) across, one narrow column; the page is %d px tall (%.1f screens of %d)"
                        % (span, vw, int(span_ratio * 100), tall, screens, vh))
    if tall > MAX_SCREENS * vh and wide < MIN_SPAN_RATIO:
        problems.append("the page scrolls %d px (%.1f screens of %d, more than %d) while only %d%% of its rows reach across half the %d px width"
                        % (tall, screens, vh, MAX_SCREENS, int(wide * 100), vw))
    return {"passed": not problems, "problems": problems, "span_ratio": round(span_ratio, 4), "wide_band_share": round(wide, 4),
            "screens": round(screens, 2), "viewport_width": int(vw), "viewport_height": int(vh), "span_width": span,
            "scroll_height": tall}


def docker_cmd(url, shot=None, mirror=None):
    """One throw-away container: installs playwright-core into the cache folder the first time, then measures the page. With `mirror` (a
    folder made by mirror_page) the container gets that folder read-only and no network, and the browser answers from it."""
    uid, gid = os.getuid(), os.getgid()
    mods = "/lcmods/node_modules"
    script = ('[ -d %s/playwright-core ] || npm install --prefix /lcmods --silent --no-audit --no-fund playwright-core@%s >&2; '
              'exec node /lc/layout_check_measure.cjs "$1" %d %d "$2" "$3"' % (mods, PLAYWRIGHT_VERSION, VIEWPORT_WIDTH, VIEWPORT_HEIGHT))
    cmd = ["docker", "run", "--rm"] + (["--network", "none"] if mirror else ["--network", "host"])
    cmd += ["--cpus", "2", "--memory", "2g", "--user", "%d:%d" % (uid, gid), "-e", "HOME=/tmp",
            "-e", "NODE_PATH=" + mods, "-v", "%s:/lc:ro" % HERE, "-v", "%s:/lcmods" % CACHE]
    if mirror:
        cmd += ["-v", "%s:/mirror:ro" % Path(mirror).resolve()]
    if shot:
        cmd += ["-v", "%s:/out" % Path(shot).resolve().parent]
    cmd += [PLAYWRIGHT_IMAGE, "bash", "-c", script, "layout_check", url, ("/out/" + Path(shot).name) if shot else "",
            "/mirror/manifest.json" if mirror else ""]
    return cmd


def _refs(text, kind, base):
    """The addresses a page loads (not the links it offers): src= and <link href=> in html; url(...) and @import in css. Absolute, no #."""
    found = []
    if kind == "text/html":
        found += re.findall(r"""\b(?:src|poster|data-src)\s*=\s*["']([^"']+)["']""", text, re.I)
        for tag in re.findall(r"<link\b[^>]*>", text, re.I):
            m = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", tag, re.I)
            if m:
                found.append(m.group(1))
        for srcset in re.findall(r"""\bsrcset\s*=\s*["']([^"']+)["']""", text, re.I):
            found += [part.split()[0] for part in srcset.split(",") if part.strip()]
        found += re.findall(r"""url\(\s*["']?([^)"']+)""", text, re.I)      # style="..." and <style>
    elif kind == "text/css":
        found += re.findall(r"""url\(\s*["']?([^)"']+)""", text, re.I)
        found += re.findall(r"""@import\s+["']([^"']+)["']""", text, re.I)
    out = []
    for ref in found:
        ref = ref.strip()
        if not ref or ref.startswith(("data:", "javascript:", "mailto:", "#")):
            continue
        try:
            out.append(urldefrag(urljoin(base, ref))[0])
        except ValueError:
            pass
    return out


def mirror_page(url, dest):
    """Copy a page, and what it loads from the same address (scripts, stylesheets, images, fonts, frames), into the folder `dest`; writes
    dest/manifest.json (address -> {file, status, type}) and returns that dict. Links are not followed and no other address is asked.
    A file the page asks for that is missing stays in the copy as its 404, so the browser sees what it would have seen. Stops at the
    MIRROR_MAX_* limits. A LayoutError when the page itself cannot be copied."""
    import urllib.error
    import urllib.request
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    origin = urlparse(url)[:2]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # no proxy: a local address must not leave this machine
    manifest, queue, total = {}, [url], 0
    while queue and len(manifest) < MIRROR_MAX_FILES:
        cur = queue.pop(0)
        if cur in manifest or urlparse(cur)[:2] != origin:
            continue
        try:
            with opener.open(urllib.request.Request(cur, headers={"User-Agent": "layout-check"}), timeout=15) as r:
                status, ctype, body = r.status, r.headers.get("Content-Type") or "application/octet-stream", r.read(MIRROR_MAX_FILE_BYTES + 1)
                final = r.geturl()
        except urllib.error.HTTPError as e:
            status, ctype, body, final = e.code, e.headers.get("Content-Type") or "text/plain", b"", cur
        except (OSError, ValueError) as e:
            if cur == url:
                raise LayoutError("could not copy the page %s to measure it: %s" % (url, e))
            continue
        if len(body) > MIRROR_MAX_FILE_BYTES or total + len(body) > MIRROR_MAX_BYTES:
            continue
        total += len(body)
        name = "f%03d" % len(manifest)
        (dest / name).write_bytes(body)
        entry = {"file": name, "status": status, "type": ctype}
        manifest[cur] = entry
        if final != cur and urlparse(final)[:2] == origin:
            manifest.setdefault(final, entry)
        kind = ctype.split(";")[0].strip().lower()
        if status == 200 and kind in ("text/html", "text/css"):
            queue += _refs(body.decode("utf-8", "replace"), kind, final)
    (dest / "manifest.json").write_text(json.dumps(manifest))
    return {k: dict(v, type=v["type"].split(";")[0].strip().lower()) for k, v in manifest.items()}


def _run_container(cmd):
    try:
        p = subprocess.run(["timeout", "240"] + cmd, capture_output=True, text=True, timeout=260)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LayoutError("the browser container did not run: %s" % e)
    if p.returncode != 0:
        full = p.stderr or p.stdout or ""
        tail = " ".join(full.split())[-200:]
        msg = "the browser container failed (exit %d): %s" % (p.returncode, tail)
        raise (Unreachable if any(m in full for m in UNREACHABLE) else LayoutError)(msg)
    return p


def measure(url, shot=None):
    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        p = _run_container(docker_cmd(url, shot))
    except Unreachable as first:
        if not needs_check(url):
            raise
        # Docker Desktop on WSL: the container's host network is the Docker VM's. Measure a copy of the page instead (issue 339).
        mirror = CACHE / ("mirror-%d" % os.getpid())
        try:
            try:
                mirror_page(url, mirror)
                p = _run_container(docker_cmd(url, shot, mirror=mirror))
            except LayoutError as e:
                raise LayoutError("Docker Desktop cannot see this machine's localhost and the copy of the page could not be measured either "
                                  "(%s). First error: %s" % (e, first))
        finally:
            shutil.rmtree(mirror, ignore_errors=True)
    for line in reversed(p.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                m = json.loads(line)
                if all(k in m for k in ("viewport_width", "viewport_height", "span_width", "wide_band_share", "scroll_height")):
                    return m
            except ValueError:
                pass
            break
    raise LayoutError("the browser container printed no numbers I can read")


def main(argv):
    args = [a for a in argv if a != "--json"]
    as_json = "--json" in argv
    shot = None
    if "--shot" in args:
        i = args.index("--shot")
        if i + 1 >= len(args):
            print("ERROR --shot needs a file name")
            return 2
        shot = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print("ERROR usage: layout_check.py <url> [--json] [--shot FILE.png]")
        return 2
    url = args[0]
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).hostname:
        print("ERROR the address must be an http:// or https:// page: %s" % url)
        return 2
    if is_media(url):
        print("SKIP %s: an audio or video file is not a page, so there is no layout to measure" % url)
        if as_json:
            print(json.dumps({"passed": True, "skipped": True, "url": url}))
        return 0
    try:
        r = judge(measure(url, shot))
    except LayoutError as e:
        print("ERROR %s: %s" % (url, e))
        if as_json:
            print(json.dumps({"passed": False, "error": str(e), "url": url}))
        return 2
    r["url"] = url
    if r["passed"]:
        print("PASS %s: content spans %d of %d px (%d%%), page is %.1f screens tall" %
              (url, r["span_width"], r["viewport_width"], int(r["span_ratio"] * 100), r["screens"]))
    else:
        print("FAIL %s: one long column at %dx%d. %s" % (url, r["viewport_width"], r["viewport_height"], "; ".join(r["problems"])))
    if as_json:
        print(json.dumps(r))
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
