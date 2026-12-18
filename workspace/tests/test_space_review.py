"""ORCH-4412: a Space's questions belong to that Space's Review. Every review card and needs-you item of a
ticket in a Space carries the Space; the counts split into the main Review's number (outside) and one per
Space; `orch review list` shows the cards outside Spaces plus one line per waiting Space, --space one
Space."""

import json

from orch import counts

BY = ("--by", "human:tester")


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


def asked(run, tid, text="Which one?"):
    assert run("ask", tid, text, "--option", "A", "--option", "B", *BY)[0] == 0


def setup(run, new_ticket):
    sp = ok(run, "space", "new", "World Trip 2027")["space"]
    trip = ok(run, "ticket", "new", "Flights", "--space", sp["id"])["id"]
    sub = ok(run, "ticket", "new", "Hostel", "--parent", trip)["id"]
    plain = new_ticket("Tax return")
    for tid in (trip, sub, plain):
        asked(run, tid)
    return sp, trip, sub, plain


def test_cards_and_items_carry_their_space_and_the_counts_split(proj, run, new_ticket):
    sp, trip, sub, plain = setup(run, new_ticket)
    cards = ok(run, "review", "list")["cards"]  # --json: every card, each with its space
    by = {c["ticket"]: c.get("space") for c in cards}
    assert by == {trip: sp["id"], sub: sp["id"], plain: None}
    need = counts.now(proj)["needs_you"]
    assert need["count"] == 3 and need["outside"] == 1 and need["spaces"] == {sp["id"]: 2}
    assert {i["ticket"]: i.get("space") for i in need["items"]} == by
    assert "space" not in cards[0]["card"]  # not part of the card or its digest


def test_review_list_text_keeps_space_cards_out_and_names_the_space(proj, run, new_ticket):
    sp, trip, sub, plain = setup(run, new_ticket)
    code, out, _ = run("review", "list")
    assert code == 0
    assert out.startswith("1 thing waits on you.")
    assert f"World Trip 2027 · 2 waiting (orch review list --space {sp['id']})" in out
    code, out, _ = run("review", "list", "--space", "World Trip 2027")
    assert code == 0 and out.startswith("2 things wait on you.")
    only = ok(run, "review", "list", "--space", sp["id"])["cards"]
    assert {c["ticket"] for c in only} == {trip, sub}
    assert len(ok(run, "review", "list", "--space", "all")["cards"]) == 3


def test_a_ticket_moved_out_of_its_space_takes_its_questions_along(proj, run, new_ticket):
    sp, trip, sub, plain = setup(run, new_ticket)
    ok(run, "space", "remove", sp["id"], trip)
    need = counts.now(proj)["needs_you"]
    assert need["outside"] == 3 and need["spaces"] == {}
    assert all("space" not in c for c in ok(run, "review", "list")["cards"])


def test_an_unknown_space_is_refused(proj, run, new_ticket):
    code, _, err = run("review", "list", "--space", "Nowhere")
    assert code == 2 and "no space called Nowhere" in err


def test_the_space_line_counts_what_has_no_card_too(proj, run, new_ticket):
    sp, trip, sub, plain = setup(run, new_ticket)
    data = json.loads((proj / ".orch" / "tickets" / f"{sub}.json").read_text(encoding="utf-8"))
    data["questions"] = []  # no question left: it waits only because its helper could not start
    data["status"], data["waiting_on"] = "waiting", {"start": True}
    (proj / ".orch" / "tickets" / f"{sub}.json").write_text(json.dumps(data), encoding="utf-8")
    code, out, _ = run("review", "list")
    assert code == 0 and f"World Trip 2027 · 2 waiting (orch review list --space {sp['id']})" in out
