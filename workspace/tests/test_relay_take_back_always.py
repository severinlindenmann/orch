"""ORCH-2538 (message-standard.md §5.5): an Always this workspace gave another workspace can be taken back,
by a person only. It stays in the file for the history, its token is gone, and the next task from that
workspace asks the person again. The chat info reads the standing Always per contact, never a token."""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect

from orch import chat, msgtrust, relay
from orch.errors import Refused


def _always(proj, kind="delegate", peer=PEER) -> None:
    a = relay.allows(proj)
    a["given"].append(
        {
            "token": "ora_standing0000000000000",
            "peer": peer,
            "kind": kind,
            "key": None,
            "mode": "permanent",
            "message_id": "m_dele000000000900",
            "used": True,
            "at": "2026-11-30T08:00:00Z",
            "by": "human:Severin",
        }
    )
    relay._save_allows(proj, a)


def test_take_back_keeps_the_record_and_drops_the_token(proj):
    _always(proj)
    assert relay.may_give_tasks(proj, PEER)
    r = relay.withdraw_always(proj, PEER, None, "human:Severin", "dashboard")
    assert r["kinds"] == ["delegate"]
    (g,) = relay.allows(proj)["given"]
    assert g["taken_back_at"] and g["taken_back_by"] == "human:Severin" and g["token"] == ""
    assert not relay.may_give_tasks(proj, PEER)
    assert relay.always_given(proj) == []


def test_a_taken_back_always_no_longer_lets_a_task_in(proj):
    _always(proj, kind="start")
    m = {"id": "m_strt000000000001", "type": "start", "from": PEER,
         "body": {"key": None, "allow_token": "ora_standing0000000000000"}}  # fmt: skip
    assert relay.allowed(proj, m) == "permanent"
    relay.withdraw_always(proj, PEER, "start", "human:Severin", "dashboard")
    assert relay.allowed(proj, m) is None


def test_nothing_to_take_back_is_refused(proj):
    with pytest.raises(Refused, match="no Always"):
        relay.withdraw_always(proj, PEER, None, "human:Severin", "dashboard")
    _always(proj, kind="delegate")
    with pytest.raises(Refused, match="no Always"):
        relay.withdraw_always(proj, PEER, "start", "human:Severin", "dashboard")


def test_a_helper_cannot_take_back(proj, run, rel, monkeypatch):
    connect(run, rel)
    _always(proj)
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    code, out, err = run("relay", "contacts", "take-back", PEER, "--by", "agent:claude")
    assert code == 2 and "Only a person" in out + err
    assert relay.may_give_tasks(proj, PEER)


def test_the_contacts_carry_the_standing_always_without_a_token(proj, monkeypatch):
    directory = {"workspaces": [{"id": PEER, "name": "Reports", "can_send": {"text": True}}]}
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    _always(proj)
    (row,) = chat._contacts_list(proj)
    assert row["always"] == [{"kind": "delegate", "at": "2026-11-30T08:00:00Z", "by": "human:Severin"}]
    assert "ora_" not in repr(row)
    relay.withdraw_always(proj, PEER, None, "human:Severin", "dashboard")
    assert chat._contacts_list(proj)[0]["always"] == []
