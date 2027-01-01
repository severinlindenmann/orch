"""ORCH-3430: Sorted for you on the phone, workspace side (relay-api.md "Sorted for you on the
phone", vectors/sorted-phone-v1.json).

Under each General text a phone sent, that phone gets the dashboard's Chat line (where it went and why,
Move's options, the unsure card) as one quiet General note, once per change. The phone's Move (body.move)
moves one of its own General texts as that phone's person, like `orch chat move`, and gets the new line at
once.
"""

import json
from pathlib import Path

import pytest
from fakes import WS
from test_phone_v3 import GEN, PHONE, check_sent_valid, msg

from orch import inbox_chat, inbox_sorted, people, personid, relay, tickets

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
VEC = json.loads((CONTRACTS / "vectors" / "sorted-phone-v1.json").read_text(encoding="utf-8"))
OTHER_PHONE = "ph_iphone0002"


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "Marco's iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def _plain(t):
    line = " ".join(str(t).split())
    return line or None


@pytest.mark.parametrize("case", VEC["workspace"], ids=lambda c: c["name"])
def test_workspace_vectors(case):
    got = inbox_chat.phone_sorted(case["view"], _plain, sent_before=case.get("sent_before", False))
    want = None if case["sorted"] is None else (case["text"], case["sorted"])
    assert got == want


def test_a_title_that_cannot_be_cleared_drops_its_option_and_the_place_falls_back_to_its_key():
    view = {
        "where": {"kind": "ticket", "id": "t_7k3f9q", "key": "DM1-12", "title": "secret"},
        "why": "you named it",
        "options": [{"kind": "ticket", "id": "t_9m2x4b", "key": "DM1-14", "title": "secret too"}],
    }
    text, s = inbox_chat.phone_sorted(view, lambda t: None)
    assert s["where"] == {"kind": "ticket", "ticket": "t_7k3f9q", "key": "DM1-12", "title": "DM1-12"}
    assert "options" not in s and "why" not in s and text == "Added to DM1-12"


def test_the_line_stays_under_the_relays_cap():
    big = "\U0001f600" * 120
    opts = [{"kind": "ticket", "id": f"t_aaaaa{i}", "key": f"DM1-{i + 1}", "title": big} for i in range(3)]
    view = {"where": {"kind": "ticket", "id": "t_7k3f9q", "title": big}, "why": big, "options": opts}
    _, s = inbox_chat.phone_sorted(view, _plain)
    assert (
        len(json.dumps(s, ensure_ascii=False, separators=(",", ":")).encode()) <= inbox_chat.PHONE_SORTED_MAX
    )


# ---- end to end over the fake relay ------------------------------------------------------------------------


def _notes(rel):
    return [m for m in rel.sent if "sorted" in m["body"]]


def _general_text(proj, run, rel, mid=GEN, frm=PHONE, text="Book the Linde for Friday"):
    rel.inbox.append({**msg(mid, {"text": text, "general": True}), "from": frm})
    assert run("relay", "inbox")[0] == 0


def _row(proj, mid=GEN):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def test_a_phone_text_put_on_a_ticket_gets_its_line_once(proj, run, conn):
    _general_text(proj, run, conn)
    assert _notes(conn) == []  # only in Chat, no guess: nothing to say
    tid = tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"]
    inbox_chat.move(proj, GEN, tid, by="human:tester")
    assert relay.send_sorted(proj) == [GEN]
    (n,) = _notes(conn)
    assert n["to"] == PHONE and n["reply_to"] == GEN and "ticket" not in n
    assert n["body"]["update"] == {"kind": "note"} and n["body"]["general"] is True
    w = n["body"]["sorted"]["where"]
    assert w["kind"] == "ticket" and w["ticket"] == tid and w["title"] == "Team lunch at the Linde"
    assert n["body"]["sorted"]["why"] == "moved by you"
    assert relay.send_sorted(proj) == []  # the same line again: nothing
    check_sent_valid(conn)


def test_the_phones_move_moves_its_own_text_as_its_person_and_answers_with_the_line(proj, run, conn):
    _general_text(proj, run, conn)
    tid = tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"]
    chat_before = tickets.load(proj, tickets.general_id(proj))["history"]
    conn.inbox.append(msg("m_mv00000000000001", {"general": True, "move": {"item": GEN, "to": tid}}))
    assert run("relay", "inbox")[0] == 0
    row = _row(proj)
    assert row["ticket"]["id"] == tid and row["by"].startswith("human:")
    assert (
        tickets.load(proj, tickets.general_id(proj))["history"] == chat_before
    )  # a Move is never a Chat line
    (n,) = _notes(conn)
    assert n["reply_to"] == GEN and n["body"]["sorted"]["where"]["ticket"] == tid
    conn.inbox.append(msg("m_mv00000000000002", {"general": True, "move": {"item": GEN, "to": "chat"}}))
    assert run("relay", "inbox")[0] == 0
    assert _row(proj)["ticket"] is None  # Undo after the window: Keep in Chat
    assert _notes(conn)[-1]["body"]["sorted"]["where"] == {"kind": "chat"}
    check_sent_valid(conn)


def test_a_move_of_another_phones_text_changes_nothing(proj, run, conn):
    _general_text(proj, run, conn, frm=OTHER_PHONE)
    tid = tickets.create(proj, "Budget", "human:tester")["id"]
    conn.inbox.append(msg("m_mv00000000000003", {"general": True, "move": {"item": GEN, "to": tid}}))
    assert run("relay", "inbox")[0] == 0
    assert _row(proj)["ticket"] is None and _notes(conn) == []


def test_a_move_of_a_text_that_started_a_ticket_changes_nothing(proj, run, conn):
    conn.inbox.append(msg(GEN, {"text": "Plan the offsite"}))  # a new topic, not General
    assert run("relay", "inbox")[0] == 0
    before = _row(proj)["ticket"]
    conn.inbox.append(msg("m_mv00000000000004", {"general": True, "move": {"item": GEN, "to": "chat"}}))
    assert run("relay", "inbox")[0] == 0
    assert _row(proj)["ticket"] == before and _notes(conn) == []


# ---- ORCH-5510: who a phone's action is recorded as, and a refused Move ------------------------------------


def _connect(run, rel, name):
    rel.snapshot["workspaces"]["phones"] = [{"id": PHONE, "name": name, "online": True, "last_seen": None}]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0


def _move(run, rel, mid, to):
    rel.inbox.append(msg(mid, {"general": True, "move": {"item": GEN, "to": to}}))
    assert run("relay", "inbox")[0] == 0


@pytest.fixture
def lea(proj, run, rel):
    """The relay says the phone is Lea's: every action of the phone is theirs (human:relay.rp_...)."""
    who = {"id": "rp_lea0000000001", "name": "Lea", "right": "member"}
    phone = {"id": PHONE, "name": "Marco's iPhone", "online": True, "last_seen": None, "person": who}
    rel.snapshot["workspaces"]["phones"] = [phone]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return "human:" + people.relay_person(proj, PHONE)["label"]


def test_a_move_is_recorded_as_the_phones_person(proj, run, rel, lea):
    _general_text(proj, run, rel)
    tid = tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"]
    _move(run, rel, "m_mv00000000000005", tid)
    row = _row(proj)
    assert row["ticket"]["id"] == tid and row["by"] == lea


@pytest.mark.parametrize("name", ["pr_k3f9q2m1xa", "Severin (work)", "Marco's iPhone"])
def test_a_move_from_a_phone_with_an_odd_name_is_recorded_like_its_other_actions(proj, run, rel, name):
    """A phone named like a person's id never reads as that person; any name gives a value that may be
    written (the same value an answer from that phone gets, relay._phone_by)."""
    _connect(run, rel, name)
    _general_text(proj, run, rel)
    tid = tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"]
    _move(run, rel, "m_mv00000000000006", tid)
    by = _row(proj)["by"]
    assert by == relay._phone_by({"name": name}, PHONE) and personid.valid_actor(by)
    assert by != "human:pr_k3f9q2m1xa"


def test_a_drop_and_an_inbox_action_are_recorded_as_the_phones_person(proj, run, rel, lea):
    rel.inbox.append(msg("m_dr0p000000000001", {"drop": True, "text": "Counter is 3.20 m"}))
    assert run("relay", "inbox")[0] == 0
    rows = [e for e in inbox_sorted.items(proj) if e.get("from") == PHONE]
    assert rows and {e["by"] for e in rows} == {lea}
    inbox = {"do": "delete", "items": [rows[0]["id"]]}
    cid = "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a02"
    rel.inbox.append(msg("m_act0000000000001", {"general": True, "client_id": cid, "inbox": inbox}))
    assert run("relay", "inbox")[0] == 0
    gone = next(e for e in inbox_sorted.items(proj) if e["id"] == rows[0]["id"])
    assert gone["reason"] == "deleted" and gone["by"] == lea


def test_an_add_from_the_ticket_chat_is_done_as_the_phones_person(proj, run, rel, lea, monkeypatch):
    from orch import chat_groups

    seen = []
    monkeypatch.setattr(chat_groups, "phone_team", lambda root, tid, m, by: seen.append(by))
    tid = tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"]
    rel.inbox.append(msg("m_team000000000001", {"text": "Add Home", "team": {"add": "home"}}, ticket=tid))
    assert run("relay", "inbox")[0] == 0
    assert seen == [lea]


def test_a_move_to_a_ticket_closed_meanwhile_tells_the_phone_why(proj, run, conn):
    _general_text(proj, run, conn)
    t = tickets.load(proj, tickets.create(proj, "Team lunch at the Linde", "human:tester")["id"])
    t["status"] = "done"
    tickets.save(proj, t)
    _move(run, conn, "m_mv00000000000007", t["id"])
    assert _row(proj)["ticket"] is None  # not moved
    (n,) = _notes(conn)  # the phone's line again, so its Move stops waiting, with the reason
    assert n["to"] == PHONE and n["reply_to"] == GEN
    assert n["body"]["sorted"]["where"] == {"kind": "chat"}
    why = n["body"]["sorted"]["why"]
    assert why.startswith("Not moved: ") and "is closed" in why and "orch ticket" not in why
    assert relay.send_sorted(proj) == []  # the reason stays until the line itself changes
    _move(run, conn, "m_mv00000000000008", t["id"])  # the same refusal again is told again
    assert len(_notes(conn)) == 2 and _notes(conn)[-1]["body"]["sorted"]["why"] == why
    check_sent_valid(conn)
