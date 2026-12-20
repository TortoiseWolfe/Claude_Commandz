"""Tests for add_links.py: link a small generated PDF, read it back, and fail when an address in the text has no link.

The PDF is built inside the test from plain bytes (no client file, no extra library beyond pypdf, which add_links.py itself needs).
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "add_links.py"
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import add_links  # noqa: E402
import tmpdirs  # noqa: E402

URL_A = "https://example.org/first"
URL_B = "https://example.org/second"
# 612 x 792 points. Text lines sit at y = 700 and y = 600 (pdf points, origin bottom left).
W, H = 612, 792


def make_pdf(path, lines):
    """Write a one-page PDF whose page text is the given lines, one per 100 points going down from y = 700."""
    ops = ["BT", "/F1 14 Tf"]
    y = 700
    for line in lines:
        ops.append(f"1 0 0 1 72 {y} Tm ({line}) Tj")
        y -= 100
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(out)


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, timeout=60)


def box_for_line(index):
    """A box in the 612 x 792 picture around line `index` (0 is the top one), top-left origin like a screenshot."""
    y_pdf = 700 - 100 * index
    top = H - (y_pdf + 16)
    return [72, top, 330, top + 20]


@pytest.fixture
def tmp_path():
    """A folder removed at exit, made by the suite's own helper: pytest's tmp_path leaves a pytest-of-user folder, which the leak check fails."""
    return Path(tmpdirs.fresh_dir())


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "deck.pdf"
    make_pdf(path, [f"Book here {URL_A} today", f"Terms {URL_B}."])
    return path


def test_generated_pdf_has_the_addresses_in_its_text_and_no_links(pdf):
    count, _links, text_urls, missing = add_links.read_back(str(pdf))
    assert count == 0
    assert text_urls == [URL_A, URL_B]  # the full stop after the second address is not part of it
    assert missing == [URL_A, URL_B]


def test_check_fails_on_a_pdf_whose_addresses_have_no_link(pdf):
    result = run("check", pdf)
    assert result.returncode == 1
    assert "link annotations: 0" in result.stdout
    assert "URLs in page text: 2" in result.stdout
    assert f"NO LINK  {URL_A}" in result.stdout


def test_add_links_every_address_then_the_read_back_passes(pdf, tmp_path):
    cfg = tmp_path / "links.json"
    cfg.write_text(json.dumps({"W": W, "H": H, "links": [[0, box_for_line(0), URL_A], [0, box_for_line(1), URL_B]]}))
    out = tmp_path / "deck.linked.pdf"
    result = run("add", pdf, out, cfg)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "link annotations: 2" in result.stdout
    assert "URLs in page text: 2" in result.stdout
    assert "OK: all 2 addresses" in result.stdout
    count, links, _text, missing = add_links.read_back(str(out))
    assert count == 2 and links == [URL_A, URL_B] and missing == []
    assert run("check", out).returncode == 0


def test_add_links_leaves_an_address_unlinked_and_the_run_exits_nonzero(pdf, tmp_path):
    cfg = tmp_path / "links.json"
    cfg.write_text(json.dumps({"W": W, "H": H, "links": [[0, box_for_line(0), URL_A]]}))
    out = tmp_path / "half.pdf"
    result = run("add", pdf, out, cfg)
    assert result.returncode == 1
    assert "link annotations: 1" in result.stdout
    assert "URLs in page text: 2" in result.stdout
    assert f"NO LINK  {URL_B}" in result.stdout
    assert f"NO LINK  {URL_A}" not in result.stdout


def test_link_box_lands_on_the_line_it_was_given(pdf, tmp_path):
    cfg = tmp_path / "links.json"
    cfg.write_text(json.dumps({"W": W, "H": H, "links": [[0, box_for_line(0), URL_A]]}))
    out = tmp_path / "one.pdf"
    run("add", pdf, out, cfg)
    reader = add_links.PdfReader(str(out))
    rect = [float(v) for v in reader.pages[0]["/Annots"][0].get_object()["/Rect"]]
    assert rect[0] < 72 < rect[2]
    assert rect[1] < 700 < rect[3]  # the first line is drawn at y = 700


def test_a_pdf_with_no_address_in_its_text_proves_nothing_and_fails(tmp_path):
    path = tmp_path / "plain.pdf"
    make_pdf(path, ["Nothing to click here"])
    result = run("check", path)
    assert result.returncode == 1
    assert "nothing was proved" in result.stdout


def test_a_missing_file_or_bad_usage_exits_two(tmp_path):
    assert run("check", tmp_path / "absent.pdf").returncode == 2
    assert run().returncode == 2
