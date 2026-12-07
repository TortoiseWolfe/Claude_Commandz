"""idle_lane_containers.py names the running containers, the memory each holds and whether the lane behind each is idle (peer-inbox,
28 Nov: memory ran down to 2 GB available while idle lanes' containers held 8 GB, and a soak test was stopped).

Everything runs against a fake HOME (index, lane folders), a stub docker and a stub tmux first on PATH: no live lane, no live container."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402
import idle_lane_containers as ilc  # noqa: E402

SCRIPT = SCRIPTS / "idle_lane_containers.py"
DOCKER_STUB = """#!/usr/bin/env bash
cat "$FAKE_DOCKER_STATS"
"""
TMUX_STUB = """#!/usr/bin/env bash
# a lane named in FAKE_WORKING shows a spinner; every other window is quiet
cmd="$1"; shift
target=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do [ "${args[$i]}" = "-t" ] && target="${args[$((i + 1))]#*:}"; done
case "$cmd" in
  list-windows) for w in $FAKE_WINDOWS; do echo "$w"; done ;;
  display) echo claude ;;
  capture-pane)
    case " $FAKE_WORKING " in *" $target "*) echo "✻ Thinking… (12s · esc to interrupt)" ;; *) echo "> " ;; esac ;;
esac
"""
STATS = ("studio-box|3.263GiB / 9GiB\nmodel-box|82.61MiB / 10GiB\nlone-box|40.0MiB / 2GiB\nnginx-box|2.5MiB / 128MiB\n"
         "stuck-box|1.0GiB / 2GiB\nopenclaw-desk-1|1.0GiB / 6GiB\njingle-audio-acestep-1|3.2GiB / 9GiB\nold-box|5.0MiB / 1GiB\n")


class Units(unittest.TestCase):
    def test_parse_bytes(self):
        self.assertEqual(ilc.parse_bytes("1GiB"), 1024 ** 3)
        self.assertEqual(ilc.parse_bytes("217.3MiB"), int(217.3 * 1024 ** 2))
        self.assertIsNone(ilc.parse_bytes("lots"))
        self.assertIsNone(ilc.parse_bytes(""))

    def test_parse_stats_biggest_first_and_skips_junk(self):
        got = ilc.parse_stats("a|1MiB / 2GiB\nb|2GiB / 4GiB\nnonsense\nc|x / y\n")
        self.assertEqual([n for n, _ in got], ["b", "a"])

    def test_name_pattern_does_not_match_a_longer_name(self):
        p = ilc.name_pattern("acestep")
        self.assertTrue(p.search("start acestep now"))
        self.assertFalse(p.search("jingle-audio-acestep-1"))
        self.assertFalse(p.search("acestep-2"))

    def test_classify(self):
        containers = [("studio-box", 3), ("model-box", 2), ("lone-box", 1), ("stuck-box", 1)]
        texts = {"busy": "uses studio-box", "done": "used studio-box and model-box", "open": "stuck-box is mine"}
        states = {"busy": ("working", "WORKING"), "done": ("idle", "DONE"), "open": ("idle", "WORKING")}
        by = {r["name"]: r for r in ilc.classify(containers, texts, states)}
        self.assertEqual(by["studio-box"]["verdict"], "KEEP")  # one working lane names it, though a finished lane does too
        self.assertEqual(by["model-box"]["verdict"], "FREE")
        self.assertEqual(by["lone-box"]["verdict"], "UNOWNED")
        self.assertEqual(by["stuck-box"]["verdict"], "ASK")
        self.assertEqual(by["stuck-box"]["unfinished"], ["open"])

    def fake_brief(self, status="idle", word="DONE", state="written", held=False, headless=False):
        return {"status": status, "headless": headless, "dialog": {"held": held}, "report": {"line1_word": word, "state": state}}

    def states_with(self, brief):
        real = ilc.lane_brief.brief
        ilc.lane_brief.brief = lambda *a, **k: brief if not isinstance(brief, Exception) else (_ for _ in ()).throw(brief)
        try:
            return ilc.lane_states(["l"], [])["l"]
        finally:
            ilc.lane_brief.brief = real

    def test_a_finished_idle_lane_keeps_its_done_word(self):
        self.assertEqual(self.states_with(self.fake_brief()), ("idle", "DONE"))

    def test_a_held_dialog_is_mid_turn(self):
        # review, 29 Nov: no spinner shows at a permission prompt, and last job's DONE is still on line 1
        self.assertEqual(self.states_with(self.fake_brief(held=True)), ("working", ""))

    def test_a_stale_report_is_not_finished(self):
        self.assertEqual(self.states_with(self.fake_brief(state="stale")), ("idle", ""))
        self.assertEqual(self.states_with(self.fake_brief(state="not yet")), ("idle", ""))

    def test_an_unreadable_screen_is_unknown_never_gone(self):
        self.assertEqual(self.states_with(self.fake_brief(status="no window")), ("unknown", ""))
        self.assertEqual(self.states_with(RuntimeError("boom")), ("unknown", ""))
        r = ilc.classify([("x-box", 1)], {"a": "x-box", "b": "x-box"}, {"a": ("unknown", ""), "b": ("idle", "DONE")})[0]
        self.assertEqual(r["verdict"], "ASK")

    def test_a_headless_lane_with_no_window_keeps_its_status(self):
        self.assertEqual(self.states_with(self.fake_brief(status="no window", headless=True)), ("no window", "DONE"))

    def test_nothing_is_free_while_a_live_lane_cannot_be_read(self):
        rows = ilc.classify([("x-box", 1), ("y-box", 1)], {"a": "x-box"}, {"a": ("idle", "DONE")}, blind=["mystery"])
        by = {r["name"]: r for r in rows}
        self.assertEqual(by["x-box"]["verdict"], "ASK")
        self.assertIn("mystery", by["x-box"]["unfinished"][0])
        self.assertEqual(by["y-box"]["verdict"], "UNOWNED")

    def test_a_short_compose_name_does_not_match_a_plain_word(self):
        self.assertFalse(ilc.name_pattern("app-1").search("the app is mine"))
        self.assertTrue(ilc.name_pattern("app-1").search("app-1 is mine"))
        self.assertTrue(ilc.name_pattern("my-app-1").search("my-app is mine"))

    def test_render_says_when_docker_is_unreadable(self):
        text = ilc.render(9 * 1024 ** 3, 6 * 1024 ** 3, [], docker_ok=False)
        self.assertIn("docker: unreadable", text)
        self.assertIn("not 'nothing to free'", text)

    def test_the_hub_services_are_never_free(self):
        r = ilc.classify([("openclaw-desk-1", 1)], {"done": "openclaw-desk-1"}, {"done": ("idle", "DONE")})[0]
        self.assertEqual(r["verdict"], "SERVICE")

    def test_a_working_lane_still_keeps_a_service(self):
        r = ilc.classify([("openclaw-desk-1", 1)], {"w": "openclaw-desk-1"}, {"w": ("working", "WORKING")})[0]
        self.assertEqual(r["verdict"], "KEEP")

    def test_studio_alias_and_compose_suffix(self):
        p = ilc.name_pattern("jingle-audio-acestep-1")
        self.assertTrue(p.search("calls the ACE-Step studio"))
        self.assertTrue(p.search("restart jingle-audio-acestep"))
        self.assertTrue(p.search("jingle-audio-acestep-1."))
        self.assertFalse(ilc.name_pattern("studio-box").search("the studio-box-2 is another"))

    def test_queue_empty_counts_as_finished(self):
        r = ilc.classify([("x-box", 1)], {"l": "x-box"}, {"l": ("idle", "QUEUE EMPTY")})[0]
        self.assertEqual(r["verdict"], "FREE")

    def test_render_names_memory_lanes_and_stops_nothing(self):
        rows = ilc.classify([("model-box", 6 * 1024 ** 3)], {"done": "model-box"}, {"done": ("idle", "DONE")})
        text = ilc.render(2 * 1024 ** 3, 6 * 1024 ** 3, rows)
        self.assertIn("2.0 GB available", text)
        self.assertIn("NOT ENOUGH", text)
        self.assertIn("FREE", text)
        self.assertIn("6.0 GB", text)
        self.assertIn("model-box", text)
        self.assertIn("done", text)
        self.assertIn("stops nothing", text)


class Cli(unittest.TestCase):
    def setUp(self):
        from tmpdirs import fresh_dir as fd
        root = Path(fd(self))
        self.home = root / "home"
        bin_ = root / "bin"
        bin_.mkdir()
        lanes = self.home / ".claude" / "state" / "lanes"
        rows = []
        for name, body, report in (("busy", "the studio-box is mine", "WORKING (a run)"),
                                   ("done", "model-box was mine and so was studio-box", "DONE items 1"),
                                   ("open", "stuck-box is mine", "WORKING (waiting)"),
                                   ("gone", "old-box was mine; openclaw-desk-1 too", "DONE items 1"),
                                   ("sung", "the ACE-Step studio is mine", "WORKING (a run)")):
            folder = lanes / ("2026-11-29-" + name)
            folder.mkdir(parents=True)
            (folder / "prompt.md").write_text(body)
            (folder / "report.md").write_text(report + "\n")
            rows.append("\t".join(["2026-11-29", name, str(folder), "sonnet", "subscription", str(folder / "prompt.md"),
                                   str(folder / "report.md"), "-", "-", "high", "off", "-", "-", "-", "-"]))
        (lanes / "index.tsv").write_text("\n".join(rows) + "\n")
        (bin_ / "docker").write_text(DOCKER_STUB)
        (bin_ / "tmux").write_text(TMUX_STUB)
        for f in ("docker", "tmux"):
            (bin_ / f).chmod(0o755)
        (root / "stats.txt").write_text(STATS)
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(bin_) + os.pathsep + os.environ["PATH"],
                        FAKE_DOCKER_STATS=str(root / "stats.txt"), FAKE_WORKING="busy sung", FAKE_WINDOWS="busy done open sung")  # "gone" has no window: a retired lane

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, env=self.env, timeout=60)

    def test_verdicts_through_the_real_command(self):
        p = self.run_cli("--need-gb", "0")
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = {ln.split()[3]: ln for ln in p.stdout.splitlines() if ln.split()[0] in ("KEEP", "ASK", "FREE", "SERVICE", "UNOWNED")}
        self.assertTrue(lines["studio-box"].startswith("KEEP"), p.stdout)
        self.assertIn("working: busy", lines["studio-box"])
        self.assertTrue(lines["model-box"].startswith("FREE"), p.stdout)
        self.assertTrue(lines["lone-box"].startswith("UNOWNED"), p.stdout)
        self.assertTrue(lines["stuck-box"].startswith("ASK"), p.stdout)
        self.assertTrue(lines["old-box"].startswith("UNOWNED"), p.stdout)  # only a retired lane (no window) names it
        self.assertTrue(lines["openclaw-desk-1"].startswith("SERVICE"), p.stdout)
        self.assertTrue(lines["jingle-audio-acestep-1"].startswith("KEEP"), p.stdout)  # a working lane says "ACE-Step"
        self.assertIn("working: sung", lines["jingle-audio-acestep-1"])

    def test_exit_one_when_memory_is_short(self):
        p = self.run_cli("--need-gb", "99999")
        self.assertEqual(p.returncode, 1)
        self.assertIn("NOT ENOUGH", p.stdout)
        self.assertIn("studio-box", p.stdout)  # the list prints either way

    def test_a_lane_with_a_window_and_no_files_blocks_every_free(self):
        lanes = self.home / ".claude" / "state" / "lanes"
        with open(lanes / "index.tsv", "a") as f:
            f.write("\t".join(["2026-11-29", "ghost", str(lanes / "2026-11-29-ghost"), "sonnet", "subscription", "-", "-", "-", "-", "high", "off",
                               "-", "-", "-", "-"]) + "\n")
        self.env["FAKE_WINDOWS"] += " ghost"
        p = self.run_cli("--need-gb", "0")
        self.assertIn("ghost", p.stdout)
        self.assertEqual([ln for ln in p.stdout.splitlines() if ln.startswith("FREE ") and not ln.startswith("FREE total")], [])
        self.assertTrue([ln for ln in p.stdout.splitlines() if ln.startswith("ASK") and "model-box" in ln], p.stdout)

    def test_the_hubs_own_window_does_not_block_free(self):
        self.env["FAKE_WINDOWS"] += " fleet"
        p = self.run_cli("--need-gb", "0")
        self.assertTrue([ln for ln in p.stdout.splitlines() if ln.startswith("FREE ") and "model-box" in ln], p.stdout)

    def test_a_held_dialog_keeps_a_container_through_the_real_command(self):
        stub = Path(self.env["PATH"].split(os.pathsep)[0]) / "tmux"
        stub.write_text(TMUX_STUB.replace('*) echo "> " ;; esac ;;',
                                          '*) if [ "$target" = done ]; then echo "Do you want to proceed?"; echo "Esc to cancel"; else echo "> "; fi ;; esac ;;'))
        p = self.run_cli("--need-gb", "0")
        line = [ln for ln in p.stdout.splitlines() if "model-box" in ln][0]
        self.assertTrue(line.startswith("KEEP"), p.stdout)

    def test_docker_unreadable_exits_one_and_says_so(self):
        (Path(self.env["PATH"].split(os.pathsep)[0]) / "docker").write_text("#!/usr/bin/env bash\nexit 1\n")
        p = self.run_cli("--need-gb", "0")
        self.assertEqual(p.returncode, 1)
        self.assertIn("docker: unreadable", p.stdout)

    def test_json(self):
        p = self.run_cli("--need-gb", "0", "--json")
        data = json.loads(p.stdout)
        self.assertEqual({c["name"] for c in data["containers"]}, {"studio-box", "model-box", "lone-box", "nginx-box", "stuck-box", "openclaw-desk-1",
                                                                        "jingle-audio-acestep-1", "old-box"})

    def test_it_never_stops_a_container(self):
        calls = Path(self.home) / "docker-calls.log"
        stub = Path(self.env["PATH"].split(os.pathsep)[0]) / "docker"
        stub.write_text('#!/usr/bin/env bash\necho "$*" >>"%s"\ncat "$FAKE_DOCKER_STATS"\n' % calls)
        self.run_cli("--need-gb", "0")
        seen = calls.read_text()
        self.assertIn("stats", seen)
        self.assertNotIn("stop", seen)
        self.assertNotIn("rm", seen.split())


if __name__ == "__main__":
    unittest.main()
