#!/usr/bin/env python3
"""settings_value.py: print ONE harmless value (a log level, a version, a port) out of a settings file, by its exact name.

Use when: settings_names.py hid a settings file's values and you need one of them that is not a password, key, token or login.
Usage: settings_value.py FILE NAME            FILE is a local settings file
       some command | settings_value.py - NAME      the output of a command that prints settings (docker inspect, occ config:list)

It refuses, and prints no part of the value, when the name says password, secret, token, key, salt or login; when the value is a known
secret, has the shape of one, looks random, holds a login in a web address, or is also the value of a secret-looking name in the same text;
and when the name is not there or stands there more than once with different values. A command that prints only the value, without a
name beside it (occ config:system:get loglevel), is shown only when it is a number, a version, yes or no, or a common level word.
Exit code: 0 printed, 1 refused or not found, 2 wrong use.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import secret_scrubber as ss  # noqa: E402

MORE_SECRET_NAMES = re.compile(r"pass|pwd|(?:^|[_.-])pw(?:$|[_.-])|secret|token|key|salt|credential|cookie|nonce|psk|auth|login|cert|signature|dsn|"
                               r"conn(?:ection)?_?str|webhook|private|seed|mnemonic|(?:^|[_.-])pin(?:$|[_.-])|otp", re.I)
PLAIN = re.compile(r"[\w ./:,+@~*\\-]{1,200}")
BARE = re.compile(r"[+-]?\d{1,6}|v?\d{1,4}(?:\.\d{1,6}){1,4}(?:[-+.](?:rc|beta|alpha|dev)\.?\d*)?|true|false|yes|no|on|off|null|none|"
                  r"debug|info|notice|warn(?:ing)?|error|critical|fatal|trace|production|development|staging|test", re.I)
_Q = r"\\?[\"']?"


def secret_name(name):
    return bool(MORE_SECRET_NAMES.search(name)) or ss.secret_name(name)[0]


def pairs(text):
    """Every (name, value) in the text: NAME=v, name: v, 'name' => 'v', define('NAME', 'v'), $a['b']['name'] = 'v', <name>v</name>, name|v."""
    rx = re.compile(r"(?<![\w.-])" + _Q + r"(?P<n>[A-Za-z_][\w.-]{0,80})" + _Q + r"\s*\]?\s*(?:=>|:=|=|:(?!//)|,|\||\t)[ \t]*"
                    r"(?P<v>\\?\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|[^\n]*)")
    for line in text.split("\n"):
        line, pos = line.rstrip("\r"), 0
        while True:
            m = rx.search(line, pos)
            if not m:
                break
            yield m.group("n"), clean(m.group("v"))
            # inside a line of JSON or a list of settings the next pair starts after this value; a bare value may hold the next one
            pos = m.end() if m.group("v")[:1] in ("\"", "'", "\\") else max(m.start("v"), m.start() + 1)
        for m in re.finditer(r"<([A-Za-z_][\w.-]{0,80})>([^<\n]*)</", line):
            yield m.group(1), m.group(2).strip()


def clean(value):
    v = value.strip()
    m = re.match(r"(\\?[\"'])(.*?)\1", v)
    if m:
        return m.group(2)
    v = re.split(r"\s+(?:#|//|;)", v)[0]
    return re.sub(r"[\s,;)\]}\"']+$", "", v)


def looks_random(value):
    for part in re.findall(r"[A-Za-z0-9]+", value):
        kinds = sum(bool(re.search(k, part)) for k in ("[a-z]", "[A-Z]", "[0-9]"))
        if (len(part) >= 8 and kinds == 3) or (len(part) >= 12 and kinds >= 2 and re.search(r"\d", part)) or ss._jumbled(part):
            return True
        if len(part) >= 24 or (len(part) >= 9 and part.isdigit()):
            return True
    return False


def refusal(name, value, text_pairs, needles):
    """Why this value is not shown, or None."""
    if not value:
        return None
    if not PLAIN.fullmatch(value):
        return "it holds signs that a log level, a version or a path does not have"
    if re.search(r"://[^/\s]*@", value) or re.search(r"[^\s:/@]+:[^\s:/@]+@", value):
        return "it holds a login"
    if looks_random(value):
        return "it looks random, like a key"
    if any(value == v and secret_name(n) for n, v in text_pairs):
        return "a password, key or token in the same text has this value"
    if ss.scrub_text("%s=%s" % (name, value), 2, needles)[1]:
        return "it has the shape of a secret or is a known one"
    return None


def main(argv):
    if len(argv) != 2 or argv[0].startswith("--"):
        sys.stderr.write("usage: settings_value.py FILE|- NAME\n")
        return 2
    source, name = argv
    if not re.fullmatch(r"[A-Za-z_][\w.-]{0,80}", name):
        sys.stderr.write("settings_value: NAME must be one exact setting name\n")
        return 2
    if secret_name(name):
        sys.stderr.write("settings_value: refused, the name %s says password, key, token or login. Its value is never shown to a lane.\n" % name)
        return 1
    try:
        if source == "-":
            text = sys.stdin.buffer.read(20_000_000).decode("utf-8", "replace")
        else:
            with open(source, encoding="utf-8", errors="replace") as fh:
                text = fh.read(20_000_000)
    except OSError as exc:
        sys.stderr.write("settings_value: cannot read the file (%s)\n" % exc.strerror)
        return 1
    found = list(pairs(text))
    values = list(dict.fromkeys(v for n, v in found if n == name))
    if not values and source == "-" and len(text.split("\n")) <= 2 and BARE.fullmatch(text.strip()):
        print(text.strip())
        return 0
    if not values:
        sys.stderr.write("settings_value: %s is not there as a name with a value beside it\n" % name)
        return 1
    if len(values) > 1:
        sys.stderr.write("settings_value: %s stands there %d times with different values; none is shown\n" % (name, len(values)))
        return 1
    why = refusal(name, values[0], found, ss.known_needles())
    if why:
        sys.stderr.write("settings_value: refused, the value of %s is not shown: %s\n" % (name, why))
        return 1
    print(values[0])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except BaseException as exc:    # noqa: BLE001 - never a traceback: it could quote the text
        sys.stderr.write("settings_value: failed (%s); nothing is shown\n" % type(exc).__name__)
        sys.exit(1)
