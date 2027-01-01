"""test_whole_disk_search_guard.py: tests for whole-disk-search-guard.py, the PreToolUse hook that refuses a search from /, the whole
home folder, /mnt, a drive under /mnt or /media (Bash commands and the Glob and Grep tools).

Each list below is run both ways: what must be refused (exit 2, "BLOCKED:"), what must be allowed (exit 0, nothing printed).
HOME is a real folder with a project inside it, and the allowed paths sit under that same HOME, so a guard that refuses
"anything that starts with the home folder" fails here.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "tests"))
import tmpdirs  # noqa: E402

HOOK = Path(__file__).resolve().parents[1] / "whole-disk-search-guard.py"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tmpdirs.fresh_dir(cls, prefix="wdsg-")).resolve()
        cls.home = cls.tmp / "home"
        cls.project = cls.home / "project"
        (cls.project / "src").mkdir(parents=True)
        cls.log = cls.tmp / "refusals.jsonl"

    def run_raw(self, stdin_text):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GUARD_REFUSALS_LOG": str(self.log)}
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin_text, capture_output=True, text=True, env=env)
        return r.returncode, r.stderr

    def run_payload(self, payload):
        return self.run_raw(json.dumps(payload))

    def run_bash(self, command, cwd=None):
        return self.run_payload({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or self.project)})

    def sub(self, text):
        return text.replace("{home}", str(self.home)).replace("{project}", str(self.project))

    def assert_refused(self, command, cwd=None):
        command = self.sub(command)
        code, err = self.run_bash(command, cwd)
        self.assertEqual(code, 2, f"allowed, but must be refused: {command!r} (cwd {cwd})\n{err}")
        self.assertTrue(err.startswith("BLOCKED: whole-disk search refused"), err)

    def assert_allowed(self, command, cwd=None):
        command = self.sub(command)
        code, err = self.run_bash(command, cwd)
        self.assertEqual((code, err), (0, ""), f"refused, but must be allowed: {command!r} (cwd {cwd})\n{err}")


REFUSED = [
    # the plain cases
    "find /", "find / -name '*.txt'", "find / -type f -size +100M", "find ~", "find $HOME", "find ${HOME}", 'find "$HOME"',
    "find ~/", "find /mnt", "find /media", "find /mnt/c", "find {home}", "find {home}/", "find {home}/.",
    "grep -r 'pattern' /", "grep -R pattern /", "rg pattern /", "rg pattern ~", "rg pattern $HOME", "rg pattern /mnt",
    "rg pattern /mnt/c", "rg pattern /media", "grep -r pattern /mnt/d", "rg pattern {home}",
    # paths written another way
    "find //", "find /./", "find /..", "find /a/..", "find /tmp/../", "find {project}/..", "grep -r x /home/..", "cd .. && find .",
    # every path, not only the first
    "find . /", "find src /mnt/c", "grep -r x src /", "rg x src ~", "find /tmp /", "fd x src /",
    # globs that fan out from a root
    "rg x /*", "grep -r x ~/*", "find /mnt/* -name x", "rg x /mnt/?", "grep -r x {home}/*",
    # combined flags and long flags
    "grep -rn x /", "grep -ri x /", "grep -nr x /", "grep -rnA3 x /", "grep --recursive x /", "grep --rec x /",
    "grep -d recurse x /", "grep -drecurse x /", "grep --directories=recurse x /", "egrep -r x /", "fgrep -R x /", "rgrep x /",
    # a flag's value is not the pattern
    "rg --files /", "rg -g '*.py' x /", "rg --glob '*.py' x /", "rg -t py x /", "rg -N x /", "rg -n x /", "rg -uu x /",
    "grep -r --include '*.c' x /", "grep -r --include=*.c x /", "grep -r --exclude-dir .git x /", "grep -r -e x /", "grep -rf pats /",
    "rg -e x /", "rg -A 3 x /", "rg -j 4 x /", "rg --max-count 5 x /", "rg --type-add 'web:*.html' x /",
    # every command word on the line
    "cd / && find .", "cd /; find . -name x", "cd ~ && rg x", "cd && find .", "cd $HOME && grep -r x .", "cd /mnt/c && rg x .",
    "(cd / && find .)", "pushd / >/dev/null && find .", "cd /tmp && cd / && find .",
    "sudo find /", "sudo -u root find /", "sudo -n -E grep -r x /", "doas find /", "timeout 60 find /", "timeout -s KILL 5 find /",
    "timeout --kill-after=30 60 find /", "nice find /", "nice -n 10 find /", "ionice -c3 find /", "nice -n 5 ionice -c 3 find /",
    "nohup find / &", "setsid find /", "time find /", "time -p find /", "command find /", "exec find /", "env find /", "env -i find /",
    "env FOO=bar find /", "env -u X find /", "stdbuf -oL find /", "busybox find /", "xargs find /", "xargs -n 1 grep -r x /",
    "echo a | xargs -I{} find / -name {}", "flock /tmp/x find /", "flock -w 5 /tmp/x find /", "watch -n 5 find /",
    "ls; find /", "ls && find /", "ls || find /", "true | find /", "echo hi\nfind /", "echo hi & find /", "ls\n\nfind /",
    "bash -c 'find /'", "sh -c \"grep -rn x /\"", "bash -lc 'rg x ~'", "bash -c 'cd / && find .'", "sudo bash -c 'find /'",
    "bash -c \"bash -c 'find /'\"", "sh -c 'sh -c \"sh -c \\\"find /\\\"\"'", "eval 'find /'", "eval find /",
    "su -c 'find /' root", "flock /tmp/l -c 'find /'", "flock -c 'find /' /tmp/l", "env -S 'find /'", "env -C / find .",
    "sudo -D / find .", "echo $(find /)", "echo `find /`", 'echo "$(find /)"', "echo hi > >(find /)", "ls $(find / -name x)",
    "bash <<EOF\nfind /\nEOF", "sh <<'EOF'\nrg x ~\nEOF", "cat <<EOF\n$(find /)\nEOF",
    "find . -exec grep -r x / {} \\;", "find . -exec find / \\;", "fd x -x grep -r y /", "find src -execdir rg x / \\;",
    # \find, "find" and a full path are still find
    "\\find /", '"find" /', "'find' /", "/usr/bin/find /", "./find /", "/usr/bin/env find /",
    # unbalanced quotes and comments
    "find / # don't", "find / 'unclosed", "find \"/", "find /; echo 'x",
    # variables and loops set earlier on the line
    "X=/; find $X", "X=/ && find $X", "export X=/; rg y $X", "D=$HOME; find $D", "for d in / /tmp; do find $d; done",
    "for d in /tmp /; do find $d; done", "cd /; X=.; find $X", "find $(echo /)",
    # the other tools
    "fd . /", "fd x /mnt", "fd -H x ~", "fdfind . /", "fd --search-path / x", "fd --base-directory / x", "fd -d 3 x /",
    "ag x /", "ag -G '*.py' x /", "ag -g py /", "ack x /", "ack -f /", "ag x ~",
    "du /", "du -sh ~", "du -d 1 /", "du -h --max-depth=1 /", "ncdu /", "gdu /mnt/c", "dust /",
    "find />/dev/null", "find /</dev/null", "find /&>/dev/null", "rg x />/dev/null 2>&1", "find ${X:-/}", "find ${X-/}", "find ${X:=/mnt}",
    "F=find; $F /", "$(echo find) /", "S=; $S find /", "S=; $S $S rg x ~", "S=; $S $S $S $S $S $S find /", "cd /mnt && cd /tmp && cd - && find .", "cd {home} && cd src && cd - && rg x",
    "tree -h /", "tree -ah ~", "ionice -t find /", "ionice --ignore find /", "ionice -t -c3 find /", "sudo -R /srv find /",
    "sudo --chroot /srv find /",
    "ls -R /", "ls -lR ~", "ls --recursive /", "ls -R /mnt", "ls -aR {home}", "tree /", "tree -a ~", "tree -L 2 /", "eza -R /",
    "eza -T ~", "eza --tree /mnt/c", "lsd --tree /", "exa -R /",
    "find / -maxdepth 2", "find / -maxdepth 99 -name x", "find / -mindepth 1 -name x", "find / -depth", "find -L /", "find -H /",
    "find -f / x", "bfs /", "find / -name x -maxdepth 1 -exec grep -r y / {} +",
]

ALLOWED = [
    # a path under the home folder or a drive is an ordinary search
    "rg foo {home}/repos/hub", "find {home}/repos/x -name y", "rg foo ~/repos/hub", "find ~/repos/x -name y", "rg x ~/repos",
    "grep -r x $HOME/project", 'grep -r x "$HOME/project"', "grep -r x ${HOME}/project", "grep -r x {project}", "find {project} -name x",
    "rg x /mnt/c/Users/me", "find /mnt/c/Users", "grep -r x /mnt/c/Users/me/project", "rg x /mnt/wsl", "find /mnt/c/Users/me -name x",
    "find /mnt/d/projects", "rg x /media/me/disk", "find /home/someone-else -name x", "find /home", "find /usr/lib -name x",
    "find ~/repos/.", "find ~/repos/../repos", "rg x ~/.config", "grep -r x /etc", "grep -r x /var/log", "rg x /opt",
    "find /tmp/build -type f", "rg x /tmp", "rg pattern /home/user/project", "find /home/user/project/src -name '*.py'",
    # globs under a folder that is not a root
    "grep -r x /mnt/c/Users/*", "rg x ~/repos/*", "grep -r x {project}/*", "rg x src/*.py", "find /usr/lib/* -name x",
    # relative searches from a project folder
    "find . -name '*.py'", "find ./src -type f", "find src", "grep -r pattern .", "grep -R pattern ./src", "rg pattern", "rg pattern src",
    "grep -r pattern src", "fd x", "fd x src", "ag x src", "du -sh src", "tree src", "ls -R src", "find", "grep -r x",
    # only the top level
    "find / -maxdepth 1", "find / -maxdepth 0 -type d", "find ~ -maxdepth 1 -name '.*'", "find /mnt -maxdepth 1", "find / -name x -maxdepth 1",
    "find src >/dev/null", "rg x src 2>&1 | head", "find . -maxdepth 1 2>/dev/null", "find src &>/dev/null", "F=find; $F src", "find ${X:-src}",
    "cd /mnt && cd /tmp && cd - && ls", "echo hi >/mnt/c/note.txt", "grep x < /mnt/c/note.txt",
    "fd -d 1 . /", "fd --max-depth 1 x ~", "tree -L 1 /", "tree -L 1 ~", "rg --max-depth 1 x /", "ls /", "ls ~", "ls -la /", "ls -d /",
    "ls -Rd /", "ls /mnt", "ls ~/repos", "ls -R {project}", "dir /",
    # not recursive
    "grep x /etc/passwd", "grep pattern /", "grep -n pattern ~", "grep -e x /", "cat /etc/passwd", "head -100 /var/log/syslog",
    "cat ~/notes.txt", "wc -l /etc/passwd", "stat /", "df /", "du --help", "rg --version", "rg --help",
    # text that only mentions a search
    "echo 'find / -name foo'", 'echo "grep -r pattern ~"', "echo find /", "echo rg x /", "printf '%s' 'find /'",
    "git commit -m 'refuse find / and rg x ~'", "git log --grep='find /'", "echo hi # find /", "# find /",
    "cat <<EOF\nfind /\nEOF", "cat <<'EOF'\nrg x ~\nEOF", "man find", "which find", "type find", "command -v find", "command -v rg",
    "apt list --installed | grep find", "echo $(echo hi)", "echo $(find . -name '*.py')", "echo `ls`", "true && echo find /",
    # a pattern that looks like a root
    "rg '/mnt' src", "rg / src", "rg -e / src", "grep -r '/' src", "grep -r ~ src", "grep -r '$HOME' src", "rg '/media' {project}",
    "grep -r -e /mnt src", "rg --glob '/*' x src", "rg -g / x src", "rg --files src", "rg -t py x src", "rg -N x src",
    "grep -r --include=/ x src", "grep -r --include '/' x src", "grep -r --exclude-dir /mnt x src", "ag -g '/' src",
    # cd that does not land on a root
    "cd /tmp && find .", "cd {project} && find .", "cd ~/repos && rg x .", "cd /mnt/c/Users && rg x .", "cd src && find .",
    "cd /tmp; find /tmp", "cd - && find .", "cd /tmp/x/../y && rg x", "pushd /tmp >/dev/null && find .",
    # a root only inside a subshell that ends, or a different command
    "(cd / && ls) ; find . -name x", "(cd / && ls); rg x .", "bash -c 'cd / && ls'", "env -C /tmp find .", "sudo -D /tmp find .",
    # piped into a search with no path (it reads what is piped)
    "echo hi | rg x", "ls | grep x", "cat x | rg y", "git ls-files | xargs grep x", "find . -name x | xargs rg y",
    # variables that are not a root
    "find $SOME_VAR -name '*.txt'", 'grep -r x "$SOME_VAR"', "X=src; find $X", "X=/tmp; find $X", "for d in src /tmp; do find $d; done",
    'find "$HOME/project"', "find '$HOME'", 'rg x "\\$HOME"', "find ~user", "find ~+/src", "find $(git rev-parse --show-toplevel)",
    # other commands
    "ls -l", "pwd", "npm test", "docker run --rm alpine find /", "docker exec x grep -r y /", "ssh host find /",
    "python3 -c 'print(1)'", "bash -c 'echo find /'", "bash script.sh", "sh -c 'ls /'", "eval 'echo hi'", "sudo apt update", "timeout 5 sleep 1",
    "find . -name x -exec echo {} \\;", "find . -exec grep -l x {} +", "fd x -x echo", "fd -e py /", "echo it's; find /", "xargs echo", "flock /tmp/l echo hi", "watch -n 5 date",
    "", "   ", "\n", ";", "&&", "()", "echo '", 'echo "',
]


class BashBothWays(Base):
    def test_refused(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.assert_refused(command)

    def test_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assert_allowed(command)

    def test_a_search_that_starts_in_a_root_folder(self):
        for cwd, command in [("/", "find ."), ("/", "find $PWD"), ("/", "find $(pwd)"), ("/", "find `pwd`"), ("/", "rg x"), ("/", "grep -r x ."), ("/", "grep -r x"), ("/", "fd x"), ("/", "du ."),
                             ("/", "find"), ("/", "tree"), ("/", "ls -R"), ("/mnt/c", "rg x ."), ("/mnt", "find ."), ("/media", "rg x"),
                             (str(self.home), "find ."), (str(self.home), "grep -r x"), (str(self.home), "rg x ."),
                             (str(self.home), "cd . && find ."), (str(self.home) + "/", "rg x")]:
            with self.subTest(cwd=cwd, command=command):
                self.assert_refused(command, cwd=cwd)

    def test_a_search_that_starts_below_a_root_folder(self):
        for cwd, command in [("/", "find /tmp"), ("/", "rg x src"), ("/", "find . -maxdepth 1"), ("/", "ls"), ("/", "grep x file"),
                             ("/", "echo hi | rg x"), ("/mnt/c/Users", "rg x ."), ("/usr", "find ."), (str(self.project), "find ."),
                             (str(self.home / "project" / "src"), "rg x"), ("/tmp", "grep -r x .")]:
            with self.subTest(cwd=cwd, command=command):
                self.assert_allowed(command, cwd=cwd)

    def test_the_message_names_the_search_and_says_what_to_do(self):
        code, err = self.run_bash("cd / && find . -name x")
        self.assertEqual(code, 2)
        self.assertIn("whole-disk search refused", err)
        self.assertIn("find", err)
        self.assertIn("Search one project folder", err)

    def test_a_refusal_is_logged_and_an_allowed_search_is_not(self):
        before = self.log.read_text() if self.log.exists() else ""
        self.run_bash("rg x src")
        self.assertEqual(self.log.read_text() if self.log.exists() else "", before)
        self.run_bash("find /")
        after = self.log.read_text()
        self.assertGreater(len(after), len(before))
        self.assertIn("whole-disk-search-guard", after)

    def test_a_symlink_to_a_root_is_a_root(self):
        link = self.tmp / "to-root"
        link.symlink_to("/")
        self.assert_refused(f"find {link}/")
        self.assert_refused(f"rg x {link}")

    def test_a_very_long_command_is_still_read(self):
        self.assert_refused("echo hi; " * 2000 + "find /")
        self.assert_allowed("echo hi; " * 2000 + "find src")

    def test_a_deeply_nested_command_is_refused_not_allowed(self):
        command = "find /"
        for _ in range(12):  # each level doubles the quoting, so a dozen is already long
            command = "bash -c " + json.dumps(command)
        code, err = self.run_bash(command)
        self.assertEqual(code, 2, err)
        deep = "echo " + "$(" * 3000 + "ls" + ")" * 3000
        self.assertEqual(self.run_bash(deep)[0], 2)


class FailsClosed(Base):
    def test_input_that_is_not_a_json_object_is_refused(self):
        for text in ["", "   ", "not json", "{", "[]", "[1, 2]", '"find /"', "null", "5", "true", '{"tool_name": ', "\x00\x01"]:
            with self.subTest(text=text):
                code, err = self.run_raw(text)
                self.assertEqual(code, 2, f"{text!r}: {err}")
                self.assertTrue(err.startswith("BLOCKED:"), err)

    def test_a_search_tool_with_input_that_cannot_be_read_is_refused(self):
        for payload in [
            {"tool_name": "Bash"},
            {"tool_name": "Bash", "tool_input": None},
            {"tool_name": "Bash", "tool_input": "find /"},
            {"tool_name": "Bash", "tool_input": []},
            {"tool_name": "Bash", "tool_input": {}},
            {"tool_name": "Bash", "tool_input": {"command": None}},
            {"tool_name": "Bash", "tool_input": {"command": 5}},
            {"tool_name": "Bash", "tool_input": {"command": ["find", "/"]}},
            {"tool_name": "Glob", "tool_input": {"pattern": 5}},
            {"tool_name": "Glob", "tool_input": {"pattern": "*.py", "path": 3}},
            {"tool_name": "Glob", "tool_input": "x"},
            {"tool_name": "Grep", "tool_input": {"pattern": "x", "path": ["/"]}},
            {"tool_name": "Grep"},
        ]:
            with self.subTest(payload=payload):
                code, err = self.run_payload(payload)
                self.assertEqual(code, 2, err)
                self.assertTrue(err.startswith("BLOCKED:"), err)

    def test_other_tools_are_not_this_hooks_business(self):
        for payload in [{}, {"tool_name": "Read", "tool_input": {"file_path": "/"}}, {"tool_name": "Edit"},
                        {"tool_name": "Write", "tool_input": {"content": "find /"}}, {"tool_name": None}, {"tool_name": 5},
                        {"tool_name": "bash", "tool_input": {"command": "find /"}}]:
            with self.subTest(payload=payload):
                self.assertEqual(self.run_payload(payload), (0, ""))

    def test_a_missing_or_odd_cwd_is_read_as_the_working_folder_of_the_hook(self):
        for cwd in [None, "", 5, "relative/path", ["/"]]:
            with self.subTest(cwd=cwd):
                payload = {"tool_name": "Bash", "tool_input": {"command": "find /"}, "cwd": cwd}
                self.assertEqual(self.run_payload(payload)[0], 2)


class GlobTool(Base):
    def glob(self, pattern, path=None, cwd=None):
        tool_input = {"pattern": self.sub(pattern)}
        if path is not None:
            tool_input["path"] = self.sub(path)
        return self.run_payload({"tool_name": "Glob", "tool_input": tool_input, "cwd": str(cwd or self.project)})

    def test_refused(self):
        for pattern, path, cwd in [
            ("**/*.py", "/", None), ("**/*", "/mnt", None), ("**/*.md", "~", None), ("**/*.md", "{home}", None), ("**/*", "/mnt/c", None),
            ("/**/*.py", None, None), ("/*/*.py", None, None), ("~/**", None, None), ("~/**/*.md", None, None), ("{home}/**/*.md", None, None),
            ("/mnt/**", None, None), ("/mnt/c/**/*.py", None, None), ("/mnt/*/x", None, None), ("//**/*.py", None, None),
            ("**/*.py", None, "/"), ("*/*.py", "/", None), ("**/*.py", "$HOME", None), ("/media/**", None, None),
            ("/home/../**/*.py", None, None), ("/{etc,var}/**", None, None), ("**/*.py", "/..", None), ("**/*", None, "/mnt/c"),
        ]:
            with self.subTest(pattern=pattern, path=path, cwd=cwd):
                code, err = self.glob(pattern, path, cwd)
                self.assertEqual(code, 2, f"allowed: {pattern} {path} {cwd}")
                self.assertTrue(err.startswith("BLOCKED: whole-disk search refused"), err)

    def test_allowed(self):
        for pattern, path, cwd in [
            ("**/*.py", None, None), ("**/*.py", "{project}", None), ("src/**/*.py", None, None), ("*.py", None, None),
            ("*.py", "/", None), ("*", "/", None), ("*", "~", None), ("*.md", "/mnt/c", None), ("/etc/*.conf", None, None),
            ("/mnt/c/Users/**/*.py", None, None), ("/mnt/c/Users/me/*/*.md", None, None), ("{home}/repos/**/*.md", None, None),
            ("~/repos/**/*.md", None, None), ("/home/someone/**/*.md", None, None), ("**/*.py", "~/repos/hub", None),
            ("**/*.py", "/mnt/c/Users/me", None), ("/etc/passwd", None, None), ("README.md", "/", None), ("**/*.py", None, "/usr"),
            ("/usr/lib/**/*.so", None, None), ("*.py", None, "/"),
        ]:
            with self.subTest(pattern=pattern, path=path, cwd=cwd):
                self.assertEqual(self.glob(pattern, path, cwd), (0, ""))


class GrepTool(Base):
    def grep(self, path=None, cwd=None, **more):
        tool_input = {"pattern": "needle"}
        if path is not None:
            tool_input["path"] = self.sub(path)
        tool_input.update(more)
        return self.run_payload({"tool_name": "Grep", "tool_input": tool_input, "cwd": str(cwd or self.project)})

    def test_refused(self):
        for path, cwd, more in [
            ("/", None, {}), ("~", None, {}), ("$HOME", None, {}), ("{home}", None, {}), ("{home}/", None, {}), ("/mnt", None, {}),
            ("/mnt/c", None, {}), ("/media", None, {}), ("//", None, {}), ("/a/..", None, {}), ("/", None, {"glob": "*.py"}),
            ("/", None, {"type": "py"}), ("/*", None, {}), (None, "/", {}), (None, "/mnt/c", {}), (None, "{home}", {}), ("", "/", {}),
            (".", "/", {}), ("..", "{home}/project", {}), ("../../../../../../../../..", "{project}", {}),
        ]:
            with self.subTest(path=path, cwd=cwd, more=more):
                code, err = self.grep(path, self.sub(cwd) if cwd else None, **more)
                self.assertEqual(code, 2, f"allowed: {path} {cwd}")
                self.assertTrue(err.startswith("BLOCKED: whole-disk search refused"), err)

    def test_allowed(self):
        for path, cwd, more in [
            (None, None, {}), ("{project}", None, {}), ("{project}/src", None, {}), ("~/repos/hub", None, {}), ("/mnt/c/Users/me", None, {}),
            ("/etc/passwd", None, {}), ("src", None, {}), (".", None, {}), ("/tmp", None, {}), ("/usr/lib", None, {}), ("/home/someone", None, {}), (None, "/usr", {}), (None, "/mnt/c/Users", {}), ("src", "/", {}),
            ("{project}", "/", {"glob": "*.py"}),
        ]:
            with self.subTest(path=path, cwd=cwd, more=more):
                self.assertEqual(self.grep(path, cwd, **more), (0, ""))


class SourceText(unittest.TestCase):
    def test_no_raw_private_use_characters(self):
        # They are invisible in an editor and a diff, so a reviewer cannot read the line they are on.
        raw = [(n, ascii(c)) for n, line in enumerate(HOOK.read_text(encoding="utf-8").splitlines(), 1)
               for c in line if "\ue000" <= c <= "\uf8ff"]
        self.assertEqual(raw, [], "write these as \\uXXXX escapes")


if __name__ == "__main__":
    unittest.main()
