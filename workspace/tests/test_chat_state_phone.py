"""One state both ways with the phones (message-standard.md §6, ORCH-2596): a ticket chat read on the
dashboard is read on the phones, a ticket chat read on a phone is read on the dashboard; an answer in either
place closes the question in the other."""

import json
from pathlib import Path

import jsonschema
import pytest
from fakes import WS
from referencing import Registry, Resource
from test_phone_close import _ask, _closed, _new_ticket
from test_phone_proposal import PHONE, conn  # noqa: F401  (the fixture)
from test_relay_client import msg

from orch import chatstate, relay, ticketchats, tickets

PEER = "agent:Sales"
_C = Path(__file__).resolve().parents[2] / "contracts"
SCHEMA, _V1 = (json.loads((_C / n).read_text()) for n in ("message-v2.schema.json", "message.schema.json"))
_REG = Registry().with_resources([(d["$id"], Resource.from_contents(d)) for d in (SCHEMA, _V1)])


def _valid(m):
    jsonschema.Draft202012Validator(SCHEMA, registry=_REG).validate(m)


@pytest.fixture
def shared(monkeypatch):
    """Sales writes in every ticket chat here, so its lines count as unread."""
    from orch import chat_groups

    class Everywhere(dict):
        def get(self, key, default=None):
            return {PEER}

    monkeypatch.setattr(chat_groups, "peer_writers", lambda root: Everywhere())


def _say(root, tid, text, at):
    tickets.apply_op(
        root, tid, lambda t: tickets.add_history(t, PEER, text, "relay", chat=True, at=at), by=PEER
    )


def _chat(proj, run, n=2):
    tid = _new_ticket(run, "Logo for the fair")
    for i in range(n):
        _say(proj, tid, f"Line {i + 1}", f"2026-11-30T09:0{i}:00+00:00")
    return tid


def _reads(rel):
    return [m for m in rel.sent if m.get("schema") == "orch.msg/2" and m.get("subtype") == "read"]


def _unread(proj, tid):
    return next(r["unread"] for r in ticketchats.chats(proj, chatstate.READER) if r["id"] == tid)


def _phone_read(tid, up_to, mid="m_phoneread0000001", frm=PHONE, chat=None):
    return {
        "schema": "orch.msg/2",
        "id": mid,
        "from": frm,
        "to": WS,
        "chat": chat or chatstate.chat_id(WS, tid),
        "ticket": {"id": tid, "key": "X-1", "owner": WS},
        "created_at": "2026-11-30T10:00:00Z",
        "kind": "state",
        "subtype": "read",
        "state": {"reader": "human:" + PHONE, "read_up_to": up_to, "at": "2026-11-30T10:00:00Z"},
        "via": {"by": "phone", "person": "human:" + PHONE, "verified": False},
    }


def test_read_on_the_dashboard_goes_to_the_phones_once(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj) == [tid]
    [m] = _reads(conn)
    _valid(m)
    assert m["to"] == "phones" and m["from"] == WS
    assert m["chat"] == chatstate.chat_id(WS, tid) and m["ticket"]["id"] == tid
    assert m["state"]["read_up_to"] == 2 and m["state"]["reader"] == chatstate.PERSON
    assert set(m) <= {"schema", "id", "from", "to", "chat", "ticket", "created_at", "kind", "subtype"} | {
        "state",
        "envelope",
    }
    assert chatstate.sync(proj) == []  # nothing new read: nothing sent
    _say(proj, tid, "Line 3", "2026-11-30T09:05:00+00:00")
    assert chatstate.sync(proj) == []  # a new line alone is not a read
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj) == [tid]
    assert [m["state"]["read_up_to"] for m in _reads(conn)] == [2, 3]


def _signed_as_sent(proj, m):
    """The read mark's envelope checks out with this workspace's own key and says exactly the message."""
    from orch import msgsig, signkey

    env = m["envelope"]
    pub = signkey.public_key(proj)
    assert env["key_id"] == msgsig.key_id(pub)
    data = msgsig.b64url_decode_strict(env["signed"])
    sig = msgsig.b64url_decode_strict(env["sig"])
    assert msgsig.verify_raw(pub, msgsig.signature_input("msg", data), sig)
    assert msgsig.read_strict_json(data) == {k: v for k, v in m.items() if k != "envelope"}


def test_a_read_mark_to_the_phones_is_signed(proj, run, conn, shared):  # noqa: F811
    # ORCH-2743: a relay with signed messages only refused every read mark ("The message is not signed.")
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj) == [tid]
    [m] = _reads(conn)
    _signed_as_sent(proj, m)


def test_a_relay_that_refuses_unsigned_takes_the_read_mark(proj, run, conn, shared):  # noqa: F811
    refused = []

    def strict(meth, q, raw):
        body = json.loads(raw)
        if "envelope" not in body:  # the relay's signed messages only (relay-api.md, signgate.rs)
            refused.append(body)
            return 422, {"error": "missing_signature", "message": "The message is not signed."}
        conn.sent.append(body)
        return 201, {"id": body["id"]}

    conn.routes.insert(0, ("POST", "/v1/messages", strict))
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj) == [tid]
    assert refused == [] and len(_reads(conn)) == 1


def test_a_signature_that_looks_like_a_secret_still_goes_out(proj, run, conn, shared, monkeypatch):  # noqa: F811
    # ORCH-2973: the read mark is scanned as written, never its sealed form. The envelope's random signature
    # once read like a key (release-test/61 ci run 47218244964): the scan refused, sync sent nothing.
    from orch import msgsig, signkey

    looks_like_a_key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8" + "-" + "A" * 45
    sig = msgsig.b64url_decode_strict(looks_like_a_key)
    monkeypatch.setattr(signkey, "sign_bytes", lambda root, data: sig)
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj) == [tid]
    [m] = _reads(conn)
    assert m["envelope"]["sig"] == looks_like_a_key


def test_the_relay_inbox_pull_sends_it(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    relay.inbox(proj)
    assert [m["ticket"]["id"] for m in _reads(conn)] == [tid]


def test_phones_that_read_only_v1_make_it_wait_then_the_newest_mark_goes(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    calls = []

    def old(m, q, b):
        calls.append(json.loads(b))
        return 422, {"error": "needs_update", "message": "iPhone reads only older messages."}

    conn.routes.insert(0, ("POST", "/v1/messages", old))
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=1000.0) == []
    assert chatstate.sync(proj, now=1000.0 + chatstate.BACK_OFF - 1) == []
    assert len(calls) == 1  # one try, then quiet
    conn.routes.pop(0)
    _say(proj, tid, "Line 3", "2026-11-30T09:05:00+00:00")
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=1000.0 + chatstate.BACK_OFF + 1) == [tid]
    assert [m["state"]["read_up_to"] for m in _reads(conn)] == [3]


def test_no_relay_reachable_tries_again_on_the_next_pull(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    conn.routes.insert(0, ("POST", "/v1/messages", lambda m, q, b: (503, {"error": "down", "message": "x"})))
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=10.0) == []
    conn.routes.pop(0)
    assert chatstate.sync(proj, now=11.0) == [tid]


def test_a_chat_the_relay_never_saw_is_skipped_and_the_next_ticket_still_goes(proj, run, conn, shared):  # noqa: F811
    # ORCH-3001: "No such chat." for one ticket was tried again every hour and held every ticket after it
    first, second = sorted([_chat(proj, run), _chat(proj, run)])
    calls = []

    def unknown(m, q, b):
        body = json.loads(b)
        calls.append(body["ticket"]["id"])
        if body["ticket"]["id"] == first:
            return 404, {"error": "not_found", "message": "No such chat."}
        conn.sent.append(body)
        return 201, {"id": body["id"]}

    conn.routes.insert(0, ("POST", "/v1/messages", unknown))
    for tid in (first, second):
        ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=10.0) == [second]
    assert chatstate.sync(proj, now=11.0) == []  # no back-off, and the unknown chat is not tried again
    assert calls == [first, second]


def test_a_404_that_is_not_a_missing_chat_waits_and_keeps_the_mark(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    conn.routes.insert(
        0, ("POST", "/v1/messages", lambda m, q, b: (404, {"error": "not_found", "message": "x"}))
    )
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=10.0) == []
    conn.routes.pop(0)
    assert chatstate.sync(proj, now=11.0) == []  # waits
    assert chatstate.sync(proj, now=11.0 + chatstate.BACK_OFF) == [tid]  # the mark was kept


# ---- a mark further than the relay's last line (ORCH-5919) ------------------------------------------------

TOO_FAR = "This chat has no line that far yet."


class _Rule:
    """The relay's rule for a workspace's read mark (relay/src/feed.rs: last_seq, move_mark): the chat's
    last line is the highest `seq` it stored for it; a row without one (state) counts as 0."""

    def __init__(self, rel):
        self.rows, self.marks, self.tries, self.down, self.rel = [], {}, [], False, rel
        rel.routes.insert(0, ("POST", "/v1/messages", self))

    def last(self, chat):
        return max((m.get("seq") or 0 for m in self.rows if m.get("chat") == chat), default=None)

    def __call__(self, meth, q, raw):
        m = json.loads(raw)
        read = m.get("subtype") == "read"
        if self.down and not read:
            return 503, {"error": "down", "message": "x"}
        if read:
            chat, up = m["chat"], m["state"]["read_up_to"]
            self.tries.append((m["ticket"]["id"], up))
            if self.last(chat) is None:
                return 404, {"error": "not_found", "message": "No such chat."}
            if up > self.last(chat):
                return 422, {"error": "invalid", "message": TOO_FAR}
            if up <= self.marks.get(chat, 0):
                return 200, {"id": m["id"], "kept": True, "read_up_to": self.marks[chat]}
            self.marks[chat] = up
        self.rows.append(m)
        self.rel.sent.append(m)
        return 201, {"id": m["id"]}

    def mark(self, tid):
        return self.marks.get(chatstate.chat_id(WS, tid))

    def last_of(self, tid):
        return self.last(chatstate.chat_id(WS, tid))


@pytest.fixture
def rule(proj, run, conn):  # noqa: F811
    conn.snapshot["serves"] = ["fanout", "chat_seq"]
    assert run("relay", "refresh")[0] == 0
    return _Rule(conn)


def _state_row(rule, tid):
    """The relay knows the chat from a state alone (the ticket's status): no line of it went through."""
    rule.rows.append({"chat": chatstate.chat_id(WS, tid), "kind": "state", "from": WS})


def _to_phones(run, tid, text):
    code, out, err = run("relay", "send", "phones", text, "--ticket", tid, "--update", "result")
    assert code == 0, out + err


def _mark_all(proj, tid):
    ticketchats.mark_read(proj, tid, chatstate.READER)
    return ticketchats.reads(proj, chatstate.READER)[tid]["lines"]


def test_the_relay_still_says_the_words_a_refused_mark_is_known_by():
    src = (_C.parent / "relay" / "src" / "feed.rs").read_text(encoding="utf-8")
    for words in (chatstate.NO_CHAT, chatstate.TOO_FAR, chatstate.NOT_IN_CHAT):
        assert f'"{words}' in src


def test_a_mark_too_far_never_holds_up_the_others_and_is_not_repeated(proj, run, rule, shared):
    """The reported fault: the first ticket's one line never went to the phones, so the relay's last line
    is 0 and mark 1 is refused; every other mark waited an hour behind it, each hour again."""
    first, second = sorted([_chat(proj, run, n=1), _chat(proj, run, n=1)])
    _state_row(rule, first)
    _to_phones(run, second, "The logo is ready")
    for tid in (first, second):
        _mark_all(proj, tid)
    assert chatstate.sync(proj, now=10.0) == [second]
    assert chatstate.sync(proj, now=11.0) == []
    assert chatstate.sync(proj, now=11.0 + chatstate.BACK_OFF) == []
    assert [t for t, _ in rule.tries] == [first, second]  # one try, no hourly repeat


def test_lines_the_phones_never_got_put_the_mark_ahead_and_the_relays_last_line_is_sent(
    proj, run, rule, shared
):
    """Why the count here runs ahead: a mark counts every chat line of the ticket, the relay only those sent
    to the person's devices. All the relay has is read then, so the mark goes up to the last number given."""
    tid = _new_ticket(run, "Logo for the fair")
    _to_phones(run, tid, "The first draft is ready")
    _say(proj, tid, "Nice", "2026-11-30T09:01:00+00:00")  # lines that stay here
    _say(proj, tid, "Use blue", "2026-11-30T09:02:00+00:00")
    n = _mark_all(proj, tid)
    assert n > rule.last_of(tid) == 1  # the cause, as numbers
    assert chatstate.sync(proj, now=10.0) == [tid]
    assert rule.mark(tid) == 1
    tries = len(rule.tries)
    assert chatstate.sync(proj, now=10.0 + 2 * chatstate.BACK_OFF) == [] and len(rule.tries) == tries


def test_a_result_takes_the_number_of_its_own_chat_line(proj, run, rule, shared):
    """The common way to be ahead: a result got its number before it was written as a chat line, so with one
    line here already it went out as line 1 while it is line 2, and the mark was one too far every time."""
    tid = _chat(proj, run, n=1)
    _to_phones(run, tid, "The logo is ready")
    assert _mark_all(proj, tid) == rule.last_of(tid) == 2
    assert chatstate.sync(proj, now=10.0) == [tid] and rule.tries == [(tid, 2)]


def test_a_later_message_is_not_read_by_the_older_mark_and_a_new_look_reads_it(proj, run, rule, shared):
    tid = _chat(proj, run, n=1)
    _state_row(rule, tid)
    _mark_all(proj, tid)
    assert chatstate.sync(proj, now=10.0) == []
    _to_phones(run, tid, "The logo is ready")  # now the relay has a line there
    assert chatstate.sync(proj, now=11.0) == [] and rule.mark(tid) is None  # nobody read this one
    _mark_all(proj, tid)
    assert chatstate.sync(proj, now=12.0) == [tid]
    assert rule.mark(tid) == rule.last_of(tid)


@pytest.mark.parametrize("known", [True, False], ids=["too far", "no such chat"])
def test_a_mark_on_a_message_still_in_the_outbox_goes_once_it_arrived(proj, run, rule, shared, known):
    """The other way to be ahead: the message has its number, but the relay could not take it yet."""
    tid = _chat(proj, run, n=1)
    if known:
        _state_row(rule, tid)
    rule.down = True
    _to_phones(run, tid, "The logo is ready")
    n = _mark_all(proj, tid)
    assert chatstate.sync(proj, now=10.0) == []
    tries = len(rule.tries)
    assert chatstate.sync(proj, now=11.0) == [] and len(rule.tries) == tries  # nothing changed
    rule.down = False
    relay.resend_outbox(proj)
    assert rule.last_of(tid) >= n
    assert chatstate.sync(proj, now=12.0) == [tid] and rule.mark(tid) == n


def test_a_group_chat_this_workspace_is_not_in_does_not_hold_up_the_others(proj, run, conn, shared):  # noqa: F811
    first, second = sorted([_chat(proj, run), _chat(proj, run)])

    def left(m, q, b):
        body = json.loads(b)
        if body["ticket"]["id"] == first:
            return 403, {"error": "not_allowed", "message": "You are not in this chat."}
        return 201, {"id": body["id"]}

    conn.routes.insert(0, ("POST", "/v1/messages", left))
    for tid in (first, second):
        _mark_all(proj, tid)
    assert chatstate.sync(proj, now=10.0) == [second]


def test_unknown_chats_count_toward_the_sends_of_one_pull(proj, run, conn, shared, monkeypatch):  # noqa: F811
    monkeypatch.setattr(chatstate, "SEND_MAX", 2)
    tids = sorted(_chat(proj, run) for _ in range(3))
    calls = []

    def unknown(m, q, b):
        calls.append(json.loads(b)["ticket"]["id"])
        return 404, {"error": "not_found", "message": "No such chat."}

    conn.routes.insert(0, ("POST", "/v1/messages", unknown))
    for tid in tids:
        ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=10.0) == [] and calls == tids[:2]
    assert chatstate.sync(proj, now=11.0) == [] and calls == tids


def test_read_on_the_phone_clears_unread_on_the_dashboard_and_is_not_sent_back(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run, n=3)
    assert _unread(proj, tid) == 3
    conn.inbox.append(_phone_read(tid, 2))
    out = relay.inbox(proj)
    assert out == []  # a state is never a message in the inbox list
    assert _unread(proj, tid) == 1
    assert ticketchats.reads(proj, chatstate.PHONE_READER)[tid]["lines"] == 2
    assert chatstate.sync(proj) == []  # read on the phone: the phones know it already
    assert _reads(conn) == []


def test_a_further_dashboard_mark_still_goes_after_an_older_phone_mark(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run, n=3)
    ticketchats.mark_read(proj, tid, chatstate.READER)  # 3 read here, not sent yet
    conn.inbox.append(_phone_read(tid, 1))
    relay.inbox(proj)  # the pull sends the dashboard's 3 too
    assert [m["state"]["read_up_to"] for m in _reads(conn)] == [3]


def test_a_relay_with_v2_actions_listed_is_told_state_only(proj, run, conn):  # noqa: F811
    patched = []

    def patch(m, q, b):
        patched.append(json.loads(b))
        return 200, conn.me

    conn.routes.insert(0, ("PATCH", "/v1/me", patch))
    conn.me["msg"] = {"versions": [1, 2], "actions": ["message"]}
    chatstate._path(proj).unlink(missing_ok=True)
    chatstate.sync(proj, now=100.0)
    assert patched == [{"msg": chatstate.READS}]


def test_a_phone_mark_never_moves_back_or_past_the_last_line(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run, n=2)
    conn.inbox.append(_phone_read(tid, 99, "m_phoneread0000001"))
    relay.inbox(proj)
    assert ticketchats.reads(proj, chatstate.READER)[tid]["lines"] == 2 and _unread(proj, tid) == 0
    conn.inbox.append(_phone_read(tid, 1, "m_phoneread0000002"))
    relay.inbox(proj)
    assert ticketchats.reads(proj, chatstate.READER)[tid]["lines"] == 2


@pytest.mark.parametrize(
    "change",
    [
        {"from": "ph_stranger001"},  # not a phone of this workspace
        {"chat": "c_" + "0" * 16},  # the chat id does not belong to the ticket
        {"ticket": {"id": "t_nosuch1", "key": "X-9", "owner": WS}},
        {"ticket": {"id": "TID", "key": "X-1", "owner": "ws_other00001"}},  # another workspace's ticket
        {"state": {"reader": "human:x", "read_up_to": "all", "at": "2026-11-30T10:00:00Z"}},
        {
            "subtype": "item",
            "state": {"of": "m_" + "a" * 16, "value": "expired", "at": "2026-11-30T10:00:00Z"},
        },
    ],
)
def test_what_is_not_a_read_mark_of_ours_changes_nothing(proj, run, conn, shared, change):  # noqa: F811
    tid = _chat(proj, run, n=2)
    m = _phone_read(tid, 2)
    if "ticket" in change and change["ticket"]["id"] == "TID":
        change = {"ticket": {**change["ticket"], "id": tid}}
    m.update(change)
    conn.inbox.append(m)
    assert relay.inbox(proj) == []
    assert _unread(proj, tid) == 2
    assert m["id"] in relay.seen(proj)  # handled once, never shown again


def test_a_relay_that_knows_v2_hears_once_that_this_workspace_reads_state(proj, run, conn):  # noqa: F811
    patched = []

    def patch(m, q, b):
        patched.append(json.loads(b))
        conn.me["msg"] = patched[-1]["msg"]
        return 200, conn.me

    conn.routes.insert(0, ("PATCH", "/v1/me", patch))
    conn.me["msg"] = {"versions": [1], "actions": ["message", "files", "request"]}
    chatstate._path(proj).unlink(missing_ok=True)  # the connect looked already
    chatstate.sync(proj, now=100.0)
    assert patched == [{"msg": {"versions": [1, 2], "actions": ["open_chat", "make_ticket", "start_ticket"]}}]
    chatstate.sync(proj, now=100.0 + chatstate.CAPS_EVERY + 1)
    assert len(patched) == 1  # it says so already


def test_a_workspace_with_no_phone_still_says_what_it_reads(proj, run, conn, monkeypatch):  # noqa: F811
    """ORCH-3076: the relay was told only after the phone check, so a workspace with no phone got another
    workspace's orch.msg/2 command in the old format without its envelope, and refused it."""
    patched = []

    def patch(m, q, b):
        patched.append(json.loads(b))
        conn.me["msg"] = patched[-1]["msg"]
        return 200, conn.me

    conn.routes.insert(0, ("PATCH", "/v1/me", patch))
    conn.me["msg"] = {"versions": [1], "actions": []}
    conn.snapshot["workspaces"]["phones"] = []
    assert run("relay", "refresh")[0] == 0
    assert relay.no_phone(proj)
    tid = _chat(proj, run, n=2)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    chatstate._path(proj).unlink(missing_ok=True)
    patched.clear()
    assert chatstate.sync(proj, now=100.0) == []  # no phone: no read mark goes out
    assert patched == [{"msg": chatstate.READS}] and _reads(conn) == []
    chatstate.sync(proj, now=200.0)
    assert len(patched) == 1  # once, then every CAPS_EVERY seconds at most


def test_an_older_relay_is_not_asked(proj, run, conn):  # noqa: F811
    patched = []
    conn.routes.insert(0, ("PATCH", "/v1/me", lambda m, q, b: patched.append(b) or (200, conn.me)))
    conn.me.pop("msg", None)
    chatstate._path(proj).unlink(missing_ok=True)
    chatstate.sync(proj, now=100.0)
    assert patched == []


def test_chat_id_is_fixed_per_workspace_and_ticket():
    a = chatstate.chat_id(WS, "t_abc123")
    assert a == chatstate.chat_id(WS, "t_abc123") and a.startswith("c_") and len(a) == 18
    assert a != chatstate.chat_id(WS, "t_abc124") and a != chatstate.chat_id("ws_other00001", "t_abc123")


# ---- answered both ways (c1): a phone's answer shows here, the workspace's answer closes the phone card


def test_an_answer_on_the_phone_is_answered_on_the_phone_here(proj, run, conn):  # noqa: F811
    tid = _new_ticket(run)
    _ask(run, tid)
    qmid = next(m["id"] for m in conn.sent if m["type"] == "question")
    body = {"question_id": "q1", "answer": "CSV", "answered_by": "human:" + PHONE}
    conn.inbox.append(msg("m_phoneanswer00001", "answer", body, frm=PHONE, reply_to=qmid, ticket=tid))
    relay.inbox(proj)
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "CSV" and q["via"] == "phone"
    relay.sync_closed(proj)
    assert _closed(conn) == []  # the relay knows already: no second close


def test_an_answer_in_the_workspace_closes_the_phone_card(proj, run, conn):  # noqa: F811
    tid = _new_ticket(run)
    _ask(run, tid)
    code, out, err = run("answer", tid, "q1", "CSV", "--by", "human:me")
    assert code == 0, out + err
    relay.sync_closed(proj)
    [closed] = _closed(conn)
    assert closed["body"]["taken_back"]["reason"].startswith("Answered in")


def test_a_mark_past_what_the_relay_has_is_skipped_and_the_next_ticket_still_goes(proj, run, conn, shared):  # noqa: F811
    # ORCH-4703: the relay got fewer lines of a chat than were read here. Its refusal was tried again every
    # hour and held the read marks of every ticket after it.
    first, second = sorted([_chat(proj, run), _chat(proj, run)])
    calls = []

    def short(m, q, b):
        body = json.loads(b)
        calls.append(body["ticket"]["id"])
        if body["ticket"]["id"] == first:
            return 422, {"error": "invalid", "message": "This chat has no line that far yet."}
        conn.sent.append(body)
        return 201, {"id": body["id"]}

    conn.routes.insert(0, ("POST", "/v1/messages", short))
    for tid in (first, second):
        ticketchats.mark_read(proj, tid, chatstate.READER)
    assert chatstate.sync(proj, now=10.0) == [second]
    assert chatstate.sync(proj, now=11.0) == []
    assert calls == [first, second]
