"""Settings-file shapes in secret_scrubber.py (Jonathan, 23 Dec 2026: a password never reaches a lane's screen).

Use when: you change how secret_scrubber.py finds a value in a settings file, a database row, XML or a command line.
Every value is made up at test time, so nothing here is in a known-secrets list and the shape alone must catch it.
"""
import os
import re
import secrets
from pathlib import Path
import string
import sys
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import secret_scrubber as ss  # noqa: E402

ALNUM = string.ascii_letters + string.digits


def made_up():
    """Letters, a digit in the middle (so a cut-off value still holds it) and a sign: the shape of a typed password."""
    return "".join(secrets.choice(ALNUM) for _ in range(8)) + "q7" + "".join(secrets.choice(ALNUM) for _ in range(8)) + "!x"


SHAPES = {
    "php arrow": "  'mail_smtppassword' => '%s',",
    "php arrow, dbpassword": "  'dbpassword' => '%s',",
    "php arrow, secret": "  'secret' => '%s',",
    "php arrow, passwordsalt": "  'passwordsalt' => '%s',",
    "php arrow, double quotes": '  "dbpassword" => "%s",',
    "php define": "define('DB_PASSWORD', '%s');",
    "php define, spaces": "define( 'AUTH_KEY',  '%s' );",
    "php variable": "$db_password = '%s';",
    "drupal nested": "$databases['default']['default']['password'] = '%s';",
    "env password": "SMTP_PASSWORD=%s",
    "env pass": "SMTP_PASS=%s",
    "env pwd": "DB_PWD=%s",
    "yaml": "  password: %s",
    "json": '{"password": "%s"}',
    "json, long name": '"mail_smtppassword": "%s"',
    "xml element": "<password>%s</password>",
    "xml add key": '<add key="DbPassword" value="%s" />',
    "ini": "password = %s",
    "docker inspect": '"Env": ["POSTGRES_PASSWORD=%s"]',
    "row, pipe": "mail_smtppassword|%s",
    "row, table": "| mail_smtppassword | %s |",
    "row, comma": "smtp_password,%s",
    "row, tab": "smtp_password\t%s",
    "mysql flag": "mysql -u root -p%s db",
    "sshpass": "sshpass -p %s ssh host",
    "curl login": "curl -u admin:%s https://example.org/x",
    "flag and space": "tool --password %s --verbose",
    "argument list": '["tool", "--password", "%s"]',
    "url login": "postgres://user:%s@db/x",
    "mail url": "smtps://someone%%40example.org:%s@mail.example.org:465",
    "pgpass": "db.example.org:5432:shop:shopuser:%s",
    "netrc": "machine example.org login someone password %s",
    "sql": "ALTER USER shop WITH PASSWORD '%s';",
}
# How a tool prints a line of a file: as it is, grep -n context, grep -rn, cat -n, the Read tool.
PREFIXES = ("", "41-", "42:", "config/config.php:42:", "config/config.php-41-", "    41\t")
# These shapes are a whole command or start at the first column of their own file, so a line prefix does not apply.
NO_PREFIX = {"pgpass"}
QUOTED = [k for k, v in SHAPES.items() if "'%s'" in v or '"%s"' in v]

ORDINARY = """\
token = get_token()
password = os.environ["X"]
const { data: session, error } = await supabase.auth.getSession();
if (password !== confirmPassword) setError('Passwords do not match');
<label htmlFor="password">Password</label>
<input type="password" name="password" placeholder="Your password" />
'password' => env('DB_PASSWORD'),
'password' => $password,
$password = getenv('DB_PASSWORD');
define('DB_PASSWORD', getenv('DB_PASSWORD'));
mysql -u root -p"$MYSQL_ROOT_PASSWORD" db
mysql -u root -p db
curl -u "$USER:$PASS" https://example.org/x
tool --password-file /run/secrets/db --verbose
password: string | None = None
| token | string | the session token |
key,value,count
def reset_password(user, password):
"""


class Hidden(unittest.TestCase):
    def hidden(self, value, out, msg=None):
        """No five characters of the value in a row may be left: a value that is only half masked is still shown."""
        left = [value[i:i + 5] for i in range(max(1, len(value) - 4)) if value[i:i + 5] in out]
        self.assertEqual(len(left), 0, msg)


class SettingsShapes(Hidden):
    def scrub(self, text):
        return ss.scrub_text(text, 2, [])[0]

    def test_every_shape_with_every_line_prefix(self):
        leaks = []
        for name, shape in SHAPES.items():
            for prefix in ("",) if name in NO_PREFIX else PREFIXES:
                value = made_up()
                if value in self.scrub(prefix + shape % value):
                    leaks.append((name, prefix))
        self.assertEqual(leaks, [])

    def test_every_shape_inside_a_longer_file(self):
        for name, shape in SHAPES.items():
            value = made_up()
            text = "first line\nloglevel = 2\n" + shape % value + "\nlast line\n"
            new = self.scrub(text)
            self.hidden(value, new, name)
            self.assertIn("loglevel = 2", new, name)
            self.assertTrue(new.startswith("first line\n") and new.endswith("\nlast line\n"), name)

    def test_the_name_of_the_setting_stays(self):
        new = self.scrub(SHAPES["php arrow"] % made_up())
        self.assertIn("mail_smtppassword", new)
        self.assertIn("redacted", new)

    def test_a_value_cut_off_before_its_closing_quote(self):
        self.assertGreater(len(QUOTED), 8)
        leaks = []
        for name in QUOTED:
            value = made_up()
            text = SHAPES[name] % value
            text = text[:text.index(value) + len(value) - 3]      # head -c: most of the value, no closing quote
            if value[:10] in self.scrub(text):
                leaks.append(name)
        self.assertEqual(leaks, [])

    def test_a_value_of_letters_only(self):
        for name in ("php arrow, passwordsalt", "php arrow, secret", "json", "php variable"):
            value = "".join(secrets.choice(string.ascii_uppercase) + secrets.choice(string.ascii_lowercase) for _ in range(12))
            self.hidden(value, self.scrub(SHAPES[name] % value), name)

    def test_ordinary_code_is_left_alone(self):
        self.assertEqual(self.scrub(ORDINARY), ORDINARY)

    def test_big_inputs_stay_fast(self):
        # The hook withholds everything after 8 seconds, so a slow pattern costs a lane its whole output.
        cases = {"a picture": "".join(secrets.choice(ALNUM) for _ in range(1000)) * 1000,
                 "one long line of names": "password," * 20000,
                 "one long line of tags": "<token>" * 20000,
                 "many settings": "\n".join("  'key_%d' => 'v'," % i for i in range(10000))}
        for name, text in cases.items():
            start = time.monotonic()
            self.scrub(text)
            self.assertLess(time.monotonic() - start, 5, name)


    # ---- found by the blind review of pull request 676. {P} a password name, {V} and {W} made-up values, {C} curl
    # (written out, gitleaks takes the placeholders for a login).
    SECOND_ROUND = {
        "a line number excuses nothing": [
            "12:{P}: {V}|{W}", "    1\t{P}: {V} or {W}", "12:{P}: {V} and {W}", "12:{P}: {V} in {W}", "12:{P}: {V} + {W}",
            "12:{P}: {V} ? {W}", "12:{P}: {V} = {W}", '12:{P}: {V} = "x" {W}', "12:token: {V}|{W}", "12:DB_PASSWORD={V} or {W}"],
        "the same without a line number": ["{P}: {V}|{W}", "{P}: {V} or {W}", "DB_PASSWORD={V} or {W}"],
        "a quoted command-line value with a blank": [
            'sshpass -p "{V} {W}" ssh h', "sshpass -p '{V} {W}' ssh h", "sshpass -p{V} ssh h", '["sshpass", "-p", "{V} {W}"]',
            "{C} -u 'bob:{V} {W}' https://x.example", '{C} -u "bob:{V} {W}" x', "{C} --user bob:'{V} {W}' x", "{C} -u bob:{V} x",
            "{C} -u 'bob:{V} {W}", "mysql -p'{V} {W}' db", "redis-cli -h x -a '{V} {W}' ping", "docker login -u bob -p '{V} {W}' x"],
        "rows": [
            "{P}|{V} {W}", '{P},"{V},{W}"', "{P},{V} {W}", "{P}\t{V} {W}", "| {P} | {V} {W} |", "x|{P}|{V} {W}|y", '{P},"{V}""{W}",z'],
        "pgpass": [
            "h:5432:db:u:{V}\r\n", "12:h:5432:db:u:{V}", "    12\th:5432:db:u:{V}", "  h:5432:db:u:{V}", "f/x:12:h:5432:db:u:{V}\r\nnext",
            "h:*:db:u:{V} {W}", "f/.pgpass:h:5432:db:u:{V}"],
        "redis config": [
            "requirepass {V}{W}", "12:requirepass {V}{W}", "redis.conf:12:requirepass {V}{W}", "    12\trequirepass {V}{W}",
            "redis.conf-12-requirepass {V}{W}", "redis.conf:requirepass {V}{W}\r\n", "+requirepass {V}{W}"],
        "xml": [
            "<{P}>{V}>{W}</{P}>", "<{P}>{V} {W}</{P}>", "<{P}>\n  {V}\n</{P}>", '<e key="{P}">{V} {W}</e>', '<e value="{V}" key="{P}"/>',
            "<name>{P}</name><value>{V}>{W}</value>"],
        "a value that starts like a reference": [
            "<{P}>${V}</{P}>", "<{P}>@{V}</{P}>", "'{P}' => '${V}'", "'{P}' => '@{V}'", "'{P}' => '%{V}%'", "'{P}' => '<{V}>'",
            "define('DB_PASSWORD', '${V}');", "${P} = '@{V}';", "'{P}' => 'abc.{W}'", "IDENTIFIED BY '${V}'", "PASSWORD '@{V}'",
            "mysql -p'${V}' db", "sshpass -p '${V}' x", "{C} -u 'bob:${V}' x", '"{P}": "${V}"', "{P}: '@{V}'"],
        "a second value after the lookup": [
            "'{P}' => getenv('X') ?: '{V}'", "${P} = getenv('X') ?: '{V}';", "'{P}' => env('X') ?? '{V}'"],
        "sql": ["SET PASSWORD = PASSWORD('{V}')", "SET PASSWORD FOR 'a'@'b' = '{V}'"],
        "a password called pass": [
            "pass: {V}", "  pass: {V} {W}", "Pass: {V}", "PASS: {V}", "PASS: {V} {W}", "PASS: a_{V}", "pass: a/{V}"],
        "diff rows": ["+{P}: {V}", "-{P}: {V}", "-'{P}' => '{V}'", "+{P}|{V}"],
    }

    def test_shapes_the_first_review_found(self):
        def value():
            return secrets.choice(string.ascii_letters) + "".join(secrets.choice(ALNUM) for _ in range(5)) + secrets.choice(string.digits)
        for group, lines in self.SECOND_ROUND.items():
            for line in lines:
                for _ in range(10):
                    v, w = value(), value()
                    new = self.scrub(line.replace("{C}", "curl").replace("{P}", "password").replace("{V}", v).replace("{W}", w))
                    shown = [x for x, mark in ((v, "{V}"), (w, "{W}")) if mark in line and x in new]
                    self.assertEqual(shown, [], (group, line))

    def test_a_plain_word_after_pass_is_masked(self):
        for line in ("pass: hunter", "  pass: hunter", "Pass: hunter", "PASS: hunter"):
            self.assertNotIn("hunter", self.scrub(line), line)

    def test_a_plain_word_in_a_define_is_masked(self):
        self.assertNotIn("hunter", self.scrub("define('DB_PASSWORD', 'hunter');"))

    def test_a_picture_skips_the_settings_patterns(self):
        with unittest.mock.patch.object(ss, "_settings_shapes", side_effect=AssertionError("searched a picture")):
            self.scrub("iVBORw0KGgo" + "pass" * 6000)

    def test_more_ordinary_lines_are_left_alone(self):
        for line in (
                "12:    token: str | None = None", "    1\ttoken = cfg.token or env_token", "password: string | null",
                "password: Uint8Array | null", "secret: Optional[str]", "password: password || ''", "    password=password or None,",
                "token: foo as string,", "PASS: test_one", "PASS: tests/test_x.py::t", "PASS: login page works", "pass: 12 of 12", "pass: 12", "pass=12 fail=0", "pass=0; fail=0", "PASS=3/3",
                "'password' => 'required|min:8',", "'password' => \"$password\"", "'password' => ':password'", "'password' => '%database_password%'",
                "<password>${DB_PASSWORD}</password>", '"password": "${{ secrets.X }}"', '"password": "$DB_PASSWORD"',
                "find . -name 'mysql*' -print", "log('Enter your password ' + userName + 'x')", 'sshpass -p "$PW" ssh h', "login <token> --verbose",
                '<option name="token">Choose one of the tokens</option>', "| token | the v2 token of the user |",
                "<PasswordInput onChange={e => set(e.target.value)} />"):
            self.assertEqual(self.scrub(line), line)

    def test_long_runs_of_blanks_and_repeats_stay_fast(self):
        heads = ("password <\n", "<password>\n", "password |", "password,", "password\t", "'password' ", "'password' =>", "$password ",
                 "set password", "identified by", "sshpass -p", "curl -u ", "mysql ", "PASS: ", "requirepass ", "12:", "<password ")
        cases = {repr(h) + " then blanks": h + " " * 50000 + "x" for h in heads}
        cases["rows of blanks"] = "\n".join(["password" + " " * 4000] * 50)
        for part in ("pass.", "a=", "pass:", "pass=f(", "--password ", "password='", "sshpass -p ", "curl -u ", "<password>\n"):
            cases[repr(part) + " repeated"] = part * (100000 // len(part))
        for name, text in cases.items():
            start = time.monotonic()
            self.scrub(text)
            self.assertLess(time.monotonic() - start, 4, name)

    # ---- found by the second blind review and a security review of the same pull request.
    THIRD_ROUND = {
        "a hint word and a comma, a bar or a tab inside the value": [
            "{P}: {V},key,{W}", "{K}={V}|secret|{W}", "run {K}={V}|secret|{W} now", "{T}={V}\tapi_key\t{W}", '{P}: "{V},secret,{W}"',
            "{P}: {V} --{P} {W}"],
        "a quoted value after the file's name": [
            'c.yml:12:{P}: "{V}"', 'c.yml-12-{P}: "{V}"', 'conf/app.php:12:{K}="{V}"', 'settings.py:12:{P} = "{V}"', "app.php:{K}={V}",
            'secret.yml:12:{P}: "{V}"'],
        "a field inside another field's value": ['cmd: "{K}={V} x"', "x=1\\n{K}={V}\\ny=2", '{T} = make({P}="{V}")'],
        "an argument list over several lines": [
            '["sshpass", "-p",\n  "{V}", "ssh"]', '["sshpass",\n "-p",\n "{V}"]', '[\\"sshpass\\", \\"-p\\", \\"{V}\\"]',
            '["redis-cli", "-a", "{V}"]', '["docker", "login", "-p", "{V}"]', "{C} https://x.example \\\n  -u bob:{V}"],
        "a name and a value side by side": [
            '{"option_name": "smtp_{P}", "option_value": "{V}"}', '{"configkey":"smtp_{P}","configvalue":"{V}"}',
            "  option_name: smtp_{P}\n option_value: {V}", "<{P}>{V}<\\/{P}>"],
    }
    LETTERS_ONLY = ["smtp_{P}|{V}", "smtp_{P},{V}", 'smtp_{P},"{V}"', "smtp_{P}\t{V}", "| smtp_{P} | {V} |", "requirepass {V}", "masterauth {V}",
                    "CONFIG SET requirepass {V}", "tool --{P} {V}", "machine h\n  login bob\n  {P} {V}\n"]

    def fill(self, line, v, w=""):
        for mark, text in (("{C}", "curl"), ("{P}", "password"), ("{K}", "DB_PASSWORD"), ("{T}", "token"), ("{V}", v), ("{W}", w)):
            line = line.replace(mark, text)
        return line

    def test_shapes_the_second_review_found(self):
        for group, lines in self.THIRD_ROUND.items():
            for line in lines:
                for _ in range(10):
                    v, w = made_up()[:-2], made_up()[:-2]
                    new = self.scrub(self.fill(line, v, w))
                    self.assertEqual([x for x in (v, w) if x in new], [], (group, line))

    def test_letters_only_beside_a_password_name(self):
        for line in self.LETTERS_ONLY:
            for size in (8, 16):
                v = "".join(secrets.choice(string.ascii_lowercase) + secrets.choice(string.ascii_uppercase) for _ in range(size // 2))
                self.hidden(v, self.scrub(self.fill(line, v)), line)
        self.assertNotIn("hunter", self.scrub("requirepass hunter"))

    def test_random_letters_that_hold_a_label_word(self):
        v = "aB" * 4 + "pwd" + "Cd" * 4
        self.hidden(v, self.scrub(self.fill("{K}='{V}'", v)))
        for v in ("tG" + "pWd" + "HpK", "x" + "PwD" + "kRmN"):          # eight letters, as in a row of a table
            for line in self.LETTERS_ONLY:
                self.hidden(v, self.scrub(self.fill(line, v)), line)
        for v in ("X" + "PWD" + "4K9", "K4X" + "PWD" + "9", "PWD" + "4KX9", "K7X9" + "PWD"):         # capitals and digits, not a setting's name
            for line in ("+{P}: {V}", "{P}: {V}", "'{P}' => '{V}'", "{K}={V}"):
                self.hidden(v, self.scrub(self.fill(line, v)), line)
        for v in ("userPassword", "smtp_password", "newPwd", "accessToken", "apiKey", "DB1_PWD", "DB_PASSWORD"):       # a label stays
            line = "{K}='{V}'".replace("{K}", "db_" + "password").replace("{V}", v)
            self.assertEqual(self.scrub(line), line)

    def test_a_long_value_with_no_line_end(self):
        v = "".join(secrets.choice(ALNUM) for _ in range(200)) * 120
        self.hidden(v[:200], self.scrub("token=" + v))

    def test_a_sign_at_one_end_is_no_placeholder(self):
        word = "Pass" + "word"
        for v in ("My" + word + "@", word + "$", "SEC" + "RET2024$", "$ecret9", "@bcd9efg", "%pct9xyz", "<ab9cdef"):
            for line in ("'{P}' => '{V}'", "{P}: '{V}'", '{P}: str = "{V}"', '{"name": "{K}", "value": "{V}"}'):
                self.assertNotIn(v, self.scrub(self.fill(line, v)), line)
            for reply in ({"password": v}, {"name": "password", "value": v}, {"option_name": "smtp_password", "option_value": v}):
                self.assertNotIn(v, repr(ss.scrub_obj(reply, 2, [])[0]))

    def test_whole_placeholders_stay(self):
        for v in (":password", "<password>", "%password%", "$password", "@password@", "{password}", "{$password}"):
            line = "'password' => '%s'" % v
            self.assertEqual(self.scrub(line), line)
            self.assertEqual(ss.scrub_obj({"password": v}, 2, [])[0], {"password": v})

    def test_scrubbing_twice_changes_nothing_more(self):
        for line in list(SHAPES.values()) + ["password: %s  # the old one", "token: Bearer %s", "x --password=%s, y"]:
            once = self.scrub(line % made_up())
            self.assertEqual(self.scrub(once), once)

    def test_a_label_in_a_name_and_value_reply_stays(self):
        for reply in ({"name": "theme", "value": "dark"}, {"username": "bob", "value": "x9"}, {"name": "token", "value": "access_token"}):
            self.assertEqual(ss.scrub_obj(reply, 2, [])[0], reply)


# {P} a password name, {K} DB_PASSWORD, {M} smtp_password, {C} curl, {V} a made-up value
THIRD_REVIEW = {
    "yaml list": "    - name: {K}\n      value: {V}",
    "yaml list, quoted": '    - name: {K}\n      value: "{V}"',
    "yaml list, grep -n": "a.yml:3:    - name: {K}\na.yml:4:      value: {V}",
    "yaml list, cat -n": "     3\t    - name: {K}\n     4\t      value: {V}",
    "mysql rows, cat -n": "     1\toption_name: {M}\n     2\toption_value: {V}",
    "mysql rows, grep -n": "1:option_name: {M}\n2:option_value: {V}",
    "yaml block": "{P}: |\n  {V}",
    "yaml next line": "  {P}:\n    {V}",
    "yaml next line, grep -n": "3:  {P}:\n4:    {V}",
    "yaml next line, windows line ends": "{P}:\r\n  {V}\r",
    "xml siblings, grep -n": "3:<name>{M}</name>\n4:<value>{V}</value>",
    "php serialized": 's:4:"pass";s:14:"{V}";',
    "php serialized, nested": 'a:1:{s:13:"{M}";s:14:"{V}";}',
    "php serialized, escaped": 's:4:\\"pass\\";s:14:\\"{V}\\";',
    "tab row in a json string": '"a\\n{M}\\t{V}\\nb"',
    "pipe row in a json string": '"a\\n{M}|{V}\\nb"',
    "a setting named stdin": "{P}_stdin={V}",
    "mysql, far apart": "mysql " + "-hx " * 300 + "-p{V} db",
    "redis, far apart": "redis-cli " + "-hx " * 300 + "-a {V}",
    "mysql, a path that says mysql": "mysql --defaults-extra-file=/etc/mysql/my.cnf -S /var/lib/mysql/x.sock -u bob -p{V} db",
    "docker login, far apart": "docker login " + "-hx " * 300 + "-p {V}",
    "{C}, far apart": "{C} " + "-Hxxx " * 100 + "-u bob:{V}",
    "php arrow, value below": "'{P}' =>\n  '{V}',",
    "argument list, value below": '"--{P}",\n  "{V}",',
}


class ThirdReview(Hidden):
    """Whole text (Read, Grep, MCP) and the line filter that Bash output goes through."""

    def fill(self, line, v):
        for mark, text in (("{C}", "curl"), ("{P}", "password"), ("{K}", "DB_PASSWORD"), ("{M}", "smtp_password"), ("{V}", v)):
            line = line.replace(mark, text)
        return line

    def stream(self, parts, flush=False):
        lf, out = ss.LineFilter(2), b""
        with unittest.mock.patch.object(ss, "known_needles", return_value=[]):
            for part in parts:
                out += lf.feed(part.encode())
                if flush:
                    out += lf.flush_partial()
            return (out + lf.finish()).decode()

    def test_every_shape_in_whole_text(self):
        for name, line in THIRD_REVIEW.items():
            for _ in range(5):
                v = "".join(secrets.choice(ALNUM) for _ in range(13)) + "7"
                self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], name)

    def test_every_shape_line_by_line(self):
        for name, line in THIRD_REVIEW.items():
            for _ in range(5):
                v = "".join(secrets.choice(ALNUM) for _ in range(13)) + "7"
                out = self.stream([self.fill(line, v) + "\n"])
                self.hidden(v, out, name)
                self.assertEqual(out.count("\n"), line.count("\n") + 1, name)

    def test_a_command_over_three_lines_and_a_tag_on_its_own_line(self):
        for text in ("{C} -s \\\n  -H x \\\n  -u bob:{V}\n", "<{P}>\n  {V}\n</{P}>\n"):
            v = made_up()
            self.hidden(v, self.stream([self.fill(text, v)]), text)

    def test_a_line_that_comes_in_two_pieces(self):
        for parts in (["{P}=", "{V}\n"], ["DB_PASS", "WORD={V}\n"], ["'{P}' => '", "{V}',\n"], ["{P}:", "\n", "  {V}\n"],
                      ["{P}:\n", "  ", "{V}\n"], ["option_name: {M}\n", "option_", "value: ", "{V}\n"], ["{C} -s \\\n", "  -u ", "bob:", "{V}\n"]):
            v = made_up()
            self.hidden(v, self.stream([self.fill(p, v) for p in parts], flush=True), parts)

    def test_the_context_never_masks_less_than_the_piece_alone(self):
        v, w = made_up(), made_up()
        out = self.stream([self.fill("some words ", v), self.fill("{P}={V} " + w + "\n", v)], flush=True)
        self.hidden(v, out)
        self.hidden(w, out)

    def test_a_key_marker_that_comes_in_two_pieces(self):
        v, kind = made_up(), "RSA PRIV" + "ATE KEY-----"
        out = self.stream(["-----BEG", "IN " + kind + "\n" + v + "\n", "-----END " + kind + "\nafter\n"], flush=True)
        self.hidden(v, out)
        self.assertIn("after", out)

    def test_a_second_key_on_the_line_of_a_whole_one(self):
        v, kind = made_up(), "RSA PRIV" + "ATE KEY-----"
        whole = "-----BEGIN " + kind + "abc-----END " + kind
        for parts in ([whole + " ", "-----BEGIN " + kind + "\n", v + "\n"], [whole + " -----BEGIN " + kind + "\n" + v + "\n"],
                      ["-----BEGIN " + kind + "\nabc\n-----END " + kind + " -----BEGIN " + kind + "\n" + v + "\n"]):
            for flush in (False, True):
                self.hidden(v, self.stream(parts, flush), parts)

    def test_ordinary_text_is_the_same_however_it_is_cut(self):
        text = ORDINARY + "password:\n  type: string\ntoken count: 5\n\n  key words here\\\n more\r\nend"
        for _ in range(40):
            cuts = sorted(secrets.randbelow(len(text)) for _ in range(12))
            parts = [text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])]
            self.assertEqual(self.stream(parts), text)

    def test_ordinary_lines_come_through_the_stream_unchanged(self):
        text = ORDINARY + "password:\n  type: string\npassword:\n  - one1\ntoken count: 5\nnext line\n- name: DB_PASSWORD\n  valueFrom: x\n"
        self.assertEqual(self.stream([text]), text)
        self.assertEqual(self.stream(["Loading ", ". ", ". ", "done\n", "next\n"], flush=True), "Loading . . done\nnext\n")

    def test_whole_texts_that_stay(self):
        for text in ("docker login --password-stdin registry.example.com", "{P}:\n  type: string", "{P}:\n  required: true\n  minLength: 8",
                     "- name: {K}\n  valueFrom: x", "name: {M}\nvalue: ${X}", "password = cfg.dbPass1", "password = s3Client.secretKey2"):
            text = self.fill(text, "")
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)

    def test_random_values_with_dots_and_signs(self):
        """A bare dotted value can read as code (cfg.token). One made-up value in ten showed before; now fewer than one in 30."""
        for line in ("{M}: {V}", "{M}={V}", "{M}|{V}"):
            shown = 0
            for _ in range(600):
                v = "".join(secrets.choice(ALNUM + "._") for _ in range(12))
                shown += v in ss.scrub_text(self.fill(line, v), 2, [])[0]
            self.assertLess(shown, 20, line)

    def test_long_runs_stay_fast(self):
        p = "password"
        for text in (p + ":" + " " * 90000, p + ":\n  a" + " " * 90000 + "x", (p + ":\n") * 10000, ("name: " + p + "\n") * 8000,
                     "mysql " * 16000, "login " * 20000, "redis-cli " * 12000, "curl -u " * 12000, ("\\n" + p + "|") * 8000):
            start = time.monotonic()
            ss.scrub_text(text, 2, [])
            self.assertLess(time.monotonic() - start, 5, text[:20])


# {V} is the value of the shape, then a second setting on the same line: masking the first must not hide the second one's name.
SWALLOW = ["sshpass -p {V},{T}: {W}", "sshpass -p{V};{P}: {W}", "mysql -u root -p{V},{T}: {W}", "mysql -u root -p{V};{T}: {W}", "login -p {V}){T}: {W}",
           "redis-cli -a {V},{T}: {W}", "{C} -u bob:{V},{T}: {W}", "mysql -pfoo{V}&&echo,{P}: {W}", "--{P} {V},{T}: {W}", "--{P} {V},{T} = {W}",
           'requirepass\t{V} && x, user_{P}: "{W}"', 'smtp_{P}\t{V} x user_{P}="{W}"', "smtp_{P},{V},user_{P}='{W}'", 'smtp_{P} | {V} x user_{P}="{W}"',
           "sshpass -p {V},--{P} {W}", "docker login -u bob -p {V};{P} = {W}"]
# Shapes the blind review of 55ce9c74 still saw, and what turned up beside them.
FOURTH_REVIEW = {
    "a comment between": "  {P}:\n    # the mail login\n    {V}",
    "a blank line between": "  {P}:\n\n    {V}",
    "a block's second line": "  {P}: |\n    first line\n    {V}",
    "a block, numbered lines": "9-  {P}: |\n10-    first line\n11-    {V}",
    "a list": "{P}s:\n  - {V}",
    "a list's second item": "{P}s:\n- one\n- {V}",
    "a dash in the value": "{P}:\n  {V}-ab",
    "a colon in the value, in a block": "{P}: |\n  {V}:ab",
    "or else": 'const {P} = process.env.X || "{V}";',
    "or else, python": "{P} = os.environ.get('X') or '{V}'",
    "chpasswd": "echo 'root:{V}' | chpasswd",
    "chpasswd, sudo": "echo root:{V} | sudo chpasswd",
    "htpasswd": "htpasswd -b f admin {V}",
    "htpasswd, no file": "htpasswd -nbB admin {V}",
    "named tag, value below": '<entry key="{P}">\n  {V}\n</entry>',
    "brackets": '{P} = (\n    "{V}"\n)',
    "inside a log line": "auth failed {P}={V} user=bob",
    "mysql over two lines": "mysql -u root \\\n  -p{V} db",
    "redis over two lines": "redis-cli -h x \\\n  -a {V} ping",
    "login over three lines": "docker login \\\n  -u bob \\\n  -p {V} registry.example",
    "flag over two lines": "tool --{P} \\\n  {V}",
}


class FourthReview(ThirdReview):
    """The same tools as above, on the findings of the fourth reading."""

    def value(self):
        return "".join(secrets.choice(ALNUM) for _ in range(13)) + "7"

    def test_every_shape_in_whole_text(self):
        for name, line in FOURTH_REVIEW.items():
            for _ in range(20):
                v = self.value()
                self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], name)

    def test_every_shape_line_by_line(self):
        for name, line in FOURTH_REVIEW.items():
            for _ in range(5):
                v = self.value()
                out = self.stream([self.fill(line, v) + "\n"])
                self.hidden(v, out, name)
                self.assertEqual(out.count("\n"), line.count("\n") + 1, name)

    def test_a_masked_value_does_not_hide_the_name_of_the_next_one(self):
        for line in SWALLOW:
            for _ in range(20):
                v, w = self.value(), self.value()
                text = self.fill(line, v).replace("{T}", "tok" + "en").replace("{W}", w)
                for out in (ss.scrub_text(text, 2, [])[0], self.stream([text + "\n"])):
                    self.hidden(v, out, line)
                    self.hidden(w, out, line)

    def test_a_second_setting_after_every_shape(self):
        for name, shape in list(SHAPES.items()) + list(THIRD_REVIEW.items()) + list(FOURTH_REVIEW.items()):
            for sep in (" ", ", ", "; ", "\n"):
                v, w = self.value(), self.value()
                first = self.fill(shape.replace("%%", "%").replace("%s", "{V}"), v)
                out = ss.scrub_text(first + sep + self.fill('smtp_{P}="{V}"', w), 2, [])[0]
                self.hidden(w, out, (name, sep))

    def test_text_that_stays(self):
        for text in ('<input name="{P}" />\n\'{P}\' => env(\'X1\'),', '<input name="{P}">\nword1two', "{P}s:\n  - name: x1\n", "{P}:\n\nfile2go is next",
                     "{P}: |\nfile2go is next", "f({P}=confirmPassword)", "const {P} = a || b;", "echo hello | chpasswd", "mysql -u root \\\n  -p db"):
            text = self.fill(text, "")
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)
            self.assertEqual(self.stream([text]), text)

    def test_names_inside_a_block(self):
        """A block can be a whole file: the names in it are judged by themselves, also when the name above it is no secret."""
        for text in ("keycloak.yaml: |\n  {P}:\n    {V}\n  x: 1", "{P}: |\n  first:\n    a\n  {P}:\n    {V}", "{P}: |\n  name:\n    a\n  {V}",
                     "monkey: |\n  {P}: |\n    one\n\n    {V}", "{P}:\n  #{V}", "{P}:\n  # {V}\n  x", "{P}:\n  #{V}\n  {V}"):
            for _ in range(10):
                v = self.value()
                self.hidden(v, ss.scrub_text(self.fill(text, v), 2, [])[0], text)
                self.hidden(v, self.stream([self.fill(text, v) + "\n"]), text)

    def test_a_value_that_ends_in_a_name_goes_whole(self):
        for tail in ("@Pass" + "word2024", "/Pass" + "word1", "!to" + "ken9"):
            for line in ("mysql -u root -p{V} db", "sshpass -p {V} ssh h", "--{P} {V} x", "smtp_{P}\t{V} x", "'{P}' => '{V}',", "{C} -u bob:{V} http://x"):
                v = self.value() + tail
                out = ss.scrub_text(self.fill(line, v), 2, [])[0]
                self.assertNotIn(tail, out, line)

    def test_a_web_address_between_the_command_and_its_login(self):
        v = self.value()
        text = self.fill("{C} -s \\\n  https://x.example/login \\\n  -H a \\\n  -u bob:{V}\n", v)
        self.hidden(v, self.stream([text]))
        self.hidden(v, ss.scrub_text(text, 2, [])[0])

    def test_a_quiet_moment_inside_a_letter(self):
        raw = "caf\u00e9 ol\u00e9 \u20ac5 \U0001f600 done\n".encode()
        for i in range(1, len(raw)):
            lf = ss.LineFilter(2)
            lf.needles = []
            self.assertEqual(lf.feed(raw[:i]) + lf.flush_partial() + lf.feed(raw[i:]) + lf.finish(), raw)

    def test_the_line_filter_stays_fast(self):
        p = "password"
        for line in ("key \\\n", "pass \\\n", "  --" + p + " x \\\n", "curl \\\n", p + ":\n", p + ": |\n", "  " + p + ":\n    # x\n", "<" + p + ">\n", "- " + p + "\n"):
            lf = ss.LineFilter(2)
            lf.needles = []
            start = time.monotonic()
            lf.feed((line * (20000 // len(line))).encode())
            lf.finish()
            self.assertLess(time.monotonic() - start, 5, line)
        for text in (p + ": |\n" + "    x\n" * 20000, (p + ":\n\n") * 10000, (p + " = a || ") * 8000, (p + ":\n- a\n") * 8000):
            start = time.monotonic()
            ss.scrub_text(text, 2, [])
            self.assertLess(time.monotonic() - start, 5, text[:20])


# The fifth reading (7c06b0f0): a secret name stands where the value goes, or the value holds the sign that ends a field.
NAME_FOR_A_VALUE = ['--{P} {S}="{V}"', "--{T} {A}='{V}'", '--{S} client_{S}="{V}"', 'vault write x --{S} {P}="{V}"', 'sshpass -p {P}="{V}"', '{C} --pass {P}="{V}"',
                    'docker login --{P} {T}="{V}"', 'use --{T} {T}="{V}"', 'mysql -p{P}="{V}" db', 'redis-cli -a {T}="{V}"', 'name="{P}": {T}="{V}"', 'e="{T}":{P}="{V}"',
                    '"{P}": {T}="{V}"', '"{P}": x1,{T}="{V}"', "{P},{S}={V}", "{P}|{P}={V}", "{P},{A}={V}", "| {P} | {T}={V} |", '{P}|{S}="{V}"', "{P}\t{S}={V}", '{P},"{S}={V}"',
                    "'{P}' => '{S}={V}'", '"{P}": "{S}={V}"', "{P}:\n  {S}={V}", "<{P}>{S}={V}</{P}>", "<{P}>\n{S}={V}\n</{P}>", '--{P} "{S}={V}"', "['{P}', '{S}={V}']"]
FIFTH_REVIEW = {
    "wp config": "wp config set {K} {V}", "wp config, quoted": 'wp config set {K} "{V}"', "wp option": "wp option update smtp_{P} {V}",
    "gh, --body": "gh {S} set {A} --body {V}", "gh, -b": 'gh {S} set {A} -b"{V}"', "gh, -b and a blank": "gh {S} set {A} -b {V}", "gh, --org first": "gh {S} set {A} --org x --body {V}",
    "occ system": "occ config:system:set mail_smtp{P} --value={V}", "occ app": "occ config:app:set mail {P} --value '{V}'",
    "git config": "git config --global credential.{P} {V}", "npm config": "npm config set //reg.example/:_auth{T} {V}", "aws configure": "aws configure set aws_{S}_access_key {V}",
    ":=": "client_{S} := {V}", ":= quoted": 'x.{P} := "{V}"', "?=": "client_{S} ?= {V}", "+=": "{P} += {V}", "||=": "{P} ||= '{V}'", "??=": "{P} ??= '{V}'",
    "value below": "{S}s:\n  db_{P}:\n    value: {V}", "value below, after others": "db_{P}:\n  type: x\n  # c\n  value: '{V}'",
    "terraform json": '"db_{P}": {\n  "sensitive": true,\n  "type": "string",\n  "value": "{V}"\n}', "terraform json, one line": '"db_{P}": {"type": "string", "value": "{V}"}',
    "terraform json, inside a line": '{"a": 1, "db_{P}": {"sensitive": true, "value": "{V}"}, "b": 2}',
    "terraform output": 'output "db_{P}" {\n  value = "{V}"\n}', "printf": 'printf "{P}=%s" {V}', "printf, second": "printf 'user=%s {P}=%s\\n' bob '{V}'",
    "prompt": "{P} for bob: {V}", "prompt, web address": "{P} for 'https://bob@x.example': {V}",
    "same word in an address": "{C} -s \\\n  https://x.example/{C} \\\n  -u bob:{V}",
}


class FifthReview(ThirdReview):
    def fill(self, line, v):
        for mark, text in (("{S}", "secret"), ("{T}", "token"), ("{A}", "API" + "_KEY")):
            line = line.replace(mark, text)
        return super().fill(line, v)

    def value(self, sign=""):
        v = [secrets.choice(ALNUM) for _ in range(14)] + ["7"]
        v[2] = secrets.choice(string.ascii_lowercase)       # without one it can read as a constant, once in some thousands: MAX_RETRIES9(
        if sign:
            v[4] = v[9] = sign
        return "".join(v)

    def check(self, line, signs):
        for sign in signs:
            for _ in range(10):
                v = self.value(sign)
                text = self.fill(line, v)
                self.hidden(v, ss.scrub_text(text, 2, [])[0], (line, sign))
                self.hidden(v, self.stream([text + "\n"]), (line, sign))

    def test_a_secret_name_where_the_value_goes(self):
        for line in NAME_FOR_A_VALUE:
            self.check(line, ("", ",", ";", "|", "&"))

    def test_every_shape(self):
        for line in FIFTH_REVIEW.values():
            self.check(line, ("", ",", "|"))

    def test_what_the_older_rules_mask_stays_masked(self):
        """The rules for NAME=value read the text first, so no shape can take a name away from them."""
        for shape in list(SHAPES.values()) + list(FIFTH_REVIEW.values()):
            v, w = self.value(), self.value()
            first = self.fill(shape.replace("%%", "%").replace("%s", "{V}") if "{V}" not in shape else shape, v)
            for sep in (" ", ",", ";", "|", "\n"):
                self.hidden(w, ss.scrub_text(first + sep + self.fill('smtp_{P}="{V}"', w), 2, [])[0], (shape, sep))

    def test_text_that_stays(self):
        for text in ("{T} := getToken()", "{P} := cfg.Password", 'printf "%s" file1name', "git config user.name bob7x", "wp config set WP_DEBUG true", "{P} for bob: ",
                     "{P}: {\n  required: true,\n  min: 8\n}", "gh {S} set {A} < file", "gh {S} set {A}", "db_{P}:\n  type: string\n  description: file2go here",
                     "variable \"{P}\" {\n  type = string\n}", "git config --list", "npm config get registry",
                     "printf 'PASS: %s\\n' \"$1\" || { printf 'FAIL: %s\\n' \"$1\"; exit 1; }"):
            text = self.fill(text, "")
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)
            self.assertEqual(self.stream([text]), text)


# The sixth reading (20fc4c49). {W} is a second value on the same line; {B} is a sign that made a value read as code.
SWALLOWED_NAME = ["x: {V}{B}{P} = {W}{B}{T}: {X}", "x: {V}{B}{T} = {W}{B}{P}: {X}", "x: {V}{B}{P} = {W}{B}{T} = {X}"]
READS_AS_CODE = ["{K}=abc{B}{V}", "{P} = abc{B}{V}", "  {P}: abc{B}{V}", "{K}={B}{V}", "  {P}: {B}{V}", "client_{S}={B}{V}", "x {P}=abc{B}{V} y", "api_{T}: {B}{V}"]
KEY_NAMES = ("CIVICRM_SITE", "CRED", "CIVICRM_SIGN", "SITE", "STRIPE", "RESEND", "SUPABASE", "SERVICE", "SSH", "GPG")
SIXTH_REVIEW = {
    "a nested block before value:": "db_{P}:\n  meta:\n    a: b\n    c: d\n  value: {V}",
    "a comment after the value": "db_{P}:\n  value: {V}  # note", "a comment after a quoted value": 'db_{P}:\n  value: "{V}" // the note of a person',
    "a block under value:": "db_{P}:\n  value: |\n    {V}", "a folded block": "db_{P}:\n  type: x\n  value: >-\n    {V}", "value: alone": "db_{P}:\n  value:\n    {V}",
    "a block's second line": "db_{P}:\n  value: |\n    first\n    {V}", "heredoc": 'variable "db_{P}" {\n  default = <<EOF\n{V}\nEOF\n}',
    "gh, -bV after the name": "gh {S} set {A} -b{V} --repo o/r", "gh, --repo before the name": "gh {S} set --repo o/r {A} --body {V}", "gh, -R before the name": "gh {S} set -R o/r {A} -b {V}",
    "add key, smtp_pass": '<add key="smtp_pass" value="{V}" />', "add key, user_pass": '<add key="user_pass" value="{V}" />', "add key, dbpw": '<add key="dbpw" value="{V}" />',
    "add key over two lines": '<add key="{K}"\n     value="{V}" />', "add key over three lines": '<add key="{K}"\n     type="x"\n     value="{V}" />',
    "JSON in a string, twice": '{"a": "{\\\\\\"{P}\\\\\\": \\\\\\"{V}\\\\\\"}"}', "a pair, a quote in the value": '{"name": "{K}", "value": "a\\"{V}"}',
    "a pair, a backslash in the value": '{"name": "{K}", "value": "a\\\\{V}"}', "a pair in a string": '{\\"name\\": \\"{K}\\", \\"value\\": \\"a\\\\\\"{V}\\"}',
}


class SixthReview(Hidden):
    stream = ThirdReview.stream

    def fill(self, line, v):
        for mark, text in (("{P}", "password"), ("{K}", "DB_" + "PASSWORD"), ("{S}", "secret"), ("{T}", "token"), ("{A}", "API" + "_KEY"), ("{V}", v)):
            line = line.replace(mark, text)
        return line

    def value(self):
        return "".join(secrets.choice(ALNUM) for _ in range(14)) + "7"

    def both(self, line, n=10, values=1):
        for _ in range(n):
            vs = [self.value() for _ in range(values)]
            text = self.fill(line, vs[0]).replace("{W}", vs[1] if values > 1 else "").replace("{X}", vs[2] if values > 2 else "")
            for out in (ss.scrub_text(text, 2, [])[0], self.stream([text + "\n"])):
                for v in vs[1:] or vs:
                    self.hidden(v, out, line)

    def test_a_value_does_not_swallow_the_name_of_the_next_setting(self):
        for line in SWALLOWED_NAME:
            for sign in "&,;|+/?!#(":
                self.both(line.replace("{B}", sign), 10, 3)

    def test_a_value_that_reads_as_code(self):
        for line in READS_AS_CODE:
            for sign in ("(", "[", "$", "%", "<", "{{"):
                self.both(line.replace("{B}", sign))

    def test_names_that_end_in_key(self):
        for name in KEY_NAMES:
            for last in ("_KEY", "_KEYS"):
                self.both(name + last + "={V}", 3)
                self.both("define('" + name + last + "', '{V}');", 3)

    def test_every_shape(self):
        for line in SIXTH_REVIEW.values():
            self.both(line)

    def test_code_and_references_stay(self):
        for text in ("{T} = get_{T}(request, user1)", '{P} = os.environ["X"]', "{T} = base64.b64encode(raw).decode()", "{P}=$DB_NAME", "{P}=$1", "{T}=$(gh auth {T})", "{P}: {{ db_{P} }}",
                     "{P} = $this->{P}", "{P}: <your {P}>", "{T} = %s", "{P}=%DB_NAME%", "{T} = {T}s[i+1]", "{S} = hashlib.sha256(seed).hexdigest()", "{P} = getpass.getpass()",
                     "SSH_KEY: string", "primary_key = True", 'db_{P}:\n  type: |\n    file2go here',
                     'gh {S} set --repo o/r {A} < file', '{"a": "{\\\\\\"b\\\\\\": \\\\\\"c1d2e3\\\\\\"}"}'):
            text = self.fill(text, "")
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)
            self.assertEqual(self.stream([text]), text)

    def test_salt_and_one_word_password_names(self):
        for name in ("SA" + "LT", "sa" + "lt", "admin" + "pass", "ADMIN" + "PASS", "ldap" + "pass", "admin" + "pw"):
            for line in ("%s={V}", "  %s: '{V}'", "'%s' => '{V}',", "%s|{V}"):
                self.both(line % name, 5)
        for text in ("salt = os.urandom(16)", "by" + "pass=true", "com" + "pass: north"):
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)

    def test_a_value_before_its_name_outside_a_tag(self):
        self.both('param value="{V}" name="{K}"')
        with unittest.mock.patch.object(ss, "VALUE_THEN_KEY", re.compile(r"(?!)")):
            v = self.value()
            self.assertIn(v, ss.scrub_text(self.fill('param value="{V}" name="{K}"', v), 2, [])[0])      # this rule alone holds it

    def test_code_keeps_its_backslashes(self):
        """Something else in the text is masked; every run of backslashes that is not in the mask is as it was written."""
        for before, after in (('run("a \\\\\\"b\\\\\\" c")', 'x = "\\\\\\\\"'), ('p = r"[\\\\\\\"]"', "q = '\\\\\\''"), ('{"a": "{\\\\\\"b\\\\\\": 1}"}', "")):
            v = self.value()
            line = self.fill("{K}={V}", v)
            want = "%s\n%s=%s\n%s" % (before, line.split("=")[0], ss._mask("field " + line.split("=")[0]), after)
            self.assertEqual(ss.scrub_text("%s\n%s\n%s" % (before, line, after), 2, [])[0], want)
        v = self.value()
        twice = self.fill('{"a": "{\\\\\\"{P}\\\\\\": \\\\\\"{V}\\\\\\", \\\\\\"b\\\\\\": 1}"}', v)
        self.assertIn('\\\\\\"b\\\\\\": 1}"}', ss.scrub_text(twice, 2, [])[0])
        self.hidden(v, ss.scrub_text(twice, 2, [])[0], twice)

    def test_a_password_of_digits_only(self):
        for line in ("{K}={V}", "  {P}: {V}", '"{P}": "{V}"', '{"{P}": {V}}', "{K}|{V}", "'{P}' => '{V}'", '{"name": "{K}", "value": "{V}"}'):
            v = "".join(secrets.choice("123456789") for _ in range(12))
            self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)
        for text in ("max_{T}s: 200000", "{P}_updated: 1735000000", "{P}: 8"):
            text = self.fill(text, "")
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text)

    def test_digits_only_in_structured_replies(self):
        name, d = "DB_" + "PASSWORD", "".join(secrets.choice("123456789") for _ in range(12))
        for obj in ({name: d}, {"name": name, "value": d}, {"key": name, "value": int(d)}, [{"option_name": "smtp_pass", "option_value": d}]):
            self.assertNotIn(d, str(ss.scrub_obj(obj, 2, [])[0]))
        for obj in ({"name": "LOG_LEVEL", "value": d}, {"name": name, "value": True}, {"name": name, "value": 8}):
            self.assertEqual(ss.scrub_obj(obj, 2, [])[0], obj)

    def test_the_padding_of_a_base64_value_is_no_name(self):
        for tail in ("+my" + "Token=", "/x" + "Password="):
            text = self.fill("{K}=", "") + self.value() + tail
            for after in ("", "\n"):
                self.assertNotIn(tail[1:-1], ss.scrub_text(text + after, 2, [])[0])

    def test_structured_replies(self):
        """Rows as lists, numbers, and a value one level below its name."""
        name, number = self.fill("{P}", ""), secrets.randbelow(9 * 10 ** 11) + 10 ** 11
        for _ in range(10):
            v = self.value()
            for obj in ({"rows": [["smtp_pass", v]]}, [[1, "db_" + name, v, "yes"]], {name: [v]}, {name: {"value": v}}, {name: number}, {"rows": [["smtp_pass", number]]}, ["--" + name, v]):
                out = str(ss.scrub_obj(obj, 2, [])[0])
                self.hidden(v, out, obj)
                self.assertNotIn(str(number), out)
        for obj in ([["id", "name"], ["smtp_pass", "db_host"]], {name: True}, {name: 8}, {"max_" + self.fill("{T}s", ""): 200000}, {name: ["DB_" + "PASSWORD", None]}):
            self.assertEqual(ss.scrub_obj(obj, 2, [])[0], obj)

    # Rules that no test held in place before: each of these fails when its rule is taken out.
    def test_a_piece_that_cannot_be_lined_up_is_masked_whole(self):
        """_after: when the text so far comes out changed by what follows it, the new piece is not shown."""
        lf = ss.LineFilter(2)
        lf.needles = []
        with unittest.mock.patch.object(lf, "_scrub", side_effect=lambda t: t if "+" not in t else "changed " + t):
            self.assertEqual(lf._after("shown ", "part + rest"), "<redacted:" + "split-line>")

    def test_the_named_rules_run_again_after_the_shapes(self):
        with unittest.mock.patch.object(ss, "_fields", wraps=ss._fields) as fields:
            ss.scrub_text(self.fill("{K}|{V}", self.value()), 2, [])
            self.assertEqual(fields.call_count, 2)

    def test_what_follows_a_mask_inside_a_value_is_judged(self):
        v = self.value()
        self.assertTrue(ss._shape_value("db_" + "password", "ab" + ss._mask("x") + v, True))
        self.assertFalse(ss._shape_value("db_" + "password", ss._mask("x") + " ", True))

    def test_password_from_stdin_is_no_value(self):
        text = self.fill("docker login --{P}-stdin registry4.example.com:5000", "")
        self.assertEqual(ss.scrub_text(text, 2, [])[0], text)

    def test_the_lines_kept_are_few(self):
        lf = ss.LineFilter(2)
        lf.needles = []
        lf.feed((self.fill("{P}:\n", "") * 40 + "\n" * 5).encode())
        self.assertLess(lf.context.count("\n"), 12)
        self.assertIn(self.fill("{P}:", ""), lf.context)

    def test_long_runs_stay_fast(self):
        p = self.fill("{P}", "")
        for text in ("otpauth://x?" * 20000, p + "=" + "a(" * 40000, p + "=$" + "aB" * 40000, ("<add key=" * 20000), (p + ":\n  value: |\n    a\n") * 3000,
                     "gh secret set " + "--a b " * 15000, "\\\\\\\"" * 20000,
                     '\\"value\\": \\"' + "\\" * 90, '\\"name\\": \\"DB_' + 'PASSWORD\\", \\"value\\": \\"' + "\\" * 20000 + "x"):
            start = time.monotonic()
            ss.scrub_text(text, 2, [])
            self.assertLess(time.monotonic() - start, 5, text[:20])
        start = time.monotonic()
        self.stream([(p + ":\n") * 10000])
        self.assertLess(time.monotonic() - start, 5)


# What the review of 24 Dec 2026 found. {S}: secret, {A}: API
SEVENTH_REVIEW = {
    "two fields, capitals": '{"Name":"{K}","Value":"{V}"}',
    "two fields, capitals, two lines": '{"Name":"{K}",\n "Value":"{V}"}',
    "key and value, capitals": '{"Key":"api_{T}","Value":"{V}"}',
    "parameter store": '{"Parameter":{"Name":"/prod/db_{P}","Type":"SecureString","Value":"{V}"}}',
    "a field between": '{"name":"{K}","type":"plain","value":"{V}"}',
    "a field between, value first": '{"value":"{V}","type":"plain","name":"{K}"}',
    "a nested field between": '{"name":"{K}","tags":["a",{"b":1}],"value":"{V}"}',
    "a comma after the last field": '{\n  "name": "{K}",\n  "type": "plain",\n  "value": "{V}",\n}',
    "ParameterKey": '{"ParameterKey":"{K}","ParameterValue":"{V}"}',
    "python": "{'name': '{K}', 'value': '{V}'}",
    "javascript": "{ name: '{K}', type: 'x', value: '{V}' }",
    "hcl": 'name  = "{K}"\nvalue = "{V}"',
    "yaml, a line between": "- name: {K}\n  type: x\n  value: {V}",
    "yaml, comma": "  name: {K},\n  value: {V},",
    "escaped json": '"{\\"Name\\":\\"{K}\\",\\"Type\\":\\"x\\",\\"Value\\":\\"{V}\\"}"',
    "cut before the end": '{"name":"{K}","type":"x","value":"{V}',
    "another key first": '{"key":"foo","name":"{K}","type":"x","value":"{V}"}',
    "another key between": '{"name":"{K}","key":"k1","value":"{V}"}',
    "drawn table": "\u2502 {P} \u2502 {V} \u2502",
    "drawn table, heavy": "\u2503 smtp_{P} \u2503 {V} \u2503",
    "drawn table, double": "\u2551 {P} \u2551 {V} \u2551",
    "drawn table, two words": "\u2502 {S} Key \u2502 {V} \u2502",
    "table, two words": "| API Key | {V} |",
    "table, client": "| Client {S} | {V} |",
    "bold name": "**API key**: {V}",
    "bold name, colon inside": "- **{P}:** {V}",
    "process.env": 'process.env.API_KEY = "{V}"',
    "import.meta.env": 'import.meta.env.VITE_API_KEY = "{V}"',
    "config.env": 'config.env.SECRET_KEY = "{V}"',
    "env. in yaml": "env.API_KEY: {V}",
    "psql -x": "option_name  | smtp_{P}\noption_value | {V}",
    "psql -x, a row between": "option_name  | smtp_{P}\nautoload     | yes\noption_value | {V}",
    "mysqladmin": "mysqladmin -u root {P} {V}",
    "useradd": "useradd -p {V} bob",
    "7z": "7z a -p{V} x.7z y",
    "zip": "zip -P {V} x.zip y",
    "ldapsearch": "ldapsearch -x -w {V} -b dc=x",
    "smbclient": "smbclient -U bob%{V} //h/s",
    "httpie": "http -a bob:{V} https://h.example",
    "xml, Name": '<Setting Name="Password">{V}</Setting>',
    "xml, Key and Value": '<add Key="DbPassword" Value="{V}" />',
    "drawn table, a value of words": "\u2502 {K} \u2502 ab {V} cd \u2502",
    "drawn table, a quoted name": "\u2502 '{K}' \u2502 {V} \u2502",
    "xml, property and value": 'property="{K}" value="{V}"',
    "xml, one attribute a line": '<add id="{K}"\n  a="x"\n  b="1"\n  value="{V}" />',
    "markdown, bold name": "**{P}**: {V}",
    "markdown, both bold": "**{P}:** **{V}**",
    "table, a name of two words": "| API Key | {V} |",
    "fallback, another name on the left": 'x = process.env.{K} || "{V}";',
    "fallback, no name on the left": "jwt.sign(p, process.env.JWT_SECRET ?? '{V}')",
    "fallback, python get": "x = os.environ.get('{K}') or '{V}'",
    "fallback, python index": "x = os.environ['{K}'] or '{V}'",
    "fallback, python default": "x = os.getenv('{K}', '{V}')",
    "fallback, deno": 'x = Deno.env.get("{K}") ?? "{V}"',
    "fallback, php": "$x = $_ENV['{K}'] ?? '{V}';",
    "fallback, a field": "connect(cfg.dbPassword || '{V}')",
    "php, value inside": "'{K}' => ['value' => '{V}'],",
    "php, array() inside": "'{K}' => array('type' => 'x', 'value' => '{V}'),",
    "php, value inside, one a line": "'{K}' => [\n  'type' => 'x',\n  'value' => '{V}',\n],",
    "xml, value inside a property": '<property name="{K}"><value>{V}</value></property>',
    "xml, value inside, one a line": '<property name="{K}">\n  <value>{V}</value>\n</property>',
    "a password after tests": "tests {P}: {V}",
    "a password after tests, and words": "tests {P}: {V} for bob",
    "a password beside a verdict": '{"user": "bob", "pass": "{V}", "fail": 3}',
    "a password in a table": "| bob | Pass | {V} |",
    "salt": "salt: {V},",
    "salt, quoted": '"encryption_salt": "{V}"',
}
SEVENTH_LEFT_ALONE = """\
field: 'email' | 'password' | 'confirm';
field: 'password' | 'confirmPassword';
salt: saltBase64,
encryption_salt: keyPair.salt, // Base64-encoded
salt: Uint8Array; // 16 bytes
f({ salt: salt1 });
{ pass: 'text-success', fail: 'text-danger' }
{ pass: 'PASS', warn: 'WARN' }
| Token expiry | PASS | FR-011 (from 005): 1 hour |
| Token expiry | PASS | FR-011 |
| build | PASS | 1a2b3c4d |
| node | PASS | v22.11.0-rc1 |
| All tests pass: 14/14 |
**Token Savings**: ~40,000/day
**API key**: ask the hub
- All tests pass: `docker compose exec x7`
(?:password|token|api[_-]?key)\\s*[:=]\\s*\\S{6,}
{"name": "LOG_LEVEL", "type": "x", "value": "debug7-abc"}
{"items": [{"name": "token"}, {"name": "color", "value": "blue-500x"}]}
{"value": "blue-500x", "name": "color"}, {"name": "token"}
name: "{K}", required: true }, { value: "blue-500x"
| API Key | string | the key |
\u2502 password \u2502 string \u2502
process.env.API_KEY = getKey();
process.env.NODE_ENV = 'test-7x9';
zip -r x.zip y
7z a x.7z y
useradd -p "$HASH" bob
mysqladmin -u root password
http -a "$U:$P" https://h.example"""


class SeventhReview(Hidden):
    """Two fields of one object, drawn tables, process.env, and code that must stay as it is."""
    stream, value = ThirdReview.stream, FourthReview.value

    def fill(self, line, v):
        for mark, text in (("{K}", "DB_" + "PASSWORD"), ("{P}", "pass" + "word"), ("{T}", "to" + "ken"), ("{S}", "Sec" + "ret"), ("{V}", v)):
            line = line.replace(mark, text)
        return line

    def test_every_shape_in_whole_text(self):
        for name, line in SEVENTH_REVIEW.items():
            for _ in range(20):
                v = self.value()
                self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], name)

    def test_every_shape_as_it_comes_in(self):
        """Line by line. A value that stands before its name in the same object is out by then, so that one shape is left out."""
        for name, line in SEVENTH_REVIEW.items():
            v = self.value()
            self.hidden(v, self.stream([x + "\n" for x in self.fill(line, v).split("\n")]), name)

    def test_what_is_left_alone(self):
        for line in self.fill(SEVENTH_LEFT_ALONE, "").split("\n"):
            self.assertEqual(ss.scrub_text(line, 2, [])[0], line)

    def test_only_the_value_beside_a_secret_name(self):
        v = self.value()
        text = self.fill('[{"name":"COLOR","type":"x","value":"blue-500x"},{"name":"{K}","type":"x","value":"{V}"},{"value":"red-900x","name":"C2"}]', v)
        out = ss.scrub_text(text, 2, [])[0]
        self.assertEqual(out, text.replace(v, ss._mask("field DB_" + "PASSWORD")))
        items = self.fill('- name: "LOG"\n  value: "blue-500x"\n- name: "{K}"\n  value: "{V}"\n- name: "C2"\n  value: "red-900x"\n', v)
        self.assertEqual(ss.scrub_text(items, 2, [])[0], items.replace(v, ss._mask("field DB_" + "PASSWORD")))

    def test_the_next_item_is_not_held_back(self):
        """Line by line, a name waits for its value no longer than its own item."""
        name = self.fill("- name: {K}\n", "")
        self.assertTrue(ss._still_open(name, "  type: x\n"))
        for after in ("- name: LOG\n", "- item\n", "\n", "name: LOG\n"):
            self.assertFalse(ss._still_open(name, after), after)

    def test_a_password_of_letters_beside_a_verdict(self):
        for line in ('{"pass": "{V}", "fail": "x"}', "tests pass: {V}", "| bob | Pass | {V} |"):
            v = "EkvLl" + "sdImuw" + "UsMgGq"
            self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)

    def test_two_fields_with_digits_only(self):
        d = "".join(secrets.choice("123456789") for _ in range(12))
        for line in ('{"Name":"{K}","Type":"x","Value":"{V}"}', '{"Name":"{K}","Type":"x","Value":{V}}', '{"Value":{V},"Name":"{K}"}'):
            self.hidden(d, ss.scrub_text(self.fill(line, d), 2, [])[0], line)

    def test_structured_two_fields(self):
        v, name = self.value(), "DB_" + "PASSWORD"
        for a, b in (("ParameterKey", "ParameterValue"), ("Name", "Value"), ("OptionName", "OptionValue")):
            self.hidden(v, str(ss.scrub_obj({a: name, "Type": "x", b: v}, 2, [])[0]), a)
        self.assertEqual(ss.scrub_obj({"username": "token", "value": "blue-500x"}, 2, [])[0], {"username": "token", "value": "blue-500x"})

    def test_a_salt_is_a_word_too(self):
        """A plain word, or a value that goes on after a comma, is the salt itself. Only a variable or a type is left alone."""
        small, big = ("".join(secrets.choice(a) for _ in range(14)) for a in (string.ascii_lowercase, string.ascii_uppercase))
        for name in ("pass" + "word_salt", "encryption_salt", "salt"):
            for sep in (": ", "=", " = "):
                for end in ("", ",", ";", "}", ")", " // note"):
                    for v in (small, big, "salt" + small) if end not in (",", ";") else ():      # a word and a code ending: a type, on main too
                        self.hidden(v[-14:], ss.scrub_text(name + sep + v + end, 2, [])[0], name + sep + "V" + end)
                    v = self.value()
                    for first in ("Monkey", "saltPepper", "string"):
                        self.hidden(v, ss.scrub_text(name + sep + first + "," + v + end, 2, [])[0], name + sep + first + ",V" + end)

    def test_a_command_over_numbered_lines(self):
        """grep -n, grep -C and cat -n each put their own prefix before the lines of one command."""
        for one, two in (("12:", "13:"), ("12-", "13-"), ("    12\t", "    13\t")):
            v = self.value()
            text = one + "curl \\\n" + two + "  -u %s:%s \\\n" % ("bob", v)
            self.hidden(v, ss.scrub_text(text, 2, [])[0], one)
            self.hidden(v, self.stream([x + "\n" for x in text.split("\n")]), one)

    def test_a_pattern_elsewhere_on_the_line(self):
        for line in ("| (?:a|b) | API Key | {V} |", "(?:a|b) **{P}**: {V}", "| (?:a|b) | {T} | {V} |"):
            v = self.value()
            self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)

    def test_an_object_inside_the_object(self):
        """Line by line, the same field name deeper down does not end the wait for the value."""
        for inside in ('  "Tags": {"Name": "x"},\n', '  "Tags": [\n    {\n      "Name": "x",\n      "Key": "y"\n    }\n  ],\n', '  "Tags": [],\n'):
            v = self.value()
            text = self.fill('{\n  "Name": "{K}",\n' + inside + '  "Value": "{V}"\n}\n', v)
            self.hidden(v, ss.scrub_text(text, 2, [])[0], "whole " + inside)
            self.hidden(v, self.stream([x + "\n" for x in text.split("\n")]), "by line " + inside)

    def test_the_next_object_is_not_waited_on(self):
        """Line by line, a name whose object is closed does not mask the plain value of the next one."""
        for end in ("},\n{\n", '"Name": "color",\n'):
            text = self.fill('"Name": "{K}",\n', "") + end + '"Name": "color",\n"Value": "dark blue"\n'
            self.assertIn("dark blue", self.stream([x + "\n" for x in text.split("\n")]), end)

    def test_a_bracket_in_the_middle_of_a_command(self):
        """Line by line, a line with a bracket does not cut a command that a backslash carries on."""
        for start, final in (("curl https://x.example/ ", "-u admin:{V}"), ("mysql -h db ", "-p{V}"), ("docker login r.example -u bot ", "-p {V}"), ("redis-cli -h db ", "-a {V}")):
            for middle in ("-h ${{H}}", "--x '[a]'", "--y (b)", "--z {{}}", "$(hostname)"):
                for lines in ((middle,), (middle, middle), ("--q", middle), (middle, "--q")):
                    v = self.value()
                    text = start + "\\\n" + "".join("  %s \\\n" % x.format() for x in lines) + "  " + final.replace("{V}", v) + "\n"
                    self.hidden(v, ss.scrub_text(text, 2, [])[0], "whole " + text.replace(v, "V"))
                    self.hidden(v, self.stream([x + "\n" for x in text.split("\n")]), "by line " + text.replace(v, "V"))

    def test_a_command_below_a_name_that_still_waits(self):
        for cmd in ("curl https://x.example/ \\\n  -h ${{H}} \\\n  -u admin:{V}\n", "mysql \\\n  --x '[a]' \\\n  -p{V}\n"):
            v = self.value()
            text = self.fill('"Name": "{K}",\n', v) + cmd.replace("{V}", v).replace("{{H}}", "{H}")
            self.hidden(v, self.stream([x + "\n" for x in text.split("\n")]), cmd)

    def test_a_bracket_in_a_yaml_item(self):
        for middle in ("description: (x)", "type: [a]", "note: '{{y}}'"):
            v = self.value()
            text = self.fill("- name: {K}\n  ", v) + middle + self.fill("\n  value: {V}\n", v)
            self.hidden(v, ss.scrub_text(text, 2, [])[0], "whole " + middle)
            self.hidden(v, self.stream([x + "\n" for x in text.split("\n")]), "by line " + middle)

    def test_a_password_that_looks_like_a_check(self):
        """Beside PASS only the whole of a known check or product name is shown."""
        caps = lambda n: "".join(secrets.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(n))
        low = lambda n: "".join(secrets.choice("bcdfghjkmnpqrstvwxz") for _ in range(n))
        num = lambda n: "".join(secrets.choice("23456789") for _ in range(n))
        for make in (lambda: "Node18!" + low(2), lambda: "Java17#" + low(3) + "!", lambda: "React19$" + low(3), lambda: self.value() + "Node18",
                     lambda: caps(4) + num(6) + low(2), lambda: "%s%s+%s%s+%s%s" % (caps(2), num(2), caps(2), num(4), caps(2), num(3)),
                     lambda: "v2.7-" + low(8), lambda: "SC-001" + self.value(), lambda: "v2-beta" + low(3) + num(3) + "!",
                     lambda: caps(6) + num(4)):
            for _ in range(20):
                v = make()
                text = "| db | PASS | %s |" % v
                self.hidden(v, ss.scrub_text(text, 2, [])[0], "whole")
                self.hidden(v, self.stream([text + "\n"]), "by line")

    def test_a_pattern_that_goes_on_in_the_next_string(self):
        code = (Path(ss.__file__).resolve().parent / "known_secrets_scan.py").read_text()
        rule = next(x for x in code.split("\n") if x.startswith("STRONG_SECRET_KEY = "))
        self.assertIn(rule, ss.scrub_text(code, 2, [])[0].split("\n"))
        for line in ('    r"|session|cookie|bearer|webhook|dsn|signing|salt|(?:^|_)(?:key|pat)"', '    r"|anon[_-]?key|site[_-]?key|client[_-]?id|(?:x|y)", re.I)'):
            self.assertEqual(ss.scrub_text(line, 2, [])[1], 0, line)
        for line in ('r"(?:a|b)" | API Key | {V} |', "| (?:a|b) | API Key | {V} |"):
            v = self.value()
            self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)

    def test_a_salt_that_goes_on(self):
        for v in ("".join(secrets.choice(string.ascii_lowercase) for _ in range(16)), self.value()):
            for line in ("{P}_salt: keyPair.salt, {V}", "| a | {P}_salt: string,{V}"):
                self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)
        self.assertEqual(ss.scrub_text(self.fill("{P}_salt: keyPair.salt,", ""), 2, [])[1], 0)

    def test_what_stands_beside_a_verdict(self):
        for word in ("SC-001/SC-002", "FR-011/012", "LCP-1.2s", "WCAG2.1AA", "v2-beta", "Node18", "OAuth2", "PostgreSQL16", "OAuth2Client"):
            for line in ("| lint | PASS | %s |", "tests PASS: %s", "checks pass: `%s`"):
                self.assertIn(word, ss.scrub_text(line % word, 2, [])[0], line % word)
        for _ in range(50):
            v = self.value()
            self.hidden(v, ss.scrub_text("| lint | PASS | %s |" % v, 2, [])[0], "a password in that place")

    def test_a_property_whose_value_has_a_type(self):
        v = self.value()
        self.hidden(v, ss.scrub_text(self.fill('<property name="{P}"><value type="string">{V}</value></property>', v), 2, [])[0], "typed")

    def test_a_star_inside_a_value(self):
        for line in ("| API Key | {V} |", "**{P}**: {V}", "**{P}:** **{V}**"):
            for stars in ("*", "**"):
                v = self.value()
                v = v[:9] + stars + v[10:]
                self.hidden(v, ss.scrub_text(self.fill(line, v), 2, [])[0], line)

    def test_a_repeated_line_is_judged_once_and_each_value_on_its_own(self):
        f = ss.LineFilter(2)
        f.needles = []
        start = time.monotonic()
        for line in ('"Name": "{P}",\n', "{P}:\n", '"Name": "{P}",\n"Type": "x",\n'):
            f.feed((self.fill(line, "") * 12000).encode())
        self.assertLess(time.monotonic() - start, 5)
        for _ in range(600):                            # more lines than it remembers
            v = self.value()
            self.hidden(v, f.feed((self.fill("{K}={V}", v) + "\n").encode()).decode(), "after many")

    def test_a_label_holds_a_plain_name_only(self):
        v = self.value()
        for key in ("DB_" + "PASSWORD", "pw" + "d", "to" + "ken"):
            for sep in ("=", ": ", ":", " ", " = '"):
                for a, b in (("Name", "Value"), ("key", "Value"), ("name", "value")):
                    pair = {a: key + sep + v, b: "abcdef9"}
                    self.hidden(v, str(ss.scrub_obj(pair, 2, [])[0][b]), a + sep)
                    if sep != " ":
                        self.hidden(v, str(ss.scrub_obj(pair, 2, [])[0]), a + sep)
                        self.hidden(v, ss.scrub_text('{"%s": "%s", "%s": "abcdef9"}' % (a, pair[a], b), 2, [])[0], a + sep)
        self.assertEqual(ss._mask("field $databases[a.b].c-d"), "<redacted:" + "field $databases[a.b].c-d>")

    def both_ways(self, text):
        return (("whole", ss.scrub_text(text, 2, [])[0]), ("line by line", self.stream(text.splitlines(True))))

    def test_a_comment_or_a_block_between_name_and_value(self):
        for shape in ("- name: {K}\n  # from the vault\n  value: {V}\n", "- name: {K}  # main\n  value: {V}\n", "    - name: {K}\n      # a\n      # b\n      value: \"{V}\"\n",
                      "- name: {K}\n  value: |\n    {V}\n", "- name: {K}\n  value: >-\n    abc\n    {V}\n", "- name: {K}\n  # c\n  value: |\n    {V}\n",
                      "12:- name: {K}\n13:  value: |\n14:    {V}\n"):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.hidden(v, out, how + " " + shape)
        v = self.value()
        text = self.fill("- name: {K}\n  value: |\n    ${{K}}\n  other: {V}\n", v)
        for how, out in self.both_ways(text):
            self.assertEqual(out, text, how)

    def test_a_value_in_a_list(self):
        for shape in ('{"{K}": ["{V}"]}', '{"{K}": ["abc", "{V}"]}', '{\n  "{K}": [\n    "{V}"\n  ]\n}\n', '{\n  "{K}": [\n    "abc",\n    "{V}"\n  ]\n}\n', "{K}: [{V}, x]\n",
                      "'{K}' => ['{V}'],\n", "'{K}' => array('{V}'),\n", '{"name": "{K}", "value": ["{V}"]}', '{\n  "name": "{K}",\n  "value": [\n    "{V}"\n  ]\n}\n',
                      '{"Name": "{K}", "Type": "x", "Values": ["{V}"]}', '{"value": ["{V}"], "name": "{K}"}'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.hidden(v, out, how + " " + shape)
        v = self.value()
        for shape in ("'{K}' => ['required', 'min:8', 'confirmed'],\n", '{"name": "{K}", "tags": ["a1b2c3d4e5f6"]}', '{"name": "{K}"}, {"name": "color", "value": ["{V}"]}',
                      '[{"name": "color", "value": ["{V}"]}, {"name": "{K}"}]'):
            text = self.fill(shape, v)
            self.assertEqual(ss.scrub_text(text, 2, [])[0], text, shape)

    def test_a_long_list_and_lists_inside_blocks(self):
        filler = ", ".join('"abc"' for _ in range(1200))
        lines = "".join('    "abc",\n' for _ in range(600))
        for shape in ('{"{K}": [' + filler + ', "{V}"]}', '{\n  "{K}": [\n' + lines + '    "{V}"\n  ]\n}\n', '{"{K}": ["' + "ab " * 1330 + '", "{V}"]}',
                      '{\n  "name": "{K}",\n  "value": [\n    "abc",\n    "abd",\n    "{V}"\n  ]\n}\n', '{\n  "{K}": ["abc",\n    "abd",\n    "{V}"]\n}\n',
                      '{\n  "name": "{K}",\n  "value": ["abc",\n    "{V}"]\n}\n'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.hidden(v, out, how + " " + shape[:60])
        one, two = self.value(), self.value()       # a name and a block inside the block of another name: both values, and nothing is said twice
        text = self.fill("- name: {K}\n  value: |\n    - name: {K}\n      value: |\n        ", "") + one + "\n    " + two + "\nlast: line\n"
        for how, out in self.both_ways(text):
            self.hidden(one, out, how)
            self.hidden(two, out, how)
            self.assertEqual(out.count("last: line"), 1, how)
            self.assertEqual(out.count("\n"), text.count("\n"), how)
        text = self.fill('{K} = [\n  "abc",\n', "") + "".join('x%d = "%s"\n' % (i, self.value()) for i in range(400))        # nothing closes it: what stands far below is not its value
        self.assertEqual(ss.scrub_text(text, 2, [])[0].splitlines()[-1], text.splitlines()[-1])

    def test_a_note_on_the_opening_line_and_lists_in_other_languages(self):
        for shape in ('{K} = [  # note\n  "{V}",\n]\n', '"{K}": [ // note\n  "{V}"\n]\n', '{K}: # note\n  # more\n  {V}\n', '{K}: | # note\n  {V}\n', '{K}: |2-\n  {V}\n',
                      '- name: {K}\n  value: | # note\n    {V}\n', '- name: {K}\n  value: |- # x\n    {V}\n', '- name: {K}\n  value: |2-\n    {V}\n',
                      '- key: {K}\n  values: ["{V}"]\n', '- key: {K}\n  values:\n    - {V}\n', '- name: {K}\n  values:\n  - abc\n  - {V}\n',
                      "${K} = ['{V}'];\n", "${K} = array('{V}');\n", 'String[] {K} = {"{V}"};\n', '${K} = @("{V}")\n', "$c['{K}'] = ['{V}'];\n"):
            for _ in range(5):
                v = self.value()
                for how, out in self.both_ways(self.fill(shape, v)):
                    self.hidden(v, out, how + " " + shape[:60])
        for text in ("sec" + "rets:\n  - db_" + "password\n  - api_" + "key_2\n", "salt: saltBytes, iterations: 100000, hash: 'SHA-256'\n", "key: value\nvalues: [a1b2c3d4e5f6]\n"):
            for how, out in self.both_ways(text):
                self.assertEqual(out, text, how)

    def test_code_beside_a_salt_and_a_raw_pattern(self):
        for text in ("salt: saltValue, iterations: 100000\n", "encryption_salt: keyPair.salt, iv: keyPair.iv\n", "  salt: Uint8Array, iv: Uint8Array\n",
                     'KEYS = r"(?:^|_)key|' + 'password|secret_value"\n'):
            for how, out in self.both_ways(text):
                self.assertEqual(out, text, how)
        v = self.value()
        for text in ("salt: saltValue, iv: " + v, "salt: saltValue, " + v, 'KEYS = r"(?:^|_)key|' + "password|" + v + '"'):
            self.hidden(v, ss.scrub_text(text, 2, [])[0], text[:12])

    def test_objects_notes_and_many_names_around_a_list(self):
        tags, keys = ", ".join('{"key": "t%d"}' % i for i in range(12)), "".join('"key": "t%d", ' % i for i in range(9))
        thing = '  {\n    "label": "x"\n  },\n'
        for shape in ('{"name": "{K}", "tags": [' + tags + '], "value": ["{V}"]}\n', '"name": "{K}", ' + keys + '"value": ["{V}"]\n', '"name": "{K}",\n' + keys.replace(", ", ",\n") + '"value": [\n  "{V}"\n]\n',
                      '"{K}": [\n' + thing + '  "{V}"\n]\n', '"{K}": [\n' + thing * 3 + '  {\n    "a": [\n 1\n ]\n },\n  "{V}"\n]\n', '"name": "{K}",\n"value": [\n' + thing + '  "{V}"\n]\n',
                      '"name": "{K}",\n"tags": [\n' + thing + '],\n"value": [\n  "{V}"\n]\n', '{K} = [  # the old ] list\n  "{V}"\n]\n', '{K} = [\n  # the old ] list\n  "{V}"\n]\n', '"{K}": [ // was ] here\n  "{V}"\n]\n',
                      '{K} = [\n  "a", /* ] */\n  "{V}"\n]\n', '"{K}": [\n  }\n  "{V}"\n]\n', "- name: {K}\n  values:\n    - abc\n    # c\n    - {V}\n", "- name: {K}\n  values:\n" + "    - abc\n" * 300 + "    - {V}\n",
                      "declare -a {K}=( # n\n  {V}\n)\n", "{K}=(\n  {V}\n  b\n)\n", 'String[] {K} = new String[] {"{V}"};\n', 'var {K} = new[] { "{V}" };\n', 'var {K} = new string[] {\n  "{V}"\n};\n',
                      'var {K} = new List<string> { "a", "{V}" };\n', '{K} = List.of("{V}");\n', '{K} = Arrays.asList(\n  "a",\n  "{V}");\n', 'const {K} = new Set(["{V}"]);\n', "${K} = array( // n\n  'first' => '{V}',\n);\n"):
            for _ in range(3):
                v = self.value()
                for how, out in self.both_ways(self.fill(shape, v)):
                    self.hidden(v, out, how + " " + shape[:70])
        after = self.value()                        # the list is closed: the next line is not in it
        for shape in ('"{K}": [\n' + thing + ']\n', '"{K}": [\n  "a" # ( \n]\n'):
            for how, out in self.both_ways(self.fill(shape, "") + '"' + after + '"\n'):
                self.assertIn(after, out, how + shape[:30])

    def test_a_list_that_stands_in_a_comment(self):
        for shape in ('# {K}s = ["{V}"]\n', '// "{K}s": ["{V}"]\n', '/* "{K}s": ["{V}"] */\n', '  # {K}s: ["a", "{V}"]\n', 'x = 1  # {K}s = ["{V}"]\n', '# "{K}s": [\n#   "a",\n#   "{V}"\n# ]\n',
                      '// "{K}s": [\n//   "{V}",\n//   "b"\n// ]\n', '# "name": "{K}",\n# "value": [\n#   "{V}"\n# ]\n', '// {"name": "{K}", "value": ["{V}"]}\n'):
            for _ in range(5):
                v = self.value()
                for how, out in self.both_ways(self.fill(shape, v)):
                    self.assertNotIn(v, out, how + shape)
        for plain in ("# values: [a, b]\nplain\nmore text\n", "// value: [ a\nnext\nb ]\n", '# "value": [\nx\ny\n'):       # its bracket is blanked in the calm text: no error, no change
            for how, out in self.both_ways(plain):
                self.assertEqual(plain, out, how)

    def test_a_list_over_lines_that_end_in_a_backslash(self):
        v = self.value()
        text = self.fill("curl https://x.example \\\n -d '{\"{K}s\": [ \\\n {\"a\": [ \\\n" + "".join(" %d, \\\n" % i for i in range(7)) + " 8 ]}, \\\n \"{V}\" \\\n ]}'\n", v)
        for how, out in self.both_ways(text):
            self.assertNotIn(v, out, how)

    def test_a_list_whose_bracket_stands_on_its_own_line(self):
        for shape in ('var {K}s = new List<string>\n{\n    "a",\n    "{V}"\n};\n', 'var {K}s = new[]\n{\n    "a",\n    "{V}"\n};\n', '\t{K}s: []string{\n\t\t"a",\n\t\t"{V}",\n\t},\n', '{K}s := []string{"a", "{V}"}\n',
                      "{K}S = (\n    'a',\n    '{V}',\n)\n", '"name": "{K}",\n"value": [  # the old ] one\n  "a",\n  "{V}"\n]\n', '"{K}s": [ /* the old\n "{V}"\n]\n'):
            for _ in range(5):
                v = self.value()
                for how, out in self.both_ways(self.fill(shape, v)):
                    self.assertNotIn(v, out, how + shape)

    def test_brackets_in_a_comment_over_several_lines(self):
        for shape in ('"{K}s": [ /* the old\n  a ] one */\n  "a",\n  "{V}"\n]\n', '"{K}s": [\n  /* the old\n     x\n     y\n     one ] was\n     here ] */\n  "a",\n  "{V}"\n]\n', '"{K}s": [ /* the old [\n  one ] ] */\n  "a",\n  "{V}"\n]\n',
                      '"name": "{K}",\n"value": [ /* old\n  ]\n */\n  "{V}"\n]\n', '"{K}s": [ /* never ended\n  ]\n  "{V}"\n', '# "{K}s": [\n#   ["a"\n#    ],\n#   "{V}"\n# ]\n'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.assertNotIn(v, out, how + shape)
        for how, out in self.both_ways(self.fill("const {K}s = [\n  'a' /* x\n */ ];\nls dist/* [b]\n" + "plain line [1] here\n" * 50 + "the end\n", "")):
            self.assertIn("plain line [1] here\nthe end", out, how)

    def test_a_slash_star_that_is_no_comment(self):
        for top in ("ls -d /*\n", "rm -rf /tmp/a /*\nout\n", "ls -d /*\n*/5 * * * * root job\n"):
            for shape in ('"{K}s": [ # old ]\n  "{V}"\n]\n', '"{K}s": [ // old ]\n  "a",\n  "{V}"\n]\n', '"{K}s": [ /* old ] */\n  "a",\n  "{V}"\n]\n', '"name": "{K}",\n"value": [ # old ]\n  "{V}"\n]\n'):
                v = self.value()
                for how, out in self.both_ways(self.fill(top + shape, v)):
                    self.assertNotIn(v, out, how + top + shape)

    def test_a_comment_that_ends_on_a_line_of_its_own(self):
        for shape in ('"{K}s": [ /* a\n b */\n  [\n  "k" /* c */ ],\n  "{V}"\n]\n', '"{K}s": [ /* a\n b */\n  [\n 1,\n 2,\n  3 /* c */ ],\n  4,\n  "{V}"\n]\n'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.assertNotIn(v, out, how + shape)

    def test_two_comments_around_a_bracket(self):
        for shape in ('"{K}s": [ /* a\n b */\n [ /* c\n d */ 1 ],\n "{V}"\n]\n', '"{K}s": [ /* a\n b */\n [ 1,\n /* c\n d */\n 2 ],\n "{V}"\n]\n', '"{K}s": [ /* a\n b */ [\n 1, /* c ]\n d ] */\n 2 ],\n 3,\n "{V}"\n]\n',
                      '"{K}s": [ /* a\n b */\n [\n 1 /* c\n d */ ], /* e\n f */\n "{V}"\n]\n', 'ls -d /*\n"{K}s": [ /* a\n ] b */\n "{V}"\n]\n', 'ls -d /* x\n{K}s = [\n /* old ]\n one ] */\n "{V}"\n]\n'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape, v)):
                self.assertNotIn(v, out, how + shape)

    def test_lines_after_such_a_list_pass(self):
        for shape in ('"{K}s": [ /* the old\n one */\n "{V}",\n "b"\n]\n', '{K}: [ /* a\n b */\n "{V}"\n]\n'):
            v = self.value()
            for line in ("DB_HOST=db.internal.example\n", "2026-12-01 INFO [x] started a=b\n"):
                for how, out in self.both_ways(self.fill(shape, v) + line * 50):
                    self.assertNotIn(v, out, how + shape)
                    self.assertEqual(out.count(line), 50, how + shape)

    def test_a_list_that_stands_in_a_comment_ends_there(self):
        for shape in ('# {K}s = [\n#   "{V}",\n# ]\n', '// {K}s: [\n//   "{V}"\n// ]\n'):
            v = self.value()
            for how, out in self.both_ways(self.fill(shape + "plain_line_one\nplain_line_two\n", v)):
                self.assertNotIn(v, out, how + shape)
                self.assertIn("plain_line_one\nplain_line_two", out, how + shape)

    def test_the_nearest_name_in_the_object_counts(self):
        text = self.fill('{"name": "{K}", "name": "site_title", "value": ["Blue7Kettle42"]}\n', "")
        for how, out in self.both_ways(text):
            self.assertIn("Blue7Kettle42", out, how)

    def test_lines_after_a_list_that_is_never_closed(self):
        f = ss.LineFilter(2)
        f.needles = []
        out = b"".join(f.feed(x.encode()) for x in ["const secrets = [\n"] + ["1) step done\n"] * 600 + ["the end\n"]).decode()
        self.assertIn("the end", out)
        self.assertNotIn("withheld", out)

    def test_a_passphrase_that_looks_like_a_numbered_name(self):
        for shape in ("API_KEY:\n  {V}\n", "API_KEY: |\n  {V}\n", "API_KEY:\n  - {V}\n", "- name: API_KEY\n  value: |\n    {V}\n", '{"API_KEY": ["{V}"]}\n', '"JWT_SECRET": [\n  "{V}"\n]\n'):
            for _ in range(5):
                v = "".join(secrets.choice(string.ascii_lowercase) for _ in range(6)) + "-river-sec" + "ret-lamp-" + str(10 + secrets.randbelow(90))
                for how, out in self.both_ways(shape.replace("{V}", v)):
                    self.assertNotIn(v, out, how + shape)

    def test_brackets_without_end_are_withheld_line_by_line(self):
        f = ss.LineFilter(2)
        f.needles, v, start = [], self.value(), time.monotonic()
        out = b"".join(f.feed(x.encode()) for x in [self.fill('"{K}": [\n', "")] + ["{\n"] * 3000 + ['"%s"\n' % v])
        self.assertNotIn(v, out.decode())
        self.assertIn("withheld", out.decode())
        self.assertLess(time.monotonic() - start, 5)

    def test_many_fields_stay_fast(self):
        k = self.fill("{K}", "")
        for text in ('"name":"%s",' % k * 8000, '"value":"a-7xyz1",' * 8000, '{"name":"%s","value":' % k * 4000, 'name = "%s"\n' % k * 8000, "\u2502 " * 40000,
                     "| API Key " * 10000, "**API " * 15000, "zip -r a " * 10000, "7z a " * 13000, "option_name | %s\n" % k * 8000, '"%s": [' % k * 8000, '"name":"%s","value":["x' % k * 3000, "' \"%s\": [\n" % k * 4000, "salt: saltValue, " + "a:bytes" * 40 + "!", '"name":"%s",\n"value": [ a,\n' % k * 3000, "salt: saltBytes, " + "g:org.springframework" * 40 + " !", "- key: %s\nvalues: [\n" % k * 2000, "- key: %s\n  values:\n  - a\n" % k * 3000, "%s: | # c\n" % k * 4000, "(?:" + "a|token|b7-xyz" * 8000, "env." * 30000 + "KEY=1", '"%s": [ ' % k * 4000 + "\n", '"name":"a","value": [ ' * 3000 + "\n", "%s = new " % k * 6000 + "\n", "%s=( " % k * 6000 + "\n",
                     "%s: " % k + "[" * 60000 + "}" * 60000 + "\n", "%s = new " % k + "a<" * 60000 + "\n", "%s: [ # " % k * 6000 + "\n", '"%s": [ ' % k + " /* a" * 40000 + "\n", "%s = new List<string>\n" % k * 8000):
            start = time.monotonic()
            try:
                ss.scrub_text(text, 2, [])
            except ValueError:          # past the work limit: the callers withhold the text
                pass
            self.assertLess(time.monotonic() - start, 5, text[:20])


if __name__ == "__main__":
    unittest.main()
