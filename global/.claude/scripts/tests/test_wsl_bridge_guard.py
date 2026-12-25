"""wsl_bridge_guard.py (24 Dec 2026): the shortage of 24 Dec played on a fake machine, against the watchdog of that day and against the guard.

Nothing here touches the real kernel. The numbers are the ones measured that morning while Docker started: large free blocks fell by about
55 a second (3,946 to 1,925 in 37 s), a compaction brought back up to 1,383 (1,925 to 3,308), a cache drop left 5,823."""
import importlib.util
import io
import json
import os
import shutil
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wsl_bridge_guard as g  # noqa: E402
import wsl_bridge_watchdog as wd  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

FALL_PER_S = 55
START = 3946
COMPACT_GAIN = 1383
AFTER_DROP = 5823


class Machine:
    """A fake /proc whose big blocks run out, and a WSL link that needs at least one of them."""

    def __init__(self, blocks=START, fall=FALL_PER_S, compact_gain=COMPACT_GAIN, after_drop=AFTER_DROP):
        self.blocks, self.fall, self.compact_gain, self.after_drop = blocks, fall, compact_gain, after_drop
        self.t = 1_000_000.0
        self.sysctl = {wd.sysctl_path(k): "%d\n" % v for k, v in wd.DESIRED.items()}
        self.drops, self.compacts = [], []

    def tick(self):
        self.t += 1
        self.blocks = max(0, self.blocks - self.fall)

    def read(self, path):
        if path == "/proc/buddyinfo":
            return "Node 0, zone   Normal  0 0 0 0 0 0 0 %d 0 0 0\n" % self.blocks
        if path == "/proc/meminfo":
            return "MemFree:        16000000 kB\nSReclaimable:     500000 kB\n"
        return self.sysctl[path]

    def write(self, path, text):
        if path == g.COMPACT:
            self.compacts.append(self.t)
            if self.compact_gain:
                self.blocks = min(self.after_drop, self.blocks + self.compact_gain)
        elif path == g.DROP:
            self.drops.append(self.t)
            if self.compact_gain or self.after_drop > self.blocks:
                self.blocks = max(self.blocks, self.after_drop)
        else:
            self.sysctl[path] = text + "\n"

    def watchdog_root(self, script):
        """The watchdog's two routes on 24 Dec: Docker did not answer, and wsl.exe opens a session only while a big block is free."""
        if self.blocks < 1:
            return False, "none"
        if "compact_memory" in script:
            self.write(g.DROP if "drop_caches" in script else g.COMPACT, "1")
        return True, "wsl"


class Shortage(unittest.TestCase):
    def setUp(self):
        self.sd = fresh_dir(self)
        for patch in (mock.patch.dict(os.environ, {"WSL_BRIDGE_STATE": self.sd}), mock.patch.object(wd, "GUARD_SCRIPT", os.path.join(self.sd, "none"))):
            patch.start()
            self.addCleanup(patch.stop)

    def play(self, m, look, every, seconds=600):
        """Seconds with no big block (no new session can open), and the lowest count seen."""
        dead, low = 0, m.blocks
        for second in range(seconds):
            if second % every == 0:
                look()
            m.tick()
            low = min(low, m.blocks)
            dead += m.blocks == 0
        return dead, low

    def test_the_watchdog_of_24_december_misses_it_and_never_gets_back(self):
        m = Machine()
        tmp = fresh_dir(self, prefix="faketmp-")
        vfs = lambda path: mock.Mock(f_files=1000, f_ffree=900, f_blocks=1000, f_bfree=900, f_bavail=900)

        def look():
            with redirect_stdout(io.StringIO()):
                wd.run([], read=m.read, root=m.watchdog_root, probe=lambda: m.blocks > 0, now=lambda: m.t, churn_of=lambda: "",
                       statvfs=vfs, tmp_dir=tmp, sleep=lambda s: None)

        dead, low = self.play(m, look, every=30)  # lane_watch calls it every 30 s while one is armed: its best case
        self.assertEqual(low, 0)
        self.assertGreater(dead, 450)  # it saw 591 blocks ("fine", its line is 200), then 0 and no way left to reach root
        log = Path(self.sd, "heal.log").read_text()
        self.assertIn("steps=compact-failed,drop_caches+compact-failed route=none", log)

    def test_the_guard_keeps_the_link_open_through_the_same_shortage(self):
        m = Machine()
        guard = g.Guard(read=m.read, write=m.write, now=lambda: m.t)
        dead, low = self.play(m, guard.step, every=g.INTERVAL_S)
        self.assertEqual(dead, 0)
        self.assertGreater(low, g.DROP_BLOCKS)  # compaction alone was enough: no cache was dropped
        self.assertEqual(m.drops, [])

    def test_when_compaction_stops_helping_the_guard_drops_caches_and_still_holds(self):
        m = Machine(compact_gain=190)  # the weakest compaction seen that morning (1,812 to 2,002)
        guard = g.Guard(read=m.read, write=m.write, now=lambda: m.t)
        dead, low = self.play(m, guard.step, every=g.INTERVAL_S)
        self.assertEqual(dead, 0)
        self.assertGreater(low, 0)
        self.assertTrue(m.drops)
        self.assertLessEqual(len(m.drops), 600 // g.DROP_GAP_S)

    def test_cached_file_names_holding_9_gb_are_dropped_too_because_dropping_file_data_alone_leaves_them(self):
        """24 Dec, 10:39: 7.5 million cached file names held 9.4 GB that compaction cannot move, and drop_caches=1 does not free."""
        class Names(Machine):
            def read(self, path):
                if path == "/proc/meminfo":
                    return "MemFree:        8000000 kB\nSReclaimable:    %d kB\n" % self.names_kb
                return super().read(path)

            def write(self, path, text):
                if path == g.DROP:
                    self.drops.append(text)
                    if text == "3":
                        self.names_kb, self.blocks = 100000, self.after_drop
                    return
                super().write(path, text)

        m = Names(blocks=600, fall=0, compact_gain=0)
        m.names_kb = 9_800_000
        m.write(g.DROP, "1")  # what the stand-in does: nothing comes back
        self.assertEqual(m.blocks, 600)
        g.Guard(read=m.read, write=m.write, now=lambda: m.t).step()
        self.assertEqual(m.drops, ["1", "3"])
        self.assertEqual(m.blocks, AFTER_DROP)

    def test_a_drop_that_worked_is_not_repeated_at_once(self):
        m = Machine(blocks=500, fall=0, compact_gain=0)
        guard = g.Guard(read=m.read, write=m.write, now=lambda: m.t)
        guard.step()
        self.assertEqual((len(m.drops), guard.drop_worked), (1, True))
        for later, drops in ((g.INTERVAL_S, 1), (g.DROP_GAP_S, 2)):
            m.blocks, m.t = 500, m.drops[0] + later
            guard.step()
            self.assertEqual(len(m.drops), drops)

    def test_a_shortage_that_dropping_cannot_fix_does_not_become_a_stream_of_drops(self):
        m = Machine(blocks=50, fall=0, compact_gain=0, after_drop=0)
        guard = g.Guard(read=m.read, write=m.write, now=lambda: m.t)
        self.play(m, guard.step, every=g.INTERVAL_S, seconds=3600)
        self.assertLessEqual(len(m.drops), 3600 // g.UNHELPFUL_GAP_S + 1)

    def refilling(self, guard, m, seconds, start):
        """Every look finds the cache full again and 200 blocks left, and every drop works: the critical, 20 s path."""
        for second in range(start, start + seconds, g.INTERVAL_S):
            m.t, m.blocks = 1_000_000.0 + second, 200
            guard.step()

    def test_drops_that_keep_working_on_a_refilling_cache_stop_at_the_hourly_ceiling(self):
        m, lines = Machine(fall=0, compact_gain=0), []
        guard = g.Guard(read=m.read, write=m.write, now=lambda: m.t, log=lines.append)
        self.refilling(guard, m, 3600, 0)
        self.assertEqual(len(m.drops), g.DROPS_PER_HOUR)  # without the ceiling: 180
        self.assertEqual(len([x for x in lines if x.startswith("ceiling of 60")]), 1)
        self.assertGreater(guard.held, 0)
        self.assertEqual(len(m.compacts), 3600 // g.INTERVAL_S + g.DROPS_PER_HOUR)  # it went on compacting at every look
        self.refilling(guard, m, 7200, 3600)
        self.assertGreater(len(m.drops), g.DROPS_PER_HOUR)  # old drops age out, so it drops again
        for first in m.drops:
            self.assertLessEqual(len([x for x in m.drops if first <= x < first + 3600]), g.DROPS_PER_HOUR)

    def test_a_docker_start_that_zeroes_the_reserve_is_put_back_on_the_next_look(self):
        m = Machine(fall=0)
        key = wd.sysctl_path("vm.compaction_proactiveness")
        m.sysctl[key] = "0\n"
        lines = []
        g.Guard(read=m.read, write=m.write, now=lambda: m.t, log=lines.append).step()
        self.assertEqual(m.sysctl[key].strip(), "30")
        self.assertEqual(lines, ["reserve vm.compaction_proactiveness set to 30 (was 0)"])
        self.assertEqual((m.compacts, m.drops), ([], []))  # healthy blocks: nothing else is done


class Loop(unittest.TestCase):
    def setUp(self):
        self.d = fresh_dir(self)
        self.state, self.lock, self.log = (os.path.join(self.d, n) for n in ("guard.json", "guard.lock", "guard.log"))

    def test_it_counts_blocks_the_way_the_watchdog_does(self):
        text = "Node 0, zone    DMA32  1 2 3 4 5 6 7 8 9 10 11\nNode 0, zone   Normal  1 2 3 4 5 6 7 8 9 10 11\n"
        self.assertEqual(g.big_blocks(text), wd.big_blocks(text))
        self.assertEqual(g.big_blocks(text), 2 * (8 + 9 * 2 + 10 * 4 + 11 * 8))

    def test_a_failed_look_is_logged_once_a_minute_and_the_loop_goes_on(self):
        lines = []
        guard = g.Guard(read=mock.Mock(side_effect=OSError("gone")), now=lambda: 100.0, log=lines.append)
        g.loop(guard, self.state, rounds=5, sleep=lambda s: None)
        self.assertEqual(len([x for x in lines if x.startswith("look failed")]), 1)

    def test_every_look_writes_the_heartbeat(self):
        m = Machine(fall=0)
        g.loop(g.Guard(read=m.read, write=m.write, now=lambda: m.t), self.state, rounds=1, sleep=lambda s: None)
        beat = json.loads(Path(self.state).read_text())
        self.assertEqual((beat["blocks"], beat["pid"]), (START, os.getpid()))

    def test_a_restart_does_not_start_the_hours_count_again(self):
        m = Machine(blocks=200, fall=0, compact_gain=0)
        Path(self.state).write_text(json.dumps({"drop_times": [int(m.t) - 60] * g.DROPS_PER_HOUR, "held": 0}))

        def read(path):
            return Path(path).read_text() if path == self.state else m.read(path)

        with mock.patch.object(g.os, "geteuid", return_value=0), mock.patch.object(g.os, "umask"), \
                mock.patch.object(g.Guard.__init__, "__defaults__", (read, m.write, None, lambda: m.t)):
            g.main([], lock=self.lock, state=self.state, log_path=self.log, rounds=1, sleep=lambda s: None)
        self.assertEqual(m.drops, [])
        beat = json.loads(Path(self.state).read_text())
        self.assertEqual((len(beat["drop_times"]), beat["held"]), (g.DROPS_PER_HOUR, int(m.t)))

    def test_a_changed_file_restarts_the_loop(self):
        m = Machine(fall=0)
        restarts = []
        g.loop(g.Guard(read=m.read, write=m.write, now=lambda: m.t), self.state, rounds=1, sleep=lambda s: None,
               changed=lambda: True, restart=lambda: restarts.append(1))
        self.assertEqual(restarts, [1])

    def installed_copy(self, mode):
        """The guard loaded from a folder of its own, run as root for two looks with its file rewritten between them."""
        lib = os.path.join(self.d, "lib%o" % mode)
        os.mkdir(lib)
        for name in ("wsl_bridge_guard.py", "wsl_reserve.py"):
            shutil.copy(os.path.join(os.path.dirname(g.__file__), name), lib)
            os.chmod(os.path.join(lib, name), 0o644)
        os.chmod(lib, 0o755)
        spec = importlib.util.spec_from_file_location("guard_copy_%o" % mode, os.path.join(lib, "wsl_bridge_guard.py"))
        copy = importlib.util.module_from_spec(spec)
        saved = sys.modules.pop("wsl_reserve")
        self.addCleanup(sys.modules.__setitem__, "wsl_reserve", saved)
        sys.path.insert(0, lib)
        self.addCleanup(lambda: [sys.path.remove(lib) for _ in range(sys.path.count(lib))])
        spec.loader.exec_module(copy)
        me = copy.__file__

        def rewrite(_seconds):
            os.chmod(me, mode)
            os.utime(me, (1, 1))

        m = Machine(fall=0)
        with mock.patch.object(copy.os, "geteuid", return_value=0), mock.patch.object(copy.os, "execv") as execv, \
                mock.patch.object(copy, "read_file", m.read), mock.patch.object(copy.Guard.__init__, "__defaults__", (m.read, m.write, None, lambda: m.t)), \
                mock.patch.object(copy.os, "umask"):
            copy.main([], lock=self.lock + str(mode), state=self.state, log_path=self.log, rounds=2, sleep=rewrite, owner=os.getuid())
        return me, execv

    def test_a_new_root_only_copy_is_started_isolated(self):
        me, execv = self.installed_copy(0o644)
        execv.assert_called_once_with(sys.executable, [sys.executable, "-I", me])

    def test_a_new_copy_a_person_can_write_is_not_picked_up(self):
        _, execv = self.installed_copy(0o666)
        execv.assert_not_called()
        self.assertIn("not root-only", Path(self.log).read_text())

    def test_a_second_copy_leaves_at_once(self):
        held = g.take_lock(self.lock)
        self.addCleanup(held.close)
        with mock.patch.object(g.os, "geteuid", return_value=0):
            self.assertEqual(g.main([], lock=self.lock, state=self.state, log_path=self.log), 0)
        self.assertFalse(os.path.exists(self.log))

    def test_without_root_it_refuses(self):
        with mock.patch.object(g.os, "geteuid", return_value=1000), redirect_stderr(io.StringIO()):
            self.assertEqual(g.main([], lock=self.lock, state=self.state, log_path=self.log), 2)

    def test_the_log_is_cut_when_it_grows(self):
        Path(self.log).write_text("x" * (g.LOG_MAX + 1))
        g.logger(self.log)("next")
        self.assertTrue(os.path.exists(self.log + ".1"))
        self.assertIn("next", Path(self.log).read_text())
        self.assertLess(os.path.getsize(self.log), 100)

    def test_it_imports_nothing_from_a_persons_folder_but_the_reserve_values(self):
        src = Path(g.__file__).read_text()
        imports = [x.split()[1] for x in src.splitlines() if x.startswith("import ")]
        self.assertEqual(sorted(imports), ["argparse", "datetime", "fcntl", "json", "os", "sys", "time", "wsl_reserve"])


if __name__ == "__main__":
    unittest.main()
