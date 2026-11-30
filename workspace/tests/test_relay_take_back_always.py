"""ORCH-2538 on the Always list (ORCH-2536, message-standard.md section 5.5): the chat info shows each
workspace's live Always from grants.listing (never a token) and takes it back with orch relay always
take-back <id>, a person's own action; the dashboard's signed-in grant counts as that person, a helper is
refused. A taken-back Always stays for the history and the next task asks again."""

from __future__ import annotations

from test_relay_client import PEER, connect

from orch import chat, grants, msgtrust, relay


def _always(proj, kind="delegate", peer=PEER) -> None:
    def add(a):
        a["given"].append(
            {
                "token": "ora_standing0000000000000",
                "peer": peer,
                "kind": kind,
                "key": None,
                "mode": "permanent",
                "message_id": "m_dele000000000900",
                "used": True,
                "created_at": "2026-11-30T08:00:00Z",
                "by": "human:Severin",
            }
        )

    relay.edit_allows(proj, add)


def test_the_contacts_carry_the_live_always_by_id_without_a_token(proj, monkeypatch):
    directory = {"workspaces": [{"id": PEER, "name": "Reports", "can_send": {"text": True}}]}
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    _always(proj)
    (row,) = chat._contacts_list(proj)
    (g,) = row["always"]
    assert (
        g["action"] == "make_ticket"
        and g["id"].startswith("g_")
        and g["created_at"] == "2026-11-30T08:00:00Z"
    )
    assert "ora_" not in repr(row)
    with msgtrust.as_person(True):
        grants.end(proj, g["id"], "human:Severin")
    assert chat._contacts_list(proj)[0]["always"] == []
    assert not relay.may_give_tasks(proj, PEER)


def test_a_helper_cannot_take_back(proj, run, rel, monkeypatch):
    connect(run, rel)
    _always(proj)
    (g,) = grants.listing(proj, PEER)
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    code, out, err = run("relay", "always", "take-back", g["id"], "--by", "agent:claude")
    assert code == 2 and "person" in (out + err)
    assert grants.listing(proj, PEER)


def test_the_dashboard_grant_counts_as_the_person(proj, run, rel, monkeypatch):
    connect(run, rel)
    _always(proj)
    (g,) = grants.listing(proj, PEER)
    from orch import ownerpick, tickets

    monkeypatch.setattr(ownerpick, "person_granted", lambda root, by: True)
    monkeypatch.setattr(tickets, "current_actor", lambda by=None: "human:Severin")
    code, out, err = run("relay", "always", "take-back", g["id"], "--by", "human:Severin")
    assert code == 0, out + err
    assert grants.listing(proj, PEER) == []
