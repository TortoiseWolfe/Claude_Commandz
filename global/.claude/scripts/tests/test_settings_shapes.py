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


if __name__ == "__main__":
    unittest.main()
