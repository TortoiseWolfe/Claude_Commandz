#!/usr/bin/env python3
"""md_sheet_page.py: render a Markdown sheet as a two-layer docs page, the one way.

Usage:
  md_sheet_page.py SHEET.md [--out-dir DIR] [--name SLUG] [--base-url URL]
      Reads the sheet, writes DIR/SLUG.html (DIR defaults to ~/.claude/state/pages, SLUG to the sheet's file name) and prints one line:
      PAGE <path written> | URL <base url>/<slug>.html     (the base url defaults to http://localhost:8430/, where the hub-pages container serves DIR)
      Exit 0 written, 2 bad arguments or no such sheet (nothing is written then). Stdlib only, no network, the same page for the same sheet.

The page follows the AI_Workflow docs look: one narrow reading column, dark theme, two layers.
  "# Title"      the page title and heading; the lines under it, before the first "##", are the lede.
  "## Section"   a top-level section, folded closed, numbered 01, 02 and so on. One section is open at a time: opening one closes the others.
  "### Note"     a note inside its section, folded closed on its own.
  Inside a section or note: paragraphs, "-" and "1." lists, fenced code, "> " quotes, pipe tables, **bold**, *italic*, `code` and [links](https://...).
A sheet with no "##" is one flat page. Raw HTML in the sheet is shown as text and never run; only http, https and mailto links become links.

Use when: the hub or a lane has a sheet of Markdown (a call sheet, a runbook, a plan, a checklist) that Jonathan should read on his screen. Run this instead of
building an HTML page by hand, then hand him the URL line (show_page.py can open it if the page is not already served).

Why (issue 210): the hub built the same folded dark page from scratch for every sheet; one command makes it the same each time.
Tests: tests/test_md_sheet_page.py (invented sheets only).
"""
import argparse
import html
import os
import re
import sys
import tempfile
from pathlib import Path

DEFAULT_BASE = "http://localhost:8430/"

CSS = """
:root{color-scheme:dark;--paper:#15191b;--ink:#e3e6e4;--muted:#97a1a6;--rule:#2c3337;--fact-bg:#1c2225;--field:#1a1f22;--accent:#e0735c;
  --display:"Barlow Condensed","Arial Narrow",sans-serif;--body:"Literata",Georgia,serif;--mono:"JetBrains Mono",ui-monospace,Menlo,monospace}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--body);font-size:17px;line-height:1.6;padding-inline:16px;padding-block:40px 64px}
.wrap{max-width:44rem;margin:0 auto;display:grid;gap:22px}
header{display:grid;gap:10px;border-bottom:2px solid var(--ink);padding-bottom:18px}
h1{font-family:var(--display);font-weight:700;font-size:clamp(2.2rem,6vw,3.4rem);line-height:1;margin:0;text-wrap:balance;letter-spacing:.01em}
.lede p{margin:0 0 .6em}
a{color:var(--accent)}
details.t{border-top:1px solid var(--rule);padding-top:10px}
details.t>summary{display:flex;gap:12px;align-items:baseline;cursor:pointer;list-style:none;font-family:var(--display);font-weight:600;font-size:1.5rem}
details.t>summary::-webkit-details-marker{display:none}
.tno{font-family:var(--mono);font-size:12px;color:var(--muted)}
.chev{margin-left:auto;color:var(--muted);transition:transform .15s}
details[open]>summary .chev{transform:rotate(90deg)}
details.n{margin:10px 0 0 18px;border-left:2px solid var(--rule);padding-left:12px}
details.n>summary{cursor:pointer;font-weight:600}
.body{display:grid;gap:10px;padding-top:10px}
.body p,.body ul,.body ol,.body pre,.body blockquote,.body table{margin:0}
ul,ol{padding-left:1.3rem;display:grid;gap:4px}
code{font-family:var(--mono);font-size:.9em;background:var(--fact-bg);padding:0 .25em;border-radius:3px}
pre{background:var(--field);border:1px solid var(--rule);border-radius:3px;padding:10px;overflow-x:auto}
pre code{background:none;padding:0}
blockquote{border-left:2px solid var(--accent);padding-left:12px;color:var(--muted)}
table{border-collapse:collapse;font-size:15px}
th,td{border:1px solid var(--rule);padding:4px 10px;text-align:left}
summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
"""

# One top-level section open at a time: opening one closes the others.
SCRIPT = """
document.querySelectorAll('details.t').forEach(function (d) {
  d.addEventListener('toggle', function () {
    if (!d.open) return;
    document.querySelectorAll('details.t').forEach(function (o) { if (o !== d) o.open = false; });
  });
});
"""

_SAFE_LINK = re.compile(r"^(https?://|mailto:)", re.I)


def inline(text):
    """Escape first, then turn the small set of inline marks into tags, so nothing in the sheet can add markup of its own."""
    parts = re.split(r"(`[^`\n]+`)", text)
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append("<code>%s</code>" % html.escape(part[1:-1], quote=False))
            continue
        s = html.escape(part, quote=False)

        def link(m):
            label, url = m.group(1), html.unescape(m.group(2).strip())
            if not _SAFE_LINK.match(url):
                return label
            return '<a href="%s" rel="noopener">%s</a>' % (html.escape(url, quote=True), label)

        s = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", link, s)
        s = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", s)
        out.append(s)
    return "".join(out)


def _cells(row):
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def blocks(lines):
    """Markdown lines -> HTML for paragraphs, lists, fenced code, quotes and pipe tables."""
    out, i, n = [], 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.strip().startswith("```"):
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>%s</code></pre>" % html.escape("\n".join(code), quote=False))
        elif re.match(r"\s*[-*+]\s+", line):
            items = []
            while i < n and re.match(r"\s*[-*+]\s+", lines[i]):
                items.append("<li>%s</li>" % inline(re.sub(r"^\s*[-*+]\s+", "", lines[i])))
                i += 1
            out.append("<ul>%s</ul>" % "".join(items))
        elif re.match(r"\s*\d+[.)]\s+", line):
            items = []
            while i < n and re.match(r"\s*\d+[.)]\s+", lines[i]):
                items.append("<li>%s</li>" % inline(re.sub(r"^\s*\d+[.)]\s+", "", lines[i])))
                i += 1
            out.append("<ol>%s</ol>" % "".join(items))
        elif line.lstrip().startswith(">"):
            quote = []
            while i < n and lines[i].lstrip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append("<blockquote>%s</blockquote>" % inline(" ".join(quote)))
        elif "|" in line and i + 1 < n and re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", lines[i + 1]):
            head = _cells(line)
            i += 2
            rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            html_rows = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r) for r in rows)
            out.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % ("".join("<th>%s</th>" % inline(c) for c in head), html_rows))
        elif re.match(r"^\s*(-{3,}|\*{3,})\s*$", line):
            i += 1
        else:
            para = []
            while i < n and lines[i].strip() and not re.match(r"\s*([-*+]\s|\d+[.)]\s|>|```)", lines[i]):
                para.append(lines[i].strip())
                i += 1
            if not para:   # a line the rules above did not take: show it rather than loop
                para = [lines[i].strip()]
                i += 1
            out.append("<p>%s</p>" % inline(" ".join(para)))
    return "\n".join(out)


def _split(lines, marker):
    """-> (lines before the first heading of this level, [(heading text, its lines)]). Fenced code is never read for headings."""
    head, sections, cur, fenced = [], [], None, False
    for line in lines:
        if line.strip().startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"^" + marker + r"\s+(.+?)\s*#*\s*$", line)
        if m:
            cur = (m.group(1), [])
            sections.append(cur)
        elif cur is None:
            head.append(line)
        else:
            cur[1].append(line)
    return head, sections


def render(text, name):
    lines = text.replace("\r\n", "\n").split("\n")
    title, top = None, []
    for k, line in enumerate(lines):
        if re.match(r"^#\s+\S", line) and not line.startswith("##"):
            title = re.sub(r"^#\s+", "", line).strip()
            top = lines[:k] + lines[k + 1:]
            break
    else:
        top = lines
    title = title or name
    lede_lines, sections = _split(top, "##")
    body = []
    for no, (heading, sec_lines) in enumerate(sections, 1):
        intro, notes = _split(sec_lines, "###")
        inner = ['<div class="body">', blocks(intro)]
        for note, note_lines in notes:
            inner.append('<details class="n"><summary>%s</summary><div class="body">%s</div></details>' % (inline(note), blocks(note_lines)))
        inner.append("</div>")
        body.append('<details class="t"><summary><span class="tno">%02d</span><span class="tname">%s</span><span class="chev">›</span></summary>\n%s\n</details>'
                    % (no, inline(heading), "\n".join(inner)))
    lede = blocks(lede_lines)
    return ('<!doctype html>\n<html lang="en" data-theme="dark">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>%s</title>\n<style>%s</style>\n</head>\n<body>\n'
            '<div class="wrap">\n<header><h1>%s</h1>\n<div class="lede">%s</div></header>\n%s\n</div>\n<script>%s</script>\n</body>\n</html>\n'
            % (html.escape(title, quote=False), CSS, html.escape(title, quote=False), lede, "\n".join(body), SCRIPT))


def slug(name):
    """A file name that cannot leave the folder: the last path part, letters, digits, dot, dash and underscore only."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(name.replace("\\", "/"))).strip(".-")
    return s or "page"


def main(argv):
    ap = argparse.ArgumentParser(description="Render a Markdown sheet as a two-layer docs page.")
    ap.add_argument("sheet")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    src = Path(a.sheet)
    if not src.is_file():
        sys.stderr.write("md_sheet_page: no such sheet: %s\n" % a.sheet)
        return 2
    name = slug(a.name) if a.name else slug(src.stem)
    out_dir = Path(a.out_dir) if a.out_dir else Path.home() / ".claude/state/pages"
    page = render(src.read_text(errors="replace"), name)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / (name + ".html")
    fd, tmp = tempfile.mkstemp(dir=str(out_dir), prefix=".md-sheet-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(page)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print("PAGE %s | URL %s/%s.html" % (dest, a.base_url.rstrip("/"), name))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
