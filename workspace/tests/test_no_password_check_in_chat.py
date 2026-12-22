"""ORCH-4718 (owner, 22 Dec 2026): what is written in a chat or a question is saved with no password check, so
a publish link, a token or a password never stops a person or a helper. Ticket texts, evidence and files keep
the check, and what leaves for the phones shows a password as [hidden]. Secret-looking values are built at run
time."""

import json

import pytest
from fakes import WS
from test_ticket_view import APP_TOKEN, PHONE, PUB, _shared

from orch import chat, chatlist, chatpick, keystore, net, onesend, phone_view, relay, runcard, tickets
from orch.errors import Refused

TOKEN = "ghp_" + "A1b2C3d4E5" * 3
FOREIGN = "https://pub.example.org/a/crm/?token=apv_" + "Q7w8" * 6
APP = f"{PUB}/a/board/?token={APP_TOKEN}"
WORDS = {"token": f"use {TOKEN}", "password": "password: " + "hunter2" + "Kx9", "link": f"see {FOREIGN}"}
ME = "human:tester"


@pytest.fixture(params=WORDS)
def words(request):
    return WORDS[request.param]


@pytest.fixture
def conn(proj, run, rel):
    """A connected workspace with one paired phone."""
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def _kept(text):
    return tickets.drop_link_keys(text)  # a ticket file never keeps an app link's token (R5.1)


def test_a_question_its_options_and_its_answer_are_saved(proj, run, new_ticket, words):
    tid = new_ticket("Q3 export")
    code, out, err = run(
        "ask", tid, f"Is this right: {words}?", "--option", f"Yes, {words}", "--option", "No",
        "--recommend", "No", "--because", words, "--by", ME,
    )  # fmt: skip
    assert code == 0, out + err
    assert run("answer", tid, "q1", f"Take {words}", "--by", ME)[0] == 0
    q = tickets.load(proj, tid)["questions"][0]
    assert q["options"][0] == _kept(f"Yes, {words}") and q["answer"] == _kept(f"Take {words}")


def test_a_question_that_asks_for_a_password_is_still_refused(run, new_ticket):
    assert run("ask", new_ticket("Q3"), "What is the admin password?", "--by", "agent:helper")[0] != 0


def test_chat_ticket_chat_and_chat_name_are_saved(proj, run, new_ticket, words):
    code, out, err = run("chat", "say", words, "--by", ME, "--json")
    assert code == 0, out + err
    cid = json.loads(out)["chat"]
    assert run("chat", "say", words, "--ticket", new_ticket("Lunch"), "--by", ME)[0] == 0
    chatlist.rename(proj, cid, words, ME)


def test_the_helpers_answers_are_saved(proj, run, new_ticket, monkeypatch, words):
    assert run("chat", "say", "hi", "--by", ME)[0] == 0
    tid = new_ticket("Lunch")
    monkeypatch.setenv("ORCH_RUN", "r_helper0001")
    monkeypatch.setenv("CLAUDECODE", "1")
    chat.reply(proj, words, tickets.general_id(proj))
    chat.reply_ticket(proj, tid, words)
    assert tickets.load(proj, tid)["history"][-1]["text"] == _kept(words)


@pytest.mark.parametrize("make", ["ticket", "epic"])
def test_a_ticket_made_from_such_a_chat_is_made_without_the_password(proj, run, make):
    """The click is never refused; the password stays in the chat."""
    cid = json.loads(run("chat", "say", f"use {TOKEN}", "--by", ME, "--json")[1])["chat"]
    made = chatlist.make(proj, cid, make, by=ME)
    raw = tickets.ticket_path(proj, made["id"]).read_text("utf-8")
    assert TOKEN not in raw and chatlist.LEFT_OUT in raw


def test_a_proposed_ticket_from_such_a_chat_is_made(proj, run, monkeypatch):
    assert run("chat", "say", f"use {TOKEN}", "--by", ME)[0] == 0
    ref = [{"kind": "proposal", "title": "Set up the export"}]
    mid = chat.reply(proj, "Shall I make it a ticket?", tickets.general_id(proj), refs=ref)["id"]
    made = chat.make_ticket(proj, mid, by=ME)
    raw = tickets.ticket_path(proj, made["ticket"]).read_text("utf-8")
    assert TOKEN not in raw and chatlist.LEFT_OUT in raw


# ---- the phones: the message always arrives, a password only as [hidden]


def _reply(proj, run, text):
    assert run("chat", "say", "hi", "--by", ME)[0] == 0
    return chat.reply(proj, text, tickets.general_id(proj))


@pytest.mark.parametrize("stored", [False, True])
def test_a_chat_answer_with_a_password_reaches_the_phone_hidden(proj, run, conn, stored):
    value = TOKEN
    if stored:
        value = "Blue" + "Harbour" + "77kite"
        keystore.add(proj, "planted", "token", value)
    _reply(proj, run, f"The value is {value} for now")
    assert value not in json.dumps(conn.sent)
    last = conn.sent[-1]["body"]["text"]
    assert "[hidden" in last and last.startswith("The value is")
    assert value in chat.read_day(proj, chat.day_key(proj))["messages"][-1]["text"]  # whole on this computer


def test_a_persons_chat_line_with_a_password_reaches_the_phone_hidden(proj, run, conn):
    assert run("chat", "say", f"use {TOKEN} now", "--by", ME)[0] == 0
    assert conn.sent and TOKEN not in json.dumps(conn.sent)
    assert phone_view.HIDDEN in conn.sent[-1]["body"]["text"]


def test_an_own_app_link_reaches_the_persons_phones_whole_only_with_fan_out(proj, run, conn, monkeypatch):
    _shared(proj)
    text = f"Board: {APP}"
    to, wire = relay.chat_wire(proj, "phones", text)
    assert to == "phones" and APP_TOKEN not in wire  # subscribers read a send to all `phones`
    monkeypatch.setattr(onesend, "serves", lambda root, what=onesend.FANOUT: True)
    assert relay.chat_wire(proj, "phones", text) == (PHONE, text)
    assert TOKEN not in relay.chat_wire(proj, "phones", f"{text} {TOKEN}")[1]
    assert relay.chat_wire(proj, "phones", "all good") == ("phones", "all good")


def test_other_doors_keep_the_check(proj, run, new_ticket, conn):
    tid = new_ticket("Q3")
    n = len(conn.sent)
    for args in (
        ("log", tid, TOKEN),
        ("ticket", "summary", tid, TOKEN),
        ("relay", "send", "ws_reports001", TOKEN),
    ):
        assert run(*args)[0] != 0, args
    assert len(conn.sent) == n
    with pytest.raises(Refused):
        relay.send_text(proj, PHONE, TOKEN)
    assert net.secrets_dir(proj).is_dir()


def test_a_question_with_passwords_reaches_the_phone_and_its_pick_is_read_back(proj, run, new_ticket, conn):
    tid = new_ticket("Q3")
    a, b = TOKEN, TOKEN[::-1].replace("_phg", "") + "x"
    b = "ghp_" + b
    code, out, err = run(
        "ask", tid, f"Which key: {a}?", "--option", f"use {a}", "--option", f"use {b}",
        "--recommend", f"use {b}",
        "--because", f"{b} is newer", "--phone", "--by", ME,
    )  # fmt: skip
    assert code == 0, out + err
    msg = next(m for m in conn.sent if m["type"] == "question")
    raw = json.dumps(conn.sent)
    assert a not in raw and b not in raw
    shown = msg["body"]["options"]
    assert len(set(shown)) == 2 and msg["body"]["recommended"] == shown[1]
    asked = net.read_json(relay._asked_path(proj), {})[msg["id"]]
    assert relay._real_option(proj, asked, shown[1]) == f"use {b}"
    assert relay._real_option(proj, asked, "my own words") == "my own words"
    v2 = {"id": "m", "from": PHONE, "reply_to": msg["id"]}
    pick = onesend._as_v1_answer(proj, {**v2, "answer": {"option": onesend.option_ids(shown)[0]}})
    assert relay._real_option(proj, asked, pick["body"]["answer"]) == f"use {a}"


def test_a_plain_question_goes_to_the_phone_as_before(proj, run, new_ticket, conn):
    tid = new_ticket("Q3")
    assert run("ask", tid, "Which?", "--option", "a", "--option", "b", "--phone", "--by", ME)[0] == 0
    msg = next(m for m in conn.sent if m["type"] == "question")
    assert msg["to"] == "phones" and msg["body"]["options"] == ["a", "b"]
    assert "options" not in net.read_json(relay._asked_path(proj), {})[msg["id"]]


def test_a_mention_is_hidden_before_it_is_cut(proj, run, conn, monkeypatch):
    """A key across the 2000 character cut never leaves as its first half."""
    monkeypatch.setattr(chatpick, "_phones_of", lambda doc, pid: [PHONE])
    head = "Ann mentioned you in Chat: "
    text = "a " * ((1990 - len(head)) // 2) + TOKEN
    assert chatpick._tell(proj, "p1", "Ann", text, "m_1")
    sent = conn.sent[-1]["body"]["text"]
    assert len(sent) <= 2000 and TOKEN[:8] not in sent


def test_a_ticket_title_is_checked_before_it_is_cut(proj, run):
    cid = json.loads(run("chat", "say", "hi", "--by", ME, "--json")[1])["chat"]
    made = chatlist.make(proj, cid, "ticket", title="a " * 95 + TOKEN, by=ME)
    assert tickets.load(proj, made["id"])["title"] == "From a chat"


def test_the_run_card_log_never_holds_a_password(proj):
    runcard._log(proj, {"argv": ["echo", TOKEN]})
    runcard._log(proj, {"argv": ["echo", "hi"]})
    rows = [json.loads(x) for x in (proj / ".orch/logs/card-runs.jsonl").read_text().splitlines()]
    assert TOKEN not in json.dumps(rows[0]) and rows[1]["argv"] == ["echo", "hi"]
