"""ORCH-4396: each helper starts on a subscription with room by itself; the computer's login stays.

`[usage] route = start`: the before-start answer names the subscriptions with room in the person's order (label,
the switcher's number, the stable key) and Usage never switches, neither before a start nor in its loop, so every
running session keeps its account. `switch` keeps the old way. A workspace that used Usage before keeps `switch`
(written once); a new one gets `start`, used only while the switcher can run one helper alone.
"""

import io
import json
import sys
import textwrap
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data
from test_model_stops import with_models
from test_routing import req

from orch_usage import computer, picker, route, routing, spread, store, switching
from orch_usage.readers import cswap

HELP_WITH = "usage: cswap run [-h] [--share-history | --no-share-history] [--require-session] [NUM|EMAIL]\n"


def _no_switch(slot):
    pytest.fail(f"switched the computer's login to {slot}")


@pytest.fixture
def per_start(fake_switcher):
    """The fake switcher, also answering `run --help` with the require-session option (a switcher that can run
    one helper alone)."""
    calls = fake_switcher.path.parent.parent / "switcher-calls.txt"
    answer = fake_switcher.path.parent.parent / "switcher.json"
    fake_switcher.path.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import sys
            open({str(calls)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
            if sys.argv[1:] == ["list", "--json"]:
                sys.stdout.write(open({str(answer)!r}).read())
                sys.exit(0)
            if sys.argv[1:] == ["run", "--help"]:
                sys.stdout.write({HELP_WITH!r})
                sys.exit(0)
            sys.exit(3)
            """),
        encoding="utf-8",
    )
    return fake_switcher


def _fable_past_main_stop(cli, sw, first_fable=50.0, second_fable=10.0, third=False):
    """first (in use) is past its Fable stop; second (and TEAMCO when `third`) has room."""
    data = with_models(
        switcher_data(first=(10.0, 20.0), second=(5.0, 10.0), third=(5.0, 10.0)), first=first_fable
    )
    data = with_models(data, second=second_fable)
    sw.answer(data)
    jrun(cli, "list")
    if not third:
        jrun(cli, "off", "TEAMCO")
    jrun(cli, "limit", "first", "48%", "--model", "fable")
    jrun(cli, "limit", "second", "50%", "--model", "fable")
    jrun(cli, "switching", "on")
    jrun(cli, "route", "start", "--by", "human:owner")


def test_a_start_past_the_main_stop_runs_on_the_next_account_without_a_switch(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    ans = routing.decide(ws, req(model="fable"), switch=_no_switch)
    assert ans["go"] is True and ans["account"] == "second"
    assert ans["subscriptions"] == [
        {"account": "second", "slot": 2, "key": cswap.key_of("second@example.test")}
    ]
    assert ans["say"] == "Runs on second for Helpers; the computer's login stays on first."
    assert not [c for c in per_start.calls() if c.startswith(("switch", "enable"))]
    assert not [h for h in store.history(ws) if h["what"].startswith("switched")]


def test_other_models_stay_on_the_account_in_use_with_no_subscription_named(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    assert routing.decide(ws, req(model="opus"), switch=_no_switch) == {"go": True, "account": "first"}


def test_the_answer_names_the_next_accounts_with_room_in_order(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start, third=True)
    jrun(cli, "limit", "TEAMCO", "50%", "--model", "fable")
    ans = routing.decide(ws, req(model="fable"), switch=_no_switch)
    assert [s["account"] for s in ans["subscriptions"]] == ["second", "TEAMCO"]
    assert [s["slot"] for s in ans["subscriptions"]] == [2, 3]
    assert all("@" not in str(s) for s in ans["subscriptions"])  # never an address


def test_starts_in_flight_count_until_the_switcher_reads_them(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start, second_fable=48.0)  # second: 48 % of 50 %, room for two starts
    soon = datetime.now(UTC) + timedelta(minutes=1)
    a1 = routing.decide(ws, req(model="fable", ticket="t_aaaaaa"), at=soon, switch=_no_switch)
    a2 = routing.decide(ws, req(model="fable", ticket="t_bbbbbb"), at=soon, switch=_no_switch)
    assert a1["account"] == a2["account"] == "second"
    a3 = routing.decide(ws, req(model="fable", ticket="t_cccccc"), at=soon, switch=_no_switch)
    assert a3["go"] is False  # second: 48 % + two starts in flight = its 50 % stop; first is past its own
    later = soon + timedelta(minutes=route.INFLIGHT_MINUTES + 1)
    assert route.recent(ws, later) == []  # old starts no longer count


def test_a_start_the_switcher_already_read_no_longer_counts(per_start):
    (f,) = cswap.parse(with_models(switcher_data(), second=10.0))[1:2]
    before = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    after = (datetime.now(UTC) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    starts = [{"key": f.key, "at": before}, {"key": f.key, "at": after}, {"key": "c_other", "at": after}]
    up = route.inflight(f, starts)
    assert up.models["fable"].pct == 11.0 and up.windows["week"].pct == f.windows["week"].pct + 1.0


def test_switch_route_keeps_switching_the_computer(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    jrun(cli, "route", "switch", "--by", "human:owner")
    calls = []

    def switch(slot):
        calls.append(slot)
        per_start.answer(with_models(switcher_data(active=slot), first=50.0, second=10.0))
        return True

    ans = routing.decide(ws, req(model="fable"), switch=switch)
    assert ans["account"] == "second" and "subscriptions" not in ans and calls == [2]


def test_a_switcher_that_cannot_run_one_helper_alone_switches_as_before(cli, fake_switcher, ws):
    _fable_past_main_stop(cli, fake_switcher)  # this fake answers no `run --help`
    assert route.setting(ws) == "start" and route.per_start(ws) is False
    calls = []

    def switch(slot):
        calls.append(slot)
        fake_switcher.answer(with_models(switcher_data(active=slot), first=50.0, second=10.0))
        return True

    ans = routing.decide(ws, req(model="fable"), switch=switch)
    assert "subscriptions" not in ans and calls == [2]


def test_the_loop_never_switches_on_the_start_route(cli, per_start, ws):
    jrun(cli, "list")
    jrun(cli, "limit", "first", "95%", "--period", "5h")  # in use at 97 %: the loop would switch
    jrun(cli, "switching", "on")
    jrun(cli, "route", "start", "--by", "human:owner")
    r = switching.look(ws, switch=_no_switch)
    assert r["did"] == "per start"
    assert not [h for h in store.history(ws) if h["what"].startswith(("switched", "would switch"))]


def _old_entry(root):
    """The workspace's line in workspaces.json as Usage wrote it before the route setting existed."""
    p = store.usage_dir(root) / "workspaces.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = computer._read(p)
    rows[computer.key(root)] = {"name": root.name, "seen": "2026-12-01T08:00:00Z"}
    computer._write(p, rows)


@pytest.mark.parametrize("first", ["list", "look", "both"])
def test_a_new_workspace_gets_start_after_a_list_or_a_look(cli, per_start, ws, first):
    """ORCH-4910: the accounts are written before the route is asked; that is not "used before"."""
    if first != "look":
        jrun(cli, "list")
    if first != "list":
        switching.look(ws, switch=_no_switch)
    assert (store.usage_dir(ws) / "accounts.json").exists()
    code, d = jrun(cli, "route")
    assert code == 0 and d == {"route": "start", "per_start": True}
    assert route.setting(ws) == "start"


def test_a_new_workspace_gets_start_next_to_one_that_used_usage_before(cli, per_start, ws, tmp_path):
    other = tmp_path / "other"
    (other / ".orch").mkdir(parents=True)
    _old_entry(other)
    jrun(cli, "list")
    switching.look(ws, switch=_no_switch)
    assert route.ensure(ws) == "start"
    assert route.ensure(other) == "switch" and route.setting(other) == "switch"


def test_a_workspace_that_used_usage_before_keeps_switch(cli, per_start, ws):
    _old_entry(ws)
    jrun(cli, "list")
    switching.look(ws, switch=lambda slot: True)  # writes this version's line over the old one first
    assert route.setting(ws) == "switch"


@pytest.mark.parametrize("name", ["accounts.json", computer.MOVED])
def test_a_workspace_with_its_own_old_usage_files_keeps_switch(per_start, ws, name):
    """From before the files moved to the computer's folder (ORCH-943), taken over already or not."""
    d = computer.local_dir(ws)
    d.mkdir(parents=True)
    (d / name).write_text("{}", encoding="utf-8")
    assert route.ensure(ws) == "switch"


def test_a_new_workspace_stays_new_when_the_setting_cannot_be_written(per_start, ws, monkeypatch):
    from orch import config

    def refuse(*a, **kw):
        raise OSError("read only")

    monkeypatch.setattr(config, "set_key", refuse)
    shared = store.usage_dir(ws)
    computer.note_workspace(ws, shared)
    rows = computer._read(shared / "workspaces.json")
    rows[computer.key(ws)]["seen"] = "2026-12-01T08:00:00Z"  # a later look writes the line again
    computer._write(shared / "workspaces.json", rows)
    computer.note_workspace(ws, shared)
    assert route.ensure(ws) == "start" and route.setting(ws) is None


def test_route_command_says_and_sets_it(cli, per_start, ws):
    code, d = jrun(cli, "route", "start", "--by", "human:owner")
    assert code == 0 and d == {"route": "start", "per_start": True}
    assert store.history(ws)[0]["what"] == "each helper starts on an account with room by itself"
    code, d = jrun(cli, "route", "switch", "--by", "agent:helper")
    assert code == 2  # a person's choice
    code, d = jrun(cli, "route")
    assert d["route"] == "start"


def test_the_probe_is_kept_a_day_for_the_same_program(per_start, ws):
    runs = []

    def run(argv, **kw):
        runs.append(argv)

        class P:
            returncode = 0
            stdout = HELP_WITH

        return P()

    now = datetime.now(UTC)
    assert route.probe(ws, now, run=run) is True
    assert route.probe(ws, now + timedelta(hours=1), run=run) is True
    assert len(runs) == 1
    assert route.probe(ws, now + timedelta(hours=route.PROBE_HOURS + 1), run=run) is True
    assert len(runs) == 2


# ---- ORCH-5433: Started today holds the starts that began, on the account the run used -------------------------


def _today(ws):
    rows = spread.build(ws, store.load(ws)["accounts"])["sources"]
    return {r["label"]: r["helpers"] for r in rows if r["helpers"]}


def _told(ws, ans, **kw):
    return routing.began(
        ws,
        {"ticket": "t_aaaaaa", "run": "r_1", "agent": "claude", "account": None, "tell": ans["tell"], **kw},
    )


def test_a_start_that_waited_in_line_counts_once_and_one_that_never_began_not_at_all(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)  # every helper place is taken
    assert _today(ws) == {}
    ans = routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)
    assert _told(ws, ans) is True and _today(ws) == {"first": 1}
    assert _told(ws, ans) is False and _today(ws) == {"first": 1}  # told twice: still one


def test_started_today_names_the_account_the_run_used(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start, third=True)
    jrun(cli, "limit", "TEAMCO", "50%", "--model", "fable")
    ans = routing.decide(ws, req(model="fable", tells=True), switch=_no_switch)
    assert ans["account"] == "second"
    team = ans["subscriptions"][1]
    why = "Could not start on second: it did not answer in time."
    assert _told(ws, ans, account=team["account"], key=team["key"], why=why) is True
    assert _today(ws) == {"TEAMCO": 1}
    row = next(r for r in spread.build(ws, store.load(ws)["accounts"])["sources"] if r["label"] == "TEAMCO")
    assert row["today"][0]["why"] == why


def test_none_of_the_accounts_opened_names_the_login_in_use(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    ans = routing.decide(ws, req(model="fable", tells=True), switch=_no_switch)
    assert _told(ws, ans, why="Could not start on second.") is True and _today(ws) == {"first": 1}
    ans = routing.decide(ws, req(model="fable", tells=True), switch=_no_switch)
    assert _told(ws, ans, agent="codex") is False  # another tool's login: no account rather than a wrong one
    assert _today(ws) == {"first": 1}


def test_a_second_try_takes_the_place_of_the_start_that_never_came_up(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    ans = routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)
    _told(ws, ans)
    ans = routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)
    assert _told(ws, ans, run="r_2", retry_of="r_1") is True and _today(ws) == {"first": 1}


def test_a_question_that_began_nothing_goes_after_an_hour(cli, per_start, ws):
    _fable_past_main_stop(cli, per_start)
    old = datetime.now(UTC) - timedelta(hours=2)
    first = routing.decide(ws, req(model="opus", tells=True), at=old, switch=_no_switch)
    assert picker.asked(ws, first["tell"])
    routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)
    assert picker.asked(ws, first["tell"]) is None


def test_the_core_says_a_start_began_on_stdin(cli, per_start, ws, monkeypatch):
    _fable_past_main_stop(cli, per_start)
    ans = routing.decide(ws, req(model="opus", tells=True), switch=_no_switch)
    msg = {"ticket": "t_aaaaaa", "run": "r_1", "agent": "claude", "account": None, "tell": ans["tell"]}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(msg)))
    code, out, _ = cli("start-began", "--json")
    assert code == 0 and json.loads(out) == {"noted": True} and _today(ws) == {"first": 1}
