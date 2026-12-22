"""Tests for md_sheet_page.py (issue 210): one command renders a Markdown sheet as a two-layer docs page (top-level sections folded closed, notes folded
inside them, one section open at a time, dark theme) into a pages folder and prints the address it is served at. Invented sheets only."""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import md_sheet_page as msp  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

SHEET = """# Call sheet for the demo

A short line under the title. It has **bold**, *italic*, `code` and a [link](https://example.org/a?b=1&c=2).

## Opening

- first point
- second point

### The ask

Say it plainly.

```
ls -la
```

### The fallback

1. one
2. two

## Closing

> a quote

| a | b |
|---|---|
| 1 | 2 |
"""


def run(args, **kw):
    return subprocess.run([sys.executable, "-I", str(SCRIPTS / "md_sheet_page.py")] + args, capture_output=True, text=True, timeout=60, **kw)


class Render(unittest.TestCase):
    def setUp(self):
        self.page = msp.render(SHEET, "call-sheet")

    def test_two_layers_all_folded_closed(self):
        tops = re.findall(r'<details class="t"([^>]*)>', self.page)
        self.assertEqual(len(tops), 2)
        self.assertTrue(all("open" not in t for t in tops))
        notes = re.findall(r'<details class="n"([^>]*)>', self.page)
        self.assertEqual(len(notes), 2)
        self.assertTrue(all("open" not in t for t in notes))
        self.assertIn('<span class="tno">01</span><span class="tname">Opening</span>', self.page)
        self.assertIn('<span class="tno">02</span><span class="tname">Closing</span>', self.page)
        self.assertIn("<summary>The ask</summary>", self.page)
        # the notes sit inside their section, not after it
        self.assertLess(self.page.index("The fallback"), self.page.index('<span class="tno">02'))

    def test_one_section_open_at_a_time(self):
        self.assertIn("<script>", self.page)
        self.assertRegex(self.page, r"details\.t")
        self.assertIn("toggle", self.page)

    def test_dark_theme_and_no_outside_assets(self):
        self.assertIn("color-scheme:dark", self.page)
        self.assertNotRegex(self.page, r'(src|href)="https?://(?!example\.org)')
        self.assertNotIn("@import", self.page)

    def test_title_and_lede(self):
        self.assertIn("<title>Call sheet for the demo</title>", self.page)
        self.assertIn("<h1>Call sheet for the demo</h1>", self.page)
        self.assertIn("A short line under the title.", self.page.split("<details")[0])

    def test_inline_and_blocks(self):
        self.assertIn("<strong>bold</strong>", self.page)
        self.assertIn("<em>italic</em>", self.page)
        self.assertIn("<code>code</code>", self.page)
        self.assertIn('<a href="https://example.org/a?b=1&amp;c=2"', self.page)
        self.assertIn("<ul>", self.page)
        self.assertIn("<li>first point</li>", self.page)
        self.assertIn("<ol>", self.page)
        self.assertIn("<pre><code>ls -la</code></pre>", self.page)
        self.assertIn("<blockquote>", self.page)
        self.assertIn("<table>", self.page)
        self.assertIn("<td>2</td>", self.page)

    def test_raw_html_and_script_links_never_pass_through(self):
        page = msp.render("# T\n\n## S\n\n<script>alert(1)</script> and [x](javascript:alert(1)) and <img src=x onerror=y>\n", "t")
        self.assertNotIn("<script>alert(1)", page)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("<img", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_a_sheet_with_no_sections_is_one_flat_page(self):
        page = msp.render("# Just a note\n\nOne paragraph.\n", "note")
        self.assertNotIn('<details class="t"', page)
        self.assertIn("One paragraph.", page)

    def test_no_title_uses_the_name(self):
        self.assertIn("<title>my-sheet</title>", msp.render("## A\n\ntext\n", "my-sheet"))

    def test_the_header_has_a_use_when_line(self):
        self.assertRegex(msp.__doc__, r"(?m)^Use when:")


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(fresh_dir(self, prefix="mdsheet-"))
        self.src = self.tmp / "demo-sheet.md"
        self.src.write_text(SHEET)
        self.out = self.tmp / "pages"

    def test_writes_the_page_and_prints_the_address(self):
        r = run([str(self.src), "--out-dir", str(self.out)])
        self.assertEqual(r.returncode, 0, r.stderr)
        page = self.out / "demo-sheet.html"
        self.assertTrue(page.is_file())
        self.assertIn('<details class="t">', page.read_text())
        self.assertIn("URL http://localhost:8430/demo-sheet.html", r.stdout)
        self.assertIn("PAGE " + str(page), r.stdout)

    def test_base_url_and_name_options(self):
        r = run([str(self.src), "--out-dir", str(self.out), "--name", "other", "--base-url", "http://localhost:9999/"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.out / "other.html").is_file())
        self.assertIn("URL http://localhost:9999/other.html", r.stdout)

    def test_a_name_with_a_path_in_it_stays_inside_the_folder(self):
        r = run([str(self.src), "--out-dir", str(self.out), "--name", "../escape"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.tmp / "escape.html").exists())
        self.assertEqual([p.name for p in self.out.iterdir()], ["escape.html"])

    def test_missing_sheet_and_no_arguments_exit_2(self):
        self.assertEqual(run([str(self.tmp / "nope.md"), "--out-dir", str(self.out)]).returncode, 2)
        self.assertEqual(run([]).returncode, 2)
        self.assertFalse(self.out.exists())

    def test_default_folder_is_the_pages_folder_under_home(self):
        env = dict(os.environ, HOME=str(self.tmp / "home"))
        r = run([str(self.src)], env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "home/.claude/state/pages/demo-sheet.html").is_file())

    def test_rendering_twice_gives_the_same_page(self):
        run([str(self.src), "--out-dir", str(self.out)])
        first = (self.out / "demo-sheet.html").read_bytes()
        run([str(self.src), "--out-dir", str(self.out)])
        self.assertEqual(first, (self.out / "demo-sheet.html").read_bytes())


if __name__ == "__main__":
    unittest.main()
