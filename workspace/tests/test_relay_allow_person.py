"""ORCH-5162: only a person gives the Allow for a task or start request from another workspace (R3.2).

A helper ran `orch relay allow <id> --permanent` itself: the allow was stored, `orch relay done` made the
ticket and the Always list showed the sender for the whole workspace, while the sibling `orch relay always
add` was refused to the same helper. Now the plain command is refused the same way and stores nothing; a
person at a terminal, on the dashboard or on the phone allows as before.
"""

import json

import pytest
from test_relay_hand_over_result import PEER, connect, msg

from orch import grants, relay, tickets

TASK = "m_deleg00000000001"
START = "m_start00000000001"


@pytest.fixture
def waiting(proj, run, rel):
    """A task and a start request from Reports, both waiting for the Allow."""
    connect(run, rel)
    rel.inbox.append(
        msg(
            TASK,
            "delegate",
            {"title": "Do X", "text": "outside text", "checklist": ["x"]},
            ticket="t_theirs1",
        )
    )
    rel.inbox.append(msg(START, "start", {"title": "Run Y", "text": "outside text 2", "key": "REP-9"}))
    assert run("relay", "inbox")[0] == 0
    return proj


def _nothing_given(proj, rel) -> None:
    assert relay.allows(proj)["given"] == []
    assert [m for m in rel.sent if m["type"] == "allow"] == []
    assert grants.listing(proj) == []
    for mid in (TASK, START):
        assert relay.allowed(proj, relay.load_message(proj, mid)) is None
    assert grants.fits(proj, PEER, "make_ticket") is None


@pytest.mark.parametrize("mode", ["--once", "--permanent"])
@pytest.mark.parametrize("by", [(), ("--by", "human:severin")])
@pytest.mark.parametrize("env", [("ORCH_AGENT", "claude-code"), ("ORCH_RUN", "r_proof")])
def test_a_helper_cannot_allow_a_task_or_start_request(waiting, run, rel, monkeypatch, mode, by, env):
    monkeypatch.setenv(*env)  # a helper's normal environment, no trick
    before = len(tickets.list_all(waiting))
    for mid in (TASK, START):
        code, out, err = run("relay", "allow", mid, mode, *by)
        assert code == 2 and "Only a person" in err, out + err
    _nothing_given(waiting, rel)
    for mid in (TASK, START):  # and "handled" makes no ticket out of it
        run("relay", "done", mid)
    assert len(tickets.list_all(waiting)) == before
    assert "Reports may" not in run("relay", "always", "list")[1]


@pytest.mark.parametrize("mode", ["--once", "--permanent"])
def test_no_terminal_is_no_person_even_with_a_name(waiting, run, rel, monkeypatch, mode):
    monkeypatch.setattr(tickets, "attended", lambda: False)  # a script, a pipe: no helper mark, no terminal
    code, _, err = run("relay", "allow", TASK, mode, "--by", "human:severin")
    assert code == 2 and "Only a person" in err
    _nothing_given(waiting, rel)


def test_a_helper_label_at_a_terminal_is_refused(waiting, run, rel):
    code, _, err = run("relay", "allow", TASK, "--once", "--by", "agent:claude")
    assert code == 2 and "Only a person" in err
    _nothing_given(waiting, rel)


@pytest.mark.parametrize("mode", ["once", "permanent"])
def test_a_person_at_a_terminal_still_allows(waiting, run, rel, mode):
    for mid in (TASK, START):
        code, out, err = run("relay", "allow", mid, f"--{mode}")
        assert code == 0, out + err
    given = relay.allows(waiting)["given"]
    assert [(g["kind"], g["mode"], g["via"]) for g in given] == [
        ("delegate", mode, "cli"),
        ("start", mode, "cli"),
    ]
    assert all(g["by"].startswith("human:") for g in given)
    assert [m["reply_to"] for m in rel.sent if m["type"] == "allow"] == [TASK, START]
    assert len(grants.listing(waiting)) == (2 if mode == "permanent" else 0)


@pytest.mark.parametrize("via", ["dashboard", "phone"])
def test_a_persons_answer_on_the_dashboard_or_phone_still_allows(waiting, run, rel, monkeypatch, via):
    monkeypatch.setenv("ORCH_RUN", "r_later")  # whoever picks the answer up (a helper's `orch relay inbox`)
    tid = next(
        t["id"]
        for t in json.loads(run("ticket", "list", "--json")[1])
        if (t.get("ext") or {}).get("relay", {}).get("allow_message") == TASK
    )
    monkeypatch.delenv("ORCH_RUN")
    assert run("answer", tid, "q1", "Allow once", "--via", via, "--by", "human:Marco")[0] == 0
    monkeypatch.setenv("ORCH_RUN", "r_later")
    run("relay", "inbox")
    assert [m["reply_to"] for m in rel.sent if m["type"] == "allow"] == [TASK]
    assert [(g["message_id"], g["via"]) for g in relay.allows(waiting)["given"]] == [(TASK, via)]
