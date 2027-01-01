#!/usr/bin/env python3
"""Mask secret values in text a tool printed, before the model reads it (library, plus a stdin filter with --filter).

Use when: a PostToolUse hook, or a helper script's output, must never show a token, key, password or known secret value.

Library:
    scrub_text(text, tier=2, needles=None) -> (new_text, count)
    scrub_obj(obj, tier=2, needles=None)   -> (new_obj, count)   walks dicts/lists, scrubs every string, keeps the shape
    known_needles()                        -> [(text form, "known-secret")] of this machine's real values (cached)
Command line:
    some-command | python3 secret_scrubber.py --filter [--tier 1|2]
    reads stdin, writes stdout line by line (flushed), keeps state so a private key block is masked as a whole.
    A crash prints a withheld notice for the rest of the stream, never raw text.

Tier 1 (every tool): known secret values, token shapes (GitHub, Slack, AWS, Stripe, Supabase sbp_/sb_secret_, JWT ...),
    private key blocks, the password in scheme://user:password@host, Authorization / api-key header values (not when the
    value is code: an identifier, a dotted path like req.headers.authorization, an UPPER_CASE environment name).
    Also tier 1: a two-step (TOTP) setup secret (an otpauth:// link's secret=, a base32 secret beside a secret or key label,
    the spaced groups of 4 under a QR code or in a recovery list, a recovery: [...] list) and the value attribute of an HTML
    input, meta or data attribute whose name or id says key, licence, secret, token, password or otp (also type=password).
    Space-free values only, so a button label stays.
Tier 2 (every tool since 23 Dec 2026): the value of a field whose name says
    password / secret / token / api key, in JSON, KEY=value, key: value text and --flag=value. The name stays, the
    value goes. Code is left alone: token = get_token(), token = await getToken(), token = cfg.token or env_token,
    and type annotations (secret: str | None = None; api_key: str = "x" masks only the "x").
    A value that is one plain word (letters and underscores, 30 or fewer, no digit) is code too: privateKey: CryptoKey;
    password: string): colorToken: 'primary'. Still masked: --password=hunter, PGPASSWORD=hunter, a line-start
    password: hunter (no ; or , after it), and "password": "hunter" (a password-named field masks a quoted word).
    Also left alone: a value of only brackets or quotes (), {}, JSX onToken={onToken}, data?.session?.access_token.
    Settings-file shapes (23 Dec 2026): PHP 'name' => 'value', define('NAME', 'value'), $name = 'value', $a['b']['name'] = 'value',
    XML <name>value</name> and key="name" value="value", rows (name|value, name,value, tab), SQL PASSWORD 'value',
    a value typed on a command line (mysql -pVALUE, sshpass -p, curl -u user:value, --password value), .pgpass and .netrc lines.
    A value cut off before its closing quote (head -c, cut) is masked too.
Never prints, logs or returns a secret value except inside the text it was asked to scrub (which it masks).

Environment (tests): KNOWN_SECRETS_REPOS, KNOWN_SECRETS_DIR, KNOWN_SECRETS_IGNORE, KNOWN_SECRETS_CACHE (same names
secret-guard.py reads), SECRET_SCRUBBER_FAIL=1 (crash on every call), SECRET_SCRUBBER_FAIL_AFTER=N (crash after N calls).
"""
import bisect
import importlib.util
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
WITHHELD = "[withheld: the secret scrubber failed on this text]"
MIN_KNOWN = 4
KS_TTL = 3600


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_rv = _load("redact_view")

# ---------------------------------------------------------------------------------------------- known values
_needles = None


def _ks_paths():
    home = os.path.expanduser("~")
    return (os.environ.get("KNOWN_SECRETS_REPOS") or os.path.join(home, "repos"),
            os.environ.get("KNOWN_SECRETS_DIR") or os.path.join(home, ".config", "afa", "secrets"),
            os.environ.get("KNOWN_SECRETS_IGNORE") or os.path.join(home, ".config", "known-secrets", "ignore.txt"),
            os.environ.get("KNOWN_SECRETS_CACHE") or os.path.join(home, ".claude", "state", "known-secrets-envfiles.json"))


def known_needles():
    """[(text form, 'known-secret')], longest first. The env-file LIST is cached for an hour exactly as
    secret-guard.py does (path-only cache, same file); the values are read fresh each process."""
    global _needles
    if _needles is not None:
        return _needles
    src = os.path.join(HERE, "known_secrets_scan.py")
    if not os.path.exists(src):
        _needles = []
        return _needles
    ks = _load("known_secrets_scan")
    root, secrets_dir, ignore, cache = _ks_paths()
    files = None
    try:
        with open(cache) as fh:
            c = json.load(fh)
        if c.get("root") == root and time.time() - c.get("generated", 0) < KS_TTL:
            files = c["files"]
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    if files is None:
        files = list(ks.env_files(root))
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            fd = os.open(cache + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump({"root": root, "generated": time.time(), "files": files}, fh)
            os.replace(cache + ".tmp", cache)
        except OSError:
            pass
    found = ks.collect(root, ks.load_ignore(ignore), files=files, secrets_dir=secrets_dir)
    seen = set()
    for value in found:
        for form in ks.forms(value):
            try:
                text = form.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if len(text) >= MIN_KNOWN:
                seen.add(text)
    _needles = [(t, "known-secret") for t in sorted(seen, key=lambda t: -len(t))]
    return _needles


# ---------------------------------------------------------------------------------------------- tier 1 rules
SHAPES = re.compile(_rv.TOKENS.pattern + "|" + "|".join([
    r"sbp_[A-Za-z0-9]{20,}", r"sb_secret_[A-Za-z0-9_-]{10,}",
    # Resend API key: re_ then 20 or more letters, digits or underscores (real keys are about 36 long). It must hold a digit and a letter,
    # and must not sit inside a longer word (pre_, are_), so a code name like re_import_module_for_tests stays readable.
    r"(?<![A-Za-z0-9_])re_(?=[A-Za-z0-9_]*[0-9])(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z0-9_]{20,}",
]))
PEM = _rv.PEM
PEM_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
PEM_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
PEM_BODY = re.compile(r"[A-Za-z0-9+/=]{16,}")     # a key-body line, once stripped
PEM_LAST = re.compile(r"[A-Za-z0-9+/=]+")         # the last body line of a key may be a few characters long
PEM_MARK_B = re.compile(rb"-----(BEGIN|END) [A-Z ]*PRIVATE KEY-----")    # either marker, in raw bytes
PEM_PART_B = re.compile(rb"-----(?:BEGIN|END)[A-Z ]*\Z")                 # bytes that end part-way through a marker
URL_PW = _rv.URL_SECRETS[0]   # only user:password@; the webhook patterns would mask ordinary API URLs
B64_RUN = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
AUTH_HDR = re.compile(r"""(?P<pre>(?<![\w-])(?:proxy-)?authorization(?:\\?["'])?[ \t]*[:=][ \t]*(?:\\?["'])?
                          (?:(?:bearer|basic|token|digest)[ \t]+)?)(?P<val>[A-Za-z0-9._~+/=-]{8,})""", re.I | re.X)
KEY_HDR = re.compile(r"""(?P<pre>(?<![\w-])(?:x-api-key|api-key|apikey|x-auth-token|x-access-token|x-goog-api-key)
                         (?:\\?["'])?[ \t]*[:=][ \t]*(?:\\?["'])?)(?P<val>[A-Za-z0-9._~+/=-]{8,})""", re.I | re.X)


PLAIN_NAME = re.compile(r"(?:field )?[\w.$\[\]-]{0,80}")


def _mask(label):
    """The label may hold a setting's plain name only: of "DB_PASSWORD=v" it keeps what stands before the = sign."""
    return "<redacted:%s>" % PLAIN_NAME.match(label).group(0)


# A header value that is code, not a credential: req.headers.authorization, supabaseAnonKey, import.meta.env.VITE_API_KEY.
HDR_PATH = re.compile(r"^[A-Za-z_][A-Za-z_]*(?:\.[A-Za-z_][A-Za-z_]*)*$")     # identifiers / dotted path, no digits
HDR_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")                    # VITE_API_KEY
HDR_FIELD_NAME = re.compile(r"^(?:(?:x-)?api-?key|x-auth-token|x-access-token|x-goog-api-key|(?:proxy-)?authorization)$", re.I)
HDR_SCHEME = re.compile(r"(?:bearer|basic|token|digest)[ \t]+$", re.I)


def _code_header_value(v, pre):
    """True when the value after a header name is code. After a scheme word (Bearer, Basic ...) it is never skipped:
    a base64 Basic credential can be letters only."""
    if HDR_SCHEME.search(pre):
        return False
    if HDR_ENV_NAME.match(v):
        return True
    return bool(HDR_PATH.match(v) and len(v) <= (60 if "." in v else 40))


def _shape_label(tok):
    if tok.startswith("eyJ"):
        return "jwt"
    if tok.startswith(("sbp_", "sb_secret_")):
        return "supabase-key"
    if tok.startswith("re_"):
        return "resend-key"
    return "token"


def _tier1(text, needles):
    n = 0
    if needles:
        new = _rv.mask_known(text, needles)
        if new != text:
            n += new.count(_mask("known-secret")) - text.count(_mask("known-secret"))
            text = new
    text, k = PEM.subn(_mask("private-key"), text)
    n += k
    # A block cut short (head -5 / tail -5 of a key file): complete blocks are gone by now, so a BEGIN still here has no
    # END after it, and an END still here has no BEGIN before it.
    m = PEM_BEGIN.search(text)
    if m:
        text = text[:m.start()] + _mask("private-key")
        n += 1
    while True:
        m = PEM_END.search(text)
        if not m:
            break
        start = text.rfind("\n", 0, m.start()) + 1
        rule = PEM_LAST       # the line right above END is a key's last body line, which is often short
        while start > 0:      # the unbroken run of key-body lines right above the END line
            prev = text.rfind("\n", 0, start - 1) + 1
            if not rule.fullmatch(text[prev:start - 1].strip()):
                break
            start, rule = prev, PEM_BODY
        text = text[:start] + _mask("private-key") + text[m.end():]
        n += 1
    runs = [(m.start(), m.end()) for m in B64_RUN.finditer(text)]

    def shape(m):
        nonlocal n
        if any(a <= m.start() and m.end() <= b for a, b in runs):
            return m.group(0)
        n += 1
        return _mask(_shape_label(m.group(0)))
    if "eyJ" in text or SHAPES.search(text):
        text = SHAPES.sub(shape, text)

    def url(m):
        nonlocal n
        pw = m.group("secret")
        if pw.startswith(("$", "<", "{")) or "*" in pw or "redacted" in pw:
            return m.group(0)
        n += 1
        return m.group("pre") + _mask("url-password")
    if "://" in text:       # the pattern is slow on a long run of word.word.word, and needs this anyway
        text = URL_PW.sub(url, text)

    def header(m):
        nonlocal n
        v = m.group("val")
        if v.startswith(("$", "<")) or "redacted" in v:
            return m.group(0)
        if _code_header_value(v, m.group("pre")):
            return m.group(0)
        n += 1
        return m.group("pre") + _mask("auth-header")
    text = AUTH_HDR.sub(header, text)
    text = KEY_HDR.sub(header, text)
    text, k = _tier1_otp_html(text)
    return text, n + k


# ---------------------------------------------------------------------------------------------- tier 1: 2-step secrets, HTML keys
# A two-step (TOTP) setup secret and a licence or API key sitting in a page. Names are kept, values go.
# otpauth://totp/Site:user?secret=BASE32&issuer=...   (also in an HTML attribute: ...&amp;secret=..., or url-encoded)
OTPAUTH = re.compile(r"""(?P<pre>otpauth(?:-migration)?://(?:(?!otpauth)[^\s"'<>])*?(?:[?&;]|%3F|%26)(?:secret|data)(?:=|%3D))
                         (?P<val>[A-Za-z0-9%+/=_-]{6,})""", re.I | re.X)
# A bare base32 secret beside a "secret" or "key" label:  Secret: JBSW...   <strong>Key</strong> <code>JBSW...</code>
B32_LABEL = re.compile(r"""(?P<pre>\b(?i:secret|key|seed|totp|otp|authenticator|manual(?:ly)?)\b
                           (?:[\s:="']|\\[nrt]|&nbsp;|<(?!redacted:)[^<>\n]{0,120}>){1,80}?)
                          (?P<val>[A-Z2-7]{16,128}={0,6})(?![A-Za-z0-9])""", re.X)
# The spaced form shown under a QR code or in a recovery list: groups of 4, four groups or more.
B32_GROUPS = re.compile(r"(?<![A-Za-z0-9])[A-Z2-7]{4}(?:(?:[  ]|&nbsp;)[A-Z2-7]{4}){3,}(?![A-Za-z0-9])")
HEX_GROUPS = re.compile(r"(?<![A-Za-z0-9])(?:[0-9a-f]{4}(?: [0-9a-f]{4}){3,}|[0-9A-F]{4}(?: [0-9A-F]{4}){3,})(?![A-Za-z0-9])")
GROUP_LABEL = re.compile(r"secret|\bkey|seed|totp|\botp\b|2fa|two.?factor|authenticator|recover|backup", re.I)
HEX_OFFSET = re.compile(r"[0-9a-fA-F]{6,16}:[ \t]*$")        # xxd / hexdump line start: 00000010: 7f45 4c46 ...
# A list of recovery codes in script:  recovery: ['a1b2c3d4e5f60718', ...]
RECOVERY_LIST = re.compile(r"""(?P<pre>(?i:recovery[_-]?(?:codes?)?|backup[_-]?codes?)\\?["']?[ \t]*[:=][ \t]*\[)
                               (?P<list>[^\]\n]{4,4000})(?=\])""", re.X)
RECOVERY_ITEM = re.compile(r"""(?P<q>\\?["'])(?P<val>[A-Za-z0-9 -]{8,64})(?P=q)""")
# Tags: <input name="license" value="...">, data-api-key="...", <meta name="csrf-token" content="...">.
HTML_TAG = re.compile(r"<(?P<tag>[A-Za-z][A-Za-z0-9]*)(?P<body>[ \t\r\n\\][^<>]{0,4000})>")
HTML_ATTR = re.compile(r"""(?P<name>[A-Za-z_:][-\w:.]*)(?P<eq>[ \t]*=[ \t]*)(?P<q>\\?["'])(?P<val>(?:(?!(?P=q)).)*)(?P=q)""", re.S)
KEY_WORDS = {"key", "license", "licence", "apikey", "secret", "token", "password", "passwd", "passphrase", "otp", "totp",
             "seed", "credential", "credentials"}
# Plugin-specific ids that say nothing about keys: Wordfence Login Security prints the 2-step secret in
# <input id="wfls-qr-code-text" value="BASE32">; its licence is the option apiKey (the words rule above covers that).
KEY_IDS = re.compile(r"(?:^|[-_])qr[-_]?code[-_]?text$|(?:^|[-_])(?:t?otp|2fa)[-_](?:secret|code|key)", re.I)
MIN_HTML_SECRET = 4
# A form listed as one "id|type|value" string per field:  'wfls-qr-code-text|text|<redacted:html-field>'
PIPE_FIELD = re.compile(r"""(?P<pre>(?<![\w.:-])(?P<name>[A-Za-z_][-\w:.]{1,80})\|[A-Za-z]{3,12}\|)(?P<val>[^|\s'"`\\<>]{4,4000})""")


def _keyish(name):
    """True when an attribute name or id names a credential: apiKey, wf-license-key, data-token, csrf_token."""
    if KEY_IDS.search(name):
        return True
    words = _words(name)[1]
    return bool(words & KEY_WORDS) and not (words & NAME_SKIP_WORDS)


BASE32_KEY = re.compile(r"[A-Za-z2-7]{16,}={0,6}")  # a setup key (RFC 4648 base32); it has no underscore, so it is never an identifier or an environment name


def _html_value_secret(v, key_field=False):
    """A value worth masking: no spaces (a button label is not a key), not a number, label, placeholder or reference. In a field the tag itself names a key (id wfls-qr-code-text,
    type password), a base32 value is a setup key even when its letters happen to spell a credential word (PWD, SECRET, TOKEN: about 1 draw in 1,100 for "pwd" alone), so the
    label test does not apply to it (review 399, item 12)."""
    v = v.strip()
    if key_field and len(v) >= MIN_HTML_SECRET and BASE32_KEY.fullmatch(v) and not re.search(r"redacted", v, re.I):
        return True
    return len(v) >= MIN_HTML_SECRET and not re.search(r"\s", v) and literal_secret(v, False)


def _otp_tag(m, count):
    attrs = list(HTML_ATTR.finditer(m.group("body")))
    if not attrs:
        return m.group(0)
    low = {a.group("name").lower(): a for a in attrs}
    named = low.get("key") if "value" in low and secret_name(low["key"].group("val") if "key" in low else "")[0] else None
    ident = [a.group("val") for key in ("name", "id") for a in [low.get(key)] if a]
    typ = low.get("type")
    tag_is_key = named is not None or any(_keyish(i) for i in ident) or bool(typ and typ.group("val").lower() == "password")
    own = ("value", "content") if m.group("tag").lower() in ("input", "meta", "textarea", "option", "param") else ("value",)
    body, shift = m.group("body"), 0
    for a in attrs:
        nm = a.group("name").lower()
        if a is named:
            continue
        hit = ((tag_is_key and nm in own) or (nm not in ("name", "id", "class", "for", "type") and _keyish(nm)))
        if not hit or not _html_value_secret(a.group("val"), tag_is_key and nm in own):
            continue
        s, e = a.start("val") + shift, a.end("val") + shift
        body = body[:s] + _mask("html-field") + body[e:]
        shift += len(_mask("html-field")) - (a.end("val") - a.start("val"))
        count[0] += 1
    return m.group(0) if body == m.group("body") else "<" + m.group("tag") + body + ">"


def _tier1_otp_html(text):
    n = [0]

    def otpauth(m):
        v = m.group("val")
        if "redacted" in v.lower():
            return m.group(0)
        n[0] += 1
        return m.group("pre") + _mask("totp-secret")
    if re.search("otpauth", text, re.I):
        text = OTPAUTH.sub(otpauth, text)

    def tagged(m):
        return _otp_tag(m, n)
    if "<" in text and "=" in text:
        text = HTML_TAG.sub(tagged, text)

    def labelled(m):
        v = m.group("val")
        if not (re.search(r"[2-7]", v) or len(v) >= 26):
            return m.group(0)       # a long upper-case word beside the word "key" is a word
        n[0] += 1
        return m.group("pre") + _mask("totp-secret")
    text = B32_LABEL.sub(labelled, text)

    def grouped(m):
        span = m.group(0)
        near = text[max(0, m.start() - 300):m.start()]
        digit = re.search(r"[2-7]", span) if m.re is B32_GROUPS else re.search(r"\d", span)
        if m.re is HEX_GROUPS:
            line = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
            if HEX_OFFSET.search(line) or not (digit and GROUP_LABEL.search(near)):
                return span         # a hex dump, or hex words with nothing about secrets or recovery near them
        elif not (digit or GROUP_LABEL.search(near)):
            return span             # four plain capital words
        n[0] += 1
        return _mask("totp-secret")
    text = B32_GROUPS.sub(grouped, text)
    text = HEX_GROUPS.sub(grouped, text)

    def recovery(m):
        def item(i):
            if "redacted" in i.group("val").lower():
                return i.group(0)
            n[0] += 1
            return i.group("q") + _mask("recovery-code") + i.group("q")
        return m.group("pre") + RECOVERY_ITEM.sub(item, m.group("list"))
    text = RECOVERY_LIST.sub(recovery, text)

    def piped(m):
        if not (_keyish(m.group("name")) and _html_value_secret(m.group("val"))):
            return m.group(0)
        n[0] += 1
        return m.group("pre") + _mask("html-field")
    if "|" in text:
        text = PIPE_FIELD.sub(piped, text)
    return text, n[0]


# ---------------------------------------------------------------------------------------------- tier 2 rules
# A field name is secret when it contains one of these (after camelCase is split into snake_case).
SECRET_NAME_PARTS = ("password", "passwd", "pwd", "passphrase", "secret", "token", "apikey", "api_key", "api-key",
                     "private_key", "privatekey", "service_role_key", "servicerolekey", "user_pass", "userpass")
SECRET_KEY_COMPOUND = re.compile(r"(?:^|[_.-])(?:api|private|service[_-]?role|signing|access|encryption|master|stream|"
                                 r"auth|licen[cs]e|client|jwt|session|anon|secret|logged[_-]?in|nonce|app|hash|hmac|"
                                 r"webhook|consumer|shared|account|smtp|deploy|crypt|site|sign|creds?|credentials?|service|ssh|gpg|pgp|rsa|tls|ssl|"
                                 r"wireguard|cron|admin|root|db|database|server|stripe|resend|supabase|openai|anthropic|openrouter|"
                                 r"gemini|groq|mistral|github|gitlab|sendgrid|mailgun|twilio|cloudflare|aws|azure|firebase|"
                                 r"typesafe|maps)[_-]?keys?$|[a-z0-9][_.-]salt$")
# Whole words that name a password on their own: SMTP_PASS, DB_PW, dbpass.
PASS_NAMES = {"pass", "dbpass", "adminpass", "rootpass", "redispass", "ldappass", "bindpass", "adminpw", "smtppass", "mailpass", "ftppass", "sqlpass", "pw", "dbpw", "rootpw", "psk", "requirepass", "masterauth"}
PASS_ENDINGS = ("password", "passwd", "pwd", "passphrase")
# ... unless one of these WHOLE words is also in the name (next_page_token, token_type, secret_name, password_path).
NAME_SKIP_WORDS = {"page", "next", "prev", "previous", "cursor", "type", "count", "counts", "id", "ids", "url", "uri",
                   "name", "names", "path", "paths", "expires", "expire", "expiry", "expiration", "max", "min",
                   "limit", "ttl", "length", "len", "size", "file", "dir", "env", "ref", "label", "header",
                   "endpoint", "host", "enabled", "required", "usage", "used", "tokens", "tokenizer", "hint",
                   "policy", "strength", "format", "kind", "scope", "scopes", "version"}
# A value that contains one of these AND looks like an identifier ("token": "access_token", an upper-case environment
# name like SUPABASE_JWT_SECRET) is a label or reference, not a value. "super-fake-jwt-token-with-..." or "mytokenpass1"
# are not identifier-like (hyphens, digits), so they are masked.
VALUE_SECRET_WORDS = re.compile(r"password|passwd|pwd|passphrase|secret|token|api[_-]?key|credential", re.I)
IDENT_VALUE = re.compile(r"^[A-Za-z_][A-Za-z_.]*$")
ENV_NAME_VALUE = re.compile(r"^[A-Z][A-Z0-9_]*$")


EMPTY_BRACKETS = re.compile(r"""^[\s()\[\]{}<>"'`,;:]*$""")


def _is_word(v):
    """W: after trailing punctuation is removed, one word of letters and underscores (30 or fewer, no digit)."""
    return bool(WORD_VALUE.match(VALUE_TAIL.sub("", v.strip())))


def _password_family(name):
    words = _words(name)[1]
    return bool(words & (PASSWORD_WORDS | PASS_NAMES)) or any(w.endswith(PASS_ENDINGS) for w in words)


def _ends_in_password(name):
    """The last word of the name is a password word: DB_HOST_PASSWORD, mail_smtppassword, SMTP_PASS."""
    last = re.split(r"[^a-z0-9]+", _words(name)[0].rstrip("_.-"))[-1]
    return last in PASS_NAMES or last.endswith(PASS_ENDINGS)


def _whole_word(v):
    """A secret word stands in v the way people write one: token, Token, TOKEN, passWord. Each piece has three letters or more, and a
    word of three letters in a value with digits stands alone: DB1_PWD is a name, XPWD4K9 is not."""
    return any((len(m.group(0)) > 3 or not HAS_DIGIT.search(v) or not re.search(r"[A-Za-z0-9]$", v[:m.start()]) and not re.match(r"[A-Za-z0-9]", v[m.end():]))
               and all(len(piece) >= 3 for piece in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[A-Z]", m.group(0)))
               for m in VALUE_SECRET_WORDS.finditer(v))


def _label_like(v):
    """userPassword, access_token, DB_PASSWORD. Not random letters that happen to hold "pwd": there its letters change case (pWd)."""
    return _whole_word(v) and not _jumbled(v) and bool((len(v) <= 40 and IDENT_VALUE.match(v)) or ENV_NAME_VALUE.match(v))

STOPWORDS = {"true", "false", "null", "none", "nil", "undefined", "yes", "no", "required", "optional", "string",
             "hidden", "masked", "redacted", "unset", "empty", "default", "value", "example", "changeme"}
NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
DOTTED = re.compile(r"^[A-Za-z_]\w*(?:\??\.[A-Za-z_]\w*)+!?$")     # also data?.session?.access_token  process.env.X!
FILLER = re.compile(r"^[*xX•.\-_#]+$")
# Anywhere in a line. A bare value runs to the next whitespace or quote (so ; & | ( ) [ ] do not end it).
# A command-line flag (--password=VALUE, -x=VALUE) may start the name after line start, whitespace or a quote.
FIELD = re.compile(r"""(?:(?<![\w.$-])|(?<=\d-)(?=\\?["'])|(?P<dash>(?<![^\s"'])-{1,2}(?=[A-Za-z_])))
                       (?P<q>\\?["']?)(?P<name>[A-Za-z_][\w.-]{0,80})(?P=q)(?P<sep>[ \t]*(?:(?:\|\||\?\?|[:?+])?=|:)[ \t]*)
                       (?![=~>])(?P<val>\\"(?:(?!\\").)*(?:\\"|$)|"(?:[^"\\\n]|\\.)*(?:"|$)|'[^'\n]*(?:'|$)|(?:<redacted:[^<>\n]{0,120}>|[^\s"'\\]|\\(?!["']))+)""", re.X | re.M)
# The same up to the value. A name that is not secret gives up only itself, never what follows it: in c.yml:12:password: "v" the
# file's name would otherwise swallow the field.
FIELD_NAME = re.compile(r"""(?:(?<![\w.$-])|(?<=\d-)(?=\\?["'])|(?<![^\s"'])-{1,2}(?=[A-Za-z_]))
                            (?P<q>\\?["']?)(?P<name>[A-Za-z_][\w.-]{0,80})(?P=q)[ \t]*(?:(?:\|\||\?\?|[:?+])?=|:)[ \t]*(?![=~>])""", re.X)
# A pair that starts the line (after spaces, export / declare -x / set / a YAML "- "): a bare value runs to end of line.
LINE_FIELD = re.compile(r"""^(?P<lead>(?:[ \t]*(?:[\w./@-]{1,200}[:-])?\d{1,7}[:\t-])?[ \t]*(?:(?:-|export|declare[ \t]+-x|set)[ \t]+)*)(?P<q>\\?["']?)
                            (?P<name>[A-Za-z_][\w.-]{0,80})(?P=q)(?P<sep>[ \t]*(?:(?:\|\||\?\?|[:?+])?=|:)[ \t]*)
                            (?![=~>])(?P<val>[^\s"'\\][^\n\r]*)""", re.X | re.M)
JSX_EXPR = re.compile(r"^\{[A-Za-z_]+(?:\??\.[A-Za-z_]+)*\}[,;]?$")     # onToken={onToken}  colorToken={s.colorToken}: no digit
CODE_CALL = re.compile(r"^[\w.]+[(\[]")       # token = get_token()   password = os.environ["X"]: code, not a value
VALUE_TAIL = re.compile(r"[,;)}\]:>]+$")        # punctuation after a bare value ("password": null, string):) is not part of it
# W: one word of letters and underscores, 30 characters or fewer, no digit (a type name, a variable, a plain word).
# The one digit-bearing exception is a typed-array class (sharedSecret: Uint8Array,), a type name that cannot be a value.
WORD_VALUE = re.compile(r"^(?:[A-Za-z_]{1,30}|(?:Big)?(?:Uint|Int|Float)(?:8|16|32|64)(?:Clamped)?Array)$")
ENV_FIELD_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
PASSWORD_WORDS = {"password", "passwd", "pwd", "passphrase", "pass"}
# {"name": "JWT_SECRET", "value": "..."}  (also "key"/"value", either order); plain and backslash-escaped quotes.
PAIR_RES = []
for _q, _in in (('"', r'(?:[^"\\\n]|\\.)*'), ('\\\\"', r'(?:[^"\\\n]|\\\\\\"|\\\\)*')):
    _name = r'%s(?:\w{0,20}_|config)?(?:name|key)%s\s*:\s*%s(?P<n>[^"\\\n]{1,80})%s' % (_q, _q, _q, _q)
    _value = r'%s(?:\w{0,20}_|config)?value%s\s*:\s*%s(?P<v>%s)%s' % (_q, _q, _q, _in, _q)
    PAIR_RES.append(re.compile(_name + r'\s*,\s*' + _value))
    PAIR_RES.append(re.compile(_value + r'\s*,\s*' + _name))
# The same two fields anywhere in one object, in any order: {"Name": "N", "Type": "String", "Value": "v"}, in JSON, Python, JavaScript, HCL.
_SIDE = r"(?:\w{0,20}_|config|parameter|option|setting|variable|param|env|meta|property|field|attribute)?"
_SIDES = (r"(?<![\w.$-])(?P<kq>\\?[\"']?)(?P<key>" + _SIDE + r"(?:(?P<named>name|key)|value))(?P=kq)\s{0,40}[:=]\s{0,40}"
          r"(?:(?P<vq>\\?[\"'])(?P<val>(?:(?!(?P=vq))(?:\\.|[^\\\n]))*)(?:(?P=vq)|$)|(?P<num>\d{6,40})\b)")
SIDE = re.compile(_SIDES, re.I | re.M)
VALUE_LIST = re.compile(r"(?<![\w.$-])(?P<kq>\\?[\"']?)" + _SIDE + r"values?(?P=kq)\s{0,40}(?:=>|[:=])\s{0,40}\[", re.I)
SIDE_STEP = re.compile(_SIDES + r"|(?P<open>[\[{(])|(?P<close>[\]})])|(?P<item>\n[ \t]*-[ \t])|(?P<sq>\\?[\"'])(?:(?!(?P=sq))(?:\\.|[^\\\n]))*(?:(?P=sq)|$)", re.I | re.M)
HAS_DIGIT = re.compile(r"\d")


def _words(name):
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    return snake, set(w for w in re.split(r"[^a-z0-9]+", snake) if w)


def secret_name(name):
    """(is_secret, bare_key) for a field name."""
    snake, words = _words(name)
    if "env." in snake:                  # process.env.API_KEY: the setting is what stands after env.
        name = re.split(r"(?i)(?:^|\.)env\.", name)[-1] or name
        snake, words = _words(name)
    if snake == "key":
        return True, True
    if snake == "salt":
        return True, False
    if _ends_in_password(name):          # DB_HOST_PASSWORD: "host" does not make it a host
        return True, False
    if words & NAME_SKIP_WORDS:
        return False, False
    if any(p in snake for p in SECRET_NAME_PARTS) or SECRET_KEY_COMPOUND.search(snake):
        return True, False
    return False, False


def _jumbled(v, name=""):
    """Letters only, both cases, changing case every two or three letters: EkvLlsdImuwUsMgGq. No camelCase name does that.
    Beside a name that says password (name) one capital after the first letter is enough, from 8 letters on."""
    if not (v.isascii() and v.isalpha()) or v.islower() or v.isupper():
        return False
    if name and _password_family(name):
        return len(v) >= 8 and not v[1:].islower()
    return len(v) >= 12 and len(v) / len(re.findall(r"[A-Z]?[a-z]+|[A-Z]", v)) < 3.5


def _mixed_up(v):
    """qT4x.Z_m9Lw: dots and underscores, yet no name in code. Both cases, a change of case or a digit about every second letter, and
    no piece of three letters or more that is all small letters (cfg.dbPass1, process.env.X are code)."""
    core = re.sub(r"[\W_]", "", v)
    if len(core) < 8 or core.islower() or core.isupper() or not core.isascii() or re.search(r"\s", v):
        return False
    if re.search(r"(?<![A-Za-z0-9])[a-z]{3,}(?![A-Za-z0-9])", v.replace("_", ".")):
        return False
    return len(core) / len(re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[A-Z]|\d+", core)) < 3


def _random_looking(v):
    return _jumbled(v) or len(v) >= 20 and not re.search(r"\s", v) and bool(HAS_DIGIT.search(v)) and bool(re.search(r"[A-Za-z]", v))


# Digits that stand inside ordinary names of code: sha256, base64, oauth2, k8s.
TECH_WORD = re.compile(r"(?i:sha\d{1,3}|base\d\d|b64|utf\d{1,2}|oauth\d|k8s|(?<![a-z])(?:s3|ec2|v\d)|x509|ed25519|[rhe]s\d{3}|p256|md5|u?int\d{1,2}|float\d\d|"
                       r"argon2(?:id?)?|pbkdf2|bcrypt|http2|ipv[46]|i18n|l10n|a11y|e2e)")
CODE_QUOTED = re.compile(r"\"(?:[^\"\\\n]|\\.)*(?:\"|$)|'[^'\n]*(?:'|$)")


def _random_atom(w):
    """One run of letters and digits that nobody would write as a name in code: x4Kq9b, EkvLlsdImu, ummer2024. Not getApiKey, sha256, user2."""
    left = TECH_WORD.sub("", w) if HAS_DIGIT.search(w) else w
    if re.search(r"\d[A-Za-z]", left) and re.search(r"[A-Za-z]", left) and len(left) >= 4 or re.search(r"[A-Za-z]\d{3,}$", left):
        return True
    letters = left.rstrip("0123456789")
    if len(letters) < 8 or letters.islower() or letters.isupper():
        return False
    pieces = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[A-Z]", letters)
    return sum(len(p) < 3 for p in pieces) * 5 >= len(pieces) * 2 or len(letters) < 3 * len(pieces) or len(left) > len(letters)      # loadApiKey2 goes too: hiding a name costs nothing


def _odd(v):
    """v has the first characters of code (get(, $x, %s, <x>, {{ x) yet holds what no code holds: a random run of letters and digits, a
    sign code does not use there, or a bracket that never closes round a piece with a digit in it. Quoted text is not looked at."""
    v = CODE_QUOTED.sub('""', v)
    if any(_random_atom(w) for w in re.findall(r"[A-Za-z0-9]+", v)):
        return True
    if re.search(r"(?<=\w)[!#^~@?%$](?=\w)", v) and HAS_DIGIT.search(v):
        return True
    if HAS_DIGIT.search(v) and re.match(r"%(?![^%]*%|[-+ #0]*\d*(?:\.\d+)?[a-z]\b)|<(?![^>]*>)|\{\{(?!.*\}\})", v) and not re.search(r"\s", v):
        return True
    opened = CODE_CALL.match(v)
    return bool(opened and not re.search(r"[)\]]", v) and not re.search(r"[\s,\"]", v[opened.end():]) and HAS_DIGIT.search(v[opened.end():]))


PLACEHOLDER = re.compile(r"^(?:\$\{\{?[^}]*\}\}?|\{\{.*\}\}|\$\([^)]*\)|%[sdr]|%\(\w+\)s)$")      # ${VAR}  {{ var }}  $(cat f)


PLACEHOLDER_NAME = re.compile(r"^(?::([\w.]+)|<([^<>]+)>|%([\w.]+)%|\$([\w.]+)|@([\w.]+)@|\{\$?([\w.]+)\})$")   # not MyPass@


def _placeholder(v):
    """v stands for a value that is filled in later, wherever it is written: ${VAR}, {{ var }}, %s, :password, <password>."""
    if PLACEHOLDER.match(v):
        return True
    m = PLACEHOLDER_NAME.match(v)
    core = m.group(m.lastindex) if m else ""
    return bool(VALUE_SECRET_WORDS.search(core) and _label_like(core))


MASK_START = "<redacted:"


def _before_mask(v):
    """An earlier pass may have masked a part of this value ("V1,key,V2": the second half reads as a table row). What stands
    before that mask is still a value and is judged on its own; "" when the mask is all there is, or only Bearer precedes it."""
    i = v.find(MASK_START)
    if i < 0:
        return v
    head = v[:i].strip()
    return "" if HDR_SCHEME.fullmatch(head + " ") else head


def literal_secret(value, bare_key=False, as_written=False):
    """True when value (quotes already removed) looks like a literal to mask, not a number, reference or label."""
    v = _before_mask(value.strip())
    if len(v) < 3 or NUMBER.match(v) or v.lower() in STOPWORDS or FILLER.match(v):
        return False
    if EMPTY_BRACKETS.match(v):      # (), {}, [], "", (),  : fewer than 3 letters or digits and only brackets / quotes
        return False
    if "redacted" in v.lower():
        return False
    if as_written:                   # 'v' or "name": "v": no shell and no template reads it, so $ecret9 is the value itself
        if _placeholder(v):
            return False
    elif v.startswith(("$", "%", "<", "{{")) and not _odd(v) or (v.startswith("@") or DOTTED.match(v)) and not _mixed_up(v):
        return False
    if VALUE_SECRET_WORDS.search(v) and _label_like(v):
        return False
    if bare_key and not _random_looking(v):
        return False
    return True


def _all_digits(name, v):
    """A password of digits only: six digits or more under a name that ends in a password word."""
    return _ends_in_password(name) and bool(re.fullmatch(r"\d{6,}", str(v).strip()))


CODE_KEYWORD = re.compile(r"^(?:await|new|async|function|lambda|yield|typeof|not|return)\s")   # token = await getToken()
CODE_OPERATOR = re.compile(r"^(?P<first>[A-Za-z_][\w.]*)\s+(?P<op>or|and|if|as|in|is|\|\||&&|\?\?|\?|\+)(?:\s|$)")   # a or b
# What may precede a line-start pair. No line number here on purpose: after "12:" a value is never excused as code.
LEAD_ONLY = re.compile(r"^[ \t]*(?:(?:-|export|declare[ \t]+-x|set)[ \t]+)*$")
# "PASS: test_one"  "pass: 12 of 12": a test runner's word, not a field. A count, a test's name or path, and after an upper-case
# PASS also a phrase of plain words. Anything else after pass: is a password.
VERDICT_NAME = re.compile(r"^(?:PASS|Pass|pass)$")
VERDICT_COUNT = re.compile(r"^\d{1,6}(?:\s*(?:/|of|tests?|passed|checks?|cases?|ok)\b.*|\s*/\s*\d+.*)?$", re.I)
VERDICT_TALLY = re.compile(r"^\d{1,5}(?:/\d{1,5})?(?:[;,)\s]+[A-Za-z_]{1,20}[=:][ ]?\d{1,5}(?:/\d{1,5})?)*[;,)}\s]*$")      # pass=0; fail=0
VERDICT_TEST = re.compile(r"^(?:[\w.-]+/)*(?:test|spec)s?[_./:-][\w./:\[\]-]*(?:\s.*)?$|^(?:[\w.-]+/)+[\w.-]+\.\w{1,4}(?:[:\s].*)?$"
                          r"|^\S+\.(?:test|spec)\.\w{1,4}(?:[:\s].*)?$|^\S+_test\.\w{1,4}(?:[:\s].*)?$")


def _mixed(word):
    """One word that no sentence holds: letters with digits, or a sign inside it (Zz9, a!b), its own punctuation aside."""
    w = word.strip("()[]{}.,;:!?\"'`")
    return bool((HAS_DIGIT.search(w) and re.search(r"[A-Za-z]", w)) or re.search(r"[^\w.\-/:'\u2019]", w))


def _colon(sep):
    """name: value, and not name := value, which is an assignment."""
    return ":" in sep and "=" not in sep


TESTS_PASS = re.compile(r"(?i)\b(?:tests?|suites?|checks?|specs?|builds?)[ ]+$")      # All tests pass: `pnpm test`


# FR-011/012, SC-001/SC-002, LCP-1.2s, WCAG2.1AA, v2-beta, Node18: what stands beside a verdict in a table of checks. Only the whole of a value counts.
CHECK_ID = re.compile(r"(?P<id>[A-Z]{1,8})-\d{1,4}(?:[/,](?:(?P=id)-)?\d{1,4}){0,4}|(?:LCP|FCP|CLS|INP|TBT|TTFB)-\d{1,3}(?:\.\d{1,3})?(?:ms|s)?"
                      r"|WCAG-?\d\.\d(?:A{1,3})?|v\d{1,3}(?:\.\d{1,3}){0,2}-(?:alpha|beta|rc|dev|pre|preview|next|canary|nightly|stable|latest)")
PRODUCT = re.compile(r"(?:Node(?:JS)?|OAuth|Postgre(?:s|SQL)|Python|PHP|Java|Vue|React|Next|MySQL|MariaDB|Debian|Ubuntu|Drupal)-?\d{1,2}(?:\.\d{1,2}){0,2}(?:Client|Server)?")


def _random_token(v):
    """One word that is no verdict, ticket (FR-011), version or short commit: beside PASS it is a password after all."""
    v = v.strip("`\"',;} ")
    if CHECK_ID.fullmatch(v) or PRODUCT.fullmatch(v) or re.search(r"\s", v) or re.fullmatch(r"[A-Za-z]{1,8}-\d{1,6}|v?\d+(?:\.\d+)+(?:-[a-z]{1,6}\.?\d{0,3})?|[0-9a-f]{7,12}", v):
        return False
    return len(v) >= 6 and (_mixed(v) or _jumbled(v) or _mixed_up(v))


def _verdict_line(name, sep, value):
    v = value.strip()
    if not VERDICT_NAME.match(name):
        return False
    if VERDICT_TALLY.match(v):
        return True
    if not _colon(sep) or v[:1] in ("\"", "'", "\\"):
        return False
    if VERDICT_COUNT.match(v) or VERDICT_TEST.match(v):
        return True
    words = v.split()
    return name.isupper() and len(words) > 1 and not any(_mixed(w) for w in words)


REST_OF_LINE = re.compile(r"[^\n\r]{0,4000}")      # enough to tell code from a value; a longer copy per field would hang on a long line
# Type annotations:  name: str | None = None    name: Optional[str]    name: str = "value"
TYPE_ATOM = r"[A-Za-z_][\w.]*(?:\[[^\]\n]*\])?"
TYPE_UNION = TYPE_ATOM + r"(?:[ \t]*\|[ \t]*" + TYPE_ATOM + r")*"
ANNOT_ASSIGN = re.compile(r"^(?P<t>" + TYPE_UNION + r")[ \t]+=[ \t]+(?P<rest>\S.*)$")
ANNOT_TYPE = re.compile(r"^" + TYPE_UNION + r"[ \t]*[;,]?$")
QUOTED = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'")
TYPE_WORDS = {"str", "int", "bool", "bytes", "float", "string", "number", "boolean", "any", "object", "unknown",
              "never", "void", "None", "Optional", "SecretStr"}
NULL_WORDS = {"null", "undefined", "Union", "Literal", "Any"}
FIRST_WORD = re.compile(r"^(\w+)(?![\w.-])")


def _code_operator(rest, field_name="", sep="", quoted_name=False):
    """rest reads as code: cfg.token or env_token. Not when the first word holds a digit (V8x or W: a value that happens to hold
    " or "), not in NAME=... (a settings line), and not after an unquoted name: (YAML; code has no English operator there)."""
    m = CODE_OPERATOR.match(rest)
    if not m or _jumbled(m.group("first")):
        return False
    if HAS_DIGIT.search(m.group("first")) and not DOTTED.match(m.group("first")):
        return False
    if sep == "=" and ENV_FIELD_NAME.match(field_name):
        return False
    return not (_colon(sep) and not quoted_name and m.group("op") in ("or", "and", "if", "in", "is"))


SALT_TYPE = re.compile(r"^(?:string|bytes|str|Buffer|BufferSource|ArrayBuffer|(?:Big)?(?:Uint|Int)(?:8|16|32|64)Array)$")
_PAIR = r"[A-Za-z_]+[ \t]*:[ \t]*(?:\d{1,7}|[A-Za-z_]+(?:\.[A-Za-z_]+)+|(?:Big)?(?:Uint|Int)(?:8|16|32|64)Array|Buffer|bytes|string|number|[\"'](?:SHA-?\d{1,3}|PBKDF2|HKDF|AES-(?:GCM|CBC))[\"'])"
SALT_BESIDE = re.compile(_PAIR + r"(?:[ \t]*[,;)}][ \t,;)}]*" + _PAIR + r")*[ \t,;)}]*")     # iterations: 100000, iv: keyPair.iv
SALT_CODE = re.compile(r"(?P<core>[A-Za-z_][\w.]*)[ \t]*(?:[,;)}]|//|$)")


def _salt_variable(name, value):
    """salt: saltBase64,   encryption_salt: keyPair.salt,   a variable or a type, not a salt. A plain word is taken for a salt, and
    so is a value that goes on after the comma: what follows could be the salt."""
    m = SALT_CODE.match(value.strip())
    if not m or not _words(name)[0].endswith("salt") or name.isupper():
        return False
    after = value.strip()[m.end("core"):].lstrip(" \t,;)}]")
    note = re.match(r"(?://|#|/\*)[ \t]*(?:[A-Z]?[a-z]+\d{0,2}|\d{1,3})[ \t-]", after)      # // Base64-encoded
    if re.search(r"\w", after) and not note and not SALT_BESIDE.fullmatch(after) or any(_random_atom(w) for w in re.findall(r"\w+", after)):
        return False
    core = m.group("core")
    if SALT_TYPE.match(core):
        return True
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", TECH_WORD.sub("", core))
    return (re.search(r"(?i:salt)(?![a-z])", core) is not None and not HAS_DIGIT.search(re.sub(r"(?i)(?<=salt)\d$", "", TECH_WORD.sub("", core)))
            and len(parts) <= 5 and all(len(p) <= 9 for p in parts) and not any(_jumbled(a) for a in core.split(".")))


# { pass: 'text-success', fail: 'text-danger' }: the colours and words of a test's outcome.
OUTCOME = re.compile(r"(?<![\w-])[\"']?(?i:fail|failed|warn|warning|skip|skipped)[\"']?[ \t]*:")


def _outcome(name, value, line):
    return bool(VERDICT_NAME.match(name) and re.fullmatch(r"[A-Za-z]+(?:[ _:/-][A-Za-z]+)*", value) and OUTCOME.search(line)
                and not any(_jumbled(w) for w in re.split(r"[ _:/-]", value)))


def _bare_is_secret(value, bare_key, field_name="", sep="", quoted_name=False):
    """A bare (unquoted) value: code like get_token(), os.environ["X"], await getToken() or cfg.token or env is left
    alone; trailing , ; ) } ] are not judged as part of the value."""
    if (CODE_CALL.match(value) and not _odd(value) or CODE_KEYWORD.match(value) or JSX_EXPR.match(value)
            or _code_operator(value, field_name, sep, quoted_name)):
        return False
    return literal_secret(VALUE_TAIL.sub("", value), bare_key)


def _typeish(t):
    """t reads as a type: no part of it holds a digit (Uint8Array aside), and a union names at least one known type."""
    atoms = re.findall(r"[A-Za-z_][\w.]*", t)
    if any((HAS_DIGIT.search(a) and not WORD_VALUE.match(a)) or _jumbled(a) for a in atoms):
        return False
    return "|" not in t or any(a in TYPE_WORDS or a in NULL_WORDS for a in atoms)


def _annotation(val, bare_key, label, as_written=False):
    """For a line-start 'name: <val>' with a colon: None when val is not a type annotation, else val with only the
    assigned literal masked (the type and its quotes stay). Equal to val when nothing needed masking."""
    m = ANNOT_ASSIGN.match(val)
    if m and _typeish(m.group("t")):
        rest, start = m.group("rest"), m.start("rest")
        q = QUOTED.match(rest)
        if q:
            if not literal_secret(q.group(0)[1:-1], bare_key, as_written):
                return val
            new = rest[0] + _mask(label) + rest[0] + rest[q.end():]
        else:
            stripped = rest.rstrip()
            if not _bare_is_secret(stripped, bare_key):
                return val
            new = _mask(label) + rest[len(stripped):]
        return val[:start] + new
    first = FIRST_WORD.match(val)
    if ((ANNOT_TYPE.match(val.rstrip()) and ("|" in val or "[" in val) and _typeish(val))
            or (first and first.group(1) in TYPE_WORDS)):
        glued = re.match(r"\w+[,;)}\]]+(?=\w)(\S+)", val)            # string,Zz9V: the value goes on
        return None if glued and any(map(_random_atom, re.findall(r"\w+", glued.group(1)))) else val
    return None


# ---- settings-file shapes (23 Dec 2026)
NAME_HINT = re.compile(r"pass|pwd|pw\b|secret|token|key|salt|psk|salt|masterauth|identified|curl|login|mysql|mariadb|redis-cli|user(?:add|mod)|7z|zip|ldap|smbclient|rpcclient|\bnet\b|\bhttps?[ ]|\bxh\b|:(?:5432|5433|6432|3306|\*):", re.I)
_HINTED = r"(?=[\w.:$-]{0,80}?(?i:pass|pwd|pw|secret|token|key|salt|psk|masterauth))"
_NAME = _HINTED + r"(?P<name>[A-Za-z_][\w.:-]{0,80})"
_Q = r"\\?[\"']"
# How a tool prints a line: file:12:  file-12-  12<tab>  or file: alone, a diff's + or -, spaces. No two parts can match the same spaces.
_LEAD = r"(?:[^\S\n]*(?:[\w./@-]{1,200}[:-](?:\d{1,7}[:\t-])?[+-]?|\d{1,7}[:\t-][+-]?|[+-]))?[^\S\n]*"
# A quoted value: to its closing quote, or to the end of the line when the text was cut before the quote.
_QVAL = r"(?P<vq>" + _Q + r")(?P<val>(?:(?!(?P=vq))(?:\\.|[^\\\n]))*)"
_QNAME = r"(?P<nq>" + _Q + r")" + _NAME + r"(?P=nq)"
QUOTED_SHAPES = [
    re.compile(_QNAME + r"\s*[:=]\s*\{[^{}\n]{0,400}?" + _Q + r"(?i:value|default|plaintext)" + _Q + r"\s*:\s*" + _QVAL),       # "name": {"type": "string", "value": "v"}
    re.compile(_QNAME + r"\s*=>\s*(?:\[|array\()[^\[\]()]{0,400}?" + _Q + r"(?i:value|default|plaintext)" + _Q + r"\s*=>\s*" + _QVAL),               # 'name' => ['value' => 'v']
    re.compile(r"\bs:\d{1,6}:(?P<nq>" + _Q + r")" + _NAME + r"(?P=nq);s:\d{1,6}:(?P<vq>" + _Q + r")(?P<val>(?:(?!(?P=vq)[;}])[^\n])*)"),      # s:4:"pass";s:9:"v";
    re.compile(r"(?:" + _QNAME + r"|(?<![\w$.-]):?" + _NAME.replace("?P<name>", "?P<name2>") + r")\s*=>\s*" + _QVAL),   # 'name' => 'v'
    re.compile(r"\b(?i:define|putenv|setenv|set|add|config|ini_set)\w*\(\s*" + _QNAME + r"\s*,\s*" + _QVAL),             # define('N', 'v')
    re.compile(r"\[\s*(?P<nq>(?:" + _Q + r")?)" + _NAME + r"(?P=nq)\s*\]\s*=(?![=>])\s*" + _QVAL),                        # $a['name'] = 'v'
    re.compile(_QNAME + r"\s*(?:=>|,)\s*(?:getenv|env|\$_ENV|\$_SERVER)\b[^\n;]{0,120}?(?:\?:|\?\?)\s*" + _QVAL),              # 'name' => getenv('N') ?: 'v'
    re.compile(r"\$(?:[A-Za-z_]\w*->)?" + _NAME + r"\s*=(?![=>])\s*(?:getenv\b[^\n;]{0,120}?(?:\?:|\?\?)\s*)?" + _QVAL),                                             # $name = 'v'
    re.compile(r"(?<![\w$.-])" + _NAME + r"[ \t]*=[ \t]*(?:\(|\\)[ \t]*\r?\n" + _LEAD + _QVAL),                              # p = (  then "v" on the next line
    re.compile(r"\b(?i:key|name|id|property)=(?P<nq>" + _Q + r")" + _NAME + r"(?P=nq)[^<>\n]{0,200}?\b(?i:value)=" + _QVAL),     # key="N" value="v"
]
OR_ELSE = re.compile(r"(?:\|\||\?\?|\?:|\bor\b)[ \t]*" + _QVAL)                      # password = env.X || "v"
# the setting whose fallback this is, right before the ||:  process.env.X   env["X"]   os.environ.get('X')   cfg.dbPassword
ENV_BEFORE = re.compile(r"(?P<env>\b_?(?:env|ENV|environ|SERVER)(?:\??\.|\??\.?\[[ ]*" + _Q + r")|\b(?:getenv|env|get)\([ ]*" + _Q + r")?(?<![\w$-])" + _NAME.replace(".:-]", "-]") + r"(?:" + _Q + r"[ ]*[\])])?!?[ \t]*$")
NAME_BEFORE = re.compile(r"(?<![\w$.-])" + _NAME + r"[ \t]*(?::=|[:=])(?![=>])[^;]*$")
VALUE_THEN_KEY = re.compile(r"\bvalue=" + _QVAL + r"(?P=vq)[^<>\n]{0,200}?\b(?:key|name|id|property)=(?P<nq>" + _Q + r")" + _NAME + r"(?P=nq)")
QUOTED_PAIR = re.compile(r"(?P<nq>" + _Q + r")(?P<dash>-{0,2})" + _NAME + r"(?P=nq)[ \t]*,\s*" + _QVAL)      # "name", "v"   ["--password", "v"]
_TXT = r"(?:<redacted:[^<>\n]{0,120}>|[^<\n])"     # the text of an element, an earlier mask in it included
_GT = r"(?<!=)>"          # the end of a tag, not the arrow in onChange={e => ...}
XML_FIELD = re.compile(r"(?P<lead>^" + _LEAD + r")?<(?!redacted:)" + _NAME + r"(?:\s[^<>]{0,400})?" + _GT +
                       r"(?:<!\[CDATA\[)?(?P<val>" + _TXT + r"{1,4000})(?P<end>\]\]>|<\\?/|$)", re.M)
XML_NAMED = re.compile(r"<\w[^<>\n]{0,200}?\b(?i:name|key)=(?P<nq>[\"'])" + _NAME + r"(?P=nq)[^<>\n]{0,200}" + _GT + r"(?P<val>" + _TXT + r"{1,4000})(?=<|$)", re.M)
XML_INSIDE = re.compile(r"<\w[^<>\n]{0,200}?\b(?i:name|key)=(?P<nq>[\"'])" + _NAME + r"(?P=nq)[^<>\n]{0,200}(?<!/)" + _GT + r"(?:\s*|[ \t]*\r?\n" + _LEAD + r")<(?:value|string)(?:\s[^<>\n]{0,200})?>(?P<val>" + _TXT + r"{1,4000})(?=<|$)", re.M)
XML_SIBLING = re.compile(r"<(?:name|key)>\s*" + _NAME + r"\s*</(?:name|key)>(?:\s*|[ \t]*\r?\n" + _LEAD + r")<(?:value|string)(?:\s[^<>\n]{0,200})?>(?P<val>" + _TXT + r"{1,4000})(?=<|$)", re.M)
# mysql's \G output:  option_name: smtp_password / option_value: v
_ITEM = r"^" + _LEAD + r"(?:-[ \t]+)?[\"']?(?:\w{0,20}_|config)?"
_IS = r"[\"']?[ \t]{0,40}[:=|][ \t]*"           # name: v   name = v   psql -x: name | v
_NOTE = r"(?:[ \t]{1,40}#[^\n]{0,400})?"             # DB_PASSWORD  # the main one
ROW_BY_ROW = re.compile(_ITEM + r"(?:name|key)" + _IS + r"(?P<nq>[\"']?)" + _NAME + r"(?P=nq)[ \t]{0,40},?" + _NOTE + r"[ \t]{0,40}\r?\n(?:" + _LEAD +
                        r"(?:#[^\n]*\n|(?!(?:\w{0,20}_|config)?(?:name|key|value)\b)[\"']?\w{1,60}" + _IS + r"[^\n]*\n)){0,4}?" + _ITEM[1:] + r"value" + _IS + r"(?P<val>\S[^\n]*)", re.M | re.I)
ROW_NAME = re.compile(_ITEM + r"(?:name|key)" + _IS + r"(?P<nq>[\"']?)" + _NAME + r"(?P=nq)[ \t]{0,40},?" + _NOTE + r"[ \t]{0,40}\r?$", re.M | re.I)
ROW_END = re.compile(r"^" + _LEAD + r"(?:-[ \t]|[\"']?(?:\w{0,20}_|config)?(?:name|key)\b|\r?$|-\[)", re.I)      # the next item starts here
# password: |   or   password:   with the value below it, past blank lines and comments. After | or > every deeper line is value.
NAME_ALONE = re.compile(r"^(?P<lead>" + _LEAD + r")(?:-[ \t]+|(?:variable|output|resource|secret)[ ]+)?(?P<nq>[\"']?)" + _NAME + r"(?P=nq)(?:[ \t]{0,9}(?:[:=]?[ \t]{0,9}(?=\{)|=>[ \t]{0,9}(?=\[|array\())(?P<brace>\{|\[|array\()[ \t]{0,40}|:[ \t]{0,40}(?P<block>[|>][+-]?\d?[+-]?[ \t]{0,40})?)(?:[ \t]#[^\n]*)?\r?$", re.M)
LINE_LEAD = re.compile(r"^" + _LEAD)
NOT_A_VALUE = re.compile(r"[\w.\"'-]{1,80}:(?:\s|$)")                    # a "key: x" of its own
VALUE_LINE = re.compile(r"(?P<q>[\"']?)(?i:value|plaintext|plain|default|data|content|current)(?P=q)[ \t]*(?:=>|[:=])[ \t]*(?P<v>\S.*|$)")     # db_password:  then  value: v
OPENS_BLOCK = re.compile(r"(?:[|>][+-]?\d?[+-]?|<<[-~]?[\"']?(?P<stop>\w+)[\"']?|(?P<quotes>\"\"\"|''\')|)(?:[ \t]+#.*)?$")      # value: |   value: <<EOF
COMMENTED_OPEN = re.compile(r"[:=][ \t]{0,40}(?:[|>](?:[+-]?\d[+-]?)?[+-]?(?:[ \t]{1,40}#[^\n]*)?|(?<=[ \t])#[^\n]*)$", re.M)     # password: | # note   |2-   # note
COMMENT_AFTER = re.compile(r"(?P<q>[\"'])(?:(?!(?P=q)).)*(?P=q)(?=[ \t]*[,;]?[ \t]*(?:#|//))|[^\s\"'#]\S*(?=[ \t]+(?:#|//))")
LIST_ITEM = re.compile(r"-[ \t]+")                                      # passwords:  then  - v  on each line


def _line_parts(line, like):
    """(where the text starts, how deep it is indented). A grep or cat -n prefix counts only when it looks like the one on the name's
    own line (like), so the first half of a value such as Zz9-abc is never taken for a file name."""
    lead = LINE_LEAD.match(line).group(0)
    prefix = lead.rstrip(" ")
    if not prefix.strip() or re.sub(r"\d+", "0", prefix).replace(":", "-").strip() != like:
        return len(line) - len(line.lstrip()), len(line) - len(line.lstrip())
    return len(lead), len(lead) - len(prefix)


def _without_comment(v):
    """v up to the comment that follows it on the same line:  V  # note   "V"  // note"""
    m = COMMENT_AFTER.match(v)
    return m.group(0) if m else v


def _below_names(text, judge):
    """judge(name, value) for each line that holds the value of a NAME: on a line above it; the lines it says yes to are masked."""
    masks = {}          # where a masked value starts: (its end, the mask). One line can stand below two names; the first says yes.
    for m in NAME_ALONE.finditer(text):
        if not secret_name(m.group("name").rsplit(":", 1)[-1])[0]:
            continue                    # keycloak.yaml: |   a file kept in a block; the names inside it speak for themselves
        lead, at, gap, items, child = m.group("lead"), m.end() + 1, False, False, None
        prefix = lead.rstrip(" ")
        like, depth = re.sub(r"\d+", "0", prefix).replace(":", "-").strip(), len(lead) - len(prefix)
        name, block = m.group("name").rsplit(":", 1)[-1], None      # block: how deep value: | stands, and the word that ends it
        while at < len(text):
            stop = text.find("\n", at)
            stop = len(text) if stop < 0 else stop
            line = text[at:stop]
            start, deep = _line_parts(line, like)
            v = line[start:].rstrip()
            if block:
                if not v or v != block[1] and (block[1] or deep > block[0]):
                    new = judge(name, v) if v and at + start not in masks and (block[2] or not NOT_A_VALUE.match(v)) else None
                    if new is not None:
                        masks[at + start] = (at + start + len(v), new)
                    at = stop + 1
                    continue
                closed, block = bool(block[1]), None
                if closed:
                    at = stop + 1
                    continue
            item = LIST_ITEM.match(v) if not m.group("block") else None
            if v and (deep < depth or deep == depth and not item) and (m.group("block") or gap or items):
                break
            if items and v and not item:
                break
            if item:
                items, start, v = True, start + item.end(), v[item.end():]
            if v and not item and not items and not m.group("block") and deep > depth and (m.group("brace") or NOT_A_VALUE.match(v)):
                child = deep if child is None else min(child, deep)     # the settings of this name: only value: holds the secret itself
                own = VALUE_LINE.match(v) if deep == child else None
                opens = OPENS_BLOCK.match(own.group("v")) if own else None
                if opens:
                    block = (deep, opens.group("stop") or opens.group("quotes"), bool(own.group("v")))
                elif own and at + start + own.start("v") not in masks:
                    new = judge(name, _without_comment(own.group("v")))
                    if new is not None:
                        masks[at + start + own.start("v")] = (at + start + own.end("v"), new)
                gap, at = True, stop + 1
                continue
            if (m.group("brace") or child is not None) and v:
                if not v.startswith("#"):
                    break
                at = stop + 1
                continue
            word = v.lstrip("# \t")
            if v.startswith("#") and not m.group("block") and not items:        # a comment, or a value that starts with that sign
                start, v, rest = start + len(v) - len(word), word if not re.search(r"\s", word) else "", True
            else:
                rest = bool(m.group("block") or items)
            if v and (m.group("block") or not NOT_A_VALUE.match(v)) and at + start not in masks:
                new = judge(name, v if m.group("block") else _without_comment(v))
                if new is not None:
                    masks[at + start] = (at + start + len(v), new)
            if v and not rest:
                break
            gap = True
            at = stop + 1
    out, done = [], 0
    for start in sorted(masks):
        out += [text[done:start], masks[start][1]]
        done = masks[start][0]
    return "".join(out) + text[done:] if out else text


def _row_blocks(text, judge):
    """name: DB_PASSWORD   then value: |   then the value on the deeper lines below it."""
    masks = {}
    for m in ROW_BY_ROW.finditer(text):
        if not OPENS_BLOCK.fullmatch(m.group("val").rstrip()) or not secret_name(m.group("name").rsplit(":", 1)[-1])[0]:
            continue
        line = text[text.rfind("\n", 0, m.start("val")) + 1:m.start("val")]
        lead = VALUE_LEAD.match(line + "|")
        prefix = lead.group(0).rstrip(" ") if lead else ""
        like, at = re.sub(r"\d+", "0", prefix).replace(":", "-").strip(), m.end() + 1
        depth = _line_parts(line, like)[1]
        while at < len(text):
            stop = text.find("\n", at)
            stop = len(text) if stop < 0 else stop
            start, deep = _line_parts(text[at:stop], like)
            v = text[at + start:stop].rstrip()
            if v and deep <= depth:
                break
            new = judge(m.group("name").rsplit(":", 1)[-1], v) if v and at + start not in masks else None
            if new is not None:
                masks[at + start] = (at + start + len(v), new)
            at = stop + 1
    for m in ROW_NAME.finditer(text):           # key: DB_PASSWORD   then values:   then  - v  on each line
        name, at, listed, far = m.group("name").rsplit(":", 1)[-1], m.end() + 1, None, 0
        while far < 200 and secret_name(name)[0]:
            stop = text.find("\n", at)
            stop = len(text) if stop < 0 else stop
            line = text[at:stop]
            deep = len(line) - len(line.lstrip())
            if at >= len(text) or listed is None and ROW_END.match(line) and not VALUES_ALONE.match(line):
                break
            if listed is None:
                far += 1
                listed = deep if VALUES_ALONE.match(line) else None
            elif line.strip() and not line.lstrip().startswith("#"):
                item = LIST_ITEM.match(line, deep)
                if not item or deep < listed:
                    break
                new = judge(name, _without_comment(line[item.end():].rstrip())) if at + item.end() not in masks else None
                if new is not None:
                    masks[at + item.end()] = (at + item.end() + len(_without_comment(line[item.end():].rstrip())), new)
            at = stop + 1
    return _spliced(text, masks)


VALUES_ALONE = re.compile(r"[ \t]*[\"']?(?:\w{0,20}_)?values?[\"']?[ \t]*:[ \t]*(?:#[^\n]*)?\r?$", re.I)


# "db_passwords": ["v", "w"]    password => ['v']    "name": "DB_PASSWORD", "value": ["v"]
LIST_OPENS = re.compile(r"(?:(?P<typed>\[\][ ]{1,4})|(?<![\w.$-]))\$?(?P<nq>\\?[\"'`]?)" + _NAME + r"(?P=nq)(?P<sized>\[\d{0,4}\])?(?:[ ]?\])?\s{0,40}(?:=>|[:=])\s{0,40}(?:\[\]\w{1,20}\{|\[|@\(|(?<==)\(|(?<=[sS] = )\(|array\(|(?P<brace>\{)"
                        r"|new(?:[ ]{1,4}Set\(\[|(?:[ ]{1,4}[\w.<>]{1,60})?[ ]{0,4}(?:\[\d{0,4}\]|\(\)|(?<=>))[ ]{0,4}(?:\r?\n[ \t]{0,40})?\{)|(?:[\w.]{1,60}\.)?(?:List|Set|Arrays|ImmutableList|ImmutableSet)\.(?:of|asList)\()")
NEW_LIST = re.compile(r"=\s*new\b[^;{}\n]{0,80}[>\])]\s*$")
SHELL_LIST = re.compile(r"(?:^|\n|;)[ \t]*(?:(?:declare|typeset|local|readonly|export)[ \t]+(?:-\w+[ \t]+){0,3})?\w+\+?=\($")       # PASSWORDS=( v w )
LIST_STEP = re.compile(r"(?P<q>\\?[\"'`])(?P<v>(?:(?!(?P=q))(?:\\.|[^\\\n])){0,4000})(?:(?P=q)|$)(?P<key>\s{0,40}(?:=>|:))?|(?P<open>[\[{(])|(?P<close>[\]})])|(?P<bare>[^\s\"'`,\[\]{}()]{3,4000})", re.M)


NOTE = re.compile(r"(?P<q>\\?[\"'`])(?:(?!(?P=q))(?:\\.|[^\\\n])){0,4000}(?:(?P=q)|$)|(?P<note>(?:^|(?<=[\s,\[{(]))(?:#+|//+)[ \t][^\n]*|/\*[^\n]*?(?:\*/|$))", re.M)
NO_BRACKETS = str.maketrans("[]{}()", "      ")
OPENER_OF = {"]": "[", "}": "{", ")": "("}


def _calm(text, over_lines=True):
    """text with the brackets in its comments blanked, every other character where it was: [  # the old ] list
    over_lines: a /* goes on past the end of its line."""
    if "/*" not in text and "#" not in text and "//" not in text:
        return text
    out, done, at, last = [], 0, 0, text.rfind("*/")
    while True:
        m = NOTE.search(text, at)
        if not m:
            return "".join(out) + text[done:]
        at = max(m.end(), at + 1)
        if not m.group("note"):
            continue
        if over_lines and m.group("note").startswith("/*") and not m.group("note").endswith("*/") and (not m.start() or text[m.start() - 1] in " \t\n,[{("):
            end = text.find("*/", m.end()) if last >= m.end() else -1       # a comment over several lines; one that has not ended yet goes on, but not for ever
            at = end + 2 if 0 <= end < m.end() + 4000 else min(len(text), m.end() + 4000)
        out += [text[done:m.start()], text[m.start():at].translate(NO_BRACKETS)]
        done = at


def _comment_open(calm_of, text):
    """text ends inside a /* comment that has not ended."""
    probe = text + "\n]"
    return "/*" in text and calm_of(probe)[-1] == " "


def _readable(text, at, calm=None):
    """The text to walk the list in that opens right before at: a list that stands in a comment itself is read with the brackets of the comments."""
    calm = _calm(text) if calm is None else calm
    if calm[at - 1] == text[at - 1]:
        return calm
    if _calm(text[text.rfind("\n", 0, at) + 1:at])[-1:] != " ":        # not a comment on its own line, so a /* above it
        return text[:at] + _calm(text[at:], False)                      # which may be no comment at all: ls -d /*
    return text


def _unmatched(text):
    """The brackets in text that have no partner in it, in order: "}{" for the lines   }, {   and nothing for whole objects. text: without its comments."""
    left = []
    for m in LIST_STEP.finditer(text):
        if m.group("open"):
            left.append(m.group("open"))
        elif m.group("close"):
            if left and left[-1] == OPENER_OF[m.group("close")]:
                left.pop()
            else:
                left.append(m.group("close"))
    return "".join(left)


class _Open:
    """The brackets that are open at one point. A closing one ends the nearest of its own kind and what stands inside that; when there is none it ends nothing."""
    def __init__(self, first):
        self.stack, self.held = [], {"[": 0, "{": 0, "(": 0}
        self.open(*first)

    def open(self, ch, what=None):
        self.stack.append((ch, what))
        self.held[ch] += 1

    def close(self, ch):
        """False when the list itself is closed."""
        while self.held[OPENER_OF[ch]]:
            was = self.stack.pop()[0]
            self.held[was] -= 1
            if was == OPENER_OF[ch]:
                break
        return bool(self.stack)


def _in_lists(text, opens, judge):
    """opens: where each list that belongs to a secret name starts, and that name. The values that stand in them are judged: where each starts: (its end, the mask).
    One walk serves a list and the lists inside it, so many of them do not cost more than their length."""
    masks, seen, spent, far = {}, set(), 0, 0
    for at in sorted(opens):
        if at in seen:
            continue
        first = text.rfind("\n", 0, at) + 1
        depth = len(text[first:at]) - len(text[first:at].lstrip())
        held, key, end, reach = _Open((text[at - 1], at)), False, at, 500 if at < far else 4000      # a list that an earlier walk passed over is read again, but not as far
        for m in LIST_STEP.finditer(text, at):
            if m.start() > at + reach:                   # a bracket that nothing closes: past this, only deeper lines still belong to it
                line = text.rfind("\n", 0, m.start()) + 1
                if line > at and m.start() - line <= depth and not m.group("close"):
                    seen.difference_update(x for _, x in held.stack)       # the ones not closed yet get a walk of their own
                    break
            end = m.end()
            if m.group("open"):
                held.open(m.group("open"), end if end in opens else None)
                seen.add(end)
            elif m.group("close"):
                if not held.close(m.group("close")):
                    break
            elif held.stack[-1][1]:
                group, under = "bare" if m.group("bare") else "v", held.stack[-1][1]
                yaml = re.search(r":\s*\[$", text[max(0, under - 50):under]) or SHELL_LIST.search(text[max(0, under - 120):under])            # tokens: [v, w]   not PATTERNS = [a, b]
                if key != ":" and not m.group("key") and m.start(group) not in masks and (group == "v" or yaml and not m.group("bare").startswith("/")):
                    new = judge(opens[under], m.group(group))
                    if new is not None:
                        masks[m.start(group)] = (m.end(group), new)
            key = (m.group("key") or "").strip()    # 'first' => 'v' in a PHP list is a value of the list; "limit": "5" has a name of its own
        spent, far = spent + end - at, max(far, end)
        if spent > 20 * len(text) + 30_000_000:
            raise ValueError("lists nested in a way that cannot be read")
    return masks


def _spliced(text, masks):
    out, done = [], 0
    for start in sorted(masks):
        if start >= done:
            out += [text[done:start], masks[start][1]]
            done = masks[start][0]
    return "".join(out) + text[done:] if out else text


def _lists(text, judge, split=False):
    """split: only the lists whose first values stand on the line that opens them, with more on the next lines."""
    if not LIST_OPENS.search(text) and not VALUE_LIST.search(text):
        return text, 0
    calm = _calm(text)
    if calm == text:
        return _lists_in(text, text, judge, split)
    noted, n = _lists_in(text, text, judge, split, calm)       # the lists that open in a comment; then all others
    calm = _calm(noted)
    for read in (lambda: _calm(noted, False), lambda: _calm(_no_comment_above(noted, calm))):
        other = read()
        if other != calm:                                       # the /* above a list may be no comment at all: ls -d /*
            noted, j = _lists_in(noted, other, judge, split, calm)
            calm, n = _calm(noted) if j else calm, n + j
    rest, k = _lists_in(noted, calm, judge, split)
    return rest, n + k


COMMENT_MARK = re.compile(r"/\*|\*/")


def _no_comment_above(text, calm):
    """text, as long as before, without each /* that hides a list which opens further down: the comments inside that list are still comments."""
    hidden = sorted(m.end() - 1 for by in (LIST_OPENS, VALUE_LIST) for m in by.finditer(text) if calm[m.end() - 1] != text[m.end() - 1])
    out, last, marks = [], 0, []
    steps = iter(COMMENT_MARK.finditer(text))
    m = next(steps, None)
    for at in hidden:
        while m and m.start() < at:
            marks = marks if m.group() == "/*" else []
            if m.group() == "/*":
                marks.append(m.start())
            m = next(steps, None)
        for k in marks:
            out += [text[last:k], "  "]
            last = k + 2
        marks = []
    return "".join(out) + text[last:]


def _lists_in(whole, text, judge, split, calm=None):
    """text: what is walked, as long as whole. calm: only the lists whose bracket is blanked in calm."""
    ends, spent = {}, [0]

    def wanted(m):
        """The list is still open at the end of the line that opens it. One walk from the first list on a line answers for all lists on it."""
        if not split:
            return True
        stop = text.find("\n", m.end())
        if stop < 0 or not text[m.end():stop].strip():
            return stop > 0 and bool(re.search(r"=\($|\[\]\w{1,20}\{$", text[max(0, m.end() - 24):m.end()]))       # PASSWORDS=(   or   Passwords: []string{   alone: the rules for one line would take the bracket for the value
        if stop not in ends:
            held, seen = _Open((text[m.end() - 1], m.end())), {m.end()}
            for step in LIST_STEP.finditer(text, m.end(), stop):
                if step.group("open"):
                    seen.add(step.end())
                    held.open(step.group("open"), step.end())
                elif step.group("close") and not held.close(step.group("close")):
                    held.open("[")              # past the end of the first list: the next ones on this line stand on their own
            ends[stop] = seen, {x for _, x in held.stack}
        seen, still = ends[stop]
        if m.end() in seen:
            return m.end() in still
        spent[0] += stop - m.end()              # it opens inside a text in quotes
        if spent[0] > 20 * len(text) + 30_000_000:
            raise ValueError("lists nested in a way that cannot be read")
        return _list_goes_on(text, m.end(), stop)

    opens = {}
    for m in LIST_OPENS.finditer(text):
        if calm is not None and calm[m.end() - 1] == text[m.end() - 1]:
            continue
        name = m.group("name").rsplit(":", 1)[-1]
        if secret_name(name)[0] and not (m.group("brace") and not m.group("typed") and not m.group("sized")) and wanted(m):       # String[] passwords = {
            opens[m.end()] = name
    for m in VALUE_LIST.finditer(text) if VALUE_WORD.search(text) else ():
        if calm is not None and calm[m.end() - 1] == text[m.end() - 1]:
            continue
        name = _name_beside(text, m) if m.end() not in opens and wanted(m) else None
        if name:
            opens[m.end()] = name
    masks = _in_lists(text, opens, judge) if opens else {}
    return _spliced(whole, masks), len(masks)


def _list_goes_on(text, at, stop=None):
    """Is the list that opens at at still open at the end of text?"""
    held = _Open((text[at - 1],))
    for m in LIST_STEP.finditer(text, at, len(text) if stop is None else stop):
        if m.group("open"):
            held.open(m.group("open"))
        elif m.group("close") and not held.close(m.group("close")):
            return False
    return True


def _name_beside(text, m):
    """The secret name in the same object as the "value": [ that m found: before it or after its list. None: there is none."""
    near = max(0, m.start() - 2000)
    names = [x for x in SIDE.finditer(text, near, m.start()) if x.group("named") and x.group("vq")]
    steps, depth, keys, item = list(SIDE_STEP.finditer(text, names[0].end(), m.start())) if names else [], 0, set(), False
    for first in reversed(names):                   # one walk back from the list, whatever the number of names
        while steps and steps[-1].start() >= first.end():
            step = steps.pop()
            depth += bool(step.group("close")) - bool(step.group("open"))
            if depth < 0:
                break                               # the bracket that opens this object: what stands before it is another one
            if not depth:
                item = item or bool(step.group("item"))
                keys.add(step.group("key"))
        if depth < 0:
            break
        if not depth and first.group("key") not in keys and not (item and not first.group("kq")) and secret_name(first.group("val"))[0]:
            return first.group("val")
    if not m.group("kq"):
        row = None
        for row in ROW_NAME.finditer(text, near, m.start()):
            pass
        between = text[row.end() + 1:m.start()].split("\n") if row else []
        if row and secret_name(row.group("name").rsplit(":", 1)[-1])[0] and len(between) < 7 and not any(ROW_END.match(x) for x in between[:-1]):
            return row.group("name").rsplit(":", 1)[-1]
    depth = 1
    for step in SIDE_STEP.finditer(text, m.end(), min(len(text), m.end() + 2000)):
        depth += bool(step.group("open")) - bool(step.group("close"))
        if depth < 0 or not depth and step.group("item") and not m.group("kq"):
            return None
        if not depth and step.group("named") and step.group("vq"):
            return step.group("val") if secret_name(step.group("val"))[0] else None
    return None


VALUE_LEAD = re.compile(r"^" + _LEAD + r"(?=" + VALUE_LINE.pattern + r")")
OPEN_TAG = re.compile(r"<\w[^<>\n]{0,400}$")


def _open_block(text, last):
    """text is value: | (or value: <<EOF, or value: alone) and last, a line after it, does not end that block."""
    if VALUES_ALONE.match(text) and re.match(r"[ \t]*#", last):
        return True
    if VALUES_ALONE.match(text) and re.match(r"[ \t]*-[ \t]", last):
        return len(last) - len(last.lstrip()) >= len(text) - len(text.lstrip())
    lead = VALUE_LEAD.match(text)
    if not lead:
        return False
    prefix = lead.group(0).rstrip(" ")
    like, depth = re.sub(r"\d+", "0", prefix).replace(":", "-").strip(), len(lead.group(0)) - len(prefix)
    own = VALUE_LINE.match(text[lead.end():].rstrip())
    opens = OPENS_BLOCK.match(own.group("v")) if own else None
    if not opens:
        return False
    word = opens.group("stop") or opens.group("quotes")
    start, deep = _line_parts(last, like)
    v = last[start:].strip()
    return not v or (v != word if word else deep > depth)


def _object_ends(named, text, last):
    """last closes the object that the field named stands in, or starts the next one with the same field. Not when last is indented
    deeper: then it belongs to an object inside this one ("Tags": [ { "Name": "x" } ] between a Name and its Value)."""
    def indent(x):
        return len(x) - len(x.lstrip())
    if re.match(r"[^\[{(]*[\]})]", last):
        return indent(last) < indent(text) or not indent(last)
    again = SIDE.search(last)
    return bool(again and again.group("key") == named.group("key") and not re.search(r"[\[{(]", last[:again.start()]) and indent(last) <= indent(text))


def _side_open(text, last):
    """text holds "Name": "DB_PASSWORD", with its value still to come after last."""
    named = SIDE.search(text)
    return bool(named and named.group("named") and named.group("vq") and secret_name(named.group("val"))[0] and not _object_ends(named, text, last))


def _still_open(text, last, between=""):
    """last, a whole line, comes after the lines in text: can the line after it still hold the value of a NAME: in text? between: the lines that stand between the two."""
    if _side_open(text, last):
        return True                     # "Name": "DB_PASSWORD",   then "Type": "String",   the value may be on the next line
    row = ROW_NAME.search(text)
    if row and secret_name(row.group("name").rsplit(":", 1)[-1])[0] and (not ROW_END.match(last) or VALUES_ALONE.match(last)):
        return True                     # name: DB_PASSWORD   then type: x   then its value
    if OPEN_TAG.search(text) and ">" not in last:
        return True                     # <add key="NAME"  then other attributes, each on a line of its own
    listed = LIST_OPENS.search(text)
    if not listed and NEW_LIST.search(text):
        listed = LIST_OPENS.search(text + "\n" + between + last)         # Passwords = new List<string>   then { on a line of its own
    if listed and not (listed.group("brace") and not listed.group("typed") and not listed.group("sized")) and secret_name(listed.group("name").rsplit(":", 1)[-1])[0] and _list_goes_on(_readable(text + "\n" + between + last, listed.end()), listed.end()):
        return True                     # "db_passwords": [   then a value on each line
    listed = VALUE_LIST.search(text)
    if listed and _list_goes_on(_readable(text + "\n" + between + last, listed.end()), listed.end()):
        return True                     # "name": "DB_PASSWORD",   "value": [   then a value on each line
    m = NAME_ALONE.search(text)
    if not m or not secret_name(m.group("name").rsplit(":", 1)[-1])[0]:
        return False
    lead = m.group("lead")
    prefix = lead.rstrip(" ")
    start, deep = _line_parts(last, re.sub(r"\d+", "0", prefix).replace(":", "-").strip())
    v = last[start:].strip()
    deeper = deep > len(lead) - len(prefix)
    return not v or (deeper if m.group("block") else v.startswith("#") or bool(LIST_ITEM.match(v)) or deeper and bool(m.group("brace") or NOT_A_VALUE.match(v)))


# rows inside a JSON string, where a line end and a tab are written \n and \t
ESCAPED_ROW = re.compile(r"(?:\\[nrt]|(?<=[\"']))" + _NAME + r"(?:\\t|[ ]?\|[ ]?|,)(?P<val>(?:(?!\\[nrt])[^\s\"'|,]){3,4000})(?=\\[nrt\"]|[\"'|,\s]|$)")
XML_OWN_LINE = re.compile(r"<(?!redacted:)" + _NAME + r"(?:\s[^<>\n]{0,400})?" + _GT + r"[ \t]*\r?\n" + _LEAD + r"(?P<val>(?=\S)" + _TXT + r"{1,4000})\r?\n" + _LEAD + r"</")
XML_NAMED_OWN_LINE = re.compile(r"<(?!input\b|meta\b|param\b)\w[^<>\n]{0,200}?\b(?:name|key)=(?P<nq>[\"'])" + _NAME + r"(?P=nq)[^<>\n]{0,200}(?<!/)" + _GT + r"[ \t]*\r?\n" + _LEAD +
                                r"(?P<val>(?=\S)" + _TXT + r"{1,4000})\r?\n" + _LEAD + r"</")
_ROW_LEAD = r"(?:^" + _LEAD + r"|[|,\t][ ]*)(?P<nq>[\"'`]?)" + _NAME + r"(?P=nq)"
ROWS = [
    re.compile(_ROW_LEAD + r"[ ]*\|[ ]*(?P<vq>[\"']?)(?P<val>[^|\s](?:[^|\n]{0,4000}?[^|\s])?)(?P=vq)(?=\s*(?:\||$))", re.M),
    re.compile(_ROW_LEAD + r",(?P<vq>[\"'])(?P<val>(?:(?!(?P=vq))[^\n]|(?P=vq){2}){1,4000})(?:(?P=vq)|$)", re.M),
    re.compile(_ROW_LEAD + r",(?P<vq>)(?P<val>[^,\s\"'][^,\n\"']{0,4000})(?=,|$)", re.M),
    re.compile(_ROW_LEAD + r"\t+[ ]*(?P<vq>[\"']?)(?P<val>[^\s\"'][^\t\n\"']{0,4000})(?P=vq)(?=\s|$)", re.M),
    re.compile(r"^" + _LEAD + r"(?:[\w-]+[ ]+)?(?P<nq>)" + _NAME + r"[ ]+(?P<vq>[\"']?)(?P<val>[^\s\"']{8,})(?P=vq);?[^\S\n]*$", re.M),   # requirepass v
]
_BAR = "\u2502\u2503\u2551\u2506\u2507\u250a\u250b\u00a6"          # the upright lines of a drawn table
ROWS.append(re.compile(r"[" + _BAR + r"][ ]*(?P<nq>[\"'`]?)" + _NAME + r"(?P=nq)[ ]*[" + _BAR + r"][ ]*(?P<vq>[\"']?)(?P<val>[^\s" + _BAR +
                       r"](?:[^\n" + _BAR + r"]{0,4000}?[^\s" + _BAR + r"])?)(?P=vq)(?=\s*(?:[" + _BAR + r"]|$))", re.M))
# | API Key | v |    **API key**: v    a name of two to four words
WORDED = re.compile(r"(?P<bar>[|" + _BAR + r"]|(?P<bold>\*\*|__))[ ]*(?P<name>[A-Za-z][\w-]{0,30}(?:[ ][A-Za-z][\w-]{0,30}){0,3})[ ]*"
                    r"(?(bold):?(?P=bold)[ ]*:?|[|" + _BAR + r"])[ ]*\*{0,2}(?P<vq>[\"'`]?)(?P<val>(?:[^\s|" + _BAR + r"\"'`*]|\*+(?=[^\s*|" + _BAR + r"\"'`])){3,4000})(?P=vq)\*{0,2}(?=[ ]*(?:[|" + _BAR + r"]|\r?$))", re.M)
def _in_regex(m):
    """The name stands inside a group of a pattern that is still open: (?:password|secret|api[_-]?key)"""
    s, at = m.string, m.start("name")
    near = re.sub(r"\\.", "  ", s[max(s.rfind("\n", 0, at) + 1, at - 400):at])
    if any(near.count("(", g.start()) > near.count(")", g.start()) for g in REGEX_GROUP.finditer(near)):
        return True
    raw = RAW_OPEN.search(near)
    if raw and REGEX_GROUP.search(near, raw.start()) and re.fullmatch(r"[A-Za-z_|\\?()\[\]:^$*+.-]*[\"']?[,)]?", m.group("val")) and not _random_token(m.group("val")):
        return True                     # r"(?:^|_)key|password|secret_value"
    return bool(raw and REGEX_GROUP.search(s, at, m.end()))       # r"|session|cookie|(?:^|_)key": a pattern that began on the line above


RAW_OPEN = re.compile(r"(?:^|[\s(,+=])[bf]?r(?P<rq>[\"'])(?:(?!(?P=rq)).)*$")
REGEX_GROUP = re.compile(r"\(\?(?:[:=!]|<[=!]|P<|[aimsux]+[:)])")
UNION_PART = re.compile(r"(?P<q>[\"'`])(?P<v>[\w.:-]*)(?P=q)[;,)}\]>\s]*$")
_GAP = r"(?:[^\n|;]|(?<=\\)\n|(?<=\\\r)\n)"          # inside one command: a line that ends in a backslash goes on
_SP = r"(?:[ \t]|\\\r?\n)"
_ARG = r"(?P<val>'[^'\n]*(?:'|$)|\"(?:[^\"\\\n]|\\.)*(?:\"|$)|(?:\\.|[^\s'\"\\])+)"
CLI_VALUES = [
    re.compile(r"\b(?:mysql|mariadb)[\w.-]{0,60}[\"']?[\s,](?:(?!\b(?:mysql|mariadb)[\w.-]{0,60}[\"']?[\s,])" + _GAP + r"){0,4000}?(?<=[\s\"'])-p" + _ARG, re.M),
    re.compile(r"\bsshpass[\s\"',\\]+-p(?:" + _Q + r"\s*,\s*|" + _SP + r"*)" + _ARG, re.M),
    re.compile(r"\bredis-cli\b(?:(?!\bredis-cli\b)" + _GAP + r"){0,4000}?[\s\"']-a(?:" + _Q + r"\s*,\s*|" + _SP + r"+)" + _ARG, re.M),
    re.compile(r"\blogin\b(?:(?!\blogin\b)" + _GAP + r"){0,4000}?[\s\"']-p(?:" + _Q + r"\s*,\s*|" + _SP + r"+)" + _ARG, re.M),
    re.compile(r"\bcurl\b(?:(?!\bcurl\b)" + _GAP + r"){0,4000}?\s(?:-u|--user)(?:=|" + _SP + r")*(?P<cq>[\"'])(?:(?!(?P=cq))[^\n:]){1,200}:(?P<val>(?:(?!(?P=cq))[^\n])+)"),
    re.compile(r"\bcurl\b(?:(?!\bcurl\b)" + _GAP + r"){0,4000}?\s(?:-u|--user)(?:=|" + _SP + r")*[^\s:\"']{1,200}:" + _ARG, re.M),
    re.compile(r"(?:^" + _LEAD + r"|\b(?i:config[ \t]+set)[ \t]+)(?i:requirepass|masterauth)[ \t]+" + _ARG + r"(?=[^\S\n]*$)", re.M),   # redis.conf
    re.compile(r"\blogin[ \t]+\S+[ \t]+password[ \t]+" + _ARG, re.M),                                   # .netrc
    re.compile(r"^" + _LEAD + r"[^:\s/]{1,200}:(?:5432|5433|6432|3306|\*):[^:\s]{1,100}:[^:\s]{1,100}:(?P<val>\S(?:[^\n]*\S)?)", re.M),   # .pgpass
    re.compile(r"\b(?i:identified(?:\s+with\s+\S+)?\s+(?:by|as)(?:\s+password)?|password)\s+(?P<val>'(?![ ][+.])(?:[^'\n]|'')*'?)"),   # SQL
    re.compile(r"\becho\b[ \t]+(?:-\w+[ \t]+)?(?P<cq>[\"']?)[\w.$-]{1,64}:(?P<val>[^\n|\"']{3,400}?)(?P=cq)[ \t]*\|[ \t]*(?:sudo[ \t]+)?chpasswd\b"),
    re.compile(r"\bhtpasswd[ \t]+(?=(?:-\w+[ \t]+)*-\w*b)(?:-\w+[ \t]+)*(?:(?<!n )(?<!n[a-zA-Z] )(?<!n[a-zA-Z]{2} )[^\s-]\S*[ \t]+)?[^\s-]\S*[ \t]+" + _ARG),
    re.compile(r"\b(?i:set\s+password)\b[^\n;'=]{0,200}(?:'[^'\n]*'[^\n;'=]{0,80}){0,4}=\s*(?i:password\s*\(\s*)?(?P<val>'(?:[^'\n]|'')*'?)"),   # SET PASSWORD = 'v'
]
_CMD = lambda word, flag, stop=r"\s": re.compile(r"\b" + word + r"\b(?:(?!\b" + word + r"\b)" + _GAP + r"){0,4000}?" + stop + flag, re.M)      # noqa: E731
CLI_VALUES += [
    _CMD(r"mysqladmin", r"password" + _SP + r"+(?!-)" + _ARG),
    _CMD(r"(?:useradd|usermod)", r"(?:-p" + _SP + r"*|--password(?:=|" + _SP + r"+))" + _ARG),
    re.compile(r"\b7z[ar]?[ \t]+[a-z]\b(?:(?!\b7z[ar]?[ \t]+[a-z]\b)" + _GAP + r"){0,4000}?\s-p(?=\S)" + _ARG, re.M),
    _CMD(r"zip", r"(?:-P" + _SP + r"*|--password(?:=|" + _SP + r"+))" + _ARG),
    _CMD(r"ldap(?:search|modify|add|delete|whoami|passwd)", r"-[ws]" + _SP + r"+" + _ARG),
    _CMD(r"(?:smbclient|rpcclient|net)", r"(?:-U|--user)(?:=|" + _SP + r")*[\"']?[^\s%\"'$]{1,200}%(?P<val>[^\s\"']{3,})"),
    _CMD(r"(?:https?(?=[ \t])|xh)", r"(?:-a|--auth)(?:=|" + _SP + r")+[\"']?[^\s:\"'$]{1,200}:(?P<val>[^\s\"']{3,})"),
]
# wp config set DB_PASSWORD v    gh secret set API_KEY --body v    occ config:system:set mail_smtppassword --value=v    git config x.password v
SET_NAMED = re.compile(r"(?:\b(?:config|configure|options?|secrets?|env|param(?:eter)?s?|variables?|kv)(?:(?::\w+){0,3}:|[ \t]+)(?:set|update|add|put|create|patch)\b|\bgit[ \t]+config\b)"
                       r"(?:" + _SP + r"+(?!-)[\w./:-]{1,80}){0,2}?(?:" + _SP + r"+--?[\w-]+(?:=[^\s\"']+|" + _SP + r"+(?!-)[^\s\"']+)??){0,6}" + _SP + r"+(?P<nq>[\"']?)(?://[^\s\"']{0,200}?[:/])?" + _NAME + r"(?P=nq)"
                       r"(?:" + _SP + r"+(?:--(?!(?:value|body)\b)[\w-]+|-(?![b-])[\w-]+)(?:=[^\s\"']+|" + _SP + r"+(?!-)[^\s\"']+)?){0,6}(?P<how>" + _SP + r"+(?:--(?:value|body)(?:=|" + _SP + r"+)|-b=?" + _SP + r"*)|" + _SP + r"+(?![-<>|&;#]))" + _ARG)
PRINTF = re.compile(r"\bprintf[ \t]+(?:--[ \t]+)?(?P<fq>[\"'])(?P<fmt>(?:(?!(?P=fq))(?:\\.|[^\\\n])){1,400})(?P=fq)(?P<args>(?:" + _SP + r"+(?![|&;<>])" + _ARG.replace("?P<val>", "?:") + r"){1,20})")
PRINTF_SLOT = re.compile(r"%%|%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z]")
PRINTF_NAME = re.compile(r"(?P<name>[A-Za-z_][\w.-]{0,80})[\"']?[ \t]*[:=][ \t]*[\"']?$")
ONE_ARG = re.compile(_ARG)
# Password for bob: v     Password for 'https://bob@x.example': v
PROMPT = re.compile(r"\b(?P<name>(?i:password|passphrase|passwd|passcode|secret|token|api[ ]key))[ ]+(?i:for|of|on|to)[ ]+(?:'[^'\n]{1,200}'|\"[^\"\n]{1,200}\"|[^\n:'\"]{1,100}):[ \t]+(?P<val>[^\s\"']\S*)")
COMMAND_WORD = re.compile(r"\b(?:mysql|mariadb|sshpass|redis-cli|login|curl|htpasswd|mysqladmin|useradd|usermod|7z|zip|ldap(?:search|modify|add|delete|whoami|passwd)|smbclient|rpcclient|net|https?(?=[ \t])|xh)")
FLAG_SPACE = re.compile(r"(?<![^\s\"'(,;)&|])--?" + _NAME + r"" + _SP + r"+(?P<val>'[^'\n]*'|\"[^\"\n]*\"|[^\s'\"-][^\s'\"]*)")
REFERENCE = re.compile(r"^(?:\$\{[^}]*\}|\$\(.*|\$[A-Za-z_]\w*|\$[\d@*#?!$]|%[sdr]|%\(\w+\)s|%\w+%|<[^<>]*>|\{\{.*|\{\w*\}|@[\w./-]+)$")


# 'password' => 'required|min:8': a form rule, not a value.
FORM_RULE = re.compile(r"^(?:[a-z_]+(?::[\w,]+)?\|)*(?:required|nullable|sometimes|confirmed|string|min:\d+|max:\d+)(?:\|[a-z_]+(?::[\w,]+)?)*$")


def _shape_value(name, val, words_too, as_written=True):
    """The text on either side of a mask that an earlier rule put inside the value is judged on its own."""
    if _shape_part(name, _before_mask(val.strip()), words_too, as_written):
        return True
    i, j = val.find(MASK_START), val.rfind(">")
    return 0 <= i < j and val.rfind(MASK_START) < j and _shape_part(name, val[j + 1:].strip(), words_too, as_written)


def _shape_part(name, v, words_too, as_written=True):
    """The value of one of the shapes above, judged: True when it must go. The shape itself says this is data, so a value that starts
    with $ or % or holds a dot is judged by what it is, not by its first character. words_too: a plain word counts as well.
    as_written: nothing is filled in here (single quotes, XML, a table), so $ecret9 is the value and only ${VAR} or {{ var }} is not."""
    ok, bare = secret_name(name)
    if not ok or len(v) < 3 or "redacted" in v.lower() or v.lower() in STOPWORDS or FILLER.match(v) or EMPTY_BRACKETS.match(v):
        return False
    if _placeholder(v) or FORM_RULE.match(v) or (not as_written and REFERENCE.match(v)):
        return False
    if VALUE_SECRET_WORDS.search(v) and _label_like(v):
        return False
    if NUMBER.match(v):
        return _ends_in_password(name) and len(v) >= 6
    if bare and not _random_looking(v):
        return False
    if DOTTED.match(v) and not HAS_DIGIT.search(v) and not _mixed_up(v) and not (as_written and _ends_in_password(name)):
        return False
    return not WORD_VALUE.match(v) or _jumbled(v, name) or _mixed_up(v) or (words_too and _password_family(name))


def _dataish(v, name=""):
    """In a row or a list a neighbour is often just another word: ask for six characters with a digit or a sign in them. A value
    with blanks in it is a description, unless the name says password and one of its few words is no word at all (Zz9 V)."""
    v = v.strip()
    if re.search(r"\s", v):
        words = v.split()
        return len(v) >= 6 and len(words) <= 6 and _ends_in_password(name) and any(_mixed(w) for w in words)
    return _jumbled(v, name) or _mixed_up(v) or len(v) >= 6 and bool(HAS_DIGIT.search(v) or re.search(r"[^\w.\-/:`]", v))


NEXT_NAME = re.compile(r"(?<=[^\w.$-])-{0,2}(?P<name>[A-Za-z_][\w.-]{0,80})[ \t]*(?P<sep>(?:[:=]>?)?)[ \t]*$")


def _next_name(raw, after):
    """How many characters at the end of an unquoted value are the name of the next setting (V,token: then its own value). They stay,
    so the rules that come later still see that name and mask what follows it."""
    m = NEXT_NAME.search(raw)
    if not m or not secret_name(m.group("name"))[0]:
        return 0
    if m.group("sep") == "=" and raw[m.start() - 1] in "+/" and not after.strip():
        return 0                        # V/xToken=  at the end: the last piece of a base64 value, and = is its padding
    if not m.group("sep") and not re.match(r"\s*[:=]", after) and not (raw[m.start()] == "-" and re.match(r"\s+\S", after)):
        return 0                        # Acme@Password2024 is all value
    return len(raw) - m.start() + (raw[m.start() - 1] in ",;)&|+/?")


NUMBERED_NAME = re.compile(r"[a-z]{2,20}(?:_[a-z]{2,20}){1,5}_\d{1,2}|[A-Z]{2,20}(?:_[A-Z]{2,20}){1,5}_\d{1,2}")
LIST_OF_NAMES = re.compile(r"secrets|credentials|secret_?names", re.I)       # secrets: [api_key_2]   not jwt_secret or api_keys, whose items are values
AWS_NAME = re.compile(r"arn:aws[a-z-]{0,20}:[a-z0-9-]{1,40}:[a-z0-9-]{0,30}:\d{0,12}:[^\s\"',]{1,300}")


def _under_name(nm, line):
    """The mask for a value that stands on its own, on a line or in a list, under the name nm. None: it is not a value."""
    v = line.strip().rstrip(",;").strip("\"'")
    if AWS_NAME.fullmatch(v) or LIST_OF_NAMES.fullmatch(nm) and NUMBERED_NAME.fullmatch(v) and VALUE_SECRET_WORDS.search(v):
        return None                     # where a secret is kept, or what it is called (api_key_2)
    return _mask("field " + nm) if _dataish(v, nm) and _shape_value(nm, v, False, _ends_in_password(nm)) else None


def _settings_shapes(text):
    """The shapes of settings files, database rows and command lines. (new text, count)"""
    if not NAME_HINT.search(text):
        return text, 0
    n = 0

    def cut(m, label):
        nonlocal n
        n += 1
        s, a, b = m.group(0), m.start("val") - m.start(), m.end("val") - m.start()
        raw = m.group("val")
        if raw[:1] not in "\"'" and not (m.groupdict().get("vq") or m.groupdict().get("cq")):
            b -= _next_name(raw, m.string[m.end("val"):m.end("val") + 8])
        if raw[:1] in "\"'" and len(raw) >= 2 and "vq" not in m.re.groupindex:
            return s[:a] + raw[0] + _mask(label) + (raw[0] if raw[-1] == raw[0] else "") + s[b:]
        return s[:a] + _mask(label) + s[b:]

    def name_of(m):
        g = m.groupdict()
        return (g.get("name") or g.get("name2") or "").rsplit(":", 1)[-1]

    def quoted(m):
        nm = name_of(m)
        written = not m.group("vq").endswith('"')          # PHP fills in "$name", never '$name'
        return cut(m, "field " + nm) if _shape_value(nm, m.group("val"), True, written) else m.group(0)

    def or_else(m):
        s, a = m.string, m.start()
        near = s[max(s.rfind("\n", 0, a) + 1, a - 200):a]
        read = ENV_BEFORE.search(near)
        if read and (read.group("env") or _dataish(m.group("val"))) and _shape_value(read.group("name"), m.group("val"), True, not m.group("vq").endswith('"')):
            return cut(m, "field " + read.group("name"))
        named = NAME_BEFORE.search(near)
        nm = named.group("name") if named else ""
        return cut(m, "field " + nm) if nm and _shape_value(nm, m.group("val"), True, not m.group("vq").endswith('"')) else m.group(0)

    def attribute(m):
        nm = name_of(m)
        return cut(m, "field " + nm) if _shape_value(nm, m.group("val"), True) else m.group(0)

    def spaced(m):
        """The text of an element that only carries the name: <option name="token">Choose one</option> is a label."""
        nm, v = name_of(m), m.group("val").strip()
        if re.search(r"\s", v) and not _dataish(v, nm):
            return m.group(0)
        return cut(m, "field " + nm) if _shape_value(nm, v, True) else m.group(0)

    def listed(m):
        nm, v = name_of(m), m.group("val")
        hit = _shape_value(nm, v, bool(m.group("dash")), not m.group("vq").endswith('"')) and (m.group("dash") or _dataish(v))
        return cut(m, "field " + nm) if hit else m.group(0)

    def element(m):
        nm = name_of(m)
        if not m.group("end") and m.group("lead") is None:
            return m.group(0)           # usage text: login <token> --verbose
        return cut(m, "field " + nm) if _shape_value(nm, m.group("val"), True) else m.group(0)

    def row(m):
        nm, v = name_of(m), m.group("val")
        union = m.groupdict().get("nq") and UNION_PART.match(v)       # 'email' | 'password' | 'confirm';
        if union and not _dataish(union.group("v")):
            return m.group(0)
        if nm in ("PASS", "Pass") and m.group(0)[:1] == "|" and not _random_token(v) and re.search(r"[|][^|\n]*[^|\s][^|\n]*$", m.string[max(0, m.start() - 400):m.start()]):
            return m.group(0)           # | Token expiry | PASS | FR-011 |   a column of verdicts
        if "|" in m.group(0) and _in_regex(m):
            return m.group(0)           # (?:password|secret|api[_-]?key)   a pattern
        return cut(m, "field " + nm) if _dataish(v, nm) and _shape_value(nm, v, False, _ends_in_password(nm)) else m.group(0)

    def worded(m):
        nm, v = m.group("name").replace(" ", "_"), m.group("val")
        if not secret_name(nm.rsplit("_", 1)[-1])[0]:
            return m.group(0)           # **Token savings**: 40,000/day
        if not m.group("bold") and _in_regex(m):
            return m.group(0)           # (?:password|token|api[_-]?key)\s*   a pattern
        return cut(m, "field " + nm) if _dataish(v, nm) and _shape_value(nm, v, False, _ends_in_password(nm)) else m.group(0)

    def valued(m):
        """The value stands alone on the line below its name, and that line says value: itself."""
        nm, v = name_of(m), m.group("val").strip().rstrip(",;").strip("\"'")
        return cut(m, "field " + nm) if _shape_value(nm, v, True) else m.group(0)

    def below(nm, line):
        nonlocal n
        new = _under_name(nm, line)
        n += new is not None
        return new

    def cli(m):
        raw = m.group("val")
        v = _before_mask(raw.strip("\"'"))
        written = raw[:1] == "'" or m.groupdict().get("cq") == "'"
        if len(v) < 3 or (_placeholder(v) if written else REFERENCE.match(v)) or "redacted" in v.lower() or v.lower() in STOPWORDS or FILLER.match(v):
            return m.group(0)
        if VALUE_SECRET_WORDS.search(v) and _label_like(v):
            return m.group(0)
        return cut(m, "typed password")

    def flag(m):
        nm, raw = name_of(m), m.group("val")
        if nm.endswith("stdin"):            # docker login --password-stdin registry.example
            return m.group(0)
        v = raw.strip("\"'")
        return cut(m, "field " + nm) if _shape_value(nm, v, raw != v, raw[:1] == "'") else m.group(0)

    def set_named(m):
        nm, raw = name_of(m), m.group("val")
        v = raw.strip("\"'")
        return cut(m, "field " + nm) if _shape_value(nm, v, raw != v or "-" in m.group("how"), raw[:1] == "'") else m.group(0)

    def printf(m):
        nonlocal n
        slots = [x for x in PRINTF_SLOT.finditer(m.group("fmt")) if x.group(0) != "%%"]
        out, args = [], m.group("args")
        done = 0
        for i, a in enumerate(ONE_ARG.finditer(args)):
            slot = slots[i % len(slots)] if slots else None         # printf starts its format again when arguments are left
            nm = PRINTF_NAME.search(m.group("fmt")[:slot.start()]) if slot else None
            v = a.group(0).strip("\"'")
            if nm and secret_name(nm.group("name"))[0] and _shape_value(nm.group("name"), v, a.group(0) != v, a.group(0)[:1] == "'"):
                n += 1
                out += [args[done:a.start()], _mask("field " + nm.group("name"))]
                done = a.end()
        return m.group(0)[:m.start("args") - m.start()] + "".join(out) + args[done:]

    def prompt(m):
        nm = m.group("name").replace(" ", "_")
        return cut(m, "field " + nm) if _dataish(m.group("val"), nm) and _shape_value(nm, m.group("val"), False, True) else m.group(0)

    for rx in QUOTED_SHAPES[:-1]:
        text = rx.sub(quoted, text)
    text = QUOTED_SHAPES[-1].sub(attribute, text)
    text = OR_ELSE.sub(or_else, text)
    text = VALUE_THEN_KEY.sub(attribute, text)
    text = QUOTED_PAIR.sub(listed, text)
    if "<" in text:
        text = XML_FIELD.sub(element, text)
        text = XML_NAMED.sub(spaced, text)
        text = XML_SIBLING.sub(attribute, text)
        text = XML_INSIDE.sub(attribute, text)
        text = XML_OWN_LINE.sub(spaced, text)
        text = XML_NAMED_OWN_LINE.sub(spaced, text)
    if VALUE_WORD.search(text):
        text = _row_blocks(ROW_BY_ROW.sub(valued, text), below)
    text = _below_names(text, below)
    if "[" in text or "(" in text or "{" in text and "new" in text:
        text = _lists(text, below)[0]
    if "\\" in text:
        text = ESCAPED_ROW.sub(row, text)
    for rx in ROWS:
        text = rx.sub(row, text)
    text = WORDED.sub(worded, text)
    for rx in CLI_VALUES:
        text = rx.sub(cli, text)
    text = SET_NAMED.sub(set_named, text)
    text = PRINTF.sub(printf, text)
    text = PROMPT.sub(prompt, text)
    text = FLAG_SPACE.sub(flag, text)
    return text, n


BLOB = re.compile(r"[A-Za-z0-9+/]*={0,2}")     # a picture or a PDF the Read tool returns: base64, no line and no NAME=value in it


NAME_THEN_QUOTE = re.compile(r"(?:(?<=[\s,;&|(\[{])|^)(?P<name>[A-Za-z_][\w.-]{0,80})(?:(?:\|\||\?\?|[:?+])?=|:)>?$")


def _each_field(text, judge):
    """FIELD.sub(judge, text), but only the value of a secret-named field is taken as a value; everything else is searched again."""
    out, done, pos = [], 0, 0
    while True:
        head = FIELD_NAME.search(text, pos)
        if not head:
            break
        m = FIELD.match(text, head.start()) if secret_name(head.group("name"))[0] else None
        if not m:
            pos = head.end()
            continue
        new, end = judge(m), m.end()
        bare = m.group("val")[:1] not in "\"'\\"
        tail = _next_name(m.group("val"), text[end:end + 8]) if bare and new != m.group(0) else 0
        if 0 < tail < len(m.group("val")):
            new, end = new, end - tail                              # password = V&token: W   the mask leaves &token: where it is
        owner = None if tail else NAME_THEN_QUOTE.search(m.group("val")) if text[end:end + 1] in ("'", '"', "\\") and m.group("val")[:1] not in "\"'\\" else None
        if owner and new != m.group(0) and secret_name(owner.group("name"))[0]:
            keep = len(m.group("val")) - owner.start()              # "password": token="v"   the mask leaves token= where it is
            new, end = (new, end - keep) if owner.start() else (m.group(0), end)
        if new != m.group(0):
            out += [text[done:m.start()], new]
            done = pos = end
        else:                       # secret = f(password="v"): look inside, unless it is so long that looking again and again would hang
            pos = head.end() if m.end() - head.end() < 2000 else m.end()
    return "".join(out) + text[done:] if out else text


TWICE = re.compile(r"(?<!\\)\\{3,}(?=[\"'])")
MASKED = re.compile(r"<redacted[^<>\n]{0,200}>")


def _runs_back(single, once, runs):
    """once is single with masks in it. Give every backslash that stood for a longer run (runs: place in single, the run) its run
    back, so code that merely holds \\\\\\" is shown as it was written. A piece that cannot be placed keeps its one backslash."""
    places, out, at, last = [p for p, _ in runs], [], 0, 0
    for m in list(MASKED.finditer(once)) + [None]:
        piece = once[last:m.start() if m else len(once)]
        if m is None:                   # the last piece ends where the text ends
            found = len(single) - len(piece) if piece and single.endswith(piece) else -1
        else:
            found = single.find(piece, at) if piece else -1
        if found >= at:
            done = 0
            for p, run in runs[bisect.bisect_left(places, found):bisect.bisect_left(places, found + len(piece))]:
                out.append(piece[done:p - found] + run)
                done = p - found + 1
            out.append(piece[done:])
            at = found + len(piece)
        else:
            out.append(piece)
        if m:
            out.append(m.group(0))
            last = m.end()
    return "".join(out)


def _tier2(text):
    if TWICE.search(text):              # {\\\"NAME\\\": \\\"V\\\"}: read with one backslash; shown that way only when something was masked
        at, runs, size = 0, [], 0
        for m in TWICE.finditer(text):
            size += m.start() - at + 1
            runs.append((size - 1, m.group(0)))
            at = m.end()
        single = TWICE.sub(lambda m: "\\", text)
        once, n = _tier2(single)
        if n:
            return _runs_back(single, once, runs), n
    if len(text) > 20000 and BLOB.fullmatch(text):
        return text, 0
    text, first = _lists(text, _under_name, split=True)      # the rules for one line would take the first line of such a list as a whole, and the list would be gone
    if COMMENTED_OPEN.search(text):     # password: | # note   the same rules would mask the note and lose the lines below
        def under(nm, line):
            nonlocal first
            new = _under_name(nm, line)
            first += new is not None
            return new
        text = _row_blocks(_below_names(text, under), under)
    text, n = _fields(text)
    text, more = _settings_shapes(text)
    text, again = _fields(text) if more else (text, 0)
    return text, first + n + more + again


VALUE_WORD = re.compile(r"value", re.I)


def _siblings(text, first, reach):
    """The name and value fields that follow the field first in the same object, up to the next object."""
    depth, bare = 0, not first.group("kq")
    for m in SIDE_STEP.finditer(text, first.end(), min(len(text), first.end() + reach)):
        if m.group("open"):
            depth += 1
        elif m.group("close"):
            depth -= 1
            if depth < 0:
                return
        elif depth:
            continue
        elif m.group("item"):
            if bare:
                return                  # the next item of a YAML list
        elif m.group("key"):
            if m.group("key") == first.group("key"):
                return                  # the same field again: another object
            yield m


def _two_fields(text):
    """{"Name": "DB_PASSWORD", "Type": "String", "Value": "v"}: the value goes when the name beside it is secret. (new text, count)"""
    masks = {}
    for first in SIDE.finditer(text):
        named = first.group("named")
        if named:
            if not first.group("vq") or not secret_name(first.group("val"))[0]:
                continue
        elif not first.group("kq") and text[:first.start()].rstrip()[-1:] != "{":
            continue
        for m in _siblings(text, first, 2000 if first.group("kq") else 300):
            if bool(m.group("named")) == bool(named):
                continue
            who, what = (first, m) if named else (m, first)
            if not who.group("vq") or not secret_name(who.group("val"))[0]:
                continue
            nm, group = who.group("val"), "val" if what.group("vq") else "num"
            v = what.group(group)
            if _all_digits(nm, v) or group == "val" and literal_secret(v, secret_name(nm)[1], _ends_in_password(nm)):
                masks[what.start(group)] = (what.end(group), _mask("field " + nm))
            if not named:
                break
    out, done = [], 0
    for start in sorted(masks):
        out += [text[done:start], masks[start][1]]
        done = masks[start][0]
    return ("".join(out) + text[done:], len(masks)) if out else (text, 0)


def _fields(text):
    """NAME=value and name: value, also inside a line. (new text, count)"""
    n = 0

    def pair(m):
        nonlocal n
        ok, bare = secret_name(m.group("n"))
        if not ok or not (literal_secret(m.group("v"), bare, _ends_in_password(m.group("n"))) or _all_digits(m.group("n"), m.group("v"))):
            return m.group(0)
        n += 1
        s, a, b = m.group(0), m.start("v") - m.start(), m.end("v") - m.start()
        return s[:a] + _mask("field " + m.group("n")) + s[b:]

    def line_field(m):
        nonlocal n
        ok, bare = secret_name(m.group("name"))
        if not ok:
            return m.group(0)
        val = m.group("val")
        if _verdict_line(m.group("name"), m.group("sep"), val):
            return m.group(0)
        stripped = val.rstrip()
        if _colon(m.group("sep")):
            new = _annotation(stripped, bare, "field " + m.group("name"), _ends_in_password(m.group("name")))
            if new is not None:
                if new == stripped:
                    return m.group(0)
                n += 1
                return "%s%s%s%s%s%s%s" % (m.group("lead"), m.group("q"), m.group("name"), m.group("q"),
                                           m.group("sep"), new, val[len(stripped):])
        if _salt_variable(m.group("name"), stripped):
            return m.group(0)
        if stripped[-1:] in (";", ",") and _is_word(stripped):
            return m.group(0)       # privateKey: CryptoKey;   a word and a code ending (an UPPER=word pair: field() judges)
        q = m.group("q")
        if not (_bare_is_secret(stripped, bare, m.group("name"), m.group("sep"), bool(q)) or _all_digits(m.group("name"), VALUE_TAIL.sub("", stripped))):
            return m.group(0)
        n += 1
        return "%s%s%s%s%s%s%s" % (m.group("lead"), q, m.group("name"), q, m.group("sep"),
                                   _mask("field " + m.group("name")), val[len(stripped):])

    def field(m):
        nonlocal n
        ok, bare = secret_name(m.group("name"))
        if not ok:
            return m.group(0)
        val = m.group("val")
        s = m.string
        prefix = s[s.rfind("\n", 0, m.start()) + 1:m.start()]
        at_line_start = not m.group("dash") and bool(LEAD_ONLY.match(prefix))
        rest = REST_OF_LINE.match(s, m.start("val")).group(0).rstrip()
        if _verdict_line(m.group("name"), m.group("sep"), rest):
            return m.group(0)
        if _salt_variable(m.group("name"), rest) or VERDICT_NAME.match(m.group("name")) and TESTS_PASS.search(prefix[-40:]) and not any(map(_random_token, [rest] + rest.split()[:1])) or len(prefix) < 2000 and _outcome(m.group("name"), val.strip("\"',;} "), prefix + rest):
            return m.group(0)
        if at_line_start and _colon(m.group("sep")) and _annotation(rest, bare, "x", _ends_in_password(m.group("name"))) is not None:
            return m.group(0)       # name: TYPE  (line_field already judged it)
        if (val[:1] not in "\"'\\" and HDR_FIELD_NAME.match(m.group("name"))
                and _code_header_value(VALUE_TAIL.sub("", val), "")):
            return m.group(0)       # headers: { apikey: supabaseAnonKey, ... }  same rule as the tier 1 header rules
        if val[:1] not in "\"'\\" and (CODE_KEYWORD.match(rest) or (
                at_line_start and _code_operator(rest, m.group("name"), m.group("sep"), bool(m.group("q"))))):
            return m.group(0)       # token = await getToken()   token = cfg.token or env_token
        if val.startswith('\\"'):
            closed = len(val) >= 4 and val.endswith('\\"')       # not closed: cut off by head -c or cut
            lq, inner, rq = '\\"', val[2:-2] if closed else val[2:], '\\"' if closed else ""
        elif val[:1] in "\"'" and len(val) >= 2:
            closed = val[-1] == val[0]
            lq, inner, rq = val[0], val[1:-1] if closed else val[1:], val[-1] if closed else ""
        else:
            lq, inner, rq = "", val, ""
        if lq:
            as_written = (lq == "'" or bool(m.group("q"))) and _ends_in_password(m.group("name"))
            if not (literal_secret(inner, bare, as_written) or _all_digits(m.group("name"), inner)):
                return m.group(0)
            if WORD_VALUE.match(inner) and not _jumbled(inner) and not _password_family(m.group("name")):
                return m.group(0)   # colorToken: 'primary'   (a password-named field still masks "hunter")
        elif not (_bare_is_secret(inner, bare) or _all_digits(m.group("name"), VALUE_TAIL.sub("", inner))):
            return m.group(0)
        elif _is_word(inner) and not _jumbled(inner) and not (m.group("dash") or (m.group("sep") == "=" and ENV_FIELD_NAME.match(m.group("name")))):
            return m.group(0)       # privateKey: CryptoKey  /  secrets=x; but not --password=hunter or PGPASSWORD=hunter
        n += 1
        return "%s%s%s%s%s%s%s%s" % (m.group("dash") or "", m.group("q"), m.group("name"), m.group("q"),
                                     m.group("sep"), lq, _mask("field " + m.group("name")), rq)
    if ":" in text or "=" in text:
        if VALUE_WORD.search(text):
            for rx in PAIR_RES:
                text = rx.sub(pair, text)
            text, more = _two_fields(text)
            n += more
        text = LINE_FIELD.sub(line_field, text)
        text = _each_field(text, field)
    return text, n


# ---------------------------------------------------------------------------------------------- public API
_calls = 0


def _maybe_crash():
    global _calls
    _calls += 1
    if os.environ.get("SECRET_SCRUBBER_FAIL") == "1":
        raise RuntimeError("forced failure")
    after = os.environ.get("SECRET_SCRUBBER_FAIL_AFTER")
    if after and _calls > int(after):
        raise RuntimeError("forced failure")


# Canva's export links (Jonathan, 30 Dec 2026, asked whether Canva's download links may pass the safety filter: "absolutely, pissed that it thinks it
# has to baby sit everything"). The signing parameters of an https link whose host is exactly export-download.canva.com belong to a link that opens one
# file and runs out within hours. Nothing else is let through: not a look-alike host, not that address as a path or a query value of another link, not
# the same key id anywhere else in the text. The host, the link, the pair and the value shapes are also in hooks/secret-guard.py; a test holds them equal.
CANVA_HOST = "export-download.canva.com"
CANVA_LINK = re.compile(r"""https://export-download\.canva\.com/(?:[^\s"'`<>\\]|\\u0026)*""")
LINK_DELIM = re.compile(r"""[\s"'`<>]|\\[nrt"]""")           # what may stand right before a link (the last two are escapes inside a JSON text)
LINK_OPENS = re.compile(r"[(\[{]*|[^/?&#=:]*\]\(")              # or brackets, or a markdown [label](
QUOTED_ONTO_URL = re.compile(r"""://[^\s"'`<>]*["'`]+[(\[{]*\Z""")     # other.test/get?u="<link>" is still a query value of the other address
SIGNED_PAIR = re.compile(r"((?:(?<=[?&])|(?<=&amp;)|(?<=\\u0026))X-Amz-[A-Za-z0-9-]+=[A-Za-z0-9%._~/+=-]+)")
_SLASH = r"(?:%2[Ff]|/)"
_HEADER = r"(?:host|content-type|content-md5|range|x-amz-[a-z]{1,20}(?:-[a-z0-9]{1,20}){0,3})"
SIGNED_SHAPES = {   # the signing parameters and what each value looks like; another name or another shape is judged like any other text
    "X-Amz-Algorithm": r"AWS4-(?:HMAC|ECDSA-P256)-SHA256",
    "X-Amz-Credential": r"A[KS]IA[A-Z0-9]{16}" + _SLASH + r"\d{8}" + _SLASH + r"[a-z0-9-]+" + _SLASH + "s3" + _SLASH + "aws4_request",
    "X-Amz-Date": r"\d{8}T\d{6}Z",
    "X-Amz-Expires": r"\d{1,7}",
    "X-Amz-Security-Token": r"[A-Za-z0-9%._~/+=-]+",     # opaque, so it is also run past the token rules
    "X-Amz-Signature": r"[0-9a-f]{64}",
    "X-Amz-SignedHeaders": _HEADER + r"(?:(?:%3[Bb]|;)" + _HEADER + r")*",
}


def _is_signed(pair):
    name, _, value = pair.partition("=")
    shape = SIGNED_SHAPES.get(name)
    return bool(shape and re.fullmatch(shape, value)) and (name != "X-Amz-Security-Token" or not _tier1(value, [])[1])


def _signed_values(text, stand_in):
    """text with every signed NAME=value of a Canva export link replaced by stand_in(pair): the name goes too, or a rule for a field called token
    reads what follows it as its value."""
    def link(m):
        head = m.string[max(0, m.start() - 300):m.start()]
        ends = [d.end() for d in LINK_DELIM.finditer(head)]
        if not ends and m.start() > 300 or not LINK_OPENS.fullmatch(head[ends[-1] if ends else 0:]) or QUOTED_ONTO_URL.search(head):
            return m.group(0)
        url, hash_, tail = m.group(0).partition("#")
        path, mark, query = url.partition("?")
        return path + SIGNED_PAIR.sub(lambda v: stand_in(v.group(1)) if _is_signed(v.group(1)) else v.group(0), mark + query) + hash_ + tail
    return CANVA_LINK.sub(link, text) if CANVA_HOST in text else text


def _hold_signed(text, needles):
    """(text, count, held). The signed parameters of Canva export links are swapped for single private-use characters that no rule reads as anything, to be put
    back after every rule has run. Known secret values are masked first, so one of ours is never held."""
    if CANVA_HOST not in text:
        return text, 0, {}
    count = 0
    if needles:
        new = _rv.mask_known(text, needles)
        count = new.count(_mask("known-secret")) - text.count(_mask("known-secret"))
        text = new
    held, spare = {}, (chr(c) for c in range(0xF0000, 0xFFFFE) if chr(c) not in text)

    def stand_in(pair):
        mark = next(spare, None)
        if mark is None:
            return pair
        held[mark] = pair
        return mark
    return _signed_values(text, stand_in), count, held


def scrub_text(text, tier=2, needles=None):
    """(new_text, count). tier 1: known values, token shapes, key blocks, URL passwords, auth headers.
    tier 2: tier 1 plus the value of secret-named fields. needles=None loads this machine's known values."""
    _maybe_crash()
    if not text:
        return text, 0
    if needles is None:
        needles = known_needles()
    text, known, held = _hold_signed(text, needles)
    text, n = _tier1(text, needles)
    if tier >= 2:
        text, k = _tier2(text)
        n += k
    for mark, value in held.items():
        text = text.replace(mark, value)
    return text, n + known


NAME_KEY = re.compile(r"^" + _SIDE + r"(?:name|key)$", re.I)       # name, key, option_name, meta_key, configkey, ParameterKey
VALUE_KEY = re.compile(r"^" + _SIDE + r"value$", re.I)


def _under(name, bare, v):
    """v stands below a secret name in a structured reply: {"NAME": ["V"]}, {"NAME": {"value": "V"}}. (new v, count)"""
    if isinstance(v, (str, int)) and not isinstance(v, bool):
        s = str(v)
        hit = _all_digits(name, s) or isinstance(v, str) and "\n" not in s and literal_secret(s, bare, _ends_in_password(name)) and _dataish(s, name)
        return (_mask("field " + name), 1) if hit else (v, 0)
    if isinstance(v, (list, tuple)):
        pairs = [_under(name, bare, x) if not isinstance(x, (dict, list, tuple)) else (x, 0) for x in v]
        return type(v)(x for x, _ in pairs), sum(c for _, c in pairs)
    if isinstance(v, dict):
        pairs = {k: _under(name, bare, x) if isinstance(k, str) and VALUE_KEY.search(k) and not isinstance(x, dict) else (x, 0) for k, x in v.items()}
        return {k: x for k, (x, _) in pairs.items()}, sum(c for _, c in pairs.values())
    return v, 0


def _row(items):
    """["smtp_pass", "V"], a database row as a list: what follows a secret name in it is judged as its value."""
    out, n = list(items), 0
    for i, x in enumerate(items[:-1]):
        if isinstance(x, str) and len(x) <= 80 and re.fullmatch(r"-{0,2}[A-Za-z_][\w.:-]*", x):
            ok, bare = secret_name(x)
            if ok and out[i] == x and isinstance(items[i + 1], (str, int)):
                out[i + 1], c = _under(x.lstrip("-"), bare, items[i + 1])
                n += c
    return out, n


def scrub_obj(obj, tier=2, needles=None):
    """Walk dicts, lists and tuples; scrub every string; keep the shape. (new_obj, count)."""
    if needles is None:
        needles = known_needles()
    if isinstance(obj, str):
        return scrub_text(obj, tier, needles)
    if isinstance(obj, dict):
        out, total = {}, 0
        pair_value = None       # {"name": "JWT_SECRET", "value": "..."}: the value is secret when the name is
        value_keys = [k for k, v in obj.items() if isinstance(k, str) and isinstance(v, (str, int)) and not isinstance(v, bool) and VALUE_KEY.search(k)]
        if tier >= 2 and value_keys:
            for nk, nv in obj.items():
                if isinstance(nk, str) and isinstance(nv, str) and NAME_KEY.search(nk):
                    ok, bare = secret_name(nv)
                    if ok and any(isinstance(obj[k], str) and literal_secret(obj[k], bare, _ends_in_password(nv)) or _all_digits(nv, obj[k]) for k in value_keys):
                        pair_value = nv
                        break
        for k, v in obj.items():
            if pair_value is not None and k in value_keys:
                out[k] = _mask("field " + pair_value)
                total += 1
                continue
            if tier >= 2 and isinstance(v, str) and isinstance(k, str):
                ok, bare = secret_name(k)
                if ok and (literal_secret(v, bare, _ends_in_password(k)) and "\n" not in v or _all_digits(k, v)):
                    out[k] = _mask("field " + k)    # a structured reply: {"jwt_secret": "..."}
                    total += 1
                    continue
            if tier >= 2 and isinstance(k, str) and not isinstance(v, str) and secret_name(k)[0]:
                v, c = _under(k, secret_name(k)[1], v)
                total += c
            out[k], c = scrub_obj(v, tier, needles)
            total += c
        return out, total
    if isinstance(obj, (list, tuple)):
        items, total = [], 0
        if tier >= 2 and len(obj) > 1:
            obj, total = (lambda r: (type(obj)(r[0]), r[1]))(_row(obj))
        for v in obj:
            nv, c = scrub_obj(v, tier, needles)
            items.append(nv)
            total += c
        return (items if isinstance(obj, list) else tuple(items)), total
    return obj, 0


def withhold(obj):
    """Every non-empty string replaced by the withheld notice; shape kept."""
    if isinstance(obj, str):
        return WITHHELD if obj else obj
    if isinstance(obj, dict):
        return {k: withhold(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [withhold(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------------------------- --filter
HALF_CHAR = re.compile(rb"(?:[\xc2-\xdf]|[\xe0-\xef][\x80-\xbf]?|[\xf0-\xf4][\x80-\xbf]{0,2})$")


def _in_brackets(line):
    """A field or a list opens on this line, so the brackets on the lines after it say where it ends."""
    return SIDE.search(line) or LIST_OPENS.search(line) or VALUE_LIST.search(line) or NEW_LIST.search(line)


class LineFilter:
    """Stream filter on bytes: feed(bytes) -> bytes, finish() -> bytes.
    Holds a partial line until its newline arrives (a line longer than MAX_LINE bytes is cut after the last safe blank
    in the final CUT_WINDOW bytes, or replaced by a notice with the rest of that line dropped), keeps the
    private-key-block state between lines, and after an internal error returns only withheld notices (one per line).
    flush_partial() scrubs and returns the held partial line now (for a stream that went quiet); it does nothing
    inside a private key block. A name can stand on the line before its value (password: | or option_name: x), and a
    flushed partial line can end between a name and its value, so self.context keeps the text just before the next piece,
    and the piece is judged together with it. Bytes that are not UTF-8 pass through unchanged (surrogateescape)."""
    MAX_LINE = 1024 * 1024
    CUT_WINDOW = 4096       # how far back from MAX_LINE a forced cut looks for a blank to cut after
    CONTEXT = 4096          # the longest text kept to judge the next piece with
    DROP_TAIL = 128         # bytes kept between reads while a line is dropped, so a split key marker is still seen

    def __init__(self, tier=2):
        self.tier = tier
        self.discarding = False
        self.drop_tail = b""
        self.cut_refused = 0        # lines replaced by a notice because no safe place to cut was found
        self.buf = bytearray()
        self.in_pem = False
        self.failed = False
        self.needles = None
        self.context = ""           # what came just before: a whole line with its line end, or a flushed partial line
        self.seen = {}              # short text -> the same text scrubbed: a log that repeats a line is not judged a thousand times

    def _scrub(self, text):
        if len(text) > 500:
            return scrub_text(text, self.tier, self.needles)[0]
        out = self.seen.get(text)
        if out is None:
            if len(self.seen) >= 500:
                self.seen.clear()
            out = self.seen[text] = scrub_text(text, self.tier, self.needles)[0]
        return out

    def _after(self, before, body):
        """body scrubbed on its own, then again as the text that follows before, so the context can only mask more. Only the
        part that belongs to body is returned."""
        scrubbed = self._scrub(body)
        if not before:
            return scrubbed
        shown = "" if before.endswith("\n") else self._scrub(before).rsplit("\n", 1)[-1]        # the part of this same line that is already out, or ""
        close = "\n</" if before.rstrip().endswith(">") else ""      # <password> alone on its line: the end tag is still to come
        out = self._scrub(before + scrubbed + close)
        if close and out.endswith(close):
            out = out[:-len(close)]
        if out == before + scrubbed:    # the two together hide nothing more
            return scrubbed
        out = out.rsplit("\n", 1)[-1]
        return out[len(shown):] if out.startswith(shown) else _mask("split-line")

    def _keep(self, before, body, end):
        """The context for the next piece: this line, and the few lines above it that it still belongs to: each NAME: whose value may
        yet come, and the command that a backslash carries on. Not the lines between, so a long command costs no more per line than a short one.
        While a line is still coming in, what stood above it stays (password: / <blanks> / the value, in three pieces)."""
        lines = (before + body).split("\n")
        last, above = lines[-1], lines[:-1]
        if end and above:
            keep = [i for i, x in enumerate(above) if _still_open(x, last, "".join(y + "\n" for y in above[i + 1:]))]
            blocks = [i for i, x in enumerate(above) if _open_block(x, last)]
            if blocks:                  # the lines of value: | belong to the name above it
                keep = sorted({*keep, *range(blocks[-1] + 1)})
            keep = keep[:1] + keep[1:][-6:]
            if above[-1].rstrip("\r").endswith("\\"):
                first, final = {}, {}   # two lines for each command: a user name or a web address that holds the same word does not push it out
                for i, x in enumerate(above):
                    for w in COMMAND_WORD.findall(x):
                        first.setdefault(w, i)
                        final[w] = i
                start = next((i for i in keep if LIST_OPENS.search(above[i]) or VALUE_LIST.search(above[i])), len(above))
                keep = sorted({*keep, *first.values(), *final.values()})
            else:
                start = next((i for i in keep if _in_brackets(above[i])), len(above))
            lines, run = [], []
            whole = "\n".join(above)
            calm = _calm(whole)
            if start < len(above):              # the list that is open stands in a comment itself: its lines are read as they are
                at = sum(len(x) + 1 for x in above[:start])
                opener = LIST_OPENS.search(above[start]) or VALUE_LIST.search(above[start])
                if opener and calm[at + opener.end() - 1] != whole[at + opener.end() - 1]:
                    calm = whole
            calm = calm.split("\n")
            for i, x in enumerate(above + [None]):
                if i in keep or x is None:          # the lines left out before this one: only their open and closing brackets stay, for a list may go on past an object in it
                    left = _unmatched("\n".join(calm[n] for n in run)) if run else ""
                    if left:                        # 1) step done: a closing bracket of a kind that never opened ends nothing
                        so_far = "".join(lines)
                        left = "".join(c for n, c in enumerate(left) if c not in OPENER_OF or OPENER_OF[c] in so_far or OPENER_OF[c] in left[:n])
                    if any("*/" in above[n] for n in run) and _comment_open(_calm, "\n".join(lines)):
                        left = "*/" + ("\n" if left else "") + left          # the comment of a line above ended in the lines left out
                    still = run and calm[run[-1]] != above[run[-1]] or any("/*" in above[n] for n in run)
                    if still and _comment_open(_calm, "\n".join(above[:i])) and not _comment_open(_calm, "\n".join(lines + [left])):
                        left += ("\n" if left else "") + "/*"           # what comes next still stands in that comment
                    lines += ([left] if left else []) + ([x] if x is not None else [])
                    run = []
                elif i > start:
                    run.append(i)
            above = "\n".join(lines).split("\n") if lines else []
            if sum(len(x) for x in above if not x.strip("[]{}()/*")) > 200:
                raise ValueError("lists nested in a way that cannot be read")      # each line would be read with all of them before it; the caller withholds the text
        head = "".join(x + "\n" for x in above)
        if len(head) + len(last) > self.CONTEXT:
            if end:
                return ""
            head, last = head if len(head) <= self.CONTEXT else "", last[-self.CONTEXT:]
        text = head + last + end
        return text if not end or NAME_HINT.search(text) else ""

    @staticmethod
    def _open_key(text):
        """The first BEGIN marker with no END after it, past the key blocks that are whole. None when every block is closed."""
        pos = 0
        while True:
            m = PEM_BEGIN.search(text, pos)
            closed = m and PEM_END.search(text, m.end())
            if not closed:
                return m
            pos = closed.end()

    def _text(self, body, end):
        before, self.context = self.context, ""
        out = self._line(body, end, before)
        if not self.in_pem:
            self.context = self._keep(before, body, end)
        return out

    def _line(self, body, end, before):
        if self.needles is None:
            self.needles = known_needles()
        if self.in_pem:
            m = PEM_END.search(body)
            if not m:
                return ""
            self.in_pem = False
            rest = body[m.end():]
            return self._line(rest, end, "") if rest else ""
        half = before.rsplit("\n", 1)[-1]           # a BEGIN marker may have come in two pieces
        m = self._open_key(half + body)
        if m:
            self.in_pem = True
            return self._after(before, body[:max(0, m.start() - len(half))]) + _mask("private-key") + end
        return self._after(before, body) + end

    def _one(self, raw):
        if self.failed:
            return (WITHHELD + "\n").encode()
        try:
            text = raw.decode("utf-8", "surrogateescape")
            end = "\n" if text.endswith("\n") else ""
            return self._text(text[:-1] if end else text, end).encode("utf-8", "surrogateescape")
        except Exception:
            self.failed = True
            return (WITHHELD + "\n").encode()

    def _safe_cut(self, buf, pos):
        """End index for a forced cut of an over-long line, or None. Cuts just after the last space or tab in the final
        CUT_WINDOW bytes whose previous non-blank byte is not : or =, so no token and no name: value pair is split.
        A blank inside a private key marker ("-----BEGIN RSA " ...) is refused too: a split marker would not be seen."""
        end = pos + self.MAX_LINE
        for j in range(end - 1, max(pos, end - self.CUT_WINDOW) - 1, -1):
            if buf[j] not in b" \t":
                continue
            k = j - 1
            while k >= pos and buf[k] in b" \t":
                k -= 1
            if k >= pos and buf[k] in b":=":
                continue
            if PEM_PART_B.search(bytes(buf[max(pos, j - 64):j + 1])):
                continue
            return j + 1
        return None

    def _dropped(self, chunk):
        """Keep the private-key-block state right across bytes that are dropped unread (an over-long line with no safe
        cut): the last BEGIN or END marker in them decides it, so the lines after a dropped BEGIN stay hidden and the
        lines after a dropped END are shown again."""
        data = self.drop_tail + chunk
        last = None
        for last in PEM_MARK_B.finditer(data):
            pass
        if last:
            self.in_pem = last.group(1) == b"BEGIN"
        self.drop_tail = data[-self.DROP_TAIL:]

    def feed(self, data):
        self.buf += data
        out, pos, buf = [], 0, self.buf
        while True:
            if self.discarding:       # the rest of a line that had no safe place to cut
                i = buf.find(b"\n", pos)
                stop = len(buf) if i < 0 else i + 1
                self._dropped(bytes(buf[pos:stop]))
                pos = stop
                if i < 0:
                    break
                self.discarding, self.drop_tail = False, b""
                continue
            i = buf.find(b"\n", pos)
            if i >= 0:
                stop = i + 1
            elif len(buf) - pos > self.MAX_LINE:
                stop = self._safe_cut(buf, pos)
                if stop is None:
                    out.append(b"<withheld: a line over 1 MB with no safe place to cut>\n")
                    self.discarding = True
                    self.context = ""
                    self.cut_refused += 1
                    continue
            else:
                break
            out.append(self._one(bytes(buf[pos:stop])))
            pos = stop
        del buf[:pos]
        return b"".join(out)

    def flush_partial(self, last=False):
        if not self.buf or (self.in_pem and not self.failed):
            return b""
        raw = bytes(self.buf)
        half = None if last else HALF_CHAR.search(raw)      # the first bytes of a character whose others are still to come
        stop = half.start() if half else len(raw)
        self.buf = bytearray(raw[stop:])
        return self._one(raw[:stop]) if stop else b""

    def finish(self):
        out = self.flush_partial(True)
        if self.in_pem:
            self.buf = bytearray()
        return out


def filter_stream(fd_in, out, tier=2):
    """Read raw bytes from file descriptor fd_in as they arrive, write filtered bytes to the binary file out."""
    lf = LineFilter(tier)
    while True:
        data = os.read(fd_in, 65536)
        if not data:
            break
        res = lf.feed(data)
        if res:
            out.write(res)
            out.flush()
    res = lf.finish()
    if res:
        out.write(res)
        out.flush()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--filter" not in argv:
        sys.stderr.write(__doc__.split("\n")[0] + "\nusage: secret_scrubber.py --filter [--tier 1|2]\n")
        return 2
    tier = 2
    if "--tier" in argv:
        try:
            tier = int(argv[argv.index("--tier") + 1])
        except (IndexError, ValueError):
            tier = 0
        if tier not in (1, 2):
            sys.stderr.write("--tier takes 1 or 2\n")
            return 2
    return filter_stream(0, sys.stdout.buffer, tier)


if __name__ == "__main__":
    sys.exit(main())
