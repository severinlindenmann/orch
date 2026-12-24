"""Bugs found by reading the usage add-on; each test fails on develop before its fix."""

import json
from datetime import UTC, datetime, timedelta

from conftest import jrun
from test_route_start import _fable_past_main_stop, _no_switch, per_start  # noqa: F401
from test_routing import req

from orch_usage import picker, route, routing, store


def test_a_start_in_flight_keeps_the_list_of_helper_starts_readable(cli, per_start, ws):  # noqa: F811
    """route.note_start and picker both kept their own data in starts.json: the first start on the per-start
    route replaced the picker's file with a list, so Started today lost the start and `orch usage pick` refused
    ("damaged") from then on."""
    _fable_past_main_stop(cli, per_start)
    soon = datetime.now(UTC) + timedelta(minutes=1)
    ans = routing.decide(ws, req(model="fable", ticket="t_aaaaaa"), at=soon, switch=_no_switch)
    assert ans["account"] == "second"
    starts = picker._load(ws)  # Refused on develop: "Usage's list of helper starts is damaged"
    assert [e["label"] for e in starts.values() if e["state"] == "routed"] == ["second"]
    assert len(route.recent(ws, soon)) == 1  # and the start in flight still counts
    routing.decide(ws, req(model="fable", ticket="t_bbbbbb"), at=soon, switch=_no_switch)
    assert len(route.recent(ws, soon)) == 2
    assert len(picker._load(ws)) == 2


def test_a_starts_file_the_route_already_replaced_is_made_whole_again(ws):
    """A computer that ran the per-start route before this fix holds the route's list in starts.json: read as
    no starts (it never held money), and the next start writes the picker's own file again."""
    p = store.ensure(ws) / picker.STARTS
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"starts": [{"key": "c_0123456789abcdef", "at": "2026-12-22T10:00:00Z"}]}))
    assert picker._load(ws) == {}
    a = {"id": "a_abc123", "label": "first", "type": "subscription"}
    picker.routed(ws, {"ticket": "t_aaaaaa"}, a, "helpers", "opus", "First in your order, and it had room.")
    assert [e["label"] for e in picker._load(ws).values()] == ["first"]
    p.write_text(json.dumps({"starts": "broken"}))  # anything else is still refused, never overwritten
    try:
        picker._load(ws)
    except store.Refused as e:
        assert "damaged" in str(e)
    else:
        raise AssertionError("a damaged starts file was read")


def test_a_removed_credit_never_holds_a_kind_of_work_back(cli, ws, no_switcher):
    """asking.py: a removed credit only refuses a caller that spends on credits (--provider or --name). A subagent
    asking for a kind of work skips it; on develop the removed credit (still `on`) refused the whole kind."""
    from orch_usage import asking

    jrun(cli, "add", "Review credit", "--provider", "openai", "--name", "main", "--for", "reviews")
    jrun(cli, "remove", "Review credit")
    assert asking.ask(ws, "reviews") == {"go": True}
    assert routing.held(ws) == {}  # and no "No room for Reviews" on Home
    ans = asking.ask(ws, "reviews", name="main")  # the caller that spends on it is still refused
    assert ans["go"] is False and "was removed" in ans["why"]


def test_history_of_one_account_reaches_past_the_newest_lines_of_the_others(cli, ws, no_switcher):
    """`orch usage history --account X` cut the newest 200 lines of every account first, then kept X's: an
    account's own changes vanished behind the loop's lines of the others."""
    jrun(cli, "add", "Quiet", "--provider", "openai", "--name", "quiet", "--limit", "$10")
    jrun(cli, "add", "Busy", "--provider", "openai", "--name", "busy")
    busy = store.find(store.load(ws)["accounts"], "Busy")
    store._append_history(ws, [store._line("usage", f"look {i}", busy, None, None) for i in range(250)])
    _, out = jrun(cli, "history", "--account", "Quiet")
    assert [r["what"] for r in out["history"]] == ["account added"]


def _until_limit(ws):
    (a,) = [x for x in store.load(ws)["accounts"] if x["label"] == "Credit"]
    return next(lim for lim in a["rule"]["limits"] if lim["period"] == "until")


def test_a_new_number_keeps_what_a_limit_until_a_date_counted_so_far(cli, ws, no_switcher):
    """A limit until a date counts the spend since it was set (`since`). A new number for it started the count
    again from now (the spend so far was forgotten), and without --until it was refused although the date is
    known."""
    day = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%d")
    jrun(cli, "add", "Credit", "--provider", "openai", "--name", "main")
    jrun(cli, "limit", "Credit", "$100", "--period", "until", "--until", day)
    with store.change(ws) as (accounts, _):  # set two days ago
        lim = next(x for x in accounts[0]["rule"]["limits"] if x["period"] == "until")
        lim["since"] = "2026-01-02T03:04:05Z"
    before = _until_limit(ws)
    code, out = jrun(cli, "limit", "Credit", "$120", "--period", "until", "--until", day)
    assert code == 0, out
    assert _until_limit(ws) == {**before, "value": 120}
    code, out = jrun(cli, "limit", "Credit", "$150")  # its one limit: the date it counts until is known
    assert code == 0, out
    assert _until_limit(ws) == {**before, "value": 150}


def test_a_month_limit_changed_to_until_a_date_counts_from_now(cli, ws, no_switcher):
    """`since` of a monthly limit is the day its month starts again (any day, also long ago); of a limit until a
    date it is when the count began. Changing the period kept the month's day, so the new limit counted every
    spend since that old day at once."""
    day = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%d")
    jrun(
        cli,
        "add",
        "Credit",
        "--provider",
        "openai",
        "--name",
        "main",
        "--limit",
        "$100",
        "--resets",
        "2026-01-17",
    )
    start = store.now()
    code, out = jrun(cli, "period", "Credit", "until", "--until", day)
    assert code == 0, out
    assert _until_limit(ws)["since"] >= start
    code, out = jrun(cli, "period", "Credit", "week")
    assert code == 0, out
    (a,) = store.load(ws)["accounts"]
    assert a["rule"]["limits"] == [{"value": 100, "unit": "$", "period": "week"}]  # no stale day left behind


def test_a_together_limit_usage_cannot_read_is_written_back_untouched(cli, ws, no_switcher):
    """store.load: "a bad file or row is counted, never rewritten". That held for accounts, not for the limits
    over all accounts of a provider: one a person mistyped by hand was dropped by the next change of anything."""
    jrun(cli, "add", "Credit", "--provider", "openai", "--name", "main", "--shared")
    jrun(cli, "together", "openai", "$50")
    p = store.usage_dir(ws) / "accounts.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    typo = {
        "provider": "anthropic",
        "limit": {"value": "100", "unit": "$", "period": "month"},
    }  # "100": a string
    doc["together"].append(typo)
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert store.load(ws)["unreadable"] == 1
    jrun(cli, "off", "Credit")
    after = json.loads(p.read_text(encoding="utf-8"))
    assert typo in after["together"] and len(after["together"]) == 2
