"""ORCH-5103: a helper started by hand (`orch run claim`, no ORCH_RUN) is never stuck after a person's answer,
and its claim ends with the work: at Review, Done, Reopen or `orch run done`."""

import json
import os
from pathlib import Path

import pytest

from orch import cli_run, runs, tickets

AGENT = ("--by", "agent:claude")
START = Path(__file__).resolve().parents[1] / "skills" / "orch" / "topics" / "start.md"


@pytest.fixture
def me(monkeypatch):
    """The claiming session: a process that lives on for the whole test."""
    who = (os.getpid(), runs.pid_started(os.getpid()))
    monkeypatch.setattr(runs, "claimant", lambda start=None: who)
    return who


@pytest.fixture
def claimed(proj, run, new_ticket, me):
    tid = new_ticket()
    assert run("check", "add", tid, "Do it", *AGENT)[0] == 0
    code, out, err = run("run", "claim", tid, *AGENT, "--agent", "claude")
    assert code == 0, err
    return tid, out


def _finish_steps(run, tid):
    assert run("check", "done", tid, "c1", "--note", "did it", *AGENT)[0] == 0
    assert run("ticket", "summary", tid, "All done", *AGENT)[0] == 0


def _to_review(run, tid):
    _finish_steps(run, tid)
    code, out, err = run("ticket", "status", tid, "review", *AGENT)
    assert code == 0, err
    return out


def _nobody_works(proj, run, tid):
    assert runs.read(proj, tid) is None
    assert json.loads(run("run", "status", tid, "--json")[1])["running"] is False
    assert tid not in run("run", "list", "--json")[1]
    assert "no helper running right now" in run("counts")[1]


def test_after_an_answer_the_commands_the_messages_name_lead_to_review(proj, run, claimed):
    tid, _ = claimed
    code, _, err = run("ask", tid, "A or B?", "--option", "A", "--option", "B", "--recommend", "A", *AGENT)
    assert code == 0, err
    assert run("answer", tid, "q1", "A", "--by", "human:t")[0] == 0
    _finish_steps(run, tid)
    code, _, err = run("ticket", "status", tid, "review", *AGENT)
    assert code != 0 and "orch run input" in err
    code, out, err = run("run", "input", tid, *AGENT)
    assert code == 0 and "A" in out, err
    assert runs.undelivered(proj, tid) == []
    assert run("ticket", "status", tid, "review", *AGENT)[0] == 0
    assert tickets.load(proj, tid)["status"] == "review"


def test_a_quiet_hand_claim_still_reads_its_input(proj, run, claimed):
    tid, _ = claimed
    rec = runs.read(proj, tid)
    rec["renewed_at"] = "2026-01-01T00:00:00Z"
    runs._write(proj, rec)
    runs.pending_add(proj, tid, "human:t", "message", "Add a rain plan.")
    code, out, err = run("run", "input", tid, *AGENT)
    assert code == 0 and "Add a rain plan." in out, err


def test_another_run_neither_reads_nor_ends_the_claim(proj, run, claimed, monkeypatch):
    tid, _ = claimed
    runs.pending_add(proj, tid, "human:t", "message", "For the claimant.")
    monkeypatch.setattr(runs, "claimant", lambda start=None: (1, "someone else"))
    monkeypatch.setenv("ORCH_RUN", "r_other123")
    assert run("run", "input", tid, *AGENT)[0] != 0
    code, _, err = run("run", "done", tid, *AGENT)
    assert code != 0 and "orch run release" in err
    assert len(runs.undelivered(proj, tid)) == 1 and runs.read(proj, tid)


def test_a_run_that_claimed_a_second_ticket_itself_reads_it(proj, run, claimed, new_ticket, monkeypatch):
    """The Manager and a space's lead carry their own ORCH_RUN and ORCH_TICKET."""
    tid, _ = claimed
    monkeypatch.setenv("ORCH_RUN", "r_other123")
    monkeypatch.setenv("ORCH_TICKET", new_ticket("My own"))
    runs.pending_add(proj, tid, "human:t", "message", "For the claimant.")
    code, out, err = run("run", "input", tid, *AGENT)
    assert code == 0 and "For the claimant." in out, err


def test_claim_prints_the_next_step(claimed):
    _, out = claimed
    line = next(x for x in out.splitlines() if x.startswith("Next: "))
    assert "orch check done" in line and "orch run done" in line


def test_run_done_ends_the_claim_and_the_ticket_is_free(proj, run, claimed):
    tid, _ = claimed
    code, out, err = run("run", "done", tid, *AGENT)
    assert code == 0 and "is free" in out and "Next: " in out, err
    assert tickets.load(proj, tid)["status"] == "ready"
    _nobody_works(proj, run, tid)
    code, out, _ = run("run", "done", tid, *AGENT)  # again: says so, never "Noted."
    assert code == 0 and "no claim to end" in out


def test_the_skill_and_the_help_name_the_command_that_ends_a_claim():
    assert "claim" in cli_run.HELP["done"]
    assert "end it yourself: `orch run done <id>`" in START.read_text(encoding="utf-8")


def test_review_done_and_reopen_leave_nobody_at_work(proj, run, claimed):
    tid, _ = claimed
    _to_review(run, tid)
    _nobody_works(proj, run, tid)
    assert run("ticket", "status", tid, "done", "--by", "human:t")[0] == 0
    _nobody_works(proj, run, tid)
    code, _, err = run("ticket", "status", tid, "open", "--by", "human:t")
    assert code == 0, err
    _nobody_works(proj, run, tid)


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_a_claim_left_from_before_goes_with_the_next_move(proj, run, claimed, status):
    """A claim an older orch left on a finished ticket: a person's Done or Reopen ends it."""
    tid, _ = claimed
    t = tickets.load(proj, tid)
    t["status"] = status
    tickets._write(proj, t)
    assert runs.read(proj, tid)
    to = "done" if status == "review" else "open"
    assert run("ticket", "status", tid, to, "--by", "human:t")[0] == 0
    _nobody_works(proj, run, tid)


def test_a_claim_on_a_ticket_in_review_stays(proj, run, claimed):
    """The claim itself moves the ticket back to Working: that move must not end it."""
    tid, _ = claimed
    _to_review(run, tid)
    assert run("run", "claim", tid, *AGENT, "--agent", "claude")[0] == 0
    assert tickets.load(proj, tid)["status"] == "active" and runs.read(proj, tid)


def test_orchs_own_run_is_not_ended_by_review(proj, new_ticket):
    tid = new_ticket()
    runs.claim(proj, tid, "agent:claude", "claude", pid=os.getpid())
    assert runs.free_finished_hand(proj, tid) is False and runs.read(proj, tid)
