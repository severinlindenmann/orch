"""ORCH-4909: 'Work for X waits' goes at the next look once there is room again or its time has passed, with nobody
asking again."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data
from test_routing import CREW, req

from orch_usage import asking, computer, routing, store, switching

SUB = {"main-tool": "anthropic"}
FULL = switcher_data(first=(100.0, 60.0), second=(100.0, 60.0), third=(100.0, 60.0))
ROOM = switcher_data(first=(42.0, 60.0), second=(100.0, 60.0), third=(100.0, 60.0))
AT = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)  # before every reset of the made-up switcher


@pytest.fixture
def full(cli, fake_switcher, ws):
    fake_switcher.answer(FULL)
    jrun(cli, "list")
    return fake_switcher


def _said(ws, words):
    return [h for h in store.history(ws) if h["what"] == words]


def _look(ws, minutes=1.0):
    return switching.look(ws, AT + timedelta(minutes=minutes))


def _start(ws, ext=None, **kw):
    return routing.decide(ws, req(ext, providers=SUB, **kw), at=AT)


def test_an_ask_that_gave_up_goes_when_there_is_room(full, ws):
    assert asking.ask(ws, "helpers", at=AT)["go"] is False
    _look(ws)
    assert "helpers" in routing.held(ws)  # still no room: it stays
    full.answer(ROOM)
    _look(ws, 2)
    assert routing.held(ws) == {} and routing.needs_rows(ws) == []
    _look(ws, 3)
    assert len(_said(ws, "room again for Helpers")) == 1


def test_a_closed_tickets_start_goes_when_there_is_room(full, ws):
    """The ticket was closed while it waited: its start is never asked again."""
    assert _start(ws, CREW("builder"), ticket="t_cccccc")["go"] is False
    _look(ws)
    assert routing.held(ws)["code"]["tickets"] == ["t_cccccc"]
    full.answer(ROOM)
    _look(ws, 2)
    assert routing.held(ws) == {} and len(_said(ws, "room again for Code")) == 1


def test_both_routes_end_with_one_history_line(full, ws):
    assert _start(ws)["go"] is False and asking.ask(ws, "helpers", at=AT)["go"] is False
    full.answer(ROOM)
    _look(ws)
    assert routing.held(ws) == {} and len(_said(ws, "room again for Helpers")) == 1


def test_a_wait_goes_when_its_time_has_passed(full, ws):
    until = store.utc_text(AT + timedelta(minutes=5))
    routing._hold(ws, "helpers", req(providers=SUB), "No room for Helpers: x.", until, AT)
    _look(ws, 4)
    assert "helpers" in routing.held(ws)
    _look(ws, 5.5)  # the numbers still say full: the time alone ends it
    assert routing.held(ws) == {} and len(_said(ws, "room again for Helpers")) == 1


def test_the_look_asks_for_the_same_start(full, ws):
    """Room on an account the waiting start cannot use is no room for it."""
    assert _start(ws, model="fable")["go"] is False
    store_path = routing._held_path(ws)
    kept = switching._read(store_path)["helpers"]["routes"]["start"]["asked"]
    assert kept["model"] == "fable" and kept["providers"] == SUB and "title" not in kept
    with store.change(ws) as (accounts, _rows):
        for a in accounts:
            if a["label"] == "first":
                a["rule"]["for"] = ["reviews"]
    full.answer(ROOM)
    _look(ws)
    assert "helpers" in routing.held(ws)


@pytest.mark.parametrize("route", ["start", "ask"])
def test_a_used_up_account_is_no_room_whatever_its_numbers_say(full, ws, monkeypatch, route):
    """ORCH-4784: the account said it is used up, its numbers still show room: the wait stays until it is not."""
    until = store.utc_text(AT + timedelta(hours=2))
    said = [{"agent": "main-tool", "account": n, "until": until} for n in ("first", "second", "TEAMCO")]
    monkeypatch.setattr(routing, "empty_now", lambda root, at: (said, SUB))
    full.answer(ROOM)
    if route == "start":
        assert _start(ws, empty=said)["go"] is False
    else:
        assert asking.ask(ws, "helpers", at=AT)["go"] is False
    _look(ws)
    assert "helpers" in routing.held(ws)
    said.clear()
    _look(ws, 2)
    assert routing.held(ws) == {}


def test_looking_starts_and_switches_nothing(full, cli, ws, monkeypatch):
    assert _start(ws)["go"] is False
    full.answer(ROOM)
    monkeypatch.setattr(routing, "_go", lambda *a, **k: pytest.fail("a look is not a start"))
    _look(ws)
    assert routing.held(ws) == {}


def test_numbers_that_cannot_be_read_are_not_room(full, ws, monkeypatch):
    assert _start(ws)["go"] is False and asking.ask(ws, "code", at=AT)["go"] is False

    def broken(**_kw):
        raise switching.cswap.ReaderError("no answer")

    monkeypatch.setattr(switching.cswap, "read", broken)
    _look(ws)
    assert set(routing.held(ws)) == {"helpers", "code"}


def test_a_wait_written_while_the_look_judged_stays(full, ws):
    assert _start(ws)["go"] is False
    old = routing.held(ws)["helpers"]["routes"]["start"]
    assert _start(ws, ticket="t_cccccc")["go"] is False
    routing._room_again(ws, "helpers", AT, seen=old)
    assert "helpers" in routing.held(ws)


def test_a_wait_kept_by_an_older_orch_goes_too(full, ws):
    assert _start(ws)["go"] is False
    data = routing.held(ws)
    data["helpers"].pop("routes")
    switching._write(routing._held_path(ws), data)
    _look(ws)
    assert "helpers" in routing.held(ws)
    full.answer(ROOM)
    _look(ws, 2)
    assert routing.held(ws) == {}


def test_a_wait_edited_by_hand_does_not_stop_the_look(full, ws):
    """held.json is a plain file (R1.3): a wait with no `until` left in it is ended by room, and breaks no look."""
    assert _start(ws)["go"] is False
    data = routing.held(ws)
    data["helpers"] = {"why": "No room for Helpers: x."}
    switching._write(routing._held_path(ws), data)
    _look(ws)
    assert "helpers" in routing.held(ws)
    full.answer(ROOM)
    _look(ws, 2)
    assert routing.held(ws) == {}


def test_a_workspace_that_follows_clears_its_own(full, ws, monkeypatch):
    assert asking.ask(ws, "helpers", at=AT)["go"] is False
    full.answer(ROOM)
    monkeypatch.setattr(computer.Switcher, "hold", lambda _self: False)
    monkeypatch.setattr(switching, "look", lambda *_a: pytest.fail("a follower does not look"))
    switching.run_forever(ws, once=True, clock=lambda: AT, log=lambda _m: None, active=lambda _r: True)
    assert routing.held(ws) == {}


def test_needs_says_the_title_once(full, cli, ws):
    assert _start(ws)["go"] is False
    code, out, _ = cli("needs")
    assert code == 0 and out.count("No room for Helpers") == 1
    assert "No room for Helpers: first: 5 hours 100% of 100%" in out


def _held_ticket(ws, ans):
    """The core's side of a held start: the ticket waits until the time Usage named."""
    from orch import startask, tickets

    tid = tickets.create(ws, "Write the flyer", by="human:t")["id"]
    startask.hold(ws, tid, startask.Wait("usage", ans["why"], ans["until"]))
    return tid


def _status(ws, tid):
    from orch import tickets

    return tickets.load(ws, tid)["status"]


def test_the_ticket_goes_on_at_the_look_that_finds_room(full, ws):
    """ORCH-6729: only the warning went; the ticket waited until Friday."""
    ans = _start(ws)
    tid = _held_ticket(ws, ans)
    assert ans["until"] and _start(ws, ticket=tid)["go"] is False
    _look(ws)
    assert _status(ws, tid) == "waiting"
    full.answer(ROOM)
    _look(ws, 2)
    assert _status(ws, tid) == "open" and routing.held(ws) == {}


def test_the_ticket_goes_on_too_when_another_start_found_the_room(full, ws):
    ans = _start(ws)
    tid = _held_ticket(ws, ans)
    _start(ws, ticket=tid)
    full.answer(ROOM)
    assert routing.decide(ws, req(providers=SUB), at=AT + timedelta(minutes=2))["go"] is True
    assert _status(ws, tid) == "waiting"
    _look(ws, 3)
    assert _status(ws, tid) == "open"


def test_room_for_another_model_does_not_lift_a_ticket_that_still_has_none(full, ws, monkeypatch):
    """ORCH-6729: the warning is one per kind of work, the question is the ticket's own."""
    ans = _start(ws)
    tid = _held_ticket(ws, ans)
    _start(ws, ticket=tid, model="fable")
    real = routing.decide
    asked = []

    def only_opus(root, request, at=None, probe=None, **kw):
        asked.append(request.get("model"))
        return (
            {"go": request.get("model") != "fable"} if probe else real(root, request, at, probe=probe, **kw)
        )

    monkeypatch.setattr(routing, "decide", only_opus)
    routing._room_again(ws, "helpers", AT)  # another ticket, on Opus, found room: the warning goes
    assert routing.held(ws) == {}
    routing._lift_waits(ws, AT)
    assert _status(ws, tid) == "waiting" and asked[-1] == "fable"
    monkeypatch.setattr(routing, "decide", lambda *_a, **_kw: {"go": True})
    routing._lift_waits(ws, AT)
    assert _status(ws, tid) == "open"
    routing._lift_waits(ws, AT)
    assert switching._read(computer.local_dir(ws) / routing.ASKING) == {}  # its question is forgotten
