import os
import pytest
from orch import adapters, autoreview, config, limitstop, runs, runs_live, tickets


def _agent(proj):
    config.add_agent(proj, "fake", "/bin/echo {prompt}", approve=True)
    config.set_key(proj, "workspace", "agent", "fake")


def _line_start(proj, tid):
    return [i.get("start") for i in runs.undelivered(proj, tid) if i.get("via") == "slots"]


def test_limit_hold_keeps_model(proj, new_ticket, monkeypatch):
    _agent(proj)
    tid = new_ticket()
    monkeypatch.setattr(limitstop, "held_words", lambda *a, **k: "its account is at its limit")
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "automation", mode="oneshot", model="opus")
    assert _line_start(proj, tid) == [{"mode": "oneshot", "model": "opus"}]


def test_addon_hold_keeps_model(proj, new_ticket, monkeypatch):
    _agent(proj)
    tid = new_ticket()

    def ask(root, t, by, mode, name, *rest):
        rest[-1]()  # held_in_line, as _ask_addons calls it when an add-on says wait
        raise runs.Busy("waits", {"pending": True})

    monkeypatch.setattr(runs, "_ask_addons", ask)
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "automation", mode="oneshot", model="opus")
    assert _line_start(proj, tid) == [{"mode": "oneshot", "model": "opus"}]


@pytest.mark.parametrize("line", [None, autoreview.AUTO_SENT_BACK_LINE])
def test_auto_reviewer_note_seen_once(proj, new_ticket, monkeypatch, line):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:t", "claude", mode="live", pid=os.getpid())
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by="agent:x")
    tickets.ask_for_changes(proj, tid, "The test is missing", tickets.REVIEWER, line=line)
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["The test is missing"]
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    shown = runs.footer(proj, None)
    assert "The test is missing" in shown
    assert runs.undelivered(proj, tid) == []
