"""Tests for coop_local_buffer.py: the local model reads co-op text first, the scrubber cleans its answer, only the clean result is printed, and a missing
or unusable model prints no raw text. A fake Ollama on 127.0.0.1 stands in for the model. Every name, address and number here is made up."""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "coop_local_buffer.py"
sys.path.insert(0, str(HERE))
import coop_fixtures as fx  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

RAW = "\n".join([
    "%s: please move the shared calendar card to Done, ring me on %s" % (fx.ZELDA, fx.ZELDA_PHONE),
    "%s wrote from %s that the backup job failed on Tuesday" % (fx.BARNABY, fx.BARNABY_EMAIL),
])


class Fake(http.server.BaseHTTPRequestHandler):
    state: dict = {}

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/tags":
            self._send({"models": [{"name": self.state["tag"]}]})
        else:
            self._send({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
        st = self.state
        st["calls"] += 1
        st["bodies"].append(body)
        if st["calls"] in st["bad_calls"]:
            return self._send({"message": {"content": "not json {"}})
        self._send({"message": {"content": json.dumps({"bullets": st["bullets"]})}})


@pytest.fixture
def server():
    Fake.state = {"tag": "qwen3.5:9b", "calls": 0, "bodies": [], "bad_calls": set(), "bullets": []}
    srv = http.server.HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port, Fake.state
    srv.shutdown()


@pytest.fixture
def home():
    tmp_path = Path(fresh_dir(prefix="coop-buffer-"))
    fx.write_json(str(tmp_path / "roster.json"), fx.ROSTER)
    fx.write_json(str(tmp_path / "scrub.json"), {"folders": ["~/repos/x*"], "allow": [], "ner": False})
    return tmp_path


def run(home, url, text, *extra, stdin=True):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home),
           "COOP_ROSTER_FILE": str(home / "roster.json"), "COOP_SCRUBBER_CONFIG": str(home / "scrub.json"),
           "COOP_SCRUBBER_LOG": str(home / "log.txt"), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, "-I", str(SCRIPT), "-", "--url", url, *extra], input=text,
                          capture_output=True, text=True, env=env, timeout=60)


def test_clean_result_only(server, home):
    url, st = server
    # the made-up model slips: it writes a roster name, an email and a phone number into its answer
    st["bullets"] = ["%s asked for the calendar card to move to Done" % fx.ZELDA,
                     "write to %s or call %s about the backup job" % (fx.BARNABY_EMAIL, fx.ZELDA_PHONE)]
    r = run(home, url, RAW)
    assert r.returncode == 0, r.stderr
    for secret in (fx.ZELDA, fx.BARNABY, fx.ZELDA_EMAIL, fx.BARNABY_EMAIL, fx.ZELDA_PHONE, fx.BARNABY_PHONE, "Quillfeather"):
        assert secret not in r.stdout
    assert "[PERSON_1]" in r.stdout and "[EMAIL_2]" in r.stdout and "[PHONE_1]" in r.stdout
    assert "calendar card" in r.stdout and r.stdout.startswith("- ")
    # the raw words reach the model only; the printed text is the bullets and nothing else
    assert "ring me on" not in r.stdout and "failed on Tuesday" not in r.stdout
    assert st["calls"] == 1 and st["bodies"][0]["stream"] is False


def test_unreachable_model_prints_no_raw_text(home):
    r = run(home, "http://127.0.0.1:9", RAW)  # nothing listens on the discard port
    assert r.returncode == 2
    assert r.stdout == ""
    assert fx.ZELDA not in r.stderr and "calendar" not in r.stderr and fx.ZELDA_EMAIL not in r.stderr


def test_missing_model_is_blocked(server, home):
    url, st = server
    st["tag"] = "some-other:1b"
    r = run(home, url, RAW)
    assert r.returncode == 2 and r.stdout == "" and st["calls"] == 0


@pytest.mark.parametrize("bad", ["http://example.com:11434", "https://127.0.0.1:11434", "http://10.0.0.5:11434", "http://127.0.0.1.evil.test:11434"])
def test_only_loopback_is_allowed(home, bad):
    r = run(home, bad, RAW)
    assert r.returncode == 2 and r.stdout == ""
    assert "only http://127.0.0.1" in r.stderr


def test_unusable_answer_after_two_tries(server, home):
    url, st = server
    st["bad_calls"] = {1, 2}
    r = run(home, url, RAW)
    assert r.returncode == 3 and r.stdout == "" and st["calls"] == 2
    assert fx.ZELDA not in r.stderr and fx.BARNABY_EMAIL not in r.stderr


def test_one_bad_answer_is_retried(server, home):
    url, st = server
    st["bad_calls"] = {1}
    st["bullets"] = ["the backup job failed"]
    r = run(home, url, RAW)
    assert r.returncode == 0 and "backup job failed" in r.stdout and st["calls"] == 2


def test_broken_scrubber_config_prints_nothing(server, home):
    url, st = server
    st["bullets"] = ["a note"]
    (home / "scrub.json").write_text("{ not json")
    r = run(home, url, RAW)
    assert r.returncode == 3 and r.stdout == ""


def test_long_text_is_cut_into_pieces(server, home):
    url, st = server
    st["bullets"] = ["a point"]
    text = "\n".join("line %d about the shared calendar and the backups" % i for i in range(60))
    r = run(home, url, text, "--max-chars", "400")
    assert r.returncode == 0
    assert st["calls"] > 1 and r.stdout.count("- a point") == st["calls"]


def test_empty_input_and_empty_answer(server, home):
    url, st = server
    r = run(home, url, "   \n")
    assert r.returncode == 2 and st["calls"] == 0
    st["bullets"] = []
    r = run(home, url, RAW)
    assert r.returncode == 0 and "nothing worth passing on" in r.stdout


def test_file_argument(server, home):
    url, st = server
    st["bullets"] = ["the card moved"]
    f = home / "talk.txt"
    f.write_text(RAW)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "COOP_ROSTER_FILE": str(home / "roster.json"),
           "COOP_SCRUBBER_CONFIG": str(home / "scrub.json"), "COOP_SCRUBBER_LOG": str(home / "log.txt")}
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(f), "--url", url], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0 and "the card moved" in r.stdout
