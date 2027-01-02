"""One send path (message-standard.md §12.8, ORCH-2833): with a relay that serves §12 every item for the
person's devices goes once, as orch.msg/2, to `person`; before that, today's v1 path to `phones` stays. A
device's signed answer or decision is checked again here before it is used (§12.3), and the owner's state goes
above every rev seen. Mobile mode is gone (D3)."""

import base64
import contextlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fakes import WS
from test_phone_proposal import PHONE, conn, propose  # noqa: F401  (the fixture)

from orch import (
    chatstate,
    commands,
    keystore,
    msgsig,
    msgtrust,
    onesend,
    people,
    phone_view,
    relay,
    tickets,
)

_C = Path(__file__).resolve().parents[2] / "contracts"
VEC = json.loads((_C / "vectors" / "message-standard-v1.json").read_text(encoding="utf-8"))
FAN = json.loads((_C / "vectors" / "message-standard-fanout-v1.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", VEC["up"], ids=[c["name"] for c in VEC["up"]])
def test_up_replays_the_contract_vectors(case):
    """R9.4: the sender's v1 -> v2 reading is validate.py ms_up, case for case."""
    assert onesend.up(case["v1"]) == case["v2"]


def _serve(proj, rel, run, *words):
    rel.snapshot["serves"] = list(words)
    assert run("relay", "refresh")[0] == 0


def _v2(rel):
    return [m for m in rel.sent if m.get("schema") == "orch.msg/2"]


def test_a_relay_says_what_it_serves_and_an_older_one_says_nothing(proj, run, conn):  # noqa: F811
    assert not onesend.serves(proj)  # the fake relay's snapshot has no `serves`: today's path
    _serve(proj, conn, run, "fanout")
    assert onesend.serves(proj) and not onesend.serves(proj, "signed_v2")
    conn.snapshot.pop("serves")
    assert run("relay", "refresh")[0] == 0
    assert not onesend.serves(proj)
    onesend.note_serves(proj, {"serves": ["fanout", "x" * 40, 7, "signed_v2"]})  # junk words are dropped
    assert onesend.serves(proj, "fanout") and onesend.serves(proj, "signed_v2")


def test_before_fan_out_a_result_goes_to_phones_as_today(proj, run, conn, new_ticket):  # noqa: F811
    tid = new_ticket("Report")
    run("relay", "send", "phones", "Done: the report is ready", "--ticket", tid, "--update", "result")
    m = conn.sent[-1]
    assert m["schema"] == "orch.msg/1" and m["to"] == "phones" and m["type"] == "text"


def test_with_fan_out_a_result_goes_once_to_the_person_as_v2(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    tid = new_ticket("Report")
    n = len(conn.sent)
    rc, out, _ = run("relay", "send", "phones", "Done: the report is ready\n\nAll 4 parts.", "--ticket", tid,
                     "--update", "result")  # fmt: skip
    assert rc == 0, out
    sent = conn.sent[n:]
    assert len(sent) == 1  # once: no copy per phone (§12.2)
    m = sent[0]
    assert m["schema"] == "orch.msg/2" and m["to"] == "person" and m["from"] == WS
    assert m["kind"] == "message" and m["subtype"] == "update" and m["body"]["update"]["kind"] == "result"
    assert m["summary"] == "Done: the report is ready" and m["summary_source"] == "sender"
    assert m["details"] == "All 4 parts."
    assert m["chat"] == chatstate.chat_id(WS, tid) and m["ticket"]["id"] == tid and m["ticket"]["owner"] == WS
    assert "ticket_view" in m["body"]  # the ticket's page rides in body, the text stays a message
    assert not ({"via", "relay", "seq"} & set(m))  # a sender never sets them (§12.3)
    body = {k: v for k, v in m.items() if k != "envelope"}  # signed like every v2 message (ORCH-2743)
    assert msgsig.read_strict_json(msgsig.read_envelope(m["envelope"]).signed) == body


@pytest.mark.parametrize("case", FAN["next_seq"], ids=[c["name"] for c in FAN["next_seq"]])
def test_next_seq_replays_the_contract_vectors(case):
    """R9.4: the host's numbering is validate.py ms_next_seq (§12.11), case for case."""
    assert onesend.next_seq(case["last"], case["lines"]) == case["result"]


def _signed_body(m):
    return msgsig.read_strict_json(msgsig.read_envelope(m["envelope"]).signed)


def test_the_host_numbers_its_notes_to_the_person_outside_the_signed_bytes(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-3186 (§12.11): with a relay that keeps it, every note to the person gets the next `seq` of its
    chat, on top of the signed bytes; a ticket chat's `seq` is never below its chat lines; state gets none."""
    _serve(proj, conn, run, "fanout", "chat_seq")
    n = len(conn.sent)
    for text in ("test", "second"):
        assert run("relay", "send", "phones", text)[0] == 0
    a, b = _v2(conn)[-2:]
    assert len(conn.sent) == n + 2
    assert a["chat"] == b["chat"] == commands.general_chat(WS)
    assert (a["seq"], b["seq"]) == (1, 2)
    for m in (a, b):  # signed without `seq`: the rest is exactly the signed bytes
        assert "seq" not in _signed_body(m)
        assert _signed_body(m) == {k: v for k, v in m.items() if k not in ("envelope", "seq")}
    tid = new_ticket("Report")
    for text in ("one", "two", "three"):
        tickets.apply_op(
            proj, tid, lambda t, x=text: tickets.add_history(t, "human:lume", x, chat=True), by="human:lume"
        )
    rc = run("relay", "send", "phones", "Done: the report is ready", "--ticket", tid, "--update", "result")[0]
    assert rc == 0
    m = _v2(conn)[-1]
    assert m["chat"] == chatstate.chat_id(WS, tid) and m["seq"] >= 3
    assert run("relay", "send", "phones", "And one more", "--ticket", tid)[0] == 0
    assert _v2(conn)[-1]["seq"] == m["seq"] + 1
    assert run("relay", "send", "phones", "General again")[0] == 0
    assert _v2(conn)[-1]["seq"] == 3  # one sequence per chat
    state = {"of": "m_eeeeeeeeeeeeeeee", "value": "started", "rev": 1, "at": "2026-12-02T10:00:00Z"}
    st = onesend.send(proj, commands._state_msg(WS, None, "item", state))
    assert "seq" not in st and "seq" not in conn.sent[-1]


def test_an_older_relay_gets_no_seq(proj, run, conn):  # noqa: F811
    """A relay without `chat_seq` compares the signed bytes exactly: nothing goes on top (§12.11)."""
    _serve(proj, conn, run, "fanout")
    assert run("relay", "send", "phones", "test")[0] == 0
    m = _v2(conn)[-1]
    assert "seq" not in m and _signed_body(m) == {k: v for k, v in m.items() if k != "envelope"}


def test_with_fan_out_a_question_goes_to_the_person_as_a_request(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    tid = new_ticket("Plan")
    n = len(conn.sent)
    run("ask", tid, "Ship it today?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--phone")
    reqs = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert len(reqs) == 1 and reqs[0]["to"] == "person"
    opts = reqs[0]["request"]["options"]
    assert [o["id"] for o in opts] == ["yes", "no"] and opts[0].get("recommended") is True


def test_every_question_goes_to_the_devices_without_mobile_mode(proj, run, conn, new_ticket):  # noqa: F811
    """D3: no Mobile mode and no choice: a question is sent to the person's devices without --phone."""
    tid = new_ticket("Plan")
    n = len(conn.sent)
    run("ask", tid, "Ship it today?", "--option", "Yes", "--option", "No", "--recommend", "Yes")
    assert [m for m in conn.sent[n:] if m.get("type") == "question" and m["to"] == "phones"]


def test_with_fan_out_a_read_mark_goes_to_the_person(proj, run, conn):  # noqa: F811
    from test_chat_state_phone import _chat

    from orch import ticketchats

    _serve(proj, conn, run, "fanout")
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    n = len(conn.sent)
    assert chatstate.sync(proj) == [tid]  # the chat was read: the mark goes once, as the workspace's reader
    marks = [m for m in conn.sent[n:] if m.get("subtype") == "read"]
    assert len(marks) == 1 and marks[0]["to"] == "person" and marks[0]["state"]["reader"] == "human:workspace"


def _relay_state(of, value, rev, where="phone"):
    return {
        "schema": "orch.msg/2",
        "id": relay.new_id(),
        "from": WS,
        "to": WS,
        "chat": commands.general_chat(WS),
        "created_at": "2026-12-02T10:00:00Z",
        "kind": "state",
        "subtype": "item",
        "state": {"of": of, "value": value, "rev": rev, "where": where, "at": "2026-12-02T10:00:00Z"},
        "relay": {"settled": True, "at": "2026-12-02T10:00:00Z"},
    }


def test_relay_state_is_kept_labelled_and_the_owner_goes_above_its_rev(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    of = "m_aaaaaaaaaaaaaaaa"
    note = chatstate.apply(proj, _relay_state(of, "answered", 4))
    assert "settled by the relay" in note
    assert onesend.label(proj, of) == "Answered on the phone · sent"
    assert onesend.from_relay(proj) == {of: "Answered on the phone · sent"}
    out = onesend.owner_state(proj, of, "answered", "phone")
    assert out["to"] == "person" and out["state"]["rev"] == 5  # above the relay's 4
    assert onesend.label(proj, of) == "Answered on the phone" and onesend.from_relay(proj) == {}
    assert conn.sent[-1]["state"]["rev"] == 5


def test_relay_state_from_another_or_without_the_field_is_not_the_relays(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    m = _relay_state("m_bbbbbbbbbbbbbbbb", "answered", 2)
    m["from"] = "ws_other00001"
    assert "did not use" in onesend.note_relay_state(proj, m)
    m = _relay_state("m_bbbbbbbbbbbbbbbb", "answered", 2)
    del m["relay"]
    assert "does not show" in chatstate.apply(proj, m)  # without `relay` it is not the relay's settle
    assert onesend.label(proj, "m_bbbbbbbbbbbbbbbb") is None


def test_no_sender_set_relay_or_via_and_state_goes_above_the_seen_rev(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    onesend.note_rev(proj, "item:m_cccccccccccccccc", 7)
    msg = commands._state_msg(WS, None, "item", {"of": "m_cccccccccccccccc", "value": "started", "rev": 3,
                                                 "at": "2026-12-02T10:00:00Z"})  # fmt: skip
    msg["via"] = {"by": "workspace"}
    msg["relay"] = {"settled": True}
    out = onesend.send(proj, msg)
    assert out["to"] == "person" and out["state"]["rev"] == 8
    assert "via" not in conn.sent[-1] and "relay" not in conn.sent[-1]
    with pytest.raises(Exception, match="no place to go"):
        # a chat that is not its own
        onesend.send(proj, {**msg, "id": relay.new_id(), "to": "c_0000000000000000"})


def test_every_v2_item_is_signed_with_this_workspaces_key(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")  # signed whatever the relay serves (ORCH-2743: one signing path)
    m = commands._state_msg(WS, None, "item", {"of": "m_dddddddddddddddd", "value": "started", "rev": 1,
                                               "at": "2026-12-02T10:00:00Z"})  # fmt: skip
    env = onesend.signed(proj, m)["envelope"]
    assert msgsig.read_strict_json(msgsig.read_envelope(env).signed) == m  # the message itself, no envelope


# ---- the owner's re-check of a device's signed answer (§12.3)
# ------------------------------------------------


def _phone_key(proj, conn, run):  # noqa: F811
    """A device key the relay lists for the phone and a person accepted here (by its fingerprint)."""
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    conn.snapshot["workspaces"]["phones"][0]["signing_key"] = {
        "alg": "ed25519",
        "public_key": base64.urlsafe_b64encode(pub).rstrip(b"=").decode(),
    }
    assert run("relay", "refresh")[0] == 0
    msgtrust.accept(proj, PHONE, "human:tester", "cli")
    return key


def _sign(key, m):
    data = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode()
    sig = key.sign(msgsig.signature_input("msg", data))
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    env = {"sig_v": 1, "key_id": msgsig.key_id(pub), "signed": msgsig.b64url(data), "sig": msgsig.b64url(sig)}
    return {**m, "envelope": env, "via": {"by": "phone", "person": f"human:{PHONE}", "verified": True}}


def _asked(proj, run, conn, new_ticket):  # noqa: F811
    tid = new_ticket("Plan")
    n = len(conn.sent)
    run("ask", tid, "Ship it today?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--phone")
    req = next(m for m in conn.sent[n:] if m.get("kind") == "request")
    return tid, req


def _answer(req, option="yes"):
    return {
        "schema": "orch.msg/2",
        "id": relay.new_id(),
        "from": PHONE,
        "to": WS,
        "chat": req["chat"],
        "ticket": req["ticket"],
        "reply_to": req["id"],
        "created_at": "2026-12-02T10:01:00Z",
        "kind": "message",
        "subtype": "answer",
        "summary": "Answer: Yes",
        "answer": {
            "option": option,
            "by": f"human:{PHONE}",
            "client_id": "8f14e45f-ceea-4e7a-9c3b-1f6c2b3a4d5e",
        },
    }


def _qstate(proj, tid):
    return tickets.load(proj, tid)["questions"][-1]


def test_a_signed_device_answer_is_checked_applied_and_confirmed(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    chatstate.apply(proj, _relay_state(req["id"], "answered", 3))
    note = chatstate.apply(proj, _sign(key, _answer(req)))
    assert "answered" in note, note
    q = _qstate(proj, tid)
    assert q["answer"] == "Yes" and q["via"] == "phone"
    st = conn.sent[-1]
    assert st["to"] == "person" and st["state"]["of"] == req["id"]
    assert st["state"]["value"] == "answered" and st["state"]["rev"] == 4 and st["state"]["where"] == "phone"


def test_a_question_takes_own_words_and_they_are_the_answer(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-5780: the person may answer a plain question in their own words (`request.free_text`)."""
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    assert req["request"]["free_text"] is True
    words = "Neither, take the blue ones\nfrom Meier"
    m = _answer(req, "other")
    m["answer"]["text"] = words
    chatstate.apply(proj, _relay_state(req["id"], "answered", 1))
    note = chatstate.apply(proj, _sign(key, m))
    assert note.startswith("answered"), note
    q = _qstate(proj, tid)
    assert q["answer"] == words and q["via"] == "phone"
    assert conn.sent[-1]["state"]["value"] == "answered"


def test_a_device_discards_a_question(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-5780: Discard on the feed is `body.discard` on an own-words answer; the question reads taken back
    and every place gets the owner's reason."""
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    m = {**_answer(req, "other"), "body": {"discard": True}}
    m["answer"]["text"] = "Discarded"
    chatstate.apply(proj, _relay_state(req["id"], "answered", 1))
    note = chatstate.apply(proj, _sign(key, m))
    assert note.startswith("discarded"), note
    q = _qstate(proj, tid)
    assert q["taken_back"]["reason"] == tickets.DISCARDED
    st = [x["state"] for x in conn.sent if (x.get("state") or {}).get("of") == req["id"]]
    assert len(st) == 1  # told once
    assert (st[0]["value"], st[0]["where"], st[0]["reason"]) == ("taken_back", "phone", tickets.DISCARDED)


def test_a_discard_mark_on_a_picked_option_is_the_option(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    chatstate.apply(proj, _sign(key, {**_answer(req), "body": {"discard": True}}))
    assert _qstate(proj, tid)["answer"] == "Yes"


def _question_v1(**body):
    b = {"question_id": "q1", "text": "Which one?", "options": ["A", "B"], "recommended": "A", **body}
    return {
        "schema": "orch.msg/1",
        "id": "m_aaaaaaaaaaaaaaaa",
        "from": WS,
        "to": "phones",
        "type": "question",
        "created_at": "2026-12-24T10:00:00Z",
        "ticket": "t_7k3f9q",
        "body": b,
    }


@pytest.mark.parametrize(
    "body",
    [
        {"question_id": "review-1", "review": True, "options": ["accept", "changes"], "recommended": None},
        {"options": ["Allow once", "Always", "Ignore"], "recommended": None},
        {"options": ["once", "always", "no"], "recommended": None, "allow_question": True},
        {"scope": "Send mail"},
        {"question_id": "proposal-m_aaaaaaaaaaaaaaaa", "proposal": "make_ticket"},
    ],
)
def test_reviews_permissions_and_proposals_take_no_own_words(proj, body):
    m = onesend.to_person(proj, _question_v1(**body))
    assert m is not None and "free_text" not in m["request"]


def test_the_pictures_of_the_options_go_with_the_request(proj):
    pics = {"A": "a_000000000001", "B": "a_000000000002"}
    m = onesend.to_person(proj, _question_v1(previews=pics))
    assert m["body"]["previews"] == pics and m["request"]["free_text"] is True


def test_an_answer_whose_signature_fails_is_not_used(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    signed = _sign(key, _answer(req))
    signed["answer"] = {**signed["answer"], "option": "no"}  # the message no longer says what was signed
    note = chatstate.apply(proj, signed)
    assert "could not check who answered" in note
    assert _qstate(proj, tid).get("answer") is None
    st = conn.sent[-1]["state"]
    assert st["value"] == "expired" and st["where"] == "orch" and st["reason"] == onesend.CHECK_FAILED
    unsigned = _answer(req)  # no envelope at all
    assert "could not check who answered" in chatstate.apply(proj, unsigned)
    other = Ed25519PrivateKey.generate()  # a key this workspace never accepted
    assert "unknown_key" in chatstate.apply(proj, _sign(other, _answer(req)))
    assert _qstate(proj, tid).get("answer") is None


def test_an_answer_that_is_refused_says_why_and_who_can_change_it(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    """ORCH-3014 (release 61 smoke): a browser whose person has no access answered and saw only "The workspace
    did not accept it". The reason names why and who can change it (R8.4, ORCH-6954: the relay's admin)."""
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    nobody = {"label": "relay.rp_lea0000000001", "name": "Lea", "right": None}
    monkeypatch.setattr(people, "relay_person", lambda root, phone: nobody)
    signed = _sign(key, _answer(req))
    signed["via"] = {**signed["via"], "by": "browser"}
    note = chatstate.apply(proj, signed)
    assert note.startswith("refused: ") and _qstate(proj, tid).get("answer") is None
    st = next(m["state"] for m in reversed(conn.sent) if (m.get("state") or {}).get("of") == req["id"])
    assert st["value"] == "expired" and st["where"] == "orch"
    assert st["reason"] == (
        "The workspace did not accept it: the person of this browser has no access to this workspace; "
        "the relay's admin can change that."
    )


def test_not_accepted_names_the_people_lists_reason_in_the_devices_word():
    assert onesend.not_accepted("an answer to a question that is gone") == onesend.NOT_ACCEPTED
    tail = "; the owner can change that in Settings, People."
    assert onesend.not_accepted("refused: only an owner of this workspace may allow that") == (
        "The workspace did not accept it: only an owner of this workspace may allow that; "
        "the relay's admin can change that."
    )
    silent = onesend.not_accepted("refused: the relay does not say yet whose phone this is")
    assert silent == "The workspace did not accept it: the relay does not say yet whose phone this is."
    assert onesend.not_accepted("refused: this phone was cut off", "browser") == (
        "The workspace did not accept it: this browser was cut off" + tail
    )
    gone = onesend.not_accepted("refused: this phone is not paired with this workspace any more")
    assert gone == "The workspace did not accept it: this phone is not paired with this workspace any more."
    assert len(onesend.not_accepted("refused: " + "x" * 400)) == 200


def test_an_answer_after_the_workspace_answered_keeps_its_value(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    q = _qstate(proj, tid)
    tickets.answer(proj, tid, q["id"], "No", "human:tester", "cli")
    chatstate.apply(proj, _relay_state(req["id"], "answered", 2))
    note = chatstate.apply(proj, _sign(key, _answer(req, "yes")))
    assert "already answered here" in note
    assert _qstate(proj, tid)["answer"] == "No"
    st = conn.sent[-1]["state"]
    assert st["value"] == "answered" and st["where"] == "workspace" and st["rev"] == 3
    assert st["reason"] == "The answer that counts: No"  # ORCH-5371: the device showed its own Yes


def test_the_same_answer_from_both_sides_needs_no_reason(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    tickets.answer(proj, tid, _qstate(proj, tid)["id"], "Yes", "human:tester", "cli")
    chatstate.apply(proj, _sign(key, _answer(req, "yes")))
    assert conn.sent[-1]["state"]["value"] == "answered" and "reason" not in conn.sent[-1]["state"]


def test_a_person_who_may_not_answer_is_not_told_the_answer(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    tickets.answer(proj, tid, _qstate(proj, tid)["id"], "No", "human:tester", "cli")

    def refuse(*a, **k):
        raise people.PhoneRefused("Lea may not decide here")

    monkeypatch.setattr(people, "who_sent", refuse)
    chatstate.apply(proj, _sign(key, _answer(req, "yes")))
    assert conn.sent[-1]["state"]["value"] == "answered" and "reason" not in conn.sent[-1]["state"]


def test_a_password_in_the_answer_that_counts_is_hidden_and_the_state_goes(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
    tickets.answer(proj, tid, _qstate(proj, tid)["id"], "x " * 80 + token[:36], "human:tester", "cli")
    chatstate.apply(proj, _sign(key, _answer(req, "yes")))
    st = conn.sent[-1]["state"]
    assert st["value"] == "answered" and st["where"] == "workspace"
    assert st["reason"].startswith("The answer that counts: ") and "ghp_" not in st["reason"]


def test_a_long_answer_that_counts_fits_the_reason(proj):
    said = onesend.counts(proj, "Take the blue ones\n" + "x" * 5000)
    assert said.startswith("The answer that counts: Take the blue ones xxx") and said.endswith("…")
    assert len(said) == 200


@pytest.mark.parametrize("fanout", [False, True])
def test_an_unsigned_device_decision_runs_nothing(proj, run, conn, fanout):  # noqa: F811
    from test_relay_commands import _pull, command, decision

    if fanout:
        _serve(proj, conn, run, "fanout")
    else:
        assert not onesend.serves(proj)
    cmd = command("m_cmdcmdcmdcmdcm01")
    _pull(proj, conn, cmd)
    onesend.note_rev(proj, f"item:{cmd['id']}", 6)  # the relay settled it already (rev 6)
    note = commands.decide(proj, decision("m_decdecdecdecde01", cmd, "allow_once"))
    assert "could not check who answered" in note
    rec = commands.record(proj, cmd)
    assert rec["state"] == "refused" and commands.allowed(proj, cmd) is None
    commands.sync(proj)
    st = [m for m in conn.sent if m.get("subtype") == "item" and m["state"]["of"] == cmd["id"]][-1]
    assert st["to"] == ("person" if fanout else "phones")
    assert st["state"]["value"] == "refused"
    if fanout:
        assert st["state"]["rev"] > 6
    assert st["state"]["reason"] == onesend.CHECK_FAILED


# ---- Mobile mode is gone (D3)
# ---------------------------------------------------------------------------------


def test_relay_mobile_is_no_command_and_an_old_state_file_is_ignored(proj, run, conn):  # noqa: F811
    """ORCH-2836: the hidden `orch relay mobile` notice is gone with the rest of Mobile mode."""
    old = proj / ".orch" / "run" / "mobile-mode.json"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text('{"on": true, "since": "2026-11-30T10:00:00Z", "ends_at": "2099-01-01T00:00:00Z"}')
    with pytest.raises(SystemExit):
        run("relay", "mobile", "on", "--hours", "4")
    assert run("relay", "inbox")[0] == 0  # nothing reads the old file, nothing crashes on it


def test_an_old_mobile_mode_control_from_a_phone_never_crashes_the_inbox(proj, run, conn):  # noqa: F811
    """One stored before the cut-over may still be waiting: read as data, nothing acts on it (R3.2)."""
    conn.inbox.append({
        "schema": "orch.msg/1", "id": "m_mobmobmobmobmob1", "from": PHONE, "to": WS, "type": "control",
        "created_at": "2026-12-02T10:00:00Z", "body": {"control": "mobile_mode_off"},
    })  # fmt: skip
    out = relay.inbox(proj)
    assert not any(r.get("applied") for r in out)
    assert run("relay", "inbox")[0] == 0


def test_a_question_the_relay_settled_shows_from_the_relay_until_checked(proj, run, conn, new_ticket):  # noqa: F811
    """§12.4: views say "· sent" for a question a device answered before this workspace checked."""
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    qid = _qstate(proj, tid)["id"]
    chatstate.apply(proj, _relay_state(req["id"], "answered", 1))
    assert onesend.question_labels(proj) == {(tid, qid): "Answered on the phone · sent"}
    chatstate.apply(proj, _sign(key, _answer(req)))
    assert onesend.question_labels(proj) == {}


# ---- what the relay hands on, through the inbox (ORCH-2835: found by the e2e MSG-J/K) ---------------------


def _device_answer(key, req, option="yes"):
    """A device's answer as the device signs it (no `by`) and as the relay hands it on: `by` set from the
    sign-in (§12.3), `via` added."""
    m = _answer(req, option)
    m["answer"] = {k: v for k, v in m["answer"].items() if k != "by"}
    out = _sign(key, m)
    out["answer"] = {**out["answer"], "by": f"human:{PHONE}"}
    return out


def test_the_relay_may_add_only_the_by_of_the_sign_in(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    _, req = _asked(proj, run, conn, new_ticket)
    w = _device_answer(key, req)
    assert onesend.device_signature(proj, w) == "ok"
    other = {**w, "answer": {**w["answer"], "by": "human:ph_someoneels"}}
    assert onesend.device_signature(proj, other) == "signed_mismatch"
    more = {**w, "answer": {**w["answer"], "text": "added later"}}
    assert onesend.device_signature(proj, more) == "signed_mismatch"


def test_a_device_answer_in_the_inbox_is_rechecked_above_the_relay(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)  # the shipped default: unsigned ones refused
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    # the relay stores the device's write first, then its own state of the item (feed.rs settle)
    conn.inbox += [_device_answer(key, req), _relay_state(req["id"], "answered", 3)]
    relay.inbox(proj)
    assert msgtrust.refused(proj) == []
    assert _qstate(proj, tid)["answer"] == "Yes"
    mine = [
        m for m in conn.sent if m.get("kind") == "state" and (m.get("state") or {}).get("of") == req["id"]
    ]
    st = mine[-1]
    assert st["state"]["value"] == "answered" and st["state"]["rev"] == 4 and "relay" not in st


def test_a_device_answer_across_inbox_pages_is_rechecked_above_the_relay(
    proj,
    run,
    conn,  # noqa: F811
    new_ticket,
    monkeypatch,
):
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    phone_signer = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    answer = _device_answer(phone_signer, req)
    state = _relay_state(req["id"], "answered", 7)
    pages = [
        {"items": [answer], "next": "page /+?&=ä"},
        {"items": [state], "next": None},
    ]
    pulls = []
    api = relay._api

    def paged(root, method, path, body=None, **kwargs):
        if method == "GET" and path.startswith("/v1/inbox?"):
            pulls.append((path, kwargs["timeout"]))
            assert len(pulls) <= 2
            assert answer["id"] not in conn.acked and state["id"] not in conn.acked
            return 200, pages[len(pulls) - 1]
        if method == "POST" and path == "/v1/inbox/ack":
            assert len(pulls) == 2
            assert body["ids"] == [answer["id"], state["id"]]
            for m in (answer, state):
                assert (proj / ".orch" / "inbox" / f"{m['id']}.json").exists()
            journal = (proj / ".orch" / "inbox" / "arrivals.jsonl").read_text(encoding="utf-8")
            ids = [json.loads(line)["id"] for line in journal.splitlines()]
            assert ids.index(answer["id"]) < ids.index(state["id"])
        return api(root, method, path, body, **kwargs)

    monkeypatch.setattr(relay, "_api", paged)
    relay.inbox(proj, wait=12)
    assert pulls == [
        ("/v1/inbox?wait=12", 42),
        ("/v1/inbox?wait=0&after=page%20%2F%2B%3F%26%3D%C3%A4", 30),
    ]
    assert msgtrust.refused(proj) == []
    assert _qstate(proj, tid)["answer"] == "Yes"
    mine = [
        m for m in conn.sent if m.get("kind") == "state" and (m.get("state") or {}).get("of") == req["id"]
    ]
    assert mine[-1]["state"]["value"] == "answered"
    assert mine[-1]["state"]["rev"] > state["state"]["rev"]
    assert "relay" not in mine[-1]
    assert all(m["id"] in conn.acked for m in (answer, state))


@pytest.mark.parametrize("cursors", [("a", "a"), ("a", "b", "a")])
def test_repeated_inbox_cursors_do_not_loop(proj, monkeypatch, cursors):
    pulls = []

    def paged(root, method, path, body=None, **kwargs):
        assert method == "GET" and path.startswith("/v1/inbox?")
        pulls.append(path)
        # Fail promptly if a repeated cursor is followed, rather than hanging the test.
        assert len(pulls) <= len(cursors)
        return 200, {"items": [{"id": "junk"}], "next": cursors[len(pulls) - 1]}

    monkeypatch.setattr(relay, "_api", paged)
    assert relay._pull(proj, wait=0) == ([], {})
    assert pulls == ["/v1/inbox?wait=0"] + [f"/v1/inbox?wait=0&after={cursor}" for cursor in cursors[:-1]]


def test_endless_distinct_inbox_cursors_stop_at_the_budget(proj, monkeypatch):
    """ORCH-2885: a relay handing a new cursor on every page, empty or full, ends within the page and item
    budget; nothing it did not save is acked."""
    monkeypatch.setattr(relay, "INBOX_MAX_PAGES", 5)
    monkeypatch.setattr(relay, "INBOX_MAX_ITEMS", 1000)
    pulls, acks = [], []

    def empty(root, method, path, body=None, **kwargs):
        assert method == "GET"
        pulls.append(path)
        assert len(pulls) <= 3
        return 200, {"items": [], "next": f"c{len(pulls)}"}

    monkeypatch.setattr(relay, "_api", empty)
    assert relay._pull(proj, wait=0) == ([], {})
    assert len(pulls) == 2  # an empty page moves nothing forward

    def full(root, method, path, body=None, **kwargs):
        if method == "POST":
            acks.append(body["ids"])
            return 200, {}
        pulls.append(path)
        assert len(pulls) <= relay.INBOX_MAX_PAGES + 1
        junk = [{"id": "not-a-message", "n": i} for i in range(100)]
        return 200, {"items": junk, "next": f"cursor{len(pulls)}"}

    pulls.clear()
    monkeypatch.setattr(relay, "_api", full)
    assert relay._pull(proj, wait=0) == ([], {})
    assert len(pulls) == relay.INBOX_MAX_PAGES and acks == []

    pulls.clear()
    monkeypatch.setattr(relay, "INBOX_MAX_ITEMS", 250)
    messages, cut = relay._inbox_pages(proj, 0)
    assert cut and len(messages) == 250 and len(pulls) == 3


def test_a_cut_pull_leaves_a_device_answer_for_the_pull_with_its_state(
    proj,
    run,
    conn,  # noqa: F811
    new_ticket,
    monkeypatch,
):
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    monkeypatch.setattr(relay, "INBOX_MAX_PAGES", 1)  # fixed: two items a pull, never raised
    _serve(proj, conn, run, "fanout")
    phone_signer = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    answer = _device_answer(phone_signer, req)
    state = _relay_state(req["id"], "answered", 7)
    other = _relay_state("m_" + "b" * 16, "answered", 2)
    unacked = [other, answer, state]  # the answer ends page one, its state is on the next pull's page
    _oldest_unacked_relay(proj, unacked, 2, monkeypatch)
    relay.inbox(proj)  # cut after the answer: it stays on the relay, unsaved; `other` was saved and acked
    assert unacked == [answer, state]
    assert not (proj / ".orch" / "inbox" / f"{answer['id']}.json").exists()
    relay.inbox(proj)  # the same budget: the answer now comes with its state
    assert unacked == []
    assert msgtrust.refused(proj) == []
    assert _qstate(proj, tid)["answer"] == "Yes"
    mine = [
        m for m in conn.sent if m.get("kind") == "state" and (m.get("state") or {}).get("of") == req["id"]
    ]
    assert mine[-1]["state"]["rev"] > state["state"]["rev"]


def _oldest_unacked_relay(proj, unacked, size, monkeypatch):
    """A relay that pages the oldest unacked items `size` at a time, cursor = offset; acks remove items."""
    api = relay._api

    def paged(root, method, path, body=None, **kwargs):
        if method == "GET" and path.startswith("/v1/inbox?"):
            start = int(path.split("after=c")[1]) if "after=" in path else 0
            page = unacked[start : start + size]
            more = start + size < len(unacked)
            return 200, {"items": page, "next": f"c{start + size}" if more else None}
        if method == "POST" and path == "/v1/inbox/ack":
            unacked[:] = [m for m in unacked if m["id"] not in body["ids"]]
            return 200, {}
        return api(root, method, path, body, **kwargs)

    monkeypatch.setattr(relay, "_api", paged)


def test_unsigned_device_writes_in_front_cannot_starve_the_inbox(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    """ORCH-2885 security review: a prefix filling the whole fixed budget with device-shaped, unsigned
    answers lacking their state drains (refused and acked), and the valid message behind it arrives."""
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    monkeypatch.setattr(relay, "INBOX_MAX_PAGES", 2)  # a fixed budget of 4 items, never raised
    _serve(proj, conn, run, "fanout")
    _, req = _asked(proj, run, conn, new_ticket)
    junk = [_answer(req) for _ in range(9)]
    valid = _relay_state("m_" + "a" * 16, "answered", 3)
    unacked = [*junk, valid]
    _oldest_unacked_relay(proj, unacked, 2, monkeypatch)
    for _ in range(5):
        if not unacked:
            break
        relay.inbox(proj)
    assert unacked == []
    assert (proj / ".orch" / "inbox" / f"{valid['id']}.json").exists()


def test_valid_deferred_answers_settle_under_a_fixed_budget(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    """ORCH-2885 security review: valid answers whose states are beyond the boundary still settle with a
    fixed budget, nothing is lost, and the owner's rev ends above the relay's."""
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    monkeypatch.setattr(relay, "INBOX_MAX_PAGES", 1)  # a fixed budget of 3 items, never raised
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    pairs = [_asked(proj, run, conn, new_ticket) for _ in range(3)]
    unacked = []
    states = []
    for n, (_, req) in enumerate(pairs):
        states.append(_relay_state(req["id"], "answered", 7 + n))
        unacked += [_device_answer(key, req), states[-1]]
    ids = [m["id"] for m in unacked]
    _oldest_unacked_relay(proj, unacked, 3, monkeypatch)  # the second answer's state is past page one
    for _ in range(6):
        if not unacked:
            break
        relay.inbox(proj)
    assert unacked == []
    assert all((proj / ".orch" / "inbox" / f"{i}.json").exists() for i in ids)
    assert msgtrust.refused(proj) == []
    for (tid, req), state in zip(pairs, states, strict=True):
        assert _qstate(proj, tid)["answer"] == "Yes"
        mine = [
            m for m in conn.sent if m.get("kind") == "state" and (m.get("state") or {}).get("of") == req["id"]
        ]
        assert mine[-1]["state"]["rev"] > state["state"]["rev"]


def test_acks_go_in_bounded_batches(proj, monkeypatch):
    monkeypatch.setattr(relay, "ACK_BATCH", 2)
    ids = [f"m_{i:016d}" for i in range(5)]
    sent = []

    def fake(root, method, path, body=None, **kwargs):
        if method == "POST":
            sent.append(body["ids"])
        return 200, {"items": [], "next": None}

    monkeypatch.setattr(relay, "_api", fake)
    monkeypatch.setattr(relay, "_inbox_pages", lambda root, wait: ([{"id": i} for i in ids], False))
    monkeypatch.setattr(
        msgtrust, "check_incoming", lambda root, m, **kw: msgtrust.Verdict("refused", "unsigned", m)
    )
    relay._pull(proj, 0)
    assert sent == [ids[:2], ids[2:4], ids[4:]]


def test_without_fan_out_the_inbox_gate_decides_as_before(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    _, req = _asked(proj, run, conn, new_ticket)
    _serve(proj, conn, run)  # a relay that does not serve §12
    assert msgtrust.check_incoming(proj, _relay_state(req["id"], "answered", 1)).kind == "refused"
    assert msgtrust.check_incoming(proj, _device_answer(key, req)).code != "device_v2"


def test_other_device_writes_are_checked_at_the_gate(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    chat = commands.general_chat(WS)
    mark = {"schema": "orch.msg/2", "id": relay.new_id(), "from": PHONE, "to": WS, "chat": chat,
            "created_at": "2026-12-02T10:01:00Z", "kind": "state", "subtype": "read",
            "state": {"reader": f"human:{PHONE}", "read_up_to": 1, "at": "2026-12-02T10:01:00Z"}}  # fmt: skip
    ok = msgtrust.check_incoming(proj, _sign(key, mark))
    assert ok.kind == "plain" and ok.code == "device_v2" and ok.message["envelope"]["sig"]
    bad = msgtrust.check_incoming(proj, _sign(Ed25519PrivateKey.generate(), {**mark, "id": relay.new_id()}))
    assert bad.kind == "refused" and bad.code == "unknown_key"
    # the relay's state of another workspace's item (a copy for the chat's other workspaces, §12.1): the
    # relay's own, never that workspace's unsigned message (ORCH-2872); nothing here uses it
    other = {**_relay_state("m_dddddddddddddddd", "answered", 1), "from": "ws_someother1"}
    assert msgtrust.check_incoming(proj, other).code == "relay_state"
    assert "did not use" in chatstate.apply(proj, other) and onesend._items(proj) == {}


def test_a_take_back_keeps_its_signature_when_the_relay_names_who_took_it_back(proj, run, conn):  # noqa: F811
    """ORCH-2836 (found by MSG-H on the one feed): the relay sets `taken_back_by` from the sign-in after the
    device signed (§6.5). That one field may differ, and only to the device's own person."""
    key = _phone_key(proj, conn, run)
    grant = {"id": "g_aaaaaaaaaaaaaa", "sender": PHONE, "receiver": WS, "action": "start_ticket",
             "scope": {"of": "chat", "chat": "c_00000000000000aa"}, "created_at": "2026-12-01T09:00:00Z",
             "created_by": f"human:{PHONE}", "taken_back_at": "2026-12-01T10:00:00Z",
             "taken_back_by": "human:someone else"}  # fmt: skip
    tb = {"schema": "orch.msg/2", "id": relay.new_id(), "from": PHONE, "to": WS, "chat": "c_00000000000000aa",
          "created_at": "2026-12-01T10:00:00Z", "kind": "state", "subtype": "grant",
          "state": {"grant": grant, "at": "2026-12-01T10:00:00Z"}}  # fmt: skip
    signed = _sign(key, tb)

    def by(who):
        return {**signed, "state": {**tb["state"], "grant": {**grant, "taken_back_by": who}}}

    assert onesend.device_signature(proj, by(f"human:{PHONE}")) == "ok"
    assert onesend.device_signature(proj, by("human:ph_zzzzzzzzzz")) == "signed_mismatch"
    other = by(f"human:{PHONE}")
    other["state"]["grant"]["scope"] = {"of": "workspace"}  # anything else must be as signed
    assert onesend.device_signature(proj, other) == "signed_mismatch"


# ---- a newly paired device's first answer (ORCH-2949) ------------------------------------------------------


def _new_device_key(conn, refresh_run=None):  # noqa: F811
    """A device the admin just paired: the relay lists its key, nobody here accepted it."""
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    conn.snapshot["workspaces"]["phones"][0]["signing_key"] = {
        "alg": "ed25519",
        "public_key": base64.urlsafe_b64encode(pub).rstrip(b"=").decode(),
    }
    if refresh_run is not None:
        assert refresh_run("relay", "refresh")[0] == 0
    return key


def _owner_states(rel, of):
    return [m for m in rel.sent if m.get("kind") == "state" and (m.get("state") or {}).get("of") == of]


def test_a_new_devices_first_answer_counts_with_the_key_from_pairing(
    proj,
    run,
    conn,  # noqa: F811
    new_ticket,
    monkeypatch,
):
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    tid, req = _asked(proj, run, conn, new_ticket)
    key = _new_device_key(conn, run)  # paired, listed at the last refresh, never accepted by hand
    assert msgtrust._accepted(msgtrust._load(proj), PHONE) == []
    conn.inbox += [_device_answer(key, req), _relay_state(req["id"], "answered", 3)]
    relay.inbox(proj)
    assert msgtrust.refused(proj) == []
    assert _qstate(proj, tid)["answer"] == "Yes"
    st = _owner_states(conn, req["id"])[-1]["state"]
    assert st["value"] == "answered" and st.get("reason") is None
    # trusted from its first message, as the contact line says
    c = next(x for x in msgtrust.contacts(proj) if x["id"] == PHONE)
    assert c["state"] == "accepted" and c["accepted_by"] == "relay-pairing"


def test_a_device_paired_after_the_last_refresh_is_learned_before_its_answer_is_checked(
    proj,
    run,
    conn,  # noqa: F811
    new_ticket,
    monkeypatch,
):
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    tid, req = _asked(proj, run, conn, new_ticket)
    key = _new_device_key(conn)  # the relay lists it now; this workspace has not refreshed since
    a = _device_answer(key, req)
    conn.inbox += [a, _relay_state(req["id"], "answered", 3)]
    relay.inbox(proj)  # the pull refreshes at once (ORCH-2749) and checks the answer again
    assert a["id"] in conn.acked
    assert msgtrust.not_listed(proj) == [] and msgtrust.refused(proj) == []
    assert _qstate(proj, tid)["answer"] == "Yes"
    assert _owner_states(conn, req["id"])[-1]["state"]["value"] == "answered"


def test_a_new_device_answer_signed_with_another_key_is_never_used(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    tid, req = _asked(proj, run, conn, new_ticket)
    _new_device_key(conn, run)
    forged = _device_answer(Ed25519PrivateKey.generate(), req)  # not the key the admin's pairing tied
    conn.inbox += [forged]
    relay.inbox(proj)
    assert _qstate(proj, tid).get("answer") is None
    st = _owner_states(conn, req["id"])[-1]["state"]
    assert st["value"] == "expired" and st["reason"] == onesend.CHECK_FAILED
    assert msgtrust._accepted(msgtrust._load(proj), PHONE) == []
    assert msgtrust.not_listed(proj) == []


def test_a_new_device_with_a_bad_signature_pins_nothing(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    tid, req = _asked(proj, run, conn, new_ticket)
    key = _new_device_key(conn, run)
    a = _device_answer(key, req)
    a["envelope"] = {**a["envelope"], "sig": msgsig.b64url(b"\0" * 64)}
    conn.inbox += [a]
    relay.inbox(proj)
    assert _qstate(proj, tid).get("answer") is None
    assert msgtrust._accepted(msgtrust._load(proj), PHONE) == []


def test_a_changed_device_key_is_still_not_taken_by_itself(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    _phone_key(proj, conn, run)  # accepted by a person
    tid, req = _asked(proj, run, conn, new_ticket)
    key = _new_device_key(conn, run)  # paired again: a new key the relay lists
    conn.inbox += [_device_answer(key, req)]
    relay.inbox(proj)
    assert _qstate(proj, tid).get("answer") is None
    assert _owner_states(conn, req["id"])[-1]["state"]["reason"] == onesend.CHECK_FAILED


def test_a_decision_first_card_carries_its_lines_to_the_phone_as_details(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-3055: the phone's request card shows summary and details only; a Usage rule card's Now / After
    lines (the "What matters" lines) must reach it, or the person applies a rule blind."""
    _serve(proj, conn, run, "fanout")
    assert run("config", "set", "workflow.decision_first", "on", "--by", "agent:x")[0] == 0
    tid = new_ticket("Usage rules")
    n = len(conn.sent)
    facts = ["--fact", "first: 85% per week → 50% per week.", "--fact", "second: place 2 → place 3."]
    q = [
        "Change the Usage rules as you said?",
        "--option",
        "Apply",
        "--option",
        "Drop",
        "--recommend",
        "Apply",
    ]
    rc, out, _ = run("ask", tid, *q, "--if-wait", "Nothing changes.", *facts)
    assert rc == 0, out
    (req,) = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert req["details"].splitlines() == [
        "If you wait: Nothing changes.",
        "first: 85% per week → 50% per week.",
        "second: place 2 → place 3.",
    ]


def test_the_reason_for_a_suggestion_goes_with_the_feed_request(proj, run, conn, new_ticket):  # noqa: F811
    """ORCH-6361: `orch ask --recommend --because` reaches the phone's request card as body.because, and
    nothing more: `details` stays as it was, or the notification would lose its answer buttons."""
    _serve(proj, conn, run, "fanout")
    run("config", "set", "workflow.decision_first", "off", "--by", "agent:x")
    tid = new_ticket("Export")
    n = len(conn.sent)
    ask = ["Which column type?", "--option", "TIMESTAMP", "--option", "DATE", "--recommend", "TIMESTAMP"]
    assert run("ask", tid, *ask, "--because", "DATE would lose the time.")[0] == 0
    assert run("ask", tid, "Ship it?", *ask[1:])[0] == 0
    why, plain = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert why["body"] == {"question_id": "q1", "because": "DATE would lose the time."}
    assert "details" not in why and "because" not in plain["body"]


def test_a_question_without_decision_first_has_no_extra_details(proj, run, conn, new_ticket):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    run("config", "set", "workflow.decision_first", "off")  # on by default since ORCH-2408
    tid = new_ticket("Plan")
    n = len(conn.sent)
    run(
        "ask",
        tid,
        "Ship it today?",
        "--option",
        "Yes",
        "--option",
        "No",
        "--recommend",
        "Yes",
        "--fact",
        "Tests pass.",
    )
    (req,) = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert "details" not in req


def test_after_a_relay_upgrade_the_workspace_reads_serves_again_by_itself(proj, run, conn):  # noqa: F811
    """ORCH-3266: the relay is upgraded under a connected workspace (now it serves `chat_seq` too). The next
    inbox pull sees the new `/health` release and reads `serves` again: no `orch relay refresh` by a
    person."""
    release = {"line": b"ok 65 aaaa"}
    conn.routes.insert(0, ("GET", "/health", lambda m, q, b: (200, None, release["line"])))
    me = {"id": WS, "name": "Pilatus Workspace", "serves": ["fanout"]}
    conn.routes.insert(0, ("GET", "/v1/whoami", lambda m, q, b: (200, me)))
    _serve(proj, conn, run, "fanout")
    t = 1_000_000.0
    assert relay.notice_upgrade(proj, now=t)  # the first look ever reads serves once (no release seen yet)
    assert onesend.serves(proj) and not onesend.serves(proj, onesend.CHAT_SEQ)
    # the same release: within the pause nothing is asked, after it only /health
    n = len(conn.calls)
    assert not relay.notice_upgrade(proj, now=t + 10) and len(conn.calls) == n
    assert not relay.notice_upgrade(proj, now=t + relay.RELEASE_LOOK_EVERY + 1)
    assert [c[1] for c in conn.calls[n:]] == ["/health"]
    # the relay is upgraded: the next look reads serves again
    release["line"], me["serves"] = b"ok 66 bbbb", ["fanout", "chat_seq"]
    assert relay.notice_upgrade(proj, now=t + 2 * relay.RELEASE_LOOK_EVERY + 2)
    assert onesend.serves(proj, onesend.CHAT_SEQ)
    # whoami failed: the new release is looked at again next time
    release["line"], me["serves"] = b"ok 67 cccc", ["fanout"]
    conn.routes.insert(0, ("GET", "/v1/whoami", lambda m, q, b: (503, {"error": "down", "message": "x"})))
    assert not relay.notice_upgrade(proj, now=t + 3 * relay.RELEASE_LOOK_EVERY + 3)
    assert onesend.serves(proj, onesend.CHAT_SEQ)
    conn.routes.pop(0)
    assert relay.notice_upgrade(proj, now=t + 4 * relay.RELEASE_LOOK_EVERY + 4)
    assert not onesend.serves(proj, onesend.CHAT_SEQ)
    # a relay built without a release name (`ok`): serves is still read again after SERVES_READ_EVERY
    release["line"], me["serves"] = b"ok", ["fanout"]
    t2 = t + 4 * relay.RELEASE_LOOK_EVERY + 4
    assert relay.notice_upgrade(proj, now=t2 + relay.RELEASE_LOOK_EVERY + 1)  # "ok" is a new line
    me["serves"] = ["fanout", "chat_seq"]
    assert not relay.notice_upgrade(proj, now=t2 + 2 * relay.RELEASE_LOOK_EVERY + 2)
    assert relay.notice_upgrade(proj, now=t2 + relay.SERVES_READ_EVERY + relay.RELEASE_LOOK_EVERY + 2)
    assert onesend.serves(proj, onesend.CHAT_SEQ)


def test_an_inbox_pull_notices_the_upgrade_and_a_relay_without_health_is_no_error(proj, run, conn):  # noqa: F811
    me = {"id": WS, "name": "Pilatus Workspace", "serves": ["fanout", "chat_seq"]}
    conn.routes.insert(0, ("GET", "/v1/whoami", lambda m, q, b: (200, me)))
    assert not onesend.serves(proj, onesend.CHAT_SEQ)
    assert run("relay", "inbox")[0] == 0  # the fake has no /health: still a clean pull, serves read once
    assert onesend.serves(proj, onesend.CHAT_SEQ)


# ---- a key pasted into a phone's answer (ORCH-5203) --------------------------------------------------------

PASTED_KEY = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"


def _orch_files(proj) -> str:
    out = []
    for p in (proj / ".orch").rglob("*"):
        if p.is_file():
            # a background start gives its .slot file back meanwhile
            with contextlib.suppress(FileNotFoundError):
                out.append(p.read_text(encoding="utf-8"))
    return "".join(out)


@pytest.mark.parametrize("helper", [False, True])  # `orch relay inbox` at a helper's session start too
def test_a_pasted_key_leaves_the_saved_phone_answer(proj, run, conn, new_ticket, monkeypatch, helper):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    signer = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    m = _answer(req, "other")
    m["answer"] = {k: v for k, v in m["answer"].items() if k != "by"}
    m["answer"]["text"] = f"here is the key {PASTED_KEY} thanks"
    signed = _sign(signer, m)
    signed["answer"] = {**signed["answer"], "by": f"human:{PHONE}"}
    conn.inbox += [signed, _relay_state(req["id"], "answered", 3)]
    if helper:
        monkeypatch.setenv("ORCH_RUN", "r_1")
    out = relay.inbox(proj)
    assert _qstate(proj, tid)["answer"] == "here is the key [key api-key] thanks"
    assert keystore.read_profiles(proj)["api-key"]["tickets"] == [tid]
    assert PASTED_KEY not in _orch_files(proj) and PASTED_KEY not in str(out)
    saved = (proj / ".orch" / "inbox" / f"{signed['id']}.json").read_text(encoding="utf-8")
    assert "[key api-key]" in saved and '"signed"' not in saved


def test_the_space_of_the_ticket_goes_with_the_request(proj):
    space = {"id": "s_trip27", "name": "World Trip 2027"}
    m = onesend.to_person(proj, _question_v1(space=space))
    assert m["body"]["space"] == space
    assert "space" not in onesend.to_person(proj, _question_v1())["body"]


# ---- ORCH-5607: a review round and a ticket proposal answered on a device ----------------------------
# Both leave as requests to `person`. onesend._as_v1_answer only knew real ticket questions: a review
# round (review-N, in no ticket's question list) and a proposal (no ticket) came back as "The workspace did
# not accept it". The device's message is built as MessageV2.swift V2Build.answer makes it and as the relay
# hands it on (relay/src/feed.rs settle: `by`, `via`, the envelope).


def _tap(key, req, option_id, text=None):
    o = next(x for x in req["request"]["options"] if x["id"] == option_id)
    ans = {"option": o["id"], "label": o["label"], "client_id": "8f14e45f-ceea-4e7a-9c3b-1f6c2b3a4d5e"}
    if text is not None:
        ans["text"] = text
    m = {
        "schema": "orch.msg/2",
        "id": relay.new_id(),
        "from": PHONE,
        "to": req["from"],
        "chat": req["chat"],
        "created_at": "2026-12-02T10:01:00Z",
        "kind": "message",
        "subtype": "answer",
        "reply_to": req["id"],
        "summary": o["label"],
        "answer": ans,
    }
    if "ticket" in req:
        m["ticket"] = req["ticket"]
    out = _sign(key, m)  # the device's envelope over exactly these bytes, and the relay's `via`
    return {**out, "answer": {**ans, "by": f"human:{PHONE}"}}


def _deliver(run, conn, *msgs):  # noqa: F811
    conn.inbox += list(msgs)
    code, _, err = run("relay", "inbox", "--json")  # the real inbound path
    assert code == 0, err


def _round_states(conn, of):  # noqa: F811
    return [
        (m["state"]["value"], m["state"].get("where"), m["state"].get("reason"))
        for m in conn.sent
        if m.get("kind") == "state" and m.get("state", {}).get("of") == of
    ]


def _review_round(proj, run, conn, new_ticket):  # noqa: F811
    """A ticket in Review whose round went out the real way: (ticket id, the request, the device key)."""
    _serve(proj, conn, run, "fanout", "chat_seq")
    key = _phone_key(proj, conn, run)
    tid = new_ticket("Make the html")
    tickets.set_status(proj, tid, "review", "human:t")
    n = len(conn.sent)
    assert phone_view.sync_reviews(proj) == [tid]
    (req,) = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert req["to"] == "person" and req["subtype"] == "review"
    assert [o["id"] for o in req["request"]["options"]] == ["accept", "changes"]
    return tid, req, key


def test_accept_on_a_review_round_from_a_device_moves_the_ticket_on(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    _deliver(run, conn, _relay_state(req["id"], "answered", 2), _tap(key, req, "accept"))
    t = tickets.load(proj, tid)
    assert t["status"] == "done", t["status"]  # as the v1 review answer does (test_phone_review)
    assert _round_states(conn, req["id"]) == [("answered", "phone", None)]


def test_changes_with_the_persons_words_sends_the_ticket_back_with_them(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    words = "Make the title bigger"
    _deliver(run, conn, _relay_state(req["id"], "answered", 2), _tap(key, req, "changes", words))
    t = tickets.load(proj, tid)
    assert t["status"] != "review", t["status"]
    assert words in json.dumps(t), "the person's words are not on the ticket"
    assert _round_states(conn, req["id"]) == [("answered", "phone", None)]


def test_a_bare_changes_sends_nothing_back_and_is_not_called_answered(proj, run, conn, new_ticket):  # noqa: F811
    # the v1 rule (relay-api.md Review question): the option word alone says nothing to change
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    _deliver(run, conn, _relay_state(req["id"], "answered", 2), _tap(key, req, "changes"))
    assert tickets.load(proj, tid)["status"] == "review"
    assert [s[0] for s in _round_states(conn, req["id"])] == ["expired"]


def test_an_option_that_is_not_of_the_round_is_refused(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    a = _tap(key, req, "accept")
    assert onesend._as_v1_answer(proj, {**a, "answer": {"option": "make"}}) is None
    for option in ("make", "bogus"):  # words beside it do not make it "Ask for changes"
        answer = {"option": option, "text": "rewrite everything"}
        assert onesend._as_v1_answer(proj, {**a, "answer": answer}) is None
    assert tickets.load(proj, tid)["status"] == "review"


def _proposal(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    n = len(conn.sent)
    propose(proj, "Book the hall")  # the real send path
    req = next(m for m in conn.sent[n:] if m.get("kind") == "request")
    assert "ticket" not in req and [o["id"] for o in req["request"]["options"]] == ["make", "not_now"]
    return req, key


def test_make_on_a_ticket_proposal_from_a_device_makes_the_ticket(proj, run, conn):  # noqa: F811
    req, key = _proposal(proj, run, conn)
    before = {t["id"] for t in tickets.list_all(proj)}
    _deliver(run, conn, _tap(key, req, "make"))
    made = [t for t in tickets.list_all(proj) if t["id"] not in before]
    assert [t["title"] for t in made] == ["Book the hall"]
    assert _round_states(conn, req["id"]) == [("answered", "phone", None)]


def test_not_now_on_a_ticket_proposal_is_an_answer_and_makes_nothing(proj, run, conn):  # noqa: F811
    req, key = _proposal(proj, run, conn)
    before = len(tickets.list_all(proj))
    _deliver(run, conn, _tap(key, req, "not_now"))
    assert len(tickets.list_all(proj)) == before
    assert _round_states(conn, req["id"]) == [("answered", "phone", None)]


@pytest.mark.parametrize("option", ["accept", "changes"])
def test_a_review_answer_before_the_relay_fans_out_is_not_used(proj, run, conn, new_ticket, option):  # noqa: F811
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    conn.snapshot.pop("serves")
    assert run("relay", "refresh")[0] == 0
    note, got = onesend.device_answer(proj, _tap(key, req, option, "Make it bigger"))
    assert got is None and "before the relay fans out" in note
    assert tickets.load(proj, tid)["status"] == "review"


def test_an_agent_session_never_applies_a_person_only_answer(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    # as on the old path (test_phone_review): the person's decision waits for the workspace's own process
    tid, req, key = _review_round(proj, run, conn, new_ticket)
    propose(proj, "Book the hall")
    preq = [m for m in conn.sent if m.get("kind") == "request" and "ticket" not in m][-1]
    before = len(tickets.list_all(proj))
    monkeypatch.setenv("CLAUDECODE", "1")
    _deliver(run, conn, _tap(key, req, "accept"), _tap(key, preq, "make"))
    assert tickets.load(proj, tid)["status"] == "review" and len(tickets.list_all(proj)) == before
    assert not _round_states(conn, req["id"]) and not _round_states(conn, preq["id"])
    monkeypatch.delenv("CLAUDECODE")
    assert run("relay", "inbox", "--json")[0] == 0  # the workspace's own pull: both are used now
    assert tickets.load(proj, tid)["status"] == "done" and len(tickets.list_all(proj)) == before + 1
    assert _round_states(conn, req["id"]) == [("answered", "phone", None)]
    assert _round_states(conn, preq["id"]) == [("answered", "phone", None)]


GROUP = {
    "id": "grp_t_abc123",
    "host": WS,
    "title": "Car tax",
    "seq": 4,
    "members": [{"ws": WS, "name": "Pilatus"}, {"ws": "ws_reports001", "name": "Home"}],
}


def _group_copy(**body) -> dict:
    return {
        "schema": "orch.msg/1",
        "id": "m_00000000000000g1",
        "from": WS,
        "to": "phones",
        "type": "text",
        "ticket": "t_abc123",
        "created_at": "2026-12-30T10:00:00Z",
        "body": {"group": GROUP, "by": "ws_reports001", "via": "helper", **body},
    }


def test_a_group_line_keeps_what_the_web_app_makes_the_group_from(proj):
    """ORCH-6736: these fields were dropped on the way to `person`, so no group ever showed in the web app."""
    more = {
        "origin": {"id": "m_00000000000000g2", "from": "ws_reports001", "at": "2026-12-30T10:00:00Z"},
        "task": {"id": "m_00000000000000g3", "ws": "ws_reports001", "status": "working", "title": "Find it"},
        "group_event": {"kind": "created", "at": "2026-12-30T10:00:00Z"},
        "mentions": ["ws_reports001"],
        "echo_of": "m_00000000000000g2",
        "phone": "ph_aaaaaaaaaa",
        "update": {"kind": "note"},
    }
    # the envelope of a member and anything not on the list never reach the devices
    m = onesend.to_person(
        proj, _group_copy(text="Found it", author={"sig": "x"}, own_seq=True, surprise=1, **more)
    )
    assert (m["to"], m["kind"], m["id"], m["summary"]) == (
        "person", "message", "m_00000000000000g1", "Found it",
    )  # fmt: skip
    assert m["body"] == {"group": GROUP, "by": "ws_reports001", "via": "helper", **more}


def test_a_groups_file_is_a_line_with_its_file_not_only_a_ticket_page(proj):
    view = {"title": "Car tax", "attachments": [{"kind": "file", "blob_id": "b_1", "name": "a.pdf"}]}
    file = {"text": "The offer", "ticket_view": view, "update": {"kind": "note"}, "shared_files": ["b_1"]}
    m = onesend.to_person(proj, _group_copy(**file))
    assert (
        m["kind"] == "message" and m["body"]["shared_files"] == ["b_1"] and m["body"]["ticket_view"] == view
    )
    # a page without a group stays the state of its ticket
    plain = _group_copy(**file)
    plain["body"].pop("group")
    assert onesend.to_person(proj, plain)["kind"] == "state"


def test_a_text_that_is_no_group_line_carries_no_group_field(proj):
    m = _group_copy(text="Hi")
    m["body"].pop("group")
    assert "by" not in (onesend.to_person(proj, m).get("body") or {})


GROUP_FEED = json.loads((_C / "vectors" / "group-feed-v1.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize(
    "case", [c for c in GROUP_FEED if "v1" in c], ids=[c["name"] for c in GROUP_FEED if "v1" in c]
)
def test_a_groups_line_on_the_feed_is_the_contracts_example(proj, case):
    """ORCH-6756: web app and phone app replay `item`, so it must be what this workspace really sends."""
    assert onesend.to_person(proj, case["v1"]) == case["item"]


GROUP_ASKS = json.loads((_C / "vectors" / "group-feed-v1.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", GROUP_ASKS["questions"], ids=[c["name"] for c in GROUP_ASKS["questions"]])
def test_a_members_allow_question_names_its_group_on_the_feed(proj, case):
    """ORCH-6785: without group_ref the phone's group card had no buttons since 2 December."""
    from orch import chat_groups

    item = onesend.to_person(proj, case["v1"])
    assert item == case["item"]
    shown = {**item["body"], "options": [o["label"] for o in item["request"]["options"]]}
    group = {"host": GROUP_ASKS["host"], "id": GROUP_ASKS["group"]}
    assert chat_groups.card_kind(shown, group, item["from"], GROUP_ASKS["members"]) == case["expect"]
