#!/usr/bin/env python3
"""Claude Code PreToolUse hook: block literal secrets and credential-file dumps.

stdin: {"tool_name": ..., "tool_input": {...}}
block: reason on stderr, exit 2.  allow: exit 0.  internal error: allow + log.
The reason never echoes a matched secret.
"""
import ast
import bisect
import fnmatch
import glob
import importlib.util
import json
import os
import re
import shlex
import stat
import sys
import time
import unicodedata

WORD = (r"(?:pass(?:word|wd)?|secret|token|api[_-]?key|apikey|auth(?!or(?!iz))"
        r"|credential|private[_-]?key|client[_-]?secret|session[_-]?(?:id|key|token|secret|cookie)|cookie|bearer|webhook)")
PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
TOKENS = [
    ("GitHub token", r"gh[opsu]_\w{20,}"), ("GitHub PAT", r"github_pat_\w{20,}"),
    ("API key (sk-)", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"),  # a key starts at a word edge, not the tail of a word that ends in sk (tasks-, flask-) before a hyphen and a long name
    ("Stripe key", r"sk_(?:live|test)_\w{10,}"),
    ("AWS key id", r"AKIA[0-9A-Z]{16}"), ("AWS key id", r"ASIA[0-9A-Z]{16}"),
    ("Google API key", r"AIza[\w-]{30,}"), ("Slack token", r"xox[abprs]-[\w-]{10,}"),
    ("GitLab token", r"glpat-[\w-]{20,}"), ("Twitch stream key", r"live_\d{5,}_[A-Za-z0-9]{20,}"),
    ("JWT", r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"), ("private key", PEM.pattern),
    # A webhook's secret is a path segment, so no key name or token prefix gives it away.
    # A long segment after /webhook(s)/ is the token; docs links stay allowed.
    ("webhook URL", r"https?://[^\s/'\"]+(?:/[^\s/'\"]+?)*?/webhooks?/[^\s'\"]*?[\w-]{24,}"),
    ("Slack webhook", r"https?://hooks\.slack\.com/(?:services|workflows|triggers)/[\w/]{20,}"),
]
VAL = r"""(?:"[^"]*"|'[^']*'|[^\s"';&|)]+)"""
ASSIGN = re.compile(r"(?P<name>[A-Za-z0-9_.-]*" + WORD + r"[A-Za-z0-9_.-]*)=(?P<val>" + VAL + ")", re.I)
# A quote that opens a word (start, or after whitespace ( [ , { = : ; | & < >), then an optional ^, "export " or "set ", right before a name:
# the quote that follows that name's = closes this string. A quote glued to a word before it (a"NAME=") does not open one.
CLOSES_STRING = re.compile(r"""(?:^|[\s(\[,{=:;|&<>])(["'])[\^]*(?:(?:export|set)\s+)?\Z""")
GLUED = re.compile(r"""(?P<q>["'])[\^]*(?:(?:export|set)\s+)?(?P<name>[A-Za-z0-9_.-]*""" + WORD + r"""[A-Za-z0-9_.-]*)=(?P=q)(?P<val>(?![\s+.)\],;&|}:<>])""" + VAL + ")", re.I)
NAME_NOT_SECRET = re.compile(r"(?:file|path|dir|url|uri|name|type|mode|host|port|header|endpoint"
                             r"|enabled|ttl|expiry|expires)$", re.I)
FLAG_SP = re.compile(r"(?<![\w-])--(?:password|passwd|token|secret|api-?key|auth-token|access-token"
                     r"|client-secret|private-key)\s+(?P<val>" + VAL + ")", re.I)
# A URL query parameter (the same unspaced word holds ://, so a shell & does not count) whose value is a plain 7 to 10 digit number is an id, not a secret (Greenhouse's public job id in
# job-boards.greenhouse.io/embed/job_app?for=x&token=4567891). The digits must end at a non-word character, so a value that goes on into
# letters (a mixed token) still counts. A bare digit value was already allowed; this covers the same id with punctuation after it.
URL_ID = re.compile(r"\d{7,10}(?![A-Za-z0-9_-])")
PLACEHOLDER = re.compile(r"placeholder|example|dummy|changeme|redacted|xxx+|^<.*>$|your[-_]", re.I)

SENSITIVE = [
    ".claude.json", ".claude/settings.json", ".claude/settings.local.json", "api-key", "api-token",
    "hosts.yml", "auth.json", "credentials", ".pem", ".p8", "ssh private key", "gateways.json",
    "mcp-token.txt", ".aws/", ".netrc", ".npmrc", ".pgpass", ".docker/config.json", "gcloud/*.json",
]
SENS_RES = [
    r"\.claude\.json(?![\w-])", r"\.claude/settings\.json(?![\w-])",
    r"\.claude/settings\.local\.json(?![\w-])", r"api-key", r"api-token", r"hosts\.yml(?![\w-])",
    # A credentials FILE: after a slash (~/.aws/credentials, ./credentials) or with an extension
    # (credentials.json). The bare word in prose or a search pattern is not a path (2026-10-01:
    # it blocked a memory note and a grep for the word).
    r"auth\.json(?![\w-])",
    r"(?:/credentials(?:\.\w+)?|(?<![\w-])credentials\.(?:json|ya?ml|toml|ini|txt|cfg|conf))(?![\w-])",
    r"\.pem(?![\w-])",
    r"\.p8(?![\w-])", r"id_(?:rsa|ed25519|ecdsa)(?!\.pub)(?!\w)", r"gateways\.json", r"mcp-token\.txt",
    r"\.aws/", r"\.netrc(?!\w)", r"\.npmrc(?!\w)", r"\.pgpass(?!\w)", r"\.docker/config\.json",
    r"gcloud/[^\s'\"]*\.json",
]
SENS = [(n, re.compile(r)) for n, r in zip(SENSITIVE, SENS_RES)]
# `.env` starts a file name at the start of a word or after a / or a quote. A backslash that follows a word character belongs to that same word (in a shell the
# word process\.env is the name process.env, and in a grep pattern the dot of process.env is written that way), so it is not a .env file (hub case 3, 30 Nov 2026).
# Windows reads that backslash as a folder separator (type app\.env), so a command that runs a Windows program or names a drive path keeps the plain reading,
# where the backslash after a word character still leaves `.env` a file name (security review of the first draft).
ENV_RE_WINDOWS = re.compile(r"(?<![\w-])\.env(?P<suf>\.[\w.-]+)?(?![\w-])")
ENV_RE = re.compile(r"(?<![\w-])(?<![\w-]\\)\.env(?P<suf>\.[\w.-]+)?(?![\w-])")
WINDOWS_HINT = re.compile(r"\.(?:exe|com|bat|cmd|ps1|vbs|vbe|wsf|msc|msi|lnk)\b|(?<![\w.-])(?:cmd|powershell|pwsh|wsl|wslpath|wslvar|explorer|cscript|wscript|mshta|rundll32|findstr)(?![\w-])"
                          r"|(?<![\w])[A-Za-z]:\\|/mnt/", re.I)


def _windows_hint(text):
    """True when text may run a Windows program or name a Windows path, read as typed, with its quotes and backslashes taken out (c""md.exe, c\\md.exe) and with
    its $'..' words decoded: it is then read with the backslash as a folder separator (security review of the first draft, twice)."""
    return bool(WINDOWS_HINT.search(text) or WINDOWS_HINT.search(re.sub(r"[\"'\\]", "", text)) or WINDOWS_HINT.search(re.sub(r"[\"'\\]", "", gmail_norm(text))))
ENV_OK = {"example", "sample", "template"}

READERS = ("cat tac head tail less more bat nl jq yq strings xxd od base64 sed awk cut sort uniq "
           "grep rg diff paste fold fmt column tr rev expand unexpand hexdump hd zcat bzcat xzcat zgrep "
           "xargs source view vi vim nano ed emacs openssl ssh-keygen gawk mawk dd comm join").split()
VERB = re.compile(r"(?<![\w.-])(" + "|".join(READERS) + r")(?![\w.-])")
# git commands that print a file's content or a diff of it, and an input redirect ("< file", "while read ... done < file")
# The two alternatives below cannot match the same word (the second refuses the option names the first takes), so the
# repeat has one way to match and cannot blow up on a long run of options.
_GIT = (r"(?<![\w.-])git\s+(?:(?:-C|-c|--git-dir|--work-tree|--namespace|--exec-path)\s+\S+\s+"
        r"|-(?!(?:C|c|-git-dir|-work-tree|-namespace|-exec-path)\s)\S+\s+)*")
GIT_PRINT = re.compile(_GIT + r"(?:show|cat-file|blame|diff|grep|stash\s+show)(?![\w-])"
                       r"|" + _GIT + r"log\b[^;&|]*\s(?:-p|--patch|-[a-zA-Z]*p[a-zA-Z]*)(?!\S)")
REDIR_IN = re.compile(r"(?<!<)<(?![<(&])\s*")
INTERP = re.compile(r"(?<![\w.-])(?:python3?|node|ruby|perl)(?![\w.-])")
INTERP_EVAL = re.compile(r"(?<!\S)(?:-[a-zA-Z]*[ce]|--eval)(?!\S)|<<")
SHELL_C = re.compile(r"(?<![\w.-])(?:ba|z)?sh\s+-\w*c\b")
GREP_QUIET = re.compile(r"(?<!\S)(?:-[a-zA-Z]*[clq]|-[a-zA-Z]*L[a-zA-Z]*|--count|--files-with-matches"
                        r"|--files-without-match|--quiet)(?!\S)")
HINT = ("Inspect it with: python3 ~/.claude/scripts/redact_view.py <file>. Never put secrets inline "
        "in commands; read them from a file or env var inside a script.")

# Rule E: a file that holds a REAL secret value (from env files or ~/.config/afa/secrets)
# is never read to the screen, whatever its name. The name-based rules miss a password pasted into
# a note, and redact_view only masks values under secret-looking keys, so a password in a note's
# plain text gets through both. The env-file list is cached for an hour because walking ~/repos
# takes about a second; the values themselves are read fresh on each check.
KS_REPOS = os.environ.get("KNOWN_SECRETS_REPOS") or os.path.expanduser("~/repos")
KS_SECRETS_DIR = os.environ.get("KNOWN_SECRETS_DIR") or os.path.expanduser("~/.config/afa/secrets")
KS_IGNORE = os.environ.get("KNOWN_SECRETS_IGNORE") or os.path.expanduser("~/.config/known-secrets/ignore.txt")
KS_CACHE = os.environ.get("KNOWN_SECRETS_CACHE") or os.path.expanduser("~/.claude/state/known-secrets-envfiles.json")
KS_TTL, KS_MAX = 3600, 5 * 1024 * 1024
_ks_values = None


def known_secrets():
    """[(bytes, 'envfile KEY')] for every form of every real value. Empty if the scanner is missing."""
    global _ks_values
    if _ks_values is not None:
        return _ks_values
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "known_secrets_scan.py")
    if not os.path.exists(src):
        _ks_values = []
        return _ks_values
    spec = importlib.util.spec_from_file_location("known_secrets_scan", src)
    ks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ks)
    files = None
    try:
        c = json.load(open(KS_CACHE))
        if c.get("root") == KS_REPOS and time.time() - c.get("generated", 0) < KS_TTL:
            files = c["files"]
    except (OSError, ValueError, KeyError):
        pass
    if files is None:
        files = list(ks.env_files(KS_REPOS))
        try:
            os.makedirs(os.path.dirname(KS_CACHE), exist_ok=True)
            fd = os.open(KS_CACHE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump({"root": KS_REPOS, "generated": time.time(), "files": files}, fh)
            os.replace(KS_CACHE + ".tmp", KS_CACHE)
        except OSError:
            pass
    found = ks.collect(KS_REPOS, ks.load_ignore(KS_IGNORE), files=files, secrets_dir=KS_SECRETS_DIR)
    _ks_values = [(n, "%s %s" % meta) for n, meta in ks.needles_for(found)]   # every written form
    return _ks_values


def secret_in_file(path):
    """'envfile KEY' of the first real secret value inside path, else None. Env files themselves
    are left to rules B/C (they hold secrets by definition and redact_view masks them)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > KS_MAX or ENV_RE.search(os.path.basename(path)):
        return None
    try:
        data = open(path, "rb").read()
    except OSError:
        return None
    for needle, where in known_secrets():
        if needle in data:
            return where
    return None


def reader_targets(cmd, cwd):
    """Existing files that a reader command (cat, sed, grep, ..., or redact_view.py) would print."""
    out = []
    for seg in split_segments(cmd):
        scan = blank_quotes(seg)
        verbs = set(VERB.findall(scan))
        if "redact_view.py" in seg:
            verbs.add("redact_view")
        if not verbs or (verbs <= {"grep", "rg"} and GREP_QUIET.search(scan)):
            continue
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        for t in toks:
            if t.startswith("-") or t in READERS or t.endswith("redact_view.py"):
                continue
            p = os.path.expanduser(t)
            if not os.path.isabs(p):
                p = os.path.join(cwd or os.getcwd(), p)
            if os.path.isfile(p):
                out.append(p)
    return out


RULE_E = ("secret-guard: rule E, %s holds a real secret value (%s). Don't print it. Count or test it "
          "inside a script that prints names only. If the value doesn't belong there, remove it: "
          "python3 ~/.claude/scripts/scrub_known_secrets.py --min-age 0 <file>")


def log_error(msg, refused_payload=None):
    try:
        path = os.environ.get("SECRET_GUARD_LOG") or os.path.expanduser(
            "~/.local/share/claude-hooks/secret-guard.log")
        d = os.path.dirname(path)
        os.makedirs(d, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg.replace("\n", " ")[:300]))
    except Exception:
        pass
    if refused_payload is not None:
        record_guard_refusal(refused_payload, "unreadable")


def log_block(payload, res):
    """Keep what a rule G refusal was made from, so a false match can be replayed exactly (1 Dec 2026: three lanes were refused by rule G in one night, cases E, F and
    I, on commands that allow when the same installed code is run on them by hand; the difference is in the call, not in the text). One JSON line per refusal in a private
    file (0600, last 100 lines kept): the time, the rule, the command, the folder it was given and the one the hook stood in, HOME, the python and the arguments of the
    hook. A command with a literal secret was refused by rule A before rule G is read, so no secret value is in it. Never raises and never changes the answer."""
    try:
        if not res or res[0] != "G":
            return
        path = os.environ.get("SECRET_GUARD_BLOCKS") or os.path.expanduser("~/.local/share/claude-hooks/secret-guard-blocks.log")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "rule": res[0], "tool": payload.get("tool_name"),
               "command": str(ti.get("command") or ti.get("file_path") or ti.get("path") or "")[:4000],
               "payload_cwd": payload.get("cwd"), "getcwd": os.getcwd(), "home": os.environ.get("HOME"),
               "python": sys.version.split()[0], "executable": sys.executable, "argv": sys.argv[:3]}
        old = []
        if os.path.exists(path):
            with open(path) as fh:
                old = fh.read().splitlines()[-99:]
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write("\n".join(old + [json.dumps(row)]) + "\n")
    except Exception:
        pass


def record_guard_refusal(payload, rule):
    try:
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("secret-guard", rule, payload)
    except Exception:
        pass


# Hub job 313, 17 Dec 2026: a throwaway home made to prove an installer (install_sound_gate_guard.py needs a settings.json in the home it is given) holds a settings.json
# that is ours and holds nothing. Reading it back (cat, diff, a python print) was refused because `.claude/settings.json` is a credential name wherever it sits.
# Such a file is not credential-bearing when ALL of this holds: the word is a plain absolute path (or ~/ or $HOME/) with no `..`, no `//`, no other `$`, no glob,
# no backslash and no space; it sits under /tmp/ or ~/.claude-tmp/ (never a folder under the real ~/.claude); the folder in front of `.claude/` is not
# itself a dot folder and is not the real home; the real path (every link followed) stays under the same root; and the file exists now, as a plain file with no
# second hard link (so it is not the real settings file under a second name). A link to the real file therefore never qualifies. The exemption never reaches
# ~/.claude/settings.json, and every other credential name in the same command is still looked at.
# Security review of the commit (17 Dec 2026): (1) the file must EXIST when the command is checked, as a plain file with one hard link, so a link or copy that the same command
# makes first (ln -s ~/.claude/settings.json X; cat X) never gets the exemption; (2) the path must be a whole unquoted shell word: nothing glued to it in front (a quote that closes
# an expansion, a variable, a prefix) or behind it (.bak, a quote, a slash), only start/end or a space or one of ; | & < > ( ) beside it.
# Second security review (17 Dec 2026): (3) the word boundary is the ASCII space, tab and newline, which are what bash splits on, not Python's \s (a no-break space is a word
# character to bash); the exemption is not given at all when the command holds any non-ASCII or control character other than tab and newline; (4) it is not given when the same
# command could change the file before it is read: a verb that makes, moves or replaces a file (ln, mv, cp, rm, unlink, install, rsync, mount, tee, dd, truncate), eval,
# a backtick, or a sh/bash -c string. The check on the file is made when the command is looked at, so the command itself must not be able to change what it checked.
_THROWAWAY_SETTINGS = re.compile(r"(?<![^ \t\n;|&<>(])((?:~|\$HOME|\$\{HOME\}|/)[\w./~${}-]*?\.claude/settings(?:\.local)?\.json)(?![^ \t\n;|&<>)])", re.ASCII)
# Third security review (17 Dec 2026): a list of verbs that change files can always be dodged (/bin/ln, l""n, python3 -c, find -exec, xargs), so the rule is the other way round:
# the exemption is given only to a plain read-only command line. Every command word (the first word after start, | ; & or a newline) is on a short read-only list, and the
# line holds no quote, backslash, backtick, $( or <( , redirection, glob character or brace list anywhere outside the path word itself.
_READ_ONLY_COMMANDS = frozenset({"cat", "head", "tail", "wc", "grep", "jq", "stat", "ls", "echo"})  # no comparing tool: `diff FILE DIR` reads DIR/<name of FILE> (blind review, 17 Dec 2026)
_CWD = None  # the hook payload's own working folder, set by evaluate(); relative words are placed against it
_NOT_PLAIN = re.compile(r"[`'\"\\<>*?\[\]{}]|\$\(")


# Blind review of the commit (17 Dec 2026): `diff /tmp/th/.claude/settings.json ~/.claude/` compares the file with the same-named file inside the folder, so it prints the real
# one; `diff -r /tmp/x/.claude ~/.claude` does the same for every file below it (this one was never refused). A comparing tool that is given the real ~/.claude folder as a word is
# refused, and the exemption is not given at all when any other word on the line is a .claude folder.
_COMPARE_TOOLS = frozenset({"diff", "sdiff", "diff3", "colordiff", "vimdiff", "cmp", "meld"})


# Second blind review round: a folder above ~/.claude walked into by a recursive compare counts too (the home, /home, /), and the exemption is refused beside any word that is, or could
# be, a folder (an existing directory, a .claude, `.` or `..`, or a word holding a variable), because `diff FILE DIR` reads DIR/<name of FILE>. Words are read with quotes stripped,
# ~ and $HOME expanded, a relative word taken from the hook's own working folder, then normalised. A `cd` inside the same command is not followed: this hook reads command text,
# and the lane account and the no-AI wall are the real barrier.
def _resolved_word(word):
    """The absolute, normalised path a shell word names, or None when it holds a variable or a glob we cannot resolve."""
    word = word.strip("'\"")
    home = os.path.expanduser("~")
    for lead in ("$HOME", "${HOME}", "~"):
        if word == lead or word.startswith(lead + "/"):
            word = home + word[len(lead):]
            break
    if not word or word.startswith("~") or re.search(r"[$`*?\[\]{}]", word):
        return None  # a ~user form is another account's home: not followed, so a caller that must fail closed does
    if not word.startswith("/"):
        word = os.path.join(_CWD or os.getcwd(), word)
    return os.path.normpath(word)


def _word_is_real_claude_folder(word, recursive=False):
    path = _resolved_word(word)
    if path is None:
        return False
    target = os.path.join(os.path.expanduser("~"), ".claude")
    real, real_target = os.path.realpath(path), os.path.realpath(target)
    if path == target or real == real_target:
        return True
    return recursive and (real_target + os.sep).startswith(real.rstrip(os.sep) + os.sep)  # a folder above it, walked into by a recursive compare


def _cmp_prints_bytes(args):
    """True when the words after `cmp` ask it to print bytes of the files: -l or --verbose (every byte that differs), -b or --print-bytes (the differing bytes), in a short
    group (-lb, -sl) or as any abbreviation GNU cmp accepts of a long option. Plain cmp, and -s, -i, -n, print one offset ("differ: byte N, line M") or nothing."""
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            opt = a[2:].partition("=")[0]
            # `--ve` could be --verbose or --version, so any word that starts like either of the two long options counts
            if opt and ("verbose".startswith(opt) or "print-bytes".startswith(opt) or opt.startswith(("verbose", "print-bytes"))):
                return True
        elif a.startswith("-") and len(a) > 1 and re.search(r"[lb]", a):
            return True
    return False


def _cmp_prints_bytes_in(text):
    """True when some command of text is `cmp` with an option that prints bytes (see _cmp_prints_bytes)."""
    for seg in re.split(r"[;|&\n<>]", text):
        words = seg.replace("(", " ").replace(")", " ").replace("`", " ").split()
        for i, w in enumerate(words):
            if os.path.basename(w.strip("'\"")) == "cmp" and _cmp_prints_bytes(words[i + 1:]):
                return True
    return False


def _separators_are_bare(text):
    """True when text holds no backslash and no command separator (; | & < > or a newline) inside a quote, and its quotes close: then the split below cuts the
    text where bash does. A backslash-newline or a newline in a quote joins lines the split would cut (security review of 7128b998)."""
    if "\\" in text or any(s in text for s in ("$(", "`", "${", "#", "<<")):  # a substitution, expansion, comment or heredoc can span lines the split cuts (review of cb82346b)
        return False
    q = ""
    for c in text:
        if q:
            if c == q:
                q = ""
            elif c in ";|&<>\n":
                return False
        elif c in "\"'":
            q = c
    return not q


_GIT_OPTIONS_WITH_A_VALUE = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env")
_GIT_OPTIONS_PLAIN = ("--no-pager", "-P", "--paginate", "-p", "--bare", "--no-replace-objects", "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
                      "--icase-pathspecs", "--no-optional-locks", "--no-advice")


def _is_gits_own_diff(words, i):
    """True when words[i] is the `diff` of `git [options] diff`: a `git` word before it with only options (and the values of -C, -c, --git-dir and the like) between.
    `git -C ~/repos diff --stat f` is git's own diff exactly as `git diff --stat f` is. Not so with --no-index (or an abbreviation git takes for it), which makes git compare
    two plain folders and print their files, so that one is read as the comparing tool."""
    if any(a.startswith("--no-i") and "--no-index".startswith(a) for a in words[i + 1:]):
        return False
    if i and words[i - 1] == "git":
        return True  # the old reading, kept as it was
    # Security review of 07748784: with options between, `git` must be the command word of its segment (first, or after do, then, else, !, time, {), and every word between it and
    # `diff` must be a known git global option or the value of one: an arbitrary dash word (`-exec`, `-o`) or another command's word does not make it git's own.
    j = 0
    # 21 Dec 2026 (guard-328, the hub's push loop): a variable assignment or the `$` of a `$(` / `"$(` that opens the substitution holding git (`n=$(git -C "$W" diff --name-only ...)`)
    # stands before git without making it another command's argument, so those words are skipped like `do` and `then`.
    while j < i and (words[j] in ("do", "then", "else", "!", "time", "{") or re.fullmatch(r"[A-Za-z_]\w*\+?=\S*|\"?\$", words[j])):
        j += 1
    if j >= i or os.path.basename(words[j].strip("'\"")) != "git":
        return False
    j += 1
    while j < i:
        w = words[j]
        if w in _GIT_OPTIONS_WITH_A_VALUE:
            j += 2  # the option and its value
        elif w.partition("=")[0] in _GIT_OPTIONS_WITH_A_VALUE or w in _GIT_OPTIONS_PLAIN:
            j += 1
        else:
            return False
    return j == i


def _single_cd_target(text):
    """The absolute folder the one `cd` of text goes to, when it is named in plain words (no variable, glob, `-` or option), else None. A second cd, a pushd or a popd gives None."""
    found = list(re.finditer(r"(^|[\s;|&(])(cd|pushd|popd)(?=[\s;|&)]|$)", text))
    if len(found) != 1 or found[0].group(2) != "cd":
        return None
    if re.search(r"[({`|]", text[:found[0].start(2)]) or text[found[0].end():].lstrip(" \t").startswith(")"):
        return None  # a cd inside a subshell, a group, a substitution or a pipe does not move the shell the compare runs in
    # Security review of 07748784: the target is placed only when it is written absolutely (a leading / or ~), no CDPATH is in the command, and nothing in the command makes a link or
    # copies or moves a file (a link made before the cd could point the folder at the real one). Otherwise the old fail-closed reading stands.
    # The file-making words count only as the command word of a segment (first after a separator or newline, or after sudo, env, xargs, do, then and the like), so prose such as
    # "the install line" in a heredoc body is not mistaken for a command.
    # Security review of 1b3d38df: nothing may run before the cd (a shell or interpreter `-c` text, a function or an earlier command could have made a link the denylist below
    # cannot see), and a hard link or `os.link` call is a link too. The target is resolved physically (realpath) so a folder that is itself a link is followed.
    if text[:found[0].start(2)].strip() or re.search(r"os\.link|\.symlink|\blink\(|hardlink|/(?:ln|link|cp|mv|install|rsync|ditto|bindfs)(?=[\s;|&)`'\"]|$)", text):
        return None
    # Security review of 39b57953: a shell, eval, xargs, find or env anywhere can run a link-making text the words below cannot see, and a quoted file-making word (a python
    # subprocess list, an os.system text) counts as a command word.
    if re.search(r"(^|[\s;|&(`])(sh|bash|zsh|dash|ksh|busybox|eval|xargs|find|env)(?=[\s;|&)`]|$)", text):
        return None
    if re.search(r"CDPATH|symlink", text) or re.search(r"(^|[;|&(`\n'\"\[])[ \t]*(?:(?:sudo|command|env|exec|nohup|xargs|time|do|then|else|!|\{)[ \t]+(?:-\S+[ \t]+(?:[\w.][\w.-]*[ \t]+)?)*)*(?:\\|/?(?:[\w.-]+/)*)?(ln|link|mv|cp|install|rsync|tar|unzip|ditto|mount|bindfs)(?=[\s;|&)`'\",\]]|$)", text):
        return None
    m = re.match(r"[ \t]+([/~][^\s;|&()<>$`\\\"'*?\[\]{}]*)(?=[\s;|&)]|$)", text[found[0].end():])
    resolved = _resolved_word(m.group(1)) if m else None
    return os.path.realpath(resolved) if resolved else None


_FOR_LOOP = re.compile(r"(?:^|[\s;|&(])for\s+([A-Za-z_]\w*)\s+in\s+([^;|&<>()$`\\\"'*?\[\]{}\n]*?)\s*(?:;|\n)\s*do(?=\s)")


def _for_loop_expansions(text):
    """Texts to look at in place of a `for f in a b; do ... $f ...` loop: the loop with $f and ${f} replaced by each listed name in turn, when every listed name is a plain file
    name (letters, digits, . _ + -, not . or ..) and the rest of the command never sets or reads f again. Otherwise just [text]: a variable nobody placed keeps failing closed."""
    m = _FOR_LOOP.search(text)
    if not m:
        return [text]
    var, items, tail = m.group(1), m.group(2).split(), text[m.end():]
    if not items or len(items) > 12 or any(not re.fullmatch(r"[A-Za-z0-9_+-][A-Za-z0-9._+-]*", it) or it in (".", "..") for it in items):
        return [text]
    # Security review of 1b3d38df: a function, alias or trap anywhere in the command could change what the loop's words mean, so the loop is not expanded.
    if re.search(r"(^|[\s;|&(`])(trap|alias|function)(?=[\s;|&)`]|$)|\w\s*\(\s*\)", text):
        return [text]
    # Security review of 07748784: the name must not be set, changed or read into by anything after the loop head, in any of the ways a shell has; any such word fails closed. This
    # covers a second loop, a case, an assignment (also `+=`, `v[`, `((v=`, `let`), `read`, `eval`, `declare`, `typeset`, `export`, `readonly`, `unset`, `getopts`, `mapfile`, `printf -v`,
    # and any `${v` form other than the bare `${v}` (which is the one form replaced below).
    v = re.escape(var)
    if (re.search(r"\b" + v + r"\s*(\+|\[|=)", tail) or re.search(r"\$\{" + v + r"[^}]", tail)
            or re.search(r"(^|[\s;|&(`])(for|select|case|read|eval|declare|typeset|local|export|readonly|unset|getopts|let|mapfile|readarray|printf\s+-v|source|\.)(?=[\s;|&)`]|$)", tail)):
        return [text]
    return [text[:m.start()] + " ; " + re.sub(r"\$\{" + v + r"\}|\$" + v + r"(?!\w)", it, tail) for it in items]


def _compares_the_real_claude_folder(text):
    expansions = _for_loop_expansions(text)
    if expansions != [text]:
        # each listed name is also looked at as a name: a compare of ~/.claude/$f with f a credential file name is a read of that file
        return any(_compares_the_real_claude_folder_once(t) or sensitive_in(t, allow_throwaway=False) for t in expansions)
    return _compares_the_real_claude_folder_once(text)


_QUOTED_GREP_PATTERN = re.compile(
    r"(^|[;&|\n])([ \t]*(?:grep|egrep|fgrep|rg)(?:[ \t]+-[^\s\"'$`;|&<>()\\]*)*[ \t]+)"  # a grep at the head of its command, and its option words
    r"(\"(?:[^\"$`\\]|\\[^$`])*\"|'[^']*')(?=[ \t]|$)")  # then a quoted pattern with no expansion in it: data, never run


_GREP_PATTERNS_ARE_DATA = False  # set by prints_sensitive for the length of one command, from _grep_patterns_are_data(the whole command)


_GREP_SAFE_COMMANDS = frozenset(("grep", "egrep", "fgrep", "head", "tail", "wc", "cut", "tr", "ls", "echo", "cat"))  # no sort/uniq (an output file), no rg (--pre runs a program), no sed/awk


_QUOTE_MARK = "\x00"  # stands for a whole quoted string in _grep_patterns_are_data; a command that holds it itself is never read as data


def _grep_patterns_are_data(cmd):
    """True when a quoted pattern after a plain grep may be read as data in this whole command: every command word is on the allowlist _GREP_SAFE_COMMANDS and the text holds nothing
    that could build another command word or that the quote walk of _without_quoted_grep_patterns cannot place (security review rounds 1 to 4 of PR 593)."""
    # Round 4 (an allowlist, after three rounds of a denylist that each lost to a new way to write a command word): the pattern is data only when EVERY command word of the whole
    # command is a literal name from _GREP_SAFE_COMMANDS (tools that neither run another program nor make a file), and the text has none of what could build a command word or
    # open a nested context: `$`, a backtick, a parenthesis, a brace, a comment, a here-document, a backslash outside a quotation, an unbalanced quote, or a name=value prefix.
    # A quoted string counts as one inert word (`ha""sh` becomes haQsh, which is no tool on the list, so the gate is off).
    if _QUOTE_MARK in cmd:
        return False
    out, q, i = [], "", 0
    while i < len(cmd):
        c = cmd[i]
        if q:
            if c == q:
                q = ""
                out.append(_QUOTE_MARK)
            elif c in "$`":
                return False
            elif c == "\\" and q == '"':
                i += 1
        elif c in "\"'":
            q = c
        else:
            out.append(c)
        i += 1
    unq = "".join(out)
    if q or re.search(r"[$`(){}#\\]|<<", unq):  # a glob in a FILE word is fine; one in the command word is no name on the list, so it fails below
        return False
    if "&>" in unq:  # round 6: `&>FILE` is an output redirect that also reads like a separator before it; no form of it is allowed
        return False
    unq = re.sub(r"[0-9]*>&[0-9]+(?=[ \t;|&\n]|$)", " ", unq)  # `2>&1` is not a separator (a whole word only: `>&1/../x` keeps its `>` and fails below)
    unq = re.sub(r"[0-9]*>>?[ \t]*/dev/null(?=[ \t;|&\n]|$)", " ", unq)  # the one output target that makes no file
    if ">" in unq:  # round 5: any other output redirect could make a file named grep in a folder on the path
        return False
    for seg in re.split(r"[;|&\n]+", unq):
        words = seg.split()
        if not words or words[0] in _GREP_SAFE_COMMANDS:
            continue
        if words[0] == "cd" and len(words) == 2:
            continue
        # Round 5: a quoted word (the NUL mark) is never a sed or pytest option or script: `sed -n 1p "-i" f` and `sed -n 1p ""-i f` fail closed.
        if any(_QUOTE_MARK in w for w in words):
            return False
        # `sed -n 60,100p FILE` (a print of a line range, no option after it: GNU sed reads an option placed after the script, such as -i)
        if words[0] == "sed" and len(words) >= 3 and words[1] == "-n" and re.fullmatch(r"[0-9]+(,[0-9]+)?p", words[2]) and not any(w.startswith("-") for w in words[3:]):
            continue
        # `[timeout N] python3 -m pytest [-q|-x|-v|-p no:cacheprovider] FILE.py...`: the test run the lane itself uses. Options are a fixed list (no -c, -o, --rootdir, --config-file, other -p);
        # it runs test files that already exist, and a command that makes one is a separate command that this gate does not cover.
        rest = words[2:] if words[0] == "timeout" and len(words) > 4 and words[1].isdigit() else words
        if rest[:3] == ["python3", "-m", "pytest"]:
            args, ok, k = rest[3:], True, 0
            while k < len(args):
                if args[k] in ("-q", "-x", "-v", "-vv", "-s"):
                    k += 1
                elif args[k] == "-p" and k + 1 < len(args) and args[k + 1] == "no:cacheprovider":
                    k += 2
                elif re.fullmatch(r"(?!-)[\w./-]+\.py(::\w+)?", args[k]):  # (no leading dash: `-pevil.py` and `-c/tmp/x.py` are options)
                    k += 1
                else:
                    ok = False
                    break
            if ok:
                continue
        return False
    return True


def _without_quoted_grep_patterns(text):
    """`text` with the quoted pattern word of a plain grep (grep, egrep, fgrep, rg at the head of a command) replaced by PAT. 21 Dec 2026 (guard-328, item 3, hub refusal): the
    pattern `"diff -r\\|cmp -r\\|diff .*X/.claude"` was cut at its own `\\|` and the last piece read as a compare of a glob. A grep never runs its pattern, so the words in it name no
    compare. A pattern with a `$` or backtick in it, an unquoted pattern, and every file word and later command stay as written, so a read of a settings file still counts."""
    # Security review of the first version of this helper (21 Dec 2026): (1) a grep word INSIDE an earlier quoted string (`echo "; grep "; diff -r ~/.claude x; echo " "`) is not a command,
    # and its "pattern" reaches the real diff behind it, so a match counts only when the text before the grep word closes all its quotes (a backslash skips the next character outside
    # single quotes); an apostrophe in a comment or heredoc prose leaves a quote open and so keeps the text as written. (2) Anything that could make `grep` another command (a function,
    # an alias, a trap, eval, source, hash, enable, a PATH change) keeps the text as written.
    # Second review round: the gate (_grep_patterns_are_data) is read from the WHOLE command, which prints_sensitive sets before it looks at one segment at a time: a segment on its own
    # cannot see a `BASH_CMDS[grep]=...` or a `. file` in another segment. Every other caller leaves the flag off, so it keeps the text as written.
    if not _GREP_PATTERNS_ARE_DATA:
        return text

    def outside_quotes(prefix):
        q, i = "", 0
        while i < len(prefix):
            c = prefix[i]
            if q:
                if c == q:
                    q = ""
                elif c == "\\" and q == '"':
                    i += 1
            elif c == "\\":
                i += 1
            elif c in "\"'":
                q = c
            i += 1
        return not q

    out, last = [], 0
    for m in _QUOTED_GREP_PATTERN.finditer(text):
        prefix = text[:m.start(2)]
        if "\\" not in prefix and outside_quotes(prefix):  # a backslash before the grep word (an escaped quote, a continued line) is a text the walk cannot place
            out.append(text[last:m.start(3)] + "PAT")
            last = m.end(3)
    out.append(text[last:])
    return "".join(out)


def _compares_the_real_claude_folder_once(text):
    text = _without_quoted_grep_patterns(text)
    bare = _separators_are_bare(text)
    for seg in re.split(r"[;|&\n<>]", text):  # one command at a time: the words and flags that count are the ones after the comparing tool in its own command
        words = seg.replace("(", " ").replace(")", " ").replace("`", " ").split()
        for i, w in enumerate(words):
            if (os.path.basename(w.strip("'\"")) in _COMPARE_TOOLS and _is_gits_own_diff(words, i)
                    and any(_word_is_real_claude_folder(a, True) or sensitive_in(a, allow_throwaway=False) for a in words[i + 1:] if not a.startswith("-"))):
                return True  # security review of 1b3d38df: git diff of two paths outside a repository compares them as plain files (an implicit --no-index), so a word that IS the real .claude folder still counts
            if os.path.basename(w.strip("'\"")) in _COMPARE_TOOLS and not _is_gits_own_diff(words, i):  # `git diff` is git's own, not the comparing tool
                rest = words[i + 1:]
                if (os.path.basename(w.strip("'\"")) == "cmp" and not _cmp_prints_bytes(rest)
                        and bare and all(p in ("do", "then", "else", "!", "time", "{") for p in words[:i])  # cmp is the command, not an argument word (`cat cmp "$S"` reads $S; hub review of 74865b62)
                        and "$(" not in seg and "`" not in seg and "<(" not in text  # cmp names a missing operand in its error, so a substitution in an operand prints what it reads (hub review of PR 482)
                        and not any(_word_is_real_claude_folder(a, True) or sensitive_in(a, allow_throwaway=False) for a in rest if not a.startswith("-"))):
                    # 19 Dec 2026 (guard-328): plain cmp prints "differ: byte N, line M" or nothing, never a line of either file, so a variable, a glob or a cd beside it reads no folder
                    # to the screen. `continue`, not `break`: a later compare tool in the same segment (`cmp a b "$(diff -r x ~/.claude)"`) is still looked at. A word that IS the real
                    # .claude folder, or names a credential file, keeps the old reading (security review of the commit, 19 Dec 2026).
                    continue
                # recursive: a short flag holding r or R, or any abbreviation of --recursive that GNU diff accepts (--r, --rec, ...)
                recursive = any((a.startswith("-") and not a.startswith("--") and re.search(r"[rR]", a)) or (a.startswith("--r") and "--recursive".startswith(a)) for a in rest)
                # the words that name a path: plain words, and the value of an --opt=value word (--from-file=DIR, --to-file=DIR)
                paths = [a.partition("=")[2] if a.startswith("-") else a for a in rest]
                paths = [a for a in paths if a]
                if any(_word_is_real_claude_folder(a, recursive) for a in paths):
                    return True
                # fail closed for any compare whose folder we cannot place: a word holding a variable, a glob or a ~user form, a command substitution,
                # or a relative word after a cd, pushd or popd (a compare of FILE and DIR reads DIR/<name of FILE>, so this is not only for recursive ones)
                after_cd = re.search(r"(^|[\s;|&(])(cd|pushd|popd)(?=[\s;|&)]|$)", text) is not None
                # 20 Dec 2026 (guard-328, third false refusal): one `cd` to a folder named in plain words places every relative word after it, so a relative word is looked at where the
                # shell will put it, not refused for being relative. Any other cd (a variable, `cd -`, a second cd, pushd, popd) cannot be placed and keeps failing closed.
                base = _single_cd_target(text) if after_cd else None
                # (joined and resolved physically, security review of 1b3d38df: `..` after a folder that is a link goes where the link's target goes, not where the words go)
                if base and any(not a.startswith(("/", "~", "$", '"$', "-")) and any(_word_is_real_claude_folder(j, recursive) or sensitive_in(j, allow_throwaway=False)
                                                                                    for j in (os.path.normpath(os.path.join(base, a.strip("'\""))), os.path.realpath(os.path.join(base, a.strip("'\""))))) for a in paths):
                    return True
                # 21 Dec 2026 (guard-328, item 3): the substitution that counts is one among the compare's OWN operands (its error names a missing operand, and `diff a $(cat x)` reads x),
                # not the one the compare itself sits in: `n=$(diff a.md b.md | wc -l)` has a `$(` in the segment, in front of the tool, and names no operand that is a substitution
                operand_text = _text_after_compare_tool(seg, w, words[:i])
                if "`" in operand_text or "$(" in operand_text or any((_resolved_word(a.replace("\\$", "_")) is None and not (_variable_then_a_file_name(a) and not recursive)) or (after_cd and not base and not a.startswith(("/", "~", "$", '"$'))) for a in paths):  # a \$ is a literal dollar
                    return True
                break
    return False


def _text_after_compare_tool(seg, tool_word, words_before):
    """The text of seg after the comparing tool's own word (the n-th one, n counted from the words before it), so a `$(` or backtick in front of the tool (the substitution
    the compare sits in) is not read as one among its operands. The whole segment when the word cannot be placed: fails closed."""
    name = os.path.basename(tool_word.strip("'\""))
    nth = sum(1 for x in words_before if os.path.basename(x.strip("'\"")) == name)
    found = list(re.finditer(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", seg))
    return seg[found[nth].end():] if nth < len(found) else seg


def _variable_then_a_file_name(word):
    """`$S/f-main.txt`: a variable folder followed by a plain last name. That names a file under the folder, not the folder itself, so a compare reads exactly that file.
    Not `$D`, `${D}/`, `$D/..`, or a last name that holds a variable or glob of its own."""
    # Only one pair of double quotes around the whole word; no quote, backslash or other shell-special character inside a name, so the shell cannot join pieces into `.claude` or `..`.
    plain = r"[^/$`*?\[\]{}\"'\\!~#&;|<>()\s]+"
    m = re.fullmatch(r"(\"?)\$\{?\w+\}?((?:/" + plain + r")*)/(" + plain + r")(\"?)", word)
    return m is not None and m.group(1) == m.group(4) and m.group(3) not in (".", "..", ".claude")


def _could_be_a_folder(word):
    if word.startswith("-"):
        word = word.partition("=")[2]  # --opt=value: the value is a word of its own
        if not word:
            return False
    if word == "PATH":
        return False
    path = _resolved_word(word)
    if path is None:
        return True
    return os.path.basename(path) in (".claude", ".", "..") or os.path.isdir(path)


def _tail_follows_by_name(words):
    """True for a tail option that re-opens the file by NAME (-F, --follow=name, --retry, and every abbreviation GNU tail accepts): a link swapped in after the
    guard's check would then be followed to the real file. tail -f and --follow=descriptor keep the file they opened and are not this."""
    for w in words[1:]:
        if w == "--":
            break
        if w.startswith("--"):
            opt, _, val = w[2:].partition("=")
            if opt and "retry".startswith(opt):
                return True
            if opt and "follow".startswith(opt) and val[:1] in ("n", "N"):
                return True
        elif w.startswith("-") and "F" in w:
            return True
    return False


def _may_exempt_throwaway(text):
    if not text.isascii() or any(ord(c) < 32 and c not in "\t\n" for c in text):
        return False
    bare = _THROWAWAY_SETTINGS.sub("PATH", text)
    if _NOT_PLAIN.search(bare):
        return False
    for seg in re.split(r"[|;&\n]+", bare):
        for w in seg.replace("(", " ").replace(")", " ").split()[1:]:
            if _could_be_a_folder(w):
                return False
    for seg in re.split(r"[|;&\n]+", bare):
        words = seg.split()
        if words and words[0] not in _READ_ONLY_COMMANDS:
            return False
        if words and words[0] == "tail" and _tail_follows_by_name(words):
            return False
    return True


def _throwaway_settings(word):
    if not word.isascii() or ".." in word or "//" in word or re.search(r"[\\*?\[\]\s]", word):
        return False
    home = os.path.expanduser("~")
    path = word
    for lead in ("$HOME", "${HOME}", "~"):
        if path.startswith(lead + "/"):
            path = home + path[len(lead):]
            break
    if "$" in path or "~" in path or "{" in path or not path.startswith("/"):
        return False
    # The lanes folder under the real home's .claude is not a root: nothing here needs it (a lane's throwaway homes live in its scratchpad under ~/.claude-tmp), and a folder
    # under the real ~/.claude is the one place a throwaway home must not be (blind review, 17 Dec 2026).
    roots = (("/tmp", "/tmp/"), (os.path.join(home, ".claude-tmp"), os.path.join(home, ".claude-tmp") + "/"))
    for root, prefix in roots:
        if not path.startswith(prefix):
            continue
        rel = path[len(prefix):]
        before = rel.rsplit(".claude/", 1)[0].rstrip("/") if ".claude/" in rel else ""
        if not before or any(p.startswith(".") for p in before.split("/")):
            return False
        if os.path.realpath(os.path.join(prefix, before)) == os.path.realpath(home):
            return False  # the real home's own settings file, even where the home itself sits under /tmp (a test's made-up home)
        try:
            real = os.path.realpath(path)
            if not real.startswith(os.path.realpath(root) + os.sep):
                return False
            real_claude = os.path.realpath(os.path.join(home, ".claude"))  # a throwaway home whose .claude is a link into the real folder, where the home itself sits under the root
            if real == real_claude or real.startswith(real_claude + os.sep):
                return False
            st = os.lstat(path)  # a file that is not there yet is not exempt: the command being checked might be the one that links it to the real file
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                return False
        except OSError:
            return False
        return True
    return False


def sensitive_in(text, allow_throwaway=True):
    """Return the label of the first credential-bearing path mentioned in text, else None.
    allow_throwaway=False is for a part of a longer command line: the throwaway-file allowance is judged on the WHOLE line (prints_sensitive), because another part of
    the line (a mv, an ln, an rm, a cd) can change what that path is before the read happens (independent probe of c3fc5daa)."""
    if any(tool in text for tool in _COMPARE_TOOLS) and _compares_the_real_claude_folder(text):
        return ".claude/settings.json"
    if allow_throwaway and "settings" in text and _may_exempt_throwaway(text):
        text = _THROWAWAY_SETTINGS.sub(lambda m: "<throwaway-settings>" if _throwaway_settings(m.group(1)) else m.group(0), text)
    for m in (ENV_RE_WINDOWS if _windows_hint(text) else ENV_RE).finditer(text):
        if (m.group("suf") or "").lstrip(".") not in ENV_OK:
            return ".env" + (m.group("suf") or "")
    for name, rx in SENS:
        if rx.search(text):
            return name
    return None


def literal_value(val):
    v = val.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    if len(v) < 6 or v[0] in "$`/~" or v.startswith("./") or PLACEHOLDER.search(v):
        return False
    return not re.fullmatch(r"-?\d+(?:\.\d+)?|\d+/\d+|\d+%|true|false", v, re.I)  # (a count, a score N/M or a percentage is a label's value, not a secret: pass=100/100)


# A jq interpolation, \(.passed) or \(.a[0].n | length): the value ASSIGN reads stops at the first blank or closing bracket, so it is `\(` and a jq path that starts
# with a dot or a $ (a jq variable), and what follows it is the closing bracket or a blank (a pipe or a filter goes on inside the interpolation).
_JQ_INTERP = re.compile(r"\\\([.$][\w.\[\]$]*")


def _jq_interpolation(cmd, m):
    """True when the NAME=value match m is NAME=\\(.path) ... a jq string interpolation, not a literal value (guard-328 item 5, the hub's `pass=\\(N)/\\(M)`)."""
    after = cmd[m.end():m.end() + 1]
    return bool(_JQ_INTERP.fullmatch(m.group("val"))) and (after == ")" or after.isspace())


def find_token(text):
    for label, rx in TOKENS:
        if re.search(rx, text):
            return label
    return None


# Canva's export links (Jonathan, 30 Dec 2026, asked whether Canva's download links may pass the safety filter: "absolutely, pissed that it thinks it
# has to baby sit everything"). The signing parameters of an https link whose host is exactly export-download.canva.com belong to a link that opens one
# file and runs out within hours. Nothing else is let through: not a look-alike host, not that address as a path or a query value of another link, not
# the same key id anywhere else in the text. The host, the link, the pair and the value shapes are also in scripts/secret_scrubber.py; a test holds them equal.
CANVA_HOST = "export-download.canva.com"
CANVA_LINK = re.compile(r"""https://export-download\.canva\.com/(?:[^\s"'`<>\\]|\\u0026)*""")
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
    return bool(shape and re.fullmatch(shape, value)) and (name != "X-Amz-Security-Token" or not find_token(value))


def _canva_words(cmd):
    """The words of a command that are a Canva link and nothing else, as the shell reads them: quotes removed, so a link glued onto another address is
    not one. NAME=<link> counts only as an assignment at the start of a command, never as an argument (form data)."""
    text = re.sub(r"(?m)^[ \t]*#.*$", "", cmd.replace("\\\n", ""))
    lex = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    words, start = [], True
    for word in lex:
        if word and not word.strip("();<>|&\n"):
            start = "<" not in word and ">" not in word
            continue
        assigned = re.match(r"[A-Za-z_]\w*=", word) if start else None
        if assigned:
            value = word[assigned.end():]
        else:
            value = word[6:] if word.startswith("--url=") else word
            start = word in ("export", "local", "readonly")
        if CANVA_LINK.fullmatch(value):
            words.append(value)
    return words


def _signed_in_command(cmd):
    """cmd with the signed NAME=value pairs of its Canva links masked. A pair that also stands anywhere else in the command stays everywhere."""
    if CANVA_HOST not in cmd:
        return cmd
    try:
        words = _canva_words(cmd)
    except ValueError:      # quoting the shell reader cannot follow: judge the command as it is
        return cmd
    pairs = [p for w in words for p in SIGNED_PAIR.findall("?" + w.partition("#")[0].partition("?")[2]) if _is_signed(p)]
    for pair in sorted(set(pairs), key=len, reverse=True):
        if cmd.count(pair) == pairs.count(pair):
            cmd = cmd.replace(pair, "x")
    return cmd


def find_secret(cmd):
    cmd = _signed_in_command(cmd)      # the way back: a curl of an export link
    label = find_token(cmd)
    if label:
        return label
    pos = 0
    while True:
        m = ASSIGN.search(cmd, pos)
        if not m:
            break
        pos = m.end()
        val = m.group("val")
        # Only the 40 characters before the name matter; an "a" stands in for a cut so the ^ in CLOSES_STRING still means the start of the command.
        opened = CLOSES_STRING.search(("a" if m.start() > 40 else "") + cmd[max(0, m.start() - 40):m.start()]) if val[0] in "\"'" else None
        if opened and opened.group(1) == val[0]:
            # Claude_Commandz issue 239: in line.startswith("NAME=") or grep "^NAME=" the quote after the = closes a string opened
            # before the name; it does not open a value. A value glued to that closing quote (export "NAME="abc) is the GLUED scan below.
            pos = m.start("val") + 1
            continue
        if m.start() and cmd[m.start() - 1] in "?&" and URL_ID.match(val) and "://" in re.split(r"\s", cmd[:m.start()])[-1]:
            continue
        if not NAME_NOT_SECRET.search(m.group("name")) and literal_value(val) and not _jq_interpolation(cmd, m):
            return "literal value assigned to %s" % m.group("name").lstrip("-")[:40]
    for m in GLUED.finditer(cmd):
        # export "NAME="abc: bash joins the quoted name= to the word after it, so that word is the value (the quoted ASSIGN match above
        # needs a quoted value to close, and this one has none). A space, +, ., ), ], comma, ; & | } : < or > after the closing quote is code or text, not a value; any other character starts one.
        # Known limit: a password that itself starts with one of those characters, glued to a quoted NAME=, is not caught (main caught it only by accident).
        if not NAME_NOT_SECRET.search(m.group("name")) and literal_value(m.group("val")):
            return "literal value assigned to %s" % m.group("name").lstrip("-")[:40]
    for m in FLAG_SP.finditer(cmd):
        if literal_value(m.group("val")):
            return "literal value passed to a secret flag"
    return None


def split_segments(cmd):
    return split_segments_ops(cmd)[0]


def split_segments_ops(cmd):
    """The segments of split_segments, and for each one the separator character that stood in front of it ("" for the first)."""
    segs, ops, cur, q, i = [], [], [], None, 0
    last = ""
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and i + 1 < len(cmd) and cmd[i + 1] != "\n" and q != "'":
            cur.append(c + cmd[i + 1])  # Claude_Commandz issue 234: an escaped \& \; \| \" is part of its word, not a separator or a quote
            i += 2                      # (backslash-newline still ends the segment, so a path broken across lines is still cut apart)
            continue
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c in ";&|\n":
            segs.append("".join(cur))
            ops.append(last)
            last = c
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    segs.append("".join(cur))
    ops.append(last)
    return segs, ops


# Workspace issue 93: the mail tool's token (~/.config/afa/gmail/token.json) holds gmail.modify, a scope Google lets
# send mail with, and no Gmail scope that can still make drafts is send-free. The tool itself never sends, so the
# token is kept from everything else. A text check can't stop a command that builds its path or address at run time, so
# this is a backstop: the folder is an ALLOWLIST (a command that names it passes only as the mail tool, the masked
# viewer or a plain existence check), and a send address is refused wherever it is written out.
GMAIL_DIR = re.compile(r"(?<![\w-])afa/gmail(?![\w-])|(?<![\w-])gmail/(?:token|client|calendar-token)[\w.-]*\.json")
GMAIL_SEND = re.compile(r"(?:messages|drafts)/(?:[\w-]+/)?send(?![\w-])|(?:messages|drafts)(?:/[\w-]+)?:send(?![\w-])", re.I)
# Claude_Commandz issue 258: a Python Google client spells the same action as svc.users().messages().send(...) (or .drafts().send), a Node one
# as gmail.users.messages.send(...), with no REST path in it. GMAIL_SEND_CALL is the call across spaces and rows (the resource fetched by getattr
# too, the method held as a reference or fetched by getattr). A messages() or drafts() resource and a .send somewhere in the same text
# (GMAIL_RESOURCE_CALL, GMAIL_SEND_NAME), or a Google client marker with the words messages (or drafts) and send (GMAIL_CLIENT, GMAIL_RESOURCE_WORD,
# GMAIL_SEND_WORD), cover the call split over a variable or built by name; all of those refuse as unclear. Letters are NFKC-folded first, as Python
# does for identifiers (a fullwidth s in .send runs as .send).
GMAIL_SEND_CALL = re.compile(r"(?<![\w-])(?:messages|drafts)\s*\)?\s*(?:\(\s*\))?\s*\.\s*send(?![\w-])|"
                             r"(?<![\w-])(?:messages|drafts)\s*\)?\s*\(\s*\)\s*,\s*send(?![\w-])", re.I)
GMAIL_RESOURCE_CALL = re.compile(r"(?<![\w-])(?:messages|drafts)\s*\)?\s*\(\s*\)", re.I)
GMAIL_SEND_NAME = re.compile(r"[.,]\s*send(?![\w-])", re.I)
GMAIL_CLIENT = re.compile(r"googleapiclient|googleapis|users\s*\(|build\s*\(\s*gmail", re.I)
GMAIL_RESOURCE_WORD = re.compile(r"(?<![\w-])(?:messages|drafts)(?![\w-])", re.I)
GMAIL_SEND_WORD = re.compile(r"(?<![\w-])send(?![\w-])", re.I)
GMAIL_PLAIN = {"ls", "stat", "test", "[", "[[", "realpath", "readlink"}  # none of these reads a file's content (wc, du and file can)
GMAIL_SCRIPTS = ("~/.claude/scripts/redact_view.py", "~/.claude/scripts/gmail_api.py")  # the only scripts that may run against the folder
GMAIL_QUOTE_WORDS = {"grep", "rg", "git"}  # a quoted mention (a search pattern, a commit message) is not a call
GMAIL_GIT_QUOTING = {"commit", "tag", "status"}  # git subcommands that take a message and run no pager, diff driver or alias
GMAIL_ENV_INJECT = re.compile(r"(?<![\w-])(?:PYTHON\w*|LD_\w+|BASH_ENV|GIT_\w+)=")  # variables that make an allowed script load other code
GMAIL_GLOB = re.compile(r"[*?\[{]")
GLOB_BUDGET = 3.0  # seconds of the hook's life that the optional glob walks (a relative word tried from / and every parent) may use, in all
_GLOB_END = []


GLOB_DIR_LIMIT = 20000


def _glob_dir_too_big(pattern):
    """True when the folder a glob word first lists (the part before its first wildcard) holds more than GLOB_DIR_LIMIT entries: one such listing (a scratch folder
    of a million files) outlives the hook's time limit, so the optional walk leaves it alone. The count stops at the limit."""
    try:
        m = GMAIL_GLOB.search(pattern)
        head = pattern[:m.start()] if m else pattern
        folder = os.path.dirname(head) if not head.endswith(os.sep) else head
        n = 0
        with os.scandir(folder or ".") as it:
            for _ in it:
                n += 1
                if n > GLOB_DIR_LIMIT:
                    return True
    except OSError:
        return False
    return False


def _glob_deadline():
    """The moment the optional glob walks stop: GLOB_BUDGET seconds after the first one asked."""
    if not _GLOB_END:
        _GLOB_END.append(time.monotonic() + GLOB_BUDGET)
    return _GLOB_END[0]
GMAIL_AFA_GLOB = re.compile(r"\.con(?:(?:f(?:ig?)?)?[*?\[{]|[^\s/]*[$`\\][^\s/]*[*?\[{])[^\s/]*/|\.config/[^\s/]*[*?\[{][^\s/]*/|\.config/afa/[^\s]*[*?\[{]|\.config/af[^\s/]*[*?\[{]")  # a glob that can land on ~/.config/afa/gmail
# Issue 307 (29 Nov 2026): the text between .con and the first glob character has to be the start of "fig" (.con*/, .conf?/, .con[f]ig/) or hold an expansion (.con$x*/):
# any other letters there can never be .config, and a jq filter such as (.check_runs|group_by(.conclusion)|map(.[0].conclusion//..)) was refused for its .con...[0]...conclusion/
ALIAS_DEFINER = re.compile(r"(?<![\w.-])(?:alias|BASH_ALIASES|eval|source|expand_aliases|BASH_ENV)(?![\w-])|(?:^|[\s;&|(])\.\s+(?:--(?![\w-])|-p(?!\w)|-(?![\w-])|[^\s-])|\.(?:bashrc|bash_profile|bash_login|profile|zshrc|zshenv)(?![\w-])")  # a way to put text into the shell's alias table or its input
# ALIAS_DEFINER is also searched with quotes and backslashes removed (al""ias), and with _echo_shadowed (set -o posix, shopt, builtin, command);
# a command word that starts with a variable ($a$b x=...) can build the word alias at run time. The dot-source alternative also matches
# find . -name x: that only widens the quote-blind pass, which refuses any piece that names or globs into the token folder.
# A dot followed by an option word (. -x, . --no-banner, find . -name x, docker run image dir . --redact) is not a source: bash and dash both
# refuse ". -x" as an invalid option (tested), so the alternative needs a file word that does not start like an option. These still count: ". -- x", ". --$y"
# (the expansion may split into -- and a file), ". -p dir file" (bash 5.3 source -p), ". -" and every word that starts with a letter, a digit or a path.
VARIABLE_COMMAND_WORD = re.compile(r"(?:^|[;&|\n){!]|(?<![\w.-])\(|(?<![\w.-])(?:then|do|else|elif|if|while|until|in)\(?|(?<![\w.-])time(?:[ \t]+-p)?(?:[ \t]+--)?[ \t]*\(?|(?<![\w.-])coproc(?:[ \t]+\w+)?[ \t]*\(?)[ \t]*"
                                   r"(?:(?:[A-Za-z_]\w*=\S*|\d*[<>]+&?[ \t]*\S+|\{\w+\}[<>]+&?[ \t]*\S+|&>>?[ \t]*\S+)[ \t]+)*[\w.-]*[$`{*?\[]")  # assignments and redirects (a space before the target too) may stand in front
# the same, widened after the second security scan: any command word that holds a $, a backtick or a brace (al$b, `echo alias`, {ali,as}) can build the word alias
# Security scan of the 241 fix: a function (ls() { cat "$@"; }), hash, export and a changed PATH or ENV also make a command word run something else.
QUOTE_SHIFTER = re.compile(r"\$\(|`|\$['\"]")  # a command substitution, a backtick, or an ANSI-C ($'..') or locale ($"..") quoted word
NAME_SHADOW = re.compile(r"[\w.-]+[ \t]*\([ \t]*\)|(?<![\w.-])(?:hash|export|enable|unalias)(?![\w-])|(?<![\w-])(?:PATH|ENV|BASH_FUNC\w*)=")
GMAIL_CD_CONFIG = re.compile(r"(?:^|[\s;&|])(?:cd|pushd)\s+[^\s;&|]*\.config(?:/afa)?/?(?=\s|;|&|\||$)")  # a cd into the folder's parents


_ANSI_ESC = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def _ansi_c_decode(m):
    """The text a $'..' word holds once bash has read its escapes (\\xHH, \\NNN, \\uHHHH, \\n, \\' and so on); an unknown escape keeps its letter."""
    s, out, i = m.group(1), [], 0
    while i < len(s):
        c = s[i]
        if c != "\\" or i + 1 >= len(s):
            out.append(c)
            i += 1
            continue
        d = s[i + 1]
        num = re.match(r"x[0-9a-fA-F]{1,2}|[0-7]{1,3}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}", s[i + 1:])
        if num:
            t = num.group(0)
            try:
                out.append(chr(int(t[1:], 16) if t[0] in "xuU" else int(t, 8) & 0xFF))
            except (ValueError, OverflowError):
                out.append("?")
            i += 1 + len(t)
        else:
            out.append(_ANSI_ESC.get(d, d))
            i += 2
    return "".join(out)


def names_send(norm):
    """True when text (already through gmail_norm) writes a Gmail send address, or calls a Google client's send (issue 258)."""
    norm = unicodedata.normalize("NFKC", norm)
    return bool(GMAIL_SEND.search(norm) or GMAIL_SEND_CALL.search(norm) or (GMAIL_RESOURCE_CALL.search(norm) and GMAIL_SEND_NAME.search(norm))
                or (GMAIL_CLIENT.search(norm) and GMAIL_RESOURCE_WORD.search(norm) and GMAIL_SEND_WORD.search(norm)))


def gmail_norm(text):
    """The text as the shell would spell the path: $'..' escapes decoded, a $ before a quote gone, quotes and backslashes gone, ~ and $HOME written out, ./ and x/../ folded."""
    home = os.path.expanduser("~")
    t = re.sub(r"\$'((?:[^'\\]|\\.)*)'", _ansi_c_decode, text)  # issue 236: $'fa' is fa, $'\x61' is a
    t = re.sub(r"\$(?=[\"'])", "", t)  # $"fa" and a $' left over are the plain quote
    t = re.sub(r"[\"'\\]", "", t)
    t = re.sub(r"\$\{?HOME\}?|(?<![\w])~(?=/|\s|$)", home, t)
    t = re.sub(r"/{2,}", "/", t)
    t = re.sub(r"/\./", "/", t)
    while True:
        folded = re.sub(r"/[^/\s]+/\.\./", "/", t, count=1)
        if folded == t:
            return t
        t = folded


def gmail_words(seg):
    """The command's words with leading VAR=value assignments dropped; None when the segment can't be split."""
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return None
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        words.pop(0)
    return words


LANE_SH = "~/.claude/scripts/lane.sh"  # the installed lane tool: only this file, found by its real path, gets the --send exemption (security review of PR 318: a file named lane.sh anywhere is not it)


HOME_SAFE_COMMANDS = {"cd", "echo", "printf", "true", "false", "sleep", "date", "pwd", "ls", "cat", "head", "tail", "wc", "grep", "rg", "sed", "awk", "jq", "tr",
                      "sort", "uniq", "cut", "cmp", "diff", "mkdir", "touch", "tee", "gh", "git", "python3", "python", "lane.sh"}  # plain programs; none can assign a shell variable


def _home_may_change(text):
    """True unless the command is provably unable to change HOME before a ~ in it is expanded (security review of PR 321, second and third findings). A closed
    rule, not a list of ways to assign HOME: every segment must start (after plain NAME=value words) with either a path to a program (an outside program cannot
    change this shell's variables) or one of HOME_SAFE_COMMANDS; so a builtin (export, declare, eval, read, let, trap, wait, [[ ...), a { group, a function
    definition or a compound command is refused. No word may hold a [ (an array subscript is arithmetic: a[HOME=1]=x), a ${ or a (( ), or assign HOME
    (quotes are removed first: H""OME=/x is HOME=/x), and printf -v is refused. A command that cannot be read as words counts as changing it."""
    for seg in split_segments(text):
        try:
            words = shlex.split(seg, posix=True, comments=False)
        except ValueError:
            return True
        if any(re.search(r"\bHOME\+?=|\[|\$\{|\(\(", w) for w in words):
            return True
        i = 0
        while i < len(words) and re.match(r"[A-Za-z_][A-Za-z0-9_]*\+?=", words[i]):
            i += 1  # f=~/x or n=HO: a plain variable other than HOME (checked above), set for the command or for the shell
        if i >= len(words):
            continue
        first = words[i]
        if re.search(r"[$`]", first) or not ("/" in first or first in HOME_SAFE_COMMANDS):
            return True
        if first == "printf" and any(x.startswith("-v") for x in words[i + 1:i + 3]):
            return True
    return False


def _is_lane_send(words, seg, whole=""):
    """True when words (split from seg) run the installed lane.sh with --send. A bare name is looked up on PATH and a relative one starts in the shell's folder,
    not the hook's, so neither is trusted; the command word must be written as ~/... or /... with no quote or backslash in it (bash does not expand a quoted ~)
    (security review of PR 321). A ~/ command word is trusted only when nothing in the full command (whole) could change HOME first (_home_may_change); a /... one
    does not depend on HOME."""
    if len(words) < 3 or words[1] != "--send":
        return False
    return _is_installed_lane_sh(words, seg, whole)


def _is_installed_lane_sh(words, seg, whole=""):
    """True when the command word of seg is the installed lane.sh (see _is_lane_send for why each condition)."""
    if not words or os.path.basename(words[0]) != "lane.sh":
        return False
    if words[0].startswith("~") and _home_may_change(whole or seg):
        return False
    m = re.match(r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(\S+)", seg)
    if not m or m.group(1) != words[0] or not m.group(1).startswith(("/", "~/")) or re.search(r"[\"'\\$`*?\[\]{}()]", m.group(1)):
        return False
    try:
        return os.path.realpath(os.path.expanduser(words[0])) == os.path.realpath(os.path.expanduser(LANE_SH))
    except (OSError, ValueError):
        return False


# lane.sh options that start a lane and take no path: a closed list, so a start with an option that widens what the lane may read or write is not covered
_LANE_START_FLAGS = {"--dry-run", "--connectors", "--no-connectors", "--console", "--headless", "--interactive"}
_LANE_START_VALUE_FLAGS = {"--engine": {"claude", "codex", "copilot", "agy", "opencode", "local", "cc-local"}}
_LANE_START_WORD = re.compile(r"[A-Za-z0-9~/][\w.@:=~/-]*")


def _is_lane_start(words, seg, whole=""):
    """True when words (split from seg) start a lane with the installed lane.sh: lane.sh [--engine NAME | --dry-run | ...] LANE [DIR MODEL PROMPT_FILE].
    Like --send it hands a prompt to another session (that session's own guard reads whatever it then runs), so it never prints a file the prompt names
    (hub case of 18 Dec 2026: a prose heredoc writing a lane's prompt.md, then lane.sh --engine opencode NAME, was refused for the settings file the prompt
    mentioned). The command word is trusted exactly as _is_lane_send trusts it; the options are a closed list; every other word is one plain word with no
    $, quote, backtick, redirect or glob, and at most four of them follow the options."""
    if len(words) < 2 or not _is_installed_lane_sh(words, seg, whole):
        return False
    rest, i = [], 1
    while i < len(words):
        w = words[i]
        if w in _LANE_START_FLAGS:
            i += 1
        elif w in _LANE_START_VALUE_FLAGS:
            if i + 1 >= len(words) or words[i + 1] not in _LANE_START_VALUE_FLAGS[w]:
                return False
            i += 2
        elif w.startswith("-"):
            return False
        else:
            rest = words[i:]
            break
    return 1 <= len(rest) <= 4 and all(_LANE_START_WORD.fullmatch(w) for w in rest) and not re.search(r"[<>$`\\\"'*?\[\]{}()|&;]", seg)


def gmail_segment_ok(seg, whole=""):
    """A segment that names the token folder is fine only as the mail tool, the masked viewer or a plain check."""
    if "$(" in seg or "`" in seg or "<" in seg:  # a substitution, or any input redirect, here-document or here-string
        return False
    if GMAIL_GLOB.search(seg) and GMAIL_AFA_GLOB.search(gmail_norm(seg)):  # a glob can reach the folder without naming it
        return False
    words = gmail_words(seg)
    if not words:
        return False
    first = os.path.basename(words[0])
    if _is_lane_send(words, seg, whole):
        # lane.sh --send NAME 'text' types the text into another session as a message: it never opens a file the text names. Single-quoted text is data
        # (the '\'' and '"'"' joins are part of it), and so is double-quoted text with no $, backtick or backslash in it (hub case FA2c, 29 Nov 2026);
        # whatever is left outside those quotes must not hold a $, a backtick, a redirect or the folder's name, or it is refused as before
        outside = re.sub(r"'[^']*'", "", re.sub(r"'(?:\\'|\"'\")'", "", seg))
        outside = re.sub(r"\"[^\"$`\\]*\"", "", outside)
        return not re.search(r"[$`<>\\]", outside) and not (GMAIL_DIR.search(gmail_norm(outside)) or GMAIL_AFA_GLOB.search(gmail_norm(outside)) or GMAIL_CD_CONFIG.search(gmail_norm(outside)))
    if first in GMAIL_PLAIN:
        return True
    if first in {"grep", "rg"}:
        return bool(GREP_QUIET.search(" ".join(words[1:])))
    if re.fullmatch(r"python[\d.]*", first):
        try:
            lead = shlex.split(seg, posix=True)
        except ValueError:
            return False
        for w in lead:  # only AFA_GMAIL_DIR may be set in front: PYTHONPATH, PYTHONSTARTUP and the like load other code
            if not re.match(r"^[A-Za-z_]\w*=", w):
                break
            if not w.startswith("AFA_GMAIL_DIR="):
                return False
        script = None
        for w in words[1:]:
            if w in ("-I", "-u", "-B", "-E", "-s", "-S", "-O", "-OO"):
                continue
            if w.startswith("-"):  # -c, -m, - (the script on stdin) and everything else
                return False
            script = w
            break
        if script is None:
            return False
        real = os.path.realpath(os.path.expanduser(gmail_norm(script)))
        return real in {os.path.realpath(os.path.expanduser(p)) for p in GMAIL_SCRIPTS}
    return False


_FIND_NEVER_OK = re.compile(r"^-(?:exec|execdir|ok|okdir|fprint\w*|fls|delete|files0-from|mindepth|follow|H|L|D\w*|O\d*)$")
_FIND_PATH_ARG = re.compile(r"^-(?:i?name|i?path|i?wholename|i?regex|i?lname|regextype|type|xtype|user|group|perm|size|[acm](?:time|min)|newer\w*|samefile|printf)$")
_FIND_CONSUMERS = frozenset({"sort", "uniq", "head", "tail", "wc", "cut", "tr"})  # print or count the names they are given and never open one
_FIND_CONSUMER_BAD_WORD = re.compile(r"files0|^-[A-Za-z]*[oTS]|^--|[/~*?\[\]{}$`\\]")  # any long option: GNU getopt takes a unique prefix (--fil=- is --files0-from, --comp=PROG is --compress-program), so none is allowed (PR 509 review)
_FIND_CONSUMER_LONG_OK = frozenset({"--reverse", "--unique", "--numeric-sort", "--ignore-case", "--count", "--lines"})  # whole words only, never a prefix: each only orders or counts the names
_FIND_CONSUMER_LINES = re.compile(r"^--lines=[0-9]+$")


def _shallow_find_ok(segs, ops, k, cmd):
    """Hub job 1335 (b), 4 Dec 2026: segment k is one plain find over a parent of the mail token's folder (the afa folder, the config folder, home) that goes at most one
    level deep and has no action. It prints the names of that folder's own children and never enters the token folder or opens a file. So it is not a read of it.
    Everything else stays refused: a start word that is the token folder, below it, a glob, a variable or a symlink to it (every start word is resolved); no -maxdepth, a
    -maxdepth above 1 or given twice; any action that runs, deletes or writes (-exec, -execdir, -ok, -okdir, -delete, -fprint*, -fls, -files0-from); -L, -H, -follow
    and -mindepth; a $, backtick, redirect, heredoc or process substitution anywhere in the command (a name this prints could be used by the rest of it); and an output that
    feeds anything but sort, uniq, head, tail, wc, cut and tr, because a name printed here (the folder's own name) opens the folder as soon as a later command uses it."""
    if re.search(r"[$`<>]|\n", cmd):
        return False
    try:
        words = shlex.split(segs[k], posix=True)
    except ValueError:
        return False
    if len(words) < 2 or words[0] != "find":
        return False
    folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))
    i, starts = 1, []
    while i < len(words) and not words[i].startswith(("-", "(", "!")):
        starts.append(words[i])
        i += 1
    if not starts or any(GMAIL_GLOB.search(w) or "\\" in w for w in starts):
        return False
    for w in starts:
        real = os.path.realpath(os.path.expanduser(w))
        if real == folder or real.startswith(folder + os.sep) or not folder.startswith(real.rstrip(os.sep) + os.sep):
            return False  # the folder, below it, or a place that is not a parent of it
    depth, rest, j = [], words[i:], 0
    while j < len(rest):
        w = rest[j]
        if _FIND_NEVER_OK.match(w):
            return False
        if w == "-maxdepth":
            if j + 1 >= len(rest) or rest[j + 1] not in ("0", "1"):
                return False
            depth.append(rest[j + 1])
            j += 2
            continue
        if _FIND_PATH_ARG.match(w) and j + 1 < len(rest):
            arg = rest[j + 1]
            if "/" in arg or arg.startswith("~"):
                real = os.path.realpath(os.path.expanduser(arg))
                if real == folder or real.startswith(folder + os.sep):
                    return False
            j += 2
            continue
        if "/" in w or w.startswith("~"):  # any other path word is judged like a start word
            real = os.path.realpath(os.path.expanduser(w))
            if real == folder or real.startswith(folder + os.sep) or GMAIL_GLOB.search(w):
                return False
        j += 1
    if len(depth) != 1:
        return False
    n = k + 1
    while n < len(segs) and ops[n] == "|" and segs[n].strip():  # "||" leaves an empty segment between: that counts as feeding too
        try:
            nxt = shlex.split(segs[n], posix=True)
        except ValueError:
            return False
        if not nxt or nxt[0] not in _FIND_CONSUMERS:
            return False
        if any(_FIND_CONSUMER_BAD_WORD.search(w) and w not in _FIND_CONSUMER_LONG_OK and not _FIND_CONSUMER_LINES.match(w) for w in nxt[1:]):  # security review: sort or wc --files0-from opens the names it is fed; sort -o and -T write; a path or glob word names a file
            return False
        n += 1
    return not (n < len(segs) and ops[n] == "|")


# Claude_Commandz issue 238: Python's glob does not expand what bash expands before it globs: brace lists ({c,x}, {1..3}) and POSIX classes
# ([[:alpha:]]). bash_glob does both, bounded, and yields None (the caller refuses) for any form it does not understand.
POSIX_CLASSES = {"alpha": "a-zA-Z", "digit": "0-9", "alnum": "a-zA-Z0-9", "lower": "a-z", "upper": "A-Z", "xdigit": "0-9a-fA-F",
                 "word": "a-zA-Z0-9_", "punct": ":-@{-~_^!-/", "space": " \t\n", "blank": " \t", "print": " -~", "graph": "\"-~!", "cntrl": "\x00-\x1f"}
BRACE_LIMIT = 256


def _brace_expand(s, budget):
    """The bash brace expansion of s as a list, or None when it holds a form not understood or yields more than budget words."""
    depth, start = 0, None
    for i, c in enumerate(s):
        if c == "{":
            if depth == 0:
                start = i
            depth += 1
        elif c == "}" and depth:
            depth -= 1
            if depth == 0:
                inner = s[start + 1:i]
                parts, d, cur = [], 0, []
                for ch in inner:
                    if ch == "{":
                        d += 1
                    elif ch == "}":
                        d -= 1
                    if ch == "," and d == 0:
                        parts.append("".join(cur))
                        cur = []
                    else:
                        cur.append(ch)
                parts.append("".join(cur))
                if len(parts) == 1:
                    seq = re.fullmatch(r"(-?\d+)\.\.(-?\d+)|([A-Za-z])\.\.([A-Za-z])", inner)
                    if seq:
                        if seq.group(1) is not None:
                            a, b = int(seq.group(1)), int(seq.group(2))
                            if abs(b - a) >= budget:
                                return None
                            parts = [str(n) for n in (range(a, b + 1) if a <= b else range(a, b - 1, -1))]
                        else:
                            a, b = ord(seq.group(3)), ord(seq.group(4))
                            parts = [chr(n) for n in (range(a, b + 1) if a <= b else range(a, b - 1, -1))]
                    elif ".." in inner:
                        return None  # a sequence with a step or padding: not understood
                    else:
                        rest = _brace_expand(s[i + 1:], budget)  # a lone {word} is literal text in bash
                        return None if rest is None else [s[:i + 1] + r for r in rest]
                tails = _brace_expand(s[i + 1:], budget)
                if tails is None:
                    return None
                heads = []
                for p in parts:
                    sub = _brace_expand(p, budget)
                    if sub is None:
                        return None
                    heads += sub
                if len(heads) * len(tails) > budget:
                    return None
                return [s[:start] + h + t for h in heads for t in tails]
    return [s]


def _cwd_or_root():
    try:
        return os.getcwd()
    except OSError:
        return os.sep


def _newline_word_inert(w):
    """True for a glob word that holds a newline and still cannot match anything in or above the mail token's folder: a newline written in a pattern matches only a
    newline, unless it sits inside a bracket expression that has a range, a negation, a class or a collating symbol (or one that never closes), and no folder on the path
    to the token or inside it has a newline in its name. 1 Dec 2026 (notes-timber): a python -c program in double quotes, taken whole as one glob word, held a [. that
    bash_glob could not translate, so the program text was refused as 'a form not understood'. A word with a newline cannot be one word on a command line unless it is
    quoted, and a quoted word is not globbed; reading it as one is the safe side only while it could reach the folder, which this says it cannot."""
    if "\n" not in w:
        return False
    # A newline written outside every bracket expression is a literal newline, and it can match only a name that holds a newline (no folder on the path to the token
    # has one, checked below). A newline inside a bracket expression may be one member of a set, a range end or a negation that matches letters, so only a newline
    # outside every bracket counts. The span of the brackets is taken widest (first [ to last ], or to the end of the word when the last [ never closes), so a newline
    # is called outside only when it is outside under every reading of where one bracket ends. (1 Dec 2026, notes-timber: the program held [ ] pairs that spanned
    # lines and a hyphen, which the narrower test called a range, so the whole program text was refused; its first newline stands before any bracket.)
    first = w.find("[")
    if first >= 0:
        last = len(w) if w.rfind("[") > w.rfind("]") else w.rfind("]")
        if not any(c == "\n" and (k < first or k > last) for k, c in enumerate(w)):
            return False
    # Blind and security review of the commit: a folder with a newline in its name (a symlink to the token's parents, say) is a path a word like /tmp/a"<NL>"b/.c?nfig/...
    # can walk, and the newline there is quoted while the globs are not. So the text in front of the word's first newline must be plain (no glob character, no
    # brace, $, backtick or backslash), and the folder it names (from the folder the hook stands in, as the glob reading always did) must hold no entry whose name
    # starts with that last part and then a newline: the component that holds the first newline can match only such an entry. A program's text names none.
    prefix = w[:w.index("\n")]
    if glob_char(prefix) or EXT_GLOB_GROUP.search(prefix) or re.search(r"[{}$`\\]", prefix):
        return False
    dirpart, _slash, partial = prefix.rpartition("/")
    try:
        if any(name.startswith(partial + "\n") for name in os.listdir(dirpart or ("/" if _slash else "."))):
            return False
    except (FileNotFoundError, NotADirectoryError):
        pass  # (no such folder: nothing in it can match)
    except OSError:
        return False  # (a folder that cannot be listed, no permission or too many open files, is not an empty one: the word stays judged)
    try:
        folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))
        if "\n" in folder:
            return False
        for _root, dirs, files in os.walk(folder):
            if any("\n" in name for name in dirs + files):
                return False
    except OSError:
        return False
    return True


def bash_glob(pattern):
    """Yield every file the shell's glob would give for pattern after brace expansion and POSIX classes, and None once for a form not understood."""
    # 1 Dec 2026, notes-timber and notes-crash (the third time that program text was read as a glob word): a 5 KB node:test file edit in python3 -c "..." holds
    # { crash: .., chorus: .. } groups with commas, so the brace expansion below gave up (over BRACE_LIMIT) and the whole text was refused as 'a form not understood',
    # before the newline test further down could say the word is inert. The newline test is made on the word as typed too: no brace, $ or backtick stands before its
    # first newline (_newline_word_inert checks that), so every expansion of the braces after it keeps the same text up to the newline.
    if "\n" in pattern and _newline_word_inert(os.path.expanduser(gmail_norm(pattern))):
        return
    words = _brace_expand(pattern, BRACE_LIMIT)
    if words is None:
        yield None
        return
    for w in words:
        w = os.path.expanduser(gmail_norm(w))  # bash does tilde and $HOME after the braces: {~,x}/... and $HO{M,x}E/... are the home folder
        if _newline_word_inert(w):
            continue
        w0 = w
        w = None if len(w) > 2000 or w.count("[") > 64 else _bracket_translate(w)  # a word this long is not a path to read: refuse, and keep the hook inside its time limit
        if w is None:
            yield None
            return
        # Issue 260: bash 5.2.15 and 5.2.37 read an unclosed [. differently (h[[.a] is the letters h[ plus a bracket, or one bracket holding
        # [ . a), so both readings are followed and a file either one reaches counts.
        other = _bracket_translate(w0, outer_literal=False) if "[." in w0 else None
        for m in glob.iglob(w):
            yield m
        if other is not None and other != w:
            for m in glob.iglob(other):
                yield m


def _bracket_translate(w, outer_literal=True):
    """w with every bracket expression written the way Python's glob reads it (a ^ first is !, a POSIX class is its characters), or None
    for a form not translated exactly: an equivalence class [=x=], a collating symbol [.x.] or an unknown class name. A [:name:] outside
    a bracket is just an ordinary bracket and stays as it is."""
    out, i, n = [], 0, len(w)
    while i < n:
        c = w[i]
        if c != "[":
            out.append(c)
            i += 1
            continue
        j = i + 1
        neg = j < n and w[j] in "!^"
        if neg:
            j += 1
        body, wide = [], False
        if j < n and w[j] == "]":  # a ] first is a letter
            body.append("]")
            j += 1
        literal_outer = False
        while j < n and w[j] != "]":
            if w[j] == "[" and j + 1 < n and w[j + 1] in "=.":
                # Issue 260: [. and [= start a collating symbol or an equivalence class only when the matching .] or =] closes it; a bare [.name]
                # (a jq filter in a gh -q word) is an ordinary bracket. The search starts at the character after the [, so [.] is also refused.
                if w.find(w[j + 1] + "]", j + 1) >= 0:
                    return None
                if w[j + 1] == "." and outer_literal:
                    # bash 5.2.15 (checked): an unclosed [. makes the OUTER [ a literal letter and carries on just after it, so h[[.a] matches only the
                    # file named h[a. Python's glob would read one bracket, so the outer [ is written as [[] and the rest is read again from there.
                    literal_outer = True
                    break
                body.append(w[j])  # an unclosed [= is an ordinary letter of the bracket (and, with outer_literal False, an unclosed [. too: bash 5.2.37)
                j += 1
                continue
            if w[j] == "[" and j + 1 < n and w[j + 1] == ":":
                end = w.find(":]", j + 2)
                if end < 0:
                    body.append(w[j])
                    j += 1
                    continue
                name = w[j + 2:end]
                if name not in POSIX_CLASSES or (body and body[-1] == "-") or w[end + 2:end + 3] == "-":
                    return None  # an unknown name, or a class standing at the end of a range: not translated exactly
                body.append(POSIX_CLASSES[name])
                if name in ("punct", "graph", "print", "cntrl"):
                    wide = True  # these hold characters a Python bracket cannot spell ( ] \ ` and control bytes ): the whole bracket becomes ?, which can only match more
                j = end + 2
                continue
            body.append(w[j])
            j += 1
        if literal_outer:
            out.append("[[]")
            i += 1
            continue
        if j >= n:  # no closing ]: the [ is an ordinary letter
            out.append("[")
            i += 1
            continue
        out.append("?" if wide else "[" + ("!" if neg else "") + "".join(body) + "]")
        i = j + 1
    return "".join(out)


SHELLISH = {"bash", "sh", "zsh", "dash", "ksh", "eval", "source", ".", "xargs", "env", "python", "python3", "perl", "node", "ruby", "exec", "command", "builtin",
            "timeout", "nice", "nohup", "stdbuf", "setsid", "busybox", "fish", "csh", "tcsh", "awk", "gawk", "php", "lua", "pwsh", "ssh", "sudo", "doas"}
# Blind re-review of PR 266: the operator sits right after the parameter name (and a subscript); a lazy "anything up to ?" took the ? of a glob inside
# ${x/a/~/.?onfig/..} for the ${x?word} operator and rebuilt the wrong word
# (security review: ${!x:-w} is the indirect form, and a pattern may hold an escaped slash or a quote: ${x/a\/b/word}, ${x/"a/b"/word})
_EXPANSION_HEAD = r"\$\{!?(?:\w+|[@*#?$!-])(?:\[[^\]]*\])?"
_REPLACE_PAT = r"/[/#%]?(?:\\.|\"[^\"]*\"|'[^']*'|[^{}/\\\"'])*/"
EXPANSION_START = re.compile(_EXPANSION_HEAD + r"(?::?[-+=?]|" + _REPLACE_PAT + ")")  # ${x:-  ${x=  ${x?  ${x/pat/  ${x//pat/ : what follows is a word of its own
DEFAULT_EXPANSION = re.compile(_EXPANSION_HEAD + r":?[-+=?]([^{}]*)\}|" + _EXPANSION_HEAD + _REPLACE_PAT + r"([^{}]*)\}")  # ${x:-word} and ${x/pat/word}: the word is what runs when x is empty or matches


LOOP_KEYWORDS = {"do", "then", "else"}  # shell keywords that stand where a command can start: the next word is the command word


SEARCH_PROGRAMS = {"grep", "egrep", "fgrep", "rg", "ag", "ack"}  # programs whose words after the name are a pattern and files, never shell assignments


def _plain_substitutions(text):
    """True when every command substitution in the text is a plain one, so the quote state the text reader sees is the one the shell has: each $( stands outside
    any quotes, its body (up to the matching parenthesis) holds no quote, backslash or backtick and no $' or $", and the text has no backtick, no $' or $" anywhere
    outside it, no comment (a # starting a word, whose apostrophe the shell never reads as a quote) and no here-document. A quote opened and not closed counts as
    not plain. f=$(ls -t $d/x-*.txt | head -1) is plain; echo "$(cat x)" and `cat x` are not (issues 236, 237)."""
    if "<<" in text or re.search(r"(?:^|[\s;&|(])#", text) or re.search(r"\$\{[^}]*[\"']", text):
        return False  # (a quote inside ${..}, as in ${x:-"a)"}, is read by the shell and by this scan in different places)
    state, i, n = "", 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and state != "'":
            i += 2
            continue
        if state == "'":
            state = "" if c == "'" else state
        elif state == '"':
            if c == '"':
                state = ""
            elif c == "`" or text.startswith("$(", i):
                return False
        elif c in "'\"":
            state = c
        elif c == "`" or text.startswith(("$'", '$"'), i):
            return False
        elif text.startswith("$(", i):
            depth, j = 1, i + 2
            while j < n and depth:
                d = text[j]
                if d in "'\"`\\" or text.startswith(("$'", '$"'), j):
                    return False
                depth += (d == "(") - (d == ")")
                j += 1
            if depth or re.search(r"(?<![\w.-])case(?![\w-])", text[i + 2:j]):
                return False  # (a case pattern's ) closes nothing, so the matching parenthesis found above would be the wrong one)
            i = j
            continue
        i += 1
    return state == ""


def _name_rebindable(text, plain_ok=False):
    """True when the whole command text could change what a command name means: a function definition, an alias, eval, source, a startup file, export, hash, enable,
    a PATH or ENV assignment, a variable as the command word, or a quote that can shift. Empty text (no whole command known) counts as rebindable, so the exemption for
    the words after a search program is off whenever the caller did not say what the command was."""
    if not text:
        return True
    bare = re.sub(r"[\"'\\]", "", text)
    return bool(ALIAS_DEFINER.search(bare) or ALIAS_DEFINER.search(text) or _echo_shadowed(text) or VARIABLE_COMMAND_WORD.search(bare) or NAME_SHADOW.search(bare)
                or (QUOTE_SHIFTER.search(text) and not (plain_ok and _plain_substitutions(text))) or FUNCTION_DEFINITION.search(text) or re.search(r"(?<![\w.-])(?:declare|typeset|readonly|local)(?![\w-])", bare))


def _command_index(words):
    """Index of the command word: past NAME=value words and the command and builtin prefixes (with their options)."""
    i = 0
    while i < len(words):
        w = words[i]
        if (re.match(r"^[A-Za-z_]\w*=", w) or w in ("command", "builtin", "exec", "{", "(", "!", "if", "then", "do", "else", "elif", "while", "until", "time")
                or (i > 0 and words[i - 1] in ("command", "builtin") and w.startswith("-"))):
            i += 1
            continue
        break
    return i


_command_text = ""  # the whole command being read, set by gmail_credential_use, for the few checks that need more than one segment (TAR_OPTIONS)
TAR_LONG_OK = {"extract": False, "get": False, "verbose": False, "gzip": False, "bzip2": False, "xz": False, "keep-old-files": False,
               "no-same-owner": False, "preserve-permissions": False, "same-permissions": False,
               "directory": True, "file": True, "strip-components": True}  # the long options an extraction may carry (True: takes a value)
TAR_SHORT_OK = "xvzjJpkm"  # the single letters that stand alone in an extraction; f and C take a value and are read apart


ARCHIVERS = ("tar", "bsdtar", "gtar", "cpio", "zip", "7z")


def _archiver_index(words):
    """Index of the first word of the segment whose name is an archiver (len(words) when none). Not only the first word: any wrapper in front of it (NAME=value,
    env, nice, nohup, timeout 5, sudo, stdbuf, command, ..) runs the same archiver, and a list of wrappers and their options can never be complete (security review
    of PR 365), so the archiver is looked for as a word wherever it stands; a tar named as an argument of something else is read as a tar too; the -C of a word before it is then not tar's, which _tar_only_extracts refuses to exempt."""
    for i, w in enumerate(words):
        if os.path.basename(w) in ARCHIVERS:
            return i
    return len(words)


_QUOTED_HEREDOC = re.compile(r"<<-?[ \t]*(['\"])([A-Za-z_]\w*)\1")
_PYTHON_HEAD = re.compile(r"[ \t]*(?:[A-Za-z_]\w*=[\w./:,+@%-]*[ \t]+)*python[\d.]*(?=[ \t]|$)")  # (an assignment value is plain characters: a quote or $ in it could hold a space and the word python, `X='a python3 ' bash <<'PY'`: security notice on 8bac851. Space and tab only: bash splits words on nothing else, and \s also matches CR, form feed, vertical tab and a no-break space: fourth review)
_HEREDOC_REST = re.compile(r"(?:[ \t]*[0-9]?>>?[ \t]*[\w./~-]+|[ \t]*[0-9]?>&[0-9-])*[ \t]*(?:;|&&|&)?[ \t]*")


def _plain_last_segment(prefix):
    """The last simple command of prefix (split on ; & | and newline outside quotes), or None when the text is not plain: it ends inside a quote (a quote may span
    lines, so prefix is all the text before the heredoc, not one line), or holds a backslash, a backtick, $( , <( or >( ; a comment (an unquoted # at a word start) is
    skipped to its line end. Anything in which the shell could read the text differently from this scan gives None (second review of PR 451)."""
    q, start, i = None, 0, 0
    while i < len(prefix):
        c = prefix[i]
        if q == "'":
            q = None if c == "'" else q
        elif q == '"':
            if c in "\\`" or prefix.startswith(("$(", "${"), i):
                return None
            q = None if c == '"' else q
        elif c in "\\`()" or prefix.startswith(("${", "$'", '$"'), i):  # (any parenthesis: a subshell, a case arm, an arithmetic or substitution word; a ${..} word runs over lines and keeps its quotes live; $'..' has its own escapes)
            return None
        elif c in "'\"":
            q = c
        elif prefix.startswith(("$[", "((", "[["), i):
            return None  # arithmetic and test words are balanced units, and a # in them is not a comment (security notice on 840c054)
        elif c == "#" and not (i == 0 or prefix[i - 1] in " \t\n;&|("):
            return None  # a # inside a word, or right after ) } ]: it may start a comment (`(true)#`) or be part of a word; this scan cannot tell, so no stripping
        elif c == "#":
            nl = prefix.find("\n", i)
            if nl < 0:
                return None  # the comment runs to the end of the text before the heredoc, so it swallows the `<<'PY'` too: there is no heredoc (fifth review)
            if any(x in prefix[i:nl] for x in "'\"`$(){}[]\\"):
                return None  # a comment that holds a quote or a bracket may be no comment in a construct this scan does not read: no stripping
            i = nl - 1  # the newline itself is read next, as a separator
        elif c in ";&|\n":
            start = i + 1
        i += 1
    return None if q else prefix[start:]


def _quoted_python_heredoc(line, before=""):
    """The match of the quoted delimiter when line is, on its own, `[NAME=v ..] python[N.N] [args] <<'DELIM'` with only redirections, ; or && after it; else None.
    before is the text of the lines in front of it (it must be plain too: an open quote there would make this line a part of a string)."""
    if line.endswith("\\") or line.count("<<") != 1 or "<<<" in line:
        return None
    m = _QUOTED_HEREDOC.search(line)
    seg = _plain_last_segment(before + line[:m.start()]) if m else None
    if seg is None or not _PYTHON_HEAD.match(seg) or not _HEREDOC_REST.fullmatch(line[m.end():]):
        return None
    return m


def _without_quoted_python_bodies(text):
    """text with the body (and terminator line) of a heredoc taken out that is fed to python and has a quoted delimiter (<<'PY'): the shell expands nothing in such a
    body and python's words are not shell words. Only a line that is, in whole, one python command (a bare python, python3 or python3.13 word, no path) with that one
    heredoc counts (_quoted_python_heredoc); a line that continues on the next one with a backslash, a line with a second heredoc, any heredoc line already seen that was
    not taken out (its body may hold the line, or end after it), a body with no terminator line, a delimiter that is not quoted, and a heredoc for anything else
    (bash, sh, source, cat, curl) stay in the text. When in doubt the text stays (blind review of PR 451)."""
    lines = text.split("\n")
    out, k, other_heredoc, continued = [], 0, False, False
    while k < len(lines):
        line = lines[k]
        out.append(line)
        k += 1
        m = None if continued or other_heredoc else _quoted_python_heredoc(line, "".join(x + "\n" for x in out[:-1]))
        continued = line.endswith("\\")
        end = None
        if m:
            dash = "<<-" in line[m.start():m.end()]
            # bash ends the body at the delimiter alone on a line, or with leading tabs only for <<-: no other white space, no carriage return (second review of PR 451)
            end = next((j for j in range(k, len(lines)) if (lines[j].lstrip("\t") if dash else lines[j]) == m.group(2)), None)
        if end is not None:
            k = end + 1  # the body and the terminator line are left out
            continued = False
        elif "<<" in line:
            other_heredoc = True
    return "\n".join(out)


def _tar_only_extracts(words, lead, target=None):
    """True only when the whole tar command is plainly an extraction: a fail-closed allowlist (blind review of PR 362). Every word is read; one that is not on
    the list gives False, so a create run can never be taken for an extract run.
    Long options: exactly the names of TAR_LONG_OK, spelled in full (GNU tar accepts any unambiguous prefix, so --cre is create and is not on the list);
    --extract and --get set the mode, --directory, --file and --strip-components take a value (after = or as the next word).
    Short letters: x v z j J p k m, and f or C, which take the rest of their cluster, or the next word, as a value and never as mode letters (-fx names the
    archive x; -f -x names the archive -x). The old-style first word (tar xf a.tar) is read the same way, its values being the words after it. Anything
    else (c t r u d A T X b g H I K L N V F, a number, a glob, a lone -) gives False. No word other than the -C value (words[target], or the same text again) may
    hold a $ or a backtick (a variable could spell an option), and no TAR_OPTIONS anywhere in the command (it adds options of its own).
    Extraction writes into the -C folder and reads only the archive, which another check names."""
    if lead not in ("tar", "gtar", "bsdtar"):
        return False
    if target is not None and target < 1:
        return False  # a -C that stands before the tar word is a wrapper's own option (env -C DIR tar ...), not tar's; a negative index would also pick the wrong word (review 2 of PR 365)
    # TAR_OPTIONS adds options of its own. The text is read with its quotes and backslashes removed (TAR_OP""TIONS is that name), and a command that sets, exports
    # or builds a variable by any route (export, declare, env, set -a, printf -v, read, eval, source) is not given this exemption at all (security review of PR 362)
    # 2 Dec 2026 (lanewatch-flake lane's call, refused three times): the text that is read for those words leaves out the body of a python heredoc with a quoted delimiter.
    # Its words (a comment saying "set", a .read()) are python's, never the shell's, and python cannot set TAR_OPTIONS or rebind tar for the shell that runs it.
    text_read = _without_quoted_python_bodies(_command_text)
    plain = re.sub(r"[\"'\\]", "", text_read + " " + " ".join(words))
    # (also: alias, a function named tar, mapfile, local, trap, command, builtin, . as a command word, and the $'..' and $".." forms, which spell a word by escapes)
    raw = text_read + " " + " ".join(words)
    if ("TAR_OPTIONS" in plain or "$'" in raw or '$"' in raw
            or re.search(r"(?<![\w./:=-])(?:export|declare|typeset|readonly|env|eval|source|printf|read|set|exec|alias|unalias|mapfile|readarray|local|trap|function|command|builtin)(?![\w./:=-])", plain)
            or re.search(r"(?:^|[\s;&|(])\S*/(?:export|declare|typeset|readonly|env|eval|source|printf|read|set|exec|alias|mapfile|readarray)(?=[\s;&|)]|$)", plain)  # /usr/bin/env, /bin/printf
            or re.search(r"(?:^|[;&|\n(])\s*\.\s|\w\s*\(\s*\)", plain)):
        return False
    folder_word = words[target] if target is not None and target < len(words) else None
    for w in words:
        if w != folder_word and ("$" in w or "`" in w):  # (the caller may hand the same words more than once: a repeat of the folder word is still that word)
            return False
    extract = False
    owed = 0  # words still to be taken as the value of an option
    for k, w in enumerate(words[1:], 1):
        if owed:
            owed -= 1
            continue
        if w == "--":
            return False  # what follows is read as file names, so a later -C is no option: not an extraction this check can place
        elif w.startswith("--"):
            name, eq, _ = w[2:].partition("=")
            if name not in TAR_LONG_OK or (eq and not TAR_LONG_OK[name]):
                return False
            if name in ("extract", "get"):
                extract = True
            elif TAR_LONG_OK[name] and not eq:
                owed = 1
        elif k == target and w.startswith("-C") and len(w) > 2:
            continue  # -C$DIR: the folder glued on is the folder word itself (issue 44), as in -C $DIR
        elif w.startswith("-"):
            if not re.fullmatch(r"-[A-Za-z]+", w):
                return False
            cluster = w[1:]
            for n, c in enumerate(cluster):
                if c in TAR_SHORT_OK:
                    extract = extract or c == "x"
                elif c in "fC":
                    if n + 1 == len(cluster):
                        owed = 1
                    break  # the rest of the cluster is this letter's value
                else:
                    return False
        elif k == 1:
            if not re.fullmatch(r"[A-Za-z]+", w):
                return False  # GNU tar reads the first non-dash word as option letters whatever it holds ($M, c0f): only plain letters are placed (review 2 of PR 365)
            for c in w:
                if c in TAR_SHORT_OK:
                    extract = extract or c == "x"
                elif c in "fC":
                    owed += 1
                else:
                    return False
        # any other word is a file name to extract or a value already counted
    return extract and owed == 0


def _is_cd_segment(seg):
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return True  # unclear: counts as a cd, so later relative words are checked more widely
    i = _command_index(words)
    # a cd inside a group or compound command ((cd ~ && ..), { cd ~; .. }, if cd ~; then ..) counts too, and so does any cd word anywhere in the text
    return (i < len(words) and os.path.basename(words[i]).lstrip("({!") in ("cd", "pushd")) or bool(re.search(r"(?<![\w.-])(?:cd|pushd)(?![\w.-])", seg))


SCRIPT_RUNNERS = {"python", "python3", "perl", "node", "ruby", "bash", "sh"}  # bash and sh only on a plain .sh file with no option (2 Dec 2026, album-doctor-listens: nohup bash work/second/verify.sh)


def _runs_script_file(words, i, literal_vars=None):
    """True for `python3 [-I -u ..] ~/dir/name.py args`: an interpreter that is given a plain script file to run and no code of its own (-c, -e, -m, - for stdin,
    -i, a variable or a glob in the file name are all something else). Such a child cannot change this shell's options (the reason awk is left out, issue 307).
    literal_vars (1 Dec 2026, band-tracks n7: python3 -I $S/jsonmerge.py after S=/abs/folder): a leading $NAME or ${NAME} that the command assigns once to one literal
    absolute folder (_literal_path_vars) is that folder, so the word is the plain path it spells; any other variable in the name is still something else."""
    j = i + 1
    shell = os.path.basename(words[i]) in ("bash", "sh")
    while not shell and j < len(words) and re.fullmatch(r"-[IuBEsSqO]+", words[j]):  # (for a shell no option is skipped: -s reads the script from stdin, -c is code)
        j += 1
    if j >= len(words):
        return False
    word = words[j]
    if shell:
        return bool(re.fullmatch(r"(?:~|/)?[\w./-]*[\w-]\.sh", word)) and ".." not in word.split("/")
    if literal_vars:
        m = re.match(r"\$(?:\{(\w+)\}|(\w+))(?=/)", word)
        if m and (m.group(1) or m.group(2)) in literal_vars:
            word = literal_vars[m.group(1) or m.group(2)] + word[m.end():]
    return bool(re.fullmatch(r"(?:~|/)?[\w./-]*[\w-]\.(?:py|pl|js|mjs|rb)", word)) and ".." not in word.split("/")


def _script_file_written(text):
    """True when the same command writes or edits a script file (a redirect, tee, cp, mv, ln, install, dd, rsync, curl, wget, sed -i or a heredoc aimed at a
    .py .pl .js .mjs .rb or .sh name, or any heredoc at all): an interpreter run on a script file may then be running the very text an echo or printf wrote, so the
    text keeps its strict reading. Without such a write, `python3 ~/dir/tool.py ...` runs a file that is already there and a printf beside it is only prose
    (guard-redesign refusal 6, 4 Dec 2026: report_line.py set .. ; printf '..' "text naming the config folder" >> status.md)."""
    ext = r"\.(?:py|pl|js|mjs|rb|sh)\b"
    if re.search(r">[^;&|\n]*" + ext + r"|\b(?:tee|cp|mv|ln|install|dd|rsync|curl|wget|ditto|truncate|patch)\b|\bsed\s+(?:-\w*i|--in-place)|<<", text):
        return True  # (blind review, item 4: any copy, move or link counts, whatever its target's spelling: mv t.{txt,sh}, cp t.txt t.p''y, mv t.txt $n)
    for m in re.finditer(r">>?[ \t]*([^\s;&|<>()]*)", text):
        target = m.group(1)
        if not target:
            if text[m.end():m.end() + 1] != "&":
                return True
        elif target.startswith("&"):
            continue
        elif not re.fullmatch(r"[\w./~-]+", target):
            return True  # a redirect target that is not a plain literal name (a quote, a variable, a brace)
    return False


def _inline_head_ok(words, i, segs, ops, k):
    """Hub job, 30 Nov 2026 (band-tracks, 4:09 PM): `python3 [-I -u ..] -c CODE` that stands first in its own command (after a ; & newline or the start, never
    behind a | or |&), with no redirection of its own, reads nothing a grep or echo printed, so a quoted grep pattern earlier in the text is still only text. The
    code is its own argument and is read as it stands. Anything else (python3 -, -m, -i, a heredoc, a here-string, a pipe in) is not covered.
    Blind review of PR 362: a newline counts only when the text before it does not end in | or a backslash (a pipe or a continuation carries into the next line);
    nothing that opens a group or a compound command may stand before the python (a { ( do or then, here or in an earlier segment), since a pipe or a < on
    the enclosing group or loop reaches it; and python can still be handed text through a file written earlier, the same hole the scripts=True exemption has."""
    if words[i] not in ("python", "python3"):
        return False
    j = i + 1
    while j < len(words) and re.fullmatch(r"-[IuBEsSqO]+", words[j]):
        j += 1
    if not (j < len(words) and words[j] == "-c" and j + 1 < len(words)):
        return False
    if re.search(r"[<>]", segs[k]):  # a redirection of any kind: not read here
        return False
    if re.search(r"\$[\w{(@*#?!$-]|`", words[j + 1]):  # code built from other text (python3 -c "$(cat f)") is not code "as it stands"; a lone $ (a regex end) is text
        return False
    openers = ("{", "(", "!", "do", "then", "if", "elif", "else", "while", "until", "case", "select", "time", "for", "function", "exec")
    if any(w in openers or w.startswith(("(", "{")) for w in words[:i]):
        return False
    for earlier in segs[:k]:  # an opener or a bracket in an earlier segment (quoted text removed first: a quoted ( in a grep pattern is only text)
        bare = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", "''", earlier)
        if re.search(r"[(){}]|(?<![\w./-])(?:" + "|".join(openers[2:]) + r")(?![\w./-])", bare):
            return False
    op = ops[k]
    if op in ("", ";"):
        return True
    if op == "&":
        return segs[k - 1].strip() != "" or ops[k - 1] != "|"
    if op == "\n":
        j = k - 1
        while j >= 0 and segs[j].strip() == "":  # empty rows between: a | or |& there still feeds the next command
            if ops[j] == "|":
                return False
            j -= 1
        return j < 0 or not segs[j].rstrip().endswith("\\")
    return False


def _split_with_subs_masked(seg):
    """(words, bodies) of seg as shlex reads it after each $( ) span outside single quotes is written as one plain word, and the bodies of those spans; None when a span never
    closes or holds a case, a comment or a heredoc, or the words still cannot be read. Single-quoted text and $'..' text are copied through untouched (a $( there is only
    characters: PR 509 hub review), so a quote that bash reads differently from shlex still fails the split and the caller fails closed. A $( ) in double quotes or bare is
    read by bash in a context of its own; its body is returned so the caller judges it as a command of its own."""
    out, bodies, i, n, dq = [], [], 0, len(seg), False
    while i < n:
        c = seg[i]
        if c == "\\":
            out.append(seg[i:i + 2])
            i += 2
        elif not dq and c == "'":
            j = seg.find("'", i + 1)
            if j < 0:
                return None
            out.append(seg[i:j + 1])
            i = j + 1
        elif not dq and seg.startswith("$'", i):
            j = i + 2
            while j < n and seg[j] != "'":
                j += 2 if seg[j] == "\\" else 1
            if j >= n:
                return None
            out.append(seg[i:j + 1])
            i = j + 1
        elif c == '"':
            dq = not dq
            out.append(c)
            i += 1
        elif seg.startswith("$(", i) and not seg.startswith("$((", i):
            j = _sub_end(seg, i + 2)
            if j < 0:
                return None
            bodies.append(seg[i + 2:j - 1])
            out.append("SUBST")
            i = j
        else:
            out.append(c)
            i += 1
    try:
        return shlex.split("".join(out), posix=True), bodies
    except ValueError:
        return None


def _literal_vars_before(segs, ops, k, literal_vars):
    """The part of literal_vars that is already assigned when segment k runs (issue 49, follow-up to the review of PR 415): a name counts only when an earlier segment is
    a plain top-level assignment of it (NAME=.. alone, or after export/declare/local/readonly/typeset and other assignments) and everything between that segment and
    k is ; a newline or && (a pipe, an &, || or a group start/end in between, or an assignment that stands in a subshell, a function body, a compound command or quoted
    text, is not the shell that runs segment k). _literal_path_vars already limits the map to a name assigned once to a literal folder; this only places it."""
    if not literal_vars:
        return literal_vars
    keep = {}
    for name, value in literal_vars.items():
        pat = re.compile(r"\s*(?:(?:export|declare|local|readonly|typeset)\s+(?:-\w+\s+)*)?(?:[A-Za-z_]\w*=\S*\s+)*" + re.escape(name) + r"=")
        for j in range(k - 1, -1, -1):
            if not pat.match(segs[j]):
                continue
            between = "".join(ops[j + 1:k + 1])
            if re.fullmatch(r"(?:;|\n|&&)+", between):
                keep[name] = value
            break
    return keep


def _feeds_shell(text, ignore=(), scripts=False, inline_heads=False, literal_vars=None):
    """True when some segment of the text runs a shell, an interpreter or xargs: an echoed or here-string text is then code, not prose.
    ignore: command words not counted (issue 307: the trigger reading of _blank_data_args leaves awk out, a child that cannot change this shell's options).
    scripts: an interpreter run on a plain script file is not counted either (the same trigger reading; hub case 4, 29 Nov 2026: python3 ~/.claude/scripts/hub_digest.py
    --full > file, then awk over the file, armed the wide glob-option check through the awk program's own ( and |)."""
    segs, ops = split_segments_ops(text)
    for k, seg in enumerate(segs):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            masked = _split_with_subs_masked(seg)  # hub job 1335, 4 Dec 2026: a quote inside a $( ) inside double quotes is read in its own context by bash, not by shlex
            if masked is None:
                return True
            words, bodies = masked
            if any(_feeds_shell(b, ignore, scripts, inline_heads, literal_vars) for b in bodies):  # (PR 509 hub review: what a masked $( ) holds is judged too)
                return True
        i = _command_index(words)
        if scripts and i < len(words) and words[i] == "nohup" and i + 1 < len(words) and not words[i + 1].startswith("-"):
            # nohup CMD ..: what is read is CMD (2 Dec 2026, album-doctor-listens: nohup bash work/second/verify.sh > verify.log 2>&1 &); nohup takes no option that changes it
            words = words[i + 1:]
            i = _command_index(words)
        if scripts and i < len(words) and words[i] == "timeout":
            # timeout [-k N] [-s SIG] DURATION CMD ..: what is read is CMD (hub case E101, 29 Nov 2026: timeout 580 docker run ..); anything not plain is left as it was
            j = i + 1
            while j < len(words) and words[j] in ("-k", "-s", "--kill-after", "--signal", "--foreground", "--preserve-status", "-v", "--verbose"):
                j += 2 if words[j] in ("-k", "-s", "--kill-after", "--signal") else 1
            if j < len(words) and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", words[j]):
                words = words[j + 1:]
                i = _command_index(words)
        if i < len(words) and os.path.basename(words[i]) in SHELLISH and os.path.basename(words[i]) not in ignore:
            if scripts and words[i] in SCRIPT_RUNNERS and _runs_script_file(words, i, _literal_vars_before(segs, ops, k, literal_vars)):
                # a shell script file named in a write of the same text (> f.sh, tee, cp, mv, ln, install, dd, sed -i, a heredoc) may be the very text an echo wrote:
                # the shell keeps its strict reading then (python's file has always had the one hole noted above; a shell's is closed)
                if not (os.path.basename(words[i]) in ("bash", "sh") and re.search(r">[^;&|\n]*\.sh\b|\b(?:tee|cp|mv|ln|install|dd|rsync|curl|wget)\b[^;&|\n]*\.sh\b|\bsed\s+(?:-\w*i|--in-place)|<<", text)):
                    continue
            if inline_heads and _inline_head_ok(words, i, segs, ops, k):
                continue
            return True
    return False


def _python_word_count(text):
    """How many segments of text have python or python3 as their command word, read the way _feeds_shell reads them (shlex, _command_index, the basename), so a quoted
    or path-spelled python counts here though the scan of _inert_quoted_separators never sees it as one. A segment that cannot be read counts as a python."""
    segs, _ = split_segments_ops(text)
    count = 0
    for seg in segs:
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return 1 << 30
        i = _command_index(words)
        # (a timeout in front of a python is unwrapped by _feeds_shell, which then ignores the python: it is counted here, and the scan never approves one, so the text is left alone)
        if i < len(words) and (os.path.basename(words[i]) in ("python", "python3") or words[i] == "timeout"):
            count += 1
    return count


def _defaults_applied(c, empty=False):
    """The word with every ${x:-word} (and ${x/pat/word}) replaced by its word at once, innermost first; with empty, every other $name or ${..} removed."""
    for _ in range(40):
        m = DEFAULT_EXPANSION.search(c)
        if not m:
            break
        c = c[:m.start()] + (m.group(1) if m.group(1) is not None else m.group(2)) + c[m.end():]
    if empty:
        c = re.sub(r"\$\{[^{}]*\}|\$\w+", "", c)
    return c


def _pattern_reaches(folder, base, pattern, below_only=False):
    """True when a relative glob pattern, standing in base, can match the token folder, a folder above it or a path below it. The pattern's parts are
    matched against the folder's real parts with fnmatch, a part that starts with a dot matching only a part that starts with a literal dot (or [ or {),
    so nothing is walked on disk and */*/* from / is not a hit. Anything not understood is a hit."""
    if not (folder + os.sep).startswith(base.rstrip(os.sep) + os.sep):
        return False
    fparts = [c for c in folder[len(base.rstrip(os.sep)):].split(os.sep) if c]
    expanded = _brace_expand(pattern, BRACE_LIMIT)
    if expanded is None:
        return True
    for one in expanded:
        parts = [c for c in os.path.normpath(one).split(os.sep) if c not in ("", ".")]
        # what is left after normpath is a leading ../ (a brace form such as ..{,}/.?onfig or {..,x}/.?onfig expands to it here, where the caller's _rel_variants never saw it):
        # the parts without it are tried from this base, as _rel_variants does for a plain word, so ../*.md is ordinary and ..{,}/.?onfig/a?a/g?ail is not (security review)
        while parts and parts[0] == "..":
            parts.pop(0)
        if not parts or any(c == ".." for c in parts):
            continue
        if len(parts) < len(fparts) - (0 if below_only else 2):
            continue  # a pattern that stops above ~/.config lands on an ordinary folder (*/ from /), and one above the folder lands on a parent, which below_only does not count
        # security review of PR 266: each part is written the way Python's fnmatch reads a bracket ([^x] is [!x], a POSIX class is its characters) first;
        # a part that cannot be translated exactly is a hit. An unclosed [. is read both ways, as bash_glob does.
        readings = []
        for c in parts:
            first = _bracket_translate(c)
            if first is None:
                return True
            readings.append([first] + ([_bracket_translate(c, outer_literal=False)] if "[." in c else []))
        if any(r is None for rs in readings for r in rs):
            return True
        if parts and all(i >= len(fparts) or ((not fparts[i].startswith(".") or c.startswith((".", "[", "{"))) and any(fnmatch.fnmatchcase(fparts[i], r) for r in readings[i]))
                         for i, c in enumerate(parts)):
            return True
    return False


def _glob_part_names_token_folder(c):
    """True when a path part with a glob in it and a literal letter or digit (a?a, g?ail, .?onfig) can match afa, gmail or .config; one that cannot be
    translated exactly counts as a hit. A bare * or ?* has no literal and is ordinary."""
    if not GMAIL_GLOB.search(c) or not re.search(r"[A-Za-z0-9]", c):
        return False  # (letters inside a bracket count: [a][f][a] is afa)
    forms = _brace_expand(c, BRACE_LIMIT)
    if forms is None:
        return True
    for one in forms:
        t = _bracket_translate(one)
        if t is None:
            return True
        if any(fnmatch.fnmatchcase(name, t) for name in ("afa", "gmail") + ((".config",) if one.startswith((".", "[", "?")) else ())):
            return True
    return False


def _rel_variants(w):
    """A relative word and the same without its leading ../ parts: after a cd below home, ../.config is the home folder's .config."""
    norm = os.path.normpath(w) if w else w
    parts = [c for c in norm.split(os.sep) if c not in ("", ".", "..")]
    return {w, norm, os.sep.join(parts)} - {""}


GREP_NAMES = {"grep", "egrep", "fgrep"}
GREP_PLAIN_LONG = {"--color", "--colour", "--line-number", "--count", "--only-matching", "--ignore-case", "--extended-regexp", "--fixed-strings",
                   "--no-filename", "--with-filename", "--files-with-matches", "--files-without-match", "--quiet", "--silent", "--invert-match",
                   "--word-regexp", "--line-regexp", "--recursive", "--no-messages", "--null", "--text", "--binary", "--perl-regexp", "--basic-regexp"}


def _grep_parse(words):
    """Indexes of the words that are the PATTERN of a plain grep, egrep or fgrep: the first word that is not an option, or the argument of each -e. A pattern is a
    regular expression, so a space inside it (grep -oE 'x[^ ]*' f) does not start a second word and its pieces are not paths. Only the command word spelled
    exactly grep, egrep or fgrep counts. Any option this reader does not know leaves the set empty, so the words are judged as they were before. The files after
    the pattern, and the argument of -f (a file of patterns, read), are never in the set."""
    ci = _command_index(words)
    if ci >= len(words) or words[ci] not in GREP_NAMES:
        return set()
    out, file_given, i, dashdash = set(), False, ci + 1, False
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            dashdash = True
            break
        if w.startswith("--"):
            if w not in GREP_PLAIN_LONG:
                return set()
            i += 1
            continue
        if w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 1):
                if ch in "efmABCdD":
                    rest = w[k + 1:]
                    if ch == "e":
                        if rest or i + 1 >= len(words):
                            return set()  # -ePATTERN glued to its flag, or nothing after it: not read here
                        out.add(i + 1)
                    if ch == "f":
                        file_given = True
                    if not rest:
                        i += 1  # the separate argument
                    break
                if not ch.isalpha():
                    return set()
            i += 1
            continue
        break
    if not out and not file_given and i < len(words):
        if not dashdash and any(x.startswith("-") and len(x) > 1 for x in words[i + 1:]):
            return set()  # GNU grep reads an option after the first word too (grep x -e y f): then which word is the pattern is not read here
        out.add(i)
    return out


def _word_spans(seg):
    """[(start, end)] of each word of the segment as shlex.split(posix=True) cuts it: a run up to an unquoted space, quotes and backslashes kept inside the span."""
    spans, start, quote, i, n = [], None, "", 0, len(seg)
    while i < n:
        c = seg[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c.isspace():
            if start is not None:
                spans.append((start, i))
                start = None
        else:
            if start is None:
                start = i
            if c == "\\":
                i += 1
            elif c in "'\"":
                quote = c
        i += 1
    if start is not None:
        spans.append((start, n))
    return spans


def _grep_pattern_spans(seg):
    """(words, spans, pattern word indexes) of a segment that is a plain grep, with each span checked to be exactly its word; None when the segment is not one,
    or its words and the spans do not agree (then nothing in it is taken as an inert pattern)."""
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return None
    spans = _word_spans(seg)
    if len(spans) != len(words):
        return None
    try:
        if any(shlex.split(seg[a:b], posix=True) != [w] for (a, b), w in zip(spans, words)):
            return None
    except ValueError:
        return None
    return words, spans, _grep_parse(words)


def _without_inert_patterns(cmd):
    """The command with every plain grep's single-quoted pattern taken out. The detectors in _name_rebindable read the text quote-blind, so the | inside a quoted
    alternation ('(a[^ ]*|no-ai[^ ]*)') looks like a pipe in front of a command word that holds a glob. A pattern counts only at its own place: the word of its own
    segment that is exactly '...' (no quote inside it, nothing joined to it on either side), the segment standing once in the command; a pattern written any other
    way (double quotes, bare, or joined to other text) stays in the text, and so does a look-alike '...' anywhere else (review of 4 Dec 2026, blocking item 1)."""
    for seg in split_segments(cmd):
        got = _grep_pattern_spans(seg)
        if not got or not got[2] or cmd.count(seg) != 1:
            continue
        words, spans, pats = got
        reduced = seg
        for k in sorted(pats, reverse=True):
            a, b = spans[k]
            if "'" not in words[k] and seg[a:b] == "'" + words[k] + "'":
                reduced = reduced[:a] + reduced[b:]
        if reduced != seg:
            cmd = cmd.replace(seg, reduced, 1)
    return cmd


def _without_grep_pattern(seg, grep_ok=False):
    """The segment with the pattern word of a plain grep left out, only when grep_ok (the caller read the whole command and no detector of a rebound name fired
    on it: gmail_credential_use); any other segment is returned as it is."""
    if not grep_ok:
        return seg
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return seg
    skip = _grep_parse(words)
    return shlex.join([w for k, w in enumerate(words) if k not in skip]) if skip else seg


def _real_comment_lines(cmd):
    """The list of lines (one entry for each, so a repeated line counts twice) that bash itself reads as a comment in cmd (the text from a # that starts a word, up to the newline), or None when this plain reading is
    not sure of the command. It walks the text once as bash does: a quote runs to its closing quote, a backslash takes the next character, a heredoc with a
    quoted word is data up to its end word, a # after a blank (or at the start of a line) starts a comment. Anything that can move bash's quotes in a way
    this reading does not follow ($(, ${, $', $", a backtick, <(, >(, (( , an unquoted heredoc word, a quote that never closes) gives None, and the caller then
    refuses (blind review of PR 508, second round: whether a # is a comment is decided from the whole command and never from where the splitter cut it)."""
    if len(cmd) > 20000:
        return None
    comments, pending, i, n, at_word = [], [], 0, len(cmd), True
    while i < n:
        c = cmd[i]
        if c == "\\":
            i += 2
            at_word = False
        elif c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                return None
            i, at_word = j + 1, False
        elif c == '"':
            j = i + 1
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\":
                    j += 1
                elif cmd[j] in "$`":
                    return None
                j += 1
            if j >= n:
                return None
            i, at_word = j + 1, False
        elif c in "`" or cmd.startswith(("$(", "${", "$'", '$"', "<(", ">(", "(("), i):
            return None
        elif cmd.startswith("<<<", i):
            i, at_word = i + 3, False
        elif c == "<" and cmd.startswith("<<", i):
            m = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n$`\\]+)\")").match(cmd, i)
            if not m or (m.end() < n and cmd[m.end()] not in " \t\n;&|<>()"):
                return None  # an unquoted heredoc word, or one with anything but a blank or an operator after its closing quote (<<'EOF'.x is the word EOF.x): its body is expanded, so it is not read here
            if "\\" in (m.group(2) or m.group(3)) or "$" in (m.group(2) or m.group(3)):
                return None  # bash's quote removal on such an end word is not reproduced here (as _split_data_heredocs)
            pending.append((m.group(2) or m.group(3), bool(m.group(1))))
            i, at_word = m.end(), False
        elif c == "\n":
            i += 1
            for word, dash in pending:
                while i <= n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j < 0 else cmd[i:j]
                    i = n + 1 if j < 0 else j + 1
                    if (line.lstrip("\t") if dash else line) == word:
                        break
                else:
                    return None
                if i > n:
                    break
            pending = []
            at_word = True
        elif c == "#" and at_word:
            # (fourth blind review of PR 508: inside a [[ =~ ( group, an extglob group or the body of case, coproc, select or function, bash does not read a # as a
            # comment and a quote opens; _split_data_heredocs gives up on the same text, line "also $[ ] legacy arithmetic", so nothing is trusted here either)
            if re.search(r"[@?*+!<>]\(|\[\[|\(\(|\$\[|=~|(?<![\w.-])(?:case|coproc|select|function)(?![\w.-])", cmd[:i].replace("\\\n", "")):
                return None
            j = cmd.find("\n", i)
            comments.append((cmd[i:] if j < 0 else cmd[i:j]).strip())
            i = n if j < 0 else j
        else:
            at_word = c in " \t"
            i += 1
    return comments


def _all_copies_are_comments(line, cmd):
    """True when line is a comment bash reads in cmd AND every place the same text stands in cmd is such a comment: the segment gives no offset, so a copy of the
    comment's text inside a quote (second blind review of PR 508, third round) can't be told from the real one, and then nothing is trusted.
    (With a heredoc in the command the segments come from the continuation-joined code part but this walk reads the text as it stands: its backslash rule only errs toward refusing.)"""
    found = _real_comment_lines(cmd)
    return bool(found) and line in found and cmd.count(line) == found.count(line)


# The short options that take a value differ by program: GNU tar has H and L as values where bsdtar has none, and bsdtar has s where GNU tar has none. A word is
# read under each set and under their union, and every folder any reading finds is checked (security review of the issue 44 change).
_TAR_VALUE_SETS = ("bCfFgHIKLNTVX", "bCfIOsTX", "bCfFgHIKLNOsTVX")


def _tar_folders_inside_word(words, i, ai, alead):
    """Every (folder, after, holder) that words[i], a tar word, names without a -C word of its own: -C/dir (the folder glued on), a cluster such as
    -czCf DIR o.tgz or -czfC o.tgz DIR, and the old-style first word cCf DIR o.tgz or cfC o.tgz DIR (issue 44); an empty list when there is none. In a
    dashed cluster the first option that takes a value takes the rest of the word when there is any, else the next word, and every later one the next
    word after that; in the old-style word each takes a following word. Every C of the word counts, under every reading of which letters take a value.
    after is the index just past the folder's word."""
    if alead not in ("tar", "bsdtar", "gtar") or i <= ai:
        return []
    w = words[i]
    if w.startswith("-") and not w.startswith("--") and len(w) > 2 and w != "-C":
        letters, old_style = w[1:], False
    elif i == ai + 1 and w.isalpha() and "C" in w:
        letters, old_style = w, True
    else:
        return []
    found = []
    for value_letters in _TAR_VALUE_SETS:
        used = 0
        for k, ch in enumerate(letters):
            if ch not in value_letters:
                continue
            rest = letters[k + 1:]
            if rest and not old_style:
                if ch == "C":
                    found.append((rest, i + 1 + used, i))  # the rest of the word is this option's value: nothing is left to read
                break
            j = i + 1 + used
            if j >= len(words):
                break
            used += 1
            if ch == "C":
                found.append((words[j], j + 1, j))
    return list(dict.fromkeys(found))


def gmail_resolves_into_folder(seg, tolerant=False, rel=False, prose_ok=True, level=0, strict=False, grep_ok=False, _cmt=0):
    """True when a word of the segment, once globs are expanded and symlinks followed, is the token folder or lands inside it,
    or the segment is a cd/pushd into the folder or one of its parents (~/.config/afa, ~/.config). This looks at the real
    file system, so a spelling the text patterns miss (a symlink, a glob, a ./ or ../ path) is still seen.
    tolerant is for a line of an interpreter's heredoc body, which is that interpreter's code and not shell: a line the shell
    could not split (a lone apostrophe in a comment) is cut at quotes, brackets, commas and spaces, and every piece is still checked."""
    folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))
    parents = {os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))}
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        if not tolerant:
            # Hub refusal 24 (4 Dec 2026, a scaffolding command: cd ~/repos/x && ..., then a line "# gitignore: grimglow's minus the sections"): a comment with a lone
            # apostrophe can't be split as shell, but bash never parses it (and the segment splitter, which pairs quotes naively, then reads the apostrophe as a quote
            # that swallows the lines after it, so the comment and the real command under it arrive as ONE segment). Only a segment that STARTS with a # is taken this
            # way: its first line is the comment, which holds nothing that runs (no $, backtick or process substitution) and is still checked tolerantly as a row of text;
            # everything after the first newline is read again as the shell reads it, as segments of their own, each split and checked with no tolerance (a part that
            # can't be split is refused), and a cd in it is refused. A # after some command text is not trusted (blind review of PR 508: a # inside a nested quote of
            # ${x:-" #'"} is no comment and the lines after it run), so any other segment that can't be split can't be checked and is refused.
            first, nl, rest = seg.partition("\n")
            # (and the first line must be a line that bash reads as a comment in the WHOLE command, _real_comment_lines: the segment starts where the naive splitter
            # cut, and a # after an earlier comment's apostrophe can sit inside a quote bash sees; second blind review of PR 508)
            if (not re.match(r"[ \t]*#", first) or re.search(r"[$`\\]|[<>]\(", first) or _cmt > 20
                    or re.search(r"(?<![\w.-])(?:cd|pushd|popd)(?![\w.-])|[;&|]", first)
                    or not _all_copies_are_comments(first.strip(), _command_text)):
                return True  # a segment that can't be split can't be checked
            if gmail_resolves_into_folder(first, True, rel, prose_ok, level + 1, strict, grep_ok):
                return True
            for inner in (split_segments(rest) if rest.strip() else []):
                if not inner.strip():
                    continue
                if _is_cd_segment(inner) or gmail_resolves_into_folder(inner, False, rel, prose_ok, level, strict, grep_ok, _cmt + 1):
                    return True
            return False
        words = []
        # a row with a lone apostrophe, usually in a trailing comment: split what comes before each # or quote that could start the unsplittable
        # part, so a quoted glob in front (cat ~/.?on"f"ig/a?a/g?ail/token.json # it's) is still read as the shell reads it
        marks = list(re.finditer(r"[#'\"]", seg))
        if len(marks) > 64:
            return True  # too many to check in the hook's time: refuse rather than guess
        for m in marks:
            try:
                words += shlex.split(seg[:m.start()], posix=True)
            except ValueError:
                continue
    if tolerant:  # the pieces too, so open('/a/link/x') and a line the shell can't split are both followed to the real path
        # also the row with its quotes and backslashes removed, as bash would join a quoted glob (~/.?on"f"ig) into one word
        words = words + [w for w in re.split(r"[\s'\"(),;<>]+", seg) + re.split(r"[\s(),;<>]+", re.sub(r"[\"'\\]", "", seg)) if w]
    # Issue 257: a word that holds spaces is the text of a bash -c or sh -c argument or of a here-string (bash <<< 'cat ~/.?onfig/..'): it is a command
    # line of its own, so every piece of it is checked as a word as well. Too many pieces to check in the hook's time are refused.
    # Text that only prints or stores (echo, printf, cat and the like, gh issue, git commit) is prose, as in issues 228 and 235, and stays one word.
    lead = os.path.basename(words[0]) if words else ""
    prose = (lead in ECHO_WORDS or lead in HEREDOC_DATA_WORDS or (lead == "gh" and len(words) > 1 and words[1] in HEREDOC_DATA_GH)
             or (lead == "git" and len(words) > 1 and words[1] in GMAIL_GIT_QUOTING)) and not re.search(r"\$|[<>]\(|`", seg) and prose_ok  # any $ expansion (${ cmd; } too), or a shell later in the line that the text could be piped to, ends the prose exemption
    n_own = len(words)  # the words of the segment itself; the pieces of its spaced words follow them, each spaced word's pieces together (piece_group: which one)
    piece_group = []
    if not prose:
        # (the same word twice is one word: a row the shell could not split is cut at every quote above, and each cut repeats the words in front of it, so six
        # quoted strings with spaces and a lone apostrophe made 33 of them and passed the cap below; hub job 30 Nov 2026)
        skip_at = _grep_parse(words) if grep_ok and not tolerant else set()  # a grep's own pattern is a regex, not a command line (hub case, 4 Dec 2026)
        spaced = list(dict.fromkeys(w for k, w in enumerate(words) if re.search(r"\s", w) and k not in skip_at))
        n_own = len(words)
        for gi, w in enumerate(spaced):
            for piece in re.split(r"[\s;&|]+", w):
                if piece:
                    words.append(piece)
                    piece_group.append(gi)
        # Security review of PR 266: the text of a bash -c word or a here-string is a command line of its own, so its own cd words set the folder for
        # what follows it; it is read again as segments (two levels deep at most, and not past a size that fits the hook's time)
        if spaced and level < 2:
            if len(spaced) > 20 or sum(len(w) for w in spaced) > 8000:
                return True
            for w in spaced:
                inner_rel = rel
                for inner in split_segments(w):
                    # tolerant: a piece of ordinary text (a lone apostrophe in a message, an unbalanced quote in a regex) can't be split as shell and is
                    # not refused for that; it is cut at quotes and spaces and every piece is still checked as a path
                    if inner.strip() and gmail_resolves_into_folder(inner, True, inner_rel, prose_ok, level + 1):
                        return True
                    inner_rel = inner_rel or _is_cd_segment(inner)
        elif spaced and any(re.search(r"(?<![\w.-])(?:cd|pushd)(?![\w.-])", w) for w in spaced):
            return True  # blind re-review of PR 266: a cd three shells deep sets a folder the hook no longer follows, so it is refused rather than guessed
    elif level < 2:
        # Blind review of PR 266: prose that is echoed, stored or posted may still be code later (piped to a wrapped shell, written to a file and run),
        # whichever shell or wrapper that is, so the list of shells decides nothing here: a path-like glob piece of a spaced word that lands IN the
        # token folder (or below it) is refused; a mention of a parent folder (~/.config) is still prose
        paths = [piece for w in words if re.search(r"\s", w) for piece in re.split(r"[\s;&|]+", w)
                 if piece and re.search(r"[*?\[{]", piece) and ("/" in piece or piece.startswith(("~", ".")))]
        if len(paths) > 200:
            return True
        for piece in paths:
            if gmail_resolves_into_folder(shlex.quote(piece), True, rel, False, level + 1, True):
                return True
    if len(words) > 2000:
        return True
    ci = _command_index(words)  # past NAME=value words and command or builtin in front of cd
    cd = ci < len(words) and os.path.basename(words[ci]).lstrip("({!") in ("cd", "pushd")
    home = os.path.realpath(os.path.expanduser("~"))
    bases = {home, os.sep}  # a relative cd target starts wherever an earlier cd left the shell: home, every ancestor of it and / (not the token folder's own parents: cd .. from there is ordinary)
    up = home
    while os.path.dirname(up) != up:
        up = os.path.dirname(up)
        bases.add(up)

    def glob_inside(cand, cap_hit=True, below=False, limit=500):  # every file a glob word can match, expanded as bash would, is checked; a form not understood is refused,
        n = 0                                          # and so are too many matches unless cap_hit is False (then the first 500 are checked, the rest left alone)
        if not cap_hit and time.monotonic() > _glob_deadline():  # the walk from / and its ancestors for a word like s/^a: */p stats every top-level folder: a hook that outlives its time limit is worse than a guess the exact-parts check has already made
            return False
        if not cap_hit and _glob_dir_too_big(cand):
            return False
        for m in bash_glob(os.path.expanduser(gmail_norm(cand))):
            n += 1
            if m is None or inside(m, below):
                return True
            if n > limit:
                return cap_hit
        return False

    def absolute_glob_reaches(cand):  # issue 308: the word's every brace form, written out (~, ~user, ../), its leading literal parts resolved through any symlink, matched from /
        forms = _brace_expand(cand, BRACE_LIMIT)
        if forms is None:
            return True
        for one in forms:
            full = os.path.normpath(os.path.expanduser(gmail_norm(one)))
            if not full.startswith(os.sep) or not GMAIL_GLOB.search(full):
                continue
            parts = full.split(os.sep)
            k = next((j for j, c in enumerate(parts) if GMAIL_GLOB.search(c)), len(parts))
            head = os.path.realpath(os.sep.join(parts[:k]) or os.sep)  # a symlinked home, written either way
            if _pattern_reaches(folder, os.sep, os.path.join(head, *parts[k:]).lstrip(os.sep), strict):
                return True
        return False

    def inside(path, below=False):  # the folder, below it, or one of its parents (a find, grep -r, cp -r or tar of a parent walks into it); below: not the parents
        expanded = os.path.expanduser(gmail_norm(path))
        try:
            real = os.path.realpath(expanded)
        except OSError:  # a glob over /proc names /proc/<pid>/cwd of a process that ended before the lookup: python 3.12.16 raises instead of returning the path (a flaky crash of the hook)
            real = os.path.abspath(expanded)  # the path as written, still judged against the folder
        return real == folder or (real in parents and not (strict or below)) or real.startswith(folder + os.sep)

    def from_bases(word, below=False):  # a relative word (and the same without its leading ../ parts) tried from every folder the shell may stand in
        # below: a glob that lands on a parent (*/* from /) is not a hit; a relative word after a cd is tried that way, since the shell stands in an unknown base
        # security review of PR 266: a plain path is judged as ever (a parent such as .config/afa after a cd home is a hit); below is for globs only
        below = below or strict
        for variant in _rel_variants(word):
            if variant.startswith(("/", "~")):
                continue
            for base in bases:
                if inside(os.path.join(base, variant), strict):
                    return True
                if GMAIL_GLOB.search(variant):
                    # the parts are matched against the folder's real parts (nothing walked), and, outside prose, the files the glob really matches under
                    # base are checked too, so a symlink that leads into the folder is followed (a broad glob is checked as far as its first 500 matches)
                    if _pattern_reaches(folder, base, variant, below) or (not strict and glob_inside(os.path.join(base, variant), False, below)):
                        return True
        return False

    # tar -C DIR NAME: a relative word after an option that names the folder to work in starts in that folder (hub case REF49: tar -czf out.tgz -C ~ .config
    # archives the home folder's .config, token folder and all; the live guard missed it). The word counts when it is the token folder, below it, or any folder above it
    # (the home folder too: tar -C ~ . takes everything under it).
    def reaches_from(path):
        real = os.path.realpath(os.path.expanduser(gmail_norm(path))).rstrip(os.sep)
        return real == folder or folder.startswith(real + os.sep) or real.startswith(folder + os.sep)

    # (only for the archivers, whose -C names the folder they pack: git -C DIR status and make -C DIR only run in DIR and print nothing of the files under it)
    # (the archiver is read past NAME=value words and an env wrapper: FOO=1 tar czf o -C $D . and env -i tar czf o -C $D . are the same command as tar czf o -C $D .)
    # Blind review of PR 365 and its security review: a -C is an archiver's only when it and an archiver word stand in the same group of words (the segment's own
    # words, or the pieces of one spaced word; each group has its own first archiver, so one group's archiver never decides for another's -C), and a -C of the
    # command's own git or make that stands before the archiver word is no archiver's (git -C "$WT" add tools/zip: DIR is where git runs, nothing of it is printed)
    own_lead = os.path.basename(words[ci]).lstrip("({!") if ci < len(words) else ""

    def word_group(k):
        return -1 if k < n_own else (piece_group[k - n_own] if k - n_own < len(piece_group) else -2)
    first_arch = {}
    for k, x in enumerate(words):
        if os.path.basename(x) in ARCHIVERS:
            first_arch.setdefault(word_group(k), k)
    def owner_before(i):
        # a git or make word before word i that is a command word of the segment. A word right after an option (`env -u git`, `sudo -u git`) is that option's
        # value, not a command, so it owns nothing (blind review of PR 365, fifth round); only the options known to take no value let the word after them count.
        for j in range(ci, min(i, len(words))):
            if os.path.basename(words[j]) not in ("git", "make", "gmake") or words[j].startswith("-") or "=" in words[j]:
                continue  # (an option or a NAME=value word whose text ends in /git is no command word: env --chdir=/x/git, env A=/x/git)
            prev =words[j - 1] if j > ci else ""
            if not (j == ci or not prev.startswith("-") or prev in ("--", "-n", "-E", "-H", "-i", "-0")):
                continue
            # and the -C must be git's or make's own: only options of git or make (a word starting with -, or the value after git's -c) stand between them, so
            # `env -C ~ tar`, `xargs -E git env -C ~ tar` and `flock /tmp/git env -C ~ tar` keep their own -C (blind review of PR 365, fifth round)
            if all(words[k].startswith("-") or words[k - 1] == "-c" for k in range(j + 1, i)):
                return True
        return False
    for i, w in enumerate(words):
        ai = first_arch.get(word_group(i))
        # (blind re-review: a git or make that stands anywhere before this -C owns it, behind timeout, nice, sudo or env too, not only as the lead word)
        if ai is None and word_group(i) == -1 and first_arch and own_lead not in ("git", "make", "gmake") \
                and not owner_before(i):
            # blind review of PR 365 (third round): a wrapper's own -C (env -C ~ sh -c "tar czf o.tgz .") names the folder the quoted archiver packs
            ai = min(first_arch.values())
        if ai is None:
            continue
        alead = os.path.basename(words[ai])
        if word_group(i) == -1 and i < ai and (own_lead in ("git", "make", "gmake") or owner_before(i)):
            continue
        if w in ("-C", "--directory") and i + 1 < len(words):
            folders = [(words[i + 1], i + 2, i + 1)]
        elif w.startswith("--directory="):
            folders = [(w.split("=", 1)[1], i + 1, i)]
        else:
            folders = _tar_folders_inside_word(words, i, ai, alead)  # every folder a word of tar's own spells (issue 44)
        for start, after, holder in folders:
            if "$" in start or "`" in start:
                # (a tar run for xargs, parallel or find -exec has arguments of its own that this reading never sees: no exemption)
                fed = any(os.path.basename(x) in ("xargs", "parallel") or x in ("-exec", "-execdir", "-ok", "-okdir") for x in words[:ai])
                if not fed and _tar_only_extracts(words[ai:], alead, holder - ai) and "`" not in start and "$(" not in start:
                    continue  # hub job 30 Nov 2026 (band-tracks, 4:40 PM): tar -x -C $DIR writes into DIR and reads only the archive
                return True  # a folder this text does not say
            base_dir = os.path.expanduser(gmail_norm(start))
            if not base_dir.startswith("/"):
                continue  # a relative -C target is read from the working folder by the checks below
            for rel_word in words[after:after + 200]:
                if not rel_word or rel_word.startswith(("-", "/", "~")):
                    continue
                joined = os.path.join(base_dir, rel_word)
                if reaches_from(joined) or (GMAIL_GLOB.search(rel_word) and glob_inside(joined)):
                    return True
    for i, w in enumerate(words):
        if not w:
            continue
        if cd and i > ci and not w.startswith("-"):
            if inside(w):
                return True
            if GMAIL_GLOB.search(w) and glob_inside(w):  # issue 257: cd ~/.?onfig/a?a/g?ail goes into the folder
                return True
            if _cd_target_var_under_config(w):  # issue 48: a variable inside a cd path under the config folder can name the token folder or a parent
                return True
            if not w.startswith(("/", "~", "$")) and from_bases(w):  # a relative target starts wherever an earlier cd left the shell: try it from the folders that matter
                return True
            if "$" not in w and "~" not in w and "`" not in w:
                continue
            # fifth review: a target written as an expansion (cd ${x:-~/.?onfig/a?a/g?ail}, cd $PWD/.?onfig/.., cd ~+/..) goes through the general candidates below as well
        # an option's value (--file=PATH, -fPATH is not seen) and an @FILE word are paths too
        after_eq = w.split("=", 1)[1] if "=" in w else ""
        # security review of PR 266: a variable earlier in the path can hold home or any parent, so a later part that is a glob able to match afa, gmail or .config
        # ($x/$y/g?ail/token.json with y=a?a set in another word) is refused wherever the variable's value was set
        for c in (w, after_eq):
            cs = c.split("/")
            var_at = next((j for j, p in enumerate(cs) if "$" in p), None)
            if var_at is not None and any(_glob_part_names_token_folder(p) for p in cs[var_at + 1:][:60]):
                return True
        # blind re-review of PR 266: x=.?onfig holds a glob that bash expands where $x is used (cat $x/a?a/g?ail/token.json), so the value of an assignment is judged
        # as a path on its own, parents included, from home and every folder above it, whether or not a cd came first
        # (a value that holds spaces is read piece by piece: bash splits an unquoted $x there, and a glob piece in it is still a path to try. Taken whole, the bracket of a GraphQL
        # query given as gh api graphql -f query='.. itemTypes: [CLOSED_EVENT] ..' was read as one glob path: hub case FA9, 29 Nov 2026)
        # (a word after a plain search program is its pattern or its file, never an assignment: grep -o 'lane=[a-z-]*' file is the text lane= and a class, and [a-z]* can
        # match afa or gmail. The hub's grep of the notes list was refused for that on 1 Dec 2026, after e132429 went live. Only the search programs are exempt; any other
        # command word, env, export, declare, sh -c and the rest, still has its NAME=value words judged as before.)
        # (blind review of PR 419: not when the command text can rebind the name grep, a function grep() { export "$1"; } or an alias or an eval, as that makes every word after
        # grep an assignment again, so the exemption is off whenever the whole command holds one of the detectors the quote-blind reading is switched on by)
        # (the command word must be exactly a search program's name: a basename would let a leading redirection word such as >x/grep pass for it, and then the words
        # after it, which bash reads as the real command and its assignments, would escape the checks below; blind review of PR 419, round 2)
        pattern_arg = i > ci and words[ci].lstrip("({!") in SEARCH_PROGRAMS and not _name_rebindable(_command_text)
        if re.match(r"[A-Za-z_]\w*=", w) and after_eq and not pattern_arg and not after_eq.startswith(("/", "~", "$")) and GMAIL_GLOB.search(after_eq) \
                and any(GMAIL_GLOB.search(piece) and from_bases(piece) for piece in (after_eq.split() or [after_eq])):
            return True
        # security review: a value split over several assignments (y=a?a; cat $x/$y/g?ail/...) is never rebuilt here, so an assignment whose value holds a glob part able
        # to match afa, gmail or .config is refused on its own
        # (a value that holds spaces is read piece by piece here too, as above)
        if re.match(r"[A-Za-z_]\w*=", w) and after_eq and not pattern_arg:
            pieces = after_eq.split("/")[:60] if not re.search(r"\s", after_eq) else re.split(r"[\s/]+", after_eq)
            if len(pieces) > 5000 or any(_glob_part_names_token_folder(p) for p in pieces):
                return True
        # a redirect glued to its path (<./lnk/token.json, 0<path, 2>path, x>path) is that path: check every piece cut at the redirect operators
        # (and a path glued to a closing parenthesis or a backtick, as in $(cat ~/.?onfig/a?a/g?ail/token.json), is that path)
        # issue 257: ${x:-PATH} ${x:+PATH} ${x:=PATH} ${x:?PATH} (and the forms without the colon) hold PATH as a word of their own, closing brace cut off
        cands = {p.lstrip("@") for c in (w, after_eq) for p in [c] + re.split(r"[<>()`]+&?", c)}
        for c in (w, after_eq):
            exps = list(EXPANSION_START.finditer(c))
            if len(exps) > 40 or (exps and len(c) > 4000):
                return True  # a long word full of expansions is refused rather than rebuilt in the hook's time
            for m in exps:
                nest, close = 1, None
                for k in range(m.end(), len(c)):
                    nest += (c[k] == "{") - (c[k] == "}")
                    if nest == 0:
                        close = k
                        break
                inner = c[m.end():close] if close is not None else c[m.end():]
                rest = c[close + 1:] if close is not None else ""
                cands |= {inner.rstrip("}"), inner + rest, c[:m.start()] + inner + rest}  # the word with the expansion replaced by its default too
                # the shell's own split of ${x/pat/word} may differ from this one's (a backslash or quote in pat was already taken out by the word split): the text after
                # each slash of the body is tried as the word as well (security review)
                for k in [j for j, ch in enumerate(inner) if ch == "/"][:40]:
                    cands |= {inner[k + 1:].rstrip("}"), inner[k + 1:] + rest}
            if "$" in c:  # every default applied at once (left to right), and with every other variable empty: ${x:-~}/${y:-.?onfig}/a?a/..., ${IFS}/path
                cands |= {_defaults_applied(c), _defaults_applied(c, True)}
        unknown_rest = set()
        for c in (w, after_eq):
            if "$" in c or "~" in c:
                # blind review of PR 266: ~+ ~- $PWD ${PWD} $OLDPWD are the folder the shell stands in; ${HOME:0} ${HOME%x} are the home folder;
                # a path glued behind an expansion (cat${IFS}$HOME/.., $x$HOME/..) starts right after it; the rest of $var/rest is tried from every base
                same = re.sub(r"^(?:~[+-]|\$\{?(?:PWD|OLDPWD)\}?)(?=/|$)", ".", c)
                if same != c:
                    cands.add(same)
                cands.add(re.sub(r"\$\{HOME[^{}]*\}", "~", c))
                expansions = list(re.finditer(r"\$\{[^{}]*\}|\$\w+", c))
                if len(expansions) > 40:
                    return True
                for m in expansions:
                    cands.add(c[m.end():])
                m = re.match(r"\$\{?\w+\}?/(.+)", c)
                if m:
                    unknown_rest.add(m.group(1))
        for cand in cands:
            if cand and ("/" in cand or cand.startswith(("~", "."))):
                if inside(cand):
                    return True
                # 1 Dec 2026, notes-timber: program text with a newline in it is no glob word (see _newline_word_inert), whichever of the matchers below would give up on it.
                # Security review of dde79a8: a relative word starts wherever an earlier cd left the shell, so it is inert only from every folder that cd may have left it in
                # (the working folder and each of bases), never from the folder the hook stands in alone.
                if GMAIL_GLOB.search(cand) and "\n" in cand and (
                        _newline_word_inert(os.path.expanduser(gmail_norm(cand))) if cand.startswith(("/", "~"))
                        else all(_newline_word_inert(os.path.join(b, cand)) for b in set(bases) | {_cwd_or_root()})):
                    continue
                if GMAIL_GLOB.search(cand):
                    if cand.startswith(("/", "~")):
                        # 4 Dec 2026, coop-mine: a glob of the lane notes (a year-month folder, then *.md) matches 788 real files, and more than 500 matches was a refusal.
                        # Every match is still looked at (a symlink into the folder is followed), up to 5000 of them; a glob with more than that is still refused
                        if glob_inside(cand, limit=5000):
                            return True
                    else:
                        # hub case, 29 Nov 2026 (the hub's lane.sh --send message, refused only when the hook ran in ~/repos): a relative glob such as */node_modules/*
                        # in the text of a message matches thousands of files from a big folder, and "too many matches" was a refusal. It is matched part by part against
                        # the folder's real parts from the working folder instead (nothing walked), and the first 500 real matches are still checked for a symlink,
                        # as from_bases does.
                        try:
                            here = os.path.realpath(os.getcwd())
                        except OSError:
                            return True
                        # (a word with any .. in it can leave the working folder, which the part-by-part match from here does not follow: it keeps the old
                        # "too many matches is a refusal", as the automated security review of the commit pushed for round 2 and blind review round 3 asked.
                        # Without a .. only the first 500 real matches are checked for a symlink into the folder, the same trade from_bases makes)
                        if _pattern_reaches(folder, here, cand, strict) or glob_inside(cand, ".." in cand):
                            return True
                # issue 308: a glob word that is written out to an absolute path (~/, ~user, a brace that holds ~, ../ folded away, the home folder's absolute path, a
                # glob above home such as /home/*) is also matched part by part against the folder's real parts, as the $HOME form is through from_bases, so it is
                # seen on a machine where the folder does not exist and not only where the real glob finds a file (review of PR 318)
                if GMAIL_GLOB.search(cand) and absolute_glob_reaches(cand):
                    return True
                # after a cd (any, a bare cd goes home) a relative path starts wherever the shell then stands: tried from home, every ancestor of it and /
                if rel and not cand.startswith(("/", "~", "$")) and from_bases(cand, True):
                    return True
        if any(from_bases(r, True) for r in unknown_rest):
            return True
    return False


# Claude_Commandz issue 228: the body of a quoted heredoc (<<'EOF', <<"EOF", <<\EOF) is not read by the shell, so it is data, not commands, when the
# command line it feeds only stores or posts text. Word-splitting it as shell failed on any lone apostrophe (and the guard refuses what it can't
# split), and a send path in a sentence was read as a send. Such a body is taken out of the text that is word-split and checked for a send address;
# it is still searched for the token folder's name. The command it feeds stays checked in full whenever ANY command on its line is not on this short
# list (an interpreter, a shell, curl, xargs, eval, a path-qualified name, a variable assignment in front), and whenever anything is unclear.
HEREDOC_DATA_WORDS = {"cat", "tee", "wc", "uniq", "head", "tail", "tr", "cut"}  # not sort: --compress-program=sh pipes its input through a shell
# "api" (hub job, 6 Dec 2026, the writing-folder lane's `gh api -X PATCH .../pulls/N -F body=@- <<'EOF'`): gh api posts the text it is given to GitHub and runs
# nothing, so a quoted heredoc body that feeds it is data like a gh pr body. A lone apostrophe in a pull-request description ("Jonathan's own words") made the body
# read as shell, and a body that cannot be split is refused as rule G. The call stays checked in full: its words (a -F field=@file, --input FILE) are still read
# for the token folder, the body is still searched for the folder's name, and a line that holds another command (a shell, an interpreter) is not data.
HEREDOC_DATA_GH = {"issue", "pr", "release", "gist", "discussion", "api"}
# A closed command substitution with a plain inside: one line, no nesting, no quote, backslash, comment mark, redirect or heredoc, no ; & | (so $(dirname "$f")
# is not one, $(dirname $f) is). It runs in a subshell, so nothing in it can change a name or an option of the command that holds it, and it holds nothing
# that bash would read as a quote, a heredoc or a comment: split_data_heredocs steps over it and _names_cannot_change reads the text without it
# Bash ends a substitution at the ) its parser reaches, which is the first ) only when nothing inside holds a ) of its own: a case pattern (x) cmd) or a
# ${..} word (${y:-)}). $[ ..] and name[..] pairs also swallow a ). So a { } [ ] or the word case keeps the text out of this pattern, and the whole call is read strictly as before.
# (issue 269, the hub's note case: mkdir -p $(dirname $N) on the line before a quoted heredoc made the body "opaque", and its apostrophe refused the call).
SIMPLE_SUBST = re.compile(r"\$\((?![^()`\"'\\\n<>;&|#{}\[\]]*(?<![\w.-])case(?![\w.-]))[^()`\"'\\\n<>;&|#{}\[\]]*\)")
HEREDOC_OP = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\([\w.-]+)|([\w.-]+))")


def _heredoc_line_is_data(line, extra=()):
    """True when every command on this logical line only stores or posts its input (cat, tee, gh issue ..., git commit ...);
    extra names more bare commands that count (echo and printf, for a line that is not fed by a heredoc)."""
    if re.search(r">\|?[ \t]*[^\s;&|<>]*[*?\[{$]", line):
        return False  # a redirect target built from a glob or a variable can land on /dev/fd or /proc
    flat = re.sub(r"[\"'\\]", "", line)  # quotes and backslashes inside a redirect target do not hide its real path
    if "$(" in line or "`" in line or ">(" in flat or "<(" in flat or re.search(r">&\s*(?![12](?![\w$]))|&>|\{\w+\}\s*[<>]|/dev/|/proc/", flat):
        return False  # a substitution, or a file descriptor, device or proc path that may lead to a shell
    segs = [s for s in split_segments(line) if s.strip()]
    if not segs:
        return False
    for seg in segs:
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return False
        if not words or re.match(r"^[A-Za-z_]\w*=", words[0]) or "/" in words[0]:
            return False
        first = words[0]
        if first == "tee" and any(re.search(r"[*?\[{$]", w) for w in words[1:]):
            return False  # tee writes to the files it is given: a glob or a variable there can land on /dev/fd or /proc
        if first in HEREDOC_DATA_WORDS or first in extra:
            continue
        if first == "gh" and len(words) > 1 and words[1] in HEREDOC_DATA_GH:
            continue
        if first == "git" and len(words) > 1 and words[1] in GMAIL_GIT_QUOTING and not GMAIL_ENV_INJECT.search(seg):
            continue
        return False
    return True


ECHO_WORDS = frozenset({"echo", "printf"})
# a command that defines a function or alias, or toggles builtins, can make echo or printf run anything: then no line counts as echo prose
ECHO_SHADOW = re.compile(r"\b(?:echo|printf)\s*\(|\bfunction\b|\balias\b|\bunalias\b|\benable\b|\bdeclare\b|\btypeset\b|\bcommand\b|\bbuiltin\b"
                         r"|\beval\b|\bsource\b|\bshopt\b|\btrap\b|\bexec\b|BASH_ALIASES|BASH_FUNC|BASH_ENV"
                         )
_DOT_WORD = re.compile(r"(?:^|(?<=[\s;&|({]))(?:\\\.|'\.'|\"\.\"|\.)(?=\s)")  # \. '.' and "." are the source command too
_DOT_KEYWORDS = frozenset({"then", "do", "else", "elif", "if", "while", "until", "time", "!", "{"})


_REDIR_FD = r"(?:\d*|&|\{[A-Za-z_]\w*\})"  # a file number, &, or a named one ({fd})


def _cut_substitutions(text, dq=True):
    """Text with each $( ... ) and `...` replaced by $S, and the bodies found, so a ( inside a substitution cannot be read as the start of a command. None when one
    does not close (a note heredoc opened inside "$(cat ... is the usual case); ValueError when one cannot be followed. With dq, a ' inside "..." is a plain
    character; a comment or heredoc body with an odd " can put that count out of step with bash, so _dot_sources reads the text both ways."""
    out, bodies, i, n, in_dq = [], [], 0, len(text), False
    while i < n:
        c = text[i]
        if c == "\\":
            out.append(text[i:i + 2])
            i += 2
        elif c == '"':
            in_dq = dq and not in_dq  # inside "..." a ' is a plain character (fourth round review), but $( ) and backticks still run
            out.append(c)
            i += 1
        elif c == "'" and not in_dq:
            j = text.find("'", i + 1)
            if j < 0:
                out.append(text[i:])
                break
            out.append(text[i:j + 1])
            i = j + 1
        elif c == "$" and text[i + 1:i + 2] == "(":
            j = _sub_end(text, i + 2)
            if j == -2:
                raise ValueError("substitution that cannot be followed")
            if j < 0:
                return None
            bodies.append(text[i + 2:j - 1])
            out.append("$S")
            i = j
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                return None
            bodies.append(text[i + 1:j])
            out.append("$S")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), bodies


# (-exec, source/ and exec: are not these words. A word at the start of a quoted string is not one either: bash -c 'source f' runs in a child shell, which changes no name
# in this one, and "source maps fix" is an argument. What a child shell plants is the accepted script-file gap.)
_EXSRC_WORD = re.compile(r"(?:^|(?<=[\s;&|(){`!]))(?:exec|source)(?=[\s;&|)}`'\"]|$)")
# one or more expansions, each of which may be empty: $x$y, $(true)$(true) (cut to $S$S), "$@" and "$*" (round 5 review)
_WHOLE_EXPANSION = re.compile(r"(?:\$\w+|\$[@*]|\$\{[^}]*\}|\$S|`[^`]*`)+")
_QUOTED_OR_ESCAPED = re.compile(r"\\[\s\S]|'[^']*'?|\"(?:\\[\s\S]|[^\"\\])*\"?")


def _mask_quoted(s):
    """s with every backslash pair and quoted span blanked to spaces at the same length, so a ; ( & | or newline written inside one is not read as a separator."""
    return _QUOTED_OR_ESCAPED.sub(lambda m: " " * len(m.group()), s)


def _simple_command_words(prefix):
    """The words of the simple command that ends at the end of prefix, which is the text before a word under test. The command starts after the last separator; an & or
    | that belongs to a redirect (2>&1, >|f, &>f, <&0) is not one (third review of PR 319), and nor is the { of a named file number ({fd}>f . ./f). Raises ValueError
    where the words do not split (an open quote)."""
    masked = _mask_quoted(prefix)  # (a separator inside quotes or after a backslash is not one: A=\;\ x . ./f)
    cut = max((k for k, ch in enumerate(masked)
               if (ch in ";()\n" or (ch == "{" and not (k and masked[k - 1] == "$") and not re.match(r"\{[A-Za-z_]\w*\}[<>]", masked[k:]))
                   or (ch in "&|" and not (k and masked[k - 1] in "<>") and not (ch == "&" and masked[k + 1:k + 2] == ">")))), default=-1)
    return shlex.split(prefix[cut + 1:], posix=True)


def _open_quote_inner(prefix):
    """The text after the quote that is still open at the end of prefix (read as bash reads quotes: a backslash escapes outside quotes and inside double ones, a single
    quote ends only at a single quote), or None when no quote is open."""
    state, start, i = None, 0, 0
    while i < len(prefix):
        ch = prefix[i]
        if state is None:
            if ch == "\\":
                i += 1
            elif ch in "'\"":
                state, start = ch, i
        elif state == "'":
            if ch == "'":
                state = None
        elif ch == "\\":
            i += 1
        elif ch == '"':
            state = None
        i += 1
    return prefix[start + 1:] if state else None


_HEREDOC_OP =re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1")


def _closed_quote_spans(text):
    """(start, end) of every quoted span of text when its quote reading can be trusted, else []. Trusted means: every quote closes (an open one means the
    parity is off, as a lone apostrophe in a heredoc body does it), no comment starts outside a span, and no heredoc operator is followed by its own
    delimiter line (a body is in the text, and its quotes could shift the parity). A dot or source word inside such a span is an argument of a command."""
    if re.search(r"\$['\"]", text):
        return []  # security review of PR 443: $'..' reads \' as an escape, so its quotes pair differently from this scan
    spans = []
    for m in _QUOTED_OR_ESCAPED.finditer(text):
        g = m.group()
        if g[0] in "'\"":
            if len(g) < 2 or g[-1] != g[0]:
                return []
            spans.append((m.start(), m.end()))
    masked = _mask_quoted(text)
    if not spans or re.search(r"(?:^|[\s;&|(])#", masked):
        return []
    ops = list(_HEREDOC_OP.finditer(text))
    if masked.count("<<") != len(ops):
        return []  # a here-string, \EOF, a partly quoted or oddly spelled delimiter: not read here (security review of PR 443)
    for m in ops:
        if re.search(r"^[ \t]*" + re.escape(m.group(2)) + r"[ \t]*$", text[m.end():], re.M):
            return []
    return spans


def _dot_sources(text, _depth=0, word=None, _dq=None):
    """Issue 265 gap 3 (and the reviews of PR 319): True when a . word could be the source command. It is an argument, not a source, when a plain command word comes
    before it in the same simple command (git add ., find . -name x). Keywords, NAME=value words (quoted or escaped values too) and redirects in front do not count
    as that word; text that does not split (an open quote) reads as a source. Substitutions are cut out first and their bodies read the same way. The same reading
    finds exec and source (word=_EXSRC_WORD): a word that is only an expansion ($c) may be empty, so it does not end the search for the command word."""
    word = word or _DOT_WORD
    if _dq is None:  # read with and without the double-quote count: a source in either reading is a source (security review of round 5)
        # (only where a comment or heredoc could hold an odd ": elsewhere the " count is bash's own, and the second reading would refuse every "it's" prose)
        return _dot_sources(text, _depth, word, True) or ("#" in text or "<<" in text) and _dot_sources(text, _depth, word, False)
    if _depth > 4:
        return True
    try:
        cut_text = _cut_substitutions(text, _dq)
    except ValueError:
        return bool(word.search(text))  # a substitution that cannot be followed: a source if any such word stands anywhere
    if cut_text is not None:  # (None: one never closes, so the text is read as it stands)
        text, bodies = cut_text
        if any(_dot_sources(b, _depth + 1, word, _dq) for b in bodies):
            return True
    inside = _closed_quote_spans(text)
    for m in word.finditer(text):
        prefix = text[:m.start()]
        try:
            toks = _simple_command_words(prefix)
        except ValueError:
            # the dot stands inside a quoted string (sh -c '... -s . ...'): its text before the dot ends in an open quote, which does not split. The quoted text is a
            # script of its own, so its words are read the same way, from the opening quote on (2 Dec 2026, review-399: a dot argument of python3 inside a quoted
            # docker sh -c script read as the source command). Where that does not split either, the dot reads as a source.
            # a $'..' or $".." word (where a backslash can escape a single quote) or a backtick makes the quote state ambiguous: read as a source (automated security review of PR 433)
            # a # comment or a heredoc body can hold a quote bash never reads (: # it's), and a ${..} or an unclosed $( reads its quotes by rules of its own: the
            # quote state is then not known either, so the dot reads as a source, as it did before this reading (blind review of PR 433)
            if re.search(r"\$['\"({]|`", prefix):
                return True  # (a # or a heredoc that could shift the quote pairing is judged by the trust check just below, which reads them on the masked text)
            # PR 443's trust check decides whether the quote pairing can be relied on: a dot that does not stand inside a span _closed_quote_spans trusts (an open quote, a
            # comment, a heredoc whose body is in the text, a here-string, $'..') is read the strict way, a source, as before both PRs. A dot inside a trusted span is read as
            # the quoted text's own script, below (PR 433), so `echo "x . y"` is an argument and `sh -c 'echo x; . ./f'` is a source. Neither PR's reading alone is used: the
            # skip of PR 443 took every dot inside a closed quote for text, which made the second one an argument (merge of PRs 433 and 443, 2 Dec 2026).
            if not any(s < m.start() < e - 1 for s, e in inside):
                return True
            inner = _open_quote_inner(prefix)
            if inner is None:
                return True
            try:
                toks = _simple_command_words(inner)
            except ValueError:
                return True
        i = 0
        while i < len(toks):
            t = toks[i]
            if t in _DOT_KEYWORDS or (t.startswith("-") and i and (toks[i - 1] in ("time", "!") or toks[i - 1].startswith("-"))) or re.match(r"[A-Za-z_]\w*\+?=", t) \
                    or re.match(_REDIR_FD + r"[<>]", t) and len(t) > 1 and not re.fullmatch(_REDIR_FD + r"[<>]+[&|]?", t):
                i += 1
            elif re.fullmatch(_REDIR_FD + r"[<>]+[&|]?", t):
                i += 2  # a redirect operator on its own: the word after it is its target
            elif _WHOLE_EXPANSION.fullmatch(t):
                i += 1  # an expansion that may be empty ($S . ./f)
            else:
                break
        if i >= len(toks):
            return True
    return False


_ECHO_SHADOW_ARGS = re.compile(ECHO_SHADOW.pattern.replace(r"|\bsource\b", "").replace(r"|\bexec\b", ""))


_SET_WORD = re.compile(r"(?<![\w.-])set(?=[\s<>$]|$)")
_SET_KEYWORDS = frozenset({"!", "then", "do", "else", "elif", "if", "while", "until", "time", "in"})
_SET_ASSIGN = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
_SET_REDIR = re.compile(r"(?:\d*|&|\{[A-Za-z_]\w*\})(?:>>?|<(?!<)|<<-?<?|>_|<_|>&|<&|&>>?|>\||<>)")  # >_ and <_ are >& <& >| <| after the rewrite below


def _set_builtin(cmd):
    """True when the word set could be the shell builtin: it is where a command starts. The builtin turns on shell options and rewrites the positional parameters,
    so it stays among the words that make a command read strictly. Written as an argument (report_line.py set report.md, git config set, gh variable set) it is no
    builtin. Hub case 12, 3 Dec 2026, lane rec-137: that argument made the whole command strict, and an apostrophe in a note heredoc later in it was refused as a
    walk into the mail token's folder. Read per command (split_segments), the words read the way bash reads them, so quotes and backslashes cannot hide it
    ('set', s\\et); a keyword, !, time and its options, NAME=value words (quoted values too) and redirections ahead of it do not make it an argument. Any doubt
    (a substitution, backtick, bracket or brace in the command, words that do not split) counts as the builtin."""
    # an & or | that is part of a redirection (2>&1, <&0, >|f, &>f) is no separator: split_segments would cut `2>&1 set -f` in front of the set
    cmd = re.sub(r"((?:^|[^\\])[<>])[&|]", r"\1_", cmd)  # (a < or > with any backslash before it is left alone: \< is a plain word and its & a separator, and \\< is a doubt, so the strict reading it always had stays)
    for seg in split_segments(cmd):
        if not _SET_WORD.search(re.sub(r"[\"'\\]", "", seg)):
            continue
        masked = _mask_quoted(seg)
        # (a quote that spans a newline, a heredoc operator, a comment start or a $'..' / $".." word: the quote reading of this text cannot be trusted, since a comment or
        # a heredoc body with an apostrophe can put it out of step with bash's; second security review of the set-word fix)
        if "$(" in seg or "`" in seg or re.search(r"[(){}\[]", masked) or "\n" in seg or "<<" in masked or re.search(r"(?:^|\s)#", masked) or re.search(r"\$['\"]", seg):
            return True
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return True
        i = 0
        while i < len(words):
            w = words[i]
            if w == "coproc":
                return True  # coproc [NAME] command: not followed through
            if w in _SET_KEYWORDS or _SET_ASSIGN.match(w):
                i += 1
                if w == "time":
                    while i < len(words) and words[i].startswith("-"):
                        i += 1  # time -p
            elif _SET_REDIR.fullmatch(w):
                i += 2  # a bare operator takes the next word as its target
            elif _SET_REDIR.match(w) or re.match(r"\d*(?:[<>]|&>)", w):
                i += 1  # >f, 2>&1, <<<x
            else:
                if w == "" or re.search(r"[$*?]", w):
                    return True  # a command word that may expand to nothing or to eval/builtin ($x set, * set where a file is named eval): set is then the command
                break
        if i < len(words) and re.fullmatch(r"set(?:[<>$].*)?", words[i], re.S):
            return True
    return False


def _echo_shadowed(cmd, cmdpos_words=False):
    """True when the command could redefine echo or printf (a function, alias, eval, source, builtin toggle). Searched on the text with quotes
    and backslashes removed, so al""ias, al\\ias and 'alias' are seen as alias. With cmdpos_words, exec and source count only where a command can start (fourth
    review of PR 319: `docker compose exec app npm test` and `git add source/` are not builtins)."""
    flat = re.sub(r"[\"'\\]", "", cmd)
    if cmdpos_words:
        words = (_ECHO_SHADOW_ARGS.search(cmd) or _ECHO_SHADOW_ARGS.search(flat)
                 or _dot_sources(cmd, word=_EXSRC_WORD) or _dot_sources(flat, word=_EXSRC_WORD))  # (the command-position reading the dot gets)
    else:
        words = ECHO_SHADOW.search(cmd) or ECHO_SHADOW.search(flat)
    return bool(words or _set_builtin(cmd) or _dot_sources(cmd) or _dot_sources(flat))  # (."" ./f and \. ./f are the source command)


def _echo_line_is_data(text):
    """Claude_Commandz issue 235: True when this logical line prints or stores text (echo or printf, with cat, tee ... after a pipe) and
    nothing else: no interpreter, shell, curl or xargs, no substitution, no device or proc path, no redirect target built from a glob
    or a variable. The text such a line prints is prose, not a send."""
    if not _heredoc_line_is_data(text, ECHO_WORDS):
        return False
    for seg in split_segments(text):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return False
        if words and words[0] == "printf" and any(w == "-v" or w.startswith("-v") and len(w) > 2 and w[2:3].isalpha() for w in words[1:3]):
            return False  # printf -v NAME assigns a variable and prints nothing: its text can be run later
        if words and words[0] in ECHO_WORDS:
            return True
    return False


class ShellBody(str):
    """The body of a heredoc that a shell may run (bash, sh, env bash, sudo sh, ssh, xargs, cat piped to bash ...): besides the row check it is
    checked as one block, the way bash reads it, with quote state carried across rows and a body that cannot be split refused
    (security review 27 Nov: row by row misreads a quote that opens on one row and closes on a later one)."""


NONSHELL_FEEDERS = {"python", "pypy", "node", "nodejs", "deno", "perl", "ruby", "php", "curl", "wget", "jq", "grep", "egrep", "fgrep", "diff", "base64"}


def _line_runs_no_shell(line):
    """True when every command on the logical line is a known tool that does not run its input as shell (an interpreter other than a shell, curl,
    jq, grep ... or a command that only stores or posts text). Anything unclear, a pipe to a shell, env, sudo, ssh, xargs, is not."""
    if re.search(r"\$\(|`|[<>]\(|/dev/|/proc/|>&", line):
        return False  # a substitution, process substitution, device or descriptor path can lead to a shell
    segs = [s for s in split_segments(line) if s.strip()]
    if not segs:
        return False
    for seg in segs:
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return False
        words = [w for w in words if not re.match(r"^[A-Za-z_]\w*=", w)]
        if not words:
            return False
        if "/" in words[0]:
            return False  # a path-qualified name can be any file: not trusted as a known tool
        name = words[0]
        if re.fullmatch(r"(?:python|pypy)[\d.]*", name):
            name = name.rstrip("0123456789.")
        if name == "gh" and len(words) > 1 and words[1] in HEREDOC_DATA_GH:
            continue  # hub job, 6 Dec 2026: gh issue/pr/api only post their input, so `gh api ... <<'EOF' | jq -r .html_url` feeds no shell, as `cat <<'EOF' | jq` never did
        if name not in NONSHELL_FEEDERS and name not in HEREDOC_DATA_WORDS:
            return False
    return True


NAME_CHANGERS = re.compile(r"(?<![\w-])(?:PATH|BASH_ENV|ENV|IFS|LD_PRELOAD|LD_LIBRARY_PATH|SHELLOPTS|BASHOPTS|BASH_CMDS)(?![\w-])"  # as a word anywhere: PATH=, BASH_CMDS[cat]=, printf -v PATH
                           r"|(?<![\w.-])(?:read|mapfile|readarray|printf\s+-v|hash|unset)(?![\w-])"
                           r"|[\w.-]+\s*\(\s*\)|\b(?:coproc|select|case|for|while|until)\b"  # a loop that began earlier could run a later redefinition
                           r"|[(){}]|(?<![\w.-])(?:if|then|else|elif|fi|do|done|esac)(?![\w.-])")
CLOSED_LOOP_WORDS = re.compile(r"(?<![\w.-])(?:for|while|until|if|then|else|elif|fi|do|done)(?![\w.-])")  # the loop and if keywords of NAME_CHANGERS, taken out when _open_compound says they all close
# the last row: a group, subshell, process substitution or compound command that opens before the heredoc can send its output on after the
# body (`{ cat <<'EOF'` ... `} | sh`, `sh < <(cat <<'EOF'` ... `)`), which the line holding the operator does not show; such a command keeps the strict reading


# commands whose arguments are never run as a program (not env, command, exec, time, nohup, xargs, find, sort, tar, git, a shell or an interpreter)
SUBST_SAFE_COMMANDS = {"mkdir", "rmdir", "touch", "rm", "ls", "cat", "echo", "dirname", "basename", "date", "pwd", "cd", "head", "tail", "wc",
                       "grep", "readlink", "realpath", "stat"}


class SubstBody(str):
    """The body of a quoted $(cat <<'EOF' ... EOF) note (hub case 6). Checked row by row like an interpreter's body, and, as one block, for a glob option
    that makes a glob word reach the token folder (blind review of PR for case 6: a body built to run later with bash -c "$msg")."""


class NoteBody(str):
    """The body of a quoted data heredoc that a plain `cat > notes.md` or `cat >> notes.txt` writes to a prose file and that nothing else in the
    command touches (hub case 3, 28 Nov 2026: a memory note that named the token file's path in words). It is text that is stored, not read
    or run, so the one check that refuses a data body for naming the token folder lets it through. Every other check still sees it."""


NOTE_FILE_WRITE = re.compile(r"^\s*cat\s*>>?\s*(?:\"([^\"$`\\*?\[{]+)\"|'([^'\\]+)'|([^\s;&|<>'\"$`\\*?\[{]+))\s*$")
NOTE_FILE_EXT = (".md", ".txt", ".log")


def _note_write_target(seg, op):
    """The file a heredoc's own command segment `cat > FILE <<'EOF'` writes, when it is a prose file (.md, .txt, .log) named in plain text (no
    variable, glob, device or proc path); otherwise None."""
    if seg is None or op not in seg:
        return None
    m = NOTE_FILE_WRITE.match(seg.replace(op, "", 1))
    target = next((g for g in (m.groups() if m else ()) if g), None)
    if not target or not target.lower().endswith(NOTE_FILE_EXT) or re.search(r"/dev/|/proc/|\.\./|^-", target):
        return None
    return target


NOTE_SHOW_WORDS = {"head", "tail", "wc", "ls"}  # all four are also in NOTE_INERT_WORDS below
NOTE_INERT_WORDS = {"echo", "ls", "pwd", "date", "wc", "head", "tail", "grep", "true", "cd", "mkdir", "touch"}
NOTE_CODE_CALLS = re.compile(r"\b(?:exec|eval|compile|__import__|system|popen|subprocess|importlib|runpy|spawn\w*|execv\w*)\b|\bglob\b")


def _note_company_is_inert(whole, notes, opaque):
    """True when nothing else in the command could run or read back a note file, however its path is spelled (blind review, 28 Nov 2026: bash
    /tmp//n.md, cd /tmp && bash n.md, bash n.m?, python3 /tmp//n.md). Every other command must be another prose-file write of the same kind, a
    python stdin heredoc (`python3 -`), or one of a few commands that run nothing (echo, ls, cd, grep ...), with no variable, glob, backtick,
    group or `<` input redirect in it and not a word of it holding a note's file name. A python heredoc body must not call exec, eval,
    subprocess, glob and the like."""
    if len(set(notes)) != len(notes):
        return False  # the same file written twice: the second write could be code
    names = {os.path.basename(t).lower() for t in notes}
    for seg in split_segments(whole):
        text = re.sub(r"<<-?\s*(?:'[^'\n]*'|\"[^\"\n]*\"|\\?\w+)", " ", seg).strip()  # the heredoc operator itself
        if not text:
            continue
        # (a ~/ at the start of a word is the home folder, as the plain `cat > ~/dir/n.md` write itself is read: mkdir -p ~/.claude/state/lanes/x && cat > ~/.claude/state/lanes/x/prompt.md,
        # hub case FA10, 29 Nov 2026. A ~ left to bash (~+ ~- ~name, a lone ~) is still not plain.)
        if re.search(r"[$`*?\[\]{}()<]|\\|(?:^|[\s=:])~(?!/)|(?<=[^\s=:~])~",
                     re.sub(r"\"[^\"$`\\]*\"|'[^']*'", lambda m: '"' + "x" * len(m.group(0)) + '"', text)):
            if not NOTE_FILE_WRITE.match(text):
                return False
        try:
            words = shlex.split(text, posix=True)
        except ValueError:
            return False
        # (a command that only shows the note back, head -c 300 note.md or wc -c note.md, runs nothing: what it prints is the stored text, as a cat of it would; hub case FA10, 29 Nov 2026.
        # A redirect or an option that names a program (grep -f, head --pre) is not that, so the word list must be plain and the command word one of these)
        shows_back = bool(words) and words[0] in NOTE_SHOW_WORDS and not re.search(r"[<>]", text) and not any(w.startswith("--") for w in words[1:])
        # (lane.sh --send NAME "text" only types the text into another session's window: it opens no file the text names; hub case FA2c, 29 Nov 2026. The quoted text has no $, backtick
        # or backslash here (the check above would have refused the segment), so it is data; the other session's own guard reads whatever it then runs)
        sends_text = _is_lane_send(words, text, whole) and not re.search(r"[<>]", re.sub(r"\"[^\"]*\"|'[^']*'", "", text))
        # (lane.sh LANE ... starts a lane that takes the note as its prompt: another session reads it, under its own guard, and nothing here prints it; hub case of 18 Dec 2026)
        starts_lane = _is_lane_start(words, text, whole)
        if any(n in os.path.basename(w).lower() or n in w.lower() for w in words for n in names) and not NOTE_FILE_WRITE.match(text) and not shows_back and not sends_text and not starts_lane:
            return False
        if NOTE_FILE_WRITE.match(text) or sends_text or starts_lane or words in (["python3", "-"], ["python", "-"]):
            continue
        if not words or words[0] not in NOTE_INERT_WORDS:
            return False
    return not any(NOTE_CODE_CALLS.search(str(o)) for o in opaque)


RESERVED_WORDS = re.compile(r"\b(?:for|while|until|select|coproc|case|esac|if|then|else|elif|fi|do|done)\b")


def _blank_quoted_brackets(cmd):
    """cmd with every ( ) { } inside a closed quoted span turned into a space (hub case 5, 28 Nov 2026: a tick note in double quotes said
    "(research + phased estimate)", which read as a subshell and made the python heredoc on the same line a shell body). Inside quotes those
    characters are text: they cannot open a group or define a function. Returned unchanged, so the strict reading stays, when the text holds
    a substitution, process substitution, ANSI-C or locale quote, ${..}, a comment, a quote that never closes, or a name-changing word
    (the caller has already ruled out eval, source, trap, alias and the rest, which could run the quoted text later)."""
    if re.search(r"\$[('\"{]|[`<>]\(|`", cmd):
        return cmd
    out, i, n, q, start = [], 0, len(cmd), None, 0
    while i < n:
        c = cmd[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                out.append(c + cmd[i + 1])
                i += 2
                continue
            if c == q:
                q = None
                inner = RESERVED_WORDS.sub(lambda m: "w" * len(m.group(0)), "".join(out[start:]))  # a quoted for, if, do is text too
                del out[start:]
                out.extend([inner, c])
            else:
                out.append(" " if c in "(){}" else c)
        elif c == "\\" and i + 1 < n:
            out.append(c + cmd[i + 1])
            i += 2
            continue
        elif c in "'\"":
            q = c
            out.append(c)
            start = len(out)
        elif c == "#" and (not out or out[-1][-1:] in " \t;&|()\n"):
            return cmd
        else:
            out.append(c)
        i += 1
    return cmd if q else "".join(out)


def _names_cannot_change(cmd):
    """True when no part of the command can redefine a command name: no alias, function, eval, source, builtin toggle, search-path or hash change
    (the ECHO_SHADOW list, plus function definitions and the variables that steer name lookup), and no earlier command that names one of the
    storing tools as an argument or a path (cp /bin/sh ~/.local/bin/cat, ln -s ... cat: a file planted under that name). Searched with quotes and
    backslashes removed too."""
    if _echo_shadowed(cmd, cmdpos_words=True):  # (exec and source are builtins only where a command starts: docker compose exec, git add source/ are not)
        return False
    seen = _blank_quoted_brackets(cmd)  # brackets inside a quoted note are text (hub case 5)
    flat = re.sub(r"[\"'\\]", "", seen)
    plain, flat_plain = SIMPLE_SUBST.sub("$S", seen), SIMPLE_SUBST.sub("$S", flat)  # a closed plain $(..) is a subshell: it changes no name here
    if not _open_compound(cmd):
        # a loop or if that is closed before the heredoc (`for ..; do ..; done; cat >> n.md <<'EOF'`) cannot run a later redefinition or feed the body on;
        # only its keywords stop counting. Whatever the loop holds (alias, PATH=, read, a function definition, a group) is still searched for below
        # (hub case of 2 Dec 2026: a prose heredoc after a closed for loop was read as code)
        plain, flat_plain = (CLOSED_LOOP_WORDS.sub(" ", t) for t in (plain, flat_plain))
    if NAME_CHANGERS.search(plain) or NAME_CHANGERS.search(flat_plain):
        return False
    has_subst = "$(" in cmd or "`" in cmd
    for seg in split_segments(cmd):
        if has_subst:
            # a substitution's output is text the checks above never see: as the command word (also through a variable it was stored in, x=$(..) then
            # $x), or after env/command/time/xargs and the like, it could be hash, export or read, or build the name of a file a redirect or a copy
            # places. So once the command holds one, each segment is trusted only when it is bare assignments, or its command word is a plain name
            # whose arguments cannot be run (SUBST_SAFE_COMMANDS) and it has no redirect aimed at a built name; anything else keeps the strict
            # reading main had for every $( (fifth review and its follow-ups)
            try:
                sw = shlex.split(SIMPLE_SUBST.sub("$S", seg), posix=True)
            except ValueError:
                return False
            while sw and re.match(r"[A-Za-z_]\w*=", sw[0]):
                sw.pop(0)
            if sw and sw[0] not in SUBST_SAFE_COMMANDS:
                return False
            if re.search(r">[^\n]*\$", SIMPLE_SUBST.sub("$S", seg)):
                return False
        try:
            words = shlex.split(re.sub(r"[()]", " ", seg), posix=True)  # a word at the end of a $(..) keeps its ")": ln -sf /bin/bash ~/.local/bin/cat)
        except ValueError:
            return False
        # Hub job, 6 Dec 2026: `timeout 900 git push` runs git as the command; it does not name git as a file to plant. Only the plain form (timeout, a duration, then the
        # command) is read that way, the command word moves up to the front, and the words after it are checked as before: `timeout 5 cp /bin/sh ~/.local/bin/cat` still counts.
        if len(words) > 2 and words[0] == "timeout" and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", words[1]):
            words = words[2:]
        if any(os.path.basename(w) in HEREDOC_DATA_WORDS | {"gh", "git"} for w in words[1:]):
            return False
    return True


def _own_heredoc_segment(text, op):
    """The one command segment of this logical line that holds the heredoc operator `op`, or None when it is not exactly one, or when anything
    follows `op` on the line: a pipe (`cat <<'EOF' | sh` feeds a shell), a descriptor redirect (`2>&3`, which the segment split cuts in two)
    or another command. Only a heredoc that ends its line is read by the command it is written on alone."""
    at = text.find(op)
    if at < 0:
        return None
    rest = text[at + len(op):].strip()
    # a plain output redirect after the operator (cat <<'EOF' > notes.txt) is the same command as cat > notes.txt <<'EOF': the target is one plain word
    # Hub job, 6 Dec 2026: a pipe on to a reader that only prints or filters (gh api ... <<'EOF' | jq -r .html_url) is not a pipe to a shell. The sink is one plain command
    # with plain words (no quote, no $, no second pipe, no redirect, no interpreter, no tee); it is still a segment of its own in the code text, checked there.
    # Blind review of PR 542: only when the heredoc feeds gh (its stdout is GitHub's reply, not the body), and the sink takes no program or pattern file: `cat <<'EOF' | jq -n -f
    # /dev/stdin` would run the body as a jq program. So no -f/-L style flag (short ones may be bundled: -nf) and no /dev/ word in the sink.
    if rest.startswith("|"):
        head = split_segments(text[:at] + op)
        if not head or not re.match(r"[ \t]*gh[ \t]", head[-1]) or re.search(r"(?:^|[ \t])(?:-[A-Za-z]*[fL]|--(?:from-file|rawfile|slurpfile|library-path|file))|(?:^|[ \t])-(?:[ \t]|$)|dev/|proc/", rest) or re.search(r"(?:^|[ \t])(?:--jq|-q|--template|-t)(?![\w-])", head[-1]):
            return None
    if rest and not re.fullmatch(r">>?[ \t]*[^\s;&|<>$`'\"\\*?\[{()]+|\|[ \t]*(?:jq|grep|egrep|fgrep|head|tail|wc|cut|tr|uniq)(?:[ \t]+[^\s;&|<>$`'\"\\*?\[{()]+)*", rest):
        return None
    if re.search(r">\||&>|[<>]&(?!\d+-?(?:[\s;&|)]|$)|-)|\\\n", text):
        return None  # >| and >& word and &> are redirects (a descriptor copy such as 2>&1 or >&2 is not one) the segment split cuts in two (bash >| cat <<'EOF'); a backslash-newline joins this line to the one before (bash -s \ then cat <<'EOF')
    segs = [s for s in split_segments(text) if op in s]
    return segs[0] if len(segs) == 1 else None


HEREDOC_SUBST_HEAD = re.compile(r"\$\([ \t]*cat[ \t]+<<[ \t]*(?:'([\w.-]+)'|\"([\w.-]+)\")[ \t]*\n")


def _blank_prose_strings(text):
    """text with every closed double-quoted string that holds a blank and no $, backtick, backslash or newline replaced by "" : such a string is plain words, so it is no
    command name, and what could run it (eval, source, alias, bash -c, a PATH or BASH_ENV assignment) is still in the text and still read. Only whole words are blanked:
    r"ead" and "read" PATH stay as they are. Used for the text before a note inside double quotes (--title "... read in the weekly review" --body "$(cat <<'EOF')."
    The text is walked as bash reads quotes (a single-quoted piece and a backslash pair are copied through), so a quote inside another quote never opens a string (security
    review of PR 512: 'a "b' ; read PATH ; echo "c d" must keep its read). Anything the walk cannot follow (a quote that never closes, $'..', $"..", a heredoc, a comment, a
    string over a newline) gives the text back unchanged, and then nothing is blanked."""
    if "<<" in text or "$'" in text or '$"' in text or "#" in text:
        return text
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i:i + 2])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return text
            out.append(text[i:j + 1])
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] in "$`\\\n":
                    return text  # an expansion, an escape or a newline inside the string: not plain words, and the closing quote is not certain
                j += 1
            if j >= n:
                return text
            inner = text[i + 1:j]
            whole = not (out and re.search(r"[\w\\\"]$", out[-1])) and not re.match(r"[\w\"]", text[j + 1:j + 2])
            out.append('""' if whole and re.search(r"[ \t]", inner) else text[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _heredoc_subst(cmd, i):
    """cmd[i:] starts a command substitution that is exactly `$(cat <<'WORD'` + newline + body + newline + WORD + newline + `)`, the word quoted
    so bash expands nothing in the body: return (index after the closing paren, body text), else None. No <<-, no unquoted or escaped word,
    no other command in the substitution (a bash, python or curl there runs its body: that stays unsplit and strict), no missing terminator."""
    m = HEREDOC_SUBST_HEAD.match(cmd, i)
    if not m:
        return None
    word = m.group(1) or m.group(2)
    rows, j, n = [], m.end(), len(cmd)
    while j < n:
        k = cmd.find("\n", j)
        if k < 0:
            return None  # the terminator row must be followed by a newline and the closing paren
        row = cmd[j:k]
        j = k + 1
        if row == word:
            tail = re.match(r"[ \t]*\)", cmd[j:])
            return (j + tail.end(), "\n".join(rows)) if tail else None
        if row.startswith(word):
            return None  # a row such as EOF) ends the substitution in some bash versions: what follows would run, so read the whole thing as code
        rows.append(row)
    return None


_FILE_NAME_SPAN = re.compile(r"[\w-]*(?:\.[\w-]+)+")  # .gitleaks.toml, unity-ci.yml, README.md: no space, slash, quote, $ or glob character


_NOTE_PLAIN_COMMANDS = {"cd", "sleep", "tail", "head", "true"}
_NOTE_GIT_SUBCOMMANDS = {"add", "commit", "push", "status", "diff", "log"}
_NOTE_GH_AREAS = {"pr": {"create", "comment", "edit", "view", "checks", "list", "status"}, "issue": {"create", "comment", "edit", "view", "list", "status"}}
_NOTE_GIT_RUNNING_OPTIONS = re.compile(r"^(?:-c|--config|--exec|--exec-path|--receive-pack|--upload-pack|--ext-cmd)(?:$|=)|^-c.")
# Third security review of PR 520: git accepts any unambiguous start of a long option (--rec= is --receive-pack=), so a list of bad names cannot be complete. A git word that
# starts with - must be on this short list of options that run nothing (a bundle of one-letter options without c, a number such as -5, or a named flag); any other is able to run the note.
_NOTE_GIT_SAFE_OPTION = re.compile(r"^(?:-[A-Za-bd-z0-9]+|--(?:amend|no-edit|oneline|stat|short|cached|staged|all|dry-run|no-verify|set-upstream|signoff|quiet|verbose|porcelain|name-only|name-status|graph|decorate)?)$")
_NOTE_STEPPED_OVER = "$(cat)"  # what a stepped-over note leaves in the call's code


def _note_live_syntax(seg):
    """True when a segment, read as bash reads its quotes, holds a substitution, a variable, a backtick, a process substitution, a group, a subshell or a redirection that
    a list of command names does not see. Outside quotes any of $ ` ( ) < > counts; inside double quotes only $ and ` count (a title that says "(#60)" or a trailer
    "<noreply@anthropic.com>" is plain text, wall-false-31: a first version of the third PR 520 review fix read them quote-blind and refused every real commit message);
    inside single quotes nothing does. A backslash makes the next character plain. A quote that never closes counts as live. The stepped-over note's own $(cat) is passed over
    where it stands and only where no backslash or single quote covers it (third review of PR 521: taking it out of the text first made a backslash before it cover the next
    word, so "\\$(cat)$(echo x)" read as plain). A comment (an unquoted # that starts a word) counts as live: bash ends the line there, so an apostrophe in it opens no quote, and a
    reading that took it as one would hide what follows."""
    s, q, i, n = seg, None, 0, len(seg)
    while i < n:
        c = s[i]
        if c == "\\" and q != "'":
            i += 2
            continue
        if q != "'" and s.startswith(_NOTE_STEPPED_OVER, i):
            i += len(_NOTE_STEPPED_OVER)
            continue
        if c == "#" and q is None and (i == 0 or s[i - 1] in " \t"):
            return True
        if q == "'":
            if c == "'":
                q = None
        elif q == '"':
            if c == '"':
                q = None
            elif c in "$`":
                return True
        elif c in "'\"":
            q = c
        elif c in "$`()<>":
            return True
        i += 1
    return q is not None


def _note_could_run(code):
    """True unless every command of the call's own code (the note taken out) is on a short list that cannot start the note's text as code: cd, sleep, tail,
    head, true, git add/commit/push/status/diff/log with none of the options that run a program, and gh pr or issue with an ordinary subcommand. Everything
    else counts as able to run it (a shell, an interpreter, eval, source, xargs, env, a command word built at run time, a quoted or escaped word, anything
    that cannot be split), so the list fails closed. Security review of PR 520, twice: a file name in backticks is read as a plain word only when the call is
    this plain, so a script of that name that prints a setter cannot be started by the note."""
    flat = re.sub(r"\d*[<>]&\d+", " ", code)  # 2>&1 is no separator
    for seg in split_segments(flat):
        if not seg.strip():
            continue
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return True
        if re.search(r"[\"'\\]", seg.split(None, 1)[0]):  # a quoted or escaped command word (b"as"h): not the word it spells
            return True
        if not words:
            continue
        if _note_live_syntax(seg):  # (a substitution anywhere in a word, a redirection, a group: read with the quotes as bash reads them)
            return True
        head, rest = words[0], words[1:]
        if head in _NOTE_PLAIN_COMMANDS:
            continue
        if (head == "git" and rest and rest[0] in _NOTE_GIT_SUBCOMMANDS and not any(_NOTE_GIT_RUNNING_OPTIONS.search(w) for w in rest)
                and all(_NOTE_GIT_SAFE_OPTION.match(w) for w in rest[1:] if w.startswith("-"))):
            continue
        if head == "gh":
            args = [w for w in rest if not w.startswith("-")]
            if len(args) >= 2 and args[0] in _NOTE_GH_AREAS and args[1] in _NOTE_GH_AREAS[args[0]] and rest[0] == args[0]:
                continue
        return True
    return False


def _plain_file_name_spans(body):
    """The text of a note stepped over by $(cat <<'EOF' ... EOF) with each backtick span that holds only a dotted file name (`.gitleaks.toml`, `unity-ci.yml`) written as the
    plain word F. A markdown note names files that way, and a span at the start of a line was read as a command word built at run time, which switched the glob-option
    check on: with a `cd` before the call, the `[extend]` that followed in the same note read as a glob that could reach the token folder (hub case, 5 Dec 2026, corpus
    case wall-false-31). Only that shape is changed: a span with a space, a slash, a $, a quote or a glob character, a span that holds a word such as `do` (no dot), and
    a backtick that is escaped or never closed all stay as they were. The name is looked for in the text, never run: the one command that could stand behind such a
    span is a script or function of that name made earlier in the same call, and a function or alias made there is found by the other checks."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\" and i + 1 < n:
            out.append(body[i:i + 2])
            i += 2
            continue
        if c == "`":
            j = i + 1
            while j < n and body[j] != "`" and body[j] != "\\":
                j += 1
            if j < n and body[j] == "`" and _FILE_NAME_SPAN.fullmatch(body[i + 1:j]):
                out.append("F")
                i = j + 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


_NAME_CHANGE_VARS = re.compile(r"(?<![\w-])(?:PATH|BASH_ENV|ENV|IFS|LD_PRELOAD|LD_LIBRARY_PATH|SHELLOPTS|BASHOPTS|BASH_CMDS)(?![\w-])"
                               r"|(?<![\w.-])(?:read|mapfile|readarray|printf\s+-v|hash|unset)(?![\w-])")


def _name_changed_earlier(text):
    """True when the command text before a heredoc could make a storing tool's name mean something else: an alias, a function, hash, a change of PATH or of the
    other variables that steer the lookup, a source, a read into a variable (the ECHO_SHADOW words and the first two NAME_CHANGERS rows, a function written as name()
    too). The brackets row of NAME_CHANGERS is left out: _open_compound reads those."""
    flat = re.sub(r"[\"'\\]", "", text)
    return bool(_echo_shadowed(text, cmdpos_words=True) or NAME_SHADOW.search(text) or NAME_SHADOW.search(flat) or _NAME_CHANGE_VARS.search(text) or _NAME_CHANGE_VARS.search(flat))


# Hub refusal 18, 4 Dec 2026: `for f in $(ls -t $p/*.jsonl | head -3); do python3 - "$f" <<'EOF'` with a python body (b['id'], .get(..)). The pipe in the $(..) is not a
# SIMPLE_SUBST, so the split gave up and the python text stayed in the code, where its brackets read as shell globs; and the open loop and the $( made the body a shell's.
# A python stdin heredoc that is the whole body of one plain for loop is python's text, as a top-level python heredoc is: the list holds plain words or one closed
# read-only pipeline, the loop closes right after the terminator and nothing is piped on, and no name could have changed (_python_for_loop_heredoc). Every other shape stays strict.
_FOR_ARG = r"(?:[\w./~*?:@%+,=-]|\$[A-Za-z_]\w*)+"
_FOR_STAGE = r"(?:ls|head|tail|wc|cat|grep|basename|dirname|stat|readlink|realpath)(?:[ \t]+" + _FOR_ARG + r")*"  # read-only: none of these runs or writes a file named on its line
FOR_LIST_SUBST = re.compile(r"\$\([ \t]*" + _FOR_STAGE + r"(?:[ \t]*\|[ \t]*" + _FOR_STAGE + r")*[ \t]*\)")
# Hub job, 6 Dec 2026 (the hub's own hand-off write: `cat > f <<'EOF' ... EOF`, then `for l in a b; do d=$(ls -dt ~/x/*-$l 2>/dev/null | head -1); ...; done`). A pipe in the
# $(..) of a plain assignment is not a SIMPLE_SUBST either, so the split gave up on the whole call and the hand-off text (one "owner's") was read as shell and refused.
# The same closed read-only pipeline is stepped over when it is the whole value of NAME=$(..) at the start of a command; it stays in the code text, checked there, and
# the only redirect it may carry is 2>/dev/null. Anything else (a quote, a redirect to a file, a tool outside the list) is still a bail-out.
_ASSIGN_STAGE = _FOR_STAGE + r"(?:[ \t]+2>/dev/null)?"
ASSIGN_READ_SUBST = re.compile(r"\$\([ \t]*" + _ASSIGN_STAGE + r"(?:[ \t]*\|[ \t]*" + _ASSIGN_STAGE + r")*[ \t]*\)")
_ASSIGN_HEAD = re.compile(r"(?:^|[;\n]|(?<![\w.-])do)[ \t]*[A-Za-z_]\w*=$")
_FOR_LIST_PLAIN = re.compile(_FOR_ARG + r"(?:[ \t]+" + _FOR_ARG + r")*")
_FOR_HEADER_END = re.compile(r"(?:^|;)[ \t]*for[ \t]+[A-Za-z_]\w*[ \t]+in[ \t]+$")  # the text on this line up to a $( that is the first word of a for loop's list
_PY_FOR_LINE = re.compile(r"(?P<pre>(?:[A-Za-z_]\w*=[\w./~:,+@%-]*[ \t]*;[ \t]*)*)for[ \t]+(?P<var>[A-Za-z_]\w*)[ \t]+in[ \t]+(?P<items>[^\n;]+?)[ \t]*;[ \t]*do[ \t]+"
                          r"python[\d.]*[ \t]+-(?:[ \t]+(?:\"\$[A-Za-z_]\w*\"|\$[A-Za-z_]\w*|[\w./~:=@%+-]+))*[ \t]+(?P<op><<[ \t]*'\w+')")


def _python_for_loop_heredoc(text, op, prior, rest):
    """True when the logical line `text` (its heredoc operator `op`, the lines before it `prior`, the text after the terminator `rest`) is exactly
    `[NAME=plain; ..] for VAR in LIST; do python[N.N] - [plain args] <<'WORD'` and nothing else, LIST being plain words or one closed read-only pipeline
    (FOR_LIST_SUBST), the loop is the only thing open before the heredoc and `done` comes right after the terminator with only ; && or the line end behind it
    (so nothing is fed what python prints), and no name could have been changed (an alias, a function, PATH, a plant under a tool's name, a loop variable that steers lookup)."""
    m = _PY_FOR_LINE.fullmatch(text.strip())
    if not m or m.group("op") != op:
        return False
    items = m.group("items")
    if not (FOR_LIST_SUBST.fullmatch(items) or _FOR_LIST_PLAIN.fullmatch(items)):
        return False
    if _NAME_CHANGE_VARS.search(m.group("var")) or not re.match(r"[ \t]*done[ \t]*(?:;|&&|\n|$)", rest):
        return False
    before = prior + m.group("pre")
    if m.group("var") == "HOME" or re.search(r"(?:^|;)[ \t]*HOME=", m.group("pre")):  # a changed HOME moves every ~ in the list away from where the check read it (blind review of this change)
        return False
    if _open_compound(prior) or not _open_compound(prior + text) or _open_compound(prior + text + "done\n"):
        return False
    return not (_name_changed_earlier(before) or _could_plant_tool(before, prior) or _path_shadows_tool())


def _dq_end(text, i):
    """Index just after the " that closes a double-quoted span whose body starts at i, read the way bash reads it: a $( ... ), a backtick pair and a ${ ... } inside
    it have quoting of their own. -1 when the span never closes (a note heredoc opened inside "$(cat ... is the usual case); -2 when what is inside cannot be
    followed with confidence (security review of PR 319)."""
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == '"':
            return i + 1
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                return -1
            i = j + 1
        elif c == "$" and text[i + 1:i + 2] == "(":
            j = _sub_end(text, i + 2)
            if j < 0:
                return j
            i = j
        elif c == "$" and text[i + 1:i + 2] == "{":
            j = _param_end(text, i + 2)
            if j < 0:
                return -2
            i = j
        else:
            i += 1
    return -1


def _sub_end(text, i):
    """Index just after the ) that closes a $( whose body starts at i: quotes, backquotes, backslash pairs and nested groups are followed. -1 when it never closes;
    -2 when the body holds a case, a comment or a heredoc, which move the closing ) somewhere this reading would not."""
    depth, n, unsure = 1, len(text), False
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return -1
            i = j + 1
        elif c == '"':
            j = _dq_end(text, i + 1)
            if j < 0:
                return j
            i = j
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                return -1
            i = j + 1
        elif c == "$" and text[i + 1:i + 2] == "{":
            j = _param_end(text, i + 2)
            if j < 0:
                return -2
            i = j
        elif c == "#" and (text[i - 1:i].isspace() or text[i - 1:i] in ("", ";", "&", "|", "(")):
            unsure = True  # (the rest of the line is a comment: a ) in it does not close anything)
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == "<" and text[i + 1:i + 2] == "<":
            unsure = True  # a heredoc body can hold a ) too
            i += 2
        elif c == "c" and re.match(r"case(?![\w.-])", text[i:i + 5]) and not re.match(r"[\w.-]", text[i - 1:i] or " "):
            unsure = True  # a case pattern's ) closes nothing
            i += 4
        elif c == "(":
            depth += 1
            i += 1
        elif c == ")":
            depth -= 1
            i += 1
            if depth == 0:
                return -2 if unsure else i
        else:
            i += 1
    return -1  # (never closes, however unsure the reading: the caller keeps the text as it stands)


def _param_end(text, i):
    """Index just after the } that closes a ${ whose body starts at i, found the way bash finds it: quotes, backslash pairs and nested ${ are skipped. -1 when it
    never closes."""
    depth, n = 1, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return -1
            i = j + 1
            continue
        if c == '"':
            j = _dq_end(text, i + 1)
            if j < 0:
                return -1
            i = j
            continue
        if c == "`" or (c == "$" and text[i + 1:i + 2] == "("):
            return -1  # a substitution inside ${..} has quoting of its own: fail closed rather than guess where the } is
        if c == "$" and text[i + 1:i + 2] == "{":
            depth += 1
            i += 2
            continue
        if c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _group_text(text):
    """Text with what cannot open or close a group taken out, read left to right the way bash reads it: a backslash and the character after it (a backslash-newline
    is dropped), single-quoted text, double-quoted text and ${..} become a space. Third review of PR 319: reading the escapes after the quotes let `\\'` open a fake string."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] != "\n":
                out.append(" ")
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            if j >= 0:
                out.append(" ")
                i = j + 1
                continue
        elif c == '"':
            j = _dq_end(text, i + 1)
            if j >= 0:
                out.append(" ")
                i = j
                continue
            if j == -2:
                out.append("(")  # what is inside cannot be followed with confidence: fail closed, as if a group stayed open
                i = n
                continue
        elif c == "$" and text[i + 1:i + 2] == "{":
            j = _param_end(text, i + 2)
            if j >= 0:
                out.append(" ")
                i = j
                continue
            out.append("(")  # a ${ that never closes: fail closed, as if a group stayed open
            i = n
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _open_compound(text):
    """Issue 265, gap 2: True when the lines before a heredoc leave a group, subshell, process substitution or loop open (`{` alone on a line, `(`, `bash < <(`,
    for ... do), or the count does not come out even or holds a case. What the heredoc prints can then be fed on by a later line (`} | bash`, `) | sh`, `done | bash`),
    which the line holding the operator does not show, so the heredoc is not read as stored text. Quoted text and ${..} are taken out first."""
    flat = _group_text(text)
    if re.search(r"(?<![\w.-])case(?![\w.-])", flat):
        return True
    depth = 0
    cmdpos = True  # a word stands where a command can start: only there is `}`, `fi` or `done` a closer, and `{` an opener (`{ : }` leaves the group open)
    kw = False     # after time or !, option words (-p, --) leave the command position where it is
    for tok in re.findall(r"\n|[(){};&|]|[^\s(){};&|<>]+", flat):
        if kw and cmdpos and tok.startswith("-"):
            continue
        kw = False
        if tok in ("\n", ";", "&", "|"):
            cmdpos = True
        elif tok == "(":
            depth += 1
            cmdpos = True
        elif tok == ")":
            depth -= 1
            cmdpos = False
        elif cmdpos and tok in ("{", "if", "while", "until", "for", "select"):
            depth += 1
            cmdpos = tok in ("{", "if", "while", "until")
        elif cmdpos and tok in ("}", "fi", "done"):
            depth -= 1
            cmdpos = False
        elif cmdpos and tok == "coproc":
            return True  # coproc [NAME] takes a group, a loop or a plain command and runs it in the background: too many shapes to count, so it fails closed
        elif cmdpos and tok in ("then", "do", "else", "elif", "!", "time"):
            kw = tok in ("!", "time")
        else:
            cmdpos = False
    return depth != 0


PLANT_WRITERS = frozenset({"cp", "mv", "ln", "install", "dd", "tee", "curl", "wget", "rsync", "scp", "touch", "truncate", "tar", "unzip", "chmod", "patch"})
_GIT_WRITES = frozenset({"apply", "am", "checkout", "restore", "reset", "switch", "pull", "merge", "clone", "worktree", "cherry-pick", "rebase", "stash", "init"})
_SYSTEM_BIN = ("/usr/bin", "/bin", "/usr/local/bin", "/usr/sbin", "/sbin")


_DYNAMIC = re.compile(r"[$`*?\[{]")
_WRAPPERS = frozenset({"sudo", "doas", "env", "nice", "ionice", "nohup", "time", "command", "builtin", "exec", "xargs", "timeout", "stdbuf", "setsid", "!"})
_CD_WORD =re.compile(r"(?<![\w.-])(?:cd|pushd|chdir)(?![\w-])")
_SHELL_NAMES = frozenset({"sh", "bash", "dash", "zsh", "ksh"})
_C_PROGRAM_RUNNERS = {"flock": r"-[A-Za-z]*c[A-Za-z]*|--command.*", "script": r"-[A-Za-z]*c[A-Za-z]*|--command.*", "su": r"-[A-Za-z]*c[A-Za-z]*|--command.*", "runuser": r"-[A-Za-z]*c[A-Za-z]*|--command.*",
                       "ssh": r"-[A-Za-z]*c[A-Za-z]*", "env": r"-[A-Za-z]*S[A-Za-z]*|--split-string.*"}  # programs that run the text of a flag with a shell: flock f -c, script -qc, su -c, env -S


_CODE_RUNNERS = frozenset({"python", "perl", "ruby", "node", "nodejs", "php", "lua", "awk", "gawk", "mawk", "sh", "bash", "dash", "zsh", "ksh"})
_WRITE_VERBS = re.compile(r"copy|move|link|rename|replace|write|open\s*\(|shutil|\bcp\b|\bmv\b|\bln\b|\binstall\b|\btee\b|\bdd\b|\bcurl\b|\bwget\b|\bsystem\b|\bexec"
                          r"|\bpopen\b|subprocess|spawn|>"
                          # a program that builds its calls from strings or loads a module can name a write without the word (third review of PR 319)
                          r"|getattr|__|\bimport\b|\brequire\b|\beval\b|\bchr\s*\(|base64|decode|\bload\b|\bglob\b|\bsym")


def _runs_code_that_writes(words, stdin_counts=True):
    """Second review of PR 319, gap 1 inside one call: an interpreter or shell whose program text (a -c or -e string, an awk program) names a copy, move, link,
    write or run, or that reads its program from stdin or a heredoc, can plant a file under a storing tool's name without any word on the PLANT_WRITERS list. The
    rule rests on what the program text says, not on a name list. KNOWN GAP, accepted: a script file that is only named (python3 x.py) is not read; if an earlier call
    wrote it, _path_shadows_tool sees a plant that already stands, but a plant the script makes in this same call is not seen (reading every script run would refuse
    nearly every ordinary command)."""
    for i, w in enumerate(words):
        runner = re.sub(r"[\d.]+$", "", os.path.basename(w))
        if runner not in _CODE_RUNNERS:
            continue
        rest = words[i + 1:]
        if stdin_counts and any(r in ("-", "<<") or r.startswith("<<") or r == "-s" for r in rest):
            return True  # program text arrives on stdin or in a heredoc: the data check cannot see it
        # (only words that look like program text: a script path or a redirect target such as `> $S/out` is not one)
        if _WRITE_VERBS.search(" ".join(r for r in rest if re.search(r"[\s(;{]", r))):
            return True
    return False


def _cd_only_to_plain_folders(text, flat_text, path_dirs):
    """3 Dec 2026 (the hub's /session-prime post, refused after the d6e3cc9 install): `cd ~/repos && n=/tmp/note.md && cat > $n <<'EOF'` was read as a possible plant
    of a tool under a name built at run time in the folder the cd leads to, so its heredoc body counted as shell and an apostrophe in the prose refused the call. That
    reading matters only when the cd can lead into a folder PATH reads. True when EVERY cd, pushd or popd word of the text (counted again with quotes and backslashes
    stripped, so c''d cannot hide one) is `cd TARGET` with TARGET a literal folder that EXISTS now (/ first, or ~/ while nothing in the text can change HOME), no . or ..
    part (bash walks `..` through a link, realpath does not), nothing built at run time in it, and its real path not a PATH folder. Blind review of this fix (3 Dec):
    a folder a command in front of the cd makes (ln -s ... /tmp/lk; cd /tmp/lk/bin) does not exist when the hook reads it, so the cd must be the first statement, or follow
    only leading NAME=value statements and other such cds, as _cd_folders requires. A pushd, a popd, `cd -`, `cd ..`, a relative or variable target, or one more cd
    word than targets: False, as before."""
    words = _CD_WORD.findall(text)
    spans = list(_CD_TARGET.finditer(text))
    if not words or len(words) != len(spans) or len(_CD_WORD.findall(flat_text)) != len(words):
        return False
    pos = _LEADING_ASSIGNMENTS.match(text).end()
    for m in spans:
        if not re.fullmatch(r"(?:\s|;|&&|\|\||\()*", text[pos:m.start()]):
            return False  # something runs in front of this cd: it may have made the folder, or a link, that the cd then enters
        pos = m.end()
    for m in spans:
        target = m.group(1)
        if target.startswith("$") or _DYNAMIC.search(target):
            return False
        if target.startswith("~/"):
            if _home_may_change(text):
                return False
            target = os.path.expanduser(target)
        target = target.rstrip("/")
        if not target.startswith("/") or any(part in (".", "..") for part in target.split("/")[1:]):
            return False
        if not os.path.isdir(target) or not os.access(target, os.X_OK):
            return False
        real = os.path.realpath(target)
        if any(d == real or d.startswith(real.rstrip("/") + "/") for d in path_dirs):
            return False  # the folder is a PATH folder, or holds one: a write by a relative name (cat > bin/cat) after the cd could plant a tool there
    return True


def _relative_folder_reaches_path(text, folder, path_dirs):
    """Blind review of 3ef6c53: after a cd the hook's own working folder is not where a relative target lands, the last cd folder is. True when the folder part of a
    relative write target (bin/cat -> bin) has a .. part, or, taken from the last literal cd target of the text, is a PATH folder or holds one (a link inside the cd
    folder is followed: realpath). False when the text has no cd (the caller's own reading of the hook's folder stands)."""
    spans = list(_CD_TARGET.finditer(text))
    if not spans:
        return False
    parts = [p for p in folder.split("/") if p]
    if ".." in parts:
        return True
    # Second blind review (of 785b66a): a folder part built at run time (l?, l*, l$d, a quote or a backslash) is not a name this can resolve, so it is refused.
    if _DYNAMIC.search(folder) or re.search(r"[\"'\\]", folder):
        return True
    # Automated review of 785b66a: the folder is read as it stands when the hook runs. A word that makes, links, moves or removes folders (cd d; ln -s $P bin;
    # cat > bin/cat) can change what the name leads to before the write, so such a text keeps the strict reading.
    if re.search(r"(?:^|[\s;&|(])(?:ln|mv|rm|rmdir|mkdir|cp|install|rsync)\s", text):
        return True
    # Second blind review: every cd target is tried, not only the last (cd /plain && (cd /var) && cat > lk/cat writes in /plain).
    for m in spans:
        base = os.path.realpath(os.path.expanduser(m.group(1)))
        joined = os.path.realpath(os.path.join(base, *parts))
        if any(d == joined or d.startswith(joined.rstrip("/") + "/") for d in path_dirs):
            return True
    return False


def _could_plant_tool(text, prior=None):
    """Issue 265, gap 1: True when a command in text writes a file that could stand under the name of a storing tool in a folder PATH reads, and so be run in its
    place by the heredoc that follows: a copy, move, link or download (PLANT_WRITERS) or a redirect, tee or install whose target's file name holds $, a backtick,
    a glob or a brace (`n=at; cp /bin/sh ~/.local/bin/c$n`) or is a storing tool's own name, and whose folder is a PATH folder (written out, or begun with
    something built at run time, then any folder PATH reads), or any copy or link of a shell. A target in an unknown folder (`$NOTE`) is an ordinary note."""
    path_dirs = {os.path.realpath(os.path.expanduser(d)) for d in os.environ.get("PATH", "").split(":") if d and d != "."}
    cwd_on_path = any(d in ("", ".") for d in os.environ.get("PATH", "").split(":"))
    tools = HEREDOC_DATA_WORDS | {"gh", "git"}
    # round 5 review: a copy made inside a substitution (echo "$(cp /bin/sh ~/.local/bin/cat)") is read like the commands around it; one that cannot be followed fails closed
    try:
        cut_text = _cut_substitutions(text)
    except ValueError:
        return True
    if cut_text is not None:
        text, bodies = cut_text
        if any(_could_plant_tool(b) for b in bodies):
            return True
    flat_text = re.sub(r"[\"'\\]", "", text)  # (c''d is cd)
    for seg in split_segments(text):
        try:
            words = shlex.split(seg.replace("<<", " <<"), posix=True)
        except ValueError:
            return True
        # a writer may stand behind sudo, env, nice, xargs, command, find -exec ... : any word of the segment counts as the command word
        writer = any(os.path.basename(w) in PLANT_WRITERS for w in words)
        # a command word built at run time ($c, a substitution) may be a writer; a git command that writes files from a patch or a branch is one too (third review)
        # (assignments, redirects, wrapper commands and their options are passed over to find the word that is run)
        cmd_word = next((w for w in words if not re.match(r"[A-Za-z_]\w*\+?=", w) and not re.match(_REDIR_FD + r"[<>]", w) and not w.startswith("-") and not re.fullmatch(r"[\d.]+[smhd]?", w)
                         and os.path.basename(w) not in _WRAPPERS), "")
        writer = writer or "$" in cmd_word or "`" in cmd_word or (os.path.basename(cmd_word) == "git" and any(w in _GIT_WRITES for w in words))
        if _runs_code_that_writes(words, stdin_counts=prior is None or seg in prior):
            return True
        targets = [w.split("=", 1)[1] if w.startswith("--target-directory=") else w for w in words[1:] if not w.startswith(("-", "<")) or w.startswith("--target-directory=")] if writer else []
        targets += re.findall(r">>?[ \t]*([^\s;&|<>]+)", seg)
        # third review of PR 319: an output option names a written file whatever the command is (cc -o X, curl -o X, wget -O X, gcc --output=X, dd of=X)
        for k, w in enumerate(words):
            if w in ("-o", "-O", "--output", "--output-file", "--output-document") and k + 1 < len(words):
                targets.append(words[k + 1])
            elif w.startswith(("--output=", "--output-file=", "--output-document=", "of=")):
                targets.append(w.split("=", 1)[1])
        home = os.path.expanduser("~")
        targets = [t.replace("${HOME}", home).replace("$HOME", home) for t in targets]  # $HOME is known, so a folder under it is read as written out
        if writer and any(os.path.basename(t) in _SHELL_NAMES for t in targets):
            return True  # a shell copied or linked to somewhere: it is a tool under another name
        for t in targets:
            # review of PR 319: anything written into a PATH folder counts (a source named like a tool lands there under that name when the target is the folder, as in
            # mv /tmp/cat ~/.local/bin/, cp -t DIR SRC), and so does a built or tool-named target after a cd (cd ~/.local/bin && cp /tmp/x cat)
            folder_t = t.rstrip("/") if t.endswith("/") or os.path.isdir(os.path.expanduser(t)) else t.rstrip("/").rsplit("/", 1)[0] if "/" in t.rstrip("/") else ""
            if folder_t and not _DYNAMIC.search(folder_t) and os.path.realpath(os.path.expanduser(folder_t)) in path_dirs:
                return True
            # a glob in the folder (cp /u*/bin/python3 ...) is expanded here, so it cannot hide a PATH folder
            if folder_t and re.search(r"[*?\[]", folder_t) and not re.search(r"[$`{]", folder_t) \
                    and any(os.path.realpath(g) in path_dirs for g in glob.glob(os.path.expanduser(folder_t))):
                return True
            base = t.rstrip("/").rsplit("/", 1)[-1]
            # (a plain glob such as *.md can stand for no tool's name; $, a backtick or a brace might build any)
            if not (base in tools or re.search(r"[$`{]", base) or (_DYNAMIC.search(base) and any(fnmatch.fnmatchcase(w, base) for w in tools))):
                continue
            relative = not t.startswith(("/", "~", "$"))  # a relative target stands in the folder a cd (or the hook's own) leads to
            if "/" not in t.rstrip("/") or relative:
                if cwd_on_path or ((_CD_WORD.search(text) or _CD_WORD.search(flat_text)) and not _cd_only_to_plain_folders(text, flat_text, path_dirs)):
                    return True
                if "/" not in t.rstrip("/"):
                    continue
                if _relative_folder_reaches_path(text, t.rstrip("/").rsplit("/", 1)[0], path_dirs):
                    return True  # cd /tmp && cat > ../home/u/.local/bin/cat, or a link inside the cd folder: the target stands in a PATH folder
            folder = t.rstrip("/").rsplit("/", 1)[0]
            m = _DYNAMIC.search(folder)
            lit = folder[:m.start()] if m else folder
            if m and not lit.endswith("/"):
                lit = lit.rsplit("/", 1)[0]  # a part cut in the middle (~/.local/b$x): the folders it can stand in start at the part before
            if not lit.strip("/"):
                if base in tools:
                    return True  # a folder known only at run time ($B/cat): a file under a tool's own name is a plant wherever it lands
                continue  # (a part with a glob in it, or /: not a PATH folder we can name)
            lit = os.path.realpath(os.path.expanduser(lit))
            if any(d == lit or d.startswith(lit.rstrip("/") + "/") for d in path_dirs):
                return True
    return False


def _path_shadows_tool(names=None):
    """Issue 265, gap 1 across calls: True when a folder ahead of the system folders in PATH (or a relative one) holds a file named like a storing tool
    (HEREDOC_DATA_WORDS, gh, git) that also stands in a system folder: an earlier call could have planted it. A tool found only outside the system folders
    (gh in ~/.local/bin) is not a shadow of anything. KNOWN COST, accepted: on a machine whose git or gh stands in a folder ahead of the system one (Homebrew on
    Linux) this reads every note heredoc as code, so an apostrophe in a commit message is refused there; the note then goes in a file, or the folder is listed in
    the tests' PATH. A name change made by an earlier call outside PATH (a function in a sourced snapshot file) is not seen either."""
    dirs = [d or "." for d in os.environ.get("PATH", "").split(":")]
    system = {os.path.realpath(d) for d in _SYSTEM_BIN}
    for name in names or HEREDOC_DATA_WORDS | {"gh", "git"}:  # (names: another tool to judge the same way, date for issue 456)
        hits = [d for d in dirs if os.path.isfile(os.path.join(d, name)) and os.access(os.path.join(d, name), os.X_OK)]
        first = next((k for k, d in enumerate(hits) if os.path.realpath(d) in system), None)
        if first is not None and first > 0:  # a system copy exists and a non-system one comes before it
            # Issue 412: a file ahead of the system copy is judged on its own. One the guard can vouch for (see _vouched_binary) is the user's own newer install
            # of that tool (gh in ~/.local/bin), not a plant, and does not turn every heredoc note into code. Any one that cannot be vouched for still does.
            system_copy = os.path.join(hits[first], name)
            if any(not _vouched_binary(os.path.join(d, name), system_copy) for d in hits[:first]):
                return True
    return False


_VOUCH_AGE_SECONDS = 24 * 3600  # a file that stood unchanged this long was not planted by this session's earlier calls


def _vouched_binary(path, system_copy):
    """Issue 412: True when a file standing ahead of a system tool on PATH can be told from a plant. A plant is a copy or link of a shell, or a script, made by
    an earlier call; the user's own install of the tool (gh in ~/.local/bin) is an old compiled program. Vouched for when any of these holds, and never when the
    file's real name is a shell:
      - it is the system copy itself reached by another route (a link to /usr/bin/gh), or the same bytes as it;
      - it is a regular file or a link to one, kept by this user or root and not writable by group or others, that is a compiled program (starts with the ELF
        mark, so no script) and whose own change time, and its link's, is older than _VOUCH_AGE_SECONDS. A copy, move, link or chmod made by an earlier call is
        newer than that whatever date it carries (cp -p, touch -d), because the change time is set by the system; `ln -s /bin/sh` is caught by the link's own time, and so is a recent link anywhere in a chain of links. A link whose real name does not start with the tool's name (gh -> python3) is never vouched for.
    KNOWN COST, accepted: a tool reinstalled within the last day (gh upgrade) is unvouched for a day and heredoc notes are read as code until then. KNOWN GAP,
    accepted: a compiled program planted more than a day ago by a route no call of this guard saw."""
    try:
        real = os.path.realpath(path)
        if os.path.basename(real) in _SHELL_NAMES or os.path.basename(path) in _SHELL_NAMES:
            return False
        if system_copy and real == os.path.realpath(system_copy):
            return True
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return False
        if os.path.islink(path) and not os.path.basename(real).startswith(os.path.basename(path)):
            return False  # a link to a program of another name (gh -> an old python3) is not that tool
        if system_copy and st.st_size == os.stat(system_copy).st_size:
            with open(real, "rb") as a, open(system_copy, "rb") as b:
                while True:
                    ca, cb = a.read(1 << 20), b.read(1 << 20)
                    if ca != cb:
                        break
                    if not ca:
                        return True  # the same bytes as the system copy
        if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022:
            return False
        with open(real, "rb") as f:
            if f.read(4) != b"\x7fELF":
                return False
        now = time.time()
        if now - st.st_ctime < _VOUCH_AGE_SECONDS:
            return False
        cur = path
        for _ in range(40):  # every link in the chain counts, not only the first: a recent middle link is a recent plant
            ls = os.lstat(cur)
            if now - ls.st_ctime < _VOUCH_AGE_SECONDS:
                return False
            if not stat.S_ISLNK(ls.st_mode):
                return True
            cur = os.path.join(os.path.dirname(cur), os.readlink(cur))
        return False
    except OSError:
        return False


def split_data_heredocs(cmd):
    """The split described below. An alias, function, eval or the like anywhere in the text makes it strict (the reading of echo and of a
    # comment could then differ from bash's); the word `command` or `function` in a note is not one. So when the text looks shadowed, the
    quoted $(cat <<'EOF' ... EOF) notes and the heredoc bodies in it are cut out first (a probe run that assumes nothing is shadowed) and the shadow
    test is run again on what is left. A note is data for bash whatever it says; a shadow word outside a note or a body still counts."""
    if "$(" in cmd and _echo_shadowed(cmd):
        found = []
        probe_code = _split_data_heredocs(cmd, cmd, found)[0]
        if probe_code != cmd:
            # Hub case 11, 1 Dec 2026: git commit -F - <<'EOF' with a lone ' in the message, then T=$(mktemp -d) && docker run -v $T:... The apostrophe in the
            # body made the shadow test on the whole text fail, so the call was read strictly and refused. The probe cut every heredoc body, comment and quoted
            # note out; the shadow test is run again on what is left, so a shadow word outside them (alias, eval, a function) still makes the call strict.
            return _split_data_heredocs(cmd, probe_code, None)
    return _split_data_heredocs(cmd, cmd, None)


def _split_data_heredocs(cmd, shadow_text, probe):
    """Return (code, bodies, opaque, send_code):
      code      cmd with every heredoc body (and its terminator line) and every comment taken out; this is what is word-split and checked
                for the token folder;
      bodies    the bodies of data heredocs: searched for the token folder's name, never word-split;
      opaque    the text of comments and the bodies of the other heredocs (an interpreter's, a shell's, curl's code): checked row by row on
                their own with no allowlist, so their quotes cannot leak into the command lines around them (issue 234);
      send_code code without the logical lines that only print or store text (echo/printf with cat, tee ...): the text checked for a send address (issue 235).
    Any doubt (an unclosed quote, a substitution, a heredoc with no terminator, $'...') returns (cmd, [], [], cmd), so nothing is loosened."""
    n, i = len(cmd), 0
    code, bodies, line, pending = [], [], [], []
    opaque, send, notes = [], [], []
    echo_ok = probe is not None or not _echo_shadowed(shadow_text)  # (a probe run reads as if nothing were shadowed, to find the notes)
    all_data = [True]  # echo/printf prose is exempt only when EVERY logical line of the command is a data line (security review 27 Nov)
    q = None

    def emit(text, echo_data=False):
        """echo_data: this line is echo/printf prose; it is dropped from send_code at the end, if every line of the command is a data line."""
        code.append(text)
        send.append((text, echo_data))
        if all_data[0] and text.strip() and not _heredoc_line_is_data(text, ECHO_WORDS):
            all_data[0] = False  # a pipe at the end of a line, a { group, a for loop, xargs, eval, a variable: the echo may feed or become code

    while i < n:
        c = cmd[i]
        if q == '"' and c == "$" and echo_ok and cmd.startswith("$(", i):
            # Hub case, 4 Dec 2026 (guard-push, refused twice): gh pr create --body "$(cat <<'EOF' ... EOF\n)" . The note is inside double quotes, and the quotes in its
            # text ("I can't ...", a ; in a sentence) were read as the command's own, so the note was cut into pieces and a piece with an odd ' was refused. Bash reads the
            # note as the substitution's own text, with its own quote state; it is the same quoted $(cat <<'EOF' ... EOF) note as above and is stepped over the same way.
            # (the text before the note is read with its closed multi-word "..." strings blanked: a title that says "read in the weekly review" is not a read command)
            hs = _heredoc_subst(cmd, i) if _names_cannot_change(_blank_prose_strings("".join(code) + "".join(line) + '"')) else None
            if hs:
                end, body = hs
                if probe is not None:
                    probe.append((i, end))
                bodies.append(body)
                opaque.append(SubstBody(body))
                line.append("$(cat)")
                i = end
                continue
        if q:
            line.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                line.append(cmd[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            line.append(c + cmd[i + 1])
            i += 2
            continue
        if c == "`" or (c == "$" and i + 1 < n and cmd[i + 1] in "('\"{"):
            sub = SIMPLE_SUBST.match(cmd, i) if c == "$" and cmd[i + 1] == "(" else None
            if not sub and echo_ok and c == "$" and cmd[i + 1] == "(" and _FOR_HEADER_END.search("".join(line)):
                sub = FOR_LIST_SUBST.match(cmd, i)  # the list of a for loop: a closed read-only pipeline (refusal 18). It stays in the code text, checked there; only the heredoc after it is judged by _python_for_loop_heredoc
            if not sub and echo_ok and c == "$" and cmd[i + 1] == "(" and _ASSIGN_HEAD.search("".join(line)):
                sub = ASSIGN_READ_SUBST.match(cmd, i)  # NAME=$(closed read-only pipeline): stays in the code text, checked there
            if not sub and echo_ok and c == "$" and cmd[i + 1] == "(":
                # Hub case 6: msg=$(cat <<'EOF' ... EOF\n) holds a note. A lone ' or " in the note made the old reading give up and word-split it
                # as shell. The body is data: it goes to the folder-name check and to the row-by-row check an interpreter's body gets, so a
                # note that names the token folder or a send call is refused exactly as before.
                # (only when nothing before it could make cat something else: the same gate the ordinary heredoc path uses)
                hs = _heredoc_subst(cmd, i) if _names_cannot_change("".join(code) + "".join(line)) else None
                if hs:
                    end, body = hs
                    if probe is not None:
                        probe.append((i, end))
                    bodies.append(body)
                    opaque.append(SubstBody(body))
                    line.append("$(cat)")
                    i = end
                    continue
            if not sub or not echo_ok:  # (an alias could stand for case or a quote: the strict reading stays when one can be defined)
                return cmd, [], [], cmd
            line.append(sub.group(0))  # kept in the code text, so it is still word-split and checked there
            i = sub.end()
            continue
        if c in "'\"":
            q = c
        elif c == "#" and (not line or (line[-1][-1:] in " \t;&|()\n" and not line[-1].startswith("\\")
                                        and not line[-1].startswith("$(")  # $(..)# is one word: the # is not a comment (third review)
                                        and not (line[-1] == "(" and len(line) > 1 and line[-2][-1:] in tuple("@?*+!")))):
            # (not after an extglob opener @( ?( *( +( !( : there the # is part of a pattern word, and what follows is still a command)
            # a # after an escape pair (\<space>, \<newline>) is part of a word, not a comment; only a real word start begins one
            # (anywhere earlier in the command, not just on this line: a regex or pattern group may run over newlines, and bash drops a
            # backslash-newline pair, so [\<newline>[ is [[)
            # (also $[ ] legacy arithmetic, a =~ regex, and the keywords whose bodies bash reads in their own way: case, coproc, select, function)
            # (and when an alias, eval, source or the like could be defined: an alias value may hold an open quote that bash carries over to the
            # next lines, so a # there is inside a string; echo_ok is false exactly then)
            if not echo_ok or re.search(r"[@?*+!<>]\(|\[\[|\(\(|\$\[|=~|(?<![\w.-])(?:case|coproc|select|function)(?![\w.-])", cmd[:i].replace("\\\n", "")):
                # an extglob group, a [[ ]] test (a regex after =~ may hold a #) or a (( )) arithmetic open on this line: a # there is not
                # necessarily a comment, so do not guess
                return cmd, [], [], cmd
            j = cmd.find("\n", i)
            j = n if j < 0 else j
            if len(cmd[i:j]) - len(cmd[i:j].rstrip("\\")) & 1:
                return cmd, [], [], cmd  # a real comment does not continue on the next line; a wrongly guessed one does, so do not guess
            opaque.append(cmd[i:j])  # a comment is not run, but it is checked as strictly as an interpreter's code, so a wrong guess fails closed
            i = j
            continue
        elif c == "<" and cmd.startswith("<<<", i):
            line.append("<<<")
            i += 3
            continue
        elif c == "<" and cmd.startswith("<<", i):
            m = HEREDOC_OP.match(cmd, i)
            if not m or (m.end() < n and cmd[m.end()] not in " \t\n;&|<>()"):
                return cmd, [], [], cmd  # a word glued to the closing quote (<<'EOF'x) is one terminator word for bash, not EOF
            word = m.group(2) or m.group(3) or m.group(4) or m.group(5)
            if "\\" in word or "$" in word:
                return cmd, [], [], cmd  # bash's quote removal on such a delimiter is not reproduced here
            pending.append((word, bool(m.group(1)), bool(m.group(2) or m.group(3) or m.group(4)), m.group(0)))
            line.append(m.group(0))
            i = m.end()
            continue
        elif c == "\n":
            text = "".join(line) + "\n"
            line = []
            i += 1
            if not pending:
                emit(text, echo_ok and _echo_line_is_data(text))
                continue
            line_data = _heredoc_line_is_data(text)
            line_no_shell = _line_runs_no_shell(text)
            emit(text)
            # Issue 265, gap 2: a heredoc inside a group, a subshell, a process substitution or a loop prints into whatever a later line feeds it to (`} | bash`,
            # `) | sh`, `done | bash`), which the line that holds the operator does not show. Gap 1: a tool name that an earlier call could have planted in PATH.
            # Both read the body as shell code, never as stored text.
            # (emit already added this line to code.) Review of PR 319: a name changed earlier in the command (hash -p, a function, PATH=, an alias, a source) also makes
            # the tool that reads the body something else, whether or not the heredoc line is data on its own.
            earlier = "".join(code)
            # (an interpreter that takes its program from this very heredoc line is code on its own, so its stdin is only counted from the lines before it)
            prior = earlier[:len(earlier) - len(text)] if earlier.endswith(text) else earlier
            # (round 5 review: a line that ends in a pipe feeds the command on the line after the terminator, `cat <<'EOF' |` ... `EOF` `bash`)
            suspect = (bool(re.search(r"\|&?[ \t]*$", text.rstrip("\n"))) or _open_compound(earlier) or _could_plant_tool(earlier, prior) or _path_shadows_tool()
                       or _name_changed_earlier(earlier))
            for word, tabs, quoted, op in pending:
                data_line, no_shell = line_data, line_no_shell
                if suspect:
                    data_line = no_shell = False
                elif not (data_line and no_shell):
                    # Issue 260: a heredoc feeds only the command it is written on, so `cd x && S=y && python3 a.py > f; cat > $S/n <<'EOF'` is
                    # judged by `cat > $S/n <<'EOF'` alone. The other commands on the line are still checked as code. Only when nothing in the
                    # command lines so far (heredoc bodies left out) could make cat (or any name) something else: no alias, function, eval, PATH
                    # or hash change. A name changed on a later line cannot reach a command that already ran.
                    own = _own_heredoc_segment(text, op) if _names_cannot_change("".join(code)) else None
                    if own is not None:
                        data_line = data_line or _heredoc_line_is_data(own)
                        no_shell = no_shell or _line_runs_no_shell(own)
                body, found, term = [], False, ""
                while i < n:
                    j = cmd.find("\n", i)
                    j = n if j < 0 else j
                    row = cmd[i:j]
                    i = min(j + 1, n)
                    if (row.lstrip("\t") if tabs else row) == word:
                        found, term = True, row
                        break
                    body.append(row)
                if not found:
                    return cmd, [], [], cmd
                if quoted and _python_for_loop_heredoc(text, op, prior, cmd[i:]):
                    opaque.append("\n".join(body))  # python's text, never a shell's: its rows are still checked for the token folder and a send, as a top-level python heredoc's are
                    continue
                if quoted and data_line:
                    note = _note_write_target(_own_heredoc_segment(text, op), op)
                    if note:
                        notes.append((len(bodies), note))
                        bodies.append(NoteBody("\n".join(body)))
                    else:
                        bodies.append("\n".join(body))
                else:
                    text_body = "\n".join(body)
                    # a body a shell may run (or that bash expands, when the heredoc is not quoted and holds a substitution) is also read as one block
                    runs = not no_shell or (not quoted and ("$(" in text_body or "`" in text_body))
                    opaque.append(ShellBody(text_body) if runs else text_body)
            pending = []
            continue
        line.append(c)
        i += 1
    if q or pending:
        return cmd, [], [], cmd
    last = "".join(line)
    emit(last, echo_ok and _echo_line_is_data(last))
    whole = "".join(code)
    for at, note in notes:
        # a note body is trusted only while nothing else in the command could run or read the file it lands in: no name can change, the file's
        # path is written once (the redirect) and no interpreter body names it, and no other heredoc writes it too
        if not (_names_cannot_change(whole) and _note_company_is_inert(whole, [t for _, t in notes], opaque)
                and not any(note in str(o) for o in opaque) and not any(note in str(b) for b in bodies)):
            bodies[at] = str(bodies[at])
    return whole, bodies, opaque, "".join(t for t, e in send if not (e and all_data[0]))


def _body_rows(body):
    """The rows of an interpreter's heredoc body, each checked on its own: the rows as written, and again with every row that ends in an
    odd number of backslashes joined to the next (bash and a python string join them, so a path or an address can be split across rows)."""
    rows = body.split("\n")
    joined, cur = [], ""
    for row in rows:
        cur += row
        if (len(cur) - len(cur.rstrip("\\"))) % 2 == 1:
            cur = cur[:-1]
            continue
        joined.append(cur)
        cur = ""
    if cur:
        joined.append(cur)
    return rows + joined


def _opaque_use(opaque, plain_names=False):
    """"folder", "send" or None for comments and heredoc bodies that are not data: each row on its own (no quote state carries over, so one
    unsplittable row cannot hide the others), and a ShellBody also as one block. plain_names: nothing in the call could run the note, so a SubstBody note is not
    read for a glob option (13 Dec 2026); its rows are still read below. _plain_file_name_spans is kept for callers that still blank dotted file names."""
    for body in opaque:
        if isinstance(body, SubstBody) and not plain_names and _glob_option_reaches_folder(str(body), None, wide=True):
            return "folder"  # (plain_names: nothing in the call can start the note, so its words are no glob words; see the same test in gmail_credential_use)
        for row in _body_rows(body):
            for seg in split_segments(row):
                norm = gmail_norm(seg)
                if GMAIL_DIR.search(norm) or GMAIL_AFA_GLOB.search(norm) or GMAIL_CD_CONFIG.search(norm) or gmail_resolves_into_folder(seg, True, True, False):
                    return "folder"
                if names_send(norm):
                    return "send"
        if _body_path_runs_hit(body):
            return "folder"
        if names_send(gmail_norm(str(body))):  # the whole body at once: a call split over rows (a chain inside parentheses) is one call
            return "send"
        if isinstance(body, ShellBody):
            hit = _shell_body_use(body)
            if hit:
                return hit
    return None


def _body_names_folder(body):
    """True when a data body names the token folder, as typed or with its backslash-newlines joined: the script a heredoc writes is run by a shell that joins
    them (cat ~/.config/afa/gm\\<newline>ail/token.json), and a python string joins them too."""
    text = str(body)
    for t in (text, _join_shell_continuations(text), _blind_join_differs(text) or text):
        norm = gmail_norm(t)
        if GMAIL_DIR.search(norm) or GMAIL_AFA_GLOB.search(norm) or GMAIL_CD_CONFIG.search(norm):
            return True
    return False


def _body_path_runs_hit(body):
    """True when a path-like run of the whole body, read across rows with its quotes and backslashes removed and a [...] group kept whole
    (commas and spaces inside it included), resolves into the token folder. Whatever runs the body (a shell, or python with os.system on a
    string that spans rows), quote state and word splitting cannot hide a glob from this scan. It refuses only a real hit on the folder."""
    flat = re.sub(r"[\"'\\]", "", str(body))
    for run in re.findall(r"(?:\[[^\]\n]*\]|[^\s;<>()|&`\[])+", flat):
        if ("/" in run or run.startswith(("~", "."))) and gmail_resolves_into_folder(shlex.quote(run)):
            return True
    return False


def _shell_body_use(body):
    """A body that bash may run, read the way bash reads it: its own comments and heredocs split out, quote state carried across rows, a segment
    that cannot be split refused, no allowlist."""
    if _glob_option_reaches_folder(str(body), None, wide=True):  # a body bash runs may set a glob option in a way only the wide reading sees
        return "folder"
    code, bodies, opaque, _send = split_data_heredocs(str(body))
    for b in bodies:
        if _body_names_folder(b):
            return "folder"
    blind = _blind_join_differs(code)  # (read as well, quote-blind: blind review of PR 383)
    code = _join_shell_continuations(code)  # hub case 2, 30 Nov 2026: the script's own docker run \<newline> -v ... lines are one command, not segments that cannot be split
    for text in (code,) if blind is None else (code, blind):
        hit = _code_segments_use(text)
        if hit:
            return hit
    return _opaque_use(opaque)


def _code_segments_use(text):
    """"folder" or "send" when a segment of text (code with its heredoc bodies already out) names the token folder, resolves into it (a glob, a cd then a
    relative word) or names a Gmail send address; else None."""
    after_cd, prose_ok = False, not _feeds_shell(text)
    for seg in split_segments(text):
        norm = gmail_norm(seg)
        if GMAIL_DIR.search(norm) or GMAIL_AFA_GLOB.search(norm) or GMAIL_CD_CONFIG.search(norm) or gmail_resolves_into_folder(seg, False, after_cd, prose_ok):
            return "folder"
        after_cd = after_cd or _is_cd_segment(seg)
        if names_send(norm):
            return "send"
    return None


# Claude_Commandz issue 255: shell options change what a glob matches, and gmail_resolves_into_folder expands globs the way Python does. dotglob lets
# ? * [ match a leading dot, nocaseglob ignores case, extglob adds +(..) @(..) !(..) groups, globstar lets ** cross folders, GLOBIGNORE (any value)
# turns dotglob on and hides . and .. from a match. So with one of them set, a glob word that can start at or above the token folder is refused, since
# the Python expansion no longer says what bash would match. The options are looked for by name in the text with quotes and backslashes removed
# (shop""t is still shopt), and a shopt or -O that is given a word built at run time ($x, a backtick) counts too. Fails closed.
# Second blind review of PR 264: the bare word IFS anywhere counts (for IFS in q, read IFS, printf -v IFS q, ${IFS}, IFS=,); only IFS= and IFS='' (empty) and an
# IFS=value that is a prefix of read, mapfile or readarray (it lasts for that one command and bash splits that command's words before it applies) are ordinary
# Security review of the third round: IFS=q read a b <<< "q/home/*/.." makes /home/*/.. a word the text never shows, so the read prefix is ordinary only for a value
# that holds nothing but separator characters: unquoted only , : | (no letters, no $), in plain quotes only space , : | ;, and the \t \n \r escapes only inside $'..'
# (a tab written IFS=$'\t' reads as $t in the text with quotes removed, which is then a variable and counts as a set IFS: a harmless extra look, never a miss)
IFS_SET = re.compile(r"""(?<![\w-])IFS(?![\w-])(?!=(?:$|[\s;&|)]|''(?=$|[\s;&|)])|""(?=$|[\s;&|)]))|=(?:\$'(?:\\[tnr]|[ ,:|;])*'|'[ ,:|;]*'|"[ ,:|;]*"|[,:|]*)[ \t]+(?:read|mapfile|readarray)\b)""")
# a variable name built at run time in a declare, typeset, local, export, readonly or env assignment, or in printf -v or read: declare ${x}IGNORE=x
BUILT_NAME = r"(?<![\w.-])(?:(?:declare|typeset|local|export|readonly|env)\b(?:[ \t]+-\S+)*[ \t]+[\w]*[$`{][^\s=;&|]*=|printf[ \t]+-v[ \t]*\S*[$`{]|(?:read|mapfile|readarray)\b(?:[ \t]+-\S+)*[ \t]+(?![()])\S*[$`{])"
# Hub refusal 14 Dec 2026 (band-sync, a README paragraph in a python heredoc: "is read (`judge_mono` returns at ..."): in prose the word after read is "(`judge_mono`". A word of read
# that STARTS with a ( or ) is never a variable name (bash reads read (x as a syntax error), so it builds no name. Every other word still counts, including a word with a paren
# later: read takes a[expr], and bash evaluates a subscript as arithmetic, so read 'a[($n=1)]' can set a variable whose name is built at run time (blind review of this change).
GLOB_OPTION = re.compile("|".join((r"(?<![\w-])(?:dotglob|nocaseglob|extglob|globstar|GLOBIGNORE|BASHOPTS|globdots|glob_dots|extendedglob|extended_glob|kshglob|ksh_glob|setopt|unsetopt|globskipdots|globasciiranges)(?![\w-])",
                                   # fifth blind review: zsh reads option names without regard to case or underscores (GLOB_DOTS, NO_CASE_GLOB), and globasciiranges off
                                   # makes [A-Z] follow the locale's order
                                   r"(?i:(?<![\w-])(?:no_?)?(?:glob_?dots|case_?glob|extended_?glob|ksh_?glob|glob_?skip_?dots)(?![\w-]))",
                                   IFS_SET.pattern,  # an IFS set to something (or ${IFS} used as a separator) splits words on other characters; while IFS= read -r is ordinary
                                   BUILT_NAME,
                                   r"(?<![\w.-])shopt\b[^;&|\n]*[$`{*?\[]",
                                   r"(?<![\w.-])(?:bash|sh|zsh|ksh)\b[^;&|\n]*[ \t]-[A-Za-z]*[Oo][ \t]*[^\s;&|]*[$`{*?\[]")))
EXT_GLOB_GROUP = re.compile(r"[?*+@!]\(")
# A brace group that bash leaves as typed: {commit} in the git revision HEAD^{commit}, {upstream} in @{upstream}, {} . Bash expands a group only when it holds a
# top-level comma or a .. sequence, so one with neither (and no brace, $ or backtick inside) is plain text and not a glob character (Jonathan, 1 Dec 2026: a git
# check with feat/a^{commit} after a cd was refused as a possible walk into the mail token's folder). {a,b}, {1..3}, ${x} and nested groups are not touched.
LITERAL_BRACE_GROUP = re.compile(r"(?<!\$)\{(?:(?!\.\.)[^{},$`\\])*\}")


def glob_char(word):
    """GMAIL_GLOB.search over word with its literal brace groups taken out: the first glob character of what bash would really treat as a pattern."""
    return GMAIL_GLOB.search(LITERAL_BRACE_GROUP.sub("", word))


def _glob_comp_cannot_name(comp, folder):
    """True when the FIRST part of a word (comp) holds a literal colon outside its brackets and, read as a glob pattern, matches no name on the way to the token folder
    (its parts, ., .., and every name inside it): the part [PR](https: of a markdown link [PR](https://github.com/..), or 452](https: of its second half, is that,
    so a word that starts with it reaches nothing (a name made only to hold a colon, or a link to the folder under such a name, is read by _glob_comp_names_a_start_entry, and the call site lets only a URL first part, http: or https:, use this at all).
    Any $, backtick, backslash, brace, extglob group or [:class:] makes it unreadable here, and then it is False (2 Dec 2026, the hub's gh issue create with a
    backtick word and a markdown link in its heredoc body, refused as a walk into the mail token's folder). Only the first part is read: a colon name inside the
    token folder itself is a path the guard still judges as before. The fnmatch below only looks at names ON the token folder's own path, and none of them holds a colon,
    so by itself it clears every colon part: what protects the skip is _glob_comp_names_a_start_entry (names that exist where the word starts; a link named x:y to the
    home folder is one). A bracket negation [!x] or [^x] returns False: fnmatch reads [^x] as the set ^ and x, bash as not x."""
    if re.search(r"[$`\\{}]", comp) or EXT_GLOB_GROUP.search(comp) or re.search(r"\[[:=.]", comp):
        return False
    if re.search(r"\[[!^]", comp):
        return False  # bash negates a bracket with [!x] and [^x]; fnmatch reads [^x] as the set ^ and x, so a negated bracket is not modelled here (security notice on d7046d4)
    if ":" not in re.sub(r"\[[^\]]+\]", "", comp):
        return False
    names = {".", ".."} | {part for part in folder.split(os.sep) if part}
    for _root, dirs, files in os.walk(folder):
        names.update(dirs)
        names.update(files)
    pattern = comp.lower()
    return not any(fnmatch.fnmatchcase(name.lower(), pattern) for name in names)


def _glob_comp_names_a_start_entry(comp, absolute_start, bases, folder):
    """True when the first part of a word (comp), read as a glob, matches a name that EXISTS (dot names too) in a folder the word can start from: / for an absolute word,
    otherwise the working folders (bases) and, because a cd the text does not place can go anywhere, the home folder and the token folder's parents. Such a name could be a
    link (ln -s / x:y) that carries the glob to the token folder, as the old reading followed through realpath (sixth blind review of d7046d4). The colon filter in
    _glob_comp_cannot_name only looks at names ON the token folder's own path, so this is what protects the skip. An unreadable folder counts as a match (no skip)."""
    starts = [absolute_start] if absolute_start else list(bases) + [os.path.expanduser("~"), os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))]
    pattern = comp.lower()
    for start in starts:
        try:
            names = os.listdir(start)
        except OSError:
            return True
        if any(fnmatch.fnmatchcase(name.lower(), pattern) for name in names):
            return True
    return False
# In the text with quotes and backslashes removed, a tab written IFS=$'\t' reads as IFS=$t; there (and only there) a $ and t, n or r are the escape, so that
# ordinary line is not flagged. The raw text is searched with the strict pattern, so a real IFS=$t or IFS=t is still caught.
_TAB_SPELLING = "|[,:|]*)[ \\t]+"
GLOB_OPTION_BARE = re.compile(GLOB_OPTION.pattern.replace(_TAB_SPELLING, "|[,:|]*|\\$[tnr]+)[ \\t]+"))
IFS_SET_BARE = re.compile(IFS_SET.pattern.replace(_TAB_SPELLING, "|[,:|]*|\\$[tnr]+)[ \\t]+"))
assert GLOB_OPTION_BARE.pattern != GLOB_OPTION.pattern and IFS_SET_BARE.pattern != IFS_SET.pattern
# What can set a glob option without naming it: a command word built at run time ($s -s ..., `x` ..., sho{p,q}t), eval, source, a dot-source,
# BASH_ENV or an rc file named in the text (.bashrc, --rcfile; an rc file an earlier call already changed is not seen: filed on issue 265), a function or
# alias of the name shopt. A test bracket, a group brace, a for-loop word list, export and PATH= cannot.
# A function definition: a name at the start of a command (not the middle of a word such as sed's s/a()/b/), then (), then a compound command as its body
# ({ ( [[ if while until for case select, a newline or a comment before it allowed). A definition of the name shopt can set an option; a call such as
# x.read() or the text of a sed script cannot (hub case 6, 28 Nov 2026: sed -i 's/\.click()/.click({ x })/g' tripped the wide check).
FUNCTION_DEFINITION = re.compile(r"(?<![^\s;&|(){}!])[\w.-]+[ \t]*\([ \t]*\)(?=[ \t\n]*(?:#[^\n]*\n[ \t\n]*)*(?:\{|\(|\[\[|(?:if|while|until|for|case|select)(?![\w-])))")
# The second parenthesis of `$(( .. ))` is arithmetic, not a subshell, when a `))` closes it (parentheses nested up to two deep inside are counted):
# `$(( $(cat f) / 2 ))` opens no command, while `$(( $k x ) )` (a subshell in a substitution) does (hub memory check, 2 Dec 2026).
_PAREN_RUN_1 = r"(?:\([^()]*\)|[^()])*"
_PAREN_RUN_2 = r"(?:\(" + _PAREN_RUN_1 + r"\)|[^()])*"
OPTION_SETTER = re.compile(r"(?:^|[;&|\n){!]|(?<![\w.-])(?:(?<!\$\()\(|\((?!" + _PAREN_RUN_2 + r"\)\)))|(?<![\w.-])(?:then|do|else|elif|if|while|until)\(?|(?<![\w.-])time(?:[ \t]+-p)?(?:[ \t]+--)?[ \t]*\(?|(?<![\w.-])coproc(?:[ \t]+\w+)?[ \t]*\(?)[ \t]*"
                           r"(?:(?:[A-Za-z_]\w*=\S*|\d*[<>]+&?[ \t]*\S+|(?:command|builtin)(?:[ \t]+-p+)*(?:[ \t]+--)?)[ \t]+)*[\w.-]*(?:[$`]|\w\{(?=[^}]*(?:,|\.\.)))"  # a brace that builds a word holds a comma or a .. (sho{p,q}t); END{print r} in an awk program builds none (hub case, 2 Dec 2026, 3:09 PM). command and builtin may stand before the variable (review-399, 2 Dec 2026: command $k FILE with k=source); -v is left out, it only prints
                           r"|(?<![\w.-])(?:--rcfile|--init-file)(?![\w-])|" + FUNCTION_DEFINITION.pattern)


def _mask_substitutions(text):
    """text with every $(..) span (nested parentheses counted) and every backtick span replaced by $S, so a word that holds one is not cut at its spaces."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("$(", i) or text.startswith("\x02(", i):  # (\x02 is how _protected_expansions writes the $ of a $( ) inside double quotes: its span is \x01S)
            depth, j = 0, i + 1
            while j < n:
                depth += (text[j] == "(") - (text[j] == ")")
                if depth == 0:
                    break
                j += 1
            out.append("$S" if text[i] == "$" else "\x01S")
            i = j + 1
        elif text[i] == "`":
            j = text.find("`", i + 1)
            out.append("$S")
            i = n if j < 0 else j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


# a heredoc, a comment, or a ${..} that holds a paren: not read here; a case is unplaced only inside a substitution span (_MASK_CASE). A here-string (<<<, exactly three) is read like any other redirection: it has no body lines
# after it, so the words after it are placed the usual way. Its word is read as the masker reads every word, and a here-string that feeds a shell is judged by the
# callers that look for one (2 Dec 2026, fix (c): `cat <<< x` in front of echo "$(a)" "$(b)" made the masker give up, so OPTION_SETTER read `) $(b)` as a command
# word built at run time and the wide glob check refused the later word $L/${p}/w, album-sideways' third refusal)
# (a # inside a single-quoted word is text, not a comment: it is looked for in the text with those words taken out, _without_single_quoted, which gives the text back
# whole whenever it cannot read the quotes with certainty; hub case, 4 Dec 2026, the sed script s|^## Done$|## Done\n- x| made the masker give up)
_MASK_UNPLACED = re.compile(r"(?<!<)<<(?!<)|<<<<|\$\{[^}]*[()]")
# A case is no longer a reason to give up on the whole command: only a span that holds the word case is not placed. Issue 517, 5 Dec 2026: for f in a.py; do
# b=$(basename $f); case $f in ..) ..;; esac; done made the masker return None, so OPTION_SETTER read b=$(basename $f) as an assignment prefix and $f as a
# command word built at run time, and the wide glob check refused a command that touches no secret
_MASK_CASE = re.compile(r"(?<![\w.-])case(?![\w-])")
_MASK_COMMENT = re.compile(r"(?:^|[\s;&|(])#")
# An ANSI-C or locale quoted word ($'..', $"..") is not read here either, but it is found by the reading itself, where a $ stands outside any quote and
# a ' or " follows it. Hub case 11, 29 Nov 2026: this was a pattern over the raw text, so the $ that ends a quoted word ('(glb)$', a grep pattern) was
# taken for one, the substitutions of the whole command went unplaced, and a for-loop over $(git worktree list ... awk '{print $2}') followed by that
# pattern was refused as reading the token folder.
def _ansi_c_word_at(text, i):
    return text[i] == "$" and text[i + 1:i + 2] in ("'", '"')


def _span_inside(text, i, j, c):
    """The inside of the span that starts at text[i] (c is its first character, a backtick or the $ of $( ) and ends before text[j-1]. A backtick span's
    inside is what bash runs after it takes one level of escaping off (\\` becomes `, \\\\ becomes \\, \\$ becomes $), so a backtick span nested in it
    is placed when the inside is read again (security review of PR 282)."""
    if c == "`":
        return re.sub(r"\\([`\\$])", r"\1", text[i + 1:j - 1])
    inside = text[i + 2:j - 1]
    arith = _arithmetic_body(inside)
    return inside if arith is None else ": " + arith  # ": " keeps the first word of an arithmetic body from reading as a command position


def _arithmetic_body(inside):
    """For the inside of a $(..) span that is really $(( body )): body, when the span's `(` at the start and `)` at the end close each other and nothing in
    between is a backslash, a backtick or an unbalanced quote; None otherwise (a subshell in a substitution, `$( (cmd) )`, `$(( $k ) )`, keeps the old reading).
    Hub memory check, 2 Dec 2026: the inside `( $(cat f) / 1048576 )` of an arithmetic span was read as a subshell whose first word is a substitution."""
    if not (inside.startswith("(") and inside.endswith(")")) or "\\" in inside or "`" in inside:
        return None
    body = inside[1:-1]
    plain = re.sub(r'"[^"]*"|\'[^\']*\'', "", body)
    if '"' in plain or "'" in plain:
        return None
    depth = 0
    for ch in plain:
        depth += (ch == "(") - (ch == ")")
        if depth < 0:
            return None
    return body if depth == 0 else None


def _mask_quoted_substitutions(text, inners=None):
    """text (as typed, quotes and backslashes still in it) with every real $(..) span and backtick span, found the way bash finds them, replaced by $S;
    None for anything it cannot place with certainty: a heredoc, a span that holds the word case, $'..', $"..", a comment, an unclosed quote or span, a quote
    inside a backtick span. Single-quoted text and an escaped character are never a span or a closer (sed 's/$(/x/', echo '(', \\( ), and in double quotes only a
    real $( or backtick opens one. Each masked span's inside (outermost spans only) is appended to inners when a list is given."""
    if _MASK_UNPLACED.search(text) or _MASK_COMMENT.search(_without_single_quoted(text)):
        return None
    if inners is None:
        inners = []
    n = len(text)

    def span_end(i):  # index after the ) that closes a $( whose inside starts at i, or None
        depth = 1
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
            elif c == "'":
                j = text.find("'", i + 1)
                if j < 0:
                    return None
                i = j + 1
            elif c == '"':
                i = dq_end(i + 1)
                if i is None:
                    return None
            elif c == "`":
                i = bt_end(i + 1)
                if i is None:
                    return None
            elif text.startswith("$(", i):
                i = span_end(i + 2)
                if i is None:
                    return None
            elif _ansi_c_word_at(text, i):
                return None
            else:
                depth += (c == "(") - (c == ")")
                i += 1
                if depth == 0:
                    return i
        return None

    def bt_end(i):  # index after the backtick that closes a backtick span whose inside starts at i, or None
        while i < n:
            c = text[i]
            if c in "'\"":
                return None
            if c == "\\":
                i += 2
            elif c == "`":
                return i + 1
            else:
                i += 1
        return None

    def dq_end(i):  # index after the " that closes a double-quoted word whose inside starts at i, or None
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
            elif c == '"':
                return i + 1
            elif c == "`":
                i = bt_end(i + 1)
                if i is None:
                    return None
            elif text.startswith("$(", i):
                i = span_end(i + 2)
                if i is None:
                    return None
            else:
                i += 1
        return None

    out, i = [], 0
    while i < n:
        c = text[i]
        if c == "\\":
            out.append(text[i:i + 2])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return None
            out.append(text[i:j + 1])
            i = j + 1
        elif c == '"':
            out.append('"')
            i += 1
            while True:
                if i >= n:
                    return None
                c = text[i]
                if c == '"':
                    out.append('"')
                    i += 1
                    break
                if c == "\\":
                    out.append(text[i:i + 2])
                    i += 2
                elif c == "`" or text.startswith("$(", i):
                    j = bt_end(i + 1) if c == "`" else span_end(i + 2)
                    if j is None or _MASK_CASE.search(text[i:j]):
                        return None
                    out.append("$S")
                    inners.append(_span_inside(text, i, j, c))
                    i = j
                else:
                    out.append(c)
                    i += 1
        elif c == "`" or text.startswith("$(", i):
            j = bt_end(i + 1) if c == "`" else span_end(i + 2)
            if j is None or _MASK_CASE.search(text[i:j]):
                return None
            out.append("$S")
            inners.append(_span_inside(text, i, j, c))
            i = j
        elif _ansi_c_word_at(text, i):
            return None
        else:
            out.append(c)
            i += 1
    return "".join(out)


_INERT_SEPARATORS = ";&|(){}!\n"
# text that can rebind what echo or grep is (a PATH assignment, hash, alias, enable, a function, a link or a copy of a program, BASH_CMDS) or that writes
# output to a file or through tee (a script planted here and run later) keeps every separator (security review of PR 324)
_INERT_UNSAFE = re.compile(r"(?<![\w.-])(?:PATH|BASH_CMDS|BASH_ALIASES|ENV|BASH_ENV)=|(?<![\w.-])(?:hash|alias|enable|function|ln|cp|mv|install|tee|dd|coproc|mapfile|readarray|read|exec|trap)(?![\w-])"
                           r"|>>?\|?(?![ \t]*(?:&[0-9-]|/dev/null(?![\w/.-])))|&>|" + FUNCTION_DEFINITION.pattern)


def _brace_with_quote(text):
    """True when a ${..} holds a quote or a backslash: bash starts a nested quote there, so where a double-quoted word ends is not what a plain quote reader says
    (the blind review of PR 324: echo "${x:-"'"}"; $s -s $o hid a real ; as quoted text)."""
    for m in re.finditer(r"\$\{", text):
        depth, end = 1, -1
        for k in range(m.end(), len(text)):  # the matching }, counting nested { } (round 2 of the review: echo "${x:-${y}"'"}"; ... closed at the first })
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    end = k
                    break
        if end < 0 or re.search(r"[\"'\\]", text[m.end():end]):
            return True
    return False


INERT_SEPARATOR_COMMANDS = {"echo", "grep", "egrep", "fgrep"}  # the separator reading below (main's #324) is for these only; printf is in DATA_ARG_COMMANDS for the source-word reading, not here


# the whole script of a sed substitution, s<delimiter>pattern<delimiter>replacement<delimiter>flags, with a delimiter that is punctuation and a backslash only in
# front of another character (never the delimiter), and no e or w flag (those run a command or write a file). Its ; & | ( ) { } ! are sed's text, not the shell's
# (hub job 30 Nov 2026: sed "s|^|$d/|" read as a pipe into the variable command word $d)
_SED_SUBSTITUTION = re.compile(r"s([^\w\s\\])(?:(?!\1)[^\\\n]|\\(?!\1)[^\n])*\1(?:(?!\1)[^\\\n]|\\(?!\1)[^\n])*\1[gGiIpmM0-9]*")


# an address in front of a sed substitution (hub refusal 13 Dec 2026: sed -i "/| word\$/s/A/B/" file): a line number or a /regex/, and a range of two, then an optional !. The regex may
# hold an escaped character, but never a backtick or a $ that starts an expansion, which a double-quoted word would carry out before sed saw it.
_SED_ADDRESS_ONE = r"(?:\d+|/(?:[^/\\\n`$]|\$(?![\w{(])|\\[^\n])*/)"
_SED_ADDRESS = re.compile(_SED_ADDRESS_ONE + r"(?:[ \t]*,[ \t]*" + _SED_ADDRESS_ONE + r")?[ \t]*!?[ \t]*")


def _sed_substitutions_only(body):
    """True when body is one or more sed substitution scripts (_SED_SUBSTITUTION) joined by ; (hub, 6 Dec 2026: sed 's/^> *//;s/ *$//' trims both ends of a line, and a
    script of two substitutions is as inert as one). Each one must end at its flags (g G i I p m M and digits, never e or w) and be followed by ; or the end, so a
    second command that is not a substitution (an e, w, r or y command, a block) makes the whole body not match."""
    pos = 0
    while True:
        a = _SED_ADDRESS.match(body, pos)
        m = _SED_SUBSTITUTION.match(body, a.end() if a else pos)
        if m is None:
            return False
        pos = m.end()
        if pos == len(body):
            return True
        if body[pos] != ";":
            return False
        pos += 1
        while pos < len(body) and body[pos] in " \t":
            pos += 1


# (a double-quoted script too, since 13 Dec 2026: sed -i "/| word\$/s/a/b/" file. Bash expands inside double quotes, so only a body with no backtick, no $ (except an escaped \$,
# which sed then sees as a plain $) and no other backslash is read as sed's text: the body bash hands to sed is then exactly the text that is read here)
_SED_WORD_WITH_SCRIPT = re.compile(r"(?<![\w.-])sed((?:[ \t]+-[\w.-]+)*)([ \t]+)(?:'([^']*)'|\"((?:[^\"\\`$]|\\\$)*)\")")


def _outside_quotes_at(text, end):
    """True when bash is outside every quote and every backslash escape at text[end], reading text[:end] from the start the way bash pairs quotes: a backslash outside
    single quotes escapes the next character, a ' ends at the next ', a " ends at the next unescaped ". False as soon as it cannot tell: a $' or $" word, a backtick or a
    ${ or $( (which read quotes by rules of their own) or a heredoc operator in front of the position, or a # that starts a comment outside every quote (it can hold a quote bash never reads)."""
    before = text[:end]
    if "$'" in before or '$"' in before or "`" in before or "${" in before or "$(" in before or "<<" in before:
        return False
    i = 0
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0 or j >= end:
                return False
            i = j + 1
        elif c == '"':
            i += 1
            while i < end and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            if i >= end:
                return False
            i += 1
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()<>"):
            return False  # a comment outside every quote: it can hold a quote bash never reads
        else:
            i += 1
    return i == end


def _outside_quotes_through_substitutions(text, end):
    """_outside_quotes_at for a position that stands inside a plain $( ) at the top level (hub, 6 Dec 2026: box=$(echo "$box" | tail -1 | sed 's/^> *//;s/ *$//')). A $( ) in front
    of the position that closes before it is stepped over whole (_sub_end follows its own quotes); the one still open at the position starts a fresh quote reading at its
    body. False as soon as it cannot tell: a $( inside double quotes, one that never closes or holds a comment, heredoc or case, ${, $' , $", a backtick, a heredoc operator,
    or a # that starts a comment outside every quote."""
    base = 0
    while True:
        i, found = base, False
        while i < end:
            c = text[i]
            if c == "\\":
                i += 2
            elif c == "'":
                j = text.find("'", i + 1)
                if j < 0 or j >= end:
                    return False
                i = j + 1
            elif c == '"':
                i += 1
                while i < end and text[i] != '"':
                    if text[i] == "`" or (text[i] == "$" and text[i + 1:i + 2] in ("(", "{")):
                        return False
                    i += 2 if text[i] == "\\" else 1
                if i >= end:
                    return False
                i += 1
            elif c == "`" or text[i:i + 2] in ("$'", '$"', "${", "<<"):
                return False
            elif text[i:i + 2] == "$(":
                j = _sub_end(text, i + 2)
                if j < 0:
                    return False
                if j <= end:
                    i = j
                else:
                    base, found = i + 2, True  # still open at the position: its body is a fresh reading
                    break
            elif c == "#" and (i == base or text[i - 1] in " \t\n;&|()<>"):
                return False
            else:
                i += 1
        if not found:
            return i == end


# hub, 6 Dec 2026, a drive-size check: powershell.exe -NoProfile -Command "Get-PSDrive | Select Name,@{n='UsedGB';e={[int]($_.Used/1GB)}}". Inside double quotes bash does no
# globbing and no brace expansion, so the [int], the braces and the / of that text are PowerShell's own and name no file for bash. Only the plain-options form is read this
# way: the word after -Command, double-quoted, holding no backslash, no backtick, no inner quote, and a $ only in front of a name (never $( ${ $((, which run or expand more).
_POWERSHELL_COMMAND_WORD = re.compile(r"(?<![\w.-])((?:powershell|pwsh)(?:\.exe)?(?:[ \t]+-[A-Za-z]+)*[ \t]+-(?i:command|c)[ \t]+)\"((?:[^\"\\$`]|\$(?=[A-Za-z_]))*)\"")


def _without_powershell_commands(text):
    """text with the inside of every double-quoted -Command word of powershell, powershell.exe, pwsh or pwsh.exe (_POWERSHELL_COMMAND_WORD) written as underscores, where
    the text in front of the word leaves bash outside every quote (_outside_quotes_at, as _without_sed_scripts does). Any other word is looked at as before."""
    def blank(m):
        if not (_outside_quotes_at(text, m.start()) or _outside_quotes_through_substitutions(text, m.start())):
            return m.group(0)
        return m.group(1) + '"' + "_" * len(m.group(2)) + '"'
    return _POWERSHELL_COMMAND_WORD.sub(blank, text)


def _without_sed_scripts(text):
    """text with the inside of every single-quoted word that is only a sed substitution script (_SED_SUBSTITUTION, right after the word sed and its plain options) written
    as underscores. What the script says (the word read, cp, tee in a replacement line) is sed's text: it starts no command and rebinds no name, so _INERT_UNSAFE does not
    look at it (hub case, 4 Dec 2026: "read it back live" in a sed replacement kept every | of the script live, and the | in front of "$f" read as a pipe into a variable
    command word). A script is blanked only where the text in front of its word sed leaves bash outside every quote (_outside_quotes_at: automated review of the first
    draft, a sed 's|a|"; alias x=y; echo "|g' inside a double-quoted word paired differently for a plain regex than for bash). Every other word is looked at as before."""
    def blank(m):
        quote = "'" if m.group(3) is not None else '"'
        body = m.group(3) if m.group(3) is not None else m.group(4)
        if not _sed_substitutions_only(body) or not (_outside_quotes_at(text, m.start()) or _outside_quotes_through_substitutions(text, m.start())):
            return m.group(0)
        return "sed" + m.group(1) + m.group(2) + quote + "_" * len(body) + quote
    return _SED_WORD_WITH_SCRIPT.sub(blank, text)


def _inert_quoted_separators(text):
    """text (as typed, with the $(..) spans already $S) where every ; & | ( ) { } ! and newline that bash reads as plain text is written as _: the ones
    inside single quotes, inside double quotes and after a backslash outside quotes. Stripping the quote characters afterwards (OPTION_SETTER's
    reading) otherwise turns the ) of a quoted grep pattern ("\\.worktrees/$n\\( \\|$\\)" $S/lanes.txt) into a subshell close in front of $S, a variable
    command word (hub-triage's worktree loop, 29 Nov 2026, refused five times). The quotes are placed the way _mask_quoted_substitutions places them (a
    \\ skips its next character outside single quotes, a single quote ends at the next single quote); a closing quote that is not found returns text as it was,
    so the caller reads it the old way.
    Only the words of echo, grep, egrep and fgrep (DATA_ARG_COMMANDS: the command word is plain text and starts its simple command, outside any ( ) group) are
    changed, and a quoted word of sed that is only a substitution script (_SED_SUBSTITUTION): any other quoted word of sed, awk, bash -c or eval can be code, and its
    text keeps every separator. Text that feeds a shell (echo "a; $s -s b" | bash, a
    bash or source segment anywhere) is returned as it was, as is text with a ( or { that opens a group around such a word."""
    # 2 Dec 2026 (band-tracks case c, band-review issue 422): a python3 -c program that stands first in its own command, and a python3 on a plain script file, feed nothing
    # into this shell and change none of its options, the reading _blank_data_args gives them (scripts=True, inline_heads=True); the program word itself is made inert
    # below only when it starts nothing. Any other python (python3 -, -m, behind a pipe or a group) still returns the text as it was.
    plain_text = re.sub(r"[\"'\\]", "", text)
    script_vars = {} if re.search(r"(?<![\w$])IFS(?!\w)", plain_text) else _literal_path_vars(plain_text)
    # A python that sits in a loop or a group (band-review's loop over two branches, issue 422) is not an inline head; it is left out of this check only when every python
    # command word of the text turns out below to run a -c program that starts nothing (every python command word, quoted or spelled with a path too, counted as _feeds_shell counts them, is one of those at the end), else the text comes back as it was.
    py_only = False
    if _feeds_shell(text, scripts=True, inline_heads=True, literal_vars=script_vars):
        if _feeds_shell(text, ignore=("python", "python3"), scripts=True, inline_heads=True, literal_vars=script_vars):
            return text
        py_only = True
    if _INERT_UNSAFE.search(_without_sed_scripts(text)) or _brace_with_quote(text):
        return text
    out, i, n = [], 0, len(text)
    first, cmd_word, word, word_ok, in_word, depth = True, None, "", True, False, 0
    bare_op = -1  # where the last < or > that is a bare operator (not escaped, not quoted) stood: a & or | right behind it is part of <& >& >|, anything else is a separator
    prefix = ("do", "then", "else", "elif", "if", "while", "until", "time", "!", "{")
    args = []  # the words after the command word of this simple command, a plain word as typed and anything else (a quote, $, a glob) as None
    plain_values = None  # _plain_variable_values(text), read once when a double-quoted python program needs it
    py_ok = py_seen = 0  # python command words the scan met, and the ones whose -c program was read as one that starts nothing

    def end_word():
        nonlocal first, cmd_word, word, word_ok, in_word, py_seen
        if in_word:
            if first and not (word_ok and (word in prefix or re.match(r"[A-Za-z_]\w*=", word))):
                cmd_word = word if word_ok else ""
                if os.path.basename(cmd_word) in ("python", "python3"):
                    py_seen += 1
                first = False
            elif not first:
                args.append(word if word_ok else None)
            word, word_ok, in_word = "", True, False

    def python_program(kind, at, body, end):
        """2 Dec 2026 (band-tracks case c, band-review issue 422 of Claude_Commandz): the quoted word right after python -c (and plain flags such as -I) is a program for
        python, not shell text. When it starts nothing (_python_program_starts_nothing, the reading the trigger scan already uses for python3 -I -c), its ; ( ) { } and !
        are plain text, so the ) of print(sys.argv[1]) in front of $W is no subshell close and $W is no variable command word. The program is read by the same rule
        with or without -I: this only decides whether the TEXT can start a command, and a planted module is a different check."""
        nonlocal plain_values, py_ok
        if kind is None or cmd_word not in ("python", "python3") or in_word or not args or args[-1] != "-c" or any(a not in PYTHON_PLAIN_FLAGS for a in args[:-1]):
            return False
        # a variable the command never assigns ($HOME, $T from the environment) can hold the token folder: such a call keeps the old reading, refused when the program
        # indexes argv (issue 422: "a variable that is not assigned in the command stays refused"). A name the text assigns, or a loop word, is judged where it is set.
        for m in re.finditer(r"\$(?:\{(\w+)\}|(\w+))", text[end:]):
            name = m.group(1) or m.group(2)
            if not re.search(rf"(?:^|[;&|\n(]|\bdo\b|\bthen\b)[ \t]*{name}=|\b(?:for|select)\s+{name}(?!\w)", text):
                return False
        if kind == "'":
            ok = _python_program_starts_nothing(body)
        else:
            if plain_values is None:
                plain_values = _plain_variable_values(text)
            ok = _double_quoted_python_program_starts_nothing(text, at, plain_values)
        if ok:
            py_ok += 1
        return ok

    def inert(body=None, kind=None, at=0, end=0):  # the quoted word being read is text of echo or grep at the top level, a plain substitution script of sed, or a python -c program that starts nothing
        if first or depth != 0:
            return False
        if cmd_word in INERT_SEPARATOR_COMMANDS:
            return True
        if python_program(kind, at, body, end):
            return True
        return cmd_word == "sed" and body is not None and _sed_substitutions_only(body)

    while i < n:
        c = text[i]
        if c in " \t":
            end_word()
            out.append(c)
            i += 1
        elif c in ";&|\n" and not (c in "&|" and i and bare_op == i - 1):
            end_word()
            first, cmd_word = True, None
            args.clear()
            out.append(c)
            i += 1
        elif c == "(":
            end_word()
            depth += 1
            first, cmd_word = True, None
            args.clear()
            out.append(c)
            i += 1
        elif c == ")":
            end_word()
            depth = max(0, depth - 1)
            first, cmd_word = True, None
            args.clear()
            out.append(c)
            i += 1
        elif c == "\\" and i + 1 < n:
            nxt = text[i + 1]
            in_word, word_ok = True, False
            out.append(c + ("_" if nxt in _INERT_SEPARATORS and inert() else nxt))
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return text
            in_word, word_ok = True, False
            body = text[i + 1:j]
            out.append("'" + ("".join("_" if ch in _INERT_SEPARATORS else ch for ch in body) if inert(body, "'", i, j + 1) else body) + "'")
            i = j + 1
        elif c == '"':
            close = i + 1
            while close < n and text[close] != '"':
                close += 2 if text[close] == "\\" else 1
            make_inert = inert(text[i + 1:close] if close < n else None, '"', i, close + 1)
            in_word, word_ok = True, False
            out.append(c)
            i += 1
            while True:
                if i >= n:
                    return text
                c = text[i]
                if c == '"':
                    out.append(c)
                    i += 1
                    break
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    out.append(c + ("_" if make_inert and nxt in _INERT_SEPARATORS else nxt))
                    i += 2
                else:
                    out.append("_" if make_inert and c in _INERT_SEPARATORS else c)
                    i += 1
        else:
            in_word = True
            if c in "$`*?[<>":
                word_ok = False  # a variable, a glob or a redirection: not a plain command word
            if c in "<>":
                bare_op = i
            word += c
            out.append(c)
            i += 1
    if py_only and not (py_seen == py_ok == _python_word_count(text)):  # approved, met by the scan and counted by shlex must all be the same pythons
        return text  # a python in a loop or a group that is not a plain -c program: the old reading
    return "".join(out)


def _drop_word_end_dollar(t):
    """A $ right in front of a quote that ends its word ('(glb)$', then a space, ; & | ) or an escaped quote, or the end) is the last character of a quoted word
    and not a variable; stripping the quotes would join it to what follows ($'..' words are decoded elsewhere). A glued quote ('a;$'"s -s x") keeps the $."""
    return re.sub(r"\$(?=['\"](?:[\s;&|)]|\\['\"]|$))", "", t)


_QUOTED_ASSIGNED_VALUE = re.compile(r"(?<![\w.-])([A-Za-z_]\w*\+?=)(?:\"(?:[^\"\\`$]|\$(?!\())*\"|'[^']*')(?=[\s;&|)]|$)")


def _neutral_quoted_assignments(t):
    """t with the value of each plain quoted assignment (M="-v $W:/src:ro", P='cd /w') written as a single letter. The quotes come off before OPTION_SETTER reads the text,
    and then the value's own words (`-v $W:/src:ro`) read as an assignment followed by a command word ($W): a docker loop that assigned its mounts that way was refused
    as a glob-option walk into the mail token's folder (3 Dec 2026, guard-redesign's refused call 2). Only a value that is the whole word is changed (the closing quote is followed
    by a space, ; & | ) or the end) and holds no backslash, backtick or $( ; a command that follows the assignment is read as before, and so is every span the masker placed."""
    return _QUOTED_ASSIGNED_VALUE.sub(r"\1_", t)


def _option_setter_hit(text, depth=0):
    """OPTION_SETTER over text (as typed) with every real $(..) and backtick span read as one word ($S). Hub case 8b, 28 Nov 2026: in
    l=solo-$(echo $m | tr A-Z a-z) the pattern took l=solo-$(echo for an assignment and $m for the command word after it, so an ordinary assigned
    substitution switched the glob-option check on. A command word that really is built at run time stays a hit: the span itself ($(echo shopt) -s x,
    `x` -s x) is $S and $s -s x is a variable. Masking only stops a span being taken for an assignment prefix: the inside of each span is read on its
    own too (recursively), because a setter and the glob can both sit inside one span ($($s -s x; cat */*/token.json)). The spans are found with the
    quotes read first (blind review of the first draft: a ( ) or backtick inside single quotes or after a backslash is text, and masking the
    quote-stripped text let a setter hide between two of them). Whatever _mask_quoted_substitutions cannot place (including a ${..} that holds a
    paren) keeps the old reading of the whole text, and so does the text with its $'..' words decoded when that differs."""
    if depth > 8:
        return True  # nested deeper than we read: treat as a hit (the safe side)
    inners = []
    masked = _mask_quoted_substitutions(text, inners)
    if masked is None:  # something not placed (this includes every $'..' word, the only thing gmail_norm decodes): the whole text, plain and decoded
        # a backtick that opens a span starts a command too (x=`$s -s $o; cat ..`: the old pattern never saw a setter right behind it), so here each one counts as a ;
        # (a $ that ends a quoted word is not a variable here either: a heredoc body that holds '(^|/)x\\.py$' was refused, hub case 11)
        return any(OPTION_SETTER.search(re.sub(r"[\"'\\]", "", t)) or OPTION_SETTER.search(re.sub(r"[\"'\\]", "", t).replace("`", ";"))
                   for t in (_drop_word_end_dollar(text), gmail_norm(text)))
    # Placed text has no $'..' or $".." word outside quotes (the masker returns None for one), so a $ right in front of a quote is the last character of
    # a quoted word ('(glb)$', a grep pattern) and not a variable: it is dropped before the quotes are, or the quote stripping turns "($'" into "($",
    # a variable as the command word (hub case 11, 29 Nov 2026: a grep pattern ending in $ after a for-loop over $(..) switched the check on).
    if OPTION_SETTER.search(re.sub(r"[\"'\\]", "", _neutral_quoted_assignments(_drop_word_end_dollar(_inert_quoted_separators(masked))))):
        return True
    return any(_option_setter_hit(s, depth + 1) for s in inners)


def _could_be_dotdot(c):
    """True for a path part that is only extglob groups and bracket expressions (no letter or digit outside them) and could match ..: an inside that holds a
    dot, a * ? or [, or a group that starts with !. A part with a literal letter outside (!(keep).log) is an ordinary pattern."""
    stripped = c
    inner = []
    for _ in range(200):
        m = re.search(r"[?*+@!]\(([^()]*)\)|\[([^\[\]]*)\]", stripped)
        if not m:
            break
        inner.append((m.group(1) if m.group(1) is not None else m.group(2), m.group(0).startswith("!(")))
        stripped = stripped[:m.start()] + stripped[m.end():]
    else:
        return True  # more groups than the loop reads: refused
    if not inner:
        return False  # (a piece cut from a word at a ( or | has no whole group; the whole word is read as well)
    # an opener or closer left over that was not understood. (1 Dec 2026, notes-switch: the python word samples.json))[packs][switch] leaves a plain )) behind once its
    # brackets are taken out; a paren with no extglob opener in front of it, and no brace or expansion that could build one, is text)
    if re.search(r"[\[\]]|[?*+@!]\(", stripped) or (re.search(r"[()]", stripped) and re.search(r"[{},$`]", stripped)):
        return True
    if re.search(r"[A-Za-z0-9_-]", stripped):
        return False
    if "." in stripped:
        return True  # dots beside a group that can be empty (.?(x). , .*(a).) are .. when the group matches nothing
    # a bracket or group body is safe only when it is plain letters and digits (and ranges between them, none of which can include a dot); anything else, a !, ^, a
    # class such as [:alpha:], a | list holding a dot or glob character, may match ..
    return any(neg or not re.fullmatch(r"[A-Za-z0-9_|]*(?:[A-Za-z0-9_]-[A-Za-z0-9_][A-Za-z0-9_|]*)*", body) for body, neg in inner)


def _assigned_first_at_top_level(bare, name, cmd):
    """True when the one assignment NAME=value stands in the leading block of the text (NAME=value; statements at the very start, the same with and without quotes: bare
    is cmd without its quotes), with no ${NAME:=..} or ${NAME=..}, no other bare word NAME after the block, and no eval, source, local, declare or the like after it.
    (Security review of PR 423: a value taken from an assignment that comes later, sits in a subshell, a branch or a function body, or is a prefix of one command is not
    the value the word has where it is used.)"""
    n = re.escape(name)
    if re.search(rf"\$\{{{n}(?::?=|\[)", bare):
        return False
    # (round 3 blind review of PR 423, and the structure it asked for: the assignment must stand in the LEADING block of the text, NAME=value; statements at the very start,
    # typed the same with and without quotes (_LEADING_ASSIGNMENTS). Nothing then comes before it: no if, &&, ||, pipe, ( ), { }, quoted bracket or backslash-newline.)
    lead = _LEADING_ASSIGNMENTS.match(bare).group(0)
    if lead != _LEADING_ASSIGNMENTS.match(cmd).group(0):
        return False
    # (round 4 blind review: a failing statement before it (UID=0, a readonly name; X=$[1/0], an arithmetic error) makes bash drop the rest of its line, so the
    # assignment never runs. It must be the FIRST statement of the text; nothing stands before it that could fail.)
    lead_names = re.findall(r"(?:^|[;&\n])[ \t]*([A-Za-z_]\w*)=", lead)
    if lead_names.count(name) != 1 or lead_names[0] != name:
        return False
    rest = bare[len(lead):]
    # the name appears nowhere else as a bare word (wait -p L, eval L$E=, $U L, echo L, read L, printf -v L): only as $NAME or ${NAME}
    if re.search(rf"(?<![\w${{]){n}(?!\w)", rest) or re.search(rf"(?<!\$)\{{{n}\}}", rest):  # ({L}> opens a descriptor and sets L to its number)
        return False
    # a command that runs text this reader cannot follow may set or unset the name
    if re.search(r"(?<![\w.-])(?:eval|source|builtin|command|trap|local|declare|typeset)(?![\w-])", rest) or re.search(r"(?:^|[;&|\n(])[ \t]*\.[ \t]", rest):
        return False
    # (automated security review of the round 4 commit: a command that takes a variable NAME can be given it through another variable (X=L; unset $X), an ANSI-C string
    # ($'\x4c') or an arithmetic ((X=0)), none of which shows the name as a bare word: with any of them after the block, no variable is read this way)
    if (re.search(r"(?<![\w.-])(?:read|mapfile|readarray|wait|getopts|unset|export|readonly|let|compgen)(?![\w-])|printf\s+-v", rest)
            or "((" in rest or "$'" in cmd[len(lead):]):
        return False
    # (the same review, second finding: every other place bash evaluates arithmetic or builds a name from an expansion is refused too, so the code fails closed on what it
    # cannot follow instead of listing builtins: $[ ], [[ ]], a subscript (a[..]=, ${a[..]}), a ${x:offset}, ${!x}, and a command word that is itself an expansion)
    if (re.search(r"\$\[|\[\[|\$\{!|\w\[[^\]\n]*\]\+?=|\$\{\w+\[|\$\{\w+:[^-=+?\n]", rest)
            or re.search(r"(?:^|[;&|\n({])[ \t]*(?:then[ \t]+|do[ \t]+|else[ \t]+|elif[ \t]+|time[ \t]+|![ \t]+)?[$`]", rest)):
        return False
    return True


_SHELL_C = re.compile(r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|ash|mksh|rbash|busybox)\b[^;&|\n]*\s-\w*c")  # (-c anywhere in a flag group: -ce, -cx; a shell name before it on the same segment, which only ever refuses more)


def _used_inside_single_quotes(cmd, name):
    """True when the text may hand $NAME to another shell or read it as something else: a heredoc (<<) or a backslash-newline, a \\$ escape, a shell given -c (env sh -c
    "grep -r x \\$L/*"), or $NAME after an odd number of single quotes (round 2 and 3 blind reviews and the automated security review of PR 423: the child shell has no
    value for it)."""
    n = re.escape(name)
    if "\\\n" in cmd or "<<" in cmd or "\\$" in cmd or _SHELL_C.search(cmd):
        return True
    pat = rf"\$(?:\{{{n}\}}|{n}(?!\w))"
    # (round 5 blind review: a $ split from its name by a quote or a backslash, "$"L or $\L, is the text $L to the shell that reads it next, and the parent never expands
    # it: a use that shows only once the quotes and backslashes are taken out is such a use)
    if len(re.findall(pat, cmd)) != len(re.findall(pat, re.sub(r"[\"'\\]", "", cmd))):
        return True
    return any(cmd[:m.start()].count("'") % 2 == 1 for m in re.finditer(pat, cmd))


_LITERAL_VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
# Names the shell sets or reads itself: an assignment to a readonly one fails (UID=/x) or is ignored (GROUPS=/x), and the others steer cd, PATH lookups or splitting, so
# none of them is read as "this text assigned it to this folder" (review 4, B3).
_SPECIAL_VARS = frozenset({"UID", "EUID", "PPID", "GROUPS", "BASHPID", "SECONDS", "RANDOM", "SRANDOM", "LINENO", "SHLVL", "PWD", "OLDPWD", "CDPATH", "IFS", "PATH",
                           "HOME", "SHELLOPTS", "BASHOPTS", "BASH_ENV", "ENV", "PS4", "PROMPT_COMMAND", "GLOBIGNORE", "FIGNORE", "HISTFILE", "OPTIND",
                           # names bash rewrites by itself as it runs, so a value the text gave them is gone by the time a glob is read (review-399 of PR 423): DIRSTACK[0] always
                           # equals the current folder (every cd or pushd overwrites it) and _ holds the last word of the previous command
                           "DIRSTACK", "_", "BASH_ARGV0", "BASH_COMMAND", "BASH_REMATCH", "REPLY", "OPTARG", "MAPFILE", "COPROC", "PIPESTATUS", "FUNCNAME", "BASH_SOURCE",
                           "BASH_LINENO", "BASH_ARGC", "BASH_ARGV", "BASH_SUBSHELL", "HISTCMD", "EPOCHSECONDS", "EPOCHREALTIME", "COLUMNS", "LINES", "BASH_EXECUTION_STRING",
                           "BASH_ALIASES", "BASH_CMDS", "BASH", "COMP_WORDS", "COMP_CWORD", "COMP_LINE", "COMP_POINT", "COMP_KEY", "COMP_TYPE", "COMP_WORDBREAKS", "COMPREPLY",
                           "READLINE_LINE", "READLINE_POINT", "READLINE_MARK",
                           # the shell's own start-up values (readonly, or kept as the shell set them): never a folder the text chose
                           "BASH_VERSINFO", "BASH_VERSION", "BASH_MONOSECONDS", "BASH_TRAPSIG", "HOSTNAME", "HOSTTYPE", "MACHTYPE", "OSTYPE"})
_URL_VALUE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9_./:@%+-]+")


def _literal_path_vars(bare, home=None, mktemp_names=None):
    """Variables that the command assigns exactly once, to a literal absolute path (no glob character, no expansion, no ~, no . or .. part, not HOME or another name
    the shell sets or reads itself: _SPECIAL_VARS holds PWD, OLDPWD, UID, EUID, PPID, GROUPS and the like) or to a web address (a plain word, never a folder: _cd_folders turns a cd to one down), and never changes another way (+=, read, for, mapfile, printf -v, declare -n, unset, export -n). bare is the command without its quotes.
    home: the home folder to read a leading ~/ as (hub case 8, 30 Nov 2026: L=~/.claude/scripts/lane.sh; $L --send ...), given only when the command does not
    change HOME; bash expands that ~ when it assigns, so the value is the same literal path."""
    values = {}
    counts = {}
    for m in re.finditer(r"(?:^|[\s;&|(])(?:(?:export|declare|local|readonly|typeset)\s+(?:-\w+\s+)*)?([A-Za-z_]\w*)=([^\s;&|<>()]*)", bare):
        name = m.group(1)
        counts[name] = counts.get(name, 0) + 1
        values[name] = m.group(2)
    result = {}
    for name, value in values.items():
        if home and value.startswith("~/"):
            value = home.rstrip("/") + value[1:]
        # (1 Dec 2026, hub-jobs: R=https://github.com/OWNER/REPO/pull; ... "$R/376 merged" is a web address, never a folder. A value that is a URL, letters of a scheme then ://
        # and only name characters, / . : @ % + and -, with no . or .. part, is read as a plain literal for a word built from it, so $R/376 is not an unreadable
        # variable word once a function definition arms the wide check; a cd to it is no folder and stays an unplaced move.)
        if counts[name] == 1 and name not in _SPECIAL_VARS and _URL_VALUE.fullmatch(value) and not any(part in (".", "..") for part in value.split("/")):
            if not re.search(rf"(?<!\w){re.escape(name)}(?:\+=|\[)|\b(?:read|mapfile|readarray|getopts|unset)\b[^;&|\n]*(?<!\w){re.escape(name)}(?!\w)|\b(?:for|select)\s+(?:{re.escape(name)}(?!\w)|\(\([^;&|\n]*(?<!\w){re.escape(name)}(?!\w))|-v\s*{re.escape(name)}(?!\w)|\b(?:declare|typeset|local|export)\b[^;&|\n]*\s-\w*n", bare):
                result[name] = value
            continue
        if counts[name] != 1 or name == "HOME" or name in _SPECIAL_VARS or not value.startswith("/") or re.search(r"[*?\[\]{}$`~\\!]", value):
            continue
        if any(part in (".", "..") for part in value.split("/")):
            continue
        n = re.escape(name)
        # (2 Dec 2026, notes-brass: for f in $L/clips/*.mp3 names L after `in`, which reads it and sets nothing. Only the loop's own variable, the word right after for or
        # select, is set by the loop; an arithmetic for ((..)) that mentions the name is read as before.)
        if re.search(rf"(?<!\w){n}(?:\+=|\[)|\b(?:read|mapfile|readarray|getopts|unset)\b[^;&|\n]*(?<!\w){n}(?!\w)|\b(?:for|select)\s+(?:{n}(?!\w)|\(\([^;&|\n]*(?<!\w){n}(?!\w))|-v\s*{n}(?!\w)|\b(?:declare|typeset|local|export)\b[^;&|\n]*\s-\w*n", bare):
            continue
        result[name] = value
    # (2 Dec 2026, review-399's install test: mk() { H=$(mktemp -d "$S/home-XXXXXX"); mkdir -p $H/repos ...; }; HOME=$H bash ... was refused as the token folder because the
    # function armed the wide check and $H could not be read. A variable assigned once from mktemp -d whose template, or whose -p folder, is a literal absolute path is a
    # new empty folder DIRECTLY inside that literal folder, whatever name mktemp picks, so it is read as DIR/<template with its X's>: the word is then judged as that
    # absolute path, and a literal folder that is, or links into, the token folder still refuses. mktemp with no literal folder ($TMPDIR is read) is never read this way.)
    # (blind review: a caller that does not pass mktemp_names, and so cannot limit the reading to the front of a command word, gets no mktemp variable: $H may be empty)
    if mktemp_names is None:
        return result
    for m in re.finditer(r"(?:^|[\s;&|(])(?:(?:export|declare|local|readonly|typeset)\s+(?:-\w+\s+)*)?([A-Za-z_]\w*)=\$\(\s*mktemp\s+([^()`;&|<>]*)\)(?=$|[\s;&|)])", bare):
        # (the lookahead: $(mktemp ...) must be the WHOLE value; H=$(mktemp -d /x/y-XXXXXX)/../../.config/afa/gmail is a different folder)
        name = m.group(1)
        if counts.get(name) != 1 or name == "HOME" or name in _SPECIAL_VARS:
            continue
        args = m.group(2).split()
        if args.count("-d") != 1:
            continue
        rest = [a for a in args if a != "-d"]
        folder, template = None, None
        if len(rest) >= 2 and rest[0] == "-p":
            folder, template = rest[1], (rest[2] if len(rest) == 3 else "tmp.XXXXXXXXXX")
            if len(rest) > 3 or "/" in template:
                continue
        elif len(rest) == 1 and not rest[0].startswith("-"):
            folder, _, template = rest[0].rpartition("/")
            if not folder.startswith(("/", "$")):
                continue
        else:
            continue
        folder = _LITERAL_VAR.sub(lambda mm: result.get(mm.group(1) or mm.group(2), mm.group(0)), folder)
        if not folder.startswith("/") or re.search(r"[*?\[\]{}$`~\\!]", folder) or any(part in (".", "..") for part in folder.split("/")):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]*X{3,}", template) or template in (".", ".."):
            continue
        n = re.escape(name)
        if re.search(rf"(?<!\w){n}(?:\+=|\[)|\b(?:read|mapfile|readarray|getopts|unset)\b[^;&|\n]*(?<!\w){n}(?!\w)|\b(?:for|select)\s+(?:{n}(?!\w)|\(\([^;&|\n]*(?<!\w){n}(?!\w))|-v\s*{n}(?!\w)|\b(?:declare|typeset|local|export)\b[^;&|\n]*\s-\w*n", bare):
            continue
        # (review of the mktemp row: ${H:=cd /x} and ${H=...} assign H unseen, ${H:?..} and eval can too: a variable named in any of them is left unread)
        if re.search(rf"\$\{{{n}:?[=?]|\{{{n}\}}>|\beval\b", bare):
            continue
        result[name] = folder.rstrip("/") + "/" + template
        if mktemp_names is not None:
            mktemp_names.add(name)
    return result


def _inert_value_vars(bare):
    """Variables the text assigns once, to a plain value that holds a character other than a letter (origin/main, global/.claude/scripts, 7.9, a-b): such a variable
    can never be the word cd, pushd or popd, nor a part of one (the word is letters only), unless the shell splits it (IFS, or a blank in the value) or the text changes
    it another way. Used only to read a command word that starts with one (time $M, with M=origin/main). Returns {name: value}."""
    if re.search(r"(?<![\w$])IFS(?!\w)", bare):
        return {}
    values, counts = {}, {}
    for m in re.finditer(r"(?:^|[\s;&|(])(?:(?:export|declare|local|readonly|typeset)\s+(?:-\w+\s+)*)?([A-Za-z_]\w*)=([^\s;&|<>()]*)", bare):
        counts[m.group(1)] = counts.get(m.group(1), 0) + 1
        values[m.group(1)] = m.group(2)
    result = {}
    for name, value in values.items():
        # (review 4: the non-letter is one of these plain characters, never a glob character: A=c? then $A is a glob that can match a file named cd)
        if counts[name] != 1 or not re.fullmatch(r"[A-Za-z0-9_./:@%+=,-]*[0-9_./:@%+=,-][A-Za-z0-9_./:@%+=,-]*", value):
            continue
        n = re.escape(name)
        if re.search(rf"(?<!\w){n}(?:\+=|\[)|\b(?:read|mapfile|readarray|getopts|for|select|unset|eval)\b[^;&|\n]*(?<!\w){n}(?!\w)|-v\s*{n}(?!\w)|\b(?:declare|typeset|local|export)\b[^;&|\n]*\s-\w*n", bare):
            continue
        result[name] = value
    return result


# Review 4 (1 Dec 2026) and the hub's decision on it: three review rounds in a row each found one more way to write a command word that is built at run time (after
# !, then, a redirect, a prefix assignment with a quoted blank, a trap, a glob such as c[d]), because a list of those ways is never complete. The structure is now: read the
# text the way the shell does (quotes, $( ), backticks, ( ), redirects, heredocs), find EVERY command word, and call a text plain only when no command word is anything but a
# fixed name. A command word that holds a $ (one that is not a literal folder the text assigns once), a backtick, a brace list, an unquoted glob pattern that could match cd,
# pushd or popd (a python program's prev[-1] cannot) or an extglob group, or
# that is eval, source, ., builtin, command, trap, mapfile, readarray, alias, enable or coproc (which run text this guard cannot read), may be the word cd: the cd is then unplaced.
# A text this reader cannot follow to its end (an unclosed quote, a heredoc inside a $( ), a ${..} with a quote in it) is not plain either.
_RUNTIME_WORD_NAMES = frozenset({"eval", "source", ".", "builtin", "command", "trap", "mapfile", "readarray", "alias", "enable", "coproc"})
_COMMAND_KEYWORDS = frozenset({"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time"})  # a command word follows each of these
_ASSIGNMENT_WORD = re.compile(r"[A-Za-z_]\w*(?:\[[^\]\0]*\])?\+?=")
_REDIRECT_OP = re.compile(r"<<<|<>|<&-?|<|>>|>&-?|>\||>")
_SHELL_NAMES = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh", "rbash", "csh", "tcsh", "fish", "busybox"})  # a quoted program given to one with -c is shell code


def _brace_list_word(m):
    """True when the word (m: its text with every quoted character as \\0) holds an unquoted brace list that bash expands (a comma or .. between the braces: {cd,x},
    c{a..d}). A lone { or } (a python dict, a function body) expands to nothing."""
    return bool(re.search(r"\{[^{}]*(?:,|\.\.)", m))


def _glob_word_may_be_cd(m, v):
    """True when the word holds an unquoted glob character and its pattern could match the name cd, pushd or popd, so that it may run as the shell's own cd. A pattern
    that cannot (prev[-1] in a python program, *.md) is no command word cd. A character class this cannot read (the POSIX [[:alpha:]] forms) counts as a match, and
    the match is not case-sensitive (shopt -s nocaseglob)."""
    if not re.search(r"[*?]|\[[^\]]*\]", m):
        return False
    pat = "".join(c if c != "\0" else (q if q.isalnum() else "\x01") for c, q in zip(m, v)).lower()
    if "[:" in pat or "[=" in pat or "[." in pat:
        return True
    pat = pat.replace("[^", "[!")
    return any(fnmatch.fnmatchcase(name, pat) for name in ("cd", "pushd", "popd"))


_HEAD_VAR_STATEMENT = re.compile(r"""[ \t]*([A-Za-z_]\w*)=(?:"((?:[^"`\\$!]|\$PWD/)*)"|'([^'$]*)'|([^\s;&|<>()`\\$"']*))[ \t]*(?:;|&&|\n)""")
_HEAD_PLAIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
_HEAD_ARG_WORD = re.compile(r"[A-Za-z0-9_./=:@%+,-]+")
_HEAD_INTERPRETERS = frozenset({"python", "python3", "node", "ruby", "php"})
_HEAD_WRAPPER_NAMES = frozenset({"busybox", "env", "xargs", "sudo", "doas", "setsid", "chroot", "stdbuf", "timeout", "nohup", "nice", "ionice", "flock", "script", "su", "runuser", "watch", "unshare", "nsenter", "taskset", "command", "builtin", "strace", "ltrace", "parallel", "find", "ssh", "docker", "podman", "nerdctl"})


def _command_head_vars(cmd):
    """4 Dec 2026, the coop-mine lane's deck_write.sh call: D="bash $PWD/deck_write.sh"; $D queue 2 due ..; $D queue-status. The command word $D was read as a word that
    may be cd, so the text counted as one that moves the shell and rule G refused a call that reads no token folder. A variable that the leading block of the text assigns
    ONCE to a quoted list of plain words is read as its first word when it stands as a command word: that first word is a fixed program name, never cd, pushd, popd, a
    keyword, a word that runs text (_RUNTIME_WORD_NAMES, watch, a -c program runner) or exec. When it is a shell (bash), the next word must be a plain script file (no
    leading - or +, no .. part, no /dev or /proc, $PWD/ only at its front and only when the text never assigns PWD): bash -c, bash -x and bash $PWD/../x stay unread, as
    before. Returns {name: (head, script)}, script None for a program that is no shell. Nothing in the text may split words another way (IFS) or change the variable."""
    if re.search(r"(?<![\w$])IFS(?!\w)|(?<![\w$])PWD\s*\+?=", cmd):
        return {}
    found, pos = {}, 0
    while True:
        m = _HEAD_VAR_STATEMENT.match(cmd, pos)
        if not m:
            break
        pos = m.end()
        found.setdefault(m.group(1), []).append(next((g for g in m.groups()[1:] if g is not None), ""))
    result = {}
    for name, values in found.items():
        if len(values) != 1:
            continue
        n = re.escape(name)
        if len(re.findall(rf"(?<![\w$]){n}(?:\+?=|\[)", cmd)) != 1:
            continue
        if re.search(rf"\b(?:read|mapfile|readarray|getopts|for|select|unset|eval|local|declare|typeset|readonly|export)\b[^;&|\n]*(?<![\w$]){n}(?!\w)|\$\{{{n}(?::?=|[^}}]*[#%/^,@~!:])|-v\s*{n}(?!\w)", cmd):
            continue
        words = values[0].split()
        if not words or not _HEAD_PLAIN_WORD.fullmatch(words[0]):
            continue
        head = words[0]
        if head in ("cd", "pushd", "popd", "exec", "watch", "time", "alias", "unalias", "set", "shopt") or head in _RUNTIME_WORD_NAMES or head in _COMMAND_KEYWORDS or head in _C_PROGRAM_RUNNERS:
            continue
        # security review of 3d9d5f4: a wrapper or multiplexer in the value (timeout 5 bash -c, nohup bash -c, busybox sh -c) hands the program to a shell the head word hides
        # second review: a denylist of wrappers is never complete and /bin/bash is no exact name, so it fails closed: every word is read by its last path part, and a head that
        # is no shell stands alone or is one of a few interpreters given a plain script file first (D="python3 tools/deck.py --dry"), never any other program with words after it
        base = [w.rsplit("/", 1)[-1] for w in words]
        if any(b in _SHELL_NAMES or b in _HEAD_WRAPPER_NAMES for b in base[1:]) or head in _HEAD_WRAPPER_NAMES:
            continue
        if head not in _SHELL_NAMES and len(words) > 1 and not (head in _HEAD_INTERPRETERS and re.search(r"[./]", words[1]) and words[1][0] not in "-+/" and ".." not in words[1].split("/")):
            continue
        script, ok = None, True
        for i, word in enumerate(words[1:]):
            plain = word[len("$PWD/"):] if (i == 0 and word.startswith("$PWD/")) else word
            if not _HEAD_ARG_WORD.fullmatch(plain):
                ok = False
                break
            if head in _SHELL_NAMES and (i == 0 and (plain[0] in "-+/" or ".." in plain.split("/") or not re.search(r"[./]", plain)) or plain[0] == "-"):
                ok = False
                break
            if i == 0 and head in _SHELL_NAMES:
                script = plain
        if not ok or (head in _SHELL_NAMES and script is None):
            continue
        result[name] = (head, script)
    return result


def _command_words_plain(raw, subst, head_vars=None):
    """True when every command word of raw is a fixed name (see above). raw is the text as typed; subst(text) reads $NAME / ${NAME} of the variables the text assigns
    once to a literal folder (or to a plain value that holds a non-letter) as their values. A reading that cannot follow the text returns False."""
    n = len(raw)
    # security review of dde79a8: the container reading below trusts the NAME docker. A text that defines a function, an alias or a variable with that name (docker() {..},
    # function docker, alias docker=.., docker=bash) may make it any program, so such a text gets the old reading, where the words after it are read as before.
    # (Second review: a docker found through PATH or hash is another program and cannot change this shell's folder, which is all this reading decides. What can is code run
    # in this shell: a function, alias or eval above, a sourced file, or the not-found handler, so the text with any of those gets the old reading too.)
    ctr_ok = not re.search(r"\b(?:docker|podman|nerdctl)\s*(?:\(|=)|\b(?:function|alias|eval|declare|typeset)\b[^\n]*\b(?:docker|podman|nerdctl)\b"
                           r"|\b(?:source|command_not_found_handle|enable)\b|(?:^|[;&|\n(]\s*)\.\s", raw)
    frames = [{"k": "code", "closer": None, "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False}]
    heredocs = []  # (delimiter, quoted, strip tabs): their bodies start after the next newline of the top level

    def code_frame():
        return frames[-2] if frames[-1]["k"] == "dq" else frames[-1]

    def add(cf, c, quoted):
        w = cf["cur"]
        if w is None:
            w = cf["cur"] = {"v": [], "m": [], "dollar": False, "tick": False, "brace": False, "ext": False}
        w["v"].append(c)
        w["m"].append("\0" if quoted else c)
        if not quoted and c in "{}":
            w["brace"] = True

    def seg_end(fr):
        """A command ends: False when a shell in it got no script file (its program is on stdin, in a here-document or a here-string); then a new command starts."""
        ok = not (fr.get("shell") and not fr.get("shell_script"))
        fr["cmdpos"], fr["redir"], fr["shell"], fr["runner"], fr["shell_script"], fr["shell_skip"] = True, False, False, None, False, False
        fr["ctr"] = None
        return ok

    def touch(cf):
        if cf["cur"] is None:
            cf["cur"] = {"v": [], "m": [], "dollar": False, "tick": False, "brace": False, "ext": False}
        return cf["cur"]

    def finish(cf):
        """End the word being built; False when it is a command word that may be the word cd."""
        w, cf["cur"] = cf["cur"], None
        if w is None:
            return True
        v, m = "".join(w["v"]), "".join(w["m"])
        if cf["redir"]:
            cf["redir"] = False
            return True
        if "\0" not in m and v == "{":
            cf["cmdpos"] = True  # a command follows a { wherever it stands: function f { $A$B; } has no ( ) in front of it
            cf["time"] = False
            return True
        sv = subst(v) if w["dollar"] else v  # S=/bin/bash; $S -c 'prog': the word is read as its value, so the name and the flags below are the real ones
        head_script = None
        if head_vars and cf["cmdpos"] and w["dollar"] and "\0" not in m and not w["tick"]:
            hm = re.fullmatch(r"\$(?:\{(\w+)\}|(\w+))", v)
            if hm and (hm.group(1) or hm.group(2)) in head_vars:
                sv, head_script = head_vars[hm.group(1) or hm.group(2)]  # D="bash $PWD/x.sh"; $D args: the word is read as bash, a program, never cd
                v, w = sv, dict(w, dollar=False)
        name = sv.rsplit("/", 1)[-1]
        # 1 Dec 2026, notes-switch (hub case after n6): docker run IMG sh -c '..' hands the program to a shell INSIDE the container. It cannot change the working folder of this
        # shell, so it is no cd-built word of ours. Only the exact shapes `docker|podman|nerdctl [container|compose] run|exec` are read this way (plain words, nothing built at run
        # time); the state ends with the command. Any other word after docker (docker --context x run, sudo -u docker bash -c ..) is read exactly as before.
        if cf.get("ctr") == "sub":
            cf["ctr"] = "in" if (name in ("run", "exec") and "\0" not in m) else ("sub" if (name in ("compose", "container") and "\0" not in m) else None)
        elif cf.get("ctr") is None and ctr_ok and name in ("docker", "podman", "nerdctl") and "\0" not in m and not w["dollar"] and not w["tick"]:
            cf["ctr"] = "sub"
        if cf.get("ctr") == "in":
            pass  # the words after run or exec are the container's own command
        elif name in _SHELL_NAMES:
            # wherever it stands in the command (timeout 5 bash -c ..): the text it is given to run is not read here. A shell runs a program when it gets -c or -s
            # text, or no script file at all (stdin, a here-document or a here-string): all three leave the text unplain, see the lines below and seg_end
            cf["shell"], cf["shell_script"], cf["shell_skip"] = True, False, False
            if head_script:
                cf["shell_script"] = True  # the variable's own script file, checked in _command_head_vars
        elif name == "watch":
            return False  # watch 'A=c;B=d;$A$B; ..' runs its argument with sh -c
        elif name in _C_PROGRAM_RUNNERS:
            cf["runner"] = _C_PROGRAM_RUNNERS[name]  # flock f -c 'prog', script -qc 'prog', su -c 'prog', env -S 'prog': a quoted program of a shell
        elif (cf.get("shell") and not cf.get("shell_script")) or cf.get("runner"):  # (once a shell has its script file, the words after it are that script's own arguments)
            if "$" in sv or w["tick"]:
                return False  # a word that may be a flag, or the script, is built at run time
            v = sv
            if cf.get("runner") and re.fullmatch(cf["runner"], v):
                return False
            if cf.get("shell"):
                if cf.get("shell_skip"):
                    cf["shell_skip"] = False  # the word after -o, +o, -O, +O, --rcfile is that flag's value, no script
                elif v.startswith("-") or v.startswith("+"):
                    if re.fullmatch(r"-[A-Za-z]*[csC][A-Za-z]*|--command.*|--init-command.*", v):
                        return False  # bash -c 'A=c;B=d;$A$B': a quoted program of a shell, run as code by a shell this reader does not follow (-s: the program comes on stdin)
                    cf["shell_skip"] = v in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file")
                elif ".." in v.split("/") or os.path.normpath(re.sub(r"/+", "/", v)).startswith(("/dev/", "/proc/")):
                    return False  # sh /dev/stdin, bash //dev/./stdin, bash /proc/self/fd/0, bash ../../dev/stdin: the program is read from the input, not from a file
                else:
                    cf["shell_script"] = True  # bash tests/run.sh: a script file, whose lines are not this text
        if not cf["cmdpos"]:
            return True
        if _ASSIGNMENT_WORD.match(m):
            return True  # NAME=value in front of a command: the command word is still to come
        if "\0" not in m and v in _COMMAND_KEYWORDS:
            cf["time"] = v == "time"
            return True
        if "\0" not in m and v == "}":
            cf["cmdpos"] = False  # the closing brace of a function body or a { } group: it is no command, and nothing after it but ; & | or a newline starts one
            return True
        if cf["time"] and v in ("-p", "--"):
            return True
        cf["time"] = False
        cf["cmdpos"] = False
        if w["tick"] or w["ext"] or v in _RUNTIME_WORD_NAMES or _brace_list_word(m) or _glob_word_may_be_cd(m, v):
            return False
        if w["dollar"] and "$" in subst(v):
            return False
        return True

    i = 0
    while i < n:
        top = frames[-1]
        cf = code_frame()
        ch = raw[i]
        if top["k"] == "dq":
            if ch == "\\" and i + 1 < n:
                if raw[i + 1] != "\n":
                    add(cf, raw[i + 1], True)
                i += 2
            elif ch == '"':
                frames.pop()
                i += 1
            elif ch == "$" and raw.startswith("$(", i):
                touch(cf)["dollar"] = True
                add(cf, "$", True)  # the text a $( ) prints may be the command word itself
                frames.append({"k": "code", "closer": ")", "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False})
                i += 2
            elif ch == "`":
                touch(cf)["tick"] = True
                frames.append({"k": "code", "closer": "`", "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False})
                i += 1
            elif ch == "$" and raw.startswith("${", i):
                end = raw.find("}", i)
                body = raw[i:end + 1] if end > 0 else ""
                if not body or re.search(r"[\"'\\`]|\$\(", body[2:]):
                    return False
                touch(cf)["dollar"] = True
                for c in body:
                    add(cf, c, True)
                i = end + 1
            else:
                if ch == "$":
                    touch(cf)["dollar"] = True
                add(cf, ch, True)
                i += 1
            continue
        # code
        if ch == "\\":
            if i + 1 >= n:
                i += 1
            elif raw[i + 1] == "\n":
                i += 2
            elif raw[i + 1] == "`" and top["closer"] == "`":
                return False
            else:
                add(top, raw[i + 1], True)
                i += 2
        elif ch == "'":
            end = raw.find("'", i + 1)
            if end < 0:
                return False
            touch(top)
            for c in raw[i + 1:end]:
                add(top, c, True)
            i = end + 1
        elif ch == '"':
            touch(top)
            frames.append({"k": "dq"})
            i += 1
        elif ch == "$":
            w = touch(top)
            w["dollar"] = True
            if raw.startswith("$'", i):
                j = i + 2
                while j < n and raw[j] != "'":
                    j += 2 if raw[j] == "\\" else 1
                if j >= n:
                    return False
                for c in raw[i:j + 1]:
                    add(top, c, True)
                i = j + 1
            elif raw.startswith("$(", i):
                add(top, "$", True)  # the text a $( ) prints may be the command word itself
                frames.append({"k": "code", "closer": ")", "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False})
                i += 2
            elif raw.startswith("${", i):
                end = raw.find("}", i)
                body = raw[i:end + 1] if end > 0 else ""
                if not body or re.search(r"[\"'\\`]|\$\(", body[2:]):
                    return False
                for c in body:
                    add(top, c, True)
                i = end + 1
            else:
                add(top, "$", False)
                i += 1
        elif ch == "`":
            if top["closer"] == "`":
                if not finish(top) or not seg_end(top):
                    return False
                frames.pop()
            else:
                touch(top)["tick"] = True
                frames.append({"k": "code", "closer": "`", "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False})
            i += 1
        elif ch in " \t":
            if not finish(top):
                return False
            i += 1
        elif ch == "\n":
            if not finish(top):
                return False
            if not seg_end(top):
                return False
            i += 1
            if heredocs and len(frames) == 1:
                for delim, quoted, strip in heredocs:
                    body_start, found = i, False
                    while i < n:
                        eol = raw.find("\n", i)
                        line = raw[i:] if eol < 0 else raw[i:eol]
                        i = n if eol < 0 else eol + 1
                        if (line.lstrip("\t") if strip else line) == delim:
                            found = True
                            break
                    if not quoted and re.search(r"\$\(|`|\$\{", raw[body_start:i]):
                        return False  # an unquoted heredoc body runs its $( ) and backticks: not read here
                    if not found:
                        break
                heredocs = []
        elif ch == "#" and top["cur"] is None:
            end = raw.find("\n", i)
            i = n if end < 0 else end
        elif ch == ";" or ch == "|":
            if not finish(top):
                return False
            if not seg_end(top):
                return False
            i += 1
        elif ch == "&":
            if not finish(top):
                return False
            if raw.startswith("&>", i):
                top["redir"] = True
                i += 3 if raw.startswith("&>>", i) else 2
            else:
                if not seg_end(top):
                    return False
                i += 1
        elif ch in "<>":
            w = top["cur"]
            if w is not None and (re.fullmatch(r"\d+|\{\w+\}", "".join(w["v"])) and "\0" not in "".join(w["m"])):
                top["cur"] = None  # a file descriptor number in front of the redirect (2>, {fd}>)
            elif not finish(top):
                return False
            if raw.startswith("(", i + 1) and raw[i + 1] == "(":
                frames.append({"k": "code", "closer": ")", "depth": 0, "cur": None, "cmdpos": True, "redir": False, "time": False})
                i += 2
            elif raw.startswith("<<", i) and not raw.startswith("<<<", i):
                if len(frames) != 1:
                    return False
                j = i + 2
                strip = raw.startswith("-", j)
                j += 1 if strip else 0
                while j < n and raw[j] in " \t":
                    j += 1
                k = j
                while k < n and raw[k] not in " \t\n;&|<>()":
                    k += 1
                token = raw[j:k]
                if not token:
                    return False
                heredocs.append((re.sub(r"[\"'\\]", "", token), bool(re.search(r"[\"'\\]", token)), strip))
                i = k
            else:
                top["redir"] = True
                i += len(_REDIRECT_OP.match(raw, i).group(0))
        elif ch == "(":
            if top["cur"] is not None and top["cur"]["m"] and top["cur"]["m"][-1] in "?*+@!":
                top["cur"]["ext"] = True  # an extglob group, c@(d)
            if not finish(top):
                return False
            top["depth"] += 1
            if not seg_end(top):
                return False
            i += 1
        elif ch == ")":
            if not finish(top) or not seg_end(top):
                return False
            if top["depth"] > 0:
                top["depth"] -= 1
                top["cmdpos"] = True
            elif top["closer"] == ")":
                frames.pop()
            else:
                top["cmdpos"] = True
            i += 1
        else:
            add(top, ch, False)
            i += 1
    if len(frames) != 1:
        return False
    return finish(frames[0]) and seg_end(frames[0])
_LEADING_ASSIGNMENTS = re.compile(r"\A(?:[ \t]*[A-Za-z_]\w*=[^\s;&|<>()`\\]*[ \t]*(?:;|&&|\n))*")  # NAME=value statements at the very start of the text, each ended by ; && or a newline
_CD_WORD = re.compile(r"(?<![\w.$-])(?:cd|pushd|popd)(?![\w-])")
_CD_VAR_SUBPATH = r"(?:/[\w@%+=,.-]+)*"  # notes-brass, 2 Dec 2026: cd $L/work. Plain parts only (letters, digits, _ @ % + = , . -); a part of . or .. is turned away in _cd_folders
_CD_TARGET = re.compile(r"(?<![\w.$-])cd[ \t]+((?:/|~/)[^\s;&|<>()$`*?\[\]{}~\\!\"']*|\$\w+" + _CD_VAR_SUBPATH + r"|\$\{\w+\}" + _CD_VAR_SUBPATH + r")(?=\s*(?:;|&&|\|\||\n|\)|$))")


def _cd_target_var_under_config(target):
    """Issue 48: True when the cd target word has a $ after a literal start of ~/.config/, $HOME/.config/ or ${HOME}/.config/ whose text before the first $ is nothing,
    a start of afa/, or afa/ and more (~/.config/$a/gmail, ~/.config/a$b, ~/.config/afa/$g). The variable can name afa or the mail folder, so the cd may end in the
    token folder or in a folder above it: it is refused like a cd written out into ~/.config or ~/.config/afa (GMAIL_CD_CONFIG). _CD_TARGET takes no $ in the middle
    of a path, so such a cd was never placed, and a bare word after it was judged only from the payload's own folder. A $ that starts the target (cd $d), or follows
    another literal start (cd ~/repos/$p), is not read this way."""
    if "$" not in target:
        return False
    home = os.path.expanduser("~").rstrip("/")
    # the literal part up to the first $, with the home spellings written out (a security review of this change: a doubled slash, a . part or a .. part in front of the
    # config folder must not hide it, so the part is normalized first and a .. part under home is read as possibly naming it)
    literal = target.split("$")[0] if not target.startswith(("$HOME", "${HOME}")) else re.sub(r"^\$(?:HOME|\{HOME\})", home, target).split("$")[0]
    if literal == "~" or literal.startswith("~/"):
        literal = home + literal[1:]
    if not literal.startswith(home + "/") and literal != home:
        return False
    if ".." in literal.split("/"):
        return True
    config = os.path.realpath(home + "/.config")
    directory, partial = (literal, "") if literal.endswith("/") else os.path.split(literal)
    directory = os.path.realpath(directory)
    if directory == config:
        return "afa".startswith(partial)  # ~/.config/$a, ~/.config/a$b: the variable can complete afa
    if directory == os.path.join(config, "afa"):
        return "gmail".startswith(partial)  # ~/.config/afa/$g, ~/.config/afa/g$x
    return False


def _in_quotes(text, pos):
    """True when position pos of text stands inside a single- or double-quoted string, or inside a heredoc text (any << makes it True: not read), or the quotes
    do not balance up to it. A backslash outside single quotes escapes the next character."""
    if "<<" in text:
        return True
    q = None
    i = 0
    while i < pos:
        c = text[i]
        if q == "'":
            if c == "'":
                q = None
        elif c == "\\":
            i += 1
        elif q == '"':
            if c == '"':
                q = None
        elif c in "'\"":
            q = c
        i += 1
    return q is not None


def _cd_folders(bare, raw, literal_vars, home=None):
    """n5, n6 (1 Dec 2026, band-tracks) and the last refused rows (1 Dec, notes-switch and sing-engine): the working folders a command's cd words can leave the shell in
    when EVERY cd, pushd or popd word of the text is `cd TARGET` followed by ; && || a newline or ), and TARGET is a literal absolute folder that exists (no glob
    character, no expansion, no ~, no . or .. part, not the root) or $NAME / ${NAME} for a name the text assigns once to such a folder (_literal_path_vars) in a plain
    statement at the very start of the text (W=/abs; L=/abs; cd $W: an assignment inside a ( ), after && or || or in front of a command might not have run, and an unset
    variable makes cd go to the home folder, a parent of the token's). Returns (folders, spans): the folders (each a place a relative word can start, together with the
    payload's own folder, because a cd can fail), and the cd spans to take out before the text
    is asked whether anything else moves the shell. A cd, pushd or popd word anywhere else (a function body, a quoted program, cd - or cd .. or cd alone, a pushd)
    means every one of them counts, so the reading only ever errs towards refusing: None then. The text as typed must read the same as the stripped copy (no quote
    or backslash in or after a target, that the stripped copy would hide), and PWD is never named except as a read ($PWD, ${PWD}).
    A target is a folder only when it starts with / (a web address, a relative word and cd - are not), and a cd is placed only when everything in front of it is a leading
    assignment or another cd (fix C below). Whether the REST of the text can still move the shell (a cd word built at run time, eval, a trap, an alias, a glob that may
    match cd) is not decided here: the caller asks _command_words_plain, and a cd that reader cannot vouch for is unplaced again.
    This was one leading cd; a second cd, one in a subshell and one to $W after W=/abs were each an unplaced move, and five lanes waited on that."""
    spans = list(_CD_TARGET.finditer(bare))
    if not spans or len(_CD_WORD.findall(bare)) != len(spans):
        return None
    raw_spans = list(_CD_TARGET.finditer(raw))
    if len(_CD_WORD.findall(raw)) != len(raw_spans) or [m.group(1) for m in raw_spans] != [m.group(1) for m in spans]:
        return None
    if re.search(r"(?<![$\w])(?<!\$\{)PWD", bare):
        return None  # (OLDPWD and names that only end in PWD are other names: the \w look-behind keeps them out of this)
    lead = _LEADING_ASSIGNMENTS.match(bare)
    prefix = lead.end()
    # Second blind and security review (1 Dec 2026), fix A: a leading NAME=value counts only when the text as typed holds the same ones. 'W'=/x, W\=/x and W''=/x look
    # like an assignment once the quotes and backslashes are stripped, and bash runs them as a command named W=/x, so W stays unset and cd $W goes to the home folder.
    names = re.findall(r"(?:^|[;&\n])[ \t]*([A-Za-z_]\w*)=", lead.group(0))
    if names != re.findall(r"(?:^|[;&\n])[ \t]*([A-Za-z_]\w*)=", _LEADING_ASSIGNMENTS.match(raw).group(0)):
        return None
    # Fix C: a cd is placed only when everything in front of it is a leading assignment or another cd (a subshell's ( and the separators ; && || and a newline
    # count as nothing). The first review blocked a denylist of command names (ln, mv ...); cp -s, a python os.symlink, git checkout and the like can also
    # make a folder a link to a parent of the token's after this check saw a real one, so any other statement in front of a cd leaves it unplaced, as before
    # literal cds were placed. (The sing-engine row has a cp and a sed -i in front of its subshell cd; it is reported to the hub, not loosened.)
    pos = prefix
    for m in spans:
        if not re.fullmatch(r"(?:\s|;|&&|\|\||\()*", bare[pos:m.start()]):
            return None
        pos = m.end()
    folders = []
    for m, raw_m in zip(spans, raw_spans):
        target = m.group(1)
        if target.startswith("$"):
            var_part = re.match(r"\$(?:\{(\w+)\}|(\w+))", target)
            name = var_part.group(1) or var_part.group(2)
            subpath = target[var_part.end():]  # "/work" in cd $L/work: plain parts only (the pattern), and the folder VALUE + subpath must exist as spelled
            value = literal_vars.get(name)
            first = re.search(rf"(?<![\w$]){re.escape(name)}=", bare)
            if value is None or first is None or first.end() > prefix or first.start() > m.start() or name not in names:
                return None
            # Fix B: after its assignment the name may be read ($NAME, ${NAME}) and nothing else: NAME[0]=, (( NAME = 1 )), eval "$N=..", ${NAME:=..}, export, read
            # and the like can each change what cd $NAME goes to, in forms the single-assignment count does not see.
            # (review 4: the whole text is read, the leading assignments too: A=$[W=0]; cd $W changes W in a statement in front of the cd. Only the name's own
            # assignment, the one this target was read from, is left out.)
            rest = re.sub(rf"(?<![\w$]){re.escape(name)}=[^\s;&|<>()`\\]*", "", bare, count=1)
            rest = re.sub(rf"\$\{{{re.escape(name)}\}}|\${re.escape(name)}(?!\w)", "", rest)
            if re.search(rf"(?<![\w$]){re.escape(name)}(?!\w)", rest):
                return None
            # Blind review, fix 1: the variable holds its folder only for a cd the shell that read the assignment runs. A cd inside quotes (bash -c '..', sh -c "..", eval)
            # runs in a child that has no unexported W (so cd goes home, a parent of the token's folder), and a local, declare, typeset or readonly of the name hides it.
            if _in_quotes(raw, raw_m.start()) or re.search(rf"\b(?:local|declare|typeset|readonly|unset)\b[^\n;&|]*(?<![\w$]){re.escape(name)}(?!\w)", bare):
                return None
            target = value
            if not target.startswith("/"):
                return None  # (review 4: a web address that _literal_path_vars reads as plain text is no folder; a relative cd also goes through CDPATH)
            target = target.rstrip("/") + subpath
        elif target.startswith("~/"):
            # cd ~/.claude/scripts (hub-jobs, 1 Dec 2026): a literal folder under the home folder, read the way bash expands the ~ (only while the command does not change HOME)
            if not home:
                return None
            target = home.rstrip("/") + target[1:]
        target = target.rstrip("/")
        if not target or any(part in (".", "..") for part in target.split("/")) or not os.path.isdir(target) or not os.access(target, os.X_OK):
            return None
        folders.append(target)
    return folders, [m.span() for m in spans]


DATA_ARG_COMMANDS = {"echo", "printf", "grep", "egrep", "fgrep"}  # commands whose quoted arguments are text and never run (not rg --pre, sed or awk: those can run what they are given; printf only prints its format and words, hub case E60, 29 Nov 2026: "No source edited" in a printf text was read as the source builtin)
# Issue 307 (Sun 29 Nov 2026): the single-quoted program of sed, awk or jq is blanked too, for this one reading only (the words that could switch a glob option on). A
# single-quoted word is never read by the shell, and whatever the program runs (awk system(), sed's e) runs in a child that cannot change this shell's options; the
# program's own END{ or if($i.. looked like a function definition or a variable command word and armed the wide check (the music-review awk table). An option
# that the text NAMES still arms it, from the whole text, as before; the words of the program are still read once it is armed.
PROGRAM_ARG_COMMANDS = {"sed", "awk", "gawk", "mawk", "nawk", "jq"}
AWK_COMMANDS = {"awk", "gawk", "mawk", "nawk"}


_AWK_REGEX_MAY_START = set("~(,;{}\n!&|")


def _awk_without_literals(prog):
    """The awk program with every double-quoted string and every regex literal replaced by a blank word, cut in one pass from the left, or None when that cannot be done with
    certainty (the caller then reads every | as a pipe). A / starts a regex literal only at the program's start or right after one of ~ ( , ; { } ! & | or a newline; any other
    / is a division and gives None. None also for a string with no closing quote on its line, a backslash-newline (awk reads it as a continuation, so a string may run on), and a
    / inside a bracket class (awk implementations disagree on where such a literal ends)."""
    out, i, n, prev = [], 0, len(prog), ""
    while i < n:
        c = prog[i]
        if c == '"':
            j = i + 1
            while j < n and prog[j] != '"':
                if prog[j] == "\n" or (prog[j] == "\\" and prog[j + 1:j + 2] == "\n"):
                    return None
                j += 2 if prog[j] == "\\" else 1
            if j >= n:
                return None
            out.append(" S ")
            i, prev = j + 1, "S"
        elif c == "/" and (prev == "" or prev in _AWK_REGEX_MAY_START):
            j, in_class = i + 1, False
            while j < n and (in_class or prog[j] != "/"):
                d = prog[j]
                if d == "\n":
                    return None
                if d == "\\":
                    if prog[j + 1:j + 2] == "\n":
                        return None
                    j += 2
                    continue
                if d == "[" and not in_class:
                    in_class = True
                    j += 1
                    if prog[j:j + 1] == "^":
                        j += 1
                    if prog[j:j + 1] == "]":
                        j += 1
                    continue
                if d == "[" and in_class:  # [[:alpha:]/]: gawk nests these, the others do not; they disagree where the literal ends
                    return None
                if d == "]" and in_class:
                    in_class = False
                elif d == "/" and in_class:
                    return None
                j += 1
            if j >= n:
                return None
            out.append(" R ")
            i, prev = j + 1, "R"
        elif c == "/":
            return None
        else:
            out.append(c)
            if c == "\n" or not c.isspace():
                prev = c
            i += 1
    return "".join(out)


def _program_runs_commands(cmd_word, prog):
    """True when a single-quoted awk or sed program may run a command (awk system(, getline, popen, a single | or |& to a command; sed's e command or the e flag
    of s///). Such a program is not blanked: a security review of PR 309 asked that what can start a child stays in the trigger reading. jq cannot run one."""
    if cmd_word in AWK_COMMANDS:
        # a regex literal is data: awk reads a / as the start of one right after ~ (!~), ( , ; { } && || a newline or the program's start, where a division has no left side.
        # Its | is an alternation (/Lanes|Open/, hub case 4, 29 Nov 2026), not a pipe to a command. The literal is cut at the first unescaped /, which is never later than
        # where awk ends it, so any text this cut leaves behind is still read (a / inside a bracket class only leaves more to read).
        prog0 = prog
        prog = re.sub(r"(^|[~(,;{}\n]|&&|\|\|)(\s*)/(?:\\.|[^/\\\n])+/", r"\1\2 R ", prog)
        if re.search(r"system|getline|popen|@|\|&", prog):  # @ is gawk's indirect call (@name(), @load, @include); read with the strings in, so a word of one still counts
            return True
        # refusal 63 (6 Dec 2026): a | inside a double-quoted string is text awk prints (print $2"|"$3 builds a table row), not a pipe to a command. The string is cut
        # before the lone | is looked for; the | of `print x | "sort"` stands outside the strings, and a string that never closes on its line is left as it was (a | after it is still read).
        # Fail closed (blind review of this change): the strings and the regex literals are cut in ONE left-to-right pass (_awk_without_literals), so a " inside a literal and a
        # / inside a string cannot pair up with a later one and hide a real pipe. A program the pass cannot place with certainty (a division, a string that is not closed on
        # its line, a backslash-newline, a / inside a bracket class) keeps every | as a pipe, as before.
        flat = _awk_without_literals(prog0)
        return bool(re.search(r"(?<!\|)\|(?!\|)", prog if flat is None else flat))
    if cmd_word == "sed":
        return bool(re.search(r"(?:^|[\s;{}!0-9$/,])e(?![A-Za-z0-9_-])|/[0-9gpiImM]*e[0-9gpiImM]*\s*(?:[;}\n]|$)"
                              # s with any delimiter: s,x,y,e   s|x|y|ge   s#x#y#e (the first character after s is the delimiter)
                              # (any character but a newline or a backslash, a word character too: sxaxbxe; the s stands after an address or a separator, not inside a word)
                              # fail closed: whatever stands before the s (an address, I or M after it, a letter), an s command whose flag field holds e counts
                              r"|(?<!\\)s([^\n\\])(?:\\.|(?!\1).)*\1(?:\\.|(?!\1).)*\1[0-9gpiImM]*e", prog, re.S))  # re.S: a delimited part may hold a newline (a backslash-newline inside the pattern or the replacement)
    return False


# Hub case 1 of 30 Nov 2026 (sound-gate lane): the program of python -c is text for python, not for the shell, like the program of sed, awk or jq above. Left out of the
# trigger reading when nothing in it can start a child process or load code the reader cannot see: a short list of modules, no double underscore name, and none of the
# words that run or look up code. What cannot be placed with certainty stays in the reading as before (fail closed: the lists below only ever cost a false refusal).
PYTHON_PLAIN_FLAGS = {"-I", "-S", "-B", "-u", "-E", "-s", "-O", "-OO", "-q", "-b", "-bb", "-X", "-W"}
_PY_SAFE_MODULES = {"re", "json", "sys", "math", "collections", "itertools", "functools", "datetime", "string", "textwrap", "csv", "pathlib", "glob", "hashlib",
                    "base64", "time", "typing", "statistics", "operator", "fnmatch", "difflib", "html", "urllib.parse", "unicodedata", "os", "os.path"}
_PY_OS_ATTRS = r"(?:path|environ|getcwd|listdir|sep|walk|stat|getenv|linesep|scandir|fspath|name|cpu_count)"
_PY_DENIED_WORDS = re.compile(r"__|\b(?:eval|exec\w*|compile|getattr|setattr|delattr|globals|locals|vars|breakpoint|modules|system|popen|spawn\w*|fork\w*|posix_spawn\w*|startfile|kill|sys\s*\.\s*(?:path|meta_path|path_hooks|path_importer_cache)|"
                              r"load\w*|import_module|open_code|memoryview|ctypes|subprocess|pty|runpy|importlib)\b|(?<=\.)(?:os|builtins|sys|subprocess|tempfile)\b")


# 12 Dec 2026, lca-unity-pkg (refusal r37): the arithmetic read of the wide glob-option check blanks a python -c program with or without -I, and lets a program import these two
# picture and number libraries too. That read only decides whether bash could take the program's text for arithmetic (s=a/2400 then int(1780*s)); it never lets a call through
# that another check refuses, and a module that sits in the working folder runs its own code, never this call's text.
_PY_ARITH_MODULES = {"PIL.Image", "numpy"}   # (never bare PIL: after a .show() it holds PIL.ImageShow, which runs a command; "from PIL import" takes the name Image only, below)
# Blind review of 175: Pillow's ImageShow.Viewer.get_command is passed to os.system, numpy has f2py, distutils, testing and ctypeslib, so in the arithmetic read these words
# are never blanked; and without -I the working folder is on the module path, so a program that can write a file (open, pathlib, a .py name) could plant the module it imports next.
_PY_ARITH_DENIED = re.compile(r"\w*show\w*|\b(?:ImageShow|Viewer|register\w*|class|def|lambda|f2py|distutils|testing|ctypeslib|lib)\b")
_PY_UNISOLATED_DENIED = re.compile(r"(?<![\w.])open\b|\b(?:pathlib|Path|write\w*|mkdir\w*|makedirs|touch|rename|replace|symlink|link|unlink|remove|rmtree|copy\w*|move|format|savetxt|tofile|dump\w*|memmap|fromfile)\b|\.py\b")
# (numpy's text writers savetxt, tofile, dump* and memmap can write a line of python into numpy.py; PIL's save writes picture bytes, never python, so save stays allowed.)
# Security review of 175 (second round): this list is read over the WHOLE text, not only over the program of the python that lacks -I, so another python in the text (with -I, which may
# open and write) counts too; a program that builds the name "py" from pieces needs a writer word from this list to write at all.
_OTHER_WRITERS = re.compile(r"\b(?:perl|ruby|node|nodejs|php|lua|tclsh|awk|gawk|mawk|xargs|find|eval|exec|expect|dd)\b|\bsed\b[^\n]*\bw[ \t]*[\w./~]")  # other programs that can write a file
# A shell text that writes a file (a redirect to anything but /dev/null, tee, cp, mv ...) can plant numpy.py or PIL.py beside a python that has no -I: that python is not blanked.
_SHELL_WRITES_FILE = re.compile(r"(?<![<>])>(?!&\s*(?:\d+|-)(?=[\s;&|)]|$)|\s*/dev/null(?=[\s;&|)]|$))|<>")  # (>&FILE is a redirect of both streams to FILE: only >&2, >&- and >/dev/null are let through)
# Third blind review of 175 (B1): a deny list of writers (sort -o, tee, cp ...) cannot name every program that can write a file (sort --output=, uniq - FILE, shuf -o, csplit, ed, git switch ...),
# so for a python without -I every command word of the text must be on this short read-only list, read with the quoted words (the python programs included) taken out.
_PLAIN_COMMANDS = {"cd", "echo", "printf", "grep", "egrep", "fgrep", "ls", "cat", "head", "tail", "wc", "pwd", "true", "false", "test", "[", "date", "basename", "dirname", "tr", "cut", "sleep",
                   "python", "python3", "exit", "return"}  # (no export, set, unset or read: each can set a variable by a name built from pieces)
_SHELL_KEYWORDS = {"if", "then", "else", "elif", "fi", "for", "do", "done", "while", "until", "in", "!", "{", "}", "time"}


def _text_may_write_file(cmd):
    """True unless the text shows no way to write a file: no redirect but >&2, >&- and >/dev/null, and every command word on _PLAIN_COMMANDS. Quoted words are taken out first
    (a quote that cannot be read with certainty, a backslash outside a quote or a backtick counts as a write: the reading is cautious)."""
    # A command substitution anywhere in the text, even inside single quotes, counts: a builtin such as printf -v, read, unset or test -v evaluates an array subscript in
    # its argument ('a[$(tee numpy.py)]') and runs it. (Security review of the commit: a single-quoted word is not always text.)
    if re.search(r"""\$\(|`|[<>]\(|\$\[|\$\{""", cmd) or re.search(r"""\$['"]""", cmd):
        return True
    text = re.sub(r"""'[^']*'|"(?:[^"\\]|\\.)*\"""", "0", cmd)
    if re.search(r"""['"\\`]""", text) or _SHELL_WRITES_FILE.search(text):
        return True
    bare = re.sub(r"""['"\\]""", "", cmd)  # the words as bash hands them on, quotes and backslashes gone (PY"THON"PATH, P\YTHONPATH)
    if "PYTHON" in bare or re.search(r"(?<![\w.])printf\b[^;&|\n]*\s-v", bare):
        return True  # PYTHONPATH, PYTHONSTARTUP, PYTHONHOME, PYTHONUSERBASE put another folder or a start-up file on the python's path; printf -v sets a variable by a name built from pieces
    text = re.sub(r"\d*>&(?:\d+|-)(?=[\s;&|)]|$)", " ", text)  # a redirect of one stream to another (2>&1, >&2, >&-) is no command separator: its & must not start a word "2"
    for seg in re.split(r"[;&|\n(){}]", text):
        words = seg.split()
        while words and (words[0] in _SHELL_KEYWORDS or re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0])):
            words.pop(0)
        if words and re.fullmatch(r"python3?(?:\.\d+)?", words[0]):
            # a python is plain only as flags then -c and a quoted program (taken out as 0); -m, a script path or anything else can run a file
            if not re.fullmatch(r"(?:-[IBEsSuO]+ )*-c 0(?: .*)?", " ".join(words[1:])):
                return True
        elif words and words[0] not in _PLAIN_COMMANDS:
            return True
    return False


def _a_python_program_is_not_plain(cmd):
    """Fourth blind review of 175: any python -c program in the text that is not read by the allow lists below may write a file (io.open, codecs.open, print(file=...), tarfile ...;
    a deny list of writer words cannot close that), so a python without -I in the same text is not blanked."""
    for m in re.finditer(r"""(?<![\w.])python[0-9.]*\b(?:[ \t]+-[A-Za-z]+)*[ \t]+-c[ \t]*('[^']*'|"(?:[^"\\]|\\.)*")""", cmd):
        prog = m.group(1)[1:-1]
        if m.group(1)[0] == '"' and re.search(r"[$`\\]", prog):
            return True  # bash puts $NAME, a substitution and a backslash escape in before python reads a double-quoted program (print=$M$N with M=op N=en is open(): fifth blind review of 175)
        if not _python_new_surface_is_plain(prog):
            return True
    return False


# Second blind review of 175: a word list cannot close every route out of a program that imports PIL or numpy (Image.os.posix_spawnp, Image.builtins.open, Image._show,
# sys.path.insert, a writer built from pieces). The new surface (a python without -I, or any program that imports PIL or numpy) is therefore read by an ALLOW list: only these
# imports, only these attribute names after a dot, only these bare calls, plain strings, and no call of a call. Anything else is read as shell text, as before 175.
_PY_NEW_IMPORTS = {"numpy", "math", "PIL.Image"}
_PY_NEW_CALLS = {"int", "float", "len", "range", "print", "min", "max", "abs", "round", "sum", "str", "list", "tuple", "enumerate", "zip", "sorted", "bool", "divmod", "pow"}
_PY_NEW_ATTRS = set((
    "open convert size crop resize save thumbnail rotate transpose filter paste getbbox width height mode LANCZOS BICUBIC BILINEAR NEAREST BOX HAMMING new split merge point "
    "getpixel putpixel shape zeros ones array asarray dtype uint8 uint16 float32 float64 int32 int64 mean min max sum astype reshape arange linspace clip floor ceil sqrt abs "
    "argmax argmin flatten tolist append join items keys values strip pi cos sin tan atan2 hypot radians degrees isclose log exp").split())


def _python_new_surface_is_plain(prog):
    """True when the program of the arithmetic read uses only the allow lists above. Used for a python without -I and for any program that mentions PIL or numpy."""
    if re.search(r"""(?<![\w.])[A-Za-z]{1,2}['"]|'{3}|"{3}|\\\n""", prog):
        return False  # a prefixed string (an f-string runs code inside its braces), a triple-quoted string, a continued line
    text = re.sub(r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\"""", "0", prog)  # (a string becomes a number: its text is never read as code)
    text = re.sub(r"#[^\n]*", "", text)
    if re.search(r"""['"]""", text):
        return False  # a quote left over: not read with certainty
    # third blind review of 175 (N2): an import or from anywhere in the text counts (if 1: import json), not only at the start of a statement; the from-statements are read first
    # and taken out, so the import word inside "from PIL import Image" is not read twice.
    for m in re.finditer(r"(?<![\w.])from\b([^\n;]*)", text):
        if not re.fullmatch(r"PIL\s+import\s+Image(?:\s+as\s+\w+)?", m.group(1).strip()):
            return False
    text = re.sub(r"(?<![\w.])from\b[^\n;]*", "", text)
    for m in re.finditer(r"(?<![\w.])import\b([^\n;]*)", text):
        for part in m.group(1).strip().split(","):
            if re.split(r"\s+as\s+", part.strip())[0] not in _PY_NEW_IMPORTS:
                return False
    body = re.sub(r"(?<![\w.])import\b[^\n;]*", "", text)
    # third blind review of 175 (N1): a bare allowed call name is only ever called; `print = help`, `for print in [open]`, `key=help` could rebind it to a call that is not on the list
    for name in _PY_NEW_CALLS:
        if re.search(r"(?<![\w.])" + name + r"\b(?!\s*\()", body):
            return False
    if re.search(r"(?<![\w.])(?:help|exit|quit|input|copyright|credits|license)\b", body):
        return False  # builtins that can start a pager or read the terminal, even when only named
    if re.search(r"[\)\]]\s*\(", body):
        return False  # a call of a call (f(x)(y), a[0](y))
    for m in re.finditer(r"\.\s*([A-Za-z_]\w*)", body):
        if m.group(1) not in _PY_NEW_ATTRS:
            return False
    for m in re.finditer(r"(?<![\w.])([A-Za-z_]\w*)\s*\(", body):
        if m.group(1) not in _PY_NEW_CALLS and not re.match(r"(?:if|elif|while|for|in|and|or|not|return|assert|lambda)$", m.group(1)):
            return False  # a call of a bare name that is not a plain builtin (a name assigned a function, help(), exit())
    return True


def _python_program_starts_nothing(prog, arith=False, isolated=True):
    """True when a python -c program cannot start a child process or run code it builds: every import (import a, b / from a import b) is from a short list of modules
    (os only as os.path, os.environ and a few plain attributes, never aliased), no name with a double underscore, and none of eval, exec, compile, getattr, system, popen,
    spawn, fork, subprocess, importlib, load* and the like appears anywhere in the text (a string that holds one of them counts too: the reading is by words, not by syntax)."""
    # hub case 2 of 1 Dec 2026 (band-tracks): json.load( and json.loads( only parse text into data and run nothing (the imports below are limited to the short list, so
    # json is the json module); they are the one use of a load* word that is let through. Any other load* word (pickle.load, a bare load, loadlib) still counts.
    if not prog.isascii() or _PY_DENIED_WORDS.search(re.sub(r"(?<![\w.])json\.loads?(?=\()", "json.parse", prog)):
        return False  # (python reads a name by its NFKC form, so a full-width eval is eval: no non-ASCII character is read at all, security review of the first draft)
    if arith and (_PY_ARITH_DENIED.search(prog) or (not isolated and _PY_UNISOLATED_DENIED.search(prog))):
        return False
    for m in re.finditer(r"(?<![\w.])(import|from)(?![\w])", prog):
        tail = prog[m.end():]
        if m.group(1) == "from":
            mod = re.match(r"\s+([\w.]+)\s+import\b", tail)
            if not mod:
                continue  # "from" in a string or a comment; a real from-import always has the import word after one module name
            names = [mod.group(1)]
            if mod.group(1) == "os":
                return False  # from os import system: a name with no os. in front of it
            if arith and names == ["PIL"]:
                names = []  # the one from-import of the arithmetic read: its names are read at the import word below, and only Image passes
        else:
            if arith and re.search(r"(?:^|[;\n])[ \t]*from[ \t]+PIL[ \t]+$", prog[:m.start()]):
                if not re.match(r"[ \t]+Image(?:[ \t]+as[ \t]+\w+)?[ \t]*(?:[;\n]|$)", tail):
                    return False  # from PIL import ImageShow (or Image, ImageShow): another name can hold a viewer that runs a command
                continue
            mods = re.match(r"\s+([\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*)", tail)
            if not mods:
                return False
            if re.search(r"\bos\b\s+as\b", mods.group(1)):
                return False
            names = [re.split(r"\s+as\s+", part.strip())[0] for part in mods.group(1).split(",")]
        if any(name not in _PY_SAFE_MODULES and not (arith and name in _PY_ARITH_MODULES) for name in names):
            return False
    # os (imported or not) is read only as os.<plain attribute>; a bare os, o = os or os.system is not
    for m in re.finditer(r"(?<![\w.])os(?![\w])", prog):
        if re.match(r"\s*\.\s*" + _PY_OS_ATTRS + r"(?![\w])", prog[m.end():]):
            continue
        if re.search(r"(?:^|[;\n])\s*import\s[^\n;]*$", prog[:m.start()]):
            continue  # the os of an "import re, os" statement (an alias was refused above)
        return False  # a bare os (o = os, a string that names it) is counted: a name could be aliased
    if arith and (not isolated or re.search(r"\b(?:PIL|numpy)\b", prog)) and not _python_new_surface_is_plain(prog):
        return False  # the new surface of 175 is read by the allow lists, not by words alone
    return True


def _plain_variable_values(cmd):
    """Names this command assigns exactly once, at the start of a command, to a plain word (letters, digits and / . : @ % + , = - only), for reading a $NAME inside a
    double-quoted python program as the text it holds. A name assigned twice, to anything else, or by export or declare is left out. A $NAME or ${NAME} inside a value is
    put in first when that name is assigned once, earlier in the text, to a plain value (M=/a; C=$M/b gives C=/a/b); any other reference leaves the value out."""
    seen, values, found = {}, {}, []
    head = re.split(r"[\"'`]|\$\(", cmd, maxsplit=1)[0]  # only what stands before the first quote: an assignment-looking line inside a quoted program is text
    for m in re.finditer(r"(?:^|[;&|\n(])[ \t]*([A-Za-z_]\w*)=([^\s;&|()<>]*)", head):
        seen[m.group(1)] = seen.get(m.group(1), 0) + 1
        found.append((m.group(1), m.group(2)))
    # 2 Dec 2026 (fix (c), album-breath-overture): M=/a/b; C=$M/work/checks; then "$C/x.json" in a double-quoted program. A $NAME or ${NAME} in a value is put in when
    # that name is assigned exactly once in the command and has a plain value of its own EARLIER in the text (so C=$C/x, a name set again later, a name the command
    # never assigns, and a forward reference all stay unresolved, and the value is dropped as before)
    for name, raw in found:
        if seen[name] != 1:
            continue
        value = re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda r: values.get(r.group(1) or r.group(2), r.group(0)) if seen.get(r.group(1) or r.group(2)) == 1 else r.group(0), raw)
        if re.fullmatch(r"[\w/.:@%+,=-]*", value):
            values[name] = value
    return values


def _double_quoted_python_program_starts_nothing(cmd, i, values, arith=False, isolated=True):
    """cmd[i] is the opening double quote of the program word of python -c. Read the program as the shell hands it to python (\\\\ \\" \\$ \\` unescaped, a $NAME that
    _plain_variable_values holds put in); a $( ), a backtick, any other $ expansion or a name the command does not assign once to a plain word makes it False."""
    n = len(cmd)
    j = i + 1
    while j < n and cmd[j] != '"':
        j += 2 if cmd[j] == "\\" else 1
    if j >= n:
        return False
    span = cmd[i + 1:j]
    if "`" in span:
        return False
    bad = []

    def put(m):
        if m.group(1) is not None:
            return "" if m.group(1) == "\n" else m.group(1)
        if m.group(2) is not None:
            if m.group(2) in values:
                return values[m.group(2)]
            bad.append(m.group(0))
            return ""
        if re.match(r"[\w$?!#@*(\-\[{]", span[m.end():m.end() + 1] or " "):
            bad.append("$")  # $(, $[, ${, $1, $$, $? ...: an expansion the reader does not place
        return "$"

    prog = re.sub(r'\\([\\"$`\n])|\$([A-Za-z_]\w*)|(\$)', put, span)
    return not bad and _python_program_starts_nothing(prog, arith, isolated)


def _python_command_names(text):
    """The basename of the command word of every segment of text that has a python as its command word (read as _awk_command_count reads them), or None for a
    segment that cannot be read."""
    names = []
    for seg in split_segments(text):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return None
        i = _command_index(words)
        if i < len(words) and re.fullmatch(r"python[0-9.]*", os.path.basename(words[i])):
            names.append(os.path.basename(words[i]))
    return names


def _awk_command_count(text):
    """How many segments of text have an awk as their command word, read the way _feeds_shell reads them (shlex-split, wrappers skipped by _command_index,
    basename): a quoted, escaped, wrapped or path-spelled awk counts. An unclear segment counts as one more than any tracked list can hold."""
    count = 0
    for seg in split_segments(text):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return 10 ** 6
        i = _command_index(words)
        if i < len(words) and os.path.basename(words[i]) in AWK_COMMANDS:
            count += 1
    return count


def _without_single_quoted(cmd):
    """cmd with the inside of every single-quoted word taken out, read as bash reads quotes (a backslash outside single quotes escapes the next character, a ' inside
    double quotes is text). cmd itself, unchanged, whenever the quotes cannot be read with certainty: a $' word (ANSI-C quoting ends at a different quote), an unclosed
    quote, or a trailing backslash. Used only to look for what could start a command (<<, case, ${, <( ), never to hide text from a check that reads the words."""
    if "$'" in cmd or '$"' in cmd or "`" in cmd or "'" not in cmd:
        return cmd
    out, i, n, dq = [], 0, len(cmd), False
    while i < n:
        ch = cmd[i]
        if dq and ch == "$" and cmd[i + 1:i + 2] in ("(", "{"):
            return cmd  # a command or expansion inside double quotes has quotes of its own that this simple reading does not follow (security review of 434fbc1)
        if not dq and ch == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()<>"):  # (security review of dde79a8: a # after ) < or > can start a comment too)
            return cmd  # a comment: an apostrophe in it is text, and the reading here would pair it with a real quote
        if ch == "\\":
            if i + 1 >= n:
                return cmd
            out.append(cmd[i:i + 2])
            i += 2
        elif ch == '"':
            dq = not dq
            out.append(ch)
            i += 1
        elif ch == "'" and not dq:
            j = cmd.find("'", i + 1)
            if j < 0:
                return cmd
            out.append("''")
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _is_installed_lane_word(word, whole):
    """FA12 (1 Dec 2026): True when word, written with no quote or backslash, is the installed lane.sh: ~/.claude/scripts/lane.sh (when nothing in whole could change HOME
    first) or an absolute path to the same file. A bare name is looked up on PATH and a relative path starts in the shell's folder, so neither counts; the same rule as
    _is_lane_send, which judges the words of one segment."""
    if not word.startswith(("/", "~/")) or os.path.basename(word) != "lane.sh" or re.search(r"[$`*?\[\]{}()]", word):
        return False
    if word.startswith("~") and _home_may_change(whole):
        return False
    try:
        return os.path.realpath(os.path.expanduser(word)) == os.path.realpath(os.path.expanduser(LANE_SH))
    except (OSError, ValueError):
        return False


def _without_any_quoted(cmd):
    """Band-tracks, 1 Dec 2026 (grep -q "^<<<<<<< " $f): cmd with the inside of every single- and double-quoted word taken out, so a << that is text inside either kind of quote
    is not taken for a heredoc. cmd itself, unchanged, whenever the quotes cannot be read with certainty: $' or $" , a backtick, a comment, an unclosed quote, a trailing
    backslash, or a $( or ${ inside double quotes (they have quotes of their own). Used only to look for a heredoc, never to hide text from a check that reads the words."""
    if "$'" in cmd or '$"' in cmd or "`" in cmd or ("'" not in cmd and '"' not in cmd):
        return cmd
    out, i, n = [], 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if ch == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()<>"):
            return cmd
        if ch == "\\":
            if i + 1 >= n:
                return cmd
            out.append(cmd[i:i + 2])
            i += 2
        elif ch == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                return cmd
            out.append("''")
            i = j + 1
        elif ch == '"':
            j = i + 1
            while j < n and cmd[j] != '"':
                if cmd[j] == "\\":
                    j += 1
                elif cmd[j] == "$" and cmd[j + 1:j + 2] in ("(", "{"):
                    return cmd
                j += 1
            if j >= n:
                return cmd
            out.append('""')
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _blank_data_args(cmd, arith=False):
    """Hub cases 1 and 2 of 28 Nov 2026: cmd with the inside of every quoted argument of echo, grep, egrep and fgrep replaced by underscores,
    so that a word in a quoted message or search pattern (grep -i "source", echo "($f) ...") is not taken for an alias, a source or a variable
    command word. The text is read as bash reads it, from the start: a command word is the first word after an unquoted ; & | ( or newline,
    and only a plain word echo or grep counts. A $( ) inside double quotes is read as commands again, with the same rule. None (the caller keeps
    the whole text as it is) for everything the reader cannot place with certainty: a backtick, $' or $" , ${, a heredoc or here-string, a comment,
    the word case, an unclosed quote or bracket, a function, an alias or a changed command name, or text that feeds a shell.
    A backtick inside a single-quoted word is text (hub case 8a: grep -hoE 'https?://[^ )`"]+\\.deb'); one anywhere else, bare or inside double
    quotes, runs a command, so it is None as before.
    With arith (the arithmetic read of _glob_option_reaches_folder only), the -c program of any python with plain flags is read, not only of python -I, and it may import
    PIL.Image (from PIL import Image) and numpy (_PY_ARITH_MODULES); a python without -I is read only when the text writes no file and the program writes none (blind review of 175)."""
    # 1 Dec 2026, band-tracks n6: the << of an awk program that looks for git's conflict markers ('/^<<<<<<< /{p=1}') is text inside single quotes, not a heredoc, but the
    # early-out read it as one, so the program was never blanked and its p{print ..} was taken for a command word built at run time. A single-quoted span is read as text here
    # when the quotes can be read with certainty (no $', an unclosed quote ends the reading); otherwise the whole text is looked at as before.
    # (1 Dec 2026, band-tracks: a << inside a double-quoted grep pattern, "^<<<<<<< ", is text too, so the << is looked for with both kinds of quoted word taken out)
    if re.search(r"(?<![\w.-])case(?![\w-])|\$\{|[<>]\(", _without_single_quoted(cmd)) or "<<" in _without_any_quoted(cmd):  # [<>]( is a process substitution: a shell can sit inside it
        return None  # ($' and $" are found by the reading below, where the $ stands outside any quote: hub case 11, a $ that ends '(glb)$' is not one)
    n = len(cmd)
    out = []
    plain_values = _plain_variable_values(cmd)
    # the text can write a file (a redirect, tee, cp, another interpreter, or any python in it with a writer word): a python without -I could import a module planted beside it
    planted = bool(arith and (_text_may_write_file(cmd) or _OTHER_WRITERS.search(cmd) or _PY_UNISOLATED_DENIED.search(cmd) or _a_python_program_is_not_plain(cmd)))
    py_blanked = []  # one entry per python -c program blanked
    awk_state = []  # one entry per awk command word read: False (no program blanked), True (its single-quoted program blanked), "run" (a program that can run commands)

    def scan(i, nested):
        """Read commands from i; with nested, up to the ) that closes a $( ). Returns the index after it, or None."""
        depth = 0
        first = True       # no word of this simple command has ended yet
        word = ""          # raw text of the word being read
        word_ok = True     # the word so far is plain text (no quote, $, \\ or glob)
        cmd_word = None    # the finished first word of this simple command, when plain
        in_word = False
        py_iso = True      # the python of this command has -I (set at its -c)
        py_state = None    # python -c: "py" after a python command word and its plain flags, "c" right after the -c (the next word is the program), else None
        lane_state = 0     # 1 after the installed lane.sh as the command word, 2 after its --send, 3 after the lane name: the next quoted word is a message (FA12)
        word_quoted = False  # the word so far holds a quote, a backslash or a $( ): its plain letters are not all of it
        bare_op = -1       # where the last < or > that is a bare operator (not escaped, not quoted) stood: only a & or | right behind that one is part of <& >& >|
        groups = []        # one entry per open ( ): True for a plain subshell group that opens where a command can start (`(echo ..)`), False for x=( , f( , (( and the like
        fs_next = False    # the word that just ended was awk's plain -F: the next word is its field separator, not its program (refusal 63)

        def end_word():
            nonlocal first, word, word_ok, cmd_word, in_word, py_state, lane_state, word_quoted, fs_next
            if in_word:
                fs_next = bool(not first and cmd_word in AWK_COMMANDS and word_ok and word == "-F")
                if lane_state == 1:
                    lane_state = 2 if word == "--send" and not word_quoted else 0
                elif lane_state == 2:
                    lane_state = 3 if word_ok and not word_quoted else 0
                else:
                    lane_state = 0
                if first and word_ok and word in LOOP_KEYWORDS:
                    # 1 Dec 2026, band-tracks (awk over conflict hunks inside for f in ..; do awk '..' $f; done): do, then and else open a command, so the word after
                    # one is the command word, as bash reads it; the keyword itself is no command and is not looked at
                    pass
                elif first:
                    lane_state = 1 if not word_quoted and _is_installed_lane_word(word, cmd) else 0
                    cmd_word = word if word_ok else ""
                    first = False
                    py_state = "py" if re.fullmatch(r"python[0-9.]*", cmd_word) else None  # (a prefix of VAR=value words before it is not the command word, so it stays None)
                    if cmd_word in AWK_COMMANDS:
                        awk_state.append(False)
                elif py_state in ("py", "pyI"):
                    # only an isolated python (-I: no PYTHON* variable, no user site, and the working folder is not on the module path) has its -c program left out: without
                    # it an import of re or json can load a re.py or json.py that sits in the working folder (security review of the first draft)
                    if word_ok and word == "-c":
                        py_iso = py_state == "pyI"
                        py_state = "c" if py_iso or (arith and not planted) else None  # (no -I and a text that writes a file: not blanked, the module could be planted)
                    elif word_ok and word == "-I":
                        py_state = "pyI"
                    else:
                        py_state = py_state if word_ok and word in PYTHON_PLAIN_FLAGS else None
                else:
                    py_state = None
                word, word_ok, in_word, word_quoted = "", True, False, False

        def blank_ok():  # a quoted word after the command word of echo or grep (never the command word itself), at the top level only:
            # inside $( ), ( ) or a block the output can be reused as code (mapfile -C "$(echo ...)", a subscript), so nothing there is blanked
            # (2 Dec 2026, album-doctor-listens: a plain subshell group `(echo "..." >> status.md)` is read like the top level, as a brace block already is: its echo text is
            # data, so a `; $(..)` in the message no longer reads as a command position. A group that is not plain (x=( , f( , (( ) still blanks nothing)
            if lane_state == 3 and not first and not in_word and not nested and all(groups):
                return True  # FA12: the message of the installed lane.sh --send NAME "text" is typed into another session, never run by this shell
            return not first and cmd_word in DATA_ARG_COMMANDS and not nested and all(groups)

        while i < n:
            ch = cmd[i]
            if ch in " \t":
                end_word()
                out.append(ch)
                i += 1
            elif ch in "&|" and i and bare_op == i - 1:
                # >| and >& (also <&): part of a redirection, the word after it is a file or a descriptor, not a new command
                # (an escaped \< or a quoted '<' is text, so the & behind it puts the command in the background: round 2 of the review of PR 324)
                in_word, word_ok = True, False
                word += ch
                out.append(ch)
                i += 1
            elif ch in ";&|\n":
                end_word()
                first, cmd_word, lane_state, py_state = True, None, 0, None  # (issue 50: a python command that ends in -c has no program; the next statement's own word is not it)
                out.append(ch)
                i += 1
            elif ch == "(":
                plain_group = first and not in_word and not (i and cmd[i - 1] == "(")
                end_word()
                depth += 1
                groups.append(plain_group)
                first, cmd_word, lane_state, py_state = True, None, 0, None  # (issue 50: a python command that ends in -c has no program; the next statement's own word is not it)
                out.append(ch)
                i += 1
            elif ch == ")":
                end_word()
                if depth == 0:
                    if nested:
                        out.append(ch)
                        return i + 1
                    return None
                depth -= 1
                groups.pop()
                first, cmd_word, lane_state, py_state = True, None, 0, None  # (issue 50: a python command that ends in -c has no program; the next statement's own word is not it)
                out.append(ch)
                i += 1
            elif ch == "#" and not in_word:
                return None
            elif ch == "\\":
                if i + 1 >= n:
                    return None
                in_word, word_ok, word_quoted = True, False, True
                out.append(cmd[i:i + 2])
                i += 2
            elif ch == "$" and cmd.startswith("$(", i):
                in_word, word_ok, word_quoted = True, False, True
                out.append("$(")
                i = scan(i + 2, True)
                if i is None:
                    return None
            elif _ansi_c_word_at(cmd, i):
                return None
            elif ch == "'":
                j = cmd.find("'", i + 1)
                if j < 0:
                    return None
                blank = blank_ok()
                if py_state == "c" and not in_word and not nested and depth == 0 and _python_program_starts_nothing(cmd[i + 1:j], arith, py_iso):
                    blank = True  # the single-quoted program of python -c (hub case 1, 30 Nov 2026): text for python, and it starts nothing
                    py_blanked.append(True)
                # awk -F'|' and awk -F '|': the value of -F is a field separator, a string awk never runs, not the program (refusal 63, 6 Dec 2026: the | of -F'|' read as a
                # pipe to a command, so the real program after it was never blanked). It is left as it stands, unblanked; the program that follows is judged as before.
                fs_value = cmd_word in AWK_COMMANDS and not first and ((in_word and word_ok and word == "-F") or (not in_word and fs_next))
                if not blank and not first and not fs_value and cmd_word in PROGRAM_ARG_COMMANDS and not nested and depth == 0:
                    if _program_runs_commands(cmd_word, cmd[i + 1:j]):
                        if cmd_word in AWK_COMMANDS:
                            awk_state[-1] = "run"
                    else:
                        blank = True
                        if cmd_word in AWK_COMMANDS and awk_state[-1] is False:
                            awk_state[-1] = True
                in_word, word_ok, word_quoted = True, False, True
                out.append("'" + ("_" * (j - i - 1) if blank else cmd[i + 1:j]) + "'")
                i = j + 1
            elif ch == '"':
                blank = blank_ok()
                if not blank and py_state == "c" and not in_word and not nested and depth == 0:
                    blank = _double_quoted_python_program_starts_nothing(cmd, i, plain_values, arith, py_iso)
                    if blank:
                        py_blanked.append(True)
                in_word, word_ok, word_quoted = True, False, True
                out.append('"')
                i += 1
                while True:
                    if i >= n:
                        return None
                    c = cmd[i]
                    if c == '"':
                        out.append('"')
                        i += 1
                        break
                    if c == "\\":
                        if i + 1 >= n:
                            return None
                        out.append("__" if blank else cmd[i:i + 2])
                        i += 2
                    elif c == "`":
                        return None  # a backtick inside double quotes runs a command
                    elif c == "$" and cmd.startswith("$(", i):
                        out.append("$(")
                        i = scan(i + 2, True)
                        if i is None:
                            return None
                    else:
                        out.append("_" if blank else c)
                        i += 1
            elif ch == "`":
                return None  # a backtick outside single quotes runs a command: the reader does not place it
            else:
                in_word = True
                if not (ch.isalnum() or ch in "_-."):
                    word_ok = False
                if ch in "<>":
                    bare_op = i
                word += ch
                out.append(ch)
                i += 1
        end_word()
        return None if nested or depth else i

    end = scan(0, False)
    if end is None:
        return None
    blanked = "".join(out)
    # a function, an alias, a changed name or a shell fed by a pipe is looked for in what is left outside the quoted arguments: it cannot hide inside one
    py_names = _python_command_names(blanked)
    # band-tracks n7 (1 Dec 2026): python3 -I $S/jsonmerge.py after S=/abs/folder runs a script file at a literal path; with an IFS set a $S can split, so no variable is read then
    plain_cmd = re.sub(r"[\"'\\]", "", cmd)
    script_vars = {} if re.search(r"(?<![\w$])IFS(?!\w)", plain_cmd) else _literal_path_vars(plain_cmd)
    # a python is left out of the shell check only when every python command word in the text ran a -c program that was blanked (python -c, hub case 1, 30 Nov 2026); python on a
    # script file, on stdin (python -), with -m, behind env or a path the scan did not read, or with an unblanked program keeps counting as an interpreter
    py_ignore = tuple(set(py_names)) if py_names and len(py_names) == len(py_blanked) else ()
    if (NAME_SHADOW.search(blanked) or _echo_shadowed(blanked) or _feeds_shell(blanked, ignore=(("awk", "gawk", "mawk", "nawk") if awk_state and all(st is True for st in awk_state) and _awk_command_count(blanked) == len(awk_state) else ()) + py_ignore, scripts=True, inline_heads=True, literal_vars=script_vars)  # an awk behind env, nice, a path or a quote is not tracked in awk_state, so it drops the exemption
            or re.search(r"(?<![\w.-])(?:alias|unalias|function|command|builtin|enable|hash|exec|set|trap)(?![\w-])", blanked)
            # text that bash evaluates as code without naming a shell: mapfile -C, a variable read back in arithmetic, a [[ ]] subscript
            or re.search(r"(?<![\w.-])(?:mapfile|readarray|let|read)(?![\w-])|\(\(|\[\[", blanked)):
        return None
    return blanked


# Issue 307: a lone dot after one of these commands is its folder or its match-anything pattern (grep -c . FILE, ls . x, du . x), never the source builtin. Only the
# trigger of the wide glob-option check reads it this way; every other use of ALIAS_DEFINER is unchanged.
DOT_ARG_COMMANDS = {"grep", "egrep", "fgrep", "rg", "ls", "du", "wc", "stat", "tree", "cat", "head", "tail", "sort", "uniq", "cut", "tr", "diff", "cmp", "file",
                    "realpath", "basename", "dirname", "readlink"}
# (29 Nov 2026, hub case E91, a df -h . line, git add . and find . are the same kind: not listed here. PR 328's _dot_names_no_file below reads what follows the dot, and the
# review of PR 328 showed a list of command words before the dot fails open: git add . 2>&1 ~/g, find . -exec sh -c '. ~/f'.)


# sh-drift, 30 Nov 2026 (gitleaks detect --source . 2>&1 | tail -1): the source builtin needs a file word after the dot. A dot followed only by simple redirections up to the
# end of its command (a ; | & newline or ) or the end of the text) names no file, so it cannot source one, whatever command or wrapper stands before it. The review of PR 328
# showed why this reads what FOLLOWS the dot: a rule that judged the command word before it (an allowlist or a denylist) failed open on find -exec sh -c, ssh, strace, a
# timeout option it could not read, a redirection before the dot, and a function named after a listed program.
# Round 4: at most nine digits (bash reads a longer number, one that does not fit an int, as a file word, so ". 2147483648>&2" sources a file named so).
# Round 3 of PR 328: ASCII digits only (a str pattern's \d also matches a fullwidth or Arabic-Indic digit, which bash reads as a file word, so ". ２>&1" sources ./２)
_DOT_REDIRECT = re.compile(r"[ \t]*(?:[0-9]{0,9}>>?(?:&[0-9]+-?|[ \t]*[\w./+-]+)|&>>?[ \t]*[\w./+-]+)", re.A)  # 2>&1, >&2, 2>/dev/null, >>f, &>f; no quote, $, ~ or glob in the target


def _dot_names_no_file(text, dot_end):
    """True when only simple redirections stand between the dot that ends at dot_end and the end of its command."""
    pos = dot_end
    while True:
        r = _DOT_REDIRECT.match(text, pos)
        if not r:
            break
        pos = r.end()
    rest = text[pos:].lstrip(" \t")
    return rest == "" or rest[0] in ";|\n)" or (rest[0] == "&" and rest[1:2] != ">")  # a & that starts &> is a redirection with a file word after it


MAX_EXCUSED_DOTS = 64


def _definer_matches(text):
    """ALIAS_DEFINER matches in order. Round 5 of PR 328: a dot match swallows the character after the dot's whitespace (a ; & | or a second dot), so a real source glued
    straight behind an excused dot (git add . ;. ~/f) was never seen. After a dot match the scan restarts just after the dot."""
    pos = 0
    while True:
        m = ALIAS_DEFINER.search(text, pos)
        if not m:
            return
        yield m
        pos = _dot_pos(m) + 1 if re.match(r"[\s;&|(]?\.\s", m.group(0)) else max(m.end(), pos + 1)


def _dot_source_matches(text):
    return [m for m in _definer_matches(text) if re.match(r"[\s;&|(]?\.\s", m.group(0))]


def _dot_pos(m):
    return m.start() + m.group(0).index(".")


def _clean_dot_ends(text, raw, bare=None):
    """The offsets in text just after each dot-source match whose tail names no file, read as typed. Round 3 of PR 328: matches were paired by their number, and a
    dot that only the raw text matched (finditer ate its ;) could stand in for one that only the stripped text matched (a backslash-dot, which the backslash hides), so
    a real source was excused. Now a match is excused only at its own place in raw: text must be raw with its quotes and backslashes removed (so every character of
    text has a known place in raw), the raw character there must start a dot-source match of its own, and both tails must be clean. A text that is not that (a decoded
    copy: gmail_norm folds ~, $HOME, $'..' and /./) is excused only where its text from the dot to the end is the same as the stripped copy's at a dot excused there."""
    ends = set()
    kept = [i for i, c in enumerate(raw) if c not in "\"'\\"]
    if len(kept) == len(text) and all(raw[k] == c for k, c in zip(kept, text)):
        raw_dots = {_dot_pos(m) for m in _dot_source_matches(raw)}
        for m in _dot_source_matches(text):
            at = _dot_pos(m)
            if kept[at] in raw_dots and _dot_names_no_file(text, at + 1) and _dot_names_no_file(raw, kept[at] + 1):
                ends.add(at + 1)
    elif bare is not None:
        # the decoded text of the typed command from each excused dot to the end (round 4: ~, $HOME, // and /./ later in the command change under gmail_norm, so the stripped
        # copy's own remainder is not the one to compare with)
        bare_kept = [i for i, c in enumerate(raw) if c not in "\"'\\"]
        tails = {re.sub(r"[\"'\\]", "", gmail_norm(raw[bare_kept[e - 1]:])) for e in _clean_dot_ends(bare, raw)}
        for m in _dot_source_matches(text):
            at = _dot_pos(m)
            if text[at:] in tails and _dot_names_no_file(text, at + 1):
                ends.add(at + 1)
    return ends


# 2 Dec 2026 (a refused scratch probe, for k in escq dq alias; do docker run -v "$PWD":/w:ro img sh -c ".."; done): a definer word that is one plain word of a for-loop word list
# ("for NAME in w1 w2 ..; do") is data, handed to the loop variable and nothing else. Only the wide trigger reads it so; a loop variable used as a command word ($k x=y) is
# still caught by OPTION_SETTER, and an alias, eval or source used as a command is no list word. Plain word: letters, digits and . / : = @ % + , - _ ; no $, quote, backtick,
# brace, bracket, glob character, ; & | ( ) < > or newline anywhere in the list (a list that holds any of them is not excused, so a substitution in it is still read).
_FOR_HEAD = re.compile(r"(?:^|[;&|\n({]|(?<![\w.-])(?:do|then|else)\s)[ \t]*for[ \t]+[A-Za-z_]\w*[ \t]+in(?=[ \t])")  # a for header at a command start (not after an assignment word)
_FOR_PLAIN_RUN = re.compile(r"[ \t\w./:=@%+,-]*")  # blanks and plain word characters: the only characters a list may hold
_FOR_LIST_END = re.compile(r"[ \t]*(?:;|\n)[ \t\n]*do(?![\w-])")
_FOR_LIST_WORDS = frozenset({"alias", "BASH_ALIASES", "eval", "source", "expand_aliases", "BASH_ENV"})


def _for_list_spans(text):
    """The (start, end) offsets of each for-loop word list in text that is plain and closed by ; or a newline and then do. One linear pass: after a header the plain run is
    read once and the search goes on from its end (a header inside that run ends at the same place, so it would give the same answer)."""
    spans, pos = [], 0
    while True:
        head = _FOR_HEAD.search(text, pos)
        if not head:
            return spans
        end = _FOR_PLAIN_RUN.match(text, head.end()).end()
        if _FOR_LIST_END.match(text, end):
            spans.append((head.end(), end))
        pos = max(end, head.end() + 1)


def _for_list_excused(text, raw, matches):
    """The ALIAS_DEFINER matches that are one whole plain word in such a list, and only when the command as typed holds a for header of its own (text is usually the
    typed command with its quotes and backslashes removed; a quote-joined fo'r' is no keyword, so a header made only by that removal excuses nothing)."""
    if not any(m.group(0) in _FOR_LIST_WORDS for m in matches) or not _FOR_HEAD.search(raw):
        return set()
    spans = _for_list_spans(text)
    excused = set()
    for i, m in enumerate(matches):
        if m.group(0) not in _FOR_LIST_WORDS or m.start() == 0 or text[m.start() - 1] not in " \t" or (m.end() < len(text) and text[m.end()] not in " \t;\n"):
            continue
        k = bisect.bisect_right(spans, (m.start(), len(text) + 1)) - 1
        if k >= 0 and spans[k][0] <= m.start() and m.end() <= spans[k][1]:
            excused.add(i)
    return excused


_DISCOVER_START = ("-s", "--start-directory")


def _discover_words(words):
    """True when words (the words of a command before a dot, leading NAME=value words dropped) are a python command word, -m unittest discover and -s right at the end."""
    return bool(words and re.fullmatch(r"python[\d.]*", os.path.basename(words[0])) and words[-1] in _DISCOVER_START and "-c" not in words
                and any(words[k:k + 3] == ["-m", "unittest", "discover"] for k in range(1, len(words) - 2)))


def _typed_discover_dot(raw, at):
    """True when the dot at raw[at] is, as typed, the start folder of python -m unittest discover. Blind review of PR 433: the excuse read only the text with its
    quotes removed, where A='x python3 -m unittest discover -s' . ./f (one assignment word, then a real source) reads the same as the test run. So the typed text from
    the last ; & | ( ) or newline up to the dot must hold no quote, backslash, expansion, comment mark or redirect, only spaces and tabs between its words (a no-break
    space joins two words for bash and splits them for str.split), and that separator must not be the & or | of a redirect (>&f, >|f). The words there are then bash's own:
    if the separator is quoted, so is the dot; if it is not, the python word is the command word and the dot is its argument."""
    start = max(raw.rfind(c, 0, at) for c in ";&|\n()") + 1
    seg = raw[start:at]
    if re.search(r"[\"'\\`{}$#<>]|[^\S \t]", seg) or (start >= 2 and raw[start - 1] in "&|" and raw[start - 2] in "<>"):
        return False
    words = [w for w in re.split(r"[ \t]+", seg) if w]
    while words and re.match(r"[A-Za-z_]\w*=", words[0]):
        words.pop(0)
    return _discover_words(words)


# 6 Dec 2026, hub 8:45 PM row: cd $SP/om && timeout 600 docker run --rm -v "$PWD":/w:ro -w /w/x -e K=v python:3.12-slim python3 -m unittest discover -s . > $SP/om5.out 2>&1
# was refused as a read of the mail token's folder. Everything after the image of a docker run is the container's own command, run without a shell: the dot is an argument of
# python there, never the source builtin. Only a fully listed head counts (timeout N, docker run, --rm, -i/-t, --name, -v "$PWD":path[:ro|rw], -w /path, -e NAME[=value], an image,
# then python -m unittest discover -s), and a tail of plain words, plain $name or ${name} words and simple redirections up to the command's end; a quote, a $( ), a backtick, ~ or
# a glob in either part keeps the old reading. The host side of -v is $PWD only, so no other folder is mounted by this excuse.
_DOCKER_DISCOVER_HEAD = re.compile(
    r"(?:timeout[ \t]+(?:-[\w-]+[ \t]+)*[0-9]+[smhd]?[ \t]+)?docker[ \t]+run"
    r"(?:[ \t]+(?:--rm|-[it]+|--name[ \t]+[\w.-]+|(?:-v|--volume)[ \t]+(?:\"\$PWD\"|\$PWD):/[\w./-]*(?::(?:ro|rw))?|(?:-w|--workdir)[ \t]+/[\w./-]*|-e[ \t]+\w+(?:=[\w./:-]*)?))*"
    r"[ \t]+[\w./][\w./:-]*[ \t]+python[\d.]*[ \t]+-m[ \t]+unittest[ \t]+discover[ \t]+-s[ \t]*", re.A)
_DOCKER_DISCOVER_WORD = r"(?:[\w./:=@%+-]|\$\w+|\$\{\w+\})+"
_DOCKER_DISCOVER_TAIL = re.compile(
    r"(?:[ \t]+(?:-[\w-]+|" + _DOCKER_DISCOVER_WORD + r"|[0-9]{0,9}>>?[ \t]*(?:&[0-9]+-?|" + _DOCKER_DISCOVER_WORD + r")|&>>?[ \t]*" + _DOCKER_DISCOVER_WORD + r"))*"
    r"[ \t]*(?:\Z|[;|\n)]|&(?!>))", re.A)


def _typed_docker_discover_dot(raw, at):
    """True when the dot at raw[at] is, as typed, the start folder of python -m unittest discover inside a docker run with a fully listed head (see _DOCKER_DISCOVER_HEAD), and
    only plain words and simple redirections follow it to the end of the command."""
    start = max(raw.rfind(c, 0, at) for c in ";&|\n()") + 1
    if start >= 2 and raw[start - 1] in "&|" and raw[start - 2] in "<>":
        return False
    if not _DOCKER_DISCOVER_HEAD.fullmatch(raw[start:at].lstrip(" \t")):
        return False
    return bool(_DOCKER_DISCOVER_TAIL.match(raw, at + 1))


def _discover_dot_ends(text, raw, bare=None, typed=_typed_discover_dot):
    """The offsets in text just after each dot-source match that is a typed discover start folder (see _typed_discover_dot), found at the dot's own place in raw the way
    _clean_dot_ends finds it: text must be raw with its quotes and backslashes removed, and a decoded text is excused only where its text from the dot to the end is the
    decoded text from a dot excused in the stripped copy."""
    ends = set()
    kept = [i for i, c in enumerate(raw) if c not in "\"'\\"]
    if len(kept) == len(text) and all(raw[k] == c for k, c in zip(kept, text)):
        for m in _dot_source_matches(text):
            at = _dot_pos(m)
            if typed(raw, kept[at]):
                ends.add(at + 1)
    elif bare is not None:
        tails = {re.sub(r"[\"'\\]", "", gmail_norm(raw[kept[e - 1]:])) for e in _discover_dot_ends(bare, raw, typed=typed)}
        for m in _dot_source_matches(text):
            at = _dot_pos(m)
            if text[at:] in tails:
                ends.add(at + 1)
    return ends


def _alias_definer_hit(text, raw=None, bare=None):
    """ALIAS_DEFINER over text, except a dot-source match whose dot is an argument of a command in DOT_ARG_COMMANDS (grep -c . ~/x), or whose dot is followed only by
    simple redirections (gitleaks detect --source . 2>&1): that dot is not a source. text is usually the command with its quotes and backslashes removed, which would
    make \\2>&1, "2">f, '>f' or a backslash-newline after the dot read as a redirection or a command end; so the dot is exempt only when its tail is clean as typed
    too, at the dot's own place in raw (the same command as typed, default text itself); _clean_dot_ends says how. bare is the stripped copy when text is a decoded one."""
    raw = text if raw is None else raw
    matches = list(_definer_matches(text))
    if sum(1 for m in matches if re.match(r"[\s;&|(]?\.\s", m.group(0))) > MAX_EXCUSED_DOTS:
        return True  # round 7: checking every dot's tail grows as dots x length (8.7 s at 30 KB of ". ;"); a command with this many dots excuses none
    clean = _clean_dot_ends(text, raw, bare)
    discover = None  # worked out only when a dot looks like a discover start folder
    docker_discover = None  # worked out only for a dot that no other excuse covers
    for_words = _for_list_excused(text, raw, matches)
    for i, m in enumerate(matches):
        if i in for_words:
            continue
        if re.match(r"[\s;&|(]?\.\s", m.group(0)):
            if _dot_pos(m) + 1 in clean:
                continue
            prefix = text[:_dot_pos(m)]  # round 5: up to the dot, so a glued ";" before it ends the previous command (ls . ;. ~/f)
            head = re.split(r"[;&|\n()]", prefix)[-1].split()  # round 6: ")" ends a case pattern too (case x in x|ls ) . ~/f)
            while head and re.match(r"[A-Za-z_]\w*=", head[0]):
                head.pop(0)
            if head and os.path.basename(head[0]) in DOT_ARG_COMMANDS and not re.search(r"[`{$]", re.split(r"[;&|\n()]", prefix)[-1]):
                continue
            # 2 Dec 2026, review-399: python3 -m unittest discover -s . -p "test_x*.py" (also inside a quoted docker sh -c script): the dot is the value of -s, the start folder
            # of the test discovery, and the word after it is the option -p of discover. Only a python command word, -m unittest, discover and -s right before the dot count,
            # and only where the command as typed says the same at this dot's own place (_typed_discover_dot: blind review of PR 433)
            if _discover_words(head) and not re.search(r"[`{$]", re.split(r"[;&|\n()]", prefix)[-1]):
                if discover is None:
                    discover = _discover_dot_ends(text, raw, bare)
                if _dot_pos(m) + 1 in discover:
                    continue
            # 6 Dec 2026 (hub 8:45 PM row): the same dot inside a fully listed docker run head, the dot an argument of the container's python (see _DOCKER_DISCOVER_HEAD)
            if docker_discover is None:
                docker_discover = _discover_dot_ends(text, raw, bare, typed=_typed_docker_discover_dot) if "docker" in text else set()
            if _dot_pos(m) + 1 in docker_discover:
                continue
        return True
    return False


# Item 0 (PR 264's wide reading, issue 255; two false refusals on 29 Nov 2026): when no glob option is NAMED and one is only possible (a function, an alias, a
# variable command word), a word whose every $ sits inside double quotes, or is the value of a plain assignment (name=$x, name=${y#z}), is never split or globbed
# by bash, so no glob option can change it, and it is not read as a glob word. _protected_expansions marks those $ characters (as \x01, one for one, so the
# text keeps its length and its word boundaries). Anything it cannot read with certainty returns None and nothing is protected.
_PROTECT_BAIL = re.compile(r"<<|`|[<>]\(|\$['\"]|(?:^|[\s;&|()<>])#|(?<![\w.-])case(?![\w-])|=\(")  # a heredoc, a backtick, a process substitution, $'..' or $"..", a comment (at any word start), a case, an array =(
# review of PR 317: a quoted string that bash reads again as code (eval, bash -c, ssh, xargs, find -exec, trap, an interpreter's -c or -e) is expanded first and split or
# globbed when it runs, so a $ inside it is not safe from a glob: nothing is protected in a command that holds one of these words
_RUNS_STRING = re.compile(r"(?<![\w.-])(?:eval|source|trap|bash|sh|zsh|dash|ksh|su|sudo|doas|ssh|parallel|runuser|watch|tmux|screen|script|env|xargs|nohup|setsid)(?![\w-])"
                          r"|(?:^|[;&|({\n])\s*(?:at|batch)(?![\w-])"  # at and batch read their commands from the text piped in
                          r"|(?:^|[\s;&|({])\.\s|(?<![\w-])-(?:[A-Za-z]*c|S|exec|execdir|ok|okdir)(?![\w-])|--(?:command|split-string)(?![\w-])")
# 4 Dec 2026, coop-mine (guard-refusal-4dec.txt): ". ~/repos/Chattanooga-Digital/.env; curl .. "$U/api/.."" was refused as a read of the mail token's folder. A dot-source
# counted as a command that runs a quoted string, so no $ of the text was protected and "$U/api/x" was read as a relative word that a sourced cd could carry to the folder.
# A dot or source of one plain dotenv file (a literal ~/ or / path with no $, quote or glob, named .env, *.env or .env.*, an existing regular file) runs that FILE, never
# a string of this command, so it no longer counts as one, provided this command writes no file that could be it (no redirect, tee, cp, mv, dd, install, ln, truncate,
# rsync, sponge, interpreter, sed -i, curl or wget output flag): then the file on disk is not text this command made. The dot-source itself stays unplain elsewhere.
_ENV_SOURCE = re.compile(r"(?:(?<![\w.-])source|(?:^|(?<=[\s;&|({]))\.)[ \t]+((?:~|/)[A-Za-z0-9_./~+@%-]*)(?=[ \t]*(?:;|&&|\|\||\n|$))")
_REDIRECT_TARGET = re.compile(r"[0-9]*>>?[ \t]*(?P<t>[A-Za-z0-9_./+@%-]+)(?![\w$*?\[\]{}~`'\"=.-])")
_TEE_TARGETS = re.compile(r"(?<![\w.-])tee(?:[ \t]+-[A-Za-z]+)*(?P<t>(?:[ \t]+[A-Za-z0-9_./+@%-]+)+)(?=[ \t]*(?:[;&|\n)]|$))")
_COUNT_FLAG = re.compile(r"((?<![\w.-])(?:uniq|grep|egrep|fgrep|sort|wc|cut|head|tail|ls|tr)(?![\w-])[^;&|\n]*?\s)-[A-Za-z]*c(?![\w-])")
_ENV_NAME = re.compile(r"(?:\.env|[\w.-]*\.env|\.env\.[\w.-]+)")
_WRITES_FILE = re.compile(r">|(?<![\w.-])(?:tee|cp|mv|dd|install|ln|truncate|rsync|sponge|python[\d.]*|perl|ruby|node|nodejs|awk|gawk|mawk|php|lua|tclsh|osascript)(?![\w-])"
                          r"|(?<![\w.-])sed\b[^;&|\n]*\s-[A-Za-z]*i|(?<![\w.-])(?:curl|wget)\b[^;&|\n]*\s(?:-[A-Za-z]*[oOcDK]|--(?:output|output-document|dump-header|cookie-jar|config|trace|trace-ascii)\b)")


_DOTENV_LINE = re.compile(r"(?:export[ \t]+)?([A-Z][A-Z0-9_]*)=(.*)")
_DOTENV_NAME_REFUSED = re.compile(r"BASH.*|LD_.*|PATH|IFS|HOME|PWD|OLDPWD|CDPATH|GLOBIGNORE|SHELLOPTS|ENV|PS[1-4]|PROMPT_COMMAND|TMPDIR|POSIXLY_CORRECT|SHELL|USER|FUNCNEST|MAIL.*|TIMEFORMAT|FIGNORE|HISTFILE.*|LANG|LC_.*|TERM.*")
_DOTENV_VALUE_REFUSED = re.compile(r"afa|gmail|config|token|file:|\.\.", re.I)


def _plain_dotenv(path):
    """True when the file at path holds only blank lines, # comment lines and one-line NAME=value assignments that bash would run as plain text. Review of the 4 Dec 2026 change
    (a dot-source is trusted only for what is on disk): a dotenv file is shell code, so a cd, a shopt, an alias, a function, a $( ) or a $VAR in it, or a variable that holds a
    path or a name of the token folder (HOME, IFS, PATH and the shell's own names too), would carry a read of the folder past a command that never names it. So every line must be
    NAME=value with an upper-case name that is not one of the shell's own, and a value that is one unquoted word of plain characters, or one quoted string with no quote, $, backtick
    or backslash in it; the value must not start with / ~ or a dot and must not hold afa, gmail, config, token, file: or ..; and the file must be small. Values are never printed."""
    try:
        if os.path.getsize(path) > 65536:
            return False
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except (OSError, ValueError):
        return False
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = _DOTENV_LINE.fullmatch(s)
        if not m or _DOTENV_NAME_REFUSED.fullmatch(m.group(1)):
            return False
        v = m.group(2)
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
            if re.search(r"[\"'$`\\\n]", v):
                return False
        elif not re.fullmatch(r"[A-Za-z0-9_@%+,=:./-]*", v):
            return False
        if v.startswith(("/", "~", ".")) or _DOTENV_VALUE_REFUSED.search(v):
            return False
        if re.search(r"[\[\]{}*?]", v):  # security review: curl expands {a,b} and [1-3] in a URL itself unless -g, so a value could spell file:// past the literal check
            return False
        if any(s.lower() not in ("http", "https") for s in re.findall(r"([A-Za-z][A-Za-z0-9+.-]*)://", v)):
            return False
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:(?!\d)", v) and not re.match(r"(?i)https?:", v):  # PR 509 hub review: a scheme-like start without // (file:/x) is not plain either
            return False
    return True


_CURL_FLAGS_OK = frozenset({"-s", "-S", "-sS", "-Ss", "-f", "-sf", "-fs", "-fsS", "-sSf", "-L", "-sL", "-sSL", "-sSLf", "-i", "-I", "-k", "-v", "-g", "-G", "-m", "--max-time", "--connect-timeout",
                            "-X", "-H", "--header", "-w", "--write-out", "-d", "--data", "--data-raw", "--json", "--silent", "--show-error", "--fail", "--location", "--head",
                            "--insecure", "--globoff", "--get", "-o", "--output"})


_CURL_VALUE_FLAGS = frozenset({"-m", "--max-time", "--connect-timeout", "-X", "-H", "--header", "-w", "--write-out", "-d", "--data", "--data-raw", "--json", "-o", "--output"})
_CURL_URL_START = re.compile(r"(?i)(?:https?://|\$(?:\w+|\{\w+\})/)")


_FOR_LIST = re.compile(r"(?<![\w-])(?:for|select)\s+[A-Za-z_]\w*\s+in\s+([^;\n]*?)\s*(?:;|\n|\bdo\b)")  # the words a for or select variable takes
# Other ways a variable gets a value the hook cannot see: set with words (set -- a b, set a b; set -a, set +a and set -o name are not), shift, eval, printf -v, a name
# reference (declare -n), and a for loop with no list (it takes the script's arguments). Second and third review of PR 511: a curl URL word that starts with a variable is
# not plain when one of them is in the command. read, mapfile and getopts are looked at by the names they set, where they stand.
_OTHER_BINDERS = re.compile(r"(?:^|[;&|(\n]|\b(?:do|then|else)\b)\s*(?:(?:shift|eval)(?![\w-])|set(?![\w-])(?![ \t]*(?:(?:[-+][A-Za-z]*o[ \t]+\w+|[-+][A-Za-z]+)[ \t]*)*(?:[;&|)\n]|$))"
                            r"|for[ \t]+[A-Za-z_]\w*[ \t]*(?:;|\n|do\b))|(?<![\w-])printf[ \t]+-v\b|(?<![\w-])(?:declare|local|typeset)(?![\w-])")  # fourth review: any declare, local or typeset (a name reference hides in any option word, quoted or joined), so no option parsing
_CURL_ASSIGN = re.compile(r"(?<![\w-])([A-Za-z_]\w*)(\+?)=((?:\"[^\"]*\"|'[^']*'|[^\s;&|\"'])*)")  # name=value or name+=value, the value a whole shell word (quoted pieces joined: 'fi'le:)
_READ_BINDERS = re.compile(r"(?<![\w-])(?:read|mapfile|readarray|getopts)(?![\w-])([^;&|\n]*)")


def _scheme_like_not_http(v):
    """True when v starts like a URL scheme (name:, not host:port) that is not http or https."""
    return bool(re.match(r"[A-Za-z][A-Za-z0-9+.-]*:(?!\d)", v)) and not re.match(r"(?i)https?:", v)


def _curl_plain(cmd):
    """True when every curl in cmd takes only flags from _CURL_FLAGS_OK (no -T, -K, -F, -b, --config, --cert and the like, which read a file) and no word of it holds @ (the
    curl @file form) or file:, and -o only to /dev/null. Review of the 4 Dec 2026 change: curl is on the safe-command list only in this shape."""
    globoff = False
    url_vars = set()  # the names of the variables a curl URL word starts with
    for seg in split_segments(cmd):
        if not re.search(r"(?<![\w.-])curl(?![\w-])", seg):
            continue
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return False
        if "curl" not in words:
            return False
        args = words[words.index("curl") + 1:]
        seg_globoff = any(a in ("-g", "--globoff") for a in args)
        globoff = globoff or seg_globoff
        if any(re.match(r"(?i)(?!https?:)[a-z][a-z0-9+.-]*://", a) for a in args):  # a scheme other than http or https (file, sftp, dict, ldap)
            return False
        for k, w in enumerate(args):
            if w.startswith("-") or (k and args[k - 1] in _CURL_VALUE_FLAGS):
                continue
            # PR 509 hub review: a URL word starts with a literal http:// or https:// (a scheme written in pieces, fil[e-e]:// or $A:///$C$D, never passes), or with one
            # variable and a slash ($U/api). What is checked about that variable's value: a sourced dotenv (_plain_dotenv), an assignment in this command and the word list of a
            # for or select list (all three below, read as bash reads the quotes). A value that a read, mapfile, getopts, set --, shift, eval, a for loop with no list or a
            # command substitution gives is not looked at, so with a URL word that starts with a variable the command is not plain when it holds one of them.
            # Curl expands {a,b} and [1-3] in a URL itself unless -g, so no such character is allowed in a URL word without it.
            if not _CURL_URL_START.match(w) or (not seg_globoff and re.search(r"[\[\]{}]", re.sub(r"^\$\{\w+\}", "", w))):
                return False
            if w.startswith("$"):
                url_vars.add(re.match(r"\$\{?(\w+)", w).group(1))
        for k, w in enumerate(args):
            if "@" in w or "file:" in w.lower():
                return False
            if w.startswith("-") and w not in _CURL_FLAGS_OK:
                return False
            if w in ("-o", "--output") and (k + 1 >= len(args) or args[k + 1] != "/dev/null"):
                return False
    if not globoff:  # curl expands {a,b} and [1-3] in a URL itself: a value assigned in this command with such a character could spell file:// past the literal check
        for m in _CURL_ASSIGN.finditer(cmd):
            if re.search(r"[\[\]{}]", m.group(3)):
                return False
    values = {}  # the value of each name assigned in this command (the last one, as bash reads the quotes)
    for m in _CURL_ASSIGN.finditer(cmd):  # a value that starts like a scheme must be http or https
        try:
            v = "".join(shlex.split(m.group(3), posix=True))  # the value as bash reads it: fi"le": is file:
        except ValueError:
            return False
        if _scheme_like_not_http(v):
            return False
        if m.group(2):  # name+=value joins pieces: a URL variable built that way is not read
            values.setdefault(m.group(1), []).append(None)
        else:
            values.setdefault(m.group(1), []).append(v)
    # Third review of PR 511: a URL variable's value must be a literal, or exactly one other variable ($V or ${V}, which is then held to the same rule), never a piece made
    # of expansions ($V$W, ${V}le:, ${V:=x}, $1, $@, $(..)): those can spell file: out of parts that each pass alone. Every name the check reaches is a URL variable.
    todo, seen = list(url_vars), set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        # Fourth review: a name that bash sets itself from text the hook cannot read ($_, REPLY, OPTARG, MAPFILE, BASH_REMATCH ...) is not a plain URL variable, whatever
        # the command assigns or loops over (a later assignment or for variable of that name does not clear it). Other unassigned names are environment variables, as before.
        if re.match(r"(?:BASH|COMP|READLINE)|(?:REPLY|MAPFILE|OPTARG|OPTIND|PIPESTATUS|FUNCNAME)$", n):
            return False  # a name bash sets itself: never a plain URL variable, whatever else the command assigns or loops over (fifth review: no exemption)
        if n.isdigit() or n == "_" or re.search(r"(?<![\w-])" + re.escape(n) + r"\+=|\$\{" + re.escape(n) + r"(?::?=|[:#%/^,@*!\[])", cmd):
            return False  # a positional parameter, an append, or an expansion that assigns or edits the variable
        for v in values.get(n, ()):
            if v is None:
                return False
            if re.search(r"\$|`", v):
                one = re.fullmatch(r"\$(\w+)|\$\{(\w+)\}", v)
                if not one:
                    return False
                todo.append(one.group(1) or one.group(2))
    url_vars = seen
    for m in _FOR_LIST.finditer(cmd):  # review of PR 509: a for loop's variable takes each word of its list, so each word is held to the same rule as an assigned value
        try:
            list_words = shlex.split(re.sub(r"\{\d+\.\.\d+\}", " ", m.group(1)), posix=True)
        except ValueError:
            return False
        for v in list_words:  # an expansion in the list ($X, `cmd`) is a value the hook cannot see
            if re.search(r"[\[\]{}$`]", v) or _scheme_like_not_http(v):
                return False
    if url_vars and (_OTHER_BINDERS.search(cmd) or any(n in re.findall(r"\w+", b.group(1)) for b in _READ_BINDERS.finditer(cmd) for n in url_vars)):
        return False
    return True


_LANE_MESSAGE = re.compile(r"(?P<w>[^\s\"'`$\\;&|()<>]+)(?P<mid>\s+--send\s+[\w.-]+\s+)\"(?P<msg>(?:[^\"\\$`]|\\[\s\S])*)\"")


def _without_lane_messages(cmd):
    """7 Dec 2026, hub refusal 9da78c21 (a review message sent with lane.sh --send, plain text with the words tmux and read and a \\$ in it): cmd with the double-quoted message of
    each installed `lane.sh --send NAME "text"` turned into an empty string, or cmd itself, unchanged, whenever that cannot be done with certainty. The message is typed into another
    session's window and no shell here reads it as code, but only when nothing else could read it again or hide a quote around it (blind review, 7 Dec: eval, watch and bash -c read
    a string twice, and a match that starts inside a single-quoted word is no message). So all of these must hold, else nothing is emptied: every match starts its own simple command
    (the start of the text, or right after a newline, ; & or |); its command word is the installed lane.sh (_is_installed_lane_word); the message holds no unescaped $ or backtick
    (the pattern); and the text left over, messages emptied, holds no quote, backslash, $, backtick, # or heredoc, and none of the words that run a string (_RUNS_STRING)."""
    matches = list(_LANE_MESSAGE.finditer(cmd))
    if not matches:
        return cmd
    for m in matches:
        if not re.search(r"(?:^|[\n;&|])[ \t]*\Z", cmd[:m.start("w")]):
            return cmd
    # the splitter cuts 2>&1 at its &, which the home-folder check reads as a command named 1, so a plain descriptor redirect is left out of the text it reads
    emptied = re.sub(r"[0-9]*>&[0-9-]+", " ", _LANE_MESSAGE.sub(lambda m: m.group("w") + m.group("mid") + '""', cmd))
    rest = emptied.replace('""', " ")
    if re.search(r"['\"`\\$#]|<<", rest) or _RUNS_STRING.search(rest):
        return cmd
    if not all(_is_installed_lane_word(m.group("w"), emptied) for m in matches):
        return cmd
    return _LANE_MESSAGE.sub(lambda m: m.group("w") + m.group("mid") + '""', cmd)


def _runs_string(cmd):
    """True when cmd holds a word that bash reads a quoted string with as code (_RUNS_STRING), not counting a dot or source of one plain existing dotenv file."""
    if not _RUNS_STRING.search(cmd):
        return False
    sources = list(_ENV_SOURCE.finditer(cmd))
    if not sources:
        return True
    names = {os.path.basename(m.group(1)) for m in sources}

    def _plain_target(m):  # a redirect or tee target that is one plain word whose name cannot be a dotenv file or one of the sourced files: no write to the file that was sourced
        t = os.path.basename(m.group("t"))
        return " " if t and t not in names and not _ENV_NAME.fullmatch(t) else m.group(0)
    text = re.sub(r"[0-9]*>&[0-9-]+", " ", cmd)
    text = _REDIRECT_TARGET.sub(_plain_target, text)
    text = _TEE_TARGETS.sub(lambda m: " " if all(_plain_target(re.match(r"(?P<t>.*)", t)) == " " for t in m.group("t").split()) else m.group(0), text)
    if _WRITES_FILE.search(text):
        return True
    for m in sources:
        path = os.path.realpath(os.path.expanduser(m.group(1)))
        if (not _ENV_NAME.fullmatch(os.path.basename(m.group(1))) or not os.path.isfile(path) or path.startswith(("/dev/", "/proc/", "/sys/"))
                or not _plain_dotenv(path)):
            return True
    rest = _ENV_SOURCE.sub(" ", cmd)
    for _ in range(3):  # uniq -c, grep -c, sort -c, wc -c, head -c, tail -c, cut -c, ls -c, tr -c count or select; they run no string (the -c of bash -c is a shell name's own flag)
        rest = _COUNT_FLAG.sub(r"\1", rest)
    return bool(_RUNS_STRING.search(rest))


_ASSIGN_START = re.compile(r"[A-Za-z_]\w*=(?!\()")  # name=value (not name+=value, not an array name=(..))
_STATEMENT_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "time", "{"}
# Tools that are on the list but take a command or a script to run. timeout runs the word after its duration: that word must be on the list too. A sed e command or
# s///e flag runs the pattern space. git runs a string after rebase -x / --exec, filter-branch, bisect run, submodule foreach, a worktree hook or a -c alias, and gh runs
# a shell alias or extension: those words leave every $ unprotected. (A git or gh alias defined in a config file outside the command text cannot be seen at all.)
_TOOL_RUNS_CODE = re.compile(r"(?<![\w.-])git(?![\w-])[^;&|\n]*?(?<![\w-])(?:rebase|filter-branch|bisect|submodule|difftool|mergetool|--exec|--upload-pack|--receive-pack|--ssh-command|-x)(?![\w-])"
                             r"|(?<![\w.-])git(?![\w-])[^;&|\n]*?(?<![\w-])(?:config|alias|-O|--open-files-in-pager)(?![\w-])"
                             r"|(?<![\w])(?:GIT_[A-Z_]+|PAGER|EDITOR|VISUAL|LESSOPEN)="
                             r"|(?<![\w.-])gh(?![\w-])[^;&|\n]*?(?<![\w-])(?:alias|extension)(?![\w-])")
_TIMEOUT_RUNS_OTHER = re.compile(r"(?<![\w.-])timeout(?![\w-])(?!\s+(?:-{1,2}[\w=.-]+\s+)*[\d.]+[smhd]?\s+(?:cd|ls|pwd|echo|cat|head|tail|wc|sort|uniq|cut|tr|grep|egrep|fgrep|find|git|gh|docker|python3?|cp|mv|rm|mkdir|touch|diff|cmp|stat|du|df|jq|tee|chmod|ln|sleep|date|true|false|curl)(?=[\s;&|)]|$))")
_SED = re.compile(r"(?<![\w.-])sed(?![\w-])")
_SED_RUNS = re.compile(r"(?<![\w.-])s([^\w\s\\])(?:\\.|(?!\1).)*\1(?:\\.|(?!\1).)*\1[a-zA-Z]*e"
                       r"|(?<![\w-])[\d$,!]*e(?![\w-])|(?<![\w-])(?:-[a-zA-Z]*f|--file|--expression)(?![\w-])")  # any bare e (a command, a flag after !, /pattern/e) or a script file: fail closed
_SAFE_COMMANDS = frozenset({
    "cd", "ls", "pwd", "echo", "cat", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "grep", "egrep", "fgrep", "sed", "find", "git", "gh", "docker", "timeout",
    "cp", "mv", "rm", "mkdir", "touch", "test", "true", "false", "read", "sleep", "date", "python", "python3", "diff", "cmp", "stat", "basename", "dirname", "du", "df",
    "for", "done", "fi", "esac", "}", ":", "exit", "return", "break", "continue", "shift", "local", "unset", "wait", "jq", "tee", "chmod", "ln", "readlink", "realpath", "declare", "export", "typeset", "function",
    # 4 Dec 2026 (coop-mine row): curl takes a quoted URL as text and runs no shell; set -a / set +a only change what the shell exports (set -o and the like change no word it reads)
    "curl", "set"})
_DOLLAR_EXPANSION = re.compile(r"\$(?=[\w{@*#?!$-])")


def _protected_expansions(cmd):
    """cmd with each $ that bash never splits or globs written as \\x01: a $name or ${..} inside double quotes, and one in the value of an assignment that stands
    in command position (x=$y, x=${y#z}, x=$HOME/a$b; not declare, export, local, not an array, not an argument such as echo x=$y). A $( ) inside double quotes has
    its $ written as \\x02. None when the text holds something the reading does not place with certainty (see _PROTECT_BAIL), a quote or a $( ) inside ${..}, or an
    unclosed quote or bracket."""
    reading = _quote_reading(cmd)
    return reading[0] if reading else None


# An echo whose double-quoted text holds | ; & ( ) { } or a newline prints them: they start no command. The text used to look for a command word that could stand in
# for shopt (OPTION_SETTER) has them written as _ inside the double quotes of a top-level echo, unless the command could run what echo prints: a shell, an interpreter,
# eval, source, xargs (_feeds_shell), a function, an alias or a changed command name (NAME_SHADOW, _echo_shadowed), or text bash reads as code (a let, an
# arithmetic command, a [[ ]] test, mapfile, declare). The words of every other command, and of every $( ) inside the quotes, are read as before.
_ECHO_TEXT_BAIL = re.compile(r"(?<![\w.-])(?:alias|unalias|function|command|builtin|enable|hash|exec|set|trap|mapfile|readarray|let|declare|typeset|printf)(?![\w-])|\(\(|\[\[")


def _neutral_echo_text(cmd):
    """cmd with the operator characters inside the double quotes of a top-level echo written as _ (see above), or None when that is not safe to say."""
    reading = _quote_reading(cmd)
    if reading is None or reading[1] == cmd:
        return None
    neutral = reading[1]
    if _feeds_shell(neutral) or _echo_shadowed(neutral) or NAME_SHADOW.search(neutral) or _ECHO_TEXT_BAIL.search(neutral):
        return None
    return neutral


def _quote_reading(cmd):
    """(protected, neutral) for _protected_expansions and _neutral_echo_text, or None. Both keep the length of cmd."""
    if _PROTECT_BAIL.search(cmd) or _runs_string(cmd):
        return None
    env_sourced = bool(_ENV_SOURCE.search(cmd))  # _runs_string has checked that every dot or source word of the text is a plain dotenv file (the 4 Dec 2026 coop-mine row)
    n = len(cmd)
    out = list(cmd)
    neut = list(cmd)

    def brace_end(i):  # i is at "${": the index after the matching }, or None when the span holds a quote, a backslash, $( ) or no close
        depth, j = 0, i
        while j < n:
            c = cmd[j]
            if c in "'\"\\`" or cmd.startswith("$(", j):
                return None
            if c == "{" and j and cmd[j - 1] == "$":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        return None

    def protect(a, b):
        for k in range(a, b):
            if out[k] == "$" and _DOLLAR_EXPANSION.match(cmd, k):
                out[k] = "\x01"

    def scan_double(i, echo):  # i is after the opening quote; the index after the closing one, or None. echo: the quoted text is an argument of a top-level echo
        while i < n:
            c = cmd[i]
            if c == '"':
                return i + 1
            if c == "\\":
                i += 2
            elif cmd.startswith("$(", i):
                out[i] = "\x02"  # a quoted $( ) is one word that is never split or globbed; the commands inside it are read as their own words
                i = scan(i + 2, True)
                if i is None:
                    return None
            elif cmd.startswith("${", i):
                j = brace_end(i)
                if j is None:
                    return None
                protect(i, j)
                i = j
            else:
                protect(i, i + 1)
                if echo and c in ";&|(){}\n":
                    neut[i] = "_"
                i += 1
        return None

    commands = []  # one flag per command word read: True when it is a plain word on the short list or a function defined earlier in the text, else False
    defined = set()  # names the text defines as functions so far, read from name() or function name in command position, never from quoted text

    def scan(i, nested):
        depth = 0
        at_start = True  # the next word stands where a command or an assignment can
        cmd_word = None  # the plain text of the command word of this simple command, once read
        args_seen = False  # a word after the command word has been read
        fn_keyword = False  # the command word was function: the next plain word is a function name
        block = 0  # open if / while / until / for / select / case / { words: a function defined inside one is defined only when that code runs
        cond = False  # after && || | & up to the next ; or newline: the command may not run
        word, assign, in_word, redir = "", False, False, False

        def top_level():
            return not nested and depth == 0 and block == 0 and not cond

        def end_word():
            nonlocal at_start, cmd_word, word, assign, in_word, redir, args_seen, fn_keyword, block
            if in_word and at_start and not assign and not redir:
                if word in ("if", "while", "until", "for", "select", "case", "{"):
                    block += 1
                elif word in ("fi", "done", "esac", "}"):
                    block = max(0, block - 1)
            if in_word and at_start and not assign and not redir and word not in _STATEMENT_KEYWORDS:
                at_start = False
                cmd_word = word if re.fullmatch(r"[\w.:}-]+", word) else ""
                commands.append(bool(cmd_word) and cmd_word in _SAFE_COMMANDS or cmd_word in defined and bool(cmd_word) or env_sourced and cmd_word in (".", "source"))
                fn_keyword = cmd_word == "function"
            elif in_word and not at_start and not redir and cmd_word is not None:
                if fn_keyword and not args_seen and re.fullmatch(r"[\w.-]+", word) and top_level():
                    defined.add(word)
                if fn_keyword and word == "{":
                    block += 1
                args_seen = True
            if in_word:
                redir = False
            word, assign, in_word = "", False, False

        while i < n:
            ch = cmd[i]
            if ch in " \t":
                end_word()
                i += 1
            elif ch in ";&|\n":
                end_word()
                at_start, cmd_word, args_seen, fn_keyword = True, None, False, False
                cond = ch in "&|"  # && || | & make the next command conditional; ; and a newline end that
                i += 1
            elif ch in "<>":  # a redirect ends the word, and its target is a word of its own that bash globs: never an assignment (x=1<$d/$p)
                end_word()
                redir = True
                i += 1
            elif ch == "(":
                first = word if in_word and at_start and not assign and not redir else cmd_word if not in_word and not args_seen else None
                end_word()
                if first and re.fullmatch(r"[\w.-]+", first) and re.match(r"\(\s*\)", cmd[i:]) and commands and first not in _STATEMENT_KEYWORDS and top_level():
                    defined.add(first)  # name() or name (): a function definition run unconditionally at the top; the word just read is that function, read from the text and not from quoted words
                    commands[-1] = True
                depth += 1
                at_start, cmd_word, args_seen, fn_keyword = True, None, False, False
                i += 1
            elif ch == ")":
                end_word()
                if depth == 0:
                    return i + 1 if nested else None
                depth -= 1
                at_start, cmd_word, args_seen, fn_keyword = True, None, False, False
                i += 1
            elif ch == "\\":
                if i + 1 >= n:
                    return None
                in_word, word = True, word + "\\"
                i += 2
            elif ch == "'":
                j = cmd.find("'", i + 1)
                if j < 0:
                    return None
                in_word, word = True, word + "'"
                i = j + 1
            elif ch == '"':
                in_word, word = True, word + '"'
                i = scan_double(i + 1, not at_start and cmd_word == "echo" and not nested and depth == 0)
                if i is None:
                    return None
            elif cmd.startswith("$(", i):
                in_word, word = True, word + "$"
                i = scan(i + 2, True)
                if i is None:
                    return None
            elif cmd.startswith("${", i):
                j = brace_end(i)
                if j is None:
                    return None
                if assign:
                    protect(i, j)
                in_word, word = True, word + "$"
                i = j
            else:
                if not in_word:
                    assign = at_start and not redir and bool(_ASSIGN_START.match(cmd, i))
                elif ch == "$" and assign:
                    protect(i, i + 1)
                in_word, word = True, word + ch
                i += 1
        end_word()
        return None if nested or depth else i

    if scan(0, False) is None:
        return None
    # automated review of PR 317, fail closed: a quoted $ is read as safe from a glob only when every command in the text is a plain word on a short list of tools that
    # never read a string they are handed as shell code, or a function the text defines itself (name() or function name); any other word (a variable, a path, an
    # interpreter, a wrapper, a shell, a tool not named here) leaves every $ unprotected and the neutral echo text unchanged, as before
    if ((defined and re.search(r"(?<![\w.-])unset(?![\w-])", cmd)) or not all(commands) or _TOOL_RUNS_CODE.search(cmd) or _TIMEOUT_RUNS_OTHER.search(cmd) or (_SED.search(cmd) and _SED_RUNS.search(cmd))
            or (re.search(r"(?<![\w.-])curl(?![\w-])", cmd) and not _curl_plain(cmd))):  # curl reads a file for @name, -T, -K, -F, -b and the like (review of the 4 Dec 2026 change)
        return None
    protected, neutral = "".join(out), "".join(neut)
    return (protected, neutral) if len(protected) == n == len(neutral) else None


_PREFIX_VALUE = r"""(?:[\w./:@%+,=-]|\$\w+|\$\{\w+\})+|"(?:[\w./:@%+,=-]|\$\w+|\$\{\w+\})*"|'[\w./:@%+,=-]*'"""
_PREFIX_ASSIGNMENTS = re.compile(r"[ \t]*((?:[A-Za-z_]\w*=(?:" + _PREFIX_VALUE + r")[ \t]+)+)(?=[A-Za-z_./])")


def _prefix_assignment_words(cmd):
    """Hub case 9 (30 Nov 2026): the assignments that stand in front of a command (PATH=$S/fake:$PATH TMPDIR=$S/rt bash t.sh), as the words the glob check reads them
    (quotes and backslashes taken out), counted per spelling. Bash expands such a value once and never splits it or globs it, whatever the $ holds, so the word is no
    glob word, and a cd or an option that is named or possible changes nothing about it. Only values made of plain characters and $name / ${name} (bare or in quotes) are
    taken, only at the start of a statement (split_segments reads the quotes), and a spelling that also appears anywhere else in the text is not skipped by the
    caller (it may be an argument: echo A=$b splits)."""
    found = {}
    cmd = cmd.replace("\\\n", "")  # bash joins a continued row before it reads words; a row split in two here would start a "statement" in the middle of one
    # fail closed (security review of the case 9 change): outside single quotes, a form that holds ; or & without splitting anything, or a & that is no separator
    # (a [[ ]] test, ${..} $(..) and backtick spans, >& <& &>), is a place where split_segments and bash can disagree about where a statement starts; no word is skipped
    unquoted, q, i = [], None, 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == "\\" and i + 1 < len(cmd) and q != "'":
            unquoted.append(cmd[i:i + 2])
            i += 2
            continue
        if q == "'":
            if ch == "'":
                q = None
        elif q == '"':
            unquoted.append(ch)
            if ch == '"':
                q = None
        elif ch in "'\"":
            q = ch
            if ch == '"':
                unquoted.append(ch)
        else:
            unquoted.append(ch)
        i += 1
    if q or re.search(r"\[\[|\$\(|`|[<>]&(?!(?:\d+|-)(?![\w.$/~-]))|&>|\$\{[^}]*[;&|\n]|\$\{[^}]*\Z", "".join(unquoted)):
        return found
    for seg in split_segments(cmd):
        m = _PREFIX_ASSIGNMENTS.match(seg)
        if m:
            for word in re.sub(r"[\"'\\]", "", m.group(1)).split():
                found[word] = found.get(word, 0) + 1
    return found


_PLAIN_PARAM = re.compile(r"\$\{\w+(?::?[-=+?][^{}$*?\[\]()!@+\\`]*)?\}")  # ${name} and ${name:-text} (also := :+ :? and the forms without the colon) whose text holds no glob character, bracket, paren or $
_PARAM_TRIM = re.compile(r"\$\{(\w+)(?:##?|%%?)[^{}$]*\}")  # ${name#pat} ${name##pat} ${name%pat} ${name%%pat}: a pattern with no $, no brace, no quote (quotes are already taken out)


# Gap 5 (review-399, 2 Dec 2026): an option name built at run time and set through arithmetic. bash evaluates the text of an arithmetic context (( )), $(( )), $[ ],
# let, an array subscript, a ${v:off} offset, an integer variable (declare -i) and the operands of -eq -ne -lt -gt -le -ge inside [[ ]], and an assignment there
# sets a variable by name: a=GLOB b=IGNORE; x=$a$b=1; : $(( $x )) sets GLOBIGNORE with no option name in the text. So an arithmetic context that refers to a
# variable which the same text gave a value that is not a plain number (or to a ${..} with an operator, a positional parameter) names a glob option the way
# BUILT_NAME does. What a command substitution prints is read only when the command is echo or printf given a word with a $, an = or a + (it prints this text's own pieces:
# x=$(printf %s%s=1 GLOB IGNORE)); what a file or another program prints is a class of its own, NOT covered here (filed, not read). A variable the text never assigns is
# the process environment's (a call does not keep a shell from the call before it) and counts as plain; so do loop counters over numbers and values that are numbers or arithmetic results.
_ARITH_SPAN = r"\$\(\((?:[^()]|\([^()]*\))*\)\)"  # $(( .. )) with one level of parentheses inside
_NUMBER_VALUE = re.compile(r"-?\d+|" + _ARITH_SPAN + r"|\$\{#[\w@*\[\]]+\}")
_DEFAULT_NUMBER = re.compile(r"\$\{([A-Za-z_]\w*):?[-=]-?\d+\}")  # ${n:-0}: a number only while n itself holds none of this text's pieces
_SUBST_SPAN = r"\$\((?!\()(?:[^()]|\([^()]*\))*\)|`[^`]*`"  # one $( .. ) or backtick span (an arithmetic $(( )) is no such span)


def _prints_own_text(span):
    """True for a command substitution that runs echo, printf, builtin, command, eval or exec, or holds a here-document or here-string: what it prints is built from this
    text's own pieces. An echo or printf of a bare number (n=$(cat f || echo 0)) prints none."""
    rest = re.sub(r"\b(?:echo|printf)[ \t]+(?:-\w+[ \t]+)*-?\d+(?=[ \t]*(?:[)`;&|]|$))", "", span)
    return bool(re.search(r"\b(?:echo|printf|builtin|command|eval|exec)\b|<<", rest))


# the commands a substitution may run and still stand for a number or a file's text: none of them joins its own arguments into a new word (basename, dirname, paste, awk, sed, a
# language runtime, a shell and the like are left out, so what they print is read as this text's own pieces)
_READER_COMMANDS = frozenset("cat wc nproc uptime free sort uniq head tail cut tr grep egrep fgrep comm test true false pgrep".split())  # print what a file or a stream holds, never their own arguments
_ARGUMENT_PRINTING_COMMANDS = frozenset("date seq id stat du ls find git docker ps df cmp diff".split())  # a format, a name or a path in their arguments can come back in what they print (date +$a$b, stat -c $f, find -printf $f)
_NUMBER_COMMANDS = _READER_COMMANDS | _ARGUMENT_PRINTING_COMMANDS
_NOT_NUMBER_WORDS = r"(?<![\w-])(?:run|exec|compose|alias|sh|bash|dash|zsh|awk|gawk|sed|perl|python\d*|node|ruby|php|xargs|env|paste|basename|dirname|rev|fold|expr|eval|source)(?![\w-])|-exec\b"


_STDIN_READERS = frozenset("cat wc sort uniq head tail cut tr grep egrep fgrep comm".split())


_STDIN_NAME = r"(?:-|/dev/stdin|/dev/fd/\d+|/proc/(?:self|\d+)/fd/\d+)"  # a descriptor number only: /dev/fd/../../x climbs out of the folder and names a file
_VALUE_OPTIONS = frozenset("-d -t -f -k -n -c -e -m -s -A -B -C".split())  # options that take the next word as their value (it is no file)
_SAFE_VALUE_OPTIONS = frozenset("-n -c -m -k -f -e -A -B -C".split())  # a $ word after one of these is a number or a pattern, which no reader prints back


def _reads_a_file(cmd_word, args, seg):
    """True when a reader names a real file to read: a < redirect from a path that is not the standard input, or an operand with a / in it (a path) that is not the standard input,
    not the value of an option and, for grep, not its pattern. tr reads only the standard input. Conservative: a bare word may be a pattern, a number or a set."""
    if re.search(r"(?<![<>])<(?![<(&])[ \t]*(?!" + _STDIN_NAME + r"(?:\s|$))\S", seg):
        return True
    if cmd_word == "tr":
        return False
    prev, skip_pattern = "", cmd_word in ("grep", "egrep", "fgrep")
    for a in args:
        if a.startswith("-") or prev in _VALUE_OPTIONS:
            prev = a
            continue
        prev = a
        if skip_pattern:
            skip_pattern = False
            continue
        if "/" in a and not re.fullmatch(_STDIN_NAME, a):
            return True
    return False


def _reader_prints_arguments(cmd_word, args):
    """True when a reader's arguments can print a piece of this text: an = or a backtick anywhere (--output-delimiter=, --label=), any $ in tr's arguments (its sets are what it
    prints), a $ in an option word (-d$x) or in the word after an option that is not a numeric or pattern one (-d X, -t X, --label X), or one of the options that print or read their own text."""
    if re.search(r"[=`]", " ".join(args)) or (cmd_word == "tr" and any("$" in a for a in args)):
        return True
    prev = ""
    for a in args:
        if "$" in a and (a.startswith("-") or (prev.startswith("-") and prev not in _SAFE_VALUE_OPTIONS)):
            return True
        prev = a
    return any(re.match(r"--(?:output-delimiter|label|files0-from|separator)", a) for a in args)


def _span_mode(t):
    """(fed, hostile) for the text t: fed when it can fill a standard input (a here-string or here-document, a process substitution, a pipe); hostile when it changes what
    a command word means (PATH set, a function, an alias or a command hash), so no substitution is read as a number there."""
    fed = "<<" in t or "<(" in t or bool(re.search(r"(?<!\|)\|(?!\|)", t))
    # a PATH (or BASH_ENV, ENV) that is set as a statement of its own, or exported, outlives the next command; one in front of a command (PATH=$d:$PATH make test) lasts for that command
    standing = r"(?:^|[;&|\n({])[ \t]*(?:(?:export|declare|typeset|local)[ \t]+(?:-\w+[ \t]+)*)?(?:PATH|BASH_ENV|ENV)\+?=\S*?[ \t]*(?:[;&|\n)}]|$)"
    hostile = bool(re.search(standing, t) or re.search(r"(?<![\w.-])export[ \t]+(?:-\w+[ \t]+)*(?:PATH|BASH_ENV|ENV)\b", t)
                   or re.search(r"(?<![\w.-])(?:alias|function|hash|enable)\b", t) or FUNCTION_DEFINITION.search(t))
    return fed, hostile


def _numeric_substitution(span, mode=(False, False)):
    """True for one command substitution (or backtick span) whose commands are all on the allowlist above: a pipeline or list of them, their own redirects, and an echo or
    printf of a bare number. Any other command (and any word that runs a program or a shell) makes the span read as printing this text's own pieces."""
    fed, hostile = mode
    if hostile or _prints_own_text(span):  # (hostile: the text changes what a command word means, see _span_mode)
        return False
    body = span[2:-1] if span.startswith("$(") else span[1:-1]
    body = re.sub(r"\b(?:echo|printf)[ \t]+(?:-\w+[ \t]+)*-?\d+(?=[ \t]*(?:[)`;&|]|$))", "", body)
    if re.search(_NOT_NUMBER_WORDS, body) or re.search(_SUBST_SPAN, body) or "(" in body or "{" in body:
        return False
    pieces = [(i == 0, seg) for lst in re.split(r"\|\||&&|[;&\n]", body) for i, seg in enumerate(lst.split("|"))]  # (first in its pipeline, command)
    for first, seg in pieces:
        for w in re.findall(r"[^\s<>]*/(?:dev|proc)/[^\s<>]*", seg):  # a /dev or /proc path may name the standard input in many spellings; only the plain ones are read, any other is unclear and refused
            if re.search(r"//|/\./|\.\.|thread-self|/task/", w) or ("/fd/" in w and not re.fullmatch(_STDIN_NAME, w)):  # /dev/fd/../../x, /dev/./fd/0, //dev//fd/0, /proc/thread-self/fd/0, /proc/self/task/N/fd/0
                return False
        words = seg.split()
        while words and (re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]) or words[0] in ("!", "time", "timeout") or re.fullmatch(r"-?\d+[smhd]?", words[0])):
            if re.match(r"(?:PATH|BASH_ENV|ENV)\+?=", words[0]):  # PATH=/tmp date runs the date that /tmp holds
                return False
            words.pop(0)
        while words and re.fullmatch(r"[0-9]*[<>]+(?:&[0-9-]*)?\S*", words[0]):  # a redirect first (<f, 2>x, 0<f, 2>&1, or a bare < or > with its target as the next word) is no command word
            bare = re.fullmatch(r"[0-9]*[<>]+", words[0]) is not None
            words.pop(0)
            if bare and words:
                words.pop(0)
        if not words:
            continue
        cmd_word = words[0]  # a bare word only: ./date, /tmp/date and a date found through a PATH the text set are not the program the list means
        if cmd_word not in _NUMBER_COMMANDS:
            return False
        args = words[1:]
        if cmd_word in _ARGUMENT_PRINTING_COMMANDS and (re.search(r"[$`=]", " ".join(args)) or any(re.fullmatch(r"-{1,2}(?:f?printf|fprint\w*|format|pretty|template)", a) for a in args)):
            return False  # such a command echoes its arguments, so a piece of this text there comes back as text; a format option decodes escapes (stat --printf, find -printf, git %x47)
        if cmd_word in _READER_COMMANDS and _reader_prints_arguments(cmd_word, args):
            return False
        if fed and first and cmd_word in _STDIN_READERS and not _reads_a_file(cmd_word, args, seg):
            return False  # it reads the standard input, which this text fills with a pipe, a here-string or a here-document written outside the span
    return True


def _one_substitution(value, mode=(False, False)):
    """True for a value that is wholly one command substitution (or backtick span) of commands that print a number or a file's text (see _numeric_substitution): what such a
    program prints is not made of this text's pieces."""
    return bool(re.fullmatch(_SUBST_SPAN, value)) and _numeric_substitution(value, mode)


_VALUE_WORD = r"(?:" + _ARITH_SPAN + r"|" + _SUBST_SPAN + r"|\$(?!\()|[^\s;&|)`$])*"  # the text after NAME=: spans that hold blanks stay whole, a ) outside a span ends it
# over this many characters or openers the reading below is not attempted: it refuses (every opener is scanned to the end of the text, so the cost is the square)
_ARITH_MAX_CHARS, _ARITH_MAX_OPENERS = 20000, 60
_CALLER_FILLED_NAMES = {"_", "REPLY", "MAPFILE", "OPTARG", "BASH_REMATCH"}  # variables bash fills from words of this text with no NAME= in it (the last argument, read, mapfile, getopts, =~)


def _non_number_names(t):
    """The names t gives a value that is not a plain number: NAME=value, NAME+=value, NAME[i]=value, for NAME in words, and the names printf -v fills. t is the text
    with its quotes removed. A value that is wholly one command substitution or backtick span (n=$(cat f)) is left out: the text such a command prints is not in this
    text (a value with text after the span, x=$(echo 1)GLOB, is not; nor is a span of echo or printf that is given a $ word, an = or a +). Also the names bash fills from the
    words of this text with no NAME= in it: $_, REPLY, MAPFILE, OPTARG, BASH_REMATCH, ${x:=..}, the names of read and mapfile when the text has a here-string, and the name of
    a for with no in."""
    names = set(_CALLER_FILLED_NAMES)
    mode = _span_mode(t)
    for m in re.finditer(r"\$\{([A-Za-z_]\w*):?=", t):
        names.add(m.group(1))
    for m in re.finditer(r"(?<![\w.-])for[ \t]+([A-Za-z_]\w*)[ \t]*(?:;|\n)[ \t]*do\b", t):
        names.add(m.group(1))
    assigned = []
    for m in re.finditer(r"(?<![\w.$-])([A-Za-z_]\w*)(?:\[[^\]]*\])?\+?=(?!=)(" + _VALUE_WORD + ")", t):
        value = m.group(2)
        if t.startswith("(", m.start(2)):
            # an array literal: its elements are file names or words of their own; one with a $, a backtick or an = holds this text's pieces
            close = t.find(")", m.start(2))
            value = "(" if re.search(r"[$`=]", t[m.start(2):close if close >= 0 else len(t)]) else "0"
        assigned.append((m.group(1), value))
    for name, value in assigned:
        if not _NUMBER_VALUE.fullmatch(value) and not _DEFAULT_NUMBER.fullmatch(value) and not _one_substitution(value, mode):
            names.add(name)
    # n=${y:-0} is a number only while y holds none of this text's pieces (a name that is a number or a parameter, ${1:-0}, is not): repeat until no more names join
    grew = True
    while grew:
        grew = False
        for name, value in assigned:
            d = _DEFAULT_NUMBER.fullmatch(value)
            if d and name not in names and (d.group(1) in names):
                names.add(name)
                grew = True
    # the indices of an array (${!arr[@]}) are numbers, unless the text declares an associative array (its keys are words)
    index_list = r"-?\d+|\{-?\d+\.\.-?\d+(?:\.\.\d+)?\}|\$\(seq(?:[ \t]+-?\d+)+\)"
    if "${!" in t and not re.search(r"\b(?:declare|typeset|local)[ \t]+-[a-zA-Z]*A", t):
        index_list += r"|\$\{![\w]+\[[@*]\]\}"
    for m in re.finditer(r"(?<![\w.-])(?:for|select)[ \t]+([A-Za-z_]\w*)[ \t]+in[ \t]+([^;\n]*)", t):
        if not all(re.fullmatch(index_list, w) for w in m.group(2).split()):
            names.add(m.group(1))
    for m in re.finditer(r"(?<![\w.-])printf[ \t]+-v\b([^;&|\n]*)", t):
        names.update(re.findall(r"[A-Za-z_]\w*", m.group(1)))
    # read, mapfile and readarray take the text of this very command when it holds a here-string or a here-document, a process substitution, or an echo or printf piped in:
    # their names count then (an input that is a file or another program's output is the class left open)
    if mode[0]:
        for m in re.finditer(r"(?<![\w.-])(?:read|mapfile|readarray)\b([^;&|\n<]*)", t):
            names.update(w for w in re.findall(r"(?<![\w-])[A-Za-z_]\w*", m.group(1)))
    return names


def _arith_contexts(t, mode=(False, False)):
    """The texts bash reads as arithmetic in t: (( )) and $(( )) to the matching )), $[ ] to its ], let to the end of the command, an array subscript, a ${v:off}
    offset, and a [[ .. ]] that has a numeric comparison operator. Each is cut from t on its own; a nest inside another is also read inside the outer one."""
    out = []
    for m in re.finditer(r"\(\(", t):
        depth, k = 2, m.end()
        while k < len(t) and depth > 0:
            depth += {"(": 1, ")": -1}.get(t[k], 0)
            k += 1
        out.append(t[m.end():k])
    for m in re.finditer(r"\$\[", t):
        depth, k = 1, m.end()
        while k < len(t) and depth > 0:
            depth += {"[": 1, "]": -1}.get(t[k], 0)
            k += 1
        out.append(t[m.end():k])
    out += [m.group(1) for m in re.finditer(r"(?<![\w.-])let\b([^;&|\n]*)", t)]
    def balanced(start, opener, closer):  # the text from start to the closer that matches the opener before it (to the end of t when none does)
        depth, k = 1, start
        while k < len(t) and depth > 0:
            depth += 1 if t[k] == opener else -1 if t[k] == closer else 0
            k += 1
        return t[start:k]
    for m in re.finditer(r"(?<=[\w}(])\[", t):  # an array subscript, with a nested [ ] or ${..} inside it read whole
        # Hub refusal 22 (4 Dec 2026, a sha256 compare of the live hooks): the `[` right after a `(` that does not close an assignment (z=( , z+=( ) is the test command
        # at the start of a command, $([ "$a" = "$b" ] && echo MATCH), ( [ .. ] ), <( [ .. ] ): it is followed by a space, takes its words as text and never evaluates them
        # as arithmetic, except -v, which evaluates the subscript of the name it is given: a test with a -v word anywhere in its brackets keeps the reading (blind review:
        # [ ! -v $n ] and [ x -a -v $n ] are not found by the -v pattern below, which wants -v right after the opener). The compound assignment's own [idx]=value is found by the next loop
        if (m.start() > 0 and t[m.start() - 1] == "(" and not t[:m.start() - 1].endswith("=") and t[m.end():m.end() + 1] in (" ", "\t")
                and not re.search(r"(?<!\S)-v(?!\S)", balanced(m.end(), "[", "]"))):
            continue
        out.append(balanced(m.end(), "[", "]"))
    for m in re.finditer(r"(?<=[(\s])\[(?=[^\]\[]*\]=)", t):  # a subscript in a compound assignment: z=( [$x]=0 )
        out.append(balanced(m.end(), "[", "]"))
    for m in re.finditer(r"\$\{(?:!?\w+(?:\[[^\]]*\])?|[@*]):(?![-=+?])", t):  # ${v:off}, ${v[0]:off}, ${@:off}, ${v[@]:off}, ${!v:off}; a nested ${..} inside the offset is read whole
        out.append(balanced(m.end(), "{", "}"))
    # the two operands of a numeric comparison inside [[ ]] (a command substitution there prints text this one does not hold, so it stands for a number)
    for m in re.finditer(r"\[\[(.*?)\]\]", t, re.S):
        body = re.sub(_SUBST_SPAN, lambda sp: "0" if _numeric_substitution(sp.group(0), mode) else sp.group(0), m.group(1))
        if re.search(_SUBST_SPAN, body):  # a substitution of other commands prints text that is evaluated here as arithmetic: the whole test is read
            out.append(body)
        out +=[x for cmp in re.finditer(r"(?<!\S)(\S+)[ \t]+-(?:eq|ne|lt|gt|le|ge)[ \t]+(\S+)", body) for x in cmp.groups()]
    return out


def _arith_builds_name(cmd):
    """True when an arithmetic context of cmd could assign a variable by a name the text builds (see above). Reads the text with its quotes removed; over-reading is the
    safe side."""
    t = re.sub(r"[\"'\\]", "", cmd.replace("\\\n", ""))  # a backslash and a newline join the lines before bash reads the words
    if len(t) > _ARITH_MAX_CHARS or t.count("((") + t.count("$[") + t.count("[") + t.count("${") + t.count("let") > _ARITH_MAX_OPENERS:
        return True
    names = _non_number_names(t)
    mode = _span_mode(t)
    for ctx in _arith_contexts(t, mode):
        # 7 Dec 2026, verizon-onboard (guard-refusals ecae307b): the JavaScript arrow function (()=>{ .. })() holds a (( that is no arithmetic. After the (( the text goes on with a
        # parameter list that closes at once and then =>, ()=> or (a,b)=>: a ) with no ( before it cannot open an arithmetic expression, and => is no operator, so bash reads
        # this as a syntax error and assigns nothing. Only a context that starts that way is stepped over; any other context of the same text is still read.
        # Only the plain (( opener gets this step (blind review, 7 Dec): a $(( , $[ , let, subscript, ${v:off} or [[ ]] context that starts this way is still read.
        if re.match(r"[\w\s,]*\)\s*=>", ctx) and any(
                t[m.end():m.end() + len(ctx)] == ctx for m in re.finditer(r"(?<![$(])\(\((?!\()", t)):
            continue
        # the command a substitution runs reads its own words ($d in $(( $(cat $d/x) / 2 ))), not this arithmetic; one of echo or printf prints this text's own pieces, so it stays
        ctx = re.sub(_SUBST_SPAN, lambda sp: " " if _numeric_substitution(sp.group(0), mode) else sp.group(0), ctx)
        if re.search(_SUBST_SPAN, ctx):  # what a command of any other kind prints is evaluated here as arithmetic: it may be a name of this text's pieces, so it counts
            return True
        for m in re.finditer(r"\$\{([^}]*)\}", ctx):
            inner = m.group(1)
            if re.fullmatch(r"#\w+(?:\[[@*]\])?", inner):  # a length is a number
                continue
            plain = re.fullmatch(r"(\w+)(?:\[[^\]]*\]|:?[-=]-?\d+)?", inner)  # ${v}, ${v[i]}, ${v:-0}
            if plain is None or plain.group(1) in names or plain.group(1).isdigit():
                return True
        if re.search(r"\$[0-9@*]", ctx):
            return True
        refs = re.findall(r"\$([A-Za-z_]\w*)", ctx) + re.findall(r"(?<![\w$#])([A-Za-z_]\w*)(?![\w(])", re.sub(r"\$\{[^}]*\}|\$\w+", " ", ctx))
        if any(r in names for r in refs):
            return True
    # an integer variable (declare -i, typeset -i, local -i, with other options before or after) evaluates what it is given: one that is given a value that is not a
    # number, here or in a plain assignment elsewhere in the text, is arithmetic
    for m in re.finditer(r"(?<![\w.-])(?:declare|typeset|local)\b((?:[ \t]+(?:[-+][a-zA-Z]+|--))+)([^;&|\n]*)", t):
        if not re.search(r"(?:^|\s)-[a-zA-Z]*i", m.group(1)):  # a +i takes the flag off; any other option word, a + one or a -- among them, does not hide a -i
            continue
        for word in re.findall(r"(?:" + _SUBST_SPAN + r"|\S)+", m.group(2)):
            name, eq, value = word.partition("=")
            if eq and not _NUMBER_VALUE.fullmatch(value) and not _one_substitution(value, mode) and not (_DEFAULT_NUMBER.fullmatch(value) and _DEFAULT_NUMBER.fullmatch(value).group(1) not in names) or not eq and name in names:
                return True
    # a name that holds a subscript is evaluated when it is expanded indirectly (${!x}), tested (-v), unset or made a nameref: one of the text's built names there is arithmetic too
    for m in re.finditer(r"\$\{!([A-Za-z_]\w*)\}|(?:(?:\[\[?|\btest)[ \t]+-v|\bunset(?:[ \t]+-\w+)*|\b(?:declare|typeset|local)[ \t]+-[a-zA-Z]*n[ \t]+\w+=)[ \t]*\$\{?([A-Za-z_]\w*)", t):
        if (m.group(1) or m.group(2)) in names:
            return True
    return False


def _dot_part_may_match_dotdot(part):
    """Notes-brass lane, 2 Dec 2026 (refused after the 59444ea install): a path part that starts with a dot and holds a glob character, read with globskipdots off, matches
    `..` only when the glob really matches those two dots. The part `.*mean_volume` of the sed script s/.*mean_volume/mean/ must end in mean_volume, so it can never be `..`;
    only `.*`, `.?`, `.*.`, `..*` and the like can. The exact fnmatch of `..` against the part decides, and only for a part made of plain characters, `*` and `?`: a part with a
    bracket, a brace, a paren (an extglob group), a $ or a backtick is something fnmatch does not read as bash does, so it is still taken to be able to match `..`."""
    if re.search(r"[\[\]{}()$`\\]", part):
        return True
    return fnmatch.fnmatchcase("..", part)


def _glob_option_reaches_folder(cmd, cwd=None, wide=False):
    """True when cmd sets (or could set) a glob-changing shell option and holds a glob word whose fixed front (the folders before the first glob
    character) is the token folder, one of its parents or a folder inside it. A relative glob word starts at the working folder: the payload's
    cwd, or anything at all once the command has a cd, pushd or popd. A word that holds $ or .., or a ~+ ~- ~N form, cannot be resolved from the
    text and is refused. The option counts as possibly set when the command word is a variable, a function or alias could stand in for shopt
    (OPTION_SETTER, ALIAS_DEFINER; looked at only with wide, on the command text without its data heredoc bodies), a shopt or
    bash -O argument is built at run time, or a variable name is (BUILT_NAME). One budget covers the whole call."""
    # a single-quoted sed substitution script (_SED_SUBSTITUTION: no e or w flag) is sed's text, never a glob word of bash (coop-mine, 4 Dec 2026: sed 's#//.*staging#..#' after a dot-source)
    cmd = _without_powershell_commands(_without_sed_scripts(cmd))
    bare = re.sub(r"[\"'\\]", "", cmd)
    decoded =re.sub(r"[\"'\\]", "", gmail_norm(cmd))  # gmail_norm also decodes $'\x64otglob' words
    # an option name spelled around an expansion that is empty (GLOB${e}IGNORE=x, dot${e}glob) is read with every expansion removed too
    # (taken from the raw text, so GLOB"$e"IGNORE is GLOBIGNORE and not the variable $eIGNORE)
    emptied = re.sub(r"[\"'\\]", "", re.sub(r"\$\{[^{}]*\}|\$\w+", "", cmd))
    # zsh ignores underscores anywhere in an option name (G_LOB_DOTS), so the text without them is read too (no zsh is installed on our machines; this is cheap insurance)
    named = bool(GLOB_OPTION_BARE.search(bare) or GLOB_OPTION_BARE.search(bare.replace("_", "")) or GLOB_OPTION.search(decoded) or GLOB_OPTION_BARE.search(emptied) or GLOB_OPTION.search(cmd))
    # gap 5: arithmetic that could set a variable by a built name names an option the way a built name in declare does (a relative word after a cd is then refused too).
    # It is read outside the quoted data arguments, since a python or awk program holds a[i] and x=y that are no bash arithmetic
    if wide and not named:
        arith_text = _blank_data_args(cmd, True)
        # a $[ .. ] inside a double-quoted argument is still evaluated by bash, so a text that holds one is read whole
        named = _arith_builds_name(cmd if "$[" in cmd else arith_text if arith_text is not None else (_neutral_echo_text(cmd) or cmd))
    # what could only make an option possible (a variable command word, a word that can define an alias) is looked for outside the quoted arguments of
    # echo and grep (hub cases 1 and 2, 28 Nov 2026); what names an option is looked for in the whole text, as before
    blanked = _blank_data_args(cmd) if wide and not named else None
    trig_bare, trig_decoded = bare, decoded
    trig_raw = cmd  # the command as typed, for the dot's tail check in _alias_definer_hit (the stripped copies lose the quotes that make a word a file name)
    if blanked is not None:
        trig_bare, trig_decoded = re.sub(r"[\"'\\]", "", blanked), re.sub(r"[\"'\\]", "", gmail_norm(blanked))
        trig_raw = blanked
    # item 0: no echo text is read for command words when blanking failed either (the | $inuse | of a quoted echo of a ${..} command is not a pipe into a variable)
    setter_text = blanked if blanked is not None else ((_neutral_echo_text(cmd) or cmd) if wide and not named else cmd)
    if not (named or (wide and (_option_setter_hit(setter_text)
                                or _alias_definer_hit(trig_bare, trig_raw) or _alias_definer_hit(trig_decoded, trig_raw, trig_bare)))):
        return False
    possible_only = not named  # an option that is only possible (a variable as the command word), nothing in the text sets one
    ifs = bool(IFS_SET.search(cmd) or IFS_SET_BARE.search(bare))  # any character can split a word then: every /... or ~... inside a word is a start of its own
    skipdots = True  # globskipdots can be turned off by a name built at run time ($eskipdots, a brace, a quote shift): while any glob option is named or possible, a .* or .? component may match ..
    folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))

    seen = {}

    def reaches(directory):  # the folder, below it, or any folder above it (/, /home, the home folder, ~/.config, ~/.config/afa); remembered per folder
        if directory not in seen:
            real = os.path.realpath(directory).rstrip(os.sep)
            seen[directory] = real == folder or folder.startswith(real + os.sep) or real.startswith(folder + os.sep)
        return seen[directory]

    # cd, pushd, popd, and the commands that start another process in another working folder (env -C, sudo -D, ssh, su -, runuser -l, nsenter -w ..):
    # a relative glob word then starts somewhere the payload's cwd does not say
    # (fifth blind review: find -execdir, chdir and cwd= in an interpreter's code, tmux and screen start a process in another folder too)
    # n5 and n6 (1 Dec 2026, band-tracks; the trace of the real commands shows the word tests/*.test.js of the docker run line): when every cd of the text goes to a
    # literal absolute folder that exists (_cd_folders), a relative word starts at THAT folder, which the text says, so it is judged there like a word under the
    # payload's cwd; the cd is then no move the text leaves unplaced. Any other mover (env, sudo, ssh, a cd that is not placed ..) still is.
    # 1 Dec 2026, the last refused rows: the same holds when every cd of the text is to a literal folder (_cd_folders): a second cd, one in a subshell, `cd $W` after W=/abs.
    # A relative word is then judged from every folder the cds can leave the shell in and from the payload's own (a cd can fail), never as an unplaced move.
    home_trusted = not (re.search(r"(?<![$\w{])HOME(?!\w)", bare) or re.search(BUILT_NAME, bare))  # HOME= or export HOME or a built name: $HOME is not the folder it was
    mktemp_names = set()  # the variables of literal_vars that hold a new folder from mktemp -d (only read at the front of a command word, see _read_vars)
    literal_vars = _literal_path_vars(bare, os.path.expanduser("~") if home_trusted else None, mktemp_names)
    cd_info =_cd_folders(bare, cmd, literal_vars, os.path.expanduser("~") if home_trusted else None)
    mover_text = bare
    if cd_info:
        pieces, last = [], 0
        for a, b in cd_info[1]:
            pieces.append(bare[last:a])
            last = b
        pieces.append(bare[last:])
        mover_text = "".join(pieces)
    moves = bool(re.search(r"(?<![\w.-])(?:cd|pushd|popd|env|sudo|doas|su|runuser|ssh|nsenter|chroot|systemd-run|setpriv|machinectl|tmux|screen)(?![\w-])|--chdir|--cwd|-execdir|chdir|cwd",
                           mover_text))
    # Second blind review (1 Dec 2026): a cd built at run time is a move the word count above never sees:
    # A=c; B=d; cd /tmp; shopt -s dotglob; $A$B; cat */*/*/token.json runs $A$B as a cd with no folder, the home folder, and the glob then reaches the token. (The same hole
    # stood with one leading cd, and with no cd spelled at all.) Review 4 and the hub's decision: every command word of the text is read (_command_words_plain), with or
    # without a placed cd, and any that may be the word cd leaves the shell where nothing says: unplaced. A variable that is one literal folder ($L/run.sh with L=/abs)
    # can never be the word cd, so it is read as its value first.
    if not moves and re.search(r"BASH_ALIASES|expand_aliases", bare):
        moves = True  # BASH_ALIASES[x]=${B}d, shopt -s expand_aliases: an alias is written by an assignment, whose value this text never spells as cd
    if not moves:
        inert = _inert_value_vars(bare)

        # Third blind review (1 Dec 2026): c${A}d; A=x.y; ... reads A as x.y, but at run time A is still empty when the word runs and the word is cd. A variable is read as
        # its value only when its one assignment stands in the leading block (NAME=value; at the very start, typed the same with and without quotes): that block has run
        # before any command word does, outside any ( ), after no && or ||, and A=x.y later in the text, in a group or behind a condition never counts.
        lead_names = set(re.findall(r"(?:^|[;&\n])[ \t]*([A-Za-z_]\w*)=", _LEADING_ASSIGNMENTS.match(bare).group(0)))
        if lead_names != set(re.findall(r"(?:^|[;&\n])[ \t]*([A-Za-z_]\w*)=", _LEADING_ASSIGNMENTS.match(cmd).group(0))):
            lead_names = set()
        # local A, declare A, typeset A, readonly A, export A (with or without a value) make A another variable or an empty one inside a function: never read as its value
        lead_names = {nm for nm in lead_names if not re.search(rf"\b(?:local|declare|typeset|readonly|export)\b[^;&|\n]*(?<![\w$]){re.escape(nm)}(?!\w)", bare)}

        def _read_vars(text):
            text = _LITERAL_VAR.sub(lambda m: literal_vars.get(m.group(1) or m.group(2), m.group(0)) if (m.group(1) or m.group(2)) in lead_names else m.group(0), text)
            text = _LITERAL_VAR.sub(lambda m: inert.get(m.group(1) or m.group(2), m.group(0)) if (m.group(1) or m.group(2)) in lead_names else m.group(0), text)
            # (2 Dec 2026, mktemp row: a word that starts with $H/ or ${H}/ is a path, never the word cd, whether the variable holds the folder or is still empty, so a mktemp -d
            # variable assigned inside a function (not in the leading block above) is read as its folder at the FRONT of a word, and nowhere else: a bare $H could be empty.
            # _literal_path_vars leaves out a variable that ${H:=..}, ${H=..}, ${H:?..}, {H}> or eval can assign unseen, and a mktemp that is not the whole value)
            # (blind review: $H is empty at run time when mk never runs or fails, so bash $H/dev/stdin reads its program from stdin. A word whose rest, read as if $H were empty,
            # has a .. part or starts with /dev or /proc is not swapped: the $ stays and the text is unplain, as before)
            if mktemp_names:
                def _mk_swap(m):
                    nm = m.group(1) or m.group(2)
                    if nm not in mktemp_names:
                        return m.group(0)
                    rest = re.sub(r"/+", "/", text[m.end():])
                    if ".." in rest.split("/") or os.path.normpath(rest).startswith(("/dev/", "/proc/")) or os.path.normpath(rest) in ("/dev", "/proc"):
                        return m.group(0)
                    # (security review of PR 451: a rest that holds a glob, a brace, a $ or ~ expansion, a backtick or a backslash can spell /dev/stdin when $H is empty:
                    # bash $H/d*/stdin, bash $H/$X, bash $H/{dev,x}/stdin. Only a plain rest is swapped; any other keeps the $ and the word stays unplain)
                    if not re.fullmatch(r"(?:/[A-Za-z0-9._-]*)*", rest):  # an allowlist: an extglob @(dev), +(d) or !(x), a space or any other character keeps the $
                        return m.group(0)
                    return literal_vars[nm]
                text = re.sub(r"^\$(?:\{(\w+)\}|(\w+))(?=/)", _mk_swap, text)
            if cd_info:  # $PWD starts with a / and is never the word cd (a text that sets PWD never has a placed cd: _cd_folders returns None)
                text = re.sub(r"\$(?:PWD(?!\w)|\{PWD\})", "/pwd", text)
            return text

        moves = not _command_words_plain(cmd, _read_vars, _command_head_vars(cmd))
    try:
        cwd_base = os.path.realpath(cwd if isinstance(cwd, str) and cwd else os.getcwd())
        bases = [cwd_base]
        if cd_info:
            bases += [os.path.realpath(f) for f in cd_info[0]]
    except OSError:
        return True
    budget = 1000000  # characters of words and expanded forms for the whole call: a call that costs more than this is refused, never left to run out the hook's time
    # a $(..) or backtick span is cut where it holds spaces, so it is also read as one marker word ($S): $(echo /home)/*/?config/.. is $S/*/?config/..
    masked = _mask_substitutions(bare)
    # (review 4, non-blocking 4: a cd inside a ( ) or a $( ) leaves the outer shell where it was, so $PWD is then no folder the cd names)
    # (counting ( against ) is not enough: a quoted ")" in front would cancel the "(" of a group, so any ( or ) in front of a cd, quoted or not, declines the binding)
    cd_in_group = bool(cd_info) and any(re.search(r"[()]", bare[:a]) for a, _b in cd_info[1])
    if cd_info and not cd_in_group and len(set(cd_info[0])) == 1 and "PWD" not in literal_vars:
        literal_vars["PWD"] = cd_info[0][0]  # n5: $PWD after literal cds that all go to one folder is that folder (with more than one, $PWD is judged as a relative word in each)
    # (a word of the masked text may carry the marker $S for a whole $(..): that is not the variable S, so a word that is only in the masked text never has its
    # variables read as literal paths)
    bare_toks = re.split(r"[\s;&|<>`]+", bare)
    bare_set = set(bare_toks)
    prefix_words = _prefix_assignment_words(cmd)
    # item 0: while an option is only possible, the same words read again with every $ that bash never splits or globs marked (_protected_expansions); a word
    # whose only $ characters are marked and that holds no glob character is not a glob word, and no option can make it one
    protected = _protected_expansions(cmd) if possible_only else None
    bare_p = re.sub(r"[\"'\\]", "", protected) if protected is not None else bare
    masked_toks = re.split(r"[\s;&|<>`]+", masked) if masked != bare else []
    protected_toks = re.split(r"[\s;&|<>`]+", bare_p)
    masked_p_toks = re.split(r"[\s;&|<>`]+", _mask_substitutions(bare_p)) if masked_toks else []
    if len(protected_toks) != len(bare_toks):
        protected_toks = bare_toks
    if len(masked_p_toks) != len(masked_toks):
        masked_p_toks = masked_toks
    for tok, from_masked, tokq in [(t, False, tq) for t, tq in zip(bare_toks, protected_toks)] + [(t, t not in bare_set, tq) for t, tq in zip(masked_toks, masked_p_toks)]:
        if len(tok) > 2000:
            return True  # one very long word is refused rather than expanded in the hook's time
        if prefix_words.get(tok) and prefix_words[tok] >= bare_toks.count(tok):
            continue  # an assignment in front of a command: never split or globbed (_prefix_assignment_words)
        # a word after an = or a ( is a word of its own: x=~/?config/..., x=(~/?config/...), declare -a x=(...)
        # (a path list x=a:~/... is split at its colons too: bash expands the ~ after each one in an assignment)
        # with IFS set, bash splits the result of an expansion or of an assignment's value on any character, so /home/... after a q is a word of its own
        # (literal text on the command line is never split by IFS)
        # (2 Dec 2026, the hub's ci-check row: sed -i -e 's/^p448=.*/p448=0/' $s; $s was refused because the text after the = of the sed program, .*/p448=0/, was read as a word of
        # its own: a relative glob word with a .* part. A word whose first = comes after a / is a path or a program text, never an assignment, an option or an array
        # (a name has no /), so no = of it starts another word; the other starts ( : , are kept, and a word like x=.*/y or --dir=../x, with no / in front of its first =, is read as before)
        eq_first = tok.find("=")
        # (security review of the commit: a[x/y]=.*/.. and a[/]+=.. are assignments whose subscript holds a /: a front that is a name, a subscript and a + is kept as an assignment)
        eq_in_path = eq_first > 0 and "/" in tok[:eq_first] and not re.fullmatch(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?", tok[:eq_first])
        starts = {i + 1 for i, ch in enumerate(tok) if ch in "=(:," and not (ch == "=" and eq_in_path)} | ({i for i, ch in enumerate(tok) if ch in "/~"} if ifs else set())
        budget -= len(tok) * (len(starts) + 1)
        if budget < 0:
            return True
        for word, wordq in {(tok, tokq)} | {(tok[i:], tokq[i:]) for i in starts}:
            # hub case 2 of 1 Dec 2026 (sh-secret, SpokeToWork 145): the pattern of ${name##*/}, ${name%/*}, ${name#x*} is text bash cuts off the value with; it is no glob
            # of this word and no path. The word is read as ${name}, which still holds its $ and so counts exactly as $name does.
            trimmed = _PARAM_TRIM.search(word) is not None  # PR 423 review: a word cut by ${L%pat} is not the whole of L, so the last-part-glob reading below skips it
            word = _PARAM_TRIM.sub(r"${\1}", word)
            if "$" in word and "$" not in wordq:
                rest_of_word = re.sub(r"\x01\{[^{}]*\}", "", wordq)  # (the inside of a protected ${..} is a parameter pattern, not a glob of this word)
                if not (glob_char(rest_of_word) or EXT_GLOB_GROUP.search(rest_of_word)):
                    continue  # item 0: every $ of this word is one bash never splits or globs, so with no option named nothing can make it a glob word
            if home_trusted:
                word = re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", word)  # "$HOME"/repos/*/x is the home folder, as ~ is (unless the command names HOME in some other way)
            # a variable that is assigned once in this command to a literal absolute path ($S/body.md after S=/tmp/x/scratchpad, the hub's body command, PR 261's test)
            # is read as that path; every other word with a $ or a backtick counts as it did (security review of the commit after 36d3160)
            substituted = False
            # (a word that also holds a glob is not read this way: its glob can match what the variable's value does not say)
            if "$" in word and "`" not in word and literal_vars and not from_masked and not (glob_char(word) or EXT_GLOB_GROUP.search(word)):
                swapped = _LITERAL_VAR.sub(lambda m: literal_vars.get(m.group(1) or m.group(2), m.group(0)), word)
                if swapped != word and "$" not in swapped:
                    # n5 (1 Dec 2026): in p='$C/tests/a.js' (a python -c program) the whole word is p=$C/tests/a.js; swapped it is p=/home/../tests/a.js, a
                    # relative word that a cd made unplaceable, though the same text written without a variable (p='/home/../tests/a.js') is a plain word with no
                    # glob and passes. Only a swapped word that still starts with / is judged as the absolute folder; any other is read as its literal text is.
                    # (the part after the = is its own word, read through `starts`, and is absolute)
                    word, substituted = swapped, swapped.startswith("/")
                elif swapped != word and re.fullmatch(r"/[^$]*/\$(?:[1-9]|\{[1-9]\})[^$/]*", swapped):
                    # cap394 (1 Dec 2026): $L/work/cb/cap394/$1.log with L a literal absolute path. Exactly one $ is left over, it is a positional parameter
                    # ($1, ${2}: a function's argument, the shape the band-tracks lane writes), it begins the LAST path component, and nothing follows it
                    # but characters that are no $ and no / (.log; no glob character either, or no swap is made at all), so the front is the folder $L
                    # names and is judged as that absolute folder, as the literal /that/folder/$1.log already is. Blind review of the commit: with
                    # more than one positional ($L/$1/$2/$3/..) the arguments could rebuild the token path one component at a time (.., home, *, .c?nfig, ..),
                    # each passing as its own word, and a $L that is empty where it is used (local L, a subshell, a prefix assignment) would put them at /; so
                    # one positional, in the last component, is all this reads. Any other variable left over ($y, $z of the existing test), a second $,
                    # or a $ inside a component ($L$1/x) keeps the word unplaceable under a cd exactly as before.
                    word, substituted = swapped, True
            elif "$" in word and "`" not in word and literal_vars and not from_masked:
                # notes-brass (2 Dec 2026): $L/clips/*.mp3 with L assigned once to a literal absolute folder. The glob is in the LAST part only, so it matches names inside the
                # folder the front spells and can go no further (a glob character in an earlier part, a second $, a .. part and a .* part are all judged below as they
                # were, the folder through realpath so a link into the token folder counts). The variable must be the whole first part, $L or ${L}, and its value no
                # glob (_literal_path_vars allows none). Any other shape keeps the wide reading.
                parts_w = word.split("/")
                head = re.fullmatch(r"\$(?:\{(\w+)\}|(\w+))", parts_w[0])
                if (not trimmed and head and len(parts_w) > 1 and literal_vars.get(head.group(1) or head.group(2), "").startswith("/")
                        and _assigned_first_at_top_level(bare, head.group(1) or head.group(2), cmd)
                        and not _used_inside_single_quotes(cmd, head.group(1) or head.group(2))
                        and not any("$" in c or "`" in c or glob_char(c) or EXT_GLOB_GROUP.search(c) for c in parts_w[1:-1])
                        and "$" not in parts_w[-1] and (glob_char(parts_w[-1]) or EXT_GLOB_GROUP.search(parts_w[-1]))):
                    word, substituted = "/".join([literal_vars[head.group(1) or head.group(2)]] + parts_w[1:]), True
            # a word with a $ or a backtick counts too (issue 255 review): bash globs an unquoted expansion, so /home/$b is a glob when b holds one
            if not word or not (substituted or glob_char(word) or EXT_GLOB_GROUP.search(word) or "$" in word or "`" in word):
                continue
            comps = word.split("/")
            # sixth review: an extglob group can match .. (@(..)/@(..)/?config/..), so a part that holds .. beside a ( or ) counts as .. itself
            # (1 Dec 2026, notes-crash: the JavaScript spread in assert.deepEqual([...new Set(..)]) holds ... beside a ( and is no group. Only a part that could be a group counts:
            # one with an extglob opener (?( *( +( @( !(, a brace that can build one ({@,x}(..)), or an expansion that can ($x(..)); a bare ( or ) beside .. is text)
            if any(c == ".." or (".." in c and ("(" in c or ")" in c) and (EXT_GLOB_GROUP.search(c) or re.search(r"[{},$`]", c))) for c in comps):
                return True
            # seventh review: so can any part made only of groups and brackets whose insides hold a dot, a glob character or a leading ! ([.][.], ?(.)?(.), !(x))
            if len(comps) > 1 and any(_could_be_dotdot(c) for c in comps):
                return True
            # (a word with one part only (.[] in a jq filter, .* alone) names no path through ..: it is not read here, the false refusal of the jq filter test of PR 261)
            if skipdots and len(comps) > 1 and any(c.startswith(".") and glob_char(c) and _dot_part_may_match_dotdot(c) for c in comps):
                return True  # with globskipdots off a .* or .? component anywhere matches ..
            # a variable can hold the home folder, any parent of the token folder or ..: $d/*/?config/... and /tmp/$u/home/*/?config/... are refused while an
            # option is named, a glob after a variable anywhere in the front; only a glob in the last part ("$OUT"/*.tmp, "$d"/*.json) is the ordinary loop and passes
            var_at = next((i for i, c in enumerate(comps) if "$" in c or "`" in c), None)  # (one pass: a long word is not checked part by part against every later part)
            if var_at is not None and any(glob_char(d) or EXT_GLOB_GROUP.search(d) for d in comps[var_at + 1:-1]):
                return True
            # the glob may come from a variable's value instead (p='*/?config/a?a/g?ail/token.json'; cat $H/$p): a relative word with nothing fixed in front and a
            # glob before its last part, taken from an assignment or a read, is a start nothing here can place
            # (1 Dec 2026, notes-crash: -e GUESS_S=${GUESS_S:-7.9}/ in a sed text. The braces of ${NAME} and ${NAME:-text} are no glob: they are read with those forms taken out,
            # while a default that holds a glob character or a bracket (${x:-*}) stays one)
            front0 = _PLAIN_PARAM.sub("", comps[0])
            if ((word != tok or re.search(r"\b(?:read|mapfile|readarray)\b|<<<", bare)) and re.search(r"\$[\w{@*(]", bare)
                    and (glob_char(front0) or EXT_GLOB_GROUP.search(front0)) and len(comps) > 1):
                return True
            expanded = _brace_expand(word, BRACE_LIMIT)
            if expanded is None:
                return True
            for one in expanded:
                budget -= len(one) + 1
                if budget < 0:
                    return True
                one = os.path.expanduser(gmail_norm(one))
                if one.startswith("~"):
                    return True  # ~+ ~- ~N and ~name: a folder this text does not say
                front = []
                for comp in one.split("/"):
                    if glob_char(comp) or EXT_GLOB_GROUP.search(comp) or "$" in comp or "`" in comp:
                        break
                    front.append(comp)
                fixed = "/".join(front)
                first_part = next((c for c in one.split("/") if c), "")
                # (security notice on 2f0edc9: the skip is for the URL of a markdown link only, [text](https://.. or https://..: the first part is http: or https: (after ]( or alone) and a /
                # follows it, as in no name a person makes. A link made by the same call is not on disk when the hook runs: the old reading never saw it either)
                if (first_part and re.search(r"(?:^|\]\()https?:$", first_part) and one.startswith(first_part + "/")
                        and "$" not in one and "`" not in one and _glob_comp_cannot_name(first_part, folder)
                        and not _glob_comp_names_a_start_entry(first_part, "/" if os.path.isabs(one) else None, bases, folder)):  # (a word with an expansion keeps its old reading: a variable can hold a .. or a glob)
                    continue  # the first part of the word can name nothing on the way to the token folder: nothing below it, and no folder above it, is reached through it
                if os.path.isabs(one):
                    if reaches(fixed or "/"):
                        return True
                elif ((moves and not (possible_only and "/" not in one)) or any(reaches(os.path.join(b, fixed)) for b in bases)):  # (a cd can fail and leave the payload's folder: judged there too)
                    # (when no option is named, only possible, a word of one part such as the python s[:i] of a heredoc body after a cd is not taken for a path: the false
                    # refusal of the hub's body command, PR 261's test; the gap is noted on issue 265)
                    return True
    return False


_CONTINUATION = re.compile(r"(?<!\\)((?:\\\\)*)\\\n")


def _join_continuations(cmd):
    """cmd with every backslash-newline removed, the way bash joins a continued line before it reads a word. A backslash that is itself escaped
    (\\\\ then a newline) is a literal backslash and a real line end, so only an odd run of backslashes in front of the newline counts. Hub case 10,
    29 Nov 2026: the secrets scan in ~/repos/README.md (T=$(mktemp -d) && git checkout-index -a --prefix=$T/ \\<newline> && docker run ...) was refused
    because the segment with the trailing backslash could not be split into words, and a segment that can't be split is refused. It touches no token
    folder. Joined first, a word cut by a continuation (~/.con\\<newline>fig/afa/gmail) is read whole as well.
    Not joined when the command holds a heredoc <<: a quoted heredoc's end line can follow a line that ends in a backslash, so there the joined text would
    read differently from what bash runs. Such a command is read as typed, exactly as before (its code and its shell bodies are joined where they are read).
    Hub case 2 of 30 Nov 2026: a comment line anywhere in the command (# build, then run it) also kept every continued line apart, and the segment that ends
    in a backslash cannot be split into words, so the call was refused. A comment is now read the way bash reads it: a # that starts a word ends at its
    newline, and a backslash at the end of a comment line is part of the comment, not a continuation. A single-quoted string keeps its backslash-newline."""
    if "<<" in cmd:
        return cmd
    return _join_shell_continuations(cmd)


def _join_shell_continuations(text):
    """text with every backslash-newline that bash would remove taken out: outside single quotes and outside a comment. A backslash escaped by another one
    (\\\\ then a newline) is a literal backslash and a real line end. A # starts a comment only at the start of a word; the comment, with a backslash at
    its end, is copied as it is up to its newline."""
    if "\\\n" not in text:
        return text
    out, i, n, q, word_start = [], 0, len(text), None, True
    while i < n:
        c = text[i]
        if q == "'":
            out.append(c)
            if c == "'":
                q = None
            i += 1
            continue
        if c == "\\":
            if i + 1 < n and text[i + 1] == "\n":
                i += 2  # a continuation, in double quotes too: bash removes it
                continue
            out.append(text[i:i + 2])
            i += 2
            word_start = False
            continue
        if q == '"':
            out.append(c)
            if c == '"':
                q = None
            i += 1
            continue
        if c in "'\"":
            q = c
            out.append(c)
            word_start = False
            i += 1
            continue
        if c == "#" and word_start:
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        out.append(c)
        word_start = c in " \t\n;&|(){}"
        i += 1
    return "".join(out)


def _blind_join_differs(text):
    """The quote-blind join of text (every backslash-newline removed) when it differs from the shell-aware join, else None. Blind review of PR 383: the
    shell-aware joiner knows only ' and ", so after a $'\\'' or a "$(printf %s "'")" it keeps a continuation that bash removes, and a folder name cut by it
    was seen whole by no check. Joining more never hides a name, so the text is read this way too and a hit refuses."""
    if "\\\n" not in text:
        return None
    blind = _CONTINUATION.sub(r"\1", text)
    return blind if blind != _join_shell_continuations(text) else None


CLIP_SINKS = frozenset({"clip.exe", "clip", "xclip", "xsel", "wl-copy", "pbcopy"})  # programs that put their input on the clipboard: they open no file and run no text


def _unquoted_rest(seg, hole="Q"):
    """seg with every quoted word replaced by hole (Q; "" to read a name the quotes may split), read left to right the way bash pairs quotes; None when a double-quoted word holds a $, a backtick or a backslash escape
    (it is not plain text), a backslash stands outside quotes (it can escape a quote), or a quote never closes."""
    out, i, n = [], 0, len(seg)
    while i < n:
        c = seg[i]
        if c == "'":
            j = seg.find("'", i + 1)
            if j < 0:
                return None
            out.append(hole)
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and seg[j] != '"':
                if seg[j] in "$`":
                    return None
                if seg[j] == "\\":  # a backslash before any other character stays in the text ("%s\n"); before $ ` " \ or a newline it is an escape: not read here
                    if j + 1 >= n or seg[j + 1] in '$`"\\\n':
                        return None
                    j += 1
                j += 1
            if j >= n:
                return None
            out.append(hole)
            i = j + 1
        elif c == "\\":
            return None
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _quotes_trusted(cmd):
    """True when bash pairs the quotes of cmd the way _unquoted_rest does, and nothing outside them can rebind a name: no here-document, $' or $" word, comment or
    backslash outside quotes, no double-quoted $ or backtick, and _name_rebindable finds nothing in the command with its quoted words taken out (a name split by
    quotes reads whole there). An alias, a dot or a source written inside quotes is only text then."""
    if "<<" in cmd or "$'" in cmd or '$"' in cmd:
        return False
    whole = _unquoted_rest(cmd, "")
    return whole is not None and not re.search(r"(?:^|\s)#", whole) and not _name_rebindable(whole)


def _quoted_print_only(segs, ops, k, cmd, prose_ok):
    """Hub case, 4 Dec 2026 (a printf of one single-quoted line, a command for Jonathan to paste, piped to clip.exe, was refused for the afa config folder named inside
    the quotes): True when segment k only prints text and nothing in the command can open or run that text. The segment's command word is exactly echo or printf, every
    argument is quoted text or a plain option or word (no $, backtick, backslash, redirect, glob, ~ or bracket outside quotes), prose_ok (no shell, interpreter or xargs
    is fed), _quotes_trusted, and every command the output is piped into is a clipboard program (CLIP_SINKS) with only plain words of its own. The folder's name or a cd
    written in such text is then only text: GMAIL_DIR (afa/gmail), a glob that reaches the folder and every real read, copy, cd or glob of it are looked at as before."""
    if not prose_ok or not _quotes_trusted(cmd):
        return False
    seg = segs[k]
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    if not words or words[0] not in ECHO_WORDS:
        return False
    rest = _unquoted_rest(seg)
    if rest is None or re.search(r"[^\w.%:=@/+,\sQ-]", rest) or re.match(r"\s*(?:\w+=)", rest):
        return False
    j = k + 1
    while j < len(segs) and ops[j] == "|":
        try:
            sink = shlex.split(segs[j], posix=True)
        except ValueError:
            return False
        if not sink or sink[0] not in CLIP_SINKS or re.search(r"[^\w.\s-]", segs[j]):
            return False
        j += 1
    return j > k + 1  # (a bare echo or printf with no clipboard program after it keeps the old reading: only the hub's clipboard put is let through)


def _names_send_in_any_reading(cmd):
    """True when any reading of the command text names a Gmail send address: as typed, with line continuations joined either way bash or a quote-blind
    reader joins them, and with the text of every heredoc body kept in (strict on purpose: it only runs for a command rule G refused already, to keep the
    send refusal the kernel lift must never drop; security review of the push). A failure to read is a yes."""
    try:
        forms = [cmd, _join_continuations(cmd), _join_shell_continuations(cmd), _blind_join_differs(cmd), _blank_plain_date(cmd)]
        for form in forms:
            if not form:
                continue
            if names_send(gmail_norm(form)):
                return True
            for seg in split_segments(form):
                if names_send(gmail_norm(seg)):
                    return True
        return False
    except Exception:
        return True


_GLOB_CH = re.compile(r"[*?\[]|[@+!]\(")  # a glob character, or the opener of an extglob group (@(a|b), +(a), !(a))


def _link_word_globs(w, name, assigns=False):
    """Issue 55: True when the word w starts with the name of a link made by the same call (name None: any name) and has a glob character in it, as q/*/a*/g* does for q.
    assigns: the call sets PWD or HOME itself, so $PWD, $HOME and ~ may hold the link's name (security review, fourth and fifth rounds)."""
    # a redirection glued on, in front or behind another word (cat <q/.c*/a*/g*/t*, cat 0<q/.c*/a*, cat<q/.c*/a*): every piece between the operators is read
    return any(_link_word_glob_piece(p, name, assigns) for p in [w or ""] + re.split(r"\d*[<>]+&?", w or ""))


def _link_word_glob_piece(w, name, assigns):
    if not w or w[0] == "-" or "/" not in w or not _GLOB_CH.search(w):
        return False
    comps = w.split("/")
    if (assigns and w[0] == "~") or re.match(r"~[+\-\d]", w):
        return True  # (HOME=q; cat ~/.c*/a*: the tilde is the link; ~+ ~- ~N are the working, the old and a stacked folder, which text cannot place)
    if w[0] in "/~$":
        # an absolute, ~ or $VAR (the working folder as $PWD/q/*/...) word: only a named link counts, found as any folder part of it (security review of PR 578)
        first = [comps[0]] if comps[0].startswith("$") and (assigns or comps[0].strip("${}") not in ("PWD", "HOME")) else []  # (a variable that may hold the name: X=q; $X/.c*)
        return name is None or any(_part_may_be(c, name) for c in first + comps[1:])  # (a name that could not be placed: any glob word counts)
    while comps and comps[0] == ".":
        comps.pop(0)  # ./q/*/.. is q/*/..
    if not comps:
        return False
    return name is None or any(_part_may_be(c, name) for c in comps[:-1])


def _link_name(name):
    """Issue 55 (blind review of PR 578): the name a later word walks through: the last part of the written name (./q is q, /tmp/q is q, a/b/q is q). A last part that holds a
    variable, a substitution, a glob character, a brace, a ~ or a backslash cannot be placed, so the name is None: any glob word after it counts, absolute ones too."""
    n = os.path.basename(name.rstrip("/"))
    if not n or n in (".", "..") or re.search(r"[$`*?\[{}\\~<>]", n):
        return None
    return n


def _part_may_be(part, name):
    """Issue 55: True when one folder part of a word may be the link called name: it is the name, a glob that matches it, or it holds a variable, a substitution or a brace."""
    if "[" in part or "(" in part or ")" in part:
        return True  # (a bracket set, [^r] or [[:alpha:]], or an extglob group, @(q|r), is read by the shell in ways fnmatch does not match: any part with one may be the name)
    return part == name or bool(re.search(r"[$`{]", part)) or (bool(re.search(r"[*?]", part)) and fnmatch.fnmatchcase(name, part))


def _cd_target_may_be(target, name):
    """Issue 55: True when a cd to target may go into the link called name: a part of the target (after ./, .. and a trailing /. are folded away) is the name or a glob that
    matches it, or the target cannot be placed (a variable, a substitution or a brace)."""
    # the parts as written, with `..` NOT folded: q/.. through a link goes where the link's target goes, so any target that passes through the name counts
    # (a redirection glued on, cd q>/dev/null or cd q</dev/null, is cut off: every piece is looked at)
    return any(_part_may_be(c, name) for piece in re.split(r"[<>]", target) for c in piece.split("/") if c and c != ".")


def _word_pieces(w):
    """Issue 55: the word itself, and when it holds blanks (a quoted program) its pieces read two ways: split on blanks, and as a shell reads them (quotes taken off)."""
    pieces = [w]
    if re.search(r"\s", w):
        pieces += w.split()
        try:
            pieces += shlex.split(w, posix=True)
        except ValueError:
            pass
    return pieces


def _link_made_then_glob(cmd, _assigns=None):
    """Issue 55: True when one call makes a symbolic link (ln -s, cp -s, an interpreter that calls symlink) whose target is, or could be, the home folder, the config
    folder, the mail token folder or any folder above or inside it, and a LATER word of the call walks through the link's name with a glob character (q/*/a*/g*/t*,
    q/.c*/a*), or a later cd goes into it with a glob word after that. The link is not on disk yet when the hook runs, so the on-disk reading of a relative glob word
    (realpath) finds no folder behind q and passes; here the call's own text is read: the link's name comes from the ln line, its target from the same line (a literal
    path read through realpath; a variable, a substitution, a glob, a relative path or an interpreter's code is unknown and counts as reaching the folder). Prose that
    only mentions ln (an echo, a heredoc note) makes no link: only a segment whose command word is ln or cp, or an interpreter's segment, is a maker. Fails closed
    on anything it cannot read."""
    if not re.search(r"(?<![\w.-])(?:ln|cp)(?![\w-])|symlink", cmd, re.I):
        return False  # no word that can make a link: nothing to read (and the common call costs one search)
    try:
        code = split_data_heredocs(_join_continuations(cmd))[0]
        segs = split_segments(code)
    except Exception:
        return True
    if _assigns is None:
        # (fourth review round: $PWD and $HOME are the real folders only while the call never sets them: PWD=q, export HOME=q, declare PWD=q, read PWD, printf -v HOME, for PWD in q)
        _assigns = bool(re.search(r"(?<![\w$])(?:PWD|OLDPWD|HOME)\s*\+?=|(?<![\w$])(?:read|declare|typeset|export|local|readonly|printf|for|unset|getopts|mapfile|readarray)\b[^;|&\n]*(?<![\w])(?:PWD|OLDPWD|HOME|DIRSTACK)\b", cmd))
    folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))
    makers = []  # (segment index, link name or None, wanted: True when the target reaches the folder or cannot be told)
    parsed = []
    for k, seg in enumerate(segs):
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            words = seg.split()
        while words and re.match(r"[A-Za-z_]\w*=", words[0]):
            words.pop(0)
        words = [w.lstrip("({") if i == 0 else w for i, w in enumerate(words)]
        while words and not words[0]:
            words.pop(0)
        if words and words[-1].endswith((")", "}")) and re.match(r"\s*[({]", seg):
            words[-1] = words[-1].rstrip(")}")  # (ln -s ~ q): the closing bracket is not part of the name
        if words and os.path.basename(words[0]) in _HEAD_WRAPPER_NAMES | _WRAPPERS:
            for i, w in enumerate(words[:12]):  # a wrapper in front of the maker or the shell (command ln -s ..., env X=1 ln -s ..., sudo bash -c ...): read from that word on
                if os.path.basename(w) in ("ln", "cp", "bash", "sh", "zsh", "dash", "ksh", "eval"):
                    words = words[i:]
                    break
        if words and os.path.basename(words[0]) in ("bash", "sh", "zsh", "dash", "ksh", "eval"):
            # bash -c 'ln -s ~ q; cat q/*/..': every quoted program (and, for eval, the words joined) is read the same way, and a maker in one is a maker of unknown name for the
            # words that follow it, in the outer call and in the same segment (security review of PR 578, third round)
            progs = words[1:] + [" ".join(words[1:])]
            if any(re.search(r"(?<![\w.-])ln(?![\w-])|symlink|(?<![\w.-])cp(?:\s[^;|&]*?)?\s-(?:-symbolic|[A-Za-z]*s)", w, re.I) for w in progs):
                if any(_link_made_then_glob(w, _assigns) for w in progs):
                    return True
                makers.append((k, None, True))
                if any(_link_word_globs(p, None, _assigns) for w in words[1:] for p in _word_pieces(w)):
                    return True
        parsed.append(words)
        if not words:
            continue
        head = os.path.basename(words[0])
        flags = [w for w in words[1:] if w.startswith("-") and w != "--"]
        pos = [w for w in words[1:] if not w.startswith("-")]
        if head in ("ln", "cp") and any(re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*|--symbolic(?:-link)?", f) for f in flags):
            if any(f in ("-t", "--target-directory") or f.startswith("--target-directory=") for f in flags) or len(pos) not in (1, 2):
                makers.append((k, None, True))
                continue
            target = pos[0]
            name = pos[1] if len(pos) == 2 else os.path.basename(target.rstrip("/"))
            if os.path.isdir(os.path.expanduser(name)) and len(pos) == 2:
                name = None  # ln -s TARGET EXISTING_FOLDER makes the link inside that folder, under the target's own name
            if re.search(r"[$`*?\[{}\\]", target) or not (target.startswith("/") or target.startswith("~")):
                reaches = True
            else:
                real = os.path.realpath(os.path.expanduser(target)).rstrip(os.sep)
                # (a target that passes through the name of a link this call made earlier is not on disk yet: unknown, so it reaches)
                made = {m[1] for m in makers if m[1]}
                reaches = (real == folder or folder.startswith(real + os.sep) or real.startswith(folder + os.sep)
                           or any(c in made for c in target.split("/")) or any(m[1] is None for m in makers))
            if reaches:
                makers.append((k, _link_name(name) if name else None, True))
        elif re.fullmatch(r"python[\d.]*|node|perl|ruby", head) and re.search(r"symlink", seg, re.I):
            makers.append((k, None, True))
    for k, name, _ in makers:
        for words in parsed[k + 1:]:
            for j, w in enumerate(words):
                if any(_link_word_globs(p, name, _assigns) for p in _word_pieces(w)):  # (a glob word inside a quoted program: bash -c 'cat q/*/..')
                    return True
                # (blind review of PR 578, second round: a quoted program that holds a cd and a glob word is read as going into the link, since its inner words are not parsed here)
                if (re.search(r"\s", w) and re.search(r"(?<![\w./-])(?:cd|pushd)(?![\w-])", w)
                        and any(_GLOB_CH.search(x) for later in parsed[k + 1:] for x in later)):
                    return True  # (the glob may sit in the same quoted program or in a later word: eval 'cd q'; cat a*/g*)
                if re.split(r"\d*[<>]", w)[0] in ("cd", "pushd"):  # (cd>/dev/null, cd 2>/dev/null: a redirection glued on the word)
                    t = j + 1
                    while t < len(words) and words[t].startswith("-") and words[t] != "-":
                        t += 1  # cd -P q, cd -- q, pushd -n q: the options are not the folder
                    # (every word after the options is looked at, so a redirection before the folder, cd >/dev/null q, does not hide it)
                    # (a bare cd, or cd ~, goes to HOME: the link when the call sets HOME; fifth review round)
                    if _assigns or t < len(words) and (name is None or any(_cd_target_may_be(x, name) for x in words[t:] if x not in ("&&", "||"))):
                        if any(_GLOB_CH.search(x) for later in parsed[k + 1:] for x in later):
                            return True
    return False


def gmail_credential_use(cmd, cwd=None, _blind=False):
    """Return "folder" or "send" when cmd would touch the mail token's folder or names a Gmail send address; else None."""
    if not _blind and "<<" not in cmd:  # (a command with a heredoc is read as typed, as before; its bodies are covered where they are read)
        blind = _blind_join_differs(cmd)
        if blind is not None:
            hit = gmail_credential_use(blind, cwd, _blind=True)
            if hit:
                return hit
    cmd = _join_continuations(cmd)
    global _command_text
    _command_text = cmd
    grep_ok = bool(cmd) and _plain_substitutions(cmd) and not _name_rebindable(_without_inert_patterns(cmd), True)  # (plain substitutions shift no quote: _plain_substitutions)
    split = split_data_heredocs(cmd)
    if "<<" in cmd:  # the code part joined as bash reads it, now that the heredoc bodies are out of it (hub case 2, 30 Nov 2026)
        blind_code = _blind_join_differs(split[0])  # (security review of the push: the quote-blind reading also covers the code beside a heredoc)
        split = (_join_shell_continuations(split[0]),) + tuple(split[1:])
        if blind_code is not None and not _blind:
            hit = _code_segments_use(blind_code)  # the same reading a script body gets: folder name, resolving glob or cd, and send address
            if hit:
                return hit
    # Hub case 8 (30 Nov 2026): the body of a plain prose file write (cat >> job.md <<'EOF', nothing else in the command touches the file) is stored, never read or
    # run, so a glob option NAMED in its prose ("the 367 extglob fix", a markdown span with env -C in it) does not arm the glob check; the first reading here is of the
    # command with those bodies left out. Every other body, and a command without one, is read exactly as before.
    first = cmd
    if any(isinstance(b, NoteBody) for b in split[1]):
        first = split[0] + "".join("\n" + str(b) for b in list(split[1]) + list(split[2]) if not isinstance(b, NoteBody))
    if _glob_option_reaches_folder(first, cwd):
        return "folder"
    whole = gmail_norm(cmd)
    if re.search(r"gmail_api\.py|redact_view\.py", whole) and GMAIL_ENV_INJECT.search(whole):
        return "folder"  # the two scripts that may hold the token must not run with variables that load other code
    cmd, bodies, opaque, send_cmd = split
    # (a note stepped over by $(cat <<'EOF' ... EOF) is read together with the code: a glob option set around it, and run later as $msg, applies to it)
    plain = not _note_could_run(cmd)
    # Hub refusal, 13 Dec 2026 (a `gh issue create --body "$(cat <<'EOF' ... EOF)"` whose note was prose about a script: a backtick span at the start of a line read as a command word
    # built at run time, which makes a glob option possible, and `handoff-prev*.md` in the same note then read as a glob word after the cd). When nothing in the call can start the
    # note (plain: _note_could_run is False, so every command is cd, sleep, tail, head, true, git or gh with an ordinary subcommand, no variable, no substitution but the note itself)
    # the note is only posted: no glob option can be set by it and no glob word in it is expanded, so its words are not read for the glob check at all. The note is still searched
    # for the folder's name and its rows are still read by _opaque_use below; a call that is not plain (a variable, eval, a shell, an interpreter) reads the whole note as before.
    if _glob_option_reaches_folder(cmd + "".join("\n" + str(o) for o in opaque if isinstance(o, SubstBody) and not plain), cwd, wide=True):
        return "folder"
    for body in bodies:  # a data body is not split into words, but one that names the token folder is still refused
        if isinstance(body, NoteBody):
            continue  # prose stored in a notes file that nothing else in the command touches (hub case 3)
        if _body_names_folder(body):
            return "folder"
    after_cd, prose_ok = False, not _feeds_shell(cmd, scripts=not _script_file_written(cmd))
    segs_all, ops_all = split_segments_ops(cmd)
    printed_text = False  # some segment is only quoted text going to the clipboard (_quoted_print_only), and the quotes are read as bash reads them
    for k, seg in enumerate(segs_all):
        norm = gmail_norm(seg)
        # (a plain grep's own pattern is a regular expression: .config/afa[^ ]* is text it looks for, not a glob it expands; hub case, 4 Dec 2026. The name
        # afa/gmail written in a pattern is still refused by GMAIL_DIR above, and so is every file word.)
        glob_norm = gmail_norm(_without_grep_pattern(seg, grep_ok))
        # (an echo or printf of quoted text piped only to a clipboard program opens nothing: the config folder's name or a cd written in it is text; hub case, 4 Dec 2026)
        text_only = _quoted_print_only(segs_all, ops_all, k, cmd, prose_ok)
        printed_text = printed_text or text_only
        if (GMAIL_DIR.search(norm) or GMAIL_AFA_GLOB.search(glob_norm)
                or not text_only and (GMAIL_CD_CONFIG.search(glob_norm)
                                      or gmail_resolves_into_folder(seg, False, after_cd, prose_ok, grep_ok=grep_ok))) and not gmail_segment_ok(seg, cmd) \
                and not (not after_cd and _shallow_find_ok(segs_all, ops_all, k, cmd)):
            return "folder"
        after_cd = after_cd or _is_cd_segment(seg)
    # (when no detector of a rebound name fires once a plain grep's single-quoted patterns are taken out (grep_ok), the command is read without them
    # here: the | inside '(a[^ ]*|no-ai[^ ]*)' is not a pipe, and the quote-blind pieces below are cut from the same text. Any other command is read as it is)
    read = _without_inert_patterns(cmd) if grep_ok else cmd
    bare = re.sub(r"[\"'\\]", "", read)
    if (ALIAS_DEFINER.search(bare) or ALIAS_DEFINER.search(read) or _echo_shadowed(read) or VARIABLE_COMMAND_WORD.search(bare)
            or NAME_SHADOW.search(bare) or QUOTE_SHIFTER.search(read)) and not printed_text:  # (printed_text: the detectors then fired only on quoted text, as _quotes_trusted has read)
        # Claude_Commandz issue 241: an alias (or BASH_ALIASES, eval, source, a startup file) can hold an open quote, so bash's quote state
        # then differs from the one split_segments read from the text and a quoted-looking glob runs as a command. Such a command is read
        # quote-blind: cut at every ; & | and newline whatever the quotes, each piece checked as a row of an interpreter's heredoc is. There is
        # no allowlist here (ls, the mail tool, the masked viewer): an alias can make any of those words run something else, so a piece that
        # names or globs into the token folder is refused. That fails closed: set -e; ls ~/.config/afa/gmail, or the mail tool run with the
        # folder named and the word eval, source, set or command anywhere in the command, is refused too.
        # Issues 237 and 236: a command substitution inside double quotes ("$(cat ...)", a backtick) runs as a command but reads as part of one
        # quoted word, and an ANSI-C or locale quoted word ($'..', $"..") ends at a different quote than the text reader thinks. Both are read
        # the same way, and the pieces are also cut at ( ) and the backtick so a substitution's inside is a piece of its own.
        for seg in re.split(r"[;&|\n]", read) + re.split(r"[;&|\n()`]", read):
            norm = gmail_norm(seg)
            if (GMAIL_DIR.search(norm) or GMAIL_AFA_GLOB.search(norm) or GMAIL_CD_CONFIG.search(norm)
                    or gmail_resolves_into_folder(seg, True, True, False)):
                return "folder"
    hit = _opaque_use(opaque, plain)  # a comment or an interpreter's code: no allowlist and no quoted-mention exemption, any hit is refused
    if hit:
        return hit
    for seg in split_segments(send_cmd):
        if names_send(gmail_norm(seg)):
            words = gmail_words(seg) or []
            quoted = bool(words and os.path.basename(words[0]) in GMAIL_QUOTE_WORDS and "$(" not in seg and "`" not in seg)
            if quoted and os.path.basename(words[0]) == "git":  # git runs aliases and config: only a read-only subcommand counts, never with -c or GIT_ variables
                quoted = len(words) > 1 and words[1] in GMAIL_GIT_QUOTING and not GMAIL_ENV_INJECT.search(seg)
            if quoted:
                continue
            return "send"
    return None


def gmail_path_hit(path, content_search=False):
    """A Read or Grep path inside the token folder (real path, symlinks followed), or a content search that would reach it."""
    if not isinstance(path, str) or not path:
        return False
    norm = gmail_norm(path)
    real = os.path.realpath(os.path.expanduser(norm))
    folder = os.path.realpath(os.path.expanduser("~/.config/afa/gmail"))
    if real == folder or real.startswith(folder + os.sep) or GMAIL_DIR.search(norm):
        return True
    if content_search:
        for up in (os.path.dirname(folder), os.path.dirname(os.path.dirname(folder))):
            if real == up:
                return True
        return bool(re.search(r"\.config/afa/?$|\.config/?$", norm))
    return False


def blank_quotes(seg):
    seg = re.sub(r"'[^']*'", lambda m: " " * len(m.group(0)), seg)
    return re.sub(r'"[^"]*"', lambda m: m.group(0) if ("$(" in m.group(0) or "`" in m.group(0))
                  else " " * len(m.group(0)), seg)


PROC_CMDLINE = re.compile(r"/proc/(?:[^/\s]+/)+cmdline(?:\b|$)")
PROCESS_HELPER = os.path.expanduser("~/.claude/scripts/ps_redacted.sh")


def _process_segments(text):
    """Shell command segments, including command substitutions, with quoted separators ignored."""
    segments, current = [], []
    quote = None
    escaped = False
    i = 0
    while i < len(text):
        c = text[i]
        if escaped:
            current.append(c)
            escaped = False
        elif c == "\\" and quote != "'":
            current.append(c)
            escaped = True
        elif quote:
            if c == quote:
                quote = None
            current.append(c)
            if c == "$" and quote == '"' and text[i + 1:i + 2] == "(":
                segments.append("".join(current[:-1]))
                current = []
                end = _subshell_end(text, i + 1)
                segments.extend(_process_segments(text[i + 2:end]))
                i = end
        elif c in "\"'":
            quote = c
            current.append(c)
        elif c == "$" and text[i + 1:i + 2] == "(":
            segments.append("".join(current))
            current = []
            end = _subshell_end(text, i + 1)
            segments.extend(_process_segments(text[i + 2:end]))
            i = end
        elif c in ";&|\n":
            segments.append("".join(current))
            current = []
        else:
            current.append(c)
        i += 1
    segments.append("".join(current))
    return segments


def _subshell_end(text, opening):
    depth, quote, escaped = 1, None, False
    i = opening + 1
    while i < len(text):
        c = text[i]
        if escaped:
            escaped = False
        elif c == "\\" and quote != "'":
            escaped = True
        elif quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def _process_command(segment):
    try:
        tokens = shlex.split(segment)
    except ValueError:
        tokens = segment.split()
    i = 0
    wrappers = {"sudo", "command", "exec", "env", "nice", "nohup", "stdbuf", "timeout", "time"}
    while i < len(tokens):
        word = tokens[i]
        base = os.path.basename(word)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word):
            i += 1
            continue
        if base not in wrappers:
            break
        i += 1
        if base == "env":
            while i < len(tokens) and tokens[i].startswith("-"):
                option = tokens[i]
                i += 1
                if option in {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"} and i < len(tokens):
                    i += 1
            if i < len(tokens) and tokens[i] == "--":
                i += 1
        elif base == "sudo":
            while i < len(tokens) and tokens[i].startswith("-"):
                option = tokens[i]
                i += 1
                if option in {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
                              "-C", "--close-from", "-D", "--chdir", "-R", "--chroot",
                              "-T", "--command-timeout"} and i < len(tokens):
                    i += 1
        elif base == "timeout":
            while i < len(tokens):
                option = tokens[i]
                if option in {"-s", "--signal", "-k", "--kill-after"} and i + 1 < len(tokens):
                    i += 2
                elif option.startswith("-") or re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", option):
                    i += 1
                else:
                    break
        elif base == "nice":
            if i < len(tokens) and tokens[i] in {"-n", "--adjustment"}:
                i += 1
                if i < len(tokens):
                    i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 1
        elif base == "time":
            while i < len(tokens):
                option = tokens[i]
                if option in {"-f", "--format", "-o", "--output"} and i + 1 < len(tokens):
                    i += 2
                elif option.startswith("-"):
                    i += 1
                else:
                    break
        else:
            while i < len(tokens) and tokens[i].startswith("-"):
                i += 1
    return tokens, i


def _lists_process_args(tokens, i):
    if i >= len(tokens):
        return False
    name = os.path.basename(tokens[i])
    args = tokens[i + 1:]
    if name in {"bash", "sh", "dash"}:
        for j, arg in enumerate(args[:-1]):
            if arg == "-c" or (arg.startswith("-") and "c" in arg[1:]):
                return bool(_process_listing(args[j + 1]))
    if name == "ps":
        for j, arg in enumerate(args):
            if arg in {"aux", "au", "ax", "-aux"} or re.fullmatch(r"-[A-Za-z]*[fF][A-Za-z]*", arg):
                return True
            if arg == "--format" and j + 1 < len(args):
                columns = args[j + 1]
            elif arg.startswith("--format="):
                columns = arg.split("=", 1)[1]
            elif arg == "-o" and j + 1 < len(args):
                columns = args[j + 1]
            elif re.match(r"^-[A-Za-z]*o", arg):
                columns = arg[arg.index("o") + 1:]
                if not columns and j + 1 < len(args):
                    columns = args[j + 1]
            else:
                continue
            if re.search(r"(?:^|,)\s*(?:args?|cmd|command)(?:\s*=|,|$)", columns, re.I):
                return True
    elif name == "pgrep":
        if any(arg == "--all" or arg == "--list-full" or
               (arg.startswith("-") and not arg.startswith("--") and "a" in arg[1:])
               for arg in args):
            return True
    elif name == "top" and any(arg in {"-c", "--command"} for arg in args):
        return True

    paths = [arg for arg in tokens[i + 1:] if PROC_CMDLINE.search(arg)]
    if paths:
        if name in {"grep", "rg"}:
            positional = [arg for arg in args if not arg.startswith("-")]
            return any(PROC_CMDLINE.search(arg) for arg in positional[1:])
        if name in {"echo", "printf", "git", "find", "ls", "stat", "test"}:
            return False
        return True
    return False


def _process_listing(segment):
    tokens, i = _process_command(segment)
    return _lists_process_args(tokens, i)


def process_listing_in(cmd):
    return any(_process_listing(segment) for segment in _process_segments(cmd))


def is_viewer_segment(seg):
    """True when the segment RUNS the redacting viewer: python (a safe option or none) on the real ~/.claude/scripts/redact_view.py,
    with no shell syntax in it. The viewer's name elsewhere in a command (an echo, a comment, another command, a copy of the
    script in another folder) does not exempt anything."""
    if re.search(r"[<>(){}$`\\#]", seg):
        return False
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    if not words or not re.fullmatch(r"python[\d.]*", os.path.basename(words[0])) or "=" in words[0]:
        return False
    i = 1
    while i < len(words) and words[i] in ("-I", "-u", "-B", "-E", "-s", "-S", "-O", "-OO"):
        i += 1
    if i >= len(words) or words[i].startswith("-"):
        return False
    if not (words[i].startswith("/") or words[i].startswith("~/")):
        return False  # a relative path means the folder the shell is in then, which an earlier "cd" may have changed
    script = os.path.realpath(os.path.expanduser(words[i]))
    return script == os.path.realpath(os.path.expanduser("~/.claude/scripts/redact_view.py"))


NAMES_PRODUCERS = {"ls", "find"}  # print file names and never a file's content (find only without an action that runs or writes)
FIND_ACTIONS = re.compile(r"^-(?:exec|execdir|ok|okdir|fprint\w*|fls|delete)$")
NAME_GREPS = {"grep", "egrep", "fgrep", "rg"}
# Hub job 312, 17 Dec 2026: a context flag may follow other letters (-iA2) and its count may be its own word (-A 2); NAME_GREP_CONTEXT is the bare form that takes the next word.
NAME_GREP_CONTEXT = re.compile(r"^-[EFGivwxonhHsqc]*[ABC]$")
NAME_GREP_FLAGS = re.compile(r"^-[EFGivwxonhHsqc]+$|^-[EFGivwxonhHsqc]*[ABC]\d{1,4}$|^--(?:ignore-case|extended-regexp|fixed-strings|word-regexp|line-regexp|invert-match|only-matching|quiet|no-filename|with-filename)$")


def _names_producer(seg):
    """Claude_Commandz issue 267: True for a plain ls or find that only prints file names (no substitution, redirect or find action)."""
    if re.search(r"[$`<>(){}\\#\n]", seg):  # # and a newline can hide a quote that makes the splitter read a later command as part of this one
        return False
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    if (len(words) >= 2 and words[0] == "git" and words[1] in ("ls-tree", "ls-files")):
        return True  # issue 53: both print names of tracked files and never a file's content; no -C or -c before the word, so no other program is named
    if not words or words[0] not in NAMES_PRODUCERS or "=" in words[0]:
        return False
    return not (words[0] == "find" and any(FIND_ACTIONS.match(w) for w in words[1:]))


def _names_pattern_grep(seg):
    """Issue 267: True for a grep or rg with flags from a short safe list and exactly one other word, its pattern: it reads its standard
    input and no file, so a credential file's name in the pattern is a search for a name and not a read. -r, -f, -e, a file operand,
    a second word, a substitution and a redirect are not in the list, so any of them leaves the segment checked as before.
    The pattern may hold $ and \\ only inside single quotes (the shell reads nothing there); anywhere else they refuse."""
    q = None
    for c in seg:  # quote-aware: nothing is active inside single quotes; a $, backtick, redirect, bracket or backslash anywhere else refuses
        if q == "'":
            q = None if c == "'" else q
        elif c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c in "$`<>(){}\\":
            return False
        elif q is None and c in "*?[~=":
            return False  # an unquoted glob, ~ or = word is expanded by the shell into file names that grep would then open
    if q:
        return False
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    if len(words) < 2 or words[0] not in NAME_GREPS:
        return False
    flags, rest = [], []
    k = 1
    while k < len(words):
        w = words[k]
        if NAME_GREP_CONTEXT.match(w):  # -A, -iA: the next word is the line count and nothing else (never a pattern or a file)
            if k + 1 >= len(words) or not re.fullmatch(r"\d{1,4}", words[k + 1]):
                return False
            k += 1
        elif w.startswith("-"):
            flags.append(w)
        else:
            rest.append(w)
        k += 1
    if len(rest) != 1 or rest[0] == "" or not all(NAME_GREP_FLAGS.match(w) for w in flags):
        return False
    return True


# NAME_GREP_FLAGS plus -l (print only the names of files that match; in rg too). Not -L: rg reads it as "follow links".
_PATTERN_GREP_FLAGS = re.compile(r"^-[EFGivwxonhHsqcl]+$|^-[EFGivwxonhHsqcl]*[ABC]\d{1,4}$|^--(?:ignore-case|extended-regexp|fixed-strings|word-regexp|line-regexp|invert-match"
                                 r"|only-matching|quiet|no-filename|with-filename|files-with-matches)$")


def _grep_pattern_names_only(seg):
    """Hub refusal of 22 Dec 2026 (guard-328, item 4): `grep -n -A20 'PATH/.claude/settings.json' notes.md`, `ls docs | xargs grep -l '.claude/settings.json'` and
    `gh pr diff N | grep -v '.claude/settings.json'` search for a name; they read no settings file. True for a plain grep, egrep or fgrep (never rg, which recurses; behind `xargs`, `xargs -r` or
    `xargs -0` only with -l) whose flags are all from NAME_GREP_FLAGS, with one pattern word and any number of plain file words, when NO file word names a credential file: the credential
    name may stand only inside the pattern. It is the pattern-only rule of _names_pattern_grep with file words allowed. No -r, -f, -e or --include (none is in the flag list), no
    glob, ~, = or substitution anywhere outside single quotes, no redirect and no pipe-in of a name: a name that arrives on standard input is looked at in the segment that
    makes it."""
    q = None
    for c in seg:  # the quote walk of _names_pattern_grep: nothing is active inside single quotes, a sign anywhere else refuses
        if q == "'":
            q = None if c == "'" else q
        elif c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c in "$`<>(){}\\":
            return False
        elif q is None and c in "*?[~=":
            return False
    if q:
        return False
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    behind_xargs = words[:1] == ["xargs"]
    if behind_xargs:
        words = words[1:]
        if words[:1] in (["-r"], ["-0"]):
            words = words[1:]
    # grep only, never rg: rg searches a folder word recursively by default, so `rg -n NAME ~/.claude` would open every file under it (automated review of 8d9f2496).
    if len(words) < 2 or words[0] not in ("grep", "egrep", "fgrep"):
        return False
    # Behind xargs the file names arrive on standard input, from a segment this one cannot see (`echo ~/.claude/settings.json | xargs grep ...`), so the grep may only print
    # names (-l): then it can print nothing the producer did not already print (automated review of 8d9f2496).
    if behind_xargs and not any(re.fullmatch(r"-[A-Za-z]*l[A-Za-z]*|--files-with-matches", w) for w in words[1:] if w.startswith("-")):
        return False
    pattern, files, k = None, [], 1
    while k < len(words):
        w = words[k]
        if NAME_GREP_CONTEXT.match(w):
            if k + 1 >= len(words) or not re.fullmatch(r"\d{1,4}", words[k + 1]):
                return False
            k += 1
        elif w.startswith("-"):
            if not _PATTERN_GREP_FLAGS.match(w):
                return False
        elif pattern is None:
            pattern = w
        else:
            files.append(w)
        k += 1
    # The pattern is literal text: letters, digits, `_ . / ~ - : , @ =` and a space. A regex sign (`|` for an empty alternative, `*`, `?`, `{0,}`, `^`, `$`, a bracket, a backslash)
    # could widen it to match every line, and a grep or rg handed a folder would then print the settings file inside it: `rg -n '<name>|' ~/.claude`.
    if not pattern or not re.fullmatch(r"[\w./~ :,@=-]+", pattern):
        return False
    return not any(sensitive_in(w, allow_throwaway=False) for w in files)


# Issue 53: the flags a git grep may carry and still only search tracked text. None reads a pattern or a path from a file (-f, -e), opens an extra file (--no-index,
# --untracked, -O, --open-files-in-pager) or runs a program; -A, -B and -C take a count as the next word, matched by NAME_GREP_CONTEXT.
GIT_GREP_FLAGS = re.compile(r"^-[EFGivwxnhHqcIlLaP]+$|^-[EFGivwxnhHqcIlLaP]*[ABC]\d{1,4}$|^--(?:ignore-case|extended-regexp|fixed-strings|word-regexp|invert-match|line-number"
                            r"|files-with-matches|count|quiet|no-color|full-name)$")
_API_MODULE_NAME = re.compile(r"api-(key|token)-(?=\w)")


def _git_grep_pattern_only(seg):
    """Issue 53: True for a plain `git [-C dir] grep [safe flags] PATTERN [ref] [-- pathspec...]` whose credential-file word, if any, stands only inside the pattern
    as the start of a longer name (api-key-rotation, a module in the repo). git grep prints the matching lines of tracked files; a name in its pattern is a search for
    a name and reads no key file. The bare key word as the pattern, and any other word of the command (a ref, a path, the -C folder) that names a credential file,
    leave the segment refused as before, and so does every shell sign outside single quotes (a substitution, redirect, glob, ~ or =) and every flag outside the list
    (--no-index, -f, -O, -c config): none of those can be read as a name search."""
    q = None
    for c in seg:  # the quote walk of _names_pattern_grep: nothing is active inside single quotes, a sign anywhere else refuses
        if q == "'":
            q = None if c == "'" else q
        elif c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c in "$`<>(){}\\":
            return False
        elif q is None and c in "*?[~=":
            return False
    if q:
        return False
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    if len(words) < 3 or words[0] != "git":
        return False
    others, i = [], 1
    if words[1] == "-C":
        if len(words) < 5 or words[2].startswith("-"):
            return False
        others.append(words[2])
        i = 3
    if words[i] != "grep":
        return False
    pattern, after_dashes = None, False
    k = i + 1
    while k < len(words):
        w = words[k]
        if after_dashes:
            others.append(w)
        elif w == "--":
            if pattern is None:
                return False
            after_dashes = True
        elif NAME_GREP_CONTEXT.match(w):
            if k + 1 >= len(words) or not re.fullmatch(r"\d{1,4}", words[k + 1]):
                return False
            k += 1
        elif w.startswith("-"):
            if not GIT_GREP_FLAGS.match(w):
                return False
        elif pattern is None:
            pattern = w
        else:
            others.append(w)
        k += 1
    if not pattern:
        return False
    if any(sensitive_in(w, allow_throwaway=False) for w in others):
        return False
    return not sensitive_in(_API_MODULE_NAME.sub(lambda m: "api" + m.group(1) + "_", pattern), allow_throwaway=False)


STDIN_FILTERS = {  # Claude_Commandz issue 351: filters that read standard input only, with the only flags each may carry
    "head": re.compile(r"^-(?:[nc]|\d+|[nc]\d+)$"),
    "tail": re.compile(r"^-(?:[nc]|\d+|[nc]\d+)$"),
    "wc": re.compile(r"^-[lwcm]$"),
    "sort": re.compile(r"^-[unrf]$"),
    "uniq": re.compile(r"^-[cdu]$"),
    # hub item C, 14 Dec 2026: cut -c1-150 (a character range of stdin). Hub job 312, 17 Dec 2026: also a one-character delimiter (-d: -d, -d/ -d. -d@ -d-) and a field list (-f1, -f1,3, -f1-3,
    # or the list as the next word); no file operand, which is still any other word.
    "cut": re.compile(r"^-c(?:\d+(?:-\d*)?|-\d+)?$|^-d(?:[:,/.@-])?$|^-f(?:\d+(?:[,-]\d*)*)?$"),
}
CUT_FIELD_LIST = re.compile(r"\d+(?:[,-]\d*)*")
CUT_DELIMITER = re.compile(r"[:,/.@]")
VIEWER_STDERR = re.compile(r"^([^|&;<>(){}$`\\\n]*?)[ \t]+2>(?:&1|/dev/null)(?=[ \t]*\|)")  # the viewer's own errors into the same pipe or nowhere, before the first | only
# Hub job 312: where the viewer's masked output may be written. /tmp as before, the scratchpad folder and one lane's own folder (a plain file at least one folder
# below the lane's name, no dot folder anywhere, no `..`, and the real path after links still inside the root: _view_out_ok).
TMP_REDIRECT = re.compile(r"^(?P<head>.*?)(?:[ \t]+2>(?:&1|/dev/null))?[ \t]+>>?[ \t]*(?P<path>(?:/tmp/|~/\.claude-tmp/|~/\.claude/state/lanes/)[\w./-]+)(?:[ \t]+2>(?:&1|/dev/null))?$", re.S)


def _view_out_ok(path):
    """True when `path` (as the redirect names it) is a plain file in a folder meant for notes: under /tmp, under ~/.claude-tmp/, or under ~/.claude/state/lanes/<lane>/ with
    no folder or file name that starts with a dot. The real path (links followed) must stay under the same root."""
    if ".." in path or path.endswith("/") or "//" in path:
        return False
    home = os.path.expanduser("~")
    if path.startswith("/tmp/"):
        root, rel = "/tmp", path[len("/tmp/"):]
        if sensitive_in(path):
            return False
    elif path.startswith("~/.claude-tmp/"):
        root, rel = os.path.join(home, ".claude-tmp"), path[len("~/.claude-tmp/"):]
    else:
        root, rel = os.path.join(home, ".claude", "state", "lanes"), path[len("~/.claude/state/lanes/"):]
        if rel.count("/") < 1:
            return False  # a file straight in lanes/ (the index) is not a lane's own file
    parts = rel.split("/")
    if root != "/tmp" and (any(p.startswith(".") for p in parts) or sensitive_in(rel)):
        return False
    real = os.path.realpath(os.path.join(root, rel))
    return real.startswith(os.path.realpath(root) + os.sep)


# 16 Dec 2026, rule B refused the viewer piped through `sed 's/"command": *//'`: sed with one single-quoted substitution and no file operand reads the pipe and nothing else. The
# script holds no `/` or `'` inside its parts (so the three `/` are the whole structure), no backslash (no escaped delimiter, no \n tricks) and only the g and i flags, so
# there is no `e` (run) and no `w` (write a file) flag; the quote is a single one, so the shell reads nothing inside it.
_PLAIN_SED = re.compile(r"^sed(?: -E)? 's/[^/'\\\n]+/[^/'\\\n]*/[gi]*'$")


def _plain_sed(seg):
    return bool(_PLAIN_SED.match(seg.strip()))


def _stdin_filter(seg):
    """Issue 351: True for a pattern-only grep (see _names_pattern_grep) or a head, tail, wc, sort or uniq with only its short flags and
    plain numbers: no file operand, no shell syntax, so it reads the pipe and nothing else."""
    if _names_pattern_grep(seg) or _plain_sed(seg):
        return True
    if re.search(r"[$`<>(){}\\#*?\[\]~=;&|\n\"']", seg):
        return False
    if not seg.isascii() or re.search(r"[\t\r\x0b\x0c]", seg):
        return False  # bash splits words on plain spaces and tabs only; any other space-like character would be part of a file name
    words = [w for w in seg.split(" ") if w]
    if not words or words[0] not in STDIN_FILTERS:
        return False
    flag = STDIN_FILTERS[words[0]]
    for k, w in enumerate(words[1:], 1):
        if flag.match(w):
            continue
        # a bare number is the count of a head or tail, and only straight after its -n or -c (anywhere else it would name a file)
        if words[0] in ("head", "tail") and re.fullmatch(r"\d+", w) and words[k - 1] in ("-n", "-c"):
            continue
        # cut -c 1-150: the character range, straight after its -c (anywhere else a word would name a file)
        if words[0] == "cut" and re.fullmatch(r"\d+(?:-\d*)?|-\d+", w) and words[k - 1] == "-c":
            continue
        # cut -f 1,3 and cut -d : : the field list or the one-character delimiter, straight after its -f or -d
        if words[0] == "cut" and ((words[k - 1] == "-f" and CUT_FIELD_LIST.fullmatch(w)) or (words[k - 1] == "-d" and CUT_DELIMITER.fullmatch(w))):
            continue
        return False
    return True


def viewer_output_only(cmd):
    """Issue 351: True when the whole command is one run of the redacting viewer whose masked output only goes where it cannot leak:
    through a pipe into stdin-only filters (grep for one pattern, head, tail, wc, sort, uniq), or into one file directly under /tmp
    (> or >>, then an optional 2>&1). Anything else around the viewer leaves the command checked as if there were no viewer."""
    s = cmd.strip()
    m = TMP_REDIRECT.match(s)
    if m:
        return (_view_out_ok(m.group("path")) and is_viewer_segment(m.group("head"))
                and not re.search(r"[|&;\n]", m.group("head")))
    # hub item C, 14 Dec 2026: `redact_view.py FILE 2>&1 | head -40 | cut -c1-150` was refused: the viewer's `2>&1` is a redirect, so no segment was the viewer. The stderr
    # merge only sends the viewer's own (masked) messages down the same pipe, so it is dropped here, right after the viewer and straight before the first pipe.
    s = VIEWER_STDERR.sub(r"\1", s, count=1)
    segs, ops = split_segments_ops(s)
    if len(segs) < 2 or any(op != "|" for op in ops[1:]) or not is_viewer_segment(segs[0]):
        return False
    return all(_stdin_filter(seg.strip()) for seg in segs[1:])


def _quoted_viewer_path(seg):
    """Issue 351: True when a quoted word of seg IS the viewer's file name, with or without a folder in front (python3 "/tmp/redact_view.py" FILE:
    a lookalike script). The name inside a longer quoted sentence (an issue body, a report line) is prose, not a run."""
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return True
    for k, w in enumerate(words):
        if not w.endswith("redact_view.py"):
            continue
        if not re.search(r"\s", w):
            return True
        # a word with a space in it (a folder named "x y") is prose unless a python interpreter is handed it as its script
        j = k - 1
        while j >= 0 and words[j].startswith("-"):
            j -= 1
        if j >= 0 and re.fullmatch(r"python[\d.]*", os.path.basename(words[j])):
            return True
    return False


# 14 Dec 2026, hub refusal 00820c5f (rule B): the note's name may be assigned on the heredoc's own line, `n=~/x.md; python3 - "$n" <<'EOF'` (group asg, its variable asgvar); it
# must be the same variable the head hands over (checked where the match is used), and its value is held to the same plain-note-name test as an assignment on a line of its own.
_TEXT_EDIT_HEREDOC = re.compile(r"(?m)^(?P<head>(?:cd[ \t]+[\w./~-]+[ \t]*&&[ \t]*)?(?:(?P<asg>(?P<asgvar>[a-z_][a-z0-9_]*)=[^\s;&|<>()'\"`$\\]+;[ \t]*)(?=python3?[ \t]+(?:-[IuB][ \t]+)*-[ \t]+\"\$(?P=asgvar)\"))?python3?[ \t]+(?:-[IuB][ \t]+)*-(?:[ \t]+\"\$(?P<var>[A-Za-z_]\w*)\")?[ \t]+<<[ \t]*(?P<q>['\"])(?P<tag>\w+)(?P=q))\n(?P<body>(?:(?!(?P=tag)$)[^\n]*\n)*)(?P=tag)$")
_TEXT_EDIT_METHODS = {"read", "write", "replace", "count"}


def _text_edit_only(body, argv=None, extended=False, paths_out=None):
    """True when a python program (a heredoc body) can do nothing but read one named file, replace and count text in it and write it back: no print, no import,
    no name, call or expression beyond that, and the file name is a plain string that names no sensitive file. Such a program cannot show or read a credential
    file, whatever its replacement strings say (guard-redesign refusal 7, 4 Dec 2026: str.replace on lock-steps.sh, the new text naming a settings file's path).
    The path a file is opened by must be a name whose every assignment is a plain string without a ~, $, glob character or sensitive word.
    extended is only for _row_edit_shape: the program may also open with encoding='utf-8', assert, and print fixed text and numbers. paths_out gets every path."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError):
        return False
    paths = {}  # name -> every constant assigned to it, or None when anything else is
    def plain_expr(node):
        if isinstance(node, ast.Constant):
            return isinstance(node.value, (str, int)) and not isinstance(node.value, bool) or node.value is None
        if isinstance(node, ast.Name):
            return isinstance(node.ctx, ast.Load)
        if isinstance(node, ast.Call):
            f = node.func
            utf8 = extended and isinstance(f, ast.Name) and f.id == "open" and all(
                k.arg == "encoding" and isinstance(k.value, ast.Constant) and k.value.value in ("utf-8", "utf8") for k in node.keywords)
            if node.keywords and not utf8:
                return False
            if isinstance(f, ast.Name) and f.id == "open":
                if not (1 <= len(node.args) <= 2) or not isinstance(node.args[0], ast.Name):
                    return False
                if len(node.args) == 2 and not (isinstance(node.args[1], ast.Constant) and node.args[1].value in ("r", "w", "a")):
                    return False
                return True
            if isinstance(f, ast.Attribute) and f.attr in _TEXT_EDIT_METHODS and plain_expr(f.value):
                return all(plain_expr(a) for a in node.args)
        return False
    def shown(node):  # what may be said aloud: fixed text, or a number counted from plain values
        if isinstance(node, ast.Constant):
            return isinstance(node.value, (str, int))
        if not isinstance(node, ast.Call) or node.keywords or len(node.args) != 1 or not plain_expr(node.args[0]):
            return False
        f = node.func
        return isinstance(f, ast.Name) and f.id == "len" or isinstance(f, ast.Attribute) and f.attr == "count" and plain_expr(f.value)
    def checked(node):
        if isinstance(node, ast.Compare):
            return all(plain_expr(n) or shown(n) for n in [node.left, *node.comparators])
        return shown(node)
    opened = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
            opened.add(node.args[0].id if node.args and isinstance(node.args[0], ast.Name) else None)
    for stmt in tree.body:
        if argv is not None and isinstance(stmt, ast.Import) and len(stmt.names) == 1 and stmt.names[0].name == "sys" and stmt.names[0].asname is None:
            continue  # (14 Dec 2026: `import sys` only to read the one file name the shell handed over, as sys.argv[1]; argv is that name, checked by the caller)
        if isinstance(stmt, ast.Assign):
            v = stmt.value
            is_argv = (argv is not None and isinstance(v, ast.Subscript) and isinstance(v.value, ast.Attribute) and v.value.attr == "argv"
                       and isinstance(v.value.value, ast.Name) and v.value.value.id == "sys" and isinstance(v.slice, ast.Constant) and v.slice.value == 1)
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name) or not (is_argv or isinstance(stmt.value, ast.Constant) or isinstance(stmt.value, ast.Call)):
                return False
            if not is_argv and not plain_expr(stmt.value):
                return False
            name = stmt.targets[0].id
            if extended and name in ("open", "print", "len"):
                return False
            if is_argv and paths.get(name, []) is not None:
                paths.setdefault(name, []).append(argv)
            elif isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str) and paths.get(name, []) is not None:
                paths.setdefault(name, []).append(stmt.value.value)
            else:
                paths[name] = None  # a name that is ever given anything but a plain string is no safe file name
        elif extended and isinstance(stmt, ast.Assert):
            if not checked(stmt.test) or not (stmt.msg is None or shown(stmt.msg)):
                return False
        elif extended and isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "print":
            if stmt.value.keywords or not all(shown(a) for a in stmt.value.args):
                return False
        elif isinstance(stmt, ast.Expr):
            if not plain_expr(stmt.value):
                return False
        else:
            return False
    for name in opened:
        values = paths.get(name)
        if name is None or not values:
            return False
        for value in values:
            if not value or re.search(r"[~$*?\[\]{}`\\]|\.\.", value) or sensitive_in(value):
                return False
        if paths_out is not None:
            paths_out.extend(values)
    return True


_OUTSIDE_PLAIN = {"cd", "echo", "printf", "grep", "egrep", "fgrep", "sed", "head", "tail", "wc", "ls", "cut", "sort", "uniq", "true", "pwd", "diff", "cmp", "stat"}


_NOTE_NAME = re.compile(r"(?:~/|\$HOME/|/)?[\w.+-][\w./+-]*\.(?:md|txt)")
_INSTALLED_SCRIPT = re.compile(r"~/\.claude/scripts/[\w.-]+\.sh")
_NOTE_VAR_REBINDER = re.compile(r"(?<![\w.$-])(?:read|mapfile|readarray|getopts|declare|typeset|local|export|readonly|unset|eval|source|for|select|let|set)(?![\w-])"
                                r"|printf[ \t]+-v|\(\(|\$\{[^}]*:?=|\$'|\w\[[^\]]*\]\+?=")


def _argv_note_value(cmd, var):
    """The file name that the shell variable var holds when `python3 - "$var" <<'TAG'` hands one note to a text-edit program (14 Dec 2026), or None. It must be assigned
    once, on a line of its own ahead of the program, to a plain name of a note (.md or .txt): at most ~/ or $HOME/ in front, then letters, digits and . / + - only; no
    ..; no sensitive name; HOME never assigned in the command (so ~ and $HOME stay the owner's home). The value returned has the leading ~/ or $HOME/ made /h/."""
    if re.search(r"(?<![\w$])HOME\+?=", cmd) or len(re.findall(r"(?<![\w$])" + re.escape(var) + r"\+?=", cmd)) != 1:
        return None
    m = re.search(r"(?m)^" + re.escape(var) + r"=((?:\$HOME/)?[^\s;&|<>()'\"`$\\]+)[ \t]*(?:;[ \t]*(?=python3?[ \t])|$)", cmd)  # (alone on its line, or ahead of the python3 - head on that line)
    if not m or not _NOTE_NAME.fullmatch(m.group(1)) or ".." in m.group(1) or sensitive_in(m.group(1)):
        return None
    return re.sub(r"^(?:~/|\$HOME/)", "/h/", m.group(1))


def _outside_runs_nothing(outside, scripts_ok=False, note_vars=frozenset()):
    """True when every command of the text around a text-edit heredoc is a plain reader (cd, echo, grep, sed without -i, head, wc, ls ..) or a shell run only for a
    syntax check (bash -n FILE): nothing there can run the file the program just wrote (blind review of 4 Dec 2026, item 3: `bash lock-steps.sh` after the edit).
    A command word with a slash, a variable or anything not listed here keeps the old answer."""
    if re.search(r"IFS", outside):
        note_vars = frozenset()  # (security review of the commit, 14 Dec 2026: with IFS changed an unquoted $n splits into words, so the note variable is no longer one plain word)
    if scripts_ok:
        outside = re.sub(r"(?<=\s)\d?>&\d(?=\s|\||$)", " ", outside)  # (2>&1 only copies one output to the other; the segment split would read its & as a command end)
    for seg in split_segments(outside):
        if not seg.strip():
            continue
        try:
            words = shlex.split(seg, posix=True)
        except ValueError:
            return False
        i = _command_index(words)
        if i >= len(words):
            continue
        word = words[i]
        if word in ("bash", "sh"):
            if words[i + 1:i + 2] != ["-n"]:
                return False
        elif scripts_ok and i == 0 and _INSTALLED_SCRIPT.fullmatch(word) and not re.search(r"[$`]|[<>]\(", seg) and all(re.fullmatch(r"[\w.-]*|\d?>&\d", a) for a in words[i + 1:]):
            continue  # (the program edited a plain note, never this script: an installed script of the owner's, run with plain words, reads nothing the note says)
        elif word not in _OUTSIDE_PLAIN:
            return False
        # 14 Dec 2026 (hub refusal 00820c5f): the note variable of a text-edit heredoc (a plain .md or .txt name, assigned once, checked by _argv_note_value) is a plain word whatever
        # shell reads it, so `grep -c TEXT $n` after the edit is no expansion that could run or name anything else; any other $ stays refused
        for v in note_vars:
            seg = re.sub(r"\$\{%s\}|\$%s(?![\w])" % (re.escape(v), re.escape(v)), "NOTE", seg)
        if re.search(r"`|\$\(|[<>]\(", seg) or re.search(r"[$`]|[<>]\(", blank_quotes(seg)):  # (the raw text first: fail closed whatever the quoting; third security review of PR 485)
            return False  # (also <( and >( : a process substitution runs its command; security review 2 of PR 485)  # (a $ inside single quotes, as in sed -n '/x/,$p', is text; blank_quotes keeps a double-quoted $( or backtick, and echo "$(cmd)" runs cmd)
        args = words[i + 1:]
        if word == "sed":
            # print-only: sed -n ADDRESS[,ADDRESS]p FILE.. ; any other script can hold an e or w command or an s///e flag (security review, 4 Dec 2026)
            addr = r"(?:\d+|\$|/[^/\\]*/)"
            if len(args) < 2 or args[0] != "-n" or not re.fullmatch(addr + "(?:," + addr + ")?p", args[1]) or any(a.startswith("-") for a in args[2:]):
                return False
        elif word == "sort" and any(a.startswith("-") for a in args):
            return False  # (--compress-program runs a program; -o writes a file)
        elif word in ("uniq", "stat", "ls", "diff", "cmp", "cut", "head", "tail", "wc", "grep", "egrep", "fgrep", "cd", "pwd", "true", "echo", "printf") and any(
                re.match(r"--(?:output|compress|exec|to-command|pre|files-from)\b", a) for a in args):
            return False
    return True


# 24 Dec 2026 (Jonathan: Voyager's refused edit to a row of the twin table). The whole command must be these lines and nothing else, so there is no room for a
# line that runs, plants or shows anything; a command of any other shape is judged exactly as before. No quote, $, brace or glob fits any line but grep's one
# single-quoted word, and every file is a note (.md or .txt), so no line can write a program or send a settings file.
_ROW_NOTE = r"(?:~/|/)?[\w.][\w./+-]*\.(?:md|txt)"
_ROW_ISSUE = r"[ \t]+\d+(?:[ \t]+(?:-R|--repo)[ \t]+[A-Za-z0-9][\w.-]*/[\w.-]+)?"
_ROW_TAIL = r"(?:[ \t]+2>(?:&1|/dev/null))?(?:[ \t]*\|[ \t]*(?:head|tail)[ \t]+-\d+)?[ \t]*"
_ROW_LINE = re.compile("|".join((
    r"gh[ \t]+issue[ \t]+view" + _ROW_ISSUE + r"[ \t]+--json[ \t]+body[ \t]+(?:-q|--jq)[ \t]+\.body[ \t]+>[ \t]*(?P<got>" + _ROW_NOTE + r")[ \t]*",
    r"gh[ \t]+issue[ \t]+(?:edit|comment)" + _ROW_ISSUE + r"[ \t]+(?:--body-file|-F)[ \t]+(?P<sent>" + _ROW_NOTE + r")" + _ROW_TAIL,
    r"gh[ \t]+issue[ \t]+view" + _ROW_ISSUE + r"(?:[ \t]+--comments)?" + _ROW_TAIL,
    r"(?:grep[ \t]+-[cn]|wc[ \t]+-[lc])(?:[ \t]+'(?!-)[^'\n]*')?[ \t]+(?P<read>" + _ROW_NOTE + r")" + _ROW_TAIL,
)))
_ROW_PYTHON = re.compile(r"python3(?:[ \t]+-[IB])*[ \t]+-[ \t]+<<[ \t]*'(\w+)'[ \t]*")


def _row_edit_shape(cmd):
    """cmd with its python bodies taken out when the whole of it is a row edit: fetch an issue body to a note, edit the note with a quoted python heredoc that is
    only a text edit (_text_edit_only, extended), check it, send it back. None for anything else."""
    if "<<" not in cmd or "python3" not in cmd:
        return None
    lines, kept, programs, i = cmd.split("\n"), [], 0, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        head = _ROW_PYTHON.fullmatch(line)
        if head:
            tag, start = head.group(1), i
            while i < len(lines) and lines[i] != tag:
                i += 1
            paths = []
            body = "\n".join(lines[start:i]) + "\n"
            # a program that names its own source encoding is not this shape
            if any(re.match(r"[ \t\f]*#.*coding[:=]", first) for first in re.split(r"\r\n?|\n", body)[:2]):
                return None
            if i >= len(lines) or not _text_edit_only(body, extended=True, paths_out=paths):
                return None
            if not all(re.fullmatch(_ROW_NOTE, p) and ".." not in p for p in paths):
                return None
            kept += [line, tag]
            programs += 1
            i += 1
            continue
        if line.strip(" \t"):
            m = _ROW_LINE.fullmatch(line)
            if not m or any(f and (".." in f or sensitive_in(f)) for f in m.group("got", "sent", "read")):
                return None
        kept.append(line)
    if not programs or _path_shadows_tool({"python3", "gh"}):
        return None
    return "\n".join(kept)


def _without_text_edit_programs(cmd):
    """cmd with the body of each quoted python heredoc that is only a text edit (_text_edit_only) taken out; cmd as it was when the command could make python
    something else, or when there is no such body.
    Blind review of 4 Dec 2026: the heredoc ends at the first line that is exactly its tag (as bash ends it, an empty body included); its first line is
    python3 [options] - alone, after at most one cd, with nothing after the tag; the lines before it are balanced quotes with no other heredoc (else the
    'heredoc' is inside a quoted string or another body); and the commands around it run nothing (_outside_runs_nothing)."""
    if "<<" not in cmd or "python" not in cmd:
        return cmd
    matches = list(_TEXT_EDIT_HEREDOC.finditer(cmd))
    if not matches:
        return cmd
    outside = _TEXT_EDIT_HEREDOC.sub(lambda m: m.group("head") + "\n" + m.group("tag"), cmd)  # (the command lines alone: a body's own read() is no shadowing)
    rest = _TEXT_EDIT_HEREDOC.sub(lambda m: m.group("asg") or "", cmd)  # (everything but the programs and their python3 - lines; a same-line assignment stays, so it is counted and read like one on its own line)
    # 14 Dec 2026 (hub refusal, a note edited with `python3 - "$f" <<'PY'`): the head may hand over one note's name in a shell variable (_argv_note_value); only then may an
    # installed script of the owner's run beside it, since the note is not that script
    # a same-line assignment must set the very variable the head hands over, else the head's variable is no checked note name
    argv = {m.start(): (_argv_note_value(cmd, m.group("var")) if m.group("var") and (not m.group("asg") or m.group("asgvar") == m.group("var")) else None) for m in matches}
    # Security review of PR 258: nothing beside the program may bind the note's variable another way (printf -v, read, declare, a for loop, eval ..) after its name was checked
    # (second review: a builtin spelled with quotes, p'rintf' -v, is not seen by name, so the variable's own name may stand once in the text around the programs, on its
    # assignment line, and nowhere else)
    # (third review: both checks run on the text with its quotes and backslashes taken out, the way the shell joins p'rintf' into printf)
    bare = re.sub(r"['\"\\]", "", rest)
    notes_only = (all(m.group("var") and argv[m.start()] for m in matches) and not _NOTE_VAR_REBINDER.search(rest) and not _NOTE_VAR_REBINDER.search(bare)
                  and all(len(re.findall(r"(?<![\w.$-])" + re.escape(m.group("var")) + r"(?![\w-])", bare)) == 1 for m in matches))
    if NAME_SHADOW.search(outside) or ALIAS_DEFINER.search(outside) or _path_shadows_tool({"python", "python3"}) or not _outside_runs_nothing(rest, scripts_ok=notes_only, note_vars=frozenset(m.group("var") for m in matches) if notes_only else frozenset()):
        return cmd
    out, last = [], 0
    for m in matches:
        before = cmd[last:m.start()]
        try:
            shlex.split(cmd[:m.start()], posix=True)
        except ValueError:
            return cmd
        if m.group("var") and not argv[m.start()]:
            out.append(cmd[last:m.end()])  # (a variable head whose value is not a plain note name: the program stays in the text)
        elif "<<" in cmd[:m.start()] or not _text_edit_only(m.group("body"), argv[m.start()]):
            out.append(cmd[last:m.end()])
        else:
            out.append(before + m.group("head") + "\n" + m.group("tag"))
        last = m.end()
    return "".join(out) + cmd[last:]


def _is_note_send(line, feeds, whole):
    """guard-328, 19 Dec 2026 (hub case): a prose note stored with `cat > "$CLAUDE_JOB_DIR/tmp/note.txt" <<'EOF'`, then the installed `lane.sh --send NAME "$(cat
    "$CLAUDE_JOB_DIR/tmp/note.txt")"` posts that note to another session. True for exactly that line: the installed lane.sh (_is_lane_send), one plain lane name, and one
    double-quoted word that is only `$(cat FILE)`, where FILE is written word for word as a file a feeder line of this command writes. The text goes into another session
    (whose own guard reads whatever it runs) and the send prints only its confirmation, as a lane start does; the caller then requires every file a feeder writes to be a
    prose file. `$(cat ~/.claude/settings.json)`, a second file word or any other text stays a command line that is scanned, so it is refused as before."""
    m = re.fullmatch(r"[ \t]*\S+[ \t]+--send[ \t]+[A-Za-z0-9][\w.@:-]*[ \t]+\"\$\(cat[ \t]+(\S+)\)\"[ \t]*", line)
    if not m:
        return False
    targets = {w for f in feeds for w in f.split()[1:] if w not in (">", ">>")}
    if m.group(1) not in targets:
        return False
    try:
        words = shlex.split(line, posix=True)
    except ValueError:
        return False
    return len(words) == 4 and _is_lane_send(words, line, whole)


_NOTE_VAR_HEAD = re.compile(r"[ \t]*([a-z][a-z0-9_]*)=\$\(cat[ \t]+<<(?:'(\w+)'|\"(\w+)\")[ \t]*")
_NOTE_POST_WORD = r"(?:[\w./~=:,@%+\-]+|\"[^\"$`\\\n]*\")"


def _is_note_var_post(line, note_vars):
    """True for `gh issue comment|create|edit` followed by plain words (no `--body...` option but the one below), then exactly one `--body "$NAME"` with NAME a variable kept
    from a quoted heredoc (guard-328 item 4), more plain words, and at most `2>&1` and `| tail -1`. gh issue posts the text and prints a link; nothing here runs the text."""
    m = re.fullmatch(r"[ \t]*gh[ \t]+issue[ \t]+(?:comment|create|edit)(?:[ \t]+(?!--body)" + _NOTE_POST_WORD + r")*[ \t]+--body[ \t]+\"\$([a-z][a-z0-9_]*)\""
                     r"(?:[ \t]+(?!--body)" + _NOTE_POST_WORD + r")*(?:[ \t]+2>&1)?(?:[ \t]*\|[ \t]*tail[ \t]+-1)?[ \t]*", line)
    return bool(m) and m.group(1) in note_vars


def _without_data_heredoc_bodies(cmd):
    """Hub item C, 14 Dec 2026: rule B read each line of a heredoc body as a command line, so a note appended with `cat >> hub-pending.md <<'EOF'` whose prose named a
    credential-bearing path and held a word that is also a reader's name (view, more, sort, join, paste, fold, source) was refused as a print of that file. The body of a
    heredoc whose line only stores or posts its input (split_data_heredocs: cat, tee, gh issue, git commit and the like; an interpreter, a shell, a pipe into one, a
    variable in front or any doubt is not data) is text, never a command and never a file name read, so it is left out of this check. The command line that feeds it
    stays checked in full (`cat ~/.claude/settings.json <<'EOF'` and `cat >> ~/.claude/settings.json <<'EOF'` still name the file), and a note stepped over by a
    substitution that could run it is put back. Rule A (a literal secret) and the token folder's own checks read the bodies elsewhere. Any failure reads the whole text."""
    if "<<" not in cmd:
        return cmd
    try:
        # Our own walk, with the shell's rule and an allowlist (three reviews of PR 255): a body ends at the FIRST line that is exactly its tag (split_data_heredocs takes the
        # last, so a bare `make` after a tag named `make` was hidden from it); the tag is quoted, because an unquoted body is expanded and can run; every line outside a
        # body is either a lone cat, tee or gh feeding line or a plain inert command, so nothing in the command can run or read back what was stored. Anything else,
        # a here-string, an unterminated body or a second command on a feeding line reads the whole text, as before.
        # Fourth review: the tag word ends right at its closing quote (`<<'EOF'x` is the word EOFx); a feeding line holds only plain words and `>` or `>>`, never a quote,
        # `#`, backslash (a continuation joins the next line, so a "body" would be commands), `$` or backtick, which are the ways a line can differ between this walk and the
        # shell; and gh is limited to the issue forms that only post text (gh alias, gh api and gh extension can run things, gh pr create can run a git hook).
        quoted = r"(?<!<)<<(-?)[ \t]*(?:'(\w+)'|\"(\w+)\")(?=[ \t]|$)"
        # guard-328, 19 Dec 2026: a file may also be named as one double-quoted word that starts with a plain variable and goes on in plain path words
        # (`cat > "$CLAUDE_JOB_DIR/tmp/note.txt" <<'EOF'`). Inside double quotes the variable is one word, never split or globbed, and a feeder only writes it; every
        # file a feeder writes still has to be a prose file before a lane start or a note send may stand beside it (below).
        # Braces both present or both absent (hub review of PR 482): an unbalanced `"${X/note.txt"` makes bash read on across lines for the closing brace, so the quoted
        # heredoc after it is never seen and its "body" runs as commands.
        feeder = (r"[ \t]*(?:cat|tee|gh[ \t]+issue[ \t]+(?:create|comment|edit))"
                  r"(?:[ \t]+(?:>>?[ \t]*)?(?:[\w./~=:,@%+\-]+|\"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\})(?:/[\w./~=:,@%+\-]+)*\"))*[ \t]*")
        inert = r"[ \t]*(?:ls|echo|pwd|date|true|wc|head|tail|stat|test|cd|mkdir)(?:[ \t]+[\w./~=:,@%+\-]+)*[ \t]*"
        lines = cmd.split("\n")
        kept = []
        feeds, starts_lane = [], False
        note_vars = set()
        i = 0
        # guard-328, 22 Dec 2026 (the hub's `gh issue edit` job line): the body may also be one double-quoted command substitution that only prints a quoted heredoc,
        # `--body "$(cat <<'EOF'` ... `EOF` and then a line that is exactly `)"`. Bash prints the body as one word and runs nothing in it, as with the stdin form. The line is
        # kept as `gh issue ... --body X`, so the words before --body are read as plain words as before; anything else on either line, or a second command after the `)"`, reads the whole text.
        subst = re.compile(r"([ \t]*gh[ \t]+issue[ \t]+(?:create|comment|edit)(?:[ \t]+[\w./~=:,@%+\-]+)*)[ \t]+--body[ \t]+\"\$\([ \t]*cat[ \t]+<<[ \t]*'(\w+)'[ \t]*")
        while i < len(lines):
            line = lines[i]
            # guard-328 item 4, 21 Dec 2026 (hub case): `body=$(cat <<'EOF'` ... `EOF` then a lone `)`, kept in a lowercase variable that a later `gh issue comment|create|edit`
            # line posts as its one `--body "$body"`. The quoted body is stored text, the substitution only runs cat on it, and the post prints at most a link. The text
            # stands as the neutral line `body=data`; any other use of the name, a second assignment, or anything after the `)` reads the whole text, as before.
            nv = _NOTE_VAR_HEAD.fullmatch(line)
            if nv:
                var, tag = nv.group(1), nv.group(2) or nv.group(3)
                j = i + 1
                while j < len(lines) and lines[j] != tag:
                    if lines[j].startswith(tag):
                        return cmd  # (inside `$( )` bash may end the body at `EOF)`; a line that only starts with the tag is not a body line this walk can vouch for)
                    j += 1
                if var in note_vars or j + 1 >= len(lines) or lines[j + 1] != ")":
                    return cmd
                note_vars.add(var)
                kept.append(var + "=data")
                i = j + 2
                continue
            if note_vars and _is_note_var_post(line, note_vars):
                kept.append(line)
                i += 1
                continue
            if (sm := subst.fullmatch(line)):
                j = i + 1
                while j < len(lines) and lines[j] != sm.group(2):
                    if lines[j].lstrip("\t").startswith(sm.group(2)):  # `EOF)"` ends the note early in some bash versions and what follows runs: not the plain shape (security review of PR 662)
                        return cmd
                    j += 1
                if j + 1 >= len(lines) or lines[j + 1] != ")\"":
                    return cmd
                feeds.append(sm.group(1))
                kept.append(sm.group(1) + " --body X")
                i = j + 2
                continue
            if "<<" in line:
                decls = re.findall(quoted, line)
                rest = re.sub(quoted, " ", line)
                if not decls or "<<" in rest or not re.fullmatch(feeder, rest):
                    return cmd
                feeds.append(rest)
                kept.append(line)
                for dash, t1, t2 in decls:
                    tag = t1 or t2
                    i += 1
                    while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != tag:
                        i += 1
                    if i >= len(lines):
                        return cmd
                i += 1
                continue
            if line.strip() and not re.fullmatch(inert, line):
                # Hub case, 18 Dec 2026: a prose note, then `lane.sh --engine opencode NAME` that starts the lane on it. The start hands the note to another session as its
                # prompt (that session's own guard reads whatever it runs) and prints nothing, like `lane.sh --send`, so it may stand beside a stored note: only the installed
                # lane.sh, started the plain way (_is_lane_start), and only while every file a feeder here writes is a prose file, so no note can be the lane.sh it starts
                try:
                    is_start = _is_lane_start(shlex.split(line, posix=True), line, "\n".join(kept + [line]))  # (the lines outside every body: a body line is prose, not a command that sets HOME)
                except ValueError:
                    is_start = False
                if not is_start and not _is_note_send(line, feeds, "\n".join(kept + [line])):
                    return cmd
                starts_lane = True
            kept.append(line)
            i += 1
        joined = "\n".join(kept)
        if any(len(re.findall(r"\$\{?" + v + r"(?![\w])", joined)) > 1 for v in note_vars):
            return cmd
        if starts_lane:
            for f in feeds:
                for w in f.split()[1:]:
                    if w not in (">", ">>") and not w.strip('"').lower().endswith(NOTE_FILE_EXT):
                        return cmd
        return "\n".join(kept)
    except Exception:
        return cmd


_INERT_WORD = re.compile(r"^[\w./~*?@%+:,-]+$")
_INERT_FIRST = {"ls", "wc", "pwd"}


def _inert_statement(stmt):
    """True for a statement that only changes folder, lists names or counts, then at most filters its own output: `cd DIR`, `ls ... | grep -c .`, `wc -c FILE`. Plain
    words only (no quote, substitution, variable, redirect but a 2>/dev/null), and ls and wc cannot print a file's text, so a credential file's name beside them is a name."""
    s = re.sub(r"[ \t]2>/dev/null(?=[ \t]|$)", "", stmt.strip())
    segs, ops = split_segments_ops(s)
    if not segs or any(op != "|" for op in ops[1:]):
        return False
    words = segs[0].split()
    if not words or words[0] not in _INERT_FIRST or not all(_INERT_WORD.match(w) for w in words[1:]):
        return False
    # Only short option letters: a long option can take a file as its input (`wc --files0-from FILE` prints each name in FILE, here the whole credential file, in its error).
    if any(w.startswith("-") and not re.match(r"^-[A-Za-z0-9]+$", w) for w in words[1:]):
        return False
    return all(_stdin_filter(seg.strip()) for seg in segs[1:])


def _viewer_with_inert_statements(cmd):
    """True when the command is statements joined by `;`, `&&` or a newline, where each is an inert statement (see above) or a viewer_output_only pipe, and at least one
    is the viewer's. The viewer is named by its absolute path (is_viewer_segment), so a folder change before it cannot change which script runs, and nothing else here can
    define an alias, function or PATH. 16 Dec 2026: `cd DIR; ls | grep -c .; wc -c f; viewer FILE | grep ...` was refused as mixed."""
    segs, ops = split_segments_ops(cmd.strip())
    stmts, cur, pending = [], [], False
    for seg, op in zip(segs, ops):
        if not cur and not stmts:
            cur = [seg]
        elif op == "|":
            cur.append(seg)
        elif op in (";", "\n"):
            stmts.append(cur)
            cur = [seg]
        elif op == "&" and seg.strip() == "" and not pending:
            pending = True  # the first & of &&
        elif op == "&" and pending:
            pending = False  # the second &: a new statement starts here
            stmts.append(cur)
            cur = [seg]
        else:
            return False
    if pending:
        return False
    stmts.append(cur)
    stmts = [" | ".join(x).strip() for x in stmts if " | ".join(x).strip()]
    if len(stmts) < 2 or len(stmts) > 12:
        return False
    viewer = 0
    for st in stmts:
        if _inert_statement(st):
            continue
        if not viewer_output_only(st):
            return False
        viewer += 1
    return viewer > 0


def _without_grep_flags(segs):
    """The command's segments joined as `rest` is, but a plain grep segment (grep, egrep, fgrep or rg first, no substitution, redirect or heredoc in it) has its option words
    taken out: `grep -c TEXT FILE` counts lines and `-c` is not an interpreter's eval flag. 16 Dec 2026: such a grep ahead of a `python3 TOOL --help | head` made the whole
    command read as `python3 -c` over a text that only named the settings file. Every other segment, a grep with a `$`, backtick, parenthesis or `<`, and every `<<`
    stay as written, so a real `python3 -c` or heredoc still counts."""
    out = []
    # A line ending in a backslash continues into the next segment, so a "grep" that starts a segment may really be an argument of the command before it
    # (`python3 -W \<newline>grep -c CODE`): then no flag is taken out anywhere.
    continued = any(s.rstrip().endswith("\\") for s in segs)
    for seg in segs:
        words = seg.split()
        if not continued and words and words[0] in NAME_GREPS and not re.search(r"[$`()<]", seg):
            seg = INTERP_EVAL.sub("", seg)
        out.append(seg)
    return "\n".join(out)


def _unclosed_expansion(seg):
    """Issue 483: True when a segment ends inside a `${`, a `$(` or a backtick that bash has not closed yet. Bash keeps reading for the closer on the lines
    below, so a quoted heredoc that follows is never opened and its "body" runs as commands: a line with a closer, a `cat` of a credential file, then a line
    with a lone quote pairs the two quotes for the splitter and for blank_quotes, which then read the `cat` as quoted prose. Text this walk cannot place is
    not blanked: the caller keeps the refusal.
    A small walk with a stack of what is open, the way bash reads it (reviews of the first two versions: a single quote inside double quotes is a letter, so
    stripping `'...'` pairs could remove the `${` itself, and a lone `)` or `}` written inside quotes balances a plain count while the expansion stays open).
    A quote opened inside an open `${` or `$(` is a quote again; a backslash skips the next character outside single quotes. Only an open expansion counts,
    not a quote left open (a stray apostrophe in prose is not a reason). It decides only when the command also names a credential file.
    `$'...'` is read to its own closing quote, a backslash inside it escaping the next character (issue 499); one that never closes, or that holds an escaped
    quote (`\'`, where the splitter pairs quotes differently from bash), keeps the refusal.
    The walk does not know two things, so the moment it meets one it stops trusting itself and keeps the refusal: a `#` that starts a word while a `$(` or
    backtick is open (a comment: its quote or closer is not read), and a `case` word there (its pattern `a)` closes nothing).
    Outside any substitution a `#` is read by where it stands. Plain letters: `$#`, `${#x}`, a `#` inside quotes, and a `#` inside a word (after a letter, an
    escaped character or the closer of a substitution: `a#`, `a\\ #`, `$(true)#`). A `#` that starts a word (the start of the text, or after a blank or one of
    ; & | < > ( ) is a comment: when it ends the segment the walk stops there (issue 499); with lines after it in the same segment the refusal is kept; and a `#`
    after a `)` that closed no substitution (a subshell, a case pattern, an array) keeps the refusal, because the walk cannot tell comment from letter there.
    (`((` is not read here at all: the splitter gives up at it earlier, so such a command is refused before this walk, case r502-arith-hash-refuse.)
    `$[` is the old arithmetic opener and keeps reading for its `]` like the others."""
    stack, i, n, escaped = [], 0, len(seg), -1  # escaped: the place of the last character a backslash escaped
    last_close = -1  # the place where a `)` or backtick last closed a substitution (a `#` right after it is a letter of the same word)
    pending = None  # issue 488: (delimiter word, strip leading tabs) of a quoted heredoc opened inside a `$(` or backtick, whose body starts at the next line break
    while i < n:
        c = seg[i]
        top = stack[-1] if stack else None
        j = i + 1
        if c == "$" and top != "'":
            while seg[j:j + 2] == "\\\n":
                j += 2  # bash removes a backslash-newline before it reads what follows a dollar sign (fourth blind review: `$\<newline>{` is `${`)
        nxt = seg[j:j + 1]
        word_start = i == 0 or seg[i - 1] in " \t\n;&|()<>`"  # every shell metacharacter: a `#` after any of them starts a comment (`$#` and `${#` follow `$` and `{`)
        if top == "'":
            if c == "'":
                stack.pop()
        elif c == "\n" and pending is not None:
            if top not in (None, "(") or "`" in stack:
                return True  # a line break inside a quote, a brace or a backtick while a heredoc waits: the walk cannot place the body
            word, tabs = pending
            pending = None
            k = i + 1
            while k <= n:
                e = seg.find("\n", k)
                e = n if e < 0 else e
                line = seg[k:e].lstrip("\t") if tabs else seg[k:e]
                if line == word:
                    break
                if e >= n:
                    return True  # no delimiter line in this text: the walk cannot place the body
                k = e + 1
            else:
                return True
            if re.search(r"[\"']", seg[i + 1:k]):
                # (security review of PR 506, finding a: bash skips the body, but the splitter and blank_quotes pair a quote in it with a later quote, so a lone `"` in the
                # body and an `echo "` further down hid a `cat` of the credential file between them as quoted prose. A body that holds a quote keeps the refusal.)
                return True
            i = e - 1 if e < n else n  # the line break after the delimiter line is read next (or the text ends)
        elif c == "\\":
            escaped = i + 1
            i += 1
        elif c == "$" and nxt == "'" and top != '"':
            # A `$'` outside quotes opens an ANSI string, where a backslash escapes the next character. Issue 499: the walk reads the string to its real closing quote
            # and goes on after it, so `printf $'ok\n'` no longer refuses. Two shapes keep the refusal: a string that never closes in this text, and one that holds an
            # escaped quote (`\'`): the splitter and blank_quotes end a quote at that quote, bash does not, so they pair the later quotes wrongly and can hide a real
            # command as prose (`echo $'\''`, a line with a cat of the file, a line with a lone quote). (Inside double quotes `$'` is two letters, and `'^x$'` ends a quote,
            # which the branch above handles.)
            k = j + 1
            while k < n and seg[k] != "'":
                if seg[k] == "\\" and seg[k + 1:k + 2] == "'":
                    return True
                k += 2 if seg[k] == "\\" else 1
            if k >= n:
                return True
            i = k
        elif top in ("(", "`") and c == "<" and seg[i:i + 3] == "<<<":
            i += 2  # a here-string reads one word, not a body
        elif top in ("(", "`") and c == "<" and re.match(r"<<-?[ \t]*[\"'\\A-Za-z_]", seg[i:i + 40]):
            # Issue 488: a heredoc inside an open `$(` or backtick. Bash reads its body as text up to the delimiter line, so a `)` in the body closes nothing; a walk that
            # read the body as command text would close the expansion early. A quoted delimiter (`'EOF'`, `"EOF"`, `\EOF`) is read as bash does: the body is skipped at the
            # next line break, up to the line that is only the delimiter. An unquoted delimiter (the body expands `$(` and backticks), one with no delimiter line in this
            # text, or an odd shape keeps the refusal. (`$((1<<2))` has a digit after the `<<` and is plain arithmetic.)
            m = re.match(r"<<(-?)[ \t]*(?:'([A-Za-z0-9_]+)'|\"([A-Za-z0-9_]+)\"|\\([A-Za-z0-9_]+))(?=[ \t\n;&|<>)`]|$)", seg[i:])
            # (security review of PR 506: the word must end there. `<<'EOF'x` is the delimiter `EOFx` for bash, and a quoted part joined to another part is one word, so
            # any such form keeps the refusal.)
            if not m or pending is not None or "`" in stack:
                return True  # (hub blind review of PR 506: bash ends a backtick substitution at the first unescaped backtick and tracks no heredocs or quotes there, so a backtick
                # inside the body closes it and the lines after it run; a heredoc met while a backtick is anywhere in the stack keeps the refusal)
            pending = (m.group(2) or m.group(3) or m.group(4), m.group(1) == "-")
            i += m.end() - 1
        elif top in ("(", "`") and word_start and (c == "#" or re.match(r"case\b", seg[i:i + 5])):
            return True  # a comment or a case pattern inside a substitution: the walk cannot read either
        elif top is None and c == "#" and seg[i - 1:i] == ")" and last_close != i - 1:
            return True  # a `#` after a `)` that closed no substitution here (a subshell, a case pattern, an array or extglob): the walk cannot tell a comment from a letter (automated review of the PR 502 fix)
        elif top is None and c == "#" and (i == 0 or seg[i - 1] in " \t\n;&|<>("):
            # Hub blind review of PR 502: a `#` right after the closer of a `$(` or backtick (`$(true)#`) is still inside the same word for bash, so it is a letter, not a
            # comment. A comment starts at index 0, or after a blank or one of ; & | < > (. The wider `word_start` set stays for the check inside a substitution, where a
            # `#` that is not a comment only makes the walk refuse.
            if "\n" in seg[i:]:
                return True  # a top-level comment with more lines after it in the same segment: a quote inside the comment is not a quote for bash, but the splitter
                # paired it with a later one and swallowed the lines between (a `true # "`, a cat of the file, an `echo "`)
            if i == 0 or escaped != i - 1:  # hub review of PR 502: escaped starts at -1, so at i == 0 the test alone was False and a comment at the very start did not stop the walk
                break  # issue 499: a comment that ends the segment is plain text to the end, so a lone backtick or `${` in it opens nothing; the walk stops here
            # (security review of PR 502: a `#` right after an escaped metacharacter, `a\ #`, is a letter in a word, not a comment; the walk goes on reading)
        elif c == "'" and top != '"':
            stack.append("'")
        elif c == '"':
            if top == '"':
                stack.pop()
            else:
                stack.append('"')
        elif c == "$" and nxt in ("{", "(", "["):
            stack.append(nxt)
            i = j  # j is the opener's own place, past any backslash-newline
        elif c == "`":
            if top == "`":
                stack.pop()
                last_close = i
            else:
                stack.append("`")
        elif (c == "}" and top == "{") or (c == "]" and top == "["):
            stack.pop()
        elif c in "([{" and top == c:
            stack.append(c)  # bash reads these with a matched-pair count: `$[a[1]`, `${x:-{y}` and `$((1))` each need their inner opener closed too (third blind review)
        elif c == ")" and top == "(":
            stack.pop()
            last_close = i
        i += 1
    return any(s in "{[(`" for s in stack)


def _without_continuations(cmd):
    """The command with every backslash-newline taken out except inside single quotes (bash joins the two lines before it reads anything, in or out of double
    quotes; inside single quotes the pair is two letters). An escaped backslash before a newline (`\\\\` then a line break) is not a continuation. Only the
    unclosed-expansion check reads this text, never the splitter that decides the segments."""
    out, i, n, q = [], 0, len(cmd), None
    while i < n:
        c = cmd[i]
        if q == "'":
            if c == "'":
                q = None
        elif c == "\\":
            if cmd[i + 1:i + 2] == "\n":
                i += 2
                continue
            out.append(c + cmd[i + 1:i + 2])
            i += 2
            continue
        elif c == '"':
            q = None if q == '"' else (q or '"')
        elif c == "'" and q is None:
            q = "'"
        out.append(c)
        i += 1
    return "".join(out)


def _expansion_never_closes(segs, ops):
    """Issue 483: True when an expansion opened in one segment is not closed by the end of the command. The splitter cuts at a pipe, a semicolon, an ampersand and
    a newline even inside a `$(`, so `n=$(grep -c x f || echo 0)` is two segments and the first ends inside the open `$(`. The segments are joined again (each
    with the separator that stood in front of it) until the walk finds the expansion closed, and only the joined text is judged; a run that never closes keeps
    the refusal (review of the fifth version: a plain substitution with an or-or, a pipe, an and-and or a line break was refused, and main allowed it)."""
    run = None
    for seg, op in zip(segs, ops):
        run = seg if run is None else run + op + seg
        if not _unclosed_expansion(run):
            run = None
    return run is not None


def prints_sensitive(cmd):
    global _GREP_PATTERNS_ARE_DATA
    _GREP_PATTERNS_ARE_DATA = _grep_patterns_are_data(cmd)
    try:
        return _prints_sensitive(cmd)
    finally:
        _GREP_PATTERNS_ARE_DATA = False


def _prints_sensitive(cmd):
    shaped = _row_edit_shape(cmd)
    cmd = _without_text_edit_programs(cmd) if shaped is None else shaped
    cmd = _without_data_heredoc_bodies(cmd)
    if viewer_output_only(cmd) or _viewer_with_inert_statements(cmd):
        return None
    all_segs, all_ops = split_segments_ops(cmd)
    # The viewer's exemption holds only when EVERY part of the command is a run of the viewer: any other part (a cd, an
    # export, an alias, a function, a changed PATH) could change what "python" or the script is, and a list of such
    # words is never complete. Mixed with anything else, the whole command is checked as if there were no viewer.
    segs = [] if all(is_viewer_segment(seg) for seg in all_segs) else all_segs
    rest = "\n".join(segs)  # the command with the viewer's own segments taken out
    whole = sensitive_in(rest)
    if not whole:
        return None
    if INTERP.search(blank_quotes(rest)) and INTERP_EVAL.search(_without_grep_flags(segs)):
        return whole
    if "\\\n" in cmd:
        # Fifth blind review of PR 485: the splitter ends a segment at a backslash-newline, so an unquoted `$`, backslash-newline, `{` was cut between the dollar
        # sign and its opener and the walk lost it. Bash joins the lines first, so for this one check the text is joined first too.
        j_segs, j_ops = split_segments_ops(_without_continuations(cmd))
        j_segs = [] if all(is_viewer_segment(seg) for seg in j_segs) else j_segs
        if _expansion_never_closes(j_segs, j_ops):
            return whole
    if _expansion_never_closes(segs, all_ops):
        return whole  # issue 483: the segments below were cut where a quote pair hides the real commands
    for k, seg in enumerate(segs):
        label = sensitive_in(seg, allow_throwaway=False)  # the whole line was refused the allowance above: no part of it gets the allowance on its own
        if not label:
            continue
        # issue 267: a pattern-only grep fed by one plain ls or find over a single pipe searches names, it does not read the credential file
        # only when the whole command is exactly that one pipe of two commands: an earlier function, alias, PATH change or other
        # segment could make ls or grep run something else (security review of PR 268)
        if (k > 0 and all_ops[k] == "|" and len([s for s in all_segs if s.strip()]) == 2
                and _names_producer(segs[k - 1]) and _names_pattern_grep(seg)):
            continue
        # issue 53: a git grep that searches for a module's name (api-key-rotation) prints lines of tracked files and reads no key file. Skipped only when
        # nothing in the command can have made `git` another program (a function, alias, search-path change or a planted file: the same test the notes use)
        if _git_grep_pattern_only(seg) and _names_cannot_change(cmd) and not _path_shadows_tool({"git"}):
            continue
        # guard-328 item 4: a plain grep whose pattern is the only place a credential file is named searches for a name. Same condition as the git grep above: nothing in the
        # command can have made grep, rg or xargs another program. The segment that feeds it (ls, gh pr diff, cat FILE) is looked at in its own turn of this loop.
        if _grep_pattern_names_only(seg) and _names_cannot_change(cmd) and not _path_shadows_tool({"grep", "rg", "xargs"}):
            continue
        scan = seg if SHELL_C.search(seg) else blank_quotes(seg)
        if GIT_PRINT.search(scan) or REDIR_IN.search(scan) or "redact_view.py" in scan or ("redact_view.py" in seg and _quoted_viewer_path(seg)):
            return label  # (a segment that names the viewer but is not the real one is a lookalike script; in a quoted sentence the name is prose)
        verbs = set(VERB.findall(scan))
        if _cmp_prints_bytes_in(scan):
            verbs.add("cmp")  # `cmp -l FILE X` prints the byte values that differ, so a file named beside it is read to the screen (plain cmp prints one offset)
        if SHELL_C.search(seg) and verbs:
            return label
        if verbs - {"grep", "rg"}:
            return label
        if verbs and not GREP_QUIET.search(scan):
            return label
    return None


# Issue 456: `date` with a plain format prints digits, colons and dashes only, never a slash, a dot, a letter, a space or a newline, and the only option is -u. So
# `~/n-$(date +%H%M).md` names one file in one folder, exactly as `~/n-1234.md` does.
# Blind and automated reviews of 629f1b7: a letter or a dot written in the format is printed as written, so `tok$(date +en).json` spelled `token.json` and `+..` printed
# a parent folder. The format may hold only conversions that print digits (and the sign of %z), with `-`, `:`, `_` and digits written between them, and it is required:
# a bare `date` prints words and spaces. Nothing here can print a letter, a dot, a slash or a space.
# Only spaces and tabs may stand inside the substitution (a newline ends a command in bash), and the format's own `-` `:` `_` are kept when it is written out (a
# dash makes a range and colons a class inside a glob bracket), each conversion becoming a 0. (Second blind review of 629f1b7.)
_DATE_FORMAT = r"[ \t]+\+((?:[0-9:_-]|%[YymdHMSjsUWuwIGgNTFRz])+)"
_PLAIN_DATE_SUBST = re.compile(r"\$\([ \t]*date(?:[ \t]+-u)?" + _DATE_FORMAT + r"[ \t]*\)|`[ \t]*date(?:[ \t]+-u)?" + _DATE_FORMAT + r"[ \t]*`")
# a file named date written or linked anywhere (a path word, an assignment, a redirect target, or the target of a copy, move, link, install, download or tee)
_DATE_PLANTED = re.compile(r"[/=]date(?![\w-])|>\s*date(?![\w-])|(?<![\w.-])(?:cp|mv|ln|install|tee|curl|wget|rsync|dd|ditto)\b[^\n;&|]*(?<![\w.-])date(?![\w-])")


# Something that makes a body code and not a note: punctuation code needs, a path, or a word that plants, links, redefines or runs. KNOWN COST, accepted: a
# variable-named note that holds one of these (a path, a parenthesis) keeps the old strict reading when its file name has a date in it.
_OPAQUE_CODE_SIGN = re.compile(r"[()\[\]{}$`;|&<>=\\/~*]|\b(?:ln|cp|mv|install|tee|alias|function|eval|source|export|exec|PATH|import|open|date)\b", re.I)


def _blank_plain_date(cmd):
    """cmd with each `$(date FORMAT)` or backtick `date FORMAT` (plain format, see _PLAIN_DATE_SUBST) written as a digit, so the reading below sees the name typed
    out; cmd itself when there is none, or when the command could make `date` something else (an alias, a function, a changed search path or hash, a file
    named date planted or linked, a tool planted for a heredoc) or reads strictly for any other reason."""
    if "date" not in cmd:
        return cmd
    def blank(m):
        # A substitution that stands as a whole word (a command word, a glob option, a cd target) is left as written: only one glued into a word, as in
        # n-$(date +%H%M).md, is a part of a name. Review of 629f1b7: `$(date +%H); cat ...` reads as a number, but a planted date could print any word there.
        before = cmd[m.start() - 1] if m.start() else " "
        after = cmd[m.end()] if m.end() < len(cmd) else " "
        edge = " \t\n;&|(){}<>=\"'"  # (a quote or an equals sign also stands at a word's edge: "$(date +%H)", x=$(date +%s))
        if before in edge and after in edge:
            return m.group(0)
        return re.sub(r"%.", "0", m.group(1) or m.group(2))  # (%H-%M is written 0-0: the format's own literal characters stay)

    norm = _PLAIN_DATE_SUBST.sub(blank, cmd)
    if norm == cmd or _path_shadows_tool() or _path_shadows_tool({"date"}):  # (a date planted ahead of the system one by an earlier call)
        return cmd
    # The command lines alone: a quote in a note's body must not make these tests fail closed on the whole text. A comment or a heredoc body that is not a known
    # note (`opaque`: a variable-named note's body, an interpreter's or a shell's code) could plant or redefine date where these tests do not look (review of
    # 629f1b7), so the rewrite is made only when every such row is plain prose: no code punctuation, no path, no word that plants or redefines a tool.
    code, _bodies, opaque, _send = split_data_heredocs(norm)
    if any(_OPAQUE_CODE_SIGN.search(row) for row in opaque):
        return cmd
    if _DATE_PLANTED.search(code) or _DATE_PLANTED.search(re.sub(r"[\\'\"]", "", code)) or not _names_cannot_change(code) or _could_plant_tool(code):
        return cmd
    return norm


_RESOLVE_MODULE = []


def _resolve_module():
    """secret_resolve.py beside this file, loaded once. None when it is missing or does not load: the old rules then decide alone, as before it existed."""
    if not _RESOLVE_MODULE:
        mod = None
        try:
            path =os.path.join(os.path.dirname(os.path.realpath(__file__)), "secret_resolve.py")
            spec = importlib.util.spec_from_file_location("secret_resolve", path)
            if spec and spec.loader and os.path.isfile(path):
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
        except Exception:
            mod = None
        _RESOLVE_MODULE.append(mod)
    return _RESOLVE_MODULE[0]


def _resolver_allows(cmd, cwd):
    """Resolve, then decide (the lane's cause-and-design.md). True only when secret_resolve.allow_proof reads the whole command and proves that no file it opens
    is the mail token's folder, so a rule G refusal that came from the words alone is lifted. It never adds a refusal, and any error or doubt is False."""
    try:
        mod = _resolve_module()
        if mod is None:
            return False
        ok, _why = mod.allow_proof(cmd, cwd=cwd, home=os.path.expanduser("~"), shadowed=_path_shadows_tool)
        return bool(ok)
    except Exception:
        return False


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# The guard re-scope (Jonathan, 9 Dec 2026: "the guard is always getting in my way of legitimate work I need to do, and we just end up bypassing it ... it's mainly for
# Coop Work ... fix [it] so that it's not trying to micromanage everything outside of the coop"). In 30 days 343 rule G and 45 rule B refusals were mostly words
# that merely sat in a command. Outside the co-op's folders rules G and B now refuse only what a command really opens:
#   G  a file operand that resolves into the mail token's folder (secret_resolve.classify), or a command it cannot read whose raw text names that folder;
#   B  a reader's file argument (shlex words, not words anywhere in the text) that is a credential file.
# A command the checks cannot read is allowed and noted in secret-guard.log (a warning, no command text). Inside the co-op folders (the folders list of the private
# ~/.config/afa/coop-scrubber.json, by the working folder or by a folder the command names), and whenever that list cannot be read, every rule keeps its old strict
# reading. Rules A, C, D, E, F, P and the Gmail send address are unchanged everywhere.

def _coop_patterns():
    """The co-op folder patterns of the private scrubber config, or None when they cannot be read (the old strict reading then applies everywhere)."""
    try:
        path = os.path.expanduser("~/.config/afa/coop-scrubber.json")
        with open(path, encoding="utf-8") as fh:
            folders = json.load(fh).get("folders")
        if not isinstance(folders, list) or not folders:
            return None
        return [f for f in folders if isinstance(f, str) and f.strip()]
    except Exception:
        return None


def _in_coop_scope(cmd, cwd):
    """True when the call is co-op work (or when that cannot be told): the working folder is in a co-op folder, or the command names one."""
    pats = _coop_patterns()
    if pats is None:
        return True
    home = os.path.expanduser("~")
    expanded = [os.path.expanduser(p) for p in pats]
    forms = set()
    for c in (cwd or os.getcwd(),):
        forms.add(os.path.normpath(c))
        try:
            forms.add(os.path.realpath(c))
        except OSError:
            pass
    for form in forms:
        parts = form.split("/")
        for i in range(2, len(parts) + 1):
            anc = "/".join(parts[:i]) or "/"
            if any(fnmatch.fnmatchcase(anc, p) for p in expanded):
                return True
    text = cmd if isinstance(cmd, str) else ""
    for p in pats:
        rel = p[2:] if p.startswith("~/") else None
        if rel is None:
            rel = os.path.relpath(p, home) if p.startswith(home + "/") else None
        if rel is None:
            continue
        body = re.escape(rel).replace(r"\*", r"[\w.-]*")
        tail = "" if rel.endswith("*") else r"(?![\w-])"
        if re.search(r"(?:~|\$HOME|\$\{HOME\}|" + re.escape(home) + r")/" + body + tail, text):
            return True
    return False


def _scope_warning(what):
    log_error("secret-guard scope: %s was allowed outside the co-op folders (the call could not be read; no command text kept)" % what)


_PIECE_JOINERS = re.compile(r"""['"`+,()\[\]{}%\\$~.\s/]""")


def _interpreter_joins_mail_folder(cmd):
    """Issue 46 (gap A of the tower's notes): the program text an interpreter is given (python3 -c, node -e, perl -e, ruby -e, or a heredoc fed to one) can spell the
    mail token's folder in pieces that are joined only when the program runs ('/.config/afa/gm' + 'ail/token.json', os.path.join(h, '.config', 'afa', 'gmail')), so no word of
    the command names the folder and the word-by-word reading never sees it. True when an interpreter is named, the folder is NOT spelled whole anywhere in the text (a
    whole spelling is judged by the rules above, which also know the harmless cases), and the text with every quote, plus, comma, bracket, dot, slash and blank taken out
    holds `config` + `afa` followed by `gmail` or `token`: the folder's name cut into pieces. Prose that only talks about the folder is a whole spelling, so it never
    reaches here; a program that names ~/.config/afa/ and no gmail or token piece (channel-watch.json) is not touched."""
    if not _INTERPRETER.search(cmd):
        return False
    if re.search(r"\.config/afa/gmail|afa/gmail", gmail_norm(cmd)):
        return False
    squashed = _PIECE_JOINERS.sub("", cmd).lower()
    return bool(re.search(r"configafa.*?(?:gmail|token)", squashed))


def _names_mail_folder_raw(cmd):
    """The raw text of an unreadable command names the mail token's folder, spelled out, with a glob, or split into variable parts."""
    try:
        mod = _resolve_module()
        if mod is not None and mod.mentions(cmd, gmail_norm, strict_glob=True):
            return True
    except Exception:
        return True
    if GMAIL_DIR.search(gmail_norm(cmd)):
        return True
    # the config folder named bare, or with a glob or variable after it, beside the words gmail or token (cd ~/.config/afa; cat gmail/token*); a named file of
    # another kind inside it (~/.config/afa/channel-watch.json) is not the mail folder
    for m in re.finditer(r"\.config/afa(?![\w.-])(/?)([^\s;&|<>()'\"`]*)", cmd):
        nxt = m.group(2)
        if not m.group(1) or nxt == "" or re.search(r"[*?\[{$]", nxt) or nxt.split("/")[0] == "gmail":
            if re.search(r"gmail|token", cmd, re.I):
                return True
    return False


# The operating system's own answer about the mail token's folder (Jonathan, 4 Dec 2026, "Lock with the OS"; the hub's ask of 14 Dec 2026 for the refused read of a
# failed-test log, whose command used ${var// /-} and could not be read). Reading a command's words to guess whether it opens the folder is what makes false
# refusals, and on a machine without the private co-op list every call is read in the strict way. The kernel does not guess: for each place the folder can be it
# says "no such folder" (nothing to read or copy), "you may not enter it" (a folder owned by another user, such as the lane account's view of the owner's home), or
# "open". Asked fresh on every refusal, never remembered. Only a folder that is not open lifts the refusal of a read; a Gmail send address stays refused everywhere.
def _mail_folder_candidates():
    """Every place a mail token folder can be reached from this process: our own, the one AFA_GMAIL_DIR names, and each other user's home we can list."""
    out = [os.path.expanduser("~/.config/afa/gmail")]
    if os.environ.get("AFA_GMAIL_DIR"):
        out.append(os.path.expanduser(os.environ["AFA_GMAIL_DIR"]))
    for base in ("/home", "/mnt/c/Users", "/Users"):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        out.extend(os.path.join(base, n, ".config", "afa", "gmail") for n in names)
    out.append("/root/.config/afa/gmail")
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _blocker_is_not_ours(path):
    """For a path whose lstat said "permission denied": walk down from / to the first folder we may not enter, and say True only when it is a real folder owned
    by another user. A folder we own (or any doubt) is False: the owner can chmod it back, so it proves nothing."""
    try:
        if os.geteuid() == 0:
            return False
        cur = "/"
        for part in [p for p in path.split("/") if p]:
            nxt = os.path.join(cur, part)
            if not os.access(cur, os.X_OK, effective_ids=True):
                st = os.lstat(cur)
                return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_uid != os.geteuid()
            cur = nxt
        return False
    except OSError:
        return False


def _mail_folder_state(path):
    """What the kernel says about one folder for this process: "absent", "locked" or "open". Any doubt is "open"."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except PermissionError:
        # a folder above it refuses us the way in: that is a lock only when the folder that refuses is someone else's (we, or root, could open or change one we own)
        return "locked" if _blocker_is_not_ours(path) else "open"
    except OSError:
        return "open"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "open"
    uid = os.geteuid()
    if uid == 0 or st.st_uid == uid:
        return "open"         # the owner (or root) can open it, or change who can: no lock
    try:
        if os.access(path, os.X_OK, effective_ids=True) or os.access(path, os.R_OK, effective_ids=True):
            return "open"
    except OSError:
        return "open"
    return "locked"


def _can_make_folder(path):
    """True when this process could create `path`: the nearest folder above it that exists lets us write and enter."""
    cur = os.path.dirname(path)
    while cur and cur != os.path.dirname(cur):
        try:
            os.lstat(cur)
        except FileNotFoundError:
            cur = os.path.dirname(cur)
            continue
        except OSError:
            return False
        return os.access(cur, os.W_OK | os.X_OK, effective_ids=True)
    return False


def _kernel_lifts_mail_rule(cmd=None):
    """True when the operating system says this account cannot open the mail token folder, so rule G's text-based refusal steps aside for every command. The
    command is not read at all: a lock the kernel enforces holds for every spelling of every command, and a parser of command text kept losing to a new spelling
    (six blind reviews of PR 246, each finding one; Jonathan rejected that treadmill on 4 Dec 2026 in favour of the OS lock). The places that prove it are our own
    ~/.config/afa/gmail and the one AFA_GMAIL_DIR names. Each must be locked (a folder we may not enter) or missing and not ours to create (a command could
    otherwise make it); a missing one we could create means no lift. At least one must be locked: a machine where every folder is merely missing has nothing
    locked, and keeps the strict reading (the lock is install_mail_lock.py, a person's step). Every other candidate (other users' homes, /root) can only take the
    lift away, when it is open: a folder we cannot enter because of a parent folder proves nothing about the primary places. Any error or doubt is False. A Gmail
    send address is refused elsewhere and never reaches this question."""
    try:
        primary = [os.path.expanduser("~/.config/afa/gmail")]
        if os.environ.get("AFA_GMAIL_DIR"):
            primary.append(os.path.expanduser(os.environ["AFA_GMAIL_DIR"]))
        locked = False
        for p in _mail_folder_candidates():
            state = _mail_folder_state(p)
            if state == "open":
                return False
            if p not in primary:
                continue
            if state == "locked":
                locked = True
            elif _can_make_folder(p):
                return False
        return locked
    except Exception:
        return False


def _scoped_gmail_verdict(cmd, cwd, old):
    """Outside the co-op folders: the old verdict `old` (a non-send rule G refusal) stands only for a proven read or a command that cannot be read and names the folder."""
    try:
        mod = _resolve_module()
        if mod is None or not hasattr(mod, "classify"):
            return old
        verdict, _why = mod.classify(cmd, cwd=cwd, home=os.path.expanduser("~"), shadowed=_path_shadows_tool)
    except Exception:
        return old
    if verdict == "clear":
        return None
    if verdict == "hit":
        return old
    # a web address is text to the shell and opens no local file (file:// is not one of these schemes, so a file URL still counts). An address with a . or ..
    # segment, a %2e, or a backslash is not blanked: as a word it can still be a path that climbs back to the mail folder.
    def _blank_web(m):
        a = m.group(0)
        return a if re.search(r"(?:^|/)\.{1,2}(?:/|$)|%2e|\\", a, re.I) else " "
    if _names_mail_folder_raw(re.sub(r"\b(?:https?|wss?)://[^\s'\"`;|&<>()]+", _blank_web, cmd)):
        return old
    _scope_warning("rule G")
    return None


_READ_VERBS = frozenset(("cat", "tac", "head", "tail", "less", "more", "nl", "grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "gawk", "cut", "sort", "uniq", "wc",
                         "strings", "xxd", "od", "hexdump", "base64", "jq", "yq", "bat", "diff", "cmp", "paste", "column", "fold", "tee"))
_PATTERN_FIRST = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "gawk"))
_PREFIX_WORDS = frozenset(("sudo", "env", "command", "nohup", "time", "exec", "builtin"))
_HEREDOC = re.compile(r"<<-?[ \t]*(?:'([A-Za-z_][\w]*)'|\"([A-Za-z_][\w]*)\"|\\?([A-Za-z_][\w]*))")


def _drop_heredoc_bodies(text):
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = _HEREDOC.search(line)
        i += 1
        if m:
            tag = m.group(1) or m.group(2) or m.group(3)
            while i < len(lines) and lines[i].strip() != tag:
                i += 1
            i += 1
    return "\n".join(out)


def _shell_words(text):
    """The command's words as a shell would split them, one list per simple command (a newline, ; & | ( ) end one). Raises ValueError when a quote does not close."""
    lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
    lex.whitespace_split = True
    lex.whitespace = " \t\r"
    segs, cur = [], []
    for tok in lex:
        if tok and all(ch in ";&|()\n" for ch in tok):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        segs.append(cur)
    return segs


def _credential_file_args(words, depth=0):
    """The label of the first credential file a reader's file argument names in one simple command, else None."""
    i = 0
    while i < len(words) and (re.fullmatch(r"[A-Za-z_]\w*=.*", words[i]) or words[i] in _PREFIX_WORDS or words[i].startswith("-") and i > 0 and words[i - 1] in _PREFIX_WORDS):
        i += 1
    if i < len(words) and words[i] == "timeout":
        i += 2
    if i >= len(words):
        return None
    verb = os.path.basename(words[i])
    args = words[i + 1:]
    if verb in ("bash", "sh", "zsh", "dash") and depth < 2 and "-c" in args:
        k = args.index("-c")
        if k + 1 < len(args):
            try:
                for seg in _shell_words(args[k + 1]):
                    hit = _credential_file_args(seg, depth + 1)
                    if hit:
                        return hit
            except ValueError:
                return None
        return None
    # an input redirect names a file the command reads, whatever the command is (the redirect operator itself was split off as its own word by the caller)
    if verb == "git" and args and args[0] in ("show", "diff", "cat-file", "blame"):
        for a in args[1:]:
            if not a.startswith("-") and sensitive_in(a):
                return sensitive_in(a)
        return None
    if verb not in _READ_VERBS:
        return None
    skip_pattern = verb in _PATTERN_FIRST and not any(a in ("-e", "-f", "--regexp", "--file") or a.startswith("--regexp=") or a.startswith("--file=") for a in args)
    for a in args:
        if a.startswith("-") and a != "-":
            continue
        if skip_pattern:
            skip_pattern = False
            continue
        label = sensitive_in(a)
        if label:
            return label
    return None


_INTERPRETER = re.compile(r"(?<![\w./-])(?:python[\d.]*|node|ruby|perl)(?![\w-])")
_FILE_READ_CALL = re.compile(r"\b(?:open|readFile|readFileSync|read_text|read_bytes|File\.read|IO\.read)\s*\(")
_STRING_LITERAL = re.compile(r"""(['"])((?:(?!\1)[^\n])+?)\1""")


_PY_STRING_CUTTING = re.compile(r"\.\s*(?:split|rsplit|splitlines|partition|rpartition|replace|strip|lstrip|rstrip|join|find|rfind|index|rindex|translate|encode|decode|"
                                r"removeprefix|removesuffix|format|format_map|expandtabs|center|ljust|rjust|zfill|lower|upper|title|swapcase|casefold|capitalize|"
                                r"findall|finditer|match|search|sub)\s*\(|\[|%|\*|\bre\b|\b(?:chr|ord|bytes|bytearray|map|filter|iter|next|format|str|slice|operator|itertools|functools)\b")
# Fail closed (second security review of 238): a sentence is prose only when every file-read call of the program opens a plain string literal. open(a_name_or_expression),
# read_text(), readFile(...) and the like could take their file from anywhere, so they keep the literal a name.
_PY_LITERAL_OPEN = re.compile(r"\bopen\s*\(\s*(['\"])[^'\"\n\\]*\1\s*[,)]")   # the whole first argument is one plain literal (no + or % after it, no escapes inside)
# Fail closed (fourth security review of 238): no denylist of modules. A prose program may use the builtins only, so any import (os, io, shutil, sqlite3, zipfile, any name) turns the exemption off.
_PY_OTHER_READERS = re.compile(r"\bimport\b|\b(?:shutil|fileinput|linecache|codecs|sendfile|copyfile\w*|pathlib|Path|glob|scandir|walk|listdir|FileIO|mmap|sqlite3|zipfile|tarfile|shlex|textwrap|configparser|dotenv)\b")


def _reads_only_literal_files(cmd):
    return all(_PY_LITERAL_OPEN.match(cmd, m.start()) for m in _FILE_READ_CALL.finditer(cmd))


def _is_prose_literal(text):
    """True when a string literal of a program is a sentence that only MENTIONS a credential file's name (hub refusal 13 Dec 2026: a Python string in a hand-off note, "...or read
    .env files"), not a file the program can open. A sentence has at least three words; a name that points at a file has a path mark (/, \\ or ~) in its own word; a string that
    reads as a reader command with a credential file argument ("head -3 .env") is a command, not prose. Anything else, a one- or two-word string, stays a name."""
    words = text.split()
    if len(words) < 3:
        return False
    if any(sensitive_in(w) and re.search(r"[/\\~]", w) for w in words):
        return False
    return not _credential_file_args(words)


def _scoped_credential_read(cmd):
    """Outside the co-op folders, rule B's refusal stands only when a reader's file argument is a credential file. A command with a quote that does not close cannot be
    read: allowed with a warning."""
    try:
        text = _drop_heredoc_bodies(cmd)
        # an input redirect (cat < .env, wc -l <.env) is a read of that file by any command
        for m in re.finditer(r"(?<![<\w])<[ \t]*([^\s;&|<>()'\"]+)", text):
            label = sensitive_in(m.group(1))
            if label:
                return label
        for seg in _shell_words(text):
            label = _credential_file_args(seg)
            if label:
                return label
        # a program run by an interpreter (a heredoc or -c text) that opens a credential file named as a string in its own text is a read of that file too
        if _INTERPRETER.search(cmd) and (_FILE_READ_CALL.search(cmd) or _PY_OTHER_READERS.search(cmd)):
            # a sentence is let through only in a plain python program: no other interpreter named, and no word that can start a command or run built code (_PY_DENIED_WORDS),
            # since a string handed to a shell call can be a command whatever it reads like
            # A sentence that the program can cut a file name out of (a string method, a subscript or slice, re, chr, bytes) is not prose either (security review of 238).
            prose_ok = (all(m.group(0).startswith("python") for m in _INTERPRETER.finditer(cmd)) and not _PY_DENIED_WORDS.search(cmd)
                        and not _PY_STRING_CUTTING.search(cmd) and not _PY_OTHER_READERS.search(cmd) and _reads_only_literal_files(cmd))
            for m in _STRING_LITERAL.finditer(cmd):
                label = sensitive_in(m.group(2))
                if label and not (prose_ok and _is_prose_literal(m.group(2))):
                    return label
    except ValueError:
        # a quote the strict split cannot follow (bash's $'\'' reads as an open quote there) must not hide a credential file: read the words loosely, a
        # quote or $ at a word's edge dropped, and refuse when a reader's file argument is one
        try:
            for part in re.split(r"[;&|()\n]", _drop_heredoc_bodies(cmd)):
                words = [w.strip("$'\"`\\") for w in part.split()]
                label = _credential_file_args([w for w in words if w])
                if label:
                    return label
        except Exception:
            pass
        _scope_warning("rule B")
        return None
    return None


def evaluate(payload):
    """Return (rule, reason) to block, or None to allow."""
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_input", {}), dict):
        raise ValueError("unexpected payload shape")
    tool, ti = payload.get("tool_name"), payload.get("tool_input") or {}
    global _CWD
    _CWD = payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload.get("cwd", "").startswith("/") else None
    if tool == "Bash" and isinstance(ti.get("command"), str):
        cmd = ti["command"]
        if process_listing_in(cmd):
            return "P", ("secret-guard: this would print process command lines. Use the redacting helper "
                         "%s instead." % PROCESS_HELPER)
        s = find_secret(cmd)
        if s:
            return "A", ("secret-guard: rule A, this command contains a literal secret (%s). "
                         "Never put secrets inline in commands; read them from a file or env var "
                         "inside a script, and reference them as $VAR." % s)
        # issue 55: a link made by this same call is not on disk yet, so a glob through it was read as reaching nothing; no later reading may lift the refusal either.
        # Read before gmail_credential_use so that the refusing function is still among the last true returns the report of a refused call names (issue 414 test)
        linked = _link_made_then_glob(cmd)
        g = gmail_credential_use(_blank_plain_date(cmd), payload.get("cwd"))
        if linked and not g:
            g = "folder"
        if g and g != "send" and not linked:
            # 7 Dec 2026, hub refusal 9da78c21: the double-quoted message of the installed lane.sh --send NAME "text" is typed into another session and read by no shell here, so the
            # words in it (tmux, read, a \$) are not commands. The refusal is judged again with each such message emptied; every other word of the command still counts, and a
            # "send" verdict above never gets this second look.
            blanked = _without_lane_messages(cmd)
            if blanked != cmd and not gmail_credential_use(_blank_plain_date(blanked), payload.get("cwd")):
                g = None
        if g and g != "send" and not linked and _resolver_allows(cmd, payload.get("cwd")):
            g = None  # the command's own files were resolved and none is the mail token's folder (secret_resolve.py); rules B and E still look below
        if g and g != "send" and not linked and _kernel_lifts_mail_rule(cmd):
            # gmail_credential_use answers "folder" from its early branches, before it looks for a send address, so a command that names both would lose
            # the send refusal here: look at the whole text for one (strict on purpose; only a command that was refused already gets this look)
            if _names_send_in_any_reading(cmd):
                g = "send"
            else:
                _scope_warning("rule G (the operating system shows no open mail token folder)")
                g = None
        if not g and _interpreter_joins_mail_folder(cmd):
            g = "folder"  # issue 46: an interpreter's program text that builds the mail folder's name from pieces (no word of the command names it)
        coop = _in_coop_scope(cmd, payload.get("cwd"))
        if g and g != "send" and not coop:
            g = _scoped_gmail_verdict(cmd, payload.get("cwd"), g)  # the guard re-scope: outside the co-op, only a proven read (or an unreadable call that names the folder)
        if g == "send":
            return "G", ("secret-guard: rule G, this command names a Gmail send address. The mail tool makes drafts and never "
                         "sends; the owner sends from Gmail's own page.")
        if g:
            return "G", ("secret-guard: rule G, this would read or copy the mail token's folder. That token can send mail. "
                         "Use python3 ~/.claude/scripts/gmail_api.py, or inspect a file with redact_view.py.")
        p = prints_sensitive(cmd)
        if p and not coop:
            p = _scoped_credential_read(cmd)  # the guard re-scope: outside the co-op, only a reader's real credential-file argument
        if p:
            return "B",("secret-guard: this would print a credential-bearing file (%s). %s" % (p, HINT))
        for f in reader_targets(cmd, payload.get("cwd")):
            where = secret_in_file(f)
            if where:
                return "E", RULE_E % (f, where)
    elif tool == "Read" and isinstance(ti.get("file_path"), str):
        if gmail_path_hit(ti["file_path"]):
            return "G", ("secret-guard: rule G, Read of the mail token's folder is blocked. That token can send mail. "
                         "Inspect a file with python3 ~/.claude/scripts/redact_view.py.")
        p = sensitive_in(ti["file_path"])
        if p:
            return "C", ("secret-guard: Read of a credential-bearing file (%s) is blocked. %s" % (p, HINT))
        where = secret_in_file(ti["file_path"])
        if where:
            return "E", RULE_E % (ti["file_path"], where)
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        # What a session writes: a token-shaped value (a known key prefix, a private key, a JWT, a webhook address) is refused.
        # The name=value rule is not used here: code and tests set names like token= all the time.
        path = ti.get("file_path") or ti.get("notebook_path")
        if isinstance(path, str) and gmail_path_hit(path):
            return "G", ("secret-guard: rule G, writing into the mail token's folder is blocked. That token can send mail.")
        texts = [ti.get("content"), ti.get("new_string"), ti.get("new_source")]
        texts += [e.get("new_string") for e in ti.get("edits") or [] if isinstance(e, dict)]
        for t in texts:
            if isinstance(t, str):
                label = find_token(t)
                if label:
                    return "F", ("secret-guard: rule F, this %s would write what looks like a real secret (%s) into a file. "
                                 "Put the value in an environment variable or a private config file and reference it by name; "
                                 "for a test, build a made-up value at run time." % (tool, label))
    elif tool == "Grep":
        if ti.get("output_mode") == "content" and (gmail_path_hit(ti.get("path"), content_search=True)
                                                    or GMAIL_DIR.search(gmail_norm(str(ti.get("glob") or "")))):
            return "G", ("secret-guard: rule G, Grep content output on the mail token's folder is blocked. That token can "
                         "send mail. Use output_mode files_with_matches or count.")
        p = sensitive_in("%s %s" % (ti.get("path") or "", ti.get("glob") or ""))
        if p and ti.get("output_mode") == "content":
            return "D", ("secret-guard: Grep content output on a credential-bearing file (%s) is "
                         "blocked (use output_mode files_with_matches or count). %s" % (p, HINT))
        if ti.get("output_mode") == "content" and isinstance(ti.get("path"), str):
            where = secret_in_file(ti["path"])
            if where:
                return "E", RULE_E % (ti["path"], where)
    return None


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except Exception as e:
        log_error("secret-guard internal error: %s: %s" % (type(e).__name__, e))
        return 0  # nothing that names a tool arrived, so there is nothing to judge
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_input", {}), dict):
        log_error("secret-guard internal error: unexpected payload shape")
        return 0
    try:
        res = evaluate(payload)
    except Exception as e:
        # A call the guard could not read is refused, never allowed: a command built to make the reading crash must not get past it
        # (workspace issue 93). The cause goes to the log, never the command text.
        log_error("secret-guard internal error: %s: %s" % (type(e).__name__, e), payload)
        print("secret-guard: this call could not be read safely, so it is refused. Make the command simpler, or read the file "
              "with python3 ~/.claude/scripts/redact_view.py. The cause is in ~/.local/share/claude-hooks/secret-guard.log.", file=sys.stderr)
        return 2
    if res:
        log_block(payload, res)
        record_guard_refusal(payload, res[0])
        print(res[1], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
