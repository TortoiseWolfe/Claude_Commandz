#!/usr/bin/env python3
"""The hub page early in a token week (31 Dec 2026): the pace is measured from the weekly reset, and one line counts the week's lane
starts by engine. The page had projected 45.8% from the last 24 hours when 17% had gone in the 18 hours since the reset."""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import hub_digest as hd
from tmpdirs import fresh_dir

ET = ZoneInfo("America/New_York")
# The week below began Wednesday 30 Dec 2026 at 11:00 AM and ends seven days later.
LINE = "Week resets Wed 2027-01-06 11:00 AM EST: used 17.0%, burn 6.3% per day, projected 45.8% (24 h rate)"
START = datetime(2026, 12, 30, 11, 0, tzinfo=ET).timestamp()
HOUR = 3600


def test_early_in_the_week_the_pace_is_measured_from_the_reset():
    out = hd.early_week_pace(LINE, START + 18 * HOUR)
    assert out == ("Week resets Wed 2027-01-06 11:00 AM EST: used 17.0%, burn 22.7% per day, projected 158.7% (rate since the reset)")
    assert hd.parse_budget(out)["projected"] == 158.7


def test_the_page_line_gets_the_early_pace_and_keeps_its_calibration_note():
    out = hd.with_calibration(LINE, "/nonexistent/x.json", START + 18 * HOUR)
    assert "projected 158.7% (rate since the reset)" in out
    assert out.endswith(" | UNCHECKED: no claude.ai reading on record")


def test_from_two_days_on_the_last_24_hours_are_used_again():
    assert hd.early_week_pace(LINE, START + 49 * HOUR) == LINE


def test_in_the_first_hour_there_is_no_pace_to_give():
    out = hd.early_week_pace(LINE, START + 600)
    assert "burn ?, projected ? (rate since the reset)" in out
    assert hd.parse_budget(out)["projected"] is None


def test_a_line_it_cannot_read_comes_back_as_it_was():
    assert hd.early_week_pace("budget report unavailable", START + HOUR) == "budget report unavailable"


def row(engine_billing, at):
    return "\t".join(["2026-12-30", "name", "/dir", "sonnet", engine_billing, "p", "r", "id", str(int(at)), "-"])


def index(*rows):
    path = Path(fresh_dir("starts")) / "index.tsv"
    path.write_text("".join(r + "\n" for r in rows))
    return path


def test_the_weeks_lane_starts_are_counted_by_engine_with_the_share_used():
    path = index(row("subscription", START + 10), row("console", START + 20), row("opencode", START + 30),
                 row("codex", START - 30),                       # last week
                 "2026-12-30\told-row\twithout\ta\tstart")
    assert hd.lane_starts_line(path, LINE, START + 18 * HOUR) == (
        "- Lane starts since the weekly reset: claude 2, agy 0, codex 0, copilot 0, opencode 1. Week used: 17.0%")


def test_a_stale_budget_figure_is_not_given_as_the_share_used():
    line = hd.lane_starts_line(index(), "STALE (written 5:38 AM): " + LINE, START + HOUR)
    assert line.endswith("Week used: unknown")


def test_no_index_no_line():
    assert hd.lane_starts_line("/nonexistent/index.tsv", LINE, START + HOUR) is None
