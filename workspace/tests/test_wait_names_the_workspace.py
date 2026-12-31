"""ORCH-5820: a helper that asked another workspace and wants to wait is told the exact command. Before,
both refusals offered only a question or a clock time, so the ticket read "Waiting until tomorrow 09:00" and
not that the other workspace has it."""

from __future__ import annotations

import pytest
from fakes import WS
from test_relay_client import PEER, msg

from orch import addons, relay, tickets, watch
from orch.errors import Refused

RIGHT = "orch wait {key} --on ticket:WZF-1 --workspace Fernscout"


def _connect(run, rel, name="Fernscout"):
    can = {"text": True, "files": True, "delegate": True, "start": True}
    rel.snapshot["workspaces"]["workspaces"] = [
        {"id": PEER, "name": name, "can_send": can, "accepts_from": can}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0


def _ask_them(proj, run, rel, receipt="Passed on to WZF-1", text="Which three plants are on sale?"):
    t = tickets.create(proj, "Leaflet", "human:me")
    assert run("relay", "send", PEER, text, "--ticket", t["id"], "--by", "agent:helper")[0] == 0
    sent = next(m for m in rel.sent if m["type"] == "text" and m["to"] == PEER)
    if receipt:
        body = {"text": receipt, "update": {"kind": "ack"}}
        rel.inbox.append(msg("m_rcpt000000005820", "text", body, reply_to=sent["id"]))
        run("relay", "inbox")
    return t, sent


def _refusal(proj, t):
    with pytest.raises(Refused) as e:
        tickets.set_status(proj, t["id"], "waiting", "agent:helper")
    return str(e.value)


def test_the_waiting_refusal_names_the_wait_on_their_ticket(proj, run, rel):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel)
    said = _refusal(proj, t)
    assert RIGHT.format(key=t["key"]) in said and "Fernscout" in said
    assert "orch ask" in said, "the other ways stay"


def test_a_wait_on_their_key_names_the_workspace(proj, run, rel):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel)
    code, _, err = run("wait", t["key"], "--on", "ticket:wzf-1", "--by", "agent:helper")
    assert code != 0 and RIGHT.format(key=t["key"]) in err and "ticket list" not in err
    code, _, err = run("wait", t["key"], "--on", "ticket:WZF-1", "--event", "done", "--by", "agent:helper")
    assert RIGHT.format(key=t["key"]) + " --event done" in err
    code, _, err = run("wait", t["key"], "--on", "ticket:WZF-9", "--by", "agent:helper")
    assert code != 0 and "ticket list" in err and "Fernscout" not in err, "a key nobody named"


def test_the_named_command_works_and_their_answer_still_wakes_the_ticket(proj, run, rel):
    _connect(run, rel)
    t, sent = _ask_them(proj, run, rel)
    code, out, err = run(*RIGHT.format(key=t["key"]).split()[1:], "--by", "agent:helper")
    assert code == 0, err
    w = tickets.load(proj, t["id"])["waiting_on"]
    assert (w["workspace"], w["ref"]) == (PEER, "WZF-1")
    assert "WZF-1 of Fernscout" in out
    rel.inbox.append(msg("m_answ000000005820", "text", {"text": "Basil 3.50"}, reply_to=sent["id"]))
    run("relay", "inbox")
    assert [r["ticket"] for r in relay.pickups(proj, waiting=True)] == [t["id"]]


def test_without_their_ticket_key_yet_the_wait_still_names_them(proj, run, rel):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel, receipt=None)
    said = _refusal(proj, t)
    want = f'orch wait {t["key"]} --on "external:Fernscout has it"'
    assert want in said
    assert run("wait", t["key"], "--on", "external:Fernscout has it", "--by", "agent:helper")[0] == 0
    sent = next(m for m in rel.sent if m["type"] == "text" and m["to"] == PEER)
    rel.inbox.append(msg("m_answ000000005822", "text", {"text": "Basil 3.50"}, reply_to=sent["id"]))
    run("relay", "inbox")
    assert [r["ticket"] for r in relay.pickups(proj, waiting=True)] == [t["id"]]


def test_a_new_question_without_a_receipt_never_names_the_earlier_ticket(proj, run, rel):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel)
    assert run("relay", "send", PEER, "And which herbs?", "--ticket", t["id"], "--by", "agent:helper")[0] == 0
    said = _refusal(proj, t)
    assert "external:Fernscout has it" in said and "WZF-1" not in said


def test_a_name_two_workspaces_share_is_replaced_by_the_id(proj, run, rel):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel)
    first = rel.snapshot["workspaces"]["workspaces"][0]
    rel.snapshot["workspaces"]["workspaces"] = [first, {**first, "id": "ws_twin000000"}]
    assert run("relay", "refresh")[0] == 0
    assert f"--on ticket:WZF-1 --workspace {PEER}" in _refusal(proj, t)


def test_nothing_is_offered_when_they_are_not_asked_or_answered(proj, run, rel):
    _connect(run, rel)
    t, sent = _ask_them(proj, run, rel)
    other = tickets.create(proj, "Other", "human:me")
    assert "Fernscout" not in _refusal(proj, other)
    rel.inbox.append(
        {
            **msg("m_answ000000005821", "text", {"text": "Basil 3.50"}, reply_to=sent["id"]),
            "created_at": tickets.now(),
        }
    )
    run("relay", "inbox")
    assert "Fernscout" not in _refusal(proj, t)


def test_nothing_about_other_workspaces_while_the_relay_is_off(proj, run, rel, monkeypatch):
    _connect(run, rel)
    t, _ = _ask_them(proj, run, rel)
    monkeypatch.setattr(addons, "active", lambda root: {})
    assert "workspace" not in _refusal(proj, t)
    err = run("wait", t["key"], "--on", "ticket:WZF-1", "--by", "agent:helper")[2]
    assert "ticket list" in err and "workspace" not in err


@pytest.mark.parametrize("name", ["$(touch x)", "a'; rm b", "Zwei Worte"])
def test_an_odd_workspace_name_never_reaches_the_helper(proj, run, rel, name):
    """The name comes from the relay (data): one plain word is used, any other is replaced by the id."""
    _connect(run, rel, name)
    t, _ = _ask_them(proj, run, rel)
    said = _refusal(proj, t)
    assert f"--on ticket:WZF-1 --workspace {PEER}" in said
    assert name not in said
    err = run("wait", t["key"], "--on", "ticket:WZF-1", "--by", "agent:helper")[2]
    assert f"--workspace {PEER}" in err and name not in err
    assert "external:another workspace has it" in watch.wait_command(proj, t, PEER, None)
