"""sound_yes.py: Jonathan's recorded yes to a sound change, per head commit, and the questions the merge and publish guards ask of it.

Every repo is a temp folder made with git init, GH is a fake program, SOUND_YES_DIR is a temp folder. All names and clips are invented."""

import hashlib
import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import sound_yes as sy  # noqa: E402

TOOL = str(SCRIPTS / "sound_yes.py")
STAGE = "TortoiseWolfe/scripthammer-stage-play"
HEAD = "ab" * 20


def gate(conclusion="SUCCESS", status="COMPLETED"):
    return {"__typename": "CheckRun", "name": "Sound gate", "status": status, "conclusion": conclusion}


class Pure(unittest.TestCase):
    def test_gate_ok_needs_a_finished_success_named_sound_gate(self):
        self.assertTrue(sy.gate_ok([gate()]))
        self.assertFalse(sy.gate_ok([]))
        self.assertFalse(sy.gate_ok(None))
        self.assertFalse(sy.gate_ok([{"__typename": "CheckRun", "name": "Lint", "status": "COMPLETED", "conclusion": "SUCCESS"}]))
        for bad in (gate("FAILURE"), gate("SKIPPED"), gate("NEUTRAL"), gate("", "IN_PROGRESS"), gate("CANCELLED")):
            self.assertFalse(sy.gate_ok([bad]), bad)
        self.assertFalse(sy.gate_ok([gate(), gate("FAILURE")]), "a second Sound gate that failed spoils the first")
        self.assertTrue(sy.gate_ok([{"__typename": "StatusContext", "context": "Sound gate", "state": "SUCCESS"}]))
        self.assertFalse(sy.gate_ok([{"__typename": "StatusContext", "context": "Sound gate", "state": "PENDING"}]))

    def test_sound_files_by_repo(self):
        files = ["public/audio/a.mp3", "src/game/sound/x.js", "tools/sound-gate/reference.json", "README.md", "public/audiobook/x.txt",
                 "src/game/performance/player.js", ".github/workflows/sound-gate.yml", "src/game/soundtrack.md"]
        self.assertEqual(sy.sound_files(STAGE, files), ["public/audio/a.mp3", "src/game/sound/x.js", "tools/sound-gate/reference.json",
                                                        "src/game/performance/player.js", ".github/workflows/sound-gate.yml"])
        self.assertEqual(sy.sound_files("TortoiseWolfe/ScriptHammer", ["src/lib/cod/audio/a.ts", "src/lib/cod/other.ts"]), ["src/lib/cod/audio/a.ts"])
        self.assertEqual(sy.sound_files("example-org/other", ["public/audio/a.mp3"]), [])
        self.assertEqual(sy.sound_files("not a repo", ["public/audio/a.mp3"]), [])

    def test_repo_names_ignore_letter_case_and_bad_names_are_refused(self):
        self.assertEqual(sy.norm("TortoiseWolfe/ScriptHammer"), "tortoisewolfe/scripthammer")
        for bad in ("", "noslash", "a/b/c", "../x", "a b/c"):
            with self.assertRaises(ValueError):
                sy.norm(bad)
        with self.assertRaises(ValueError):
            sy.yes_path(STAGE, "../../etc/passwd")
        with self.assertRaises(ValueError):
            sy.yes_path(STAGE, "ABC")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.yes_dir = self.d / "yes"
        os.environ["SOUND_YES_DIR"] = str(self.yes_dir)
        self.addCleanup(os.environ.pop, "SOUND_YES_DIR", None)
        self.clip = self.d / "clip.wav"
        self.clip.write_bytes(b"eight bars of the real game")
        self.gh = self.d / "gh"
        self.gh.write_text('#!/bin/sh\n[ -n "$FAKE_FAIL" ] && exit 1\ncat "$FAKE_PR"\n')
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IXUSR)
        self.repo = self.d / "repo"
        (self.repo / "public" / "audio").mkdir(parents=True)
        (self.repo / "public" / "audio" / "a.mp3").write_bytes(b"sound")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one")
        self.head = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo)] + list(args), capture_output=True, text=True, check=True)

    def set_pr(self, head=None, rollup=None):
        (self.d / "pr.json").write_text(json.dumps({"headRefOid": head or self.head, "state": "OPEN",
                                                    "statusCheckRollup": [gate()] if rollup is None else rollup}))

    def cli(self, *args, fail=False):
        env = dict(os.environ, GH=str(self.gh), FAKE_PR=str(self.d / "pr.json"), SOUND_YES_DIR=str(self.yes_dir))
        if fail:
            env["FAKE_FAIL"] = "1"
        return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, env=env)

    def record(self, *extra, head=None, pr="7"):
        base = ["record", "--repo", STAGE, "--head", head or self.head, "--words", "Yes. That is the sound.", "--clip", str(self.clip),
                "--checkout", str(self.repo), "--heard-build", "f255033"]
        return self.cli(*(base + (["--pr", pr] if pr else ["--state"]) + list(extra)))


class Recording(Fixture):
    def test_a_yes_is_recorded_for_the_head_with_his_words_the_clip_hash_and_the_sound_fingerprint(self):
        self.set_pr()
        r = self.record()
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads((self.yes_dir / ("tortoisewolfe--scripthammer-stage-play") / (self.head + ".json")).read_text())
        self.assertEqual((d["said"], d["head"], d["pr"], d["kind"], d["recorded_by"]), ("yes", self.head, 7, "pr", "hub"))
        self.assertEqual(d["his_words"], "Yes. That is the sound.")
        self.assertEqual(d["clip_sha256"], hashlib.sha256(b"eight bars of the real game").hexdigest())
        self.assertEqual(d["heard_tree"], sy.tree_hash(str(self.repo), self.head, STAGE))
        v = self.cli("verify", "--repo", STAGE, "--head", self.head, "--pr", "7")
        self.assertEqual((v.returncode, v.stdout.split()[0]), (0, "YES"), v.stdout)

    def test_a_yes_is_not_recorded_when_the_head_is_not_the_prs_current_head(self):
        self.set_pr(head="f" * 40)
        r = self.record()
        self.assertEqual(r.returncode, 1)
        self.assertIn("not the head of pull request 7", r.stderr)
        self.assertFalse(self.yes_dir.exists())

    def test_a_yes_is_not_recorded_before_the_sound_check_is_green(self):
        for rollup in ([], [gate("FAILURE")], [gate("", "IN_PROGRESS")]):
            self.set_pr(rollup=rollup)
            r = self.record()
            self.assertEqual(r.returncode, 1, rollup)
            self.assertIn("Sound gate check is not green", r.stderr)

    def test_github_that_cannot_be_read_records_nothing(self):
        self.set_pr()
        r = self.cli("record", "--repo", STAGE, "--head", self.head, "--pr", "7", "--words", "yes", "--clip", str(self.clip),
                     "--checkout", str(self.repo), fail=True)
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.yes_dir.exists())

    def test_it_refuses_to_overwrite_without_replace(self):
        self.set_pr()
        self.assertEqual(self.record().returncode, 0)
        again = self.record()
        self.assertEqual(again.returncode, 1)
        self.assertIn("--replace", again.stderr)
        self.assertEqual(self.record("--replace").returncode, 0)

    def test_it_refuses_empty_words_a_missing_clip_an_unguarded_repo_and_a_head_the_checkout_lacks(self):
        self.set_pr()
        self.assertEqual(self.cli("record", "--repo", STAGE, "--head", self.head, "--pr", "7", "--words", "  ", "--clip", str(self.clip),
                                  "--checkout", str(self.repo)).returncode, 1)
        self.assertEqual(self.cli("record", "--repo", STAGE, "--head", self.head, "--pr", "7", "--words", "yes", "--clip", "/nope.wav",
                                  "--checkout", str(self.repo)).returncode, 1)
        self.assertEqual(self.cli("record", "--repo", "example-org/other", "--head", self.head, "--pr", "7", "--words", "yes",
                                  "--clip", str(self.clip), "--checkout", str(self.repo)).returncode, 1)
        r = self.record(head="9" * 40)
        self.assertEqual(r.returncode, 1)  # the fake PR's head is not it
        self.set_pr(head="9" * 40)
        self.assertIn("does not hold commit", self.record(head="9" * 40).stderr)

    def test_a_yes_to_a_state_needs_no_pull_request(self):
        r = self.record(pr=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(Path(r.stdout.splitlines()[-1]).read_text())
        self.assertEqual((d["kind"], d["pr"]), ("state", None))
        self.assertEqual(self.cli("verify", "--repo", STAGE, "--head", self.head).stdout.split()[0], "YES")
        self.assertEqual(self.cli("verify", "--repo", STAGE, "--head", self.head, "--pr", "7").returncode, 1)  # a state's yes is not a PR's


class Verifying(Fixture):
    def test_no_record_is_a_no_and_says_where_it_looked(self):
        r = self.cli("verify", "--repo", STAGE, "--head", self.head)
        self.assertEqual(r.returncode, 1)
        self.assertIn(self.head[:8], r.stdout)
        self.assertEqual(self.cli("path", "--repo", STAGE, "--head", self.head).stdout.strip(),
                         str(self.yes_dir / "tortoisewolfe--scripthammer-stage-play" / (self.head + ".json")))

    def test_an_edited_record_that_no_longer_holds_is_a_no(self):
        self.set_pr()
        self.record()
        p = self.yes_dir / "tortoisewolfe--scripthammer-stage-play" / (self.head + ".json")
        good = json.loads(p.read_text())
        for field, value in (("said", "no"), ("his_words", ""), ("recorded_by", "me"), ("clip_sha256", "zz"), ("head", "1" * 40), ("schema", 9),
                             ("repo", "example-org/other")):
            with self.subTest(field=field):
                p.write_text(json.dumps(dict(good, **{field: value})))
                self.assertEqual(self.cli("verify", "--repo", STAGE, "--head", self.head).returncode, 1)
        p.write_text(json.dumps(good))
        self.assertEqual(self.cli("verify", "--repo", STAGE, "--head", self.head).returncode, 0)
        self.clip.write_bytes(b"changed afterwards")
        self.assertIn("no longer matches", self.cli("verify", "--repo", STAGE, "--head", self.head).stdout)
        p.write_text("{not json")
        self.assertEqual(self.cli("verify", "--repo", STAGE, "--head", self.head).returncode, 1)


class Publishing(Fixture):
    def remote(self):
        self.git("remote", "add", "origin", "https://github.com/%s.git" % STAGE)

    def test_publish_is_allowed_only_for_the_sound_he_said_yes_to(self):
        self.remote()
        no = self.cli("publish-ok", "--repo", STAGE, "--checkout", str(self.repo))
        self.assertEqual(no.returncode, 1)
        self.assertTrue(no.stdout.startswith("NO "), no.stdout)
        self.record(pr=None)
        self.assertEqual(self.cli("publish-ok", "--repo", STAGE, "--checkout", str(self.repo)).returncode, 0)

    def test_a_later_commit_that_changes_no_sound_still_matches_his_yes_but_one_that_changes_sound_does_not(self):
        self.record(pr=None)
        (self.repo / "README.md").write_text("words")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "docs")
        self.assertEqual(self.cli("publish-ok", "--repo", STAGE, "--checkout", str(self.repo)).returncode, 0)
        (self.repo / "public" / "audio" / "a.mp3").write_bytes(b"different sound")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "sound")
        self.assertEqual(self.cli("publish-ok", "--repo", STAGE, "--checkout", str(self.repo)).returncode, 1)

    def test_uncommitted_sound_files_are_refused_even_with_a_yes(self):
        self.record(pr=None)
        (self.repo / "public" / "audio" / "b.mp3").write_bytes(b"new")
        r = self.cli("publish-ok", "--repo", STAGE, "--checkout", str(self.repo))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not committed", r.stdout)

    def test_a_repo_with_no_guarded_publish_is_allowed(self):
        ok, why = sy.publish_ok("TortoiseWolfe/ScriptHammer", str(self.repo))
        self.assertTrue(ok, why)
        self.assertTrue(sy.publish_ok("example-org/other", str(self.repo))[0])

    def test_a_folder_that_is_not_a_checkout_is_refused(self):
        ok, why = sy.publish_ok(STAGE, str(self.d))
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
