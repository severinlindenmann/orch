"""A start orch refuses while it builds the command leaves the ticket where it was (ORCH-6783): on Windows a
.cmd helper is refused only there, after the claim has marked the ticket Working."""

import sys
from pathlib import Path

import pytest

from orch import adapters, config, runs, runs_live, tickets
from orch.errors import Refused

WHY = "This helper uses a Windows batch launcher that cannot safely carry prompts."


def _refuse(*args, **kwargs):
    raise Refused(WHY)


def _as_it_was(proj, tid, before):
    after = tickets.load(proj, tid)
    assert after["status"] == before["status"]
    assert after.get("started") == before.get("started")
    assert after.get("waiting_on") == before.get("waiting_on")
    assert runs.read(proj, tid) is None
    assert "did not start" in after["history"][-1]["text"]


@pytest.mark.parametrize("status", ["open", "review"])
def test_a_refused_one_step_start(proj, new_ticket, run, monkeypatch, status):
    tid = new_ticket()
    if status == "review":
        run("ticket", "status", tid, "review", "--by", "human:t")
    # a program that is there on every system: the refusal comes after it was found
    config.add_agent(proj, "probe", f'"{Path(sys.executable).as_posix()}" {{prompt}}', approve=True)
    monkeypatch.setattr(adapters, "direct_program", _refuse)
    before = tickets.load(proj, tid)
    assert before["status"] == status
    code, _, err = run("run", "start", tid, "--agent", "probe", "--mode", "oneshot", "--by", "human:t")
    assert code == 2 and WHY in err
    _as_it_was(proj, tid, before)


def test_a_refused_live_start(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    monkeypatch.setattr(runs, "plan", _refuse)
    before = tickets.load(proj, tid)
    with pytest.raises(Refused, match="batch launcher"):
        runs_live.start_live(proj, tid, "human:t", "claude", fresh=False, take_over=False, busy_text=None)
    _as_it_was(proj, tid, before)


def test_a_start_in_line_that_stays_refused_leaves_the_line(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    monkeypatch.setattr(runs, "plan", _refuse)
    runs_live._queue_for_slot(
        proj, tid, "human:t", "start it", "normal", start={"mode": "live", "agent": "claude"}
    )
    for _ in range(5):
        assert runs_live.start_waiting(proj) == []
    lines = [x["text"] for x in tickets.load(proj, tid)["history"]]
    assert sum(" did not start: " in x for x in lines) == runs_live.REFUSED_TRIES
    assert lines[-1].startswith("Out of the line")
    assert not [i for i in runs.undelivered(proj, tid) if i.get("via") == "slots"]


def test_a_live_start_that_fails_before_its_plan(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    monkeypatch.setattr(runs, "workdir_for", _refuse)
    before = tickets.load(proj, tid)
    with pytest.raises(Refused, match="batch launcher"):
        runs_live.start_live(proj, tid, "human:t", "claude", fresh=False, take_over=False, busy_text=None)
    _as_it_was(proj, tid, before)


def test_an_agent_s_refused_start_is_written_as_that_agent(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    monkeypatch.setattr(runs, "plan", _refuse)
    before = tickets.load(proj, tid)
    with pytest.raises(Refused, match="batch launcher"):
        runs_live.start_live(
            proj, tid, "agent:claude", "claude", fresh=False, take_over=False, busy_text=None
        )
    _as_it_was(proj, tid, before)
    assert tickets.load(proj, tid)["history"][-1]["by"] == "agent:claude"
