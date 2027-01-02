"""ORCH-5780: words typed in a ticket's chat on the phone answer the ticket's one open question. Before, they
started the helper and the question stayed open, so orch refused Review ("q1 is not answered yet")."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from test_phone_proposal import PHONE, conn  # noqa: F401  (the fixture)
from test_relay_client import msg

from orch import net, people, relay, runs, spoken, tickets

WORDS = "Neither, take the blue ones from Meier"
MID = "m_say0000000000001"


def _ticket(run):
    code, out, err = run("ticket", "new", "Order pots", "--json", "--by", "agent:x")
    assert code == 0, err
    return json.loads(out)["id"]


def _ask(run, tid, text="Which pots do you want?", *more):
    code, out, err = run(
        "ask", tid, text, "--option", "Yes", "--option", "No", "--phone", *more, "--by", "agent:x"
    )
    assert code == 0, out + err


def _say(run, conn, tid, body, mid=MID, seconds=60, **kw):  # noqa: F811
    at = (datetime.now(UTC) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"text": body} if isinstance(body, str) else body
    conn.inbox.append({**msg(mid, "text", body, frm=PHONE, ticket=tid, **kw), "created_at": at})
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err


def _question(proj, tid, n=0):
    return tickets.load(proj, tid)["questions"][n]


def _sent_question(conn):  # noqa: F811
    return next(m["id"] for m in conn.sent if m["type"] == "question")


def _closed(conn):  # noqa: F811
    return [m["reply_to"] for m in conn.sent if "taken_back" in m["body"]]


def test_typed_words_are_the_answer_and_review_is_free(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _say(run, conn, tid, WORDS)
    q = _question(proj, tid)
    assert q["answer"] == WORDS and q["via"] == "phone" and q["answered_by"].startswith("human:")
    t = tickets.load(proj, tid)
    assert t["waiting_on"] is None and tickets.open_questions(t) == []
    # the helper hears it once, and knows which question it answers
    (item,) = runs.undelivered(proj, tid)
    assert WORDS in item["text"] and "q1" in item["text"] and item["human"] is True
    # the relay got a text, not an answer: the card on the phones is closed by the workspace, once
    run("relay", "inbox")
    run("relay", "inbox")
    assert _closed(conn) == [_sent_question(conn)]


def test_the_helper_that_asked_from_another_ticket_gets_it(proj, run, conn, monkeypatch):  # noqa: F811
    from orch import runs_live

    asker, tid = _ticket(run), _ticket(run)
    _ask(run, tid)
    tickets.apply_op(proj, tid, lambda t: t["questions"][0].__setitem__("from_ticket", asker), by="agent:x")
    told = []
    monkeypatch.setattr(runs_live, "pass_answer", lambda root, t, q, by, **kw: told.append((t, q["answer"])))
    _say(run, conn, tid, WORDS)
    assert told == [(tid, WORDS)]


def test_the_same_text_twice_is_one_answer(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _say(run, conn, tid, WORDS)
    before = tickets.load(proj, tid)
    _say(run, conn, tid, WORDS)
    after = tickets.load(proj, tid)
    assert after["questions"] == before["questions"] and len(after["history"]) == len(before["history"])


def test_a_voice_message_answers_too(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _say(run, conn, tid, {"voice": {"transcript": WORDS, "lang": "en"}})
    # the answer says it was spoken: a wrong word may be a misheard one (ORCH-7056)
    assert _question(proj, tid)["answer"] == f"{WORDS}\n\n{spoken.NOTE}"


def test_a_long_voice_message_answers_with_its_start_and_reaches_the_helper_whole(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    said = " ".join(f"word{i}" for i in range(1200))
    _say(run, conn, tid, {"voice": {"transcript": said, "lang": "en"}})
    answer = _question(proj, tid)["answer"]
    assert len(answer) <= 2000 and "(the rest is in the message)" in answer and answer.endswith(spoken.NOTE)
    (item,) = runs._pending_read(proj, tid)
    kept = re.search(r"in (\.orch/\S+/voice-[0-9a-f]{8}\.md)\.", item["text"])[1]
    whole = (proj / kept).read_text("utf-8")
    assert said in whole and whole.rstrip().endswith(spoken.NOTE)


def test_a_reply_to_the_question_answers_it_when_two_are_open(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _ask(run, tid, "Deliver on Friday?")
    _say(run, conn, tid, WORDS, reply_to=_sent_question(conn))
    assert _question(proj, tid)["answer"] == WORDS and _question(proj, tid, 1)["answer"] is None


@pytest.mark.parametrize(
    ("body", "kw"),
    [
        ("Which colours are there?", {}),  # the person asks back
        ({"text": "a picture is wrong", "feedback": {"verdict": "changes", "artifact_id": "a1"}}, {}),
        ({"text": "come in", "team": {"add": "ws_sales00001"}}, {}),
        (WORDS, {"reply_to": "m_other000000000001"}),  # a reply to something else
        (WORDS, {"seconds": -3600}),  # written before the question was asked
        ({"attachments": []}, {}),
    ],
    ids=["asks back", "feedback", "add a workspace", "reply to another line", "older than it", "no words"],
)
def test_what_is_no_answer_leaves_the_question_open(proj, run, conn, body, kw):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _say(run, conn, tid, body, **kw)
    assert _question(proj, tid)["answer"] is None and _closed(conn) == []
    assert len(runs.undelivered(proj, tid)) == 1  # the helper still gets the text


def test_two_open_questions_stay_open(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    _ask(run, tid, "Deliver on Friday?")
    _say(run, conn, tid, WORDS)
    assert [q["answer"] for q in tickets.load(proj, tid)["questions"]] == [None, None]


def test_a_card_or_a_question_the_phone_never_got_or_that_changed_stays_open(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    code, out, err = run("ask", tid, "Only here?", "--option", "Yes", "--option", "No", "--by", "agent:x")
    assert code == 0, out + err
    path = relay._asked_path(proj)
    net.write_json(path, {}, True)  # not sent to the phones
    _say(run, conn, tid, WORDS)
    assert _question(proj, tid)["answer"] is None

    two = _ticket(run)
    _ask(run, two)
    tickets.apply_op(
        proj, two, lambda t: t["questions"][0].__setitem__("text", "Which plates?"), by="agent:x"
    )
    _say(run, conn, two, WORDS, mid="m_say0000000000002")
    assert _question(proj, two)["answer"] is None

    three = _ticket(run)
    _ask(run, three)
    tickets.apply_op(
        proj, three, lambda t: t["questions"][0].__setitem__("card", {"kind": "choice"}), by="agent:x"
    )
    _say(run, conn, three, WORDS, mid="m_say0000000000003")
    assert _question(proj, three)["answer"] is None


def test_a_person_who_may_write_but_not_decide_leaves_it_open(proj, run, conn, monkeypatch):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    real = people.who_sent

    def who_sent(root, phone, action, **kw):
        if action == "answer":
            raise people.PhoneRefused("Mia may not decide here")
        return real(root, phone, action, **kw)

    monkeypatch.setattr(people, "who_sent", who_sent)
    _say(run, conn, tid, WORDS)
    assert _question(proj, tid)["answer"] is None and len(runs.undelivered(proj, tid)) == 1


def test_a_question_held_back_is_not_answered_by_a_text_written_before_it_went_out(proj, run, conn):  # noqa: F811
    """Quiet hours: asked an hour ago, on the phone since now. The text is from in between."""
    tid = _ticket(run)
    _ask(run, tid)
    hour_ago = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tickets.apply_op(proj, tid, lambda t: t["questions"][0].__setitem__("asked_at", hour_ago), by="agent:x")
    _say(run, conn, tid, WORDS, seconds=-1800)
    assert _question(proj, tid)["answer"] is None and _closed(conn) == []


def test_a_text_with_a_key_is_no_answer(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    key = "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    _say(run, conn, tid, f"Use this: {key}")
    assert _question(proj, tid)["answer"] is None and _closed(conn) == []


def test_a_question_still_in_the_outbox_is_not_answered(proj, run, conn, monkeypatch):  # noqa: F811
    """The relay was away when it was asked: it counts from the moment the relay took it."""
    from orch.errors import Refused

    tid, real = _ticket(run), relay._post_message

    def away(*a, **kw):
        e = Refused("The relay is not reachable.")
        e.unreachable = True
        raise e

    monkeypatch.setattr(relay, "_unreachable", lambda e: True)
    monkeypatch.setattr(relay, "_post_message", away)
    ask = ("ask", tid, "Which pots do you want?", "--option", "Yes", "--option", "No", "--phone")
    assert run(*ask, "--by", "agent:x")[0] == 2  # saved on the ticket, not sent yet
    (rec,) = [r for r in net.read_json(relay._asked_path(proj), {}).values() if r["ticket"] == tid]
    assert "sent_at" not in rec
    monkeypatch.setattr(relay, "_post_message", real)
    relay._flush_outbox(proj)
    (rec,) = [r for r in net.read_json(relay._asked_path(proj), {}).values() if r["ticket"] == tid]
    assert rec["sent_at"]
    _say(run, conn, tid, WORDS, seconds=-5)
    assert _question(proj, tid)["answer"] is None
    _say(run, conn, tid, WORDS, mid="m_say0000000000002")
    assert _question(proj, tid)["answer"] == WORDS


def test_a_file_that_goes_with_the_answer_is_there_first(proj, run, conn, monkeypatch):  # noqa: F811
    """ORCH-6291: with a question open the phone sends the picked files as a message without words, then the
    answer that names them. The files answer nothing by themselves, and they are on the ticket when the answer
    goes to the helper."""
    from orch import runs_live

    tid = _ticket(run)
    _ask(run, tid)
    conn.blobs["b_ph0nef1le0000006"] = b"JPEG"
    pot = {
        "blob_id": "b_ph0nef1le0000006",
        "kind": "image",
        "name": "pot.jpg",
        "size": 4,
        "mime": "image/jpeg",
    }
    _say(run, conn, tid, {"attachments": [pot]})
    file, told = proj / ".orch" / "tickets" / tid / "files" / "pot.jpg", []
    monkeypatch.setattr(
        runs_live,
        "pass_answer",
        lambda root, t, q, by, **kw: told.append((t, q["answer"], file.read_bytes())),
    )
    assert _question(proj, tid)["answer"] is None and _closed(conn) == []
    answer = {"question_id": "q1", "answer": "The blue one\nSee pot.jpg", "answered_by": "human:iPhone"}
    conn.inbox.append(msg("m_ans0000000000006", "answer", answer, frm=PHONE, reply_to=_sent_question(conn)))
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    ((where, words, seen),) = told
    assert where == tid and "The blue one" in words and "pot.jpg" in words and seen == b"JPEG"
    (item,) = runs.undelivered(proj, tid)
    assert "files/pot.jpg" in item["text"]  # and a helper that runs already heard of the file before
