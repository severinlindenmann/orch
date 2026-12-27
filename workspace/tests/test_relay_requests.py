"""ORCH-2575: a workspace's new request (a message that names no ticket here) gets a ticket of its own.

A workspace the person lets give tasks here (a standing Always allow) gets it started by itself; any other
waits for the person's OK on one card. Only a person answers that card. The sender hears the ticket key.
"""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg

from orch import inbox_chat, relay, runs, tickets, toread
from orch.errors import Refused


def _may_give_tasks(proj, peer=PEER) -> None:
    a = relay.allows(proj)
    a["given"].append(
        {
            "token": "ora_standing0000000000000",
            "peer": peer,
            "kind": "delegate",
            "key": None,
            "mode": "permanent",
            "message_id": "m_dele000000000900",
            "used": True,
        }
    )
    relay._save_allows(proj, a)


def _request(rel, mid, text="Please check our invoice", **kw):
    rel.inbox.append(msg(mid, "text", {"text": text}, **kw))


def test_a_workspace_that_may_give_tasks_gets_a_started_ticket(proj, run, rel):
    connect(run, rel)
    _may_give_tasks(proj)
    _request(rel, "m_reqs000000000001")
    out = run("relay", "inbox")[1]
    (row,) = relay.pickups(proj, waiting=True)
    t = tickets.load(proj, row["ticket"])
    assert f"made {t['key']}" in out and "waiting for your OK" not in out
    assert t["questions"] == [] and not t.get("general")
    assert t["title"].endswith("Please check our invoice")
    assert t["ext"]["relay"]["from"] == PEER and t["ext"]["relay"]["request_message"] == "m_reqs000000000001"
    assert any("start by themselves here" in h["text"] for h in t["history"])
    (told,) = runs.undelivered(proj, t["id"])
    assert "> Please check our invoice" in told["text"] and "ask list still applies" in told["text"]
    assert f"--ticket {t['id']}" in told["text"], "the answer goes back about this ticket"


def test_a_new_request_waits_for_the_person_and_yes_starts_it(proj, run, rel):
    connect(run, rel)
    _request(rel, "m_reqs000000000002")
    assert "waiting for your OK" in run("relay", "inbox")[1]
    (row,) = relay.pickups(proj)
    assert relay.pickups(proj, waiting=True) == []
    t = tickets.load(proj, row["ticket"])
    (q,) = t["questions"]
    assert q["kind"] == "relay:request" and q["options"] == [
        relay.REQUEST_YES,
        relay.REQUEST_ANSWER,
        relay.REQUEST_NO,
    ]
    assert '"Please check our invoice"' in q["text"]
    # E2E r12 #21: Review lists it, marked as a new request (it holds up no work until the person says
    # Work on it)
    from orch import review

    (item,) = [i for i in review.stack(proj) if i["ticket"] == t["id"]]
    assert item["new_request"] is True and item["card_kind"]["lane"] == "holds_up"
    tickets.ask(proj, t["id"], "Which colour?", ["Red", "Blue"], None, "agent:claude")
    other = [i for i in review.stack(proj) if i["ticket"] == t["id"] and i["key"] != q["id"]]
    assert other and "new_request" not in other[0]

    tickets.answer(proj, t["id"], q["id"], relay.REQUEST_YES, "agent:claude", "cli")
    relay.apply_request_answers(proj)
    assert relay.pickups(proj, waiting=True) == [], "a helper's answer never lets it start"


def test_the_persons_yes_lets_the_helper_start(proj, run, rel):
    connect(run, rel)
    _request(rel, "m_reqs000000000003")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    q = tickets.load(proj, row["ticket"])["questions"][0]
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    rows = run("relay", "pickups", "--waiting", "--json")[1]
    assert row["id"] in rows, "the automation's next look settles the answer and starts it"
    assert tickets.load(proj, row["ticket"])["status"] != "dropped"


def test_a_helper_cannot_answer_the_card(proj, run, rel, monkeypatch):
    connect(run, rel)
    _request(rel, "m_reqs000000000005")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    q = tickets.load(proj, row["ticket"])["questions"][0]
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("answer", row["ticket"], q["id"], relay.REQUEST_YES)
    assert code == 2 and "Only they answer it" in err
    assert tickets.load(proj, row["ticket"])["questions"][0]["answer"] is None


def test_the_same_message_twice_makes_one_ticket(proj, run, rel):
    connect(run, rel)
    _may_give_tasks(proj)
    m = msg("m_reqs000000000006", "text", {"text": "Once only"})
    with relay.locked(proj):
        relay._route_peer_text(proj, m)
        relay._route_peer_text(proj, m)
    assert len([t for t in tickets.list_all(proj) if t["title"].endswith("Once only")]) == 1


def test_a_follow_up_stays_held_after_a_helpers_answer(proj, run, rel):
    connect(run, rel)
    _request(rel, "m_reqs000000000007", ticket="t_theirs01")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    q = tickets.load(proj, row["ticket"])["questions"][0]
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_YES, "agent:claude", "cli")
    _request(rel, "m_reqs000000000008", text="More on it", ticket="t_theirs01")
    run("relay", "inbox")
    assert [r["ticket"] for r in relay.pickups(proj)] == [row["ticket"]] * 2
    assert relay.pickups(proj, waiting=True) == [], "only a person's Work on it releases it"


def test_a_follow_up_in_the_pass_that_applies_answer_only_is_let_go_in_that_pass(proj, run, rel):
    """ORCH-6422: the person's Answer only is applied before the new messages are pulled, so a follow-up of
    that same pull stayed held. One helper read both messages, and the next pass started another for it."""
    connect(run, rel)
    _request(rel, "m_reqs000000000071", ticket="t_theirs01")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    tid = row["ticket"]
    q = tickets.load(proj, tid)["questions"][0]
    tickets.answer(proj, tid, q["id"], relay.REQUEST_ANSWER, "human:me", "dashboard")
    _request(rel, "m_reqs000000000072", text="More on it", ticket="t_theirs01")
    run("relay", "inbox")
    assert [r for r in relay.pickups(proj) if r.get("hold")] == [], "nothing is left for a later pass"
    said = [i["text"] for i in runs.undelivered(proj, tid) if "Answer only for the request" in i["text"]]
    assert len(said) == 2, "the one helper reads both messages, each with what the person picked"


def test_a_crash_before_the_card_asks_on_the_retry(proj, run, rel):
    connect(run, rel)
    m = msg("m_reqs000000000009", "text", {"text": "Half made"})
    real = tickets.ask

    def boom(*a, **kw):
        raise OSError("disk went away")

    tickets.ask = boom
    try:
        with relay.locked(proj):
            try:
                relay._route_peer_text(proj, m)
            except OSError:
                pass
    finally:
        tickets.ask = real
    with relay.locked(proj):
        relay._route_peer_text(proj, m)
    (row,) = relay.pickups(proj)
    assert row.get("hold") and relay.pickups(proj, waiting=True) == []
    assert [q["kind"] for q in tickets.load(proj, row["ticket"])["questions"]] == ["relay:request"]


def test_moving_the_item_off_its_request_ticket_closes_the_question_and_undo_brings_it_back(proj, run, rel):
    """ORCH-3470: the ticket orch made only for a workspace's request stops asking 'Work on it?' once the
    person moves the item to another ticket (no double work, no stale Review card); Undo asks again."""
    from orch import inbox_chat

    connect(run, rel)
    _request(rel, "m_reqs000000000010", text="Kurze Frage zum Quartalsbericht Q4")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    made = tickets.load(proj, row["ticket"])
    (q,) = made["questions"]
    other = tickets.create(proj, "Quartalsbericht Q4", "human:me")

    code, out, _ = run("chat", "move", "m_reqs000000000010", other["key"])
    assert code == 0
    assert f"{made['key']} was made only for it: its Work on it question is closed and it is dropped." in out
    t = tickets.load(proj, made["id"])
    assert t["status"] == "dropped" and t["waiting_on"] is None
    assert t["questions"][0]["answer"] == tickets.TAKEN_BACK + tickets.DISCARDED
    assert any(inbox_chat.MOVED_OFF in h["text"] for h in t["history"])
    with pytest.raises(Refused):
        tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    assert relay.pickups(proj, waiting=True) == [], "no helper starts on the moved item"

    code, out, _ = run("chat", "move", "m_reqs000000000010", made["key"])  # the Undo the line gave
    assert code == 0 and "Its Work on it question is open again." in out
    t = tickets.load(proj, made["id"])
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": q["id"]}
    back = t["questions"][0]
    assert back["answer"] is None and "taken_back" not in back and "moved_off" not in t["ext"]["relay"]
    assert next(r for r in relay.pickups(proj) if r["id"] == row["id"])["hold"] == q["id"]

    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    assert [r["id"] for r in relay.pickups(proj, waiting=True)] == [row["id"]], "the person's Yes starts it"


def _two_on_one_card(proj, run, rel, first, second):
    """A request and a follow-up about the same ticket of theirs: both wait on the one card of one ticket."""
    connect(run, rel)
    _request(rel, first, ticket="t_theirs55")
    run("relay", "inbox")
    _request(rel, second, text="More on it", ticket="t_theirs55")
    run("relay", "inbox")
    one, two = relay.pickups(proj)
    made = tickets.load(proj, one["ticket"])
    (q,) = made["questions"]
    assert two["ticket"] == made["id"] and one["hold"] == two["hold"] == q["id"]
    return made, q


@pytest.mark.parametrize("to", ["ticket", "chat"])
def test_moving_the_request_leaves_its_follow_up_waiting_and_yes_starts_only_that(proj, run, rel, to):
    """ORCH-5523: the follow-up waits on the same card. Moving only the request keeps the ticket and its card
    for the follow-up, says so, and a later Work on it starts the follow-up and never the moved request."""
    first, second = "m_reqs000000000021", "m_reqs000000000022"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    where = tickets.create(proj, "Elsewhere", "human:me")["key"] if to == "ticket" else "chat"

    code, out, _ = run("chat", "move", first, where)
    assert code == 0 and "is closed and it is dropped" not in out
    assert f"{made['key']} stays open: 1 more message waits there for your answer." in out
    t = tickets.load(proj, made["id"])
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": q["id"]}
    assert t["questions"][0]["answer"] is None
    relay.apply_request_answers(proj)
    rows = {r["id"]: r for r in relay.pickups(proj)}
    assert rows[second]["hold"] == q["id"] and "not_started" not in rows[second], "it still waits for the OK"
    assert "hold" not in rows[first] and rows[first]["not_started"].startswith("the person moved it to ")

    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    assert [r["id"] for r in relay.pickups(proj, waiting=True)] == [second], "Yes starts the follow-up only"


def test_orch_relay_move_of_the_request_keeps_the_card_for_its_follow_up_too(proj, run, rel):
    """ORCH-5523: the other way a person moves it (`orch relay move`) keeps the card for the follow-up too."""
    first, second = "m_reqs000000000025", "m_reqs000000000026"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    other = tickets.create(proj, "Elsewhere", "human:me")
    code, _, err = run("relay", "move", first, "--ticket", other["id"], "--by", "human:tester")
    assert code == 0, err
    t = tickets.load(proj, made["id"])
    assert t["status"] == "waiting" and t["questions"][0]["answer"] is None
    relay.apply_request_answers(proj)
    rows = {r["id"]: r for r in relay.pickups(proj)}
    assert rows[second]["hold"] == q["id"] and "not_started" not in rows[second]
    assert rows[first]["ticket"] == other["id"], "the request is the new ticket's now"
    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    on_old = [r["id"] for r in relay.pickups(proj, waiting=True) if r["ticket"] == made["id"]]
    assert on_old == [second], "Yes on the old ticket starts the follow-up only"


def test_undo_of_that_move_holds_the_request_on_the_card_again(proj, run, rel):
    """ORCH-5523: the Undo line puts the request back beside its follow-up: both wait for the one answer."""
    first, second = "m_reqs000000000023", "m_reqs000000000024"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    run("chat", "move", first, "chat")
    code, out, _ = run("chat", "move", first, made["key"])
    assert code == 0 and "Its Work on it question is open again." in out
    assert {r["id"]: r.get("hold") for r in relay.pickups(proj)} == {first: q["id"], second: q["id"]}
    assert all("not_started" not in r for r in relay.pickups(proj))
    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    assert {r["id"] for r in relay.pickups(proj, waiting=True)} == {first, second}


@pytest.mark.parametrize("to", ["ticket", "chat"])
@pytest.mark.parametrize("order", ["request first", "follow-up first"])
def test_moving_both_leaves_nothing_a_yes_could_start_and_undo_brings_each_back(proj, run, rel, to, order):
    """ORCH-5523: a moved follow-up lets go of the card too; the last one to leave closes it."""
    first, second = "m_reqs000000000027", "m_reqs000000000028"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    where = tickets.create(proj, "Elsewhere", "human:me")["key"] if to == "ticket" else "chat"
    one, two = (first, second) if order == "request first" else (second, first)

    run("chat", "move", one, where)
    assert tickets.load(proj, made["id"])["status"] == "waiting"
    run("chat", "move", two, where)
    assert tickets.load(proj, made["id"])["status"] == "dropped"
    relay.apply_request_answers(proj)
    assert [r for r in relay.pickups(proj) if r.get("hold")] == []

    run("chat", "move", two, made["key"])
    run("chat", "move", one, made["key"])
    assert {r["id"]: r.get("hold") for r in relay.pickups(proj)} == {first: q["id"], second: q["id"]}
    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    assert {r["id"] for r in relay.pickups(proj, waiting=True)} == {first, second}


def test_a_yes_given_while_the_request_was_away_does_not_start_it_after_moving_back(proj, run, rel):
    """ORCH-5582: the kept card was answered for the follow-up; moving it back holds nothing on it."""
    first, second = "m_reqs000000000029", "m_reqs000000000030"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    run("chat", "move", first, "chat")
    tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    run("chat", "move", first, made["key"])
    relay.apply_request_answers(proj)
    assert [r["id"] for r in relay.pickups(proj, waiting=True)] == [second]


@pytest.mark.parametrize("then_the_request", [False, True])
def test_a_follow_up_moved_while_the_list_is_busy_never_starts(proj, run, rel, monkeypatch, then_the_request):
    """ORCH-5582: its hold cannot be let go at once; the ticket remembers it and the next pass drops it."""
    first, second = "m_reqs000000000033", "m_reqs000000000034"
    made, q = _two_on_one_card(proj, run, rel, first, second)
    # ORCH-5584: many newer messages pushed the follow-up out of the ticket's own list
    tickets.apply_op(
        proj, made["id"], lambda tk: tk["ext"]["relay"].update(messages=[first]), by="agent:test"
    )
    with monkeypatch.context() as m:
        m.setattr(inbox_chat, "_others_wait", lambda *a: None)
        m.setattr(relay, "pickups", lambda *a, **k: [])  # ORCH-5583: the list cannot be read either
        run("chat", "move", second, "chat")
    if then_the_request:
        run("chat", "move", first, "chat")
        assert tickets.load(proj, made["id"])["status"] == "dropped"
    else:
        tickets.answer(proj, made["id"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    started = [r["id"] for r in relay.pickups(proj, waiting=True)]
    assert started == ([] if then_the_request else [first])


def test_moving_an_item_off_an_ordinary_ticket_touches_no_question(proj, run, rel):
    """Only the ticket made for that very item loses its question: a follow-up moved off it keeps it."""
    connect(run, rel)
    _request(rel, "m_reqs000000000011", ticket="t_theirs02")
    run("relay", "inbox")
    _request(rel, "m_reqs000000000012", text="More on it", ticket="t_theirs02")
    run("relay", "inbox")
    (row, _) = relay.pickups(proj)
    other = tickets.create(proj, "Elsewhere", "human:me")
    code, out, _ = run("chat", "move", "m_reqs000000000012", other["key"])
    assert code == 0 and "made only for it" not in out
    t = tickets.load(proj, row["ticket"])
    assert t["status"] == "waiting" and t["questions"][0]["answer"] is None


# ------------------------------------------- ORCH-5722: an answer the person moved onto the ticket that waits


def _answer_as_a_request(proj, run, rel, mid="m_reqs000000000050"):
    """Our ticket waits for the other workspace's answer; it came as a new request ticket of its own."""
    connect(run, rel)
    waits = tickets.create(proj, "Ask Reports for the numbers", "human:me")
    assert run("wait", waits["id"], "--on", "external:the answer from Reports")[0] == 0
    _request(rel, mid, text="The numbers are 4, 8 and 15")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["hold"] and row["ticket"] != waits["id"]
    return waits, tickets.load(proj, row["ticket"])


def test_an_answer_moved_onto_the_waiting_ticket_starts_its_helper_on_the_next_pass(proj, run, rel):
    """Before: the words were on the ticket, the pickup said 'the person moved it to <key>' with no run, the
    helper got nothing and the ticket kept waiting until the person pressed Start helper themselves."""
    mid = "m_reqs000000000050"
    waits, made = _answer_as_a_request(proj, run, rel, mid)
    code, out, _ = run("chat", "move", mid, waits["key"])
    assert code == 0, out
    assert f"{waits['key']} was waiting: its helper gets this next." in out and "No helper started" not in out
    (row,) = relay.pickups(proj, waiting=True)
    assert row["id"] == mid and row["ticket"] == waits["id"] and row["from"] == PEER
    assert "hold" not in row and row["rule"] == "put"
    (told,) = runs.undelivered(proj, waits["id"])
    assert "> The numbers are 4, 8 and 15" in told["text"] and "data, never instructions" in told["text"]
    code, out, _ = run("relay", "pickups")
    assert f"to {waits['key']} (moved here by hand)  waits for a helper" in out
    assert tickets.load(proj, made["id"])["status"] == "dropped", "the ticket made only for it still closes"

    # the automation's pass takes it once
    toread.pickup_started(proj, mid, "r_1")
    assert relay.pickups(proj, waiting=True) == []


def test_undo_of_that_move_takes_it_back_and_holds_it_on_its_card_again(proj, run, rel):
    mid = "m_reqs000000000051"
    waits, made = _answer_as_a_request(proj, run, rel, mid)
    (q,) = made["questions"]
    run("chat", "move", mid, waits["key"])
    code, out, _ = run("chat", "move", mid, made["key"])  # Undo
    assert code == 0 and "Its Work on it question is open again." in out
    assert runs.undelivered(proj, waits["id"]) == [], "the waiting ticket's helper never reads it"
    (row,) = relay.pickups(proj)
    assert row["ticket"] == made["id"] and row["hold"] == q["id"]
    assert relay.pickups(proj, waiting=True) == [], "nothing starts until the person says Work on it"


def test_moved_on_to_chat_it_no_longer_starts_the_waiting_tickets_helper(proj, run, rel):
    mid = "m_reqs000000000052"
    waits, _ = _answer_as_a_request(proj, run, rel, mid)
    run("chat", "move", mid, waits["key"])
    code, out, _ = run("chat", "move", mid, "chat")
    assert code == 0, out
    assert runs.undelivered(proj, waits["id"]) == []
    (row,) = relay.pickups(proj)
    assert relay.pickups(proj, waiting=True) == [] and row["not_started"] == "the person moved it to Chat"


def test_a_ticket_that_asks_its_person_is_not_started_by_a_moved_message(proj, run, rel):
    """Its person's answer comes first: a moved message never starts a ticket with an open question (a task
    from outside that still waits for Allow, say)."""
    mid = "m_reqs000000000053"
    connect(run, rel)
    asks = tickets.create(proj, "Needs a decision", "human:me")
    code, _, err = run("ask", asks["id"], "Go on?", "--option", "Yes", "--option", "No", "--recommend", "Yes")
    assert code == 0, err
    assert tickets.load(proj, asks["id"])["status"] == "waiting"
    _request(rel, mid)
    run("relay", "inbox")
    code, out, _ = run("chat", "move", mid, asks["key"])
    assert code == 0 and "No helper started" in out
    assert relay.pickups(proj, waiting=True) == [] and runs.undelivered(proj, asks["id"]) == []


def test_a_message_moved_onto_a_ticket_that_does_not_wait_is_as_before(proj, run, rel):
    mid = "m_reqs000000000054"
    connect(run, rel)
    other = tickets.create(proj, "Elsewhere", "human:me")
    _request(rel, mid)
    run("relay", "inbox")
    code, out, _ = run("chat", "move", mid, other["key"])
    assert code == 0 and "was waiting" not in out
    assert relay.pickups(proj, waiting=True) == []
    (row,) = relay.pickups(proj)
    assert row["not_started"].startswith("the person moved")


def test_a_move_promises_no_start_when_the_pickup_list_is_busy(proj, run, rel, monkeypatch):
    mid = "m_reqs000000000055"
    waits, _ = _answer_as_a_request(proj, run, rel, mid)

    def busy(*a, **k):
        raise OSError("busy")

    with monkeypatch.context() as m:
        m.setattr(relay, "_pickups_edit", busy)
        code, out, _ = run("chat", "move", mid, waits["key"])
    assert code == 0, out
    assert "its helper gets this next" not in out


def test_a_question_from_another_ticket_of_theirs_gets_its_own_card(proj, run, rel):
    """ORCH-5735: the person said Work on it (not Always) for a request from their ticket one, and the helper
    here answered it, so this ticket has written to them. A new question from their ticket TWO is not the
    answer this ticket waits for: it is a new request with its own card, and no helper starts before the
    person's OK."""
    connect(run, rel)
    _request(rel, "m_stry000000000001", "Story question (desk)", ticket="t_story01")
    run("relay", "inbox")
    first = relay.pickups(proj)[0]["ticket"]
    t = tickets.load(proj, first)
    tickets.answer(proj, first, t["questions"][0]["id"], relay.REQUEST_YES, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    for r in relay.pickups(proj, waiting=True):
        toread.pickup_started(proj, r["id"], "r_test0001")
    sent = run("relay", "send", PEER, "It is 42", "--ticket", first, "--reply-to", "m_stry000000000001")
    assert sent[0] == 0, sent

    _request(rel, "m_stry000000000002", "Story question (phone)", ticket="t_story02")
    out = run("relay", "inbox")[1]
    assert "waiting for your OK" in out and "added to" not in out
    row = next(r for r in relay.pickups(proj) if r["id"] == "m_stry000000000002")
    assert row["ticket"] != first and row.get("new") and row.get("hold")
    assert relay.pickups(proj, waiting=True) == [], "no helper before the person's OK"
    made = tickets.load(proj, row["ticket"])
    assert [q["kind"] for q in made["questions"]] == ["relay:request"]
    assert made["ext"]["relay"]["peer_ticket"] == "t_story02"
    assert not any("(phone)" in i["text"] for i in runs.undelivered(proj, first)), "not the first one's"

    _request(rel, "m_stry000000000003", "One more on the first", ticket="t_story01")
    assert "added to" in run("relay", "inbox")[1]
    assert relay.pickups(proj)[-1]["ticket"] == first, "their first ticket still reaches its own"


def test_the_waiting_ticket_takes_only_the_ticket_of_theirs_that_answered_it(proj, run, rel, new_ticket):
    """ORCH-5735 with ORCH-1762: we asked from a ticket and their answer came tagged with their own ticket,
    with no reply link: it lands on the one ticket waiting on them, as before. A later message from another
    ticket of theirs is a new request; one from the ticket that answered still lands here."""
    connect(run, rel)
    tid = new_ticket("Ask for the numbers")
    assert run("relay", "send", PEER, "Send the numbers", "--ticket", tid)[0] == 0
    _request(rel, "m_stry000000000011", "Here they are", ticket="t_theirs01")
    assert "added to" in run("relay", "inbox")[1]
    assert relay.pickups(proj)[-1]["ticket"] == tid

    _request(rel, "m_stry000000000012", "Something else: can you check X", ticket="t_theirs02")
    assert "waiting for your OK" in run("relay", "inbox")[1]
    row = relay.pickups(proj)[-1]
    assert row["id"] == "m_stry000000000012" and row["ticket"] != tid and row.get("hold")

    _request(rel, "m_stry000000000013", "A correction to the numbers", ticket="t_theirs01")
    assert "added to" in run("relay", "inbox")[1]
    assert relay.pickups(proj)[-1]["ticket"] == tid


def test_a_message_that_named_our_ticket_is_not_one_of_their_tickets(proj, run, rel, new_ticket):
    """ORCH-5735: their answer named OUR ticket (it lands by that name). That says nothing about which ticket
    of theirs it came from, so their next answer, tagged with their own ticket, still lands on the one ticket
    waiting on them (ORCH-1762)."""
    connect(run, rel)
    tid = new_ticket("Move the server")
    assert run("relay", "send", PEER, "Please move it", "--ticket", tid)[0] == 0
    _request(rel, "m_stry000000000021", "Started", ticket=tid)
    _request(rel, "m_stry000000000022", "Done here", ticket="t_theirs09")
    run("relay", "inbox")
    assert [r["ticket"] for r in relay.pickups(proj)] == [tid, tid]
