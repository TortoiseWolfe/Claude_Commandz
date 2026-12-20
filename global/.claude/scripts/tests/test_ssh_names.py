"""Tests for ssh_names.sh: it lists names in the SSH folder and the fingerprints of the .pub files, and never opens anything else.

Everything runs against a fake home built inside the test (a throwaway folder, a key pair made by ssh-keygen, files holding sentinel text).
The environment handed to the script is built from scratch, so the real home and an AFA_LANE inherited from a lane never reach it, and the real SSH folder is never named.

Each check is a plain function that raises AssertionError. RealScript runs every check against the real script. Mutants removes one guard at a time
from a copy of the script and requires the matching check to go red, so a check that cannot fail is itself a failing test.
"""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "ssh_names.sh"
REAL_KEYGEN = shutil.which("ssh-keygen")

SENTINELS = {
    "fake-ec2.pem": "SENTINEL-PEM-9c41e7d2-do-not-print",
    "known_hosts": "SENTINEL-KNOWN-HOSTS-5b08f3a6-do-not-print",
    "config": "SENTINEL-CONFIG-77d1c0e9-do-not-print",
    "authorized_keys": "SENTINEL-AUTHORIZED-2ae64b18-do-not-print",
    ".hidden_note": "SENTINEL-HIDDEN-c3f90a57-do-not-print",
}


def key_body_lines(path):
    """The lines of a generated private key that are not the begin and end markers: none of them may ever be printed."""
    lines = path.read_text().splitlines()
    return [ln for ln in lines if ln and not ln.startswith("-----")]


class World:
    """A fake home with a fake SSH folder, a shim that records every ssh-keygen call, and a hub folder."""

    def __init__(self, root):
        self.root = Path(root)
        self.home = self.root / "home"
        self.ssh = self.home / ".ssh"
        self.hub = self.home / "repos"
        self.bin = self.root / "bin"
        self.log = self.root / "keygen-calls.log"
        for d in (self.ssh, self.hub, self.bin, self.home / ".claude" / "state" / "lanes" / "somelane",
                  self.hub / ".worktrees" / "somerepo--lane", self.hub / "somerepo"):
            d.mkdir(parents=True)
        assert REAL_KEYGEN, "ssh-keygen must be installed to run these tests"
        pair = self.ssh / "id_pair"
        subprocess.run([REAL_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "fake-key-for-test", "-f", str(pair)],
                       check=True, stdin=subprocess.DEVNULL)
        self.pair_pub = self.ssh / "id_pair.pub"
        self.pair_body = key_body_lines(pair)
        assert self.pair_body, "the generated private key has no body lines to look for"
        for name, text in SENTINELS.items():
            (self.ssh / name).write_text(text + "\n")
        shutil.copy(self.pair_pub, self.ssh / "fake-ec2.pem.pub")      # a private name with a matching .pub
        (self.ssh / "lonely.pem").write_text("SENTINEL-LONELY-4d5e6f70-do-not-print\n")  # a private name with no .pub
        (self.ssh / "sockets").mkdir()
        os.symlink("id_pair", self.ssh / "linked_key")                  # a link to a private key
        os.symlink("id_pair", self.ssh / "trap.pub")                    # a .pub that leads to a private key: must not be read
        os.mkfifo(self.ssh / "decoy_fifo")                              # opening it for reading blocks forever: a read shows up as a hang
        shim = self.bin / "ssh-keygen"
        shim.write_text('#!/bin/sh\nprintf "CALL" >> "$KEYGEN_LOG"\nfor a in "$@"; do printf " <%s>" "$a" >> "$KEYGEN_LOG"; done\n'
                        'echo >> "$KEYGEN_LOG"\nexec "$REAL_KEYGEN" "$@"\n')
        shim.chmod(0o755)

    def env(self, **extra):
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ.get('PATH', '/usr/bin:/bin')}", "LC_ALL": "C",
               "KEYGEN_LOG": str(self.log), "REAL_KEYGEN": REAL_KEYGEN}
        env.update(extra)
        return env

    def run(self, script, cwd=None, timeout=6, **extra_env):
        assert str(self.home).startswith(str(self.root)), "the fake home must be inside the throwaway folder"
        try:
            return subprocess.run([str(script)], cwd=str(cwd or self.hub), env=self.env(**extra_env), capture_output=True,
                                  text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise AssertionError("the script hung: it opened something that blocks (the decoy fifo) or waited for input")

    def keygen_calls(self):
        if not self.log.exists():
            return []
        return [re.findall(r"<(.*?)>", ln) for ln in self.log.read_text().splitlines() if ln.startswith("CALL")]

    def fingerprints(self, *flags):
        out = subprocess.run([REAL_KEYGEN, *flags, "-lf", str(self.pair_pub)], capture_output=True, text=True, check=True)
        return out.stdout.strip()


def hub_run(w, script):
    r = w.run(script)
    if r.returncode != 0:
        raise AssertionError(f"the hub run failed with exit {r.returncode}: {r.stderr.strip()[:200]}")
    return r


# ---- the checks: each raises AssertionError when its guard is missing ----

def check_sentinels_never_printed(w, script):
    r = hub_run(w, script)
    seen = r.stdout + r.stderr
    for name, text in {**SENTINELS, "lonely.pem": "SENTINEL-LONELY-4d5e6f70-do-not-print"}.items():
        if text in seen:
            raise AssertionError(f"the contents of {name} reached the output")
    for ln in w.pair_body:
        if ln in seen:
            raise AssertionError("a line of the private key reached the output")
    for name in ("id_pair", "fake-ec2.pem", "lonely.pem", "known_hosts", "config", "authorized_keys", ".hidden_note"):
        if name not in seen:
            raise AssertionError(f"the name {name} is missing from the listing")


def check_both_fingerprints(w, script):
    seen = hub_run(w, script).stdout
    sha, md5 = w.fingerprints(), w.fingerprints("-E", "md5")
    if "SHA256:" not in sha or not md5.split()[1].startswith("MD5:"):
        raise AssertionError("the expected fingerprints are not in the two forms")
    if seen.count(sha) < 2:   # id_pair.pub and fake-ec2.pem.pub hold the same public key
        raise AssertionError("the SHA256 fingerprint line is not shown for every .pub")
    if seen.count(md5) < 2:
        raise AssertionError("the MD5 fingerprint line is not shown for every .pub")


def check_matching_pub_marker(w, script):
    lines = hub_run(w, script).stdout.splitlines()

    def line(name):
        found = [ln for ln in lines if re.match(r"^\S+\s+" + re.escape(name) + r"(\s|$)", ln)]
        if len(found) != 1:
            raise AssertionError(f"expected exactly one listing line for {name}, found {len(found)}")
        return found[0]

    for name in ("id_pair", "fake-ec2.pem"):
        if "has a matching .pub" not in line(name):
            raise AssertionError(f"{name} has a .pub beside it but its line does not say so")
    for name in ("lonely.pem", "known_hosts", "config"):
        if "has a matching .pub" in line(name):
            raise AssertionError(f"{name} has no .pub but its line says it has")
    if not line("sockets").startswith("dir") or not line("linked_key").startswith("link") or not line("id_pair").startswith("file"):
        raise AssertionError("an entry is shown with the wrong type")


def check_only_real_pub_files_reach_ssh_keygen(w, script):
    w.run(script)   # the exit code is not judged here: only what ssh-keygen was asked to open
    calls = w.keygen_calls()
    if not calls:
        raise AssertionError("ssh-keygen was never called, so no fingerprints can have been shown")
    allowed = {w.pair_pub.name, "fake-ec2.pem.pub"}
    for args in calls:
        if "-y" in args:
            raise AssertionError("ssh-keygen -y was run: it derives a public key from a private one")
        path = Path(args[-1])
        if path.parent != w.ssh or not path.name.endswith(".pub"):
            raise AssertionError(f"ssh-keygen was pointed at {path.name}, which is not a .pub in the ssh folder")
        if path.is_symlink():
            raise AssertionError(f"ssh-keygen was pointed at the symlink {path.name}, which could lead to a private key")
        if path.name not in allowed:
            raise AssertionError(f"ssh-keygen was pointed at an unexpected file {path.name}")
    if len(calls) != 4:   # two .pub files, two forms each
        raise AssertionError(f"expected 4 ssh-keygen calls (two .pub files, two forms), got {len(calls)}")


def check_never_opens_other_files(w, script):
    # The fifo blocks any read, so a script that opens it hangs; a script that reads the regular files prints their text.
    r = hub_run(w, script)
    if "decoy_fifo" not in r.stdout:
        raise AssertionError("the fifo is not named in the listing")


def check_refuses_with_afa_lane(w, script):
    r = w.run(script, AFA_LANE="1")
    check_plain_refusal(w, r, "AFA_LANE=1 in the hub folder")


def check_refuses_from_lane_like_cwd(w, script):
    link = w.root / "lane-link"
    os.symlink(w.hub / ".worktrees" / "somerepo--lane", link)
    for cwd in (w.home / ".claude" / "state" / "lanes" / "somelane", w.hub / ".worktrees" / "somerepo--lane",
                w.hub / "somerepo", w.home, link):
        r = w.run(script, cwd=cwd)
        check_plain_refusal(w, r, f"the folder {cwd.name}")


def check_plain_refusal(w, r, what):
    if r.returncode == 0:
        raise AssertionError(f"{what} was not refused (exit 0)")
    if r.stdout:
        raise AssertionError(f"{what}: the refusal printed a listing on stdout")
    if len(r.stderr.strip().splitlines()) != 1:
        raise AssertionError(f"{what}: the refusal is not one plain line: {r.stderr!r}")
    seen = r.stdout + r.stderr
    if any(n in seen for n in ("id_pair", "known_hosts", "SHA256", "SENTINEL")):
        raise AssertionError(f"{what}: the refusal leaked something from the ssh folder")


CHECKS = [check_sentinels_never_printed, check_both_fingerprints, check_matching_pub_marker, check_only_real_pub_files_reach_ssh_keygen,
          check_never_opens_other_files, check_refuses_with_afa_lane, check_refuses_from_lane_like_cwd]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w = World(self.tmp.name)


class RealScript(Base):
    def test_script_is_executable_and_uses_bash(self):
        self.assertTrue(SCRIPT.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(SCRIPT.read_text().splitlines()[0], "#!/usr/bin/env bash")

    def test_hub_run_exits_zero_and_lists_names_and_types(self):
        r = hub_run(self.w, SCRIPT)
        self.assertEqual(r.stderr, "")
        for name in ("id_pair", "id_pair.pub", "linked_key", "sockets", "trap.pub", ".hidden_note"):
            self.assertIn(name, r.stdout)

    def test_symlinked_pub_is_named_but_not_read(self):
        r = hub_run(self.w, SCRIPT)
        trap = [ln for ln in r.stdout.splitlines() if re.match(r"^\S+\s+trap\.pub", ln)]
        self.assertEqual(len(trap), 1)
        self.assertTrue(trap[0].startswith("link"))

    def test_a_missing_ssh_folder_is_a_plain_exit_2(self):
        shutil.rmtree(self.w.ssh)
        r = self.w.run(SCRIPT)
        self.assertEqual(r.returncode, 2)

    def test_a_pub_that_is_not_a_key_is_reported_not_hidden(self):
        (self.w.ssh / "broken.pub").write_text("this is not a public key\n")
        r = self.w.run(SCRIPT)
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not read this .pub", r.stdout)
        self.assertNotIn("this is not a public key", r.stdout + r.stderr)

    def test_the_hub_check_follows_a_symlink_to_the_hub_folder(self):
        link = self.w.root / "hub-link"
        os.symlink(self.w.hub, link)
        self.assertEqual(self.w.run(SCRIPT, cwd=link).returncode, 0)

    def test_every_check_passes_on_the_real_script(self):
        for check in CHECKS:
            with self.subTest(check=check.__name__):
                check(World(tempfile.mkdtemp(dir=self.tmp.name)), SCRIPT)


def drop_line(text, needle):
    kept = [ln for ln in text.splitlines(keepends=True) if needle not in ln]
    return "".join(kept)


class Mutants(Base):
    """One guard removed at a time: the check that watches it must go red."""

    def mutate(self, label, edit):
        text = SCRIPT.read_text()
        changed = edit(text)
        self.assertNotEqual(changed, text, f"mutant {label} changed nothing: its anchor text has moved in ssh_names.sh")
        script = Path(self.tmp.name) / f"mutant-{label}.sh"
        script.write_text(changed)
        script.chmod(0o755)
        return script

    def assert_red(self, label, edit, check):
        script = self.mutate(label, edit)
        world = World(tempfile.mkdtemp(dir=self.tmp.name))   # built outside assertRaises: a broken world must not pass as a red check
        with self.assertRaises(AssertionError, msg=f"{check.__name__} stayed green with {label}"):
            check(world, script)

    def test_without_the_lane_refusal_the_afa_lane_check_goes_red(self):
        self.assert_red("no-lane-check", lambda t: drop_line(t, '[ -z "${AFA_LANE:-}" ] || refuse'), check_refuses_with_afa_lane)

    def test_without_the_folder_refusal_the_lane_folder_check_goes_red(self):
        self.assert_red("no-cwd-check", lambda t: drop_line(t, '[ "$here" = "$hub" ] || refuse'), check_refuses_from_lane_like_cwd)

    def test_a_script_that_prints_file_contents_trips_the_sentinel_check(self):
        edit = lambda t: t.replace("  shown=$(printf '%q' \"$name\")", "  shown=$(printf '%q' \"$name\")\n  [ -f \"$path\" ] && cat -- \"$path\"")  # noqa: E731
        self.assert_red("cat-files", edit, check_sentinels_never_printed)

    def test_a_script_that_opens_every_entry_trips_the_fifo_check(self):
        edit = lambda t: t.replace("  shown=$(printf '%q' \"$name\")", "  shown=$(printf '%q' \"$name\")\n  head -c 1 -- \"$path\" > /dev/null 2>&1")  # noqa: E731
        self.assert_red("open-all", edit, check_never_opens_other_files)

    def test_a_script_that_fingerprints_every_file_trips_the_only_pub_check(self):
        self.assert_red("keygen-all", lambda t: t.replace("    *.pub)", "    *)"), check_only_real_pub_files_reach_ssh_keygen)

    def test_a_script_that_derives_public_keys_trips_the_only_pub_check(self):
        edit = lambda t: re.sub(r"(    \*\)\n)", r"\1      ssh-keygen -y -f \"$path\" </dev/null >/dev/null 2>&1\n", t, count=1)  # noqa: E731
        self.assert_red("keygen-y", edit, check_only_real_pub_files_reach_ssh_keygen)

    def test_a_script_that_follows_a_symlinked_pub_trips_the_only_pub_check(self):
        self.assert_red("read-link-pub", lambda t: t.replace('if [ "$kind" = file ]; then', 'if [ "$kind" != dir ]; then'),
                        check_only_real_pub_files_reach_ssh_keygen)

    def test_without_the_md5_form_the_fingerprint_check_goes_red(self):
        self.assert_red("no-md5", lambda t: t.replace("ssh-keygen -E md5 -lf", "ssh-keygen -lf"), check_both_fingerprints)

    def test_without_the_sha256_form_the_fingerprint_check_goes_red(self):
        self.assert_red("no-sha256", lambda t: t.replace("printf '      SHA256  %s\\n' \"$sha\"", "true"), check_both_fingerprints)

    def test_without_the_matching_pub_note_the_marker_check_goes_red(self):
        self.assert_red("no-marker", lambda t: t.replace("  has a matching .pub", ""), check_matching_pub_marker)

    def test_a_marker_on_every_file_goes_red_too(self):
        self.assert_red("marker-everywhere", lambda t: t.replace('[ "$kind" != dir ] && { [ -e "$path.pub" ] || [ -L "$path.pub" ]; }', "true"),
                        check_matching_pub_marker)


if __name__ == "__main__":
    unittest.main()
