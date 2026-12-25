"""ORCH-5125: the Relay tab says the truth about a relay that gives no answer, and about a one-time allow that
was used up."""

import json

from test_relay_client import PEER, connect, msg

from orch import grants, relay, relay_view

RIGHTS = {"text": True, "files": True, "delegate": True, "start": True}


def _peer(run, rel):
    rel.snapshot["workspaces"]["workspaces"] = [
        {"id": PEER, "name": "Reports", "online": True, "can_send": RIGHTS, "accepts_from": RIGHTS}
    ]
    connect(run, rel)


def _cards(view) -> dict:
    return next(b for b in view["blocks"] if b["type"] == "workspaces")


def test_a_relay_that_gives_no_answer_is_not_called_connected(proj, run, rel, monkeypatch):
    _peer(run, rel)
    v = relay_view.view(proj)
    assert v["header"]["status"]["label"] == "Connected" and "unreachable" not in _cards(v)
    rel.stop()  # nothing waits to be sent: before, the page stayed "Connected" and the card "Online"
    v = relay_view.view(proj)
    assert v["header"]["status"] == {"label": "Not reachable", "tone": "warn"}
    assert v["notice"].startswith("The relay can't be reached.") and v["notice_tone"] == "warn"
    assert _cards(v)["unreachable"] is True
    calls = []
    monkeypatch.setattr(relay, "_api", lambda *a, **k: calls.append(a))
    assert relay_view.view(proj)["header"]["status"]["label"] == "Not reachable"
    assert calls == [], "a relay that stays away is not asked on every look"
    monkeypatch.setattr(relay, "AWAY_EVERY", 0.0)  # the wait is over and the relay answers again
    v = relay_view.view(proj)
    assert v["header"]["status"]["label"] == "Connected" and "unreachable" not in _cards(v)
    assert not (proj / ".orch/run/relay/away").exists()


def test_a_used_one_time_allow_is_not_shown_as_allowed(proj, run, rel):
    _peer(run, rel)
    rel.inbox.append(msg("m_deleg00000000001", "delegate", {"title": "A", "text": "x"}))
    run("relay", "inbox")
    assert run("relay", "allow", "m_deleg00000000001", "--once")[0] == 0
    given = lambda: _cards(relay_view.view(proj))["items"][0]["they"]["tasks"]  # noqa: E731
    assert given() == "yes"  # allowed, the task is not taken over yet
    run("relay", "inbox")
    assert run("relay", "done", "m_deleg00000000001")[0] == 0
    assert json.loads((proj / ".orch/secrets/allows.json").read_text())["given"][0]["used"] is True
    assert given() == "ask", "used up: the next task is asked again"
    grants.record(proj, PEER, "make_ticket", {"of": "workspace"}, "human:tester")  # an Always for tasks
    assert given() == "always"
