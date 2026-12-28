#!/usr/bin/env python3
"""Put the commit and push secret check live on this machine, take it off again, or say where it is live.

Use when: a person turns the check on or off. One command each way; a lane does not run install or undo.

  install_commit_check.py install   copy the check to ~/.local/share/commit-check and point git at it
  install_commit_check.py undo      take git's settings back out and remove the copied files
  install_commit_check.py status    LIVE ON n of n own repos; each NOT LIVE line says why

How it reaches a repo: the global setting core.hooksPath. A repo that sets its own core.hooksPath (husky, .githooks)
would win over that, so each repo of Jonathan's gets an include section at the END of its .git/config, which wins over the
lines above it, survives husky writing its setting later, and covers the repo's worktrees. A new clone gets it from the
checking hooks themselves. The repo's own hooks still run.
Test hooks: COMMIT_CHECK_HOME (where the files go), COMMIT_CHECK_REPOS (where the repos are).
"""
import os
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import git_secret_hook as hook          # noqa: E402  (which repos are ours, and git's answer)

FILES = ["git_secret_hook.py", "secret_scan.py", "secret_literals.py", "known_secrets_scan.py", "secret_scrubber.py",
         "redact_view.py"]
HOOKS = ["applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit", "prepare-commit-msg",
         "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge", "pre-push", "post-rewrite",
         "pre-auto-gc", "sendemail-validate", "pre-receive", "update", "post-receive", "post-update",
         "reference-transaction", "post-index-change"]
# push-to-checkout and proc-receive are left out on purpose: git changes what it does when such a hook merely exists.
# The checking hooks, and the two that add the include line, always start python.
ALWAYS = ("pre-commit", "pre-merge-commit", "pre-push") + hook.COVERING
# Every other hook only passes on to the repo's own, so python is started only when there is one (some fire very often).
ONLY_IF_OWN = ('own=$(git config --local --no-includes --type=path --get core.hooksPath) || '
               'own="$(git rev-parse --git-common-dir)/hooks"\n[ -x "$own/%s" ] || exit 0\n')
SKIP = {".worktrees", "node_modules", ".git"}


def home():
    return os.path.realpath(os.environ.get("COMMIT_CHECK_HOME") or os.path.expanduser("~/.local/share/commit-check"))


def hooks_dir():
    return os.path.join(home(), "hooks")


def override():
    return os.path.join(home(), "override.gitconfig")


def repos(depth=3):
    """Every main checkout under the repos folder (worktrees share their main checkout's settings)."""
    root = os.environ.get("COMMIT_CHECK_REPOS") or os.path.expanduser("~/repos")
    base = root.rstrip(os.sep).count(os.sep)
    for folder, dirs, _files in os.walk(root):
        if os.path.isdir(os.path.join(folder, ".git")):
            yield folder
        dirs[:] = sorted(d for d in dirs if d not in SKIP) if folder.count(os.sep) - base < depth else []


def git(*args, cwd=None):
    subprocess.run(["git"] + list(args), check=True, cwd=cwd)


def live(repo):
    return hook.git_out("config", "--get", "core.hooksPath", cwd=repo) == hooks_dir()


def config_of(repo):
    return os.path.join(repo, ".git", "config")


def unreadable(repo):
    """None when git answers for this folder's own .git. It skips an unusable one and answers for a parent folder's
    repo, so nothing git says about the folder may be trusted before this."""
    common = hook.git_out("rev-parse", "--git-common-dir", cwd=repo)
    if common is None:
        return "git can't read the repo"
    if os.path.realpath(os.path.join(repo, common)) != os.path.realpath(os.path.join(repo, ".git")):
        return "git can't read the repo (it uses a parent folder's instead)"
    return None


def line_may_remain(repo):
    """For a repo git can't read: why its include line may still be there, or None. Reads the file itself."""
    try:
        with open(config_of(repo), "rb") as fh:
            text = fh.read()
    except FileNotFoundError:
        return None
    except OSError as e:
        return "its settings file can't be read: %s" % e.strerror
    urls = re.findall(r'(?m)^\s*(?:push)?url\s*=\s*"?([^"\s]+)', text.decode("utf-8", "replace"))
    if override().encode() not in text or (urls and all(hook.is_foreign(u) for u in urls)):
        return None
    return "its settings file still names the check"


def would_change_owner(repo):
    """git config replaces the file by rename: why that would give it another owner or group, or None."""
    path = os.path.realpath(config_of(repo))
    st, folder = os.stat(path), os.stat(os.path.dirname(path))
    gid = folder.st_gid if folder.st_mode & stat.S_ISGID else os.getegid()
    if st.st_uid != os.geteuid() or st.st_gid != gid:
        return "rewriting %s would change its owner or group" % path
    return None


def locked(repo):
    """Why this account can't write the repo's settings file, or None. Opens it and writes nothing."""
    path = config_of(repo)
    try:
        with open(path, "r+b"):
            return None
    except FileNotFoundError:
        return None
    except OSError as e:
        error = e.strerror
    try:
        uid = os.stat(path).st_uid
        owner = pwd.getpwuid(uid).pw_name
    except KeyError:
        owner = "user id %d" % uid
    except OSError:
        owner = "unknown"
    return "its settings file can't be written by this account (%s, owned by %s: %s)" % (path, owner, error)


def why_not(repo, there):
    """Why an own repo is not live, in plain words, from what is on disk now."""
    if not (there and os.path.isfile(override())):
        return "the check's files are missing from %s; run install again" % home()
    reason = unreadable(repo)
    if reason:
        return reason
    wins = "a hook setting of its own wins (core.hooksPath = %s)" % hook.git_out("config", "--get", "core.hooksPath",
                                                                                  cwd=repo)
    if hook.included(override(), repo):
        return wins
    reason = locked(repo)
    if reason:
        return reason
    if live(repo):
        return ("no include line: git's global setting reaches it today, but a hook setting it gains later would switch "
                "the check off; run install again")
    if hook.git_out("config", "--local", "--includes", "--get", "core.hooksPath", cwd=repo) is not None:
        return wins + "; run install again"
    return "run install again"


def status(errors=None):
    """errors: repo -> what install ran into there."""
    ours = [r for r in repos() if hook.is_ours(cwd=r)]
    other = [r for r in repos() if not hook.is_ours(cwd=r)]
    there = all(os.path.isfile(os.path.join(home(), f)) for f in FILES)
    good = [r for r in ours if there and not unreadable(r) and live(r) and hook.included(override(), r)]
    for r in ours:
        if r not in good:
            reason = why_not(r, there)
            error = (errors or {}).get(r)
            if error and error not in reason:
                reason += "; install hit: %s" % error
            print("NOT LIVE  %s  (%s)" % (r, reason))
    for r in other:
        print("left alone (not ours)  %s" % r)
    print("LIVE ON %d of %d own repos" % (len(good), len(ours)))
    return 0 if len(good) == len(ours) else 1


def install():
    if not (shutil.which("gitleaks") or os.path.exists(os.path.expanduser("~/.local/bin/gitleaks"))):
        print("REFUSED: no gitleaks program (PATH or ~/.local/bin); the check would refuse every commit", file=sys.stderr)
        return 2
    was = hook.git_out("config", "--global", "--get", "core.hooksPath")
    if was and was != hooks_dir():
        print("REFUSED: git's global core.hooksPath is already %s; not replacing it" % was, file=sys.stderr)
        return 2
    os.makedirs(hooks_dir(), exist_ok=True)
    for name in FILES:
        shutil.copyfile(os.path.join(HERE, name), os.path.join(home(), name))
    script = os.path.join(home(), "git_secret_hook.py")
    for name in HOOKS:
        path = os.path.join(hooks_dir(), name)
        with open(path, "w") as fh:
            # if the script or python is gone, exec fails and git refuses: closed, not open
            guard = "" if name in ALWAYS else ONLY_IF_OWN % name
            fh.write('#!/bin/sh\n%sexec %s -I %s %s "$@"\n' % (guard, shlex.quote(sys.executable), shlex.quote(script), name))
        os.chmod(path, 0o755)
    with open(override(), "w") as fh:
        fh.write('[core]\n\thooksPath = "%s"\n' % hooks_dir())
    git("config", "--global", "core.hooksPath", hooks_dir())
    errors = {}
    for repo in repos():
        try:
            if not unreadable(repo) and hook.is_ours(cwd=repo):
                hook.cover(override(), repo)
        except OSError as e:            # one repo that can't be covered must not leave the later ones uncovered
            errors[repo] = e.strerror or str(e)
    return status(errors)


def undo():
    if hook.git_out("config", "--global", "--get", "core.hooksPath") == hooks_dir():
        git("config", "--global", "--unset", "core.hooksPath")
    left = []
    for repo in repos():
        try:
            if unreadable(repo):
                reason = line_may_remain(repo)
                if reason:
                    left.append((repo, reason))
                continue
            if not hook.included(override(), repo):
                continue
            # git config writes by rename: it would replace a file we can't write, or one that is not ours
            reason = locked(repo) or would_change_owner(repo)
            if reason is None:
                r = subprocess.run(["git", "config", "--local", "--fixed-value", "--unset-all", "include.path",
                                    override()], cwd=repo, capture_output=True, text=True)
                reason = (r.stderr.strip() or "git config returned %d" % r.returncode) if r.returncode else None
        except OSError as e:
            reason = str(e)
        if reason:
            left.append((repo, reason))
    for repo, reason in left:          # before the files go, so a failed removal can't hide them
        print("INCLUDE LINE NOT REMOVED  %s  (%s)" % (repo, reason))
    made = [override()] + [os.path.join(hooks_dir(), n) for n in HOOKS] + [os.path.join(home(), f) for f in FILES]
    for path in made:
        if os.path.isfile(path):
            os.remove(path)
    if left:
        print("the check's files and global setting are gone, but %d repos above may still hold the include line" % len(left))
        return 1
    print("the commit and push check is off; git reads each repo's own hooks again")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    modes = {"install": install, "undo": undo, "status": status}
    if len(argv) != 1 or argv[0] not in modes:
        print(__doc__, file=sys.stderr)
        return 2
    return modes[argv[0]]()


if __name__ == "__main__":
    sys.exit(main())
