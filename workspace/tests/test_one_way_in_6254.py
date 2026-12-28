"""ORCH-6254: a phone's share onto a ticket starts its helper as a text does, a handed-over task asks the same
card as a request, and two workspaces stop answering each other by themselves after two times."""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg
from test_requests_on_phone import phone  # noqa: F401 - the fixture: a paired phone

from orch import inbox_drop, people, relay, relay_space, relayask, review, runs, tickets
from orch.errors import Refused

ME = "human:tester"


def _share(proj, tid, mid="m_01ABCDEFGHJKMNPQRSTVWXYZ00", text="paint it green"):
    m = {"id": mid, "from": "ph_abcdefgh", "ticket": tid, "body": {"drop": True, "text": text}}
    return inbox_drop.from_phone(proj, m, "Ada", lambda a: b"", by="human:phone")


def test_a_share_is_the_persons_words_on_the_ticket_and_undo_takes_them_back(proj):
    tid = tickets.create(proj, "Kitchen", ME)["id"]  # Backlog, and nothing starts by itself here
    r = _share(proj, tid)
    assert r["put"]["started"] == "queued"
    (waiting,) = runs.human_waiting(proj, tid)
    (mid,) = tickets.load(proj, tid)["ext"]["relay"]["messages"]
    assert waiting["id"] == "p_" + mid[2:] and waiting["phone"] == "ph_abcdefgh"
    assert tickets.load(proj, tid)["ext"]["relay"]["phone"] is True  # the automation finds it (phone_inputs)
    inbox_drop.back_to_inbox(proj, r["put"]["put"], by=ME)
    assert runs.human_waiting(proj, tid) == []


def _exchange(proj, run, rel, monkeypatch, mid, reply_to, hops=0):
    """Their helper writes; returns (note, what our helper's answer carries)."""
    body = {"text": "And which region?", "via": "helper", **({"hops": hops} if hops else {})}
    rel.inbox.append(msg(mid, "text", body, **({"reply_to": reply_to} if reply_to else {})))
    run("relay", "inbox")
    rec = next(r for r in relay.pickups(proj) if r["id"] == mid)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "send", PEER, "Zurich?", "--ticket", rec["ticket"], "--reply-to", mid)
    monkeypatch.delenv("CLAUDECODE")
    assert code == 0, err
    return rec, rel.sent[-1]


def _our_ticket(proj, run, rel):
    connect(run, rel)
    tid = tickets.create(proj, "Backups", ME)["id"]
    code, _, err = run("relay", "send", PEER, "Which disks?", "--ticket", tid)
    assert code == 0, err
    return tid, rel.sent[-1]["id"]


@pytest.mark.parametrize("said", ["Go on", "Stop here"])
def test_the_third_pass_by_itself_waits_for_the_person(proj, run, rel, monkeypatch, said):
    tid, asked = _our_ticket(proj, run, rel)  # 0: our question, from a person's ticket
    # 1: their helper's answer (an older orch says no count: it counts on from our message). 2: ours
    rec, ours = _exchange(proj, run, rel, monkeypatch, "m_loop000000000001", asked)
    assert not rec.get("not_started") and ours["body"]["hops"] == 2
    rel.inbox.append(
        msg("m_loop000000000003", "text", {"text": "More?", "via": "helper"}, reply_to=ours["id"])
    )
    run("relay", "inbox")
    rec = next(r for r in relay.pickups(proj) if r["id"] == "m_loop000000000003")
    assert rec not in relay.pickups(proj, waiting=True)
    (q,) = [q for q in tickets.load(proj, tid)["questions"] if q["kind"] == relay_space.LOOP_KIND]
    assert q["options"] == ["Go on", "Stop here"] and rec["hold"] == q["id"]
    sent = len(rel.sent)
    monkeypatch.setenv("CLAUDECODE", "1")  # a helper that already runs may not go on with them either
    for more in (["--ticket", tid, "--reply-to", "m_loop000000000003"], ["--ticket", tid]):
        code, _, err = run("relay", "send", PEER, "Bern?", *more)
        assert code == 2 and "waits for your person" in err and len(rel.sent) == sent
    code, _, err = run("answer", tid, q["id"], "Go on")
    assert code == 2 and "waits for your person" in err
    monkeypatch.delenv("CLAUDECODE")
    tickets.answer(proj, tid, q["id"], said, ME, "dashboard")
    relay.apply_request_answers(proj)
    waiting = [r["id"] for r in relay.pickups(proj, waiting=True)]  # what the automation starts a helper for
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "send", PEER, "Bern?", "--ticket", tid)
    if said == "Go on":
        assert "m_loop000000000003" in waiting and code == 0, err
        assert rel.sent[-1]["body"]["hops"] == 0  # the person said so: it counts from 0, there too
        (proj / "list.txt").write_text("Bern")
        code, _, err = run("relay", "send", PEER, "--file", "list.txt", "--ticket", tid)
        assert code == 0 and rel.sent[-1]["type"] == "file" and rel.sent[-1]["body"]["hops"] == 0, err
    else:
        assert "m_loop000000000003" not in waiting and code == 2 and "waits for your person" in err
        assert tickets.load(proj, tid)["status"] not in ("done", "dropped")


@pytest.mark.parametrize("said, waits", [(0, False), (None, True), (False, True), (3, True)])
def test_go_on_in_the_other_workspace_starts_the_count_here_too(proj, run, rel, monkeypatch, said, waits):
    """ORCH-6416, the receiving side: their helper answers our second pass after their person's Go on."""
    tid, asked = _our_ticket(proj, run, rel)
    _, ours = _exchange(proj, run, rel, monkeypatch, "m_goon000000000001", asked)
    assert ours["body"]["hops"] == 2
    body = {"text": "Bern?", "via": "helper", **({} if said is None else {"hops": said})}
    rel.inbox.append(msg("m_goon000000000002", "text", body, reply_to=ours["id"]))
    run("relay", "inbox")
    cards = [q for q in tickets.load(proj, tid)["questions"] if q["kind"] == relay_space.LOOP_KIND]
    assert bool(cards) is waits
    if waits:
        return
    assert "m_goon000000000002" in [r["id"] for r in relay.pickups(proj, waiting=True)]
    # and the stop comes back: ours says 1, theirs 2, ours 3, so what they send past that waits here
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "send", PEER, "Yes", "--ticket", tid, "--reply-to", "m_goon000000000002")
    assert code == 0 and rel.sent[-1]["body"]["hops"] == 1, err
    monkeypatch.delenv("CLAUDECODE")
    _, ours = _exchange(proj, run, rel, monkeypatch, "m_goon000000000003", rel.sent[-1]["id"], hops=2)
    assert ours["body"]["hops"] == 3
    last = {"text": "More?", "via": "helper", "hops": 4}
    rel.inbox.append(msg("m_goon000000000004", "text", last, reply_to=ours["id"]))
    run("relay", "inbox")
    (q,) = [q for q in tickets.load(proj, tid)["questions"] if q["kind"] == relay_space.LOOP_KIND]
    assert q["answer"] is None


def test_a_said_0_frees_no_talk_that_waits_here(proj, run, rel):
    tid, qid, asked = _waiting_talk(proj, run, rel)
    said = {"text": "Go on?", "via": "helper", "hops": 0}
    rel.inbox.append(msg("m_wait000000000003", "text", said, reply_to=asked))
    run("relay", "inbox")
    assert relay.pickups(proj, waiting=True) == [] and relay_space.waits(proj, tid, PEER) == 3
    (q,) = tickets.load(proj, tid)["questions"]  # still the one card, still open; the new message is held too
    assert q["id"] == qid and q["answer"] is None
    assert next(r for r in relay.pickups(proj) if r["id"] == "m_wait000000000003")["hold"] == qid


def test_a_first_message_says_no_count(proj, run, rel, monkeypatch):
    connect(run, rel)
    tid = tickets.create(proj, "Backups", ME)["id"]
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "send", PEER, "Which disks?", "--ticket", tid)
    assert code == 0 and "hops" not in rel.sent[-1]["body"], err


def test_their_persons_reply_starts_the_count_again(proj, run, rel, monkeypatch):
    _, asked = _our_ticket(proj, run, rel)
    rel.inbox.append(
        msg("m_loop000000000004", "text", {"text": "Yes?", "via": "dashboard", "hops": 9}, reply_to=asked)
    )
    run("relay", "inbox")
    (rec,) = relay.pickups(proj)
    assert not rec.get("not_started")


def test_a_handed_over_task_asks_the_same_card_as_a_request(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(msg("m_deleg00000006254", "delegate", {"title": "Add rate limit", "text": "Per user."}))
    run("relay", "inbox")
    (t,) = [t for t in tickets.list_all(proj) if t["questions"]]
    (q,) = t["questions"]
    assert q["kind"] == "relay:allow" and q["options"] == ["Do it", "Decline"]
    title, words = relayask.card_words(q)
    assert title.endswith("asks this workspace to do something") and "Add rate limit" in words
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    assert relay.apply_allow_answers(proj)
    assert relay.allowed(proj, relay.load_message(proj, "m_deleg00000006254")) == "once"


def test_a_standing_allow_does_not_carry_a_task_passed_on_too_often(proj, run, rel):
    connect(run, rel)
    for mid, hops in (("m_deleg00000006255", 0), ("m_deleg00000006256", 3)):
        rel.inbox.append(msg(mid, "delegate", {"title": "Again", "text": "x", "hops": hops}))
    run("relay", "inbox")
    relay.give_allow(proj, "m_deleg00000006255", "permanent", by="human:me", via="dashboard", proven=True)
    g = relay.allows(proj)["given"][0]
    fresh = {
        "type": "delegate",
        "id": "m_deleg00000006257",
        "from": PEER,
        "body": {"allow_token": g["token"]},
    }
    assert relay.allowed(proj, fresh) == "permanent"
    assert relay.allowed(proj, {**fresh, "body": {**fresh["body"], "hops": 3}}) is None


def test_a_third_workspace_or_a_pause_never_frees_a_talk_that_waits(proj, run, rel):
    connect(run, rel)
    tid = tickets.create(proj, "Backups", ME)["id"]

    def op(t, at):
        r = t.setdefault("ext", {}).setdefault("relay", {})
        relay_space.count(r, PEER, 3)
        relay_space.count(r, "ws_third000", 0)
        r["chain"][PEER]["at"] = at

    for at in (tickets.now(), "2020-01-01T00:00:00Z"):
        tickets.apply_op(proj, tid, lambda t, at=at: op(t, at), by=tickets.SYSTEM)
        with pytest.raises(Refused, match="waits for your person"):
            relay_space.next_hops(proj, PEER, tid, None)
        assert relay_space.next_hops(proj, "ws_third000", tid, None) == 1


def _waiting_talk(proj, run, rel):
    tid, asked = _our_ticket(proj, run, rel)
    hops = {"text": "More?", "via": "helper", "hops": 3}
    rel.inbox.append(msg("m_wait000000000001", "text", hops, reply_to=asked))
    run("relay", "inbox")
    (q,) = tickets.load(proj, tid)["questions"]
    assert q["kind"] == relay_space.LOOP_KIND
    return tid, q["id"], asked


def test_leaving_the_ticket_out_does_not_get_past_the_stop(proj, run, rel, monkeypatch):
    tid, _, _ = _waiting_talk(proj, run, rel)
    for reply_to in ("m_wait000000000001", None):
        monkeypatch.setenv("ORCH_TICKET", tid)
        with pytest.raises(Refused, match="waits for your person"):
            relay_space.next_hops(proj, PEER, None, reply_to)
    monkeypatch.delenv("ORCH_TICKET")
    with pytest.raises(Refused, match="waits for your person"):
        relay_space.next_hops(proj, PEER, None, "m_wait000000000001")


def test_their_word_that_a_person_wrote_frees_no_talk_that_waits_here(proj, run, rel):
    tid, _, asked = _waiting_talk(proj, run, rel)
    rel.inbox.append(msg("m_wait000000000002", "text", {"text": "Hi", "via": "dashboard"}, reply_to=asked))
    run("relay", "inbox")
    assert relay.pickups(proj, waiting=True) == [] and relay_space.waits(proj, tid, PEER) == 3


def test_go_on_from_someone_who_may_not_start_work_frees_nothing(proj, run, rel, monkeypatch):
    tid, qid, _ = _waiting_talk(proj, run, rel)
    monkeypatch.setattr(people, "answer_still_ok", lambda *a, **k: False)
    tickets.answer(proj, tid, qid, "Go on", ME, "dashboard")
    relay.apply_request_answers(proj)
    assert relay.pickups(proj, waiting=True) == [] and relay_space.waits(proj, tid, PEER) == 3


def test_the_phone_rights_check_and_resend_know_the_card(proj, run, rel, monkeypatch):
    tid, qid, _ = _waiting_talk(proj, run, rel)
    asked = {"ticket": tid, "question_id": qid}
    assert relay._phone_action(proj, asked) == "allow"
    again = []
    monkeypatch.setattr(relay, "send_question", lambda root, t, q: again.append(q["id"]))
    relay._ask_again(proj, asked)
    assert again == [qid]


def test_a_long_task_keeps_its_name_on_the_card(proj, run, rel):
    connect(run, rel)
    body = {"title": "Delete the old backups", "text": "Hello!\nPlease do it today."}
    rel.inbox.append(msg("m_deleg00000006260", "delegate", body))
    run("relay", "inbox")
    (q,) = [q for t in tickets.list_all(proj) for q in t["questions"]]
    assert "Delete the old backups" in relayask.card_words(q)[1]
    whole = relayask.whole_message(q)
    assert whole.startswith("Delete the old backups") and "do it today" in whole


@pytest.mark.parametrize("said", ["Go on", "Stop here"])
def test_the_copy_of_the_answer_a_running_helper_gets_is_no_word_to_go_on(proj, run, rel, said):
    tid, qid, _ = _waiting_talk(proj, run, rel)
    tickets.answer(proj, tid, qid, said, ME, "dashboard")
    runs.pending_add(proj, tid, ME, "answer", f"Answer to your question {qid}: {said}", "dashboard")
    if said == "Go on":
        assert relay_space.next_hops(proj, PEER, tid, None) == 0
        return
    with pytest.raises(Refused, match="waits for your person"):
        relay_space.next_hops(proj, PEER, tid, None)
    runs.pending_add(proj, tid, ME, "message", "Tell them Zurich", "dashboard")  # their own words do count
    assert relay_space.next_hops(proj, PEER, tid, None) == 0


def test_an_answer_to_another_question_needs_the_right_to_start_work(proj, run, rel, monkeypatch):
    tid, _, _ = _waiting_talk(proj, run, rel)
    _, q = tickets.ask(proj, tid, "Which colour?", ["Red", "Blue"], None, "agent:claude")
    tickets.answer(proj, tid, q["id"], "Red", ME, "dashboard")
    monkeypatch.setattr(people, "answer_still_ok", lambda *a, **k: "start" not in a)
    assert relay_space.waits(proj, tid, PEER) == 3
    monkeypatch.setattr(people, "answer_still_ok", lambda *a, **k: True)
    assert relay_space.waits(proj, tid, PEER) == 0


@pytest.mark.parametrize("talk_waits", [True, False])
@pytest.mark.parametrize("kind", ["text", "file"])
def test_a_helpers_move_keeps_the_count_and_the_wait(proj, run, rel, kind, talk_waits):
    tid, asked = _our_ticket(proj, run, rel)
    mid, hops = "m_move000000000001", 3 if talk_waits else 2
    body = {"text": "More?", "via": "helper", "hops": hops}
    if kind == "file":
        body |= {"name": "list.txt", "size": 1, "blob_id": "b_none", "sha256": "0" * 64}
    rel.inbox.append(msg(mid, kind, body, reply_to=asked))
    run("relay", "inbox")
    other = tickets.create(proj, "Disks", ME)["id"]
    relay.move_peer(proj, mid, other, "agent:claude")
    rec = next(r for r in relay.pickups(proj) if r["id"] == mid)
    cards = [q for q in tickets.load(proj, other)["questions"] if q["kind"] == relay_space.LOOP_KIND]
    if talk_waits:
        assert rec["hold"] == cards[0]["id"] and rec not in relay.pickups(proj, waiting=True)
        with pytest.raises(Refused, match="waits for your person"):
            relay_space.next_hops(proj, PEER, other, None)
    else:
        assert not cards and rec in relay.pickups(proj, waiting=True)
        assert relay_space.next_hops(proj, PEER, other, None) == 3


def test_a_persons_move_lets_a_waiting_message_go(proj, run, rel):
    _waiting_talk(proj, run, rel)
    other = tickets.create(proj, "Disks", ME)["id"]
    relay.move_peer(proj, "m_wait000000000001", other, ME)
    assert [r["id"] for r in relay.pickups(proj, waiting=True)] == ["m_wait000000000001"]
    assert relay_space.next_hops(proj, PEER, other, None) is None  # no talk with them on this ticket yet


def test_a_helpers_move_after_go_on_asks_nothing_again(proj, run, rel):
    tid, qid, _ = _waiting_talk(proj, run, rel)
    tickets.answer(proj, tid, qid, "Go on", ME, "dashboard")
    relay.apply_request_answers(proj)
    other = tickets.create(proj, "Disks", ME)["id"]
    relay.move_peer(proj, "m_wait000000000001", other, "agent:claude")
    assert not tickets.load(proj, other)["questions"]
    assert relay_space.next_hops(proj, PEER, other, None) == 1  # counts from the start again


def _changed(proj, tid, qid, to):
    return review.change(proj, tid, qid, "ok", to, by=ME, via="dashboard")["id"]


@pytest.mark.parametrize("applied", [True, False])
def test_the_newest_answer_on_the_card_counts(proj, run, rel, applied):
    tid, qid, _ = _waiting_talk(proj, run, rel)
    tickets.answer(proj, tid, qid, "Go on", ME, "dashboard")
    if applied:
        relay.apply_request_answers(proj)
    newer = _changed(proj, tid, qid, "Stop here")
    relay.apply_request_answers(proj)
    assert relay_space.waits(proj, tid, PEER) == 3
    if not applied:  # changed before it took effect: nothing starts
        assert relay.pickups(proj, waiting=True) == []
    _changed(proj, tid, newer, "Go on")
    assert relay_space.waits(proj, tid, PEER) == 0


@pytest.mark.parametrize("kind", ["ack", "working", "note"])
def test_a_status_note_starts_no_helper_and_leaves_the_count(proj, run, rel, kind):
    tid, asked = _our_ticket(proj, run, rel)
    body = {"text": "Please also check Bern", "via": "helper", "update": {"kind": kind}}
    rel.inbox.append(msg("m_note000000000001", "text", body, reply_to=asked))
    run("relay", "inbox")
    assert relay.pickups(proj) == [] and runs.undelivered(proj, tid) == []
    assert relay_space._count_of(proj, tid, PEER) is None


def test_a_helpers_start_request_counts_on_and_obeys_the_stop(proj, run, rel, monkeypatch):
    tid, asked = _our_ticket(proj, run, rel)
    _exchange(proj, run, rel, monkeypatch, "m_start00000000001", asked)
    monkeypatch.setenv("CLAUDECODE", "1")
    start = ("relay", "start", PEER, "weekly-report", "Run it", "--ticket", tid)
    code, _, err = run(*start)
    assert code == 0, err
    assert rel.sent[-1]["type"] == "start" and rel.sent[-1]["body"]["hops"] == 2
    monkeypatch.delenv("CLAUDECODE")

    def op(t):
        relay_space.count(t.setdefault("ext", {}).setdefault("relay", {}), PEER, 3)

    tickets.apply_op(proj, tid, op, by=tickets.SYSTEM)
    monkeypatch.setenv("CLAUDECODE", "1")
    sent = len(rel.sent)
    code, _, err = run(*start)
    assert code == 2 and "waits for your person" in err and len(rel.sent) == sent
    monkeypatch.delenv("CLAUDECODE")
    code, _, err = run(*start)  # the person's own start is theirs to send
    assert code == 0 and not rel.sent[-1]["body"].get("hops"), err
