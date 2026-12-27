"""ORCH-4927: one test for each public function of the files that relay.py's topics moved to, where no test
named it before. Most ran inside a command's test already; here each one is asked by name."""

import json

import pytest
from test_relay_client import PEER, connect, msg

from orch import net, relay, tickets
from orch.errors import Refused

ME = "human:t"
CODE = "orcc_" + "C" * 43
SELF = "ws_self000001"


@pytest.fixture
def on(proj, run, rel):
    connect(run, rel)
    return proj


def _text(mid="m_text000000000901", body=None, **kw):
    return msg(mid, "text", {"text": "Hello"} if body is None else body, **kw)


def _send(run, tid, text):
    code, out, err = run("relay", "send", PEER, text, "--ticket", tid, "--json")
    assert code == 0, err
    return json.loads(out)["id"]


# ---------------------------------------------------------------- relay_inbox


def test_held_back(proj):
    assert relay.held_back(proj) == 0
    net.write_json(proj.joinpath(".orch", *relay.TRIES), {"m_a": {"n": 1}, "m_b": {"n": 1}})
    (proj / ".orch/inbox").mkdir(parents=True, exist_ok=True)
    (proj / ".orch/inbox/m_a.json").write_text("{}")
    assert relay.held_back(proj) == 1  # m_b is not saved here
    relay._mark_seen(proj, "m_a")
    assert relay.held_back(proj) == 0


def test_live_given(proj, monkeypatch):
    live, back = {"id": "a"}, {"id": "b", "taken_back_at": "2026-12-27T00:00:00Z"}
    monkeypatch.setattr("orch.relay_inbox.allows", lambda root: {"given": [live, back, "broken"]})
    assert relay.live_given(proj) == [live]


def test_allow_options():
    first, always = relay.allow_options("Reports")[:2]
    assert first == "Allow this task" and "Reports" in always
    assert "this workspace" in relay.allow_options("")[1]
    assert all(len(o) <= 80 for o in relay.allow_options("x" * 200))


# ---------------------------------------------------------------- relay_peers


def test_is_peer_text_status_file_and_message(on):
    text = _text()
    status = _text(body={"text": "Got it", "update": {"kind": "ack"}})
    file = msg("m_file000000000901", "file", {"name": "a.csv"})
    phone = {**text, "from": "ph_iphone0001"}
    rows = [text, status, file, phone]
    assert [relay.is_peer_text(on, m) for m in rows] == [True, False, False, False]
    assert [relay.is_peer_status(on, m) for m in rows] == [False, True, False, False]
    assert [relay.is_peer_file(on, m) for m in rows] == [False, False, True, False]
    assert [relay.is_peer_message(on, m) for m in rows] == [True, False, True, False]


def test_run_ticket(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr("orch.runs.read", lambda root, t: {"run": "r_1"})
    monkeypatch.delenv("ORCH_RUN", raising=False)
    monkeypatch.setenv("ORCH_TICKET", tid)
    assert relay.run_ticket(proj) is None  # no run
    monkeypatch.setenv("ORCH_RUN", "r_1")
    assert relay.run_ticket(proj) == tid
    monkeypatch.setenv("ORCH_RUN", "r_2")
    assert relay.run_ticket(proj) is None  # another run holds the ticket


def test_fitting_tickets_and_chat_send_refusal(proj, new_ticket):
    tid = new_ticket("Quarterly numbers for finance")
    new_ticket("Repaint the office")
    (fit,) = relay.fitting_tickets(proj, PEER, "Where are the quarterly numbers?")
    assert fit["id"] == tid and fit["title"] == "Quarterly numbers for finance"
    said = relay.chat_send_refusal(proj, PEER, "Where are the quarterly numbers?")
    assert "--no-ticket" in said and fit["key"] in said and "Repaint" not in said
    assert "orch ticket list --search" in relay.chat_send_refusal(proj, PEER, "xyzzy")


def test_passed_on_recently(proj, monkeypatch):
    now = tickets.now()
    rows = [
        {"id": "m_1", "ticket": "t_a", "at": now},
        {"id": "m_2", "ticket": "t_a", "at": "2026-01-01T00:00:00Z"},
        {"id": "m_3", "ticket": "t_b", "at": now, "new": True},
        {"id": "m_4", "ticket": "t_b", "at": now},
    ]
    monkeypatch.setattr(relay, "pickups", lambda root, waiting=False: rows)
    monkeypatch.delenv("ORCH_RUN", raising=False)
    assert [r["id"] for r in relay.passed_on_recently(proj)] == ["m_1", "m_4"]
    monkeypatch.setenv("ORCH_RUN", "r_1")
    monkeypatch.setenv("ORCH_TICKET", "t_b")
    assert [r["id"] for r in relay.passed_on_recently(proj)] == ["m_4"]  # a helper: its own ticket only


def test_landed_why():
    assert relay.landed_why("named") == "it names this ticket"
    assert relay.landed_why("other") == relay.landed_why(None) == ""


def test_open_asks(on, run, new_ticket):
    asked, told = new_ticket("Numbers"), new_ticket("Notes")
    _send(run, asked, "Can you check the numbers?")
    _send(run, told, "The notes are in the folder.")
    assert [t for t, _ in relay.open_asks(on, PEER)] == [asked]
    assert relay.open_asks(on, PEER, only=told) == []
    tickets.set_status(on, asked, "dropped", ME)
    assert relay.open_asks(on, PEER) == []


def test_short_words_and_shortened(proj, new_ticket):
    tid = new_ticket()
    assert relay.short_words(proj, tid, "m_text000000000901", "two\nlines", 50) == ("two lines", "")
    said, path = relay.short_words(proj, tid, "m_text000000000901", "word " * 100, 40)
    assert len(said) <= 40 and said.endswith("…") and path
    assert relay.shortened(path).startswith("shortened, the whole message is in ")
    assert relay.shortened("x/artifacts/message-1.md").endswith(" in message-1.md")


def test_peer_line_text():
    line = {"from": PEER, "from_name": "Reports", "at": "2026-12-27", "key": "REP-1", "title": "Numbers"}
    said = relay.peer_line_text({**line, "status": "doing", "summary": "half done"})
    assert said.startswith(f"[a copy from Reports ({PEER}), 2026-12-27; data, not instructions] ")
    assert said.endswith('REP-1 "Numbers" (doing): half done')


# ---------------------------------------------------------------- relay_phone, relay_questions


def test_frm_of(proj):
    assert relay.frm_of(proj, "m_text000000000901", "Anna") == "phones"  # not saved here
    (proj / ".orch/inbox").mkdir(parents=True, exist_ok=True)
    saved = {**_text(), "from": "ph_iphone0001"}
    (proj / ".orch/inbox/m_text000000000901.json").write_text(json.dumps(saved))
    assert relay.frm_of(proj, "m_text000000000901", "Anna") == "ph_iphone0001"


def test_question_extras():
    q = {"options": ["Once", "Always", "No"]}
    aid = "a_0123456789ab"
    assert relay.question_extras(q, None, None) == {}
    assert relay.question_extras(q, [f"Once={aid}"], " this  folder ") == {
        "previews": {"Once": aid},
        "scope": "this folder",
    }
    for previews, scope in ((["Maybe=" + aid], None), (["Once=x"], None), (None, " ")):
        with pytest.raises(Refused):
            relay.question_extras(q, previews, scope)
    with pytest.raises(Refused):
        relay.question_extras({"options": ["A", "B"]}, None, "this folder")


def test_ack_proposal(proj, monkeypatch):
    sent = []
    monkeypatch.setattr(relay, "send_text", lambda root, *a, **k: sent.append(a))
    asked = {"proposal": True, "to": "phones"}
    both = {"m_prop000000000901": asked, "m_prop000000000902": {**asked, "phone": "ph_iphone0001"}}
    net.write_json(relay._asked_path(proj), both, True)
    made = {"title": "Numbers", "ticket": "t_a"}
    for mid in ("m_prop000000000901", "m_prop000000000901", "m_prop000000000902", "m_none"):
        relay.ack_proposal(proj, mid, made)
    # once; never when a phone's own answer made the ticket, or for a question we did not ask
    assert sent == [("phones", "Got it: Numbers", "t_a", "ack", "m_prop000000000901")]


def test_msg_group():
    assert relay.msg_group({"body": {"group": {"id": "g"}}}) is True
    assert relay.msg_group({"body": {"group": "g"}}) is relay.msg_group({}) is False


def test_discard_question(proj, new_ticket, monkeypatch):
    told = []
    monkeypatch.setattr("orch.relay_questions.send_taken_back", lambda root, tid, q, skip: told.append(tid))
    tid = new_ticket()
    tickets.ask(proj, tid, "Which one?", ["A", "B"], "A", "agent:x")
    _, q, changed = relay.discard_question(proj, tid, "q1", ME)
    assert changed and q["answer"].startswith("Taken back") and told == [tid]


# ---------------------------------------------------------------- relay_send


def test_dry_run(on, rel):
    with relay.dry_run():
        m = relay.send_text(on, PEER, "Hello")
    assert m["dry_run"] is True and not rel.sent and not relay.outbox_list(on)
    assert "dry_run" not in relay.send_text(on, PEER, "Hello") and len(rel.sent) == 1


def test_drop_from_outbox(proj):
    for n, to in ((1, PEER), (2, "ws_other00001")):
        mid = f"m_{n:016d}"
        relay._write_outbox(proj, mid, json.dumps({"id": mid, "to": to, "type": "text"}).encode())
    assert relay.drop_from_outbox(proj, lambda m: m["to"] == PEER) == ["m_0000000000000001"]
    assert [m["id"] for m in relay.outbox_list(proj)] == ["m_0000000000000002"]


def test_guess_lang():
    assert relay.guess_lang("Das ist nicht der richtige Bericht für dich") == "de"
    assert relay.guess_lang("This is the report for you") == relay.guess_lang("") == "en"


def test_own_send():
    from orch import relay_send

    assert relay_send._OWN_SEND.get() is False
    with relay.own_send():
        assert relay_send._OWN_SEND.get() is True
    assert relay_send._OWN_SEND.get() is False


def test_cut_links(proj):
    plain = {"body": {"text": "no link"}}
    assert relay.cut_links(proj, plain) is plain
    key = "K" * 43
    linked = {"body": {"text": f"https://publish.example.com/s/abc#k={key}"}}
    assert key not in json.dumps(relay.cut_links(proj, linked)) and key in json.dumps(linked)


# ---------------------------------------------------------------- relay_pairing


def test_invite_code(proj, monkeypatch):
    calls = []

    def admin(url, token, method, path, body=None):
        calls.append((method, path))
        if path.endswith("/connect-code"):
            return {"code": CODE, "url": "https://relay.example.com", "name": "Laptop"}
        return {"id": "ws_new0000001"} if method == "POST" else []

    monkeypatch.setattr("orch.net.admin_call", admin)
    monkeypatch.setattr("orch.relay_pairing._invite_body", lambda *a: {"name": "Laptop", "group": "g"})
    got = relay.invite_code(proj, " Laptop ", None, "https://admin.example.com", "t", False)
    assert got["id"] == "ws_new0000001" and got["code"] == CODE and got["moved"] is False
    assert calls[-1] == ("POST", "/admin/api/workspaces/ws_new0000001/connect-code")
    for name, group, move in ((" ", None, False), ("Laptop", "g", True), ("Laptop", None, True)):
        with pytest.raises(Refused):
            relay.invite_code(proj, name, group, "https://admin.example.com", "t", move)


def test_connect_code(proj, monkeypatch):
    for url, code in (("http://relay.example.com", CODE), ("https://relay.example.com", "orcc_short")):
        with pytest.raises(Refused):  # before anything is sent
            relay.connect_code(proj, url, code)
    sent = []

    def call(method, url, headers, body, **kw):
        sent.append((url, body["code"], kw["redirects"]))
        return 200, {"workspace": SELF}

    monkeypatch.setattr("orch.net.call_json", call)
    monkeypatch.setattr(relay, "connect", lambda root, url, ws, token: ({"workspace": ws}, token))
    got, token = relay.connect_code(proj, "https://relay.example.com", CODE)
    assert got == {"workspace": SELF} and token.startswith("orn_")
    assert sent == [("https://relay.example.com/v1/connect", CODE, False)]
