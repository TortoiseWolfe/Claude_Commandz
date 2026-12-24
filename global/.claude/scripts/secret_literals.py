#!/usr/bin/env python3
"""A literal value given to a name like PASSWORD, SECRET, TOKEN or KEY in a settings file (library for secret_scan.py).

Use when: a check must catch a password or key written straight into compose, env, yaml, json or config text, placeholder
words included, where gitleaks (which judges by shape) says nothing.

    find(path, text) -> [(line number, kind, name), ...]     never a value

A variable reference (${X}, $X, {{ x }}, ${{ secrets.X }}, %X%) or an empty value passes. ${X:-word} and <word> do not:
they are written out. The words that make a name secret are shared with secret_scrubber.py and
known_secrets_scan.py, not copied.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import known_secrets_scan as known      # noqa: E402  (PUBLIC_KEY, URL_PW, demo_jwt: one list, two checks)
import secret_scrubber as scrub         # noqa: E402  (secret name parts, private key markers)

LITERAL = "literal value for a secret name"
URL_LITERAL = "password written into a URL"
PEM_KIND = "private key"

CODE_EXT = {".js", ".mjs", ".cjs", ".ts", ".py", ".php", ".rb"}
PLAIN_EXT = {".yml", ".yaml", ".json", ".json5", ".jsonc", ".toml", ".ini", ".conf", ".cfg", ".cnf", ".properties",
             ".env", ".tfvars", ".config"}
PLAIN_NAMES = {".npmrc", ".pypirc", ".netrc", "_netrc", ".envrc", ".my.cnf"}
CODE_CONFIG = re.compile(r"(?:^|[._-])(?:config|settings|secrets?|credentials)(?:[._-][\w-]+)?\.(?:js|mjs|cjs|ts|py|php|rb)$", re.I)
LOCK_FILE = re.compile(r"(?:^|/)(?:package-lock\.json|pnpm-lock\.yaml|yarn\.lock|composer\.lock|poetry\.lock|deno\.lock)$")

# Whole words that say the name points AT a secret (where it is, what it is called, how long it lives), not holds one.
ABOUT_WORDS = scrub.NAME_SKIP_WORDS | {
    "field", "input", "column", "attribute", "selector", "testid", "placeholder", "message", "error", "title", "help",
    "text", "prompt", "regex", "pattern", "param", "claim", "option", "flow", "grant", "audience", "issuer", "alg",
    "algorithm", "provider", "method", "mode", "location", "source", "manager", "rotation", "rule", "require",
    "requires", "validation", "description", "lifetime", "duration", "timeout", "age", "seconds", "days", "hours",
    "protection", "scanning", "reset", "min", "max", "enable", "disable", "allow", "show", "hide", "has", "is", "use"}
# A name that ends in the secret word itself holds one, whatever words come before it (EMAIL_HOST_PASSWORD).
SECRET_END = re.compile(r"(?:passw(?:or)?ds?|passphrase|pwd|secret|token|key)_?\d*$")
# A name ending in KEY that is about data, not access.
DATA_KEYS = {"primary", "sort", "foreign", "partition", "cache", "storage", "unique", "composite", "idempotency",
             "public", "pub", "hot", "shortcut", "index", "group", "order", "row", "lookup", "dedupe", "map", "object",
             "data", "i18n", "translation", "query", "local", "ssh", "host", "registry", "sorting", "search", "route",
             "event", "metric", "tag", "label", "config", "merge", "join", "down", "up", "press"}
NOT_VALUES = {"true", "false", "null", "none", "nil", "undefined", "~", "yes", "no", "on", "off", "string", "str",
              "number", "boolean", "bool", "int", "object", "array", "inherit", "[redacted]", "redacted"}

NAME = r"[A-Za-z_][A-Za-z0-9_.-]{0,80}"
LINE_PAIR = re.compile(r"""^\s*(?:-\s+)?(?:(?:export|ENV|ARG|set)\s+)?(?P<q>["']?)(?P<name>""" + NAME + r""")(?P=q)
                           \s*(?P<sep>=|:(?=\s|$))\s*(?P<val>.*)$""", re.X)
DOCKER_SPACE = re.compile(r"^\s*(?:ENV|ARG)\s+(?P<name>" + NAME + r")[ \t]+(?P<val>[^=\s].*)$")
# NAME=value or "name": "value" anywhere on a line: command flags, flow maps, env lists, minified json.
INLINE_EQ = re.compile(r"""(?<![\w.$])(?:-{1,2})?(?P<name>""" + NAME + r""")=(?!=)
                           (?P<val>"(?:[^"\\\n]|\\.)*"|'[^'\n]*'|\$\{[^}\n]*\}[^\s"',;\]}]*|[^\s"',;\]}&]+)""", re.X)
INLINE_QUOTED = re.compile(r"""(?P<q>["'])(?P<name>""" + NAME + r""")(?P=q)\s*(?::|=>|,(?=\s*["'])(?<=define\(.))\s*
                               (?P<val>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|-?\d[\d.]*)""", re.X)
FLOW_PAIR = re.compile(r"""[{,]\s*(?P<name>""" + NAME + r""")(?:\s*:(?:\s+|(?=["']))|\s*=(?!=)\s*)(?P<val>"(?:[^"\\\n]|\\.)*"|'[^'\n]*'|[^\s,{}\[\]"']+)""")
# NAME:"value" with no space, alone at the start of a line, as JSON5 allows
COMPACT_PAIR = re.compile(r"""^\s*(?P<name>""" + NAME + r""")\s*:(?P<val>"(?:[^"\\\n]|\\.)*"|'[^'\n]*')""")
CODE_ASSIGN = re.compile(r"""(?<![\w$-])(?:\$)?(?P<name>""" + NAME + r""")(?:\[\s*["'](?P<sub>[\w.-]+)["']\s*\])?
                             \s*(?::\s*(?:str|string)\s*)?(?:=(?!=)|:|=>)\s*(?P<val>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`\n]*`)""", re.X)
DEFINE = re.compile(r"""define\(\s*(["'])(?P<name>""" + NAME + r""")\1\s*,\s*(?P<val>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')""")
PAIR_NAME = re.compile(r"""^\s*(?:-\s+)?(?:name|key)\s*:\s*["']?(?P<name>""" + NAME + r""")["']?\s*(?:\#.*)?$""")
PAIR_VALUE = re.compile(r"^\s*value\s*:\s*(?P<val>.*)$")
JSON_PAIRS = [re.compile(r'"(?:name|key)"\s*:\s*"(?P<n>[^"\\\n]{1,80})"\s*,\s*"value"\s*:\s*"(?P<v>(?:[^"\\\n]|\\.)*)"'),
              re.compile(r'"value"\s*:\s*"(?P<v>(?:[^"\\\n]|\\.)*)"\s*,\s*"(?:name|key)"\s*:\s*"(?P<n>[^"\\\n]{1,80})"')]
REFERENCE = re.compile(r"""\$\{\{[^}\n]*\}\}                 # ${{ secrets.X }}
                         | \{\{[^}\n]*\}\}                    # {{ x }}
                         | \$\{[A-Za-z_]\w*(?::?\?[^}]*)?\}   # ${X}  ${X:?why}
                         | \$\{[A-Za-z_]\w*:?[-+=]\}          # ${X:-}  empty default
                         | \$\{[A-Za-z_]\w*:?[-=](?=\$)       # ${X:-$Y}: the opening, the inner one goes next
                         | \$\([^)\n]*\)                      # $(cat file)
                         | \$[A-Za-z_]\w*                     # $X
                         | %[A-Za-z_]\w*%""", re.X)
REF_START = ("!secret", "!env", "!vault", "op://", "vault:", "ENC[", "env:", "process.env", "os.environ", "file:")
SAFE_PATH = re.compile(r"^(?:\.{1,2}/|~/|/run/secrets/|/etc/|/var/|/run/)[\w./-]*$")
# "requirepass word" in a redis or slapd settings file
DIRECTIVE = re.compile(r"""^\s*(?P<name>requirepass|masterauth|rootpw)\s+(?P<val>"[^"\n]*"|'[^'\n]*'|\S+)\s*(?:\#.*)?$""")
# ${DB_PASSWORD:-word} anywhere on a line: the word is written out under the inner name.
DEFAULT = re.compile(r"\$\{(?P<name>[A-Za-z_]\w*):?[-=](?P<val>[^{}$\n]+)\}")
# --password word, --requirepass word in a command
FLAG = re.compile(r"""(?<![\w-])--(?P<name>(?:[A-Za-z][\w-]*[-_])?(?:pass|password|passwd|requirepass|secret|token|
                      api[-_]?key|secret[-_]key|access[-_]key))[ \t]+
                      (?P<val>"(?:[^"\\\n]|\\.)*"|'[^'\n]*'|\$\{[^}\n]*\}[^\s"',;\]}&|]*|[^\s"'|&;<>()\[\],=-][^\s"',;\]}&|=]*(?![^\s"',;\]}&|]))""",
                  re.X | re.I)
NETRC = re.compile(r"(?:^|\s)password\s+(?P<val>\S+)")
# process.env.X || 'word', os.environ.get("X", "word") in a config file written as code
FALLBACK = re.compile(r"""(?:process\.env(?:\.|\[\s*["'])(?P<a>\w+)(?:["']\s*\])?\s*(?:\|\||\?\?)
                          |(?:os\.environ\.get|os\.getenv|\benv)\(\s*["'](?P<b>\w+)["']\s*,
                          |\bgetenv\(\s*["'](?P<c>\w+)["']\s*\)\s*\?:)
                          \s*(?P<val>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`$\n]*`)""", re.X)


# The file kinds with /* */ and // comments are read twice: as written, and with the comment marks taken off. Nothing is
# ever left out, so a mark inside a string or a pattern can only add a reading, never hide one.
SLASH_COMMENTS = (".json5", ".jsonc", ".js", ".mjs", ".cjs", ".ts", ".php")
INLINE_BLOCK = re.compile(r"/\*.*?\*/")
LEADING_MARKS = re.compile(r"^\s*(?:(?:\*/|/\*+|\*+|//+)\s*)+")


def without_comment_marks(line):
    return LEADING_MARKS.sub("", INLINE_BLOCK.sub(" ", line))


def file_class(path):
    """"env", "plain", "code" or None (not a settings file)."""
    name = os.path.basename(path)
    low = name.lower()
    if LOCK_FILE.search(path.lower()):
        return None
    if low == ".env" or low.startswith(".env.") or low.endswith(".env") or low.startswith(".env-") or low == ".envrc":
        return "env"
    if low.startswith("dockerfile") or low.endswith(".dockerfile") or low in PLAIN_NAMES:
        return "plain"
    ext = os.path.splitext(low)[1]
    if ext in PLAIN_EXT:
        return "plain"
    if ext in CODE_EXT and CODE_CONFIG.search(name):
        return "code"
    return None


def name_kind(name):
    """None (not a secret name), "password", "secret", "token" or "key". "bare" is a name that is only the word key."""
    name = name.split(".")[-1] if "." in name else name
    snake, words = scrub._words(name)
    parts = [w for w in re.split(r"[^a-z0-9]+", snake) if w]
    if not parts:
        return None
    last = parts[-1]
    if snake == "key":
        return "bare"
    if snake == "secret_group":
        return None             # gitleaks' own setting: which part of a match is the value
    if known.PUBLIC_KEY.search(name) and not known.STRONG_SECRET_KEY.search(name):
        return None
    if words & ABOUT_WORDS and not (SECRET_END.search(snake) or last in ("pass", "pw", "pwd")):
        return None
    if words & scrub.PASSWORD_WORDS - {"pass"} or re.search(r"passw(?:or)?d|passphrase", snake) or last in ("pass", "pw", "requirepass", "masterauth", "rootpw"):
        return "password"
    if "secret" in snake:
        return "secret"
    if re.search(r"(?:token$|token_?\d*$|^token)", snake) or "token" in words:
        return "token"
    if re.search(r"(?:api|private|secret|access|signing|master|auth)_?key|(?:azure_?storage|storage_?account)_?key", snake):
        return "secret"
    if last == "key" or re.search(r"_key_?\d+$", snake) or (snake.endswith("key") and re.search(r"(?:api|app|jwt|ingest)key$", snake)):
        return None if words & DATA_KEYS else "key"
    return None


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'`":
        return v[1:-1]
    return v


def is_literal(value, kind):
    """True when value (quotes removed) is written out, not empty and not a reference to somewhere else."""
    v = value.strip()
    if not v or v.lower() in NOT_VALUES:
        return False
    if v.startswith(REF_START) or SAFE_PATH.match(v):
        return False
    if re.match(r"^[*.…•_-]+$", v) or re.match(r"^(?:%[sdr]|%\(\w+\)s|\{\w*\})$", v):
        return False            # a mask, or the slot a format string fills
    rest = REFERENCE.sub("", v)
    if rest != v:
        rest = re.sub(r"^\s*(?:bearer|basic|token)\s+", "", rest, flags=re.I)
        if not re.search(r"[A-Za-z0-9]", rest):
            return False
    if re.match(r"^[a-z][\w+.-]*://", v, re.I):
        return False            # a URL: its password is judged by the URL rule
    if re.match(r"^-?\d+(?:\.\d+)?$", v) and kind not in ("password", "secret") and len(v) < 6:
        return False
    if re.match(r"^[\[{(]", v) and re.search(r"[\]})],?$", v):
        return False
    if known.demo_jwt(v):
        return False
    if kind == "bare":
        return scrub._random_looking(v)
    return True


def url_password_is_literal(pw):
    """A ${X:-word} default is written out; any other template expression in an address is filled in later."""
    if not re.match(r"^\$\{[A-Za-z_]\w*:?[-=]", pw):
        if pw.startswith(("${", "$(")) or (pw[:1] in "{[<" and pw[-1:] in "}]>"):
            return False
    return is_literal(pw, "password")


def _plain_value(raw):
    """The value of a yaml / env / ini line: quotes and a trailing comment taken off."""
    raw = raw.strip()
    if raw[:1] in ("\"", "'"):
        q = raw[0]
        end = raw.find(q, 1)
        while end > 0 and q == '"' and raw[end - 1] == "\\":
            end = raw.find(q, end + 1)
        return raw[1:end] if end > 0 else raw[1:]
    raw = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].strip()
    return raw.rstrip(",").strip()


def _show(name):
    return name if len(name) <= 60 and not scrub._random_looking(name.replace("_", "").replace("-", "")) else "(long name)"


def _line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def _assignments_plain(path, lines, cls):
    """(line, name, value) from yaml, env, ini, toml, Dockerfile and json text."""
    low = path.lower()
    is_json = low.endswith(".json")                 # json5 and jsonc allow unquoted names, so they are read as settings
    is_yaml = low.endswith((".yml", ".yaml"))
    pending = None                                  # (name, indent) from a "name: X" line
    block = None                                    # (line, name, indent) of "NAME: |"
    below = None                                    # (name, indent) of a secret "NAME:" whose value may be on the next line
    for n, line in enumerate(lines, 1):
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if block and stripped:
            if indent > block[2]:
                yield n, block[1], stripped
                continue
            block = None
        if not stripped or (not is_json and stripped.startswith(("#", ";"))):
            continue
        if below:
            # a value alone on the line under its name; a nested mapping, list or anchor is not one
            if indent > below[1] and not re.match(r"""(?:-\s|[^:"']+:(?:\s|$)|[\[{*&!|>])""", stripped):
                yield n, below[0], _plain_value(stripped)
            below = None
        if low.endswith((".conf", ".cnf")):
            m = DIRECTIVE.match(line)
            if m:
                yield n, m.group("name"), unquote(m.group("val"))
        paired = not is_json and LINE_PAIR.match(line)     # what starts such a line is read once, as a line pair
        for m in DEFAULT.finditer(line):
            yield n, m.group("name"), m.group("val").strip("\"'")
        for m in FLAG.finditer(line):
            yield n, m.group("name"), unquote(m.group("val"))
        if os.path.basename(low) in (".netrc", "_netrc"):
            for m in NETRC.finditer(line):
                yield n, "password", m.group("val")
        if not is_json:
            if pending:
                m = PAIR_VALUE.match(line)
                if m:
                    yield n, pending, _plain_value(m.group("val"))
            m = PAIR_NAME.match(line)
            pending = m.group("name") if m else (pending if stripped.startswith(("#", "description")) else None)
            m = LINE_PAIR.match(line)
            if m:
                raw = m.group("val").strip()
                if is_yaml and (not raw or raw.startswith("#")) and name_kind(m.group("name")) not in (None, "bare"):
                    below = (m.group("name"), indent)
                if is_yaml and re.match(r"^[|>][+-]?\d*\s*(?:#.*)?$", raw):
                    # a secret name: the whole block is its value. Any other block is read line by line.
                    if name_kind(m.group("name")) not in (None, "bare"):
                        block = (n, m.group("name"), indent)
                else:
                    if is_yaml and raw.startswith(("&", "!!str ")):
                        raw = raw.split(None, 1)[1] if " " in raw else ""
                    if not (is_yaml and raw.startswith("*")):
                        yield n, m.group("name"), _plain_value(raw)
            m = DOCKER_SPACE.match(line)
            if m and os.path.basename(low).startswith("dockerfile"):
                yield n, m.group("name"), _plain_value(m.group("val"))
            m = COMPACT_PAIR.match(line)
            if m and not paired:
                yield n, m.group("name"), unquote(m.group("val"))
            for m in FLOW_PAIR.finditer(line):
                yield n, m.group("name"), unquote(m.group("val"))
        for m in INLINE_EQ.finditer(line):
            if paired and line[:m.start()].strip() in ("", "-", "export", "ENV", "ARG"):
                continue
            yield n, m.group("name"), unquote(m.group("val"))
        for m in INLINE_QUOTED.finditer(line):
            if paired and line[:m.start()].strip() in ("", "-"):
                continue
            yield n, m.group("name"), unquote(m.group("val"))


def _assignments_code(lines):
    for n, line in enumerate(lines, 1):
        if line.strip().startswith("#"):
            continue
        for m in CODE_ASSIGN.finditer(line):
            yield n, m.group("sub") or m.group("name"), unquote(m.group("val"))
        for m in INLINE_QUOTED.finditer(line):
            yield n, m.group("name"), unquote(m.group("val"))
        for m in DEFINE.finditer(line):
            yield n, m.group("name"), unquote(m.group("val"))
        for m in FALLBACK.finditer(line):
            yield n, m.group("a") or m.group("b") or m.group("c"), unquote(m.group("val"))


def find(path, text):
    """[(line, kind, name)] for one file's whole text. The caller keeps only the lines a change added."""
    found = set()
    lines = text.splitlines()
    cls = file_class(path)
    for n, line in enumerate(lines, 1):
        if scrub.PEM_BEGIN.search(line):
            body = " ".join(lines[n - 1:n + 3])
            after = scrub.PEM_BEGIN.split(body, maxsplit=1)[-1]
            if re.search(r"(?:^|\s|\\n)[A-Za-z0-9+/]{32,}", after):
                found.add((n, PEM_KIND, "PEM"))
    for n, line in enumerate(lines, 1):
        for m in known.URL_PW.finditer(line):
            pw = m.group(1)
            if url_password_is_literal(pw):
                found.add((n, URL_LITERAL, "URL"))
    if cls is None:
        return sorted(found)
    def assignments(rows):
        return _assignments_code(rows) if cls == "code" else _assignments_plain(path, rows, cls)

    pairs = list(assignments(lines))
    if path.lower().endswith(SLASH_COMMENTS):
        pairs += assignments([without_comment_marks(row) for row in lines])
        pairs += assignments([row.rsplit("*/", 1)[-1] for row in lines])     # a block that ends part way along
    for n, name, value in pairs:
        kind = name_kind(name)
        if kind and is_literal(value, kind):
            found.add((n, LITERAL, _show(name)))
    if path.lower().endswith((".json", ".json5", ".jsonc")):
        for rx in JSON_PAIRS:
            for m in rx.finditer(text):
                kind = name_kind(m.group("n"))
                if kind and is_literal(m.group("v"), kind):
                    found.add((_line_of(text, m.start("v")), LITERAL, _show(m.group("n"))))
    return sorted(found)
