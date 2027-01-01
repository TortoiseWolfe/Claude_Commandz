"""The commit and push secret check: secret_literals.py, git_secret_hook.py, install_commit_check.py.

A fake gitleaks stands in for the real one (CI has none); prove_commit_check.py is the proof with the real program.
Every value here is made up at run time or is a plain placeholder word."""

import os
import secrets
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402

import git_secret_hook as hook  # noqa: E402
import secret_literals as lit  # noqa: E402

FAKE_GITLEAKS = """#!{py}
import json, os, re, sys
a = sys.argv[1:]
if os.path.exists(os.path.join(os.environ["HOME"], "gitleaks-broken")):
    sys.exit(3)
found = []
for folder, _dirs, files in os.walk("."):
    for f in files:
        path = os.path.relpath(os.path.join(folder, f), ".")
        with open(path, "rb") as fh:
            for n, line in enumerate(fh.read().split(b"\\n"), 1):
                if b"SHAPE-MARK" in line or re.search(rb"secret[\\w-]*:[0-9a-f]{{16}}", line):
                    found.append({{"RuleID": "fake-rule", "File": path, "StartLine": n, "EndLine": n}})
with open(a[a.index("--report-path") + 1], "w") as out:
    json.dump(found, out)
sys.exit(1 if found else 0)
"""


# Runs the installer with writes to one file failing for every user (root ignores mode bits): argv is file, how, script, mode.
FAILING_OPEN = """import builtins, os, runpy, sys
target, how, script, what = sys.argv[1:]
real_stat = os.stat
def owned_by_another(path, *a, **k):
    st = real_stat(path, *a, **k)
    if how == "owner" and path == os.path.realpath(target):
        return os.stat_result(list(st)[:4] + [st.st_uid + 1] + list(st)[5:10])
    return st
os.stat = owned_by_another
real = builtins.open
def guarded(path, mode="r", *a, **k):
    if path == target:
        if how == "locked" and set(mode) & set("wax+"):
            raise PermissionError(13, "Permission denied", path)
        if how == "full" and "a" in mode:
            raise OSError(28, "No space left on device", path)
        if how == "crash" and "a" in mode:
            raise RuntimeError("stopped partway")
    return real(path, mode, *a, **k)
builtins.open = guarded
sys.argv = [script, what]
runpy.run_path(script, run_name="__main__")
"""


def compose(line):
    return "services:\n  app:\n    environment:\n      " + line + "\n"


class Literals(unittest.TestCase):
    def names(self, path, text):
        return [name for _line, _kind, name in lit.find(path, text)]

    def test_placeholder_word_in_compose_is_found(self):
        for word in ("changeme", "password", "letmein"):
            text = compose("- FIRST_ADMIN_PASSWORD=" + word)
            self.assertEqual(lit.find("compose.yaml", text), [(4, lit.LITERAL, "FIRST_ADMIN_PASSWORD")])

    def test_each_config_form_is_found(self):
        value = secrets.token_hex(16)
        for path, text in (("docker-compose.yml", compose("Ingest__Key: " + value)),
                           ("stack.env", "export API_TOKEN=" + value),
                           ("app.json", '{"clientSecret": "%s"}' % value),
                           ("app.toml", 'password = "%s"' % value),
                           ("Dockerfile", "ENV DB_PASSWORD " + value),
                           ("settings.py", 'SECRET_KEY = "%s"' % value),
                           ("pod.yaml", "  - name: DB_PASSWORD\n    value: " + value),
                           ("compose.yml", compose("DB_PASSWORD: ${DB_PASSWORD:-%s}" % value))):
            self.assertTrue(lit.find(path, text), path)

    def test_references_and_empty_values_pass(self):
        for value in ("${DB_PASSWORD}", "$DB_PASSWORD", "${DB_PASSWORD:?set it}", "${DB_PASSWORD:-}", "''", "",
                      "${{ secrets.DB }}", "{{ db_password }}", "/run/secrets/db", "!secret db"):
            self.assertEqual(lit.find("compose.yml", compose("DB_PASSWORD: " + value)), [], value)

    def test_names_that_only_point_at_a_secret_pass(self):
        for name in ("PASSWORD_MIN_LENGTH", "TOKEN_FILE", "PUBLIC_KEY", "PRIMARY_KEY", "cache_key"):
            self.assertEqual(self.names("app.env", name + "=abcdefgh12345678"), [], name)

    def test_password_in_a_url_is_found_in_any_file(self):
        url = "postgres://%s:%s@db.example.org/app" % ("app", secrets.token_hex(8))
        self.assertEqual(lit.find("notes.md", url), [(1, lit.URL_LITERAL, "URL")])

    def test_private_key_is_found_in_any_file(self):
        text = "-----BEGIN %s KEY-----\n%s\n" % ("PRIVATE", "A" * 64)
        self.assertEqual(lit.find("notes.txt", text), [(1, lit.PEM_KIND, "PEM")])

    def test_code_that_is_not_a_config_file_and_lock_files_are_left_alone(self):
        line = 'password = "%s"' % secrets.token_hex(8)
        self.assertEqual(lit.find("src/login.py", line), [])
        self.assertEqual(lit.find("package-lock.json", "{%s}" % line), [])


    def test_a_word_before_the_secret_word_does_not_hide_it(self):
        for name in ("EMAIL_HOST_PASSWORD", "NEXT_AUTH_SECRET", "FILE_ENCRYPTION_SECRET", "RESET_TOKEN",
                     "OAUTH_PROVIDER_SECRET"):
            self.assertEqual(self.names("compose.yml", compose(name + ": changeme")), [name], name)

    def test_lines_inside_a_yaml_block_are_read(self):
        text = "jobs:\n  run: |\n    export DB_PASSWORD=changeme\n"
        self.assertEqual(self.names("ci.yml", text), ["DB_PASSWORD"])

    def test_a_default_written_into_a_reference_is_found(self):
        for text in (compose("DATABASE_URL: postgres://app:${POSTGRES_PASSWORD:-changeme}@db/app"),
                     "    command: redis-server --requirepass ${REDIS_PASSWORD:-changeme}\n",
                     "    command: redis-server --requirepass changeme\n"):
            self.assertTrue(lit.find("compose.yml", text), text)

    def test_references_in_an_address_or_a_flag_pass(self):
        for text in (compose("DATABASE_URL: postgres://app:${POSTGRES_PASSWORD}@db/app"),
                     "    command: redis-server --requirepass ${REDIS_PASSWORD}\n",
                     "    command: docker login --password-stdin ghcr.io\n",
                     'url = "postgres://app:${encodeURIComponent(pw)}@db/app"\n'):
            self.assertEqual(lit.find("compose.yml", text), [], text)

    def test_a_word_in_angle_brackets_is_written_out(self):
        self.assertEqual(self.names("compose.yml", compose("DB_PASSWORD: <changeme>")), ["DB_PASSWORD"])

    def test_other_settings_forms_are_read(self):
        word = "change" + "me"
        for path, text in (("pyproject.toml", 'db = { user = "a", password = "%s" }\n'),
                           ("redis.conf", "requirepass %s\n"),
                           ("app.json5", "{\n  password: '%s',\n}\n"),
                           ("app.jsonc", "{password: '%s'}\n"),
                           ("compose.yml", "      DB_PASSWORD:\n        %s\n"),
                           (".env", "AZURE_STORAGE_KEY=%s\n")):
            self.assertTrue(lit.find(path, text % word), path)

    def test_a_comment_does_not_hide_a_value(self):
        word = "change" + "me"
        for path, text in (("app.jsonc", '{\n  /* x */ "password": "%s"\n}\n'),
                           ("app.json5", "{\n  /* a\n  */ password: '%s',\n}\n"),
                           ("tsconfig.jsonc", '{"include": ["**/*.ts"],\n "password": "%s"}\n'),
                           ("config.js", "/* x */ const password = '%s';\n")):
            self.assertTrue(lit.find(path, text % word), path)
        for path, text in (("config.js", "const re = /a\\/*b/; const password = '%s'; /* c */\n"),
                           ("config.php", "# conf/*.php\n$password = '%s';\n// */\n"),
                           ("config.js", "// const password = '%s';\n"),
                           ("app.json5", "{\n  /* old\n  settings */ password: '%s',\n}\n")):
            self.assertTrue(lit.find(path, text % word), path)
        self.assertEqual(lit.find("gitleaks.toml", "secretGroup = 1\n"), [])

    def test_a_compact_pair_at_the_start_of_a_line_is_read(self):
        word = "change" + "me"
        for path, text in (("app.jsonc", '{\n  "API_TOKEN":"%s",\n}\n'),
                           ("app.json5", "{\n  'API_TOKEN':'%s',\n}\n"),
                           ("app.json5", "{password:'%s'}\n"),
                           ("app.json5", "{\n  password:'%s',\n}\n"),
                           ("values.yaml", '  "API_TOKEN":"%s",\n')):
            self.assertTrue(lit.find(path, text % word), path)

    def test_a_mapping_under_a_secret_name_is_not_a_value(self):
        for text in ("  password:\n    valueFrom:\n      secretKeyRef:\n", "  secret:\n    - name: tls\n",
                     "  token:\n    ${API_TOKEN}\n"):
            self.assertEqual(lit.find("k8s.yml", text), [], text)

    def test_npmrc_netrc_and_code_fallbacks_are_found(self):
        for path, text in ((".npmrc", "//registry.example.invalid/:_authToken=changeme\n"),
                           (".netrc", "machine host.example.invalid login me password changeme\n"),
                           ("config.js", "const secret = process.env.JWT_SECRET || 'changeme';\n"),
                           ("settings.py", 'X = os.environ.get("SECRET_KEY", "changeme")\n'),
                           ("app.env", "ADMIN_TOKEN=12345678\n")):
            self.assertTrue(lit.find(path, text), path)


class WhoseRepo(unittest.TestCase):
    def test_owner_is_read_from_every_address_form(self):
        for url, owner in (("https://github.com/TortoiseWolfe/x.git", "TortoiseWolfe"),
                           ("git@github.com:Someone/x.git", "Someone"),
                           ("ssh://git@host.example:222/Org/x.git", "Org"),
                           ("https://github.com/Org/x", "Org")):
            self.assertEqual(hook.HOSTED.match(url).group("owner"), owner)

    def test_only_a_known_forge_under_another_account_is_left_alone(self):
        for url in ("https://github.com/Someone/x.git", "git@github.com:Someone/x.git"):
            self.assertTrue(hook.is_foreign(url), url)
        for url in ("/srv/git/x.git", "file:///srv/git/x.git", "../x.git", "https://github.com/TurtleWolfe/x",
                    "ssh://git@myserver/home/me/x.git", "me@myserver:/srv/git/x.git", "me@myserver:srv/x.git",
                    "https://git.example.org/Someone/x.git", "gh:Someone/x.git"):
            self.assertFalse(hook.is_foreign(url), url)


class Installed(unittest.TestCase):
    def setUp(self):
        self.root = fresh_dir(self)
        bin_dir = os.path.join(self.root, ".local/bin")
        os.makedirs(bin_dir)
        os.makedirs(os.path.join(self.root, "repos/keep"))
        self.gitleaks = os.path.join(bin_dir, "gitleaks")
        with open(self.gitleaks, "w") as fh:
            fh.write(FAKE_GITLEAKS.format(py=sys.executable))
        os.chmod(self.gitleaks, 0o755)
        self.known = secrets.token_urlsafe(24)
        self.write("repos/keep", ".env", "SERVICE_TOKEN=%s\n" % self.known)
        self.env = {"HOME": self.root, "PATH": bin_dir + ":/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "LANG": "C.UTF-8"}
        for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("init.defaultBranch", "main")):
            self.git(self.root, "config", "--global", key, value)
        self.bare = os.path.join(self.root, "bare.git")
        self.repo = os.path.join(self.root, "repos/app")
        self.git(self.root, "init", "-q", "--bare", self.bare)
        self.git(self.root, "init", "-q", self.repo)
        self.write("repos/app", "README", "hello\n")
        self.git(self.repo, "add", "README")
        self.git(self.repo, "commit", "-qm", "first")
        self.git(self.repo, "remote", "add", "origin", self.bare)
        self.git(self.repo, "push", "-q", "origin", "main")

    def run_in(self, cwd, *cmd):
        return subprocess.run(list(cmd), cwd=cwd, env=self.env, capture_output=True, text=True, timeout=120)

    def git(self, cwd, *args):
        return self.run_in(cwd, "git", *args)

    def install(self, what="install"):
        return self.run_in(self.root, sys.executable, "-I", str(SCRIPTS / "install_commit_check.py"), what)

    def write(self, folder, name, text):
        with open(os.path.join(self.root, folder, name), "w") as fh:
            fh.write(text)

    def stage(self, name, text):
        self.write("repos/app", name, text)
        self.git(self.repo, "add", "-f", name)

    def commit(self, *extra):
        return self.git(self.repo, "commit", "-m", "add", *extra)

    def on(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("LIVE ON 1 of 1", r.stdout)

    def stopped_both_times(self, name, text, hidden):
        self.on()
        self.stage(name, text)
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("secret check:", r.stderr)
        self.commit("--no-verify", "-q")
        p = self.git(self.repo, "push", "origin", "main")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("secret check:", p.stderr)
        self.assertNotIn(hidden, r.stdout + r.stderr + p.stdout + p.stderr)

    def test_literal_is_stopped_at_commit_and_push(self):
        value = secrets.token_hex(20)
        self.stopped_both_times("compose.yml", compose("API_KEY: " + value), value)

    def test_known_value_is_stopped_at_commit_and_push(self):
        self.stopped_both_times("notes.md", "use %s\n" % self.known, self.known)

    def test_gitleaks_finding_is_stopped_at_commit_and_push(self):
        value = "SHAPE-MARK-" + secrets.token_hex(8)
        self.stopped_both_times("notes.md", value + "\n", value)

    def test_env_file_is_stopped(self):
        self.on()
        self.stage(".env", "REGION=somewhere\n")
        self.assertIn(".env file", self.commit().stderr)

    def test_a_reference_commits_and_pushes(self):
        self.on()
        self.stage("compose.yml", compose("API_KEY: ${API_KEY}"))
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.git(self.repo, "push", "-q", "origin", "main").returncode, 0)

    def test_one_staged_line_excuses_and_only_that_line(self):
        self.on()
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        line = [x for x in self.commit().stderr.split("\n") if "false alarm?" in x][0].split(":  ", 1)[1]
        self.write("repos/app", ".gitleaksignore", line + "\n")
        self.assertNotEqual(self.commit().returncode, 0, "not staged yet, so it does not count")
        self.git(self.repo, "add", ".gitleaksignore")
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.git(self.repo, "push", "-q", "origin", "main").returncode, 0)
        self.stage("compose.yml", compose("DB_PASSWORD: letmein"))
        self.assertNotEqual(self.commit().returncode, 0)

    def test_excusing_a_private_key_does_not_excuse_the_next_one(self):
        def pem(letter):
            return "-----BEGIN %s KEY-----\n%s\n-----END %s KEY-----\n" % ("PRIVATE", letter * 64, "PRIVATE")
        self.on()
        self.stage("key.txt", pem("A"))
        line = [x for x in self.commit().stderr.split("\n") if "false alarm?" in x][0].split(":  ", 1)[1]
        self.stage(".gitleaksignore", line + "\n")
        self.assertEqual(self.commit().returncode, 0)
        self.stage("key.txt", pem("B"))
        self.assertNotEqual(self.commit().returncode, 0)

    def test_an_excused_env_file_is_refused_again_for_a_new_value(self):
        self.on()
        self.stage(".env", "REGION=somewhere\n")
        line = [x for x in self.commit().stderr.split("\n") if "false alarm?" in x][0].split(":  ", 1)[1]
        self.stage(".gitleaksignore", line + "\n")
        self.assertEqual(self.commit().returncode, 0)
        self.stage(".env", "REGION=somewhere\nDB_PASSWORD=changeme\n")
        self.assertNotEqual(self.commit().returncode, 0)

    def test_fingerprint_lines_in_the_ignore_file_commit_and_push(self):
        self.on()
        lines = ["compose.yml:secret-check:" + secrets.token_hex(8), "a folder/x.yml:generic-api-key:12",
                 "%s:app.env:1password-secret-key:3" % secrets.token_hex(20), "notes.md:jwt:4"]
        self.stage(".gitleaksignore", "\n".join(lines) + "\n")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        p = self.git(self.repo, "push", "-q", "origin", "main")
        self.assertEqual(p.returncode, 0, p.stderr)

    def refused_in_the_ignore_file(self, line, hidden):
        self.stage(".gitleaksignore", line + "\n")
        self.commit("-q")                       # no hook yet, so the line is in history for the push to meet
        self.on()
        p = self.git(self.repo, "push", "origin", "main")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(".gitleaksignore:1  gitleaks", p.stderr)
        self.stage(".gitleaksignore", "# changed\n" + line + " \n")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".gitleaksignore:2  gitleaks", r.stderr)
        self.assertNotIn(hidden, r.stdout + r.stderr + p.stdout + p.stderr)

    def test_a_key_on_its_own_line_in_the_ignore_file_is_refused(self):
        value = "SHAPE-MARK-" + secrets.token_hex(8)
        self.refused_in_the_ignore_file(value, value)

    def test_a_key_in_the_file_slot_of_a_fingerprint_is_refused(self):
        value = "SHAPE-MARK-" + secrets.token_hex(8)
        self.refused_in_the_ignore_file("%s:secret-check:%s" % (value, secrets.token_hex(8)), value)

    def test_a_fingerprint_with_more_after_it_is_refused(self):
        value = secrets.token_hex(8)
        self.refused_in_the_ignore_file("x.yml:secret-check:%s and more" % value, value)

    def test_a_key_where_the_rule_name_goes_is_refused(self):
        value = "a1b2" + secrets.token_hex(8)
        self.refused_in_the_ignore_file("app_secret:%s:1" % value, value)

    def test_a_receiving_repo_keeps_its_own_server_hook(self):
        hooks = os.path.join(self.bare, "hooks")
        os.makedirs(hooks, exist_ok=True)
        with open(os.path.join(hooks, "pre-receive"), "w") as fh:
            fh.write("#!/bin/sh\nexit 9\n")
        os.chmod(os.path.join(hooks, "pre-receive"), 0o755)
        self.on()
        self.stage("new.txt", "nothing secret\n")
        self.assertEqual(self.commit().returncode, 0)
        self.assertNotEqual(self.git(self.repo, "push", "origin", "main").returncode, 0)

    def test_broken_or_missing_gitleaks_refuses(self):
        self.on()
        self.stage("new.txt", "nothing secret\n")
        self.write(".", "gitleaks-broken", "")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not run", r.stderr)
        self.commit("--no-verify", "-q")
        r = self.git(self.repo, "push", "origin", "main")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("could not run", r.stderr)

    def test_missing_check_file_refuses(self):
        self.on()
        os.remove(os.path.join(self.root, ".local/share/commit-check/secret_scan.py"))
        self.stage("new.txt", "nothing secret\n")
        self.assertNotEqual(self.commit().returncode, 0)

    def test_nothing_to_compare_known_values_with_refuses(self):
        self.on()
        os.remove(os.path.join(self.root, "repos/keep/.env"))
        self.stage("new.txt", "nothing secret\n")
        self.assertIn("could not run", self.commit().stderr)

    def test_someone_elses_repo_is_left_alone(self):
        self.on()
        self.git(self.repo, "remote", "set-url", "origin", "https://github.com/Someone/app.git")
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        self.assertEqual(self.commit().returncode, 0)

    def test_the_repos_own_hook_still_runs(self):
        mark = os.path.join(self.root, "ran")
        own = os.path.join(self.repo, ".git/hooks/pre-commit")
        os.makedirs(os.path.dirname(own), exist_ok=True)
        with open(own, "w") as fh:
            fh.write("#!/bin/sh\ntouch %s\nexit 7\n" % mark)
        os.chmod(own, 0o755)
        self.on()
        self.stage("new.txt", "nothing secret\n")
        self.assertNotEqual(self.commit().returncode, 0)
        self.assertTrue(os.path.exists(mark))

    def test_a_repo_with_its_own_hook_folder_is_covered_and_undo_puts_it_back(self):
        self.git(self.repo, "config", "core.hooksPath", ".husky/_")
        self.on()
        self.git(self.repo, "config", "core.hooksPath", ".husky/_")
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        self.assertIn("secret check:", self.commit().stderr)
        self.assertEqual(self.install("status").returncode, 0)
        self.assertEqual(self.install("undo").returncode, 0)
        self.assertEqual(self.git(self.repo, "config", "--get", "core.hooksPath").stdout.strip(), ".husky/_")
        self.assertEqual(self.git(self.root, "config", "--global", "--get", "core.hooksPath").stdout, "")
        self.assertEqual(self.commit().returncode, 0)

    def test_husky_set_up_after_install_does_not_switch_the_check_off(self):
        os.makedirs(os.path.join(self.repo, ".husky"))
        self.on()
        self.git(self.repo, "config", "core.hooksPath", ".husky/_")
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        self.assertIn("secret check:", self.commit().stderr)

    def test_a_hook_setting_gained_later_does_not_switch_the_check_off(self):
        self.on()
        self.git(self.repo, "config", "core.hooksPath", "elsewhere")
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        self.assertIn("secret check:", self.commit().stderr)

    def test_a_new_clone_with_husky_is_covered(self):
        self.on()
        os.makedirs(os.path.join(self.repo, ".husky"))
        self.write("repos/app", ".husky/pre-commit", "exit 0\n")
        self.git(self.repo, "add", ".husky/pre-commit")
        self.assertEqual(self.commit().returncode, 0)
        clone = os.path.join(self.root, "repos/copy")
        self.git(self.root, "clone", "-q", self.repo, clone)
        self.git(clone, "config", "core.hooksPath", ".husky/_")
        self.write("repos/copy", "compose.yml", compose("DB_PASSWORD: changeme"))
        self.git(clone, "add", "compose.yml")
        self.assertIn("secret check:", self.git(clone, "commit", "-m", "add").stderr)

    def test_a_push_to_a_new_server_reads_everything(self):
        self.stage("compose.yml", compose("DB_PASSWORD: changeme"))
        self.assertEqual(self.commit().returncode, 0)
        self.git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.on()
        new = os.path.join(self.root, "new.git")
        self.git(self.root, "init", "-q", "--bare", new)
        self.git(self.repo, "remote", "set-url", "origin", new)
        r = self.git(self.repo, "push", "origin", "HEAD:main")
        self.assertIn("secret check:", r.stderr)
        self.assertNotEqual(r.returncode, 0)

    def test_a_rename_into_a_settings_file_is_read(self):
        self.stage("compose.yml.example", compose("DB_PASSWORD: changeme"))
        self.assertEqual(self.commit().returncode, 0)
        self.on()
        self.git(self.repo, "mv", "compose.yml.example", "compose.yml")
        self.assertIn("secret check:", self.commit().stderr)

    def test_the_include_stays_last_when_the_repo_already_has_one(self):
        self.git(self.repo, "config", "include.path", "/nonexistent")
        self.git(self.repo, "config", "core.hooksPath", ".husky/_")
        self.on()

    def test_install_will_not_replace_another_global_hook_folder(self):
        self.git(self.root, "config", "--global", "core.hooksPath", "/somewhere/else")
        r = self.install()
        self.assertEqual(r.returncode, 2)
        self.assertIn("REFUSED", r.stderr)

    def test_install_without_gitleaks_is_refused(self):
        os.remove(self.gitleaks)
        only_git = os.path.join(self.root, "only-git")      # so a real gitleaks on this machine is not found
        os.makedirs(only_git)
        os.symlink(shutil.which("git"), os.path.join(only_git, "git"))
        self.env["PATH"] = only_git
        self.assertEqual(self.install().returncode, 2)

    # One repo that cannot be covered, between two that can: the walk is aaa, app, zzz.
    def three(self):
        for name in ("aaa", "zzz"):
            self.git(self.root, "init", "-q", os.path.join(self.root, "repos", name))

    def config(self, name):
        return os.path.join(self.root, "repos", name, ".git", "config")

    def state(self, name):
        with open(self.config(name), "rb") as fh:
            st = os.fstat(fh.fileno())
            return fh.read(), st.st_uid, st.st_gid, st.st_mode, st.st_ino

    def lines(self, name):
        with open(self.config(name)) as fh:
            return fh.read().count("override.gitconfig")

    def failing(self, how, what="install", name="app"):
        return self.run_in(self.root, sys.executable, "-I", "-c", FAILING_OPEN, self.config(name), how,
                           str(SCRIPTS / "install_commit_check.py"), what)

    def not_live(self, r, name="app"):
        start = "NOT LIVE  %s  (" % os.path.join(self.root, "repos", name)
        found = [ln for ln in r.stdout.split("\n") if ln.startswith(start)]
        self.assertEqual(len(found), 1, r.stdout + r.stderr)
        return found[0]

    def test_an_unwritable_config_does_not_stop_the_other_repos(self):
        self.three()
        os.chmod(self.config("app"), 0o444)
        before = self.state("app")
        for r in (self.failing("locked"), self.failing("locked", "status")):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            line = self.not_live(r)
            self.assertIn("can't be written by this account (%s, owned by " % self.config("app"), line)
            self.assertEqual(r.stdout.count("NOT LIVE"), 1)
            self.assertEqual(r.stdout.rstrip().split("\n")[-1], "LIVE ON 2 of 3 own repos")
        self.assertEqual((self.lines("aaa"), self.lines("app"), self.lines("zzz")), (1, 0, 1))
        self.assertEqual(self.state("app"), before)

    def test_a_config_that_becomes_writable_is_covered_on_the_next_run(self):
        self.three()
        self.assertEqual(self.failing("locked").returncode, 1)
        self.assertEqual((self.lines("app"), self.lines("zzz")), (0, 1))
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("LIVE ON 3 of 3", r.stdout)
        self.assertEqual((self.lines("aaa"), self.lines("app"), self.lines("zzz")), (1, 1, 1))

    def test_a_full_install_after_a_crash_partway_writes_each_line_once(self):
        self.three()
        self.assertIn("stopped partway", self.failing("crash").stderr)
        self.assertEqual((self.lines("aaa"), self.lines("app"), self.lines("zzz")), (1, 0, 0))
        for _ in range(2):
            self.assertEqual(self.install().returncode, 0)
        self.assertEqual((self.lines("aaa"), self.lines("app"), self.lines("zzz")), (1, 1, 1))

    def test_an_error_status_cannot_see_is_printed_by_install(self):
        self.three()
        r = self.failing("full")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("run install again; install hit: No space left on device", self.not_live(r))
        self.assertIn("LIVE ON 2 of 3", r.stdout)

    def test_status_says_why_a_repo_is_not_live(self):
        self.on()
        with open(self.config("app")) as fh:
            covered = fh.read()
        plain = covered[:covered.index("[include]")]

        def why(text):
            self.write("repos/app/.git", "config", text)
            r = self.install("status")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("LIVE ON 0 of 1", r.stdout)
            return self.not_live(r)

        self.assertIn("global setting reaches it today", why(plain))
        self.assertIn("of its own wins (core.hooksPath = elsewhere); run install again",
                      why(plain + "[core]\n\thooksPath = elsewhere\n"))
        self.assertIn("of its own wins (core.hooksPath = elsewhere))", why(covered + "[core]\n\thooksPath = elsewhere\n"))
        self.assertIn("git can't read the repo", why("[broken\n"))
        os.remove(os.path.join(self.root, ".local/share/commit-check/secret_scan.py"))
        self.assertIn("files are missing", why(covered))

    def undone(self, r):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("INCLUDE LINE NOT REMOVED  %s  (" % os.path.join(self.root, "repos/app"), r.stdout)
        self.assertNotIn("check is off", r.stdout)
        self.assertEqual((self.lines("aaa"), self.lines("app"), self.lines("zzz")), (0, 1, 0))
        self.assertEqual(self.git(self.root, "config", "--global", "--get", "core.hooksPath").stdout, "")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".local/share/commit-check/git_secret_hook.py")))

    def test_undo_goes_on_past_a_repo_git_cannot_change(self):
        self.three()
        self.assertEqual(self.install().returncode, 0)
        self.write("repos/app/.git", "config.lock", "")
        r = self.install("undo")
        self.undone(r)
        self.assertIn("could not lock", r.stdout)

    def test_undo_leaves_an_unwritable_config_as_it_is(self):
        self.three()
        self.assertEqual(self.install().returncode, 0)
        os.chmod(self.config("app"), 0o444)
        before = self.state("app")
        self.undone(self.failing("locked", "undo"))
        self.assertEqual(self.state("app"), before)

    def test_a_bad_git_folder_under_a_covered_parent_is_not_live(self):
        self.git(self.root, "init", "-q", os.path.join(self.root, "repos"))
        os.makedirs(os.path.join(self.root, "repos/bad/.git"))
        for r in (self.install(), self.install("status")):
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("uses a parent folder's", self.not_live(r, "bad"))
            self.assertIn("LIVE ON 2 of 3", r.stdout)

    def test_undo_names_a_repo_git_cannot_read_that_holds_the_line(self):
        self.three()
        self.assertEqual(self.install().returncode, 0)
        with open(self.config("app"), "a") as fh:
            fh.write("[broken\n")
        self.undone(self.install("undo"))

    def test_undo_names_that_repo_even_when_its_remote_became_someone_elses(self):
        self.three()
        self.assertEqual(self.install().returncode, 0)
        app = os.path.dirname(os.path.dirname(self.config("app")))
        for name in self.git(app, "remote").stdout.split():
            self.git(app, "remote", "remove", name)
        self.git(app, "remote", "add", "origin", "https://github.com/Someone/x.git")
        with open(self.config("app"), "a") as fh:
            fh.write("[broken\n")
        self.undone(self.install("undo"))

    def test_undo_does_not_change_the_owner_of_a_config(self):
        self.three()
        self.assertEqual(self.install().returncode, 0)
        before = self.state("app")
        r = self.failing("owner", "undo")
        self.undone(r)
        self.assertIn("would change its owner", r.stdout)
        self.assertEqual(self.state("app"), before)

    def test_undo_passes_over_an_unreadable_repo_of_someone_else(self):
        self.on()
        other = os.path.join(self.root, "repos/other")
        self.git(self.root, "init", "-q", other)
        self.write("repos/other/.git", "config", '[remote "origin"]\n\turl = https://github.com/Someone/x.git\n[broken\n')
        r = self.install("undo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
