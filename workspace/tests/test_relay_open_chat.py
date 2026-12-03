"""open_chat (message-standard.md §5.1, §5.7; ORCH-2678, ORCH-2814): New chat and Add to this chat as a v2
command. The workspace takes it like make a ticket (execution record, card with Allow this phone, Always as a
grant), and once it is allowed orch itself opens the chat or adds the workspaces: no helper picks it up. The
phones hear its state; a workspace that sent a command hears its state too."""

import json

from fakes import WS
from test_chat_groups import entry
from test_phone_proposal import PHONE
from test_relay_client import PEER
from test_relay_commands import _allow_ticket, _pull, _rec, _states, _valid, command, decision

from orch import chat_groups, chatstate, commands, grants, msgtrust, relay, tickets

HOME = "ws_hom0000001"


def _connect(proj, run, rel, *ws):
    rel.snapshot["workspaces"]["workspaces"] = list(ws)
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0


def _values(rel, cmd):
    return [m["state"]["value"] for m in _states(rel) if m["state"]["of"] == cmd["id"]]


def _always(proj, sender, chat):
    with msgtrust.as_person(True):
        return grants.give(proj, sender, "open_chat", f"chat:{chat}", "human:Severin")


def test_new_chat_from_the_phone_asks_then_orch_opens_it(proj, run, rel):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    cmd = command("m_cmdopen00000001a", sub="open_chat", title="Plan the trip", task="Where do we go in May?")
    _pull(proj, rel, cmd)
    q = _allow_ticket(proj, cmd)["questions"][0]
    assert q["options"] == ["Allow this chat", "Always allow chats from this phone in this chat", "Decline"]
    assert q["text"].startswith("Your phone iPhone wants to open a chat here: Plan the trip")
    assert _rec(proj, cmd)["state"] == "waiting"
    commands.sync(proj)
    _pull(proj, rel, decision("m_decide000000001a", cmd, "allow_once"))
    # no `orch relay done`: orch opened the chat itself
    rec = _rec(proj, cmd)
    assert rec["state"] == "finished", rec
    tid = relay._ticket_by_message(proj, cmd["id"])
    assert tickets.load(proj, tid)["title"] == "From your phone iPhone: Plan the trip"
    assert cmd["id"] in relay.seen(proj)
    commands.sync(proj)
    assert _values(rel, cmd)[0] == "open" and _values(rel, cmd)[-1] == "finished"


def test_add_to_this_chat_under_an_always_adds_the_workspace_at_once(proj, run, rel, new_ticket):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    tid = new_ticket("Winter routes")
    chat = chatstate.chat_id(WS, tid)
    _always(proj, PHONE, chat)
    cmd = command(
        "m_cmdopen00000002a",
        sub="open_chat",
        chat=chat,
        title="Winter routes",
        task="Add Home to this chat",
        ticket={"id": tid, "owner": WS},
        members=[WS, HOME],
    )
    _pull(proj, rel, cmd)
    assert relay._allow_ticket(proj, cmd["id"]) is None  # the Always let it in: no card
    assert chat_groups._is_member(proj, tid, HOME)
    assert _rec(proj, cmd)["state"] == "finished"
    assert any("asked to add Home to this chat" in h["text"] for h in tickets.load(proj, tid)["history"])
    commands.sync(proj)
    assert _values(rel, cmd)[-1] == "finished"


def test_add_of_a_workspace_that_cannot_join_fails_with_the_reason(proj, run, rel, new_ticket):
    one_way = entry(HOME, "Home", "home", "teal")
    one_way["accepts_from"]["text"] = False
    _connect(proj, run, rel, one_way)
    tid = new_ticket("Winter routes")
    chat = chatstate.chat_id(WS, tid)
    _always(proj, PHONE, chat)
    cmd = command(
        "m_cmdopen00000003a", sub="open_chat", chat=chat, ticket={"id": tid, "owner": WS}, members=[HOME]
    )
    _pull(proj, rel, cmd)
    assert not chat_groups._is_member(proj, tid, HOME)
    rec = _rec(proj, cmd)
    assert rec["state"] == "failed" and "not connected both ways" in rec["reason"]
    commands.sync(proj)
    (last,) = [m for m in _states(rel) if m["state"]["of"] == cmd["id"] and m["state"]["value"] == "failed"]
    assert "Ask the admin" in last["state"]["reason"]


def test_add_to_a_ticket_that_is_not_here_is_no_longer_needed(proj, run, rel):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    cmd = command(
        "m_cmdopen00000004a", sub="open_chat", ticket={"id": "t_nothere1", "owner": WS}, members=[HOME]
    )
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "expired"


def test_a_workspace_that_sent_a_command_hears_its_state(proj, run, rel):
    """ORCH-2678: the target writes the state of a command (§6.5) and sends it to the sender too."""
    _connect(proj, run, rel, {"id": PEER, "name": "Reports"})
    cmd = command("m_cmdmake00000005a", frm=PEER, sub="make_ticket")
    _pull(proj, rel, cmd)
    commands.sync(proj)
    commands.sync(proj)  # told once
    back = [m for m in rel.sent if m.get("schema") == "orch.msg/2" and m.get("to") == PEER]
    assert [m["state"]["value"] for m in back] == ["open"]
    for m in back:
        _valid(m)
        assert m["kind"] == "state" and m["subtype"] == "item" and m["from"] == WS
        assert m["state"]["of"] == cmd["id"]
    with msgtrust.as_person(True):
        relay.give_allow(proj, cmd["id"], "once", "human:Severin", "cli", proven=True)
    commands.sync(proj)
    back = [m for m in rel.sent if m.get("schema") == "orch.msg/2" and m.get("to") == PEER]
    assert [m["state"]["value"] for m in back] == ["open", "allowed"]
    assert len({m["id"] for m in back}) == 2  # its own message id, never the phones' copy
    assert json.dumps(back).count("ora_") == 0
