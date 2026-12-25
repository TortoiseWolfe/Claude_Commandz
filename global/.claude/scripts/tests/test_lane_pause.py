"""lane_pause.sh never leaves a lane's claude stopped at the terminal (23 Dec 2026: seven lanes were paused with kill -STOP and resumed with kill -CONT; claude
came back as a background job of the window's shell, the terminal stopped it again, and they sat at a shell prompt for over four hours).

The window is a real bash on a real pseudo-terminal with job control, running a copy of cat called claude (cat reads the terminal, so a background one is stopped
by the terminal exactly as claude was). A stub tmux answers pane_pid and pane_current_command from /proc (the terminal's foreground process) and types keys
into the pseudo-terminal, so no tmux program is needed."""

import os
import pty
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402

TMUX = r'''#!/usr/bin/env python3
import os, sys
d = os.environ["LP_FAKE"]
a = sys.argv[1:]
cmd = a[0]
pane = int(open(d + "/pane.pid").read())
if cmd == "display":
    fmt = a[-1]
    if fmt == "#{pane_pid}":
        print(pane)
    elif fmt == "#{pane_current_command}":
        tp = open("/proc/%d/stat" % pane).read().rpartition(")")[2].split()[5]
        print(open("/proc/%s/comm" % tp).read().strip())
elif cmd == "send-keys":
    keys = [k for k in a[3:]]
    text = "".join("\n" if k == "Enter" else k for k in keys)
    with open(d + "/keys.fifo", "w") as f:
        f.write(text)
else:
    sys.exit(1)
'''


def state_of(pid):
    try:
        return Path("/proc/%d/stat" % pid).read_text().rpartition(")")[2].split()[0]
    except OSError:
        return ""


class LanePauseTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        (self.d / "bin").mkdir()
        shutil.copy(shutil.which("cat"), self.d / "bin" / "claude")
        tmux = self.d / "tmux"
        tmux.write_text(TMUX)
        tmux.chmod(tmux.stat().st_mode | stat.S_IXUSR)
        os.mkfifo(self.d / "keys.fifo")
        env = dict(os.environ, PATH="%s:%s" % (self.d / "bin", os.environ["PATH"]), PS1="$ ", TERM="dumb", LP_FAKE=str(self.d))
        self.pane, self.master = pty.fork()
        if self.pane == 0:
            os.execvpe("bash", ["bash", "--norc", "--noprofile", "-i"], env)
        (self.d / "pane.pid").write_text(str(self.pane))
        self.alive = True
        threading.Thread(target=self._drain, daemon=True).start()
        threading.Thread(target=self._keys, daemon=True).start()
        self.addCleanup(self._stop)
        time.sleep(0.4)
        os.write(self.master, b"claude\n")
        self.claude = self._wait_child()
        self.env = dict(os.environ, LANE_PAUSE_TMUX=str(tmux), LANE_SESSION="lanes", LANE_PAUSE_DIR=str(self.d / "pauses"), LANE_PAUSE_WAIT="6", LP_FAKE=str(self.d))

    def _drain(self):
        while self.alive:
            try:
                if not os.read(self.master, 4096):
                    return
            except OSError:
                return

    def _keys(self):
        while self.alive:
            try:
                with open(self.d / "keys.fifo") as f:
                    data = f.read()
                if data and self.alive:
                    os.write(self.master, data.encode())
            except OSError:
                return

    def _stop(self):
        self.alive = False
        try:
            os.kill(self.claude, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
        try:
            os.kill(self.pane, signal.SIGKILL)
            os.waitpid(self.pane, 0)
        except OSError:
            pass
        try:
            with open(self.d / "keys.fifo", "w") as f:
                f.write("")
        except OSError:
            pass
        os.close(self.master)

    def _wait_child(self):
        for _ in range(40):
            for p in os.listdir("/proc"):
                if p.isdigit():
                    try:
                        if int(Path("/proc/%s/stat" % p).read_text().rpartition(")")[2].split()[1]) == self.pane:
                            return int(p)
                    except (OSError, IndexError, ValueError):
                        pass
            time.sleep(0.1)
        self.fail("claude did not start under the test shell")

    def front(self):
        tp = Path("/proc/%d/stat" % self.pane).read_text().rpartition(")")[2].split()[5]
        return Path("/proc/%s/comm" % tp).read_text().strip()

    def lp(self, *args):
        r = subprocess.run(["bash", str(SCRIPTS / "lane_pause.sh"), *args], capture_output=True, text=True, timeout=60, env=self.env)
        return r.returncode, r.stdout + r.stderr

    def settle(self, want_state=None, secs=3):
        for _ in range(int(secs * 10)):
            if want_state and state_of(self.claude) in want_state:
                return
            time.sleep(0.1)

    def stop_and_let_the_shell_take_the_terminal(self):
        """A real pause lasts minutes: by the time the CONT comes, the shell has the terminal back. Wait for that, or the CONT races the shell."""
        os.kill(self.claude, signal.SIGSTOP)
        self.settle("T")
        for _ in range(50):
            if self.front() == "bash":
                return
            time.sleep(0.1)
        self.fail("the shell never took the terminal back after the stop")

    def test_the_old_way_leaves_claude_stopped_at_the_terminal(self):
        self.assertEqual((state_of(self.claude) in "SR", self.front()), (True, "claude"))
        self.stop_and_let_the_shell_take_the_terminal()
        os.kill(self.claude, signal.SIGCONT)
        time.sleep(1.5)
        self.assertEqual(state_of(self.claude), "T", "the bug: a bare CONT puts claude in the background and the terminal stops it again")
        self.assertEqual(self.front(), "bash")
        rc, out = self.lp("status", "lane")
        self.assertIn("STOPPED-AT-TERMINAL", out)

    def test_continue_after_the_old_way_brings_claude_back_to_the_foreground(self):
        self.stop_and_let_the_shell_take_the_terminal()
        os.kill(self.claude, signal.SIGCONT)
        time.sleep(1.5)
        rc, out = self.lp("continue", "lane")
        self.assertEqual(rc, 0, out)
        self.assertIn("running and has the terminal", out)
        self.assertEqual((state_of(self.claude), self.front()), ("S", "claude"))

    def test_pause_then_continue_ends_in_the_foreground_and_keeps_a_record_only_while_paused(self):
        rc, out = self.lp("pause", "lane")
        self.assertEqual(rc, 0, out)
        self.assertIn("paused claude %d" % self.claude, out)
        self.settle("T")
        self.assertEqual(state_of(self.claude), "T")
        rec = self.d / "pauses" / "lane"
        self.assertTrue(rec.exists())
        self.assertEqual(rec.read_text().split("\t")[0], str(self.claude))
        rc, out = self.lp("continue", "lane")
        self.assertEqual(rc, 0, out)
        self.assertEqual((state_of(self.claude), self.front()), ("S", "claude"))
        self.assertFalse(rec.exists())

    def test_continue_on_a_running_lane_changes_nothing(self):
        rc, out = self.lp("continue", "lane")
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing to do", out)
        self.assertEqual(state_of(self.claude), "S")

    def test_a_lane_name_with_a_strange_character_is_refused(self):
        rc, out = self.lp("pause", "a;b")
        self.assertEqual(rc, 1)
        self.assertIn("refused", out)

    def test_a_window_with_no_claude_is_said_plainly(self):
        os.kill(self.claude, signal.SIGKILL)
        time.sleep(0.5)
        rc, out = self.lp("continue", "lane")
        self.assertEqual(rc, 1)
        self.assertIn("no claude in its window", out)


if __name__ == "__main__":
    unittest.main()
