#!/usr/bin/env python3
"""Commit, push and open a pull request when a free-engine lane ends cleanly (issue 131).

Use when: a free-engine lane (agy, Codex, Copilot, OpenCode) has ended cleanly with a diff and a pull request must be opened without starting a Claude lane (issue 131).
Hardening: fetches the base branch fresh into a private ref, checks repo-local git config
for unsafe settings, scans changed paths and commit ranges with gitleaks, and pushes
directly to the literal origin remote with an explicit refspec.

Usage:
  lane_finish.py --engine E --dir WORKTREE --hand HANDOFF_DIR --name LANE_NAME --rc EXIT_CODE [--checks-timeout 1500]

Always exits 0 so it never alters the lane's own exit code. Every action, skip or refusal is
appended as one line ("<epoch> <word>: <reason>") to HANDOFF_DIR/finish.log.
"""
import argparse
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

FREE_ENGINES = frozenset(("agy", "codex", "copilot", "opencode"))
UNSAFE_BASENAMES = (
    ".env",
    ".env.*",
    "*.pem",
    "*.p8",
    "*.key",
    "id_rsa*",
    "*.pfx",
    "credentials*.json",
    "secrets*",
    ".gitleaks*",
    ".gitattributes",
    ".gitmodules",
)
UNSAFE_DIRS = frozenset((".ssh", ".git", "node_modules"))
UNSAFE_FIRST_DIRS = frozenset((".github", ".husky", ".githooks", "git-hooks"))
UNSAFE_GIT_CONFIG_PATTERNS = (
    "core.hookspath",
    "core.fsmonitor",
    "core.sshcommand",
    "core.gitproxy",
    "core.editor",
    "core.pager",
    "core.askpass",
    "core.attributesfile",
    "core.excludesfile",
    "core.worktree",
    "include.path",
    "includeif.*",
    "credential.*",
    "alias.*",
    "protocol.*",
    "http.*",
    "url.*",
    "remote.*.pushurl",
    "remote.*.proxy",
    "remote.*.receivepack",
    "remote.*.uploadpack",
    "filter.*",
    "diff.*.textconv",
    "diff.*.command",
    "merge.*.driver",
    "gpg.*",
    "commit.gpgsign",
    "receive.*",
    "uploadpack.*",
    "transfer.*",
    "init.templatedir",
    "safe.*",
)
MAX_CHANGED_FILES = 400
MAX_FILE_BYTES = 5 * 1024 * 1024

_SSH_REMOTE_RE = re.compile(r"^git@github\.com:([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?$")
_HTTPS_REMOTE_RE = re.compile(r"^https://github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?$")


def run(argv, cwd=None, timeout=60, input=None):
    """Run one external command; every subprocess call goes through here so tests can stub tools."""
    kwargs = {
        "cwd": cwd,
        "timeout": timeout,
        "capture_output": True,
        "text": True,
        "errors": "replace",
    }
    if input is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = input
    return subprocess.run(argv, **kwargs)


# gitleaks exits with this code only when it found something. Any other non-zero exit means the
# scan itself failed, which still refuses but must not be reported as a secret (issue 635).
LEAK_EXIT_CODE = 99


# Files at the top of the scanned folder that can tell gitleaks to skip things.
SCANNER_FILES = (".gitleaks.toml", ".gitleaksignore")


def _scanner_file_refusal(real_dir, base_ref):
    """The lane must not choose its own scanner settings. A settings file on disk has to be the one the
    base (or the point the branch left it) holds; an ignored or untracked one never shows in git status."""
    fork_r = run(["git", "-C", str(real_dir), "merge-base", base_ref, "HEAD"])
    trusted = [base_ref]
    if fork_r.returncode == 0 and fork_r.stdout.strip():
        trusted.append(fork_r.stdout.strip())
    for name in SCANNER_FILES:
        path = real_dir / name
        if not os.path.lexists(path):
            continue
        refusal = f"scanner settings file differs from the base: {name}"
        if path.is_symlink() or not path.is_file():
            return refusal
        disk_r = run(["git", "-C", str(real_dir), "hash-object", "--", name])
        if disk_r.returncode != 0:
            return refusal
        for ref in trusted:
            base_r = run(["git", "-C", str(real_dir), "rev-parse", "--verify", "--quiet", f"{ref}:{name}"])
            if base_r.returncode == 0 and base_r.stdout.strip() == disk_r.stdout.strip():
                break
        else:
            return refusal
    return None


def _gitleaks_refusal(args):
    """Run one gitleaks scan; return why the lane is refused, or None when the scan ran and is clean."""
    argv = ["gitleaks", *args, "--no-banner", "--redact", "--ignore-gitleaks-allow"]
    argv += ["--exit-code", str(LEAK_EXIT_CODE)]
    try:
        result = run(argv, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"gitleaks scan did not run ({type(exc).__name__})"
    if result.returncode == LEAK_EXIT_CODE:
        return "gitleaks found a possible secret"
    if result.returncode != 0:
        return f"gitleaks scan did not run (exit {result.returncode})"
    return None


def parse_remote(url):
    """Return (owner, repo) for a GitHub SSH or HTTPS remote URL, or None."""
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u:
        return None
    for pat in (_SSH_REMOTE_RE, _HTTPS_REMOTE_RE):
        m = pat.match(u)
        if m:
            owner, repo = m.group(1), m.group(2)
            if owner in (".", "..") or repo in (".", ".."):
                return None
            return owner, repo
    return None


def _one_line(text):
    return re.sub(r"[\r\n]+", " ", str(text)).strip()


def _last_line(res):
    combined = ((res.stdout or "") + "\n" + (res.stderr or "")).splitlines()
    lines = [l.strip() for l in combined if l.strip()]
    return lines[-1][:200] if lines else f"exit {res.returncode}"


def _log_append(hand_dir, word, reason):
    if not hand_dir:
        return
    try:
        os.makedirs(hand_dir, exist_ok=True)
        log_path = os.path.join(hand_dir, "finish.log")
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{int(time.time())} {word}: {_one_line(reason)}\n")
    except OSError:
        pass


def _read_regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _write_regular(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


def _refuse(hand_dir, report_path, reason):
    clean_reason = _one_line(reason)
    _log_append(hand_dir, "refused", clean_reason)
    try:
        old = _read_regular(report_path)
    except OSError:
        old = ""
    new_line1 = f"FAILED lane_finish: {clean_reason} | the diff is left in the worktree"
    if old:
        new_body = f"{new_line1}\n{old}"
    else:
        new_body = f"{new_line1}\n"
    try:
        _write_regular(report_path, new_body)
    except OSError:
        pass


def _parse_porcelain_z(stdout_text):
    paths = []
    entries = stdout_text.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry or len(entry) < 4:
            continue
        xy = entry[:2]
        rel = entry[3:]
        paths.append(rel)
        if "R" in xy or "C" in xy:
            i += 1
    return paths


def _collect_changed_paths(real_dir, base_ref):
    st_r = run(["git", "-C", str(real_dir), "status", "--porcelain", "-z"])
    if st_r.returncode != 0:
        return None, f"git status failed: {_last_line(st_r)}"
    raw = _parse_porcelain_z(st_r.stdout or "")

    # Include committed changes ahead of the base branch when that ref resolves.
    rev_r = run(["git", "-C", str(real_dir), "rev-parse", "--verify", "--quiet", base_ref])
    if rev_r.returncode == 0:
        diff_r = run(["git", "-C", str(real_dir), "diff", "--name-only", f"{base_ref}..HEAD"])
        if diff_r.returncode != 0:
            return None, f"git diff failed: {_last_line(diff_r)}"
        raw.extend(l for l in (diff_r.stdout or "").splitlines() if l)

    seen = set()
    result = []
    for rel in raw:
        norm = rel.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        if norm.endswith("/"):
            if norm not in seen:
                seen.add(norm)
                result.append(norm)
            dir_full = real_dir / norm.rstrip("/")
            if dir_full.is_dir() and not dir_full.is_symlink():
                for root_str, dirs, files in os.walk(dir_full, followlinks=False):
                    root_path = Path(root_str)
                    # Do not descend into forbidden subdirectories beyond recording their entry,
                    # unless small; still record top-level forbidden dirs and files inside normal dirs.
                    rel_root = root_path.relative_to(real_dir).as_posix()
                    if any(part in UNSAFE_DIRS for part in rel_root.split("/")):
                        if rel_root + "/" not in seen:
                            seen.add(rel_root + "/")
                            result.append(rel_root + "/")
                        dirs[:] = []
                        continue
                    for fn in files:
                        p_rel = (root_path / fn).relative_to(real_dir).as_posix()
                        if p_rel not in seen:
                            seen.add(p_rel)
                            result.append(p_rel)
        else:
            if norm not in seen:
                seen.add(norm)
                result.append(norm)
    return result, None


def _only_the_commit_check(real_dir, scope):
    """True when every include.path at this scope of the repo's config is the commit check's own settings file, which
    install_commit_check.py writes into each own repo, and that file still says nothing but where its hooks are."""
    home = os.path.realpath(os.environ.get("COMMIT_CHECK_HOME") or os.path.expanduser("~/.local/share/commit-check"))
    own = os.path.join(home, "override.gitconfig")
    got = run(["git", "-C", str(real_dir), "config", "-z", scope, "--no-includes", "--get-all", "include.path"])
    values = got.stdout.split("\0")[:-1]
    if got.returncode != 0 or not values or any(v != own for v in values):
        return False
    if os.path.islink(own) or not os.path.isfile(own):
        return False
    says = run(["git", "-C", home, "config", "-z", "--no-includes", "--file", own, "--list"])
    return says.returncode == 0 and says.stdout == "core.hookspath\n" + os.path.join(home, "hooks") + "\0"


def _find_unsafe_git_config_key(stdout_text, allowed=()):
    for line in (stdout_text or "").splitlines():
        raw_key = line.split("=", 1)[0] if "=" in line else line
        key = raw_key.strip().lower()
        if not key or key in allowed:
            continue
        for pat in UNSAFE_GIT_CONFIG_PATTERNS:
            if fnmatch.fnmatchcase(key, pat):
                return key
    return None


def _check_repo_git_config(real_dir, git_dir, common_dir):
    local_r = run(["git", "-C", str(real_dir), "config", "--local", "--list"])
    if local_r.returncode != 0:
        return f"could not read repo-local git config: {_last_line(local_r)}"
    allowed = ("include.path",) if _only_the_commit_check(real_dir, "--local") else ()
    bad_key = _find_unsafe_git_config_key(local_r.stdout, allowed)
    if bad_key:
        return f"unsafe git setting in the repo's own config: {bad_key}"

    wt_r = run(["git", "-C", str(real_dir), "config", "--worktree", "--list"])
    if wt_r.returncode == 0:
        # in a repo with one checkout this scope is the local file again, so the same one value passes here
        allowed = ("include.path",) if _only_the_commit_check(real_dir, "--worktree") else ()
        bad_wt_key = _find_unsafe_git_config_key(wt_r.stdout, allowed)
        if bad_wt_key:
            return f"unsafe git setting in the repo's own config: {bad_wt_key}"
    elif os.path.lexists(str(common_dir / "config.worktree")) or os.path.lexists(str(git_dir / "config.worktree")):
        return "config.worktree exists but could not be read"
    return None


def _check_safety(real_dir, base_ref, hand_dir, ahead_count=0):
    paths, err = _collect_changed_paths(real_dir, base_ref)
    if err:
        return err
    for rel in paths:
        is_dir = rel.endswith("/")
        parts = [p for p in rel.strip("/").split("/") if p]
        dir_parts = parts if is_dir else parts[:-1]
        if any(p in UNSAFE_DIRS for p in dir_parts):
            return f"unsafe path under restricted directory: {rel}"
        if parts and parts[0] in UNSAFE_FIRST_DIRS:
            return f"unsafe path under restricted directory: {rel}"
        if len(parts) >= 2 and parts[0] == ".claude":
            if (
                parts[1] == "hooks"
                or (len(parts) == 2 and not is_dir and parts[1].startswith("settings"))
                or (not is_dir and parts[-1] == "director.json")
            ):
                return f"unsafe path under restricted directory: {rel}"
        if parts:
            base = parts[-1]
            for pat in UNSAFE_BASENAMES:
                if fnmatch.fnmatchcase(base, pat):
                    return f"unsafe file name: {rel}"
    if len(paths) > MAX_CHANGED_FILES:
        return f"too many changed files ({len(paths)} > {MAX_CHANGED_FILES})"
    for rel in paths:
        if rel.endswith("/"):
            continue
        full = real_dir / rel
        try:
            st = os.lstat(full)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size > MAX_FILE_BYTES:
            return f"changed file larger than 5 MB: {rel}"

    if shutil.which("gitleaks"):
        reason = _scanner_file_refusal(real_dir, base_ref)
        if reason:
            return reason
        ignore_at = ["--gitleaks-ignore-path", str(real_dir)]
        reason = _gitleaks_refusal(["dir", str(real_dir), *ignore_at])
        if reason:
            return reason
        if ahead_count > 0:
            reason = _gitleaks_refusal(["git", str(real_dir), "--log-opts", f"{base_ref}..HEAD", *ignore_at])
            if reason:
                return reason
    else:
        _log_append(hand_dir, "note", "gitleaks not installed")
    return None


def _write_checks_log(hand_dir, stdout_val, stderr_val):
    if isinstance(stdout_val, bytes):
        stdout_val = stdout_val.decode("utf-8", errors="replace")
    if isinstance(stderr_val, bytes):
        stderr_val = stderr_val.decode("utf-8", errors="replace")
    parts = [p.rstrip("\n") for p in (stdout_val or "", stderr_val or "") if p and p.rstrip("\n")]
    combined = "\n".join(parts)
    last20 = combined.splitlines()[-20:]
    try:
        os.makedirs(hand_dir, exist_ok=True)
        _write_regular(os.path.join(hand_dir, "finish-checks.log"), "\n".join(last20) + ("\n" if last20 else ""))
    except OSError:
        pass


def _run_checks(real_dir, hand_dir, checks_timeout, base_ref):
    show_r = run(["git", "-C", str(real_dir), "show", f"{base_ref}:.claude/director.json"])
    if show_r.returncode != 0:
        _log_append(hand_dir, "note", "no local checks defined; CI decides")
        return None
    try:
        data = json.loads(show_r.stdout or "")
    except ValueError:
        return "director.json could not be parsed"
    checks = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(checks, dict) or not checks:
        _log_append(hand_dir, "note", "no local checks defined; CI decides")
        return None
    for key, cmd_val in checks.items():
        if not isinstance(cmd_val, str) or not cmd_val.strip():
            return f"check {key} failed (exit 2)"
        try:
            ck_r = run(["bash", "-c", cmd_val], cwd=str(real_dir), timeout=checks_timeout)
        except subprocess.TimeoutExpired as exc:
            _write_checks_log(hand_dir, exc.stdout, exc.stderr)
            return f"check {key} failed (exit 124)"
        if ck_r.returncode != 0:
            _write_checks_log(hand_dir, ck_r.stdout, ck_r.stderr)
            return f"check {key} failed (exit {ck_r.returncode})"
        _log_append(hand_dir, "check", f"{key} passed")
    return None


def _commit_summary(line1, name, engine):
    stripped = line1[len("DONE"):].lstrip(" :-|,.")
    collapsed = re.sub(r"\s+", " ", stripped).strip()
    cut = collapsed[:72].rstrip()
    if cut:
        return cut
    return f"{name}: work by the {engine} lane"


def _scrub_body(body_text):
    scrubber = Path.home() / ".claude" / "scripts" / "secret_scrubber.py"
    if not scrubber.is_file():
        return body_text
    try:
        sc_r = run([sys.executable, "-I", str(scrubber), "--filter"], input=body_text)
        if sc_r.returncode == 0:
            return sc_r.stdout
    except OSError:
        pass
    return body_text


def _execute(args):
    hand_dir = args.hand
    report_path = os.path.join(hand_dir, "report.md")

    # Step 1: SKIP checks.
    if args.engine not in FREE_ENGINES:
        _log_append(hand_dir, "skip", f"engine {args.engine} is not a free engine")
        return 0
    try:
        rc = int(args.rc)
    except ValueError:
        _log_append(hand_dir, "skip", f"non-integer rc {args.rc}")
        return 0
    if rc != 0:
        _log_append(hand_dir, "skip", f"rc is {rc} (not 0)")
        return 0

    if not args.dir or not os.path.isdir(args.dir):
        _log_append(hand_dir, "skip", "worktree dir does not exist")
        return 0
    real_dir = Path(args.dir).resolve()
    wt_root = (Path.home() / "repos" / ".worktrees").resolve()
    try:
        real_dir.relative_to(wt_root)
        under_wt = real_dir != wt_root
    except ValueError:
        under_wt = False
    if not under_wt:
        _log_append(hand_dir, "skip", f"{real_dir} is not under ~/repos/.worktrees/")
        return 0

    gd_r = run(["git", "-C", str(real_dir), "rev-parse", "--absolute-git-dir"])
    cd_r = run(["git", "-C", str(real_dir), "rev-parse", "--path-format=absolute", "--git-common-dir"])
    if gd_r.returncode != 0 or cd_r.returncode != 0 or not gd_r.stdout.strip() or not cd_r.stdout.strip():
        _log_append(hand_dir, "skip", "not a git repository")
        return 0
    git_dir = Path(gd_r.stdout.strip()).resolve()
    common_dir = Path(cd_r.stdout.strip()).resolve()
    if git_dir == common_dir:
        _log_append(hand_dir, "skip", "dir is the main checkout, not a linked worktree")
        return 0

    br_r = run(["git", "-C", str(real_dir), "symbolic-ref", "--short", "HEAD"])
    if br_r.returncode != 0 or not br_r.stdout.strip():
        _log_append(hand_dir, "skip", "HEAD is not on a branch")
        return 0
    branch = br_r.stdout.strip()

    def_r = run(["git", "-C", str(real_dir), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    remote_default = None
    if def_r.returncode == 0 and def_r.stdout.strip():
        raw_def = def_r.stdout.strip()
        remote_default = raw_def[len("origin/"):] if raw_def.startswith("origin/") else raw_def
    default_branch = remote_default or "main"

    protected = {"main", "master"}
    if remote_default:
        protected.add(remote_default)
    if branch in protected:
        _log_append(hand_dir, "skip", f"branch {branch} is protected")
        return 0

    orig_r = run(["git", "-C", str(real_dir), "config", "--get", "remote.origin.url"])
    if orig_r.returncode != 0 or not orig_r.stdout.strip():
        _log_append(hand_dir, "skip", "no remote.origin.url")
        return 0
    parsed = parse_remote(orig_r.stdout.strip())
    if parsed is None:
        _log_append(hand_dir, "skip", "remote.origin.url is not a GitHub URL")
        return 0
    owner, repo = parsed
    if owner != "TortoiseWolfe":
        _log_append(hand_dir, "skip", f"owner {owner} is not ours")
        return 0

    try:
        report_text = _read_regular(report_path)
    except OSError:
        _log_append(hand_dir, "skip", "report.md is missing")
        return 0
    lines = report_text.splitlines()
    line1 = lines[0] if lines else ""
    if not line1.startswith("DONE"):
        first_word = line1.split()[0] if line1.split() else "empty"
        _log_append(hand_dir, "skip", f"report.md line 1 is {first_word}, not DONE")
        return 0

    config_reason = _check_repo_git_config(real_dir, git_dir, common_dir)
    if config_reason:
        _refuse(hand_dir, report_path, config_reason)
        return 0

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", args.name) or "_"
    base_ref = f"refs/lane-finish/{safe_name}-base"
    try:
        fetch_r = run(
            ["git", "-C", str(real_dir), "fetch", "--no-tags", "origin", f"+refs/heads/{default_branch}:{base_ref}"],
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _refuse(hand_dir, report_path, f"base fetch failed: {exc}")
        return 0
    if fetch_r.returncode != 0:
        _refuse(hand_dir, report_path, f"base fetch failed: {_last_line(fetch_r)}")
        return 0

    st_r = run(["git", "-C", str(real_dir), "status", "--porcelain"])
    if st_r.returncode != 0:
        _log_append(hand_dir, "skip", f"git status failed: {_last_line(st_r)}")
        return 0
    has_dirty = bool((st_r.stdout or "").strip())
    ahead_count = 0
    ahead_r = run(["git", "-C", str(real_dir), "rev-list", "--count", f"{base_ref}..HEAD"])
    if ahead_r.returncode == 0 and ahead_r.stdout.strip().isdigit():
        ahead_count = int(ahead_r.stdout.strip())
    if not has_dirty and ahead_count <= 0:
        _log_append(hand_dir, "skip", "nothing to publish")
        return 0

    # Step 2: REFUSE unsafe changes.
    unsafe_reason = _check_safety(real_dir, base_ref, hand_dir, ahead_count=ahead_count)
    if unsafe_reason:
        _refuse(hand_dir, report_path, unsafe_reason)
        return 0

    # Step 3: CHECKS.
    check_reason = _run_checks(real_dir, hand_dir, args.checks_timeout, base_ref)
    if check_reason:
        _refuse(hand_dir, report_path, check_reason)
        return 0

    # Step 4: COMMIT.
    summary = _commit_summary(line1, args.name, args.engine)
    commit_msg = f"{summary}\n\nLane {args.name}, engine {args.engine}. Committed and pushed by lane_finish.py (no model)."
    try:
        add_r = run(["git", "-C", str(real_dir), "add", "-A"])
    except OSError as exc:
        _refuse(hand_dir, report_path, f"git add failed: {exc}")
        return 0
    if add_r.returncode != 0:
        _refuse(hand_dir, report_path, f"git add failed: {_last_line(add_r)}")
        return 0
    staged_r = run(["git", "-C", str(real_dir), "diff", "--cached", "--name-only"])
    if staged_r.returncode != 0:
        _refuse(hand_dir, report_path, f"git diff --cached failed: {_last_line(staged_r)}")
        return 0
    if (staged_r.stdout or "").strip():
        cm_r = run(["git", "-C", str(real_dir), "commit", "-m", commit_msg])
        if cm_r.returncode != 0:
            _refuse(hand_dir, report_path, f"commit failed: {_last_line(cm_r)}")
            return 0
        _log_append(hand_dir, "commit", summary)
    else:
        _log_append(hand_dir, "note", "nothing staged; using existing commits")

    # Step 5: PUSH.
    try:
        push_r = run(["git", "-C", str(real_dir), "push", "origin", f"HEAD:refs/heads/{branch}"])
    except OSError as exc:
        _refuse(hand_dir, report_path, f"push failed: {exc}")
        return 0
    if push_r.returncode != 0:
        _refuse(hand_dir, report_path, f"push failed: {_last_line(push_r)}")
        return 0
    _log_append(hand_dir, "push", branch)

    # Step 6: PULL REQUEST.
    owner_repo = f"{owner}/{repo}"
    try:
        pr_list_r = run(
            ["gh", "pr", "list", "--repo", owner_repo, "--head", branch, "--state", "open", "--json", "url", "--jq", ".[0].url"],
            cwd=str(real_dir),
        )
    except OSError as exc:
        _refuse(hand_dir, report_path, f"gh pr list failed: {exc}")
        return 0
    if pr_list_r.returncode != 0:
        _refuse(hand_dir, report_path, f"gh pr list failed: {_last_line(pr_list_r)}")
        return 0
    existing_url = (pr_list_r.stdout or "").strip()
    if existing_url and existing_url != "null":
        _log_append(hand_dir, "pr exists", existing_url)
        return 0

    capped_report = "\n".join(report_text.splitlines()[:80])
    scrubbed_report = _scrub_body(capped_report).rstrip("\n")
    footer = f"Opened by lane_finish.py after the {args.engine} lane {args.name} ended cleanly; no Claude lane was started for this step."
    pr_body = f"{scrubbed_report}\n\n{footer}\n" if scrubbed_report else f"{footer}\n"

    try:
        pr_create_r = run(
            [
                "gh",
                "pr",
                "create",
                "--repo",
                owner_repo,
                "--base",
                default_branch,
                "--head",
                branch,
                "--title",
                summary,
                "--body",
                pr_body,
            ],
            cwd=str(real_dir),
        )
    except OSError as exc:
        _refuse(hand_dir, report_path, f"gh pr create failed: {exc}")
        return 0
    if pr_create_r.returncode != 0:
        _refuse(hand_dir, report_path, f"gh pr create failed: {_last_line(pr_create_r)}")
        return 0
    out_lines = [l.strip() for l in (pr_create_r.stdout or "").splitlines() if l.strip()]
    pr_url = out_lines[-1] if out_lines else ""
    if not pr_url:
        _refuse(hand_dir, report_path, "gh pr create failed: empty URL")
        return 0

    # Step 7: Append PR line to report.md and log.
    try:
        current = _read_regular(report_path)
        prefix = "" if (not current or current.endswith("\n")) else "\n"
        _write_regular(report_path, f"{current}{prefix}PR: {pr_url}\n")
    except OSError as exc:
        _log_append(hand_dir, "note", f"could not append PR line to report.md: {exc}")
    _log_append(hand_dir, "pr opened", pr_url)
    return 0


def _build_parser():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--engine", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--hand", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--rc", required=True)
    p.add_argument("--checks-timeout", type=float, default=1500)
    return p


def main(argv):
    hand_hint = ""
    raw_args = list(argv[1:])
    if "--hand" in raw_args:
        idx = raw_args.index("--hand")
        if idx + 1 < len(raw_args):
            hand_hint = raw_args[idx + 1]
    try:
        args = _build_parser().parse_args(raw_args)
    except SystemExit:
        _log_append(hand_hint, "skip", "invalid arguments")
        return 0
    try:
        return _execute(args)
    except Exception as exc:
        _log_append(args.hand, "skip", f"unexpected error: {exc}")
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
