"""Order by pace (ORCH-4653): with the setting on, the subscription furthest behind its even pace toward its own
weekly reset is first, with no person moving it. Faked account switcher, fake clock."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data

from orch_usage import evenpace, store, switching
from orch_usage.readers import SubscriptionUse, Window

T0 = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)
ME = ("--by", "human:owner")


@pytest.fixture(autouse=True)
def never_the_real_switcher(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(tmp_path / "no-switcher-here"))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def acc(i, order, week=None, **more):
    limits = [{"value": week, "unit": "%", "period": "week"}] if week else []
    return {
        "id": f"a_{i}",
        "label": i,
        "type": "subscription",
        "on": True,
        "order": order,
        "source": {"key": i},
        "rule": {**store.empty_rule(), "limits": limits},
        **more,
    }


def use(i, week, days_left, short=10.0, **more):
    windows = {
        "5h": Window(pct=short, resets_at=iso(T0 + timedelta(hours=2)), lasts_to_reset=None),
        "week": Window(pct=week, resets_at=iso(T0 + timedelta(days=days_left)), lasts_to_reset=None),
    }
    base = {"key": i, "label": i, "slot": 1, "active": False, "windows": windows, "models": {}}
    return SubscriptionUse(**{**base, "fetched_at": None, "status": "ok", "disabled": False, **more})


def order_after(accounts, found):
    rows = []
    moved = evenpace.reorder(accounts, found, rows, T0)
    assert moved == bool(rows)
    assert sorted(a["order"] for a in accounts) == list(range(1, len(accounts) + 1))
    return [a["label"] for a in sorted(accounts, key=lambda a: a["order"])], rows


def test_pace_counts_to_each_accounts_own_reset_and_limit():
    half = T0  # 3.5 days left: half of the week is over
    assert evenpace.ratio(acc("a", 1), use("a", 50.0, 3.5), half) == pytest.approx(1.0)
    assert evenpace.ratio(acc("a", 1, week=80.0), use("a", 40.0, 3.5), half) == pytest.approx(1.0)
    assert evenpace.ratio(acc("a", 1), use("a", 50.0, 0.7), half) == pytest.approx(50 / 90)
    assert evenpace.ratio(acc("a", 1), use("a", 1.0, 7), half) == pytest.approx(
        1.0
    )  # just reset: no huge number


def test_right_after_a_reset_a_small_limit_counts_like_a_big_one():
    assert evenpace.ratio(acc("a", 1, week=10.0), use("a", 0.1, 7), T0) == pytest.approx(1.0)


def test_the_account_furthest_behind_goes_first_not_the_one_used_least():
    # b used more of its week than a, but its week is nearly over: it is the one behind
    names, rows = order_after([acc("a", 1), acc("b", 2)], [use("a", 40.0, 5), use("b", 60.0, 0.7)])
    assert names == ["b", "a"]
    assert rows[0]["who"] == "usage" and (rows[0]["before"], rows[0]["after"]) == (2, 1)
    assert rows[0]["why"] == "b used 67% of its even pace to its weekly reset, a 140%"


def test_a_small_difference_keeps_the_order():
    assert order_after([acc("a", 1), acc("b", 2)], [use("a", 50.0, 3.5), use("b", 43.0, 3.5)])[0] == [
        "a",
        "b",
    ]
    assert order_after([acc("a", 1), acc("b", 2)], [use("a", 50.0, 3.5), use("b", 42.0, 3.5)])[0] == [
        "b",
        "a",
    ]


@pytest.mark.parametrize("short,first", [(84.0, "b"), (85.0, "a"), (99.0, "a")])
def test_an_account_with_its_5_hours_nearly_full_is_not_moved_up(short, first):
    found = [use("a", 60.0, 3.5), use("b", 10.0, 3.5, short=short)]
    assert order_after([acc("a", 1), acc("b", 2)], found)[0][0] == first


def test_an_account_at_its_weekly_limit_is_not_moved_up():
    found = [use("a", 95.0, 3.5), use("b", 30.0, 3.5)]
    assert order_after([acc("a", 1), acc("b", 2, week=30.0)], found)[0] == ["a", "b"]


def test_a_first_account_without_room_gives_its_place_up_also_for_a_small_difference():
    found = [use("a", 50.0, 3.5, short=90.0), use("b", 52.0, 3.5)]
    names, rows = order_after([acc("a", 1), acc("b", 2)], found)
    assert names == ["b", "a"] and rows[0]["why"].endswith("and it has no room now")


@pytest.mark.parametrize(
    "first",
    [
        use("a", None, 3.5),  # unknown
        use("a", 90.0, -0.1),  # past its reset: the old week's number
        use("a", 90.0, 3.5, fetched_at=iso(T0 - timedelta(hours=2))),  # read long ago
    ],
)
def test_numbers_that_say_nothing_keep_the_order(first):
    assert order_after([acc("a", 1), acc("b", 2)], [first, use("b", 1.0, 3.5)])[0] == ["a", "b"]
    # and such an account is never moved up either
    b_first = [acc("b", 1), acc("a", 2)]
    assert order_after(b_first, [first, use("b", 99.0, 3.5)])[0] == ["b", "a"]


def test_other_kinds_and_accounts_that_are_off_keep_their_places():
    key = {**acc("key", 1), "type": "api-key"}
    accounts = [key, acc("a", 2), acc("off", 3, on=False), acc("b", 4)]
    found = [use("a", 90.0, 3.5), use("off", 0.0, 3.5), use("b", 10.0, 3.5)]
    assert order_after(accounts, found)[0] == ["key", "b", "off", "a"]


def test_an_api_key_between_two_subscriptions_keeps_its_place():
    key = {**acc("key", 2), "type": "api-key"}
    key["rule"].update(order=2, ends="2026-11-20T00:00:00Z")
    found = [use("a", 90.0, 3.5), use("c", 50.0, 3.5), use("b", 10.0, 3.5)]
    assert order_after([acc("a", 1), key, acc("c", 3), acc("b", 4)], found)[0] == ["b", "key", "a", "c"]


def test_a_place_a_person_set_until_a_date_wins():
    a = acc("a", 1)
    a["rule"].update(order=1, ends="2026-11-20T00:00:00Z")
    assert order_after([a, acc("b", 2)], [use("a", 90.0, 3.5), use("b", 1.0, 3.5)])[0] == ["a", "b"]


# ---------------------------------------------------------------- the loop and the command


def labels(ws):
    return [a["label"] for a in store.load(ws)["accounts"]]


def ahead_and_behind(tmp_path):
    """first is far ahead of its pace; TEAMCO's week ends in a day with little used. Nobody is near a limit."""
    data = switcher_data(first=(20.0, 80.0), second=(20.0, 70.0), third=(20.0, 50.0))
    for x, left in zip(data["accounts"], (4, 3, 1), strict=True):
        x["usage"]["sevenDay"]["resetsAt"] = iso(T0 + timedelta(days=left))
    (tmp_path / "switcher.json").write_text(json.dumps(data), encoding="utf-8")


def test_off_until_a_person_turns_it_on(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    assert jrun(cli, "pace")[1]["pace_order"] is False
    switching.look(ws, T0)
    assert labels(ws)[0] == "first"
    code, _, err = cli("pace", "on", "--by", "agent:claude")
    assert code == 2 and "Only a person" in err and evenpace.is_on(ws) is False


def test_with_the_setting_on_the_loop_puts_it_first_and_switches_to_it(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    jrun(cli, "switching", "on", *ME)
    assert switching.look(ws, T0)["did"] == "stay"
    code, d = jrun(cli, "pace", "on", *ME)
    assert code == 0 and d["pace_order"] is True and d["changed"] is True
    assert jrun(cli, "pace", "on", *ME)[1]["changed"] is False
    assert switching.switching_on(ws) is True  # the other setting in the same file stays

    r = switching.look(ws, T0 + timedelta(seconds=30))
    assert labels(ws)[0] == "TEAMCO" and r["did"] == "switched" and switcher.active() == 3
    for s in (60, 90):  # it settles: one move, one line in the history
        assert switching.look(ws, T0 + timedelta(seconds=s))["did"] == "stay"
    moves = [h for h in store.history(ws) if h["what"].endswith("by pace")]
    assert len(moves) == 1 and moves[0]["who"] == "usage" and moves[0]["label"] == "TEAMCO"
    assert "of its even pace to its weekly reset" in cli("history")[1]

    jrun(cli, "switching", "off", *ME)
    assert evenpace.is_on(ws) is True  # and the other way round
    jrun(cli, "switching", "on", *ME)
    jrun(cli, "pace", "off", *ME)
    jrun(cli, "order", "first", "1", *ME)
    switching.look(ws, T0 + timedelta(seconds=120))
    assert labels(ws)[0] == "first"  # off: a person's order stays


def test_it_also_orders_while_switching_is_off(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    jrun(cli, "pace", "on", *ME)
    r = switching.look(ws, T0)
    assert labels(ws)[0] == "TEAMCO" and r["did"] == "would switch" and switcher.changes() == []
