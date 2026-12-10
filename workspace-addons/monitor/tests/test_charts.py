"""The Monitor tab's charts and action list (ORCH-3681)."""

import json
import time
from pathlib import Path

import jsonschema

from orch_monitor import charts

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"
NOW = time.mktime((2026, 12, 10, 14, 30, 0, 0, 0, -1))


def _validate(blocks):
    view = {"schema": "orch.addon-view/1", "generated_at": "2026-12-10T13:30:00Z", "blocks": blocks}
    jsonschema.validate(view, json.loads((CONTRACTS / "addon-view.schema.json").read_text()))


def _pt(t, cpu=10.0, mem=20.0, disk=100.0):
    return {"t": t, "cpu": cpu, "mem": mem, "load": 1.0, "helpers": 1, "disk_free_gb": disk}


def test_busy_chart_takes_the_busiest_reading_per_hour_and_leaves_gaps_out():
    pts = [
        _pt(NOW - 3 * 3600, cpu=10, mem=30),
        _pt(NOW - 3 * 3600 + 600, cpu=70, mem=20),  # same hour: busiest wins per series
        _pt(NOW - 600, cpu=40, mem=50),  # two hours with no reading in between: left out
    ]
    b = charts.busy_chart(pts, NOW)
    assert len(b["labels"]) == 2
    assert b["series"][0]["values"] == [70, 40] and b["series"][1]["values"] == [30, 50]
    assert b["labels"][-1] == time.strftime("%H:%M", time.localtime((NOW - 600) // 3600 * 3600))
    assert b["meta"].startswith("Since ")  # history shorter than the 24 hours
    _validate([b])


def test_bad_numbers_and_half_readings_are_left_out():
    pts = [
        _pt(NOW - 3 * 3600, cpu=float("inf"), mem=10),  # not a number Monitor could read: the hour has no bar
        _pt(NOW - 2 * 3600, cpu=True, mem=10),
        {"t": NOW - 3600, "cpu": 50.0},  # no memory reading: never drawn as memory 0
        _pt(NOW - 60, cpu=30, mem=40, disk=float("nan")),
    ]
    b = charts.busy_chart(pts, NOW)
    assert b["series"][0]["values"] == [30] and b["series"][1]["values"] == [40]
    assert charts.disk_chart(pts, NOW)["series"][0]["values"] == [100.0]  # the readings that are numbers
    _validate([b])


def test_disk_chart_shows_the_lowest_free_space_per_day_and_today():
    pts = [_pt(NOW - 2 * 86400, disk=180), _pt(NOW - 2 * 86400 + 60, disk=175.44), _pt(NOW - 60, disk=170)]
    b = charts.disk_chart(pts, NOW)
    assert b["series"][0]["values"] == [175.4, 170]
    assert b["labels"][-1] == "Today" and "%" not in b["labels"][0]
    _validate([b])


def test_full_history_has_no_since_line_and_caps_the_bars():
    pts = [_pt(NOW - 40 * 86400 + i * 3600) for i in range(40 * 24)]
    busy = charts.busy_chart([p for p in pts if p["t"] >= NOW - 86400], NOW)
    disk = charts.disk_chart(pts, NOW)
    assert len(busy["labels"]) <= 24 and len(disk["labels"]) <= 30
    assert not busy["meta"].startswith("Since") and not disk["meta"].startswith("Since")
    _validate([busy, disk])


def test_no_history_shows_the_empty_state():
    busy, disk = charts.busy_chart([], NOW), charts.disk_chart([], NOW)
    assert busy["series"][0]["values"] == [0] and busy["empty"]["title"] == "No readings yet"
    assert disk["series"][0]["values"] == [0]
    _validate([busy, disk])


def test_action_list_uses_plain_words_and_skips_bookkeeping():
    acts = [
        {
            "at": "2026-12-10T12:00:00Z",
            "rule": "b-test-homes",
            "do": "clean",
            "freed_gb": 0.5,
            "target": "folders:test-homes",
        },
        {"at": "2026-12-10T11:59:00Z", "rule": "b-test-homes", "do": "post-check"},
        {"at": "2026-12-10T11:58:00Z", "rule": "b-load-busy", "do": "clear"},
        {"at": "2026-12-10T11:57:00Z", "do": "added", "computer": "edge"},
        {"at": "2026-12-10T11:57:00Z", "rule": "r_1234abcd", "do": "removed"},
        {"at": "2026-12-10T11:56:00Z", "rule": "b-others-down", "do": "tell", "target": "computer:edge"},
    ]
    titles = {"b-test-homes": "Clean finished test folders", "b-others-down": "A computer does not answer"}
    b = charts.actions_list(acts, titles)
    assert len(b["items"]) == 2  # checks, clears and rule edits are left out
    assert b["items"][0]["title"] == "Clean finished test folders: 0.5 GB freed."
    assert (
        b["items"][1]["title"] == "A computer does not answer (edge)."
    )  # another computer by its name, no 'computer:' prefix
    assert b["items"][0]["subtitle"].endswith(time.strftime("%H:%M", time.localtime(1796904000)))
    _validate([b])


def test_action_rows_say_try_runs_stops_and_suggestions_in_full():
    titles = {"r": "Many browsers"}
    rows = [
        {"at": "2026-12-10T12:00:00Z", "rule": "r", "do": "suggest", "target": "computer:edge"},
        {"at": "2026-12-10T12:00:00Z", "rule": "r", "do": "stop", "try": True, "names": ["chrome"], "count": 3},
        {"at": "2026-12-10T12:00:00Z", "rule": "r", "do": "clean", "target": "folders:test-homes"},
    ]
    got = [i["title"] for i in charts.actions_list(rows, titles)["items"]]
    assert got[0] == "Many browsers (edge): suggested on Home."
    assert got[1].startswith("Many browsers: Try run, would have: stopped 3 chrome")
    assert got[2] == "Many browsers: done."


def test_action_list_is_short_and_has_an_empty_state():
    acts = [{"at": "2026-12-10T12:00:00Z", "rule": "r", "do": "tell"} for _ in range(30)]
    assert len(charts.actions_list(acts, {})["items"]) == charts.ACTIONS_SHOWN
    empty = charts.actions_list([], {})
    assert empty["items"] == [] and empty["empty"]["title"] == "Nothing done yet"
    _validate([empty])


# ---- the Monitor page's live card: Hour, Day and Month (ORCH-3681, owner 10 Dec) ----


def test_ranges_hour_keeps_every_reading_at_its_time():
    pts = [_pt(NOW - 7200), _pt(NOW - 1800, cpu=55), _pt(NOW - 60, cpu=12)]
    r = charts.ranges(pts, [], NOW)["hour"]
    assert r["start"] == round(NOW - 3600) and r["end"] == round(NOW) and r["step"] == 0
    assert [p["cpu"] for p in r["points"]] == [55, 12]  # older than an hour: left out
    assert r["first"] == round(NOW - 1800)  # a short hour is drawn from where it starts


def test_ranges_day_is_busiest_per_hour_at_the_hours_start_and_lowest_free_disk():
    h = int((NOW - 3 * 3600) // 3600) * 3600
    pts = [_pt(h + 300, cpu=10, disk=90), _pt(h + 900, cpu=80, mem=5, disk=70), _pt(h + 1200, cpu=None, disk=80)]
    r = charts.ranges(pts, [], NOW)["day"]
    assert r["step"] == 3600 and len(r["points"]) == 1
    p = r["points"][0]
    assert p["t"] == h and p["cpu"] == 80 and p["mem"] == 20 and p["disk_free_gb"] == 70
    assert r["first"] == round(h + 300)  # "History starts" names the real first reading


def test_ranges_month_buckets_per_local_day_from_the_quarter_tier():
    day1 = time.mktime((2026, 12, 8, 0, 0, 0, 0, 0, -1))
    q = [_pt(day1 + 3600, cpu=30, disk=150), _pt(day1 + 7200, cpu=60, disk=140), _pt(NOW - 900, cpu=5, disk=120)]
    r = charts.ranges([], q, NOW)["month"]
    assert r["step"] == 86400
    assert [(p["t"], p["cpu"], p["disk_free_gb"]) for p in r["points"]] == [
        (round(day1), 60, 140),
        (round(time.mktime((2026, 12, 10, 0, 0, 0, 0, 0, -1))), 5, 120),
    ]


def test_ranges_without_history_are_empty_not_zero():
    r = charts.ranges([], [], NOW)
    assert all(r[k]["points"] == [] and r[k]["first"] is None for k in ("hour", "day", "month"))
    bad = charts.ranges([{"t": NOW - 60, "cpu": float("nan"), "mem": -1, "helpers": True}], [], NOW)["hour"]
    assert bad["points"][0]["cpu"] is None and bad["points"][0]["mem"] is None and bad["points"][0]["helpers"] is None


def test_action_line_is_the_same_on_the_tab_and_the_page():
    titles = {"b-clean": "Clean old test temp folders"}
    a = {"rule": "b-clean", "do": "clean", "freed_gb": 0.1, "target": "folders:pytest-temp"}
    assert charts.action_line(a, titles) == "Clean old test temp folders: 0.1 GB freed."
    assert "pytest-temp" not in charts.action_line(a, titles)


def test_ranges_keep_the_oldest_bucket_inside_the_window():
    early = NOW - 86400 + 600  # its hour started before the 24 h window
    r = charts.ranges([_pt(early, cpu=50), _pt(NOW - 60)], [], NOW)["day"]
    assert r["points"][0]["t"] == round(NOW - 86400) and r["points"][0]["cpu"] == 50
    assert all(p["t"] >= r["start"] for p in r["points"])
