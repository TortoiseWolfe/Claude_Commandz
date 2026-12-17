#!/usr/bin/env python3
"""Which extensions /extension-status checks (Claude_Commandz issue 1).

    python3 extension_status_config.py [OWNER/NAME] [--config FILE]

Use when: /extension-status resolves which extension repos to report on (the config list, a REPO override, or the built-in default).

Prints one JSON array on standard output, one object per extension: {"repo": "owner/name", "catalog_entry": "key" or null}.

  - OWNER/NAME given: the config is not read. The array holds that one repo. Its catalog_entry is "wireframe" when it is the
    built-in default repo (so the catalog version check still runs for it) and null for any other repo (no drift checks).
  - No argument and the config file exists: every extension in it, in file order.
  - No argument and no config file: the built-in default, as before the config existed.

The config is ~/.claude/config/extensions.yml (or $EXTENSION_STATUS_CONFIG, or --config). It is deliberately dumb: a list of
repo and catalog_entry, nothing per extension beyond that, and no discovery of repos.

    extensions:
      - repo: owner/name
        catalog_entry: key-in-the-catalog      # optional; "#" starts a comment

The file is read by this small reader, not a YAML library, so it takes only that shape. A config that has no extensions, an entry
without a repo, a repeated key, a repo that is not owner/name or a file that is not UTF-8 stops with one line on standard error and
exit status 3: guessing would hide a typo. (Not 2: Python exits 2 when this script is missing, as in a cloud run with no
~/.claude/scripts, and the command falls back to the default then.) "catalog_entry: null" or "~" means no entry. A config path named
with --config or $EXTENSION_STATUS_CONFIG that does not exist prints a line on standard error and uses the default; only the
default place being empty is silent.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

DEFAULT_REPO = "TortoiseWolfe/spec-kit-extension-wireframe"
DEFAULT_ENTRY = "wireframe"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ENTRY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
NULL_WORDS = ("null", "~")
# A config problem exits 3, never 2: Python itself exits 2 when this script is not there (a scheduled cloud run has no
# ~/.claude/scripts) and argparse exits 2 for a bad option, and the command must tell those apart from "your config is wrong".
EXIT_CONFIG = 3
# A wrong command line (a bad option, a missing value) exits 4, never argparse's own 2: the command reads 2 as "the helper is not there" and would
# fall back to the default repo, silently dropping every configured extension.
EXIT_USAGE = 4


class ConfigError(Exception):
    pass


def default_path():
    return Path(os.environ.get("EXTENSION_STATUS_CONFIG") or Path.home() / ".claude" / "config" / "extensions.yml")


def named_path(config):
    """The config path the caller named with --config or $EXTENSION_STATUS_CONFIG, or None when it is the default place."""
    if config:
        return Path(config), "--config"
    if os.environ.get("EXTENSION_STATUS_CONFIG"):
        return Path(os.environ["EXTENSION_STATUS_CONFIG"]), "EXTENSION_STATUS_CONFIG"
    return None


def unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def strip_comment(line):
    # A "#" that starts a comment: at the start of the line or after whitespace, outside quotes.
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def parse(text):
    """The list of {"repo", "catalog_entry"} objects in the config text."""
    entries = []
    seen_header = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = strip_comment(raw).rstrip()
        if not line.strip():
            continue
        body = line.strip()
        if body == "extensions:":
            seen_header = True
            continue
        if not seen_header:
            raise ConfigError(f"line {number}: expected 'extensions:' first")
        item = re.match(r"^-\s+(.*)$", body)
        if item:
            entries.append({})
            body = item.group(1)
        if not entries:
            raise ConfigError(f"line {number}: expected a list item starting with '- repo:'")
        kv = re.match(r"^([A-Za-z_]+):\s*(.*)$", body)
        if not kv:
            raise ConfigError(f"line {number}: cannot read {body!r}")
        key, value = kv.group(1), unquote(kv.group(2))
        if key not in ("repo", "catalog_entry"):
            raise ConfigError(f"line {number}: unknown key {key!r} (only repo and catalog_entry are read)")
        if key in entries[-1]:
            raise ConfigError(f"line {number}: {key!r} is repeated in one extension")
        entries[-1][key] = value
    if not seen_header:
        raise ConfigError("no 'extensions:' list")
    if not entries:
        raise ConfigError("the extensions list is empty")
    out = []
    for n, entry in enumerate(entries, 1):
        repo = entry.get("repo", "")
        if not REPO_RE.match(repo):
            raise ConfigError(f"extension {n}: repo {repo!r} is not owner/name")
        catalog = entry.get("catalog_entry") or None
        if catalog is not None and catalog.lower() in NULL_WORDS:
            catalog = None  # "catalog_entry: null" (or ~) means no entry, as in YAML, not a catalog key called null
        if catalog is not None and not ENTRY_RE.match(catalog):
            raise ConfigError(f"extension {n}: catalog_entry {catalog!r} is not a catalog key")
        out.append({"repo": repo, "catalog_entry": catalog})
    return out


def targets(repo=None, config=None):
    if repo:
        if not REPO_RE.match(repo):
            raise ConfigError(f"{repo!r} is not owner/name")
        return [{"repo": repo, "catalog_entry": DEFAULT_ENTRY if repo == DEFAULT_REPO else None}]
    named = named_path(config)
    path = named[0] if named else default_path()
    if not path.is_file():
        if named:  # a typo in a path somebody wrote must not look like "no config"
            print(f"extension_status_config: {named[1]} names {path}, which was not found; using the built-in default",
                  file=sys.stderr)
        return [{"repo": DEFAULT_REPO, "catalog_entry": DEFAULT_ENTRY}]
    try:
        text = path.read_text(encoding="utf-8-sig")  # a file saved with a byte-order mark (Windows editors) is accepted
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not UTF-8 text")
    return parse(text)


def main(argv=None):
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.print_usage(sys.stderr)
            self.exit(EXIT_USAGE, f"extension_status_config: {message}\n")

    ap = Parser(description=__doc__.splitlines()[0])
    ap.add_argument("repo", nargs="?", help="OWNER/NAME override: the config is not read")
    ap.add_argument("--config", help="config file (default ~/.claude/config/extensions.yml)")
    args = ap.parse_args(argv)
    try:
        result = targets(args.repo, args.config)
    except (ConfigError, OSError) as err:
        print(f"extension_status_config: {err}", file=sys.stderr)
        return EXIT_CONFIG
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
