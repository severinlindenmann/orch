"""ORCH-4784 (#5701): a usage limit holds only the account or tool that hit it, for the time the tool itself
said, and no longer than the account is really used up."""

import json
import time

import pytest
import test_run_wrap
import test_startask

from orch import adapters, dispatcher, limitstop, runs, runs_live, startask, tend, tickets
from orch.errors import Refused

gen = test_run_wrap.gen
asker = test_startask.asker
uv_calls = test_startask.uv_calls
_wait = test_run_wrap._wait
wrap_only = test_startask.pytestmark_wrap

CODEX = (
    "You\u2019ve hit your usage limit. Upgrade to Pro (https://example.invalid/explore/pro), visit "
    "https://example.invalid/codex/settings/usage to purchase more credits or try again at {at}."
)


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_too_soon", lambda root: False)
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: None)


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")


@pytest.fixture
def starts(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append(tid)
        return {"run": "r_again0001", "mode": "live", "resumed": True, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _ran(proj, tid, agent, **kw):
    rec = {"schema": "orch.run/1", "ticket": tid, "run": "r_x0000001", "by": "agent:x", "agent": agent}
    runs._write(proj, {**rec, "mode": "oneshot", "pid": 999999, **kw})


def _budget(proj, read_at, accounts=(), **more):
    d = proj / ".orch" / "addons" / "x"
    d.mkdir(parents=True, exist_ok=True)
    rows = [{"read_at": _iso(read_at), "provider": "anthropic", "week_cap": 100.0, **a} for a in accounts]
    doc = {"schema": "orch.budget/1", "at": _iso(time.time()), "accounts": rows, **more}
    (d / "budget.json").write_text(json.dumps(doc))


# ---------------------------------------------------------------- 1: only that account or tool


@pytest.mark.parametrize(("empty", "other"), [("codex", "claude"), ("claude", "codex")])
def test_a_limit_of_one_tool_never_holds_the_other(proj, new_ticket, claude, empty, other):
    tid = new_ticket()
    _ran(proj, tid, empty)
    limitstop.note(proj, tid, {"until": time.time() + 3600})
    assert "usage limit" in runs_live.limit_held(proj, {"agent": empty})
    assert runs_live.limit_held(proj, {"agent": other}) is None


def test_a_named_account_is_held_on_its_own(proj, new_ticket, claude):
    """Two subscriptions and an API key of one tool: only the one that hit its limit waits."""
    a, b = new_ticket(), new_ticket("B")
    until = time.time() + 3600
    _ran(proj, a, "claude", subscription={"account": "First", "slot": 1, "key": "c_first"})
    _ran(proj, b, "claude", credit={"account": "Key 1", "key": "K1", "why": ""})
    limitstop.note(proj, a, {"until": until})
    held = lambda **kw: limitstop.held_words(proj, limitstop.source("claude", **kw))  # noqa: E731
    assert held(subscription={"account": "First"}) and not held(subscription={"account": "Second"})
    assert not held(credit={"account": "Key 1"}) and not held()  # nor the tool's own login
    limitstop.note(proj, b, {"until": until})
    assert held(credit={"account": "Key 1"}) and not held(credit={"account": "Key 2"})
    assert {e["account"] for e in limitstop.empties(proj)} == {"First", "Key 1"}


def test_the_line_goes_past_a_ticket_whose_tool_is_used_up(proj, new_ticket, claude, starts):
    stopped, first, second = new_ticket(), new_ticket("First"), new_ticket("Second")
    limitstop.note(proj, stopped, {"until": time.time() + 3600}, src=limitstop.source("codex"))
    by = runs_live.AUTOMATION_BY
    runs_live._queue_for_slot(proj, first, by, "go on", start=runs_live.again("oneshot", "codex"))
    runs_live._queue_for_slot(proj, second, by, "go on", start=runs_live.again("oneshot"))
    assert runs_live.start_waiting(proj) == [second] and starts == [second]


def test_an_old_file_with_one_hold_for_all_holds_no_start(proj, new_ticket, claude, monkeypatch):
    tid, until = new_ticket(), time.time() + 86400
    runs.run_dir(proj).mkdir(parents=True, exist_ok=True)
    (runs.run_dir(proj) / limitstop.FILE).write_text(
        json.dumps({"until": until, "window": "seven_day", "text": "x", "tickets": {tid: {"at": 1.0}}})
    )
    assert limitstop.active(proj) is None and limitstop.empties(proj) == []
    assert limitstop.due(proj) == [] and limitstop.due(proj, until + 600) == [tid]
    # a switch from before the stop does not end it; one after it does
    monkeypatch.setattr(limitstop, "computer_switch", lambda: {"n": 1, "at": "1970-01-01T00:00:00Z"})
    (runs.run_dir(proj) / limitstop.FILE).write_text(
        json.dumps({"until": until, "tickets": {tid: {"at": time.time() - 60}}})
    )
    assert limitstop.due(proj) == []
    monkeypatch.setattr(limitstop, "computer_switch", lambda: {"n": 2, "at": _iso(time.time())})
    assert limitstop.due(proj) == [tid]


def test_a_damaged_file_never_stops_the_watcher(proj, new_ticket, claude):
    runs.run_dir(proj).mkdir(parents=True, exist_ok=True)
    (runs.run_dir(proj) / limitstop.FILE).write_text(
        json.dumps({"holds": {"claude|": []}, "tickets": {new_ticket(): {"source": []}, "t_x": 1}})
    )
    assert tend.run(proj)["actions"] == [] and limitstop.empties(proj) == []


@wrap_only
@pytest.mark.parametrize("empty", ["claude", "codex"])
def test_a_helper_starts_on_the_next_account_at_once(proj, gen, asker, monkeypatch, empty):
    """The whole way: the account is empty, the add-on is told so, names another tool, and the helper runs."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    monkeypatch.setattr(adapters, "chosen", lambda root: empty)
    until = time.time() + 86400
    limitstop.note(proj, test_startask._new(proj, "Stopped"), {"until": until})
    tid = test_startask._new(proj)
    asker({"go": True, "agent": "fake", "account": "Next one"})
    r = runs.start(proj, tid, runs_live.AUTOMATION_BY, mode="oneshot")
    assert r["agent"] == "fake" and runs.read(proj, tid)["agent"] == "fake"
    asked = json.loads((proj / "asked.json").read_text())
    assert asked["empty"] == [{"agent": empty, "account": None, "until": _iso(until + limitstop.GRACE)}]
    assert test_startask._valid("request", asked) == []
    _wait(proj, tid)


@wrap_only
def test_a_used_up_pick_waits_in_line_instead_of_failing(proj, gen, asker, monkeypatch):
    """ORCH-4685: seven starts on the empty tool failed one after the other."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    limitstop.note(proj, test_startask._new(proj, "Stopped"), {"until": time.time() + 3600})
    tid = test_startask._new(proj)
    asker({"go": True})  # an add-on that does not know better
    with pytest.raises(runs.Busy, match="waits in line: the usage limit is reached until"):
        runs.start(proj, tid, runs_live.AUTOMATION_BY, mode="oneshot")
    assert runs.read(proj, tid) is None or runs.read(proj, tid).get("pid") is None
    r = runs.start(proj, tid, "human:t", mode="oneshot")  # a person's own start is never held
    assert r["agent"] == "fake"
    _wait(proj, tid)


def test_every_subscription_full_does_not_hold_a_start_while_a_credit_may_have_room(proj):
    full = {"week_used": 100.0, "active": True, "week_resets_at": _iso(time.time() + 86400)}
    _budget(proj, time.time(), [full])
    assert "every account" in dispatcher.budget_hold(proj)
    _budget(proj, time.time(), [full], more=[{"account": "Key 1"}])
    assert dispatcher.budget_hold(proj) is None
    assert "every account" in dispatcher.budget_hold(proj, own_login=True)  # Prepare asks no add-on


# ---------------------------------------------------------------- a stopped ticket goes on elsewhere


def test_a_stopped_ticket_goes_on_with_another_account_at_once(proj, new_ticket, claude, starts, monkeypatch):
    monkeypatch.setattr(startask, "askers", lambda root: {"x": {}})
    tid = new_ticket()
    limitstop.note(proj, tid, {"until": time.time() + 86400})
    acts = tend.wakes(proj)["actions"]
    assert [(a["action"], a["ticket"]) for a in acts] == [("resume", tid)] and starts == [tid]
    assert "goes on where there is room" in acts[0]["text"]
    assert limitstop.read(proj)["tickets"] == {}
    assert [e["agent"] for e in limitstop.empties(proj)] == ["claude"]  # still not picked again
    assert tend.wakes(proj)["actions"] == []


def test_with_no_other_account_it_waits_and_goes_on_when_there_is_room(proj, new_ticket, claude, monkeypatch):
    """Tried once, not on every pass; the wait it got ends early when its own account has room again."""
    monkeypatch.setattr(startask, "askers", lambda root: {"x": {}})
    tid, now, calls = new_ticket(), time.time(), []

    def refused(root, t, by, **kw):
        calls.append(t)
        startask.hold(root, t, startask.Wait("x", "No room for Helpers.", _iso(now + 86400)))
        raise Refused("Not started: No room for Helpers.")

    monkeypatch.setattr(runs, "start", refused)
    limitstop.note(proj, tid, {"until": now + 86400}, now - 600)
    tend.wakes(proj)
    tend.wakes(proj)
    assert calls == [tid] and tickets.load(proj, tid)["waiting_on"]["kind"] == "time"
    _budget(proj, now, [{"week_used": 2.0, "active": True}])
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: calls.append(t) or {"run": "r_1"})
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["resume"]
    assert calls == [tid, tid] and tickets.load(proj, tid)["waiting_on"] is None


def test_a_start_that_fails_after_its_wait_ended_waits_again(proj, new_ticket, claude, monkeypatch):
    """The wait was cleared for the start; when that fails the ticket must not be left with nothing."""
    tid, now = new_ticket(), time.time()
    limitstop.note(proj, tid, {"until": now + 86400}, now - 600)
    at = limitstop.until(limitstop.read(proj), tid)
    wait = {"kind": "time", "until": _iso(at)}
    tickets.apply_op(proj, tid, lambda t: t.update(status="waiting", waiting_on=wait), by="agent:x")
    _budget(proj, now, [{"week_used": 2.0, "active": True}])

    def broken(root, t, by, **kw):
        assert tickets.load(root, t)["waiting_on"] is None
        raise Refused("the disk is full")

    monkeypatch.setattr(runs, "start", broken)
    tend.wakes(proj)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == wait


def test_a_one_step_run_still_closing_is_left_for_the_next_pass(
    proj, new_ticket, claude, starts, monkeypatch
):
    monkeypatch.setattr(startask, "askers", lambda root: {"x": {}})
    tid = new_ticket()
    _ran(proj, tid, "claude")
    limitstop.note(proj, tid, {"until": time.time() + 86400})
    monkeypatch.setattr(runs, "state", lambda rec: "alive")
    assert tend.wakes(proj)["actions"] == [] and tid in limitstop.read(proj)["tickets"]
    monkeypatch.setattr(runs, "state", lambda rec: "ended")
    tend.wakes(proj)
    assert starts == [tid]


# ---------------------------------------------------------------- 2: the tool's own words


def test_the_time_is_read_from_codex_words():
    now = time.mktime((2026, 12, 22, 9, 20, 0, 0, 0, -1))
    local = lambda ts: time.strftime("%m-%d %H:%M", time.localtime(ts))  # noqa: E731
    out = json.dumps({"type": "turn.failed", "error": {"message": CODEX.format(at="11:36 AM")}})
    assert local(limitstop.from_output(out, runs.failure_text(1, out), now)["until"]) == "12-22 11:36"
    # the words cut for the history end before the time: it is read from the whole sentence
    out = json.dumps({"type": "error", "message": CODEX.format(at="Dec 24th, 2026 8:58 AM")})
    hit = limitstop.from_output(out, runs.failure_text(1, out)[:150], now)
    assert local(hit["until"]) == "12-24 08:58"
    for words, secs in (("3 days 4 hours 12 minutes", 274320), ("2h 5m", 7500), ("45 seconds", 45)):
        assert limitstop.reset_from_words(f"Try again in {words}.", now) == now + secs
    assert limitstop.reset_from_words("try again in a while", now) is None


def test_a_codex_limit_never_takes_the_weekly_reset_of_claude(proj, new_ticket, claude):
    """22 Dec: the Codex ticket waited until 24 Dec, the weekly reset of Claude, instead of 15:20."""
    a, b, now = new_ticket(), new_ticket("B"), time.time()
    limitstop.note(proj, a, {"until": now + 2 * 86400})
    limitstop.note(proj, b, {"until": now + 3600}, src=limitstop.source("codex"))
    data = limitstop.read(proj)
    assert limitstop.until(data, b) == pytest.approx(now + 3600 + limitstop.GRACE)
    assert limitstop.due(proj, now + 2 * 3600) == [b]


# ---------------------------------------------------------------- 4: it ends when the account shows room


def test_the_hold_ends_as_soon_as_the_account_shows_room(proj, new_ticket, claude, starts):
    tid, now = new_ticket(), time.time()
    limitstop.note(proj, tid, {"until": now + 86400}, now - 600)
    _budget(proj, now, [{"week_used": 100.0, "active": True}])
    assert limitstop.active(proj) is not None  # still full
    _budget(proj, now - 700, [{"week_used": 3.0, "active": True}])
    assert limitstop.active(proj) is not None  # read before the stop: old numbers
    _budget(proj, now, [{"week_used": 3.0, "active": False, "account": "Other"}])
    assert limitstop.active(proj) is not None  # another account's room
    _budget(proj, now, [{"week_used": 3.0, "short_used": 100.0, "active": True}])
    assert limitstop.active(proj) is not None  # its 5 hours are still full
    _budget(proj, now, [{"week_used": 3.0, "short_used": 0.0, "active": True}])
    assert limitstop.active(proj) is None
    tend.run(proj)
    assert starts == [tid]
    assert any("the account has room again" in h["text"] for h in tickets.load(proj, tid)["history"])


def test_room_of_a_named_account_and_of_a_tool_ends_only_their_hold(proj, new_ticket, claude):
    now = time.time()
    first, codex = limitstop.source("claude", None, {"account": "First"}), limitstop.source("codex")
    for src in (first, codex):
        limitstop.note(proj, new_ticket(), {"until": now + 86400}, now - 600, src=src)
    _budget(proj, now, [{"week_used": 3.0, "active": False, "account": "first"}])
    assert [e["agent"] for e in limitstop.empties(proj)] == ["codex"]
    _budget(proj, now, tools=[{"agent": "codex", "used": 4.0, "read_at": _iso(now)}])
    assert [e["agent"] for e in limitstop.empties(proj)] == ["claude"]


def test_numbers_that_show_room_wrongly_end_a_hold_only_once(proj, new_ticket, claude):
    """The numbers lag, or the limit is one they do not show: the second stop lasts until its time."""
    tid, now, until = new_ticket(), time.time(), time.time() + 86400
    limitstop.note(proj, tid, {"until": until}, now - 600)
    _budget(proj, now, [{"week_used": 60.0, "active": True}])
    assert limitstop.active(proj) is None
    limitstop.note(proj, tid, {"until": until}, now)
    _budget(proj, now + 30, [{"week_used": 60.0, "active": True}])
    assert limitstop.active(proj, now + 300) is not None
    assert limitstop.due(proj, until + 600) == [tid]


def test_a_new_limit_after_the_account_had_room_has_its_own_time(proj, new_ticket, claude):
    """The week was reset early, then the 5 hours ran out: its hold is the 5-hour one, not the old week's."""
    tid, now = new_ticket(), time.time()
    limitstop.note(proj, tid, {"until": now + 2 * 86400}, now - 7200)
    _budget(proj, now, [{"week_used": 3.0, "active": True}])
    limitstop.note(proj, tid, {"until": now + 3600}, now)
    assert limitstop.due(proj, now + 2 * 3600) == [tid]


@pytest.mark.parametrize(("ahead", "goes_on"), [(1, True), (3600, False)])
def test_numbers_written_a_moment_after_the_stop_was_timed_still_count(
    proj, new_ticket, claude, ahead, goes_on
):
    """ORCH-6457: the stop takes its time, waits for the lock, and the Usage add-on writes meanwhile. A file
    one second ahead counted as unknown, so the 5-hour stop kept the old week's end. An hour ahead is a wrong
    clock."""
    tid, now = new_ticket(), time.time()
    limitstop.note(proj, tid, {"until": now + 2 * 86400}, now - 7200)
    _budget(proj, now, [{"week_used": 3.0, "active": True}], at=_iso(now + ahead))
    limitstop.note(proj, tid, {"until": now + 3600}, now)
    assert limitstop.due(proj, now + 2 * 3600) == ([tid] if goes_on else [])
