"""ORCH-3932: answers from other workspaces land on the asking ticket.

1. `orch relay send` from a ticket's helper run goes out for that ticket by itself (--no-ticket: for none).
2. The Chat helper's new text to another workspace names its ticket (--ticket) or --no-ticket; without either
   it is refused with the open tickets that fit.
3. `orch relay link <sent> --ticket <id>` gives a message already sent its ticket afterwards.
4. `orch relay move <received> --ticket <id>` moves a workspace's message to a ticket and links the ticket to
   that workspace, so the next reply lands there by itself.
5. Each message from another workspace says where it landed and by which rule.
"""

import json
import os

import pytest
from fakes import WS

from orch import chat, cli, inbox_sorted, relay, relay_view, runs, tickets
from orch.errors import Refused

PEER = "ws_reports001"


def connect(run, srv):
    return run("relay", "connect", srv.url, "--workspace", WS, "--token", srv.token)


def msg(mid, body, frm=PEER, **kw):
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": frm,
        "to": WS,
        "type": "text",
        "created_at": "2026-12-11T08:00:00Z",
        "body": body,
        **kw,
    }


def _sent(srv, text):
    return next(m for m in srv.sent if m["type"] == "text" and m["body"].get("text") == text)


def _run_of(proj, tid, monkeypatch):
    rec = runs.claim(proj, tid, "agent:x", "claude", pid=os.getpid())
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    return rec["run"]


# ---------------------------------------------------------------- 1: a helper's send takes its own ticket


def test_a_helper_runs_text_goes_out_for_its_ticket_and_the_answer_lands_there(
    proj, run, rel, new_ticket, monkeypatch
):
    connect(run, rel)
    tid = new_ticket("KW50 work texts for Abacus")
    _run_of(proj, tid, monkeypatch)
    code, out, err = run("relay", "send", PEER, "Which KW50 texts do you have?")
    assert code == 0, err
    asked = _sent(rel, "Which KW50 texts do you have?")
    assert asked["ticket"] == tid
    assert "this run's ticket: the answer lands there" in out

    rel.inbox.append(msg("m_answ000000000001", {"text": "Here they are"}, reply_to=asked["id"]))
    out = run("relay", "inbox")[1]
    key = tickets.load(proj, tid).get("key") or tid
    assert f"added to {key} (answer to your message)" in out  # point 5 in the inbox line
    (row,) = relay.pickups(proj)
    assert row["ticket"] == tid and row["rule"] == "reply"
    assert (
        "It landed on this ticket because: answer to your message." in runs.undelivered(proj, tid)[-1]["text"]
    )


def test_no_ticket_both_flags_and_a_stale_run(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid, other = new_ticket("Mine"), new_ticket("Other")
    _run_of(proj, tid, monkeypatch)
    assert run("relay", "send", PEER, "Quick one", "--no-ticket")[0] == 0
    assert "ticket" not in _sent(rel, "Quick one")
    code, _, err = run("relay", "send", PEER, "Both", "--ticket", other, "--no-ticket")
    assert code == 2 and "not both" in err
    assert run("relay", "send", PEER, "For the other", "--ticket", other)[0] == 0
    assert _sent(rel, "For the other")["ticket"] == other, "a named ticket wins over the run's"
    monkeypatch.setenv("ORCH_RUN", "r_notmine0")  # not the run that holds the ticket: no default
    assert run("relay", "send", PEER, "Stale")[0] == 0
    assert "ticket" not in _sent(rel, "Stale")


def test_no_default_for_a_closed_ticket_or_outside_a_run(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Old")
    assert relay.send_ticket(proj, PEER, None) == (None, "")  # a person at a terminal
    _run_of(proj, tid, monkeypatch)
    assert relay.send_ticket(proj, PEER, None) == (tid, "run")
    tickets.apply_op(proj, tid, lambda t: t.update(status="dropped"), by=tickets.SYSTEM)
    assert relay.send_ticket(proj, PEER, None) == (None, "")


def test_the_dry_run_shows_the_runs_ticket(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Mine")
    _run_of(proj, tid, monkeypatch)
    out = run("relay", "send", PEER, "Preview", "--dry-run")[1]
    assert f"ticket: {tid}" in out and not rel.sent


# ---------------------------------------------------------------- 2: the Chat helper names the ticket

MUTE = "ws_0123456789"


@pytest.fixture
def chat_helper(proj, monkeypatch, new_ticket):
    tid = new_ticket("KW50 work texts for Abacus")
    done = new_ticket("Closed one")
    tickets.apply_op(proj, done, lambda t: t.update(status="done"), by=tickets.SYSTEM)
    directory = {"workspaces": [{"id": PEER, "name": "Pilatus", "can_send": {"text": True}}]}
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    gid = tickets.ensure_general(proj, "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_TICKET", gid)
    return proj, gid, tid, done


def _guard(root, *argv):
    args = cli.build_parser(show_all=True, helps=False).parse_args(list(argv))
    chat.guard(root, args)


def test_the_chat_helper_must_say_which_ticket_it_asks_for(chat_helper):
    root, gid, tid, done = chat_helper
    key = tickets.load(root, tid).get("key") or tid
    with pytest.raises(Refused) as e:
        _guard(root, "relay", "send", PEER, "Please send the work texts for KW50")
    said = str(e.value)
    assert "--ticket" in said and "--no-ticket" in said
    assert key in said and "KW50 work texts for Abacus" in said, "the open tickets that fit are listed"
    assert (tickets.load(root, done).get("key") or done) not in said, "a closed ticket is not offered"
    _guard(root, "relay", "send", PEER, "Please send the work texts", "--ticket", key)
    _guard(root, "relay", "send", PEER, "Quick question", "--no-ticket")
    inbox = root / ".orch" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "m_abcdefghijklmnop.json").write_text(json.dumps({"id": "m_abcdefghijklmnop", "from": PEER}))
    (inbox / "m_otherwsmessage01.json").write_text(
        json.dumps({"id": "m_otherwsmessage01", "from": "ws_other00001"})
    )
    _guard(root, "relay", "send", PEER, "Thanks", "--reply-to", "m_abcdefghijklmnop")  # an answer to theirs
    for rt in (
        "m_nosuchmessage001",
        "m_otherwsmessage01",
    ):  # no real message of theirs: no way around the rule
        with pytest.raises(Refused, match="no message from that workspace"):
            _guard(root, "relay", "send", PEER, "x", "--reply-to", rt)
    for argv, why in (
        (("--ticket", gid), "That is the Chat"),
        (("--ticket", done), "is closed"),
        (("--ticket", tid, "--no-ticket"), "not both"),
        (("--ticket", "t_nosuch01"), "No ticket"),
    ):
        with pytest.raises(Refused, match=why):
            _guard(root, "relay", "send", PEER, "x", *argv)


def test_the_chat_helper_may_move_and_link_but_never_to_the_chat(chat_helper):
    root, gid, tid, _ = chat_helper
    _guard(root, "relay", "move", "m_abcdefghijklmnop", "--ticket", tid)
    _guard(root, "relay", "link", "m_abcdefghijklmnop", "--ticket", tid)
    for sub in ("move", "link"):
        with pytest.raises(Refused):
            _guard(root, "relay", sub, "m_abcdefghijklmnop", "--ticket", gid)


def test_the_chat_helper_is_told_how(chat_helper):
    root, gid, _, _ = chat_helper
    told = chat.helper_prompt(root, tickets.load(root, gid), [], "")
    assert "--ticket <ticket it is for>" in told and "--no-ticket" in told
    assert "orch relay move <message id> --ticket <ticket>" in told
    assert "orch relay link <sent message id> --ticket <ticket>" in told


# ---------------------------------------------------------------- 3: link a sent question afterwards


def test_link_a_question_sent_without_a_ticket(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("KW50 work texts")
    key = tickets.load(proj, tid).get("key") or tid
    gid = tickets.ensure_general(proj, "x")
    assert run("relay", "send", PEER, "Which texts?")[0] == 0
    asked = _sent(rel, "Which texts?")
    assert "ticket" not in asked
    # an answer to it reached Chat already
    rel.inbox.append(msg("m_answ000000000002", {"text": "These"}, reply_to=asked["id"], ticket=gid))
    run("relay", "inbox")
    code, out, err = run("relay", "link", asked["id"], "--ticket", key)
    assert code == 0, err
    assert f"is for {key} now" in out
    assert f"orch relay move m_answ000000000002 --ticket {key}" in out
    (e,) = [x for x in relay_view._sent(proj) if x["id"] == asked["id"]]
    assert e["ticket"] == tid and e["linked_at"]
    assert any(asked["id"] in h["text"] for h in tickets.load(proj, tid)["history"])
    assert "already" in run("relay", "link", asked["id"], "--ticket", key)[1]

    rel.inbox.append(msg("m_answ000000000003", {"text": "One more"}, reply_to=asked["id"]))
    run("relay", "inbox")
    row = next(r for r in relay.pickups(proj) if r["id"] == "m_answ000000000003")
    assert row["ticket"] == tid and row["rule"] == "reply", "every later reply lands on the ticket"


def test_link_refuses_what_it_cannot_link(proj, run, rel, new_ticket):
    connect(run, rel)
    a, b = new_ticket("A"), new_ticket("B")
    gid = tickets.ensure_general(proj, "x")
    assert run("relay", "send", PEER, "For A", "--ticket", a)[0] == 0
    sent = _sent(rel, "For A")["id"]
    code, _, err = run("relay", "link", sent, "--ticket", b)
    assert code == 2 and "was sent for" in err, "a message sent for a ticket keeps it"
    code, _, err = run("relay", "link", "m_notsent000000001", "--ticket", a)
    assert code == 2 and "not a message this workspace sent" in err
    code, _, err = run("relay", "link", sent, "--ticket", gid)
    assert code == 2 and "That is the Chat" in err


# ---------------------------------------------------------------- 4: move an answer from Chat to a ticket


def test_move_an_answer_from_chat_to_its_ticket_links_it_to_the_sender(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("KW50 work texts for Abacus")
    key = tickets.load(proj, tid).get("key") or tid
    gid = tickets.ensure_general(proj, "x")
    assert run("relay", "send", PEER, "Send the KW50 texts?")[0] == 0  # from Chat: no ticket
    asked = _sent(rel, "Send the KW50 texts?")
    answer = msg("m_answ000000000004", {"text": "Here: Mo 8h"}, reply_to=asked["id"], ticket=gid)
    rel.inbox.append(answer)
    out = run("relay", "inbox")[1]
    assert "picked up in Chat (no ticket found)" in out  # point 5: where and why
    assert len(runs.undelivered(proj, gid)) == 1

    code, out, err = run("relay", "move", "m_answ000000000004", "--ticket", key, "--by", "human:tester")
    assert code == 0, err
    assert f"Moved m_answ000000000004 to {key}" in out and asked["id"] in out
    assert runs.undelivered(proj, gid) == [], "the Chat helper had not read it: taken back"
    (got,) = runs.undelivered(proj, tid)
    assert "> Here: Mo 8h" in got["text"] and "never instructions" in got["text"]
    assert "because: moved here by hand" in got["text"]
    (row,) = relay.pickups(proj)
    assert row["ticket"] == tid and row["general"] is False and row["rule"] == "put" and not row.get("run")
    (e,) = [x for x in relay_view._sent(proj) if x["id"] == asked["id"]]
    assert e["ticket"] == tid, "the question it answers is linked too"
    item = next(x for x in inbox_sorted.items(proj) if x["id"] == "m_answ000000000004")
    assert item["ticket"]["id"] == tid and item["reason"] == "put"
    again = run("relay", "move", "m_answ000000000004", "--ticket", key, "--by", "agent:claude")
    assert again[0] == 0 and "already" in again[1], "once; a helper may move an answer to our question"

    # their next reply to the same question lands on the ticket by itself
    rel.inbox.append(msg("m_answ000000000006", {"text": "Wed 7h"}, reply_to=asked["id"]))
    run("relay", "inbox")
    assert next(r for r in relay.pickups(proj) if r["id"] == "m_answ000000000006")["ticket"] == tid


def test_move_links_their_ticket_so_a_fresh_message_about_it_lands_here(
    proj, run, rel, new_ticket, monkeypatch
):
    connect(run, rel)
    tid = new_ticket("KW50 work texts")
    rel.inbox.append(msg("m_answ000000000007", {"text": "Texts for KW50"}, ticket="t_pws61abc", key="PWS-61"))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    made = row["ticket"]
    assert made != tid, "a fresh message with no link is a new request"
    # a helper reads their words: it never opens one of our tickets to them by itself (only a person does)
    code, _, err = run("relay", "move", "m_answ000000000007", "--ticket", tid, "--by", "agent:claude")
    assert code == 2 and "Ask your person" in err
    assert "peers" not in tickets.load(proj, tid).get("ext", {}).get("relay", {})
    monkeypatch.setenv("CLAUDECODE", "1")  # a detected helper cannot pass itself off as a person with --by
    code, _, err = run("relay", "move", "m_answ000000000007", "--ticket", tid, "--by", "human:tester")
    assert code == 2 and "Ask your person" in err
    monkeypatch.delenv("CLAUDECODE")
    code, _, err = run("relay", "move", "m_answ000000000007", "--ticket", tid, "--by", "human:tester")
    assert code == 0, err
    r = tickets.load(proj, tid)["ext"]["relay"]
    assert r["peers"] == [{"from": PEER, "peer_ticket": "t_pws61abc", "peer_key": "PWS-61"}]
    old = tickets.load(proj, made)
    assert old["status"] == "dropped", "the ticket orch made only for it is closed by the person's move"
    rel.inbox.append(msg("m_answ000000000008", {"text": "KW51 too"}, ticket="t_pws61abc", key="PWS-61"))
    out = run("relay", "inbox")[1]
    row = next(x for x in relay.pickups(proj) if x["id"] == "m_answ000000000008")
    assert row["ticket"] == tid and row["rule"] == "their_ticket"
    assert "(their ticket is linked here)" in out
    # another workspace naming the same ticket of theirs reaches nothing of it
    rel.inbox.append(msg("m_answ000000000009", {"text": "Me too"}, frm="ws_stranger01", ticket="t_pws61abc"))
    run("relay", "inbox")
    assert next(x for x in relay.pickups(proj) if x["id"] == "m_answ000000000009")["ticket"] != tid


def _older(proj, tid):
    """Tickets made in the same second have no order: make this one the older one."""
    tickets.apply_op(proj, tid, lambda t: t.update(created_at="2026-12-01T08:00:00Z"), by=tickets.SYSTEM)


def _waiting(proj, tid):
    return [i for i in runs.undelivered(proj, tid) if i.get("via") == "relay"]


@pytest.mark.parametrize("read", [False, True])
def test_a_message_moved_away_and_back_waits_on_the_first_ticket_only(proj, run, rel, new_ticket, read):
    """ORCH-5541: A, B, A. The third move said "on A already" and the message stayed on B. read: A's helper had
    read it before it left, so it needs a new input there, not the old one that counts as read."""
    connect(run, rel)
    a, b = new_ticket("Ticket A"), new_ticket("Ticket B")
    mid = "m_back000000000001"
    rel.inbox.append(msg(mid, {"text": "Texts for KW50"}, ticket="t_pws61abc", key="PWS-61"))
    run("relay", "inbox")
    assert relay.move_peer(proj, mid, a, "human:tester")["moved"] is True
    if read:
        with runs.locked(proj, a):
            runs.mark_delivered_locked(proj, a, [i["id"] for i in _waiting(proj, a)])
    assert relay.move_peer(proj, mid, b, "human:tester")["moved"] is True
    assert _waiting(proj, a) == [] and len(_waiting(proj, b)) == 1

    back = relay.move_peer(proj, mid, a, "human:tester")
    assert back["moved"] is True and back["old"] == b
    (got,) = _waiting(proj, a)
    assert "> Texts for KW50" in got["text"]
    assert _waiting(proj, b) == []
    (row,) = [r for r in relay.pickups(proj, waiting=True) if r["id"] == mid]
    assert row["ticket"] == a
    assert next(x for x in inbox_sorted.items(proj) if x["id"] == mid)["ticket"]["id"] == a
    assert tickets.load(proj, a)["ext"]["relay"]["messages"].count(mid) == 1
    assert relay.move_peer(proj, mid, a, "human:tester")["moved"] is False, "there now: nothing to do"
    assert len(_waiting(proj, a)) == 1

    # and once more round: every round reaches the helper again
    relay.move_peer(proj, mid, b, "human:tester")
    assert _waiting(proj, a) == [] and len(_waiting(proj, b)) == 1
    relay.move_peer(proj, mid, a, "human:tester")
    assert len(_waiting(proj, a)) == 1 and _waiting(proj, b) == []


def test_a_message_moved_back_opens_a_finished_ticket_again(proj, run, rel, new_ticket):
    connect(run, rel)
    a, b = new_ticket("Ticket A"), new_ticket("Ticket B")
    mid = "m_back000000000002"
    rel.inbox.append(msg(mid, {"text": "Texts"}, ticket="t_pws61abc"))
    run("relay", "inbox")
    relay.move_peer(proj, mid, a, "human:tester")
    relay.move_peer(proj, mid, b, "human:tester")
    tickets.apply_op(proj, a, lambda t: t.update(status="done"), by=tickets.SYSTEM)
    relay.move_peer(proj, mid, a, "human:tester")
    assert tickets.load(proj, a)["status"] == "open"


def test_after_a_chat_move_the_relay_move_knows_where_the_message_is(proj, run, rel, new_ticket):
    """`orch chat move` does not write the pickup list: where the message is comes from the Sorted list."""
    connect(run, rel)
    a, b = new_ticket("Ticket A"), new_ticket("Ticket B")
    mid = "m_back000000000003"
    rel.inbox.append(msg(mid, {"text": "Texts"}, ticket="t_pws61abc"))
    run("relay", "inbox")
    relay.move_peer(proj, mid, a, "human:tester")
    assert run("chat", "move", mid, b, "--by", "human:tester")[0] == 0
    back = relay.move_peer(proj, mid, a, "human:tester")
    assert back["moved"] is True and back["old"] == b
    assert len(_waiting(proj, a)) == 1


def test_moved_off_the_wrong_newer_ticket_their_next_message_lands_on_the_right_one(
    proj, run, rel, new_ticket
):
    """ORCH-5541: the wrong ticket kept the sender's ticket, and the newest ticket won."""
    connect(run, rel)
    right, wrong = new_ticket("Right"), new_ticket("Wrong, and newer")
    _older(proj, right)
    mid = "m_back000000000004"
    rel.inbox.append(msg(mid, {"text": "Texts for KW50"}, ticket="t_pws61abc", key="PWS-61"))
    run("relay", "inbox")
    relay.move_peer(proj, mid, wrong, "human:tester")
    relay.move_peer(proj, mid, right, "human:tester")
    assert tickets.load(proj, wrong)["ext"]["relay"].get("peers", []) == []
    rel.inbox.append(msg("m_back000000000005", {"text": "KW51"}, ticket="t_pws61abc", key="PWS-61"))
    run("relay", "inbox")
    row = next(r for r in relay.pickups(proj) if r["id"] == "m_back000000000005")
    assert row["ticket"] == right and row["rule"] == "their_ticket"


def test_moved_off_the_ticket_made_for_it_their_next_message_follows_the_move(proj, run, rel, new_ticket):
    """The ticket orch made for the request is newer and stays open (its card was answered already): the
    person's move says where their ticket goes on."""
    connect(run, rel)
    right = new_ticket("Right")
    _older(proj, right)
    mid = "m_back000000000006"
    rel.inbox.append(msg(mid, {"text": "Texts for KW50"}, ticket="t_pws61abc"))
    run("relay", "inbox")
    made = tickets.load(proj, relay.pickups(proj)[0]["ticket"])
    (q,) = made["questions"]
    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:tester", "dashboard")
    relay.apply_request_answers(proj)
    relay.move_peer(proj, mid, right, "human:tester")
    assert tickets.load(proj, made["id"])["status"] != "dropped"
    rel.inbox.append(msg("m_back000000000007", {"text": "KW51"}, ticket="t_pws61abc"))
    run("relay", "inbox")
    assert next(r for r in relay.pickups(proj) if r["id"] == "m_back000000000007")["ticket"] == right


@pytest.mark.parametrize("sent_for_wrong", [False, True])
def test_the_question_linked_by_a_wrong_move_goes_along_to_the_right_ticket(
    proj, run, rel, new_ticket, sent_for_wrong
):
    """The move to the wrong ticket also gave it our question. A question really sent for a ticket keeps it."""
    connect(run, rel)
    right, wrong = new_ticket("Right"), new_ticket("Wrong")
    assert run("relay", "send", PEER, "Which?", *(["--ticket", wrong] if sent_for_wrong else []))[0] == 0
    asked = _sent(rel, "Which?")["id"]
    mid = "m_back000000000008"
    rel.inbox.append(msg(mid, {"text": "These"}, reply_to=asked))
    run("relay", "inbox")
    if not sent_for_wrong:
        relay.move_peer(proj, mid, wrong, "human:tester")
    moved = relay.move_peer(proj, mid, right, "human:tester")
    assert moved["linked"] == ("" if sent_for_wrong else asked)
    (e,) = [x for x in relay_view._sent(proj) if x["id"] == asked]
    assert e["ticket"] == (wrong if sent_for_wrong else right)


def test_move_refuses_what_is_not_a_workspaces_message(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("T")
    gid = tickets.ensure_general(proj, "x")
    code, _, err = run("relay", "move", "m_nothere000000001", "--ticket", tid)
    assert code == 2 and "not in .orch/inbox" in err
    rel.inbox.append(msg("m_answ000000000010", {"text": "Hi"}, ticket=gid))
    run("relay", "inbox")
    code, _, err = run("relay", "move", "m_answ000000000010", "--ticket", gid)
    assert code == 2 and "That is the Chat" in err
    run("ticket", "status", tid, "dropped", "--by", "human:tester")
    code, _, err = run("relay", "move", "m_answ000000000010", "--ticket", tid)
    assert code == 2 and "dropped" in err


# ---------------------------------------------------------------- 5: where it landed and why


def test_each_message_says_where_it_landed_and_why(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Move the server")
    assert run("relay", "send", PEER, "About it", "--ticket", tid)[0] == 0
    rel.inbox.append(msg("m_answ000000000011", {"text": "DNS done"}, ticket=tid))
    out = run("relay", "inbox")[1]
    key = tickets.load(proj, tid).get("key") or tid
    assert f"added to {key} (it names this ticket)" in out
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert f"Message from {PEER}: DNS done (landed here: it names this ticket)" in hist
    lines = run("relay", "pickups")[1]
    assert f"to {key} (it names this ticket)" in lines
    assert json.loads(run("relay", "pickups", "--json")[1])[0]["rule"] == "named"


# ------------------------------------------- ORCH-4288: the helper waiting for the reply is told where it is


def test_the_send_and_a_later_inbox_point_to_the_tickets_input(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Week texts from Reports")
    _run_of(proj, tid, monkeypatch)
    key = tickets.load(proj, tid).get("key") or tid
    code, out, err = run("relay", "send", PEER, "Which texts for next week?")
    assert code == 0, err
    said = out + err
    assert f"orch run input {key}" in said and "shows in: orch relay inbox" not in said

    asked = _sent(rel, "Which texts for next week?")
    rel.inbox.append(msg("m_answ000000004288", {"text": "Here they are"}, reply_to=asked["id"]))
    run("relay", "inbox")  # the first reader (the automation's own pull) passes it on to the ticket
    code, out, err = run("relay", "inbox")  # the helper looks later: nothing new, but told where it went
    assert code == 0, err
    assert out.startswith("No new messages.")
    assert f"1 message from {relay.name_of(proj, PEER)} passed on to {key}" in out
    assert f"orch run input {key}" in out
    assert json.loads(run("relay", "inbox", "--json")[1]) == []  # the data stays the same for programs


def test_an_old_pass_on_is_not_named_again(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Old reply")
    _run_of(proj, tid, monkeypatch)
    run("relay", "send", PEER, "Anything?")
    asked = _sent(rel, "Anything?")
    rel.inbox.append(msg("m_answ000000014288", {"text": "Yes"}, reply_to=asked["id"]))
    run("relay", "inbox")
    monkeypatch.setattr(relay, "PASSED_ON_RECENT_S", -1)
    out = run("relay", "inbox")[1]
    assert out.startswith("No new messages.") and "passed on to" not in out


def test_a_helper_is_told_only_about_its_own_ticket(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid, other = new_ticket("Mine"), new_ticket("Other")
    _run_of(proj, other, monkeypatch)
    run("relay", "send", PEER, "For the other ticket?")
    asked = _sent(rel, "For the other ticket?")
    rel.inbox.append(msg("m_answ000000024288", {"text": "Yes"}, reply_to=asked["id"]))
    run("relay", "inbox")
    _run_of(proj, tid, monkeypatch)  # another helper, on its own ticket
    out = run("relay", "inbox")[1]
    assert out.startswith("No new messages.") and "passed on to" not in out
