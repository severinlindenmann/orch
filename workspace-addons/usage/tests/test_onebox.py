"""ORCH-4912: the Usage page shows at most one box, and only when the person can or must know something."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data

from orch_usage import cli as usage_cli
from orch_usage import onebox, page, switching

AT = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
SOON, LATER, PAST = "2026-12-22T20:53:00Z", "2026-12-22T21:18:00Z", "2026-12-22T17:00:00Z"


def acc(label, h5=0.0, week=10.0, active=False, back=SOON, limit=None, **more):
    five = {"period": "5h", "unit": "%", "used": h5, "resets_at": back}
    if limit is not None:
        five |= {"limit": limit, "limit_unit": "%"}
    bars = [five, {"period": "week", "unit": "%", "used": week, "resets_at": "2026-12-27T22:05:00Z"}]
    base = {"id": label, "label": label, "type": "subscription", "on": True, "missing": False}
    return base | {"active": active, "state": "ready", "bars": bars} | more


def credit(label, spent, limit=50.0):
    bars = [
        {"period": "month", "unit": "$", "used": spent, "limit": limit, "limit_unit": "$", "resets_at": None}
    ]
    return acc(label, type="api-key", bars=bars)


def model(*accounts, **more):
    return {"accounts": list(accounts), "key_new": {"providers": [{"id": "anthropic"}]}} | more


def test_all_full_says_when_who_and_one_button():
    m = model(acc("anna", 100, active=True), acc("TEAMCO", 100, back=LATER), acc("ben", 100, back=LATER))
    assert onebox.pick(m, AT, moves=True) == {
        "kind": "all-full",
        "tone": "attn",
        "title": "All 3 accounts are full",
        "until": SOON,
        "text": "Helpers wait and go on by themselves when anna starts again. Nothing to do.",
        "button": {"do": "add-key", "words": "Add an API key"},
    }


def test_an_account_full_for_the_week_starts_again_with_the_week_not_the_five_hours():
    m = model(acc("anna", 100, week=100, active=True), acc("ben", 100, back=LATER))
    box = onebox.pick(m, AT, moves=True)
    assert box["until"] == LATER and "when ben starts again" in box["text"]


def test_one_account_alone_reads_in_the_singular():
    box = onebox.pick(model(acc("anna", 100, active=True)), AT, moves=True)
    assert box["title"] == "anna is full" and "when it starts again" in box["text"]


def test_no_known_time_promises_none():
    box = onebox.pick(model(acc("anna", 100, active=True, back=None)), AT, moves=True)
    assert box["until"] is None and box["text"] == "Helpers wait until an account has room again."


def test_no_button_where_no_key_can_be_added():
    m = model(acc("anna", 100, active=True)) | {"key_new": {"providers": []}}
    assert onebox.pick(m, AT, moves=True)["button"] is None


def test_with_switching_off_the_time_is_the_one_of_the_account_in_use():
    m = model(acc("anna", 100, active=True, back=LATER), acc("ben", 100))
    box = onebox.pick(m, AT)
    assert box["title"] == "anna is full" and box["until"] == LATER


def test_a_credit_with_room_is_not_all_full_unless_no_kind_of_work_may_use_it():
    m = model(acc("anna", 100, active=True), credit("Key", 3.0))
    assert onebox.pick(m, AT, moves=True) is None
    out = m | {"forecast": {"kinds": [{"state": "out"}, {"state": "unknown"}]}}
    assert onebox.pick(out, AT, moves=True)["kind"] == "all-full"
    spent = model(acc("anna", 100, active=True), credit("Key", 50.0))
    assert onebox.pick(spent, AT, moves=True)["title"] == "Both accounts are full"


def test_a_window_that_started_again_or_is_not_read_is_not_full():
    assert onebox.pick(model(acc("anna", 100, active=True, back=PAST)), AT, moves=True) is None
    assert onebox.pick(model(acc("anna", active=True, bars=[])), AT, moves=True) is None


def test_a_replaced_account_is_said_in_the_top_line_only():
    near = {"near": "anna is at 100% of its 5-hour limit. Fix: wait", "near_fix": None}
    m = model(acc("anna", 100), acc("TEAMCO", 23, week=44, active=True), acc("ben", 5), **near)
    assert onebox.pick(m, AT, moves=True) is None
    assert onebox.moved_on(m, AT, moves=True) == {
        "names": "anna",
        "many": False,
        "first": "anna",
        "until": SOON,
        "by_itself": True,
    }
    assert onebox.moved_on(m, AT)["by_itself"] is False  # nothing switches: it does not come back by itself


def test_an_own_stop_that_moved_the_work_offers_no_way_to_undo_it():
    m = model(acc("anna", 42, limit=40), acc("ben", 5, active=True))
    m |= {
        "near": "anna used 42% of its own 5-hour limit of 40%. Fix: raise it",
        "near_fix": {"account": "anna", "period": "5h", "value": "100%"},
    }
    assert onebox.pick(m, AT, moves=True) is None
    alone = model(acc("anna", 38, limit=40, active=True)) | {"near": m["near"], "near_fix": m["near_fix"]}
    box = onebox.pick(alone, AT, moves=True)
    assert box["text"] == "anna used 42% of its own 5-hour limit of 40%."
    assert box["button"]["words"] == "Raise the stop to 100%"


def test_switching_off_with_room_elsewhere_names_the_fix_that_works():
    box = onebox.pick(model(acc("anna", 100, active=True), acc("ben", 5)), AT)
    assert (box["kind"], box["title"], box["until"]) == ("switch-off", "anna is full", SOON)
    assert (
        box["text"] == "ben has room, but Switch by itself is off." and box["button"]["words"] == "Turn it on"
    )


def test_a_failed_switch_is_said_as_one_and_goes_when_it_worked():
    lines = [f"Could not switch to {n}; Usage tries the next account in order." for n in ("anna", "ben")] + [
        switching.ALL_AT_LIMIT_ALERT
    ]
    m = model(acc("TEAMCO", 100, active=True), acc("anna", 42), acc("ben", 5), warnings=lines)
    box = onebox.pick(m, AT, moves=True)
    assert box["title"] == "Could not switch to anna and ben" and box["kind"] == "switch-failed"
    ok = model(acc("anna", 42, active=True), acc("ben", 5), warnings=lines)
    assert onebox.pick(ok, AT, moves=True) is None


def test_everything_wrong_at_once_is_one_box_the_most_important_first():
    m = model(
        acc("anna", active=False, bars=[]),
        warnings=[
            "The account switcher's answer could not be read. Update it and try again.",
            "Could not switch to anna; Usage tries the next account in order.",
            switching.ALL_AT_LIMIT_ALERT,
        ],
        waiting=[{"kind": "Code", "why": "No room."}, {"kind": "Reviews", "why": "No room."}],
        flapping={"count": 6},
    )
    assert onebox.pick(m, AT)["text"].startswith("The account switcher's answer could not be read.")
    out = {"text": "Your helper's sign-in stopped working.", "never": False}
    assert onebox.pick(m | {"signed_out": out}, AT)["button"] == {"do": "sign-in", "words": "Renew"}
    assert onebox.pick(m | {"warnings": []}, AT)["title"] == "Work for Code and Reviews waits"
    assert onebox.pick(m | {"warnings": [], "waiting": []}, AT)["kind"] == "flapping"


@pytest.mark.parametrize("note", ["The account switcher is not installed: Usage shows the accounts."])
def test_a_missing_switcher_is_no_box(note):
    assert onebox.pick(model(warnings=[note]), AT) is None


def _far(data):
    for a in data["accounts"]:
        a["usage"]["fiveHour"]["resetsAt"] = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        a["usage"]["sevenDay"]["resetsAt"] = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    return data


def test_the_page_model_never_says_all_full_from_an_old_flag(cli, fake_switcher, ws):
    fake_switcher.answer(_far(switcher_data(first=(10.0, 20.0))))
    assert jrun(cli, "list")[0] == 0
    old = {"all_at_limit": True, "alerts": [switching.ALL_AT_LIMIT_ALERT]}
    switching._write(switching.memory_path(ws), old)
    m = page.build(usage_cli.gather(ws), ws)
    assert m["box"] is None and m["status"]["account"] == "first"


def test_the_page_model_drops_the_top_line_when_all_are_full(cli, fake_switcher, ws):
    full = (100.0, 50.0)
    fake_switcher.answer(_far(switcher_data(first=full, second=full, third=full)))
    assert jrun(cli, "switching", "on", "--by", "human:owner")[0] == 0
    m = page.build(usage_cli.gather(ws), ws)
    assert m["box"]["title"] == "All 3 accounts are full" and m["status"] is None
    assert m["box"]["until"].endswith("Z") and "when first starts again" in m["box"]["text"]


def test_with_one_account_per_helper_the_starts_judgement_counts():
    m = model(acc("anna", 95), acc("ben", 100, active=True, back=LATER))
    room = {"account": "anna", "rooms": 1, "until": None}
    assert onebox.pick(m, AT, moves=True, starts=room) is None
    none = {"account": None, "rooms": 0, "until": SOON}
    box = onebox.pick(m, AT, moves=True, starts=none)
    assert (box["title"], box["until"]) == ("Both accounts are full", SOON) and "when anna starts" in box[
        "text"
    ]
    unread = {"account": None, "rooms": 0, "until": None}
    assert onebox.pick(m, AT, moves=True, starts=unread) is None


def test_a_credit_with_its_whole_amount_left_is_not_counted_as_full():
    """ORCH-6527: "All 3 accounts are full" counted a helper tool added a minute ago with nothing spent."""
    none = {"account": None, "rooms": 0, "until": SOON}
    subs = [acc("anna", 100, active=True), acc("ben", 100, back=LATER)]
    box = onebox.pick(model(*subs, credit("Tool", 0.0)), AT, moves=True, starts=none)
    assert box["title"] == "Both accounts are full"
    box = onebox.pick(model(*subs, credit("Tool", 50.0)), AT, moves=True, starts=none)
    assert box["title"] == "All 3 accounts are full"


def test_all_full_is_not_hidden_by_a_smaller_notice():
    m = model(acc("anna", 100, active=True), warnings=["1 account(s) in the Usage folder could not be read."])
    assert onebox.pick(m, AT, moves=True)["kind"] == "all-full"


def test_a_subscription_without_a_time_may_be_first_so_no_time_is_named():
    m = model(acc("anna", 100, active=True, back=None), acc("ben", 100))
    assert onebox.pick(m, AT, moves=True)["until"] is None
    never = model(
        acc("anna", 100, active=True), credit("Key", 50.0)
    )  # a spent credit does not come back by itself
    assert onebox.pick(never, AT, moves=True)["until"] == SOON


def test_the_starts_time_finds_its_account_in_the_switchers_own_format():
    m = model(acc("anna", 100, active=True, back="2026-12-22T20:53:00.25+00:00"), acc("ben", 100, back=LATER))
    box = onebox.pick(m, AT, moves=True, starts={"account": None, "rooms": 0, "until": SOON})
    assert "when anna starts again" in box["text"] and box["until"] == SOON


def test_each_kind_that_waits_keeps_its_own_reason():
    rows = [{"kind": "Code", "why": "No room for Code."}, {"kind": "Reviews", "why": "No room for Reviews."}]
    text = onebox.pick(model(acc("anna", 5, active=True), waiting=rows), AT)["text"]
    assert "No room for Code." in text and "No room for Reviews." in text
