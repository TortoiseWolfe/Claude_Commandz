"""/extension-status config file (issue 1): which extension repos the command reports on.
extension_status_config.py prints a JSON array of {repo, catalog_entry}: every extension in the config file for a zero-argument run,
the one given repo for an explicit override (config not read), and the built-in default when the config file is missing.
Every repo name here is invented, and the real ~/.claude/config is never read: each test passes its own config path."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "extension_status_config.py"
sys.path.insert(0, str(HERE.parent))
import extension_status_config as cfg  # noqa: E402

DEFAULT = {"repo": "TortoiseWolfe/spec-kit-extension-wireframe", "catalog_entry": "wireframe"}

TWO = """extensions:
  - repo: acme/ext-one
    catalog_entry: one
  - repo: acme/ext-two
    catalog_entry: two
"""


def run(args=(), text=None, env_config=None):
    """Run the script. text is written to a temp config passed with --config; None means no config file at that path."""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "extensions.yml"
        if text is not None:
            path.write_text(text, encoding="utf-8")
        env = dict(os.environ)
        env.pop("EXTENSION_STATUS_CONFIG", None)
        if env_config:
            env["EXTENSION_STATUS_CONFIG"] = str(path)
            argv = [sys.executable, str(SCRIPT), *args]
        else:
            argv = [sys.executable, str(SCRIPT), *args, "--config", str(path)]
        return subprocess.run(argv, capture_output=True, text=True, env=env)


def out(p):
    return json.loads(p.stdout)


class ZeroArgs(unittest.TestCase):
    def test_every_configured_extension_in_file_order(self):
        p = run(text=TWO)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out(p), [{"repo": "acme/ext-one", "catalog_entry": "one"}, {"repo": "acme/ext-two", "catalog_entry": "two"}])

    def test_one_extension_is_a_list_of_one(self):
        p = run(text="extensions:\n  - repo: acme/solo\n    catalog_entry: solo\n")
        self.assertEqual(out(p), [{"repo": "acme/solo", "catalog_entry": "solo"}])

    def test_catalog_entry_is_optional(self):
        p = run(text="extensions:\n  - repo: acme/no-entry\n")
        self.assertEqual(out(p), [{"repo": "acme/no-entry", "catalog_entry": None}])

    def test_comments_blank_lines_and_quotes(self):
        p = run(text="# my extensions\n\nextensions:\n  - repo: \"acme/quoted\"   # first\n    catalog_entry: 'q'\n\n  - repo: acme/plain\n")
        self.assertEqual(out(p), [{"repo": "acme/quoted", "catalog_entry": "q"}, {"repo": "acme/plain", "catalog_entry": None}])

    def test_repo_on_the_dash_line_and_key_order_does_not_matter(self):
        p = run(text="extensions:\n  - catalog_entry: z\n    repo: acme/z\n")
        self.assertEqual(out(p), [{"repo": "acme/z", "catalog_entry": "z"}])

    def test_the_environment_variable_names_the_config(self):
        p = run(text=TWO, env_config=True)
        self.assertEqual([e["repo"] for e in out(p)], ["acme/ext-one", "acme/ext-two"])


class Override(unittest.TestCase):
    def test_an_explicit_repo_bypasses_the_config(self):
        p = run(["acme/other"], text=TWO)
        self.assertEqual(out(p), [{"repo": "acme/other", "catalog_entry": None}])

    def test_an_explicit_repo_ignores_even_a_broken_config(self):
        p = run(["acme/other"], text="not a config at all: [")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out(p), [{"repo": "acme/other", "catalog_entry": None}])

    def test_the_default_repo_given_explicitly_keeps_its_catalog_check(self):
        p = run([DEFAULT["repo"]], text=TWO)
        self.assertEqual(out(p), [DEFAULT])

    def test_a_malformed_repo_argument_is_refused(self):
        p = run(["not-a-repo"], text=TWO)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertIn("owner/name", p.stderr)


class MissingConfig(unittest.TestCase):
    def test_no_config_file_falls_back_to_the_built_in_default(self):
        p = run(text=None)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out(p), [DEFAULT])

    def test_an_empty_file_is_an_error_not_a_fallback(self):
        p = run(text="")
        self.assertEqual(p.returncode, 2)
        self.assertIn("extensions", p.stderr)


class BadConfig(unittest.TestCase):
    def assert_refused(self, text, word):
        p = run(text=text)
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertEqual(p.stdout, "")
        self.assertIn(word, p.stderr)

    def test_empty_list(self):
        self.assert_refused("extensions:\n", "empty")

    def test_entry_without_a_repo(self):
        self.assert_refused("extensions:\n  - catalog_entry: lonely\n", "owner/name")

    def test_repo_that_is_not_owner_name(self):
        self.assert_refused("extensions:\n  - repo: justaname\n", "owner/name")

    def test_a_per_extension_option_is_refused_not_ignored(self):
        self.assert_refused("extensions:\n  - repo: acme/a\n    threshold: 5\n", "threshold")

    def test_text_before_the_extensions_header(self):
        self.assert_refused("- repo: acme/a\n", "extensions:")

    def test_catalog_entry_must_look_like_a_key(self):
        self.assert_refused("extensions:\n  - repo: acme/a\n    catalog_entry: has space\n", "catalog")


class Parse(unittest.TestCase):
    def test_a_hash_inside_quotes_is_not_a_comment(self):
        self.assertEqual(cfg.strip_comment("a: 'b # c' # d"), "a: 'b # c' ")

    def test_a_hash_with_no_space_before_it_is_kept(self):
        self.assertEqual(cfg.strip_comment("a: b#c"), "a: b#c")


if __name__ == "__main__":
    unittest.main()
