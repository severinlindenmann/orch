"""ORCH-4397: the Usage page shows which account each helper started on today and why.

Every before-start answer that names an account writes one "routed" start into starts.json (no money held, never
expires as crashed); the Today section lists them per account, newest first.
"""

import json
from datetime import UTC, datetime

from conftest import jrun, switcher_data
from test_model_stops import _two_accounts
from test_routing import _switch_to, req

from orch_usage import cli as usage_cli
from orch_usage import page, picker, routing, spread, store, switching


def _routed(ws):
    data = json.loads((store.ensure(ws) / picker.STARTS).read_text())
    return [e for e in data["starts"].values() if e["state"] == "routed"]


def _today(ws, label):
    accounts = store.load(ws)["accounts"]
    rows = spread.build(ws, accounts)["sources"]
    return next(r for r in rows if r["label"] == label)


def test_a_start_on_the_first_account_says_first_in_order(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    routing.decide(ws, {**req(model="opus"), "key": "DM1-48", "title": "Export CSV"}, switch=lambda s: False)
    (e,) = _routed(ws)
    assert e["label"] == "first" and e["model"] == "opus" and e["key"] == "DM1-48"
    assert e["why"] == "First in your order, and it had room." and "dollars" not in e
    row = _today(ws, "first")
    assert row["helpers"] == 1 and row["today"][0]["title"] == "Export CSV"


def test_a_fable_start_past_the_main_stop_says_why_it_went_to_the_second(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    calls = []
    routing.decide(ws, {**req(model="fable"), "key": "DM1-47"}, switch=_switch_to(fake_switcher, calls))
    (e,) = _routed(ws)
    assert e["label"] == "second" and e["model"] == "fable"
    assert e["why"] == "first reached its Fable stop at 48% (50% used). second is next and had room."
    assert _today(ws, "second")["today"][0]["why"].startswith("first reached its Fable stop")
    assert _today(ws, "second")["helpers"] == 1
    assert _today(ws, "first")["today"] == []


def test_a_failed_switch_records_the_account_in_use(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    routing.decide(ws, req(model="fable"), switch=lambda slot: False)
    (e,) = _routed(ws)
    assert e["label"] == "first" and e["why"].startswith("Could not switch to second")


def test_a_held_start_writes_nothing(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher, first_fable=60.0, second_fable=55.0)
    assert routing.decide(ws, req(model="fable"))["go"] is False
    assert not (store.ensure(ws) / picker.STARTS).exists() or _routed(ws) == []


def test_routed_starts_never_expire_and_hold_no_money(ws):
    a = {"id": "a_1", "label": "first", "type": "subscription"}
    morning = datetime(2026, 12, 18, 6, 0, tzinfo=UTC)
    picker.routed(
        ws,
        {"ticket": "t_1", "key": "DM1-1"},
        a,
        "helpers",
        "sonnet",
        "first in your order with room",
        morning,
    )
    picker.routed(ws, {"ticket": "t_2"}, a, "code", None, "x", datetime(2026, 12, 19, 7, 0, tzinfo=UTC))
    states = {e["ticket"]: e["state"] for e in _routed(ws)}
    assert states == {"t_1": "routed", "t_2": "routed"}  # 25 hours later: still routed, not "failed"
    assert picker.spread(ws, "2026-12-18") == {}  # never counted as a start (shares, limits, the day's split)


def test_a_broken_starts_file_never_stops_a_start(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    (store.ensure(ws) / picker.STARTS).write_text("not json")
    assert routing.decide(ws, req(model="opus"), switch=lambda s: False)["go"] is True
    assert (store.ensure(ws) / picker.STARTS).read_text() == "not json"  # never overwritten (money on file)


def test_the_page_list_is_capped_but_the_count_is_exact(ws):
    a = {"id": "a_1", "label": "first", "type": "subscription"}
    at = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(spread.TODAY_MAX + 3):
        picker.routed(
            ws, {"ticket": f"t_{i}"}, a, "helpers", None, "w", at.replace(minute=i % 60, second=i // 60)
        )
    row = spread.build(
        ws, [{"id": "a_1", "label": "first", "type": "subscription", "rule": store.empty_rule()}]
    )["sources"][0]
    assert row["helpers"] == spread.TODAY_MAX + 3 and len(row["today"]) == spread.TODAY_MAX
    assert row["starts"] == 0  # a routed helper start is no counted start
    assert row["today"][0]["at"] > row["today"][-1]["at"]


def test_the_page_sets_and_removes_a_model_stop(cli, fake_switcher, ws):
    from orch_usage import acts

    jrun(cli, "list")
    a = store.find(store.load(ws)["accounts"], "first")
    assert acts.argv_for(ws, "stop", f"{a['id']}:fable:48", "human:o") == [
        "limit", a["id"], "48%", "--model", "fable", "--by", "human:o",
    ]  # fmt: skip
    for bad in (f"{a['id']}:gpt:48", f"{a['id']}:fable:$5", f"{a['id']}:fable:1000", "first:fable:48"):
        try:
            acts.argv_for(ws, "stop", bad, None)
            raise AssertionError(bad)
        except store.Refused:
            pass
    code, _out, _ = cli("act", "stop", f"{a['id']}:fable:48", "--by", "human:o")
    assert code == 0 and store.find(store.load(ws)["accounts"], "first")["rule"]["model_stops"] == {
        "fable": 48
    }
    code, _out, _ = cli("act", "stop", f"{a['id']}:fable:none", "--by", "human:o")
    assert code == 0 and "model_stops" not in store.find(store.load(ws)["accounts"], "first")["rule"]


def test_the_page_model_shows_model_weeks_with_their_stops(cli, fake_switcher, ws):
    from orch_usage import cli as usage_cli
    from orch_usage import page

    _two_accounts(cli, fake_switcher)
    model = page.build(usage_cli.gather(ws), ws)
    first = next(a for a in model["accounts"] if a["label"] == "first")
    assert first["model_bars"] == [
        {"model": "fable", "label": "Fable this week", "unit": "%", "used": 50.0,
         "resets_at": "2026-11-19T17:00:00+00:00", "stop": 48},
    ]  # fmt: skip


def test_settings_sees_each_window_and_model_with_its_stop(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    jrun(cli, "limit", "second", "40%", "--period", "week")
    code, d = jrun(cli, "stops")
    assert code == 0
    first, second = d["accounts"][:2]
    assert first["label"] == "first" and [r.get("window") or r.get("model") for r in first["rows"]] == [
        "5h", "week", "fable",
    ]  # fmt: skip
    assert first["rows"][-1]["stop"] == 48 and first["rows"][-1]["used"] == 50.0
    assert next(r for r in second["rows"] if r.get("window") == "week")["stop"] == 40
    assert "rule" not in first and "source" not in first  # labels and numbers only


def test_settings_sees_the_default_stop_of_a_5_hour_window_without_its_own(cli, fake_switcher, ws):
    """ORCH-4848: no own limit and 92 % of its 5 hours used: starts go elsewhere from the built-in 90 %, so the row
    names it as the default. The week has no early stop, and an own stop hides the default."""
    fake_switcher.answer(switcher_data(first=(92.0, 50.0)))
    jrun(cli, "list")

    def rows():
        d = page.stops(usage_cli.gather(ws), ws)
        return {r["window"]: r for r in d["accounts"][0]["rows"] if "window" in r}

    five, week = rows()["5h"], rows()["week"]
    assert five["used"] == 92.0 and five["stop"] is None
    assert five["default_stop"] == switching.DEFAULT_EARLY["5h"] == 90.0
    assert week["stop"] is None and week["default_stop"] is None
    jrun(cli, "limit", "first", "95%", "--period", "5h", "--by", "human:owner")
    assert rows()["5h"]["stop"] == 95 and rows()["5h"]["default_stop"] == 90.0


def test_why_words_read_as_sentences():
    a = {"label": "HARBOR"}
    assert routing.why_words(["NORTHWIND: 5 hours 74% of 70%"], a) == (
        "NORTHWIND reached its 5-hour stop at 70% (74% used). HARBOR is next and had room."
    )
    assert routing.why_words(["NORTHWIND: week 66% of 70%, reached in under 10 min at this pace"], a) == (
        "NORTHWIND is close to its week stop at 70% (66% used). HARBOR is next and had room."
    )
    assert routing.why_words(["NORTHWIND: turned off in the account switcher"], a).startswith(
        "NORTHWIND: turned off in the account switcher. HARBOR is next"
    )


def test_a_credit_ask_is_no_helper_start_in_the_list(ws):
    a = {"id": "a_1", "label": "first", "type": "subscription"}
    at = datetime.now(UTC).replace(hour=1, minute=0, second=0, microsecond=0)
    picker.routed(ws, {"ticket": "t_1", "key": "DM1-1"}, a, "helpers", None, "w", at)
    data = json.loads((store.ensure(ws) / picker.STARTS).read_text())
    data["starts"]["ask:1"] = {**next(iter(data["starts"].values())), "state": "held", "ticket": None}
    (store.ensure(ws) / picker.STARTS).write_text(json.dumps(data))
    row = spread.build(
        ws, [{"id": "a_1", "label": "first", "type": "subscription", "rule": store.empty_rule()}]
    )["sources"][0]
    assert row["starts"] == 1 and row["helpers"] == 1 and row["today"][0]["ticket"] == "t_1"
