"""ORCH-4784: an account whose helper just stopped on its limit is passed over until its time, whatever its
numbers say; and budget.json says whose numbers it holds."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data
from test_route_start import _no_switch, per_start  # noqa: F401  (fixture)
from test_routing import _tool_account, req

from orch_usage import asking, routing, store, switching


@pytest.fixture
def soon():
    return store.utc_text(datetime.now(UTC) + timedelta(hours=2))


def _empty(until, agent, account=None):
    return [{"agent": agent, "account": account, "until": until}]


BOTH = {"agents": ("main-tool", "tool-x"), "providers": {"main-tool": "anthropic"}}


def _rooms(cli, sw):
    sw.answer(switcher_data(first=(10.0, 20.0), second=(5.0, 10.0), third=(5.0, 10.0)))
    jrun(cli, "list")


def _tool_first(ws):
    _tool_account(ws, kinds=())
    p = store.usage_dir(ws) / "accounts.json"
    data = json.loads(p.read_text())
    data["accounts"].insert(0, data["accounts"].pop())
    p.write_text(json.dumps(data))


def test_a_tool_that_said_it_is_empty_is_passed_over_until_its_time(cli, fake_switcher, ws, soon):
    """ORCH-4685: Codex stood first and was picked seven times although it had said it was empty."""
    _rooms(cli, fake_switcher)
    _tool_first(ws)
    assert routing.decide(ws, req(**BOTH))["agent"] == "tool-x"
    ans = routing.decide(ws, req(empty=_empty(soon, "tool-x"), **BOTH))
    assert ans["go"] is True and ans["account"] == "first" and "agent" not in ans
    past = store.utc_text(datetime.now(UTC) - timedelta(minutes=1))
    assert routing.decide(ws, req(empty=_empty(past, "tool-x"), **BOTH))["agent"] == "tool-x"


def test_a_subscription_that_said_it_is_empty_gives_the_start_to_the_next(cli, per_start, ws, soon):  # noqa: F811
    _rooms(cli, per_start)
    jrun(cli, "route", "start", "--by", "human:owner")
    ans = routing.decide(ws, req(empty=_empty(soon, "main-tool"), **BOTH), switch=_no_switch)
    assert ans["account"] == "second" and ans["subscriptions"][0]["account"] == "second"
    both = _empty(soon, "main-tool") + _empty(soon, "main-tool", "second")
    assert routing.decide(ws, req(empty=both, **BOTH), switch=_no_switch)["account"] == "TEAMCO"
    # another tool's own login says nothing about the subscriptions
    ans = routing.decide(ws, req(empty=_empty(soon, "tool-x"), **BOTH), switch=_no_switch)
    assert ans["account"] == "first"


def test_with_switching_off_the_start_goes_to_an_account_it_can_really_use(cli, fake_switcher, ws, soon):
    """second has room, but the computer stays signed in to the used-up first: only the other tool can run."""
    _rooms(cli, fake_switcher)
    jrun(cli, "route", "switch", "--by", "human:owner")
    jrun(cli, "switching", "off")
    _tool_account(ws, kinds=())
    ans = routing.decide(ws, req(empty=_empty(soon, "main-tool"), **BOTH), switch=_no_switch)
    assert ans["go"] is True and ans["agent"] == "tool-x"


def test_every_account_empty_waits_for_the_first_time_given(cli, fake_switcher, ws, soon):
    _rooms(cli, fake_switcher)
    jrun(cli, "off", "second")
    jrun(cli, "off", "TEAMCO")
    _tool_account(ws, kinds=())
    later = store.utc_text(datetime.now(UTC) + timedelta(days=2))
    ans = routing.decide(ws, req(empty=_empty(later, "main-tool") + _empty(soon, "tool-x"), **BOTH))
    assert ans["go"] is False and ans["until"] == soon
    assert "said it is used up" in ans["why"]


def test_ask_passes_over_a_used_up_account_too(cli, fake_switcher, ws, soon, monkeypatch):
    _rooms(cli, fake_switcher)
    assert asking.ask(ws, "helpers")["account"] == "first"
    said = (_empty(soon, "main-tool"), {"main-tool": "anthropic"})
    monkeypatch.setattr(routing, "empty_now", lambda root, at: said)
    assert asking.ask(ws, "helpers")["account"] == "second"


def test_budget_says_whose_numbers_it_holds_and_names_the_credits(cli, fake_switcher, ws):
    _rooms(cli, fake_switcher)
    _tool_account(ws, kinds=())
    switching.look(ws)
    doc = json.loads(switching.budget_path(ws).read_text())
    row = doc["accounts"][0]
    assert row["account"] == "first" and row["provider"] == "anthropic" and row["active"] is True
    assert datetime.fromisoformat(row["read_at"]) <= datetime.now(UTC)
    assert doc["more"] == [{"account": "Second tool"}] and "tools" not in doc  # not shown here
