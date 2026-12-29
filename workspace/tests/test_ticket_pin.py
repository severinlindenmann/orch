"""ORCH-6227: pin a ticket to follow it; it stays pinned after it is closed, until it is unpinned."""

import json

from orch import ticketindex, tickets

ME = "human:tester"


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def texts(proj, tid):
    return [h["text"] for h in read(proj, tid)["history"]]


def test_a_ticket_is_not_pinned_unless_asked(proj, run, new_ticket):
    t = read(proj, new_ticket("Spring campaign"))
    assert "pinned" not in t and tickets.pinned(t) is False
    assert "Pinned" not in run("ticket", "show", t["id"])[1]


def test_new_with_pin_changes_nothing_else(proj, run, validate):
    code, out, err = run("ticket", "new", "Spring campaign", "--pinned", "--json", "--by", ME)
    assert code == 0, err
    t = read(proj, json.loads(out)["id"])
    validate(t)
    assert t["pinned"] is True and t["status"] == "open"
    assert "human_review" not in t  # a pin never touches who accepts the result
    assert "Pinned" in texts(proj, t["id"])
    assert "Pinned" in run("ticket", "show", t["id"])[1]


def test_pin_and_unpin_an_existing_ticket(proj, run, validate, new_ticket):
    tid = new_ticket("Board lanes")
    assert run("ticket", "edit", tid, "--pinned", "yes", "--by", ME)[0] == 0
    validate(read(proj, tid))
    assert read(proj, tid)["pinned"] is True and texts(proj, tid)[-1] == "Pinned"
    rev = read(proj, tid)["revision"]
    assert run("ticket", "edit", tid, "--pinned", "yes", "--by", ME)[0] == 0
    assert read(proj, tid)["revision"] == rev  # no change: no write, no second line
    assert run("ticket", "edit", tid, "--pinned", "no", "--by", ME)[0] == 0
    assert "pinned" not in read(proj, tid) and texts(proj, tid)[-1] == "Unpinned"


def test_a_stale_revision_is_refused(proj, run, new_ticket):
    tid = new_ticket("Board lanes")
    rev = read(proj, tid)["revision"]
    assert run("ticket", "edit", tid, "--due", "2027-01-05", "--by", ME)[0] == 0
    assert run("ticket", "edit", tid, "--pinned", "yes", "--if-revision", str(rev), "--by", ME)[0] != 0
    assert "pinned" not in read(proj, tid)


def test_it_stays_pinned_and_listed_after_it_is_closed(proj, run, new_ticket):
    keep, other = new_ticket("Follow me"), new_ticket("Small fix")
    tickets.set_pinned(proj, keep, True, ME)
    for tid in (keep, other):
        assert run("ticket", "status", tid, "dropped", "--by", ME)[0] == 0
    assert read(proj, keep)["pinned"] is True
    out = run("ticket", "list", "--pinned")[1]
    assert "Follow me" in out and "Small fix" not in out and "finished - show" not in out
    listed = json.loads(run("ticket", "list", "--pinned", "--json")[1])
    listed = listed["tickets"] if isinstance(listed, dict) else listed
    assert [t["id"] for t in listed] == [keep]
    assert {r["id"]: r["pinned"] for r in ticketindex.rows(proj)} == {keep: True, other: False}
    tickets.set_pinned(proj, keep, False, ME)  # a closed ticket can be unpinned too
    assert read(proj, keep)["status"] == "dropped"
    assert "No pinned tickets." in run("ticket", "list", "--pinned")[1]


def test_a_note_can_say_how_to_pin():
    """`--pin yes` reads as a PIN with its value, so orch would not save the text: the option is --pinned."""
    from orch import secretscan

    assert not secretscan.find("Pin it: orch ticket edit ORCH-12 --pinned yes, take it off: --pinned no")
