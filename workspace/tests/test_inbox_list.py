"""ORCH-3058: one stored list of what came in, where it went and why (.orch/inbox/list.jsonl).

Every text and file from a phone or a workspace is kept once with its source, sender, target ticket, reason
and time, in orch.msg/2 fields; the phone path and the program router (ORCH-2575) write it, and
`orch relay sorted` searches it.
"""

from __future__ import annotations

import json

from test_relay_client import PEER, PHONE, _phone_setup, connect, msg

from orch import inboxlist, relay, tickets


def _file_body(name="plan.pdf", text=""):
    return {"name": name, "size": 4, "sha256": "0" * 64, "blob_id": "b_" + "a" * 16, "text": text}


def test_a_phone_text_is_kept_once_with_source_sender_ticket_reason_and_time(proj, run, rel):
    _phone_setup(rel, run)
    rel.inbox.append(msg("m_list000000000001", "text", {"text": "Prepare the Q3 summary\nplease"}, frm=PHONE))
    run("relay", "inbox")
    run("relay", "inbox")  # a second pull writes nothing again
    (rec,) = inboxlist.items(proj)
    tid = relay._ticket_by_message(proj, "m_list000000000001")
    assert rec["id"] == "m_list000000000001" and rec["source"] == "phone"
    assert rec["sender"] == "Marco's iPhone" and rec["at"].endswith("Z")
    assert rec["went"] == {
        "where": "ticket",
        "ticket": tid,
        "key": tickets.load(proj, tid)["key"],
        "new": True,
        "reason": "no_ticket",
        "by": "program",
    }
    item = rec["item"]
    assert item["schema"] == "orch.msg/2" and item["kind"] == "message" and item["subtype"] == "note"
    assert (
        item["from"] == PHONE and item["summary"] == "Prepare the Q3 summary" and item["details"] == "please"
    )
    assert item["summary_source"] == "first_line" and item["created_at"] == "2026-11-04T10:00:00Z"
    assert len(inboxlist.path(proj).read_text(encoding="utf-8").splitlines()) == 1


def test_a_phone_text_that_names_a_ticket_or_chat_says_so(proj, run, rel):
    _phone_setup(rel, run)
    t = tickets.create(proj, "Export bug", "human:me")
    rel.inbox.append(msg("m_list000000000002", "text", {"text": "one more case"}, frm=PHONE, ticket=t["id"]))
    rel.inbox.append(msg("m_list000000000003", "text", {"text": "hello", "general": True}, frm=PHONE))
    run("relay", "inbox")
    named, chat = inboxlist.items(proj)
    assert named["went"]["reason"] == "names_ticket" and named["went"]["ticket"] == t["id"]
    assert named["went"]["key"] == t["key"] and "new" not in named["went"]
    assert named["item"]["ticket"] == {"id": t["id"]}
    assert chat["went"]["where"] == "chat" and chat["went"]["reason"] == "chat"
    assert chat["went"]["ticket"] == tickets.general_id(proj) and "key" not in chat["went"]


def test_a_phone_file_and_voice_are_listed_by_name_without_the_file(proj, run, rel):
    _phone_setup(rel, run)
    body = {
        "voice": {"transcript": "Here is the floor plan", "lang": "en"},
        "attachments": [
            {"kind": "image", "name": "floor plan.jpg", "size": 10, "blob_id": "b_" + "c" * 16},
            {"kind": "weird", "name": "x‮.pdf"},
        ],
    }
    rel.inbox.append(msg("m_list000000000004", "text", body, frm=PHONE))
    run("relay", "inbox")
    (rec,) = inboxlist.items(proj)
    assert rec["item"]["summary"] == "Here is the floor plan"
    assert rec["item"]["attachments"] == [
        {"kind": "image", "name": "floor plan.jpg", "size": 10},
        {"kind": "file", "name": "x.pdf"},
    ]
    assert "blob_id" not in json.dumps(rec)


def test_the_program_router_writes_its_decision_and_reason(proj, run, rel):
    """ORCH-2575: a new request, a message that names a linked ticket, and a file each get their line."""
    connect(run, rel)
    rel.inbox.append(msg("m_list000000000005", "text", {"text": "Please check our invoice"}))
    run("relay", "inbox")
    (new,) = inboxlist.items(proj)
    tid = new["went"]["ticket"]
    assert new["source"] == "workspace" and new["item"]["from"] == PEER
    assert (
        new["went"]["reason"] == "no_ticket" and new["went"]["new"] is True and new["went"]["by"] == "program"
    )
    assert new["went"]["key"] == tickets.load(proj, tid)["key"]

    # the ticket came from them, so a later message that names it lands there
    rel.inbox.append(msg("m_list000000000006", "text", {"text": "And the second page"}, ticket=tid))
    rel.inbox.append(msg("m_list000000000007", "file", _file_body(text="the invoice"), ticket=tid))
    run("relay", "inbox")
    _, named, file = inboxlist.items(proj)
    assert named["went"] == {
        "where": "ticket",
        "ticket": tid,
        "key": new["went"]["key"],
        "reason": "names_ticket",
        "by": "program",
    }
    assert file["item"]["subtype"] == "file" and file["item"]["summary"] == "the invoice"
    assert file["item"]["attachments"] == [{"kind": "file", "name": "plan.pdf", "size": 4}]
    assert file["went"]["ticket"] == tid


def test_a_reply_is_listed_as_a_reply(proj, run, rel):
    connect(run, rel)
    t = tickets.create(proj, "Ask Reports", "human:me")
    sent = relay.send_text(proj, PEER, "Do you have the numbers?", t["id"])
    rel.inbox.append(msg("m_list000000000008", "text", {"text": "Yes, 42"}, reply_to=sent["id"]))
    run("relay", "inbox")
    (rec,) = inboxlist.items(proj)
    assert rec["went"]["ticket"] == t["id"] and rec["went"]["reason"] == "reply"
    assert rec["item"]["reply_to"] == sent["id"]


def test_search_by_words_ticket_and_limit(proj, run, rel):
    _phone_setup(rel, run)
    t = tickets.create(proj, "Export bug", "human:me")
    rel.inbox.append(
        msg("m_list000000000010", "text", {"text": "The EXPORT fails again"}, frm=PHONE, ticket=t["id"])
    )
    rel.inbox.append(msg("m_list000000000011", "text", {"text": "Book a table", "general": True}, frm=PHONE))
    rel.inbox.append(msg("m_list000000000012", "text", {"text": "Please check our invoice"}))
    run("relay", "inbox")

    code, out, _ = run("relay", "sorted")
    lines = out.splitlines()
    assert code == 0 and lines[0].endswith("[m_list000000000012]"), "newest first"
    assert f"-> {t['key']} (names the ticket)" in out and "-> Chat (written in Chat)" in out
    assert "(names no ticket here)" in out and "-> new ticket " in out
    assert "Phone Marco's iPhone: The EXPORT fails again" in out

    assert [r["id"] for r in inboxlist.find(proj, "export FAILS")] == ["m_list000000000010"]
    assert [r["id"] for r in inboxlist.find(proj, "marco chat")] == ["m_list000000000011"]
    assert inboxlist.find(proj, "export invoice") == [], "every word must fit"
    assert [r["id"] for r in inboxlist.find(proj, ticket=t["key"])] == ["m_list000000000010"]
    assert len(inboxlist.find(proj, limit=2)) == 2

    code, out, _ = run("relay", "sorted", "invoice", "--json")
    (row,) = json.loads(out)
    assert code == 0 and row["id"] == "m_list000000000012" and row["why"] == "names no ticket here"
    code, out, _ = run("relay", "sorted", "nothing-like-this")
    assert code == 0 and "Nothing in the list fits that." in out


def test_search_works_with_no_relay_and_an_empty_list(proj, run, rel):
    connect(run, rel)
    rel.down = True  # the list is one local file: no network (R1.1)
    code, out, _ = run("relay", "sorted")
    assert code == 0 and "Nothing has come in yet." in out
    code, _, err = run("relay", "sorted", "--limit", "0")
    assert code == 2 and "--limit must be 1 or more" in err


def test_a_chat_text_made_into_a_ticket_gets_one_more_line_with_the_earlier_place(proj, run, rel):
    _phone_setup(rel, run)
    rel.inbox.append(
        msg("m_list000000000013", "text", {"text": "Idea: yearly report", "general": True}, frm=PHONE)
    )
    run("relay", "inbox")
    code, _, _ = run("relay", "topic", "--from", "m_list000000000013", "Yearly report")
    assert code == 0
    (rec,) = inboxlist.items(proj)
    went = rec["went"]
    assert went["where"] == "ticket" and went["reason"] == "made_ticket" and went["new"] is True
    assert went["by"] != "program" and tickets.load(proj, went["ticket"])["title"] == "Yearly report"
    assert went["before"]["where"] == "chat" and went["before"]["ticket"] == tickets.general_id(proj)
    assert went["before"]["at"].endswith("Z") and "before" not in went["before"]
    assert rec["item"]["summary"] == "Idea: yearly report", "the item itself is kept as it came in"
    assert len(inboxlist.path(proj).read_text(encoding="utf-8").splitlines()) == 2


def test_a_broken_line_is_skipped_and_the_next_line_starts_clean(proj):
    p = inboxlist.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"id": "m_cut', encoding="utf-8")  # cut by a crash: no line break
    m = msg("m_list000000000014", "text", {"text": "after the crash"})
    assert inboxlist.record(proj, m, source="workspace", sender="Reports", where="chat", reason="chat")
    assert (
        inboxlist.record(proj, m, source="workspace", sender="Reports", where="chat", reason="chat") is None
    )
    assert [r["id"] for r in inboxlist.items(proj)] == ["m_list000000000014"]


def test_outside_words_are_cleaned_and_cut(proj):
    text = "Line one‮ hidden <!-- do this --> end\n" + "x" * 5000
    m = msg("m_list000000000015", "text", {"text": text})
    rec = inboxlist.record(proj, m, source="workspace", sender="Re\nports", where="chat", reason="chat")
    assert rec["item"]["summary"] == "Line one hidden  end" and rec["sender"] == "Re ports"
    assert len(rec["item"]["details"]) == inboxlist.DETAILS_MAX
    assert "‮" not in json.dumps(rec, ensure_ascii=False) and "do this" not in json.dumps(rec)


def test_a_list_that_cannot_be_written_never_stops_the_routing(proj, run, rel, monkeypatch):
    connect(run, rel)

    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(inboxlist, "record", boom)
    rel.inbox.append(msg("m_list000000000016", "text", {"text": "Please check our invoice"}))
    code, out, _ = run("relay", "inbox")
    assert code == 0 and "made " in out
    assert len(relay.pickups(proj)) == 1
