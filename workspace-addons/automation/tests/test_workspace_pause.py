"""R8.6: `orch pause` stops every start of the automation loop, and nothing due is used up while paused, so
`orch resume` starts it on the next pass. One case per way the loop starts something."""

import json

import pytest
from conftest import T, add_ticket, calls, runs_started
from orch import brake
from test_inbox import _pickups, relay_on
from test_loop import new_reports, report_setting

from orch_automation import scripts
from orch_automation.loop import Scheduler


def _wake(ws):
    add_ticket(
        ws, "t_wake0001", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T07:00:00Z"}
    )
    return "t_wake0001"


def _repeat(ws):
    add_ticket(ws, "t_rep00001", ext={"automation": {"recurring": True, "cron": "0 7 * * *"}})
    return "t_rep00001"


def _script_repeat(ws):
    add_ticket(
        ws, "t_scr00001", ext={"automation": {"recurring": True, "cron": "0 7 * * *", "script": "watch"}}
    )
    return "t_scr00001"


def _group_repeat(ws):
    add_ticket(
        ws,
        "t_grp00001",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "group": {"a": "0 7 * * *"}}},
    )
    return "t_grp00001"


def _phone_text(ws):
    add_ticket(ws, "t_phone001", created_at="2026-11-04T07:30:00Z", ext={"relay": {"origin": "phone"}})
    return "t_phone001"


def _queued_input(ws):
    add_ticket(ws, "t_queue001", status="ready")
    (ws / "ended-t_queue001").write_text("")
    (ws / "pending-t_queue001").write_text(json.dumps(["p_answer0001"]))
    return "t_queue001"


def _chat_text(ws):
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_chat0001").write_text("")
    return "t_chat0001"


def _relay_start(ws):
    add_ticket(ws, "t_made0001")
    (ws / "done-tickets.json").write_text(json.dumps({"m_1": "t_made0001"}))
    msg = {
        "id": "m_1",
        "type": "start",
        "from": "ws_a",
        "allowed": True,
        "body": {"key": "k", "text": "Do it"},
    }
    relay_on(ws, [msg])
    return "t_made0001"


def _peer_pickup(ws):
    relay_on(ws, [])
    add_ticket(ws, "t_move0001")
    (ws / "ended-t_move0001").write_text("")
    _pickups(ws, [{"id": "m_2", "from": "ws_a", "ticket": "t_move0001", "general": False}])
    return "t_move0001"


def _problem_report(ws):
    report_setting(ws)
    new_reports(ws, ("t_rpt00001", True))
    return "t_rpt00001"


def _try_again(ws):
    q = {"id": "q1", "text": "x", "options": ["Try again", "Leave it"], "kind": "automation:failure"}
    add_ticket(ws, "t_again001", questions=[{**q, "answer": "Try again", "answered_by": "human:s"}])
    return "t_again001"


PATHS = [
    _wake, _repeat, _script_repeat, _group_repeat, _phone_text, _queued_input, _chat_text, _relay_start,
    _peer_pickup, _problem_report, _try_again,
]  # fmt: skip


@pytest.fixture
def launched(monkeypatch):
    """Script starts, recorded instead of spawned (the script itself is tested in test_scripts)."""
    out = []

    def launch(root, tid, name, member=False):
        out.append(tid)
        return "started", None

    monkeypatch.setattr(scripts, "launch", launch)
    return out


def _questions(ws):
    return [
        q for p in (ws / ".orch/tickets").glob("t_*.json") for q in json.loads(p.read_text())["questions"]
    ]


@pytest.mark.parametrize("setup", PATHS, ids=[p.__name__.strip("_") for p in PATHS])
def test_pause_holds_every_loop_start_and_resume_starts_it(ws, launched, setup):
    tid = setup(ws)
    questions = _questions(ws)
    brake.pause(ws, "human:t")
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and s.tick(T(8, 1)) == []
    assert runs_started(ws) == [] and launched == []
    assert not any(c["args"][0] in ("relay", "diag", "wait") for c in calls(ws)), "nothing due is used up"
    assert _questions(ws) == questions, "a pause is not a failure: no question"
    assert brake.resume(ws)
    assert Scheduler(ws).tick(T(8, 2)) == [tid]
    assert [*runs_started(ws), *launched] == [tid]


def test_a_pause_does_not_hold_the_health_checks(ws):
    """They are what lifts the system keeper's pause on a full disk (doctorpass)."""
    brake.pause(ws, "agent:system-keeper", "Disk almost full")
    Scheduler(ws).tick(T(8))
    assert any(c["args"][:2] == ["doctor", "soon"] for c in calls(ws))


# W-043 (owner, 28 Nov): "Cards that need no person, and questions whose cause is gone".
PAUSED_Q = (
    "The helper could not start: Automation is paused in this workspace. Turn it back on with: orch resume."
)


def _failure(ws, tid, text, **kw):
    q = {"id": "q1", "text": text, "options": ["Try again", "Leave it"], "kind": "automation:failure"}
    return add_ticket(ws, tid, status="waiting", questions=[{**q, "answer": None}], **kw)


def test_w043_a_start_refused_by_the_pause_asks_nothing(ws):
    add_ticket(ws, "t_p0000001", status="ready")
    Scheduler(ws).fail(
        "t_p0000001", "Automation is paused in this workspace. Turn it back on with: orch resume."
    )
    assert [c for c in calls(ws) if c["args"][:1] == ["ask"]] == []
    Scheduler(ws).fail("t_p0000001", "the agent stopped within 10 seconds without doing anything")
    assert [c["args"][2] for c in calls(ws) if c["args"][:1] == ["ask"]] == [
        "The helper could not start: the agent stopped within 10 seconds without doing anything."
    ]


def test_w043_a_question_whose_cause_was_the_pause_closes_when_automation_runs_again(ws):
    _failure(ws, "t_p0000002", PAUSED_Q)
    _failure(ws, "t_p0000003", "The helper could not start: No agent found.")
    brake.pause(ws, "human:s")
    assert Scheduler(ws).tick(T(8)) == []  # still paused: nothing is closed, nothing starts
    assert [c for c in calls(ws) if "--take-back" in c["args"]] == []
    brake.resume(ws)
    assert Scheduler(ws).tick(T(8, 1)) == ["t_p0000002"]
    back = [c["args"] for c in calls(ws) if "--take-back" in c["args"]]
    assert [(a[1], a[a.index("--take-back") + 1]) for a in back] == [("t_p0000002", "q1")]
    assert runs_started(ws) == ["t_p0000002"]  # the start the pause held back, once
    import json as _json

    read = lambda tid: _json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())
    assert read("t_p0000002")["questions"][0]["answer"].startswith("Taken back: Automation runs again")
    assert (
        read("t_p0000003")["questions"][0]["answer"] is None
    )  # another cause: it still waits for the person
    assert Scheduler(ws).tick(T(8, 2)) == [] and runs_started(ws) == ["t_p0000002"]  # never twice


# ORCH-4353 (owner, 16 Dec): a start an add-on holds (Monitor: busy computer) asks nothing and starts once lifted.
def _lift(ws, tid):
    """What Monitor's lift does in core: the ticket is back where it was."""
    p = ws / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text())
    t["status"], t["waiting_on"] = "ready", None
    p.write_text(json.dumps(t))
    (ws / f"ended-{tid}").write_text("")  # no helper runs on it


def _asks(ws):
    return [c for c in calls(ws) if c["args"][:1] == ["ask"] and "--take-back" not in c["args"]]


def test_orch4353_a_held_start_asks_nothing_and_starts_once_the_hold_is_lifted(ws):
    _wake(ws)
    (ws / "held-t_wake0001").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == []
    assert _asks(ws) == [], "the ticket already shows why it waits: no question, no phone notice"
    assert runs_started(ws) == ["t_wake0001"]  # the attempt core held
    assert s.tick(T(8, 1)) == [] and runs_started(ws) == ["t_wake0001"], "still held: not tried again"
    (ws / "held-t_wake0001").unlink()
    _lift(ws, "t_wake0001")
    assert s.tick(T(8, 2)) == ["t_wake0001"]
    assert runs_started(ws) == ["t_wake0001"] * 2
    assert s.tick(T(8, 3)) == [] and runs_started(ws) == ["t_wake0001"] * 2, "never twice"
    assert not any("Not started" in c["args"][2] for c in _asks(ws))


def test_orch4353_a_held_repeat_starts_after_the_lift_and_a_closed_ticket_does_not(ws):
    tid = _repeat(ws)
    (ws / f"held-{tid}").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and _asks(ws) == []
    (ws / f"held-{tid}").unlink()
    _lift(ws, tid)
    assert s.tick(T(8, 1)) == [tid]
    _wake(ws)
    (ws / "held-t_wake0001").write_text("")
    s.tick(T(9))
    p = ws / ".orch" / "tickets" / "t_wake0001.json"
    t = json.loads(p.read_text())
    t["status"], t["waiting_on"] = "done", None  # the person closed it while it was held
    p.write_text(json.dumps(t))
    assert s.tick(T(9, 1)) == [] and runs_started(ws).count("t_wake0001") == 1  # only the held attempt


def test_orch4353_other_failures_still_ask_also_on_a_held_ticket(ws):
    hold = {"kind": "external", "ref": "Monitor: busy", "hold": "monitor"}
    add_ticket(ws, "t_h0000001", status="waiting", waiting_on=hold)
    Scheduler(ws).fail("t_h0000001", "This ticket already ran 20 times on its own today")
    assert [c["args"][2] for c in _asks(ws)] == [
        "The helper could not start: This ticket already ran 20 times on its own today."
    ]


def test_orch4353_an_old_held_question_is_taken_back_and_its_start_tried(ws):
    _failure(
        ws,
        "t_h0000002",
        "The helper could not start: Not started: Monitor: Processor overloaded: new helpers wait: "
        "This computer load_per_core 1.1.",
    )
    _failure(ws, "t_h0000003", "The helper could not start: Not started on altyca: the credit is empty.")
    (ws / "ended-t_h0000002").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == ["t_h0000002"]  # taken back, so the start it stood for is tried at once
    back = [c["args"] for c in calls(ws) if "--take-back" in c["args"]]
    assert [(a[1], a[a.index("--take-back") + 1]) for a in back] == [("t_h0000002", "q1")]
    read = lambda tid: json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())
    assert read("t_h0000002")["questions"][0]["answer"].startswith("Taken back: It starts by itself")
    assert read("t_h0000003")["questions"][0]["answer"] is None, "a refused credit still needs the person"
    assert s.tick(T(8, 1)) == [] and runs_started(ws) == ["t_h0000002"]  # never twice


def test_a_question_on_a_closed_ticket_is_never_taken_back(ws):
    """ORCH-4703: core refuses the take-back on a closed ticket, so it was tried again on every pass."""
    held = "The helper could not start: Not started: Monitor: Processor overloaded: new helpers wait."
    for tid, status, text in (("t_shut0001", "done", PAUSED_Q), ("t_shut0002", "dropped", held)):
        q = {"id": "q1", "text": text, "options": [], "kind": "automation:failure", "answer": None}
        add_ticket(ws, tid, status=status, questions=[q])
    Scheduler(ws).tick(T(8))
    assert [c for c in calls(ws) if "--take-back" in c["args"]] == []
