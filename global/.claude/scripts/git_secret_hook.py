#!/usr/bin/env python3
"""The one script behind every git hook on this machine: the secret check at commit and push, then the repo's own hook.

Use when: never by hand. install_commit_check.py points git's core.hooksPath at small files that each run
`git_secret_hook.py <hook name> [git's arguments]`.

  pre-commit, pre-merge-commit   secret_scan.py --staged
  pre-push                       secret_scan.py --pushed <remote>
  post-checkout, post-merge      in a repo with a .husky or .githooks folder or its own hook setting, adds the include line
                                 that keeps this check the last word (a new clone gets it before anything installs husky)
  check-push <address>           the push check alone, no other hook run (lane_hide_secrets.sh, for a lane's push)
  every hook                     then the hook the repo had before (its own core.hooksPath, else .git/hooks)

Refuses (exit 1) on a finding AND when the check could not run. The check covers Jonathan's own repos: a repo whose every
remote is on a known forge under someone else's account only gets its own hooks run.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
OWNERS = {"tortoisewolfe", "turtlewolfe"}
COMMIT_HOOKS = ("pre-commit", "pre-merge-commit")
COVERING = ("post-checkout", "post-merge")
HOOK_FOLDERS = (".husky", ".githooks")
FORGES = {"github.com", "ssh.github.com", "gitlab.com", "bitbucket.org", "codeberg.org"}
# host, owner and nothing but a repo name after them: any other address shape is treated as ours
HOSTED = re.compile(r"^(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?P<h1>[^/:]+)(?::\d+)?/|(?:[\w.-]+@)?(?P<h2>[\w.-]{2,}):)"
                    r"(?P<owner>[\w.-]+)/[\w.-]+/?$", re.I)


def git_out(*args, cwd=None):
    r = subprocess.run(["git"] + list(args), capture_output=True, text=True, cwd=cwd)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def wants_include(top, own):
    """True for a repo that has, or is likely to get, a hook folder setting of its own, which would beat the global one."""
    return bool(own) or any(os.path.isdir(os.path.join(top, d)) for d in HOOK_FOLDERS)


def included(override, cwd=None):
    out = git_out("config", "--local", "--no-includes", "--get-all", "include.path", cwd=cwd)
    return override in (out or "").split("\n")


def cover(override, cwd=None):
    """Make override the last word in the repo's config: its own include section at the very end of the file (git config
    --add would put the line into an earlier [include] section, where a later setting beats it)."""
    common = git_out("rev-parse", "--git-common-dir", cwd=cwd)
    if common is None or included(override, cwd):
        return
    with open(os.path.join(cwd or os.getcwd(), common, "config"), "a") as fh:
        fh.write('[include]\n\tpath = "%s"\n' % override)


def is_ours(cwd=None, extra=()):
    """True unless every remote address is a known forge under somebody else's account. Anything else is ours."""
    out = git_out("config", "--get-regexp", r"^remote\..*\.(url|pushurl)$", cwd=cwd)
    urls = [ln.split(" ", 1)[1] for ln in (out or "").split("\n") if " " in ln] + [u for u in extra if u]
    if not urls:
        return True
    for url in urls:
        if not is_foreign(url):
            return True
    return False


def is_foreign(url):
    m = HOSTED.match(url)
    return bool(m) and (m.group("h1") or m.group("h2")).lower() in FORGES and m.group("owner").lower() not in OWNERS


def check(mode, refs=None):
    """0 to go on. The check runs from the files beside this one; test stand-ins in the environment are dropped."""
    env = {k: v for k, v in os.environ.items()
           if k != "GITLEAKS" and not k.startswith(("GITLEAKS_CONFIG", "KNOWN_SECRETS_"))}
    try:
        return subprocess.run([sys.executable, "-I", os.path.join(HERE, "secret_scan.py")] + mode,
                              env=env, input=refs).returncode
    except OSError as e:
        print("secret check could not run: %s" % e, file=sys.stderr)
        return 2


def repo_hook(name):
    """The hook this repo would have run without us, or None."""
    own = git_out("config", "--local", "--no-includes", "--get", "core.hooksPath")
    if own:
        folder = os.path.expanduser(own)
        if not os.path.isabs(folder):
            folder = os.path.join(git_out("rev-parse", "--show-toplevel") or os.getcwd(), folder)
    else:
        common = git_out("rev-parse", "--git-common-dir")
        if common is None:
            return None
        folder = os.path.join(os.path.abspath(common), "hooks")
    if os.path.realpath(folder) == os.path.realpath(os.path.join(HERE, "hooks")):
        return None
    hook = os.path.join(folder, name)
    return hook if os.path.isfile(hook) and os.access(hook, os.X_OK) else None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    name, args = argv[0], argv[1:]
    fed = sys.stdin.buffer.read() if name in ("pre-push", "check-push") else None
    if name == "check-push":
        if len(args) != 1:
            print(__doc__, file=sys.stderr)
            return 2
        return 1 if is_ours(extra=args) and check(["--pushed", args[0]], fed) != 0 else 0
    override = os.path.join(HERE, "override.gitconfig")
    if name in COVERING and os.path.isfile(override):
        top = git_out("rev-parse", "--show-toplevel")
        own = git_out("config", "--local", "--no-includes", "--get", "core.hooksPath")
        if top and wants_include(top, own) and is_ours():
            try:
                cover(override)
            except OSError as e:
                print("secret check: could not cover this repo (%s); run install_commit_check.py status" % e, file=sys.stderr)
    if name in COMMIT_HOOKS and is_ours():
        if check(["--staged"]) != 0:
            print("Commit refused: nothing was committed. (the check: %s)" % HERE, file=sys.stderr)
            return 1
    if name == "pre-push" and is_ours(extra=args[1:2]):
        if check(["--pushed", args[0] if args else ""], fed) != 0:
            print("Push refused: nothing was sent. (the check: %s)" % HERE, file=sys.stderr)
            return 1
    hook = repo_hook(name)
    if hook is None:
        return 0
    try:
        return subprocess.run([hook] + args, input=fed).returncode
    except OSError:
        return subprocess.run(["sh", hook] + args, input=fed).returncode


if __name__ == "__main__":
    sys.exit(main())
