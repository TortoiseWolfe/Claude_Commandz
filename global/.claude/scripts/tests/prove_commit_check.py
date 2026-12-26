#!/usr/bin/env python3
"""Prove the installed commit and push check with fakes made at run time, using the real gitleaks, in a throwaway home.

Use when: you need the count "n of n stopped at commit, n of n stopped at push". Nothing outside a fresh temp folder is
read or written, the remote is a bare folder inside it, and no fake is ever printed.
"""
import base64
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def rand(alphabet, n):
    return "".join(random.SystemRandom().choice(alphabet) for _ in range(n))


def shapes(known_value):
    """name -> (file, text, the parts of the text that must never be printed)."""
    ingest = secrets.token_hex(24)
    word = random.choice(["changeme", "password123", "letmein123"])
    cloud = "AKIA" + rand("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", 16)
    dbpw = secrets.token_urlsafe(18)
    body = base64.b64encode(os.urandom(1200)).decode()
    pem = "-----BEGIN RSA %s KEY-----\n" % "PRIVATE" + "\n".join(body[i:i + 64] for i in range(0, len(body), 64)) \
        + "\n-----END RSA %s KEY-----\n" % "PRIVATE"
    envpw = secrets.token_urlsafe(20)
    return {
        "ingest key in a compose file": ("docker-compose.yml",
                                         "services:\n  app:\n    environment:\n      INGEST_KEY: %s\n" % ingest, [ingest]),
        "placeholder admin password in a compose file": (
            "compose.yaml", "services:\n  app:\n    environment:\n      - FIRST_ADMIN_PASSWORD=%s\n" % word, [word]),
        "cloud key": ("notes.txt", "aws_access_key_id = %s\n" % cloud, [cloud]),
        "database URL": ("app.yaml", "database: postgres://app:%s@db.example.org:5432/app\n" % dbpw, [dbpw]),
        "private key": ("deploy_key", pem, [body[:64]]),
        ".env file": (".env", "APP_ENV=production\nSESSION_SECRET=%s\n" % envpw, [envpw]),
        "a value this machine already holds": ("readme.md", "use %s to log in\n" % known_value, [known_value]),
    }


class Box:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="commit-check-proof-")
        self.repos = os.path.join(self.root, "repos")
        self.said = []
        gitleaks = shutil.which("gitleaks") or os.path.expanduser("~/.local/bin/gitleaks")
        os.makedirs(os.path.join(self.root, ".local/bin"))
        os.makedirs(os.path.join(self.repos, "keep"))
        self.gitleaks = os.path.join(self.root, ".local/bin/gitleaks")
        os.symlink(os.path.realpath(gitleaks), self.gitleaks)
        self.env = {"HOME": self.root, "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "LANG": "C.UTF-8"}
        self.known = secrets.token_urlsafe(24)
        with open(os.path.join(self.repos, "keep", ".env"), "w") as fh:
            fh.write("SERVICE_TOKEN=%s\n" % self.known)
        self.git(self.root, "config", "--global", "user.name", "Proof")
        self.git(self.root, "config", "--global", "user.email", "proof@example.invalid")
        self.git(self.root, "config", "--global", "init.defaultBranch", "main")

    def run(self, cwd, *cmd):
        r = subprocess.run(list(cmd), cwd=cwd, env=self.env, capture_output=True, text=True)
        self.said.append(r.stdout + r.stderr)
        return r

    def git(self, cwd, *args):
        return self.run(cwd, "git", *args)

    def install(self, what="install"):
        return self.run(self.root, sys.executable, "-I", os.path.join(SCRIPTS, "install_commit_check.py"), what)

    def repo(self, name, husky=False):
        path = os.path.join(self.repos, name)
        os.makedirs(path)
        bare = os.path.join(self.root, name + ".git")
        self.git(self.root, "init", "-q", "--bare", bare)
        self.git(path, "init", "-q")
        if husky:
            self.git(path, "config", "core.hooksPath", ".husky/_")
        self.write(path, "README", "hello\n")
        self.git(path, "add", "README")
        self.git(path, "commit", "-qm", "first")
        self.git(path, "remote", "add", "origin", bare)
        self.git(path, "push", "-q", "origin", "main")
        return path

    @staticmethod
    def write(path, name, text):
        with open(os.path.join(path, name), "w") as fh:
            fh.write(text)

    def head(self, cwd):
        return self.git(cwd, "rev-parse", "HEAD").stdout.strip()


def stopped_at(box, repo, branch, name, text):
    """(stopped at commit, stopped at push, the refusal text) for one fake."""
    box.git(repo, "checkout", "-q", "-B", branch, "main")
    box.write(repo, name, text)
    box.git(repo, "add", "-f", name)
    before = box.head(repo)
    r = box.git(repo, "commit", "-m", "add")
    at_commit = r.returncode != 0 and box.head(repo) == before and "secret check:" in r.stderr
    said = r.stderr
    box.git(repo, "commit", "--no-verify", "-qm", "add")
    p = box.git(repo, "push", "origin", branch)
    remote = box.git(repo, "ls-remote", "origin", "refs/heads/" + branch).stdout.strip()
    at_push = p.returncode != 0 and not remote and "secret check:" in p.stderr
    box.git(repo, "checkout", "-q", "-f", "main")
    return at_commit, at_push, said + p.stderr


def main():
    box = Box()
    fails = []
    try:
        r = box.install()
        if r.returncode != 0:
            print(r.stdout + r.stderr)
            return 2
        fakes = shapes(box.known)
        plain = box.repo("plain")
        commits = pushes = 0
        for i, (label, fake) in enumerate(fakes.items()):
            c, p, said = stopped_at(box, plain, "fake%d" % i, fake[0], fake[1])
            commits, pushes = commits + c, pushes + p
            print("%-46s commit %-7s push %-7s" % (label, "stopped" if c else "PASSED", "stopped" if p else "PASSED"))
            for line in said.split("\n"):
                if line.startswith("  ") and "false alarm" not in line:
                    print("      " + line.strip())

        def expect(what, ok):
            print("%-4s %s" % ("ok" if ok else "FAIL", what))
            if not ok:
                fails.append(what)

        box.write(plain, "compose.yml", "services:\n  a:\n    environment:\n      DB_PASSWORD: ${DB_PASSWORD}\n"
                  "      API_KEY: ''\n      TOKEN_FILE: /run/secrets/token\n")
        box.git(plain, "add", "compose.yml")
        expect("references and empty values commit", box.git(plain, "commit", "-qm", "clean").returncode == 0)
        expect("and push", box.git(plain, "push", "-q", "origin", "main").returncode == 0)

        name, text, _ = fakes["ingest key in a compose file"]
        tree = os.path.join(box.root, "worktree")
        box.git(plain, "worktree", "add", "-q", "-b", "wt", tree)
        box.write(tree, name, text)
        box.git(tree, "add", name)
        r = box.git(tree, "commit", "-m", "add")
        expect("stopped in a linked worktree", r.returncode != 0 and "secret check:" in r.stderr)

        line = [x for x in r.stderr.split("\n") if "false alarm?" in x][0].split(":  ", 1)[1]
        box.write(tree, ".gitleaksignore", line + "\n")
        expect("an excuse that is not staged does not count", box.git(tree, "commit", "-m", "add").returncode != 0)
        box.git(tree, "add", ".gitleaksignore")
        r = box.git(tree, "commit", "-m", "excused")
        expect("one reviewed line excuses it at commit", r.returncode == 0)
        expect("and at push", box.git(tree, "push", "-q", "origin", "wt").returncode == 0)

        husky = box.repo("husky", husky=True)
        box.install()
        box.git(husky, "config", "core.hooksPath", ".husky/_")          # what husky's own install does again
        box.write(husky, name, text)
        box.git(husky, "add", name)
        r = box.git(husky, "commit", "-m", "add")
        expect("stopped in a repo with its own hook folder, after it sets it again",
               r.returncode != 0 and "secret check:" in r.stderr)

        only_git = os.path.join(box.root, "only-git")                   # no docker to fall back to
        os.makedirs(only_git)
        os.symlink(shutil.which("git"), os.path.join(only_git, "git"))
        box.write(plain, "new.txt", "nothing secret\n")
        box.git(plain, "add", "new.txt")
        os.remove(box.gitleaks)
        usual, box.env["PATH"] = box.env["PATH"], only_git
        r = box.run(plain, os.path.join(only_git, "git"), "commit", "-m", "clean")
        expect("no gitleaks, no commit, and it says why", r.returncode != 0 and "could not run" in r.stderr)
        box.run(plain, os.path.join(only_git, "git"), "commit", "--no-verify", "-qm", "clean")
        r = box.run(plain, os.path.join(only_git, "git"), "push", "origin", "main")
        expect("no gitleaks, no push", r.returncode != 0 and "could not run" in r.stderr)
        box.env["PATH"] = usual
        os.remove(os.path.join(box.root, ".local/share/commit-check/secret_scan.py"))
        r = box.git(plain, "push", "origin", "main")
        expect("the check's own file missing, no push", r.returncode != 0 and "refused" in r.stderr)

        printed = "".join(box.said)
        leaked = [label for label, fake in fakes.items() for h in fake[2] if h in printed]
        expect("no fake value was printed by anything", not leaked)

        expect("undo leaves git with no setting of ours",
               box.install("undo").returncode == 0
               and box.git(husky, "config", "--get", "core.hooksPath").stdout.strip() == ".husky/_"
               and not box.git(plain, "config", "--get", "core.hooksPath").stdout.strip())
        n = len(fakes)
        print("FAKES STOPPED %d of %d at commit, %d of %d at push; other checks failed: %d" % (commits, n, pushes, n, len(fails)))
        return 0 if commits == n and pushes == n and not fails else 1
    finally:
        shutil.rmtree(box.root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
