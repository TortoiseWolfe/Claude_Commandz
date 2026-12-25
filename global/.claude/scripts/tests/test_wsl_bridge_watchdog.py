"""wsl_bridge_watchdog.py: the 19 Oct 2026 buddyinfo (no free block at order 7 or above) triggers a heal, the healed state does not,
a heal that fails or a probe that fails wakes the hub (alert file), and nothing runs twice inside five minutes."""

import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wsl_bridge_watchdog as wd  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

# /proc/buddyinfo copied from ~/.claude/state/wsl-bridge/2026-10-19-evidence.txt, 8:17 PM, 33 h up: cmd.exe timed out at 10 s.
FAILING = """\
Node 0, zone    DMA32  10488   5205   3188   2747    575     50      2      0      0      0      0
Node 0, zone   Normal  18761  14525   7734   4575   1675    322     67      0      0      0      0
"""
# The same VM after the hub's drop_caches=1 + compact_memory (/proc/buddyinfo at 8:50 PM): cmd.exe answers in 0.03 s.
HEALED = """\
Node 0, zone    DMA32  12889  15542  11341  11843   5760   2583   1296    692    298    113     15
Node 0, zone   Normal  73910 221297 232480 157752  80585  34169  10293   1716    197     41      0
"""
# Compacted but cache still holds the memory: 100 order-7 blocks short of enough.
PARTIAL = """\
Node 0, zone   Normal  26444   9396   6932   3991   1547    317     60     60      0      0      0
"""
LOW_FREE = "MemFree:          917504 kB\nCached:         33554432 kB\n"
HIGH_FREE = "MemFree:        27262976 kB\nCached:          7000000 kB\n"
# Free memory pinned near the watermark with a large reclaimable slab (made-up numbers in the shape of a stuck state).
SLAB_FREE = "MemFree:          917504 kB\nCached:          5000000 kB\nSlab:            8704000 kB\nSReclaimable:    7987200 kB\n"
SLAB_GONE = "MemFree:        27262976 kB\nCached:          5000000 kB\nSlab:             614400 kB\nSReclaimable:     102400 kB\n"
SYSCTL_OK ={wd.sysctl_path(k): "%d\n" % v for k, v in wd.DESIRED.items()}


def vfs(inodes=10, space=10):
    """A fake os.statvfs result: `inodes` and `space` are the percent used."""
    return lambda path: mock.Mock(f_files=1000, f_ffree=1000 - inodes * 10, f_blocks=1000, f_bfree=1000 - space * 10, f_bavail=1000 - space * 10)


class Box:
    """A fake /proc and a fake root: running a script changes what the next read returns."""

    def __init__(self, buddy=FAILING, meminfo=LOW_FREE, sysctl=None, effects=None, root_ok=True):
        self.files = {"/proc/buddyinfo": buddy, "/proc/meminfo": meminfo, **(SYSCTL_OK if sysctl is None else sysctl)}
        self.effects = effects or {}  # substring of the script -> (buddy, meminfo) it leaves behind
        self.root_ok = root_ok
        self.root_route = "docker"
        self.scripts = []

    def read(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def root(self, script):
        self.scripts.append(script)
        if not self.root_ok:
            return False, "none"
        for key, (buddy, meminfo) in self.effects.items():
            if key in script:
                self.files["/proc/buddyinfo"], self.files["/proc/meminfo"] = buddy, meminfo
        for k, v in wd.DESIRED.items():
            if "echo %d > %s" % (v, wd.sysctl_path(k)) in script:
                self.files[wd.sysctl_path(k)] = "%d\n" % v
        return True, self.root_route


class Watchdog(unittest.TestCase):
    def setUp(self):
        self.sd = fresh_dir(self)
        self.tmp = fresh_dir(self, prefix="faketmp-")  # the fake /tmp: the tests never sweep or scan the real one
        self.statvfs = vfs()
        self.env = mock.patch.dict(os.environ, {"WSL_BRIDGE_STATE": self.sd})
        self.env.start()
        self.addCleanup(self.env.stop)
        # this machine's installed memory guard and its heartbeat are never read by a test
        for name, value in (("GUARD_SCRIPT", os.path.join(self.sd, "no-guard")), ("GUARD_STATE", os.path.join(self.sd, "no-guard.json"))):
            patch = mock.patch.object(wd, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.t = 1_000_000.0

    def go(self, box, *argv, probe=True, dt=0, churn="", statvfs=None, display=True, sleeps=None):
        self.t += dt
        out = io.StringIO()
        probes = probe if isinstance(probe, list) else [probe] * 5
        with redirect_stdout(out):
            rc = wd.run(list(argv), read=box.read, root=box.root, probe=lambda: probes.pop(0), now=lambda: self.t, churn_of=lambda: churn,
                         statvfs=statvfs or self.statvfs, tmp_dir=self.tmp, display=lambda: display,
                         sleep=(sleeps.append if sleeps is not None else (lambda s: None)))
        return rc, out.getvalue()

    def alert(self):
        p = os.path.join(self.sd, "alert")
        return open(p).read() if os.path.exists(p) else None

    def heal_log(self):
        p = os.path.join(self.sd, "heal.log")
        return open(p).read() if os.path.exists(p) else ""

    # ---- 24 Dec 2026: a cut-off heal left no line, and the memory guard must not die unseen
    def test_a_heal_cut_off_part_way_still_leaves_a_line(self):
        box = Box()

        def killed(script):  # the run is ended while root is working: nothing after this runs
            raise SystemExit("killed by a time limit")

        box.root = killed
        with self.assertRaises(SystemExit):
            self.go(box)
        self.assertIn("heal-start order7+ blocks 0", self.heal_log())

    def test_the_heal_runs_before_the_disk_reader_is_named(self):
        # naming it redacts a command line, which took 1 min 45 s on the loaded machine of 24 Dec: the heal must not wait for that
        order, box = [], Box(effects={"compact_memory": (HEALED, HIGH_FREE)})
        root = box.root
        box.root = lambda script: order.append("root") or root(script)
        with redirect_stdout(io.StringIO()):
            wd.run([], read=box.read, root=box.root, probe=lambda: True, now=lambda: self.t, churn_of=lambda: order.append("named") or "",
                   statvfs=self.statvfs, tmp_dir=self.tmp, sleep=lambda s: None)
        self.assertEqual((order[0], order[-1]), ("root", "named"))

    def test_a_second_run_says_it_did_nothing_instead_of_saying_nothing(self):
        with open(os.path.join(self.sd, "watchdog.lock"), "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            err = io.StringIO()
            with redirect_stderr(err):
                rc, out = self.go(Box())
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("holds the lock", err.getvalue())

    def guard_files(self, age=None):
        script, state = os.path.join(self.sd, "guard.py"), os.path.join(self.sd, "guard.json")
        Path(script).write_text("")
        os.utime(script, (self.t - 10 * wd.GUARD_QUIET_S,) * 2)  # installed long ago
        if age is not None:
            Path(state).write_text("{}")
            os.utime(state, (self.t - age, self.t - age))
        wd.GUARD_SCRIPT, wd.GUARD_STATE = script, state  # the patches of setUp restore both

    def test_an_installed_guard_that_went_quiet_wakes_the_hub(self):
        self.guard_files(age=wd.GUARD_QUIET_S)
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))
        self.assertIn("memory guard", self.alert())

    def test_an_installed_guard_that_never_started_wakes_the_hub(self):
        self.guard_files()
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))
        self.assertIn("memory guard", self.alert())

    def test_no_heartbeat_just_after_a_restart_wakes_nobody(self):
        self.guard_files()
        box = Box(buddy=HEALED, meminfo=HIGH_FREE)
        box.files["/proc/uptime"] = "%d.0 1.0\n" % (wd.GUARD_QUIET_S - 1)
        self.go(box)
        self.assertIsNone(self.alert())

    def test_no_heartbeat_just_after_the_install_wakes_nobody(self):
        self.guard_files()
        os.utime(wd.GUARD_SCRIPT, (self.t - 60,) * 2)
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))
        self.assertIsNone(self.alert())

    def test_a_quiet_guard_never_hides_a_bridge_that_does_not_answer(self):
        self.guard_files()
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE), "--probe", probe=False, dt=60)
        self.assertIn("NOT answering", self.alert())

    def test_two_alerts_in_one_run_are_both_kept(self):
        self.guard_files()
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE), "--probe", probe=False)
        self.assertIn("memory guard", self.alert())
        self.assertIn("NOT answering", self.alert())

    def test_a_line_added_in_the_same_run_moves_the_files_time_on_a_whole_second(self):
        path, times = os.path.join(self.sd, "alert"), []
        for name in ("one", "two", "three"):
            wd.write_alert(self.sd, self.t, name, sent="sent-" + name)
            times.append(int(os.stat(path).st_mtime))  # what lane_watch.sh compares (stat -c %Y)
        self.assertEqual(times, [int(self.t), int(self.t) + 1, int(self.t) + 2])
        self.assertEqual([line.split()[-1] for line in self.alert().splitlines()], ["one", "two", "three"])

    def capped(self, seconds_ago):
        self.guard_files(age=30)
        Path(wd.GUARD_STATE).write_text(json.dumps({"held": int(self.t) - seconds_ago}))
        os.utime(wd.GUARD_STATE, (self.t - 30,) * 2)
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))

    def test_a_guard_at_its_ceiling_wakes_the_hub(self):
        self.capped(60)
        self.assertIn("hourly ceiling", self.alert())

    def test_a_ceiling_reached_over_an_hour_ago_wakes_nobody(self):
        self.capped(3601)
        self.assertIsNone(self.alert())

    def test_a_guard_that_is_beating_wakes_nobody(self):
        self.guard_files(age=30)
        self.go(Box(buddy=HEALED, meminfo=HIGH_FREE))
        self.assertIsNone(self.alert())

    # ---- local Alpine selection (#312: a pruned alpine:3 tag must not strand the Docker route)
    def test_run_root_uses_an_existing_alpine_tag_without_pulling(self):
        image_id = "sha256:" + "a" * 64
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "image" in argv:
                return mock.Mock(returncode=0, stdout="%s alpine latest\n" % image_id)
            return mock.Mock(returncode=0, stdout=b"")

        with mock.patch.object(wd.subprocess, "run", side_effect=run):
            self.assertEqual(wd.run_root("echo ok"), (True, "docker"))

        self.assertEqual(len(calls), 2)
        self.assertIn(image_id, calls[1][0])
        self.assertIn("--pull=never", calls[1][0])
        self.assertFalse(any("pull" in argv for argv, _ in calls))
        for argv, kwargs in calls:
            self.assertEqual(argv[0], "timeout")
            self.assertIn("timeout", kwargs)

    def test_run_root_pulls_alpine_three_once_when_no_alpine_is_tagged(self):
        image_id = "sha256:" + "b" * 64
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "image" in argv:
                return mock.Mock(returncode=0, stdout="%s busybox latest\n" % image_id)
            return mock.Mock(returncode=0, stdout=b"")

        with mock.patch.object(wd.subprocess, "run", side_effect=run):
            self.assertEqual(wd.run_root("echo ok"), (True, "docker-pulled"))

        pull_calls = [(argv, kwargs) for argv, kwargs in calls if "pull" in argv]
        self.assertEqual(len(pull_calls), 1)
        self.assertEqual(pull_calls[0][0][-2:], ["pull", wd.IMAGE])
        self.assertIn(wd.IMAGE, calls[-1][0])
        self.assertIn("--pull=never", calls[-1][0])
        for argv, kwargs in calls:
            self.assertEqual(argv[0], "timeout")
            self.assertIn("timeout", kwargs)

    def test_run_root_does_not_pull_when_local_image_lookup_fails(self):
        for listing in (mock.Mock(returncode=1, stdout=""), subprocess.TimeoutExpired("docker image ls", 20)):
            with self.subTest(listing=type(listing).__name__):
                calls = []

                def run(argv, **kwargs):
                    calls.append((argv, kwargs))
                    if len(calls) == 1:
                        if isinstance(listing, BaseException):
                            raise listing
                        return listing
                    return mock.Mock(returncode=0, stdout=b"")

                with mock.patch.object(wd.subprocess, "run", side_effect=run):
                    self.assertEqual(wd.run_root("echo ok"), (True, "wsl"))
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1][0][2], "wsl.exe")
                self.assertTrue(all(argv[0] == "timeout" and "timeout" in kwargs for argv, kwargs in calls))

    def test_run_root_uses_wsl_when_pull_fails(self):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "image" in argv:
                return mock.Mock(returncode=0, stdout="")
            if "pull" in argv:
                return mock.Mock(returncode=1, stdout=b"")
            return mock.Mock(returncode=0, stdout=b"")

        with mock.patch.object(wd.subprocess, "run", side_effect=run):
            self.assertEqual(wd.run_root("echo ok"), (True, "wsl-after-pull-failed"))

        self.assertEqual(sum("pull" in argv for argv, _ in calls), 1)
        self.assertFalse(any("run" in argv for argv, _ in calls))
        self.assertEqual(calls[-1][0][2], "wsl.exe")
        self.assertTrue(all(argv[0] == "timeout" and "timeout" in kwargs for argv, kwargs in calls))

    def test_run_root_records_a_successful_pull_before_wsl_fallback(self):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if "image" in argv or "pull" in argv:
                return mock.Mock(returncode=0, stdout="" if "image" in argv else b"")
            if "docker" in argv:
                return mock.Mock(returncode=1, stdout=b"")
            return mock.Mock(returncode=0, stdout=b"")

        with mock.patch.object(wd.subprocess, "run", side_effect=run):
            self.assertEqual(wd.run_root("echo ok"), (True, "wsl-after-docker-pull"))
        self.assertEqual(sum("pull" in argv for argv, _ in calls), 1)

    def test_heal_log_records_when_docker_pulled_alpine(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        box.root_route = "docker-pulled"
        rc, _ = self.go(box)
        self.assertEqual(rc, 0)
        self.assertIn("route=docker-pulled", self.heal_log())

    # ---- the measurement
    def test_the_19_oct_buddyinfo_has_no_big_block_and_the_healed_one_has_plenty(self):
        self.assertEqual(wd.big_blocks(FAILING), 0)
        self.assertEqual(wd.big_blocks(HEALED), (692 + 298 * 2 + 113 * 4 + 15 * 8) + (1716 + 197 * 2 + 41 * 4))  # an order-8 block counts 2, order-9 4, order-10 8
        self.assertGreaterEqual(wd.big_blocks(HEALED), wd.MIN_BLOCKS)
        self.assertLess(wd.big_blocks(PARTIAL), wd.MIN_BLOCKS)

    def test_parse_reads_every_zone_and_ignores_other_lines(self):
        z = wd.parse_buddyinfo(FAILING + "garbage line\n")
        self.assertEqual(sorted(z), ["0/DMA32", "0/Normal"])
        self.assertEqual(z["0/Normal"][:3], [18761, 14525, 7734])

    # ---- the trigger
    def test_failing_fixture_triggers_a_heal_that_drops_cache_then_compacts(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        rc, out = self.go(box)
        self.assertEqual(rc, 0)
        heal_scripts = [s for s in box.scripts if "compact_memory" in s]
        self.assertEqual(len(heal_scripts), 1)  # 900 MB free: compacting alone cannot work, so it goes straight to drop + compact
        self.assertIn("drop_caches", heal_scripts[0])
        self.assertLess(heal_scripts[0].index("drop_caches"), heal_scripts[0].index("compact_memory"))
        self.assertIn("blocks 0->", self.heal_log())
        self.assertIn("steps=drop_caches+compact route=docker", self.heal_log())
        self.assertIn("probe=ok", self.heal_log())
        self.assertIsNone(self.alert())

    def test_big_reclaimable_slab_makes_the_heal_drop_slab_too(self):
        # 8 GB of directory and inode entries: drop_caches=1 leaves them, so the free blocks stay scattered.
        box = Box(meminfo=SLAB_FREE, effects={"drop_caches": (HEALED, SLAB_GONE)})
        rc, _ = self.go(box)
        self.assertEqual(rc, 0)
        heal_scripts = [s for s in box.scripts if "compact_memory" in s]
        self.assertEqual(len(heal_scripts), 1)
        self.assertIn("echo 3 > /proc/sys/vm/drop_caches", heal_scripts[0])
        self.assertLess(heal_scripts[0].index("drop_caches"), heal_scripts[0].index("compact_memory"))
        self.assertIn("steps=drop_caches=3+compact route=docker", self.heal_log())

    def test_slab_drop_that_frees_almost_nothing_is_tried_once_more_after_a_pause(self):
        # the first echo 3 leaves the slab as it was (one real heal freed 0 of 8.3 GB); the second one frees it
        box = Box(meminfo=SLAB_FREE, effects={"drop_caches": (PARTIAL, SLAB_FREE)})
        sleeps = []
        calls = []
        real_root = box.root

        def root(script):
            calls.append(script)
            if len(calls) == 2:
                box.effects = {"drop_caches": (HEALED, SLAB_GONE)}
            return real_root(script)

        box.root = root
        with redirect_stdout(io.StringIO()):
            wd.run([], read=box.read, root=box.root, probe=lambda: True, now=lambda: self.t, churn_of=lambda: "",
                   statvfs=self.statvfs, tmp_dir=self.tmp, display=lambda: True, sleep=sleeps.append)
        heal_scripts = [s for s in calls if "compact_memory" in s]
        self.assertEqual(len(heal_scripts), 2)
        self.assertTrue(all("echo 3 > /proc/sys/vm/drop_caches" in s for s in heal_scripts))
        self.assertEqual(sleeps, [wd.SLAB_RETRY_PAUSE_S])
        self.assertIn("steps=drop_caches=3+compact,slab-retry route=docker", self.heal_log())
        self.assertIn("sreclaimable_mb=7800->100", self.heal_log())

    def test_slab_drop_that_worked_is_not_repeated(self):
        box = Box(meminfo=SLAB_FREE, effects={"drop_caches": (HEALED, SLAB_GONE)})
        sleeps = []
        self.go(box, sleeps=sleeps)
        self.assertEqual(len([s for s in box.scripts if "compact_memory" in s]), 1)
        self.assertEqual(sleeps, [])
        self.assertNotIn("slab-retry", self.heal_log())

    def test_slab_retry_happens_at_most_once(self):
        box = Box(meminfo=SLAB_FREE, effects={"drop_caches": (PARTIAL, SLAB_FREE)})  # the slab never moves
        sleeps = []
        self.go(box, sleeps=sleeps)
        self.assertEqual(len([s for s in box.scripts if "compact_memory" in s]), 2)
        self.assertEqual(sleeps, [wd.SLAB_RETRY_PAUSE_S])

    def test_small_slab_keeps_the_plain_page_cache_drop(self):
        box = Box(meminfo=LOW_FREE + "Slab:   900000 kB\nSReclaimable:   700000 kB\n", effects={"drop_caches": (HEALED, HIGH_FREE)})
        self.go(box)
        heal_scripts = [s for s in box.scripts if "compact_memory" in s]
        self.assertIn("echo 1 > /proc/sys/vm/drop_caches", heal_scripts[0])
        self.assertNotIn("echo 3", heal_scripts[0])
        self.assertIn("steps=drop_caches+compact route=docker", self.heal_log())

    def test_meminfo_without_slab_fields_keeps_the_plain_drop(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})  # LOW_FREE carries no Slab or SReclaimable line
        self.go(box)
        self.assertIn("echo 1 > /proc/sys/vm/drop_caches", [s for s in box.scripts if "compact_memory" in s][0])
        self.assertNotIn("slab_mb", self.heal_log())

    def test_heal_log_line_records_slab_before_and_after(self):
        box = Box(meminfo=SLAB_FREE, effects={"drop_caches": (HEALED, SLAB_GONE)})
        self.go(box)
        self.assertIn("slab_mb=8500->600 sreclaimable_mb=7800->100", self.heal_log())

    def test_slab_note_is_empty_when_a_field_is_missing(self):
        self.assertEqual(wd.slab_note(SLAB_FREE, LOW_FREE), "")
        self.assertEqual(wd.slab_note(LOW_FREE, LOW_FREE), "")
        self.assertEqual(wd.meminfo_kb(SLAB_FREE, "SReclaimable"), 7987200)
        self.assertIsNone(wd.meminfo_kb(SLAB_FREE, "SReclaim"))

    def test_healed_state_does_not_heal_log_or_alert(self):
        box = Box(buddy=HEALED, meminfo=HIGH_FREE)
        rc, out = self.go(box)
        self.assertEqual((rc, out, box.scripts, self.heal_log(), self.alert()), (0, "", [], "", None))

    def test_compact_alone_is_tried_first_when_memory_is_free(self):
        box = Box(meminfo=HIGH_FREE, effects={"compact_memory": (HEALED, HIGH_FREE)})
        rc, _ = self.go(box)
        self.assertEqual(rc, 0)
        self.assertEqual(len(box.scripts), 1)
        self.assertNotIn("drop_caches", box.scripts[0])
        self.assertIn("steps=compact ", self.heal_log())

    def test_compact_that_does_not_help_falls_through_to_dropping_cache(self):
        box = Box(meminfo=HIGH_FREE, effects={"echo 1 > /proc/sys/vm/compact_memory": (PARTIAL, HIGH_FREE), "drop_caches": (HEALED, HIGH_FREE)})
        rc, _ = self.go(box)
        self.assertEqual(rc, 0)
        self.assertEqual(len(box.scripts), 2)
        self.assertIn("steps=compact,drop_caches+compact", self.heal_log())

    # ---- failure wakes the hub
    def test_heal_that_leaves_the_blocks_missing_and_the_bridge_down_alerts_and_exits_2(self):
        box = Box(effects={"drop_caches": (PARTIAL, LOW_FREE)})
        rc, _ = self.go(box, probe=False)
        self.assertEqual(rc, 2)
        self.assertIn("NOT answering", self.alert())
        self.assertRegex(self.alert(), r"^\d{1,2}:\d{2} [AP]M ")  # Jonathan reads times as 12-hour

    def test_no_root_route_alerts_and_exits_2(self):
        rc, _ = self.go(Box(root_ok=False))
        self.assertEqual(rc, 2)
        self.assertIsNotNone(self.alert())
        self.assertIn("drop_caches+compact-failed", self.heal_log())

    def test_probe_that_still_fails_after_a_heal_alerts(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        rc, _ = self.go(box, probe=False)
        self.assertEqual(rc, 2)
        self.assertIn("NOT answering", self.alert())
        self.assertIn("probe=FAIL", self.heal_log())

    def test_probe_flag_probes_a_healthy_vm_and_alerts_on_a_dead_bridge(self):
        box = Box(buddy=HEALED, meminfo=HIGH_FREE)
        self.assertEqual(self.go(box, "--probe", probe=True)[0], 0)
        self.assertIsNone(self.alert())
        self.assertEqual(self.go(box, "--probe", probe=False)[0], 2)
        self.assertIn("NOT answering", self.alert())

    def test_a_healthy_vm_without_the_probe_flag_never_runs_the_probe(self):
        box = Box(buddy=HEALED, meminfo=HIGH_FREE)
        with mock.patch.object(wd, "probe_bridge", side_effect=AssertionError("probed")):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(wd.run([], read=box.read, root=box.root, now=lambda: self.t, statvfs=self.statvfs, tmp_dir=self.tmp), 0)

    # ---- rate limits
    def test_a_standing_outage_wakes_the_hub_once_per_half_hour(self):
        box = Box(effects={"drop_caches": (PARTIAL, LOW_FREE)})
        self.go(box, probe=False)
        self.assertIn("NOT answering", self.alert())
        os.utime(os.path.join(self.sd, "alert"), (self.t - 100, self.t - 100))
        mtime = os.stat(os.path.join(self.sd, "alert")).st_mtime
        self.go(box, probe=False, dt=60)
        self.assertEqual(os.stat(os.path.join(self.sd, "alert")).st_mtime, mtime)  # not rewritten: lane_watch would wake again
        self.go(box, probe=False, dt=wd.ALERT_GAP_S)
        self.assertGreater(os.stat(os.path.join(self.sd, "alert")).st_mtime, mtime)

    # ---- 19 Oct 9:27 PM: 7 blocks at one instant, 71 s after a heal, with the bridge still answering
    def test_low_blocks_inside_the_heal_gap_with_the_bridge_answering_do_not_heal_or_wake_the_hub(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        self.go(box)
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE  # a scan refilled the cache in 71 s
        n = len(box.scripts)
        rc, out = self.go(box, probe=True, dt=71, churn="pid 160023 244MB/s (lane greg-drafts-check) bfs -S dfs / -iname x")
        self.assertEqual((rc, len(box.scripts), self.alert()), (0, n, None))
        self.assertIn("heal-skipped", out)
        self.assertIn("bridge answers", out)
        self.assertIn("churn=pid 160023 244MB/s (lane greg-drafts-check)", self.heal_log())

    # ---- 1 Dec 8:20 PM: a bridge that stayed down skipped the gap and dropped the page cache every ~2 minutes (31 heals an hour,
    # 30 of them "healing anyway"): disk waits 51%, load 22 to 38. A down bridge now waits out the gap, and the gap grows after
    # each heal that does not bring it back.
    def downed(self):
        box = Box(effects={"drop_caches": (PARTIAL, LOW_FREE)})  # a heal that never brings the blocks (or the bridge) back
        self.go(box, probe=False)
        return box

    def test_a_down_bridge_does_not_heal_inside_the_gap(self):
        box = self.downed()
        n = len(box.scripts)
        rc, out = self.go(box, probe=False, dt=120)
        self.assertEqual(len(box.scripts), n, "no cache drop two minutes after the last")
        self.assertIn("heal-skipped", out)
        self.assertNotIn("healing anyway", out)
        self.assertEqual(rc, 2)  # the hub is still told the bridge is down

    def test_the_gap_doubles_after_each_heal_that_does_not_bring_the_bridge_back(self):
        box = self.downed()  # heal 1 failed: streak 1, gap 2 * HEAL_GAP_S
        n = len(box.scripts)
        self.go(box, probe=False, dt=wd.HEAL_GAP_S + 1)
        self.assertEqual(len(box.scripts), n, "after one failed heal five minutes is not enough")
        self.go(box, probe=False, dt=wd.HEAL_GAP_S)  # now 2 * HEAL_GAP_S + 2 after the heal
        self.assertGreater(len(box.scripts), n)
        n = len(box.scripts)  # heal 2 failed: streak 2, gap 4 * HEAL_GAP_S
        self.go(box, probe=False, dt=3 * wd.HEAL_GAP_S)
        self.assertEqual(len(box.scripts), n)
        self.go(box, probe=False, dt=wd.HEAL_GAP_S + 1)
        self.assertGreater(len(box.scripts), n)

    def test_the_gap_stops_growing_at_an_hour(self):
        box = self.downed()
        for _ in range(8):
            self.go(box, probe=False, dt=wd.BACKOFF_MAX_S + 1)
        n = len(box.scripts)
        self.go(box, probe=False, dt=wd.BACKOFF_MAX_S - 60)
        self.assertEqual(len(box.scripts), n)
        self.go(box, probe=False, dt=61)
        self.assertGreater(len(box.scripts), n)

    def test_a_heal_that_brings_the_bridge_back_resets_the_gap(self):
        box = self.downed()
        self.go(box, probe=True, dt=wd.HEAL_GAP_S * 2 + 1)  # the second heal brings the bridge back
        n = len(box.scripts)
        self.go(box, probe=True, dt=wd.HEAL_GAP_S + 1)
        self.assertGreater(len(box.scripts), n, "back to the plain five-minute gap")

    def test_healthy_blocks_reset_the_gap(self):
        box = self.downed()
        box.files["/proc/buddyinfo"] = HEALED
        self.go(box, probe=True, dt=30)
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE
        n = len(box.scripts)
        self.go(box, probe=True, dt=wd.HEAL_GAP_S + 1)
        self.assertGreater(len(box.scripts), n)

    def test_dry_run_does_not_touch_the_streak(self):
        box = self.downed()
        path = os.path.join(self.sd, "heal-streak")
        with open(path, "w") as f:
            f.write("2\n")
        self.go(box, "--dry-run", probe=False, dt=wd.HEAL_GAP_S * 10)
        with open(path) as f:
            self.assertEqual(f.read().strip(), "2")

    def test_a_probe_that_answers_inside_the_gap_resets_the_streak(self):
        box = self.downed()
        path = os.path.join(self.sd, "heal-streak")
        self.assertTrue(os.path.exists(path))
        self.go(box, probe=True, dt=120)
        self.assertFalse(os.path.exists(path))

    # ---- 14 Dec 2026: the heal worked (streak 0), the cache refilled and the bridge fell again 2 to 7 minutes later; the old gap
    # left it down until five minutes had passed. One early heal, at most once every EARLY_HEAL_EVERY_S.
    def healed_then_refilled(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        self.go(box)  # a heal whose probe answers: streak 0
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE  # the cache refilled
        return box

    def test_a_bridge_that_falls_again_after_a_good_heal_is_healed_early_once(self):
        box = self.healed_then_refilled()
        n = len(box.scripts)
        rc, out = self.go(box, probe=[False, True], dt=wd.EARLY_HEAL_S + 5)
        self.assertGreater(len(box.scripts), n, "healed well inside the five-minute gap")
        self.assertIn("early-heal", out)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(self.sd, "early-heal")))

    def test_no_early_heal_before_the_early_wait(self):
        box = self.healed_then_refilled()
        n = len(box.scripts)
        rc, out = self.go(box, probe=False, dt=wd.EARLY_HEAL_S - 30)
        self.assertEqual(len(box.scripts), n)
        self.assertIn("heal-skipped", out)
        self.assertNotIn("early-heal", out)
        self.assertEqual(rc, 2)

    def test_a_second_early_heal_waits_for_the_early_ration(self):
        box = self.healed_then_refilled()
        self.go(box, probe=[False, True], dt=wd.EARLY_HEAL_S + 5)  # the early heal, and the bridge answers after it
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE
        n = len(box.scripts)
        rc, out = self.go(box, probe=False, dt=wd.EARLY_HEAL_S + 5)
        self.assertEqual(len(box.scripts), n, "no second early heal inside half an hour")
        self.assertNotIn("early-heal", out)
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE
        self.go(box, probe=[False, True], dt=wd.EARLY_HEAL_EVERY_S)
        self.assertGreater(len(box.scripts), n, "the ration is over")

    def test_no_early_heal_after_a_failed_heal(self):
        box = self.downed()  # streak 1: the doubling gap rules, not the early heal
        n = len(box.scripts)
        self.go(box, probe=False, dt=wd.EARLY_HEAL_S + 5)
        self.assertEqual(len(box.scripts), n)

    def test_an_early_heal_that_fails_starts_the_doubling_gap(self):
        box = self.healed_then_refilled()
        box.effects["drop_caches"] = (PARTIAL, LOW_FREE)
        self.go(box, probe=[False, False], dt=wd.EARLY_HEAL_S + 5)
        with open(os.path.join(self.sd, "heal-streak")) as f:
            self.assertEqual(f.read().strip(), "1")

    def test_the_alert_names_what_is_filling_the_cache(self):
        box = Box(effects={"drop_caches": (PARTIAL, LOW_FREE)})
        self.go(box, probe=False, churn="pid 160023 244MB/s (lane greg-drafts-check) bfs -S dfs / -iname x")
        self.assertIn("page-cache churn: pid 160023 244MB/s (lane greg-drafts-check)", self.alert())

    def test_the_same_skipped_state_is_logged_once(self):
        box = Box(effects={"drop_caches": (HEALED, HIGH_FREE)})
        self.go(box)
        box.files["/proc/buddyinfo"], box.files["/proc/meminfo"] = FAILING, LOW_FREE
        self.go(box, dt=71)
        n = len(self.heal_log().splitlines())
        self.go(box, dt=0)
        self.assertEqual(len(self.heal_log().splitlines()), n)

    # ---- who is filling the cache
    def test_busiest_reader_is_the_process_with_the_biggest_read_rate_over_the_floor(self):
        a = {1: 0, 2: 0, 3: 0}
        b = {1: 10 * 1048576, 2: 2000 * 1048576, 3: 5 * 1048576, 4: 9999 * 1048576}  # pid 4 is new: unknown rate
        self.assertEqual(wd.busiest_reader(a, b, 10), (2, 200.0))
        self.assertIsNone(wd.busiest_reader({1: 0}, {1: 100 * 1048576}, 10))  # 10 MB/s is not churn

    def test_describe_churn_names_the_pid_rate_lane_and_command(self):
        snaps = iter([{7: 0}, {7: 600 * 1048576}])
        with mock.patch.object(wd, "proc_cmd", return_value="bfs -S dfs / -iname *x*"), mock.patch.object(wd.time, "sleep"):
            got = wd.describe_churn(lambda: next(snaps), lambda pid: "greg-drafts-check", secs=2)
        self.assertEqual(got, "pid 7 300MB/s (lane greg-drafts-check) bfs -S dfs / -iname *x*")

    def test_describe_churn_redacts_known_secret_before_logging(self):
        value = "A1b2C3d4" + "E5f6G7h8" + "J9k0L1m2"
        with tempfile.TemporaryDirectory() as d:
            repos, secrets = os.path.join(d, "repos"), os.path.join(d, "secrets")
            os.makedirs(repos)
            os.makedirs(secrets)
            with open(os.path.join(secrets, "stream.key"), "w") as fh:
                fh.write(value + "\n")
            env = {"KNOWN_SECRETS_REPOS": repos, "KNOWN_SECRETS_DIR": secrets,
                   "KNOWN_SECRETS_IGNORE": os.path.join(d, "ignore")}
            snaps = iter([{7: 0}, {7: 600 * 1048576}])
            with mock.patch.dict(os.environ, env), mock.patch.object(wd, "proc_cmd", return_value="ffmpeg " + value), \
                    mock.patch.object(wd.time, "sleep"):
                got = wd.describe_churn(lambda: next(snaps), lambda pid: "", secs=2)
        self.assertNotIn(value, got)
        self.assertIn("<redacted:stream.key>", got)

    def test_describe_churn_is_empty_when_nothing_reads_much(self):
        snaps = iter([{7: 0}, {7: 1048576}])
        with mock.patch.object(wd.time, "sleep"):
            self.assertEqual(wd.describe_churn(lambda: next(snaps), lambda pid: "", secs=2), "")

    def test_heal_runs_again_after_five_minutes(self):
        box = Box(effects={"drop_caches": (PARTIAL, LOW_FREE)})
        self.go(box)
        n = len(box.scripts)
        self.go(box, dt=wd.HEAL_GAP_S + 1)
        self.assertGreater(len(box.scripts), n)

    # ---- the sysctl reserve
    def test_drifted_sysctl_is_reapplied_and_correct_sysctl_is_left_alone(self):
        drifted = dict(SYSCTL_OK, **{wd.sysctl_path("vm.min_free_kbytes"): "45056\n", wd.sysctl_path("vm.compaction_proactiveness"): "0\n"})
        box = Box(buddy=HEALED, meminfo=HIGH_FREE, sysctl=drifted)
        rc, _ = self.go(box)
        self.assertEqual(rc, 0)
        self.assertEqual(len(box.scripts), 1)
        self.assertIn("echo 1048576 > /proc/sys/vm/min_free_kbytes", box.scripts[0])
        self.assertIn("sysctl-reapplied(docker)", self.heal_log())
        self.go(box, dt=10)
        self.assertEqual(len(box.scripts), 1)  # now matches: nothing more

    def test_a_missing_sysctl_file_counts_as_drift(self):
        self.assertEqual(wd.sysctl_drift(Box(sysctl={}).read), {k: None for k in wd.DESIRED})

    def test_sysctl_conf_carries_every_desired_value(self):
        conf = wd.sysctl_conf()
        for k, v in wd.DESIRED.items():
            self.assertIn("%s = %d" % (k, v), conf)

    # ---- dry run
    def test_dry_run_changes_nothing(self):
        box = Box()
        rc, out = self.go(box, "--dry-run")
        self.assertEqual((rc, box.scripts, self.heal_log(), self.alert()), (0, [], "", None))
        self.assertIn("would-heal", out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, "last-heal")))

    # ---- disk guard: early warning
    HEALTHY = dict(buddy=HEALED, meminfo=HIGH_FREE)

    def test_84_percent_of_inodes_does_not_alert(self):
        self.go(Box(**self.HEALTHY), statvfs=vfs(inodes=84, space=89))
        self.assertIsNone(self.alert())

    def test_86_percent_of_inodes_alerts_with_both_percentages_and_the_tmp_patterns(self):
        for i in range(5):
            os.mkdir(os.path.join(self.tmp, "tmpab%06d" % i))
        for i in range(2):
            os.mkdir(os.path.join(self.tmp, "cc-test-%d" % i))
        os.mkdir(os.path.join(self.tmp, "claude-1000"))
        rc, _ = self.go(Box(**self.HEALTHY), statvfs=vfs(inodes=86, space=40))
        a = self.alert()
        self.assertEqual(rc, 0)
        self.assertIn("inodes 86% used", a)
        self.assertIn("space 40% used", a)
        self.assertIn("tmpXXXXXXXX x5", a)
        self.assertIn("cc-test-* x2", a)
        self.assertIn("claude-* x1", a)
        self.assertIn("inodes 86%", open(os.path.join(self.sd, "disk.log")).read())

    def test_91_percent_of_space_alerts(self):
        self.go(Box(**self.HEALTHY), statvfs=vfs(inodes=10, space=91))
        self.assertIn("space 91% used", self.alert())

    def test_exactly_85_inodes_and_90_space_alert(self):
        self.go(Box(**self.HEALTHY), statvfs=vfs(inodes=85, space=10))
        self.assertIsNotNone(self.alert())
        os.remove(os.path.join(self.sd, "alert"))
        self.go(Box(**self.HEALTHY), statvfs=vfs(inodes=10, space=90))
        self.assertIsNotNone(self.alert())

    def test_a_standing_disk_alert_wakes_the_hub_once_per_half_hour(self):
        box = Box(**self.HEALTHY)
        full = vfs(inodes=90)
        self.go(box, statvfs=full)
        path = os.path.join(self.sd, "alert")
        os.utime(path, (self.t - 100, self.t - 100))
        mtime = os.stat(path).st_mtime
        self.go(box, statvfs=full, dt=60)
        self.assertEqual(os.stat(path).st_mtime, mtime)
        self.go(box, statvfs=full, dt=wd.ALERT_GAP_S)
        self.assertGreater(os.stat(path).st_mtime, mtime)

    def test_the_pattern_scan_is_capped(self):
        for i in range(30):
            os.mkdir(os.path.join(self.tmp, "tmp%08d" % i))
        top, seen, capped = wd.tmp_top_patterns(self.tmp, cap=10)
        self.assertEqual((seen, capped, sum(c for _, c in top)), (10, True, 10))
        self.assertIn("first 10 entries only", wd.disk_line(90, 10, (top, seen, capped)))

    def test_dry_run_prints_the_disk_line_and_does_not_write_an_alert_or_log(self):
        rc, out = self.go(Box(**self.HEALTHY), "--dry-run", statvfs=vfs(inodes=90, space=20))
        self.assertIn("dry-run: disk /: inodes 90% used, space 20% used", out)
        self.assertEqual((self.alert(), os.path.exists(os.path.join(self.sd, "disk.log"))), (None, False))

    # ---- disk guard: the narrow sweep
    def make_dir(self, name, age_h):
        p = os.path.join(self.tmp, name)
        os.mkdir(p)
        open(os.path.join(p, "f"), "w").close()
        t = self.t - age_h * 3600
        os.utime(p, (t, t))
        return p

    def test_only_old_cc_test_folders_are_swept(self):
        old = self.make_dir("cc-test-old", 25)
        new = self.make_dir("cc-test-new", 23)
        other_old = [self.make_dir(n, 100) for n in ("tmpabcd1234", "claude-1000", "cc-tests-nope", "xcc-test-old")]
        lock = os.path.join(self.tmp, "muse-poll.lock")
        open(lock, "w").close()
        os.utime(lock, (self.t - 400 * 3600,) * 2)
        link = os.path.join(self.tmp, "cc-test-link")
        os.symlink(new, link)
        os.utime(link, (self.t - 400 * 3600,) * 2, follow_symlinks=False)
        notold = os.path.join(self.tmp, "cc-test-file")
        open(notold, "w").close()
        os.utime(notold, (self.t - 400 * 3600,) * 2)
        _, out = self.go(Box(**self.HEALTHY))
        self.assertFalse(os.path.exists(old))
        for keep in [new, lock, link, notold] + other_old:
            self.assertTrue(os.path.lexists(keep), keep)
        self.assertTrue(os.path.exists(os.path.join(new, "f")))  # the symlink target was not followed
        self.assertIn("sweep: removed 1 cc-test-* folder(s)", out)
        self.assertIn("removed 1 cc-test-*", open(os.path.join(self.sd, "disk.log")).read())

    def test_nothing_to_sweep_logs_nothing(self):
        self.make_dir("cc-test-new", 1)
        _, out = self.go(Box(**self.HEALTHY))
        self.assertNotIn("sweep", out)
        self.assertFalse(os.path.exists(os.path.join(self.sd, "disk.log")))

    def test_the_sweep_stops_at_the_cap(self):
        paths = [self.make_dir("cc-test-%d" % i, 30) for i in range(7)]
        gone = wd.sweep_old_test_dirs(self.t, self.tmp, cap=3)
        self.assertEqual(len(gone), 3)
        self.assertEqual(sum(os.path.exists(p) for p in paths), 4)
        self.assertEqual(len(wd.sweep_old_test_dirs(self.t, self.tmp, cap=3)), 3)  # the next run takes the next three
        self.assertEqual(sum(os.path.exists(p) for p in paths), 1)

    def test_the_sweep_scan_is_capped(self):
        for i in range(10):
            self.make_dir("cc-test-%d" % i, 30)
        self.assertLessEqual(len(wd.sweep_old_test_dirs(self.t, self.tmp, dry_run=True, scan_cap=4)), 4)

    def test_dry_run_lists_the_sweep_and_deletes_nothing(self):
        old = self.make_dir("cc-test-old", 25)
        other = self.make_dir("tmpabcd1234", 100)
        _, out = self.go(Box(**self.HEALTHY), "--dry-run")
        self.assertIn("would remove 1 cc-test-*", out)
        self.assertIn("  cc-test-old", out)
        self.assertNotIn("tmpabcd1234", out)
        self.assertTrue(os.path.exists(old) and os.path.exists(other))
        self.assertFalse(os.path.exists(os.path.join(self.sd, "disk.log")))

    # ---- display health (#107: 24 Oct 2026 WSLg's compositor froze for three hours and nothing noticed)
    def test_a_frozen_display_wakes_the_hub_and_names_the_reboot(self):
        rc, out = self.go(Box(**self.HEALTHY), "--display", display=False)
        self.assertEqual(rc, 2)
        self.assertIn("display frozen", self.alert())
        self.assertIn("wsl --shutdown", self.alert())
        self.assertIn("display=FROZEN", self.heal_log())

    def test_a_viewable_test_window_raises_no_alert(self):
        rc, _ = self.go(Box(**self.HEALTHY), "--display", display=True)
        self.assertEqual(rc, 0)
        self.assertIsNone(self.alert())

    def test_no_display_tools_or_no_display_is_not_an_alarm(self):
        rc, _ = self.go(Box(**self.HEALTHY), "--display", display=None)
        self.assertEqual(rc, 0)
        self.assertIsNone(self.alert())

    def test_the_test_window_opens_only_when_asked_for(self):
        with mock.patch.object(wd, "probe_display", side_effect=AssertionError("window opened")):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = wd.run([], read=Box(**self.HEALTHY).read, root=Box(**self.HEALTHY).root, probe=lambda: True, now=lambda: self.t,
                            statvfs=self.statvfs, tmp_dir=self.tmp)
        self.assertEqual(rc, 0)

    def test_dry_run_never_opens_the_test_window(self):
        with mock.patch.object(wd, "probe_display", side_effect=AssertionError("window opened")):
            out = io.StringIO()
            with redirect_stdout(out):
                wd.run(["--dry-run", "--display"], read=Box(**self.HEALTHY).read, root=Box(**self.HEALTHY).root, probe=lambda: True,
                       now=lambda: self.t, statvfs=self.statvfs, tmp_dir=self.tmp)
        self.assertIn("would open a test window", out.getvalue())

    def test_a_standing_frozen_display_wakes_the_hub_once_per_half_hour(self):
        box = Box(**self.HEALTHY)
        self.go(box, "--display", display=False)
        first = os.stat(os.path.join(self.sd, "alert")).st_mtime
        self.go(box, "--display", display=False, dt=60)
        self.assertEqual(os.stat(os.path.join(self.sd, "alert")).st_mtime, first)

    def test_probe_display_reads_the_map_state_of_the_test_window(self):
        def fake(state):
            return mock.Mock(stdout="  Map State: %s\n" % state, returncode=0)
        with mock.patch.object(wd.shutil, "which", return_value="/usr/bin/x"), mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
             mock.patch.object(wd.subprocess, "Popen") as popen, mock.patch.object(wd.time, "sleep"):
            with mock.patch.object(wd.subprocess, "run", return_value=fake("IsViewable")):
                self.assertIs(wd.probe_display(timeout=2), True)
            with mock.patch.object(wd.subprocess, "run", return_value=fake("IsUnMapped")):
                self.assertIs(wd.probe_display(timeout=0), False)
            popen.return_value.terminate.assert_called()
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(wd.probe_display(timeout=1))

    def test_pattern_names(self):
        self.assertEqual([wd.tmp_pattern(n) for n in ("tmpa1B2c3D4", "cc-test-xyz", "claude-1000", "muse-poll.lock", "x", "abcdef")],
                         ["tmpXXXXXXXX", "cc-test-*", "claude-*", "muse-*", "x*", "abc*"])


if __name__ == "__main__":
    unittest.main()
