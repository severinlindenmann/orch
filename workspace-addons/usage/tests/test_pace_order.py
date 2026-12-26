"""Order by pace (ORCH-4653, ORCH-4831): the subscription that loses more at its own weekly reset is first, with no
person moving it, until a person turns that off. Faked account switcher, fake clock."""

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


def test_what_is_lost_counts_to_each_accounts_own_reset_and_limit():
    assert evenpace.loses(acc("a", 1), use("a", 20.0, 26 / 24), T0) == pytest.approx(80 / 26)
    assert evenpace.loses(acc("a", 1, week=80.0), use("a", 40.0, 1), T0) == pytest.approx(40 / 24)
    assert evenpace.loses(acc("a", 1, week=30.0), use("a", 35.0, 1), T0) == 0.0
    # over its limit: nothing to lose; one minute before the reset: no huge number
    assert evenpace.loses(acc("a", 1), use("a", 98.0, 1 / 1440), T0) == pytest.approx(2.0)


def test_22_december_the_one_that_loses_more_goes_first():
    accounts = [acc("later", 1), acc("sooner", 2)]
    found = [use("later", 27.0, 40 / 24, short=58.0), use("sooner", 20.0, 26 / 24)]
    names, rows = order_after(accounts, found)
    assert names == ["sooner", "later"]
    assert rows[0]["who"] == "usage" and (rows[0]["before"], rows[0]["after"]) == (2, 1)
    assert rows[0]["why"] == "sooner loses 3.1% per hour left to its weekly reset, later 1.8%"


def test_a_small_difference_keeps_the_order():
    # the same reset for both: 40 % unused against 49 % is under 1.25 times, against 50 % is not
    a = use("a", 60.0, 3.5)
    assert order_after([acc("a", 1), acc("b", 2)], [a, use("b", 51.0, 3.5)])[0] == ["a", "b"]
    assert order_after([acc("a", 1), acc("b", 2)], [a, use("b", 50.0, 3.5)])[0] == ["b", "a"]


def test_hours_of_work_do_not_move_the_order_back_and_forth():
    """The first account is used 2 % an hour, looked at every 5 minutes, until the first reset of the two."""
    accounts, week = [acc("later", 1), acc("sooner", 2)], {"later": 27.0, "sooner": 20.0}
    ends = {"later": 40.0, "sooner": 26.0}
    moves = []
    for step in range(26 * 12):
        gone = step / 12
        found = [use(n, float(int(week[n])), (ends[n] - gone) / 24) for n in week]  # whole percents, as read
        rows = []
        if evenpace.reorder(accounts, found, rows, T0):
            moves.append(gone)
        first = min(accounts, key=lambda a: a["order"])["label"]
        week[first] += 2.0 / 12
    assert moves == [0.0]


def test_two_alike_accounts_take_turns_in_long_stretches():
    accounts, week, moves = [acc("a", 1), acc("b", 2)], {"a": 20.0, "b": 20.0}, []
    for step in range(30 * 12):  # 30 hours at 2 % an hour, both reset in 48 hours
        found = [use(n, float(int(week[n])), (48 - step / 12) / 24) for n in week]
        if evenpace.reorder(accounts, found, [], T0):
            moves.append(step / 12)
        week[min(accounts, key=lambda a: a["order"])["label"]] += 2.0 / 12
    assert len(moves) <= 3 and all(b - a > 5 for a, b in zip([0.0, *moves], moves, strict=False))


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
    """first loses little at its reset; TEAMCO's week ends in a day with half unused. Nobody is near a limit."""
    data = switcher_data(first=(20.0, 80.0), second=(20.0, 70.0), third=(20.0, 50.0))
    for x, left in zip(data["accounts"], (4, 3, 1), strict=True):
        x["usage"]["sevenDay"]["resetsAt"] = iso(T0 + timedelta(days=left))
    (tmp_path / "switcher.json").write_text(json.dumps(data), encoding="utf-8")


def test_on_by_itself_until_a_person_turns_it_off(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    assert jrun(cli, "pace")[1]["pace_order"] is True
    code, _, err = cli("pace", "off", "--by", "agent:claude")
    assert code == 2 and "Only a person" in err and evenpace.is_on(ws) is True
    switching.look(ws, T0)
    assert labels(ws)[0] == "TEAMCO"
    d = jrun(cli, "order", "first", "1", *ME)[1]
    assert "orch usage pace off" in d["next"]  # else the next look moves it back and nobody knows why
    jrun(cli, "pace", "off", *ME)
    assert "pace off" not in jrun(cli, "order", "first", "2", *ME)[1]["next"]
    jrun(cli, "order", "first", "1", *ME)
    switching.look(ws, T0 + timedelta(seconds=30))
    assert labels(ws)[0] == "first"  # a person's order stays


def test_with_the_setting_on_the_loop_puts_it_first_and_switches_to_it(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    jrun(cli, "pace", "off", *ME)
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
    assert "per hour left to its weekly reset" in cli("history")[1]

    jrun(cli, "switching", "off", *ME)
    assert evenpace.is_on(ws) is True  # and the other way round
    jrun(cli, "switching", "on", *ME)
    jrun(cli, "pace", "off", *ME)
    jrun(cli, "order", "first", "1", *ME)
    switching.look(ws, T0 + timedelta(seconds=120))
    assert labels(ws)[0] == "first"  # off: a person's order stays


def test_it_also_orders_while_switching_is_off(cli, switcher, ws, tmp_path):
    ahead_and_behind(tmp_path)
    r = switching.look(ws, T0)
    assert labels(ws)[0] == "TEAMCO" and r["did"] == "would switch" and switcher.changes() == []


def test_the_managers_task_finds_the_move_and_makes_it_after_a_yes(cli, switcher, ws, tmp_path, monkeypatch):
    """ORCH-4698: `orch usage manager look | first <account>`; nothing moves before the yes."""
    from orch_usage import cli as command

    monkeypatch.setattr(command, "_now", lambda: T0)
    ahead_and_behind(tmp_path)
    jrun(cli, "pace", "off", *ME)
    switching.look(ws, T0)  # Usage knows the accounts by now
    (f,) = json.loads(cli("manager", "look")[1])["found"]
    assert f["line"].startswith("Use TEAMCO first: ") and labels(ws)[0] == "first"
    assert "Only a person" in cli("manager", "first", f["key"], "--by", "agent:claude")[2]
    code, _, err = cli("manager", "first", "acc_other", *ME)
    assert code == 2 and "right already" in err and labels(ws)[0] == "first"
    code, out, _ = cli("manager", "first", f["key"], *ME)
    assert code == 0 and out.strip() == "TEAMCO is used first now" and labels(ws)[0] == "TEAMCO"
    assert json.loads(cli("manager", "look")[1])["found"] == []


def test_a_move_by_itself_goes_on_the_managers_record(switcher, ws, tmp_path, monkeypatch):
    from orch import managerparts

    said = []
    monkeypatch.setattr(managerparts, "did", lambda root, task, text, **k: said.append((task, text)))
    ahead_and_behind(tmp_path)
    switching.look(ws, T0)
    switching.look(ws, T0 + timedelta(seconds=30))
    assert said == [("usage-pace", "TEAMCO is used first now")]
