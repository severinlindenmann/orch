"""open_chat (message-standard.md §5.1, §5.7; ORCH-2678, ORCH-2814): New chat and Add to this chat as a v2
command. The workspace takes it like make a ticket (execution record, card with Allow this phone, Always as a
grant), and once it is allowed orch itself opens the chat or adds the workspaces: no helper picks it up. The
phones hear its state; a workspace that sent a command hears its state too."""

import json

import pytest
from fakes import WS
from test_chat_groups import entry
from test_phone_proposal import PHONE
from test_relay_client import PEER
from test_relay_commands import _allow_ticket, _pull, _rec, _states, _valid, command, decision

from orch import chat_groups, chatstate, commands, grants, msgtrust, relay, tickets

HOME = "ws_hom0000001"


def _connect(proj, run, rel, *ws):
    rel.snapshot["serves"] = ["fanout"]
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


# ---- ORCH-2843: a chat names the ticket it acts on; a grant for chat A never reaches ticket B --------------


def _given(proj, sender, scope):
    with msgtrust.as_person(True):
        return grants.give(proj, sender, "open_chat", scope, "human:Severin")


def _to_sender_about(rel, ws, tid):
    """Anything sent to `ws` that shares ticket `tid` or its chat (the joining card)."""
    out = []
    for m in rel.sent:
        b = m.get("body") if isinstance(m.get("body"), dict) else {}
        if m.get("to") == ws and ("shared_ticket" in b or "shared_chat" in b) and tid in json.dumps(m):
            out.append(m)
    return out


def _two_tickets(proj, run, rel, new_ticket):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    a, b = new_ticket("Winter routes"), new_ticket("Board salaries")
    tickets.apply_op(
        proj, b, lambda t: tickets.add_history(t, "human:tester", "private line", "chat"), by="human:tester"
    )
    return a, b


@pytest.mark.parametrize("scope", ["chat", "ticket", "workspace"])
def test_a_chat_grant_never_adds_members_to_another_ticket(proj, run, rel, new_ticket, scope):
    """The attack: a connected workspace with an open_chat Always for chat A sends a correctly hashed command
    with chat = A but command.ticket = B. It never runs, whatever grant exists; B gets no member, nothing of B
    is sent, and pulling again never runs it later."""
    a, b = _two_tickets(proj, run, rel, new_ticket)
    chat_a = chatstate.chat_id(WS, a)
    _given(proj, HOME, {"chat": f"chat:{chat_a}", "ticket": f"ticket:{b}", "workspace": "workspace"}[scope])
    cmd = command(
        "m_cmdopen284300001",
        frm=HOME,
        sub="open_chat",
        chat=chat_a,
        ticket={"id": b, "owner": WS},
        members=[HOME],
    )
    _pull(proj, rel, cmd)
    rec = _rec(proj, cmd)
    assert rec["state"] == "expired" and rec["reason"] == commands.NOT_ITS_CHAT
    assert relay.allowed(proj, relay.load_message(proj, cmd["id"])) is None
    assert not chat_groups._is_member(proj, b, HOME) and not chat_groups._is_member(proj, a, HOME)
    assert _to_sender_about(rel, HOME, b) == []
    assert not any("asked to add" in h["text"] for h in tickets.load(proj, b)["history"])
    # the same command again, and every later pull: it never runs
    _pull(proj, rel, cmd)
    _pull(proj, rel)
    assert commands.run_allowed(proj) == []
    assert _rec(proj, cmd)["state"] == "expired"
    assert not chat_groups._is_member(proj, b, HOME)
    assert _to_sender_about(rel, HOME, b) == []


@pytest.mark.parametrize("scope", ["chat", "ticket", "workspace"])
def test_add_to_this_chat_with_the_tickets_own_chat_runs(proj, run, rel, new_ticket, scope):
    a, b = _two_tickets(proj, run, rel, new_ticket)
    chat_b = chatstate.chat_id(WS, b)
    _given(proj, HOME, {"chat": f"chat:{chat_b}", "ticket": f"ticket:{b}", "workspace": "workspace"}[scope])
    cmd = command(
        "m_cmdopen284300002",
        frm=HOME,
        sub="open_chat",
        chat=chat_b,
        ticket={"id": b, "owner": WS},
        members=[HOME],
    )
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "finished"
    assert chat_groups._is_member(proj, b, HOME) and not chat_groups._is_member(proj, a, HOME)


def test_a_chat_grant_for_a_never_covers_ticket_b_even_with_bs_chat(proj, run, rel, new_ticket):
    """The consistent command for B under a grant for A's chat only: it waits for the person, never runs."""
    a, b = _two_tickets(proj, run, rel, new_ticket)
    _given(proj, HOME, f"chat:{chatstate.chat_id(WS, a)}")
    cmd = command(
        "m_cmdopen284300003",
        frm=HOME,
        sub="open_chat",
        chat=chatstate.chat_id(WS, b),
        ticket={"id": b, "owner": WS},
        members=[HOME],
    )
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "waiting"
    assert not chat_groups._is_member(proj, b, HOME)


def test_a_start_on_another_ticket_with_a_chat_grant_never_runs(proj, run, rel, new_ticket):
    """start_ticket has the same pair of fields: chat A naming ticket B is refused the same way."""
    a, b = _two_tickets(proj, run, rel, new_ticket)
    chat_a = chatstate.chat_id(WS, a)
    with msgtrust.as_person(True):
        grants.give(proj, HOME, "start_ticket", f"chat:{chat_a}", "human:Severin")
    cmd = command("m_cmdstrt284300005", frm=HOME, chat=chat_a, ticket={"id": b, "owner": WS})
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "expired"
    assert relay.done(proj, cmd["id"])["ticket"] is None
    assert not any("asked to start this" in h["text"] for h in tickets.load(proj, b)["history"])


def test_a_record_from_before_the_fix_never_runs_on_another_ticket(proj, run, rel, new_ticket, monkeypatch):
    """A mismatched record already allowed (or started) before ORCH-2843: the checks at start and at the Add
    stop it."""
    a, b = _two_tickets(proj, run, rel, new_ticket)
    chat_a = chatstate.chat_id(WS, a)
    _given(proj, HOME, f"chat:{chat_a}")
    cmd = command(
        "m_cmdopen284300004",
        frm=HOME,
        sub="open_chat",
        chat=chat_a,
        ticket={"id": b, "owner": WS},
        members=[HOME],
    )
    with monkeypatch.context() as mp:  # the old code: no chat check, and nothing ran it yet
        mp.setattr(commands, "_chat_fits", lambda root, rec: True)
        mp.setattr(commands, "run_allowed", lambda root: [])
        _pull(proj, rel, cmd)
        assert _rec(proj, cmd)["state"] == "allowed"
    assert commands.run_allowed(proj) == []
    assert relay.done(proj, cmd["id"])["ticket"] is None
    assert _rec(proj, cmd)["state"] == "expired"
    # started before the fix (a crash between start and the Add): the Add itself refuses it
    with commands.lock(proj):
        d = commands._load(proj)
        rec = d["runs"][commands._key(cmd)]
        rec["state"] = "started"
        commands._save(proj, d)
    commands.open_chat_done(proj, relay.load_message(proj, cmd["id"]), b)
    assert _rec(proj, cmd)["state"] == "failed"
    assert not chat_groups._is_member(proj, b, HOME)
    assert _to_sender_about(rel, HOME, b) == []


# ---- ORCH-5606: an open_chat cut off after its start, and the first text of a New chat under an Always ----


def test_an_open_chat_cut_off_after_its_start_is_failed_on_the_next_pull(
    proj, run, rel, new_ticket, monkeypatch
):
    """§6.4: a record left at `started` becomes failed ("Interrupted") and is never run again by itself."""
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    tid = new_ticket("Winter routes")
    chat = chatstate.chat_id(WS, tid)
    _always(proj, PHONE, chat)
    cmd = command(
        "m_cmdopen00000020a", sub="open_chat", chat=chat, ticket={"id": tid, "owner": WS}, members=[HOME]
    )
    calls = []

    def full_disk(*a, **k):
        calls.append(1)
        raise OSError("No space left on device")

    real = chat_groups.add_member
    monkeypatch.setattr(chat_groups, "add_member", full_disk)
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "started" and calls == [1]
    monkeypatch.setattr(chat_groups, "add_member", real)
    _pull(proj, rel)
    rec = _rec(proj, cmd)
    assert rec["state"] == "failed" and rec["reason"] == commands.INTERRUPTED, rec
    assert not chat_groups._is_member(proj, tid, HOME)  # never run again by itself
    commands.sync(proj)
    assert _values(rel, cmd)[-1] == "failed"
    _pull(proj, rel)
    assert _rec(proj, cmd)["state"] == "failed"


def test_the_first_text_of_a_new_chat_under_an_always_is_on_its_ticket(proj, run, rel):
    """No card shows the text when an Always lets the New chat in: it is the chat's first line."""
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    _given(proj, PHONE, "workspace")
    cmd = command("m_cmdopen00000021a", sub="open_chat", title="Plan the trip", task="Where do we go in May?")
    _pull(proj, rel, cmd)
    assert _rec(proj, cmd)["state"] == "finished"
    t = tickets.load(proj, relay._ticket_by_message(proj, cmd["id"]))
    assert not t.get("questions")  # the Always let it in: no card
    said = [h for h in t["history"] if h["text"] == "Where do we go in May?"]
    assert len(said) == 1 and said[0]["chat_message"] is True, t["history"]
