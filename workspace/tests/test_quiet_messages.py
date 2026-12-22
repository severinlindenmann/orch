"""ORCH-4720 (small version): a thank-you starts nothing; a message and its files stay together."""

from __future__ import annotations

import hashlib

import pytest
from test_relay_client import PEER, connect, msg

from orch import inbox_drop, relay, relay_view, runs, thanks, tickets

ME = "human:tester"


@pytest.mark.parametrize(
    "text",
    [
        "Thanks",
        "Thank you very much!",
        "Thanks, received. No action needed.",
        "Great, thanks for the quick help 👍",
        "Vielen Dank für die Dateien. Alles gut!",
        "Danke schön\nLiebe Grüße",
        "Merci beaucoup",
        "OK, thank you. Nothing else to do.",
    ],
)
def test_only_a_thank_you(text):
    assert thanks.only_thanks(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "OK",
        "Received",
        "👍",
        "No action needed",
        "Thanks, can you also send the invoice?",
        "Thanks. Please send the invoice",
        "Thanks, but the file is broken",
        "Thanks in advance for the new prices",
        "Yes, thanks",
        "No thanks",
        "Thanks. No feedback file needed from you",
        "Thanks https://example.com/todo",
        "Thanks. Delete the old files",
        "Thanks " * 60,
    ],
)
def test_anything_more_is_not_only_a_thank_you(text):
    assert not thanks.only_thanks(text)


def _sent(proj, tid, text, mid="m_ours000000000001"):
    m = msg(mid, "text", {"text": text}, frm="ws_me", ticket=tid)
    relay_view.record_sent(proj, {**m, "to": PEER, "created_at": tickets.now()})
    return mid


def _ticket(proj, status="active"):
    t = tickets.load(proj, tickets.create(proj, "Prices for spring", ME)["id"])
    t["status"] = status
    tickets.save(proj, t)
    return t["id"]


def _text(rel, mid, text, **kw):
    rel.inbox.append(msg(mid, "text", {"text": text}, **kw))


def _file(rel, mid, name="prices.csv", data=b"a,b\n1,2\n", text="", **kw):
    blob = "b_" + mid[2:]
    rel.blobs[blob] = data
    body = {"blob_id": blob, "name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    rel.inbox.append(msg(mid, "file", {**body, **({"text": text} if text else {})}, **kw))


def _work(proj):
    return [t for t in tickets.list_all(proj) if not t.get("general")]


def test_a_thank_you_for_our_result_is_one_line_and_starts_nothing(proj, run, rel):
    connect(run, rel)
    tid = _ticket(proj, "done")
    ours = _sent(proj, tid, "The prices are ready.")
    _text(rel, "m_thanks0000000001", "Thanks, received.", reply_to=ours)
    assert relay.THANKS_WHY in run("relay", "inbox")[1]
    t = tickets.load(proj, tid)
    assert t["status"] == "done", "a finished ticket stays finished"
    assert [h["text"] for h in t["history"] if "Thanks, received." in h["text"]]
    assert relay.pickups(proj, waiting=True) == [] and runs.undelivered(proj, tid) == []


def test_a_thank_you_that_answers_no_ticket_makes_none(proj, run, rel):
    connect(run, rel)
    _text(rel, "m_thanks0000000002", "Thank you!")
    assert "a thank-you, for no ticket here" in run("relay", "inbox")[1]
    assert _work(proj) == [] and relay.pickups(proj) == []


@pytest.mark.parametrize("ours", ["Shall we take plan A?", "Please confirm that you saved it."])
def test_ok_thanks_to_our_question_is_an_answer_and_starts_the_helper(proj, run, rel, ours):
    connect(run, rel)
    tid = _ticket(proj)
    _text(rel, "m_thanks0000000003", "OK, thanks", reply_to=_sent(proj, tid, ours))
    run("relay", "inbox")
    (row,) = relay.pickups(proj, waiting=True)
    assert row["ticket"] == tid and "> OK, thanks" in runs.undelivered(proj, tid)[0]["text"]


def test_a_thanks_with_a_request_starts_the_helper(proj, run, rel):
    connect(run, rel)
    tid = _ticket(proj)
    ours = _sent(proj, tid, "The prices are ready.")
    _text(rel, "m_thanks0000000004", "Thanks. Now do the same for autumn", reply_to=ours)
    run("relay", "inbox")
    assert [r["ticket"] for r in relay.pickups(proj, waiting=True)] == [tid]


def test_our_own_thank_you_waits_for_no_answer(proj):
    tid = _ticket(proj)
    _sent(proj, tid, "Thanks, received.", "m_ours000000000002")
    _sent(proj, tid, "The prices are ready.", "m_ours000000000003")
    assert [e.get("watch") for e in relay_view._sent(proj)] == [None, True]


def test_files_after_their_message_land_on_its_ticket(proj, run, rel):
    connect(run, rel)
    _text(rel, "m_hand000000000001", "Here is the handover package")
    _file(rel, "m_hand000000000002", "notes.md")
    _file(rel, "m_hand000000000003", "package.zip", b"PK\x03\x04\xff\xfe")
    run("relay", "inbox")
    (t,) = _work(proj)
    assert {r["ticket"] for r in relay.pickups(proj)} == {t["id"]} and len(relay.pickups(proj)) == 3
    assert relay.pickups(proj, waiting=True) == [], "all of it waits for the person's one OK"
    assert len(t["questions"]) == 1 and inbox_drop.listing(proj)["groups"] == []


def test_a_file_before_its_message_leaves_the_inbox_for_the_ticket(proj, run, rel):
    connect(run, rel)
    _file(rel, "m_hand000000000004", created_at="2026-11-04T09:58:00Z")
    run("relay", "inbox")
    assert _work(proj) == [] and len(inbox_drop.listing(proj)["groups"]) == 1
    _text(rel, "m_hand000000000005", "Our new prices are in the file")
    run("relay", "inbox")
    (t,) = _work(proj)
    assert inbox_drop.listing(proj)["groups"] == []
    (told,) = runs.undelivered(proj, t["id"])
    assert "Files they sent with it are on this ticket: prices.csv" in told["text"]
    assert (proj / ".orch/tickets" / t["id"] / "artifacts/prices.csv").read_bytes() == b"a,b\n1,2\n"


@pytest.mark.parametrize("kw", [{"created_at": "2026-11-04T09:40:00Z"}, {"frm": "ws_other00001"}])
def test_an_older_file_or_one_of_someone_else_stays_in_the_inbox(proj, run, rel, kw):
    connect(run, rel)
    _text(rel, "m_hand000000000006", "Please check our invoice")
    _file(rel, "m_hand000000000007", **kw)
    run("relay", "inbox")
    assert len(_work(proj)) == 1 and len(inbox_drop.listing(proj)["groups"]) == 1


def test_a_file_that_fits_two_messages_stays_in_the_inbox(proj, run, rel):
    connect(run, rel)
    _text(rel, "m_hand000000000008", "Please check our invoice")
    _text(rel, "m_hand000000000009", "Please plan the spring event")
    _file(rel, "m_hand000000000010")
    run("relay", "inbox")
    assert len(_work(proj)) == 2 and len(inbox_drop.listing(proj)["groups"]) == 1


def test_a_file_with_a_secret_stays_for_the_person(proj, run, rel, monkeypatch):
    connect(run, rel)
    monkeypatch.setattr(inbox_drop, "_has_secret", lambda text: "a,b" in text)
    _file(rel, "m_hand000000000011")
    _text(rel, "m_hand000000000012", "Our new prices are in the file")
    run("relay", "inbox")
    assert len(_work(proj)) == 1 and len(inbox_drop.listing(proj)["groups"]) == 1
