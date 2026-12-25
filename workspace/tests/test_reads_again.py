"""ORCH-5740: after a click on one ticket only that ticket's Review cards, answers and needs rows are read
again and put in their place (reads.review_again, reads.needs_again). The result is what the full lists say,
in their order."""

import json
import os

from orch import reads, tickets


def _full(root) -> dict:
    return {
        "cards": reads.answer(root, ["review", "list", "--json"])["cards"],
        "answered": reads.answer(root, ["review", "list", "--answered", "--json"]),
        "accepted": [],
    }


def _needs(root) -> list:
    return reads.answer(root, ["needs", "--json"])


def _new(run, title, *questions, status="active") -> str:
    code, out, err = run("ticket", "new", title, "--json")
    assert code == 0, err
    tid = json.loads(out)["id"]
    assert run("ticket", "status", tid, status)[0] == 0
    for q in questions:
        code, _, err = run("ask", tid, q, "--option", "Blue", "--option", "Green", "--recommend", "Blue")
        assert code == 0, err
    return tid


def test_one_ticket_read_again_gives_the_full_lists(proj, run, monkeypatch):
    first = _new(run, "Flyer", "Which colour?", "Which paper?")
    _new(run, "Poster", "Which size?")
    last = _new(run, "Leaflet", "How many?")
    held, needs = _full(proj), _needs(proj)
    assert len(held["cards"]) == 4 and [n for n in needs if n["ticket"] == first]
    kept = json.dumps([held, needs])

    def same(tid):
        got = reads.review_again(proj, held, tid)
        full = _full(proj)
        assert got["cards"] == full["cards"] and got["answered"] == full["answered"]
        assert reads.needs_again(proj, needs, tid) == _needs(proj)
        return got

    assert run("answer", first, "q1", "Blue")[0] == 0
    assert len(same(first)["cards"]) == 3
    assert json.dumps([held, needs]) == kept, "the held lists themselves are not changed"
    # back where it was: a new question on the ticket sorts among the others as the full list has it
    held, needs = _full(proj), _needs(proj)
    assert run("ask", last, "Which shop?", "--option", "A", "--option", "B")[0] == 0
    assert len(same(last)["cards"]) == 4
    # parked: its cards and rows leave
    held, needs = _full(proj), _needs(proj)
    assert run("ticket", "status", last, "open")[0] == 0
    assert last not in {c["ticket"] for c in same(last)["cards"]}


def test_one_ticket_read_again_opens_no_other_ticket(proj, run, monkeypatch):
    """The cost does not grow with the pile: a click once made every waiting card again (0.4 s for 60 cards on
    a quiet computer, 6 s on a busy one)."""
    ids = [_new(run, f"Ticket {i}", "Which colour?") for i in range(6)]
    held, needs = _full(proj), _needs(proj)
    opened, load = [], tickets.load
    monkeypatch.setattr(
        tickets, "load", lambda root, tid, *a, **k: opened.append(tid) or load(root, tid, *a, **k)
    )
    # a changed file, so nothing is answered from memory
    os.utime(proj / ".orch" / "tickets" / f"{ids[2]}.json")
    reads.review_again(proj, held, ids[2])
    reads.needs_again(proj, needs, ids[2])
    assert set(opened) == {ids[2]}
