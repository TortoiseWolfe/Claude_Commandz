"""lane_dialog.py shows a lane's held dialog in full and answers it only when that is safe (29 Oct 2026 token study item 3: 12 dialogs, 7 hand
calls each; a dialog's long command was cut by capture-pane at the screen width).

A stub tmux serves the screens and logs every key; nothing touches a live lane. The --approve rule is a port of lane.sh read_dialog_answer,
so the parity test runs the real shell function on the same screens and fails if the two ever disagree."""

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402
import lane_dialog  # noqa: E402

TMUX_STUB = r"""#!/usr/bin/env bash
d="$FAKE_TMUX"
echo "$*" >>"$d/calls.log"
cmd="$1"; shift
target=""; mode=plain
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[$i]}" in
    -t) target="${args[$((i + 1))]}" ;;
    -J) mode=joined ;;
  esac
done
w="${target#*:}"
case "$cmd" in
  display) [ -f "$d/$w.cmd" ] && cat "$d/$w.cmd" || exit 1 ;;
  capture-pane) [ -f "$d/$w.$mode" ] && cat "$d/$w.$mode" || exit 1 ;;
  send-keys)
    echo "$*" >>"$d/keys.log"
    if [ -f "$d/$w.after" ]; then cp "$d/$w.after" "$d/$w.plain"; cp "$d/$w.after" "$d/$w.joined"; fi ;;
  *) exit 1 ;;
esac
"""

RULE = "─" * 60


def read_dialog(path, extra_option=True, extra_line=None):
    lines = ["  some earlier output", RULE, " Read outside the working directories", "", f"   Read({path})", "", " Do you want to proceed?"]
    lines += [" ❯ 1. Yes"]
    if extra_option:
        lines += [f" 2. Yes, allow reading from {Path(path).parent}/ during this session"]
    lines += [" 3. No", "", " Esc to cancel"]
    if extra_line:
        lines.insert(5, extra_line)
    return "\n".join(lines) + "\n"


BASH_DIALOG = "\n".join([
    "  working...", RULE, " Bash command", "",
    "   curl -s https://example.test/path/to/thing -o /home/x/.config/afa/secrets/key && echo " + "word " * 50,
    "   Run the downloader", "", " Do you want to proceed?", " ❯ 1. Yes", " 2. No", "", " Esc to cancel"]) + "\n"
CALM = "  Tests pass.\n\n✻ Cooked for 2m · done 7:55 AM\n" + RULE + "\n❯ \n" + RULE + "\n"


class LaneDialog(unittest.TestCase):
    def setUp(self):
        self.home = Path(fresh_dir(self))
        self.lanes = self.home / ".claude" / "state" / "lanes"
        self.lanes.mkdir(parents=True)
        self.repo = self.home / "repos" / "proj"
        self.repo.mkdir(parents=True)
        self.tmx = self.home / "tmux"
        self.tmx.mkdir()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        (self.bin / "tmux").write_text(TMUX_STUB)
        (self.bin / "tmux").chmod(0o755)
        rows = ["\t".join(["2026-11-28", n, str(self.repo), "sonnet", "subscription", "-", "-", "-", "0", "high", "off", "100", "-", "-", "-"]) for n in ("alpha", "beta")]
        (self.lanes / "index.tsv").write_text("\n".join(rows) + "\n")

    def pane(self, name, screen, cmd="claude", after=None):
        (self.tmx / f"{name}.cmd").write_text(cmd + "\n")
        (self.tmx / f"{name}.plain").write_text(screen)
        (self.tmx / f"{name}.joined").write_text(screen)
        if after is not None:
            (self.tmx / f"{name}.after").write_text(after)

    def run_dialog(self, *args):
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_TMUX": str(self.tmx), "LANE_DIALOG_SETTLE": "0"}
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "lane_dialog.py"), *args], capture_output=True, text=True, env=env, timeout=60)

    def keys(self):
        p = self.tmx / "keys.log"
        return p.read_text().splitlines() if p.exists() else []

    def recycle_log(self):
        p = self.lanes / "recycle.log"
        return p.read_text() if p.exists() else ""

    # ---- showing ----

    def test_no_dialog_exits_1(self):
        self.pane("alpha", CALM)
        r = self.run_dialog("alpha")
        self.assertEqual(r.returncode, 1)
        self.assertIn("dialog: no", r.stdout)

    def test_unknown_lane_and_missing_window_exit_2(self):
        self.assertEqual(self.run_dialog("nope").returncode, 2)
        self.assertEqual(self.run_dialog("alpha").returncode, 2)  # in the index, but no window

    def test_shows_the_whole_command_and_every_target_and_sends_nothing(self):
        self.pane("alpha", BASH_DIALOG)
        r = self.run_dialog("alpha")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dialog: YES (permission prompt)", r.stdout)
        self.assertIn("word " * 49 + "word", r.stdout)  # the long line is not cut
        self.assertIn("url: https://example.test/path/to/thing", r.stdout)
        self.assertIn("path: /home/x/.config/afa/secrets/key", r.stdout)
        self.assertIn("--approve is refused", r.stdout)
        self.assertEqual(self.keys(), [])

    def test_read_dialog_is_named_and_approve_is_offered_for_a_checked_path(self):
        f = self.repo / "notes.txt"
        f.write_text("x")
        self.pane("alpha", read_dialog(f))
        r = self.run_dialog("alpha")
        self.assertIn("read outside the working directories", r.stdout)
        self.assertIn(f"--approve would press 2 (read of {f.resolve()})", r.stdout)
        self.assertEqual(self.keys(), [])

    # ---- answering ----

    def test_deny_presses_escape_and_logs_it(self):
        self.pane("alpha", BASH_DIALOG, after=CALM)
        r = self.run_dialog("alpha", "--deny")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.keys(), ["-t lanes:alpha Escape"])
        self.assertIn("the dialog is gone", r.stdout)
        self.assertIn("DIALOG-DENIED", self.recycle_log())

    def test_approve_a_read_of_a_checked_path_presses_the_session_option(self):
        f = self.repo / "notes.txt"
        f.write_text("x")
        self.pane("alpha", read_dialog(f), after=CALM)
        r = self.run_dialog("alpha", "--approve")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.keys(), ["-t lanes:alpha 2"])
        self.assertIn("pressed 2; the dialog is gone", r.stdout)
        self.assertIn("DIALOG-ANSWERED-READ", self.recycle_log())

    def test_approve_picks_plain_yes_when_no_session_option_is_shown(self):
        f = self.repo / "notes.txt"
        f.write_text("x")
        self.pane("alpha", read_dialog(f, extra_option=False))
        self.run_dialog("alpha", "--approve")
        self.assertEqual(self.keys(), ["-t lanes:alpha 1"])

    def test_approve_refuses_a_bash_permission_prompt(self):
        self.pane("alpha", BASH_DIALOG)
        r = self.run_dialog("alpha", "--approve")
        self.assertEqual(r.returncode, 3)
        self.assertIn("Jonathan's word", r.stderr)
        self.assertEqual(self.keys(), [])

    def test_approve_refuses_a_read_outside_the_allowed_folders(self):
        secret = self.home / ".config" / "afa"
        secret.mkdir(parents=True)
        (secret / "token").write_text("x")
        self.pane("alpha", read_dialog(secret / "token"))
        r = self.run_dialog("alpha", "--approve")
        self.assertEqual(r.returncode, 3)
        self.assertIn("the hub decides that read", r.stderr)
        self.assertEqual(self.keys(), [])

    def test_approve_refuses_a_symlink_that_leaves_the_repos(self):
        outside = self.home / ".config"
        outside.mkdir()
        (outside / "key").write_text("x")
        link = self.repo / "link"
        link.symlink_to(outside / "key")
        self.pane("alpha", read_dialog(link))
        self.assertEqual(self.run_dialog("alpha", "--approve").returncode, 3)
        self.assertEqual(self.keys(), [])

    def test_approve_refuses_a_missing_path_and_a_relative_one(self):
        self.pane("alpha", read_dialog(self.repo / "gone.txt"))
        self.assertEqual(self.run_dialog("alpha", "--approve").returncode, 3)
        self.pane("alpha", read_dialog("relative/file.txt"))
        self.assertEqual(self.run_dialog("alpha", "--approve").returncode, 3)
        self.assertEqual(self.keys(), [])

    def test_approve_refuses_when_the_dialog_holds_anything_else(self):
        f = self.repo / "notes.txt"
        f.write_text("x")
        self.pane("alpha", read_dialog(f, extra_line="   Bash(rm -rf x)"))
        self.assertEqual(self.run_dialog("alpha", "--approve").returncode, 3)
        self.assertEqual(self.keys(), [])

    def test_a_dead_pane_is_not_a_dialog(self):
        self.pane("alpha", BASH_DIALOG, cmd="bash")
        self.assertEqual(self.run_dialog("alpha", "--approve").returncode, 1)
        self.assertEqual(self.keys(), [])

    def test_deny_and_approve_cannot_be_combined(self):
        self.assertEqual(self.run_dialog("alpha", "--deny", "--approve").returncode, 2)

    # ---- parity with the shell rule ----

    def shell_answer(self, screen):
        """Run lane.sh's own read_dialog_answer on the screen. -> 'num<TAB>path' or None."""
        src = (SCRIPTS / "lane.sh").read_text()
        m = re.search(r"^read_dialog_answer\(\) \{\n.*?^\}\n", src, re.S | re.M)
        if m is None:
            self.fail("read_dialog_answer() not found in lane.sh")
        (self.tmx / "par.plain").write_text(screen)
        script = f"SESSION=lanes\nTAB=$'\\t'\n{m.group(0)}\nread_dialog_answer par\n"
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_TMUX": str(self.tmx), "LANG": "C.UTF-8"}
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=30)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    def python_answer(self, screen):
        num, info = lane_dialog.read_dialog_answer(screen, home=str(self.home), uid=os.getuid())
        return f"{num}\t{info}" if num else None

    def test_python_port_agrees_with_lane_sh_on_every_screen(self):
        f = self.repo / "notes.txt"
        f.write_text("x")
        secret = self.home / ".config"
        secret.mkdir()
        (secret / "key").write_text("x")
        link = self.repo / "link"
        link.symlink_to(secret / "key")
        screens = [
            read_dialog(f), read_dialog(f, extra_option=False), read_dialog(f, extra_line="   Bash(rm -rf x)"),
            read_dialog(secret / "key"), read_dialog(link), read_dialog(self.repo / "gone.txt"), read_dialog("relative.txt"),
            read_dialog("~/repos/proj/notes.txt"), BASH_DIALOG, CALM,
            read_dialog(f).replace(" 3. No", " 3. Yes, and don't ask again for this folder"),
            read_dialog(f) + read_dialog(f),
        ]
        for s in screens:
            with self.subTest(screen=s[:120]):
                self.assertEqual(self.python_answer(s), self.shell_answer(s))
        # and the allowed ones really are answered, so the test is not "both refuse everything"
        self.assertEqual(self.python_answer(screens[0]), f"2\t{f.resolve()}")


if __name__ == "__main__":
    unittest.main()
