#!/usr/bin/env python3
"""settings_value.py: print ONE harmless value (a log level, a version, a port) out of a settings file, by its exact name.

Use when: settings_names.py hid a settings file's values and you need one of them that is not a password, key, token or login.
Usage: settings_value.py FILE NAME            FILE is a local settings file
       some command | settings_value.py - NAME      the output of a command that prints settings (docker inspect, occ config:list)

It refuses, and prints no part of the value, when the name says password, secret, token, key, salt or login; when the value is a known
secret, has the shape of one, looks random, holds a login in a web address, or is also the value of a secret-looking name in the same text;
when the name only says "value" (value, val, data, content, default), or when a setting around it has a secret-looking name (the key it
stands under, or the name: or key: beside it); when the file is a .pgpass, .netrc or .htpasswd;
and when the name is not there or stands there more than once with different values. A command that prints only the value, without a
name beside it (occ config:system:get loglevel), is shown only when it is a number, a version, yes or no, or a common level word.
Exit code: 0 printed, 1 refused or not found, 2 wrong use.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import secret_scrubber as ss  # noqa: E402
import settings_names as sn  # noqa: E402

MORE_SECRET_NAMES = re.compile(r"pass|pwd|(?:^|[_.-])pw(?:$|[_.-])|secret|token|key|salt|credential|cookie|nonce|psk|auth|login|cert|signature|dsn|"
                               r"conn(?:ection)?_?str|webhook|private|seed|mnemonic|(?:^|[_.-])pin(?:$|[_.-])|otp", re.I)
PLAIN = re.compile(r"[\w ./:,+@~*\\-]{1,200}")
BARE = re.compile(r"[+-]?\d{1,6}|v?\d{1,4}(?:\.\d{1,6}){1,4}(?:[-+.](?:rc|beta|alpha|dev)\.?\d*)?|true|false|yes|no|on|off|null|none|"
                  r"debug|info|notice|warn(?:ing)?|error|critical|fatal|trace|production|development|staging|test", re.I)
_Q = r"\\?[\"']?"
NO_NAME = {"value", "val", "values", "data", "content", "contents", "default"}      # the setting's real name stands somewhere else
# The same three kinds of file by what is in them: a copy under another name, or the text on standard input.
LOGIN_LINES = re.compile(r"^[^:\s#]{1,200}:(?:\d{1,5}|\*):[^:\n]{1,100}:[^:\n]{1,100}:\S|^\s*(?:machine\s+\S+|default)(?:\s+(?:login|account|password)\b|\s*$)"
                         r"|^\s*(?:login|password|account)[ \t]+\S+[ \t]*$|^[^:\s]{1,200}:(?:\$\w{1,6}\$|\{\w{3,8}\})", re.M)
NAMELESS_FILE = re.compile(r"\.?(?:pgpass|netrc|htpasswd)(?:[.~-][\w.~-]*)?", re.I)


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


def _names_beside(obj):
    """What the name: or key: fields of one object hold."""
    return [v for k, v in obj.items() if ss.NAME_KEY.search(str(k)) and isinstance(v, str)]


class Twice(ValueError):
    pass


def _load(text):
    """json.loads, but a key that stands twice in one object is an error: the first one would be dropped unseen."""
    def once(items):
        if len({k for k, _ in items}) < len(items):
            raise Twice("a key stands twice")
        return dict(items)
    return json.loads(text, object_pairs_hook=once)


def _walk_json(obj, name, above, seen):
    """Every place where name stands as a setting: seen gets True when something around it has a secret-looking name, else False. JSON kept
    as text inside a value ("{\\"password\\": ...}" or NAME={...}) is opened as well."""
    if isinstance(obj, dict):
        around = above + _names_beside(obj)
        for k, v in obj.items():
            if str(k) == name:
                seen.append(any(map(secret_name, around)))
            _walk_json(v, name, around + [str(k)], seen)
    elif isinstance(obj, list):
        for v in obj:
            _walk_json(v, name, above, seen)
    elif isinstance(obj, str):
        lead = re.match(r"\s*([A-Za-z_][\w.-]{0,80})\s*[=:]\s*", obj)
        if lead and lead.group(1) == name:
            seen.append(any(map(secret_name, above)))
        opened = False
        for text, names in ((obj, above), (obj[lead.end():], above + [lead.group(1)]) if lead else ("", above)):
            if text.lstrip()[:1] in ("{", "["):
                try:
                    inner = _load(text)
                except ValueError:
                    continue
                _walk_json(inner, name, names, seen)
                opened = True
                break
        # the name stands in this text in a way the walk cannot follow: what is around it there is not known
        if not opened and any(n == name for n, _ in pairs(obj[lead.end():] if lead and lead.group(1) == name else obj)):
            seen.append(True)


def _names_on(line):
    return [n for n, _ in pairs(line)] + re.findall(r"<([A-Za-z_][\w.-]{0,80})", line)


def _indent(line):
    return len(re.match(r"[\s-]*", line.expandtabs(8)).group(0))


def under_secret(text, name):
    """True when a setting around this one has a secret-looking name: the key or section it stands under, another name on its line, or the
    name: or key: field beside it. password: { current: v }, - name: DB_PASSWORD / setting: v."""
    try:
        obj = _load(text)
    except Twice:
        return True                     # which of the two counts, and what the first one held, is not known
    except (ValueError, RecursionError):
        obj = None
    if obj is not None:
        seen = []
        _walk_json(obj, name, [], seen)
        # found by its shape in more places than the walk came past: one of them is in a part the walk could not read
        return any(seen) or len(seen) < sum(n == name for n, _ in pairs(text))
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if name not in line or name not in _names_on(line):
            continue
        if any(secret_name(n) for n in _names_on(line) if n != name):
            return True
        for near in lines[max(0, i - 4):i + 5]:
            if any(ss.NAME_KEY.search(n) and secret_name(v) for n, v in pairs(near)):
                return True
        depth, section = _indent(line), False
        for up in reversed(lines[:i]):
            if not up.strip():
                continue
            head = re.fullmatch(r"\s*\[+([^\[\]]+)\]+\s*", up)
            if head and not section:                     # [password] in an ini or toml file
                section = True
                if secret_name(head.group(1).strip("\"' ")):
                    return True
            if _indent(up) < depth:
                depth = _indent(up)
                if re.fullmatch(r"\s*(?:array\s*)?[(\[{]\s*", up):         # var_export: 'password' => stands above "array (", no deeper
                    depth += 1
                if any(map(secret_name, _names_on(up))):
                    return True
            if not depth and section:
                break
    return False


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
    if NAMELESS_FILE.fullmatch(os.path.basename(source)) or NAMELESS_FILE.fullmatch(os.path.basename(os.path.realpath(source))):
        sys.stderr.write("settings_value: refused, this kind of file holds logins and nothing else\n")
        return 1
    if name.lower() in NO_NAME:
        sys.stderr.write("settings_value: refused, %s does not say which setting it is. Ask for the setting by its own name.\n" % name)
        return 1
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
    if LOGIN_LINES.search(text) or source != "-" and sn.copy_of_logins(source):
        sys.stderr.write("settings_value: refused, this text holds logins without a name beside them\n")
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
    if under_secret(text, name):
        sys.stderr.write("settings_value: refused, a setting around %s has a name that says password, key, token or login\n" % name)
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
