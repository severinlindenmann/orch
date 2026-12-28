"""ORCH-4918: a full account is a warning only when it holds work up, and the fix named can be done in that state."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data

from orch_usage import near, switching

AT = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
SOON, LATER, WEEK = "2026-12-22T20:51:00Z", "2026-12-22T21:18:00Z", "2026-12-27T22:05:00Z"


def acc(label, h5=5.0, week=20.0, active=False, back=SOON, stop=None, on=True, **more):
    limits = [{"value": stop, "unit": "%", "period": "5h", "until": None}] if stop else []
    use = {"5h": {"pct": h5, "resets_at": back}, "week": {"pct": week, "resets_at": WEEK}}
    base = {"id": label, "label": label, "type": "subscription", "on": on, "active": active, "use": use}
    return base | {"rule": {"limits": limits, "for": []}} | more


def full3(**anna):
    return [
        acc("anna", 100, active=True, **anna),
        acc("ben", 100, back=LATER),
        acc("TEAMCO", 100, back=LATER),
    ]


def test_one_full_and_another_takes_the_work_is_no_warning(ws):
    rows = [acc("anna", 100, active=True), acc("ben"), acc("TEAMCO", 23, 44)]
    assert near.look(rows, ws, moves=True, at=AT) is None
    starts = {"account": "ben", "rooms": 2, "until": None}
    assert near.look(rows, ws, starts, at=AT) is None


def test_the_last_account_with_room_is_still_worth_a_warning(ws):
    got = near.look([acc("anna", 100), acc("ben", 88, active=True)], ws, moves=True, at=AT)
    assert got.text == "ben used 88% of its 5 hours."


def test_with_switching_off_the_fix_is_to_turn_it_on(ws):
    got = near.look([acc("anna", 100, active=True), acc("ben")], ws, at=AT)
    assert got.text == "anna used 100% of its 5 hours." and got.button is None
    assert got.fix == "turn switching on with orch usage switching on (ben has room)"
    # work runs on ben: the full account next to it holds nothing up
    assert near.look([acc("anna", 100), acc("ben", active=True)], ws, at=AT) is None


def test_an_account_held_out_in_the_switcher_is_no_way_out(ws):
    got = near.look([acc("anna", 100, active=True), acc("ben", held_out=True)], ws, moves=True, at=AT)
    assert got.text == "anna used 100% of its 5 hours." and got.fix.startswith("wait until it resets")


def test_an_own_stop_that_moved_the_work_is_no_warning_and_no_way_to_undo_it(ws):
    rows = [acc("anna", 42, stop=40), acc("TEAMCO", 23, 44, active=True)]
    assert near.look(rows, ws, moves=True, at=AT) is None
    alone = near.look([acc("anna", 42, stop=40, active=True)], ws, moves=True, at=AT)
    assert alone.button == {"account": "anna", "period": "5h", "value": "100%"}


def test_a_stop_is_not_raised_when_the_provider_gives_no_more(ws):
    got = near.look([acc("anna", 100, stop=90, active=True)], ws, moves=True, at=AT)
    assert got.button is None and got.fix.startswith("wait until it resets")


def test_every_account_full_says_when_the_first_starts_again_and_no_impossible_fix(ws):
    got = near.look(full3(), ws, moves=True, at=AT)
    assert got.all_full and got.text.startswith(
        "All 3 accounts are full. anna starts again first (22 Dec 2026, "
    )
    assert got.fix == "wait, helpers go on by themselves, or add an API credit with orch usage add"
    # the start's own time with one account per helper
    starts = {"account": None, "rooms": 0, "until": LATER}
    assert "ben starts again first" in near.look(full3(), ws, starts, at=AT).text


def test_an_account_filled_by_starts_on_their_way_is_counted_too(ws):
    """ORCH-6527: three accounts, no start has room, and one of them reads 97%: "Both accounts are full" was wrong."""
    rows = [acc("anna", 97, active=True), acc("ben", 100), acc("TEAMCO", 100, back=LATER)]
    got = near.look(rows, ws, {"account": None, "rooms": 0, "until": SOON}, at=AT)
    assert got.all_full and got.text.startswith("All 3 accounts are full. ")


def test_every_account_full_names_the_fix_that_is_possible(ws):
    off = [*full3(), acc("dora", on=False)]
    assert near.look(off, ws, moves=True, at=AT).fix == "turn another account on with orch usage on dora"
    off_full = [*full3(), acc("dora", 100, on=False)]
    assert "dora" not in near.look(off_full, ws, moves=True, at=AT).fix
    own = full3()
    own[1] = acc("ben", 60, stop=50, back=LATER)
    assert near.look(own, ws, moves=True, at=AT).fix == (
        "raise the stop you set for ben with orch usage limit ben 100% --period 5h"
    )
    other_first = [acc("anna", 100, active=True, back=LATER), acc("ben", 100)]
    got = near.look(other_first, ws, at=AT)  # switching off, and ben is back before anna
    assert got.text.startswith("Both accounts are full. ben starts again first (")
    assert got.fix.startswith("turn switching on with orch usage switching on")


def test_no_time_is_named_that_may_be_wrong(ws):
    rows = [acc("anna", 100, active=True), acc("ben", 100, back=None)]
    assert near.look(rows, ws, moves=True, at=AT).text == "Both accounts are full."


def test_a_window_that_started_again_is_not_full(ws):
    rows = [acc("anna", 100, active=True, back="2026-12-22T17:00:00Z"), acc("ben", 100)]
    assert near.look(rows, ws, moves=True, at=AT) is None


def test_a_credit_for_other_work_keeps_its_own_warning(ws):
    use = {"month": {"spent": 45.0}}
    rule = {"limits": [{"value": 50, "unit": "$", "period": "month", "until": None}], "for": []}
    key = {"id": "k", "label": "Key", "type": "api-key", "on": True, "use": use, "rule": rule}
    got = near.look([acc("anna", active=True), acc("ben"), key], ws, moves=True, at=AT)
    assert got.text == "Key used $45.00 of its monthly limit of $50." and got.button is None


@pytest.fixture
def back():
    return (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_the_list_follows_switching_and_says_all_full_once(cli, switcher, ws, back, tmp_path):
    def answer(**use):
        (tmp_path / "switcher.json").write_text(json.dumps(switcher_data(back=back, **use)), encoding="utf-8")

    answer(first=(100.0, 20.0), second=(5.0, 20.0), third=(23.0, 44.0))
    assert jrun(cli, "list")[1]["near"].endswith(
        "Fix: turn switching on with orch usage switching on (second has room)"
    )
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert jrun(cli, "list")[1]["near"] is None

    answer(first=(100.0, 20.0), second=(100.0, 20.0), third=(100.0, 44.0))
    now = datetime.now(UTC)
    switching.look(ws, now)
    warned = [x for x in cli("list")[1].splitlines() if x.startswith("Warning:")]
    assert len(warned) == 1 and warned[0].startswith("Warning: All 3 accounts are full.")
    (row,) = [r for r in switching.needs_rows(ws, now) if r["kind"] == "usage:all-at-limit"]
    assert row["text"].startswith("All 3 accounts are full. Helpers wait and go on by themselves when ")
    assert row["text"].endswith("To go on sooner, add an API key in Usage.")
    assert "Raise a limit" not in row["text"] and "orch usage" not in row["text"]

    jrun(cli, "limit", "second", "50", "--period", "5h", "--by", "human:owner")
    answer(first=(100.0, 20.0), second=(60.0, 20.0), third=(100.0, 44.0))
    switching.look(ws, now + timedelta(seconds=30))
    (row,) = [
        r for r in switching.needs_rows(ws, now + timedelta(seconds=30)) if r["kind"] == "usage:all-at-limit"
    ]
    assert row["text"].endswith("raise the stop you set for second in Usage.")
