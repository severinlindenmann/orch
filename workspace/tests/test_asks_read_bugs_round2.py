"""Questions, cards and waits: bugs found by reading, second round (the first is test_asks_read_bugs.py).
Each test fails on the code before its fix."""

import json

from test_phone_card_pictures import choice, jpeg
from test_phone_cards import card_questions, conn  # noqa: F401 - conn is a fixture
from test_phone_inbox import _drop

from orch import askwhen, needs, phone_inbox, phone_view, relay, startask, tickets
from orch.errors import Refused


def _edit(proj, tid, fn):
    p = next((proj / ".orch" / "tickets").rglob(f"{tid}.json"))
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d), encoding="utf-8")


# 1. orch needs named `orch answer` for a draft card, which is always refused there.
def test_needs_sends_the_person_to_the_review_page_for_a_draft_card(proj, run, new_ticket):
    tid = new_ticket()
    (proj / "offer.md").write_text("The offer.\n", encoding="utf-8")
    code, out, err = run(
        "ask", tid, "Send this offer?", "--draft", "The offer", "--file", "offer.md",
        "--then", "I send it", "--by", "agent:helper",
    )  # fmt: skip
    assert code == 0, out + err
    text = run("needs")[1]
    assert "Send this offer?" in text
    assert "orch answer" not in text  # refused for a draft, whoever runs it
    assert "you pick this draft on the review page: orch review" in text
    row = next(r for r in json.loads(run("needs", "--json")[1]) if r["id"].startswith("core:q:"))
    assert row["answer"]["draft"] is True


def test_needs_still_names_orch_answer_for_a_plain_question(proj, run, new_ticket):
    tid = new_ticket()
    run("ask", tid, "Send it?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--by", "agent:h")
    assert "you answer: orch answer" in run("needs")[1]
    row = next(r for r in json.loads(run("needs", "--json")[1]) if r["id"].startswith("core:q:"))
    assert "draft" not in row["answer"]


# 2. A hand-edited time wait without "until" ended orch needs with KeyError.
def test_needs_survives_a_time_wait_without_until(proj, run, new_ticket):
    tid = new_ticket()
    _edit(proj, tid, lambda d: d.update(status="waiting", waiting_on={"kind": "time", "ref": "Monday"}))
    code, out, err = run("needs")
    assert code == 0, err
    code, out, err = run("needs", "--parked")
    assert code == 0, err
    assert "Until you bring it back: Monday" in out


# 3. A question whose "card" is not an object ended orch needs with AttributeError.
def test_needs_survives_a_hand_edited_card(proj, run, new_ticket):
    tid = new_ticket()
    run("ask", tid, "Send it?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--by", "agent:h")
    _edit(proj, tid, lambda d: d["questions"][0].update(card="see above"))
    rows = [r for r in needs.core_rows(proj) if r["id"].startswith("core:q:")]
    assert [r["answer"]["labels"] for r in rows] == [["Yes", "No"]]


# 4. A second start hold with the same reason kept the old wake time ("Wake time passed").
def test_hold_takes_the_new_wake_time(proj, run, new_ticket):
    tid = new_ticket()
    startask.hold(proj, tid, startask.Wait("usage", "Limit reached.", "2020-01-01T08:00:00Z"))
    startask.hold(proj, tid, startask.Wait("usage", "Limit reached.", "2999-01-01T08:00:00Z"))
    t = tickets.load(proj, tid)
    assert t["waiting_on"]["until"] == "2999-01-01T08:00:00Z"
    # still one history line for the one reason
    assert sum(1 for h in t["history"] if "Limit reached." in str(h)) == 1


# 5. ask-when.md saved with a byte order mark (Notepad) lost its first rule.
def test_ask_when_file_with_a_byte_order_mark_keeps_the_first_rule(proj, run):
    run("init")
    askwhen.path(proj).write_bytes(b"\xef\xbb\xbf- Never email customers\r\n- Costs money\r\n")
    assert askwhen.read(proj)["lines"] == ["Never email customers", "Costs money"]


# 6. Three pulls during a short relay fault (503) kept a card from the phones for good.
def _blobs_answer(monkeypatch, status):
    real = relay._api

    def api(root, method, path, *a, **k):
        if path == "/v1/blobs":
            e = Refused(f"The relay answered {status}.")
            e.status = status
            raise e
        return real(root, method, path, *a, **k)

    monkeypatch.setattr(relay, "_api", api)
    return real


def test_a_card_survives_a_short_relay_fault(proj, new_ticket, conn, monkeypatch):  # noqa: F811
    tid = new_ticket()
    q = choice(proj, tid, {"a.jpg": jpeg(), "b.jpg": jpeg(b"\xff\xe1\x00\x08Exif\x00\x00")})
    real = _blobs_answer(monkeypatch, 503)
    for _ in range(phone_view.CARD_TRIES + 1):  # inbox pulls while the relay is busy
        assert phone_view.sync_cards(proj) == []
    monkeypatch.setattr(relay, "_api", real)
    assert phone_view.sync_cards(proj) == [f"{tid}:{q['id']}"]
    assert len(card_questions(conn)) == 1


def test_a_card_the_relay_refuses_is_still_given_up(proj, new_ticket, conn, monkeypatch):  # noqa: F811
    tid = new_ticket()
    choice(proj, tid, {"a.jpg": jpeg(), "b.jpg": jpeg(b"\xff\xe1\x00\x08Exif\x00\x00")})
    real = _blobs_answer(monkeypatch, 400)
    for _ in range(phone_view.CARD_TRIES):
        assert phone_view.sync_cards(proj) == []
    monkeypatch.setattr(relay, "_api", real)
    assert phone_view.sync_cards(proj) == []  # given up after CARD_TRIES refusals, as before


# 7. send() saved its old copy of phone-inbox.json after the post: a "done" row written meanwhile was lost.
def test_inbox_done_written_during_a_send_is_kept(proj, run, conn, monkeypatch):  # noqa: F811
    _drop(proj, text="Counter is 3.20 m")
    real = relay._message
    row = {"client_id": "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a01", "ok": True}
    phone = "ph_iphone0001"

    def message(root, to, type_, body, *a, **k):
        if "inbox_view" in body:  # another process handles the phone's action while this view is posted
            phone_inbox._done(root, to, row)
        return real(root, to, type_, body, *a, **k)

    monkeypatch.setattr(relay, "_message", message)
    monkeypatch.setattr(phone_inbox, "phones", lambda root: [phone])
    assert phone_inbox.send(proj, force=True) == [phone]
    mine = phone_inbox._load(proj)["phones"][phone]
    assert mine.get("done") == [row]
    assert mine.get("mark") and mine.get("sent")  # and the send's own mark is there too


def test_inbox_send_keeps_the_previews_it_uploaded(proj, run, conn, monkeypatch):  # noqa: F811
    _drop(proj, text="Kitchen")
    phone = "ph_iphone0001"
    monkeypatch.setattr(phone_inbox, "phones", lambda root: [phone])
    assert phone_inbox.send(proj, force=True) == [phone]
    assert phone_inbox._load(proj)["thumbs"]  # made once, not at every send
