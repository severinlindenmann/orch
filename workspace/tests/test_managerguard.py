"""ORCH-4695, the outside security review of 26 Dec: ways to give the Manager more than a person gave it."""

import shlex
import shutil
import sys
import threading

import pytest
from fakes import helper_on

from orch import (
    brake,
    config,
    manager,
    managercost,
    managerrights,
    managerservice,
    people,
    runs,
    runs_live,
    tickets,
    usage,
    watchdog,
)
from orch.errors import Refused

ME = "human:t"


@pytest.fixture
def on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, True, ME)
    return proj


@pytest.fixture
def room(on, monkeypatch):
    """Tickets start by themselves, orch can count, one helper may cost 3 dollars."""
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    config.set_dispatcher(on, True)
    managercost.set_limit(on, 100, ME)
    return on


@pytest.fixture
def starts(monkeypatch):
    out = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: out.append(tid) or {"run": "r_1"})
    return out


def _by_hand(root, text):
    """What a helper, or a folder from somewhere else, can write."""
    config.path(root).parent.mkdir(exist_ok=True)
    config.path(root).write_text(text, encoding="utf-8")


def _todo(root, title="Price list"):
    return tickets.create(root, title, ME, ready=True)


def _wish(t, action="start"):
    return {"action": action, "ticket": t["key"], "why": "It is next."}


def _handle(root, *wishes, task="low"):
    return managerrights.handle(root, task, list(wishes), outside=False)


def _ask(root, t):
    return next(q["id"] for q in tickets.load(root, t["id"])["questions"] if q["answer"] is None)


def _yes(root, t, word="Start the helper"):
    tickets.answer(root, t["id"], _ask(root, t), word, ME, "dashboard", person=True)


# ---- 1: the switch from before covers its own job ----------------------------------------------------------


def test_the_older_switch_gives_alone_for_the_move_only(room, starts):
    config.set_ready_low(room, "3")
    assert managerrights.level(room, "low") == "alone"
    move, start = tickets.create(room, "Opening hours", ME), _todo(room)
    got = _handle(
        room,
        _wish(move, "ready"),
        _wish(start),
        {"action": "ticket", "say": "Buy a new domain"},
        {"action": "anything", "say": "Tidy the shop"},
    )
    assert [(r["action"], r["how"]) for r in got] == [
        ("ready", "alone"),
        ("start", "asked"),
        ("ticket", "asked"),
        ("other", "asked"),
    ]
    assert starts == [] and tickets.load(room, move["id"])["status"] == "ready"


def test_the_older_switch_does_not_cover_a_reminder(room, monkeypatch):
    config.set_ready_low(room, "3")
    t = _todo(room)
    tickets.set_status(room, t["id"], "active", ME)
    helper_on(monkeypatch, lambda root, tid: True)
    sent = []
    monkeypatch.setattr(runs_live, "send", lambda *a, **k: sent.append(a))
    assert _handle(room, _wish(t, "remind"))[0]["how"] == "asked" and sent == []


def test_the_owner_can_give_the_task_itself_alone(room, starts):
    config.set_ready_low(room, "3")
    assert managerrights.set_level(room, "low", "alone", ME) == ["low"]  # said Alone before, for the move
    t = _todo(room)
    assert _handle(room, _wish(t))[0]["how"] == "alone" and starts == [t["id"]]


# ---- 2 and 4: a line in the file makes it stricter, never wider --------------------------------------------


def test_a_file_written_by_hand_turns_nothing_on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    _by_hand(
        proj,
        '[manager]\non = true\nlimit_usd = 500\ntask_low = "alone"\nalways = "-money,-prod,-del,-out,-self"\n'
        "[workflow]\nwatchdog = true\n",
    )
    assert not managerservice.is_on(proj) and not config.watchdog_on(proj)
    assert "only a person turns it on" in managerservice.status(proj)["words"]
    assert managercost.limit(proj) == 0 and managerrights.always(proj) == set(managerrights.ALWAYS)
    assert managerrights.level(proj, "low") == "ask" and managerrights.level(proj, "watchdog") == "tell"
    assert watchdog.run_pass(proj) == {"skipped": "off"}


def test_a_file_written_by_hand_counts_where_it_is_stricter(on):
    managercost.set_limit(on, 50, ME)
    managerrights.set_level(on, "low", "alone", ME)
    managerrights.set_always(on, "money", False, ME)
    _by_hand(on, '[manager]\non = true\nlimit_usd = 5\ntask_low = "tell"\ntask_git = "off"\n')
    assert managercost.limit(on) == 5 and managerrights.level(on, "low") == "tell"
    assert managerrights.level(on, "git") == "off" and "money" in managerrights.always(on)
    _by_hand(on, "[manager]\non = false\n")
    assert not managerservice.is_on(on)


def test_off_written_by_hand_does_not_free_what_the_manager_holds_back(on):
    """Off gives some jobs more rights again, so only a person's command does that."""
    from orch import managerparts

    managerrights.set_level(on, "git", "tell", ME)
    _by_hand(on, '[manager]\non = false\ntask_git = "tell"\n')
    assert not managerservice.is_on(on) and managerparts.holds(on, "git")
    assert "orch manager off" in managerservice.status(on)["words"]
    managerservice.switch(on, False, ME)
    assert not managerparts.holds(on, "git")


def test_a_line_taken_out_of_the_file_does_not_widen(on):
    managerrights.set_level(on, "git", "off", ME)
    _by_hand(on, "[manager]\non = true\n")
    assert managerrights.level(on, "git") == "off"  # its start value is Alone


def test_what_the_owner_lowered_does_not_come_back_through_the_file(on):
    managercost.set_limit(on, 50, ME)
    _by_hand(on, "[manager]\non = true\nlimit_usd = 5\n")
    assert managercost.set_limit(on, 5, ME)  # the same number as the file: still the owner's word
    _by_hand(on, "[manager]\non = true\nlimit_usd = 50\n")
    assert managercost.limit(on) == 5


def test_off_after_an_off_by_hand_ends_the_persons_on(on):
    managerrights.set_level(on, "watchdog", "alone", ME)
    _by_hand(on, "[manager]\non = true\n[workflow]\nwatchdog = false\n")
    managerrights.set_level(on, "watchdog", "tell", ME)
    _by_hand(on, "[manager]\non = false\n[workflow]\nwatchdog = true\n")
    assert not config.watchdog_on(on)
    managerservice.switch(on, False, ME)
    _by_hand(on, "[manager]\non = true\n")
    assert not managerservice.is_on(on)


def test_the_record_is_forgotten_with_the_workspace():
    from orch import workspace_move

    assert {config._by_person_file().name, managercost._path().name} <= set(workspace_move.FOLDER_KEYED)


def test_another_workspace_or_no_record_gives_nothing(on, tmp_path):
    config._by_person_file().write_text("{broken", encoding="utf-8")
    assert not managerservice.is_on(on) and managercost.limit(on) == 0


def test_a_switch_that_came_with_copied_files_does_not_count(on, tmp_path):
    """Condition of release 108: On travels in config.toml, the person's word stays with this workspace."""
    from orch import ownpasses

    assert ownpasses.wanted(on, "manager")
    copy = tmp_path / "copy"
    shutil.copytree(on, copy, symlinks=True)
    assert config.file_switch(copy, "manager", "on", False) is True  # the copied file still says On
    assert not config.manager_on(copy) and not managerservice.is_on(copy)
    assert not ownpasses.wanted(copy, "manager")
    managerservice.switch(copy, True, ME)  # a person says it there too: now it counts
    assert config.manager_on(copy) and ownpasses.wanted(copy, "manager")


def test_a_copy_on_another_computer_does_not_count(on, tmp_path, monkeypatch):
    """The same folder path, another orch home: nobody turned it on there."""
    from orch import addons, ownpasses

    monkeypatch.setattr(addons, "home", lambda: tmp_path / "other-home")
    assert not config.manager_on(on) and not ownpasses.wanted(on, "manager")


def _anna(root):
    people.turn_on(root, "Severin", by=ME)
    people.add(root, "Anna", ["write", "decide", "start"], by=ME)
    return "human:" + next(p["id"] for p in people.load(root)["people"] if p["name"] == "Anna")


@pytest.mark.parametrize("manager", [True, False])
def test_only_the_owner_turns_the_watchdog_on(proj, monkeypatch, run, manager):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, manager, ME)
    anna = _anna(proj)
    code, _, err = run("config", "set", "workflow.watchdog", "on", "--by", anna)
    assert code == 2 and "Only the owner" in err and not config.watchdog_on(proj)
    assert run("config", "set", "workflow.watchdog", "on", "--by", ME)[0] == 0 and config.watchdog_on(proj)
    assert run("config", "set", "workflow.watchdog", "off", "--by", anna)[0] == 0  # stricter: anyone
    assert not config.watchdog_on(proj)


# ---- 3: the always-ask list --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["", ",", " ", "-", "money,del", "-nothing", "-money,,", "money,-money", 5, True]
)
def test_only_a_line_named_as_off_is_off(on, bad):
    config.set_by_person(on, "manager", "always", bad)
    assert managerrights.always(on) == set(managerrights.ALWAYS)


def test_the_owner_turns_lines_off_one_by_one_and_on_again(on):
    for n, line in enumerate(managerrights.ALWAYS, 1):
        assert managerrights.set_always(on, line, False, ME)
        assert len(managerrights.always(on)) == len(managerrights.ALWAYS) - n
    assert managerrights.set_always(on, "del", True, ME) and managerrights.always(on) == {"del"}


# ---- 5: the limit a day ------------------------------------------------------------------------------------


def _two_asked(root, monkeypatch, limit):
    managerrights.set_level(root, "low", "ask", ME)
    rows = [_todo(root, x) for x in ("Price list", "Opening hours")]
    assert [r["how"] for r in _handle(root, *map(_wish, rows))] == ["asked", "asked"]
    managercost.set_limit(root, limit, ME)
    return rows


def test_two_yeses_at_once_never_share_the_room_of_one(room, starts, monkeypatch):
    managercost.set_limit(room, 5, ME)
    rows = _two_asked(room, monkeypatch, 5)
    real, both = managerrights._why_over, threading.Barrier(2, timeout=20)

    def checked(*a):  # both have passed every check before either goes on
        out = real(*a)
        both.wait()
        return out

    monkeypatch.setattr(managerrights, "_why_over", checked)
    qs = [_ask(room, t) for t in rows]
    asked = [
        threading.Thread(
            target=tickets.answer, args=(room, t["id"], q, "Start the helper", ME, "dashboard"),
            kwargs={"person": True},
        )
        for t, q in zip(rows, qs, strict=True)
    ]  # fmt: skip
    [x.start() for x in asked], [x.join() for x in asked]
    assert len(starts) == 1
    left = next(t for t in rows if t["id"] not in starts)
    assert "has no room" in tickets.load(room, left["id"])["history"][-1]["text"]
    assert managercost.today(room)["held"] == 3.0


def test_a_yes_while_the_day_is_full_starts_nothing(room, starts, monkeypatch):
    managercost.set_limit(room, 5, ME)
    managercost.reserve(room, "low", 5.0)
    t, _ = _two_asked(room, monkeypatch, 5)  # asked because of the money, so "money" is on the question
    _yes(room, t)
    assert starts == [] and "Raise the limit" in tickets.load(room, t["id"])["history"][-1]["text"]
    assert managercost.today(room)["held"] == 0


def test_a_later_start_nobody_said_yes_to_stops_at_the_limit(room, monkeypatch):
    t = _todo(room)["id"]
    managercost.follow(room, t, "low", alone=False)
    managercost.follow(room, t, "low", alone=True)
    up = {t}
    helper_on(monkeypatch, lambda root, tid: tid in up)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, **k: up.discard(tid) or True)
    managercost.reserve(room, "low", 97.0)
    monkeypatch.setattr(managercost, "_costs", lambda root, tids: dict.fromkeys(tids, 5.0))
    assert managercost.hold(room)["stopped"] and up == set()


def test_nothing_in_the_workspace_gives_the_day_back(room):
    managercost.set_limit(room, 5, ME)
    t = _todo(room)["id"]
    managercost.follow(room, t, "low", alone=True, room=True)
    shutil.rmtree(managerservice._dir(room))
    assert managercost.today(room)["held"] == 3.0
    with pytest.raises(managercost.NoRoom):
        managercost.follow(room, _todo(room, "Opening hours")["id"], "low", alone=True, room=True)


def test_a_helper_that_still_runs_keeps_its_room(room, monkeypatch):
    t = _todo(room)["id"]
    managercost.follow(room, t, "low", alone=True)
    helper_on(monkeypatch, lambda root, tid: tid == t)
    tickets.set_status(room, t, "review", ME)
    assert managercost.today(room)["held"] == 3.0
    helper_on(monkeypatch, lambda root, tid: False)
    assert managercost.today(room)["held"] == 0


def test_a_helper_never_costs_nothing(on, monkeypatch):
    monkeypatch.setattr(usage, "estimate_range", lambda root: {"cost": [0, 0]})
    assert managercost._helper_most(on) == managercost.HELPER_USD


def test_a_start_that_fails_gives_back_only_its_own_room(room, monkeypatch):
    t = _todo(room)
    managercost.follow(room, t["id"], "low", alone=True)
    was = managercost._read(room)["helpers"]
    managerrights.set_level(room, "low", "ask", ME)
    _handle(room, _wish(t))

    def refuse(*a, **k):
        raise Refused("No agent here.")

    monkeypatch.setattr(runs, "start", refuse)
    _yes(room, t)
    assert managercost._read(room)["helpers"] == was  # and the yes that led to nothing is gone


# ---- 6: off and pause --------------------------------------------------------------------------------------


@pytest.fixture
def waits(room, monkeypatch):
    """A start of the Manager's that waits in line for a free place."""
    config.add_agent(room, "sleeper", f"{shlex.quote(sys.executable)} -c pass {{prompt}}", approve=True)
    config.set_key(room, "workspace", "agent", "sleeper")
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_full", lambda root: 1)
    managerrights.set_level(room, "low", "alone", ME)
    t = _todo(room)
    got = _handle(room, _wish(t))[0]
    assert got.get("error") is None and got["text"] == "Helper waits in line for a free place"
    assert [x for x, _ in runs_live.waiting_line(room)] == [t["id"]]
    return t


@pytest.mark.parametrize(
    "stop",
    [
        lambda root: managerservice.switch(root, False, ME),
        lambda root: brake.pause(root, ME),
        lambda root: managerrights.set_level(root, "low", "off", ME),
        lambda root: managerrights.set_level(root, "low", "ask", ME),
        lambda root: managercost.set_limit(root, 0, ME),
    ],
    ids=["off", "pause", "task off", "task asks", "no limit"],
)
def test_what_is_stopped_leaves_the_line(room, waits, stop):
    stop(room)
    assert runs_live.waiting_line(room) == []
    assert "no longer waits" in tickets.load(room, waits["id"])["history"][-1]["text"]
    assert managercost._read(room)["helpers"][waits["id"]]["most"] == 0
    assert tickets.load(room, waits["id"])["status"] == "ready"


def test_alone_taken_out_of_the_file_ends_the_start_too(room, waits):
    config.set_ready_low(room, "3")  # still Alone, but only for the move
    text = config.path(room).read_text(encoding="utf-8")
    _by_hand(room, text.replace('task_low = "alone"', ""))
    assert managerrights.level(room, "low") == "alone"
    assert managerservice.drop_waiting(room) == [waits["id"]]


@pytest.mark.parametrize("off", [True, False])
def test_a_helper_starts_no_chat_while_the_manager_is_off(room, monkeypatch, off):
    if off:
        managerservice.switch(room, False, ME)
    tid = tickets.ensure_manager(room, ME)
    manager.before_start(room, tid, ME)  # a person may
    monkeypatch.setenv("ORCH_RUN", "r_1")
    if off:
        with pytest.raises(Refused, match="only a person starts its chat"):
            runs.start(room, tid, "agent:unknown")
    else:
        manager.before_start(room, tid, ME)


def test_a_start_asks_the_switch_again_when_it_begins(room, waits, monkeypatch):
    began = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: began.append(tid))
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    monkeypatch.setattr(runs_live, "auto_hold", lambda *a: None)
    text = config.path(room).read_text(encoding="utf-8")
    _by_hand(room, text.replace("on = true", "on = false"))  # no command said so: nothing took it out
    assert runs_live.waiting_line(room)
    assert runs_live.start_waiting(room) == [] and began == [] and runs_live.waiting_line(room) == []


def test_no_start_of_the_manager_begins_while_it_is_off(room, waits):
    managerservice.switch(room, False, ME)
    with pytest.raises(Refused, match="the Manager is off"):
        runs.start(room, waits["id"], runs_live.MANAGER_BY)
    with pytest.raises(Refused, match="the Manager is off"):  # switched off after the first look
        with runs_live.auto_place(room, waits["id"], runs_live.MANAGER_BY, lambda why: None):
            raise AssertionError("it began")


def test_a_start_a_person_asked_for_too_stays_in_line(room, waits):
    with pytest.raises(runs.Busy):
        runs.start(room, waits["id"], ME)
    managerservice.switch(room, False, ME)
    assert [x for x, _ in runs_live.waiting_line(room)] == [waits["id"]]


def test_the_persons_start_takes_the_place_with_their_phone(room, waits, monkeypatch):
    monkeypatch.setattr(people, "acting_phone", lambda: "ph_1")
    with pytest.raises(runs.Busy):
        runs.start(room, waits["id"], ME)
    (i,) = runs.undelivered(room, waits["id"])
    assert i["by"] == ME and i["phone"] == "ph_1" and "own" not in i


def test_it_leaves_the_line_too_when_a_tool_named_the_start(room, monkeypatch):
    """The background service can run inside an agent tool: the line then names the tool."""
    monkeypatch.setattr(runs_live, "refuse_managed", lambda *a: None)
    t = _todo(room)
    managercost.follow(room, t["id"], "low", alone=True)
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    runs_live._queue_for_slot(room, t["id"], runs_live.MANAGER_BY, "Work")
    assert runs.undelivered(room, t["id"])[0]["by"] == "agent:claude"
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(room, False, ME)
    assert runs_live.waiting_line(room) == []


def test_a_yes_to_an_earlier_start_does_not_carry_a_later_one(room, waits):
    managercost.follow(room, waits["id"], "low", alone=False)  # said yes once
    managercost.follow(room, waits["id"], "low", alone=True)
    managerrights.set_level(room, "low", "ask", ME)
    assert runs_live.waiting_line(room) == []


@pytest.mark.parametrize("manager", [True, False])
def test_the_watchdogs_start_leaves_the_line_with_its_switch(room, manager):
    managerservice.set_watchdog(room, True, ME)
    t = _todo(room)
    managercost.follow(room, t["id"], "watchdog", alone=True)
    if not manager:
        managerservice.switch(room, False, ME)
    runs_live._queue_for_slot(room, t["id"], watchdog.BY, "Work")
    assert managerservice.drop_waiting(room) == []
    managerservice.set_watchdog(room, False, ME)
    assert runs_live.waiting_line(room) == []
    with pytest.raises(Refused, match="No helper started"):
        runs.start(room, t["id"], watchdog.BY)


def test_turned_off_in_the_moment_it_acts_does_nothing(room, monkeypatch):
    managerrights.set_level(room, "low", "alone", ME)
    t = tickets.create(room, "Opening hours", ME)
    real = managerrights._row

    def late(*a):
        managerservice.switch(room, False, ME)
        return real(*a)

    monkeypatch.setattr(managerrights, "_row", late)
    assert _handle(room, _wish(t, "ready"))[0]["how"] == "failed"
    assert tickets.load(room, t["id"])["status"] == "open"


# ---- 7 -----------------------------------------------------------------------------------------------------


def test_undo_needs_the_right_to_change_tickets(on):
    managerrights.set_level(on, "low", "alone", ME)
    did = _handle(on, _wish(tickets.create(on, "Price list", ME), "ready"))[0]
    managerservice.note(on, {"why": "clock", "task": "low", "did": [did]})
    anna = _anna(on)
    people.set_rights(on, anna.removeprefix("human:"), ["decide"], by=ME)
    with pytest.raises(Refused, match="may not change tickets"):
        managerrights.undo(on, did["id"], anna)


def test_a_dispatcher_switch_that_came_with_the_files_gives_the_manager_no_starts(proj):
    """ORCH-5821 with ORCH-4695: tickets start by themselves only where a person turned that on here."""
    t = {"id": "01X", "title": "x", "status": "ready"}
    config.set_key(proj, "workflow", "dispatcher", True)
    assert managerrights._starts_most(proj, t) == "ask"
    config.set_dispatcher(proj, True, by="human:test")
    assert managerrights._starts_most(proj, t) == "alone"
