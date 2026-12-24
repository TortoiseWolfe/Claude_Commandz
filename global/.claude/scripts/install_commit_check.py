#!/usr/bin/env python3
"""Put the commit and push secret check live on this machine, take it off again, or say where it is live.

Use when: a person turns the check on or off. One command each way; a lane does not run install or undo.

  install_commit_check.py install   copy the check to ~/.local/share/commit-check and point git at it
  install_commit_check.py undo      take git's settings back out and remove the copied files
  install_commit_check.py status    LIVE ON n of n own repos; run it again after a repo gains its own hook folder

How it reaches a repo: the global setting core.hooksPath. A repo that sets its own core.hooksPath (husky, .githooks)
would win over that, so each repo of Jonathan's with such a setting, or with a .husky or .githooks folder, gets an include
section at the END of its .git/config, which wins over the lines above it, survives husky writing its setting later, and
covers the repo's worktrees. The post-checkout and post-merge hooks add it to a new clone or a repo that gains the folder.
The repo's own hooks still run.
Test hooks: COMMIT_CHECK_HOME (where the files go), COMMIT_CHECK_REPOS (where the repos are).
"""
import os
import shlex
import shutil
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


def own_setting(repo):
    return hook.git_out("config", "--local", "--no-includes", "--get", "core.hooksPath", cwd=repo)


def live(repo):
    return hook.git_out("config", "--get", "core.hooksPath", cwd=repo) == hooks_dir()


def wants(repo):
    return hook.wants_include(repo, own_setting(repo))


def status():
    ours = [r for r in repos() if hook.is_ours(cwd=r)]
    other = [r for r in repos() if not hook.is_ours(cwd=r)]
    there = all(os.path.isfile(os.path.join(home(), f)) for f in FILES)
    good = [r for r in ours if there and live(r) and (not wants(r) or hook.included(override(), r))]
    for r in ours:
        if r not in good:
            print("NOT LIVE  %s" % r)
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
    for repo in repos():
        if wants(repo) and hook.is_ours(cwd=repo):
            hook.cover(override(), repo)
    return status()


def undo():
    if hook.git_out("config", "--global", "--get", "core.hooksPath") == hooks_dir():
        git("config", "--global", "--unset", "core.hooksPath")
    for repo in repos():
        if hook.included(override(), repo):
            git("config", "--local", "--fixed-value", "--unset-all", "include.path", override(), cwd=repo)
    made = [override()] + [os.path.join(hooks_dir(), n) for n in HOOKS] + [os.path.join(home(), f) for f in FILES]
    for path in made:
        if os.path.isfile(path):
            os.remove(path)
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
