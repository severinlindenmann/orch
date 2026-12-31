"""ORCH-5391: a workspace that already had sync on when orch learned to record waits and the status
(ORCH-5175, ORCH-5298) has own-lines files without them. A ticket set to Ready here is still started by the
dispatcher and a wait set here still fires: the history line that set it is recorded as made here. What came
through sync still starts nothing."""

import json

import pytest
from test_synced_ticket import _picked, _plant, on, starts, synced  # noqa: F401 - fixtures

from orch import dispatcher, history, renew, spaces_work, tend, tickets

ME = "human:tester"


def _older(root, *tids):
    """The own-lines files as an orch before the two changes wrote them."""
    for tid in tids:
        p = history._own_path(root, tid)
        d = json.loads(p.read_text(encoding="utf-8"))
        for k in ("waits", "asked", "status", "taken"):
            d.pop(k, None)
        p.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    history._OWN_CACHE.clear()


def _own(root, tid):
    return json.loads(history._own_path(root, tid).read_text(encoding="utf-8"))


def _rows(root):
    return [(r["ticket"], r["action"]) for r in tend._wakes(root)]


@pytest.fixture
def wakes(starts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(spaces_work, "start_or_line", lambda root, tid, by, agent=None: None)
    return starts


@pytest.fixture
def pair(synced):  # noqa: F811
    """A ticket set here to wait until another is done, which is done now."""
    other = tickets.create(synced, "The other", ME)
    t = tickets.create(synced, "Waits", ME)
    tickets.wait(synced, t["id"], None, f"ticket:{other['key']}", "agent:claude", event="done")
    tickets.set_status(synced, other["id"], "done", ME)
    return other["id"], t["id"]


# ------------------------------------------------------------------------------------- Ready


def test_tickets_set_to_ready_here_before_the_update_are_started(synced, on, starts):  # noqa: F811
    a = tickets.create(synced, "Made in To do", ME, ready=True)["id"]
    b = tickets.create(synced, "Moved to To do", ME)["id"]
    tickets.set_status(synced, b, "ready", ME)
    c = tickets.create(synced, "Patched", ME)
    tickets.patch(synced, c["id"], c["revision"], '{"status": "ready"}', ME)
    _older(synced, a, b, c["id"])
    assert sorted(_picked(synced)) == sorted([a, b, c["id"]])
    dispatcher.run(synced)  # one pass starts some of them, never all at once
    assert starts and {t for t, _ in starts} <= {a, b, c["id"]}


def test_a_ticket_whose_helper_stopped_here_before_the_update_is_still_ready(synced, on):  # noqa: F811
    t = tickets.create(synced, "Mine", ME, ready=True)["id"]
    tickets.mark_working(synced, t, "agent:claude", "Claude")
    tickets.agent_stopped(synced, t, "agent:claude")
    _older(synced, t)
    assert _picked(synced) == [t]


def test_a_write_after_the_update_keeps_it_and_records_it(synced, on):  # noqa: F811
    t = tickets.create(synced, "Mine", ME, ready=True)["id"]
    _older(synced, t)
    tickets.note_history(synced, t, ME, "A note")
    assert _own(synced, t)["status"] and _picked(synced) == [t]
    tickets.set_status(synced, t, "done", ME)
    _plant(synced, t, lambda d: d.update(status="ready"))  # sync opens it again
    assert _picked(synced) == []


def test_a_ticket_set_to_ready_through_sync_before_the_update_stays_held(synced, on, starts):  # noqa: F811
    silent = tickets.create(synced, "Only the status came", ME)["id"]
    line = {"at": "2099-01-01T00:00:00Z", "by": ME, "via": "cli", "text": "Status open -> ready"}
    named = tickets.create(synced, "Its line came too", ME)["id"]
    left = tickets.create(synced, "Ready here once, then Backlog", ME, ready=True)["id"]
    tickets.set_status(synced, left, "open", ME)
    cut = tickets.create(synced, "The same, its last line is gone", ME, ready=True)["id"]
    tickets.set_status(synced, cut, "open", ME)
    tidied = tickets.create(synced, "Working through sync, then put back here", ME)["id"]
    _plant(synced, tidied, lambda d: d.update(status="active"))
    tickets.agent_stopped(synced, tidied, "agent:claude")
    chat = tickets.create(synced, "A chat message reads like a move", ME)["id"]
    tickets.apply_op(
        synced, chat, lambda d: tickets.add_history(d, ME, "Status open -> ready", chat=True), by=ME
    )
    moved = tickets.create(synced, "Moved there and back through sync", ME, ready=True)["id"]
    tids = [silent, named, left, cut, tidied, chat, moved]
    _older(synced, *tids)
    for tid in (silent, left, chat):
        _plant(synced, tid, lambda d: d.update(status="ready"))
    _plant(synced, named, lambda d: d.update(status="ready", history=[*d["history"], line]))
    _plant(synced, cut, lambda d: d.update(status="ready", history=d["history"][:-1]))
    _plant(synced, moved, lambda d: d.update(history=[*d["history"], line]))
    assert _picked(synced) == []
    for tid in tids:
        assert dispatcher.why_not(synced, tickets.load(synced, tid)) == dispatcher.NOT_HERE
        tickets.note_history(synced, tid, ME, "A note")  # a write takes nothing over either
    assert dispatcher.run(synced)["started"] == [] and starts == []


# ------------------------------------------------------------------------------------- waits


def test_a_wait_set_here_before_the_update_fires(synced, pair, wakes):  # noqa: F811
    _, t = pair
    _older(synced, t)
    assert _rows(synced) == [(t, "wake")]
    tend.wakes(synced)
    assert [x for x, _ in wakes] == [t]


def test_a_wait_set_when_the_ticket_was_made_fires(synced):  # noqa: F811
    from orch import startwhen

    other = tickets.create(synced, "The other", ME)
    t = tickets.create(synced, "After it", ME, waiting_on=startwhen.value(other["id"], "done"))["id"]
    tickets.set_status(synced, other["id"], "done", ME)
    _older(synced, t)
    assert _rows(synced) == [(t, "wake")]


def test_a_time_said_as_tomorrow_is_still_the_one_set_here(synced, monkeypatch):  # noqa: F811
    """The line says "tomorrow 08:00"; it is read days later."""
    from datetime import timedelta

    from orch import net

    real = net._now()
    until = (real + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    t = tickets.create(synced, "Waits", ME)["id"]
    tickets.wait(synced, t, until, None, "agent:claude")
    _older(synced, t)
    monkeypatch.setattr(net, "_now", lambda: real + timedelta(days=5))
    now = tickets.load(synced, t)
    assert history.wait_here(synced, now, now["waiting_on"])
    later = {**now["waiting_on"], "until": "2020-01-01T00:00:00Z"}
    _plant(synced, t, lambda d: d.update(waiting_on=later))
    assert not history.wait_here(synced, tickets.load(synced, t), later)


def test_several_waits_set_here_all_count(synced, pair):  # noqa: F811
    _, t = pair
    third = tickets.create(synced, "A third", ME)
    tickets.wait(synced, t, None, f"ticket:{third['key']}", "agent:claude", also=True)
    _older(synced, t)
    now = tickets.load(synced, t)
    assert len(now["waits"]) == 2 and all(history.wait_here(synced, now, w) for w in now["waits"])


def test_a_wait_for_the_sign_in_set_here_before_the_update_goes_on(synced, starts, monkeypatch):  # noqa: F811
    from orch import adapters

    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")
    t = tickets.create(synced, "Answered while signed out", ME)["id"]
    assert tickets.wait_for_signin(synced, t, "The helper is signed out", ME)
    _older(synced, t)
    renew.go_on(synced, "claude")
    assert [x for x, _ in starts] == [t]


def test_a_wait_that_came_through_sync_before_the_update_starts_nothing(synced, pair, wakes):  # noqa: F811
    other, cleared = pair
    w = dict(tickets.load(synced, cleared)["waiting_on"])
    tickets.wait(synced, cleared, None, None, "agent:claude", clear=True)
    changed = tickets.create(synced, "Waits on something else", ME)["id"]
    tickets.wait(synced, changed, None, "external:the bank", "agent:claude")
    new = tickets.create(synced, "Never waited here", ME)["id"]
    _older(synced, cleared, changed, new)
    for tid in (cleared, changed, new):
        _plant(synced, tid, lambda d: d.update(status="waiting", waiting_on=w))
    assert sorted(_rows(synced)) == sorted((x, "synced") for x in (cleared, changed, new))
    tend.wakes(synced)
    assert wakes == []
