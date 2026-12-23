"""Scratch probes (phone cards, workspace side). Each asserts the correct behaviour."""

from test_phone_card_pictures import choice, jpeg
from test_phone_cards import card_questions, conn  # noqa: F401 - conn is a fixture
from test_phone_inbox import PNG, _drop

from orch import notify, phone_inbox, phone_view, relay, tickets
from orch.errors import Refused


def test_card_survives_a_short_relay_upload_fault(proj, new_ticket, conn, monkeypatch):  # noqa: F811
    tid = new_ticket()
    q = choice(proj, tid, {"a.jpg": jpeg(), "b.jpg": jpeg(b"\xff\xe1\x00\x08Exif\x00\x00")})
    real = relay._api

    def api(root, method, path, *a, **k):
        if path == "/v1/blobs":
            e = Refused("The relay answered 503.")
            e.status = 503
            raise e
        return real(root, method, path, *a, **k)

    monkeypatch.setattr(relay, "_api", api)
    for _ in range(3):  # three inbox pulls while uploads fail
        phone_view.sync_cards(proj)
    monkeypatch.setattr(relay, "_api", real)
    assert phone_view.sync_cards(proj) == [f"{tid}:{q['id']}"]
    assert len(card_questions(conn)) == 1


def test_held_question_is_queued_once_while_posts_fail(proj, new_ticket, conn, monkeypatch):  # noqa: F811
    tid = new_ticket()
    _, q = tickets.ask(proj, tid, "Which one?", ["a", "b"], "a", "agent:claude")
    notify.hold_question(proj, tid, q["id"])
    real = relay._post_message

    def post(root, raw):
        e = Refused("Too many requests.")
        e.status = 429
        raise e

    monkeypatch.setattr(relay, "_post_message", post)
    notify.sync(proj)  # two inbox pulls while the relay takes no posts
    notify.sync(proj)
    monkeypatch.setattr(relay, "_post_message", real)
    notify.sync(proj)
    asked = [
        r for r in relay.net.read_json(relay._asked_path(proj), {}).values() if r.get("question_id") == q["id"]
    ]
    assert len(asked) == 1, f"{len(asked)} copies of one question were queued for the phones"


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
    assert phone_inbox._load(proj)["phones"][phone].get("done") == [row]
