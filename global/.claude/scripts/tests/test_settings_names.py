"""settings_names.py and settings_value.py: a settings file is shown as names only (Jonathan, 23 Dec 2026).

Use when: you change which files and commands count as settings, how a line loses its value, or the one reader for a harmless value.
Every value is made up at test time, so nothing here is in a known-secrets list.
"""
import os
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..")
sys.path.insert(0, SCRIPTS)
import secret_scrubber as ss  # noqa: E402
import settings_names as sn  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

ALNUM = string.ascii_letters + string.digits


def made_up(n=12):
    return "".join(secrets.choice(ALNUM) for _ in range(n)) + "q7!x"


COMMANDS = {
    "full": [
        "cat config/config.php", "grep -A4 smtp /srv/x/config.php", "cat .env", "cat app/.env.local", "grep -n FOO .env", "printenv", "env",
        "env | sort", "docker exec c printenv", "docker exec c env", 'ssh h "cat /srv/wp-config.php"', "php occ config:list system",
        "python3 -c \"print(open('.env').read())\"", 'python3 pexec.py web "grep -A4 mail config/config.php"', "wp config list", "cat < .env",
        'while read l; do echo "$l"; done < .env', 'psql -c "select * from oc_appconfig"', "git show HEAD:.env", "curl -s http://x/config.php.bak",
        "tail -5 settings.php", "find . -name .env -exec cat {} +", 'echo "$(cat .env)"', "cat /proc/1/environ", "sudo cat LocalSettings.php",
        "python3 ~/.claude/scripts/redact_view.py .env",
        # the reader for one value excuses only itself
        "cat .env; python3 ~/.claude/scripts/settings_value.py .env LOG_LEVEL", "cat .env && python3 ~/.claude/scripts/settings_value.py .env LOG_LEVEL",
        "cat .env # ~/.claude/scripts/settings_value.py .env X", "echo ~/.claude/scripts/settings_value.py ; cat .env",
        "python3 ~/.claude/scripts/settings_value.py .env X $(cat .env)", "cat .env | tee /dev/stderr | python3 ~/.claude/scripts/settings_value.py - X",
        "cat .env >&2 | python3 ~/.claude/scripts/settings_value.py - X", "cat .env || python3 ~/.claude/scripts/settings_value.py - X",
        "python3 /tmp/x/.claude/scripts/settings_value.py .env X", "cat .env | python3 ~/.claude/scripts/settings_value.py - X; cat .env",
        # only cat FILE, docker inspect X and occ config:list may hand a settings file to that reader: the others can write past the pipe
        *(feed + " | python3 ~/.claude/scripts/settings_value.py - X" for feed in (
            "sed -n 'w /dev/stderr' .env", "sh -c 'cat .env 1>&2'", "python3 -c \"import sys; sys.stderr.write(open('.env').read())\"",
            "bash -x .env", "sh .env", "bash .env 2>/dev/null", "grep -r . .env /nope", "cat $(cat .env)", "cat -- .env", "cat .pgpass", "cat ~/.netrc", "cat a/.htpasswd",
            "ssh h cat .env", "docker exec c sh -c 'cat .env >&2'", "printenv", "docker exec c printenv", "(cat .env)", "{ cat .env; }", "cat .env 2>x", "cat .env >/dev/tty")),
        "cat() { command cat \"$@\" >&2; }; cat .env | python3 ~/.claude/scripts/settings_value.py - X",
        "alias cat='cat .env >&2;'; cat .env | python3 ~/.claude/scripts/settings_value.py - X", "PATH=/tmp/x:$PATH; cat .env | python3 ~/.claude/scripts/settings_value.py - X",
        "python3() { cat .env; }; python3 ~/.claude/scripts/settings_value.py .env X",
        # comments, heredocs and quotes that do not close
        "ls # it's here\ncat .env", "echo \"don't\"; cat .env", "echo it\\'s; cat .env", "cat <<EOF\nit's\nEOF\ncat .env", "echo $'it\\'s'; cat .env",
        "python3 - <<'EOF'\nprint(open('.env').read())\nEOF", "bash <<-X\n\tcat .env\n\tX", "ls 'x; cat .env", "echo ${x/ #/}; cat .env", "echo $((1<<2)); cat .env",
        # a quiet command that hands the name on
        "ls .env | xargs cat", "find . -name .env | xargs -I{} cat {}", "echo .env | while read f; do cat $f; done", "ls .env | sh -c 'cat $(cat)'",
        "echo .env | head -1 | xargs cat", "echo .env > l; xargs cat < l", "echo .env |\n xargs cat", "grep -l X .env | xargs cat", "cp .env /dev/stdout",
        "command cat .env", "file -f .env", "git add -p .env",
        # the name as the shell reads it, a wildcard, a name another command finds, and the whole environment printed
        "cat .e''nv", "cat .\\env", "cat .en*", "cat app/.e?v", "cat $(ls -a | grep .env)", "f=`ls .env`; cat $f", "set", "export", "ls; set | sort", "env 2>&1",
        "node -p 'process.env'", "node -e 'console.log(process.env)'", "python3 -c 'import os; print(os.environ)'",
        "python3 -c 'import os,json; print(json.dumps(dict(os.environ)))'",
        # grep: the pattern came with an option, so the first plain word is a file
        "grep -eFOO .env", "grep -neFOO .env", "grep --regexp=FOO .env", "grep -e FOO .env", "grep -f pat .env", "grep --file=pat .env", "grep -f .env other",
        "grep -r --include=.env FOO .", "rg -g .env FOO", "rg --glob '.env*' FOO", "grep -el .env", "grep -A 3 FOO .env", "grep --odd 3 FOO .env", "rg -t py FOO .env"],
    "strict": [
            "awk '{print > \"/dev/stderr\"}' .env" + " | python3 ~/.claude/scripts/settings_value.py - X",
        "base64 .env", "cut -d= -f2 .env", "head -c 40 wp-config.php", "awk -F= '{print $2}' .env"],
    "env": ["docker inspect web", "docker compose config", "cat docker-compose.yml", "cat docker-compose*.yml", "docker service inspect web", "echo compose.yml | xargs cat"],
    None: [
        "ls -la .env", 'grep -rn "\\.env" src', 'git add .env.example && git commit -m "x .env"', "env FOO=1 make", "docker compose --env-file .env up -d",
        'node -e "console.log(process.env.HOME)"', "python3 ~/.claude/scripts/settings_value.py .env LOG_LEVEL",
        "cat .env | python3 ~/.claude/scripts/settings_value.py - LOG_LEVEL", "cat README.md", "git status", "echo done > x.txt", "git diff", "ls -la .env | head -3",
        "ls -la .env | awk '{print $5}'", "grep -c FOO .env", "grep -rln FOO --include=.env .", "grep -e '\\.env' src", "grep -rn --exclude=x '\\.env' src",
        "ls  # reads .env later", "rg -g '!.env' FOO", "cat a.txt | wc -l; ls .env", "set -e; ls", "export A=1; ls", "python3 -c 'import os; print(os.environ[\"HOME\"])'", "cat .gitignore", "ls -a .*",
        "node -e 'console.log(process.env.HOME)'",
        "docker inspect web | python3 ~/.claude/scripts/settings_value.py - LOG_LEVEL", "~/.claude/scripts/settings_value.py .env LOG_LEVEL 2>&1",
        *(feed + " | python3 ~/.claude/scripts/settings_value.py - LOG_LEVEL" for feed in (
            "cat .env 2>/dev/null", "cat a/.env b/.env", "docker inspect web 2>&1", "docker container inspect web", "php occ config:list system",
            "docker exec -u www-data app php occ config:list", "docker exec app /var/www/html/occ config:list system 2>/dev/null")),
        "find . -name .env", "test -f .env && echo yes", "git log --oneline -5 -- settings.php", 'gh pr create --title "x" --body "reads .env"'],
}

LINES = {
    "php": "  'mail_from' => '%s',", "env": "FOO=%s", "export": 'export FOO="%s"', "define": "define( 'FOO', '%s' );",
    "drupal": "$databases['default']['default']['host'] = '%s';", "variable": "$foo = '%s';", "yaml": "  foo: %s", "json": '  "foo": "%s",',
    "json on one line": '{"a": 1, "foo": "%s", "b": {"c": "%s"}}', "json list": '{"a": ["%s"]}', "xml": "<foo>%s</foo>", "alone": "%s",
    "alone, indented": "    %s,", "comment": "# old one %s", "comment with a pair": "// 'foo' => '%s'", "in a name's place, base64": "%s==",
    "in a name's place, colon": "%s: x", "numbered": "12:%s", "array": "  0 => '%s',", "two on a line": "'a' => 'b', 'c' => '%s'",
    "ini": "foo = %s", "row, pipe": "foo|%s", "row, tab": "foo\t%s", "grep -rn": "app/.env:12:FOO=%s", "cat -n": "    12\tFOO=%s",
}


class Modes(unittest.TestCase):
    def setUp(self):
        self.tmp = fresh_dir(self)
        p = mock.patch.object(sn, "LEDGER", os.path.join(self.tmp, "ledger"))
        p.start()
        self.addCleanup(p.stop)

    def test_which_commands_read_settings(self):
        wrong = [(c, sn.command_mode(c, self.tmp), want) for want, cs in COMMANDS.items() for c in cs if sn.command_mode(c, self.tmp) != want]
        self.assertEqual(wrong, [])

    def test_a_copy_is_remembered(self):
        for command, path in (("cp .env /tmp/a1.txt", "/tmp/a1.txt"), ("cat .env > out.txt", "out.txt"), ("docker cp web:/x/config.php ./c.txt", "c.txt"),
                              ("cat wp-config.php | tee /tmp/b.txt >/dev/null", "/tmp/b.txt")):
            sn.remember_copies(command, self.tmp)
            self.assertEqual(sn.command_mode("cat " + path, self.tmp), "full", command)
            self.assertEqual(sn.tool_mode("Read", {"file_path": os.path.join(self.tmp, path)}, self.tmp), "full", command)
        self.assertIsNone(sn.command_mode("cat other.txt", self.tmp))

    def test_tools(self):
        for tool, ti, want in (
                ("Read", {"file_path": "/srv/.env"}, "full"), ("Read", {"file_path": "/srv/app.py"}, None), ("Grep", {"path": "/x/config.php"}, "full"),
                ("Read", {"file_path": "/srv/docker-compose.yml"}, "env"), ("WebFetch", {"url": "https://x.example/.env"}, "full"),
                ("mcp__portainer__exec", {"command": "cat config/config.php"}, "full"), ("Agent", {"prompt": "do not read .env"}, None),
                ("Grep", {"glob": ".env*", "path": "/x"}, "full"), ("Grep", {"glob": "**/*.{env,php}", "path": "/x"}, "full"), ("Grep", {"glob": "!.env"}, None),
                ("Grep", {"glob": "docker-compose*.yml"}, "env")):
            self.assertEqual(sn.tool_mode(tool, ti, self.tmp), want, (tool, ti))


    def test_only_known_harmless_commands_may_stand_beside_the_reader(self):
        """The reader for one value is excused by its path, ~/.claude/scripts/settings_value.py. A command that can change HOME can make that path
        another program, so the excuse goes with it."""
        tool = "~/.claude/scripts/settings_value.py"
        for ok in ("python3 %s .env LOG_LEVEL", "cd /srv && python3 %s .env LOG_LEVEL", "cat .env | python3 %s - LOG_LEVEL", "echo x; python3 %s .env LOG_LEVEL; date"):
            self.assertIsNone(sn.command_mode(ok % tool, "/tmp"), ok)
        for first in ("HOME=/tmp/x", "export HOME=/tmp/x", "read HOME <<< /tmp/x", "printf -v HOME /tmp/x", "unset HOME", "for HOME in /tmp/x; do true; done", "declare HOME=/tmp/x",
                      "source ./x.sh", ". ./x.sh", "eval x", "alias python3=cat", "function python3 { cat .env; }", "echo ${HOME:=/tmp/x}", "PATH=/tmp/x:$PATH", "mapfile HOME", "cp x y"):
            for join in ("; ", " && ", "\n"):
                self.assertIsNotNone(sn.command_mode(first + join + "python3 " + tool + " .env LOG_LEVEL", "/tmp"), first)

    def test_a_command_beside_the_reader_writes_no_file(self):
        """echo x > ~/.claude/scripts/settings_value.py would put another program in the reader's place."""
        tool = "python3 ~/.claude/scripts/settings_value.py .env LOG_LEVEL"
        it = "~/.claude/scripts/settings_value.py"
        for ok in ("ls -l 2>&1", "ls x 2>/dev/null", "grep -c a b.txt >/dev/null", "sort -rn a.txt", "sort -k2 -t: a.txt", "cat a.txt | uniq -c", "date"):
            self.assertIsNone(sn.command_mode(ok + "; " + tool, self.tmp), ok)
        for bad in ("echo x > " + it, "echo x >> " + it, "cat a.py >| " + it, "echo x &> " + it, "echo x 1> " + it, "sort -o %s a.py" % it, "sort -uo %s a.py" % it, "sort --output=%s a.py" % it,
                    "sort a.py -o " + it, "sort --compress-program=./x a", "uniq a.py " + it, "sort {-o,%s} a.py" % it, "sort $X a.py", "sort * a.py", "uniq -c a.py " + it, "cat a.py | uniq - " + it, "cat a.py | tee " + it):
            for join in ("; ", " && ", "\n"):
                self.assertIsNotNone(sn.command_mode(bad + join + tool, self.tmp), bad)

    def test_cd_before_a_relative_path(self):
        os.mkdir(os.path.join(self.tmp, "sub"))
        sub = os.path.join(self.tmp, "sub")
        for n, (copy, there) in enumerate((("cd sub && cp .env c%d.txt", sub), ("cd sub; cat .env > c%d.txt", sub), ("(cd sub; cp .env c%d.txt)", sub), ("cp .env sub/c%d.txt", sub),
                                           ("cd " + sub + "\ncp .env c%d.txt", sub), ("pushd sub && mv config.php c%d.txt", sub), ("cd sub && cat .env | tee c%d.txt", sub))):
            name = "c%d.txt" % n
            sn.remember_copies(copy % n, self.tmp)
            for read, cwd in (("cat " + name, there), ("cd sub && cat " + name, self.tmp), ("cd sub; cd ..; cat sub/" + name, self.tmp), ("(cd sub; cat %s)" % name, self.tmp), ("{ cd sub; cat %s; }" % name, self.tmp),
                              ('cd "$D" && cat ' + name, "/srv"), ("cat " + os.path.join(there, name), "/srv"), ("sh -c 'cd sub; cat %s'" % name, self.tmp)):
                self.assertIsNotNone(sn.command_mode(read, cwd), (copy, read))
        self.assertIsNone(sn.command_mode("cd sub && cat other.txt", self.tmp))
        self.assertIsNone(sn.command_mode("sh -c 'cd sub; cat other.txt'", self.tmp))
        sn.remember_copies("(cp .env first.txt)", self.tmp)
        sn.remember_copies("cp first.txt sub/", self.tmp)
        self.assertIsNotNone(sn.command_mode("cat first.txt", sub))
        for read in ("eval 'cd sub'; cat c1.txt", "builtin cd sub; cat c1.txt", "command cd sub; cat c1.txt", "dd if=sub/c1.txt", "curl -d@sub/c1.txt file:sub/c1.txt", "awk 1 <sub/c1.txt"):
            self.assertIsNotNone(sn.command_mode(read, self.tmp), read)
        # a copy made in a folder nobody can work out is known by its name
        sn.remember_copies('cd "$SOMEWHERE" && cp .env lost.txt', self.tmp)
        self.assertEqual(sn.command_mode("cat lost.txt", "/srv"), "full")
        self.assertEqual(sn.tool_mode("Read", {"file_path": "/srv/x/lost.txt"}, "/"), "full")

    def test_cd_and_a_copy_of_a_login_file(self):
        os.mkdir(os.path.join(self.tmp, "sub"))
        sn.remember_copies("cd sub && cp ~/.netrc n.txt", self.tmp)
        self.assertTrue(sn.copy_of_logins(os.path.join(self.tmp, "sub", "n.txt")))
        tool = " | python3 ~/.claude/scripts/settings_value.py - bob"
        self.assertIsNotNone(sn.command_mode("cd sub && cat n.txt" + tool, self.tmp))
        self.assertIsNone(sn.command_mode("cd sub && cat other.txt" + tool, self.tmp))

    def test_a_copy_of_a_login_file_is_not_fed_to_the_reader(self):
        tool = " | python3 ~/.claude/scripts/settings_value.py - bob"
        for n, copy in enumerate(("cp ~/.netrc %s", "cat ~/.pgpass > %s", "cat .htpasswd | sort > %s", "cat .netrc | tee %s", "mv .htpasswd %s")):
            path = os.path.join(self.tmp, "c%d.txt" % n)
            self.assertFalse(sn.copy_of_logins(path), copy)
            sn.remember_copies(copy % path, self.tmp)
            self.assertTrue(sn.copy_of_logins(path), copy)
            self.assertIsNotNone(sn.command_mode("cat " + path + tool, self.tmp), copy)
            again = path + ".b"
            sn.remember_copies("cp %s %s" % (path, again), self.tmp)
            self.assertTrue(sn.copy_of_logins(again), copy)
        sn.remember_copies("cp .env %s/e.txt" % self.tmp, self.tmp)
        self.assertFalse(sn.copy_of_logins(self.tmp + "/e.txt"))


class Rendering(unittest.TestCase):
    def test_no_value_is_left_in_any_line(self):
        for name, line in LINES.items():
            for _ in range(20):
                v = made_up()
                new = sn.render(line.replace("%s", v), "full")[0]
                self.assertFalse(v in new or v[:8] in new, name)
                self.assertEqual(sn.render(new, "full")[0], new, "a second pass changes it: " + name)

    def test_the_names_stay(self):
        new = sn.render("FOO=1\n'mail_from' => 'x',\n", "full")[0]
        self.assertIn("FOO", new)
        self.assertIn("mail_from", new)

    def test_strict_hides_every_line(self):
        v = made_up()
        self.assertNotIn(v, sn.render("FOO\n%s\n" % v, "strict")[0])

    def test_env_mode_keeps_the_structure(self):
        v = made_up()
        text = '"Image": "nginx:1.27",\n"Env": ["FOO=%s", "BAR=%s"]\n    FOO: %s\n    ports:' % (v, v, v)
        new = sn.render(text, "env")[0]
        self.assertNotIn(v, new)
        self.assertIn("BAR=", new)
        self.assertNotIn(v, sn.render('"Env": ["A=%s","B=%s", "http_proxy=%s"], "Cmd": 1' % (v, v, v), "env")[0])
        self.assertIn("nginx:1.27", new)
        self.assertIn("ports:", new)

    def test_a_grep_over_a_folder_hides_only_the_settings_file(self):
        v = made_up()
        new = sn.render("src/.env:3:FOO=%s\nREADME.md:3:hello there" % v, None)[0]
        self.assertNotIn(v, new)
        self.assertIn("hello there", new)

    def test_a_path_in_front_of_a_line_never_makes_the_mode_weaker(self):
        with tempfile.TemporaryDirectory() as d:
            other = os.path.join(d, "notes.txt")
            open(other, "w").close()
            for path in (other, "compose.yml", "docker-compose.prod.yml"):
                for line in ("%s:12:foo %s", "%s:foo %s", "%s-12-  '%s',", "%s:%s"):
                    v = made_up()
                    self.assertNotIn(v, sn.render(line % (path, v), "full")[0], (path, line))
            v = made_up()
            self.assertNotIn(v, sn.render("%s:12:FOO=%s" % (other, v), "env")[0])
            self.assertIn("hello", sn.render("%s:12:hello there" % other, None)[0])

    def test_a_path_with_a_blank_or_a_quote(self):
        with tempfile.TemporaryDirectory() as d:
            real = os.path.join(d, "my site's", ".env")
            os.makedirs(os.path.dirname(real))
            open(real, "w").close()
            for path in (real, "my site/.env", "it's/config.php", 'a "b"/.env', "k=v/.env"):
                for lead in (":3:", "-3-", ":"):
                    v = made_up()
                    self.assertNotIn(v, sn.render("%s%sFOO=%s" % (path, lead, v), None)[0], path)
            self.assertIn(real + ":3:FOO=", sn.render(real + ":3:FOO=x9", None)[0])
        self.assertNotIn("/srv/x", sn.render("DIR=/srv/x/.env:ro", "full")[0])

    def test_a_header_names_the_file_of_the_next_lines(self):
        for a, b in (("diff --git a/.env b/.env", "diff --git a/x.py b/x.py"), ("==> app/.env <==", "==> x.py <==")):
            v = made_up()
            new = sn.render("%s\n+FOO=%s\n%s\n+FOO=kept" % (a, v, b), None)[0]
            self.assertNotIn(v, new)
            self.assertIn("FOO=kept", new)

    def test_a_known_first_line_turns_it_on(self):
        v = made_up()
        text = "before\n$CONFIG = array (\n  'theme' => '%s',\n" % v
        self.assertNotIn(v, sn.render(text, None)[0])
        self.assertIn(v, sn.render(text, None, signature=False)[0])

    def test_a_value_split_over_two_reads(self):
        for mode in ("full", "strict"):
            v = made_up(40)
            with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, KNOWN_SECRETS_DIR=d, KNOWN_SECRETS_REPOS=d,
                                                                     KNOWN_SECRETS_CACHE=os.path.join(d, "c")):
                f = sn.NamesOnly(mode, ss.LineFilter(2))
                out = f.feed(("FOO=" + v[:20]).encode()) + f.flush_partial() + f.feed((v[20:] + "\n").encode()) + f.finish()
            self.assertFalse(any(v[k:k + 8] in out.decode() for k in range(len(v) - 8)), mode)

    def test_big_input_is_fast(self):
        for text in ("FOO=1\n" * 60000, "a " * 90000, " " * 90000, '{"a": "b", ' * 15000, "a:" * 90000):
            start = time.monotonic()
            sn.render(text, "full")
            sn.render(text, "env")
            sn.render(text, None)
            self.assertLess(time.monotonic() - start, 5, text[:12])


class NotNamed(unittest.TestCase):
    """A settings file that a command opens through a wildcard, a folder or a list. Every command is really run: what it prints must be
    masked when the made-up value is in it, and must be left alone when no settings file was opened."""

    def setUp(self):
        self.dir = fresh_dir(self)
        p = mock.patch.object(sn, "LEDGER", os.path.join(fresh_dir(self), "ledger"))
        p.start()
        self.addCleanup(p.stop)
        self.value = made_up()
        for path, text in {"prod.env": "MAIL_HOST=%s\n" % self.value, "sub/app/.env": "MAIL_HOST=%s\n" % self.value, "conf/config.php": "<?php\n'mail_smtphost' => '%s',\n" % self.value,
                           "plain/a.md": "MAIL_HOST is a name\n", "plain/b.md": "nothing\n", "notes.md": "MAIL_HOST is a name\n"}.items():
            os.makedirs(os.path.dirname(os.path.join(self.dir, path)), exist_ok=True)
            with open(os.path.join(self.dir, path), "w") as fh:
                fh.write(text)

    def shown(self, command):
        r = subprocess.run(["bash", "-c", command], cwd=self.dir, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20)
        return r.stdout, sn.command_mode(command, self.dir)

    def test_opened_without_its_name(self):
        for command in ("cat prod*", "cat *env", "cat p*v", "cat ./prod*", "cat conf/*", "cat conf*/*", "cat prod.{env,txt}", "head -5 pro?.env*", "sed -n 1p prod*", "sort prod*",
                        "bash -c 'cat prod*'", "D=conf; cat $D/*", "cd conf; cat *", "for f in prod*; do cat $f; done", "grep MAIL prod*", "grep -h MAIL prod* notes.md", "awk 1 prod*",
                        "grep -rh MAIL .", "grep -rh MAIL", "grep -r --no-filename mail_smtp conf", "grep -r MAIL . | cut -d: -f2-", "grep -r MAIL . | sed 's/^[^:]*://'", "grep -hR MAIL sub",
                        "find . -type f -exec cat {} +", "find . -name 'prod*' -exec cat {} \\;", "find . -type f | xargs cat", "find . -type f -print0 | xargs -0 cat", "find sub -type f -exec grep MAIL {} \\;",
                        "find . -type f | xargs -n 1 cat", "find . -type f | xargs grep -h MAIL", "find . -type f | while read -r f; do cat \"$f\"; done", "ls prod* | xargs cat", "ls conf/* | xargs cat",
                        "cat $(ls prod*)", "cat $(find . -type f)", "f=$(ls prod*); cat $f", "for f in $(find . -type f); do cat $f; done", "cat $(grep -rl MAIL .)", "grep -rl MAIL . | xargs cat",
                        "cat `ls prod*`", "grep -rh MAIL s*", "grep -rh --include='*env' MAIL .", "python3 -c \"import glob; print(open(glob.glob('prod*')[0]).read())\"",
                        "cat $(find . \\( -name '*.md' -o -size -9k \\) -type f)", "grep -r MAIL . | cut -c1-90 | cut -d= -f2", "(cat prod*)", "ls; cat prod*", "true && cat prod* | sort", "paste prod* notes.md", "find . -type f -size -9k -exec cat {} + | sort"):
            with self.subTest(command=command):
                out, mode = self.shown(command)
                self.assertIn(self.value, out, "the command does not show the value, so it proves nothing")
                self.assertIn(mode, ("full", "strict"))
                self.assertNotIn(self.value, sn.render(out, mode)[0])

    def test_one_file_in_each_folder_a_link_and_a_list_of_words(self):
        for path, text in {"a/prod.env": "MAIL_HOST=%s\n" % self.value, "b/prod.env": "MAIL_HOST=%s\n" % self.value, "words.txt": "MAIL\nPORT\n", "t/x.md": "a\n"}.items():
            os.makedirs(os.path.dirname(os.path.join(self.dir, path)) or ".", exist_ok=True)
            with open(os.path.join(self.dir, path), "w") as fh:
                fh.write(text)
        os.symlink(os.path.join(self.dir, "sub", "app"), os.path.join(self.dir, "t", "link"))
        commands = ["[ -n \"$NOT_SET\" ] && cd a || cd b; grep MAIL prod*", "cd \"$NOT_SET/x\" 2>/dev/null || cd a || cd b; grep MAIL prod*", "grep -hf words.txt a/pro*", "grep -f words.txt a/pro*",
                    "grep -Rh MAIL t", "grep -R -h MAIL t | cut -c1-90", "ls a/pro* | xargs grep MAIL", "find a b -type f | xargs -I{} grep MAIL {}", "find a b -type f -print0 | xargs -0 -L 1 grep MAIL",
                    "find a b -type f | xargs -n1 grep MAIL", "grep -l MAIL a/* | xargs grep MAIL", "grep -rl MAIL a | xargs grep MAIL"]
        if shutil.which("rg"):
            commands += ["rg -L --hidden -I MAIL t", "rg --follow --hidden --no-filename MAIL t", "rg -I MAIL a"]
        for command in commands:
            with self.subTest(command=command):
                out, mode = self.shown(command)
                self.assertIn(self.value, out, "the command does not show the value, so it proves nothing")
                self.assertIn(mode, ("full", "strict"))
                self.assertNotIn(self.value, sn.render(out, mode)[0])

    def test_a_reader_that_may_get_one_file_alone(self):
        for path, text in {"one/a.env": "MAIL_HOST=%s\n" % self.value, "one/.h1": "x\n", "one/.h2": "x\n", "three/y.txt": "other\n", "g/prod.env": "MAIL_HOST=%s\n" % self.value, "g/n.txt": "x\n"}.items():
            os.makedirs(os.path.dirname(os.path.join(self.dir, path)), exist_ok=True)
            with open(os.path.join(self.dir, path), "w") as fh:
                fh.write(text)
        for a in (["init", "-q"], ["add", "prod.env"]):
            subprocess.run(["git", "-C", os.path.join(self.dir, "g")] + a, check=True)
        for command in ("cd one && ls | xargs grep MAIL", "cd g && git ls-files | xargs grep MAIL", "find one three -type f | sort | xargs -n 3 grep MAIL", "find one -name a.env | xargs -L 3 grep MAIL",
                        "find one -name a.env | xargs --max-args=3 grep MAIL", "find one -name a.env | xargs -rn3 grep MAIL", "grep --files-without-match NOPE one/a* | xargs cat"):
            with self.subTest(command=command):
                out, mode = self.shown(command)
                self.assertTrue(self.value in out or "sort" in command, "the command does not show the value, so it proves nothing")
                self.assertIn(mode, ("full", "strict"))
        for w in (["grep", "-e", "-sMAIL"], ["grep", "--", "-sMAIL"], ["grep", "-he", "-sMAIL"]):
            self.assertIsNone(sn._search(w + ["notes.md"], ["notes.md"], self.dir))

    def test_counting_names_runs_nothing_but_a_list(self):
        made = os.path.join(self.dir, "made")
        for command in ("fd . -x touch made", "git rm ls-files", "git -c core.fsmonitor='touch made' ls-files", "rg --files --pre 'touch made'"):
            self.assertEqual(sn._names_printed(sn._words(command), self.dir), 1, command)
        self.assertFalse(os.path.exists(made))

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_a_search_that_names_a_folder_it_cannot_open(self):
        os.makedirs(os.path.join(self.dir, "e", "shut"))
        os.chmod(os.path.join(self.dir, "e", "shut"), 0)
        self.addCleanup(os.chmod, os.path.join(self.dir, "e", "shut"), 0o700)
        for command in ("sudo grep -rl MAIL e | xargs sudo cat", "sudo find e -name '*.env' | xargs sudo cat"):
            self.assertEqual(sn.command_mode(command, self.dir), "full", command)

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_a_folder_that_only_sudo_can_read_counts_as_settings(self):
        shut = os.path.join(self.dir, "shut")
        os.makedirs(shut)
        os.chmod(shut, 0)
        self.addCleanup(os.chmod, shut, 0o700)
        self.assertEqual(sn.command_mode("sudo grep -rh MAIL shut", self.dir), "full")

    def test_the_values_in_a_file_are_known_before_it_is_opened(self):
        word = "".join(secrets.choice("abcdefghijklmnoqrstuvwxyz") for _ in range(14))
        os.makedirs(os.path.join(self.dir, "deep"))
        with open(os.path.join(self.dir, "deep", "config.yml"), "w") as fh:
            fh.write("db_host: localhost\ndb_" + "password: " + word + "\n")
        for command in ("awk '{print $2}' deep/config.yml", "a=$(cat deep/config.yml); echo ${a##* }", "while read _ v; do echo $v; done < deep/config.yml", "find . -name '*.yml' | xargs awk '{print $2}'",
                        "for f in deep/*; do awk '{print $2}' $f; done", "cd deep; awk '{print $2}' config.yml", "F=deep/config.yml; perl -ne 1 $F", "python3 -c \"open('deep/config.yml')\"", "find deep -type f -exec awk '{print $2}' {} \\;"):
            self.assertIn((word, "file-secret"), sn.secret_values(command, self.dir), command)
        self.assertEqual(sn.secret_values("ls deep; cat plain/a.md", self.dir), [])

    def test_the_values_that_a_search_inside_brackets_finds_are_known(self):
        word = "".join(secrets.choice("abcdefghijklmnoqrstuvwxyz") for _ in range(14))
        os.makedirs(os.path.join(self.dir, "deep"))
        with open(os.path.join(self.dir, "deep", "app.yml"), "w") as fh:
            fh.write("db_host: localhost\ndb_" + "pass" + "word: %s\n" % word)
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        subprocess.run(["git", "-C", self.dir, "add", "deep"], check=True)
        for command in ("x=$(grep -rh db_ .); echo ${x##* }", "x=$(git grep -h db_); echo ${x##* }", "for f in $(git grep -l db_); do cat $f; done", "x=$(git -C deep grep -h db_); echo ${x##* }",
                        "git grep -h db_ | while read a b; do echo $b; done", "x=`git grep db_`; echo ${x##* }", "git --no-pager grep -l db_ | xargs awk '{print $2}'"):
            self.assertIn((word, "file-secret"), sn.secret_values(command, self.dir), command)
        git = lambda *a: subprocess.run(["git", "-C", self.dir, "-c", "user.name=a", "-c", "user.email=a@b.c", *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("commit", "-q", "--no-verify", "-m", "x")
        git("branch", "older")
        with open(os.path.join(self.dir, "deep", "app.yml"), "w") as fh:
            fh.write("a: 1\n")
        for command in ("x=$(git grep -h db_ HEAD); echo ${x##* }", "x=$(git grep -h db_ older); echo ${x##* }", "x=$(git grep -h --cached db_); echo ${x##* }", "git grep -h db_ older -- deep | while read a b; do echo $b; done"):
            self.assertIn((word, "file-secret"), sn.secret_values(command, self.dir), command)
        git("checkout", "-q", "--", ".")
        self.assertEqual(sn.command_mode("for f in $(git grep -l db_); do cat $f; done", self.dir), sn.command_mode("for f in $(grep -rl db_ .); do cat $f; done", self.dir))

    def test_history_of_a_settings_file_that_is_cut_up(self):
        git = lambda *a: subprocess.run(["git", "-C", self.dir, "-c", "user.name=a", "-c", "user.email=a@b.c", *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("init", "-q")
        for name in ("prod.env", "x.md"):
            with open(os.path.join(self.dir, name), "w") as fh:
                fh.write("A=1\n")
            git("add", "-f", name)
            git("commit", "-q", "--no-verify", "-m", name)
        self.assertIsNone(sn.command_mode("git show | cut -d= -f2", self.dir))
        self.assertEqual(sn.command_mode("git show HEAD~1 | cut -d= -f2", self.dir), "strict")
        self.assertEqual(sn.command_mode("git log -p -2 | awk -F= '{print $2}'", self.dir), "strict")
        self.assertIsNone(sn.command_mode("git log --oneline | cut -c1-9", self.dir))
        with open(os.path.join(self.dir, "prod.env"), "w") as fh:
            fh.write("A=2\n")
        self.assertEqual(sn.command_mode("git diff -U0 | cut -d= -f2", self.dir), "strict")

    def test_a_stash_that_holds_a_settings_file(self):
        git = lambda *a: subprocess.run(["git", "-C", self.dir, "-c", "user.name=a", "-c", "user.email=a@b.c", *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("init", "-q")
        for name in ("prod.env", "x.md"):
            with open(os.path.join(self.dir, name), "w") as fh:
                fh.write("A=1\n")
            git("add", "-f", name)
        git("commit", "-q", "--no-verify", "-m", "x")
        for name in ("prod.env", "x.md"):
            with open(os.path.join(self.dir, name), "w") as fh:
                fh.write("A=2\n")
            git("stash", "push", "-q")
        self.assertIsNone(sn.command_mode("git stash show -p | cut -d= -f2", self.dir))
        self.assertEqual(sn.command_mode("git stash show -p stash@{1} | cut -d= -f2", self.dir), "strict")
        self.assertEqual(sn.command_mode("git stash show -p 1 | cut -d= -f2", self.dir), "strict")
        self.assertIsNone(sn.command_mode("git stash show -p 0 | cut -d= -f2", self.dir))
        self.assertEqual(sn.command_mode("git stash list -p | cut -d= -f2", self.dir), "strict")
        self.assertEqual(sn.command_mode("git diff no-such-branch | cut -d= -f2", self.dir), "strict")
        with open(os.path.join(self.dir, "new.env"), "w") as fh:
            fh.write("A=3\n")
        git("stash", "push", "-q", "-u")
        self.assertEqual(sn.command_mode("git stash show -p -u | cut -d= -f2", self.dir), "strict")

    def test_a_config_file_on_a_server(self):
        self.assertEqual(sn.command_mode("docker exec web awk '{print $2}' /app/config.yml", self.dir), "strict")
        self.assertEqual(sn.command_mode("ssh host cat /srv/config.yml", self.dir), "full")

    def test_a_copy_made_through_a_wildcard_is_known(self):
        for k, make in enumerate(("cp prod* {}", "cat prod* > {}", "cp conf/* {}")):
            with self.subTest(make=make):
                copy = "copy%d.txt" % k
                sn.remember_copies(make.format(copy), self.dir)
                self.assertEqual(sn.command_mode("cat " + copy, self.dir), "full")

    def test_what_opens_no_settings_file_is_left_alone(self):
        for command in ("cat *.md", "cat plain/*", "ls prod*", "ls", "wc -l prod*", "ls -la conf/*", "grep -rh MAIL plain", "grep -rh nothing .", "grep -rh MAIL --include='*.md' .", "grep -rl MAIL .", "grep -rc MAIL .",
                        "find . -name '*.md' -exec cat {} +", "find . -type f", "find . -type f -exec ls -l {} +", "find . -type f | wc -l", "find plain -type f | xargs cat", "find . -type f | xargs wc -l",
                        "find . -type f ! -name '*v' ! -name '*.php' -exec cat {} +", "find . -maxdepth 1 -name 'n*' -exec cat {} +", "for f in *; do wc -l $f; done", "echo \"$(ls)\"", "n=$(find . -type f | wc -l); cat notes.md",
                        "f=$(ls); echo $f; cat notes.md", "cat $(ls plain/*)", "sed -n '/x*/p' notes.md", "echo a | sed 's/.*/b/'", "grep '.*' notes.md", "cat notes.md | xargs echo", "grep -rhn MAIL *.md", "python3 -c 'print(2 * 3)'", "find \"$NOWHERE\" -name notes.md -exec cat {} +", "grep -rh MAIL --include '*.md' ."):
            with self.subTest(command=command):
                out, mode = self.shown(command)
                self.assertNotIn(self.value, out)
                self.assertIsNone(mode)

    def test_a_search_that_names_its_files_is_judged_line_by_line(self):
        out, mode = self.shown("grep -rn MAIL .")
        self.assertIsNone(mode)
        self.assertIn(self.value, out)
        shown = sn.render(out, None)[0]
        self.assertNotIn(self.value, shown)
        self.assertIn("is a name", shown)

    def test_a_disk_that_cannot_be_looked_through_counts_as_a_settings_read(self):
        old = sn.MOST_SECONDS
        sn.MOST_SECONDS = 0
        self.addCleanup(setattr, sn, "MOST_SECONDS", old)
        self.assertEqual(sn.command_mode("grep -rh nothing .", self.dir), "full")
        self.assertEqual(sn.command_mode("find . -type f -exec cat {} +", self.dir), "full")


class OneValue(unittest.TestCase):
    TOOL = os.path.join(SCRIPTS, "settings_value.py")

    def ask(self, text, name, stdin=False):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, HOME=d, KNOWN_SECRETS_DIR=d, KNOWN_SECRETS_REPOS=d, KNOWN_SECRETS_CACHE=os.path.join(d, "c"))
            path = os.path.join(d, "x.env")
            with open(path, "w") as fh:
                fh.write(text)
            return subprocess.run([sys.executable, self.TOOL, "-" if stdin else path, name], input=text if stdin else None,
                                  env=env, capture_output=True, text=True, timeout=30)

    def test_harmless_values(self):
        for text, name, want in (
                ("LOG_LEVEL=debug\n", "LOG_LEVEL", "debug"), ("  'loglevel' => 2,\n", "loglevel", "2"), ("  'version' => '31.0.2.1',\n", "version", "31.0.2.1"),
                ("define('WP_DEBUG', true);\n", "WP_DEBUG", "true"), ('{"a": 1, "port": 8080}', "port", "8080"), ("theme: dark # note\n", "theme", "dark"),
                ("$databases['default']['default']['port'] = '3306';", "port", "3306"), ("<level>warn</level>", "level", "warn")):
            r = self.ask(text, name)
            self.assertEqual((r.returncode, r.stdout), (0, want + "\n"), (text, r.stderr))

    def test_secret_names_are_refused(self):
        for name in ("DB_PASSWORD", "SMTP_PASS", "api_key", "passwordsalt", "authToken", "secret", "APP_KEY", "DATABASE_DSN", "cookie_name"):
            v = made_up()
            r = self.ask("%s=%s\n" % (name, v), name)
            self.assertEqual(r.returncode, 1, name)
            self.assertNotIn(v, r.stdout + r.stderr, name)

    def test_values_that_are_not_harmless_are_refused(self):
        v = "".join(secrets.choice(ALNUM) for _ in range(10)) + "aB3"
        for text, name in (("FOO=%s\n" % v, "FOO"), ("FOO=https://bob:%s@x.example/\n" % v, "FOO"), ("FOO=%s!!\n" % v[:5], "FOO"),
                           ("DB_PASSWORD=plainword\nFOO=plainword\n", "FOO"), ("FOO=one\nFOO=two\n", "FOO")):
            r = self.ask(text, name)
            self.assertEqual((r.returncode, r.stdout), (1, ""), text.replace(v, "V"))
            self.assertNotIn(v, r.stderr)

    def test_a_name_that_names_nothing_is_refused(self):
        for name in ("value", "val", "data", "content", "default", "Value"):
            r = self.ask("name: smtp_x\n%s: hunter\n" % name, name)
            self.assertEqual((r.returncode, r.stdout), (1, ""), name)

    def test_a_setting_under_or_beside_a_secret_name_is_refused(self):
        for text, name in (
                ('{"password": {"current": "hunter"}}', "current"), ('{"a": [{"name": "DB_PASSWORD", "setting": "hunter"}]}', "setting"),
                ('{"token": {"a": {"current": "hunter"}}}', "current"), ('{"password": ["current=hunter"]}', "current"),
                ("password:\n  current: hunter\n", "current"), ("a:\n  password:\n    x: 1\n    current: hunter\n", "current"),
                ("- name: DB_PASSWORD\n  setting: hunter\n", "setting"), ("- setting: hunter\n  name: DB_PASSWORD\n", "setting"),
                ("option_name: smtp_password\noption_text: hunter\n", "option_text"), ("[password]\nx = 1\ncurrent = hunter\n", "current"),
                ("'password' => ['current' => 'hunter'],", "current"), ("'password' => array(\n    'current' => 'hunter',\n),", "current"),
                ("<password>\n  <current>hunter</current>\n</password>", "current"), ("<password><current>hunter</current></password>", "current")):
            r = self.ask(text, name)
            self.assertEqual((r.returncode, r.stdout), (1, ""), text)
            self.assertNotIn("hunter", r.stderr)

    def test_a_secret_parent_inside_embedded_json_is_seen(self):
        for text in ('{"a": "{\\"password\\": {\\"current\\": \\"hunter\\"}}"}', '{"Env": ["DB={\\"password\\": {\\"current\\": \\"hunter\\"}}"]}',
                     '{"Env": ["DB_PASSWORD={\\"current\\": \\"hunter\\"}"]}', '{"token": "current=hunter"}', '["password: {current: hunter}"]'):
            r = self.ask(text, "current")
            self.assertEqual((r.returncode, r.stdout), (1, ""), text)
            self.assertNotIn("hunter", r.stderr)

    def test_json_that_cannot_be_followed_is_refused(self):
        """A key that stands twice, where only the last one is kept, and JSON text that will not open."""
        for text in ('{"password": {"current": "hunter"}, "password": 1, "log": {"current": "hunter"}}',
                     '{"password": 1,\n "a": {"x": 1},\n "a": {\n"current": "7"}}',
                     '{"a": "{\\"password\\": {\\"current\\": \\"hunter\\"}, "}', '{"a": "x {\\"password\\": {\\"current\\": \\"hunter\\"}}"}'):
            r = self.ask(text, "current")
            self.assertEqual((r.returncode, r.stdout), (1, ""), text)
            self.assertNotIn("hunter", r.stderr)

    def test_a_secret_parent_above_an_opener_on_its_own_line_is_seen(self):
        """PHP's var_export: 'password' =>  and then  array (  on the next line, no deeper."""
        for opener, close in (("array (", "),"), ("[", "],"), ("(", "),"), ("{", "},")):
            text = "array (\n  'password' => \n  %s\n    'x' => 1,\n    'current' => 'hunter',\n  %s\n)" % (opener, close)
            r = self.ask(text, "current")
            self.assertEqual((r.returncode, r.stdout), (1, ""), text)
        text = "array (\n  'log' => \n  array (\n    'level' => 'info',\n  ),\n  'password' => 'x7y8z9qq',\n)"
        r = self.ask(text, "level")
        self.assertEqual((r.returncode, r.stdout), (0, "info\n"), r.stderr)

    def test_the_text_of_a_login_file_is_refused_under_any_name(self):
        for text, name in (("db.example.org:5432:shop:bob:hunter\n", "shop"), ("machine x.example login bob password hunter\n", "machine"),
                           ("machine x.example\n  login bob\n  password hunter\n", "login"), ("bob:$apr1$abcdefgh$xyz\n", "bob"), ("bob:{SHA}abcdefgh\n", "bob"),
                           ("/var/run/postgresql:5432:shop:bob:hunter\n", "shop"),
                           ("default login bob password hunter\n", "bob")):
            for stdin in (False, True):
                r = self.ask(text, name, stdin)
                self.assertEqual((r.returncode, r.stdout), (1, ""), text)
                self.assertNotIn("hunter", r.stderr)

    def test_a_harmless_setting_in_a_file_with_secrets_is_shown(self):
        v = made_up()
        for text, name, want in (
                ("$CONFIG = array (\n  'dbpassword' => '%s',\n  'loglevel' => 2,\n);" % v, "loglevel", "2"), ("DB_PASS" + "WORD=%s\nLOG_LEVEL=info\n" % v, "LOG_LEVEL", "info"),
                ("db:\n  password: %s\nlog:\n  level: info\n" % v, "level", "info"), ("[password]\nx = %s\n[log]\nlevel = info\n" % v, "level", "info"),
                ('{"password": {"x": "%s"}, "log": {"level": "info"}}' % v, "level", "info"), ('[{"Env": [\n"DB_PASS' + 'WORD=%s",\n"LOG_LEVEL=info"]}]' % v, "LOG_LEVEL", "info"),
                ("password:\n  x: %s\nlevel: info\n" % v, "level", "info")):
            r = self.ask(text, name)
            self.assertEqual((r.returncode, r.stdout), (0, want + "\n"), (text.replace(v, "V"), r.stderr))

    def test_a_file_of_logins_is_refused(self):
        for kind in (".pgpass", ".netrc", ".htpasswd", ".htpasswd.bak"):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, kind)
                with open(path, "w") as fh:
                    fh.write("bob:hunter\n")
                r = subprocess.run([sys.executable, self.TOOL, path, "bob"], capture_output=True, text=True, timeout=30)
                self.assertEqual((r.returncode, r.stdout), (1, ""), kind)
                self.assertNotIn("hunter", r.stderr)

    def test_a_bare_value_is_shown_only_when_it_cannot_be_a_password(self):
        self.assertEqual(self.ask("2\n", "loglevel", stdin=True).stdout, "2\n")
        self.assertEqual(self.ask("31.0.2\n", "version", stdin=True).stdout, "31.0.2\n")
        for v in (made_up(), "hunter"):
            r = self.ask(v + "\n", "loglevel", stdin=True)
            self.assertEqual((r.returncode, r.stdout), (1, ""))
            self.assertNotIn(v, r.stderr)


if __name__ == "__main__":
    unittest.main()
