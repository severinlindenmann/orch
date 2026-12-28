"""ORCH-4722 (the owner picked the full version, 22 Dec 2026): a start that did not work is tried again by itself,
without a Try again card, and a Try again card that is outdated leaves by itself."""

import json
import os
import time
from datetime import timedelta

import pytest
from conftest import T, add_ticket, calls, runs_started
from test_inbox import _pickups, relay_on

from orch_automation import loop
from orch_automation.loop import Scheduler, ask_failure, script_worked
from orch_automation.runner import load_state, update_state

TID = "t_retry001"
WAIT = {"kind": "time", "until": "2026-11-04T08:00:00Z"}


def tk(ws, tid=TID):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def put(ws, tid=TID, **kw):
    (ws / f".orch/tickets/{tid}.json").write_text(json.dumps({**tk(ws, tid), **kw}))


def asks(ws):
    return [c["args"] for c in calls(ws) if c["args"][0] == "ask" and "--take-back" not in c["args"]]


def back(ws):
    return [c["args"] for c in calls(ws) if c["args"][0] == "ask" and "--take-back" in c["args"]]


@pytest.fixture
def capped(ws):
    add_ticket(ws, TID, status="waiting", waiting_on=WAIT)
    (ws / f"capped-{TID}").write_text("")
    (ws / f"ended-{TID}").write_text("")  # a start that failed leaves nothing running
    s = Scheduler(ws)
    assert s.tick(T(8)) == []
    return s


def test_each_try_comes_later_and_only_the_last_one_asks(ws, capped):
    at = T(8)
    for n, minutes in enumerate(loop.RETRY_MINUTES, 1):
        assert load_state(ws)[TID]["retry_start"]["n"] == n and asks(ws) == []
        capped.tick(at + timedelta(minutes=minutes - 1))
        assert len(runs_started(ws)) == n  # not before its time
        at += timedelta(minutes=minutes)
        capped.tick(at)
        assert len(runs_started(ws)) == n + 1
    assert len(asks(ws)) == 1 and load_state(ws)[TID]["retry_start"] is None
    assert len([h for h in tk(ws)["history"] if loop.AGAIN_LINE in h["text"]]) == 1


def test_a_restarted_loop_goes_on_with_the_plan(ws, capped):
    (ws / f"capped-{TID}").unlink()
    assert Scheduler(ws).tick(T(8, 5)) == [TID]


def test_a_try_an_add_on_holds_keeps_its_new_wait(ws, capped):
    """ORCH-4807 with ORCH-4722: core put the try in line, so the ticket keeps saying why it waits."""
    (ws / f"capped-{TID}").unlink()
    (ws / f"lined-{TID}").write_text("")
    assert capped.tick(T(8, 5)) == []
    assert tk(ws)["status"] == "waiting" and tk(ws)["waiting_on"]["hold"] == "monitor" and asks(ws) == []


@pytest.mark.parametrize("wrote", [False, True])
def test_a_try_that_a_restarted_loop_lost_sight_of_is_not_lost(ws, capped, wrote):
    (ws / f"capped-{TID}").unlink()
    assert capped.tick(T(8, 5)) == [TID]
    if wrote:
        put(ws, history=[*tk(ws)["history"], {"by": "agent:x", "text": "Wrote the export"}])
    assert Scheduler(ws).tick(T(8, 6)) == ([] if wrote else [TID])


def test_a_run_that_stops_at_once_counts_as_the_next_failure(ws, capped):
    (ws / f"capped-{TID}").unlink()
    assert capped.tick(T(8, 5)) == [TID]
    log = ws / f".orch/run/logs/{TID}-r1.log"
    os.utime(log, (time.time() + 2, time.time() + 2))
    capped.tick(T(8, 6))
    assert load_state(ws)[TID]["retry_start"]["n"] == 2 and asks(ws) == []


def test_a_run_that_went_on_ends_the_plan(ws, capped):
    (ws / f"capped-{TID}").unlink()
    capped.tick(T(8, 5))
    log = ws / f".orch/run/logs/{TID}-r1.log"
    os.utime(log, (time.time() + 60, time.time() + 60))
    capped.tick(T(8, 6))
    assert load_state(ws)[TID]["retry_start"] is None
    assert capped.tick(T(9)) == [] and len(runs_started(ws)) == 2


@pytest.mark.parametrize(
    "moved",
    [
        {"status": "done"},
        {"status": "review", "waiting_on": None},
        {"waiting_on": {"kind": "question", "ref": "q1"}},
        {"ext": {"automation": {"paused": True}}},
        {"runs": [{"id": "r_other1", "agent": "x", "started": "2026-11-04T08:02:00Z"}]},
    ],
)
def test_a_ticket_that_moved_on_is_left_alone(ws, capped, moved):
    (ws / f"capped-{TID}").unlink()
    put(ws, **moved)
    n = len(runs_started(ws))
    capped.retry_starts(T(8, 5), [])
    assert len(runs_started(ws)) == n and load_state(ws)[TID]["retry_start"] is None


def sync_on(ws):
    (ws / ".orch/.git").mkdir()  # the sync add-on's repository: sync is on here (history.sync_enabled)


def made_here(ws, **kinds):
    from orch import history

    assert history.remember(ws, TID, kinds)  # what core records for a wait or status set on this computer


@pytest.mark.parametrize("here", [True, False])
def test_with_sync_on_only_a_wait_set_here_is_tried_again(ws, here):
    """Issue 6374: the wake asked whether the wait was set on this computer, the next try did not."""
    sync_on(ws)
    add_ticket(ws, TID, status="ready")
    (ws / f"capped-{TID}").write_text("")
    (ws / f"ended-{TID}").write_text("")
    s = Scheduler(ws)
    s.now = T(8)
    assert s.start_run(TID, "a person started it", T(8)) == "failed"
    (ws / f"capped-{TID}").unlink()
    put(ws, status="waiting", waiting_on=WAIT)
    if here:
        made_here(ws, waits=[WAIT])
    n = len(runs_started(ws))
    assert s.retry_starts(T(8, 5), []) == ([TID] if here else [])
    assert len(runs_started(ws)) == n + here
    assert here or load_state(ws)[TID]["retry_start"] is None


@pytest.mark.parametrize("change, again", [(None, True), ("synced", False), ("here", True)])
def test_with_sync_on_a_status_the_sync_changed_ends_the_plan(ws, change, again):
    sync_on(ws)
    add_ticket(ws, TID, status="ready")  # it came through sync, and a person started it here
    (ws / f"capped-{TID}").write_text("")
    (ws / f"ended-{TID}").write_text("")
    s = Scheduler(ws)
    s.now = T(8)
    assert s.start_run(TID, "a person started it", T(8)) == "failed"
    (ws / f"capped-{TID}").unlink()
    if change:
        put(ws, status="open")
    if change == "here":
        made_here(ws, status=[tk(ws)])
    assert s.retry_starts(T(8, 5), []) == ([TID] if again else [])


@pytest.mark.parametrize(
    "why", ["This repeat came by sync and is not allowed on this computer yet", "No helper is set yet"]
)
def test_what_a_person_has_to_do_first_asks_at_once(ws, why):
    add_ticket(ws, TID, status="ready")
    Scheduler(ws).fail(TID, why)
    assert len(asks(ws)) == 1 and not load_state(ws).get(TID, {}).get("retry_start")


# ---- outdated Try again cards leave by themselves


def card(text, **kw):
    q = {"id": "q1", "text": text, "options": ["Try again", "Leave it"], "kind": "automation:failure"}
    return {**q, "answer": None, "asked_at": "2026-11-04T07:00:00Z", **kw}


@pytest.mark.parametrize(
    ("started", "gone"), [("2026-11-04T07:30:00Z", True), ("2026-11-04T06:30:00Z", False)]
)
def test_a_start_card_goes_once_a_helper_started_after_it(ws, started, gone):
    runs = [{"id": "r_1", "agent": "x", "started": started}]
    add_ticket(ws, TID, status="waiting", questions=[card("The helper could not start: x.")], runs=runs)
    Scheduler(ws).tick(T(8))
    assert bool(back(ws)) is gone


def test_a_script_card_goes_once_the_script_worked(ws):
    group = {"automation": {"group": {"nightly": "0 3 * * *", "nightly-two": "0 4 * * *"}}}
    text = "The script did not work: the script nightly-two stopped with exit code 1."
    add_ticket(ws, TID, questions=[card(text)], ext=group)
    script_worked(ws, TID, "nightly")
    assert back(ws) == []
    script_worked(ws, TID, "nightly-two")
    assert len(back(ws)) == 1


def test_a_fix_now_card_stays(ws):
    q = card("The script did not work: x.", options=["Fix now", "Try again", "Leave it"])
    add_ticket(ws, TID, questions=[q], ext={"automation": {"script": "nightly"}})
    script_worked(ws, TID, "nightly")
    assert back(ws) == []


def test_the_same_failure_left_as_it_is_is_not_asked_again_until_it_worked(ws):
    text = "The script did not work: the script nightly stopped with exit code 1."
    left = card(text, answer="Leave it", answered_at="2026-11-04T07:10:00Z")
    add_ticket(ws, TID, questions=[left], ext={"automation": {"script": "nightly"}})
    ask_failure(ws, TID, text)
    assert asks(ws) == []
    ask_failure(ws, TID, text.replace("code 1", "code 2"))  # another failure
    assert len(asks(ws)) == 1
    put(ws, questions=[left])
    update_state(ws, TID, worked="2026-11-04T07:30:00Z")
    ask_failure(ws, TID, text)
    assert len(asks(ws)) == 2


def test_a_yes_to_work_on_it_is_not_lost_when_the_start_was_refused(ws):
    """Two requests from another workspace got the person's yes, both starts were refused, and nothing ever ran."""
    relay_on(ws, [])
    add_ticket(ws, TID)
    (ws / f"capped-{TID}").write_text("")
    (ws / f"ended-{TID}").write_text("")
    _pickups(ws, [{"id": "m_1", "from": "ws_a", "ticket": TID, "general": False}])
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and asks(ws) == []
    (ws / f"capped-{TID}").unlink()
    assert s.tick(T(8, 5)) == [TID]


@pytest.mark.parametrize("ref, again", [("wh_order00001", 1), ("Mr Meier calls back", 0)])
def test_a_start_for_a_webhook_is_tried_again_while_the_ticket_still_waits_for_it(ws, ref, again):
    """ORCH-6226: a webhook call starts a ticket that goes on waiting for the webhook. When that start failed the
    ticket said it is tried again, but the wait dropped the plan. A new wait for something else still drops it."""
    add_ticket(ws, TID, status="waiting", waiting_on={"kind": "external", "ref": "wh_order00001"})
    (ws / f"capped-{TID}").write_text("")
    (ws / f"ended-{TID}").write_text("")
    s = Scheduler(ws)
    s.now = T(8)
    assert s.start_run(TID, "relay webhook m_1", T(8), "the order") == "failed"
    n = len(runs_started(ws))
    (ws / f"capped-{TID}").unlink()
    put(ws, waiting_on={"kind": "external", "ref": ref})
    s.retry_starts(T(8) + timedelta(minutes=loop.RETRY_MINUTES[0]), [])
    assert len(runs_started(ws)) == n + again
