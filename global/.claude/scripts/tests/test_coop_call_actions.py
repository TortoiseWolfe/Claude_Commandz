"""Tests for coop_call_actions.py: the checker keeps only quotes that are in the transcript word for word, the tool talks only to
a local Ollama, and the whole flow (stub server, retries, skipped window, mode 600, no quote text on stdout) holds.

The test text is invented. No real call is read."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..")
sys.path.insert(0, SCRIPTS)
import coop_call_actions as cca  # noqa: E402

TOOL = os.path.join(SCRIPTS, "coop_call_actions.py")


@pytest.fixture
def tmp_path():  # pytest's own tmp_path leaves a pytest-of-<user> folder, which test_no_tmp_leak refuses
    with tempfile.TemporaryDirectory(prefix="cc-test-") as d:
        yield Path(d)


def test_whole_flow_selftest_passes():
    r = subprocess.run([sys.executable, "-I", TOOL, "--selftest"], capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SELFTEST OK" in r.stdout


def test_normalise_ignores_case_punctuation_and_spacing():
    assert cca.normalise("  Don't   STOP, now!  ") == "don t stop now"


def test_srt_cues_and_windows_overlap_with_whole_cues():
    srt = "".join("%d\n00:00:%02d,000 --> 00:00:%02d,500\ncue number %d has some words in it\n\n" % (i + 1, i, i, i) for i in range(20))
    cues = cca.parse_srt(srt)
    assert len(cues) == 20 and cues[3]["start"] == 3.0
    wins = cca.build_windows(cues, 120, 60)
    assert wins[0][0] == 0 and wins[-1][1] == 20
    for (a, b), (c, d) in zip(wins, wins[1:]):
        assert c > a and c < b  # moves on, and overlaps the window before


def test_checker_keeps_true_drops_paraphrase_and_short():
    cues = cca.parse_srt("1\n00:00:00,000 --> 00:00:04,000\nso the backup copies get deleted on friday\n\n"
                         "2\n00:00:05,000 --> 00:00:09,000\nGreg will send the policy draft to everybody tomorrow\n\n")
    win = cca.Joined(cues)
    counts = {"bad_shape": 0, "too_short": 0, "not_in_window": 0, "not_in_transcript": 0, "duplicate": 0}
    items = [
        {"kind": "owes", "quote": "Greg will send the policy draft to everybody tomorrow."},
        {"kind": "owes", "quote": "Greg promised to send the draft to the whole team"},
        {"kind": "owes", "quote": "Greg will send"},
        {"kind": "nonsense", "quote": "Greg will send the policy draft to everybody tomorrow"},
    ]
    kept = cca.check_items(items, win, win.padded, None, counts)
    assert len(kept) == 1 and kept[0]["start"] == 5.0
    assert counts["not_in_window"] == 1 and counts["too_short"] == 1 and counts["bad_shape"] == 1


@pytest.mark.parametrize("url", ["http://192.0.2.1:11434", "https://127.0.0.1:11434", "http://127.0.0.1@evil.example", "http://example.com"])
def test_non_local_urls_are_refused(url):
    with pytest.raises(SystemExit):
        cca.check_url(url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://localhost:11434"])
def test_local_urls_pass(url):
    assert cca.check_url(url) == url


# ---------------------------------------------------------------- the clean step (invented text only; no Ollama)

import re  # noqa: E402


def make_srt(texts, step=5):
    return "\n".join("%d\n00:%02d:%02d,000 --> 00:%02d:%02d,500\n%s\n" % (
        i + 1, (i * step) // 60, (i * step) % 60, (i * step + 3) // 60, (i * step + 3) % 60, t) for i, t in enumerate(texts))


def numbered(text):
    """{n: raw} from the numbered text the clean step sends."""
    return {int(m.group(1)): m.group(2) for m in (re.match(r"^(\d+): (.*)$", ln) for ln in text.splitlines()) if m}


CLEAN_RAW = [
    "um so we should uh book the Quillmarsh venue",         # 0 filler
    "the the Fennick budget is ready, Dara",                # 1 stutter
    "we could maybe go no wait the Fennick review is friday",  # 2 false start
    "pass the Zorble salt please",                          # 3 the trap
    "send the Morvane notes",                               # 4 plain
    "all done here",                                        # 5 plain
]
CLEAN_ANSWER = {
    0: "so we should book the Quillmarsh venue",
    1: "the Fennick budget is ready, Dara",
    2: "the Fennick review is friday",
    3: "pass the Zorble salt please now",                   # the added word
    4: "send the Morvane notes",
    5: "all done here",
}


def cues_of(texts):
    return cca.parse_srt(make_srt(texts))


def test_a_subset_keep_removes_filler_and_stutter_and_keeps_raw_spelling():
    assert cca.subset_keep("So um we, uh, Agreed.", "so we agreed") == "So we, Agreed."
    assert cca.subset_keep("my my plan", "my plan") == "my plan"
    assert cca.subset_keep("Ok, Dara said: go.", "dara said go") == "Dara said: go."
    assert cca.subset_keep("we agreed", "we all agreed") is None       # an added word
    assert cca.subset_keep("we agreed today", "today we agreed") is None  # reordered
    assert cca.subset_keep("we agreed", "") is None
    assert cca.subset_keep("we agreed", "  ,, ") is None
    assert cca.word_count("So um, we agreed.") == 4


def test_b_clean_cues_trap_kept_raw_and_words_add_up(monkeypatch):
    cues = cues_of(CLEAN_RAW)
    monkeypatch.setattr(cca, "ask_clean_window", lambda base, model, text, timeout: {n: CLEAN_ANSWER[n] for n in numbered(text)})
    lines, st = cca.clean_cues("http://127.0.0.1:1", "m", cues, 5000, 0, 5)
    assert len(lines) == 6
    assert [ln[:10] for ln in lines] == ["[00:00:00]", "[00:00:05]", "[00:00:10]", "[00:00:15]", "[00:00:20]", "[00:00:25]"]
    assert lines[3].endswith("pass the Zorble salt please") and "now" not in lines[3]
    assert lines[0].endswith("so we should book the Quillmarsh venue")
    assert lines[2].endswith("the Fennick review is friday")
    assert lines[1].endswith("the Fennick budget is ready, Dara")
    assert st["cues_kept_raw"] == 1 and st["cues_failing_subset"] == 1
    assert st["words_kept"] + st["words_dropped"] == sum(cca.word_count(t) for t in CLEAN_RAW)
    assert st["words_dropped"] > 0 and st["windows_read"] == 1 and st["windows_skipped"] == 0


def test_c_missing_empty_and_failed_window_keep_raw(monkeypatch):
    cues = cues_of(CLEAN_RAW)

    def fake(base, model, text, timeout):
        ans = numbered(text)
        ans.pop(1, None)       # not answered
        ans[4] = ""            # cleaned to nothing
        return ans
    monkeypatch.setattr(cca, "ask_clean_window", fake)
    lines, st = cca.clean_cues("http://127.0.0.1:1", "m", cues, 5000, 0, 5)
    assert lines[1].endswith(CLEAN_RAW[1]) and lines[4].endswith(CLEAN_RAW[4])
    assert st["cues_kept_raw"] == 2 and st["cues_failing_subset"] == 1  # only the empty answer failed the check

    wins = cca.build_windows(cues, 90, 0)
    assert len(wins) == 2

    def fail_second(base, model, text, timeout):
        if 0 not in numbered(text):
            raise ValueError("bad")
        return numbered(text)
    monkeypatch.setattr(cca, "ask_clean_window", fail_second)
    lines, st = cca.clean_cues("http://127.0.0.1:1", "m", cues, 90, 0, 5)
    assert st["windows_skipped"] == 1 and st["windows_read"] == 1
    assert len(lines) == 6 and all(lines[i].endswith(CLEAN_RAW[i]) for i in range(wins[1][0], 6))
    assert st["cues_kept_raw"] == 6 - wins[1][0]


def test_d_overlap_cues_are_decided_once_by_the_first_window(monkeypatch):
    texts = ["um cue number %d has some words in it" % i for i in range(12)]
    cues = cues_of(texts)
    wins = cca.build_windows(cues, 130, 70)
    assert len(wins) > 2 and wins[1][0] < wins[0][1]
    calls = []

    def fake(base, model, text, timeout):
        calls.append(1)
        ans = numbered(text)
        if len(calls) == 1:  # the first window drops the filler
            return {n: t.replace("um ", "", 1) for n, t in ans.items()}
        return {n: t.split()[0] for n, t in ans.items()}  # any later answer would cut the line to one word
    monkeypatch.setattr(cca, "ask_clean_window", fake)
    lines, st = cca.clean_cues("http://127.0.0.1:1", "m", cues, 130, 70, 5)
    assert len(lines) == len(cues) == st["cues"]
    for i in range(wins[0][0], wins[0][1]):
        assert lines[i].endswith("cue number %d has some words in it" % i)
    assert len(calls) == len(wins)


def test_e_write_clean_mode_previous_and_inputs_untouched(tmp_path):
    (tmp_path / "transcript.srt").write_text(make_srt(CLEAN_RAW))
    (tmp_path / "transcript.md").write_text("# Call\n\n[00:00:00] um so we\n")
    before = [(tmp_path / n).read_bytes() for n in ("transcript.srt", "transcript.md")]
    p = cca.write_clean(tmp_path, ["[00:00:00] one", "[00:00:05] two"])
    assert p.read_text() == "[00:00:00] one\n[00:00:05] two\n" and (p.stat().st_mode & 0o777) == 0o600
    cca.write_clean(tmp_path, ["[00:00:00] three"])
    prev = tmp_path / "transcript-clean.previous.md"
    assert prev.read_text() == "[00:00:00] one\n[00:00:05] two\n" and (prev.stat().st_mode & 0o777) == 0o600
    assert (tmp_path / "transcript-clean.md").read_text() == "[00:00:00] three\n"
    assert before == [(tmp_path / n).read_bytes() for n in ("transcript.srt", "transcript.md")]


def test_f_default_mode_cleans_first_then_reads_clean(tmp_path, monkeypatch):
    texts = ["um so the Tessolin ledger is late", "the the Tessolin ledger moves to january", "all done for today then"]
    (tmp_path / "transcript.srt").write_text(make_srt(texts))
    clean_calls, read_texts = [], []

    def fake_clean(base, model, text, timeout):
        clean_calls.append(1)
        return {n: re.sub(r"\b(um|the the)\b ?", lambda m: "the " if m.group(1) == "the the" else "", t, count=1) for n, t in numbered(text).items()}
    monkeypatch.setattr(cca, "ask_clean_window", fake_clean)
    monkeypatch.setattr(cca, "check_server", lambda *a: None)
    monkeypatch.setattr(cca, "ask_window", lambda base, model, text, timeout: read_texts.append(text) or [])
    d = str(tmp_path)

    assert cca.main(["--dir", d]) == 0
    clean = tmp_path / "transcript-clean.md"
    assert clean.is_file() and len(clean_calls) == 1
    assert "um" not in " ".join(read_texts).split() and "so the Tessolin ledger is late" in " ".join(read_texts)
    rep = (tmp_path / "report.md").read_text()
    assert "reading: transcript-clean.md" in rep and "clean: cues 3" in rep

    assert cca.main(["--dir", d]) == 0            # fresh: not rebuilt
    assert len(clean_calls) == 1
    srt_m = (tmp_path / "transcript.srt").stat().st_mtime
    os.utime(clean, (srt_m - 100, srt_m - 100))   # stale: older than the srt
    assert cca.main(["--dir", d]) == 0
    assert len(clean_calls) == 2

    os.remove(clean)
    os.remove(tmp_path / "transcript-clean.previous.md")
    assert cca.main(["--dir", d, "--raw"]) == 0   # --raw never makes a clean file
    assert not clean.exists() and len(clean_calls) == 2


def test_f2_raw_run_prints_the_raw_line(tmp_path, monkeypatch, capsys):
    (tmp_path / "transcript.srt").write_text(make_srt(["um so the Tessolin ledger is late"]))
    monkeypatch.setattr(cca, "check_server", lambda *a: None)
    monkeypatch.setattr(cca, "ask_window", lambda *a: [])
    assert cca.main(["--dir", str(tmp_path), "--raw"]) == 0
    out = capsys.readouterr().out
    assert "RAW: reading the raw captions (--raw), not the cleaned file" in out
    assert "reading: RAW captions (--raw)" in (tmp_path / "report.md").read_text()


def test_g_quotes_checked_against_the_clean_text(tmp_path):
    clean = cca.parse_clean_md("[00:00:00] so we agreed on the Brindle budget\n[00:00:05] Dara sends the Brindle plan to everyone\n")
    assert [c["start"] for c in clean] == [0.0, 5.0]
    whole = cca.Joined(clean)
    counts = {"bad_shape": 0, "too_short": 0, "not_in_window": 0, "not_in_transcript": 0, "not_in_raw": 0, "duplicate": 0}
    raw_only = {"kind": "decision", "quote": "so um we agreed on the Brindle budget"}
    spans = {"kind": "decision", "quote": "so we agreed on the Brindle budget"}
    kept = cca.check_items([raw_only, spans], whole, whole.padded, None, counts, {0, 5})
    assert len(kept) == 1 and kept[0]["start"] == 0.0 and counts["not_in_window"] == 1
    # the same quote, but the raw captions have no cue at second 0: dropped and counted
    counts2 = dict.fromkeys(counts, 0)
    assert cca.check_items([spans], whole, whole.padded, None, counts2, {5, 9}) == [] and counts2["not_in_raw"] == 1


def test_h_md_false_alarm_is_the_time_stamps(tmp_path):
    words = ["alder", "bramble", "cinder", "dorrin", "ember", "fallow", "garnet", "hollin", "ivory", "juniper", "kestrel", "lumen"]
    texts = []
    for i in range(400):
        k = 3 + i % 4
        texts.append(" ".join(words[(i * 5 + j * 7 + i // 12) % 12] + str((i + j) % 9) for j in range(k)))
    cues = cues_of(texts)
    assert len(cues) == 400
    md = "# Call\n\nSource: invented\n\n" + "\n".join("[%s] %s" % (cca.fmt_time(c["start"]), c["text"]) for c in cues) + "\n"
    srt_norm = cca.Joined(cues).text
    assert cca.md_matches_srt(cca.normalise(md), srt_norm) is False          # the old path: digits break the runs
    assert cca.md_matches_srt(cca.normalise(cca.strip_md_times(md)), srt_norm) is True


def test_i_compare_counts_only(tmp_path, capsys):
    (tmp_path / "transcript.srt").write_text(make_srt(["alpha one two", "bravo three four", "charlie five six", "delta seven eight"]))
    (tmp_path / "transcript.md").write_text("# Call\n\n[00:00:00] alpha one two\n[00:00:05] bravo three NINE\n[00:00:15] delta seven eight\n[00:00:40] echo extra line\n")
    assert cca.main(["--dir", str(tmp_path), "--compare"]) == 0
    out = capsys.readouterr().out
    assert out == "compare: srt cues 4, md cues 4, same 2, differing 1, missing 1, extra 1\n"
    for w in ("alpha", "bravo", "charlie", "echo"):
        assert w not in out


def test_j_nothing_prints_call_text_and_reports_are_private(tmp_path, monkeypatch, capsys):
    (tmp_path / "transcript.srt").write_text(make_srt(CLEAN_RAW))
    monkeypatch.setattr(cca, "ask_clean_window", lambda base, model, text, timeout: {n: CLEAN_ANSWER[n] for n in numbered(text)})
    monkeypatch.setattr(cca, "check_server", lambda *a: None)
    monkeypatch.setattr(cca, "ask_window", lambda *a: [{"kind": "decision", "quote": "pass the Zorble salt please"}])
    assert cca.main(["--dir", str(tmp_path), "--clean"]) == 0
    assert (tmp_path / "clean-report.md").read_text().startswith("DONE clean cues 6")
    assert cca.main(["--dir", str(tmp_path)]) == 0
    cap = capsys.readouterr()
    for w in ("Quillmarsh", "Fennick", "Zorble", "Morvane", "salt", "venue"):
        assert w not in cap.out + cap.err
    for n in ("clean-report.md", "report.md", "actions.md", "transcript-clean.md"):
        assert ((tmp_path / n).stat().st_mode & 0o777) == 0o600


def test_k_clean_refuses_a_non_local_url(tmp_path):
    (tmp_path / "transcript.srt").write_text(make_srt(CLEAN_RAW))
    with pytest.raises(SystemExit):
        cca.main(["--dir", str(tmp_path), "--clean", "--url", "http://192.0.2.1:11434"])


# ---------------------------------------------------------------- --ask: one question, each transcript whole (stub Ollama, invented text)

import contextlib  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402

ASK_LINES = [
    "so we should talk about where the Wimbrel engine runs",
    "Dara says put the Wimbrel engine on the Orrery box",
    "and give it a quarter of the Orrery cores for now",
    "the Fennick invoice can wait until the thaw",
]
GOOD_ANSWER = {
    "answer": "yes",
    "summary": "Dara puts the Wimbrel engine on the Orrery box.",
    "quotes": [
        {"speaker": "Dara", "quote": "put the Wimbrel engine on the Orrery box"},
        {"speaker": "Dara", "quote": "the Wimbrel engine must live on the Sextant server"},  # invented
        {"speaker": "Dara", "quote": "on the Orrery box"},                                   # under six words
        {"speaker": "unknown", "quote": "Orrery box\n[00:01:10] and give it a quarter"},       # runs over two cues, with a stamp
    ],
}


@contextlib.contextmanager
def stub_ollama(replies=None, count=900, status=200, models=None):
    """A stub Ollama on 127.0.0.1. replies: the message contents handed out in order (the last repeats). count None: no prompt_eval_count."""
    replies = list(replies or [json.dumps(GOOD_ANSWER)])
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.send({"models": models or [{"name": cca.DEFAULT_MODEL}]})

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if status != 200:
                return self.send({"error": "the prompt is longer than the context length"}, status)
            reply = {"message": {"content": replies[min(len(seen), len(replies)) - 1]}}
            if count is not None:
                reply["prompt_eval_count"] = count
            self.send(reply)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], seen
    finally:
        srv.shutdown()
        srv.server_close()


def make_call(root, name, lines=ASK_LINES):
    call = root / name
    call.mkdir()
    (call / "transcript-clean.md").write_text("".join("[00:%02d:%02d] %s\n" % (i * 35 // 60, i * 35 % 60, t) for i, t in enumerate(lines)))
    return call


def ask_argv(root, url, *calls, extra=()):
    q = root / "question.md"
    q.write_text("Where should the Wimbrel engine run?\n")
    argv = ["--ask", str(q), "--url", url, "--out-dir", str(root / "out"), *extra]
    for c in calls:
        argv += ["--dir", str(c)]
    return argv


def snapshot(folder):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}


def report_of(root):
    return (root / "out" / "report.md").read_text()


def test_ask_sends_each_whole_transcript_once_oldest_first_without_tools(tmp_path):
    late, early = make_call(tmp_path, "2031-02-09-fake", ASK_LINES[::-1]), make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama() as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, late, early)) == 0
    assert len(seen) == 2
    for body, call in zip(seen, (early, late)):
        assert body["options"]["num_ctx"] == 65536 and body["options"]["temperature"] == 0
        assert body["stream"] is False and body["format"] == "json" and body["think"] is False
        assert body["truncate"] is False and body["shift"] is False
        assert "tools" not in body
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        assert "Where should the Wimbrel engine run?" in body["messages"][0]["content"]
        assert (call / "transcript-clean.md").read_text() in body["messages"][1]["content"]
    assert report_of(tmp_path).splitlines()[0] == "DONE calls read 2, skipped 0, blocked 0, failed 0"


def test_ask_keeps_real_quotes_with_their_time_and_drops_invented_and_short(tmp_path):
    call = make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama() as (url, _seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 0
    answer = (tmp_path / "out" / "answer-for-jonathan.md").read_text()
    assert '- [00:00:35] Dara: "put the Wimbrel engine on the Orrery box"' in answer
    assert '- [00:00:35] unknown: "Orrery box and give it a quarter"' in answer
    assert "Sextant" not in answer and '"on the Orrery box"' not in answer
    assert "Quotes dropped by the check: 2" in answer and "**Answer: yes**" in answer and GOOD_ANSWER["summary"] in answer
    assert "2031-01-05-fake: yes, quotes passed 2, quotes dropped 2, prompt tokens 900," in report_of(tmp_path)


def test_ask_writes_only_in_out_dir_mode_600_and_no_call_text_elsewhere(tmp_path, capsys):
    call = make_call(tmp_path, "2031-01-05-fake")
    before = snapshot(call)
    with stub_ollama() as (url, _seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 0
    assert snapshot(call) == before
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["answer-for-jonathan.md", "report.md"]
    for p in (tmp_path / "out").iterdir():
        assert (p.stat().st_mode & 0o777) == 0o600
    cap = capsys.readouterr()
    for word in ("Wimbrel", "Orrery", "Dara", "quarter", "Fennick", "Sextant", "thaw"):
        assert word not in report_of(tmp_path) + cap.out + cap.err


def test_ask_refuses_a_call_that_cannot_fit_before_sending(tmp_path):
    big = make_call(tmp_path, "2031-01-05-fake", ["the Fennick invoice can wait until the thaw"] * 400)
    with stub_ollama() as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, big, extra=("--num-ctx", "2048"))) == 3
    assert seen == []  # not sent, so never trimmed
    assert report_of(tmp_path).splitlines()[0] == "BLOCKED calls read 0, skipped 0, blocked 1, failed 0"
    assert "not sent" in report_of(tmp_path)


@pytest.mark.parametrize("stub", [{"count": 65536}, {"count": 64300}, {"count": None}, {"status": 400}])
def test_ask_marks_a_cut_or_unprovable_prompt_blocked(tmp_path, stub):
    call = make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama(**stub) as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 3
    assert len(seen) == 1
    assert report_of(tmp_path).splitlines()[0] == "BLOCKED calls read 0, skipped 0, blocked 1, failed 0"
    assert "Orrery" not in (tmp_path / "out" / "answer-for-jonathan.md").read_text()


def test_ask_retries_invalid_json_once(tmp_path):
    call = make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama(["not json {", json.dumps(GOOD_ANSWER)]) as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 0
    assert len(seen) == 2
    with stub_ollama(["not json {", json.dumps({"answer": "maybe", "summary": "x", "quotes": []}), json.dumps(GOOD_ANSWER)]) as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 3
    assert len(seen) == 2
    assert report_of(tmp_path).splitlines()[0] == "BLOCKED calls read 0, skipped 0, blocked 0, failed 1"


def test_ask_skips_and_counts_a_call_without_a_clean_file(tmp_path):
    good = make_call(tmp_path, "2031-01-05-fake")
    bare = tmp_path / "2031-01-12-fake"
    bare.mkdir()
    (bare / "transcript.srt").write_text(make_srt(ASK_LINES))
    before = snapshot(bare)
    with stub_ollama() as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, good, bare)) == 0
    assert len(seen) == 1 and snapshot(bare) == before
    assert report_of(tmp_path).splitlines()[0] == "DONE calls read 1, skipped 1, blocked 0, failed 0"
    assert "This call is not covered" in (tmp_path / "out" / "answer-for-jonathan.md").read_text()


def test_ask_dry_run_counts_only_and_writes_nothing(tmp_path, capsys):
    call = make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama() as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, call, extra=("--dry-run",))) == 0
    out = capsys.readouterr().out
    size = (call / "transcript-clean.md").stat().st_size
    assert seen == [] and not (tmp_path / "out").exists()
    assert "2031-01-05-fake: %d bytes, about " % size in out and "fits num_ctx 65536" in out
    assert "Wimbrel" not in out


def test_ask_with_no_server_replaces_an_old_done(tmp_path):
    call = make_call(tmp_path, "2031-01-05-fake")
    with stub_ollama() as (url, _seen):
        assert cca.main(ask_argv(tmp_path, url, call)) == 0
    assert cca.main(ask_argv(tmp_path, url, call)) == 3  # the stub is shut down now
    assert report_of(tmp_path).startswith("BLOCKED no Ollama answers")


def test_ask_refuses_a_non_local_url_and_an_out_dir_in_a_call_folder(tmp_path):
    call, other = make_call(tmp_path, "2031-01-05-fake"), make_call(tmp_path, "2031-01-12-fake")
    with pytest.raises(SystemExit, match="refusing --url"):
        cca.main(ask_argv(tmp_path, "http://192.0.2.1:11434", call))
    assert not (tmp_path / "out").exists()
    q = str(tmp_path / "question.md")
    for out in (call, call / "answers", other):
        with pytest.raises(SystemExit, match="refusing --out-dir"):
            cca.main(["--ask", q, "--dir", str(call), "--out-dir", str(out)])
    assert sorted(p.name for p in call.iterdir()) == ["transcript-clean.md"]
    with pytest.raises(SystemExit):
        cca.main(["--dir", str(call), "--dir", str(other), "--dry-run"])  # only --ask takes several


@pytest.mark.parametrize("entry", [
    {"name": "made-up:cloud"},
    {"name": "made-up:20b-cloud"},
    {"name": "made-up:latest", "remote_host": "https://ollama.invalid:443"},
    {"name": "made-up:latest", "remote_model": "made-up:20b"},
])
def test_ask_never_sends_a_call_to_a_cloud_model(tmp_path, entry):
    call = make_call(tmp_path, "2031-01-05-fake")
    name = entry["name"].removesuffix(":latest")
    with stub_ollama(models=[entry]) as (url, seen):
        assert cca.main(ask_argv(tmp_path, url, call) + ["--model", name]) == 3
    assert seen == []
    assert report_of(tmp_path).startswith("BLOCKED model %s runs on Ollama's cloud" % name)
