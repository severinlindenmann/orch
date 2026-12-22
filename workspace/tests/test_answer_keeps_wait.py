"""ORCH-4859: a question keeps the wait it interrupts and the answer puts it back; an answer starts a helper
only when a helper run of orch asked and the ticket waits on nothing else."""

import json

import pytest

from orch import runs, runs_live, tickets

_REAL_RESUME = runs_live.resume_after_answer  # conftest stubs it in every test (no agent is started)
LATER = "2099-01-05T08:00:00Z"
PAST = "2020-01-05T08:00:00Z"
ME = "human:tester"


@pytest.fixture
def starts(monkeypatch):
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: calls.append(tid) or {"run": "r_x"})
    monkeypatch.setattr(runs_live, "resume_after_answer", _REAL_RESUME)
    return calls


def _ask(run, tid, *extra, helper=None, text="Which way?", by="agent:claude"):
    with pytest.MonkeyPatch.context() as env:
        if helper:  # asked inside a helper run of orch on the ticket `helper`
            env.setenv("ORCH_RUN", "r_asker12345")
            env.setenv("ORCH_TICKET", helper)
        code, out, err = run(
            *("ask", tid, text, "--option", "A", "--option", "B", "--recommend", "A"),
            *(*extra, "--by", by, "--json"),
        )
    assert code == 0, err
    return json.loads(out)


def _answer(run, tid, qid="q1"):
    code, _, err = run("answer", tid, qid, "A", "--by", ME)
    assert code == 0, err


def _wait(run, tid, *how):
    code, _, err = run("wait", tid, *how)
    assert code == 0, err


def _ready(proj, new_ticket, title="Tracking"):
    tid = new_ticket(title)
    tickets.set_status(proj, tid, "ready", ME)
    return tid


def test_a_wait_until_a_time_is_back_after_the_answer_and_no_helper_starts(
    proj, run, new_ticket, starts, validate
):
    tid = _ready(proj, new_ticket)
    _wait(run, tid, "--until", LATER)
    q = _ask(run, tid)
    t = tickets.load(proj, tid)
    assert q["by_run"] is False and t["waiting_on"]["ref"] == "q1"
    assert tickets.active_waits(t) == []  # while the question is open only the answer counts
    validate(t)
    assert "Also waiting until" in run("ticket", "show", tid, "--by", ME)[1]
    _answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "time", "until": LATER}
    assert starts == []


def test_a_wait_on_another_ticket_is_back_after_the_answer(proj, run, new_ticket, starts):
    other, tid = new_ticket("First"), _ready(proj, new_ticket)
    _wait(run, tid, "--on", f"ticket:{other}")
    before = tickets.load(proj, tid)["waiting_on"]
    _ask(run, tid)
    _answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == before and starts == []


def test_a_ticket_in_backlog_goes_back_to_backlog(proj, run, new_ticket, starts, validate):
    tid = new_ticket("Later")
    assert tickets.load(proj, tid)["status"] == "open"
    _ask(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting"
    validate(t)
    _answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and t["waiting_on"] is None and starts == []


def test_several_waits_and_two_questions(proj, run, new_ticket, starts):
    other, tid = new_ticket("First"), _ready(proj, new_ticket)
    _wait(run, tid, "--on", f"ticket:{other}")
    _wait(run, tid, "--until", LATER, "--also")
    before = tickets.load(proj, tid)
    _ask(run, tid)
    _ask(run, tid, text="And which colour?")
    _answer(run, tid, "q1")
    assert tickets.load(proj, tid)["waiting_on"]["ref"] == "q2"
    _answer(run, tid, "q2")
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"], t["waits"]) == ("waiting", before["waiting_on"], before["waits"])
    assert starts == []


def test_a_question_taken_back_puts_the_wait_back(proj, run, new_ticket):
    tid = _ready(proj, new_ticket)
    _wait(run, tid, "--until", LATER)
    _ask(run, tid)
    tickets.take_back(proj, tid, "q1", "solved", "agent:claude")
    assert tickets.load(proj, tid)["waiting_on"] == {"kind": "time", "until": LATER}
    assert tickets.reopen_question(proj, tid, "q1", ME, "Undone")
    _answer(run, tid)
    assert tickets.load(proj, tid)["waiting_on"] == {"kind": "time", "until": LATER}


def test_the_kept_wait_can_be_removed_while_the_question_is_open(proj, run, new_ticket):
    tid = _ready(proj, new_ticket)
    _wait(run, tid, "--until", LATER)
    _ask(run, tid)
    _wait(run, tid, "--clear", "--until", LATER)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": "q1"}
    _answer(run, tid)
    assert tickets.load(proj, tid)["status"] == "ready"


def test_an_epic_waits_for_its_open_sub_tickets_again(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket, "Epic")
    kid = new_ticket("Part")
    tickets.set_parent(proj, kid, tid, ME)
    kids = {"kind": "tickets", "ref": tid}
    tickets.apply_op(
        proj, tid, lambda t: t.update(status="waiting", waiting_on=dict(kids)), by=tickets.SYSTEM
    )
    _ask(run, tid)
    _answer(run, tid)
    assert tickets.load(proj, tid)["waiting_on"] == kids and starts == []
    _ask(run, tid, text="And now?")
    tickets.set_status(proj, kid, "done", ME)  # the last one ends while the question is open
    _answer(run, tid, "q2")
    assert tickets.load(proj, tid)["status"] == "ready"


def test_a_helper_runs_question_starts_the_helper_again(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket)
    assert _ask(run, tid, helper=tid)["by_run"] is True
    _answer(run, tid)
    assert starts == [tid]


def test_a_session_outside_orch_starts_no_helper_also_without_a_wait(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket)
    _ask(run, tid)
    _answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and t["waiting_on"] is None and starts == []
    assert [q["id"] for q in tickets.new_answers(proj, t)] == ["q1"]  # who asked finds it there


def test_a_helpers_question_starts_nothing_while_the_ticket_waits_on_a_time(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket)
    _wait(run, tid, "--until", LATER)
    _ask(run, tid, helper=tid)
    _answer(run, tid)
    assert starts == [] and tickets.load(proj, tid)["waiting_on"] == {"kind": "time", "until": LATER}


def test_a_time_that_has_come_does_not_hold_the_helper(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket)
    past = {"kind": "time", "until": PAST}
    tickets.apply_op(proj, tid, lambda t: t.update(status="waiting", waiting_on=past), by=tickets.SYSTEM)
    _ask(run, tid, helper=tid)
    _answer(run, tid)
    assert starts == [tid] and tickets.load(proj, tid)["waiting_on"] is None


def test_a_question_of_an_older_orch_still_starts_the_helper(proj, run, new_ticket, starts):
    tid = _ready(proj, new_ticket)
    _ask(run, tid)
    tickets.apply_op(proj, tid, lambda t: t["questions"][0].pop("by_run") and None, by=tickets.SYSTEM)
    _answer(run, tid)
    assert starts == [tid]


def test_an_answer_while_a_helper_works_keeps_the_waits_for_after_the_run(proj, run, new_ticket, monkeypatch):
    tid = _ready(proj, new_ticket)
    _wait(run, tid, "--until", LATER)
    _ask(run, tid)
    monkeypatch.setattr(runs, "running", lambda root, t: True)
    _answer(run, tid)
    assert tickets.load(proj, tid)["status"] == "active"
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "time", "until": LATER}
