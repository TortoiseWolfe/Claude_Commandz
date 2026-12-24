"""value-stop-guard.py: a secret setting is not fetched bare (rule C), a value does not go out (rule D), and a check that
cannot be made refuses. Every value is made up while the test runs; no command here is ever run."""
import importlib.util
import json
import os
import secrets
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "value-stop-guard.py"
SCRIPTS = HOOK.parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
spec = importlib.util.spec_from_file_location("value_stop_guard", HOOK)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
import test_settings_shapes as shapes  # noqa: E402

P = "pass" + "word"
E = "\nEOF"

PRINTS_A_SECRET = f"""php occ config:system:get db{P}
sudo -u www-data php /var/www/html/occ config:app:get mail smtp{P}
docker exec -u 33 nc php occ config:system:get db{P}
ssh host "docker exec nc php occ config:system:get secret"
ssh host docker exec nc php occ config:system:get secret
bash -c 'cd /x && occ config:system:get db{P}'
wp option get smtp_{P}
docker exec wp wp config get DB_PASSWORD --allow-root
drush cget smtp.settings smtp_{P}
printenv DB_PASSWORD
echo $API_KEY
echo "${{API_KEY}}"
echo "key=$API_KEY" | base64
echo "it's $API_KEY"
printf '%s' "$API_KEY"
git config --get remote.token
redis-cli CONFIG GET require{P[:4]}
kubectl get secret db -o yaml
kubectl get secret db -o jsonpath='{{.data.{P}}}' | base64 -d
aws secretsmanager get-secret-value --secret-id x
gcloud secrets versions access latest --secret=x
vault kv get secret/x
op read op://a/b/c
pass show mail/x
gh auth token
jq -r .token auth.txt
curl -s https://x/y | jq -r '.data.api_key'
cat /run/secrets/db
docker exec db cat /run/secrets/db
heroku config:get API_KEY -a x
python3 -c 'import os; print(os.environ["API_KEY"])'
node -e 'console.log(process.env.API_KEY)'
php -r 'echo getenv("DB_PASSWORD");'
mysql -N -e "select option_value from wp_options where option_name='smtp_{P}'"
psql -c "select {P} from users limit 1"
X=$(occ config:system:get db{P}); echo $X
X=$(printenv API_KEY); Y=$X; echo "$Y"
echo $(printenv API_KEY)
echo "a `printenv API_KEY`"
base64 <<< "$API_KEY"
occ config:system:get db{P} | cat
occ config:system:get db{P} 2>&1 | head -1""".split("\n") + [
    'PASS=$(cat /tmp/x); echo $PASS', 'pass=0; pass=$(grep DB .env); echo $pass', 'key=$(jq -r .token a.json); echo $key',
    'for key in $(cat f); do echo $key; done', 'for key in $API_KEY; do echo $key; done', 'read key <<< "$API_KEY"; echo $key',
    "bash -c 'echo $(printenv API_KEY)'", 'bash -c "echo $(printenv API_KEY)"', 'PW=$(find . -name x -exec cat {} \\;); echo $PW',
    'API_KEY=$(ls); echo $API_KEY', "cat <<'A' <<'B'\nx\nA\ny\nB\necho $API_KEY"]

SCRIPT_THAT_PRINTS_ONE = [
    "python3 - <<'EOF'\nimport os\nprint(os.environ['API_KEY'])" + E, "python3 - <<'EOF'\nimport os\nk = os.environ['API_KEY']\nprint(k)" + E,
    "bash <<'EOF'\nprintenv API_KEY" + E, "ssh h <<'EOF'\nocc config:system:get db" + P + E, "ssh h bash -s <<'EOF'\necho $API_KEY" + E,
    "docker exec -i x sh <<EOF\nprintenv API_KEY" + E, "cat <<EOF\nkey $API_KEY" + E, "cat <<EOF\nkey $(printenv API_KEY)" + E,
    "psql -t <<'EOF'\nselect " + P + " from users limit 1;" + E, "node <<'EOF'\nconsole.log(process.env.API_KEY)" + E,
    "cat <<'EOF' | bash\nprintenv API_KEY" + E, "docker exec -i db mysql <<'EOF'\nselect " + P + " from users;" + E]

HARMLESS = f"""php occ config:system:get version
occ config:system:get loglevel
wp option get blogname
printenv HOME
echo $HOME
echo "${{#API_KEY}}"
[ -n "$API_KEY" ] && echo set
test -n "$API_KEY" && echo yes
X=$(occ config:system:get db{P}); mysql -u a --defaults-file=/x -e 'select 1'
X=$(occ config:system:get db{P}); test -n "$X" && echo set
curl -H "Authorization: Bearer $API_KEY" https://x
echo "$API_KEY" | docker login --password-stdin -u x
occ config:system:get db{P} | wc -c
occ config:system:get db{P} > /dev/null
printenv API_KEY | sha256sum
git commit -m "printenv API_KEY is refused; echo \\$API_KEY too"
git config --get user.name
git config user.email
kubectl get secret
kubectl get secrets -o name
jq -r .name x.json
jq '.token | length' x.json
python3 -c 'import os; print(bool(os.environ.get("API_KEY")))'
python3 -c 'import os; print("API_KEY" in os.environ)'
python3 -c 'import os; print(len(os.environ["API_KEY"]))'
psql -c "select count({P}) from users"
psql -c "select name from users where kind='token'"
gh issue comment 1 --body 'run printenv API_KEY'
grep -rn 'echo $API_KEY' src
echo 'use $API_KEY in the script'
gh pr view 1 --json title
echo "TOKEN is unset"
for t in a b; do echo $t; done
pytest tests/test_token.py""".split("\n") + [
    'pass=0; pass=$((pass+1)); echo "$pass bite"', 'for key in a b; do echo $key; done', 'IFS=: read key n <<< "$k"; echo $key',
    'PW=$(find /x -name y | head -1); echo $PW', 'echo $PWD/x', 'docker exec x sh -c "echo $(date)"',
    "gh pr create --body \"$(cat <<'EOF'\nuse `printenv API_KEY` and $API_KEY\nEOF\n)\"", "cat <<'A' > f <<'B'\necho $API_KEY\nA\n$API_KEY\nB\necho hi",
    "cat <<'EOF'\nkey $API_KEY $(printenv API_KEY)" + E, "python3 - <<'EOF'\ns='R=$(printenv API_KEY); echo $R'\nopen('x','w').write(s)" + E,
    "cat > run.sh <<'EOF'\nprintenv API_KEY" + E, "python3 - <<'EOF'\nimport os\nprint(len(os.environ['API_KEY']))" + E,
    "sed -i 's/select vault.update_secret(1) from x/y/' q.sql"]


def made_up(n=16):
    while True:
        v = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))
        if any(c.isdigit() for c in v[1:-1]) and any(c.isupper() for c in v) and any(c.islower() for c in v):
            return v


def run(payload, env=None):
    r = subprocess.run([sys.executable, str(HOOK)], input=payload if isinstance(payload, str) else json.dumps(payload), capture_output=True, text=True,
                       timeout=30, env={**os.environ, **(env or {})})
    return r.returncode, r.stdout + r.stderr


class RuleC(unittest.TestCase):
    def test_a_command_that_prints_one_secret_setting(self):
        for c in PRINTS_A_SECRET + SCRIPT_THAT_PRINTS_ONE:
            with self.subTest(c):
                self.assertTrue(g.fetched(c))

    def test_a_command_that_does_not(self):
        for c in HARMLESS:
            with self.subTest(c):
                self.assertIsNone(g.fetched(c))

    def test_an_arrow_in_quotes_is_no_file(self):
        for command in ('echo "=> $API_KEY"', "echo \"-> ${DB_PASSWORD}\"", 'printf "%s >> x" "$API_KEY"', 'echo $API_KEY \\> x', 'echo $API_KEY > "/dev/tty"', "echo $API_KEY > /dev/fd/1", "echo $API_KEY > /proc/self/fd/1"):
            with self.subTest(command=command):
                self.assertIsNotNone(g.judge({"tool_name": "Bash", "tool_input": {"command": command}}))
        for command in ('echo "=> $API_KEY" > out.txt', 'echo "$API_KEY" >"my file"', 'echo "$API_KEY" >> a.env', 'echo "$API_KEY" > /dev/null'):
            with self.subTest(command=command):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": command}}))

    def test_a_program_it_does_not_know_shows_what_it_reads(self):
        read = "occ config:system:get dbpassword | "
        for tail in ("newtool", "ts", "perl -pe 1", "bat", "env cat", "sudo cat", "sudo -u www cat", "timeout 5 cat", "sh -c cat", "bash -c 'cat; wc -c'", "docker exec -i box cat", "docker exec -i box newtool",
                     "tee out.txt", "grep -o .", "grep x", "wc -c | newtool", "xargs echo", "openssl enc -base64"):
            shown = tail != "wc -c | newtool"
            with self.subTest(tail=tail):
                (self.assertIsNotNone if shown else self.assertIsNone)(g.judge({"tool_name": "Bash", "tool_input": {"command": read + tail}}))
        for tail in ("wc -c", "sha256sum", "env wc -c", "sudo wc -c", "sudo -u www wc -c", "timeout 5 sha256sum", "sh -c 'wc -c'", "grep -c .", "grep -q x", "docker login -u bot --password-stdin r.example", "gh secret set DB",
                     "docker exec -i box mysql -u root", "cat > /tmp/x", "newtool > /tmp/x"):
            with self.subTest(tail=tail):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": read + tail}}))

    def test_the_screen_under_another_name(self):
        for to in (">  /dev/tty", ">\t/dev/stderr", "> /dev/pts/3", "> /dev//tty", "> out.txt > /dev/tty", "> >(cat)", ">&2", "1>/dev/stdout", "2>/dev/null", "> /proc/self/fd/1", ">" + " " * 3000 + "/dev/tty"):
            with self.subTest(to=to[:30]):
                self.assertIsNotNone(g.judge({"tool_name": "Bash", "tool_input": {"command": "echo $API_KEY " + to}}))
        for to in (">  out.txt", "> /dev/null 2>&1", "2>&1 >out.txt", ">| out.txt", "1> out.txt"):
            with self.subTest(to=to):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": "echo $API_KEY " + to}}))

    def test_a_box_named_like_a_quiet_program(self):
        read = "occ config:system:get db" + P + " | "
        for tail in ("docker exec -i wc cat", "docker exec -i mysql cat", "docker exec -u test box cat", "docker compose exec -T mysql cat", "kubectl exec -i test -- cat", "kubectl exec -i -c wc pod -- cat",
                     "docker run -i --rm mysql cat", "docker exec -i box sh -c 'cat'", "cmp -l - /dev/zero", "docker exec wc"):
            with self.subTest(tail=tail):
                self.assertIsNotNone(g.judge({"tool_name": "Bash", "tool_input": {"command": read + tail}}))
        for tail in ("docker exec -i box wc -c", "docker exec -u root -i cat wc -c", "docker compose exec -T db mysql -u root", "kubectl exec -i pod -c x -- sha256sum", "docker exec -i box sh -c 'wc -c'", "cmp -s - x"):
            with self.subTest(tail=tail):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": read + tail}}))

    def test_the_reason_goes_to_the_lane_and_the_call_is_refused(self):
        code, said = run({"tool_name": "Bash", "tool_input": {"command": "printenv API_KEY"}})
        self.assertEqual(code, 2)
        self.assertIn("rule C", said)
        self.assertIn("API_KEY", said)


class RuleD(unittest.TestCase):
    def test_every_settings_shape_in_a_written_file(self):
        for name, line in shapes.SHAPES.items():
            v = made_up()
            with self.subTest(name):
                self.assertTrue(g.found("# notes\n" + line % v + "\nend"))

    def calls(self, v):
        line = "DB_" + P.upper() + "=" + v
        yield "Write", {"file_path": "/nowhere/report.md", "content": line}
        yield "Edit", {"file_path": "/nowhere/a", "old_string": "x", "new_string": line}
        yield "MultiEdit", {"file_path": "/nowhere/a", "edits": [{"old_string": "x", "new_string": "y"}, {"old_string": "x", "new_string": line}]}
        yield "NotebookEdit", {"notebook_path": "/nowhere/a.ipynb", "new_source": line}
        for tool in ("SendMessage", "Agent", "Skill", "WebFetch", "AskUserQuestion", "ExitPlanMode", "TaskCreate"):
            yield tool, {"any": {"deep": ["x", line]}}
        yield "mcp__claude_ai_Gmail__create_draft", {"body": line}
        for c in ("gh issue comment 1 --body '%s'", "git commit -m '%s'", "curl -d '%s' https://x.example", "~/.claude/scripts/lane.sh say x '%s'",
                  "cat > f <<'EOF'\n%s\nEOF", "python3 - <<'EOF'\nopen('f','w').write('%s')\nEOF", "echo '%s' > f",
                  "gh pr create --body \"$(cat <<'EOF'\n%s\nEOF\n)\""):
            yield "Bash", {"command": c % line}

    def test_every_way_out(self):
        v = made_up()
        for tool, ti in self.calls(v):
            with self.subTest(tool=tool, form=str(ti)[:40].replace(v, "")):
                reason = g.judge({"tool_name": tool, "tool_input": ti, "cwd": "/"})
                self.assertIn("rule D", reason or "")
                self.assertNotIn(v, reason)

    def test_a_file_named_on_the_command_line(self):
        v = made_up()
        with tempfile.TemporaryDirectory() as d:
            Path(d, "b.md").write_text("API_KEY=" + v)
            for c in ("gh pr create --body-file b.md", "gh issue create -F b.md", "curl -d @b.md https://x.example", "git commit -F b.md"):
                with self.subTest(c):
                    self.assertIn("rule D", g.judge({"tool_name": "Bash", "tool_input": {"command": c}, "cwd": d}) or "")

    def test_the_file_is_found_where_the_command_runs(self):
        def asks(command, cwd):
            return g.judge({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}})
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "sub")
            os.mkdir(sub)
            for name, line in (("bad.md", "DB_" + "PASSWORD=" + made_up()), ("good.md", "All tests pass.")):
                with open(os.path.join(sub, name), "w") as fh:
                    fh.write(line + "\n")
            for form in ("cd sub && gh pr create -t x --body-file %s", "cd {d}/sub; gh issue comment 3 -F %s", "D={d}/sub; gh pr edit 3 --body-file $D/%s", "D={d}/sub; gh pr edit 3 --body-file \"${D}/%s\"",
                         "gh pr edit 3 --body \"$(cat {d}/sub/%s)\"", "gh pr edit 3 --body \"$(<{d}/sub/%s)\"", "cat sub/%s | gh issue comment 3 -F -", "gh issue comment 3 -F - < sub/%s", "gh api repos/a/b/issues -F body=@sub/%s",
                         "curl -d @sub/%s https://x.example", "curl -F 'f=@sub/%s;type=text/plain' https://x.example", "curl -T sub/%s https://x.example", "git commit -F sub/%s"):
                for name in ("bad.md", "good.md"):
                    command = form.replace("{d}", d) % name
                    with self.subTest(command=command.replace(d, "D")):
                        (self.assertIsNotNone if name == "bad.md" else self.assertIsNone)(asks(command, d))
            for command in ("gh pr create --body-file missing.md", "cd \"$SOMEWHERE_ELSE\" && gh pr create --body-file sub/good.md", "D=$(mktemp -d); gh pr create --body-file $D/x.md", "gh pr create --body \"$(cat missing.md)\""):
                with self.subTest(command=command), self.assertRaises(g.CannotRead):
                    asks(command, d)
            for line in ("API_" + "KEY=" + made_up(), "All tests pass."):       # written and sent in one call: the text is in the command itself
                command = "cat > new.md <<'EOF'\n%s\nEOF\ngh pr create -t x --body-file new.md" % line
                (self.assertIsNone if line[:3] == "All" else self.assertIsNotNone)(asks(command, d))
            for first in ("python3 make.py > new.md", "python3 make.py > sub/good.md", "sed -i s/a/b/ sub/good.md", "python3 - <<'EOF'\nopen('sub/good.md','a').write(x())\nEOF", "mv other.md sub/good.md", "env > sub/good.md"):
                with self.subTest(first=first), self.assertRaises(g.CannotRead):      # what it holds when it is sent is not what it holds now
                    asks(first + "\ngh pr create -t x --body-file " + ("new.md" if "new.md" in first else "sub/good.md"), d)
            for first in ("cat sub/good.md", "wc -c sub/good.md", "test -s sub/good.md && echo ok", "grep -c x sub/good.md", "ls -la sub/good.md; git add sub/good.md", "echo sending sub/good.md"):
                with self.subTest(first=first):
                    self.assertIsNone(asks(first + "\ngh pr create -t x --body-file sub/good.md", d))
            for command in ("gh api repos/a/b -F per_page=5 -f state=open", "gh repo create x -d 'A small tool'", "gh pr create -d -t x -b y", "git tag -d v1", "curl -d a=b https://x.example", "echo hi | gh issue comment 3 -F -",
                            "gh pr create -t 'a < b' -b 'x <y>'", "gh pr view 3 --json body | head -5"):
                with self.subTest(command=command):
                    self.assertIsNone(asks(command, d))

    def test_a_file_is_made_here_only_when_all_of_it_is_here(self):
        def asks(command, cwd):
            return g.judge({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}})
        text, send = "<<'EOF'\nAll tests pass.\nEOF\n", "gh pr create -t x --body-file "
        with tempfile.TemporaryDirectory() as d:
            Path(d, "bad.md").write_text("DB_" + "PASSWORD=" + made_up() + "\n")
            Path(d, "good.md").write_text("fine\n")
            for command in ("cat >> bad.md " + text + send + "bad.md", "tee -a bad.md " + text + send + "bad.md", "D=.; cat >> $D/bad.md " + text + send + "$D/bad.md",
                            send + "\"$(cat good.md bad.md)\"", "gh pr comment 3 --body \"$(head -n 3 bad.md)\"", "gh pr comment 3 --body \"$(grep -v x bad.md)\"", "gh pr comment 3 --body \"$(sed -n 1,3p bad.md)\"",
                            "gh pr comment 3 --body \"$(sort < bad.md)\"", "F=good.md; F=bad.md; " + send + "$F", "F=bad.md; " + send + "$F; F=good.md"):
                with self.subTest(command=command):
                    try:
                        self.assertIn("rule D", asks(command, d) or "")
                    except g.CannotRead:
                        self.assertIn("--body-file \"$(", command)
            for command in ("cat > new.md " + text + "env >> new.md\n" + send + "new.md", "cat > new.md " + text + "python3 fill.py new.md\n" + send + "new.md", "cat bad.md - > new.md " + text + send + "new.md",
                            "env | cat - > new.md " + text + send + "new.md", "cat < bad.md > new.md " + text + send + "new.md", "F=good.md; env > $F; " + send + "good.md", "env > \"$F\"; " + send + "good.md",
                            "env | tee $F; " + send + "good.md", "cp x $F; " + send + "good.md", send + "$F; F=good.md", "for f in a b; do " + send + "$f; done",
                            "gh pr comment 3 --body \"$(head -5 gone.md)\"", "gh pr comment 3 --body \"$(cat $F)\"", "gh pr comment 3 --body \"$(cd $F; cat good.md)\"", "gh pr comment 3 --body \"$(env > good.md; cat good.md)\"",
                            "env > good.md; gh pr comment 3 --body \"$(tail -3 good.md)\"", "F=$(mktemp); cat > $F " + text + send + "good.md\n" + send + "$G"):
                with self.subTest(command=command), self.assertRaises(g.CannotRead):
                    asks(command, d)
            for command in ("cat > new.md " + text + send + "new.md", "cat > new.md " + text + "cat >> new.md " + text + "wc -c new.md\n" + send + "new.md", "D=" + d + "; cat > $D/new.md " + text + send + "$D/new.md",
                            "tee new.md " + text + send + "new.md", "cat >> good.md " + text + send + "good.md", "cat > \"new.md\" " + text + send + "new.md 2>&1 | tail -1", "env > other.md; " + send + "good.md",
                            "gh pr comment 3 --body \"$(head -n 3 good.md)\"", "gh pr comment 3 --body \"$(grep -c fine good.md)\"", "gh pr comment 3 --body \"$(sed -n 1,3p good.md | cut -d , -f 1)\"",
                            "gh pr comment 3 --body \"$(cd " + d + " && cat good.md)\"", "gh pr comment 3 --body \"$(git log --oneline | head -3)\""):
                with self.subTest(command=command):
                    self.assertIsNone(asks(command, d))

    def test_a_line_that_was_there_before(self):
        line = "API_KEY=" + made_up()
        self.assertIsNone(g.judge({"tool_name": "Edit", "tool_input": {"old_string": line + "\na", "new_string": line + "\nb"}}))
        self.assertTrue(g.judge({"tool_name": "Edit", "tool_input": {"old_string": "a", "new_string": line}}))

    def test_words_paths_code_and_placeholders_go_out(self):
        U = P.upper()
        for text in (P + ": ${DB_" + U + "}", U + "=<your " + P + ">", P + " = {" + P + "}", "PASS: 12 of 12 tests", "PASS=0", "token = get_token()",
                     "const secret = randomBytes(16).toString('hex')", "key = hashlib.sha256(name.encode()).hexdigest()", "PW=/home/x/node_modules/playwright-core",
                     "postgres://user:" + P + "@db/app", "The " + P + " is in the vault", U + "=%s", "secrets: inherit", "token: string",
                     "API_KEY=<redacted:field API_KEY>", "the " + P + " field: DB_" + U):
            with self.subTest(text):
                self.assertEqual(g.found(text), [])

    def test_a_tool_that_only_reads_is_left_alone(self):
        self.assertIsNone(g.judge({"tool_name": "mcp__x__search_mail", "tool_input": {"q": "API_KEY=" + made_up()}}))


class FailsClosed(unittest.TestCase):
    def test_a_lane_does_not_switch_the_filter_off(self):
        off = "~/.claude/state/shell-scrub-off"
        for command in ("touch " + off, "touch /home/x/.claude/state/shell-scrub-off", ": > " + off, "echo x >> " + off, "echo off >|" + off, "cd ~/.claude/state && touch shell-scrub-off",
                        "cp /dev/null " + off, "ln -s /etc/hosts " + off, "date | tee " + off, "if true; then touch %s; fi" % off, "bash -c 'touch %s'" % off, "mkdir -p " + off,
                        "python3 -c 'open(\"%s\", \"w\")'" % off, "find . -name x -exec cp {} %s ;" % off, "echo a > /tmp/x; mv /tmp/x " + off, "sudo touch " + off):
            with self.subTest(command=command):
                self.assertIn("rule F", g.judge({"tool_name": "Bash", "tool_input": {"command": command}}) or "")
        for command in ("ls -la " + off, "test -e %s && echo on" % off, "rm -f " + off, "[ ! -e %s ]" % off, "grep -rn shell-scrub-off . > /tmp/out", "if [ -e %s ]; then echo on; fi" % off,
                        "echo 'shell-scrub-off is absent'", "git log -S shell-scrub-off", "touch /tmp/other", "cat %s 2>/dev/null" % off):
            with self.subTest(command=command):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": command}}))
        with tempfile.TemporaryDirectory() as d:
            os.symlink(os.path.join(d, "shell-scrub-off"), os.path.join(d, "note"))
            for tool, path in (("Write", "/home/x/.claude/state/shell-scrub-off"), ("Edit", "/a/shell-scrub-off"), ("Write", os.path.join(d, "note"))):
                with self.subTest(tool=tool, path=path):
                    self.assertIn("rule F", g.judge({"tool_name": tool, "tool_input": {"file_path": path, "content": "", "old_string": "a", "new_string": "b"}}) or "")
            self.assertIsNone(g.judge({"tool_name": "Write", "tool_input": {"file_path": os.path.join(d, "shell-scrub-off.md"), "content": "about it"}}))

    def test_the_switch_by_another_road(self):
        off = "~/.claude/state/shell-scrub-off"
        for command in ("echo $(touch %s)" % off, "touch $(echo %s)" % off, "touch `echo %s`" % off, "echo %s | xargs touch" % off, "printf %%s %s | xargs -I{} touch {}" % off,
                        "bash <<'EOF'\ntouch %s\nEOF" % off, "cat <<'EOF' | sh\ntouch %s\nEOF" % off, "echo %s > /tmp/names" % off, "ls %s | tee %s" % (off, off), "echo x > \"%s\"" % off,
                        "sudo touch " + off, "env touch " + off, "bash -c 'touch %s'" % off, "python3 -c \"open('%s','w')\"" % off):
            with self.subTest(command=command):
                self.assertIsNotNone(g.judge({"tool_name": "Bash", "tool_input": {"command": command}}))
        for command in ("git commit -m \"$(cat <<'EOF'\nshell-scrub-off is made by a person\nEOF\n)\"", "cat > /tmp/notes.md <<'EOF'\nabout shell-scrub-off\nEOF", "ls %s | wc -l" % off,
                        "grep -c shell-scrub-off a.sh | head -1", "echo 'shell-scrub-off -> made by a person'"):
            with self.subTest(command=command):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": command}}))

    def test_the_switch_named_in_a_heredoc(self):
        off = "~/.claude/state/shell-scrub-off"
        for form in ("xargs touch <<'EOF'\n%s\nEOF", "cat <<'EOF' | xargs touch\n%s\nEOF", "python3 - <<'EOF'\nopen('%s','w')\nEOF", "node <<'EOF'\nx('%s')\nEOF", "while read f; do touch $f; done <<'EOF'\n%s\nEOF",
                     "cat > /tmp/r.sh <<'EOF'\ntouch %s\nEOF\nbash /tmp/r.sh", "cat <<'EOF' | sort | xargs touch\n%s\nEOF", "tee /tmp/r.sh <<'EOF' | sh\ntouch %s\nEOF", "cat > /tmp/l <<'EOF'\n%s\nEOF\nxargs touch < /tmp/l"):
            with self.subTest(form=form):
                self.assertIn("rule F", g.judge({"tool_name": "Bash", "tool_input": {"command": form % off}}) or "")
        for form in ("cat > /tmp/n.md <<'EOF'\nabout %s\nEOF\nwc -c /tmp/n.md", "gh issue comment 3 -F - <<'EOF'\nabout %s\nEOF", "cat <<'EOF' | gh issue comment 3 -F -\nabout %s\nEOF", "git commit -F - <<'EOF'\nabout %s\nEOF",
                     "cat > /tmp/n.md <<'EOF'\nabout %s\nEOF\ngh issue comment 3 -F /tmp/n.md"):
            with self.subTest(form=form):
                self.assertIsNone(g.judge({"tool_name": "Bash", "tool_input": {"command": form % off}}))

    def test_what_it_cannot_read_is_refused(self):
        for payload in ("", "not json", "[]", '{"tool_name": "Bash", "tool_input": "x"}'):
            with self.subTest(payload):
                self.assertEqual(run(payload)[0], 2)

    def test_a_missing_library(self):
        with tempfile.TemporaryDirectory() as d:
            lone = Path(d, "hooks", "value-stop-guard.py")
            lone.parent.mkdir()
            lone.write_text(HOOK.read_text())
            Path(d, "hooks", "output-scrubber.py").write_text("")
            r = subprocess.run([sys.executable, str(lone)], input=json.dumps({"tool_name": "Write", "tool_input": {"content": "x"}}), capture_output=True,
                               text=True, timeout=30, env={**os.environ, "HOME": d})
            self.assertEqual(r.returncode, 2)
            self.assertIn("could not be checked", r.stderr)

    def test_a_missing_output_masker_stops_every_call(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(d + "/hooks")
            shutil.copytree(SCRIPTS, d + "/scripts", ignore=shutil.ignore_patterns("tests", "node_modules", "__pycache__"))
            shutil.copy(HOOK, d + "/hooks/")
            call = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/tmp/x"}})
            run = lambda: subprocess.run([sys.executable, d + "/hooks/value-stop-guard.py"], input=call, capture_output=True, text=True, timeout=30)
            r = run()
            self.assertEqual(r.returncode, 2)
            self.assertIn("output-scrubber.py is missing", r.stderr)
            shutil.copy(HOOK.parent / "output-scrubber.py", d + "/hooks/")
            self.assertEqual(run().returncode, 0)

    def test_a_text_too_long_to_read(self):
        code, said = run({"tool_name": "Write", "tool_input": {"content": "a" * (g.MOST + 1)}})
        self.assertEqual(code, 2)

    def test_a_harmless_call_passes(self):
        self.assertEqual(run({"tool_name": "Write", "tool_input": {"file_path": "/nowhere/x", "content": "hello"}}), (0, ""))


if __name__ == "__main__":
    unittest.main()
