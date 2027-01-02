"""Commands in the new message format (message-standard.md §5, §6.4, ORCH-2622): a workspace takes `make a
ticket` and `start a ticket` from another workspace or from its own phone, runs them under an Always or asks
its person (Allow once / Always / No, "Allow this phone"), tells the phones the state, and takes an Always
back when a paired phone asks. Inbound is data: nothing runs without the person's Allow."""

import json
from pathlib import Path

import jsonschema
import pytest
from fakes import WS
from referencing import Registry, Resource
from test_phone_proposal import PHONE
from test_phone_proposal import conn as phone_conn  # noqa: F401
from test_relay_client import PEER

from orch import chatstate, commands, grants, msgsig, msgtrust, onesend, relay, tickets

CHAT = "c_00000000000000aa"
OTHER_CHAT = "c_00000000000000bb"
_C = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA, _V1 = (json.loads((_C / n).read_text()) for n in ("message-v2.schema.json", "message.schema.json"))
_REG = Registry().with_resources([(d["$id"], Resource.from_contents(d)) for d in (SCHEMA, _V1)])


@pytest.fixture
def conn(proj, phone_conn):  # noqa: F811
    phone_conn.snapshot["serves"] = ["fanout"]
    onesend.note_serves(proj, {"serves": ["fanout"]})
    return phone_conn


def _valid(m):
    jsonschema.Draft202012Validator(SCHEMA, registry=_REG).validate(m)


def command(mid, frm=PHONE, sub="start_ticket", chat=CHAT, **cmd):
    m = {
        "schema": "orch.msg/2",
        "id": mid,
        "from": frm,
        "to": WS,
        "chat": chat,
        "created_at": "2026-12-01T09:00:00Z",
        "kind": "command",
        "subtype": sub,
        "summary": "Start: check the winter routes",
        "command": {
            "target": WS,
            "title": "Check the winter routes",
            "task": "Look at every route above 2000 m",
            "limits": {"money": False},
            **cmd,
        },
    }
    m["command"]["params_sha256"] = commands.params_sha(m)
    m["via"] = (
        {"by": "phone", "person": f"human:{frm}", "verified": False}
        if frm.startswith("ph_")
        else {"by": "workspace"}
    )
    return m


def decision(mid, cmd, choice, frm=PHONE, sha=None, grant=None):
    d = {"choice": choice, "params_sha256": sha or cmd["command"]["params_sha256"], "by": f"human:{frm}"}
    d["client_id"] = "8f14e45f-ceea-4e7a-9c3b-1f6c2b3a4d5e"
    if grant:
        d["grant"] = grant
    return {
        "schema": "orch.msg/2",
        "id": mid,
        "from": frm,
        "to": WS,
        "chat": cmd["chat"],
        "created_at": "2026-12-01T09:01:00Z",
        "kind": "message",
        "subtype": "decision",
        "reply_to": cmd["id"],
        "summary": "Decided on the phone",
        "decision": d,
        "via": {"by": "phone", "person": f"human:{frm}", "verified": False},
    }


def take_back(mid, g, frm=PHONE, back=True):
    g = dict(g)
    if back:
        g["taken_back_at"], g["taken_back_by"] = "2026-12-01T10:00:00Z", f"human:{frm}"
    return {
        "schema": "orch.msg/2",
        "id": mid,
        "from": frm,
        "to": WS,
        "chat": CHAT,
        "created_at": "2026-12-01T10:00:00Z",
        "kind": "state",
        "subtype": "grant",
        "state": {"grant": g, "at": "2026-12-01T10:00:00Z"},
        "via": {"by": "phone", "person": f"human:{frm}", "verified": False},
    }


def _pull(proj, rel, *msgs):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    # Decisions carry a device envelope even before the relay advertises fanout (ORCH-2905).
    signed = []
    for m in msgs:
        if m.get("subtype") == "decision" and "envelope" not in m:
            key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
            pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            with msgtrust._state(proj) as st:
                msgtrust._contact(st, m["from"])["keys"] = [{"pub": pub.hex()}]
            body = {k: v for k, v in m.items() if k != "via"}
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            m = {
                **m,
                "envelope": {
                    "sig_v": 1,
                    "key_id": msgsig.key_id(pub),
                    "signed": msgsig.b64url(data),
                    "sig": msgsig.b64url(key.sign(msgsig.signature_input("msg", data))),
                },
            }
        signed.append(m)
    rel.inbox += signed
    return relay.inbox(proj)


def _rec(proj, cmd):
    return commands.record(proj, {"from": cmd["from"], "id": cmd["id"]})


def _allow_ticket(proj, cmd):
    return tickets.load(proj, relay._allow_ticket(proj, cmd["id"]))


def _states(rel, sub="item"):
    out = [
        m
        for m in rel.sent
        if m.get("schema") == "orch.msg/2" and m.get("subtype") == sub and m.get("to") == "person"
    ]
    for m in out:
        _valid(m)
        assert m["to"] == "person" and m["from"] == WS and m["kind"] == "state"
        # signed like every other message (ORCH-2743): the signed bytes are the message itself
        signed = msgsig.read_strict_json(msgsig.b64url_decode_strict(m["envelope"]["signed"]))
        assert signed == {k: v for k, v in m.items() if k != "envelope"}
    return out


def test_a_commands_state_to_the_phones_is_signed_with_this_workspaces_key(proj, run, conn):  # noqa: F811
    from test_chat_state_phone import _signed_as_sent

    cmd = command("m_cmdsigned000001a")
    _pull(proj, conn, cmd)
    commands.sync(proj)
    _pull(proj, conn, decision("m_decidesigned001a", cmd, "always"))
    commands.sync(proj)
    sent = _states(conn) + _states(conn, "grant")
    assert {m["subtype"] for m in sent} == {"item", "grant"}
    for m in sent:
        _signed_as_sent(proj, m)


def _values(rel, cmd):
    return [m["state"]["value"] for m in _states(rel) if m["state"]["of"] == cmd["id"]]


def test_the_workspace_tells_the_relay_it_takes_these_commands():
    assert chatstate.READS == {"versions": [1, 2], "actions": ["open_chat", "make_ticket", "start_ticket"]}
    assert tuple(chatstate.READS["actions"]) == commands.TAKES


def test_a_phones_command_asks_the_person_with_allow_this_phone(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000001a")
    _pull(proj, conn, cmd)
    t = _allow_ticket(proj, cmd)
    (q,) = t["questions"]
    assert q["kind"] == "relay:allow" and q["answer"] is None
    assert q["options"] == ["Allow this task", "Always allow tasks from this phone in this chat", "Decline"]
    assert q["text"].startswith("Your phone iPhone wants to start a ticket here: Check the winter routes")
    assert 'Task: "Look at every route above 2000 m"' in q["text"]
    assert _rec(proj, cmd)["state"] == "waiting"
    # nothing ran: no Allow, no ticket for the task
    saved = relay.load_message(proj, cmd["id"])
    assert saved["type"] == "start" and saved["v2"]["id"] == cmd["id"]
    assert relay.allowed(proj, saved) is None
    # the phones hear it waits; told once
    commands.sync(proj)
    commands.sync(proj)
    assert _values(conn, cmd) == ["open"]
    # put aside in the workspace (orch relay done) without an Allow: no ticket, and the card closes
    assert json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"] is None
    commands.sync(proj)
    assert _values(conn, cmd) == ["open", "refused"]


def test_the_same_command_twice_is_one_record_and_other_content_is_not_used(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000002a")
    _pull(proj, conn, cmd)
    again, _ = commands.receive(proj, cmd)
    assert again is not None and _rec(proj, cmd)["rev"] == 1  # still the one waiting record
    other = command("m_cmdstart0000002a", task="Delete every route")
    conv, why = commands.receive(proj, other)
    assert conv is None and "other content" in why
    assert relay.load_message(proj, cmd["id"])["body"]["text"] == "Look at every route above 2000 m"


def test_allow_once_on_the_phone_starts_it_and_the_state_goes_back(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000003a")
    _pull(proj, conn, cmd)
    commands.sync(proj)
    _pull(proj, conn, decision("m_decide000000003a", cmd, "allow_once"))
    t = _allow_ticket(proj, cmd)
    assert t["questions"][0]["answer"] == "Allow this task" and t["questions"][0]["via"] == "phone"
    rec = _rec(proj, cmd)
    assert rec["state"] == "allowed" and rec["where"] == "phone" and rec["by"].startswith("human:")
    assert grants.listing(proj) == []  # once is no Always
    tid = json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"]
    assert tid == t["id"]
    made = tickets.load(proj, tid)
    assert made["title"] == "From your phone iPhone: Check the winter routes"
    assert _rec(proj, cmd)["state"] == "started"
    commands.sync(proj)
    # the step it passed between two passes is told first: the relay folds one step at a time (§12.4)
    assert _values(conn, cmd) == ["open", "allowed", "started"]
    # once: a second command asks again
    again = command("m_cmdstart0000003b")
    _pull(proj, conn, again)
    assert _rec(proj, again)["state"] == "waiting"
    # its end is told too
    tickets.apply_op(proj, tid, lambda tk: tk.__setitem__("status", "done"), by=tickets.SYSTEM)
    commands.sync(proj)
    assert _values(conn, cmd)[-1] == "finished"
    revs = [m["state"]["rev"] for m in _states(conn) if m["state"]["of"] == cmd["id"]]
    assert revs == sorted(revs) and len(set(revs)) == len(revs)


def test_always_is_a_grant_for_this_chat_and_the_next_command_runs_without_asking(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000004a")
    _pull(proj, conn, cmd)
    _pull(proj, conn, decision("m_decide000000004a", cmd, "always"))
    (g,) = grants.listing(proj)
    assert (g["sender"], g["action"], g["scope"]) == (PHONE, "start_ticket", {"of": "chat", "chat": CHAT})
    assert g["created_by"].startswith("human:")
    commands.sync(proj)
    (told,) = _states(conn, "grant")
    assert told["state"]["grant"]["id"] == g["id"] and "taken_back_at" not in told["state"]["grant"]
    assert "ora_" not in json.dumps(told)
    # the same phone, the same chat: allowed by the grant, no question
    nxt = command("m_cmdstart0000004b")
    _pull(proj, conn, nxt)
    assert relay._allow_ticket(proj, nxt["id"]) is None
    rec = _rec(proj, nxt)
    assert (rec["state"], rec["by"], rec["grant"]) == ("allowed", "orch", g["id"])
    assert json.loads(run("relay", "done", nxt["id"], "--json")[1])["ticket"]
    # another chat, another action: the Always does not cover them
    for other in (
        command("m_cmdstart0000004c", chat=OTHER_CHAT),
        command("m_cmdmake00000004d", sub="make_ticket"),
    ):
        _pull(proj, conn, other)
        assert _rec(proj, other)["state"] == "waiting"


def test_an_always_scope_that_does_not_cover_the_command_is_not_used(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000005a")
    _pull(proj, conn, cmd)
    wide = {
        "id": "g_a1a1a1a1a1a1",
        "sender": PHONE,
        "receiver": WS,
        "action": "start_ticket",
        "scope": {"of": "chat", "chat": OTHER_CHAT},
        "created_at": "2026-12-01T09:00:00Z",
        "created_by": f"human:{PHONE}",
    }
    _pull(proj, conn, decision("m_decide000000005a", cmd, "always", grant=wide))
    assert grants.listing(proj) == [] and _rec(proj, cmd)["state"] == "waiting"
    assert _allow_ticket(proj, cmd)["questions"][0]["answer"] is None


def test_decisions_that_do_not_count(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000006a")
    _pull(proj, conn, cmd)
    stranger = "ph_stranger01"
    for bad in (
        decision("m_decide000000006a", cmd, "allow_once", sha="0" * 64),  # another version of the command
        decision("m_decide000000006b", cmd, "allow_once", frm=stranger),  # not a phone of this workspace
        {**decision("m_decide000000006c", cmd, "allow_once"), "reply_to": "m_nosuchcommand001"},
    ):
        _pull(proj, conn, bad)
        assert _rec(proj, cmd)["state"] == "waiting"
        assert _allow_ticket(proj, cmd)["questions"][0]["answer"] is None
    # No on the phone: not allowed, the card closes, nothing runs
    _pull(proj, conn, decision("m_decide000000006d", cmd, "no"))
    relay.inbox(proj)
    rec = _rec(proj, cmd)
    assert rec["state"] == "refused" and rec["where"] == "phone"
    assert relay.allowed(proj, relay.load_message(proj, cmd["id"])) is None
    # a later Allow for it is too late
    _pull(proj, conn, decision("m_decide000000006e", cmd, "allow_once"))
    assert _rec(proj, cmd)["state"] == "refused"
    commands.sync(proj)
    assert _values(conn, cmd)[-1] == "refused"


def test_commands_that_are_not_used(proj, run, conn):  # noqa: F811
    wrong_target = command("m_cmdbad000000001a")
    wrong_target["command"]["target"] = PEER
    bad_hash = command("m_cmdbad000000001b")
    bad_hash["command"]["task"] = "Something the person never saw"
    unknown = command("m_cmdbad000000001c", frm="ph_stranger01")
    not_taken = command("m_cmdbad000000001d", sub="close_chat")  # open_chat is taken since ORCH-2678
    late = command("m_cmdbad000000001e", expires_at="2026-11-01T00:00:00Z")
    gone = command("m_cmdbad000000001f", ticket={"id": "t_nothere01", "owner": WS})
    before = len(tickets.list_all(proj))
    _pull(proj, conn, wrong_target, bad_hash, unknown, not_taken, late, gone)
    assert len(tickets.list_all(proj)) == before  # no question, no ticket
    for m in (wrong_target, bad_hash, unknown, not_taken):
        assert _rec(proj, m) is None
    assert _rec(proj, late)["state"] == "expired" and _rec(proj, gone)["state"] == "expired"
    commands.sync(proj)
    assert _values(conn, late) == ["expired"] and _values(conn, gone) == ["expired"]
    assert relay.inbox(proj) == []  # none of them comes back


def test_a_helper_cannot_allow_a_command(proj, run, conn, monkeypatch):  # noqa: F811
    cmd = command("m_cmdstart0000007a")
    _pull(proj, conn, cmd)
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    code, out, err = run("relay", "allow", cmd["id"], "--once", "--by", "agent:claude")
    assert code != 0 and "person" in (out + err)
    assert _rec(proj, cmd)["state"] == "waiting"
    assert relay.allowed(proj, relay.load_message(proj, cmd["id"])) is None


def test_a_workspaces_command_runs_under_its_always_and_asks_without(proj, run, rel):
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Reports"}]
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    ask = command("m_cmdmake00000008a", frm=PEER, sub="make_ticket")
    _pull(proj, rel, ask)
    q = _allow_ticket(proj, ask)["questions"][0]
    assert q["options"][1] == "Always allow tasks from Reports in this chat"
    assert q["text"].startswith("Reports wants to make a ticket here: Check the winter routes")
    with msgtrust.as_person(True):
        g = grants.give(proj, PEER, "make_ticket", f"chat:{CHAT}", "human:Severin")
    nxt = command("m_cmdmake00000008b", frm=PEER, sub="make_ticket")
    _pull(proj, rel, nxt)
    assert _rec(proj, nxt)["grant"] == g["id"] and relay._allow_ticket(proj, nxt["id"]) is None
    tid = json.loads(run("relay", "done", nxt["id"], "--json")[1])["ticket"]
    assert tickets.load(proj, tid)["title"] == "From Reports: Check the winter routes"


def test_take_back_from_the_phone(proj, run, conn):  # noqa: F811
    first = command("m_cmdstart0000009a")
    _pull(proj, conn, first)
    _pull(proj, conn, decision("m_decide000000009a", first, "always"))
    (g,) = grants.listing(proj)
    commands.sync(proj)
    wire = _states(conn, "grant")[0]["state"]["grant"]
    # a command the Always lets through, not started yet
    queued = command("m_cmdstart0000009b")
    _pull(proj, conn, queued)
    assert _rec(proj, queued)["state"] == "allowed"
    # what does not count: a phone giving an Always, a stranger, an Always that is not here
    _pull(proj, conn, take_back("m_takeback0000009a", wire, back=False))
    _pull(proj, conn, take_back("m_takeback0000009b", wire, frm="ph_stranger01"))
    _pull(proj, conn, take_back("m_takeback0000009c", {**wire, "id": "g_ffffffffffffffff"}))
    _pull(proj, conn, take_back("m_takeback0000009d", {**wire, "sender": PEER}))
    assert [x["id"] for x in grants.listing(proj)] == [g["id"]]
    # the real one
    _pull(proj, conn, take_back("m_takeback0000009e", wire))
    assert grants.listing(proj) == []
    (kept,) = grants.listing(proj, all_=True)
    assert kept["taken_back_at"] and kept["taken_back_by"].startswith("human:")  # kept for the history
    # what it let through and has not started is no longer needed, and never starts
    rec = _rec(proj, queued)
    assert (rec["state"], rec["reason"]) == ("expired", commands.TAKEN_BACK)
    assert json.loads(run("relay", "done", queued["id"], "--json")[1])["ticket"] is None
    # the phones hear both
    commands.sync(proj)
    back = _states(conn, "grant")[-1]["state"]["grant"]
    assert back["id"] == g["id"] and back["taken_back_at"] and back["taken_back_by"].startswith("human:")
    assert _values(conn, queued)[-1] == "expired"
    # the next command asks again
    nxt = command("m_cmdstart0000009c")
    _pull(proj, conn, nxt)
    assert _rec(proj, nxt)["state"] == "waiting"
    # twice is the same answer
    _pull(proj, conn, take_back("m_takeback0000009f", wire))
    assert len(_states(conn, "grant")) == 2


def test_take_back_right_before_the_start_wins(proj, run, conn):  # noqa: F811
    """One lock for take back and start: the Allow is checked again when the ticket is about to be made."""
    with msgtrust.as_person(True):
        g = grants.give(proj, PHONE, "start_ticket", "workspace", "human:Severin")
    cmd = command("m_cmdstart0000010a")
    _pull(proj, conn, cmd)
    saved = relay.load_message(proj, cmd["id"])
    assert relay.allowed(proj, saved) == "permanent"
    with msgtrust.as_person(True):
        grants.end(proj, g["id"], "human:Severin")
    assert commands.start(proj, saved) is False
    assert _rec(proj, cmd)["state"] == "expired"
    assert json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"] is None


def test_start_on_a_ticket_that_is_already_here(proj, run, conn, new_ticket):  # noqa: F811
    tid = new_ticket("Winter routes")
    cmd = command("m_cmdstart0000011a", chat=chatstate.chat_id(WS, tid), ticket={"id": tid, "owner": WS})
    _pull(proj, conn, cmd)
    assert "start a ticket that is already here" in _allow_ticket(proj, cmd)["questions"][0]["text"]
    _pull(proj, conn, decision("m_decide000000011a", cmd, "allow_once"))
    assert json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"] == tid
    t = tickets.load(proj, tid)
    assert any("asked to start this: Check the winter routes" in h["text"] for h in t["history"])
    # a ticket of another workspace is never started here
    theirs = command("m_cmdstart0000011b", ticket={"id": tid, "owner": PEER})
    _pull(proj, conn, theirs)
    assert _rec(proj, theirs)["state"] == "expired"


def test_a_scope_picked_on_the_phone_never_serves_another_persons_always(proj, run, conn, monkeypatch):  # noqa: F811
    """More… on the phone may pick the whole workspace (§5.5), but only for that person's own Always: a scope
    left by a phone answer that was not taken never widens an Always given in the dashboard."""
    cmd = command("m_cmdstart0000012a")
    _pull(proj, conn, cmd)
    wide = {
        "id": "g_a1a1a1a1a1a1",
        "sender": PHONE,
        "receiver": WS,
        "action": "start_ticket",
        "scope": {"of": "workspace"},
        "created_at": "2026-12-01T09:00:00Z",
        "created_by": f"human:{PHONE}",
    }

    def refuse(*a, **kw):
        raise tickets.Refused("not now")

    with monkeypatch.context() as mp:
        mp.setattr(tickets, "answer", refuse)
        _pull(proj, conn, decision("m_decide00000000012a"[:18], cmd, "always", grant=wide))
    assert "always" not in _rec(proj, cmd) and grants.listing(proj) == []
    saved = relay.load_message(proj, cmd["id"])
    commands.give(proj, saved, "permanent", "human:Severin", "dashboard", proven=True)
    (g,) = grants.listing(proj)
    assert g["scope"] == {"of": "chat", "chat": CHAT}


def test_more_on_the_phone_can_give_the_whole_workspace(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000013a")
    _pull(proj, conn, cmd)
    wide = {
        "id": "g_a1a1a1a1a1a1",
        "sender": PHONE,
        "receiver": WS,
        "action": "start_ticket",
        "scope": {"of": "workspace"},
        "created_at": "2026-12-01T09:00:00Z",
        "created_by": f"human:{PHONE}",
    }
    _pull(proj, conn, decision("m_decide000000013a", cmd, "always", grant=wide))
    (g,) = grants.listing(proj)
    assert g["scope"] == {"of": "workspace"} and g["action"] == "start_ticket" and g["sender"] == PHONE
    other = command("m_cmdstart0000013b", chat=OTHER_CHAT)
    _pull(proj, conn, other)
    assert _rec(proj, other)["state"] == "allowed"
    # never another action
    make = command("m_cmdmake00000013c", sub="make_ticket")
    _pull(proj, conn, make)
    assert _rec(proj, make)["state"] == "waiting"


def test_a_run_under_an_always_tells_every_step_in_order(proj, run, conn):  # noqa: F811
    """ORCH-2836 (found by MSG-H on the one feed): an Always lets a command go received -> allowed -> started
    before the next pass. The devices never heard `allowed`, and the relay refuses a jump from open to started
    (409, and the phones then hear nothing for an hour): so the steps go in order, each with a higher rev."""
    cmd = command("m_cmdstart0000009a")
    _pull(proj, conn, cmd)
    _pull(proj, conn, decision("m_decide000000009a", cmd, "always"))
    tid = json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"]
    commands.sync(proj)
    nxt = command("m_cmdstart0000009b")
    _pull(proj, conn, nxt)
    assert _rec(proj, nxt)["state"] == "allowed"
    tid2 = json.loads(run("relay", "done", nxt["id"], "--json")[1])["ticket"]
    tickets.apply_op(proj, tid2, lambda tk: tk.__setitem__("status", "done"), by=tickets.SYSTEM)
    commands.sync(proj)
    assert tid and _values(conn, nxt) == ["allowed", "started", "finished"]
    revs = [m["state"]["rev"] for m in _states(conn) if m["state"]["of"] == nxt["id"]]
    assert revs == sorted(revs) and len(set(revs)) == 3
    commands.sync(proj)
    assert _values(conn, nxt) == ["allowed", "started", "finished"]  # told once


def test_a_step_the_relay_settled_is_not_told_again(proj, run, conn):  # noqa: F811
    """A device decided on the relay's feed (§12.3): the relay holds `allowed` already, so the workspace tells
    only what came after it (re-telling `allowed` could meet the relay's rev and stall every later state)."""
    from test_onesend import _relay_state

    cmd = command("m_cmdstart000000aa")
    _pull(proj, conn, cmd)
    commands.sync(proj)
    chatstate.apply(proj, _relay_state(cmd["id"], "allowed", 2, where="browser"))
    _pull(proj, conn, decision("m_decide00000000aa", cmd, "allow_once"))
    run("relay", "done", cmd["id"], "--json")
    assert _rec(proj, cmd)["state"] == "started"
    commands.sync(proj)
    assert _values(conn, cmd) == ["open", "started"]


def _conflict(status=409):
    e = tickets.Refused("The relay has a newer state of this item (rev 1). Send yours with a higher rev.")
    e.status = status
    return e


def test_a_state_behind_the_relay_goes_again_above_it_and_nothing_goes_quiet(proj, run, conn, monkeypatch):  # noqa: F811
    """ORCH-2836 (MSG-J red after MSG-H in one run): a device settled a command on the relay before this pass
    read it, so the relay refused the workspace's state with 409. That used to stop every state for an hour,
    the owner's confirmation of the next command too. Now the same state goes once more, above the relay's
    rev, and nothing waits."""
    from orch import onesend

    cmd = command("m_cmdstart000000ca")
    _pull(proj, conn, cmd)
    real, calls = onesend.send, []

    def once_behind(root, m):
        calls.append(m["id"])
        if len(calls) == 1:
            raise _conflict()
        return real(root, m)

    monkeypatch.setattr(onesend, "send", once_behind)
    commands.sync(proj)
    assert len(calls) == 2 and calls[0] != calls[1]  # a new message: it takes a rev above the one refused
    assert _values(conn, cmd) == ["open"]
    d = json.loads(commands._path(proj).read_text())
    assert not d.get("quiet_until") and _rec(proj, cmd)["told"] == _rec(proj, cmd)["rev"]
    # the next command's state is told at once (no back-off)
    monkeypatch.setattr(onesend, "send", real)
    nxt = command("m_cmdstart000000cb")
    _pull(proj, conn, nxt)
    commands.sync(proj)
    assert _values(conn, nxt) == ["open"]


def test_a_state_always_behind_stops_after_a_few_passes_and_holds_up_no_other(proj, run, conn, monkeypatch):  # noqa: F811
    from orch import onesend

    stuck, other = command("m_cmdstart000000da"), command("m_cmdstart000000db")
    _pull(proj, conn, stuck, other)
    real, tries = onesend.send, []

    def behind(root, m):
        if m["state"]["of"] == stuck["id"]:
            tries.append(m["id"])
            raise _conflict()
        return real(root, m)

    monkeypatch.setattr(onesend, "send", behind)
    for _ in range(commands.BEHIND_MAX + 2):
        commands.sync(proj)
    assert _values(conn, other) == ["open"] and _values(conn, stuck) == []
    assert len(tries) == 2 * commands.BEHIND_MAX  # the state + one lifted try per pass
    assert not json.loads(commands._path(proj).read_text()).get("quiet_until")


def test_a_refusal_that_is_not_409_still_backs_off(proj, run, conn, monkeypatch):  # noqa: F811
    from orch import onesend

    cmd = command("m_cmdstart000000ea")
    _pull(proj, conn, cmd)

    def old_relay(root, m):
        raise _conflict(422)

    monkeypatch.setattr(onesend, "send", old_relay)
    commands.sync(proj)
    assert json.loads(commands._path(proj).read_text()).get("quiet_until")


def test_people_refusal_reaches_the_devices(proj, run, conn, monkeypatch):
    from orch import people

    cmd = command("m_cmdrefused000001")
    _pull(proj, conn, cmd)
    nobody = {"label": "relay.rp_lea0000000001", "name": "Lea", "right": None}
    monkeypatch.setattr(people, "relay_person", lambda root, phone: nobody)
    _pull(proj, conn, decision("m_decrefused000001", cmd, "allow_once"))
    rec = _rec(proj, cmd)
    assert rec["state"] == "refused" and commands.allowed(proj, cmd) is None
    assert "has no access" in rec["reason"]
    commands.sync(proj)
    assert "has no access" in _states(conn)[-1]["state"]["reason"]
    assert people.view(proj)["refused"][-1]["device"] == PHONE


def test_people_refusal_of_a_browsers_decision_says_this_browser(proj, run, conn, monkeypatch):
    """ORCH-5599: the relay marks a web app browser's write with via.by "browser"; the reason it then shows
    said "this phone ..."."""
    from orch import people

    cmd = command("m_cmdrefused000002")
    _pull(proj, conn, cmd)
    nobody = {"label": "relay.rp_lea0000000001", "name": "Lea", "right": None}
    monkeypatch.setattr(people, "relay_person", lambda root, phone: nobody)
    dec = decision("m_decrefused000002", cmd, "allow_once")
    dec["via"] = {**dec["via"], "by": "browser"}
    _pull(proj, conn, dec)
    rec = _rec(proj, cmd)
    assert rec["state"] == "refused"
    said = (
        "The workspace did not accept it: the person of this browser has no access to this workspace; "
        "the relay's admin can change that."
    )
    assert rec["reason"] == said
    commands.sync(proj)
    assert _states(conn)[-1]["state"]["reason"] == said


@pytest.mark.parametrize("status", ["dropped", "done"])
def test_a_closed_allow_ticket_tells_the_command_as_refused(proj, run, conn, status):  # noqa: F811
    """ORCH-5611: the person closes the Allow ticket instead of answering it. The card closes on the phone
    with the next sync, as 'Put aside in the workspace' does; it does not stay open until its time is over."""
    cmd = command("m_cmdstart0000020a")
    _pull(proj, conn, cmd)
    commands.sync(proj)
    assert _rec(proj, cmd)["state"] == "waiting" and _values(conn, cmd) == ["open"]
    tid = relay._allow_ticket(proj, cmd["id"])
    code, out, err = run("ticket", "status", tid, status, "--by", "human:tester")
    assert code == 0, out + err
    relay.apply_allow_answers(proj)
    commands.sync(proj)
    rec = _rec(proj, cmd)
    assert rec["state"] == "refused" and rec["where"] == "workspace"
    assert rec["reason"] == "Put aside in the workspace"
    told = [m["state"] for m in _states(conn) if m["state"]["of"] == cmd["id"]]
    assert [s["value"] for s in told] == ["open", "refused"]
    assert told[-1]["reason"] == "Put aside in the workspace"
    # it is settled: a later Allow from the phone starts nothing
    _pull(proj, conn, decision("m_decide000000020a", cmd, "allow_once"))
    assert _rec(proj, cmd)["state"] == "refused"
    assert json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"] is None


def test_an_open_allow_ticket_keeps_the_command_waiting(proj, run, conn):  # noqa: F811
    cmd = command("m_cmdstart0000021a")
    _pull(proj, conn, cmd)
    commands.sync(proj)
    commands.sync(proj)
    assert _rec(proj, cmd)["state"] == "waiting" and _values(conn, cmd) == ["open"]


def test_a_start_that_made_no_ticket_is_told_as_failed(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-5611: the ticket a start_ticket names is closed between its Allow and its start. The command is
    told as failed with a reason; its record is not left in started."""
    tid = new_ticket("Winter routes")
    cmd = command("m_cmdstart0000022a", chat=chatstate.chat_id(WS, tid), ticket={"id": tid, "owner": WS})
    _pull(proj, conn, cmd)
    commands.sync(proj)
    _pull(proj, conn, decision("m_decide000000022a", cmd, "allow_once"))
    assert _rec(proj, cmd)["state"] == "allowed"
    tickets.apply_op(proj, tid, lambda tk: tk.__setitem__("status", "done"), by=tickets.SYSTEM)
    assert json.loads(run("relay", "done", cmd["id"], "--json")[1])["ticket"] is None
    rec = _rec(proj, cmd)
    assert rec["state"] == "failed" and rec["reason"] == "Its ticket was closed before it could start"
    commands.sync(proj)
    told = [m["state"] for m in _states(conn) if m["state"]["of"] == cmd["id"]]
    assert [s["value"] for s in told][-2:] == ["started", "failed"]
    assert told[-1]["reason"] == "Its ticket was closed before it could start"
