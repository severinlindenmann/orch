"""ORCH-4697: what the Manager page and the report on Home read."""

import json
import time

import pytest

from orch import managercost, managerrights, managerservice, managerview, tickets

ME = "human:t"


@pytest.fixture
def on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, True, ME)
    return proj


def _ready(proj, t):
    wish = {"action": "ready", "ticket": t["key"], "why": "Next."}
    did = managerrights.handle(proj, "low", [wish], outside=False)
    managerservice.note(proj, {"task": "low", "why": "clock", "ok": True, "found": [], "did": did})
    return did


def test_off_shows_the_choices_and_nothing_else(proj):
    d = managerview.view(proj)
    assert d["on"] is False and d["state"] == "off" and d["needs"] == [] and d["did"] == []
    assert [t["id"] for t in d["tasks"]] == ["questions", "low"] and d["cost"]["limit"] == 0
    assert all(x["on"] for x in d["always"]) and tickets.manager_id(proj) is None  # looking makes nothing


def test_a_task_that_only_tells_offers_no_more(on):
    managerrights.set_level(on, "all", "alone", ME)
    rows = {t["id"]: t for t in managerview.view(on)["tasks"]}
    assert rows["questions"]["levels"] == ["off", "tell"] and rows["questions"]["may"] == "tell"
    assert rows["low"]["may"] == "alone" and list(rows["low"]["levels"]) == list(managerrights.LEVELS)


def test_a_question_stands_under_needs_you_with_what_an_answer_needs(on):
    t = tickets.create(on, "Price list", ME)
    managerrights.set_level(on, "low", "ask", ME)
    _ready(on, t)
    d = managerview.view(on)
    (q,) = d["needs"]
    assert q["ticket"] == t["id"] and q["options"] == ["Move it", "Not now"] and q["why"] == "Next."
    assert len(q["digest"]) == 64 and d["did"] == []


def test_what_it_did_can_be_undone_once(on):
    t = tickets.create(on, "Price list", ME)
    managerrights.set_level(on, "low", "alone", ME)
    (row,) = _ready(on, t)
    d = managerview.view(on)
    assert d["done"] == 1 and d["did"][0]["undo"] is True and d["did"][0]["key"] == t["key"]
    managerrights.undo(on, row["id"], ME)
    d = managerview.view(on)
    assert d["done"] == 0 and d["did"][0]["undone"] is True and d["did"][0]["undo"] is False


def test_the_last_look_the_next_one_and_the_cost(on):
    managercost.set_limit(on, 5, ME)
    managercost.reserve(on, "low", 0.4)
    now = time.time()
    managerservice.look(on, "questions", "clock", now)
    d = managerview.view(on, now)
    assert managerservice._epoch(d["next_at"]) - managerservice._epoch(d["looked_at"]) == 3600
    assert {t["id"]: t["cost"] for t in d["tasks"]} == {"questions": 0, "low": 0.4}


def test_the_reached_limit_is_in_what_it_did(on):
    managercost.set_limit(on, 1, ME)
    managercost.reserve(on, "low", 1.0)
    managercost.hold(on)
    assert managerview.view(on)["did"][0]["how"] == "limit"


def test_the_command_line_gives_the_same(on, run):
    page = json.loads(run("manager", "status", "--json")[1])["page"]
    assert page["on"] is True and {"needs", "did", "tasks", "always", "cost"} <= set(page)
