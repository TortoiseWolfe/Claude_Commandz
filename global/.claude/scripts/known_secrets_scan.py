#!/usr/bin/env python3
"""Fail if any real secret from this machine's env files appears in the given files or folders.

usage: known_secrets_scan.py [--strict] [--repos DIR] [--secrets-dir DIR] [--ignore FILE] PATH...

gitleaks finds secrets by shape, so a bare password or a prefix-less token gets past it. This check
compares against the actual values instead: it reads every env file under --repos (default ~/repos)
and secret-looking values in files directly under --secrets-dir (default ~/.config/afa/secrets).
Secret-folder files may be plain one-line keys, KEY=value files or JSON; their string values are
kept only when they pass the existing length and entropy test. Values stay in memory, and the
scanner looks for each one under PATH in every form it is likely to be written in: raw,
JSON-escaped, URL-encoded and base64.

Collection fails closed, because a value it doesn't collect is a value no check will ever see:
  - env files by any common name: .env, .env.*, .env-*, *.env, .envrc, .secrets.env;
  - every reading a dotenv parser might take (inline '#', quotes, escapes, multi-line);
  - a value is a secret if its key names a secret (password, token, key, secret, auth, webhook,
    service role, ...), if a URL in it carries a password, webhook token or secret query
    parameter, or if it simply looks like one (long, high entropy, no spaces) under a key that
    isn't an identifier;
  - keys that ship to browsers (NEXT_PUBLIC_, VITE_, EXPO_PUBLIC_, publishable, anon, site key,
    client id) are public by design and skipped, except for credentials inside a URL.

It prints "<env file> <KEY>: <path>" only, never a value. Exit codes: 0 clean, 1 found, 2 error.
--ignore lists "<env file> <KEY>" pairs (names, not values) whose values are committed on purpose,
such as shared test fixtures; an ignored value is ignored wherever it appears.
"""
import argparse
import base64
import json
import math
import os
import re
import sys
import urllib.parse
from collections import Counter

SECRET_KEY = re.compile(
    r"pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|apikey|auth(?!or(?!iz))|credential|private"
    r"|session|cookie|bearer|webhook|dsn|database_url|db_url|connection|conn_str|signing|salt"
    r"|service[_-]?role|access[_-]?key|(?:^|_)(?:key|pat|sid|pin)(?:$|_)", re.I)
PUBLIC_KEY = re.compile(r"^(?:NEXT_PUBLIC_|VITE_|EXPO_PUBLIC_|PUBLIC_|REACT_APP_|GATSBY_)|publishable"
                        r"|anon[_-]?key|site[_-]?key|client[_-]?id", re.I)
IDENT_KEY = re.compile(r"(?:_|^)(?:id|ids|ref|name|email|user|username|domain|bucket|repo|url|uri|host"
                       r"|port|region|path|dir|file|env|mode|level|version|account|zone|org)$", re.I)
DEMO_JWT_ISSUERS = {"supabase-demo"}
# Words that make a key secret even under a public prefix (a NEXT_PUBLIC_*_SECRET is a mistake, not a public value).
STRONG_SECRET_KEY = re.compile(r"secret|pass(?:word|wd|phrase)?|pwd|private|service[_-]?role|signing", re.I)
# A key that holds the NAME of a secret (a Docker swarm secret, a vault path), not the secret itself.
SECRET_NAME_KEY = re.compile(r"swarm[_-]?secret|secret[_-]?(?:name|id|ref|arn|path)$", re.I)
NOT_SECRET_KEY = re.compile(r"(?:max|min)[_-]?\w*tokens|tokens?[_-](?:limit|count|used)|_ttl$|enabled$", re.I)
TRIVIAL = {"postgres", "password", "changeme", "localhost", "example", "secret", "true", "false",
           "admin", "root", "supabase", "none", "null"}
URL_PW = re.compile(r"[a-z][\w+.-]*://[^\s:/@'\"]*:([^\s@/'\"]+)@", re.I)
HOOK = re.compile(r"/webhooks?/\d+/([\w-]{20,})|hooks\.[\w.-]+/[\w-]+/([\w/-]{20,})", re.I)
URL_QUERY = re.compile(r"[?&](?:token|key|api_key|apikey|secret|sig|signature|password|pass|"
                       r"access_token|auth|code)=([^&\s#'\"]{8,})", re.I)
URL_SCHEME = re.compile(r"^[a-z][\w+.-]*://", re.I)
URL_IS_SECRET_KEY = re.compile(r"webhook|hook_url|callback|dsn", re.I)   # URLs that are secrets whole
NON_SECRET_SHAPE = re.compile(
    r"^(?:https?://[^\s@?]*|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|~?/[^\s]*|\./[^\s]*|\.?[a-z0-9-]+(?:\.[a-z0-9-]+)+"
    r"|-?\d+(?:\.\d+)?|\d{4}-\d{2}-\d{2}[T ]?[\d:.Z+-]*)$", re.I)
# Talk room codes: talk:<8 lowercase letters/digits>:<number> and /call/<8 lowercase letters/digits>
# Allow-list: room of one repeated letter (aaaaaaaa), "roomroom", "fakefake"
TALK_ROOM = re.compile(r"talk:([a-z0-9]{8}):\d+")
TALK_CALL = re.compile(r"/call/([a-z0-9]{8})")
FAKE_ROOM = re.compile(r"^(?:([a-z0-9])\1{7}|roomroom|fakefake|room1234)$")   # room1234: the made-up id in a test fixture (#670)
WALK_SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__"}
LOCAL_ONLY_DIR = re.compile(r"/supabase/\.temp(?:/|$)")   # the Supabase CLI's per-machine local-stack keys
SCAN_SKIP = WALK_SKIP | {"vendor", ".next", "dist", "build"}
ENV_NAME = re.compile(r"^(?:\.env(?:[._-][\w.-]+)?|[\w.-]+\.env|\.envrc)$")
ENV_SKIP = re.compile(r"example|sample|template|defaults$|\.dist$", re.I)


def env_files(root, depth=8):
    base = root.rstrip(os.sep).count(os.sep)
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in WALK_SKIP]
        if d.count(os.sep) - base >= depth or LOCAL_ONLY_DIR.search(d):
            dirs[:] = []
            if LOCAL_ONLY_DIR.search(d):
                continue
        for f in files:
            if ENV_NAME.match(f) and not ENV_SKIP.search(f):
                yield os.path.join(d, f)


ASSIGN_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][\w.-]*)\s*=\s*(.*)$")


def env_values(text):
    """(KEY, value) for every reading of each assignment that a dotenv parser might take.
    Readers disagree (docker compose, python-dotenv and node differ on inline '#' comments and
    quotes), so where they could differ every plausible value is yielded."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = ASSIGN_LINE.match(lines[i])
        i += 1
        if not m:
            continue
        key, raw = m.group(1), m.group(2)
        vals = set()
        if raw[:1] in ("'", '"'):
            q, body, j = raw[0], raw[1:], i
            end = _closing(body, q)
            while end < 0 and j < len(lines):        # a quoted value may span lines
                body += "\n" + lines[j]
                j += 1
                end = _closing(body, q)
            if end >= 0:
                i = j
                inner = body[:end]
                vals.add(inner)
                if q == '"':
                    vals.add(inner.replace('\\"', '"').replace("\\n", "\n"))
            vals.add(raw.strip())                    # a reader that keeps the quotes
            vals.add(raw.strip().strip("'\""))
        else:
            vals.add(raw.strip())                    # '#' is literal to some readers
            vals.add(re.split(r"\s#", raw, maxsplit=1)[0].strip())   # and starts a comment to others
        for v in vals:
            if v:
                yield key, v


def _closing(body, q):
    k = 0
    while k < len(body):
        if body[k] == "\\" and q == '"':
            k += 2
            continue
        if body[k] == q:
            return k
        k += 1
    return -1


def _read(path):
    # surrogateescape keeps every byte, so a value with non-UTF-8 bytes still matches byte for byte
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", "surrogateescape")


def _pairs(root, files=None):
    for p in (files if files is not None else env_files(root)):
        rel = os.path.relpath(p, root)
        try:
            text = _read(p)
        except OSError:
            continue
        for key, val in env_values(text):
            yield rel, key, val


def entropy(v):
    n = len(v)
    return -sum(c / n * math.log2(c / n) for c in Counter(v).values()) if n else 0.0


def looks_secret(v):
    classes = sum(bool(re.search(p, v)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    return len(v) >= 24 and not re.search(r"\s", v) and entropy(v) >= 3.5 and classes >= 2 \
        and not NON_SECRET_SHAPE.match(v)


def demo_jwt(v):
    """True for a JWT issued by a published local-dev issuer (the Supabase CLI's demo keys, the
    same in every project's docker-compose). Only the issuer claim is read."""
    parts = v.split(".")
    if len(parts) != 3 or not parts[0].startswith("eyJ"):
        return False
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, TypeError):
        return False
    return isinstance(claims, dict) and claims.get("iss") in DEMO_JWT_ISSUERS


def secret_parts(key, val):
    """The secret substrings of one env assignment (possibly none). Errs toward collecting: a value
    that is wrongly collected costs a blocked read; one wrongly skipped is never checked at all."""
    out, creds = set(), set()
    for rx in (URL_PW, HOOK, URL_QUERY):
        for hit in rx.finditer(val):
            s = next((g for g in hit.groups() if g), "")
            if s and s.lower() not in TRIVIAL:
                creds.add(s)
                if len(s) >= 8:
                    out.add(urllib.parse.unquote(s))
                    out.add(s)
    if NOT_SECRET_KEY.search(key):
        return out
    if PUBLIC_KEY.search(key) and not STRONG_SECRET_KEY.search(key):
        return out    # shipped to browsers by design (a misnamed NEXT_PUBLIC_*_SECRET still counts)
    bare = val.strip().strip("'\"")
    if not bare or bare[0] in "$`<" or bare.lower() in TRIVIAL or demo_jwt(bare):
        return out
    if URL_SCHEME.match(bare):
        # An ordinary URL's secret is its credential (collected above). The whole URL counts too when
        # the URL is itself a secret, or carries a real credential under a secret-named key, so a
        # credential shorter than 8 characters is still covered.
        if URL_IS_SECRET_KEY.search(key) or (SECRET_KEY.search(key) and creds):
            out.add(val)
        return out
    if SECRET_NAME_KEY.search(key) and re.fullmatch(r"[a-z0-9_.-]+", bare):
        return out    # the name of a secret, not the secret
    if SECRET_KEY.search(key) and not IDENT_KEY.search(key):
        if len(bare) >= 8:
            out.add(val)    # any shape: a password can look like a date, a path or a host name
        return out
    if SECRET_KEY.search(key) or not IDENT_KEY.search(key):
        if looks_secret(bare):
            out.add(val)    # e.g. a COOKIE_DOMAIN is judged by its value; an unnamed token by its shape
    return out


def collect(root, ignore, files=None, secrets_dir=None):
    """value -> (env file relative to root, KEY). Values themselves never leave this function's callers.
    An ignored (file, KEY) pair ignores its VALUE everywhere: published fixtures recur in other env files.
    `files` lets a caller pass a cached env-file list instead of walking root (the walk takes ~1 s).
    Secret-folder values are retained only when `looks_secret` accepts their length and entropy."""
    pairs = list(_pairs(root, files))
    ignored = {val for rel, key, val in pairs if (rel, key) in ignore}
    found = {}
    for rel, key, val in pairs:
        if val in ignored:
            continue
        for s in secret_parts(key, val):
            if s not in ignored:
                found.setdefault(s, (rel, key))
    secrets_dir = secrets_dir or os.environ.get("KNOWN_SECRETS_DIR") or os.path.expanduser("~/.config/afa/secrets")
    for path, key, value in _secret_file_values(secrets_dir):
        meta = ("secrets/" + os.path.basename(path), key)
        if URL_SCHEME.match(value):
            # A streaming server address (rtmp://host/app) is public; only a URL's credential is secret.
            for s in secret_parts(key, value):
                found.setdefault(s, meta)
        elif looks_secret(value):
            found.setdefault(value, meta)
    return found


# Source code and notes that live beside the secrets (a helper script, a readme). Their assignments
# (`data = json.dumps(...)`) are program text, not secret values; reading them as env lines made the
# push check flag ordinary words (HERE, data, body) in 30 files on the tower (1 Nov 2026).
CODE_SUFFIXES = {".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rb", ".pl",
                 ".md", ".rst", ".pyc"}


# Fields a token file carries beside the credential that are not credentials: an OAuth scope list
# ("chat:read chat:edit"), the token type, and the dates it was issued or expires. Matched by field
# name only, so no value is ever read or printed. Lowercased, dashes and underscores removed.
NON_CREDENTIAL_FIELDS = {"scope", "scopes", "tokentype", "expiresin", "expiresat", "expiry", "expires",
                         "obtainedat", "issuedat", "createdat", "updatedat", "refreshedat", "grantedscopes"}


def _non_credential_field(name):
    return re.sub(r"[-_ ]", "", str(name)).lower() in NON_CREDENTIAL_FIELDS


def _is_code(path, text):
    return os.path.splitext(path)[1].lower() in CODE_SUFFIXES or text.startswith("#!")


def _secret_file_values(secrets_dir):
    """Yield plausible secret strings from the top-level files in the local secrets folder.
    Only data files count (plain keys, KEY=value files, JSON): source code is skipped."""
    try:
        with os.scandir(secrets_dir) as scan:
            entries = list(scan)
    except OSError:
        return
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            text = _read(entry.path)
        except OSError:
            continue
        if _is_code(entry.path, text):
            continue
        key = os.path.basename(entry.name)
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, (dict, list)):
            def strings(value, name):
                if isinstance(value, dict):
                    for child_key, child in value.items():
                        if _non_credential_field(child_key):
                            continue
                        yield from strings(child, str(child_key))
                elif isinstance(value, list):
                    for child in value:
                        yield from strings(child, name)
                elif isinstance(value, str):
                    yield name, value.strip()
            yield from ((entry.path, name, value) for name, value in strings(data, key))
            continue

        assignments = list(env_values(text))
        if assignments:
            for name, value in assignments:
                yield entry.path, name, value.strip().strip("'\"")
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) == 1:
            yield entry.path, key, lines[0].strip("'\"")


def forms(value):
    """The byte strings a value is likely to be written as: raw, JSON-escaped, URL-encoded and,
    for longer values, the stable middle of its base64 encoding at each of the three alignments."""
    raw = value.encode("utf-8", "surrogateescape")
    out = {raw, json.dumps(value)[1:-1].encode("utf-8", "surrogateescape")}
    out.add(urllib.parse.quote(raw, safe="").encode())
    out.add(urllib.parse.quote_plus(raw).encode())
    if len(raw) >= 12:
        for k in range(3):
            for enc in (base64.b64encode, base64.urlsafe_b64encode):
                b = enc(b"\0" * k + raw).rstrip(b"=")
                start = -(-4 * k // 3)                   # chars touched by the k prefix bytes
                stable = b[start:len(b) - 3]             # drop the tail that depends on what follows
                if len(stable) >= 12:
                    out.add(stable)
    return out


def needles_for(secrets):
    """[(bytes, (env file, KEY))] for every form of every collected value."""
    return [(f, meta) for v, meta in secrets.items() for f in forms(v)]


def files_under(paths, skip_dirs=True):
    for p in paths:
        if os.path.isfile(p):
            yield p
            continue
        for d, dirs, files in os.walk(p):
            if skip_dirs:
                dirs[:] = [x for x in dirs if x not in SCAN_SKIP]
            for f in files:
                yield os.path.join(d, f)


def contains(path, needles, chunk=8 * 1024 * 1024):
    """Return the metas of needles found in path, reading in overlapping chunks (no size limit)."""
    overlap = max(len(n) for n, _ in needles)
    found, tail = {}, b""
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            buf = tail + block
            for needle, meta in needles:
                if meta not in found and needle in buf:
                    found[meta] = True
            tail = buf[-overlap:]
    return list(found)


def load_ignore(path):
    pairs = set()
    if path and os.path.exists(path):
        for line in open(path):
            parts = line.split("#")[0].split()
            if len(parts) == 2:
                pairs.add((parts[0], parts[1]))
    return pairs


def is_fake_room(room):
    """True if the room code is an obvious fake allowed in tests."""
    return bool(FAKE_ROOM.fullmatch(room))


def scan_talk_rooms(path):
    """Scan a file for Talk room codes. Returns list of (room, pattern_type) for real (non-fake) rooms found."""
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8", "surrogateescape")
    except OSError:
        return []
    found = []
    for m in TALK_ROOM.finditer(text):
        room = m.group(1)
        if not is_fake_room(room):
            found.append((room, "talk:"))
    for m in TALK_CALL.finditer(text):
        room = m.group(1)
        if not is_fake_room(room):
            found.append((room, "/call/"))
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fail if a collected secret appears under PATH.")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--repos", default=os.path.expanduser("~/repos"))
    ap.add_argument("--secrets-dir", default=os.environ.get("KNOWN_SECRETS_DIR") or
                    os.path.expanduser("~/.config/afa/secrets"))
    ap.add_argument("--ignore", default=os.path.expanduser("~/.config/known-secrets/ignore.txt"))
    ap.add_argument("--strict", action="store_true",
                    help="for push checks: walk every folder, and treat an unreadable file as a finding")
    ap.add_argument("--talk-rooms", action="store_true",
                    help="check for Talk room codes (talk:<room>:<n> and /call/<room>); off by default, on for public-repo pushes")
    a = ap.parse_args(argv)
    secrets = collect(a.repos, load_ignore(a.ignore), secrets_dir=a.secrets_dir)
    if not secrets:
        print("known-secrets: no secret values found under %s; nothing to check against" % a.repos, file=sys.stderr)
        return 2
    needles = needles_for(secrets)
    repos_real = os.path.realpath(a.repos) + os.sep
    hits = 0
    for f in files_under(a.paths, skip_dirs=not a.strict):
        if os.path.realpath(f).startswith(repos_real) and ENV_NAME.match(os.path.basename(f)):
            continue  # the env files themselves
        if os.path.islink(f) or not os.path.isfile(f):
            continue
        try:
            metas = contains(f, needles)
        except OSError:
            if a.strict:
                print("unreadable (counted as a finding in --strict): %s" % f)
                hits += 1
            continue
        for rel, key in metas:
            print("%s %s: %s" % (rel, key, f))
            hits += 1
        # Check for Talk room codes (public repo must not contain real room codes)
        if a.talk_rooms:
            talk_rooms = scan_talk_rooms(f)
            for room, pattern in talk_rooms:
                print("talk-room-code %s: %s" % (pattern + room, f))
                hits += 1
    if hits:
        print("known-secrets: %d finding(s) (names above, values never printed)" % hits, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
