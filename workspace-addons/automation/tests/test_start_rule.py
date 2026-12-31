"""ORCH-6253: every path of the loop that starts a helper for something that came in asks core's one rule
(orch.startrule). Each case starts a helper today; with its kind switched off in the rule nothing starts, so a
path that goes around the rule fails here."""

import json

import pytest
from conftest import T, add_ticket, runs_started
from orch import startrule
from test_inbox import _hook, relay_on

from orch_automation import fixcheck, loop, readpass
from orch_automation.loop import Scheduler
from orch_automation.runner import update_state

TID = "t_rule0001"
PH = "ph_abcdefgh"


def _msg(ws, **m):
    relay_on(ws, [{"id": "m_1", "body": {}, **m}])


def phone_ticket(ws):
    add_ticket(ws, TID, created_at="2026-11-04T07:59:00Z", ext={"relay": {"origin": "phone", "from": PH}})


def phone_text(ws):
    add_ticket(ws, TID, status="review")
    _msg(ws, type="text", **{"from": PH}, ticket=TID, note="added to T")


def queued(ws):
    add_ticket(ws, TID, status="ready")
    (ws / f"pending-{TID}").write_text(json.dumps(["p_1"]))


def peer_task(ws):
    add_ticket(ws, TID)
    (ws / "done-tickets.json").write_text(json.dumps({"m_1": TID}))
    _msg(ws, type="delegate", **{"from": "ws_a"}, allowed=True)


def peer_text(ws):
    add_ticket(ws, TID)
    relay_on(ws, [])
    (ws / "pickups.json").write_text(json.dumps([{"id": "m_1", "from": "ws_a", "ticket": TID}]))


def relay_answer(ws):
    add_ticket(ws, TID)
    _msg(ws, type="answer", **{"from": "ws_a"}, applied=True, ticket=TID)


def webhook(ws):
    add_ticket(ws, TID)
    relay_on(ws, [_hook("m_1", "wh_x", ticket=TID)])


def webhook_released(ws):
    add_ticket(ws, TID)
    relay_on(ws, [])
    (ws / "released.json").write_text(
        json.dumps([{"message": "m_1", "ticket": TID, "text": "x", "line": "y"}])
    )


def wait_over(ws):
    add_ticket(ws, TID, status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})


def repeat(ws):
    add_ticket(ws, TID, ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})


def report(ws):
    add_ticket(ws, TID)
    (ws / "diag-tickets.json").write_text(json.dumps({"opened": [{"ticket": TID, "start": True}]}))


def retry(ws):
    add_ticket(ws, TID)
    update_state(ws, TID, **{loop.RETRY: {"n": 1, "at": "2026-11-04T07:00:00Z", "runs": 0}})


def hold_over(ws):
    add_ticket(ws, TID)
    update_state(ws, TID, **{loop.HELD: "2026-11-04T07:00:00Z"})


def _question(**q):
    return [{"id": "q1", "kind": loop.KIND, "asked_at": "2026-11-04T07:00:00Z", "answer": None, **q}]


def pause_over(ws):
    add_ticket(ws, TID, questions=_question(text=f"{loop.FAILED}Automation is paused in this workspace."))


def try_again(ws):
    add_ticket(ws, TID, questions=_question(text=f"{loop.FAILED}x.", answer=loop.TRY_AGAIN))


CASES = [
    phone_ticket, phone_text, queued, peer_task, peer_text, relay_answer, webhook, webhook_released, wait_over,
    repeat, report, retry, hold_over, pause_over, try_again,
]  # fmt: skip


def _pass(ws, make, **automation):
    """One pass of the loop over what `make` laid down; automation: fields for the ticket's automation block."""
    make(ws)
    if automation:
        p = ws / f".orch/tickets/{TID}.json"
        t = json.loads(p.read_text())
        t.setdefault("ext", {}).setdefault("automation", {}).update(automation)
        p.write_text(json.dumps(t))
    (ws / f"ended-{TID}").write_text("")  # no helper runs there
    (ws / ".orch" / "config.toml").write_text("[diag]\nreport_tickets = true\n")
    Scheduler(ws).tick(T(8))
    return runs_started(ws)


@pytest.mark.parametrize("make", CASES, ids=lambda f: f.__name__)
def test_the_path_starts_a_helper_as_before(ws, make):
    assert _pass(ws, make) == [TID]


@pytest.mark.parametrize("make", CASES, ids=lambda f: f.__name__)
def test_the_path_starts_nothing_when_the_rule_says_no(ws, make, monkeypatch):
    kind = make.__name__
    monkeypatch.setitem(startrule.RULES, kind, startrule.Rule("x", never="switched off by the test"))
    assert _pass(ws, make) == []


# what a ticket whose automation is switched off here holds back today, and what it does not (step 2 settles it)
HOLDS = {queued, peer_text, webhook, repeat, report, retry, hold_over, pause_over}


@pytest.mark.parametrize("make", CASES, ids=lambda f: f.__name__)
def test_a_switched_off_ticket_holds_what_it_held_before(ws, make):
    assert _pass(ws, make, paused=True) == ([] if make in HOLDS else [TID])


def test_a_call_whose_ticket_was_closed_after_it_was_taken_never_starts_one_later(ws):
    """ORCH-6255: opened again weeks later, an old webhook call starts nothing; switched off, it waits."""
    webhook(ws)
    (ws / f"ended-{TID}").write_text("")
    p = ws / f".orch/tickets/{TID}.json"

    def ticket(status, paused=False):
        t = json.loads(p.read_text())
        t.update(status=status, ext={"automation": {"paused": paused}})
        p.write_text(json.dumps(t))

    s = Scheduler(ws)
    real = readpass.run
    with pytest.MonkeyPatch.context() as m:
        m.setattr(readpass, "run", lambda *a, **k: [])
        s.tick(T(8))  # taken onto the list, then the computer stopped
    ticket("open", paused=True)
    assert real(s, T(8, 1), [], relay=True) == []
    ticket("done")
    assert real(s, T(8, 2), [], relay=True) == []
    ticket("open")
    assert real(s, T(8, 3), [], relay=True) == [] and runs_started(ws) == []


def test_a_phone_ticket_whose_person_may_not_start_work_says_so_once(ws):
    phone_ticket(ws)
    (ws / ".orch" / "local").mkdir()
    (ws / ".orch" / "local" / "people.json").write_text("{}")
    (ws / "may-start.json").write_text(json.dumps({"ok": False, "why": "Bo may not start work here"}))
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and s.tick(T(8, 1)) == []
    t = json.loads((ws / f".orch/tickets/{TID}.json").read_text())
    said = [h["text"] for h in t["history"] if h["text"].startswith("No helper started")]
    line = "No helper started: Bo may not start work here. Someone who may start work can start it."
    assert said == [line] and t["ext"]["automation"]["phone_started"] is True


def test_a_phone_ticket_is_not_lost_when_a_pass_stops_before_its_start(ws, monkeypatch):
    """ORCH-6255: marked, then the computer went off: the next pass asks for the person again and starts it once."""
    phone_ticket(ws)
    (ws / f"ended-{TID}").write_text("")
    asked = []

    def stops(self, tid):
        asked.append(tid)
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(Scheduler, "_phone_person_may", stops)
        with pytest.raises(KeyboardInterrupt):
            Scheduler(ws).tick(T(8))
    assert runs_started(ws) == [] and asked == [TID]
    monkeypatch.setattr(Scheduler, "_phone_person_may", lambda self, tid: (asked.append(tid) or True, ""))
    assert Scheduler(ws).tick(T(8, 1)) == [TID] and asked == [TID, TID]
    assert Scheduler(ws).tick(T(8, 2)) == []


def test_a_phone_ticket_is_marked_before_its_person_is_asked(ws, monkeypatch):
    """An older automation that runs again finds the mark, so it never starts the ticket a second time."""
    phone_ticket(ws)
    seen = []

    def asked(self, tid):
        t = json.loads((ws / f".orch/tickets/{tid}.json").read_text())
        seen.append(((t.get("ext") or {}).get("automation") or {}).get("phone_started"))
        return True, ""

    monkeypatch.setattr(Scheduler, "_phone_person_may", asked)
    assert Scheduler(ws).tick(T(8)) == [TID] and seen == [True]


def test_a_wait_the_rule_holds_is_not_started_by_the_repeat_instead(ws, monkeypatch):
    monkeypatch.setitem(startrule.RULES, "wait_over", startrule.Rule("x", never="switched off by the test"))
    add_ticket(
        ws,
        TID,
        status="waiting",
        waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"},
        ext={"automation": {"recurring": True, "cron": "0 8 * * *"}},
    )
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []


def test_fix_now_and_try_again_stay_with_an_open_ticket(ws):
    """try_again covers both answers: on a finished ticket neither starts anything."""
    add_ticket(
        ws,
        TID,
        status="done",
        ext={"automation": {}},
        questions=_question(text=f"{loop.FAILED}x.", answer=fixcheck.FIX_NOW),
    )
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []
