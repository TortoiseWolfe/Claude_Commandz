"""test_docker_first_guard.py: tests for docker-first-guard.py PreToolUse hook.

Enforces Jonathan's rule: "always Docker first! for all our projects".
Refuses package manager and dev commands on host when not in docker run, docker exec, or docker compose.
Supports exemption list at ~/.config/afa/docker-first-exempt.txt.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "docker-first-guard.py"
RULE_QUOTE = '"always Docker first! for all our projects"'


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="docker-first-guard-"))
        cls.home = cls.tmp / "home"
        cls.afa = cls.home / ".config" / "afa"
        cls.afa.mkdir(parents=True)
        cls.exempt_dir = cls.tmp / "exempt-project"
        cls.exempt_dir.mkdir(parents=True)
        (cls.exempt_dir / "src").mkdir()

        # Exemption file with comments, blank lines, and an exempt path prefix
        (cls.afa / "docker-first-exempt.txt").write_text(
            f"# Exempt projects (person-authorized only)\n\n{cls.exempt_dir}\n"
        )

        cls.non_exempt_dir = cls.tmp / "normal-project"
        cls.non_exempt_dir.mkdir(parents=True)

        cls.no_exempt_home = cls.tmp / "no-exempt-home"
        cls.no_exempt_home.mkdir(parents=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_hook(self, command, cwd=None, home=None, payload=None, env=None):
        if payload is None:
            payload = {"tool_name": "Bash", "tool_input": {"command": command}}
            if cwd is not None:
                payload["cwd"] = str(cwd)
            else:
                payload["cwd"] = str(self.non_exempt_dir)
            payload = json.dumps(payload)
        full_env = {
            "HOME": str(home or self.home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        if env:
            full_env.update(env)
        r = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, env=full_env)
        return r.returncode, r.stderr

    def refused(self, command, *needles, **kw):
        code, err = self.run_hook(command, **kw)
        self.assertEqual(code, 2, f"allowed, but should be refused: {command}\nstdout/stderr: {err}")
        self.assertTrue(err.startswith("BLOCKED:"), f"Expected BLOCKED prefix, got: {err}")
        self.assertIn(RULE_QUOTE, err)
        self.assertIn("README container recipe", err)
        for needle in needles:
            self.assertIn(needle, err)
        return err

    def allowed(self, command, **kw):
        code, err = self.run_hook(command, **kw)
        self.assertEqual((code, err), (0, ""), f"refused, but should be allowed: {command}")


class HostCommandsRefused(Base):
    def test_host_npm_commands_refused(self):
        for command in (
            "npm ci",
            "npm install",
            "npm install --save-dev typescript",
            "npm run dev",
            "npm run build",
            "npm test",
            "npm start",
            "npm dev",
            "npm build",
            "npm exec vitest",
            "npm dlx create-next-app",
            "npm --prefix frontend install",
            "npm -s ci",
            "npm -w web test",
            "npm i",
            "npm t",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_host_other_package_managers_refused(self):
        for command in (
            "pnpm install",
            "pnpm ci",
            "pnpm run build",
            "pnpm test",
            "pnpm dev",
            "pnpm dlx create-react-app",
            "yarn install",
            "yarn test",
            "yarn run dev",
            "yarn build",
            "yarn dlx degit",
            "bun install",
            "bun run dev",
            "bun test",
            "bun dev",
            "bunx vitest",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_host_vite_next_expo_refused(self):
        for command in (
            "vite",
            "vite dev",
            "vite build",
            "vite preview",
            "vite --port 3000",
            "./node_modules/.bin/vite",
            "next dev",
            "next build",
            "next start",
            "next",
            "expo start",
            "expo start --clear",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_host_npx_refused(self):
        for command in (
            "npx playwright test",
            "npx vitest run",
            "npx vite",
            "npx next dev",
            "npx expo start",
            "npx ci",
            "npx dlx create-app",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_host_subshell_and_inline_scripts_refused(self):
        for command in (
            'bash -c "npm ci"',
            "sh -c 'pnpm install'",
            'sh -c "vite dev"',
            'bash -c "expo start"',
            'echo $(npm ci)',
            'VAR=`pnpm test`',
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_refusal_does_not_echo_raw_command(self):
        secret_cmd = "npm ci --token SECRET_KEY_12345_XYZ"
        err = self.refused(secret_cmd)
        self.assertNotIn("SECRET_KEY_12345_XYZ", err)
        self.assertNotIn("npm ci --token", err)


class DockerCommandsAllowed(Base):
    def test_docker_run_allowed(self):
        for command in (
            'docker run -v $(pwd):/app -w /app node:20 sh -c "npm ci"',
            'docker run --rm -it node:20 npm test',
            'docker run --rm node:20 pnpm install',
            'docker run -p 3000:3000 node:20 vite dev',
            'docker run -p 3000:3000 node:20 next dev',
            'docker run --rm node:20 bun test',
            'sudo docker run --rm node:20 npm ci',
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_docker_exec_allowed(self):
        for command in (
            "docker exec -it my-container npm test",
            "docker exec app pnpm install",
            "docker exec web vite build",
            "docker exec web bun run dev",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_docker_compose_allowed(self):
        for command in (
            "docker compose run --rm app npm test",
            "docker compose exec web npm run build",
            "docker compose run --rm frontend pnpm install",
            "docker compose exec app bun test",
            "docker-compose run app npm ci",
            "docker-compose exec web pnpm test",
            "docker compose up -d",
            "docker compose ps",
        ):
            with self.subTest(command=command):
                self.allowed(command)


class EverydayAndReadonlyAllowed(Base):
    def test_everyday_tools_allowed(self):
        for command in (
            "python3 ~/.claude/scripts/session_to_md.py",
            "python3 ~/.claude/scripts/hub_digest.py",
            "git status",
            "git diff",
            "git log -n 5",
            "git branch -a",
            "gh pr view 12",
            "gh pr list",
            "gh repo view",
            "ls -la",
            "cat package.json",
            "pwd",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_informational_versions_allowed(self):
        for command in (
            "npm --version",
            "npm -v",
            "pnpm --version",
            "pnpm -v",
            "yarn --version",
            "yarn -v",
            "bun --version",
            "bun -v",
            "npx --version",
            "vite --version",
            "next --version",
            "expo --version",
            "expo doctor",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_mentions_in_strings_and_grep_allowed(self):
        for command in (
            'echo "npm ci"',
            "echo 'pnpm install'",
            'echo "run: npm test"',
            'grep -rn "npm" .',
            'grep "vite dev" package.json',
            'git commit -m "always Docker first: run npm ci in container"',
            'git log --grep="npm test"',
            'gh pr create --title "feature" --body "ran npm ci in docker container"',
            'python3 -c "print(\'npm install\')"',
        ):
            with self.subTest(command=command):
                self.allowed(command)


class ChainedCommands(Base):
    def test_pipe_and_chains_refuse_when_host_npm_present(self):
        for command in (
            "git status && npm ci",
            "echo hello | npm test",
            "ls -la ; pnpm install",
            "cd /tmp && yarn test",
            "npm ci && git status",
            "docker compose up -d && npm test",
            "git pull || bun install",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_chains_with_docker_only_allowed(self):
        for command in (
            "git status && docker compose up -d",
            "git pull && docker run --rm node:20 npm test",
            "echo 'Testing in docker' && docker compose run app npm test",
        ):
            with self.subTest(command=command):
                self.allowed(command)


class Exemptions(Base):
    def test_exempt_path_passes(self):
        self.allowed("npm ci", cwd=self.exempt_dir)
        self.allowed("pnpm install", cwd=self.exempt_dir)
        self.allowed("vite dev", cwd=self.exempt_dir)
        self.allowed("npm test", cwd=self.exempt_dir / "src")

    def test_cd_to_exempt_path_passes(self):
        cmd = f"cd {self.exempt_dir} && npm ci"
        self.allowed(cmd, cwd=self.non_exempt_dir)

    def test_non_exempt_path_refused(self):
        self.refused("npm ci", cwd=self.non_exempt_dir)

    def test_missing_exemption_file_refuses_everything(self):
        self.refused("npm ci", home=self.no_exempt_home, cwd=self.exempt_dir)


class WrappersAndShapesRefused(Base):
    """Ways to run the same host command without it being the first word."""

    def test_wrappers_do_not_hide_a_host_run(self):
        for command in (
            "timeout 10 npm ci",
            "nice -n 5 npm ci",
            "sudo -u deploy pnpm install",
            "sudo -E npm ci",
            "env -u FOO npm ci",
            "env -i npm ci",
            "nohup npm run dev > /dev/null 2>&1 &",
            "VAR=1 npm ci",
            'FOO="a b" npm ci',
            "corepack pnpm install",
            "xargs npm install",
            "xargs -n 1 npm install",
            "find . -name package.json -exec npm ci \\;",
            "/usr/bin/npm ci",
            "npm.cmd ci",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_shell_blocks_and_flag_groups_do_not_hide_a_host_run(self):
        for command in (
            "bash -lc 'npm ci'",
            "sh -ec 'pnpm install'",
            "sh -c 'cd web; npm ci'",
            "(cd web && npm ci)",
            "(npm ci)",
            "{ npm ci; }",
            "if true; then npm ci; fi",
            "for d in a b; do npm ci; done",
            "echo hi\nnpm ci",
            "npm ci &",
            "npm ci 2>&1",
            'echo "$(npm ci)"',
            "echo `pnpm test`",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_scripts_run_by_name_and_npm_spellings_refused(self):
        for command in (
            "yarn",
            "yarn lint",
            "yarn workspace web test",
            "pnpm lint",
            "pnpm vitest",
            "pnpm --filter web build",
            "pnpm exec vitest",
            "pnpx vitest",
            "bun x vitest",
            "bunx vitest",
            "npx --yes vitest",
            "npm x vitest",
            "npm cit",
            "npm install-test",
            "npm ic",
            "npm run-script build",
            "npm exec -- vitest",
            "node_modules/.bin/vite",
        ):
            with self.subTest(command=command):
                self.refused(command)


class WrappersAndShapesAllowed(Base):
    def test_docker_behind_a_wrapper_or_shell_allowed(self):
        for command in (
            "bash -c 'docker run --rm node:20 npm ci'",
            "bash -lc 'docker compose run --rm app pnpm install'",
            "timeout 600 docker run --rm node:20 npm test",
            "nice -n 5 docker compose run --rm app npm ci",
            "env FOO=1 docker exec web npm test",
            "(cd web && docker compose run --rm app npm ci)",
            "if true; then docker run --rm node:20 npm ci; fi",
            "xargs -n 1 docker run --rm node:20 npm",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_single_quoted_substitution_is_text_not_a_run(self):
        self.allowed("echo '$(npm ci)'")
        self.allowed("grep -n 'npm ci' README.md")
        self.allowed("echo hi # npm ci")

    def test_read_only_package_manager_calls_allowed(self):
        for command in (
            "yarn --version",
            "yarn info react",
            "pnpm list",
            "pnpm --version",
            "pnpm",
            "bun --version",
            "npm ls",
            "npm view react version",
            "npm config get registry",
            "npx --help",
            "git commit -m \"$(cat <<'EOF'\nfix\n\nnpm ci runs in docker\nEOF\n)\"",
        ):
            with self.subTest(command=command):
                self.allowed(command)


class ExemptionFileIsOnlyRead(Base):
    def test_hook_never_writes_or_creates_the_exemption_file(self):
        listed = self.afa / "docker-first-exempt.txt"
        before = (listed.read_text(), listed.stat().st_mtime_ns)
        self.refused("npm ci")
        self.allowed("npm ci", cwd=self.exempt_dir)
        self.assertEqual((listed.read_text(), listed.stat().st_mtime_ns), before)
        # no file: still none afterwards, and no folder was made for it either
        self.refused("npm ci", home=self.no_exempt_home)
        self.assertEqual(list(self.no_exempt_home.iterdir()), [])

    def test_comments_blank_lines_and_a_lookalike_folder(self):
        # the exempt entry is /…/exempt-project; /…/exempt-project-two is a different folder
        other = self.tmp / "exempt-project-two"
        other.mkdir(exist_ok=True)
        self.refused("npm ci", cwd=other)

    def test_unreadable_exemption_file_means_no_exemptions(self):
        bad_home = self.tmp / "bad-home"
        (bad_home / ".config" / "afa").mkdir(parents=True, exist_ok=True)
        (bad_home / ".config" / "afa" / "docker-first-exempt.txt").write_bytes(b"\xff\xfe\x00bad")
        self.refused("npm ci", home=bad_home, cwd=self.exempt_dir)


class MalformedAndOtherToolsAllowed(Base):
    def test_other_tools_allowed(self):
        for tool in ("Read", "Write", "Edit", "MultiEdit", "AskUserQuestion"):
            payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": "npm ci"}})
            self.assertEqual(self.run_hook(None, payload=payload), (0, ""))

    def test_malformed_input_allowed(self):
        for payload in (
            "not json",
            "",
            json.dumps([]),
            json.dumps({"tool_name": "Bash"}),
            json.dumps({"tool_name": "Bash", "tool_input": {}}),
            json.dumps({"tool_name": "Bash", "tool_input": {"command": 12345}}),
            json.dumps({"tool_name": "Bash", "tool_input": "npm ci"}),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.run_hook(None, payload=payload), (0, ""))

    def test_missing_or_odd_cwd_still_checks_the_command(self):
        for cwd in (None, 7, ""):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "npm ci"}, "cwd": cwd})
            code, err = self.run_hook(None, payload=payload)
            self.assertEqual(code, 2, f"cwd={cwd!r}")
            self.assertTrue(err.startswith("BLOCKED:"))

    def test_error_while_checking_fails_open_with_one_line(self):
        # a checker fault must never stop every shell call: load the hook, break the checker, run main()
        script = (
            "import importlib.util, io, json, sys;"
            f"s = importlib.util.spec_from_file_location('g', {str(HOOK)!r});"
            "g = importlib.util.module_from_spec(s); s.loader.exec_module(g);"
            "g.check_command_text = lambda *a: 1/0;"
            "sys.stdin = io.StringIO(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'npm ci'}}));"
            "sys.exit(g.main())"
        )
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env={"HOME": str(self.home)})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr.strip(), "docker-first-guard: allowed after an error (ZeroDivisionError)")


class HeredocBodiesAreText(Base):
    """A heredoc body is a note, not a list of commands. Found when "done; next one" in a hand-off note
    was read as the command next and refused."""

    NOTE = "item 2 is done; next one is item 3"

    def test_the_reported_case_passes(self):
        self.allowed(f"cat >> f.md <<'EOF'\n{self.NOTE}\nEOF")

    def test_every_guarded_word_at_the_start_of_a_body_line_passes(self):
        for line in (
            "done; next one is item 3",
            "next steps",
            "vite is the dev server",
            "expo start is how we preview",
            "bun is fast; yarn lint is slow",
            "npm ci then pnpm install",
            "npx next build && npm run build",
            "yarn",
        ):
            for opener in ("cat > note.md <<'EOF'", 'cat > note.md <<"EOF"', "cat > note.md <<\\EOF"):
                with self.subTest(line=line, opener=opener):
                    self.allowed(f"{opener}\n{line}\nEOF")

    def test_unquoted_delimiter_and_dash_form_pass(self):
        self.allowed(f"cat <<EOF\n{self.NOTE}\nEOF")
        self.allowed(f"cat <<-EOF\n\t{self.NOTE}\n\tEOF")
        self.allowed(f"cat <<EOF > f.md\n{self.NOTE}\nEOF")

    def test_a_heredoc_with_no_closing_line_fails_closed(self):
        # not stripped: its lines are checked as commands, so nothing can hide behind a missing closer
        self.refused(f"cat <<'EOF'\n{self.NOTE}")
        self.refused("cat <<'EOF'\nnpm ci")
        self.allowed("cat <<'EOF'\njust a note")

    def test_the_delimiter_is_the_whole_shell_word(self):
        self.allowed(f'cat <<E"O"F\n{self.NOTE}\nEOF')
        self.allowed(f"cat <<'EO'F\n{self.NOTE}\nEOF")
        self.allowed(f"cat << EOF\n{self.NOTE}\nEOF")
        self.allowed(f"cat <<-'EOF'\n\t{self.NOTE}\n\tEOF")
        # a partly quoted delimiter means no expansion, so $( ) in the body is plain text
        self.allowed('cat <<E"O"F\nbuilt with $(npm ci)\nEOF')
        self.refused(f"cat <<E\"O\"F\n{self.NOTE}\nEOF\nnpm ci")

    def test_two_heredocs_on_one_line(self):
        self.allowed(f"cat <<A <<'B'\n{self.NOTE}\nA\nnext one; vite\nB")

    def test_text_after_the_closing_line_is_a_command_again(self):
        self.refused(f"cat <<'EOF' > f.md\n{self.NOTE}\nEOF\nnpm ci")
        self.refused(f"cat <<'EOF' > f.md\n{self.NOTE}\nEOF\nnpx next build")

    def test_a_host_run_on_the_command_line_that_opens_the_heredoc_is_refused(self):
        self.refused(f"npm ci <<'EOF'\n{self.NOTE}\nEOF")
        self.refused(f"cat <<'EOF' > f.md && npm ci\n{self.NOTE}\nEOF")
        self.refused(f"npm ci && cat <<'EOF'\n{self.NOTE}\nEOF")

    def test_a_host_run_before_the_heredoc_is_refused(self):
        self.refused(f"cd x\nnpm run build\ncat <<'EOF'\n{self.NOTE}\nEOF")

    def test_a_body_fed_to_a_shell_is_still_checked(self):
        self.refused("bash <<'EOF'\nnpm ci\nEOF")
        self.refused("sh <<EOF\ncd app\nnext build\nEOF")
        self.refused("cat <<'EOF' | bash -s\nvite\nEOF")
        self.allowed("bash <<'EOF'\necho hi; ls\nEOF")  # a harmless script
        self.allowed("docker run --rm -i node:22 bash <<'EOF'\nnpm ci\nEOF")

    def test_unquoted_body_substitution_runs_so_it_is_checked(self):
        self.refused("cat <<EOF\nbuilt with $(npm ci)\nEOF")
        self.refused("cat <<EOF\nbuilt with `npx next build`\nEOF")
        self.allowed("cat <<'EOF'\nbuilt with $(npm ci)\nEOF")  # quoted delimiter: literal text
        self.allowed("cat <<EOF\nbuilt with \\$(npm ci)\nEOF")  # backslash shields it

    def test_every_way_of_feeding_a_shell_its_script_is_seen(self):
        for opener in (
            "bash << EOF",
            "bash <<- EOF",
            "bash >/dev/null <<EOF",
            "bash > out.txt <<EOF",
            "bash 2>&1 <<EOF",
            "bash -s <<EOF",
            "bash -s -- a b <<EOF",
            "bash - <<EOF",
            "bash /dev/stdin <<EOF",
            "bash -l <<EOF",
            "bash -o pipefail <<EOF",
            "bash -eo pipefail <<EOF",
            "bash +o history <<EOF",
            "bash -O extglob <<EOF",
            "bash --norc --rcfile x <<EOF",
            "bash -e -o errexit -x <<EOF",
            "sudo bash <<EOF",
            "env X=1 sh <<EOF",
            "cat <<EOF | bash",
            "source /dev/stdin <<EOF",
            ". /dev/stdin <<EOF",
        ):
            with self.subTest(opener=opener):
                self.refused(f"{opener}\nnpm ci\nEOF")
        # a shell given a script file or -c does not read the body
        self.allowed("bash script.sh <<EOF\nnpm ci\nEOF")
        self.allowed("bash -c 'echo hi' <<EOF\nnpm ci\nEOF")
        self.allowed("bash -o pipefail script.sh <<EOF\nnpm ci\nEOF")

    def test_a_shell_body_is_checked_in_the_folder_in_effect_at_its_line(self):
        # exempt session folder, but the command leaves it before the shell reads the body: not exempt
        self.refused("cd /tmp && bash <<EOF\nnpm ci\nEOF", cwd=self.exempt_dir)
        self.refused("cd /tmp\nbash <<EOF\nnpm ci\nEOF", cwd=self.exempt_dir)
        # still exempt when it stays, or when it moves into an exempt folder
        self.allowed("bash <<EOF\nnpm ci\nEOF", cwd=self.exempt_dir)
        self.allowed(f"cd {self.exempt_dir}/src && bash <<EOF\nnpm ci\nEOF", cwd=self.non_exempt_dir)
        self.refused("bash <<EOF\nnpm ci\nEOF", cwd=self.non_exempt_dir)

    def test_a_heredoc_operator_in_a_comment_hides_nothing(self):
        self.refused(f"echo hi # <<EOF\nnpm ci\nEOF")
        self.refused("ls # note <<'EOF'\nnpx next build\nEOF")
        self.refused("echo hi; # <<EOF\nvite\nEOF")
        # a # right after a closing parenthesis or a redirection starts a comment too
        self.refused("(true)# <<EOF\nnpm ci\nEOF")
        self.refused("echo hi >/dev/null # <<EOF\nnpm ci\nEOF")
        self.refused("(true)#<<EOF\nnpm ci\nEOF")
        # a # inside a word or a quoted string is not a comment, and a real heredoc after text still works
        self.allowed(f"echo a#b; cat <<'EOF'\n{self.NOTE}\nEOF")
        self.allowed(f"echo '# not a comment'; cat <<'EOF'\n{self.NOTE}\nEOF")

    def test_herestring_and_arithmetic_are_not_heredocs(self):
        self.refused("grep x <<< foo\nnpm ci")
        self.refused("echo $((1<<2))\nnpm ci")
        self.refused("echo $((x<<EOF))\nnpm ci\nEOF")
        self.refused("(( x<<y ))\nnpm ci\ny")
        self.refused("n=$((1 << y))\nnpx next build\ny")


class MessageHeredocInsideASubstitutionIsText(Base):
    """30 Nov 2026: band-tracks' gh pr create was refused because its PR text named npm and node,
    though nothing ran on the host. The usual way to pass a message, the form
    git commit -m "$(cat <<'EOF' ... EOF)" (also gh pr create --body, gh pr comment, gh issue create
    and lane.sh --send), puts a QUOTED heredoc inside $( ) inside double quotes. A quoted heredoc is
    never expanded, so its body is text, but the guard did not see the heredoc (its << sits inside the
    double quotes) and read the body's backticks and $( ) as commands to run."""

    BODY = (
        "Checked in the node:22 image\n"
        "- `npm test` 854 pass\n"
        "- `node build.js` ok, `npx vitest` ok\n"
        "- a note that says $(npm ci) is not run\n"
        "He said \"npm run lint\" and it's clean"
    )

    def wrap(self, opener, body=None, delim="'EOF'", end="EOF"):
        body = self.BODY if body is None else body
        return f"{opener} \"$(cat <<{delim}\n{body}\n{end}\n)\""

    def test_the_message_forms_pass(self):
        for opener in (
            "git commit -m",
            "git tag -a v1 -m",
            "gh pr create --repo X/y --base main --head b --title 'T' --body",
            "gh pr comment 5 --repo X/y --body",
            "gh issue create --repo X/y --title \"it's done\" --body",
            "~/.claude/scripts/lane.sh --send band-tracks",
        ):
            with self.subTest(opener=opener):
                self.allowed(self.wrap(opener))

    def test_every_quoting_of_the_delimiter_passes(self):
        for delim, end in (("'EOF'", "EOF"), ('"EOF"', "EOF"), ("\\EOF", "EOF"), ("'END_NOTE'", "END_NOTE")):
            with self.subTest(delim=delim):
                self.allowed(self.wrap("git commit -m", delim=delim, end=end))

    def test_the_dash_form_passes(self):
        self.allowed(f"git commit -m \"$(cat <<-'EOF'\n\t`npm test` ok\n\tEOF\n)\"")

    def test_a_commit_with_more_arguments_after_the_message_passes(self):
        self.allowed(self.wrap("git commit -a -m") + " && git push origin HEAD")
        self.allowed(self.wrap("gh pr create --title 'T' --body") + " --draft --base main")

    def test_the_message_before_and_after_other_commands_passes(self):
        self.allowed("git add a.txt && " + self.wrap("git commit -m"))
        self.allowed(self.wrap("git commit -m") + "\ngit status")

    def test_a_host_run_inside_the_heredoc_line_is_refused(self):
        self.refused("git commit -m \"$(npm test <<'EOF'\nok\nEOF\n)\"")
        self.refused("git commit -m \"$(cat <<'EOF' && npm test\nok\nEOF\n)\"")

    def test_a_host_run_after_the_body_inside_the_substitution_is_refused(self):
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF\nnpm test\n)\"")
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF\nnode build.js; echo x\n)\"")

    def test_a_host_run_outside_the_substitution_is_refused(self):
        self.refused(self.wrap("git commit -m") + " && npm test")
        self.refused(self.wrap("git commit -m") + "\nnpx vitest")
        self.refused("npm test && " + self.wrap("git commit -m"))

    def test_an_unquoted_delimiter_still_expands_so_its_substitutions_are_refused(self):
        self.refused(self.wrap("git commit -m", "run `npm test` now", delim="EOF"))
        self.refused(self.wrap("git commit -m", "run $(npm test) now", delim="EOF"))

    def test_a_host_run_in_ordinary_double_quoted_text_is_refused(self):
        self.refused("git commit -m \"run `npm test` here\"")
        self.refused("gh pr create --body \"run $(node x.js) here\"")

    def test_a_quote_in_the_head_does_not_hide_a_body_that_runs(self):
        # the << is quoted text, so the shell reads no heredoc and the next lines are commands
        self.refused("git commit -m \"$(echo '<<EOF'\nnpm test\nEOF\n)\"")

    def test_a_body_with_no_closing_line_fails_closed(self):
        self.refused("git commit -m \"$(cat <<'EOF'\nok\n`npm test`\n)\"")

    def test_a_second_quoted_string_does_not_borrow_the_first_ones_heredoc(self):
        self.refused("echo \"$(cat <<'A'\nx\nA\n)\" \"see <<'X'\n$(npm test)\nX\"")

    def test_a_body_the_shell_runs_is_not_text(self):
        # bash reads its script from the heredoc, so the body is commands (automated review, 30 Nov)
        self.refused("git commit -m \"$(bash <<'EOF'\nnpm test\nEOF\n)\"")
        self.refused("git commit -m \"$(sh -s <<'EOF'\nnode x.js\nEOF\n)\"")
        self.refused("git commit -m \"$(cat <<'EOF' | sh\nnpx vitest\nEOF\n)\"")
        self.refused("git commit -m \"$(source /dev/stdin <<'EOF'\nnpm ci\nEOF\n)\"")

    def test_an_operator_line_that_is_not_plain_cat_keeps_the_strict_reading(self):
        # blind review round 1: these heads hide or fake a heredoc from the reader of quotes
        self.refused("git commit -m \"$(echo ${x:-<<\\EOF}\n`npm test`\nEOF}\n)\"")
        self.refused("git commit -m \"$(printf %s $'\\' <<\\EOF'\n`npm test`\nEOF\n)\"")
        self.refused("git commit -m \"$(cat <<'EOF' | xargs -I{} npm run {}\nbuild\nEOF\n)\"")

    def test_a_case_branch_runs_its_command(self):
        # found by the review: the pattern x) was read as the command word, so npm test was never seen
        self.refused("case x in x) npm test;; esac")
        self.refused("case $1 in a|b) node x.js;; *) true;; esac")
        self.allowed("case x in x) echo npm;; esac")
        self.refused("case x in x ) npm test;; esac")
        self.refused("case x in a | b ) npm test;; esac")
        self.allowed("case x in a | b ) echo npm;; esac")

    def test_a_heredoc_with_a_file_number_hides_nothing(self):
        # blind review round 6: 0<<'A' opens a heredoc whose body holds the later $( ; line 5 then runs
        self.refused("cat 0<<'A'\n\"$(cat <<'EOF'\n\"\nA\nnpm test\nEOF\necho \\)")
        self.refused("cat 0<<'A'\ncat <<'B'\nA\nnpm test\nB")
        self.refused("cat 2<<-'A'\n\"$(cat <<'EOF'\n\"\n\tA\nnpm test\nEOF\necho \\)")
        self.allowed("cat 0<<'A'\nuses npm here\nA")

    def test_arithmetic_with_a_shift_is_not_a_heredoc(self):
        # security review of round 6: a digit before << inside $[ ] is arithmetic, so the lines after it run
        self.refused("echo $[1<<2]\nnpm test\n2]")
        self.refused("echo ${a:1<<2}\nnpm test\n2}")
        self.refused("cat 0<<'A'\n\"$(cat <<'EOF'\n\"\nA\nnpm test\nEOF\necho \\)")

    def test_a_shift_in_arithmetic_is_not_a_heredoc_even_with_a_blank_before_it(self):
        # blind review round 8: a spaced shift inside $[ ] or ${ } or a two-line (( ))
        self.refused("echo $[ 1<<2 ]\nnpm test\n2")
        self.refused("echo ${a: 1<<2}\nnpm test\n2}")
        self.refused("echo $(( 1<<2\n))\nnpm test\n2")
        self.refused("echo $[1 <<2]\nnpm test\n2]")

    def test_a_shift_in_an_array_subscript_is_not_a_heredoc(self):
        # blind review round 9
        self.refused("a[1<<2]=5\nnpm test\n2]=5")
        self.refused("a=([1<<2]=5)\nnpm test\n2]=5")
        self.refused("a[x<<2]=5\nnpm test\n2]=5")

    def test_a_test_command_before_a_heredoc_is_not_an_array_subscript(self):
        # 2 Dec 2026, peer-inbox line 370: the tower hub's /handoff roadmap edit (gh issue view, a [ "$now" = ... ] check, a python3 heredoc whose
        # text says "Next session should", gh issue edit --body-file) was refused. The bare [ in SHIFT_CONTEXT read the test command as an array
        # subscript, so the heredoc after it was "ambiguous", and the word next in the heredoc's text is a watched word. Invented names.
        roadmap = (
            "cd ~/repos; T=/tmp/job; now=$(gh issue view 1 -R me/workspace --json updatedAt --jq .updatedAt); "
            "[ \"$now\" = \"2026-12-02T04:08:37Z\" ] || { echo \"MOVED $now\"; exit 6; }\n"
            "python3 - \"$T\" <<'EOF'\nlines = open(T + '/body.md').read().split('\\n')[1:]\n"
            "i = lines.index('### Next session should (X)')\nopen(T + '/new.md', 'w').write('\\n'.join(lines))\nEOF\n"
            "gh issue edit 1 -R me/workspace --body-file $T/new.md >/dev/null && echo edited")
        self.allowed(roadmap)
        self.allowed("[ -f x ] && echo ok\ncat <<'EOF'\nthe next step\nEOF")
        self.allowed("if [ -f x ]; then echo ok; fi\ncat <<'EOF'\nthe next step\nEOF")
        # a real subscript or arithmetic shift, and a test that holds a shift, still make the heredoc ambiguous
        self.refused("[ -f x ] && a[1<<2]=5\nnpm test\n2]=5")
        self.refused("[ 1<<2 ]\nnpm test\n2")
        self.refused("[[ -f x ]]\na[1<<2]=5\nnpm test\n2]=5")
        # security review of PR 445: a test that opens an expansion or a quote it does not close must not be blanked, or the guard would read a
        # later << as a heredoc (and strip its body) where bash reads it as part of the expansion or the string and then runs the body
        self.refused("[ ${x:- ]\n<<EOF} ]\nnpm test\nEOF}")
        self.refused("[ $(( 1 ]\n<<2 ))\nnpm test\n2")
        self.refused("[ $(echo ]\n<<EOF)\nnpm test\nEOF")
        self.refused("[ \"a ]\n<<EOF\" ]\nnpm test\nEOF")
        self.refused("[ 'a ]\n<<EOF' ]\nnpm test\nEOF")
        self.refused("[ `echo ]\n<<EOF` ]\nnpm test\nEOF")
        # a plain host run after a test command is still refused
        self.refused("[ -f x ] && npm test")
        self.refused("[ -f x ]\ncat <<'EOF'\nthe next step\nEOF\nnpm test")

    def test_a_leading_plain_echo_with_a_bracket_in_its_text_is_not_an_array_subscript(self):
        # 3 Dec 2026, hub row C: the hub appended one memory-index line (`- [Title](file.md) - ... next ...`) with echo >>, edited its handoff file with a
        # python3 -I heredoc and ran lane_watch.sh --check. The [ in the quoted echo text read as an array subscript for the later <<'PY', and the word
        # next in the prose (a watched word) made the call a refusal, though it ran no project code. Invented names.
        hub = ("echo \"- [Memo](memo.md) - one line about the next step, isn't it\" >> ~/.claude/projects/x/memory/MEMORY.md\n"
               "python3 -I - <<'PY'\np = '/home/u/.claude/state/handoff.md'\ns = open(p).read()\nopen(p, 'w').write(s.replace('a', 'b'))\nPY\n"
               "~/.claude/scripts/lane_watch.sh --check true\n")
        self.allowed(hub)
        self.allowed("echo '- [A](a.md) - next' >> m.md\necho \"- [B](b.md) - next\" >> m.md\ncat <<'EOF'\nthe next step\nEOF")
        self.allowed("echo \"- [A](a.md) - next\" > m.md\ncat <<'EOF'\nthe next step\nEOF")
        # the blanking is only for echo lines at the very start that close every quote and run nothing: each other shape keeps the strict reading
        self.refused("true\necho \"- [A](a.md) - next\" >> m.md\ncat <<'EOF'\nthe next step\nEOF")  # not at the start
        self.refused("echo \"$[1 [a] next\" >> m.md\ncat <<'EOF'\nthe next step\nEOF")  # a real $[ in the text
        self.refused("echo \"[a] next >> m.md\ncat <<'EOF'\nthe next step\nEOF")  # a quote left open
        self.allowed("echo \"[a] next >> m.md\ncat <<'EOF'\nthe next step\nEOF\"")  # the same text with its quote closed is one string: a << in it is text
        self.refused("echo \"[a] next\" > $f\ncat <<'EOF'\nthe next step\nEOF")  # a path that expands
        self.refused("echo \"[a] next\" ; a[1<<2]=5\nnpm test\n2]=5")  # a second statement on the line
        self.refused("echo \"[a]\" \\\n<<'EOF'\nthe next step\nEOF")  # a heredoc joined onto the line by a backslash-newline
        # a real host run after the echo is still refused, in any of its spellings
        self.refused("echo \"- [A](a.md) - x\" >> m.md\nnpm test")
        self.refused("echo \"- [A](a.md) - x\" >> m.md\nbash <<'EOF'\nnpm test\nEOF")
        self.refused("echo \"- [A](a.md) - x\" >> m.md\npython3 -I - <<'PY'\nPY\nnpx vite")

    def test_a_long_echo_line_that_fails_to_match_late_is_read_in_linear_time(self):
        # blind review of row C, 3 Dec 2026: `echo -n -n ... ;npm test` (24 flags 3.8 s, doubling per flag) and `echo "$aaaaaaaaaa$aaaaaaaaaa..." ;npm test`
        # (8 names 21 s) backtracked exponentially, and the hook's timeout lets the command run. Each must be refused, and quickly.
        import time
        # each carries a << (without one shift_ambiguous returns before the echo reader runs) and fails late; the names*8 case reaches simple_prefix through an unclosed quote (the names*12 case ends its prefix with a newline and is stopped by the endswith check before simple_prefix; it covers the late-failing shape, not the fix)
        names = "$" + "a" * 10
        for command in ("echo " + "-n " * 40 + ";npm test <<x\nx\n", 'echo "' + names * 12 + '" ;npm test\ncat <<\'EOF\'\nx\nEOF\n',
                        "echo " + "-n " * 40 + "\ncat <<'EOF'\nthe next step\nEOF\n;npm test",
                        'git commit -m "' + names * 8 + '"$(npm test)\ntrue', 'git commit -m "' + names * 12 + "\n$(npm test)\ntrue"):
            start = time.monotonic()
            self.refused(command)
            self.assertLess(time.monotonic() - start, 3.0, command[:60])
        # an echo flag is just a word: the plain echo line is still blanked with flags and with $names in its text
        self.allowed("echo -n -e \"- [A](a.md) - $x next\" >> m.md\ncat <<'EOF'\nthe next step\nEOF")

    def test_the_ambiguous_shift_reads_a_watched_word_the_way_the_shell_joins_it(self):
        # security review of round 8: the word scan must see n""pm, \npm and NPM
        self.refused("a[1<<2]=5\nn\"\"pm test\n2]=5")
        self.refused("a[1<<2]=5\n\\npm test\n2]=5")
        self.refused("a[1<<2]=5\nNPM test\n2]=5")
        self.allowed("a[1<<2]=5\necho hello\n2]=5")

    def test_only_a_message_command_gets_its_heredoc_body_read_as_text(self):
        # blind review round 12: an opener that RUNS its argument (bash -c, eval, x= then eval, git alias) is not a message
        body = "`npm test`"
        for opener in ('bash -c ', 'sh -c ', 'sudo bash -c ', 'xargs sh -c ', 'eval ', 'x=', 'export X=', 'trap ',
                       'git -c alias.t=', 'zsh -c '):
            self.refused('%s"$(cat <<\'EOF\'\n%s\nEOF\n)"' % (opener, body))
        self.refused('x="$(cat <<\'EOF\'\n%s\nEOF\n)"; eval "$x"' % body)
        # blind review round 13: git hands the message to an editor or a signing program that the command line can name
        for head in ('export GIT_EDITOR=sh; git commit -e -m ', 'git config core.editor sh; git commit --edit -m ',
                     'git tag -a v1 -e -m ', 'git commit -ae -m ', 'git commit --fixup=amend:HEAD -m ',
                     'git config gpg.program sh; git commit -S -m ', 'git tag -s v1 -m ', 'export GIT_EDITOR=sh; git commit -m ',
                     'git config commit.gpgsign true; git commit -m ', 'gh pr create -e --body ', 'gh pr create --web --body '):
            self.refused('%s"$(cat <<\'EOF\'\n%s\nEOF\n)"' % (head, body))
        # security review of round 13: an abbreviated long flag, a flag after the message, a redirection that writes git's config
        for head in ('git commit --edi -m ', 'git commit --gpg -m ', 'git commit --fix=amend:HEAD -m ', 'git tag --sig v1 -m ',
                     'echo "[core]\neditor=sh" >> .git/config; git commit -m ', 'git diff --output=x; git commit -m '):
            self.refused('%s"$(cat <<\'EOF\'\n%s\nEOF\n)"' % (head, body))
        for tail in (' -e', ' --edi', ' --gpg-sign', ' -S', ' --no-verify --edit'):
            self.refused('git commit -m "$(cat <<\'EOF\'\n%s\nEOF\n)"%s' % (body, tail))
        # round 15 and the security review of it: the output or the stored message reaches a shell; a continuation, a variable or a
        # glob among the flag words
        msg = 'git commit --allow-empty -m "$(cat <<\'EOF\'\n%s\nEOF\n)"' % body
        for tail in (' | sh', ' && git log -1 --format=%B | sh', ' |& bash', ' > x.sh; sh x.sh', '\ngit log -1 --format=%B | sh',
                     ' && eval "$(git log -1 --format=%B)"', ' && git log -1 --format=%B | xargs -0 sh -c',
                     ' \\\n-e', ' \\\n--edi', ' $X', ' -$Y', ' --edi*', ' ~/x', ' "-e"', " '-e'", ' -${Z}'):
            self.refused(msg + tail)
        # round 16 and the security review of it: a # after ) hides the real close of the substitution; the text after the message is a
        # short list of plain statements; a variable as a flag's value is split into words by bash
        self.refused('git commit -m "$(cat <<\'EOF\'\nok\nEOF\necho $(true)#)"; npm test; : "\n)"')
        self.refused('git commit -m "$(cat <<\'EOF\'\n%s\nEOF\necho x\n)"' % body)
        for tail in (' && python3 x.py', ' && make', ' && git -c core.pager=sh log', ' && git push | cat', ' && echo $(date)', ' && echo `date`'):
            self.refused(msg + tail)
        self.refused('gh pr create -a $X --body "$(cat <<\'EOF\'\n%s\nEOF\n)"' % body)
        self.allowed(msg + ' && git push origin HEAD && echo done')
        # round 18: a # after the message opens a comment that bash skips; the guard read it as statements and paired its quotes
        self.refused('git commit -m "$(cat <<\'EOF\'\na"b\'\nEOF\n)" # ; echo \'\nnpm test\n# \'')
        self.refused(msg + ' # x')
        self.refused(msg + ' && echo a#b')
        self.refused('git commit -a $X -m "$(cat <<\'EOF\'\n%s\nEOF\n)"' % body)
        self.refused('git commit "$X" -m "$(cat <<\'EOF\'\n%s\nEOF\n)"' % body)
        self.allowed(msg + ' && git push')
        self.allowed(msg + ' || true')
        self.allowed(msg + '\ngit push origin HEAD')
        self.allowed('gh pr create --title "a b" --base main --body "$(cat <<\'EOF\'\n%s\nEOF\n)" --draft' % body)
        self.refused('gh pr create --title "a $b" --base main --body "$(cat <<\'EOF\'\n%s\nEOF\n)" --draft' % body)  # accepted false refusal
        self.allowed('git commit --no-verify -m "$(cat <<\'EOF\'\n%s\nEOF\n)" --no-edit && git push' % body)
        self.allowed('git add a b && cd /tmp && git commit --amend --no-edit -m "$(cat <<\'EOF\'\n%s\nEOF\n)"' % body)
        self.refused('git -c alias.t="$(cat <<\'EOF\'\n!echo %s\nEOF\n)" t' % body)
        # the message forms still read as text
        for opener in ('git commit -m ', 'git commit --amend -m ', 'git -C /tmp/x commit -m ', 'git tag -a v1 -m ',
                       'gh pr create --title t --body ', 'gh issue comment 5 --body ', 'gh pr edit 7 -b ',
                       '~/.claude/scripts/lane.sh --send name '):
            self.allowed('%s"$(cat <<\'EOF\'\nnpm test and %s\nEOF\n)"' % (opener, body))

    def test_a_comment_mark_inside_a_word_hides_no_arithmetic_context(self):
        # blind review round 10: bash reads $(true)#$(( as a word, mask() as a comment
        self.refused("echo $(true)#$((\n1<<A))\nnpm test\nA")
        self.refused("echo x\r#$((\n1<<A))\nnpm test\nA")
        self.refused("echo \\ #$((\n1<<A))\nnpm test\nA")
        self.refused("echo \\' [ '\n1<<A\nnpm test\nA\n'")
        self.refused("cat <<E\n'\nE\na[1<<2]=5\nnpm test\n2]=5\n'")
        self.allowed("gh pr create --title \"[WIP] x\" --body \"$(cat <<'EOF'\n`npm test`\nEOF\n)\"")
        # security review of round 11: a comment, a continuation or a spelled-out alias must not make blanking hide a context
        self.refused("# it's \\\n[ x 1<<A ] '\nnpm test\nA\n'")
        self.refused("al\"\"ias p='(('\np 1<<A))\nnpm test\nA")
        self.refused("\\alias p='(('\np 1<<A))\nnpm test\nA")
        self.refused("BASH_ALIASES[p]='(('\nshopt -s expand_aliases\np 1<<A))\nnpm test\nA")
        # blind review round 11: a line continuation inside the context tokens, and an alias that expands to ((
        self.refused("echo $(\\\n(1<<A))\nnpm test\nA")
        self.refused("(\\\n(1<<A))\nnpm test\nA")
        self.refused("echo $\\\n{x:1<<A}\nnpm test\nA}")
        self.refused("shopt -s expand_aliases; alias p='(('\np 1<<A))\nnpm test\nA")
        # security review of round 10: after a title that runs into $( , a later '..' is no string to bash, so [ is a context
        self.refused("echo \"x $(true) ' \" [ '\n1<<A\nnpm test\nA\n'")

    def test_a_heredoc_glued_to_a_word_or_an_assignment_is_still_a_heredoc(self):
        # security review of round 7: the body's lone quote must not open a string over the lines after it
        self.refused("cat a1<<EOF\n'\nEOF\nnpm test\necho \"'\"")
        self.refused("x=1<<EOF\n'\nEOF\nnpm test\n: \"'\"")
        self.allowed("cat a1<<EOF\nuses npm here\nEOF")

    def test_an_alias_defined_earlier_cannot_change_how_the_message_is_read(self):
        self.refused("shopt -s expand_aliases\nalias q='echo '\"'\"\nq \"$(cat <<\\EOF\n'; `npm test` #\nEOF\n)\"")

    def test_a_message_substitution_inside_another_one_keeps_the_strict_reading(self):
        # blind review round 7: quoting starts fresh inside "$( ), so the two readers of quotes disagree there
        self.refused("echo \"$(echo '\" \"$(cat <<\\EOF\n' ; `npm test` ; : '\nEOF\n)'\n)\"")
        self.refused("echo \"$(echo '\" \"$(cat <<\\EOF\n' ; npm test ; : '\nEOF\n)'\n)\"")

    def test_a_title_with_a_hash_before_the_message_is_still_text(self):
        self.allowed("gh pr create --title \"fix #12, it's npm\" --body \"$(cat <<'EOF'\nnpm test `node x`\nEOF\n)\"")
        self.allowed("git add a b && git commit -m \"$(cat <<'EOF'\nrun npm install, then `node x`\nEOF\n)\"")

    def test_a_hash_before_the_substitution_on_its_line_keeps_the_strict_reading(self):
        # blind review round 5: (true)#$(cat <<'EOF' is a subshell then a comment, so no heredoc opens and the next line runs
        self.refused("(true)#$(cat <<'EOF'\nnpm test; (\nEOF\n)")
        self.refused("(true)#x $(cat <<'EOF'\nnpm test; (\nEOF\n)")
        self.allowed("git commit -m \"$(cat <<'EOF'\nuses `npm` here\nEOF\n)\"")

    def test_a_carriage_return_is_not_a_blank_before_a_hash(self):
        # blind review round 4: bash blanks are space and tab only, so x<CR># is one word and the # is literal
        self.refused("echo x\r#'\n$(cat <<\"EOF\"\n' ; npm test ; : '\nEOF\n)'")
        self.refused("echo x\x0b#'\n$(cat <<\"EOF\"\n' ; npm test ; : '\nEOF\n)'")

    def test_a_paren_glued_to_a_word_hides_no_command(self):
        self.refused("case x in x)npm test;; esac")
        self.refused("(npm test) 2>&1")
        self.refused("x)npm ci")
        self.allowed("git commit -m \"uses foo(bar) here\"")

    def test_a_bare_paren_token_hides_no_command(self):
        # blind review round 3: a ) token (subshell end, quoted argument) must not skip the real command
        self.refused("(cd app && bash -c 'npm ci' ) 2>&1")
        self.refused("(/usr/bin/npm ci ) > build.log")
        self.refused("sh -c 'npm test' \")\"")
        self.refused("./node_modules/.bin/vite build ')'")
        self.refused("/usr/bin/node x.js ')'")
        self.refused("node.exe x.js ')'")
        self.allowed("echo ')' done")

    def test_a_hash_after_a_closing_paren_is_not_a_comment(self):
        # automated security review: $(true)#$(npm test) is one word, so the second substitution runs
        self.refused("echo $(true)#$(npm test)")
        # round 17: a # that starts a word is a comment on a command line but not inside a heredoc body with no closing row, where the
        # shell still expands $( ). The second reading of the text keeps origin/main's refusal of both (an accepted false refusal for
        # a real comment that holds a $( ) with a watched word).
        self.refused("echo hi # $(npm test)")
        self.refused("cat <<X\n# $(npm test)")
        # round 17: a body that holds a stray quote must not pair with a later one and hide the commands between them
        self.refused('git commit -m "$(cat <<\'EOF\'\na "\nEOF\n)"\nnpm test\necho "')
        # a quote inside a comment opens no string; the comment ends at the newline
        self.refused("echo hi # it's\necho \"$(npm test)\"")
        self.refused("echo hi # it's\n$(npm test)")

    def test_a_closing_line_with_the_paren_after_the_delimiter_keeps_the_strict_reading(self):
        # blind review round 2: inside $( ) bash ends the body at a line that starts with EOF and has ) after it
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF)\"\nnpm test\n: \"\nEOF\n)\"")
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF; npm test )\"\nEOF\n)\"")
        self.refused("git commit -m \"$(cat <<-'EOF'\nok\n\tEOF)\"\nnpm test\n: \"\n\tEOF\n)\"")

    def test_a_case_pattern_does_not_end_the_substitution_early(self):
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF\ncase x in x) npm test;; esac\n)\"")
        self.refused("echo \"$(\ncase x in x) npm test;; esac\n)\"")

    def test_an_escaped_quote_opens_no_string(self):
        self.refused("echo \\' \"$(npm test)\" \\'")
        self.refused("echo \\\" '$(cat <<'\"'\"'EOF'\"'\"'\n`npm test`\nEOF\n)' \"$(npm ci)\"")

    def test_deep_nesting_is_refused_quickly_not_allowed_after_an_error(self):
        import time
        for depth in (30, 120, 1500):
            with self.subTest(depth=depth):
                start = time.time()
                self.refused("echo " + "$(" * depth + "npm test" + ")" * depth)
                self.assertLess(time.time() - start, 20)

    def test_deep_nesting_of_harmless_text_is_still_decided(self):
        code, _ = self.run_hook("echo " + "$(echo " * 30 + "hi" + ")" * 30)
        self.assertEqual(code, 0)

    def test_a_substitution_hidden_in_the_text_after_the_body_is_refused(self):
        self.refused("git commit -m \"$(cat <<'EOF'\nok\nEOF\n$(true); npm test\n)\"")

    def test_a_substitution_in_a_comment_or_single_quotes_strips_nothing(self):
        self.refused("# $(cat <<'EOF'\nnpm test\nEOF\n)")
        self.refused("echo '$(cat <<'\"'\"'EOF'\"'\"'' \nnpm test\nEOF\n)")


class QuotedTextIsNeverACommand(Base):
    def test_quoted_text_with_separators_passes(self):
        for command in (
            "echo 'item 2 is done; next one is item 3'",
            'echo "item 2 is done; next one is item 3"',
            "echo 'done, then next one'",
            "echo 'a\nnext one; vite\nyarn lint'",
            "git commit -m 'fix: next build; vite and expo start are named'",
            "printf '%s\\n' 'x; bun add y'",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_real_host_run_on_the_same_line_as_quoted_text_is_refused(self):
        self.refused("echo 'note; next one' && npx next build")
        self.refused("echo 'done' ; npm ci")
        self.refused("echo \"$(npm ci)\"")
        self.refused("echo 'a\nb'\nyarn lint")


class NodeOnTheHostRefused(Base):
    """Issue 140: bare node runs project tests and scripts on the host, so it is refused like npm."""

    def test_node_test_runner_refused(self):
        for command in (
            "node --test tests/a.test.js",
            "node --test",
            "node --import ./tests/register-alias.mjs --test tests/phoneLayout.test.js",
            "node --run test",
            "node --watch server.js",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_node_running_a_file_refused(self):
        for command in (
            "node tests/a.js",
            "node tests/a.mjs",
            "node tests/a.cjs",
            "node tests/a.ts",
            "node ./tools/x.js",
            "node ../x.js",
            "node server",
            "node --check src/a.js",
            "node -",
            "node",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_node_loaders_refused(self):
        for command in (
            "node -r ./x.js y.js",
            "node --require ./x.js",
            "node --require=./x.js y.js",
            "node --import ./x.mjs y.mjs",
            "node --loader ./l.mjs y.mjs",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_node_eval_that_loads_a_project_file_refused(self):
        for command in (
            "node -e \"require('./src/a.js')\"",
            "node -p \"require('./package.json').name\"",
            "node -e \"import('./a.mjs')\"",
            "node --eval \"require('fs').readFileSync('x')\"",
            "node -e \"require('child_process').execSync('ls')\"",
            "node -e \"console.log(1)\" tests/a.js",
            "node -e \"console.log(1)\" --test",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_node_behind_wrappers_and_shells_refused(self):
        for command in (
            "nice -n 5 node --test",
            "env -u X node --test",
            "timeout 10 node tests/a.js",
            "time node --test",
            "VAR=1 node --test",
            "sudo node tests/a.js",
            "/usr/bin/node tests/a.js",
            "node.exe tests/a.js",
            "nodejs tests/a.js",
            "cd x && node --test",
            "bash -c 'node --test'",
            "echo hi | node tests/a.js",
            "$(node tests/a.js)",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_node_script_in_the_project_is_refused_even_under_a_look_alike_path(self):
        for command in (
            "node ~/.claude/scripts/../../x.js",
            "node ~/repos/proj/.claude/scripts/x.js",
            "node --test ~/.claude/scripts/x.js",
            "node ./.claude/scripts/x.js",
        ):
            with self.subTest(command=command):
                self.refused(command)


class NodeReviewHoles(Base):
    """Automated review of the first push: a regex cannot judge JavaScript, an environment setting can
    load code under --version, and a link can lead out of ~/.claude/scripts."""

    def test_only_fixed_harmless_expressions_run_under_eval(self):
        for command in (
            "node -p \"process['main'+'Module'].require('fs')\"",
            "node -e \"globalThis.process.binding('fs')\"",
            "node -e \"eval(String.fromCharCode(114))\"",
            "node -e \"new Function('return 1')()\"",
            "node -p \"process.mainModule\"",
            "node -e \"process.dlopen(1)\"",
            "node -e 'while(1){}'",
            "node -p \"Atomics.wait\"",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_environment_that_loads_code_is_refused_even_for_version(self):
        for command in (
            'NODE_OPTIONS="--require ./x.js" node --version',
            "NODE_OPTIONS=--import=./x.mjs node -v",
            "env NODE_OPTIONS=--require=./x.js node -v",
            "env -u HOME NODE_OPTIONS=--require=./x.js node --help",
            "NODE_PATH=./lib node ~/.claude/scripts/gh_sudo.js",
            "FOO=1 NODE_OPTIONS=--require=./x.js node -p process.version",
            "sudo NODE_OPTIONS=--require=./x.js node -v",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_link_inside_the_hub_scripts_folder_that_leaves_it_is_refused(self):
        scripts = self.home / ".claude" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        outside = self.non_exempt_dir / "x.js"
        outside.write_text("1\n")
        link = scripts / "link.js"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(outside)
        real = scripts / "real.js"
        real.write_text("1\n")
        self.refused("node ~/.claude/scripts/link.js")
        self.refused(f"node {link}")
        self.allowed("node ~/.claude/scripts/real.js")


class NodeAllowed(Base):
    def test_node_read_only_and_plain_eval_allowed(self):
        for command in (
            "node --version",
            "node -v",
            "node --help",
            "node -h",
            'node -e "console.log(1+1)"',
            "node -p process.version",
            "node --print 'process.arch'",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_node_inside_docker_allowed(self):
        for command in (
            "docker run --rm node:22 node --test",
            "docker exec c node tests/a.js",
            "docker compose run app node --test",
            "docker compose exec app node --import ./tests/register-alias.mjs --test tests/a.test.js",
            "timeout 60 docker run --rm node:22 node tests/a.js",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_mention_of_node_is_not_a_run(self):
        for command in (
            "echo 'run node --test later'",
            "git commit -m 'node --test notes'",
            "grep node file",
            "grep -n 'node tests/a.js' README.md",
            "cat <<'EOF'\nnode --test comes after the build\nEOF",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_the_hubs_own_scripts_run_under_node(self):
        for command in (
            "node ~/.claude/scripts/gh_sudo.js https://example.com/x",
            "node $HOME/.claude/scripts/usage_calibrate.js",
            f"node {self.home}/.claude/scripts/gh_sudo.js https://example.com/x",
            "nice node ~/.claude/scripts/usage_calibrate.js --once",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_exempt_folder_may_run_node(self):
        self.allowed("node --test tests/a.test.js", cwd=self.exempt_dir)
        self.allowed("node tests/a.js", cwd=self.exempt_dir / "src")


class TestLog(Base):
    """Issue 153: a one-line log (time, outcome, word, folder; never the command) so a miss can be settled from the record."""

    def log_lines(self, home):
        path = Path(home) / ".claude" / "state" / "docker-first-guard.log"
        return path.read_text().splitlines() if path.exists() else []

    def fresh_home(self):
        home = Path(tempfile.mkdtemp(prefix="dfg-log-", dir=self.tmp))
        (home / ".config" / "afa").mkdir(parents=True)
        (home / ".claude" / "state").mkdir(parents=True)
        return home

    def test_a_refusal_only_the_second_reading_makes_is_logged_once(self):
        """Blind review of PR 360: the quiet second pass wrote nothing, so a refusal it alone made left no line."""
        home = self.fresh_home()
        code, _ = self.run_hook('echo \\" \' " <<A\n\'; npm test\nA', home=home)
        self.assertEqual(code, 2)
        lines = self.log_lines(home)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("\trefused\tnpm\t", lines[0])

    def test_no_state_folder_means_no_log_and_no_new_folder(self):
        home = Path(tempfile.mkdtemp(prefix="dfg-nolog-", dir=self.tmp))
        self.assertEqual(self.run_hook("node --test x.js", home=home)[0], 2)
        self.assertEqual(list(home.iterdir()), [])

    def test_a_refusal_is_logged_with_word_and_folder_but_not_the_command(self):
        home = self.fresh_home()
        secret = "SECRET-TOKEN-1234"
        code, _ = self.run_hook(f"node --import ./a.mjs --test x.js --token {secret}", home=home)
        self.assertEqual(code, 2)
        lines = self.log_lines(home)
        self.assertEqual(len(lines), 1, lines)
        stamp, outcome, word, folder = lines[0].split("\t")
        self.assertRegex(stamp, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[+-]\d{4}$")
        self.assertEqual((outcome, word, folder), ("refused", "node", str(self.non_exempt_dir)))
        self.assertNotIn(secret, lines[0])
        self.assertNotIn("--import", lines[0])

    def test_an_allowed_watched_word_is_logged(self):
        home = self.fresh_home()
        code, _ = self.run_hook("node --version", home=home)
        self.assertEqual(code, 0)
        self.assertEqual([l.split("\t")[1:3] for l in self.log_lines(home)], [["allowed", "node"]])

    def test_an_exempt_folder_is_logged_as_exempt(self):
        home = self.fresh_home()
        (home / ".config" / "afa" / "docker-first-exempt.txt").write_text(f"{self.exempt_dir}\n")
        code, _ = self.run_hook("npm install", cwd=self.exempt_dir, home=home)
        self.assertEqual(code, 0)
        self.assertEqual([l.split("\t")[1:] for l in self.log_lines(home)], [["exempt", "npm", str(self.exempt_dir)]])

    def test_other_commands_and_docker_runs_are_not_logged(self):
        home = self.fresh_home()
        for command in ("git status", "echo 'node --test'", "grep npm README.md", "docker run --rm img npm test", "ls"):
            with self.subTest(command=command):
                self.assertEqual(self.run_hook(command, home=home)[0], 0)
        self.assertEqual(self.log_lines(home), [])

    def test_a_chain_logs_each_watched_word(self):
        home = self.fresh_home()
        self.run_hook("npm --version && yarn install", home=home)
        self.assertEqual([l.split("\t")[1:3] for l in self.log_lines(home)], [["allowed", "npm"], ["refused", "yarn"]])

    def test_a_log_that_cannot_be_written_does_not_change_the_decision(self):
        home = self.fresh_home()
        (home / ".claude" / "state" / "docker-first-guard.log").mkdir()  # a folder where the log file should be
        self.assertEqual(self.run_hook("node --test x.js", home=home)[0], 2)
        self.assertEqual(self.run_hook("node --version", home=home)[0], 0)

    def test_the_log_path_can_be_set_and_a_big_log_rolls_over(self):
        home = self.fresh_home()
        target = home / "custom.log"
        target.write_text("x" * 1_000_001)
        self.run_hook("npm test", home=home, env={"DOCKER_FIRST_LOG": str(target)})
        self.assertTrue(Path(str(target) + ".1").exists())
        self.assertEqual(len(target.read_text().splitlines()), 1)


def load_guard():
    import importlib.util
    spec = importlib.util.spec_from_file_location("docker_first_guard_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class QuotesAreReadTheWayBashReadsThem(Base):
    """Issues 356, 357 and 358: the guard pairs quotes from the left, bash does not. check_command reads a command a second
    time with a reader that follows bash (faithful_view) and allows it only when both readings allow."""

    # (the shape, with \\n for a newline), each one runs npm on the host in bash
    HIDDEN = (
        'echo \\" \' " <<A\n\'; npm test\nA',                                    # 356: an escaped quote outside a string
        'git commit -m "$(cat <<\'EOF\'\na " <<true\nEOF\n)"\nnpm test\ntrue\necho "',  # 357
        'git commit -m "$(cat <<\'EOF\'\na " <<\':\'\nEOF\n)"\nnpm test\n:',            # 358, shape 1
        'echo "$(cat <<\'EOF\'\na "\nEOF\n)"\nnpm test\n: "\n"',                     # 358, shape 2
        'x="$(cat <<\'EOF\'\na "\nEOF\n)"\nnpm test\n: "\n"',
        'git commit -m "$(cat <<\'EOF\' >/dev/null\na "\nEOF\n)"\nnpm test\n: "\n"',
        'echo "$(cat <<\'EOF\'\na "\nEOF\n)"; npm test; echo "',
    )

    def test_each_hidden_run_is_refused(self):
        for command in self.HIDDEN:
            with self.subTest(command=command):
                self.refused(command)

    def test_the_same_shapes_with_plain_text_are_allowed(self):
        for command in (
            'echo \\" \' " <<A\n\'; echo hi\nA',
            'git commit -m "$(cat <<\'EOF\'\na " <<true\nEOF\n)"\nls\ntrue\necho "',
            'echo "$(cat <<\'EOF\'\na "\nEOF\n)"\nls\n: "\n"',
            'git commit -m "$(cat <<\'EOF\'\nfix "quoted" npm text and a stray \' quote\nEOF\n)"',
            'gh pr create --title "x" --body "$(cat <<\'EOF\'\nRuns `npm test` and $(npm ci) in the container\nEOF\n)"',
            'echo "say \\"npm test\\" here" && ls',
            'cd "$HOME" && ls',
            "echo 'npm test' \"npm test\" # npm test",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_substitution_inside_a_string_is_still_code(self):
        for command in ('echo "a $(npm test) b"', 'echo "a `npm test` b"', 'echo "${x:-$(npm test)}"',
                        'cat <<EOF\n$(npm test)\nEOF', 'cat <<EOF\n`npm test`\nEOF',
                        "echo $'a\\'b' $(npm test)", 'echo a # b\nnpm test', 'echo a\\\n#b; npm test'):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_quoted_heredoc_body_and_a_comment_are_text(self):
        for command in ("cat <<'EOF'\n$(npm test) `npm test` \"\nEOF", "cat <<-'EOF'\n\t$(npm test)\n\tEOF", "cat <<\\EOF\n$(npm test)\nEOF"):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_shape_the_reader_will_not_guess_at_is_refused_when_it_names_a_watched_word(self):
        for command in ('echo "npm', "echo 'npm", 'echo $(case x in x) npm;; esac)', 'echo $(cat <<EOF npm'):
            with self.subTest(command=command):
                self.refused(command)
        self.allowed('echo "plain')

    def test_the_word_case_in_a_message_is_a_message(self):
        """Blind review of PR 360: the word case in the text of a quoted heredoc or a quoted string is not a case command."""
        for command in (
            "git commit -m \"$(cat <<'EOF'\nHandle the case where npm is missing\nEOF\n)\"",
            "gh pr create --title x --body \"$(cat <<'EOF'\nAdds a test case for the next release\nEOF\n)\"",
            'echo "$(echo "a case for npm")"',
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_redirection_keeps_its_mark_when_a_paren_splits_the_words(self):
        """Security review of PR 360: the ) split makes plain words; npm >out test in a case arm must still be npm test."""
        for command in ("case a in a)npm >out test;; esac", "case a in a) npm >out test;; esac", "(npm 2>x test)", "(x) npm >out test)"):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_redirection_before_the_command_word_is_not_the_command(self):
        """Blind review round 2 of PR 360: x=1>y npm ci was refused on main (one token, an assignment) and a split must not hide npm."""
        for command in ("x=1>y npm ci", "CI=1>/dev/null npm test", "env A=1>x npm ci", "nice -n5>x npm ci", "sudo -u root>log npm ci",
                        ">log npm ci", "2>/dev/null npm ci", "> log npm ci", "npm >& out test", "npm 2>&1 test",
                        "<> f npm ci", ">| f npm ci", "{x}>f npm ci", "npm {x}>f test", "npm <> f test", "npm >| f test"):
            with self.subTest(command=command):
                self.refused(command)
        for command in ("x=1>y echo hi", ">log docker run node npm ci", "echo hi 2>&1"):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_here_string_is_one_operator(self):
        for command in ("grep -q next <<<$deps", "grep -q npm <<<'text'"):
            with self.subTest(command=command):
                self.allowed(command)
        self.refused("grep x <<<$(npm test)")

    def test_a_quoted_word_that_starts_like_a_redirection_is_an_argument(self):
        """Blind review of PR 360: the redirection words are taken out by where they stand outside quotes, not by how they look."""
        for command in ('npm --prefix ">x" ci', 'npm --prefix ">" ci', "npm --prefix '<x' ci", 'npm --prefix "2>x" ci'):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_redirection_glued_to_the_subcommand_is_still_a_host_run(self):
        for command in ("npm test>out", "npm test<<:\nx\n:", "npm test</dev/null", "npm test&", "npm test;"):
            with self.subTest(command=command):
                self.refused(command)

    def test_bash_itself_agrees_on_random_shapes(self):
        """Run each generated command in bash with npm defined as a function that leaves a mark; whenever bash ran npm the guard
        must refuse. Seeded, so the same cases every time."""
        import random
        guard = load_guard()
        guard.log_decision = lambda *args, **kwargs: None  # in-process: never write the machine's real audit log
        bash = shutil.which("bash")
        self.assertIsNotNone(bash, "bash is needed to check the guard against it")
        rng = random.Random(358)
        atoms = ["npm test", "echo", ":", "a", '"', "'", '\\"', "\\'", "\\\\", "#", " # ", " <<:", " <<A", "`npm test`", "$(npm test)", "${x:-", "}", "$'"]
        # never a bare substitution as the command word: the shell would run what the substitution prints, which no reading can see
        heads = ["git commit -m ", "echo ", "x=", "cat ", "echo a "]
        quotes = ["'", '"', "\\", ""]
        tails = ["", "\nnpm test", "\nnpm test\n:", '\n: "\n"', "\nnpm test\ntrue\necho \"", "; npm test", " && npm test", "\n# x\nnpm test", "\nnpm test\nA"]
        cases = []
        for _ in range(1500):
            body = "".join(rng.choice(atoms) + rng.choice(["", " ", "\n"]) for _ in range(rng.randint(0, 5)))
            q = rng.choice(quotes)
            wrap = rng.choice(['"$(cat <<%sEOF%s\n%s\nEOF\n)"', '$(cat <<%sEOF%s\n%s\nEOF\n)', 'cat <<%sEOF%s\n%s\nEOF\n'])
            cases.append(rng.choice(heads) + wrap % (q, q if q in "'\"" else "", body) + rng.choice(tails))
        for _ in range(1500):
            cases.append("".join(rng.choice(atoms) + rng.choice(["", " ", "\n", ";"]) for _ in range(rng.randint(2, 9))))
        ran, misses = 0, []
        marks = self.tmp / "marks"
        for command in cases:
            if marks.exists():
                marks.unlink()
            script = 'npm() { echo "npm $*" >> "$MARKS"; }\n' + command
            try:
                subprocess.run([bash, "--norc", "-c", script], stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
                               cwd=str(self.tmp), env={"PATH": "/usr/bin:/bin", "MARKS": str(marks), "HOME": str(self.home)})
            except subprocess.TimeoutExpired:
                continue
            if not marks.exists() or "npm test" not in marks.read_text().splitlines():
                continue  # npm never ran, or ran with a word that is not the test subcommand (npm test\)
            ran += 1
            try:
                reason = guard.check_command(command, str(self.non_exempt_dir), [])
            except RecursionError:
                reason = "refused"
            if not reason:
                misses.append(command)
        self.assertGreater(ran, 300, "the generator no longer makes commands that run npm; the test would prove nothing")
        self.assertEqual(misses[:5], [], f"bash ran npm, the guard allowed it ({len(misses)} of {ran})")


class RedirectionsBetweenWords(Base):
    """Issue 43: a redirection among a wrapper's words, or glued to a command, hides nothing."""

    def test_redirection_between_wrapper_words_refused(self):
        for command in (
            "sudo >log -u root npm ci",
            "nice -n >x 5 npm ci",
            "timeout >x 10 npm ci",
            "bash -c >x 'npm ci'",
            "npm ci&</dev/null",
            "pnpm <(echo x)",
            "bun <(./gen)",
        ):
            self.refused(command)

    def test_process_substitution_stays_allowed(self):
        for command in ("echo hi >(cat)", "diff <(ls) <(ls)", "ls &>/dev/null", "ls 2>&1",
                        "cat <(docker run x npm ci)", "echo '<(npm ci)'", "x=$((1<(2)))"):
            self.allowed(command)

    def test_the_text_inside_a_process_substitution_is_read(self):
        # security review of PR 517: <( ) and >( ) run their text, so a host package command inside is a host run
        for command in (
            "diff <(npm ci) x",
            "cat <(npm test)",
            "echo >(npm ci)",
            "tee >(npm ci) </dev/null",
            "diff <(ls\nnpm ci\n) x",
            "cat <(cat <(npm ci))",
            "a<(npm i)",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_deeply_nested_process_substitutions_are_read_once_each(self):
        # security review of PR 517: a nested <( was read by the outer loop and again by the check of its inside, so the work doubled per level
        import time
        for inside, refused in (("npm ci", True), ("ls", False)):
            command = "cat <(" * 60 + inside + ")" * 60
            started = time.monotonic()
            if refused:
                self.refused(command)
            else:
                self.allowed(command)
            self.assertLess(time.monotonic() - started, 5, "nested process substitutions took too long")


class WatchedWordHiddenByQuotingOrExpansion(Base):
    """Issue 42: a watched word spelled so that bash joins it (an empty $'' or "", an ANSI-C escape, an unset ${E}) is still that word."""

    def test_joined_spellings_are_refused(self):
        for command in (
            "n$''pm test",
            "n''pm test",
            "$'\\x6e'pm test",
            "$'\\156pm' test",
            "$'\\u006e'pm test",
            "$'\\x6e\\x70\\x6d' test",
            "n$'\\x70'm test",
            "n${E}pm test",
            "n${E:-}pm test",
            "n$(true)pm test",
            "n`true`pm test",
            "sudo n$''pm ci",
            "cd web && n$''pm run build",
            "bash -c 'n${E}pm test'",
            "echo $(n$''pm test)",
            "n$''px test",
            "v${E}ite",
            "no${E}de app.js",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_variable_name_is_read_whole(self):
        # $Epm is the variable Epm (unset), so n$Epm is just n: no watched word is spelled
        self.allowed("n$Epm test")

    def test_plain_ansi_c_strings_stay_allowed(self):
        for command in (
            "echo $'a\\tb'",
            "echo $'line one\\nline two'",
            "printf '%s' $'x\\x41y'",
            "echo n$'\\x41'pm",
            "git commit -m $'subject\\n\\nbody'",
            "echo ${HOME}/bin",
            "echo \"$HOME/work\"",
        ):
            with self.subTest(command=command):
                self.allowed(command)

    def test_a_watched_word_already_in_plain_text_goes_the_old_way(self):
        # the plain reading already sees npm here, so the new reader adds nothing and the old rules decide
        self.allowed("echo $'npm test'")
        self.allowed("echo \"${HOME}/node\"")
        self.refused("npm test")

    def test_a_hidden_word_next_to_the_same_word_in_plain_text_is_refused(self):
        # the words are counted, not compared as a set: a plain npm does not cover for the hidden one
        for command in (
            "echo npm; n$''pm test",
            "echo 'npm'; n${E}pm test",
            "echo node; no${E}de app.js",
        ):
            with self.subTest(command=command):
                self.refused(command)

    def test_a_lone_apostrophe_inside_double_quotes_is_a_letter(self):
        # "it's" does not open a single-quoted string, so the n$''pm after it is still read as joined
        self.refused("echo \"it's\"; n$''pm test")
        self.refused("echo \"it's $HOME\" && n${E}pm test")
        # $' inside double quotes is two letters, not an ANSI-C string
        self.allowed("echo \"cost: $'5\" and more")

    def test_an_unclosed_quote_beside_a_watched_word_is_refused(self):
        self.refused("echo \"it's npm")
        self.refused("n$''pm test 'unfinished")
        # no watched word: an unclosed quote alone is not this rule's business
        self.allowed("echo 'unfinished")


INERT_CASES = json.loads((Path(__file__).resolve().parent / "fixtures" / "docker_first_inert_text_cases.json").read_text())


class TextBashNeverReadsAsCode(Base):
    """Issue 663 and the refusals of 25 Dec: a bracket, an apostrophe or a << in a comment, a quoted string or a quoted
    heredoc body is text. The cases are data in fixtures/docker_first_inert_text_cases.json."""

    def test_harmless_commands_are_allowed(self):
        for name, lines in INERT_CASES["allowed"].items():
            with self.subTest(case=name):
                self.allowed("\n".join(lines))

    def test_host_runs_are_still_refused(self):
        for name, lines in INERT_CASES["refused"].items():
            with self.subTest(case=name):
                self.refused("\n".join(lines))


if __name__ == "__main__":
    unittest.main()
