"""ORCH-4694 to ORCH-4700 together: what holds for every task of the Manager, also for the owner's own tasks
and for an action it earned. It never answers or accepts for the person; without permission it only proposes;
what it starts stays under the pause, the starts a day, the limit a day and the places for helpers; a helper
gives it nothing."""

import shlex
import sys
import time

import pytest

from orch import (
    brake,
    config,
    managercost,
    managerearn,
    managerrights,
    managerservice,
    managertasks,
    runs,
    runs_live,
    tickets,
)
from orch.errors import Refused

ME = "human:t"


@pytest.fixture
def on(proj, monkeypatch):
    """The Manager is on, tickets start by themselves, there is room under the limit."""
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    monkeypatch.setattr(managercost, "_helper_most", lambda root: 3.0)
    managerservice.switch(proj, True, ME)
    config.set_dispatcher(proj, True)
    managercost.set_limit(proj, 100, ME)
    return proj


@pytest.fixture
def earned(on):
    """A task on Asks first that may start a helper alone, after enough yes answers."""
    managerrights.set_level(on, "low", "ask", ME)
    for _ in range(managerearn.NEEDED):
        managerearn.yes(on, "low", "start")
    managerearn.allow(on, "low", "start", True, ME)
    return on


@pytest.fixture
def starts(monkeypatch):
    out = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: out.append(tid) or {"run": "r_1"})
    return out


def _todo(root, title="Price list"):
    return tickets.create(root, title, ME, ready=True)


def _handle(root, *wishes, task="low", outside=False):
    return managerrights.handle(root, task, list(wishes), outside=outside)


def _start(t):
    return {"action": "start", "ticket": t["key"], "why": "It is next."}


def _own(root, may):
    return managertasks.add(root, f"Look after the {may} work", "day:08:00", may, "auto", ME)["id"]


# ---- the person's questions and cards ----------------------------------------------------------------------


@pytest.mark.parametrize("mine", [False, True], ids=["orch's task", "own task"])
@pytest.mark.parametrize("action", ["answer", "accept", "done", "approve", "status", "merge"])
def test_it_never_answers_a_question_or_accepts_for_the_person(on, action, mine):
    task = _own(on, "alone") if mine else "low"
    managerrights.set_level(on, task, "alone", ME)
    t = tickets.create(on, "Price list", ME)
    tickets.ask(on, t["id"], "Which list?", ["Old", "New"], "New", "agent:claude")
    tickets.set_status(on, t["id"], "review", ME)
    wish = {"action": action, "ticket": t["key"], "say": "New", "answer": "New", "status": "done"}
    assert [r["how"] for r in _handle(on, wish, task=task)] == ["asked"]
    now = tickets.load(on, t["id"])
    theirs, its = now["questions"]
    assert theirs["answer"] is None and now["status"] == "review"
    assert managerrights.is_ours(its) and its["answer"] is None
    tickets.answer(on, t["id"], its["id"], its["options"][0], ME, "dashboard", person=True)
    now = tickets.load(on, t["id"])  # even its own yes only makes a ticket
    assert now["questions"][0]["answer"] is None and now["status"] == "review"


# ---- without permission it only proposes -------------------------------------------------------------------


@pytest.mark.parametrize("may, how", [("tell", "told"), ("ask", "asked")])
def test_an_own_task_without_permission_starts_and_moves_nothing(on, starts, may, how):
    task = _own(on, may)
    t, back = _todo(on), tickets.create(on, "Opening hours", ME)
    got = _handle(
        on,
        _start(t),
        {"action": "ready", "ticket": back["key"]},
        {"action": "ticket", "say": "Buy a domain"},
        task=task,
    )
    assert [r["how"] for r in got] == [how] * 3 and starts == []
    assert tickets.load(on, back["id"])["status"] == "open"
    assert "Buy a domain" not in [x["title"] for x in tickets.list_all(on)]


def test_an_earned_action_is_this_one_action_of_this_one_task(earned, starts):
    other = _own(earned, "ask")
    t, back = _todo(earned), tickets.create(earned, "Opening hours", ME)
    assert _handle(earned, {"action": "ready", "ticket": back["key"]})[0]["how"] == "asked"
    assert _handle(earned, _start(t), task=other)[0]["how"] == "asked" and starts == []
    assert _handle(earned, _start(_todo(earned, "Contact page")))[0]["how"] == "alone" and len(starts) == 1


# ---- what it starts by an earned permission stays under every limit ----------------------------------------


@pytest.mark.parametrize(
    "limit",
    [
        lambda root: config.set_dispatcher(root, False),
        lambda root: managercost.set_limit(root, 0, ME),
        lambda root: managercost.reserve(root, "low", 99.0),
        lambda root: managerearn.reset(root, "low", "start"),
    ],
    ids=["tickets do not start by themselves", "no limit set", "no room today", "a no since"],
)
def test_an_earned_start_asks_again(earned, starts, limit):
    limit(earned)
    assert _handle(earned, _start(_todo(earned)))[0]["how"] == "asked" and starts == []


def test_an_earned_start_asks_after_words_from_outside(earned, starts):
    assert _handle(earned, _start(_todo(earned)), outside=True)[0]["how"] == "asked" and starts == []


@pytest.mark.parametrize(
    "stop",
    [
        lambda root: brake.pause(root, ME),
        lambda root: managerservice.switch(root, False, ME),
        lambda root: managerrights.set_level(root, "low", "off", ME),
    ],
    ids=["paused", "off", "task off"],
)
def test_an_earned_start_does_nothing_while_it_is_stopped(earned, starts, stop):
    t = _todo(earned)
    stop(earned)
    assert _handle(earned, _start(t)) == [] and starts == []


def test_an_earned_start_stops_at_the_starts_a_day(earned):
    t = _todo(earned)
    now = time.time()
    brake._write(brake._starts_path(earned), {"starts": {t["id"]: [now] * brake.CAP_PER_DAY}, "capped": {}})
    got = _handle(earned, _start(t))[0]
    assert got["how"] == "failed" and "times on its own today" in got["error"]
    assert runs_live.waiting_line(earned) == [] and managercost.today(earned)["held"] == 0


@pytest.fixture
def waits(earned, monkeypatch):
    """An earned start while every place for a helper is taken."""
    config.add_agent(earned, "sleeper", f"{shlex.quote(sys.executable)} -c pass {{prompt}}", approve=True)
    config.set_key(earned, "workspace", "agent", "sleeper")
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_full", lambda root: 1)
    t = _todo(earned)
    assert _handle(earned, _start(t))[0]["text"] == "Helper waits in line for a free place"
    return t


def test_an_earned_start_waits_for_a_free_place(earned, waits):
    assert [x for x, _ in runs_live.waiting_line(earned)] == [waits["id"]]
    assert runs.read(earned, waits["id"]) is None


def test_an_earned_start_in_line_never_begins_once_the_permission_ended(earned, waits):
    managerearn.allow(earned, "low", "start", False, ME)
    with pytest.raises(Refused, match="no longer acts by itself"):
        runs.start(earned, waits["id"], runs_live.MANAGER_BY)
    assert managerservice.drop_waiting(earned) == [waits["id"]] and runs_live.waiting_line(earned) == []


# ---- a helper gives it nothing -----------------------------------------------------------------------------


@pytest.mark.parametrize("helper", ["a tool orch knows", "any tool in a run"])
@pytest.mark.parametrize(
    "words",
    [
        ("add", "--what", "Start everything", "--may", "alone"),
        ("set-up", "quiet", "1:alone"),
        ("set-up", "none"),
        ("alone", "low", "start", "on"),
        ("may", "helpers", "alone"),
        ("may", "reviewer", "alone"),
        ("limit", "500"),
    ],
    ids=" ".join,
)
def test_a_helper_gives_the_manager_nothing_whatever_by_says(on, monkeypatch, run, words, helper):
    for _ in range(managerearn.NEEDED):
        managerearn.yes(on, "low", "start")
    if helper == "any tool in a run":
        monkeypatch.setenv("ORCH_RUN", "r_1")
    else:
        monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    before = config.path(on).read_text(encoding="utf-8")
    for by in (ME, "agent:claude"):
        code, _, err = run("manager", *words, "--by", by)
        assert code == 2, err
    assert config.path(on).read_text(encoding="utf-8") == before
    assert managertasks.specs(on) == [] and not managerearn.granted(on, "low", "start")
    assert managertasks.proposal(on) is not None and managercost.limit(on) == 100


def test_an_earned_permission_written_into_the_file_counts_for_nothing(on, starts):
    managerrights.set_level(on, "low", "ask", ME)
    config.set_key(on, "manager", "alone_low_start", True)
    assert not managerearn.granted(on, "low", "start")
    assert _handle(on, _start(_todo(on)))[0]["how"] == "asked" and starts == []
