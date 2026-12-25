"""ORCH-4718 (owner, 22 Dec 2026): what is written in a chat or a question is saved with no password check, so
a publish link, a token or a password never stops a person or a helper. Ticket texts, evidence and files keep
the check, and what leaves for the phones shows a password as [hidden]. Secret-looking values are built at run
time."""

import json

import pytest
from fakes import WS
from test_ticket_view import APP_TOKEN, PHONE, PUB, _shared

from orch import (
    chat,
    chatlist,
    chatpick,
    keystore,
    net,
    onesend,
    phone_results,
    phone_view,
    relay,
    runcard,
    tickets,
)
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


# ---- ORCH-4804: what is cut is hidden first, so no later check misses half a key

SAVED = "Blue" + "Harbour" + "77kite"  # no label and no known shape: only the key store knows it


@pytest.fixture
def saved_key(proj):
    keystore.add(proj, "planted", "token", SAVED)
    return SAVED


def _across(n, before=""):
    """A text whose saved key starts six characters before place n."""
    pad = n - 6 - len(before)
    return before + ("a " * pad)[: pad - 1] + " " + SAVED + " end"


def _history(proj, tid):
    return json.dumps(tickets.load(proj, tid)["history"], ensure_ascii=False)


def test_cut_hidden_keeps_a_short_text_and_hides_before_the_cut(proj, saved_key, monkeypatch):
    assert phone_results.cut_hidden(proj, f"use {SAVED}", 200) == f"use {SAVED}"
    assert phone_results.cut_hidden(proj, "ab ½ " * 50, 200) == ("ab ½ " * 50)[:200]
    for n in (200, 2000):
        out = phone_results.cut_hidden(proj, _across(n), n)
        assert len(out) <= n and SAVED[:4] not in out and out.startswith("a a")
    assert TOKEN[:8] not in phone_results.cut_hidden(proj, "a " * 95 + TOKEN + " end", 200)
    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    assert phone_results.cut_hidden(proj, _across(200), 200) == phone_results.CUT


def test_a_change_request_in_the_history_never_holds_half_a_key(proj, run, new_ticket, saved_key):
    tid = new_ticket("Q3")
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by=tickets.SYSTEM)
    note = _across(200)
    tickets.ask_for_changes(proj, tid, note, ME)
    t = tickets.load(proj, tid)
    assert t["checklist"][-1]["text"] == note  # the words themselves stay as written
    assert SAVED[:4] not in _history(proj, tid) and "Asked for changes: a a" in _history(proj, tid)


@pytest.mark.parametrize("how", ["chat", "computer", "once", "allowed"])
def test_a_command_in_the_history_never_holds_half_a_key(proj, new_ticket, saved_key, monkeypatch, how):
    from orch import chatrun, localrun, runonce, runs, runs_live

    monkeypatch.setattr(runs_live, "send", lambda *a, **k: None)
    monkeypatch.setattr(runs, "pending_add", lambda *a, **k: None)
    tid = new_ticket("Q3")
    rec = {"id": "j", "by": ME, "command": _across(200, "echo "), "state": "done", "exit": 0}
    if how == "chat":
        chatrun._tell(proj, tid, rec, "ok", "exit 0")
    elif how == "computer":
        localrun._tell(proj, tid, rec, proj)
    else:
        runonce.ended(proj, tid, {**rec, "kind": how}, "exit 0", [])
    assert "echo a a" in _history(proj, tid) and SAVED[:4] not in _history(proj, tid)


def test_a_quote_on_a_question_never_holds_half_a_key(proj, saved_key):
    from orch import cardcontext

    words = _across(cardcontext.WORDS_MAX - 3)
    assert SAVED[:4] not in cardcontext._cut(proj, words)
    assert cardcontext._cut(proj, f"use {SAVED}") == f"use {SAVED}"


def test_the_card_for_another_workspace_hides_a_saved_key_before_the_cut(proj, run, new_ticket, saved_key):
    from orch import chat_groups

    tid = new_ticket("Q3")
    words = "a " + "documentation " * 35 + SAVED  # the key starts at place 492 of 500
    code, out, err = run("ask", tid, words, "--by", ME)
    assert code == 0, out + err
    tickets.apply_op(
        proj, tid, lambda t: t["checklist"].append({"id": "c1", "text": _across(200), "done": False,
                                                    "evidence": []}), by=tickets.SYSTEM)  # fmt: skip
    card = chat_groups.card_of_ticket(proj, tid)
    assert card["question"]["text"].startswith("a doc") and card["checklist"][0]["text"].startswith("a a")
    assert SAVED[:4] not in json.dumps(card)


def test_a_group_message_in_the_history_never_holds_half_a_key(proj, saved_key):
    from orch import chat_groups

    assert SAVED[:4] not in chat_groups._group_text(proj, _across(1993))


def test_the_question_on_the_persons_other_phone_never_holds_half_a_key(proj, conn, saved_key):
    chat._copy_to_phones(proj, [PHONE], "Done", _across(200), {"body": {}}, None)
    sent = conn.sent[-1]["body"]["text"]
    assert sent.startswith('You asked: "a a') and SAVED[:4] not in sent


def test_words_from_outside_in_a_request_never_hold_half_a_key(proj, new_ticket, saved_key):
    tid = new_ticket("Q3")
    m = {"id": "m_halfkey000000001", "body": {"text": _across(300)}}
    relay._ask_request(proj, tid, "Reports", m, "agent:relay")
    raw = tickets.ticket_path(proj, tid).read_text("utf-8")
    assert "New request from Reports" in raw and SAVED[:4] not in raw
    (kept,) = tickets.artifacts_dir(proj, tid).glob("message-*.txt")  # the whole message (ORCH-5278)
    assert SAVED[:4] not in kept.read_text("utf-8") and "[hidden: planted] end" in kept.read_text("utf-8")


@pytest.mark.parametrize("offered", [False, True])
def test_a_ticket_named_like_its_chat_never_holds_half_a_key(proj, run, saved_key, offered):
    cid = json.loads(run("chat", "say", _across(chatlist.TITLE_MAX), "--by", ME, "--json")[1])["chat"]
    title = next(c for c in chatlist.chats(proj) if c["id"] == cid)["title"] if offered else None
    made = chatlist.make(proj, cid, "ticket", title=title, by=ME)
    assert tickets.load(proj, made["id"])["title"] == "From a chat"
