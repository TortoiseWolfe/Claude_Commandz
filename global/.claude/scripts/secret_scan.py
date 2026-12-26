#!/usr/bin/env python3
"""One secret-scan command: gitleaks plus known_secrets_scan.py, names only. No model.

The two git modes below are the commit and push check (git_secret_hook.py calls them; install_commit_check.py puts it live).
They look only at the lines a change ADDS, and add a third check: a literal value given to a name like PASSWORD, SECRET,
TOKEN or KEY in a settings file (secret_literals.py), and a real .env file.

Before a push the rule is two checks: gitleaks (finds secrets by shape) and known_secrets_scan.py (finds this machine's real
values, so a bare password gets caught too). This runs both the same way every time and prints only the rule, the file and
the line, never the matched text.

  secret_scan.py                scan what is in the git index of the current repo (what a commit would contain)
  secret_scan.py --index        same, spelled out
  secret_scan.py PATH [PATH]    scan these files or folders as they are
  secret_scan.py --staged       the lines the next commit would add, run inside the repo
  secret_scan.py --pushed NAME  the lines of every commit about to be pushed to remote NAME; git's pre-push lines on stdin

The git modes name file, line and kind, never the value. The one way to excuse a false alarm is one reviewed line in the
repo's .gitleaksignore, committed with the change; the refusal prints the line. A real value from this machine's env files
is excused only in ~/.config/known-secrets/ignore.txt, as before.

Output, one line per finding:
  gitleaks  <rule>  <file>:<line>
  known     <env file> <KEY>: <path>        (known_secrets_scan.py prints key names, never values)
and a last line: "secret_scan: clean" or "secret_scan: N finding(s)".
Exit codes: 0 = clean; 1 = a finding; 2 = a check could not run (a check that did not run is never "clean").

gitleaks runs from the local program when there is one (PATH, then ~/.local/bin), else in Docker with a timeout and a read-only
mount. Reviewed false positives stay in the repo's .gitleaksignore, which gitleaks reads from the scanned folder.
Test hooks: GITLEAKS and KNOWN_SECRETS_SCAN name the two programs.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT = 600


def find_gitleaks():
    forced = os.environ.get("GITLEAKS")
    if forced:
        return [forced]
    found = shutil.which("gitleaks") or str(Path.home() / ".local/bin/gitleaks")
    return [found] if Path(found).exists() else None


def run_gitleaks(target, workdir, extra=()):
    """Findings as (rule, file, line) from gitleaks run over TARGET (a folder or file); None when it could not run."""
    report = Path(workdir) / "gitleaks-report.json"
    local = find_gitleaks()
    flags = ["--no-banner", "--redact", "--report-format", "json"] + list(extra)
    t0 = Path(target).resolve()
    # Run from inside the scanned folder and name it ".", so a finding's file is a relative path: that is how the reviewed
    # false positives in .gitleaksignore are written ("<file>:<rule>:<line>"), and an absolute path would never match them.
    cwd = t0 if t0.is_dir() else t0.parent
    sub = "." if t0.is_dir() else t0.name
    # gitleaks reads a rules file named .gitleaks.toml from the folder it scans, so the scanned text could switch its own rules
    # off. The pre-push hook uses the default rules; so does this: a folder that carries its own rules file is refused, not trusted.
    if (cwd / ".gitleaks.toml").exists():
        print("secret_scan: the scanned folder has its own .gitleaks.toml, which could switch rules off; not trusting it", file=sys.stderr)
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITLEAKS_CONFIG")}
    if local:
        cmd = local + ["dir", sub] + flags + ["--report-path", str(report)]
    else:
        if not shutil.which("docker"):
            print("secret_scan: no gitleaks program and no docker", file=sys.stderr)
            return None
        # Run as the caller, so the 0700 work folder needs no wider permission for the container to write its report.
        cmd = ["timeout", str(TIMEOUT), "docker", "run", "--rm", "--user", "%d:%d" % (os.getuid(), os.getgid()),
               "-w", "/scan", "-v", "%s:/scan:ro" % cwd,
               "-v", "%s:/out" % workdir, "zricethezav/gitleaks:latest", "dir", sub] + flags + ["--report-path", "/out/gitleaks-report.json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT + 30, cwd=str(cwd), env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("secret_scan: gitleaks did not run: %s" % e, file=sys.stderr)
        return None
    if r.returncode not in (0, 1) or not report.exists():
        # never echo its output: a failing run can quote the text it matched
        print("secret_scan: gitleaks failed (exit %d)" % r.returncode, file=sys.stderr)
        return None
    try:
        items = json.loads(report.read_text() or "[]")
    except ValueError:
        print("secret_scan: gitleaks wrote a report that is not JSON", file=sys.stderr)
        return None
    return [(str(i.get("RuleID", "?")), str(i.get("File", "?")), i.get("StartLine", 0), i.get("EndLine", 0)) for i in items]


def run_known(target):
    """Lines from known_secrets_scan.py (names only) and its exit code; None when it could not run."""
    prog = os.environ.get("KNOWN_SECRETS_SCAN") or str(Path.home() / ".claude/scripts/known_secrets_scan.py")
    if not Path(prog).exists():
        print("secret_scan: known_secrets_scan.py not found", file=sys.stderr)
        return None
    try:
        # --strict is what the pre-push hook passes: it walks every folder and counts an unreadable file as a finding,
        # so a file this scan could not open never reads as clean.
        r = subprocess.run([sys.executable, "-I", prog, "--strict", str(target)], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        print("secret_scan: known_secrets_scan.py did not run: %s" % e, file=sys.stderr)
        return None
    if r.returncode == 0:
        return []
    if r.returncode == 1:
        return [ln for ln in r.stdout.splitlines() if ln.strip()]
    print("secret_scan: known_secrets_scan.py failed (exit %d)" % r.returncode, file=sys.stderr)
    return None


def scan(target, workdir):
    g = run_gitleaks(target, workdir)
    k = run_known(target)
    if g is None or k is None:
        return 2
    for rule, f, line, _end in g:
        print("gitleaks  %s  %s:%s" % (rule, f, line))
    for ln in k:
        print("known     %s" % ln)
    n = len(g) + len(k)
    print("secret_scan: clean" if n == 0 else "secret_scan: %d finding(s)" % n)
    return 1 if n else 0


# ---- the git modes: only the lines a change adds ----

ZERO = "0" * 40
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)
ODD_BREAKS = re.compile("[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")
ENV_LINE = re.compile(r"^\s*(?:export\s+)?[A-Za-z_][\w.-]*\s*=(.*)$")
# A rule name is hyphenated words ("generic-api-key"), so a key pasted where the rule goes does not pass for one.
RULE_WORD = rb"(?:[a-z]+[0-9]{0,2}|1password)"
FINGERPRINT = re.compile(rb"(?:[0-9a-f]{40}:)?[^\s:#](?:[^:\r\n]*[^\s:])?:(?:secret-check:[0-9a-f]{16}|(?:jwt|"
                         + RULE_WORD + rb"(?:-" + RULE_WORD + rb")+):[0-9]{1,7})\r?")         # a line number; a long run of digits is an ID


def unjoined(data):
    """The ignore file as gitleaks is to read it. A line that is exactly one fingerprint ("<file>:secret-check:<16 hex>")
    reads to gitleaks as a name given a secret, so in such a line, and no other, the colons become spaces. Every other
    character stays, so a key with a shape of its own is still found; one that only its "name:" gave away is not."""
    return b"\n".join(ln.replace(b":", b" ") if FINGERPRINT.fullmatch(ln) else ln for ln in data.split(b"\n"))


class CannotRun(Exception):
    """A check that did not run. Its message never carries file content."""


def git(*args, **kw):
    r = subprocess.run(["git", "-c", "core.quotepath=false"] + list(args), capture_output=True, **kw)
    if r.returncode != 0:
        raise CannotRun("git %s failed (exit %d)" % (args[0], r.returncode))
    return r.stdout


def decode(data):
    """Text whose lines are git's lines (split at newline only)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        text = data.decode("utf-8", "surrogateescape")
    return ODD_BREAKS.sub(" ", text.replace("\r\n", "\n"))


class Item:
    """One added piece of one file (or one message): the whole text, and the numbers of the lines that are new."""

    def __init__(self, commit, path, data, added=None):
        self.commit, self.path, self.data = commit, path, data
        self.text = decode(data)
        self.lines = self.text.split("\n")
        self.added = set(range(1, len(self.lines) + 1)) if added is None else {n for n in added if 1 <= n <= len(self.lines)}


def raw_diff(out):
    """{new path: (old sha, new sha)} from git's -z raw diff output. Submodules and deletions carry nothing new."""
    fields, found, i = out.split(b"\0"), {}, 0
    while i < len(fields) and fields[i].startswith(b":"):
        _old_mode, new_mode, old, new, status = fields[i][1:].split()
        two = status[:1] in (b"R", b"C")
        path = os.fsdecode(fields[i + 2 if two else i + 1])
        if two:
            import secret_literals as lit
            if lit.file_class(os.fsdecode(fields[i + 1])) != lit.file_class(path):
                old = b"0" * 40         # renamed into a kind of file that is judged differently: every line is new
        i += 3 if two else 2
        if status[:1] != b"D" and new_mode != b"160000":
            found[path] = (old.decode(), new.decode())
    return found


def added_lines(old, new):
    """The numbers of the lines in blob `new` that blob `old` did not have; None means all of them."""
    if not old.strip("0"):
        return None
    out = git("diff", "-U0", "--inter-hunk-context=0", "--text", "--no-color", "--no-ext-diff", "--no-textconv", old, new)
    nums = set()
    for m in HUNK.finditer(out):
        start, count = int(m.group(1)), 1 if m.group(2) is None else int(m.group(2))
        nums.update(range(start, start + count))
    return nums


def items_from(commit, diffs):
    """diffs: one raw_diff per parent. A line is new only when it is new against every parent (so a merge is quiet)."""
    items = []
    for path in set.intersection(*[set(d) for d in diffs]):
        new, added = diffs[0][path][1], None
        for d in diffs:
            got = added_lines(*d[path])
            if got is not None:
                added = got if added is None else added & got
        if added is not None and not added:
            continue
        items.append(Item(commit, path, git("cat-file", "blob", new), added))
    return items


def staged_items():
    head = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], capture_output=True).returncode == 0
    parents = ["HEAD" if head else EMPTY_TREE]
    # git merge runs its hook before MERGE_HEAD exists; it names the merged commits in GITHEAD_<sha> instead.
    parents += [k[8:] for k in os.environ if re.match(r"^GITHEAD_[0-9a-f]{40}$", k)]
    merge_head = Path(os.fsdecode(git("rev-parse", "--git-path", "MERGE_HEAD")).strip())
    if merge_head.exists():
        parents += merge_head.read_text().split()
    return items_from(None, [raw_diff(git("diff-index", "--cached", "--raw", "--no-abbrev", "-z", "-M", p)) for p in parents])


def commit_items(commit):
    parents = git("rev-list", "--parents", "-n", "1", commit).decode().split()[1:] or [EMPTY_TREE]
    items = items_from(commit, [raw_diff(git("diff-tree", "-r", "--raw", "--no-abbrev", "-z", "-M", p, commit))
                                for p in parents])
    items.append(Item(commit, "(commit message)", git("log", "-1", "--format=%B", commit)))
    return items


def have_commit(sha):
    return subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode == 0


def remote_tips(address):
    """The commits the server at address says it holds, fetched here (no ref moves) so they can be left out of the scan.
    Only the server is believed, never this repo's notes of it: a remote pointed somewhere new holds nothing. When it
    cannot be asked, nothing is left out and everything is read."""
    if not address:
        return []
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(["git", "ls-remote", "--heads", "--tags", "--", address], capture_output=True, text=True,
                           timeout=60, env=env)
        if r.returncode != 0:
            return []
        heads = [ln.split("\t") for ln in r.stdout.splitlines() if "\t" in ln]
        unknown = [name for sha, name in heads if not name.endswith("^{}") and not have_commit(sha)]
        if unknown:
            # the objects only: nothing in the checkout's settings gets to run something on the way (submodules, upkeep)
            subprocess.run(["git", "-c", "fetch.recurseSubmodules=false", "-c", "submodule.recurse=false",
                            "-c", "core.fsmonitor=false", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
                            "--no-recurse-submodules", "--no-auto-maintenance", "--", address] + unknown,
                           capture_output=True, timeout=600, env=env)
    except subprocess.TimeoutExpired:
        return []
    return [sha for sha, _name in heads if have_commit(sha)]


def pushed_items(remote, refs):
    """The items of every commit git is about to send, and the commit each ref ends at. remote is an address or a name."""
    items, tips, seen = [], [], set()
    if remote in git("remote").decode().split():
        remote = os.fsdecode(git("remote", "get-url", "--push", remote)).strip()
    held = remote_tips(remote)
    for ref in refs.splitlines():
        parts = ref.split()
        if not parts:
            continue
        if len(parts) != 4:
            raise CannotRun("git's push lines were not understood")
        lsha, rsha = parts[1], parts[3]
        if not lsha.strip("0"):
            continue                    # a ref being deleted sends nothing
        have = rsha.strip("0") and have_commit(rsha)
        span = [lsha, "--not"] + ([rsha] if have else []) + held
        if git("cat-file", "-t", lsha).strip() == b"tag":
            items.append(Item(lsha, "(tag message)", git("cat-file", "tag", lsha)))
        tips.append(lsha)
        for c in git("rev-list", *span).decode().split():
            if c not in seen:
                seen.add(c)
                items += commit_items(c)
    return items, tips


def excuses(revs):
    """The reviewed lines of .gitleaksignore as git holds it ("" is the index), never the uncommitted working copy."""
    found = set()
    for rev in revs:
        r = subprocess.run(["git", "cat-file", "blob", rev + ":.gitleaksignore"], capture_output=True)
        if r.returncode == 0:
            for line in decode(r.stdout).split("\n"):
                line = re.split(r"(?:^|\s)#", line)[0].strip()
                if line:
                    found.add(line)
    return found


def line_print(text):
    return hashlib.sha256(text.strip().encode("utf-8", "surrogateescape")).hexdigest()[:16]


def known_needles():
    import known_secrets_scan as known
    repos = os.environ.get("KNOWN_SECRETS_REPOS") or os.path.expanduser("~/repos")
    ignore = os.environ.get("KNOWN_SECRETS_IGNORE") or os.path.expanduser("~/.config/known-secrets/ignore.txt")
    secrets = known.collect(repos, known.load_ignore(ignore))
    if not secrets:
        raise CannotRun("no known secret values could be read under %s, so nothing to check against" % repos)
    return known.needles_for(secrets)


def span(it, start, end):
    """The lines start..end of an item, the whole of what a finding covers."""
    return "\n".join(it.lines[start - 1:max(start, end)])


def pem_end(it, start):
    """The line a private key block ends on; the last line when it has no end marker."""
    for n in range(start, len(it.lines) + 1):
        if "-----END" in it.lines[n - 1]:
            return n
    return len(it.lines)


def check_items(items, workdir, needles):
    """[(item, line, kind, excusable, gitleaks mark, the text an excuse is pinned to)] for the added lines of items."""
    import known_secrets_scan as known
    import secret_literals as lit
    found = []
    tree = Path(workdir) / "tree"
    tree.mkdir()
    for i, it in enumerate(items):
        dest = tree / str(i) / os.path.normpath(it.path)
        if ".." in Path(it.path).parts or os.path.isabs(it.path):
            raise CannotRun("a file path in this change points outside the repo")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(unjoined(it.data) if it.path == ".gitleaksignore" else it.data)
    g = run_gitleaks(tree, workdir, extra=["--ignore-gitleaks-allow"])
    if g is None:
        raise CannotRun("gitleaks did not run")
    for rule, f, start, end in g:
        num, _, path = f.partition("/")
        if not num.isdigit() or int(num) >= len(items):
            raise CannotRun("gitleaks named a file this check did not write")
        it = items[int(num)]
        if it.added.intersection(range(start, max(start, end) + 1)):
            found.append((it, start, "gitleaks: " + rule, True, "%s:%s" % (rule, start), span(it, start, end)))
    for it in items:
        order = sorted(it.added)
        buf = "\n".join(it.lines[n - 1] for n in order).encode("utf-8", "surrogateescape")
        hit = set()
        for needle, meta in needles:
            at = buf.find(needle) if meta not in hit else -1
            if at >= 0:
                hit.add(meta)
                found.append((it, order[buf.count(b"\n", 0, at)], "known value: %s from %s" % (meta[1], meta[0]), False, None, ""))
        if b"\0" in it.data[:8000] and it.data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            continue
        for n, kind, name in lit.find(it.path, it.text):
            end = pem_end(it, n) if kind == lit.PEM_KIND else n
            if it.added.intersection(range(n, end + 1)):      # a new body under an old BEGIN line counts
                label = "%s (%s)" % (kind, name) if kind == lit.LITERAL else kind
                found.append((it, n, label, True, None, span(it, n, end)))
        base = os.path.basename(it.path)
        if known.ENV_NAME.match(base) and not known.ENV_SKIP.search(base):
            valued = []
            for n in order:
                m = ENV_LINE.match(it.lines[n - 1])
                if m and lit.is_literal(lit._plain_value(m.group(1)), "password"):
                    valued.append(n)
            if valued:          # one finding; its excuse is pinned to every value line, so a new one is refused again
                found.append((it, valued[0], "a .env file with values in it", True, None,
                              "\n".join(it.lines[n - 1] for n in valued)))
    return found


def unexcused(found, allowed):
    """(commit, path, line, kind, the line that would excuse it) for what is left.

    One entry excuses one finding in one file, whatever check named it, and stops counting the moment any line of it
    changes."""
    left = []
    for it, n, label, excusable, gitleaks_mark, covered in found:
        entry = None
        if excusable:
            entry = "%s:secret-check:%s" % (it.path, line_print(covered))
            old = "%s:%s" % (it.path, gitleaks_mark)        # entries gitleaks itself wrote keep working
            if entry in allowed or (gitleaks_mark and (old in allowed or "%s:%s" % (it.commit, old) in allowed)):
                continue
        left.append((it.commit, it.path, n, label, entry))
    return sorted(set(left), key=lambda x: (x[0] or "", x[1], x[2], x[3]))


def hidden_by_sandbox(repos):
    """True when a settings file under repos has /dev/null bound over it (lane_hide_secrets.sh). A link to /dev/null
    does not count (lstat), and making the device itself needs root."""
    import known_secrets_scan as known
    null = os.stat(os.devnull).st_rdev
    for path in known.env_files(repos):
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISCHR(st.st_mode) and st.st_rdev == null:
            return True
    return False


def commit_needles():
    """The known values, or none at commit inside the sandbox that hides them: a lane cannot read them there, and the
    push (made outside it) still refuses without them."""
    try:
        return known_needles()
    except CannotRun:
        if not hidden_by_sandbox(os.environ.get("KNOWN_SECRETS_REPOS") or os.path.expanduser("~/repos")):
            raise
    print("secret check: this sandbox hides the known values, so that part runs at push, outside it", file=sys.stderr)
    return []


def git_scan(remote, workdir):
    """remote None: the staged change. Else: the push whose ref lines are on stdin."""
    try:
        if remote is None:
            items, revs = staged_items(), [""]
        else:
            items, revs = pushed_items(remote, sys.stdin.read())
        if not items:
            return 0
        needles = commit_needles() if remote is None else known_needles()
        left = unexcused(check_items(items, workdir, needles), excuses(revs))
    except CannotRun as e:
        print("secret check could not run: %s" % e, file=sys.stderr)
        return 2
    except Exception as e:              # the name of the failure only: its text could quote a line
        print("secret check could not run: %s" % type(e).__name__, file=sys.stderr)
        return 2
    for i, (commit, path, line, label, entry) in enumerate(left):
        print("  %s%s:%s  %s" % ("[%s] " % commit[:8] if commit else "", path, line, label), file=sys.stderr)
        if entry and entry not in [x[4] for x in left[i + 1:]]:
            print("      false alarm? one reviewed line in .gitleaksignore:  %s" % entry, file=sys.stderr)
    if left:
        print("secret check: %d finding(s), values never printed" % len(left), file=sys.stderr)
    return 1 if left else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--index", action="store_true")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--pushed", metavar="REMOTE")
    a = ap.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="secret-scan-") as work:
        if a.staged or a.pushed is not None:
            here = os.path.dirname(os.path.realpath(__file__))
            if here not in sys.path:
                sys.path.insert(0, here)
            return git_scan(a.pushed, work)
        if a.paths and not a.index:
            worst = 0
            for p in a.paths:
                if not Path(p).exists():
                    print("secret_scan: no such path: %s" % p, file=sys.stderr)
                    return 2
                worst = max(worst, scan(p, work))
            return worst
        snap = Path(work) / "index"
        snap.mkdir()
        r = subprocess.run(["git", "checkout-index", "-a", "--prefix=%s/" % snap], capture_output=True, text=True)
        if r.returncode != 0:
            print("secret_scan: could not read the git index (is this a git repo?)", file=sys.stderr)
            return 2
        return scan(snap, work)


if __name__ == "__main__":
    sys.exit(main())
