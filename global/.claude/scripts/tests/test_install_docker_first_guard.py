"""install_docker_first_guard.py: the one command a person types to turn the Docker-first guard on or off on a machine.

Every "home" here is a throwaway folder made from the repo's own dotfiles settings.json; nothing touches the live ~/.claude, whose
settings the no-AI wall keeps from sessions. The installer must copy the hook first, merge exactly one PreToolUse Bash entry (no
duplicate on a second run, nothing else changed), prove it with a smoke test, and put both files back when the proof fails."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "install_docker_first_guard.py"
HOOK = HERE.parents[1] / "hooks" / "docker-first-guard.py"
DOTFILES = HERE.parents[2] / "dotfiles" / "settings.json"
sys.path.insert(0, str(HERE.parent))
import install_docker_first_guard as idg  # noqa: E402


def entry_count(settings):
    return len(idg.registered(settings))


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name)
        self.home = self.root / "claude"
        (self.home / "hooks").mkdir(parents=True)
        self.settings = self.home / "settings.json"
        # the repo's real settings, minus our entry: what a machine has before the install
        d = json.loads(DOTFILES.read_text())
        idg.remove_entry(d)
        self.rule = idg.ALLOW_RULE
        idg.remove_allow(d, self.rule)
        self.before_dict = d
        self.before = idg.dump(d, DOTFILES.read_bytes())
        self.settings.write_bytes(self.before)
        self.fake_home = self.root / "fakehome"  # the process HOME: a real one must never be touched
        self.fake_home.mkdir()
        # A stand-in guard corpus that always passes: the real one takes minutes, and these tests are about the install steps.
        # RealCorpusTests runs the real corpus once; the failing-corpus tests pass their own --corpus-root.
        self.pass_root = self.root / "pass-corpus"
        (self.pass_root / "scripts").mkdir(parents=True)
        (self.pass_root / "scripts" / "guard_corpus_check.py").write_text(
            'print("CORPUS PASS 1 cases")\n', encoding="utf-8")

    def run_cli(self, *args, source=None, timeout=120):
        argv = [sys.executable, str(SCRIPT), "--home", str(self.home)]
        if source:
            argv += ["--source", str(source)]
        if "--corpus-root" not in args:
            argv += ["--corpus-root", str(self.pass_root)]
        env = dict(os.environ, HOME=str(self.fake_home))
        r = subprocess.run(argv + list(args), capture_output=True, text=True, env=env, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    def live(self):
        return json.loads(self.settings.read_text())

    def last(self, out):
        return out.strip().splitlines()[-1]


class InstallTests(Base):
    def test_fresh_install_copies_the_file_adds_one_entry_and_passes(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last(out).startswith("PASS"), out)
        installed = self.home / "hooks" / "docker-first-guard.py"
        self.assertEqual(installed.read_bytes(), HOOK.read_bytes())
        self.assertTrue(installed.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(entry_count(self.live()), 1)

    def test_nothing_but_the_one_entry_changes(self):
        self.run_cli()
        after = self.live()
        groups = after["hooks"]["PreToolUse"]
        self.assertEqual(groups[-1], idg.ENTRY)
        after["hooks"]["PreToolUse"] = groups[:-1]
        self.assertEqual(after["permissions"]["allow"][-1], self.rule)
        after["permissions"]["allow"] = after["permissions"]["allow"][:-1]
        self.assertEqual(after, self.before_dict)

    def test_result_equals_the_dotfiles_copy_in_this_repo(self):
        # the repo's settings.json mirror carries the same entry and rule the installer adds, byte for byte
        # (the rule is the same literal string live and in the mirror: tilde, no home folder written out)
        self.run_cli()
        self.assertEqual(self.settings.read_bytes(), DOTFILES.read_bytes())

    def test_a_second_run_changes_nothing(self):
        self.run_cli()
        once = self.settings.read_bytes()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.settings.read_bytes(), once)
        self.assertEqual(entry_count(self.live()), 1)
        self.assertIn("already registered", out)
        self.assertTrue(self.last(out).startswith("PASS"))

    def test_a_rerun_after_a_hook_fix_replaces_the_old_file_and_adds_no_second_entry(self):
        # the heredoc fix ships as a new hook file: Jonathan re-runs the one line, the file is updated, the entry is not doubled
        self.run_cli()
        installed = self.home / "hooks" / "docker-first-guard.py"
        installed.write_bytes(b"#!/usr/bin/env python3\n# the version before the heredoc fix\nimport sys\nsys.exit(0)\n")
        settings_once = self.settings.read_bytes()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(installed.read_bytes(), HOOK.read_bytes())
        self.assertEqual(self.settings.read_bytes(), settings_once)
        self.assertEqual(entry_count(self.live()), 1)
        self.assertTrue(self.last(out).startswith("PASS"), out)

    def test_the_file_is_in_place_before_the_settings_entry_is_written(self):
        # a settings entry that points at a missing file makes every Bash call fail, so the order is part of the contract
        src = Path(idg.__file__).read_text()
        body = src[src.index("def install("):src.index("def uninstall(")]
        self.assertLess(body.index("write_atomic(hook, src"), body.index("write_atomic(settings_path, dump("))

    def test_backup_and_undo_put_both_files_back(self):
        old_hook = b"#!/usr/bin/env python3\n# an older version\n"
        (self.home / "hooks" / "docker-first-guard.py").write_bytes(old_hook)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        folders = list((self.home / "state" / "docker-first-guard-backups").iterdir())
        self.assertEqual(len(folders), 1)
        self.assertEqual((folders[0] / "settings.json").read_bytes(), self.before)
        self.assertEqual((folders[0] / "docker-first-guard.py").read_bytes(), old_hook)
        subprocess.run(["sh", str(folders[0] / "undo.sh")], check=True)
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertEqual((self.home / "hooks" / "docker-first-guard.py").read_bytes(), old_hook)

    def test_the_settings_own_indent_and_missing_final_newline_are_kept(self):
        four = json.dumps(self.before_dict, indent=4).encode()  # four spaces, no final newline
        self.settings.write_bytes(four)
        self.run_cli()
        raw = self.settings.read_bytes()
        self.assertFalse(raw.endswith(b"\n"))
        self.assertIn(b'\n    "hooks": {', raw)
        self.assertEqual(entry_count(self.live()), 1)

    def test_settings_with_no_hooks_section_gets_one(self):
        self.settings.write_text(json.dumps({"cleanupPeriodDays": 90}, indent=2) + "\n")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live()["hooks"]["PreToolUse"], [idg.ENTRY])
        self.assertEqual(self.live()["cleanupPeriodDays"], 90)

    def test_dry_run_changes_nothing(self):
        code, out, _ = self.run_cli("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())
        self.assertFalse((self.home / "state").exists())

    def test_the_smoke_test_ignores_a_machines_exemption_file(self):
        afa = self.fake_home / ".config" / "afa"
        afa.mkdir(parents=True)
        (afa / "docker-first-exempt.txt").write_text("/\n")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual((afa / "docker-first-exempt.txt").read_text(), "/\n")  # read, never written
        self.assertEqual(sorted(p.name for p in afa.iterdir()), ["docker-first-exempt.txt"])

    def test_no_exemption_file_is_created(self):
        self.run_cli()
        self.assertFalse((self.fake_home / ".config").exists())


class RefusalTests(Base):
    def assert_untouched(self, code, out):
        self.assertEqual(code, 2, out)
        self.assertTrue(self.last(out).startswith("FAIL"), out)
        self.assertEqual(self.settings.read_bytes(), self.before_or_current)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())

    def test_missing_settings_stops_before_copying_anything(self):
        self.settings.unlink()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 2, out)
        self.assertTrue(self.last(out).startswith("FAIL"))
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())

    def test_the_real_guard_corpus_passes_and_the_install_goes_ahead(self):
        # The one test that runs the real corpus against this repo's guards, as a live install does.
        code, out, _ = self.run_cli("--corpus-root", str(HERE.parents[1]), timeout=900)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last(out).startswith("PASS"), out)
        self.assertEqual(entry_count(self.live()), 1)

    def test_a_failing_guard_corpus_changes_no_file_and_no_setting(self):
        fake = self.root / "fakeroot"
        (fake / "scripts").mkdir(parents=True)
        (fake / "scripts" / "guard_corpus_check.py").write_text(
            'print("CORPUS FAIL made-up-case: a guard allowed it")\nraise SystemExit(1)\n', encoding="utf-8")
        before_files = sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))
        code, out, _ = self.run_cli("--corpus-root", str(fake))
        self.assertEqual(code, 2, out)
        self.assertEqual(self.last(out), "FAIL the guard corpus failed: CORPUS FAIL made-up-case: a guard allowed it")
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())
        self.assertEqual(sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*")), before_files)

    def run_live(self, *args):
        """The installer with --home set to the process HOME's own .claude (the made-up fakehome), as a live install would be."""
        live = self.fake_home / ".claude"
        argv = [sys.executable, str(SCRIPT), "--home", str(live)] + list(args)
        r = subprocess.run(argv, capture_output=True, text=True, env=dict(os.environ, HOME=str(self.fake_home)), timeout=120)
        return r.returncode, r.stdout, live

    def test_a_live_install_refuses_another_corpus_root(self):
        code, out, live = self.run_live("--corpus-root", str(self.root / "empty"))
        self.assertEqual(code, 2, out)
        self.assertEqual(self.last(out), "FAIL --corpus-root is for tests only; a live install runs the corpus beside this script")
        self.assertFalse(live.exists())

    def test_a_live_install_refuses_a_hook_the_corpus_did_not_check(self):
        other = self.root / "other-guard.py"
        other.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
        code, out, live = self.run_live("--source", str(other))
        self.assertEqual(code, 2, out)
        self.assertEqual(self.last(out), "FAIL a live install copies only the hook the guard corpus checked (--source must be the default)")
        self.assertFalse(live.exists())

    def test_a_live_install_refuses_another_hooks_src(self):
        other = self.root / "other-hooks"
        other.mkdir()
        code, out, live = self.run_live("--hooks-src", str(other))
        self.assertEqual(code, 2, out)
        self.assertEqual(self.last(out), "FAIL a live install refreshes only hooks the guard corpus checked (--hooks-src must be the default or none)")
        self.assertFalse(live.exists())

    def test_setting_home_elsewhere_does_not_drop_the_pins_for_the_accounts_own_claude_folder(self):
        # --corpus-root points at an empty folder, so even a wrong answer here stops at the corpus gate and changes nothing.
        import pwd
        own = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".claude")
        argv = [sys.executable, str(SCRIPT), "--home", own, "--corpus-root", str(self.root / "empty")]
        r = subprocess.run(argv, capture_output=True, text=True, env=dict(os.environ, HOME=str(self.fake_home)), timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertEqual(self.last(r.stdout), "FAIL --corpus-root is for tests only; a live install runs the corpus beside this script")

    def test_a_root_with_no_corpus_check_changes_nothing(self):
        code, out, _ = self.run_cli("--corpus-root", str(self.root / "empty"))
        self.assertEqual(code, 2, out)
        self.assertIn("the guard corpus failed", self.last(out))
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())

    def test_invalid_json_is_left_alone(self):
        bad = b'{"hooks": {"PreToolUse": [ // a comment\n]}}'
        self.settings.write_bytes(bad)
        self.before_or_current = bad
        code, out, _ = self.run_cli()
        self.assert_untouched(code, out)
        self.assertIn("not valid JSON", out)

    def test_odd_shapes_are_left_alone(self):
        for odd in ('{"hooks": []}', '{"hooks": {"PreToolUse": {}}}', '{"hooks": {"PreToolUse": [3]}}', '[1]',
                    '{"hooks": {"PreToolUse": [{"hooks": [3]}]}}'):
            self.settings.write_text(odd)
            self.before_or_current = odd.encode()
            code, out, _ = self.run_cli()
            self.assert_untouched(code, out)

    def test_a_missing_source_stops(self):
        self.before_or_current = self.before
        code, out, _ = self.run_cli(source=self.root / "nope.py")
        self.assert_untouched(code, out)

    def test_a_source_with_scrub_placeholder_text_is_refused(self):
        src = self.root / "placeholder.py"
        src.write_text('SELF = "someone@example.com"\n')
        self.before_or_current = self.before
        code, out, _ = self.run_cli(source=src)
        self.assert_untouched(code, out)
        self.assertIn("placeholder", out)

    def test_the_real_hook_carries_no_placeholder_text(self):
        self.assertIsNone(idg.PLACEHOLDER_RE.search(HOOK.read_bytes()))


class RollbackTests(Base):
    def test_a_hook_that_allows_everything_fails_the_smoke_and_both_files_go_back(self):
        src = self.root / "lax.py"
        src.write_text("import sys\nsys.exit(0)\n")
        code, out, _ = self.run_cli(source=src)
        self.assertEqual(code, 1, out)
        self.assertIn('FAIL smoke "npm ci": exit 0, wanted 2', out)
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())

    def test_a_hook_that_refuses_everything_fails_the_smoke(self):
        src = self.root / "strict.py"
        src.write_text('import sys\nprint("no", file=sys.stderr)\nsys.exit(2)\n')
        code, out, _ = self.run_cli(source=src)
        self.assertEqual(code, 1, out)
        self.assertIn('FAIL smoke "npm --version"', out)
        self.assertEqual(self.settings.read_bytes(), self.before)

    def test_a_refusal_that_does_not_quote_the_rule_fails(self):
        src = self.root / "mute.py"
        src.write_text('import sys, json\nc = json.load(sys.stdin)["tool_input"]["command"]\nsys.exit(2 if "ci" in c else 0)\n')
        code, out, _ = self.run_cli(source=src)
        self.assertEqual(code, 1, out)
        self.assertIn("does not quote the rule", out)

    def test_a_failed_reinstall_puts_the_previous_hook_back(self):
        old = HOOK.read_bytes()
        (self.home / "hooks" / "docker-first-guard.py").write_bytes(old + b"\n# older copy\n")
        src = self.root / "lax.py"
        src.write_text("import sys\nsys.exit(0)\n")
        code, _, _ = self.run_cli(source=src)
        self.assertEqual(code, 1)
        self.assertEqual((self.home / "hooks" / "docker-first-guard.py").read_bytes(), old + b"\n# older copy\n")
        self.assertEqual(self.settings.read_bytes(), self.before)


class UninstallTests(Base):
    def test_off_switch_removes_the_entry_and_the_file_and_nothing_else(self):
        self.run_cli()
        code, out, _ = self.run_cli("--uninstall")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last(out).startswith("PASS"), out)
        self.assertEqual(self.live(), self.before_dict)
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())

    def test_a_group_that_holds_other_hooks_keeps_them(self):
        d = json.loads(json.dumps(self.before_dict))
        d["hooks"]["PreToolUse"].append(
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-guard"}, idg.ENTRY["hooks"][0]]})
        self.settings.write_bytes(idg.dump(d, self.before))
        self.run_cli("--uninstall")
        last = self.live()["hooks"]["PreToolUse"][-1]
        self.assertEqual(last["hooks"], [{"type": "command", "command": "other-guard"}])

    def test_uninstall_when_never_installed_is_a_clean_no_op(self):
        code, out, _ = self.run_cli("--uninstall")
        self.assertEqual(code, 0, out)
        self.assertIn("not registered", out)
        self.assertEqual(self.settings.read_bytes(), self.before)

    def test_install_again_after_uninstall_works(self):
        self.run_cli()
        self.run_cli("--uninstall")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(entry_count(self.live()), 1)


class AllowRuleTests(Base):
    def allow(self):
        return self.live()["permissions"]["allow"]

    def test_the_rule_is_exactly_one_path_bound_string(self):
        exact = "Bash(python3 -I /usr/local/lib/afa-merge/lane_merge.py *)"
        self.assertEqual(idg.ALLOW_RULE, exact)
        self.assertEqual(self.rule, exact)
        self.assertEqual(json.loads(DOTFILES.read_text())["permissions"]["allow"].count(exact), 1)

    def test_the_docs_show_the_same_command_form_as_the_rule(self):
        form = "python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO"
        self.assertTrue(idg.ALLOW_RULE.startswith("Bash(python3 -I /usr/local/lib/afa-merge/lane_merge.py "))
        root = Path(__file__).resolve().parents[4]
        for rel in ("REFRESH.md", "README.md", "global/.claude/scripts/lane_merge.py"):  # 14 Dec 2026: the script notes moved from CLAUDE.md to REFRESH.md
            self.assertIn(form, (root / rel).read_text(), rel)

    def test_added_once_and_a_second_run_changes_nothing(self):
        self.run_cli()
        self.assertEqual(self.allow().count(self.rule), 1)
        once = self.settings.read_bytes()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.settings.read_bytes(), once)
        self.assertIn("already allowed", out)

    def test_kept_when_already_there(self):
        d = json.loads(json.dumps(self.before_dict))
        d["permissions"]["allow"].insert(2, self.rule)
        self.settings.write_bytes(idg.dump(d, self.before))
        before = self.settings.read_bytes()
        self.run_cli()
        self.assertEqual(self.allow(), d["permissions"]["allow"])
        self.assertEqual(self.live()["permissions"], d["permissions"])
        self.assertEqual(before, idg.dump(d, self.before))

    def test_other_allow_strings_keep_their_order(self):
        d = json.loads(json.dumps(self.before_dict))
        d["permissions"]["allow"] = ["Bash(zeta:*)", "Bash(alpha:*)", "WebSearch"]
        self.settings.write_bytes(idg.dump(d, self.before))
        self.run_cli()
        self.assertEqual(self.allow(), ["Bash(zeta:*)", "Bash(alpha:*)", "WebSearch", self.rule])

    def test_no_permissions_section_gets_only_this_rule(self):
        self.settings.write_text(json.dumps({"cleanupPeriodDays": 90}, indent=2) + "\n")
        self.run_cli()
        self.assertEqual(self.live()["permissions"], {"allow": [self.rule]})

    def test_uninstall_removes_only_the_rule(self):
        d = json.loads(json.dumps(self.before_dict))
        d["permissions"]["allow"] = ["Bash(zeta:*)", self.rule, "Bash(alpha:*)"]
        self.settings.write_bytes(idg.dump(d, self.before))
        self.run_cli()
        code, out, _ = self.run_cli("--uninstall")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.allow(), ["Bash(zeta:*)", "Bash(alpha:*)"])
        self.assertEqual(self.live()["hooks"], self.before_dict["hooks"])

    def test_install_swaps_the_old_home_folder_rule_for_the_new_one(self):
        old = idg.OLD_ALLOW_RULE
        self.assertEqual(old, "Bash(python3 -I ~/.claude/scripts/lane_merge.py *)")
        d = json.loads(json.dumps(self.before_dict))
        d["permissions"]["allow"] = ["Bash(zeta:*)", old, "Bash(alpha:*)"]
        self.settings.write_bytes(idg.dump(d, self.before))
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.allow(), ["Bash(zeta:*)", "Bash(alpha:*)", self.rule])

    def test_uninstall_removes_both_the_new_and_the_old_rule(self):
        d = json.loads(json.dumps(self.before_dict))
        d["permissions"]["allow"] = ["Bash(zeta:*)", idg.OLD_ALLOW_RULE, self.rule]
        self.settings.write_bytes(idg.dump(d, self.before))
        self.run_cli()
        code, out, _ = self.run_cli("--uninstall")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.allow(), ["Bash(zeta:*)"])
        self.assertNotIn(idg.OLD_ALLOW_RULE, self.allow())

    def test_dry_run_prints_the_rule_and_changes_nothing(self):
        code, out, _ = self.run_cli("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn(self.rule, out)
        self.assertEqual(self.settings.read_bytes(), self.before)

    def test_an_odd_shape_is_left_alone(self):
        for odd in ({"allow": "Bash(ls:*)"}, ["Bash(ls:*)"], {"allow": {"a": 1}}):
            d = json.loads(json.dumps(self.before_dict))
            d["permissions"] = odd
            self.settings.write_bytes(idg.dump(d, self.before))
            raw = self.settings.read_bytes()
            for args in ((), ("--uninstall",)):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2, out + err)
                self.assertIn("unexpected shape", out + err)
                self.assertEqual(self.settings.read_bytes(), raw)
            self.assertFalse((self.home / "hooks" / "docker-first-guard.py").exists())


class ScopeTests(unittest.TestCase):
    def test_it_is_standalone_and_never_calls_a_repo_wide_sync(self):
        src = SCRIPT.read_text()
        self.assertIsNone(re.search(r"^\s*(import|from)\s+install_", src, re.M))
        self.assertNotRegex(src, r"subprocess\.run\(\[[^\]]*install_(global|scripts)")

    def test_the_entry_matches_the_dotfiles_mirror(self):
        found = [g for g in json.loads(DOTFILES.read_text())["hooks"]["PreToolUse"] if idg.COMMAND in json.dumps(g)]
        self.assertEqual(found, [idg.ENTRY])

    def test_the_entry_is_the_documented_command(self):
        self.assertEqual(idg.COMMAND, "python3 -I ~/.claude/hooks/docker-first-guard.py")
        self.assertEqual(idg.LEGACY_COMMAND, "python3 ~/.claude/hooks/docker-first-guard.py")
        self.assertEqual(idg.RULE, "always Docker first! for all our projects")


class IsolatedFormTests(Base):
    def with_old_entry(self, extra=False):
        d = json.loads(json.dumps(self.before_dict))
        old = {"type": "command", "command": idg.LEGACY_COMMAND, "timeout": 5}
        d["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [old]})
        if extra:
            d["hooks"]["PreToolUse"].append(json.loads(json.dumps(idg.ENTRY)))
        self.settings.write_bytes(idg.dump(d, self.before))
        return d

    def commands(self):
        return [h["command"] for g in self.live()["hooks"]["PreToolUse"] for h in g["hooks"]]

    def test_a_fresh_install_writes_the_dash_I_form(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("python3 -I ~/.claude/hooks/docker-first-guard.py", self.commands())
        self.assertNotIn(idg.LEGACY_COMMAND, self.commands())

    def test_an_old_plain_entry_is_upgraded_in_place_with_no_duplicate(self):
        self.with_old_entry()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.last(out)[:4], "PASS", out)
        self.assertEqual(self.commands().count(idg.COMMAND), 1)
        self.assertNotIn(idg.LEGACY_COMMAND, self.commands())
        self.assertEqual(self.live()["hooks"]["PreToolUse"][-1], idg.ENTRY)

    def test_a_plain_entry_beside_an_I_entry_is_dropped(self):
        self.with_old_entry(extra=True)
        self.run_cli()
        self.assertEqual(self.commands().count(idg.COMMAND), 1)
        self.assertNotIn(idg.LEGACY_COMMAND, self.commands())

    def test_the_upgrade_is_stable_on_a_second_run(self):
        self.with_old_entry()
        self.run_cli()
        first = self.settings.read_bytes()
        self.run_cli()
        self.assertEqual(self.settings.read_bytes(), first)

    def test_uninstall_removes_the_old_plain_form(self):
        self.with_old_entry()
        code, out, _ = self.run_cli("--uninstall")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live(), self.before_dict)

    def test_uninstall_removes_the_dash_I_form(self):
        self.run_cli()
        self.run_cli("--uninstall")
        self.assertEqual(self.live(), self.before_dict)

    def test_uninstall_removes_both_forms_at_once(self):
        self.with_old_entry(extra=True)
        self.run_cli("--uninstall")
        self.assertEqual(self.live(), self.before_dict)


GOOD_GUARD = ('import sys, json\nc = json.load(sys.stdin)["tool_input"]["command"]\n'
              'sys.exit(2 if "token.json" in c else 0)  # {v}\n')


class OtherHooksTests(Base):
    """One guard-install run also refreshes every changed hook that is already live, by git history, never a live-only edit."""

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.hooks = self.repo / "global" / ".claude" / "hooks"
        self.hooks.mkdir(parents=True)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t.invalid")
        self.git("config", "user.name", "t")

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo)] + list(a), check=True, capture_output=True)

    def commit(self, name, data, msg="c"):
        p = self.hooks / name
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")  # the checkout stands at origin/main, as the README tells a person to run it
        return p

    def live_hook(self, name, data):
        p = self.home / "hooks" / name
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        p.chmod(0o750)
        return p

    def run_h(self, *args):
        return self.run_cli("--hooks-src", str(self.hooks), *args)

    def test_a_live_hook_that_is_an_older_committed_version_is_refreshed_and_proved(self):
        self.commit("secret-guard.py", GOOD_GUARD.format(v="v1"))
        self.commit("secret-guard.py", GOOD_GUARD.format(v="v2"))
        live = self.live_hook("secret-guard.py", GOOD_GUARD.format(v="v1"))
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_bytes(), (self.hooks / "secret-guard.py").read_bytes())
        self.assertEqual(live.stat().st_mode & 0o777, 0o750)  # its own mode is kept
        self.assertTrue(self.last(out).startswith("PASS"), out)
        self.assertIn("secret-guard.py", self.last(out))

    def test_a_live_only_edit_is_skipped_with_a_warning_and_never_overwritten(self):
        self.commit("muse-drafts.sh", "#!/bin/sh\necho one\n")
        self.commit("muse-drafts.sh", "#!/bin/sh\necho two\n")
        live = self.live_hook("muse-drafts.sh", "#!/bin/sh\necho edited by hand on the machine\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_bytes(), b"#!/bin/sh\necho edited by hand on the machine\n")
        self.assertIn("muse-drafts.sh: SKIPPED", out)
        self.assertIn("live-only edit", out)

    def test_muse_drafts_is_not_refreshed_on_the_tower_but_is_elsewhere(self):
        # hub, 1 Dec 2026: ~/.config/afa/machine says NCC-74656 on the tower, which keeps muse-drafts.sh out of settings.json
        self.commit("muse-drafts.sh", "#!/bin/sh\necho one\n")
        self.commit("muse-drafts.sh", "#!/bin/sh\necho two\n")
        live = self.live_hook("muse-drafts.sh", "#!/bin/sh\necho one\n")
        machine = self.fake_home / ".config" / "afa" / "machine"
        machine.parent.mkdir(parents=True)
        machine.write_text("NCC-74656\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertIn("muse-drafts.sh: SKIPPED, this machine (NCC-74656) keeps it out of settings.json", out)
        self.assertEqual(live.read_text(), "#!/bin/sh\necho one\n")
        machine.write_text("NX-01\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertIn("muse-drafts.sh", out)

    def test_a_hook_that_is_not_live_is_not_installed(self):
        self.commit("lane-watch-guard.py", "import sys\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertFalse((self.home / "hooks" / "lane-watch-guard.py").exists())

    def test_a_repo_file_with_uncommitted_changes_is_skipped(self):
        self.commit("rules_reminder.py", "# v1\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        (self.hooks / "rules_reminder.py").write_text("# v2 never committed\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v1\n")
        self.assertIn("rules_reminder.py: SKIPPED", out)

    def test_the_docker_first_guard_is_left_to_its_own_flow(self):
        self.commit(idg.HOOK_NAME, "# v1\n")
        self.commit(idg.HOOK_NAME, "# v2\n")
        self.live_hook(idg.HOOK_NAME, "# v1\n")
        code, out, _ = self.run_h()
        self.assertNotIn("other hook", out)

    def test_a_refreshed_hook_that_fails_its_smoke_is_rolled_back_with_everything_else(self):
        self.commit("secret-guard.py", GOOD_GUARD.format(v="v1"))
        self.commit("secret-guard.py", "import sys\nsys.exit(0)\n")  # lets the token folder through
        live = self.live_hook("secret-guard.py", GOOD_GUARD.format(v="v1"))
        code, out, _ = self.run_h()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL", self.last(out))
        self.assertIn("token.json", self.last(out))
        self.assertEqual(live.read_text(), GOOD_GUARD.format(v="v1"))
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.home / "hooks" / idg.HOOK_NAME).exists())

    def test_a_refreshed_hook_that_does_not_compile_is_rolled_back(self):
        self.commit("rules_reminder.py", "x = 1\n")
        self.commit("rules_reminder.py", "def (:\n")
        live = self.live_hook("rules_reminder.py", "x = 1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 1, out)
        self.assertIn("does not compile", out)
        self.assertEqual(live.read_text(), "x = 1\n")

    def test_a_shell_hook_with_a_syntax_error_is_rolled_back(self):
        self.commit("roadmap-drift.sh", "#!/bin/sh\necho ok\n")
        self.commit("roadmap-drift.sh", "#!/bin/sh\nif then fi (\n")
        live = self.live_hook("roadmap-drift.sh", "#!/bin/sh\necho ok\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 1, out)
        self.assertIn("bash -n failed", out)
        self.assertEqual(live.read_text(), "#!/bin/sh\necho ok\n")

    def test_the_backup_holds_the_old_hook_and_undo_puts_it_back(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        self.run_h()
        folder = next((self.home / "state" / "docker-first-guard-backups").iterdir())
        self.assertEqual((folder / "hooks" / "rules_reminder.py").read_text(), "# v1\n")
        subprocess.run(["sh", str(folder / "undo.sh")], check=True)
        self.assertEqual(live.read_text(), "# v1\n")

    def test_a_second_run_changes_nothing(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        self.run_h()
        files = {p: p.read_bytes() for p in (live, self.settings)}
        backups = list((self.home / "state" / "docker-first-guard-backups").iterdir())
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual({p: p.read_bytes() for p in files}, files)
        self.assertEqual(list((self.home / "state" / "docker-first-guard-backups").iterdir()), backups)
        self.assertIn("nothing needed changing", self.last(out))

    def test_dry_run_lists_the_refresh_and_changes_nothing(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("refresh", out)
        self.assertEqual(live.read_text(), "# v1\n")
        self.assertFalse((self.home / "state").exists())

    def test_the_hooks_phase_can_be_turned_off(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_cli("--hooks-src", "none")
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v1\n")

    # ---- review of PR 366 ----

    def test_a_scrubbed_newer_version_does_not_overwrite_a_real_older_one(self):
        """Live = commit A (real values), HEAD = commit B (the scrub's placeholders): A is in the history, so the history rule alone would let B overwrite it."""
        self.commit("rules_reminder.py", "KEY = 'real'\n")
        self.commit("rules_reminder.py", "KEY = 'REDACTED'\nMAIL = 'a@example.com'\n")
        live = self.live_hook("rules_reminder.py", "KEY = 'real'\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "KEY = 'real'\n")
        self.assertIn("rules_reminder.py: SKIPPED", out)
        self.assertIn("placeholder", out)

    # ---- --require-hook: a run for one hook that skips that hook is FAIL, never PASS (5 Dec 2026, secret-guard.py) ----

    def _scrubbed_pair(self):
        self.commit("rules_reminder.py", "KEY = 'real'\n")
        self.commit("rules_reminder.py", "KEY = 'REDACTED'\nMAIL = 'a@example.com'\n")
        return self.live_hook("rules_reminder.py", "KEY = 'real'\n")

    def test_require_hook_fails_when_the_named_hook_is_skipped_as_scrubbed_and_changes_nothing(self):
        live = self._scrubbed_pair()
        before = self._tree_bytes()
        for extra in ([], ["--dry-run"]):
            code, out, _ = self.run_h("--require-hook", "rules_reminder.py", *extra)
            self.assertNotEqual(code, 0, out)
            last = self.last(out)
            self.assertTrue(last.startswith("FAIL the hook rules_reminder.py was asked for"), out)
            self.assertIn("SKIPPED", last)
            self.assertNotIn("PASS", last)
            self.assertEqual(self._tree_bytes(), before)
        self.assertEqual(live.read_text(), "KEY = 'real'\n")

    def test_the_same_skip_without_require_hook_is_still_a_pass_with_a_note(self):
        self._scrubbed_pair()
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last(out).startswith("PASS"), out)

    def test_require_hook_passes_when_the_named_hook_is_refreshed(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h("--require-hook", "rules_reminder.py", "--require-current-hooks")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.last(out).startswith("PASS"), out)
        self.assertEqual(live.read_text(), "# v2\n")

    def test_require_hook_passes_when_the_named_hook_is_already_current(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h("--require-hook", "rules_reminder.py")
        self.assertEqual(code, 0, out)

    def test_require_hook_only_the_named_hooks_decide(self):
        """Another hook skipped as scrubbed stays a note; the named one is refreshed: PASS."""
        self.commit("other_hook.py", "KEY = 'real'\n")
        self.commit("other_hook.py", "KEY = 'REDACTED'\n")
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        other = self.live_hook("other_hook.py", "KEY = 'real'\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h("--require-hook", "rules_reminder.py")
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v2\n")
        self.assertEqual(other.read_text(), "KEY = 'real'\n")

    def test_require_hook_fails_for_a_hook_that_is_not_live_or_not_in_the_repo(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.live_hook("rules_reminder.py", "# v1\n")
        self.commit("not_live.py", "# x\n")
        for name in ("not_live.py", "no_such_hook.py"):
            code, out, _ = self.run_h("--require-hook", name)
            self.assertNotEqual(code, 0, out)
            self.assertTrue(self.last(out).startswith("FAIL the hook " + name), out)

    def test_require_hook_fails_when_the_checkout_is_not_at_origin_main(self):
        self._stale()
        code, out, _ = self.run_h("--require-hook", "rules_reminder.py")
        self.assertNotEqual(code, 0, out)
        self.assertIn("other hooks were not checked", self.last(out))

    def test_a_hook_that_already_names_those_words_is_still_refreshed(self):
        """secret-guard.py itself mentions REDACTED and PLACEHOLDER: only placeholder text the live copy did not have counts."""
        self.commit("rules_reminder.py", "# REDACTED means masked\nX = 1\n")
        self.commit("rules_reminder.py", "# REDACTED means masked\nX = 2\n")
        live = self.live_hook("rules_reminder.py", "# REDACTED means masked\nX = 1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# REDACTED means masked\nX = 2\n")

    def test_a_checkout_that_is_not_at_origin_main_refreshes_nothing(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v1\n")
        self.assertIn("SKIPPED", out)
        self.assertIn("origin/main", out)

    def test_a_checkout_with_no_origin_main_refreshes_nothing(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v1\n")
        self.assertIn("origin/main", out)

    def test_a_file_name_with_glob_characters_is_taken_literally(self):
        """h[1].py as a pathspec would also match the uncommitted h1.py and skip the clean file."""
        self.commit("h[1].py", "# v1\n")
        self.commit("h[1].py", "# v2\n")
        self.commit("h1.py", "# a\n")
        (self.hooks / "h1.py").write_text("# a, edited and never committed\n")
        live = self.live_hook("h[1].py", "# v1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v2\n")

    def test_a_deletion_in_the_history_does_not_skip_the_hook(self):
        self.commit("rules_reminder.py", "# v1\n")
        (self.hooks / "rules_reminder.py").unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "delete")
        self.commit("rules_reminder.py", "# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v2\n")

    def test_a_symlinked_live_hook_is_skipped_and_the_link_kept(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        target = self.root / "elsewhere.py"
        target.write_text("# v1\n")
        link = self.home / "hooks" / "rules_reminder.py"
        link.symlink_to(target)
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), "# v1\n")
        self.assertIn("rules_reminder.py: SKIPPED", out)

    def _two_hooks(self):
        for n in ("a_hook.py", "b_hook.py"):
            self.commit(n, "# v1\n")
            self.commit(n, "# v2\n")
        return self.live_hook("a_hook.py", "# v1\n"), self.live_hook("b_hook.py", "# v1\n")

    def test_a_write_that_fails_halfway_puts_every_hook_back_and_ends_with_a_fail_line(self):
        a, b = self._two_hooks()
        real = idg.write_atomic

        def flaky(path, data, mode=None):
            if path == str(b) and data == b"# v2\n":
                raise OSError("disk full")
            return real(path, data, mode)
        with mock.patch.object(idg, "write_atomic", flaky):
            with self.assertRaises(idg.Stop) as cm:
                idg.install(str(self.home), str(HOOK), False, str(self.hooks), str(self.repo))
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("disk full", str(cm.exception))
        self.assertEqual((a.read_text(), b.read_text()), ("# v1\n", "# v1\n"))
        self.assertEqual(self.settings.read_bytes(), self.before)

    def test_a_restore_that_raises_still_puts_the_other_hooks_back_and_ends_with_a_fail_line(self):
        a, b = self._two_hooks()
        real = idg.write_atomic

        def flaky(path, data, mode=None):
            if path == str(b) and data == b"# v2\n":
                raise OSError("disk full")
            return real(path, data, mode)
        with mock.patch.object(idg, "write_atomic", flaky), mock.patch.object(idg, "restore", side_effect=OSError("restore broke")):
            with self.assertRaises(idg.Stop) as cm:
                idg.install(str(self.home), str(HOOK), False, str(self.hooks), str(self.repo))
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("restore broke", str(cm.exception))
        self.assertIn("undo.sh", str(cm.exception))
        self.assertEqual((a.read_text(), b.read_text()), ("# v1\n", "# v1\n"))

    def test_the_real_secret_guard_is_refreshed_and_passes_its_own_smoke(self):
        """The file in this checkout, run as Claude Code runs it (python3 -I, an empty HOME): ls -la passes, the token folder is refused."""
        real = (HERE.parents[1] / "hooks" / "secret-guard.py").read_bytes()
        self.commit("secret-guard.py", real + b"\n# an older committed copy\n")
        self.commit("secret-guard.py", real)
        live = self.live_hook("secret-guard.py", real + b"\n# an older committed copy\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_bytes(), real)
        self.assertIn("secret-guard.py", self.last(out))

    def test_a_folder_that_is_not_a_git_checkout_skips_every_differing_hook(self):
        plain = self.root / "plain"
        plain.mkdir()
        (plain / "rules_reminder.py").write_text("# v2\n")
        live = self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_cli("--hooks-src", str(plain))
        self.assertEqual(code, 0, out)
        self.assertEqual(live.read_text(), "# v1\n")
        self.assertIn("SKIPPED", out)

    # --- a skipped other-hooks step is loud; --require-current-hooks; the not-live note ---
    def _stale(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.commit("rules_reminder.py", "# v2\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
        return self.live_hook("rules_reminder.py", "# v1\n")

    def _tree_bytes(self):
        return {str(p): p.read_bytes() for p in sorted(self.home.rglob("*")) if p.is_file()}

    def test_a_skipped_step_puts_a_warning_on_the_last_line(self):
        self._stale()
        for extra in ([], ["--dry-run"]):
            code, out, _ = self.run_h(*extra)
            self.assertEqual(code, 0, out)
            last = self.last(out)
            self.assertTrue(last.startswith(("PASS", "DRY-RUN")), out)
            self.assertIn("WARNING other hooks were NOT checked", last)

    def test_require_current_hooks_fails_a_skipped_step_and_changes_nothing(self):
        self._stale()
        before = self._tree_bytes()
        for extra in ([], ["--dry-run"]):
            code, out, _ = self.run_h("--require-current-hooks", *extra)
            self.assertNotEqual(code, 0, out)
            self.assertIn("FAIL other hooks were not checked", out)
            self.assertEqual(self._tree_bytes(), before)

    def test_require_current_hooks_passes_at_origin_main_without_a_warning(self):
        self.commit("rules_reminder.py", "# v1\n")
        self.live_hook("rules_reminder.py", "# v1\n")
        code, out, _ = self.run_h("--require-current-hooks")
        self.assertEqual(code, 0, out)
        self.assertNotIn("WARNING", out)

    def test_require_current_hooks_with_hooks_src_none_is_not_a_skip(self):
        self._stale()
        code, out, _ = self.run_cli("--hooks-src", "none", "--require-current-hooks")
        self.assertEqual(code, 0, out)
        self.assertNotIn("WARNING", out)

    def test_a_not_live_hook_that_a_live_hook_loads_gets_a_note_and_is_not_added(self):
        self.commit("loader_mod.py", "# helper\n")
        self.commit("other_idle.py", "# nothing names me\n")
        self.commit("hook_a.py", "import loader_mod.py\n")
        self.live_hook("hook_a.py", "import loader_mod.py\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertIn("hook loader_mod.py: NOT LIVE, but live hook hook_a.py loads it", out)
        self.assertNotIn("hook other_idle.py: NOT LIVE", out)
        self.assertFalse((self.home / "hooks" / "loader_mod.py").exists())
        self.assertFalse((self.home / "hooks" / "other_idle.py").exists())

    def test_the_not_live_note_needs_the_whole_file_name(self):
        self.commit("loader_mod.py", "# helper\n")
        self.commit("hook_a.py", "import xloader_mod.py\n")
        self.live_hook("hook_a.py", "import xloader_mod.py\n")
        code, out, _ = self.run_h()
        self.assertEqual(code, 0, out)
        self.assertNotIn("NOT LIVE", out)


if __name__ == "__main__":
    unittest.main()
