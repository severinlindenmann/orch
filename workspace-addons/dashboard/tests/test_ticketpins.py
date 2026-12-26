"""ORCH-6227: pin a ticket, keep it in the live state after it is closed, and remember when it was last looked at."""

import json

import pytest

from orch_dashboard import actions, data, ticketpins

T1, T2 = "t_aaaaaa", "t_bbbbbb"
AT = "2026-12-20T10:00:00Z"
LATER = "2026-12-21T10:00:00Z"


def test_new_ticket_and_the_ticket_page_pin():
    assert "--pinned" not in actions.build_argv("ticket.new", {"title": "Party"})
    argv = actions.build_argv("ticket.new", {"title": "Party", "pinned": True})
    assert "--pinned" in argv and not any("human-review" in x for x in argv)  # a pin never says who reviews
    for on, flag in ((True, "--pinned=yes"), (False, "--pinned=no")):
        assert flag in actions.build_argv("ticket.edit", {"ticket": T1, "pinned": on})
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.edit", {"ticket": T1, "pinned": "yes"})


def test_seen_is_kept_forgotten_and_a_broken_file_is_empty(tmp_path):
    assert ticketpins.read(tmp_path) == {}
    ticketpins.set_seen(tmp_path, {T1: AT, T2: LATER})
    assert ticketpins.set_seen(tmp_path, {T1: None}) == {T2: LATER}
    assert ticketpins.read(tmp_path) == {T2: LATER}
    f = tmp_path / ".orch/run/dashboard/ticket-pins.json"
    for bad in ("{", "[]", '{"seen": 3}', json.dumps({"seen": {T1: 5, "../x": AT}})):
        f.write_text(bad, encoding="utf-8")
        assert ticketpins.read(tmp_path) == {}


def test_an_older_tab_never_moves_it_back_only_undo_does(tmp_path):
    ticketpins.set_seen(tmp_path, {T1: LATER})
    assert ticketpins.set_seen(tmp_path, {T1: AT}) == {T1: LATER}
    assert ticketpins.set_seen(tmp_path, {T1: AT}, back=True) == {T1: AT}


@pytest.mark.parametrize(
    "bad", [None, {}, [], {"../x": AT}, {T1: "soon"}, {T1: "2026-12-20T10:00:00"}, {T1: 5}]
)
def test_seen_takes_only_tickets_and_times(tmp_path, bad):
    with pytest.raises(ticketpins.BadSeen):
        ticketpins.set_seen(tmp_path, bad)
    assert not (tmp_path / ".orch").exists()


def test_the_op_needs_a_signed_in_person(tmp_path):
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, "orch", "ticket.seen", {"seen": {T1: AT}})
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "orch", "ticket.seen", {"seen": {T1: "soon"}}, session=True)
    code, _, out = actions.run_op(tmp_path, "orch", "ticket.seen", {"seen": {T1: AT}}, session=True)
    assert (code, out) == (200, {"seen": {T1: AT}})


def test_mark_says_when_it_was_looked_at_else_when_it_was_pinned(tmp_path):
    def ticket(tid, pinned_at=None, **more):
        lines = [{"at": pinned_at, "text": "Pinned"}] if pinned_at else []
        return {"id": tid, "created_at": "2026-12-01T00:00:00Z", "history": lines, "pinned": True, **more}

    ticketpins.set_seen(tmp_path, {T1: AT})
    rows = [ticket(T1), ticket(T2, LATER), ticket("t_cccccc"), {"id": "t_dddddd", "history": []}]
    ticketpins.mark(tmp_path, rows)
    assert [r.get("pin_seen") for r in rows] == [AT, LATER, "2026-12-01T00:00:00Z", None]
    again = [ticket(T1, LATER)]  # unpinned and pinned again after the last look: what came before is not new
    ticketpins.mark(tmp_path, again)
    assert again[0]["pin_seen"] == LATER


def test_a_pinned_ticket_stays_in_the_live_state_long_after_it_closed():
    old = "2020-01-01T00:00:00Z"
    row = {"status": "done", "updated_at": old, "done_at": old, "created_at": old}
    ids = data.live_ids([{"id": T1, **row, "pinned": True}, {"id": T2, **row, "pinned": False}])
    assert ids == [T1]


def test_a_pinned_row_keeps_more_of_what_happened():
    lines = [{"at": AT, "by": "agent:x", "text": f"line {i}"} for i in range(100)]
    row = {"id": T1, "title": "x", "status": "active", "checklist": [], "history": lines}
    few = len(data.slim_row(dict(row))["history"])
    many = len(data.slim_row({**row, "pinned": True})["history"])
    assert few < many == data.PINNED_TAIL
