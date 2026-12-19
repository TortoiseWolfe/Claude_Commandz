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

    def test_a_null_catalog_entry_means_none_not_the_key_null(self):
        for word in ("null", "Null", "~", "NULL", ""):
            with self.subTest(word=word):
                p = run(text="extensions:\n  - repo: acme/n\n    catalog_entry: %s\n" % word)
                self.assertEqual(out(p), [{"repo": "acme/n", "catalog_entry": None}])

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
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout, "")
        self.assertIn("owner/name", p.stderr)


class MissingConfig(unittest.TestCase):
    def test_no_config_file_falls_back_to_the_built_in_default(self):
        p = run(text=None)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out(p), [DEFAULT])

    def test_an_empty_file_is_an_error_not_a_fallback(self):
        p = run(text="")
        self.assertEqual(p.returncode, 3)
        self.assertIn("extensions", p.stderr)


class BadConfig(unittest.TestCase):
    def assert_refused(self, text, word):
        p = run(text=text)
        self.assertEqual(p.returncode, 3, p.stdout)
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

    def test_a_repeated_key_in_one_extension_is_refused_not_overwritten(self):
        self.assert_refused("extensions:\n  - repo: acme/a\n    repo: acme/b\n", "repeated")
        self.assert_refused("extensions:\n  - repo: acme/a\n    catalog_entry: x\n    catalog_entry: y\n", "repeated")

    def test_a_list_item_must_come_under_a_key_that_starts_one(self):
        # an indented "repo:" with no "- " before it: no list item has started
        self.assert_refused("extensions:\n  repo: acme/a\n", "list item")

    def test_a_line_that_is_not_a_key_value_pair_is_refused(self):
        self.assert_refused("extensions:\n  - acme/a\n", "cannot read")

    def test_a_config_saved_with_a_byte_order_mark_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "extensions.yml"
            path.write_bytes(b"\xef\xbb\xbfextensions:\n  - repo: acme/a\n")
            p = subprocess.run([sys.executable, str(SCRIPT), "--config", str(path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), [{"repo": "acme/a", "catalog_entry": None}])

    def test_a_config_that_is_not_utf8_is_a_config_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "extensions.yml"
            path.write_bytes(b"extensions:\n  - repo: acme/\xff\xfe\n")
            p = subprocess.run([sys.executable, str(SCRIPT), "--config", str(path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertIn("UTF-8", p.stderr)


class ExitCodes(unittest.TestCase):
    """A missing helper makes Python itself exit 2 (a cloud run has no ~/.claude/scripts), so a config problem must not use 2."""

    def test_python_exits_2_for_a_missing_script_and_the_helper_never_does(self):
        with tempfile.TemporaryDirectory() as d:
            gone = subprocess.run([sys.executable, str(Path(d) / "extension_status_config.py")], capture_output=True, text=True)
        self.assertEqual(gone.returncode, 2)
        for text in ("", "extensions:\n", "extensions:\n  - repo: nope\n"):
            self.assertEqual(run(text=text).returncode, cfg.EXIT_CONFIG)
        self.assertEqual(cfg.EXIT_CONFIG, 3)

    def test_a_bad_option_exits_4_not_argparses_2_and_not_3(self):
        # argparse's own exit is 2, which the command reads as "the helper is not there" and answers with the default repo: so a bad call exits 4
        for args in (["--nope"], ["--config"], ["a/b", "c/d"]):
            with self.subTest(args=args):
                p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)
                self.assertEqual(p.returncode, cfg.EXIT_USAGE)
                self.assertEqual(p.stdout, "")
                self.assertIn("extension_status_config:", p.stderr)
        self.assertEqual(cfg.EXIT_USAGE, 4)


class MistypedPath(unittest.TestCase):
    def test_a_missing_config_named_with_the_option_says_so_and_uses_the_default(self):
        p = run(text=None)  # --config names a path that does not exist
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(out(p), [DEFAULT])
        self.assertIn("not found", p.stderr)
        self.assertIn("built-in default", p.stderr)

    def test_a_missing_config_named_by_the_environment_says_so_and_uses_the_default(self):
        p = run(text=None, env_config=True)
        self.assertEqual(out(p), [DEFAULT])
        self.assertIn("EXTENSION_STATUS_CONFIG", p.stderr)

    def test_no_config_in_the_default_place_is_silent(self):
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if k != "EXTENSION_STATUS_CONFIG"}
            env["HOME"] = home
            p = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env)
        self.assertEqual(out(p), [DEFAULT])
        self.assertEqual(p.stderr, "")


class Parse(unittest.TestCase):
    def test_a_hash_inside_quotes_is_not_a_comment(self):
        self.assertEqual(cfg.strip_comment("a: 'b # c' # d"), "a: 'b # c' ")

    def test_a_hash_with_no_space_before_it_is_kept(self):
        self.assertEqual(cfg.strip_comment("a: b#c"), "a: b#c")


if __name__ == "__main__":
    unittest.main()
