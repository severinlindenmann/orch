"""The pace of each subscription with the merge queue beside it (ORCH-5930), and both subscriptions at once while
behind that pace (ORCH-5933). Faked account switcher, fake clock."""

from datetime import timedelta

import pytest
from conftest import jrun, switcher_data
from orch import config, worklimits
from test_pace_order import T0, acc, iso, use
from test_route_start import _no_switch, per_start  # noqa: F401
from test_routing import req

from orch_usage import acts, evenpace, forecast, route, routing, store, switching


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    state = {"n": None, "reads": 0}

    def length(root):
        state["reads"] += 1
        return state["n"]

    monkeypatch.setattr(worklimits, "queue_length", length)
    return state


def worked(found_at, hours=10):
    """The loop's memory after a look every 30 minutes; found_at(hours ago) -> what the switcher said then."""
    memory = {}
    for half in range(hours * 2, -1, -1):
        forecast.track(memory, found_at(half / 2), T0 - timedelta(hours=half / 2))
    return memory


# ---------------------------------------------------------------- the pace line


def test_the_line_says_used_needed_real_and_what_will_lapse():
    memory = worked(lambda ago: [use("a", 40.0 - ago, 1), use("b", 60.0 - 3 * ago, 2)])
    a, b = evenpace.lines([acc("a", 1), acc("b", 2)], [use("a", 40.0, 1), use("b", 60.0, 2)], memory, T0)
    assert (a["used"], a["hours_left"], a["needed_per_hour"], a["real_per_hour"]) == (40.0, 24.0, 2.5, 1.0)
    assert a["will_lapse"] == pytest.approx(36.0) and a["measured"]
    assert b["real_per_hour"] == 3.0 and b["will_lapse"] == 0.0


def test_the_accounts_own_stop_counts_and_an_uncounted_day_uses_the_weeks_average():
    (a,) = evenpace.lines([acc("a", 1, week=80.0)], [use("a", 36.0, 1)], {}, T0)
    assert a["real_per_hour"] == 0.25 and not a["measured"]  # 36 % in the first 144 hours
    assert a["stop"] == 80.0 and a["will_lapse"] == pytest.approx(80 - 36 - 6)


def test_an_account_off_held_out_or_without_numbers_has_no_line():
    accounts = [acc("off", 1, on=False), acc("out", 2), acc("gone", 3), acc("over", 4)]
    found = [use("off", 1.0, 1), use("out", 1.0, 1, disabled=True), use("over", 1.0, -1)]
    assert evenpace.lines(accounts, found, {}, T0) == []


def test_the_command_shows_each_subscription_and_the_queue(cli, fake_switcher, ws, monkeypatch, no_queue):
    monkeypatch.setattr("orch_usage.cli._now", lambda: T0)
    fake_switcher.answer(switcher_data(back=iso(T0 + timedelta(hours=20))))
    jrun(cli, "list")
    no_queue["n"] = 34
    code, out, _ = cli("pace")
    assert code == 0
    assert "first: 80% of the week used, starts again in about 20 hours" in out
    assert "needs 1.0% per hour" in out and "will lapse" in out
    assert "Waiting to merge: 34 pull requests." in out
    data = jrun(cli, "pace")[1]
    assert [r["account"] for r in data["subscriptions"]] and data["waiting_to_merge"] == 34


@pytest.mark.parametrize("fraction", ["", ".352681"])
def test_the_command_reads_the_reset_time_as_the_switcher_gives_it(cli, fake_switcher, monkeypatch, fraction):
    """ORCH-6432: the switcher says +00:00, sometimes with fractions, not orch's Z form."""
    monkeypatch.setattr("orch_usage.cli._now", lambda: T0)
    back = T0 + timedelta(hours=20)
    fake_switcher.answer(switcher_data(back=back.strftime("%Y-%m-%dT%H:%M:%S") + fraction + "+00:00"))
    jrun(cli, "list")
    code, out, _ = cli("pace")
    assert code == 0
    assert "starts again in about 20 hours" in out
    assert {r["resets_at"] for r in jrun(cli, "pace")[1]["subscriptions"]} == {iso(back)}


# ---------------------------------------------------------------- the person is told


def _warn(ws, rows, memory, at=T0):
    warn = {}
    switching._note_lapses(ws, memory, rows, warn, at)
    memory["warnings"] = switching._episodes(memory.get("warnings"), warn, at)
    memory["last"] = {"at": switching._iso(at)}
    store.ensure(ws).mkdir(parents=True, exist_ok=True)
    switching._write(switching.memory_path(ws), memory)
    return [r for r in switching.warning_rows(ws, at) if r["kind"] == "usage:lapses"]


def _row(i, lapse, hours=12.0, measured=True):
    return {"id": f"a_{i}", "account": i, "will_lapse": lapse, "hours_left": hours, "measured": measured}


def test_the_person_is_told_once_when_an_account_will_lapse(ws, no_queue):
    no_queue["n"] = 34
    memory = {}
    (row,) = _warn(ws, [_row("a", 30.0)], memory)
    assert "a starts its week again in about 12 hours, and about 30% of it will lapse" in row["text"]
    assert "34 pull requests wait to merge" in row["text"]
    (again,) = _warn(ws, [_row("a", 12.0)], memory, T0 + timedelta(minutes=1))
    assert (
        again["id"] == row["id"] and no_queue["reads"] == 1
    )  # the same warning; the queue is not read again
    (more,) = _warn(ws, [_row("a", 30.0), _row("b", 40.0)], memory, T0 + timedelta(minutes=2))
    assert more["id"] != row["id"]  # another account: told anew, also after Got it
    assert acts.argv_for(ws, "seen", more["id"].removeprefix("usage:"), None)[:2] == ["seen", "lapses"]


def test_no_warning_early_for_little_or_before_the_pace_is_measured(ws, no_queue):
    rows = [_row("a", 90.0, hours=30.0), _row("b", 19.0), _row("c", 90.0, measured=False)]
    assert _warn(ws, rows, {}) == [] and no_queue["reads"] == 0


# ---------------------------------------------------------------- both at once


def _last(ws, **starts):
    return {k: iso(T0 - timedelta(minutes=m)) for k, m in starts.items()}


def _names(rows):
    return [a["label"] for a in rows]


def test_behind_pace_the_subscriptions_take_turns_and_the_rest_keeps_its_place(ws):
    credit = {**acc("credit", 2), "type": "api-key"}
    usable = [acc("a", 1), credit, acc("b", 3)]
    found = [use("a", 10.0, 2), use("b", 10.0, 2)]
    assert _names(evenpace.split(ws, usable, found, {}, T0)) == ["a", "credit", "b"]
    assert _names(evenpace.split(ws, usable, found, _last(ws, a=5), T0)) == ["b", "credit", "a"]
    assert _names(evenpace.split(ws, usable, found, _last(ws, a=90, b=60), T0)) == ["a", "credit", "b"]


@pytest.mark.parametrize("why", ["on pace", "no room", "order", "off", "limit off"])
def test_no_split(ws, why):
    usable = [acc("a", 1), acc("b", 2)]
    found = [use("a", 10.0, 2), use("b", 10.0, 2)]
    if why == "on pace":
        found[1] = use("b", 80.0, 5)  # 80 % in two days: well ahead
    if why == "no room":
        found[1] = use("b", 10.0, 2, short=95.0)
    if why == "order":
        usable[1]["rule"]["order"] = {"value": 2, "ends": iso(T0 + timedelta(days=1))}
    if why == "off":
        evenpace.set_on(ws, "human:owner", False)
    if why == "limit off":
        config.set_work_limit(ws, "findings_unstarted", "none")
    assert _names(evenpace.split(ws, usable, found, _last(ws, a=5), T0)) == ["a", "b"]


def test_starts_alternate_and_an_account_at_its_stop_is_left_out(cli, per_start, ws):  # noqa: F811
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    back = iso(now + timedelta(hours=60))
    per_start.answer(switcher_data(first=(5.0, 10.0), second=(5.0, 10.0), third=(5.0, 10.0), back=back))
    jrun(cli, "list")
    jrun(cli, "off", "TEAMCO")
    jrun(cli, "route", "start", "--by", "human:owner")
    ran = []
    for i in range(4):
        at = now + timedelta(minutes=i)
        ran.append(routing.decide(ws, req(ticket=f"t_aaaaa{i}"), at=at, switch=_no_switch)["account"])
    assert ran == ["first", "second", "first", "second"]
    assert len(route.last_starts(ws)) == 2
    jrun(cli, "limit", "second", "8%", "--period", "week")
    at = now + timedelta(minutes=5)
    assert routing.decide(ws, req(ticket="t_bbbbbb"), at=at, switch=_no_switch)["account"] == "first"
    at += timedelta(minutes=1)
    assert routing.decide(ws, req(ticket="t_cccccc"), at=at, switch=_no_switch)["account"] == "first"
