"""R8.6: core refuses an automatic start over the daily cap per ticket. The loop must take that refusal as a failed
start: tried again by itself later (ORCH-4722), no retry on every pass, no question, and no second helper."""

import json

from conftest import T, add_ticket, runs_started

from orch_automation import orchcli
from orch_automation.loop import Scheduler

CAP_WORDS = "already ran 20 times on its own today"


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def failure_questions(ws, tid):
    return [q for q in tk(ws, tid)["questions"] if q.get("kind") == "automation:failure"]


def test_run_start_returns_the_cap_words_as_a_failure(ws):
    add_ticket(ws, "t_cap00001")
    (ws / "capped-t_cap00001").write_text("")
    res = orchcli.run_start(ws, "t_cap00001")
    assert res["result"] == "failed"
    assert CAP_WORDS in res["reason"] and "start it yourself" in res["reason"]


def test_capped_wake_asks_nothing_and_keeps_the_wait(ws):
    add_ticket(
        ws, "t_cap00002", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    (ws / "capped-t_cap00002").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == []
    assert s.tick(T(8, 1)) == []
    assert failure_questions(ws, "t_cap00002") == []
    said = [h["text"] for h in tk(ws, "t_cap00002")["history"] if CAP_WORDS in h["text"]]
    assert len(said) == 1 and "tried again by itself" in said[0]
    assert tk(ws, "t_cap00002")["waiting_on"] is not None
    assert runs_started(ws).count("t_cap00002") == 1


def test_capped_repeat_is_not_retried_every_pass(ws):
    add_ticket(ws, "t_cap00003", ext={"automation": {"recurring": True, "cron": "* * * * *"}})
    (ws / "capped-t_cap00003").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == []
    s.tick(T(8, 0).replace(second=50))
    assert runs_started(ws).count("t_cap00003") == 1
    assert failure_questions(ws, "t_cap00003") == []


def test_it_starts_by_itself_once_the_cap_is_gone(ws):
    add_ticket(
        ws, "t_cap00004", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    (ws / "capped-t_cap00004").write_text("")
    (ws / "ended-t_cap00004").write_text("")  # a start that failed leaves nothing running
    s = Scheduler(ws)
    s.tick(T(8))
    (ws / "capped-t_cap00004").unlink()
    assert s.tick(T(8, 4)) == []
    assert s.tick(T(8, 5)) == ["t_cap00004"]
    t = tk(ws, "t_cap00004")
    assert t["waiting_on"] is None and t["status"] == "active" and failure_questions(ws, "t_cap00004") == []
