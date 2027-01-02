"""ORCH-7035: a permanent ticket (kept open, or its repeat runs a script or makes sub-tickets) is never
finished work; a repeating report is, each run."""

import pytest

from orch import review, tickets
from orch.errors import Refused

PARKED = {"kind": "external", "ref": "permanent role, runs every 30 minutes"}


def make(proj, new_ticket, *, kept=False, ext=None, parked=False):
    tid = new_ticket("Release keeper")

    def op(t):
        t["summary"] = "The pass ran."
        t["status"] = "waiting" if parked else "active"
        t["waiting_on"] = dict(PARKED) if parked else None
        if kept:
            t["kept_open"] = True
        if ext:
            t["ext"] = {"automation": ext}

    tickets.apply_op(proj, tid, op, by=tickets.SYSTEM)
    return tid


@pytest.mark.parametrize(
    "how",
    [
        {"kept": True},
        {"ext": {"cron": "*/30 * * * *", "script": "x"}},
        {"ext": {"recurring": True, "group": {"x": "0 * * * *"}}},
        {"ext": {"recurring": True, "cron": "0 6 * * *", "each_run": "sub-ticket"}},
    ],
)
@pytest.mark.parametrize("status", ["done", "review"])
def test_a_helper_finishing_leaves_it_in_to_do(proj, new_ticket, how, status):
    tid = make(proj, new_ticket, **how)
    t = tickets.set_status(proj, tid, status, "agent:claude")
    assert t["status"] == "ready"


def test_it_goes_back_to_the_wait_it_was_parked_on(proj, new_ticket):
    tid = make(proj, new_ticket, kept=True, parked=True)
    tickets.apply_op(proj, tid, lambda t: t.update(status="active", waiting_on=None), by=tickets.SYSTEM)
    t = tickets.set_status(proj, tid, "done", "agent:claude")
    assert (t["status"], t["waiting_on"]) == ("waiting", PARKED)


def test_a_person_moving_it_to_to_do_ends_the_old_wait(proj, new_ticket):
    tid = make(proj, new_ticket, kept=True, parked=True)
    tickets.set_status(proj, tid, "ready", "human:tester")
    assert "rests_on" not in tickets.load(proj, tid)


def test_the_last_sub_ticket_does_not_send_it_to_review(proj, new_ticket):
    tid = make(proj, new_ticket, kept=True)
    kid = new_ticket("A card")
    tickets.set_parent(proj, kid, tid, "human:tester")
    waits = {"kind": "tickets", "ref": tid}
    tickets.apply_op(proj, tid, lambda t: t.update(status="waiting", waiting_on=waits), by=tickets.SYSTEM)
    tickets.set_status(proj, kid, "done", "human:tester")
    assert tickets.load(proj, tid)["status"] == "ready"


def test_a_stopped_helper_does_not_make_it_wait_for_sub_tickets(proj, new_ticket):
    tid = make(proj, new_ticket, kept=True)
    kid = new_ticket("A card")
    tickets.set_parent(proj, kid, tid, "human:tester")
    tickets.apply_op(
        proj, tid, lambda t: t.update(checklist=[{"id": "c1", "text": "x", "done": True}]), by=tickets.SYSTEM
    )
    assert tickets.agent_stopped(proj, tid, "agent:claude")
    assert tickets.load(proj, tid)["status"] == "ready"


def test_close_it_is_off_in_review(proj, new_ticket):
    tid = make(proj, new_ticket, kept=True)
    t = tickets.set_status(proj, tid, "review", "human:tester")
    card = review.check_card(t, proj)
    assert card["blocked"] == review.PERMANENT_BLOCKED
    assert card["suggest"] == "no"


def test_the_reviewer_never_closes_it(proj, new_ticket, monkeypatch):
    monkeypatch.setattr("orch.config.reviewer_on", lambda root: True)
    tid = make(proj, new_ticket, kept=True)
    tickets.set_status(proj, tid, "review", "human:tester")
    with pytest.raises(Refused, match="permanent"):
        tickets.accept_for_owner(proj, tid, "looks fine")


def test_an_old_wait_does_not_come_back_after_it_rested_in_to_do(proj, new_ticket):
    tid = make(new_ticket=new_ticket, proj=proj, kept=True, parked=True)
    for status in ("ready", "active"):
        tickets.apply_op(
            proj, tid, lambda t, s=status: t.update(status=s, waiting_on=None), by=tickets.SYSTEM
        )
    assert tickets.set_status(proj, tid, "done", "agent:claude")["status"] == "ready"


REPORT = {"recurring": True, "cron": "0 7 * * *"}  # a morning report: its helper writes it on the ticket


@pytest.mark.parametrize(
    "ext", [REPORT, {**REPORT, "paused": True}, {"recurring": False, "cron": "0 7 * * *"}]
)
def test_a_repeating_report_comes_to_review_and_can_be_closed(proj, new_ticket, ext):
    tid = make(proj, new_ticket, ext=ext)
    t = tickets.set_status(proj, tid, "done", "agent:claude")
    assert t["status"] == "review"
    assert "blocked" not in review.check_card(t, proj)


def test_a_repeating_report_still_waits_for_its_sub_tickets_then_comes_to_review(proj, new_ticket):
    tid = make(proj, new_ticket, ext=REPORT)
    kid = new_ticket("A part")
    tickets.set_parent(proj, kid, tid, "human:tester")
    assert tickets.set_status(proj, tid, "done", "agent:claude")["status"] == "waiting"
    tickets.set_status(proj, kid, "done", "human:tester")
    assert tickets.load(proj, tid)["status"] == "review"
