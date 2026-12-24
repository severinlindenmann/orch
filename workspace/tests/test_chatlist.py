"""Chats (ORCH-4585): the one Chat record split into chats, the list and what the person does to a chat."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from orch import chat, chatlist, relay, runs, spaces, tickets
from orch.errors import Refused

ME = "human:marco"


def _say(run, text, *extra):
    code, out, err = run("chat", "say", "--by", ME, "--json", *extra, "--", text)
    assert code == 0, err
    return json.loads(out)


def _answer(proj, text, reply_to=None, follow=None, mid=None):
    mid = mid or chat.relay.new_id()
    return chat.record(proj, mid, "helper", "helper", text, reply_to=reply_to, follow=follow)


def test_group_keeps_named_chats_and_splits_old_ones_at_new_conversation():
    msgs = [
        {"id": "m_1", "by": "you", "text": "a"},
        {"id": "m_2", "by": "helper", "text": "b"},
        {"id": "m_3", "by": "you", "text": "c", "convo_start": True},
        {"id": "m_4", "by": "you", "text": "back", "chat": "m_1"},  # resumed: it never splits the old chat
        {"id": "m_5", "by": "helper", "text": "d"},
    ]
    assert [m["chat"] for m in chatlist.group(msgs)] == ["m_1", "m_1", "m_3", "m_1", "m_3"]


def test_new_chat_answers_and_list(proj, run):
    first = _say(run, "When is the newsletter due?", "--new")
    assert first["chat"] == first["id"]
    a = _answer(proj, "On Tuesday.", reply_to=first["id"], follow=["Who checks it?", " ", "x" * 200])
    assert a["chat"] == first["id"] and a["follow"] == ["Who checks it?", "x" * 120]
    second = _say(run, "Plan the website relaunch", "--new")
    assert second["chat"] == second["id"] != first["id"]
    rows = chatlist.chats(proj)
    assert [r["title"] for r in rows] == ["Plan the website relaunch", "When is the newsletter due?"]
    assert rows[1]["unread"] is True and rows[0]["unread"] is False
    status = chat.status(proj)
    assert [c["id"] for c in status["chats"]] == [second["id"], first["id"]]


def test_an_answer_without_reply_to_goes_where_the_person_wrote_last(proj, run):
    one = _say(run, "first", "--new")
    two = _say(run, "second", "--new")
    _say(run, "back to the first", "--chat", one["id"])
    assert _answer(proj, "ok")["chat"] == one["id"]
    assert chatlist.chats(proj)[0]["id"] == one["id"]  # the chat you write in moves to the top
    assert two["chat"] in [c["id"] for c in chatlist.chats(proj)]


def test_going_back_to_an_older_chat_tells_the_helper_its_last_lines(proj, run):
    one = _say(run, "Price list for the partners", "--new")
    _answer(proj, "The list has 12 items.", reply_to=one["id"])
    _say(run, "Something else", "--new")
    _say(run, "Add one more item", "--chat", one["id"])
    gid = tickets.general_id(proj)
    told = runs.human_waiting(proj, gid)[-1]["text"]
    assert 'earlier chat, "Price list for the partners"' in told
    assert "You: The list has 12 items." in told and told.endswith("Add one more item")
    history = [h.get("text") for h in tickets.load(proj, gid)["history"]]
    assert history[-1] == "Add one more item"  # the context is the helper's alone, not the person's words


def test_a_send_with_its_own_id_is_kept_once(proj, run):
    mid = "m_" + "a" * 16
    _say(run, "hello", "--new", "--id", mid)
    again = _say(run, "hello", "--new", "--id", mid)
    assert again["id"] == mid
    assert [m["id"] for m in chat.read_day(proj, chat.day_key(proj))["messages"]].count(mid) == 1
    code, _, err = run("chat", "say", "--by", ME, "--id", "nope", "--", "x")
    assert code == 2 and "not valid" in err


def test_rename_pin_delete_and_undo(proj, run):
    one = _say(run, "first", "--new")["chat"]
    assert run("chat", "name", one, "Price list", "--by", ME)[0] == 0
    assert run("chat", "pin", one, "--by", ME)[0] == 0
    row = chatlist.chats(proj)[0]
    assert (row["title"], row["named"], row["pinned"]) == ("Price list", True, True)
    assert run("chat", "name", one, "", "--by", ME)[0] == 0
    assert chatlist.chats(proj)[0]["title"] == "first"
    assert run("chat", "delete", one, "--by", ME)[0] == 0
    assert chatlist.chats(proj) == []
    with pytest.raises(Refused):
        chatlist.messages(proj, one)
    assert run("chat", "delete", one, "--undo", "--by", ME)[0] == 0
    assert [c["id"] for c in chatlist.chats(proj)] == [one]
    assert run("chat", "pin", "m_nothere", "--by", ME)[0] == 2


def test_seen_clears_unread(proj, run):
    one = _say(run, "q", "--new")
    _answer(proj, "a", reply_to=one["id"])
    assert chatlist.chats(proj)[0]["unread"] is True
    chatlist.seen(proj, one["chat"], ME)
    assert chatlist.chats(proj)[0]["unread"] is False


def test_good_not_good_on_answers_only(proj, run):
    one = _say(run, "q", "--new")
    a = _answer(proj, "a", reply_to=one["id"])
    assert run("chat", "rate", a["id"], "good", "--by", ME)[0] == 0
    assert chatlist.messages(proj, one["chat"])["messages"][-1]["feedback"] == "good"
    assert run("chat", "rate", a["id"], "none", "--by", ME)[0] == 0
    assert "feedback" not in chatlist.messages(proj, one["chat"])["messages"][-1]
    assert run("chat", "rate", one["id"], "bad", "--by", ME)[0] == 2


def test_try_again_asks_the_helper_and_marks_the_new_version(proj, run):
    one = _say(run, "Tuesday or Thursday?", "--new")
    a = _answer(proj, "Tuesday.", reply_to=one["id"])
    assert run("chat", "again", a["id"], "--by", ME)[0] == 0
    told = runs.human_waiting(proj, tickets.general_id(proj))[-1]["text"]
    assert "try again" in told and f"--reply-to {one['id']}" in told
    assert "again_of" not in _answer(proj, "Looking at the numbers now.")  # a side note is not the second try
    b = _answer(proj, "Thursday: 61 of 100 against 48.", reply_to=one["id"])
    assert b["again_of"] == a["id"] and b["chat"] == one["chat"]
    assert "again_of" not in _answer(proj, "and one more line", reply_to=one["id"])  # once


def test_only_a_person_changes_chats(proj, run, monkeypatch):
    one = _say(run, "q", "--new")["chat"]
    monkeypatch.setenv("CLAUDECODE", "1")
    assert run("chat", "pin", one)[0] == 2
    assert run("chat", "make", one)[0] == 2


def test_card_is_filled_from_the_chat_or_the_helpers_proposal(proj, run):
    one = _say(run, "The contact form fails on the pricing page", "--new")
    card = chatlist.proposal(proj, one["chat"])
    assert card["title"] == "The contact form fails on the pricing page" and card["from_helper"] is False
    chat.record(
        proj,
        chat.relay.new_id(),
        "helper",
        "helper",
        "Ready. Shall I make this a ticket?",
        refs=[{"kind": "proposal", "title": "Fix the contact form"}],
    )
    card = chatlist.proposal(proj, one["chat"])
    assert card["title"] == "Fix the contact form" and card["from_helper"] is True


def test_make_a_ticket_from_a_chat_once_and_undo(proj, run):
    one = _say(run, "The contact form fails", "--new")
    _answer(proj, "The address no longer exists.", reply_to=one["id"])
    code, out, err = run("chat", "make", one["chat"], "--title", "Fix the contact form", "--by", ME, "--json")
    assert code == 0, err
    made = json.loads(out)
    t = tickets.load(proj, made["id"])
    assert t["title"] == "Fix the contact form" and "You: The contact form fails" in t["note"]
    texts = [h.get("text") for h in t["history"]]
    assert "The address no longer exists." in texts
    again = chatlist.make(proj, one["chat"], by=ME)
    assert again["id"] == made["id"] and again["again"] is True
    assert chatlist.chats(proj)[0]["made"]["key"] == t["key"]
    chatlist.unmake(proj, one["chat"], ME)
    assert tickets.load(proj, made["id"])["status"] == "dropped"
    assert chatlist.chats(proj)[0]["made"] is None


def test_make_a_space_and_an_epic(proj, run):
    one = _say(run, "Plan the website relaunch", "--new")["chat"]
    made = chatlist.make(proj, one, "space", by=ME)
    sp = spaces.load(proj, made["space"])
    assert sp["name"] == "Plan the website relaunch"
    assert tickets.load(proj, made["id"]).get("space") == made["space"]
    two = _say(run, "Move the shop", "--new")["chat"]
    epic = chatlist.make(proj, two, "epic", steps=["Pick a host", "Move the data"], by=ME)
    assert tickets.load(proj, epic["id"]).get("epic") is True
    kids = [tickets.load(proj, c) for c in epic["children"]]
    assert [k["title"] for k in kids] == ["Pick a host", "Move the data"]
    assert all(k["parent"] == epic["id"] for k in kids)


def test_a_proposal_carries_what_the_card_says(proj):
    refs = chat.clean_refs(
        proj,
        [
            {
                "kind": "proposal",
                "title": "Fix the form",
                "about": " The  form fails. ",
                "done_when": "It sends.",
                "steps": ["a", " ", "b"] * 5,
            }
        ],
    )
    assert refs == [
        {
            "kind": "proposal",
            "title": "Fix the form",
            "added_by": "person",
            "about": "The form fails.",
            "done_when": "It sends.",
            "steps": ["a", "b", "a", "b", "a", "b", "a", "b"],
        }
    ]


def test_try_again_on_a_message_with_no_answer_asks_the_helper_again(proj, run):
    one = _say(run, "Are you there?", "--new")
    assert run("chat", "again", one["id"], "--by", ME)[0] == 0
    told = runs.human_waiting(proj, tickets.general_id(proj))[-1]["text"]
    assert "still waiting" in told and told.endswith("Are you there?")
    assert len(chatlist.messages(proj, one["chat"])["messages"]) == 1  # nothing new in the chat
    assert "again_of" not in _answer(proj, "Yes.")


def test_status_carries_the_rating_of_an_answer(proj, run):
    one = _say(run, "Is it Tuesday?", "--new")
    answer = _answer(proj, "Yes.")
    assert run("chat", "rate", answer["id"], "good", "--by", ME)[0] == 0
    msgs = {m["id"]: m for m in chat.status(proj)["messages"]}
    assert msgs[answer["id"]]["feedback"] == "good"
    assert "feedback" not in msgs[one["id"]]


def test_words_for_a_gone_chat_start_a_new_chat(proj, run):
    one = _say(run, "First question", "--new")
    _answer(proj, "First answer.")
    assert run("chat", "delete", one["chat"], "--by", ME)[0] == 0
    again = _say(run, "Still there?", "--chat", one["chat"])
    assert again["chat"] != one["chat"]
    missing = _say(run, "And now?", "--chat", "m_" + "z" * 16)
    assert missing["chat"] not in (one["chat"], "m_" + "z" * 16)
    assert [c["title"] for c in chatlist.chats(proj)][:2] == ["And now?", "Still there?"]


def test_two_chats_at_once_give_the_helper_both_ids(proj, run):
    a = _say(run, "First about the menu", "--new")
    b = _say(run, "Now about the invoices", "--new")
    told = runs.human_waiting(proj, tickets.general_id(proj))[-1]["text"]
    assert f"--reply-to: {a['id']} for the earlier one, {b['id']} for this one" in told
    assert _answer(proj, "The menu is ready.", reply_to=a["id"])["chat"] == a["chat"]
    assert _answer(proj, "Invoices are paid.", reply_to=b["id"])["chat"] == b["chat"]
    c = _say(run, "Thanks", "--chat", b["chat"])
    assert "orch: the person wrote" not in runs.human_waiting(proj, tickets.general_id(proj))[-1]["text"]
    assert c["chat"] == b["chat"]


def test_undo_is_refused_once_the_ticket_started_and_secrets_stay_off_the_ticket(proj, run):
    secret = "sk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"
    one = _say(run, "Please fix the shop checkout", "--new")
    chat.record(proj, relay.new_id(), "you", "phone", f"the key is {secret}")  # a phone line, never scanned
    _answer(proj, "On it.")
    made = chatlist.make(proj, one["chat"], by=ME)
    t = tickets.load(proj, made["id"])
    assert secret not in json.dumps(t) and chatlist.LEFT_OUT in json.dumps(t)
    tickets.set_status(proj, made["id"], "active", ME)
    with pytest.raises(Refused, match="started already"):
        chatlist.unmake(proj, one["chat"], by=ME)
    assert chatlist.chats(proj)[0]["made"]["id"] == made["id"]


def _shown(proj):
    return [c["id"] for c in chatlist.chats(proj)]


def test_messages_after_a_delete_go_to_a_chat_the_list_shows(proj, run):
    """ORCH-4845: a phone text, the helper's answer and orch's own line never land in a deleted chat."""
    old = _say(run, "Old talk", "--new")["chat"]
    cid = _say(run, "Plan the summer party", "--new")["chat"]
    chatlist.delete(proj, cid, by=ME)
    late = _answer(proj, "An answer to the deleted chat", reply_to=cid)  # the helper was still at work
    phone = chat.record(proj, relay.new_id(), "you", "phone", "hello from the phone")
    answer = _answer(proj, "Hello back", reply_to=phone["id"])
    line = chat.record(proj, relay.new_id(), "orch", "orch", "The daily card")
    fresh = late["chat"]
    assert fresh not in (cid, old)  # one new chat, not the older talk about something else
    assert [m["chat"] for m in (phone, answer, line)] == [fresh] * 3
    assert _shown(proj) == [fresh, old]
    assert [m["id"] for m in chatlist.messages(proj, fresh)["messages"]] == [
        m["id"] for m in (late, phone, answer, line)
    ]
    assert _answer(proj, "And one more", reply_to=cid)["chat"] == fresh  # the same new chat every time


def test_a_second_delete_starts_a_new_chat_and_undo_gets_its_messages_again(proj, run):
    cid = _say(run, "First", "--new")["chat"]
    chatlist.delete(proj, cid, by=ME)
    two = chat.record(proj, relay.new_id(), "you", "phone", "two")["chat"]
    chatlist.delete(proj, two, by=ME)
    three = _answer(proj, "late", reply_to=cid)["chat"]
    assert three not in (cid, two) and _shown(proj) == [three]
    chatlist.delete(proj, cid, undo=True, by=ME)
    assert _answer(proj, "back", reply_to=cid)["chat"] == cid
    assert set(_shown(proj)) == {cid, three}


# ---------------------------------------------------------------- ORCH-5425: chats from before the update


def _past(proj, days, start=False):
    """Day files as they were before ORCH-4585 (no `chat` on a message): a question and an answer a day, the
    newest day yesterday, all one conversation (start: a new one each day).
    Returns the message ids, oldest first."""
    today = datetime.now(UTC)
    ids = []
    for back in range(days, 0, -1):
        at = (today - timedelta(days=back)).strftime("%Y-%m-%dT%H:%M:%SZ")
        day = chat.day_key(proj, at)
        q, a = (
            {
                "id": f"m_{kind}{back:015d}",
                "at": at,
                "by": by,
                "via": via,
                "text": f"{text} {back}",
                "day": day,
            }
            for kind, by, via, text in (("q", "you", "app", "Question"), ("a", "helper", "helper", "Answer"))
        )
        if start or back == days:
            q["convo_start"] = True
        chat.chat_dir(proj).mkdir(parents=True, exist_ok=True)
        path = chat._day_path(proj, day)
        path.write_text(json.dumps({"schema": "orch.chat-day/1", "day": day, "messages": [q, a]}), "utf-8")
        ids += [q["id"], a["id"]]
    return ids


@pytest.mark.parametrize("back", [9, 60, 119])
def test_try_again_good_and_context_work_for_every_listed_chat(proj, run, back):
    _past(proj, back, start=True)  # a chat a day
    tickets.ensure_general(proj, ME)
    cid, answer = f"m_q{back:015d}", f"m_a{back:015d}"
    assert cid in _shown(proj)
    assert chatlist.again(proj, answer, ME) == {"id": answer, "chat": cid, "question": cid}
    assert chatlist.feedback(proj, answer, "good", ME)["feedback"] == "good"
    assert f"Person: Question {back}" in chatlist.context_line(proj, cid)
    second = _answer(proj, "Another answer", reply_to=cid)
    assert (second["chat"], second["again_of"]) == (cid, answer)


def test_a_text_after_the_update_joins_the_old_chat(proj, run):
    old = _past(proj, 12)[0]
    assert _shown(proj) == [old]
    text = chat.record(proj, relay.new_id(), "you", "phone", "hello from the phone")
    answer = _answer(proj, "Hello back")
    assert text["chat"] == answer["chat"] == old
    assert _shown(proj) == [old] and chatlist.chats(proj)[0]["count"] == 26


def test_today_shows_an_old_chat_under_the_id_the_list_has(proj, run):
    old = _past(proj, 12)[0]
    today = chat.day_key(proj)
    late = {
        "id": "m_" + "t" * 16,
        "at": tickets.now(),
        "by": "you",
        "via": "app",
        "text": "today",
        "day": today,
    }
    chat._day_path(proj, today).write_text(
        json.dumps({"schema": "orch.chat-day/1", "day": today, "messages": [late]}), "utf-8"
    )
    assert [m["chat"] for m in chat.status(proj)["messages"]] == [old]


def test_chats_from_before_the_update_show_no_new_answer_dot(proj, run):
    old = _past(proj, 12, start=True)
    assert [c["unread"] for c in chatlist.chats(proj)] == [False] * 12
    _answer(proj, "A new answer", reply_to=old[0])  # one that comes after the update does
    assert [c["id"] for c in chatlist.chats(proj) if c["unread"]] == [old[0]]
