"""ORCH-4911: with one account per helper (`[usage] route = start`) the Usage page says so and where the next helper
starts, warns about no full account while another one takes the work, and has no switch that does nothing."""

import pytest
from conftest import jrun, switcher_data
from test_route_start import per_start  # noqa: F401  the switcher that can run one helper alone
from test_routing import req

from orch_usage import cli as usage_cli
from orch_usage import page, routing, store, switching

SWITCHER_FULL = {"first": (100.0, 44.0), "second": (42.0, 61.0), "third": (5.0, 20.0)}
BACK = "2099-01-01T12:00:00+00:00"  # the windows are still running


@pytest.fixture
def full_login(cli, per_start, ws):  # noqa: F811
    """The login account (first) is full; second and TEAMCO have room; helpers start one by one."""
    per_start.answer(switcher_data(**SWITCHER_FULL, back=BACK))
    assert jrun(cli, "list")[0] == 0
    assert jrun(cli, "route", "start", "--by", "human:owner")[0] == 0
    assert jrun(cli, "switching", "on", "--by", "human:owner")[0] == 0
    return per_start


def _page(ws):
    return page.build(usage_cli.gather(ws), ws)


def _id(ws, label):
    return next(a["id"] for a in store.load(ws)["accounts"] if a["label"] == label)


def test_the_top_line_names_the_way_and_where_the_next_helper_starts(full_login, ws):
    m = _page(ws)
    assert m["per_start"] is True
    assert m["starts"] == {"account": _id(ws, "second"), "until": None}
    st = m["status"]
    assert st["text"] == "One account per helper · the next helper starts on second · 39% left this week"
    assert (st["head"], st["account"], st["tone"], st["resets_at"]) == (
        "One account per helper",
        "second",
        "ok",
        None,
    )


def test_the_page_names_the_account_a_real_start_gets(full_login, ws):
    said = _page(ws)["status"]["account"]
    ans = routing.decide(ws, req(), switch=lambda slot: pytest.fail("switched the login"))
    assert ans["account"] == said == "second"


def test_looking_at_the_page_writes_no_start_no_wait_and_no_setting(cli, per_start, ws):  # noqa: F811
    per_start.answer(switcher_data(first=(100.0, 1.0), second=(100.0, 1.0), third=(100.0, 1.0)))
    jrun(cli, "list")
    config = ws / ".orch" / "config.toml"
    before = config.read_text(encoding="utf-8") if config.exists() else None
    assert _page(ws)["per_start"] is False  # no setting written yet: the page does not write it either
    assert (config.read_text(encoding="utf-8") if config.exists() else None) == before
    jrun(cli, "route", "start", "--by", "human:owner")
    _page(ws)
    assert routing.held(ws) == {}
    assert not (store.usage_dir(ws) / "starts.json").exists()


def test_no_full_account_warning_while_another_account_takes_the_work(full_login, ws):
    switching.look(ws, switch=lambda slot: pytest.fail("switched the login"))
    m = _page(ws)
    assert m["near"] is None and m["near_fix"] is None
    assert m["box"] is None and m["flapping"] is None and m["warnings"] == []


def test_the_last_account_with_room_is_still_worth_a_warning(full_login, ws):
    full_login.answer(switcher_data(first=(100.0, 44.0), second=(42.0, 95.0), third=(100.0, 20.0), back=BACK))
    m = _page(ws)
    assert m["status"]["account"] == "second" and m["status"]["tone"] == "attn"
    assert m["near"].startswith("second is at 95% of its weekly limit")


def test_every_account_full_says_when_there_is_room_again(full_login, ws):
    full_login.answer(switcher_data(first=(100.0, 44.0), second=(100.0, 61.0), third=(100.0, 20.0)))
    m = _page(ws)
    assert m["box"]["title"] == "All 3 accounts are full" and m["starts"]["account"] is None
    assert m["box"]["until"] == m["starts"]["until"] and m["status"] is None  # the box says it (ORCH-4912)
    assert m["way"] == "One account per helper"
    assert m["starts"]["until"].startswith("2026-11-16T19:")


def test_an_account_for_other_work_is_not_where_the_next_helper_starts(cli, full_login, ws):
    jrun(cli, "for", "second", "code", "--by", "human:owner")
    assert _page(ws)["status"]["account"] == "TEAMCO"
    assert routing.decide(ws, req())["account"] == "TEAMCO"


def _gateway_first(ws, monkeypatch, ok):
    """An account that is a model gateway comes first; its last check answered (ok) or not."""
    from orch_usage import gateway

    real = routing._usable

    def usable(*args):
        rows, policy, only = real(*args)
        return (
            [{**rows[0], "id": "a_gw", "type": "api-key", "gateway": {"keyname": "x"}}, *rows],
            policy,
            only,
        )

    monkeypatch.setattr(routing, "_usable", usable)
    monkeypatch.setattr(gateway, "last_checks", lambda root: {"a_gw": {"ok": ok}})


def test_a_gateway_that_failed_its_check_leaves_the_next_account_open(full_login, ws, monkeypatch):
    _gateway_first(ws, monkeypatch, ok=False)
    assert _page(ws)["starts"] == {"account": None, "until": None}  # the start asks it again, and may wait
    (ws / ".orch" / "config.toml").write_text(
        '[usage]\nroute = "start"\ngateway_policy = "fallback"\n', encoding="utf-8"
    )
    assert _page(ws)["status"]["account"] == "second"  # fallback: the next account takes the start


def test_an_account_whose_use_is_not_read_counts_as_room(full_login, ws):
    data = switcher_data(first=(100.0, 44.0), second=(42.0, 95.0), third=(5.0, 20.0))
    data["accounts"].pop()  # TEAMCO is no longer reported
    full_login.answer(data)
    m = _page(ws)
    assert m["status"]["account"] == "second" and m["near"] is None and m["status"]["tone"] == "ok"


def test_use_that_cannot_be_read_names_no_account(full_login, ws):
    full_login.answer("not json")
    m = _page(ws)
    assert m["starts"] == {"account": None, "until": None} and m["box"]["kind"] == "unread"
    assert m["status"]["text"] == "One account per helper · each helper starts on the first account with room"


def test_the_history_does_not_say_that_accounts_are_switched(cli, full_login, ws):
    from orch_usage import computer

    assert computer._switching_on(ws) is False  # switching is on, but helpers start one by one
    jrun(cli, "route", "switch", "--by", "human:owner")
    assert computer._switching_on(ws) is True


def test_the_login_switching_way_keeps_its_line_and_switch(cli, full_login, ws):
    jrun(cli, "route", "switch", "--by", "human:owner")
    m = _page(ws)
    assert m["per_start"] is False and m["starts"] is None
    assert m["status"]["text"].startswith("first in use")
    assert m["near"] is None  # switching moves the work to second (ORCH-4918)
    jrun(cli, "switching", "off", "--by", "human:owner")
    m = _page(ws)
    assert m["near"].startswith("first is at 100% of its 5-hour limit. Fix: turn switching on")
    assert m["box"]["kind"] == "switch-off"


def test_a_switcher_that_cannot_run_one_helper_alone_keeps_the_switch(cli, fake_switcher, ws):
    jrun(cli, "list")
    jrun(
        cli, "route", "start", "--by", "human:owner"
    )  # set, but not possible here: helpers start as with switch
    assert _page(ws)["per_start"] is False
