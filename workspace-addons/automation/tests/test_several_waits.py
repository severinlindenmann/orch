"""ORCH-4656: a ticket can wait on several things at once; the add-on's wakers see every one of them."""

import json

from conftest import T, add_ticket, calls
from test_inbox import relay_on

from orch_automation.loop import Scheduler
from orch_automation.startwaits import due

HOOK = {"kind": "external", "ref": "wh_abcdefghij"}
TIME = {"kind": "time", "until": "2026-11-04T08:00:00Z"}


def test_the_time_pass_clears_only_the_time_wait(ws):
    add_ticket(ws, "t_both0001", status="waiting", waiting_on=TIME, waits=[HOOK, TIME])
    assert Scheduler(ws).tick(T(8, 1)) == ["t_both0001"]
    clear = next(c["args"] for c in calls(ws) if c["args"][:1] == ["wait"])
    assert clear == ["wait", "t_both0001", "--clear", "--until", TIME["until"]]  # never a full --clear


def test_a_webhook_finds_its_ticket_among_several_waits(ws):
    add_ticket(ws, "t_both0002", status="waiting", waiting_on=TIME, waits=[HOOK, TIME])
    relay_on(
        ws,
        [
            {
                "id": "m_8",
                "type": "webhook",
                "from": "webhook:wh_abcdefghij",
                "body": {"webhook_id": "wh_abcdefghij", "payload": "form sent"},
            }
        ],
    )
    assert Scheduler(ws).tick(T(7)) == ["t_both0002"]


def test_a_merged_pull_request_behind_a_time_wait_is_due():
    pr = {"kind": "pr", "ref": "https://github.com/o/r/pull/9"}
    rows = [
        {
            "id": "t_w1",
            "status": "waiting",
            "waiting_on": TIME,
            "waits": [TIME, pr],
            "refs": [{"url": pr["ref"], "status": "merged"}],
        },
        {
            "id": "t_w2",
            "status": "active",
            "waiting_on": None,
            "waits": [pr],
            "refs": json.loads(json.dumps([{"url": pr["ref"], "status": "merged"}])),
        },  # a run it woke works: not now
    ]
    assert due(rows, T(8)) == ["t_w1"]


def test_core_is_asked_about_a_run_a_restart_cut(tmp_path, monkeypatch):
    """ORCH-6868: with no task open too (a repeat, tasks not written yet); core decides."""
    from orch_automation import startwaits

    cut = {"t_cut00001", "t_asks0001"}
    monkeypatch.setattr(startwaits, "_restart_cut", lambda root, tid: tid in cut)
    row = {"started": True, "status": "active", "updated_at": "2026-11-04T08:00:00Z", "checklist": []}
    asks = {**row, "id": "t_asks0001", "questions": [{"id": "q1", "answer": None}]}
    rows = [{**row, "id": "t_cut00001"}, {**row, "id": "t_plain001"}, asks]
    assert startwaits.stopped(tmp_path, rows, T(9)) == ["t_cut00001@2026-11-04T08:00:00Z"]
    # an orderly shutdown: still Working with tasks open and no helper on record
    tasks = [{**r, "checklist": [{"id": "c1", "text": "step"}]} for r in rows]
    assert startwaits.stopped(tmp_path, tasks, T(9)) == ["t_cut00001@2026-11-04T08:00:00Z"]
