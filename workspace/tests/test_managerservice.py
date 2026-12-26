"""ORCH-4694: the Manager as a service: on or off per workspace, its tasks checked without AI by clock and by
event, every look on record, and a stopped one reported with the time."""

import json
import time
from datetime import datetime

import pytest

from orch import brake, config, feed, managerservice, ownpasses, procs, runs, tickets
from orch.errors import Refused

HOUR = 3600


@pytest.fixture(autouse=True)
def sample_only(monkeypatch):
    """These tests are about the service itself, with its first task as the sample."""
    # another table, not lines taken out of this one: they would come back in another order for the next test
    monkeypatch.setattr(managerservice, "TASKS", {"questions": managerservice.TASKS["questions"]})


@pytest.fixture
def began(proj, monkeypatch):
    """The background starts, recorded instead of made."""
    out = []
    monkeypatch.setattr(
        procs, "background_start", lambda root, argv, **kw: out.append(argv[argv.index("orch") + 1 :]) or True
    )
    return out


def _on(proj, at=None):
    return managerservice.switch(proj, True, "human:t", now=at)


def _ticket(proj, title="Export", question=None, by="human:t"):
    t = tickets.create(proj, title, by)
    if question:
        tickets.ask(proj, t["id"], question, ["Yes", "No"], None, by)
    return t


def _tried(rows):
    return [(r.get("task"), r["why"]) for r in rows if "task" in r]


def test_it_is_off_until_a_person_turns_it_on(proj, began):
    now = time.time()
    assert managerservice.status(proj)["state"] == "off"
    assert managerservice.due(proj, now) == []
    assert ownpasses.ask(proj, "automation", now=now)["started"] == []
    with pytest.raises(Refused, match="Only a person"):
        managerservice.switch(proj, True, "agent:claude")
    assert not managerservice.is_on(proj)
    assert _on(proj)["changed"] is True and config.manager_on(proj)
    assert _on(proj)["changed"] is False
    for job in ("git", "account"):  # on Alone, as they start: off gives no job more rights
        config.set_by_person(proj, "manager", f"task_{job}", "alone")
    assert managerservice.switch(proj, False, "agent:claude")["changed"] is True  # then anyone may
    assert managerservice.due(proj, now) == [] and managerservice.look(proj, "questions", "you") is None


def test_the_command_line_switches_it_and_refuses_a_helper(proj, run, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    code, _, err = run("manager", "on", "--by", "human:t")
    assert code == 2 and "Only a person" in err and not config.manager_on(proj)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    code, out, _ = run("manager", "on", "--by", "human:t")
    assert code == 0 and "The Manager is on." in out and config.manager_on(proj)
    assert "Questions that wait" in run("manager", "tasks")[1]
    assert "nothing found" in run("manager", "check", "questions")[1]
    assert "Turned on by human:t" in run("manager", "record")[1]
    assert json.loads(run("manager", "status", "--json")[1])["service"]["state"] == "running"
    assert run("manager", "off", "--by", "human:t")[0] == 0 and not config.manager_on(proj)
    code, _, err = run("manager", "check", "questions")
    assert code == 2 and "orch manager on" in err


def test_a_helper_never_starts_a_look(proj, run, monkeypatch):
    _on(proj)
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    code, _, err = run("manager", "check", "questions", "--by", "human:t")
    assert code == 2 and "Only a person" in err and _tried(managerservice.record(proj)) == []


def test_the_sample_task_runs_by_the_clock(proj):
    now = time.time()
    _on(proj, now)
    assert managerservice.due(proj, now) == [("questions", "clock")]
    managerservice.run(proj, now)
    assert managerservice.due(proj, now + 60) == []
    assert managerservice.due(proj, now + HOUR) == [("questions", "clock")]


def test_the_sample_task_runs_by_an_event_after_a_short_pause(proj):
    now = time.time() - HOUR / 2
    _on(proj, now)
    managerservice.run(proj, now)
    t = _ticket(proj, question="Which colour?")
    soon = time.time()
    managerservice.run(proj, now + 60)  # asked within the pause: not yet
    assert len(_tried(managerservice.record(proj))) == 1
    looks = managerservice.run(proj, soon)["looks"]
    assert [(x["why"], x["count"]) for x in looks] == [("event", 1)]
    assert looks[0]["new"] == looks[0]["found"] and t["key"] in looks[0]["found"][0]
    assert looks[0]["did"] == []
    assert managerservice.due(proj, soon + managerservice.PAUSE_BETWEEN) == []  # the same event once
    later = managerservice.run(proj, soon + HOUR)["looks"][0]
    assert later["count"] == 1 and later["new"] == []  # still waiting, not new


def test_its_own_lines_never_wake_it(proj):
    now = time.time() - HOUR / 2
    _on(proj, now)
    managerservice.run(proj, now)
    _ticket(proj, question="From the Manager?", by=managerservice.BY)
    assert managerservice.due(proj, time.time()) == []
    since = datetime.fromtimestamp(now).astimezone()
    assert any(e["kind"] == "question" for e in feed.changes(proj, since, skip_by="nobody"))


def test_one_look_at_a_time(proj):
    _on(proj)
    with managerservice._lock(proj, "task-questions", 0.0) as got:
        assert got and managerservice.look(proj, "questions", "you") is None
    assert managerservice.look(proj, "questions", "you")["ok"]


def test_a_check_that_fails_and_one_that_never_ended_are_on_record(proj, monkeypatch):
    _on(proj)

    def boom(root, now):
        raise ValueError("no such file")

    task = managerservice.TASKS["questions"]
    monkeypatch.setitem(
        managerservice.TASKS, "questions", managerservice.Task(task.id, task.title, task.every, task.on, boom)
    )
    assert managerservice.look(proj, "questions", "you")["error"] == "ValueError: no such file"
    with managerservice._change(proj) as state:  # as a killed pass leaves it
        state["tasks"]["questions"]["running"] = {"at": time.time(), "why": "clock"}
    managerservice.look(proj, "questions", "you")
    assert [r.get("error") for r in managerservice.record(proj)][-2] == "This look did not end."


def test_the_record_stays_short_and_skips_a_broken_line(proj, monkeypatch):
    monkeypatch.setattr(managerservice, "KEEP_LINES", 3)
    _on(proj)
    for _ in range(5):
        managerservice.look(proj, "questions", "you")
    assert len(managerservice.record(proj)) == 3
    with (runs.run_dir(proj) / "manager" / "record.jsonl").open("a", encoding="utf-8") as f:
        f.write("{half")
    assert len(managerservice.record(proj)) == 3


def test_the_service_starts_its_pass_only_when_a_task_is_due(proj, began):
    now = time.time()
    _on(proj, now)
    assert ownpasses.ask(proj, "automation", now=now)["started"] == ["manager"]
    assert began == [["run", "own-passes", "--run", "manager", "--json"]]
    assert ownpasses.run(proj, "manager")["result"]["looks"]
    assert ownpasses.ask(proj, "automation", now=now + 60)["started"] == []
    brake.pause(proj, "human:t")
    assert ownpasses.ask(proj, "automation", now=now + HOUR)["started"] == []
    assert ownpasses.run(proj, "manager")["ran"] is False
    assert managerservice.status(proj, now + HOUR)["state"] == "paused"


def test_a_stopped_manager_is_reported_with_the_time(proj, began):
    now = time.time() - HOUR
    _on(proj, now)
    ownpasses.ask(proj, "automation", now=now + 30)
    managerservice.run(proj, now + 30)
    assert managerservice.status(proj, now + 90)["state"] == "running"
    gone = managerservice.status(proj, now + HOUR)
    assert gone["state"] == "stopped" and gone["since"] == managerservice._iso(now + 30)
    assert "nothing runs since" in gone["words"] and "orch start" in gone["words"]
    ownpasses.ask(proj, "automation", now=now + HOUR)  # it is back
    gap = [r for r in managerservice.record(proj) if "gap_from" in r]
    assert gap[0]["gap_from"] == managerservice._iso(now + 30)
    assert managerservice.status(proj, now + HOUR + 30)["state"] == "running"


def test_never_started_counts_from_the_switch(proj):
    now = time.time() - HOUR
    _on(proj, now)
    got = managerservice.status(proj, now + HOUR)
    assert got["state"] == "stopped" and got["since"] == managerservice._iso(now)


def test_a_service_that_asks_while_no_look_works_is_stopped_too(proj, began):
    now = time.time() - 2 * HOUR
    _on(proj, now)
    ownpasses.ask(proj, "automation", now=now + 30)
    for n in range(1, 13):  # asked all the time, the pass never gets through
        ownpasses.ask(proj, "automation", now=now + n * 600)
    got = managerservice.status(proj, now + 12 * 600)
    assert got["state"] == "stopped" and "no look at" in got["words"]


def test_switched_on_by_hand_after_an_off_counts_from_then(proj):
    now = time.time() - 2 * HOUR
    _on(proj, now)
    managerservice.switch(proj, False, "human:t", now=now + 60)
    config.set_manager(proj, True)  # a person edits the file
    got = managerservice.status(proj, now + HOUR)
    assert got["since"] == managerservice._iso(now + HOUR)
