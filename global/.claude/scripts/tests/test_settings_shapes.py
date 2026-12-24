"""Settings-file shapes in secret_scrubber.py (Jonathan, 23 Dec 2026: a password never reaches a lane's screen).

Use when: you change how secret_scrubber.py finds a value in a settings file, a database row, XML or a command line.
Every value is made up at test time, so nothing here is in a known-secrets list and the shape alone must catch it.
"""
import os
import secrets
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


class SettingsShapes(unittest.TestCase):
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
            self.assertNotIn(value, new, name)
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
            self.assertNotIn(value, self.scrub(SHAPES[name] % value), name)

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
        for part in ("pass.", "--password ", "password='", "sshpass -p ", "curl -u ", "<password>\n"):
            cases[repr(part) + " repeated"] = part * (100000 // len(part))
        for name, text in cases.items():
            start = time.monotonic()
            self.scrub(text)
            self.assertLess(time.monotonic() - start, 4, name)

if __name__ == "__main__":
    unittest.main()
