"""Monitor's words in the other three places (ORCH-3562 M2, draft monitor-cards): the Home row, the phone, the ticket."""

import json
import re
from pathlib import Path

import pytest

from orch_monitor import words

FIX = Path(__file__).parent / "fixtures"
ROW_ID = re.compile(r"^[a-z][a-z0-9-]{1,31}:[A-Za-z0-9_.:-]{1,200}$")
KIND = re.compile(r"^[a-z][a-z0-9-]{1,31}:[a-z][a-z0-9-]{1,31}$")


@pytest.fixture
def busy():
    return json.loads((FIX / "status-busy.json").read_text(encoding="utf-8"))


def _needs_shape(row):
    """The parts of needs.schema.json a Monitor row uses (contracts/needs.schema.json)."""
    assert set(row) <= {"id", "source", "kind", "ticket", "title", "text", "tone", "since", "actions", "phone"}
    assert ROW_ID.match(row["id"]) and KIND.match(row["kind"]) and row["source"] == "monitor"
    assert row["tone"] in ("needs-you", "bad", "warn") and row["ticket"] is None
    assert 1 <= len(row["title"]) <= 200 and 1 <= len(row["text"]) <= 500
    assert row["since"].endswith("Z")
    for a in row.get("actions", []):
        assert 1 <= len(a["label"]) <= 40 and re.match(r"^[a-z][a-z-]{0,20}$", a["verb"])


def test_home_row_when_helpers_wait_has_the_stop_button_and_stays_off_the_phone(busy):
    rows = words.needs_rows(busy)
    assert [r["id"] for r in rows] == ["monitor:hold:this"]  # one row per cause: the hold covers the disk news too
    row = rows[0]
    _needs_shape(row)
    assert row["title"] == "This Mac: memory full" and row["tone"] == "bad" and "phone" not in row  # ORCH-4565
    assert row["text"].startswith("2 helpers wait to start: memory is nearly full. 3 Simulators for ORCH-1234")
    assert row["actions"] == [{"label": "Stop the 3 Simulators", "verb": "stop", "target": "g_1234"}]


def test_phone_text_is_short_and_says_what_a_tap_does(busy):
    p = words.phone_text(words.needs_rows(busy)[0])
    assert p == {
        "title": "This Mac: memory full",
        "text": "3 Simulators for ORCH-1234 use 9.2 GB. New helpers wait. Tap to stop them.",
    }


def test_disk_row_when_full_soon_and_its_phone_text(busy):
    busy["hold"] = {"on": False}
    busy["computers"][0]["memory"]["pressure"] = "low"
    rows = words.needs_rows(busy)
    assert [r["id"] for r in rows] == ["monitor:disk:this"]
    _needs_shape(rows[0])
    assert rows[0]["title"] == "This Mac: disk full in about 2 days" and rows[0]["tone"] == "warn"
    assert words.phone_text(rows[0]) == {
        "title": "This Mac: disk full in about 2 days",
        "text": "18 GB free. 14 GB of finished helper folders can go. Tap to see them.",
    }


def test_no_row_when_all_is_fine(busy):
    busy["hold"] = {"on": False}
    c = busy["computers"][0]
    c["memory"]["pressure"] = "low"
    c["disks"][0].update(free_gb=200, full_in_days=None)
    assert words.needs_rows(busy) == []


def test_stopped_notice_on_the_ticket():
    line = words.stopped_notice(
        {
            "count": 3,
            "name": "Simulator",
            "started": "08:52",
            "memory_gb": 9.1,
            "cpu": 38,
            "by": "Severin",
            "after": "memory back to 71%",
            "started_waiting": 2,
        }
    )
    assert line == (
        "Monitor stopped 3 Simulator processes started by this ticket's helper at 08:52. They used 9.1 GB "
        "memory and 38% processor. Stopped by Severin. Memory back to 71%. The 2 waiting helpers started. "
        "The helper sees this on its next step."
    )
    by_rule = words.stopped_notice(
        {"count": 1, "name": "Simulator", "rule_title": "No more than 2 Simulators", "by": "rule"}
    )
    assert by_rule == (
        "Monitor stopped 1 Simulator process started by this ticket's helper. "
        "Rule: No more than 2 Simulators. The helper sees this on its next step."
    )


def test_hold_and_clean_notices():
    assert words.hold_notice() == "Monitor: memory under pressure, new helper starts wait."
    assert words.hold_notice("disk") == "Monitor: the disk is nearly full, new helper starts wait."
    assert words.cleaned_notice("test-homes", 23, 4.2) == (
        "Monitor removed 23 old test folders of finished runs (4.2 GB). Never your own files."
    )


def test_plan_card_for_a_rule_that_waits_for_a_yes():
    card = words.plan_card(
        {"title": "Old test folders", "made_by": "ORCH-3410", "do": "clean"},
        {"since": "08:15", "would": ["23 test folders of orch older than 3 hours (4.2 GB)"]},
    )
    assert card["question"] == "Turn on “Old test folders”?"
    assert card["body"] == "The helper on ORCH-3410 set up this rule. In a try run since 08:15 it would have removed:"
    assert card["lines"][-1] == "Only folders orch made under its test folder; never your files"
    assert card["then"] == "If you turn it on: it runs at most 3 times an hour and writes each removal on this ticket."
    assert (card["options"], card["recommended"]) == (["Turn on", "Keep trying", "Later"], "Turn on")


@pytest.mark.parametrize(
    "value,text", [(0, "0 GB"), (0.04, "0.1 GB"), (6.0, "6 GB"), (9.15, "9.2 GB"), (18.4, "18 GB"), (412, "412 GB")]
)
def test_gb(value, text):
    assert words.gb(value) == text


def test_never_sends_the_person_to_this_computer_or_names_a_command(busy):
    """R4.1a and R7.3: no 'go to this computer', no command to type in what a person reads."""
    texts = [r["title"] + " " + r["text"] for r in words.needs_rows(busy)]
    texts.append(words.sentence(busy, busy["computers"][0])["more"])
    for t in texts:
        assert "on this computer" not in t.lower() and "orch monitor" not in t
