#!/usr/bin/env python3
"""add_links.py: put clickable links on a PDF and read them back, so a PDF handed to Jonathan has no dead web address.

Use when: a PDF (a pitch deck, a one-pager, a report) shows web addresses as plain text and must have each one clickable
before it is handed over. Jonathan, 18 Dec 2026: every link he is handed must be clickable and bold, and checked before hand-over.
This was written for a deck whose addresses were drawn as plain text; the read-back is what makes it safe to hand over.

  add_links.py add IN.pdf OUT.pdf LINKS.json    write OUT.pdf with a link on each box in LINKS.json, then read OUT.pdf back
  add_links.py check FILE.pdf                   only the read-back (works on any PDF, including one nobody here made)

LINKS.json holds the page picture size and one entry per link; the boxes are in picture pixels, origin at the top left, the way an
image viewer or a screenshot measures them:

  {"W": 1920, "H": 1080, "links": [[0, [100, 200, 480, 240], "https://example.org/page"]]}

Each entry is [page number counting from 0, [left, top, right, bottom], web address]. Six pixels of padding go round each box.

The read-back counts the link annotations on every page and the web addresses found in the page text, prints both, and lists every
address in the text that has no link. Exit 0 when each address in the text has a link; exit 1 when one has none (or the file has no
text to check, because then nothing was proved); exit 2 for a usage error or a file that cannot be read. A link whose address
is not in the page text is allowed (a button or an image can carry one). Text is read with pypdf, so a PDF whose text is a picture
shows zero addresses: the check says so and exits 1.

Tests: python3 -m pytest tests/test_add_links.py -q -p no:cacheprovider
Needs: pypdf (run it in a container, never install it on the host).
"""
import argparse
import json
import re
import sys

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link

PAD = 6
URL = re.compile(r"https?://[^\s<>\"'\\]+")
TRAILING = ".,;:!?)]}"


def urls_in_text(text):
    """Web addresses in text, with the sentence punctuation that follows one cut off, in order, no repeats."""
    found = []
    for raw in URL.findall(text or ""):
        url = raw.rstrip(TRAILING)
        if url and url not in found:
            found.append(url)
    return found


def read_back(path):
    """(link annotation count, addresses of those links, addresses found in the text, addresses in the text with no link)."""
    reader = PdfReader(path)
    link_urls = []
    text_urls = []
    for page in reader.pages:
        for annot in page.get("/Annots") or []:
            obj = annot.get_object()
            action = obj.get("/A")
            if obj.get("/Subtype") == "/Link" and action is not None:
                uri = action.get_object().get("/URI")
                if uri:
                    link_urls.append(str(uri))
        for url in urls_in_text(page.extract_text()):
            if url not in text_urls:
                text_urls.append(url)
    linked = {u.rstrip("/") for u in link_urls}
    missing = [u for u in text_urls if u.rstrip("/") not in linked]
    return len(link_urls), link_urls, text_urls, missing


def report(path):
    """Print the read-back of one PDF; return the exit code."""
    count, link_urls, text_urls, missing = read_back(path)
    print(f"link annotations: {count}")
    print(f"URLs in page text: {len(text_urls)}")
    for url in link_urls:
        print(f"  link  {url}")
    for url in missing:
        print(f"  NO LINK  {url}")
    if not text_urls:
        print("no web address found in the page text: nothing was proved (is the text a picture?)")
        return 1
    if missing:
        print(f"FAIL: {len(missing)} of {len(text_urls)} addresses in the text have no link")
        return 1
    print(f"OK: all {len(text_urls)} addresses in the text have a link")
    return 0


def add_links(src, dst, config):
    width, height = float(config["W"]), float(config["H"])
    reader = PdfReader(src)
    writer = PdfWriter()
    writer.append(reader)
    for page_number, (x0, y0, x1, y1), url in config["links"]:
        box = writer.pages[page_number].mediabox
        page_w, page_h = float(box.width), float(box.height)
        sx, sy = page_w / width, page_h / height
        rect = (x0 * sx - PAD * sx, page_h - (y1 + PAD) * sy, x1 * sx + PAD * sx, page_h - (y0 - PAD) * sy)
        writer.add_annotation(page_number=page_number, annotation=Link(rect=rect, url=url))
    with open(dst, "wb") as handle:
        writer.write(handle)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Put clickable links on a PDF and read them back.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="write OUT.pdf with the links in LINKS.json, then read it back")
    add.add_argument("src")
    add.add_argument("dst")
    add.add_argument("links_json")
    check = sub.add_parser("check", help="read a PDF back: links versus addresses in the text")
    check.add_argument("pdf")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if args.cmd == "add":
            with open(args.links_json, encoding="utf-8") as handle:
                config = json.load(handle)
            add_links(args.src, args.dst, config)
            return report(args.dst)
        return report(args.pdf)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        print(f"add_links.py: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
