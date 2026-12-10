"""Made-up lane-board fixtures and isolated readers for its tests."""

import json
import os
import re
from datetime import datetime
from pathlib import Path

from tmpdirs import fresh_dir


def project_slug(path):
    """Claude Code's project folder name: every character that is not a letter or digit becomes a dash (lane_brief.slug)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures" / "lane_board"
SCRIPTS = HERE.parent

FAKE_TMUX = r"""#!/usr/bin/env python3
import os
import sys
from pathlib import Path
d = Path(os.environ["FAKE_TMUX"])
args = sys.argv[1:]
with (d / "calls.log").open("a") as f:
    f.write(" ".join(args) + "\n")
if args and args[0] == "list-windows":
    for row in sorted(d.glob("*.window")):
        print(row.read_text().strip())
elif args and args[0] == "display":
    target = args[args.index("-t") + 1].split(":", 1)[-1]
    p = d / (target + ".cmd")
    if p.exists():
        print(p.read_text(), end="")
    else:
        raise SystemExit(1)
elif args and args[0] == "capture-pane":
    target = args[args.index("-t") + 1].split(":", 1)[-1]
    mode = "esc" if "-e" in args else "joined" if "-J" in args else "plain"
    p = d / (target + "." + mode)
    if p.exists():
        print(p.read_text(), end="")
    else:
        raise SystemExit(1)
else:
    raise SystemExit(1)
"""

FAKE_LANE_SH = """#!/usr/bin/env python3
import os
import sys
with open(os.environ["FAKE_LANE_SH_CALLS"], "a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
if len(sys.argv) > 1 and sys.argv[1] == "--recycle-point":
    print("120")
"""

# A stand-in for gh: no test ever reaches GitHub. It logs its arguments and answers the open-issue count of the Harmonic Egg gauge.
FAKE_GH = """#!/usr/bin/env python3
import os
import sys
log = os.environ.get("FAKE_GH_CALLS")
if log:
    with open(log, "a") as calls:
        calls.write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_GH_FAIL"):
    sys.exit(1)
print(os.environ.get("FAKE_GH_COUNT", "7"))
"""


def fixture_home(testcase, now=None):
    """Materialize the eight fictional lanes beneath an empty temporary HOME."""
    now = now or datetime.fromisoformat("2026-12-07T15:30:00+00:00").timestamp()
    root = Path(fresh_dir(testcase))
    home = root / "home"
    state = home / ".claude" / "state"
    lanes_dir = state / "lanes"
    lanes_dir.mkdir(parents=True)
    repo = root / "fixture-repo"
    repo.mkdir()
    tmux_dir = root / "tmux"
    tmux_dir.mkdir()
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name, body in (("tmux", FAKE_TMUX), ("lane.sh", FAKE_LANE_SH), ("gh", FAKE_GH)):
        script = bin_dir / name
        script.write_text(body)
        script.chmod(0o755)
    fleet = json.loads((FIXTURES / "fleet.json").read_text())
    rows = []
    for entry in fleet["lanes"]:
        name = entry["name"]
        folder = lanes_dir / f"2026-12-07-{name}"
        folder.mkdir()
        (folder / "prompt.md").write_text(f"Work on card {2400 + len(rows) + 1}\n")
        (folder / "report.md").write_text(entry["report"] + "\n")
        os.utime(folder / "report.md", (now - len(rows) * 120, now - len(rows) * 120))
        billing = entry["engine"] if entry["engine"] != "claude" else "subscription"
        sid = f"fixture-{name}" if entry["engine"] == "claude" else "-"
        row = ["2026-12-07", name, str(repo), entry["model"], billing, str(folder / "prompt.md"),
               str(folder / "report.md"), sid, str(now - 3600), "high", "off", "120", "-", "-", "-"]
        if name != "missing-index-fixture":
            rows.append("\t".join(row))
        if entry["engine"] == "claude":
            project = home / ".claude" / "projects" / project_slug(repo)
            project.mkdir(parents=True, exist_ok=True)
            usage = 91_000 if name == "working-fixture" else 19_000
            transcript = {"type": "assistant", "timestamp": "2026-12-07T10:00:00Z",
                          "message": {"role": "assistant", "usage": {
                              "input_tokens": 1000, "cache_read_input_tokens": usage - 1000,
                              "cache_creation_input_tokens": 0}}}
            (project / f"{sid}.jsonl").write_text(json.dumps(transcript) + "\n")
            (tmux_dir / f"{name}.window").write_text(f"{name} {now - len(rows)} claude\n")
            (tmux_dir / f"{name}.cmd").write_text("claude\n")
            if entry["state"] == "dialog":
                screen = "Bash command\nDo you want to proceed?\n❯ 1. Yes\nEsc to cancel\n"
            elif entry["state"] == "working":
                screen = "Working\n✻ Thinking… (12s)\n"
            else:
                screen = "Idle pane\n❯ \n"
            for mode in ("plain", "joined", "esc"):
                (tmux_dir / f"{name}.{mode}").write_text(screen)
        else:
            exit_code = "0" if entry["state"] == "done" else "1"
            (folder / "out.log").write_text(f"fake output\nexit {exit_code}\n")
    index = lanes_dir / "index.tsv"
    index.write_text("\n".join(rows) + "\n")
    (state / "openclaw-dispatch.json").write_text(json.dumps({"lanes": {"idle-fixture": {"failed": True}}}))
    deck = {}
    for board in (2, 8, 11, 12):
        cards = [card for card in fleet["cards"] if card["board"] == board]
        deck[str(board)] = {
            "t": now - 60 * board, "ids": [card["id"] for card in cards], "due": {},
            "meta": {str(card["id"]): {key: value for key, value in card.items() if key != "board"}
                     for card in cards},
        }
    (state / "deck-cards-cache.json").write_text(json.dumps(deck))
    config = home / ".config" / "ledger"
    config.mkdir(parents=True)
    readings = json.loads((FIXTURES / "readings.json").read_text())
    (config / "statusline-rate-limits.json").write_text(json.dumps(readings["statusline"]))
    (config / "limit-calibration.json").write_text(json.dumps(readings["calibration"]))
    budget = state / "hub-digest-budget.txt"
    budget.write_text(readings["estimate"] + "\n")
    os.utime(budget, (now - 60, now - 60))
    (state / "console-probe.log").write_text("2026-12-07 09:45 LIVE ok: key answers\n")
    return {
        "root": root, "home": home, "state": state, "lanes": lanes_dir, "repo": repo,
        "tmux": tmux_dir, "bin": bin_dir, "now": now, "fleet": fleet,
    }


def board_env(fixture):
    return {
        **os.environ,
        "HOME": str(fixture["home"]),
        "LANE_BOARD_HOME": str(fixture["home"]),
        "LANE_BOARD_NOW": str(fixture["now"]),
        "PATH": f"{fixture['bin']}:{os.environ.get('PATH', '')}",
        "FAKE_TMUX": str(fixture["tmux"]),
        "LANE_SH": str(fixture["bin"] / "lane.sh"),
        "FAKE_LANE_SH_CALLS": str(fixture["root"] / "lane-sh-calls.log"),
        "FAKE_GH_CALLS": str(fixture["root"] / "gh-calls.log"),
        "LANE_SPEND_HOME": str(fixture["home"]),
        "AFA_ENGINES_AVAILABLE": "*",
    }


def tmux_calls(fixture):
    log = fixture["tmux"] / "calls.log"
    return log.read_text().splitlines() if log.exists() else []
