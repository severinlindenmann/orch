"""ORCH-5916 (issue 5754): a write core refuses because the ticket is closed is never asked, pass after pass."""

import pytest
from conftest import T, add_ticket, calls

from orch_automation import orchcli
from orch_automation.loop import Scheduler, paused_cause

PAUSED = "The helper could not start: Automation is paused in this workspace."


def _question(**more):
    q = {"id": "q1", "kind": "automation:failure", "text": PAUSED, "answer": None}
    return {**q, "asked_at": "2026-11-01T07:00:00Z", **more}


def _writes(ws):
    return [c["args"] for c in calls(ws) if c["args"][:2] == ["ext", "set"] or "--take-back" in c["args"]]


def _passes(ws):
    scheduler = Scheduler(ws)
    for minute in range(3):
        scheduler.close_paused(T(m=minute))
        scheduler.act_on_answers(T(m=minute))


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_old_questions_on_a_closed_ticket_are_left_alone(ws, status):
    assert paused_cause(PAUSED)
    add_ticket(ws, "t_open0001", status=status, questions=[_question()])
    add_ticket(ws, "t_left0001", status=status, questions=[_question(answer="Leave it")])
    _passes(ws)
    assert _writes(ws) == []


def test_own_question_on_a_closed_ticket_is_still_taken_back(ws):
    # a pass reads a closed ticket only when it holds this add-on's data (ORCH-5741)
    mine = {"automation": {"recurring": True}}
    add_ticket(
        ws, "t_own00001", status="dropped", ext=mine, questions=[_question(asked_by="agent:automation")]
    )
    Scheduler(ws).close_paused(T())
    assert [w[:4] for w in _writes(ws)] == [["ask", "t_own00001", "--take-back", "q1"]]


def test_a_done_ticket_with_an_automation_block_is_still_written(ws):
    add_ticket(
        ws,
        "t_kept0001",
        status="done",
        ext={"automation": {"recurring": True}},
        questions=[_question(answer="Leave it")],
    )
    Scheduler(ws).act_on_answers(T())
    assert [w[:3] for w in _writes(ws)] == [["ext", "set", "t_kept0001"]]


def test_the_closed_rule_is_for_the_loop_only(ws):
    done = {"id": "t_x", "status": "done"}
    assert orchcli.closed_to_loop(done)
    assert not orchcli.closed_to_loop({**done, "ext": {"automation": {}}})
    assert orchcli.closed_to_loop({**done, "status": "dropped", "ext": {"automation": {}}})


def test_a_command_on_a_closed_ticket_is_still_core_s_to_decide(ws):
    add_ticket(ws, "t_off00001", status="dropped", ext={"automation": {"recurring": True}})
    t = orchcli.ticket(ws, "t_off00001")
    orchcli.set_ext(ws, t, by="agent:claude", recurring=False)
    assert [w[:3] for w in _writes(ws)] == [["ext", "set", "t_off00001"]]
