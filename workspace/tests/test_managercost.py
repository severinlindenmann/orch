"""ORCH-4696: the Manager's limit a day. 0 means no AI; near it the small model; at it nothing more starts,
the helpers it started by itself stop, and it says so."""

import json

import pytest
from fakes import helper_on

from orch import (
    adapters,
    config,
    manager,
    managercost,
    managerrights,
    managerservice,
    ownpasses,
    runs,
    runs_live,
    tickets,
    usage,
)
from orch.errors import Refused

ME = "human:t"


@pytest.fixture
def on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, True, ME)
    return proj


@pytest.fixture
def costs(monkeypatch):
    """What each ticket's conversations cost by now."""
    out: dict[str, float] = {}
    monkeypatch.setattr(managercost, "_costs", lambda root, tids: {t: out.get(t, 0.0) for t in tids})
    return out


@pytest.fixture
def starts_ok(monkeypatch):
    """Tickets start by themselves here, so a start may be done alone; starts are recorded, not made."""
    out = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: out.append(tid) or {"run": "r_1"})
    monkeypatch.setattr(config, "dispatcher_on", lambda root: True)
    monkeypatch.setattr(config, "switches_here", lambda root: ["dispatcher"])  # and a person said so here
    return out


def _rows(proj, why):
    return [r for r in managerservice.record(proj, 100) if r.get("why") == why]


def test_without_a_limit_there_is_no_ai(on):
    now = managercost.today(on)
    assert now["limit"] == 0 and now["state"] == "off"
    assert managercost.reserve(on, "low", 0.01) is False
    assert managercost.no_room_for_helper(on) is True


@pytest.mark.parametrize("bad", ["5", -1, 501, True, 2.5])
def test_a_broken_limit_counts_as_none(on, bad):
    config.set_by_person(on, "manager", "limit_usd", bad)
    assert managercost.limit(on) == 0


def test_only_a_person_sets_the_limit(on):
    with pytest.raises(Refused):
        managercost.set_limit(on, 5, "agent:claude")
    with pytest.raises(Refused, match="whole dollars"):
        managercost.set_limit(on, 501, ME)
    assert managercost.limit(on) == 0
    assert managercost.set_limit(on, 5, ME) and managercost.limit(on) == 5


def test_a_run_is_counted_before_it_starts_and_corrected_after(on):
    managercost.set_limit(on, 1, ME)
    assert managercost.reserve(on, "low", 0.7)
    assert managercost.today(on)["used"] == 0.7
    assert not managercost.reserve(on, "low", 0.7)  # it could go above
    managercost.correct(on, "low", 0.7, None)  # cut off: it stays counted
    assert managercost.today(on)["used"] == 0.7
    managercost.correct(on, "low", 0.7, 0.1)
    now = managercost.today(on)
    assert now["used"] == 0.1 and now["runs"] == 1 and now["by_task"] == {"low": 0.1}


def test_eighty_percent_and_the_limit_itself(on):
    managercost.set_limit(on, 1, ME)
    managercost.reserve(on, "low", 0.79)
    assert managercost.today(on)["state"] == "ok"
    managercost.reserve(on, "low", 0.01)
    assert managercost.today(on)["state"] == "small"
    managercost.reserve(on, "low", 0.2)
    assert managercost.today(on)["state"] == "full"


def test_a_helper_counts_from_the_moment_it_was_started(on, costs):
    managercost.set_limit(on, 10, ME)
    t = tickets.create(on, "Price list", ME)["id"]
    costs[t] = 4.0  # what the person's own work cost before
    managercost.follow(on, t, "low", alone=True)
    costs[t] = 6.5
    assert managercost.today(on)["by_task"] == {"low": 2.5}


def test_at_the_limit_only_its_own_helpers_stop_and_it_says_so_once(on, costs, monkeypatch):
    managercost.set_limit(on, 5, ME)
    alone, asked = (tickets.create(on, n, ME)["id"] for n in ("Price list", "Opening hours"))
    managercost.follow(on, alone, "low", alone=True)
    managercost.follow(on, asked, "low")
    up, stopped = {alone, asked}, []
    helper_on(monkeypatch, lambda root, tid: tid in up)
    monkeypatch.setattr(
        runs_live, "stop", lambda root, tid, **kw: (stopped.append(tid), up.discard(tid)) and True
    )
    assert managercost.hold(on) is None and stopped == []
    costs[alone] = 5.0
    assert managercost.hold(on)["stopped"] == [tickets.load(on, alone)["key"]]
    assert stopped == [alone]
    assert managercost.hold(on) is None and len(_rows(on, "limit")) == 1


def test_a_yes_of_a_person_keeps_the_helper(on, costs):
    t = tickets.create(on, "Price list", ME)["id"]
    managercost.follow(on, t, "low", alone=True)
    managercost.follow(on, t, "low", alone=False)
    managercost.follow(on, t, "low", alone=True)
    assert managercost._read(on)["helpers"][t]["alone"] is False


def test_a_reminder_of_its_own_is_nobodys_yes(on, costs, monkeypatch):
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    managercost.set_limit(on, 50, ME)
    act = managerrights.ACTIONS
    t, u = (tickets.create(on, n, ME) for n in ("Price list", "Opening hours"))
    managerrights._follow(on, act["start"], t, "low", "alone")
    managerrights._follow(on, act["remind"], t, "low", "alone")
    managerrights._follow(on, act["remind"], u, "low", "alone")  # a helper a person had started
    rows = managercost._read(on)["helpers"]
    assert rows[t["id"]]["alone"] is True and rows[u["id"]]["alone"] is False
    managerrights._follow(on, act["start"], u, "low", "alone")
    assert managercost._read(on)["helpers"][u["id"]]["alone"] is True
    managerrights._follow(on, act["remind"], t, "low", "yes")
    assert managercost._read(on)["helpers"][t["id"]]["alone"] is False


def test_a_new_day_starts_at_zero_but_a_running_helper_goes_on_counting(on, costs, monkeypatch):
    managercost.set_limit(on, 5, ME)
    t = tickets.create(on, "Price list", ME)["id"]
    managercost.follow(on, t, "low", alone=True)
    managercost.reserve(on, "low", 1.0)
    costs[t] = 3.0
    helper_on(monkeypatch, lambda root, tid: tid == t)
    monkeypatch.setattr(tickets, "local_day", lambda at=None: "2099-01-01")
    assert managercost.today(on)["used"] == 0
    managercost.reserve(on, "low", 0.0)  # the first write of the day keeps the new start value
    costs[t] = 3.5
    assert managercost.today(on)["used"] == 0.5


def test_the_new_days_start_value_is_kept_by_a_look_alone(on, costs, monkeypatch):
    managercost.set_limit(on, 5, ME)
    t = tickets.create(on, "Price list", ME)["id"]
    managercost.follow(on, t, "low", alone=True)
    monkeypatch.setattr(tickets, "local_day", lambda at=None: "2099-01-01")
    costs[t] = 1.0
    assert managercost.today(on)["used"] == 0  # nothing but looks from here on
    costs[t] = 11.0
    assert managercost.today(on)["used"] == 10.0 and managercost.today(on)["state"] == "full"


def test_several_starts_never_share_the_same_room(on, costs, starts_ok, monkeypatch):
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    managerrights.set_level(on, "low", "alone", ME)
    managercost.set_limit(on, 5, ME)
    rows = [tickets.create(on, n, ME) for n in ("Price list", "Opening hours", "New logo")]
    for t in rows:
        tickets.set_status(on, t["id"], "ready", ME)
    wishes = [{"action": "start", "ticket": t["key"], "why": "Next."} for t in rows]
    got = managerrights.handle(on, "low", wishes, outside=False)
    assert [r["how"] for r in got] == ["alone", "asked", "asked"] and len(starts_ok) == 1
    tickets.set_status(on, rows[0]["id"], "done", ME)  # finished: its room is free again
    assert managercost.no_room_for_helper(on) is False


def test_a_limit_taken_away_stops_its_own_helpers_but_no_persons(on, costs, monkeypatch):
    managercost.set_limit(on, 5, ME)
    mine, theirs = (tickets.create(on, n, ME)["id"] for n in ("Price list", "Opening hours"))
    for t in (mine, theirs):
        managercost.follow(on, t, "low", alone=True)
    stopped = []
    helper_on(monkeypatch, lambda root, tid: tid not in stopped)
    monkeypatch.setattr(runs, "read", lambda root, tid: {"by": ME if tid == theirs else "orch:auto"})
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **kw: stopped.append(tid) or True)
    managercost.set_limit(on, 0, ME)
    assert managercost.hold(on) and stopped == [mine]
    assert managercost.hold(on) is None


def test_the_open_chat_ends_at_the_limit_and_stays_without_one(on, costs, monkeypatch):
    mid = tickets.ensure_manager(on, ME)
    managercost.follow(on, mid, managercost.CHAT)
    stopped = []
    helper_on(monkeypatch, lambda root, tid: tid not in stopped)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **kw: stopped.append(tid) or True)
    costs[mid] = 9.0
    assert managercost.hold(on) is None and stopped == []  # no limit: the person's own chat
    managercost.set_limit(on, 5, ME)
    assert managercost.hold(on)["stopped"] == ["its chat"] and stopped == [mid]


def test_a_persons_start_opens_the_chat_past_the_limit_and_it_stays(on, costs, monkeypatch):
    """ORCH-6797, the owner: "my Start always opens it"."""
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    manager.before_start(on, mid, ME)
    costs[mid] = 9.0
    stopped = []
    helper_on(monkeypatch, lambda root, tid: tid not in stopped)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **kw: stopped.append(tid) or True)
    assert managercost.hold(on)["stopped"] == ["its chat"]  # open while the limit was reached: it ends
    stopped.clear()
    assert managercost.today(on)["state"] == "full"
    manager.before_start(on, mid, ME)  # the person starts it again
    managercost.hold(on)
    assert stopped == []  # and the once-a-minute look leaves it


@pytest.mark.parametrize("later", ["next day", "another limit"])
def test_a_start_past_the_limit_covers_only_that_day_and_limit(on, costs, monkeypatch, later):
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    managercost.follow(on, mid, managercost.CHAT)
    costs[mid] = 9.0
    manager.before_start(on, mid, ME)
    stopped = []
    helper_on(monkeypatch, lambda root, tid: tid not in stopped)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **kw: stopped.append(tid) or True)
    managercost.hold(on)
    assert stopped == []
    if later == "next day":  # it is still open, and today's limit is used up too
        monkeypatch.setattr(tickets, "local_day", lambda at=None: "2099-01-01")
        assert managercost.today(on)["state"] != "full"  # the new day starts from what it had cost
        costs[mid] = 18.0
    else:
        managercost.set_limit(on, 3, ME)
    assert managercost.hold(on)["stopped"] == ["its chat"] and stopped == [mid]


def test_only_a_person_sends_work_to_the_chat_past_the_limit(on, costs, monkeypatch):
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    managercost.follow(on, mid, managercost.CHAT)
    costs[mid] = 9.0
    with pytest.raises(Refused, match="limit"):
        runs_live.send(on, mid, "agent:claude", "do more")
    assert runs.undelivered(on, mid) == []
    assert runs_live.send(on, mid, ME, "what is up?")["queued"]


def test_start_on_the_open_chat_past_the_limit_keeps_it(on, costs, monkeypatch):
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    managercost.follow(on, mid, managercost.CHAT)
    costs[mid] = 9.0
    stopped = []
    helper_on(monkeypatch, lambda root, tid: tid not in stopped)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **kw: stopped.append(tid) or True)
    assert manager.start(on, ME)["started"] is False  # already open, before the once-a-minute look
    managercost.hold(on)
    assert stopped == []


@pytest.mark.parametrize("by,helper", [("orch:manager", False), ("human:t", True)])
def test_no_one_else_starts_the_chat_past_the_limit(on, costs, monkeypatch, by, helper):
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    managercost.follow(on, mid, managercost.CHAT)
    costs[mid] = 9.0
    monkeypatch.setattr(tickets, "acting_by_helper", lambda: helper)
    with pytest.raises(Refused, match="limit"):
        manager.before_start(on, mid, by)


def test_a_cost_file_nobody_can_read_does_not_stop_a_persons_start(on):
    mid = tickets.ensure_manager(on, ME)
    managercost.set_limit(on, 5, ME)
    managercost._path().write_text("{")
    manager.before_start(on, mid, ME)


def test_a_cost_nobody_can_read_is_said(on, costs, monkeypatch):
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: False)
    managercost.set_limit(on, 5, ME)
    managercost.follow(on, tickets.ensure_manager(on, ME), managercost.CHAT)
    assert "cannot be read" in managercost.words(managercost.today(on))


@pytest.mark.parametrize(
    "text",
    [
        '{"day": "x", "runs": {}, "helpers": {}, "count": "x"}',
        "{",
        "[]",
        '{"day": 1}',
        '{"day": "x", "runs": {"a": -1}, "helpers": {}}',
    ],
)
def test_a_damaged_file_counts_as_the_limit_reached(on, text):
    managercost.set_limit(on, 5, ME)
    if text.startswith('{"'):  # this workspace's part is damaged, else the whole file
        text = json.dumps({config._perm_key(on): json.loads(text)})
    managercost._path().write_text(text)
    assert managercost.today(on)["state"] == "full"
    with pytest.raises(Refused, match="cannot be read"):
        managercost.reserve(on, "low", 0.1)
    assert managercost._path().read_text() == text


def test_off_and_on_again_is_no_new_day(on):
    managercost.set_limit(on, 1, ME)
    managercost.reserve(on, "low", 0.9)
    managerservice.switch(on, False, ME)
    managerservice.switch(on, True, ME)
    assert managercost.today(on)["used"] == 0.9


def test_a_start_that_does_not_fit_asks_even_on_alone(on, costs, starts_ok, monkeypatch):
    started = starts_ok
    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")
    monkeypatch.setattr(usage, "_base", lambda *a: on)
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    managerrights.set_level(on, "low", "alone", ME)
    managercost.set_limit(on, 5, ME)
    a, b = (tickets.create(on, n, ME) for n in ("Price list", "Opening hours"))
    for t in (a, b):
        tickets.set_status(on, t["id"], "ready", ME)
    wish = {"action": "start", "why": "It is next."}
    rows = managerrights.handle(on, "low", [{**wish, "ticket": a["key"]}], outside=False)
    assert [r["how"] for r in rows] == ["alone"] and started == [a["id"]]
    costs[a["id"]] = 2.5
    rows = managerrights.handle(on, "low", [{**wish, "ticket": b["key"]}], outside=False)
    assert [r["how"] for r in rows] == ["asked"] and started == [a["id"]]


def test_a_reached_limit_holds_even_with_the_money_line_off(on, costs, starts_ok):
    managerrights.set_level(on, "low", "alone", ME)
    managerrights.set_always(on, "money", False, ME)
    managercost.set_limit(on, 1, ME)
    managercost.reserve(on, "low", 1.0)
    t = tickets.create(on, "Price list", ME)
    tickets.set_status(on, t["id"], "ready", ME)
    rows = managerrights.handle(
        on, "low", [{"action": "start", "ticket": t["key"], "why": "Next."}], outside=False
    )
    assert [r["how"] for r in rows] == ["asked"] and starts_ok == []


def test_the_command_line_shows_and_sets_it(on, run):
    assert "It uses no AI" in run("manager", "limit")[1]
    code, out, _ = run("manager", "limit", "5", "--by", ME)
    assert code == 0 and "$0.00 of $5" in out and managercost.limit(on) == 5
    managercost.reserve(on, "low", 5.0)
    out = run("manager", "cost")[1]
    assert "limit of $5 for today is reached" in out and "Ready work runs low: $5.00" in out
    assert "limit of $5" in run("manager", "status")[1]
    assert json.loads(run("manager", "cost", "--json")[1])["state"] == "full"
    assert "Limit set to $5 a day by human:t" in run("manager", "record")[1]


def test_a_run_leaves_the_room_held_for_helpers(on, costs, starts_ok):
    managercost.set_limit(on, 5, ME)
    tid = tickets.create(on, "Work", by=ME)["id"]
    managercost.follow(on, tid, "low", alone=True)
    assert managercost.reserve(on, "low", 2.5) is False  # 3 dollars are held for the helper
    managercost.release(on, tid)
    assert managercost.reserve(on, "low", 2.5) is True


def test_the_limit_is_watched_with_the_manager_switched_off(on, costs, monkeypatch):
    managercost.set_limit(on, 5, ME)
    managerservice.switch(on, False, ME)
    monkeypatch.setattr(managercost, "at_work", lambda root: True)
    held = []
    monkeypatch.setattr(managercost, "hold", lambda root: held.append(1))
    assert ownpasses.wanted(on, "manager") is True
    assert managerservice.wants_pass(on) is True
    managerservice.run(on)
    assert held


def test_no_helper_starts_above_the_limit_with_the_money_line_off(on, costs, starts_ok, monkeypatch):
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    managerservice.TASKS.setdefault("low", managerservice.Task("low", "Low", 60, (), lambda root, now: []))
    managercost.set_limit(on, 2, ME)  # less than one helper may cost
    managerrights.set_level(on, "low", "alone", ME)
    managerrights.set_always(on, "money", False, ME)
    t = tickets.create(on, "Price list", ME, ready=True)
    wish = {"action": "start", "ticket": t["key"], "why": "ready"}
    assert managerrights.handle(on, "low", [wish], outside=False)[0]["how"] == "asked"
    assert starts_ok == []


def test_a_second_start_on_a_ticket_holds_its_own_room(on, costs, monkeypatch):
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    managercost.set_limit(on, 20, ME)
    t = tickets.create(on, "Price list", ME)["id"]
    managercost.follow(on, t, "low", alone=True)
    costs[t] = 5.0
    managercost.follow(on, t, "low", alone=True)
    now = managercost.today(on)
    assert (now["used"], now["held"]) == (5.0, 3.0)


def test_a_ticket_that_still_waits_to_start_keeps_its_room_overnight(on, costs, monkeypatch):
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    managercost.set_limit(on, 20, ME)
    config.set_dispatcher(on, True)
    t, u = (tickets.create(on, n, ME)["id"] for n in ("Price list", "Opening hours"))
    tickets.set_status(on, t, "ready", ME)
    for x in (t, u):
        managercost.follow(on, x, "low", alone=True)
    monkeypatch.setattr(tickets, "local_day", lambda at=None: "2099-01-01")
    assert managercost.today(on)["held"] == 3.0  # the one in Backlog starts nothing


def test_a_helper_starts_the_chat_only_with_room_under_the_limit(on, costs, monkeypatch):
    mid = tickets.ensure_manager(on, ME)
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: agent != "blind")
    helper = {"on": True}
    monkeypatch.setattr(tickets, "acting_by_helper", lambda: helper["on"])
    with pytest.raises(Refused, match="Only a person"):
        manager.before_start(on, mid, ME)
    helper["on"] = False
    managercost.set_limit(on, 5, ME)
    helper["on"] = True
    with pytest.raises(Refused, match="Only a person"):
        manager.before_start(on, mid, ME, "blind")  # the tool it would run on, not the usual one
    manager.before_start(on, mid, ME)
    managercost.reserve(on, "low", 3.0)
    with pytest.raises(Refused, match="Only a person"):
        manager.before_start(on, mid, ME)
    monkeypatch.setattr(tickets, "acting_by_helper", lambda: False)
    manager.before_start(on, mid, ME)
