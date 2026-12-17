"""Tests for layout_check.py: the check that a page handed to Jonathan is not one long column.

No browser runs here (CI has none). The rule is judged from measured numbers, and the measuring step is a docker call that these tests
replace with a fake `docker` on PATH. The real browser run is tests/run_layout_check_smoke.sh.
"""
import json
import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import layout_check  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture
def tmp_path():
    """Replaces pytest's own tmp_path (it leaves a pytest-of-<user> folder behind, which tests/test_no_tmp_leak.py refuses): a
    fresh_dir folder, removed when the test ends."""
    import shutil
    d = fresh_dir()
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


def metrics(span=1900, wide=0.9, scroll=1080, width=1920, height=1080):
    """wide = the share of the page's 40 px bands whose content reaches across at least half the width."""
    return {"viewport_width": width, "viewport_height": height, "span_width": span, "wide_band_share": wide, "scroll_height": scroll}


# --- the rule ---------------------------------------------------------------------------------------------------------------------

def test_one_narrow_column_fails_with_the_measured_numbers():
    r = layout_check.judge(metrics(span=720, wide=0.0, scroll=5200))
    assert r["passed"] is False
    text = " ".join(r["problems"])
    assert "37%" in text            # 720 of 1920 px
    assert "4.8" in text            # 5200 px is 4.8 screens of 1080
    assert r["span_ratio"] == 0.375


def test_a_wide_grid_that_fits_one_screen_passes():
    r = layout_check.judge(metrics(span=1888, wide=0.9, scroll=1080))
    assert r["passed"] is True
    assert r["problems"] == []


def test_a_long_page_whose_rows_do_not_reach_across_fails():
    # A header that spans the width over a column with a thin rail or wide margins: every body row is narrow, the page scrolls past two screens.
    r = layout_check.judge(metrics(span=1700, wide=0.05, scroll=3600))
    assert r["passed"] is False
    assert any("scroll" in p.lower() for p in r["problems"])
    assert "5%" in " ".join(r["problems"])


def test_a_tall_sparse_grid_passes():
    # 28 Nov review: a 3-column grid of cards is mostly empty card space (each column's text is about 200 px of 600), and it scrolls past two
    # screens. Its rows reach across the width, so it is a grid, not a column. The old rule (ink width < 50%) failed it.
    r = layout_check.judge(metrics(span=1290, wide=0.95, scroll=5400))
    assert r["passed"] is True, r["problems"]


def test_a_long_page_that_fills_the_width_passes():
    assert layout_check.judge(metrics(span=1850, wide=0.8, scroll=3600))["passed"] is True


def test_exact_limits_pass():
    assert layout_check.judge(metrics(span=960, wide=1.0, scroll=1080))["passed"] is True     # exactly half the width
    assert layout_check.judge(metrics(span=1700, wide=0.0, scroll=2160))["passed"] is True    # exactly two screens
    assert layout_check.judge(metrics(span=1700, wide=0.5, scroll=3600))["passed"] is True    # exactly half the rows wide


def test_just_past_the_limits_fails():
    assert layout_check.judge(metrics(span=959, wide=1.0, scroll=1080))["passed"] is False
    assert layout_check.judge(metrics(span=1700, wide=0.0, scroll=2161))["passed"] is False
    assert layout_check.judge(metrics(span=1700, wide=0.49, scroll=3600))["passed"] is False


def test_a_blank_page_is_an_error_not_a_pass():
    try:
        layout_check.judge(metrics(span=0, wide=0))
    except layout_check.LayoutError:
        return
    raise AssertionError("a page with no visible content must not pass")


# --- which pages are checked ------------------------------------------------------------------------------------------------------

def test_loopback_pages_are_checked():
    for url in ("http://127.0.0.1:8080/index.html", "http://localhost:3000/", "http://[::1]:9000/x"):
        assert layout_check.needs_check(url), url


def test_outside_pages_are_not_checked():
    for url in ("https://github.com/o/r/pull/1", "https://example.com/", "http://127.0.0.1.evil.test/", "ftp://127.0.0.1/"):
        assert not layout_check.needs_check(url), url


def test_this_machines_own_name_is_checked():
    host = layout_check.this_host()
    assert host
    assert layout_check.needs_check(f"http://{host}:8080/page")


# --- the command line, with a fake docker -----------------------------------------------------------------------------------------

def fake_docker(tmp_path, body, code=0):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    d = bindir / "docker"
    d.write_text(textwrap.dedent(f"""\
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >> "{tmp_path}/docker-calls"
        cat <<'JSON'
        {body}
        JSON
        exit {code}
        """))
    d.chmod(d.stat().st_mode | stat.S_IEXEC)
    return bindir


def run(tmp_path, bindir, *args):
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", HOME=str(tmp_path))
    return subprocess.run([sys.executable, "-I", str(SCRIPTS / "layout_check.py"), *args], capture_output=True, text=True, env=env, timeout=60)


def test_cli_fails_a_column_and_prints_the_numbers(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics(span=720, wide=0.0, scroll=5200))), "http://127.0.0.1:8080/")
    assert p.returncode == 1, p.stdout + p.stderr
    first = p.stdout.splitlines()[0]
    assert first.startswith("FAIL")
    assert "37%" in first and "1920" in first


def test_cli_passes_a_grid(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics())), "http://127.0.0.1:8080/")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines()[0].startswith("PASS")


def test_cli_measures_in_a_container_at_1920_by_1080_on_the_host_network(tmp_path):
    run(tmp_path, fake_docker(tmp_path, json.dumps(metrics())), "http://127.0.0.1:8080/")
    call = (tmp_path / "docker-calls").read_text()
    assert call.startswith("run ")
    assert "--network host" in call and "--rm" in call
    assert "1920" in call and "1080" in call


def test_cli_docker_failure_is_exit_2_and_never_a_pass(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, "boom", code=125), "http://127.0.0.1:8080/")
    assert p.returncode == 2
    assert p.stdout.splitlines()[0].startswith("ERROR")


def test_cli_unreadable_numbers_are_exit_2(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, "not json at all"), "http://127.0.0.1:8080/")
    assert p.returncode == 2


def test_cli_refuses_a_non_web_address(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics())), "file:///etc/hostname")
    assert p.returncode == 2
    assert not (tmp_path / "docker-calls").exists()


def test_cli_json_flag_prints_one_json_object_last(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics(span=720, wide=0.0, scroll=5200))), "http://127.0.0.1:8080/", "--json")
    assert p.returncode == 1
    obj = json.loads(p.stdout.splitlines()[-1])
    assert obj["passed"] is False and obj["span_ratio"] == 0.375


# --- audio and video files are not pages (13 Dec 2026, band-song: an mp3 link was measured as "one long column") --------------------

def test_a_link_to_an_audio_or_video_file_name_is_media():
    for name in ("mp3", "wav", "ogg", "flac", "m4a", "mp4", "webm", "mov", "MP3"):
        assert layout_check.is_media_path("http://localhost:8420/clip-hook1-bars17-24.%s" % name), name
    assert layout_check.is_media_path("http://localhost:8420/clip.mp3?t=3#x")


def test_an_html_page_or_a_name_that_only_contains_an_extension_is_not_media():
    for url in ("http://localhost:8420/boss.html", "http://localhost:8420/mp3/", "http://localhost:8420/mp3.html", "http://localhost:8420/?f=a.mp3"):
        assert not layout_check.is_media_path(url), url


def _serve(content_types):
    """A throw-away local web server: path -> Content-Type. Returns (base url, stop function)."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", content_types.get(self.path, "text/html"))
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return "http://127.0.0.1:%d" % srv.server_address[1], lambda: (srv.shutdown(), srv.server_close())


def test_a_link_that_answers_audio_or_video_is_media_even_without_an_extension():
    base, stop = _serve({"/clip": "audio/mpeg", "/film": "video/mp4; codecs=avc1", "/page": "text/html; charset=utf-8"})
    try:
        assert layout_check.is_media(base + "/clip")
        assert layout_check.is_media(base + "/film")
        assert not layout_check.is_media(base + "/page")
    finally:
        stop()


def test_no_head_request_goes_to_an_address_that_is_not_on_this_machine(monkeypatch):
    calls = []
    monkeypatch.setattr(layout_check, "content_type", lambda url: calls.append(url) or "audio/mpeg")
    assert not layout_check.is_media("http://example.invalid/clip")
    assert calls == []
    assert layout_check.is_media("http://127.0.0.1:1/clip")
    assert calls == ["http://127.0.0.1:1/clip"]


def test_the_head_request_ignores_a_proxy_and_follows_no_redirect(monkeypatch):
    import http.server
    import threading
    far_hits = []

    class Far(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            far_hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()

        def log_message(self, *a):
            pass
    far = http.server.HTTPServer(("127.0.0.1", 0), Far)
    threading.Thread(target=far.serve_forever, daemon=True).start()
    far_url = "http://127.0.0.1:%d/elsewhere" % far.server_address[1]

    class Near(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(302)
            self.send_header("Location", far_url)
            self.end_headers()

        def log_message(self, *a):
            pass
    near = http.server.HTTPServer(("127.0.0.1", 0), Near)
    threading.Thread(target=near.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # a proxy that nothing listens on: used, the request would fail
        assert layout_check.content_type("http://127.0.0.1:%d/page" % near.server_address[1]) == ""
        assert far_hits == []
        assert layout_check.content_type(far_url) == "audio/mpeg"  # (and the proxy variable did not break a direct request)
    finally:
        for s in (far, near):
            s.shutdown()
            s.server_close()


def test_cli_skips_a_media_link_without_opening_a_browser(tmp_path):
    p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics(span=300, wide=0.0, scroll=5200))), "http://127.0.0.1:8420/clip-hook1-bars17-24.mp3")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines()[0].startswith("SKIP")
    assert not (tmp_path / "docker-calls").exists()


def test_cli_skips_a_link_whose_answer_is_audio(tmp_path):
    base, stop = _serve({"/clip": "audio/mpeg"})
    try:
        p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics(span=300, wide=0.0, scroll=5200))), base + "/clip")
    finally:
        stop()
    assert p.returncode == 0 and p.stdout.splitlines()[0].startswith("SKIP")
    assert not (tmp_path / "docker-calls").exists()


def test_cli_still_measures_an_html_page_beside_it(tmp_path):
    base, stop = _serve({})
    try:
        p = run(tmp_path, fake_docker(tmp_path, json.dumps(metrics(span=720, wide=0.0, scroll=5200))), base + "/boss.html")
    finally:
        stop()
    assert p.returncode == 1 and p.stdout.splitlines()[0].startswith("FAIL")
    assert (tmp_path / "docker-calls").exists()


def test_the_reference_pages_exist_for_the_smoke_run():
    d = SCRIPTS / "tests" / "fixtures" / "layout_check"
    assert (d / "grid.html").is_file() and (d / "one_column.html").is_file() and (d / "tall_grid.html").is_file()
    assert (SCRIPTS / "tests" / "run_layout_check_smoke.sh").is_file()


# --- a browser container that cannot see this machine's localhost (Docker Desktop on WSL, issue 339) -------------------------------
# There the container's "host network" is the Docker VM's, so a page served on the WSL side ends in ERR_CONNECTION_REFUSED. The check
# then copies the page and what it loads from the same address, and measures the copy (the container is given the copy, no network).

SITE = {
    "/": ("text/html", '<html><head><link rel="stylesheet" href="/s/site.css"><script src="app.js"></script></head>'
                       '<body><img src="/img/a.png"><a href="/other.html">other</a><a href="https://example.com/x.png">x</a></body></html>'),
    "/s/site.css": ("text/css", "@import url('more.css'); body { background: url(\"../img/bg.png\") }"),
    "/s/more.css": ("text/css", "p { color: red }"),
    "/app.js": ("application/javascript", "console.log(1)"),
    "/img/a.png": ("image/png", "PNGDATA"),
    "/img/bg.png": ("image/png", "BGDATA"),
    "/other.html": ("text/html", "<html>never copied: a link is not a thing the page loads</html>"),
}


def _serve_site(files):
    """A throw-away local web server that answers GET for path -> (Content-Type, body). Returns (base url, stop function)."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hit = files.get(self.path.split("?")[0])
            if not hit:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", hit[0])
            self.end_headers()
            self.wfile.write(hit[1].encode())

        do_HEAD = do_GET

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1], lambda: (srv.shutdown(), srv.server_close())


def test_mirror_copies_the_page_and_what_it_loads_from_its_own_address(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        m = layout_check.mirror_page(base + "/", tmp_path / "mirror")
    finally:
        stop()
    urls = set(m)
    assert urls == {base + p for p in ("/", "/s/site.css", "/s/more.css", "/app.js", "/img/a.png", "/img/bg.png")}
    assert m[base + "/"]["type"] == "text/html" and m[base + "/"]["status"] == 200
    assert (tmp_path / "mirror" / m[base + "/img/a.png"]["file"]).read_bytes() == b"PNGDATA"
    assert (tmp_path / "mirror" / "manifest.json").is_file()


def test_mirror_never_follows_a_link_or_leaves_the_address(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        m = layout_check.mirror_page(base + "/", tmp_path / "mirror")
    finally:
        stop()
    assert base + "/other.html" not in m
    assert not any("example.com" in u for u in m)


def test_mirror_keeps_a_missing_file_as_a_404_so_the_page_sees_what_a_browser_would(tmp_path):
    files = dict(SITE, **{"/": ("text/html", '<html><body><img src="/gone.png">hi</body></html>')})
    base, stop = _serve_site(files)
    try:
        m = layout_check.mirror_page(base + "/", tmp_path / "mirror")
    finally:
        stop()
    assert m[base + "/gone.png"]["status"] == 404


def test_mirror_stops_at_its_file_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(layout_check, "MIRROR_MAX_FILES", 3)
    base, stop = _serve_site(SITE)
    try:
        m = layout_check.mirror_page(base + "/", tmp_path / "mirror")
    finally:
        stop()
    assert len(m) == 3


def test_mirror_of_a_page_that_does_not_answer_is_a_layout_error(tmp_path):
    base, stop = _serve_site({})
    stop()
    try:
        layout_check.mirror_page(base + "/", tmp_path / "mirror")
    except layout_check.LayoutError as e:
        assert "could not copy" in str(e)
    else:
        raise AssertionError("expected a LayoutError")


def docker_that_cannot_see_localhost(tmp_path, refuse="net::ERR_CONNECTION_REFUSED", measured=None):
    """A fake docker: a run on the host network cannot reach the page (the Docker Desktop case); a run given a /mirror folder measures it
    (the folder is copied to tmp_path/seen first, because the check removes its copy when it is done)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    d = bindir / "docker"
    d.write_text(textwrap.dedent(f"""\
        #!/usr/bin/env bash
        printf '%s\\n' "$*" >> "{tmp_path}/docker-calls"
        for a in "$@"; do
          case "$a" in *:/mirror:ro) mkdir -p "{tmp_path}/seen"; cp -r "${{a%%:/mirror:ro}}/." "{tmp_path}/seen/";; esac
        done
        case "$*" in
          *:/mirror:ro*)
            cat <<'JSON'
        {json.dumps(measured or metrics())}
        JSON
            exit 0;;
        esac
        echo "page.goto: {refuse} at http://127.0.0.1:1/" >&2
        exit 1
        """))
    d.chmod(d.stat().st_mode | stat.S_IEXEC)
    return bindir


def test_cli_measures_a_copy_when_the_container_cannot_see_localhost(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        p = run(tmp_path, docker_that_cannot_see_localhost(tmp_path), base + "/")
    finally:
        stop()
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines()[0].startswith("PASS")
    calls = (tmp_path / "docker-calls").read_text().splitlines()
    assert len(calls) == 2
    assert "--network host" in calls[0] and "/mirror" not in calls[0]
    assert ":/mirror:ro" in calls[1] and "--network host" not in calls[1]     # the copy needs no network: nothing leaves the container
    seen = json.loads((tmp_path / "seen" / "manifest.json").read_text())
    assert base + "/img/a.png" in seen


def test_cli_the_copy_is_removed_when_the_check_is_done(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        run(tmp_path, docker_that_cannot_see_localhost(tmp_path), base + "/")
    finally:
        stop()
    left = list((tmp_path / ".cache" / "layout-check").glob("mirror*")) if (tmp_path / ".cache" / "layout-check").exists() else []
    assert left == []


def test_cli_a_copy_that_fails_the_rule_still_fails(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        p = run(tmp_path, docker_that_cannot_see_localhost(tmp_path, measured=metrics(span=720, wide=0.0, scroll=5200)), base + "/")
    finally:
        stop()
    assert p.returncode == 1 and p.stdout.splitlines()[0].startswith("FAIL")


def test_cli_another_container_failure_is_not_answered_with_a_copy(tmp_path):
    base, stop = _serve_site(SITE)
    try:
        p = run(tmp_path, docker_that_cannot_see_localhost(tmp_path, refuse="browserType.launch: Target crashed"), base + "/")
    finally:
        stop()
    assert p.returncode == 2
    assert len((tmp_path / "docker-calls").read_text().splitlines()) == 1


def test_cli_a_page_on_another_machine_is_not_copied(tmp_path):
    p = run(tmp_path, docker_that_cannot_see_localhost(tmp_path), "https://example.com/")
    assert p.returncode == 2
    assert len((tmp_path / "docker-calls").read_text().splitlines()) == 1


def test_cli_when_the_page_cannot_be_copied_either_the_error_names_docker_desktop(tmp_path):
    base, stop = _serve_site({})
    stop()
    p = run(tmp_path, docker_that_cannot_see_localhost(tmp_path), base + "/")
    assert p.returncode == 2
    first = p.stdout.splitlines()[0]
    assert first.startswith("ERROR") and "Docker Desktop" in first


def test_the_measuring_script_answers_from_the_copy_and_nowhere_else():
    js = (SCRIPTS / "layout_check_measure.cjs").read_text()
    assert "manifest" in js and "page.route" in js and "route.abort" in js
