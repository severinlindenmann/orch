"""ORCH-4701, one conversation per ticket: a chat line and the helper's input that carries it have one id, so a
view that reads both shows the message once; a message sent only to the helper never enters the ticket file."""

import json

from orch import chat, runs, tickets

ME = "human:pat"


def test_a_ticket_chat_message_and_its_input_have_one_id(proj, run, new_ticket):
    tid = new_ticket("Newsletter")
    r = chat.say_ticket(proj, tid, "Start with story 1", ME)
    [line] = [h for h in tickets.load(proj, tid)["history"] if h.get("chat_message") is True]
    assert line["id"] == r["id"]
    assert [i["id"] for i in runs.human_sent(proj, tid)] == [chat.input_id(r["id"])]


def test_a_message_only_for_the_helper_stays_out_of_the_ticket_file(proj, run, new_ticket):
    """The ticket file goes to sync, saved copies, exports and shared chats: the words must not be in it."""
    tid = new_ticket("Newsletter")
    code, out, err = run("run", "send", tid, "Only for my helper", "--by", ME, "--json")
    assert code == 0, err
    assert [(i["id"], i["text"]) for i in runs.human_sent(proj, tid)] == [
        (json.loads(out)["id"], "Only for my helper")
    ]
    kept = [p for p in (proj / ".orch").rglob("*") if p.is_file() and b"Only for my helper" in p.read_bytes()]
    assert kept and all("run" in p.relative_to(proj / ".orch").parts for p in kept), kept
