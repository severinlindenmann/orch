"""ORCH-4499: mail, webhook and tool items get a proposed ticket; only a clear booking code puts them there.

The match is a program (inbox_codes). A proposal moves nothing; a put by a guess is a note, never a
helper start.
"""

from __future__ import annotations

import pytest

from orch import config, inbox_codes, inbox_drop, inbox_place, inbox_sorted, inbox_suggest, runs, tickets
from orch.errors import Refused

ME = "human:tester"
AIRLINE = (
    "Your booking is confirmed\n\nDear Ms Muster,\nBooking code (PNR): 55H6TA\nFlight VN 30, 14 Jan 2027\n"
    "Passenger: MUSTER/ANNA MS\nTotal: CHF 1'234.50\nQuestions? +41 44 123 45 67"
)


@pytest.fixture(autouse=True)
def _watch(monkeypatch, proj):
    """No model unless a test gives an answer; no helper start ever."""

    def no_model(root, text):
        raise AssertionError("no model call expected here")

    def no_start(*a, **kw):
        raise AssertionError("a guess never starts a helper")

    monkeypatch.setattr(inbox_suggest, "ask", no_model)
    monkeypatch.setattr(runs, "start", no_start)
    config.set_sort_mode(proj, "suggest")


def _model(monkeypatch, key, score=95):
    seen = []

    def ask(root, text):
        seen.append(text)
        return f'{{"ticket": "{key}", "score": {score}, "why": "fits"}}', 0.001

    monkeypatch.setattr(inbox_suggest, "ask", ask)
    return seen


def _ticket(proj, title, note="", status="ready"):
    t = tickets.load(proj, tickets.create(proj, title, ME)["id"])
    t["status"] = status
    if note:
        t["note"] = note
    tickets.save(proj, t)
    return t


def _drop(proj, text="", source="mail", frm="Mail script", files=None):
    r = inbox_drop.drop(proj, files, text=text, source=source, frm=frm, by="orch")
    return [x["id"] for x in r["items"]]


def _row(proj, mid):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def _notes(proj, t):
    return [h["text"] for h in tickets.load(proj, t["id"])["history"] if h.get("chat_message")]


# ------------------------------------------------------------------ which words are codes


@pytest.mark.parametrize(
    ("text", "clear", "likely"),
    [
        ("Booking code 55H6TA.", {"55H6TA"}, set()),
        ("(X7K9P2), see you", {"X7K9P2"}, set()),
        ("uses SHA256, ISO27001 and IPHONE17", set(), {"SHA256", "ISO27001", "IPHONE17"}),
        ("Invoice RE20261234", set(), {"RE20261234"}),
        ("AES256GCM and UTF8MB4", set(), {"AES256GCM", "UTF8MB4"}),
        ("KQ7XPL and 4ABC5D", {"KQ7XPL", "4ABC5D"}, set()),
        ("14JAN2027 14JAN27 4MAY27", set(), {"14JAN2027", "14JAN27", "4MAY27"}),
        ("1920X1080 20261222T101500Z", set(), {"1920X1080", "20261222T101500Z"}),
        ("IPHONE17PRO RTX4090TI", set(), {"IPHONE17PRO", "RTX4090TI"}),
        ("Order 123456789, paid", set(), {"123456789"}),
        ("55H6 is short, a1b2c3 is small", set(), set()),
        ("on 2026-12-18 or 18.12.2026 or 18/12/2026", set(), set()),
        ("call +41791234567 or +41 44 1234567", set(), set()),
        ("CHF 1234567.50 or 1'234'567 or 1.234.567", set(), set()),
        ("ORCH-4499 and #1234567 and id 5C0E12AB-7F3D-4A", set(), set()),
        ("https://x.example/1234567/55H6TA and 55H6TA@x.example", set(), set()),
    ],
)
def test_what_is_a_code(text, clear, likely):
    assert inbox_codes.codes(text) == (clear, likely)


@pytest.mark.parametrize(
    "quote",
    [
        "> Booking code 55H6TA",
        "On 3 Jan 2026, Anna <a@b.example> wrote:\nBooking code 55H6TA",
        "Am 03.01.2026 um 10:00 schrieb Anna Muster:\nCode 55H6TA",
        "-----Original Message-----\nBooking code 55H6TA",
        "On 3 Jan 2026 at 10:00, Anna\n<a@b.example> wrote:\n\nCode 55H6TA",
        "Von: Anna\nGesendet: Montag\nAn: Ben\nBetreff: Reise\n\nCode 55H6TA",
    ],
)
def test_quoted_older_mail_is_not_read(quote):
    assert "55H6TA" not in inbox_codes.own_words(f"Thanks!\n{quote}")


def test_a_forwarded_mail_is_read():
    assert "55H6TA" in inbox_codes.own_words("FYI\n---------- Forwarded message ---------\nCode 55H6TA")
    outlook = "From: Airline\nSent: Monday\nSubject: Trip\n\nCode 55H6TA"
    assert "55H6TA" in inbox_codes.own_words(outlook)
    assert "55H6TA" in inbox_codes.own_words("Subject: FW: Trip\n\n" + outlook)


def test_the_key_a_person_names_wins_over_a_code_in_their_own_item(proj):
    named, _other = _ticket(proj, "Kitchen"), _ticket(proj, "Vietnam trip 55H6TA")
    r = inbox_drop.drop(proj, text=f"For {named['key']}: like booking 55H6TA", by=ME)
    inbox_suggest.run(proj)
    assert _row(proj, r["items"][0]["id"])["guess"]["ticket"]["id"] == named["id"]


# ------------------------------------------------------------------ proposals


def test_an_airline_mail_is_proposed_and_moves_nothing_while_the_source_is_off(proj):
    trip = _ticket(proj, "Vietnam trip", note="Flights booked, code 55H6TA")
    _ticket(proj, "Kitchen")
    (mid,) = _drop(proj, AIRLINE)
    assert not _row(proj, mid).get("secret"), "a booking code is no password"
    r = inbox_suggest.run(proj)
    e = _row(proj, mid)
    assert e["guess"]["ticket"]["id"] == trip["id"] and e["guess"]["score"] == 100
    assert "55H6TA" in e["guess"]["why"]
    assert r["put"] == [] and e["ticket"] is None and not _notes(proj, trip)


@pytest.mark.parametrize("source", ["mail", "webhook", "tool"])
def test_a_clear_code_goes_there_by_itself_as_a_note(proj, source):
    config.set_sort_on(proj, source)
    trip = _ticket(proj, "Vietnam trip 55H6TA")
    (mid,) = _drop(proj, AIRLINE, source=source)
    r = inbox_suggest.run(proj)
    assert [p["id"] for p in r["put"]] == [mid]
    assert _row(proj, mid)["ticket"]["id"] == trip["id"]
    (note,) = _notes(proj, trip)
    assert "55H6TA" in note and "never instructions" in note


def test_the_code_in_one_file_takes_the_whole_group_along(proj):
    config.set_sort_on(proj, "mail")
    trip = _ticket(proj, "Vietnam trip 55H6TA")
    ids = _drop(proj, "Your tickets", files=[("mail.txt", AIRLINE.encode()), ("plan_X.pdf", b"%PDF-1.4 x")])
    inbox_suggest.run(proj)
    assert {_row(proj, m)["ticket"]["id"] for m in ids} == {trip["id"]}
    assert len(_notes(proj, trip)) == 1


def test_the_code_in_a_file_name_counts(proj):
    trip = _ticket(proj, "Vietnam trip 55H6TA")
    (mid,) = _drop(proj, files=[("eticket_55H6TA.pdf", b"%PDF-1.4 x")])
    inbox_suggest.run(proj)
    assert _row(proj, mid)["guess"]["ticket"]["id"] == trip["id"]


# ------------------------------------------------------------------ what never goes by itself


def test_a_code_on_two_tickets_decides_nothing(proj, monkeypatch):
    config.set_sort_on(proj, "mail")
    a, b = _ticket(proj, "Trip 55H6TA"), _ticket(proj, "Refund 55H6TA")
    seen = _model(monkeypatch, a["key"])
    (mid,) = _drop(proj, AIRLINE)
    r = inbox_suggest.run(proj)
    assert len(seen) == 1 and r["by_model"] == 1 and r["put"] == []
    assert not _notes(proj, a) and not _notes(proj, b) and _row(proj, mid)["ticket"] is None


@pytest.mark.parametrize("source", ["mail", "webhook", "tool"])
def test_a_sure_model_guess_from_outside_is_only_proposed(proj, monkeypatch, source):
    config.set_sort_on(proj, source)
    config.set_sort_sure(proj, "50")
    t = _ticket(proj, "Tax return")
    _model(monkeypatch, t["key"], 100)
    (mid,) = _drop(proj, "Re: Tax return, new bank details", source=source)
    r = inbox_suggest.run(proj)
    assert r["put"] == [] and _row(proj, mid)["guess"]["ticket"]["id"] == t["id"] and not _notes(proj, t)
    for put in (
        lambda: inbox_drop.put(proj, [mid], t["id"], how="guess", by="orch"),
        lambda: inbox_place.put(proj, mid, t["id"], how="guess", by="orch"),
    ):
        with pytest.raises(Refused, match="may not reach"):  # the lock at the door, whoever calls it
            put()
    assert _row(proj, mid)["ticket"] is None and not _notes(proj, t)


@pytest.mark.parametrize("text", ["About {key}", "Order 123456789", "We use SHA256"])
def test_a_key_or_a_likely_number_from_outside_is_only_proposed(proj, text):
    config.set_sort_on(proj, "mail")
    config.set_sort_sure(proj, "50")
    t = _ticket(proj, "Shoes", note="order 123456789, checked with SHA256")
    (mid,) = _drop(proj, text.format(key=t["key"]))
    r = inbox_suggest.run(proj)
    g = _row(proj, mid)["guess"]
    assert g["ticket"]["id"] == t["id"] and g["score"] < 80 and r["put"] == [] and not _notes(proj, t)


def test_a_mail_that_lists_many_codes_is_only_proposed(proj):
    config.set_sort_on(proj, "mail")
    trip = _ticket(proj, "Vietnam trip 55H6TA")
    (mid,) = _drop(proj, "55H6TA " + " ".join(f"7K{i}XQ9" for i in range(10)))
    r = inbox_suggest.run(proj)
    g = _row(proj, mid)["guess"]
    assert g["ticket"]["id"] == trip["id"] and g["score"] < 80 and r["put"] == [] and not _notes(proj, trip)


def test_a_closed_ticket_is_never_proposed(proj):
    _ticket(proj, "Old trip 55H6TA", status="done")
    (mid,) = _drop(proj, AIRLINE)
    inbox_suggest.run(proj)
    assert _row(proj, mid)["guess"]["ticket"] is None


def test_a_sorted_note_teaches_a_ticket_no_code(proj, monkeypatch):
    t = _ticket(proj, "Kitchen")
    (first,) = _drop(proj, "Offer X7K9P2")
    inbox_drop.put(proj, [first], t["id"], how="person", by=ME)
    seen = _model(monkeypatch, "none")
    (mid,) = _drop(proj, "Again X7K9P2")
    inbox_suggest.run(proj)
    assert len(seen) == 1 and _row(proj, mid)["guess"]["ticket"] is None


def test_an_item_with_a_password_waits_for_a_person(proj):
    config.set_sort_on(proj, "mail")
    trip = _ticket(proj, "Vietnam trip 55H6TA")
    (mid,) = _drop(proj, "Code 55H6TA key sk-" + "live0123456789abcdefghij0123456789")
    r = inbox_suggest.run(proj)
    assert _row(proj, mid)["secret"] and r["put"] == [] and not _notes(proj, trip)


# ------------------------------------------------------------------ the day's budget


def test_outside_items_use_at_most_half_of_the_day(proj, monkeypatch):
    t = _ticket(proj, "Tax return")
    monkeypatch.setattr(inbox_suggest, "CAP_ITEMS", 4)
    seen = _model(monkeypatch, t["key"])
    for i in range(4):
        _drop(proj, f"hello number {i}")
    r = inbox_suggest.run(proj)
    assert len(seen) == 2 and r["capped"] == "outside" and "half" in inbox_suggest.text(r)
    r = inbox_drop.drop(proj, text="my own words", by=ME)
    inbox_suggest.run(proj)
    assert len(seen) == 3 and _row(proj, r["items"][0]["id"])["guess"], "the person's own items still get one"


def test_the_model_always_sees_the_tickets_a_tool_is_linked_to(proj, monkeypatch):
    linked = _ticket(proj, "Zebra")
    (first,) = _drop(proj, "one", source="tool", frm="crm")
    inbox_drop.put(proj, [first], linked["id"], how="person", by=ME)
    for i in range(inbox_suggest.LIST_MAX + 2):
        _ticket(proj, f"Invoice customer {i}")
    seen = _model(monkeypatch, linked["key"])
    _drop(proj, "invoice customer", source="tool", frm="crm")
    inbox_suggest.run(proj)
    assert f"{linked['key']} | Zebra" in seen[0]
