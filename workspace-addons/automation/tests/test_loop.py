import contextlib
import json
import os
import threading
import time
from datetime import UTC, datetime

import pytest
from conftest import T, add_ticket, calls, runs_started

from orch_automation import readpass
from orch_automation.loop import Scheduler
from orch_automation.runner import load_config, load_state


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def end_run(ws, tid, age=60):
    """The run is over; its log was last written `age` seconds after the start (os.utime)."""
    (ws / f"ended-{tid}").write_text("")
    log = ws / f".orch/run/logs/{tid}-r1.log"
    t = time.time() + age
    os.utime(log, (t, t))


def test_wake_starts_run_through_core_once(ws):
    add_ticket(
        ws, "t_wake001", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    assert s.tick(T(7, 59)) == []
    assert s.tick(T(8, 1)) == ["t_wake001"]
    cs = calls(ws)
    start = next(c for c in cs if c["args"][:2] == ["run", "start"])
    assert start["by"] == "agent:automation" and start["args"][:3] == ["run", "start", "t_wake001"]
    t = tk(ws, "t_wake001")
    assert t["waiting_on"] is None and t["status"] == "active"
    assert s.tick(T(8, 5)) == [] and runs_started(ws) == ["t_wake001"]
    assert load_state(ws)["t_wake001"]["last_wake"] == "2026-11-04T08:00:00Z"


def test_wait_cleared_only_after_run_start_worked(ws):
    """SA-15: a refused start leaves the wait in place."""
    (ws / "noagent").write_text("")
    add_ticket(
        ws, "t_wake002", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    assert s.tick(T(8)) == []
    t = tk(ws, "t_wake002")
    assert t["waiting_on"] is not None
    (q,) = t["questions"]
    assert q["kind"] == "automation:failure" and "No helper is set yet" in q["text"]
    assert "orch config" not in q["text"]  # never a command for a person (report r-1118-0907)
    assert q["options"] == ["Try again", "Leave it"]
    s.tick(T(8, 1))  # asked once, not again
    assert len(tk(ws, "t_wake002")["questions"]) == 1


def test_busy_ticket_is_pending_not_second_agent(ws):
    add_ticket(ws, "t_wake003", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    (ws / "busy-t_wake003").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8)) == []  # no new run was started
    assert tk(ws, "t_wake003")["waiting_on"] is None  # the wait is over; the running agent has it
    assert s.watch == {} and s.tick(T(8, 5)) == []


def test_a_woken_start_an_add_on_holds_keeps_its_new_wait_and_asks_nobody(ws):
    """ORCH-4807: core put it in line; the ticket keeps saying why it waits and is not shown as Working."""
    add_ticket(
        ws, "t_wake005", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    (ws / "lined-t_wake005").write_text("")
    assert Scheduler(ws).tick(T(8)) == []
    t = tk(ws, "t_wake005")
    assert t["status"] == "waiting" and t["waiting_on"]["hold"] == "monitor" and not t.get("questions")


def test_done_ticket_not_woken(ws):
    add_ticket(ws, "t_wake004", status="done", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    assert Scheduler(ws).tick(T(9)) == [] and runs_started(ws) == []


def test_recurring_cron_and_catch_up(ws):
    add_ticket(
        ws,
        "t_rec00001",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *"}},
    )
    s = Scheduler(ws)
    assert s.tick(T(8, 0, d=4)) == ["t_rec00001"]  # 3 missed days -> one run
    assert s.tick(T(8, 2, d=4)) == []
    assert load_state(ws)["t_rec00001"]["next_run"] == "2026-11-05T07:00:00Z"
    assert s.tick(T(7, 1, d=5)) == ["t_rec00001"]
    t = tk(ws, "t_rec00001")
    assert t["ext"]["automation"]["last_run"] == "2026-11-05T07:01:00Z"
    assert t["ext"]["automation"]["next_run"] == "2026-11-06T07:00:00Z"  # core's health checks read it


def test_a_done_repeat_reopened_for_its_run_still_saves_its_next_run(ws):
    """ORCH-395: the reopen and the start moved the ticket's revision on; the last/next run write used the old one,
    was refused without a word, and core's health checks then called the repeat stopped."""
    add_ticket(
        ws,
        "t_rec00010",
        status="done",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *"}},
    )
    assert Scheduler(ws).tick(T(7, 1, d=4)) == ["t_rec00010"]
    a = tk(ws, "t_rec00010")["ext"]["automation"]
    assert a["last_run"] == "2026-11-04T07:01:00Z"
    assert a["next_run"] == "2026-11-05T07:00:00Z"


def test_next_run_is_saved_in_the_repeat_s_time_zone(ws):
    add_ticket(
        ws,
        "t_rec00009",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "tz": "Europe/Zurich"}},
    )
    assert Scheduler(ws).tick(T(8, 0, d=4)) == ["t_rec00009"]
    assert tk(ws, "t_rec00009")["ext"]["automation"]["next_run"] == "2026-11-05T06:00:00Z"  # 07:00 in Zurich


def test_cron_busy_sets_last_run_no_pile_up(ws):
    add_ticket(ws, "t_rec00002", ext={"automation": {"recurring": True, "cron": "* * * * *"}})
    (ws / "busy-t_rec00002").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(8, 0)) == []
    assert tk(ws, "t_rec00002")["ext"]["automation"]["last_run"] == "2026-11-04T08:00:00Z"


def test_fast_fail_asks_nothing_and_is_not_retried_at_once(ws):
    add_ticket(ws, "t_fail0001", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    s = Scheduler(ws)
    assert s.tick(T(8)) == ["t_fail0001"]
    end_run(ws, "t_fail0001", age=2)  # ended after 2 s, wrote nothing on the ticket
    s.tick(T(8, 1))
    t = tk(ws, "t_fail0001")
    assert not t["questions"] and "10 seconds" in t["history"][-1]["text"]  # ORCH-4722: tried again by itself
    s.tick(T(8, 2))
    assert runs_started(ws) == ["t_fail0001"]  # not retried
    row = json.loads((ws / ".orch/addons/automation/runs.jsonl").read_text().splitlines()[0])
    assert row["exit"] == 1


def test_slow_or_busy_run_is_not_a_failure(ws):
    add_ticket(ws, "t_fail0002", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    s = Scheduler(ws)
    s.tick(T(8))
    end_run(ws, "t_fail0002", age=60)
    s.tick(T(8, 1))
    assert tk(ws, "t_fail0002").get("questions") == []


def _core_ended(ws, tid, **kw):
    """Core's own record of the run the fake `orch run start` made (tickets.run_started, run_ended)."""
    t = tk(ws, tid)
    run = {"id": "r_1", "agent": "claude", "started": "2026-11-04T08:00:05Z", "ended": "2026-11-04T08:01:05Z"}
    t["runs"] = [*(t.get("runs") or []), {**run, "minutes": 1, **kw}]
    t["history"].append({"at": run["ended"], "by": "agent:claude", "text": "The helper wrote a line"})
    (ws / f".orch/tickets/{tid}.json").write_text(json.dumps(t))


def _page(ws, now):
    from orch_automation.view import build

    tables = {b.get("title"): b["rows"] for b in build(ws, now)["blocks"] if b["type"] == "table"}
    return tables["Repeating"][0], [r["cells"]["result"] for r in tables["Recent starts"]]


def _repeat(ws, tid):
    ext = {"automation": {"recurring": True, "cron": "0 8 * * *", "tz": "UTC", "agent": "claude"}}
    add_ticket(ws, tid, ext=ext)
    s = Scheduler(ws)
    assert s.tick(T(8)) == [tid]
    return s


def test_a_repeats_helper_that_crashes_after_a_minute_is_shown_as_stopped(ws):
    """ORCH-5458: it ran longer than 10 seconds and wrote on the ticket, so the page said Done."""
    s = _repeat(ws, "t_crash001")
    end_run(ws, "t_crash001", age=60)
    _core_ended(ws, "t_crash001", failed=True)
    s.tick(T(8, 1))
    line = json.loads((ws / ".orch/addons/automation/runs.jsonl").read_text().splitlines()[0])
    assert line["exit"] == 1 and 59 <= line["took"] <= 61
    assert "worked" not in load_state(ws)["t_crash001"]  # a crash is no run that worked
    row, recent = _page(ws, T(9))
    assert recent == ["Stopped with an error"]
    assert row["cells"]["last"].startswith("Stopped \u00b7 ")
    assert row["subtitle"] == "Press Start now to try again. The helper stopped with an error."
    assert "Start now" in [a["label"] for a in row["actions"]]
    assert tk(ws, "t_crash001")["questions"] == []  # core's crash rule decides about a next start


def test_a_repeats_helper_that_ends_well_after_a_minute_is_done(ws):
    s = _repeat(ws, "t_crash002")
    end_run(ws, "t_crash002", age=60)
    _core_ended(ws, "t_crash002")
    s.tick(T(8, 1))
    row, recent = _page(ws, T(9))
    assert recent == ["Done in 1 min"] and row["cells"]["last"].startswith("Done \u00b7 ")
    assert row["subtitle"] == "claude"


def _recent(ws, now):
    from orch_automation.view import build

    (table,) = [b for b in build(ws, now)["blocks"] if b.get("title") == "Recent starts"]
    return [(r["cells"]["when"], r["cells"]["result"]) for r in table["rows"]]


def test_a_repeat_due_again_while_its_helper_works_is_one_row(ws, set_tz):
    """#6623: the planned time that found the run still going moved last_run on, and the page took it for a second
    start with the first one's result."""
    set_tz("UTC")
    ext = {"automation": {"recurring": True, "cron": "* * * * *", "tz": "UTC", "agent": "claude"}}
    add_ticket(ws, "t_twice001", ext=ext)
    s = Scheduler(ws)
    assert s.tick(T(8)) == ["t_twice001"]
    busy = ws / "busy-t_twice001"
    busy.write_text("")
    assert s.tick(T(8, 2)) == []
    assert tk(ws, "t_twice001")["ext"]["automation"]["last_run"] == "2026-11-04T08:02:00Z"
    assert [when for when, _ in _recent(ws, T(8, 2))] == ["Wed 08:00"]  # still going: the time it started
    end_run(ws, "t_twice001", age=60)
    _core_ended(ws, "t_twice001")
    s.check_watch()
    assert len((ws / ".orch/addons/automation/runs.jsonl").read_text().splitlines()) == 1
    assert _recent(ws, T(8, 3)) == [("Wed 08:00", "Done in 1 min")]
    busy.unlink()
    assert s.tick(T(8, 4)) == ["t_twice001"]  # a real second start has its own row
    assert [when for when, _ in _recent(ws, T(8, 4))] == ["Wed 08:04", "Wed 08:00"]


def test_a_crash_nobody_watched_stays_stopped_when_the_next_run_starts(ws):
    """ORCH-5458: after a restart of the loop (or Start now) no line is written when the helper ends: the page reads
    core's record, and the line the next start writes for that run says the same."""
    from orch_automation import roles

    _repeat(ws, "t_crash003")
    _core_ended(ws, "t_crash003", failed=True)  # the loop that watched it is gone
    row, recent = _page(ws, T(9))
    assert recent == ["Stopped with an error"] and row["cells"]["last"].startswith("Stopped \u00b7 ")
    assert roles.runs(ws, tk(ws, "t_crash003"))[-1]["words"] == "stopped early"
    roles.begin(ws, "t_crash003", "2026-11-05T08:00:00Z")
    (line,) = roles.run_lines(ws, "t_crash003")
    assert line["run"] == 1 and line["exit"] == 1


def test_a_crash_is_no_warning_any_more_once_a_later_run_worked(ws):
    from orch_automation import needs
    from orch_automation.runner import history

    add_ticket(ws, "t_crash004")
    history(ws, "t_crash004", "2026-11-04T08:00:00Z", 60, 1)
    assert len(needs.rows(ws, T(9))) == 1
    history(ws, "t_crash004", "2026-11-04T09:00:00Z", 60, 0)
    assert needs.rows(ws, T(10)) == []


def test_a_live_run_without_a_log_is_not_a_fast_fail(ws):
    """ORCH-3792: a live session's start answer has no log; one that ran an hour and wrote nothing on the ticket
    (the person answered in the terminal) is not 'stopped within 10 seconds'."""
    add_ticket(ws, "t_fail0005", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    s = Scheduler(ws)
    s.tick(T(8))
    s.watch["t_fail0005"].update(log=None, t0=time.time() - 3600)  # as core answers for a live session
    (ws / "ended-t_fail0005").write_text("")
    s.tick(T(9, 1))
    assert tk(ws, "t_fail0005").get("questions") == []
    row = json.loads((ws / ".orch/addons/automation/runs.jsonl").read_text().splitlines()[0])
    assert row["exit"] == 0 and row["took"] >= 3600


def test_try_again_runs_once_even_after_restart(ws):
    q = {
        "id": "q1",
        "text": "x",
        "options": ["Try again", "Leave it"],
        "kind": "automation:failure",
        "answer": "Try again",
        "answered_by": "human:s",
        "via": "web",
    }
    add_ticket(ws, "t_again001", questions=[q])
    assert Scheduler(ws).tick(T(8)) == ["t_again001"]
    assert tk(ws, "t_again001")["ext"]["automation"]["acted"] == ["q1"]
    assert Scheduler(ws).tick(T(8, 1)) == []  # a restart (new object) does not run it again
    assert runs_started(ws) == ["t_again001"]


def test_leave_it_runs_nothing_but_is_recorded(ws):
    q = {"id": "q1", "text": "x", "options": [], "kind": "automation:failure", "answer": "Leave it"}
    add_ticket(ws, "t_leave001", questions=[q])
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []
    assert tk(ws, "t_leave001")["ext"]["automation"]["acted"] == ["q1"]


def _lines(ws, tid):
    return [h["text"] for h in tk(ws, tid)["history"] if h["text"].startswith("Nothing was started")]


def _card(qid="q1", answer="what is the issue", **kw):
    options = ["Try again", "Leave it"]
    return {
        "id": qid,
        "text": "x",
        "options": options,
        "kind": "automation:failure",
        "answer": answer,
        "answered_by": "human:s",
        **kw,
    }


def test_an_answer_in_own_words_starts_nothing_and_says_so_once(ws):
    """ORCH-5046: before, such an answer was marked as handled without a word."""
    add_ticket(
        ws,
        "t_words001",
        questions=[_card()],
        ext={"automation": {"recurring": True, "cron": "0 3 1 1 *", "script": "boom"}},
    )
    add_ticket(ws, "t_words002", questions=[_card()])
    for m in (0, 1):  # the second pass (a restart) adds nothing
        assert Scheduler(ws).tick(T(8, m)) == [] and runs_started(ws) == []
    (line,) = _lines(ws, "t_words001")
    assert "q1" in line and "Try again" in line and "Start now" in line
    assert line.endswith("orch automation fix-failed on")
    (line,) = _lines(ws, "t_words002")  # no script: Helper check would not help
    assert "orch run start t_words002" in line and "fix-failed" not in line


def test_no_line_for_a_choice_a_card_taken_back_or_a_closed_ticket(ws):
    add_ticket(ws, "t_words003", questions=[_card(answer="Leave it")])
    add_ticket(ws, "t_words004", questions=[_card(answer="Taken back: x", taken_back={"reason": "x"})])
    add_ticket(ws, "t_words005", status="done", questions=[_card()])
    Scheduler(ws).tick(T(8))
    for tid in ("t_words003", "t_words004", "t_words005"):
        assert _lines(ws, tid) == [], tid


def test_an_old_card_is_never_acted_on_again_however_many_there_are(ws):
    """Only 50 handled cards were remembered: with one more, the oldest was handled again on every pass."""
    ids = [f"q{n}" for n in range(1, 52)]
    add_ticket(
        ws,
        "t_words006",
        questions=[_card(q) for q in ids],
        ext={"automation": {"acted": ids[:-1]}},
    )
    for m in (0, 1, 2):
        Scheduler(ws).tick(T(8, m))
    (line,) = _lines(ws, "t_words006")
    assert "q51" in line and tk(ws, "t_words006")["ext"]["automation"]["acted"] == ids


def test_one_answer_leads_to_exactly_one_run(ws):
    """review-49-50 F1: an answer from the relay is applied by the CLI; the loop starts one run, then not again."""
    add_ticket(ws, "t_ask00001", status="active")
    (ws / "ended-t_ask00001").write_text("")  # no run holds it (core could not pass the answer on)
    (ws / ".orch/secrets").mkdir(parents=True)
    (ws / ".orch/secrets/relay.json").write_text("{}")
    (ws / "inbox.json").write_text(
        json.dumps(
            [
                {
                    "id": "m_1",
                    "type": "answer",
                    "ticket": "t_ask00001",
                    "applied": True,
                    "body": {"question_id": "q1", "answer": "Yes"},
                }
            ]
        )
    )
    s = Scheduler(ws)
    assert s.tick(T(8, 0)) == ["t_ask00001"]
    (ws / "inbox.json").write_text("[]")  # the CLI marks it seen: it does not come again
    assert s.tick(T(8, 2)) == []
    assert runs_started(ws) == ["t_ask00001"]


def test_ticket_cannot_supply_a_command(ws):
    add_ticket(
        ws,
        "t_wake010",
        waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"},
        ext={"automation": {"agent": "rm -rf / {prompt}"}},
    )
    Scheduler(ws).tick(T(8))
    assert runs_started(ws) == ["t_wake010"]
    assert all("rm" not in " ".join(c["args"]) for c in calls(ws))


def test_invalid_ticket_id_skipped(ws):
    (ws / ".orch/tickets/t_bad.json").write_text(
        json.dumps({"id": "t_../../escape", "status": "open", "waiting_on": "2026-11-04T08:00:00Z"})
    )
    assert Scheduler(ws).tick(T(9)) == []


def test_not_recurring_flag_means_no_cron_run(ws):
    add_ticket(ws, "t_rec00004", ext={"automation": {"recurring": False, "cron": "* * * * *"}})
    assert Scheduler(ws).tick(T(8)) == []


def test_other_waits_are_not_woken(ws):
    add_ticket(ws, "t_wait0001", status="waiting", waiting_on={"kind": "question", "ref": "q1"})
    add_ticket(
        ws, "t_wait0002", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T09:00:00Z"}
    )
    assert Scheduler(ws).tick(T(8)) == []


def _wakes_calls(ws):
    return [c for c in calls(ws) if c["args"][:3] == ["run", "tend", "--wakes"]]


def test_a_start_after_wait_that_is_over_calls_core_once_per_pass(ws):
    """ORCH-4298: a ticket waiting on another ticket starts in every workspace: the pass asks core (run tend
    --wakes) only when such a wait is over, and reports what core started."""
    add_ticket(ws, "t_other001", status="active", key="PER-176")
    add_ticket(
        ws, "t_after001", status="waiting", waiting_on={"kind": "ticket", "ref": "per-176", "on": "done"}
    )
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and _wakes_calls(ws) == []  # still Working: no call at all
    add_ticket(ws, "t_other001", status="review", key="PER-176")
    assert s.tick(T(8, 1)) == [] and _wakes_calls(ws) == []  # it waits for Done, not Review
    add_ticket(ws, "t_other001", status="done", key="PER-176")
    (ws / "tend-wakes.json").write_text(
        json.dumps(
            {
                "paused": False,
                "queue": [],
                "actions": [{"ticket": "t_after001", "action": "wake", "done": True}],
            }
        )
    )
    assert s.tick(T(8, 2)) == ["t_after001"]
    (c,) = _wakes_calls(ws)
    assert c["by"] == "agent:automation"


def test_a_wait_core_did_not_start_is_asked_about_again_only_after_ten_minutes(ws):
    """The usage limit holds or a run is still on record: core starts nothing, so no new process every pass."""
    add_ticket(ws, "t_other002", status="done", key="PER-177")
    add_ticket(ws, "t_after002", status="waiting", waiting_on={"kind": "ticket", "ref": "PER-177"})
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and len(_wakes_calls(ws)) == 1
    s.tick(T(8, 1))
    s.tick(T(8, 9))
    assert len(_wakes_calls(ws)) == 1
    s.tick(T(8, 10))
    assert len(_wakes_calls(ws)) == 2


def test_a_started_ticket_whose_helper_is_gone_with_tasks_open_asks_core_to_continue_it(ws):
    """ORCH-5709: the helper ended with tasks open and the ticket stood in To do: the pass asks core, which
    continues it once. A plain To do ticket, one that asks, one only just stopped and one that stopped over
    a day ago ask nothing."""
    step = {"id": "c1", "text": "write it", "done": False, "evidence": []}
    gone = {"status": "ready", "started": True, "checklist": [step], "updated_at": "2026-11-04T07:58:00Z"}
    add_ticket(ws, "t_plain001", status="ready", checklist=[step], updated_at="2026-11-04T07:58:00Z")
    add_ticket(ws, "t_asked001", **{**gone, "questions": [{"id": "q1", "text": "?", "answer": None}]})
    add_ticket(ws, "t_fresh001", **{**gone, "updated_at": "2026-11-04T07:59:50Z"})
    add_ticket(ws, "t_old00001", **{**gone, "updated_at": "2026-11-02T07:00:00Z"})
    add_ticket(ws, "t_done0001", **{**gone, "checklist": [{**step, "done": True}]})
    add_ticket(ws, "t_work0001", **{**gone, "status": "active"})  # no dead helper on record: it works
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and _wakes_calls(ws) == []
    add_ticket(ws, "t_gone0001", **gone)
    (ws / "tend-wakes.json").write_text(
        json.dumps(
            {
                "paused": False,
                "queue": [],
                "actions": [{"ticket": "t_gone0001", "action": "continue", "done": True}],
            }
        )
    )
    assert s.tick(T(8)) == ["t_gone0001"] and len(_wakes_calls(ws)) == 1
    # core did nothing more (its row is for a person now): not a process every pass
    (ws / "tend-wakes.json").write_text(json.dumps({"paused": False, "queue": [], "actions": []}))
    s.tick(T(8, 1))
    s.tick(T(8, 2))
    assert len(_wakes_calls(ws)) == 2
    add_ticket(ws, "t_gone0001", **{**gone, "updated_at": "2026-11-04T08:04:00Z"})  # it stopped again later
    s.tick(T(8, 5))
    assert len(_wakes_calls(ws)) == 3


def _in_line(ws, tid, **more):
    d = ws / ".orch" / "run" / "pending"
    d.mkdir(parents=True, exist_ok=True)
    item = {"id": "i_1", "by": "agent:automation", "via": "slots", "text": "start", **more}
    (d / f"{tid}.jsonl").write_text(json.dumps(item) + "\n")


def test_the_line_for_a_free_place_is_looked_at_on_every_pass(ws):
    """ORCH-4787: a free helper place was filled only by the full pass, every 5 minutes."""
    add_ticket(ws, "t_line0001", status="ready")
    s = Scheduler(ws)
    s.tick(T(8))
    assert _wakes_calls(ws) == []  # nobody in line: no process
    _in_line(ws, "t_line0001")
    (ws / "tend-wakes.json").write_text(
        json.dumps({"paused": False, "queue": [{"ticket": "t_x"}], "actions": [{"action": "start"}]})
    )
    s.tick(T(8, 1))
    assert len(_wakes_calls(ws)) == 1 and s.line_moves is True  # more in line: the next pass comes sooner
    (ws / "tend-wakes.json").write_text(json.dumps({"paused": False, "queue": [{}], "actions": []}))
    s.tick(T(8, 2))
    assert len(_wakes_calls(ws)) == 2 and s.line_moves is False  # no place free: the usual minute
    _in_line(ws, "t_line0001", delivered_at="2026-11-04T08:02:00Z")
    s.tick(T(8, 3))
    assert len(_wakes_calls(ws)) == 2


def test_a_ticket_in_line_that_waits_for_a_time_asks_nothing(ws):
    add_ticket(
        ws, "t_line0002", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T09:00:00Z"}
    )
    _in_line(ws, "t_line0002")
    Scheduler(ws).tick(T(8))
    assert _wakes_calls(ws) == []


def test_due_start_waits():
    from orch_automation.startwaits import due

    now = T(8)
    rows = [
        {"id": "t_a", "key": "X-1", "status": "review"},
        {"id": "t_b", "status": "dropped"},
        {
            "id": "t_w1",
            "status": "waiting",
            "waiting_on": {"kind": "ticket", "ref": "X-1"},
        },  # old wait: Review
        {"id": "t_w2", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "t_a", "on": "done"}},
        {
            "id": "t_w3",
            "status": "waiting",
            "waiting_on": {"kind": "ticket", "ref": "t_b", "on": "done"},
        },  # asks
        {
            "id": "t_w4",
            "status": "waiting",
            "waiting_on": {"kind": "ticket", "ref": "Y-9", "at": "2026-11-04T07:00:00Z"},
        },
        {
            "id": "t_w5",
            "status": "waiting",
            "waiting_on": {"kind": "ticket", "ref": "Y-9", "at": "2026-11-02T07:00:00Z"},
        },
        {
            "id": "t_w6",
            "status": "waiting",
            "waiting_on": {"kind": "ticket", "ref": "X-1", "workspace": "ws_x"},
        },
        {"id": "t_w7", "status": "active", "waiting_on": {"kind": "ticket", "ref": "X-1"}},
        {
            "id": "t_w8",
            "status": "waiting",
            "waiting_on": {"kind": "pr", "ref": "https://github.com/o/r/pull/9"},
            "refs": [{"url": "https://github.com/o/r/pull/9", "status": "merged"}],
        },
        {
            "id": "t_w9",
            "status": "waiting",
            "waiting_on": {"kind": "pr", "ref": "https://github.com/o/r/pull/8"},
            "refs": [{"url": "https://github.com/o/r/pull/8", "status": "open"}],
        },
    ]
    # w4: unknown for an hour only; w6: another workspace's ticket (the relay event wakes it); w7: not waiting
    assert due(rows, now) == ["t_w1", "t_w3", "t_w5", "t_w8"]


def test_cli_run_once(ws):
    from orch_automation.cli import main

    add_ticket(ws, "t_wake008", waiting_on={"kind": "time", "until": "2020-01-01T00:00:00Z"})
    assert main(["--dir", str(ws), "run", "--once"]) == 0
    assert runs_started(ws) == ["t_wake008"]


def test_loop_exits_when_not_active(ws, capsys):
    """Off on OFF_READS reads in a row: the loop ends by itself, starts nothing meanwhile and says why."""
    from orch_automation.loop import OFF_READS, OFF_RECHECK

    (ws / "inactive").write_text("1")
    add_ticket(ws, "t_wake011", waiting_on={"kind": "time", "until": "2020-01-01T00:00:00Z"})
    waits = []

    def sleep(secs):
        assert len(waits) < OFF_READS, "kept running"
        waits.append(secs)

    Scheduler(ws).run_forever(sleep=sleep)
    assert waits == [OFF_RECHECK] * (OFF_READS - 1)
    assert runs_started(ws) == []
    assert "stopped" in (out := capsys.readouterr().out) and "turned off here" in out


def test_loop_keeps_running_through_a_passing_off(ws, capsys):
    """ORCH-2740: the add-on read off once (orch reinstalling itself during an update): the loop held its
    starts for that moment and then went on, instead of ending for hours until someone ran orch start."""
    (ws / "inactive").write_text("1")
    add_ticket(ws, "t_wake012", waiting_on={"kind": "time", "until": "2020-01-01T00:00:00Z"})
    waits = []

    def sleep(secs):
        waits.append(secs)
        if len(waits) == 1:
            assert runs_started(ws) == []  # nothing starts while it reads off
            (ws / "inactive").unlink()  # the update finished: on again
        elif len(waits) == 2:
            raise KeyboardInterrupt  # end the test after one normal pass

    try:
        Scheduler(ws).run_forever(sleep=sleep)
    except KeyboardInterrupt:
        pass
    assert runs_started(ws) == ["t_wake012"]
    assert "stopped" not in capsys.readouterr().out


def test_own_history_entries_do_not_hide_a_fast_fail(ws):
    """H1: the scheduler's own notes (wait cleared, status, run started) never count as work on the ticket."""
    add_ticket(
        ws, "t_fail0003", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    s.tick(T(8))
    end_run(ws, "t_fail0003", age=2)
    s.tick(T(8, 1))
    assert load_state(ws)["t_fail0003"]["retry_start"]["n"] == 1


def test_agent_note_makes_a_quick_run_fine(ws):
    add_ticket(ws, "t_fail0004", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    s = Scheduler(ws)
    s.tick(T(8))
    t = tk(ws, "t_fail0004")
    t["history"].append({"by": "agent:claude", "text": "done"})
    (ws / ".orch/tickets/t_fail0004.json").write_text(json.dumps(t))
    end_run(ws, "t_fail0004", age=2)
    s.tick(T(8, 1))
    assert tk(ws, "t_fail0004")["questions"] == []


def test_failed_start_is_not_retried_every_pass(ws):
    """H2: the wait stays (SA-15) but the wake is recorded, so only 'Try again' retries."""
    (ws / "noagent").write_text("")
    add_ticket(
        ws, "t_wake020", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    s.tick(T(8))
    s.tick(T(8, 1))
    assert runs_started(ws).count("t_wake020") == 1
    assert tk(ws, "t_wake020")["waiting_on"] is not None


def test_failed_cron_start_is_not_retried_every_pass(ws):
    (ws / "noagent").write_text("")
    add_ticket(ws, "t_rec00020", ext={"automation": {"recurring": True, "cron": "* * * * *"}})
    s = Scheduler(ws)
    s.tick(T(8))
    s.tick(T(8, 0).replace(second=50))
    assert runs_started(ws).count("t_rec00020") == 1


def test_leave_it_never_reasks_and_try_again_clears_the_wait(ws):
    (ws / "noagent").write_text("")
    add_ticket(
        ws, "t_wake021", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    s.tick(T(8))
    t = tk(ws, "t_wake021")
    t["questions"][0]["answer"] = "Leave it"
    (ws / ".orch/tickets/t_wake021.json").write_text(json.dumps(t))
    s.tick(T(8, 1))
    s.tick(T(8, 2))
    assert len(tk(ws, "t_wake021")["questions"]) == 1 and runs_started(ws).count("t_wake021") == 1
    # a second ticket: Try again with a working agent
    (ws / "noagent").unlink()
    add_ticket(
        ws,
        "t_wake022",
        status="waiting",
        waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"},
        questions=[
            {"id": "q1", "text": "x", "options": [], "kind": "automation:failure", "answer": "Try again"}
        ],
        ext={"automation": {}},
    )
    s.tick(T(8, 3))
    t = tk(ws, "t_wake022")
    assert t["waiting_on"] is None and t["status"] == "active"


def test_phone_answer_to_own_failure_question_starts_once(ws):
    add_ticket(
        ws,
        "t_ask00030",
        status="active",
        questions=[
            {"id": "q1", "text": "x", "options": [], "kind": "automation:failure", "answer": "Try again"}
        ],
    )
    (ws / ".orch/secrets").mkdir(parents=True)
    (ws / ".orch/secrets/relay.json").write_text("{}")
    (ws / "inbox.json").write_text(
        json.dumps(
            [
                {
                    "id": "m_1",
                    "type": "answer",
                    "ticket": "t_ask00030",
                    "applied": True,
                    "body": {"question_id": "q1", "answer": "Try again"},
                }
            ]
        )
    )
    Scheduler(ws).tick(T(8))
    assert runs_started(ws) == ["t_ask00030"]


def test_paused_repeat_does_not_start_runs(ws):
    from conftest import T, add_ticket, runs_started

    from orch_automation.loop import Scheduler

    add_ticket(ws, "t_rec00001", ext={"automation": {"recurring": True, "cron": "0 8 * * *", "paused": True}})
    Scheduler(ws).tick(T(9))
    assert runs_started(ws) == []


def test_a_finished_repeat_runs_again_and_is_opened(ws):
    """The agent set the repeating ticket to Done: the next planned run opens it again and starts."""
    add_ticket(
        ws,
        "t_rec00009",
        status="done",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "last_run": "2026-11-03T07:00:00Z"}},
    )
    add_ticket(ws, "t_done0001", status="done")  # a plain finished ticket stays finished
    s = Scheduler(ws)
    assert s.tick(T(7, 1)) == ["t_rec00009"]
    cs = [c["args"] for c in calls(ws)]
    assert ["ticket", "status", "t_rec00009", "open"] in [a[:4] for a in cs]
    assert not any(a[:3] == ["run", "start", "t_done0001"] for a in cs)


def test_a_ready_ticket_with_queued_input_gets_exactly_one_run(ws):
    """Only the automation host starts runs for queued input: a live session ended with a person's answer
    still waiting -> the ticket is Ready with that input queued -> one run, once per input item."""
    add_ticket(ws, "t_queue001", status="ready")
    (ws / "ended-t_queue001").write_text("")
    (ws / "pending-t_queue001").write_text(json.dumps(["p_answer0001"]))
    # a fresh Scheduler per pass: the fake run "ends" at once, which the fast-fail watch would report
    assert Scheduler(ws).tick(T(8)) == ["t_queue001"]
    assert Scheduler(ws).tick(T(8, 1)) == [] and Scheduler(ws).tick(T(8, 2)) == []  # same item: never again
    (ws / "pending-t_queue001").write_text(json.dumps(["p_answer0001", "p_message002"]))
    assert Scheduler(ws).tick(T(8, 3)) == ["t_queue001"]  # a new item: one more run
    starts = [c["args"] for c in calls(ws) if c["args"][:2] == ["run", "start"]]
    assert len(starts) == 2 and all("--mode" not in a for a in starts)


def test_input_held_by_a_person_stop_starts_no_run_until_new_input_arrives(ws):
    """`orch run stop` while a person's input waits: core holds those ids (stop_held_ids); the loop does not
    restart the ticket for them. A new input id (not held) starts one run as usual."""
    add_ticket(ws, "t_queue020", status="ready")
    (ws / "ended-t_queue020").write_text("")
    (ws / "pending-t_queue020").write_text(json.dumps(["p_answer0020"]))
    (ws / "stop-held-t_queue020").write_text(json.dumps(["p_answer0020"]))
    assert Scheduler(ws).tick(T(8)) == [] and Scheduler(ws).tick(T(8, 1)) == []
    assert runs_started(ws) == []
    (ws / "pending-t_queue020").write_text(json.dumps(["p_answer0020", "p_message021"]))
    assert Scheduler(ws).tick(T(8, 2)) == ["t_queue020"]
    assert runs_started(ws) == ["t_queue020"]


def test_held_ids_that_are_not_a_list_of_strings_hold_nothing(ws):
    """A stop_held_ids that is not a list (a string would match by substring) is no hold: the input starts."""
    add_ticket(ws, "t_queue030", status="ready")
    (ws / "ended-t_queue030").write_text("")
    (ws / "pending-t_queue030").write_text(json.dumps(["p_answer0030"]))
    (ws / "stop-held-t_queue030").write_text(json.dumps("p_answer0030 p_other"))
    assert Scheduler(ws).tick(T(8)) == ["t_queue030"]


def test_a_text_in_chat_starts_the_helper_once(ws):
    """The Chat's hidden ticket is in no list: core names it (orch chat status); the same queued-input rules
    apply (a person's text only, once per item, nothing while a run holds it)."""
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_chat0001").write_text("")
    assert Scheduler(ws).tick(T(8)) == ["t_chat0001"]
    (ws / "pending-t_chat0001").write_text(json.dumps([]))  # the helper read it
    assert Scheduler(ws).tick(T(8, 1)) == []  # same item: never again
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00002"]))
    assert Scheduler(ws).tick(T(8, 2)) == ["t_chat0001"]  # a new text: one more run
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001", "p_phone00002", "p_phone00003"]))
    (ws / "ended-t_chat0001").unlink()  # the helper is running: it reads the text itself
    assert Scheduler(ws).tick(T(8, 3)) == []
    (ws / "pending-t_chat0001").write_text(json.dumps([]))  # only agent input (core lists none): nothing
    (ws / "ended-t_chat0001").write_text("")
    assert Scheduler(ws).tick(T(8, 4)) == []


def test_a_chat_text_its_helper_never_read_gets_another_start_and_then_an_end(ws):
    """ORCH-6216: the helper started for a text ended before it read it (the computer restarted, the start hung).
    The text stayed marked as started, so Chat was silent for hours. It is tried again, 3 starts in all; one a
    person stopped is left alone; other tickets keep their one start per item."""
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_chat0001").write_text("")
    assert [Scheduler(ws).tick(T(8, m)) for m in range(6)] == [["t_chat0001"]] * 3 + [[]] * 3
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001", "p_phone00002"]))
    assert Scheduler(ws).tick(T(9)) == ["t_chat0001"]  # the next text is answered (its helper reads both)
    (ws / "stop-held-t_chat0001").write_text(json.dumps(["p_phone00001", "p_phone00002"]))
    assert Scheduler(ws).tick(T(9, 1)) == []


def poke(ws):
    (ws / ".orch" / "run").mkdir(parents=True, exist_ok=True)
    (ws / ".orch" / "run" / "chat.poke").touch()


def test_a_new_chat_text_starts_the_helper_without_waiting_for_a_pass(ws):
    """ORCH-6110: core touches the poke file; the quick start takes the text, and no pass takes it again."""
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_dash000001"]))
    (ws / "ended-t_chat0001").write_text("")
    s = Scheduler(ws)
    assert s.quick_chat() is False and runs_started(ws) == []  # nothing poked
    poke(ws)
    assert s.quick_chat() is True
    assert len(runs_started(ws)) == 1
    assert s.quick_chat() is False  # the poke is used up
    (ws / "pending-t_chat0001").write_text(json.dumps([]))  # the helper read it
    assert Scheduler(ws).tick(T(8)) == [] and len(runs_started(ws)) == 1


def test_the_running_loop_starts_a_poked_chat(ws):
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_dash000001"]))
    (ws / "ended-t_chat0001").write_text("")
    poke(ws)
    stop = threading.Event()
    thread = threading.Thread(target=Scheduler(ws).watch_chat, args=(stop,))
    thread.start()
    try:
        end = time.monotonic() + 30
        while not runs_started(ws) and time.monotonic() < end:
            time.sleep(0.05)
    finally:
        stop.set()
        thread.join(30)
    assert len(runs_started(ws)) == 1


def test_a_poke_starts_nothing_in_a_paused_chat_or_next_to_a_running_helper(ws):
    (ws / "chat-ticket").write_text("t_chat0002")
    (ws / "pending-t_chat0002").write_text(json.dumps(["p_dash000001"]))
    poke(ws)
    assert Scheduler(ws).quick_chat() is False  # a run holds it: it reads the text itself
    (ws / "ended-t_chat0002").write_text("")
    (ws / "chat-paused").write_text("")
    poke(ws)
    assert Scheduler(ws).quick_chat() is False and runs_started(ws) == []


def test_a_phone_text_in_a_space_chat_starts_its_lead_once(ws):
    """ORCH-4228: the lead's hidden ticket is in no list; core names it while a text from a phone waits. Also
    when the workspace has no Chat yet, and when sync was ever on."""
    (ws / ".orch" / "run" / "sync").mkdir(parents=True)
    (ws / "space-leads").write_text(json.dumps(["t_lead0001"]))
    (ws / "pending-t_lead0001").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_lead0001").write_text("")
    assert Scheduler(ws).tick(T(8)) == ["t_lead0001"]
    (ws / "pending-t_lead0001").write_text(json.dumps([]))  # the lead read it
    assert Scheduler(ws).tick(T(8, 1)) == []


def test_a_paused_chat_starts_no_helper(ws):
    (ws / "chat-ticket").write_text("t_chat0002")
    (ws / "chat-paused").write_text("")
    (ws / "pending-t_chat0002").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_chat0002").write_text("")
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []


def test_queued_input_on_a_running_or_not_ready_ticket_starts_nothing(ws):
    add_ticket(ws, "t_queue002", status="ready")  # a run holds it (no ended- file)
    (ws / "pending-t_queue002").write_text(json.dumps(["p_x00000001"]))
    add_ticket(ws, "t_queue003", status="waiting")
    (ws / "ended-t_queue003").write_text("")
    (ws / "pending-t_queue003").write_text(json.dumps(["p_x00000002"]))
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []


@pytest.mark.parametrize("status", ["review", "active", "open"])
def test_a_phone_text_another_reader_took_still_gets_its_helper(ws, status):
    """ORCH-6226: a helper's own `orch relay inbox` took the text first, so the inbox pass never saw it."""
    ext = {"relay": {"phone": True, "messages": ["m_ph0ne00001"]}}
    add_ticket(ws, "t_queue006", status=status, ext=ext)
    (ws / "ended-t_queue006").write_text("")
    (ws / "pending-t_queue006").write_text(json.dumps(["p_ph0ne00001"]))
    assert Scheduler(ws).tick(T(8)) == ["t_queue006"]
    assert Scheduler(ws).tick(T(8, 1)) == [] and len(runs_started(ws)) == 1


def test_other_queued_input_on_a_ticket_in_review_starts_nothing(ws):
    add_ticket(
        ws, "t_queue007", status="review", ext={"relay": {"phone": True, "messages": ["m_ph0ne00001"]}}
    )
    (ws / "ended-t_queue007").write_text("")
    (ws / "pending-t_queue007").write_text(json.dumps(["p_other00001"]))
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []


def test_agent_queued_input_starts_nothing(ws):
    """INVARIANT 2: core lists only a person's input; an agent's own queued input never reaches this pass."""
    add_ticket(ws, "t_queue004", status="ready")
    (ws / "ended-t_queue004").write_text("")
    (ws / "pending-t_queue004").write_text(json.dumps([]))  # core: an agent queued "continue" (not listed)
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []


def test_a_failed_start_gives_the_input_back_at_most_three_times(ws):
    add_ticket(ws, "t_queue005", status="ready")
    (ws / "ended-t_queue005").write_text("")
    (ws / "pending-t_queue005").write_text(json.dumps(["p_answer0005"]))
    (ws / "noagent").write_text("")  # every start fails
    for m in range(
        5
    ):  # (a failed start also asks the person; here the ticket is put back to Ready each time)
        t = json.loads((ws / ".orch/tickets/t_queue005.json").read_text())
        t.update(status="ready", questions=[])
        (ws / ".orch/tickets/t_queue005.json").write_text(json.dumps(t))
        Scheduler(ws).tick(T(8, m))
    assert runs_started(ws).count("t_queue005") == 3
    t = json.loads((ws / ".orch/tickets/t_queue005.json").read_text())
    assert sum("could not start a helper after 3 tries" in str(h.get("text")) for h in t["history"]) == 1
    (ws / "noagent").unlink()
    (ws / "pending-t_queue005").write_text(json.dumps(["p_answer0005", "p_answer0006"]))
    assert Scheduler(ws).tick(T(9)) == ["t_queue005"]  # a new item still starts


def test_the_marks_for_an_older_version_stay_few(ws):
    from orch_automation.runner import load_state, update_state

    update_state(ws, "t_queue006", queued_started=[f"p_old{n:06}" for n in range(300)])
    add_ticket(ws, "t_queue006", status="ready")
    (ws / "ended-t_queue006").write_text("")
    (ws / "pending-t_queue006").write_text(json.dumps(["p_a0000001"]))
    Scheduler(ws).tick(T(8))
    marks = load_state(ws)["t_queue006"]["queued_started"]
    assert marks[-1] == "p_a0000001" and len(marks) == 50


def test_a_ticket_started_this_pass_or_switched_off_is_skipped(ws):
    add_ticket(ws, "t_queue007", status="ready", ext={"automation": {"paused": True}})
    (ws / "ended-t_queue007").write_text("")
    (ws / "pending-t_queue007").write_text(json.dumps(["p_b0000001"]))
    s = Scheduler(ws)
    assert readpass.run(s, T(8), []) == []  # switched off
    add_ticket(ws, "t_queue008", status="ready")
    (ws / "ended-t_queue008").write_text("")
    (ws / "pending-t_queue008").write_text(json.dumps(["p_b0000002"]))
    assert readpass.run(s, T(8), ["t_queue008"]) == []  # already started this pass
    assert runs_started(ws) == []


def test_a_start_with_an_unknown_result_gives_the_ids_back(ws, monkeypatch):
    from orch_automation import orchcli

    monkeypatch.setattr(orchcli, "run_start", lambda *a, **k: {"result": "blocked"})
    add_ticket(ws, "t_queue009", status="ready")
    (ws / "ended-t_queue009").write_text("")
    (ws / "pending-t_queue009").write_text(json.dumps(["p_c0000001"]))
    Scheduler(ws).tick(T(8))
    from orch_automation.runner import load_state

    st = load_state(ws)["t_queue009"]
    assert st["queued_started"] == [] and st["queued_tries"] == {"p_c0000001": 1}


def test_orch_json_is_read_from_stdout_only(ws, tmp_path, monkeypatch):
    """Delta-8 (6): warnings on stderr never break the JSON."""
    import stat
    import sys

    from orch_automation import orchcli

    f = tmp_path / "orch-noisy"
    f.write_text(
        f"#!{sys.executable}\nimport sys\nprint('orch: a warning', file=sys.stderr)\nprint('{{\"ok\": true}}')\n"
    )
    f.chmod(f.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("ORCH_BIN", str(f))
    assert orchcli.call(ws, "run", "status", "t_x", by=False) == {"ok": True}


def test_input_a_busy_run_holds_starts_nothing_while_it_runs(ws):
    add_ticket(ws, "t_queue010", status="ready")
    (ws / "ended-t_queue010").write_text("")
    (ws / "pending-t_queue010").write_text(json.dumps(["p_d0000001"]))
    (ws / "busy-t_queue010").write_text("")  # the start finds a run holding it: "pending"
    Scheduler(ws).tick(T(8))
    (ws / "ended-t_queue010").unlink()  # that run keeps going
    for m in (10, 31, 45):
        Scheduler(ws).tick(T(8, m))
    assert runs_started(ws).count("t_queue010") == 1  # no new start while it runs


def test_a_capped_id_is_never_tried_or_said_again(ws):
    add_ticket(ws, "t_queue011", status="ready")
    (ws / "ended-t_queue011").write_text("")
    (ws / "pending-t_queue011").write_text(json.dumps(["p_e0000001"]))
    (ws / "noagent").write_text("")
    for m in range(6):
        t = json.loads((ws / ".orch/tickets/t_queue011.json").read_text())
        t.update(status="ready", questions=[])
        (ws / ".orch/tickets/t_queue011.json").write_text(json.dumps(t))
        Scheduler(ws).tick(T(8, m))
    t = json.loads((ws / ".orch/tickets/t_queue011.json").read_text())
    assert runs_started(ws).count("t_queue011") == 3
    assert sum("after 3 tries" in str(h.get("text")) for h in t["history"]) == 1


def test_input_a_run_left_unread_may_start_one_run_after_it_ended(ws):
    add_ticket(ws, "t_queue012", status="ready")
    (ws / "ended-t_queue012").write_text("")
    (ws / "pending-t_queue012").write_text(json.dumps(["p_f0000001"]))
    (ws / "busy-t_queue012").write_text("")
    Scheduler(ws).tick(T(8))  # pending: a run holds it
    (ws / "busy-t_queue012").unlink()  # that run ended without reading it
    assert Scheduler(ws).tick(T(8, 1)) == ["t_queue012"]  # given back, then exactly one run for it
    assert Scheduler(ws).tick(T(8, 2)) == []


def test_input_the_holding_run_read_starts_nothing(ws):
    add_ticket(ws, "t_queue013", status="ready")
    (ws / "ended-t_queue013").write_text("")
    (ws / "pending-t_queue013").write_text(json.dumps(["p_g0000001"]))
    (ws / "busy-t_queue013").write_text("")
    Scheduler(ws).tick(T(8))  # pending
    (ws / "busy-t_queue013").unlink()
    (ws / "pending-t_queue013").write_text(json.dumps([]))  # the run read it before it ended
    assert Scheduler(ws).tick(T(8, 1)) == [] and runs_started(ws).count("t_queue013") == 1


def test_an_unknown_status_changes_nothing(ws, monkeypatch):
    from orch_automation import orchcli
    from orch_automation.runner import load_state, update_state

    add_ticket(ws, "t_queue014", status="ready")
    (ws / "ended-t_queue014").write_text("")
    (ws / "pending-t_queue014").write_text(json.dumps(["p_h0000001"]))
    update_state(ws, "t_queue014", queued_started=["p_h0000001"], queued_held=["p_h0000001"])
    real = orchcli.call
    with monkeypatch.context() as m:
        m.setattr(
            orchcli, "call", lambda r, *a, **k: None if a[:2] == ("run", "to-read") else real(r, *a, **k)
        )
        assert Scheduler(ws).tick(T(8)) == []
    assert load_state(ws)["t_queue014"]["queued_held"] == ["p_h0000001"]
    assert Scheduler(ws).tick(T(8, 1)) == ["t_queue014"]


@pytest.mark.parametrize(
    ("old", "starts"),
    [
        ({"queued_started": ["p_old000001"]}, 0),  # a helper was started for it: not again
        (
            {"queued_started": ["p_old000001"], "queued_held": ["p_old000001"]},
            1,
        ),  # a run held it, and it ended
        ({"queued_tries": {"p_old000001": 3}}, 0),  # given up already
        ({"queued_tries": {"p_old000001": 1}}, 1),
        (
            {"queued_started": "p_old000001", "queued_held": 3, "queued_tries": []},
            1,
        ),  # damaged: holds nothing
    ],
)
def test_the_marks_of_an_older_automation_are_taken_over(ws, old, starts):
    """ORCH-6255: after the update nothing is started twice and nothing that waits is lost, also on later passes."""
    from orch_automation.runner import update_state

    add_ticket(ws, "t_queue015", status="ready")
    (ws / "ended-t_queue015").write_text("")
    (ws / "pending-t_queue015").write_text(json.dumps(["p_old000001"]))
    update_state(ws, "t_queue015", **old)
    for m in range(3):
        Scheduler(ws).tick(T(8, m))
    assert runs_started(ws).count("t_queue015") == starts
    (ws / "pending-t_queue015").write_text(json.dumps(["p_old000001", "p_new000001"]))
    assert Scheduler(ws).tick(T(8, 5)) == ["t_queue015"]  # what came after it still starts one


def test_an_answer_and_a_change_note_start_one_run(ws):
    """Two person items wait on the same Ready ticket (an answer and "ask for changes"): ONE run, both ids
    marked as started; the next pass starts nothing."""
    add_ticket(ws, "t_queue009", status="ready")
    (ws / "ended-t_queue009").write_text("")
    (ws / "pending-t_queue009").write_text(json.dumps(["p_answer0001", "p_changes001"]))
    assert Scheduler(ws).tick(T(8)) == ["t_queue009"]
    assert Scheduler(ws).tick(T(8, 1)) == []
    starts = [c["args"] for c in calls(ws) if c["args"][:2] == ["run", "start"]]
    assert len(starts) == 1


def test_the_automation_actor_name_is_the_one_core_never_holds_for():
    """N4: core's runs_live.AUTOMATION_BY (no hold, no hold clear) is this host's own actor."""
    from orch import runs_live

    from orch_automation import orchcli

    assert orchcli.BY == runs_live.AUTOMATION_BY


def test_a_text_in_chat_starts_the_helper_even_when_sync_was_ever_on(ws):
    """Owner feedback 14 Nov fb16: the Chat's hidden ticket is in no ticket list, and the "synced automation needs
    local approval" gate read that as "not approved" once sync had ever been on here: the helper never started."""
    (ws / ".orch" / "run" / "sync").mkdir(parents=True)  # a trace of sync: history.sync_enabled is True
    (ws / "chat-ticket").write_text("t_chat0001")
    (ws / "pending-t_chat0001").write_text(json.dumps(["p_phone00001"]))
    (ws / "ended-t_chat0001").write_text("")
    assert Scheduler(ws).tick(T(8)) == ["t_chat0001"]


def test_with_sync_on_an_unknown_ticket_is_refused_but_the_chat_ticket_is_not(ws):
    """Fail closed: a ticket the lookup does not return (list failed, or not found) is not approved; only the Chat
    ticket, by core's stored id, is exempt."""
    from orch_automation import orchcli

    (ws / ".orch" / "run" / "sync").mkdir(parents=True)
    (ws / "chat-ticket").write_text("t_chat0001")
    res = orchcli.run_start(ws, "t_other001", "hi")
    assert res["result"] == "failed" and "local approval" in res["reason"]
    assert orchcli.run_start(ws, "t_chat0001", "hi")["result"] == "started"


# -- the watchdog (core setting workflow.watchdog, ORCH-4655) ------------------------------------------------------


def watchdog_calls(ws):
    return [c["args"] for c in calls(ws) if c["args"][:2] == ["doctor", "watchdog"]]


def watchdog_on(ws):
    (ws / ".orch" / "config.toml").write_text("[workflow]\nwatchdog = true\n")


def test_the_watchdog_runs_only_with_the_setting_and_on_its_own_clock(ws):
    s = Scheduler(ws)
    s.cfg = load_config(ws)
    s.watchdog(T(8))
    assert watchdog_calls(ws) == []
    watchdog_on(ws)
    s.cfg = load_config(ws)
    s.watchdog(T(8))
    s.watchdog(T(8, 9))
    assert len(watchdog_calls(ws)) == 1
    s.watchdog(T(8, 10))
    assert len(watchdog_calls(ws)) == 2


def test_a_pass_that_crashes_is_told_to_the_watchdog(ws, monkeypatch):
    watchdog_on(ws)
    s = Scheduler(ws)

    def boom(now):
        s.cfg = load_config(ws)
        raise ValueError("bad  state")

    monkeypatch.setattr(s, "tick", boom)
    s.run_forever(once=True)
    assert watchdog_calls(ws)[0][2] == "--crashed=the automation round: ValueError: bad state"


def test_a_crash_is_kept_until_core_took_it(ws, monkeypatch):
    from orch_automation import orchcli

    watchdog_on(ws)
    s = Scheduler(ws)
    s.cfg = load_config(ws)
    answers = [None, {"skipped": "busy"}, {"problems": []}]
    monkeypatch.setattr(orchcli, "call", lambda *a, **k: answers.pop(0))
    s.note_crash("start-after waits", ValueError("x"))
    s.watchdog(T(8))
    s.watchdog(T(8, 10))
    assert s.crashed
    s.watchdog(T(8, 20))
    assert s.crashed == {}


# -- problem reports become tickets (core setting diag.report_tickets, ORCH-103) --------------------------------


def report_setting(ws, on=True, every=None):
    lines = ["[diag]", f"report_tickets = {'true' if on else 'false'}"]
    if every:
        lines += ["[automation]", f"reports_every = {every}"]
    (ws / ".orch" / "config.toml").write_text("\n".join(lines) + "\n")


def new_reports(ws, *rows):
    """What the next `orch diag tickets` says it opened (the fake orch answers it once)."""
    for tid, start in rows:
        add_ticket(ws, tid)
    (ws / "diag-tickets.json").write_text(
        json.dumps({"opened": [{"ticket": tid, "start": start} for tid, start in rows]})
    )


def diag_calls(ws):
    return [c for c in calls(ws) if c["args"][:2] == ["diag", "tickets"]]


def test_reports_need_the_setting(ws):
    new_reports(ws, ("t_rep0001", True))
    assert Scheduler(ws).tick(T(8)) == [] and diag_calls(ws) == []
    report_setting(ws, on=False)
    assert Scheduler(ws).tick(T(8)) == [] and diag_calls(ws) == []


def test_a_new_report_ticket_gets_one_helper_and_a_wish_none(ws):
    report_setting(ws)
    new_reports(ws, ("t_rep0001", True), ("t_wish001", False))
    s = Scheduler(ws)
    assert s.tick(T(8)) == ["t_rep0001"]
    assert diag_calls(ws)[0]["by"] is None  # core opens the tickets; no AI is asked
    assert s.tick(T(8, 5)) == [] and runs_started(ws) == ["t_rep0001"]
    assert load_state(ws)["t_rep0001"]["report_start"] == "tried"
    assert "t_wish001" not in load_state(ws)


def test_report_passes_are_spaced_by_reports_every(ws):
    report_setting(ws, every=600)
    s = Scheduler(ws)
    s.tick(T(8))
    s.tick(T(8, 5))
    assert len(diag_calls(ws)) == 1
    s.tick(T(8, 11))
    assert len(diag_calls(ws)) == 2


def test_at_most_two_report_helpers_per_pass_the_rest_next_pass(ws):
    report_setting(ws, every=1)
    new_reports(ws, ("t_rep0001", True), ("t_rep0002", True), ("t_rep0003", True))
    s = Scheduler(ws)
    assert s.tick(T(8)) == ["t_rep0001", "t_rep0002"]
    assert s.tick(T(8, 1)) == ["t_rep0003"]
    assert runs_started(ws) == ["t_rep0001", "t_rep0002", "t_rep0003"]


def test_a_waiting_report_ticket_survives_a_restart_and_a_closed_one_is_left(ws):
    report_setting(ws, every=1)
    new_reports(ws, ("t_rep0001", True), ("t_rep0002", True), ("t_rep0003", True))
    s = Scheduler(ws)
    s.tick(T(8))
    t = tk(ws, "t_rep0003")
    t["status"] = "dropped"
    (ws / ".orch/tickets/t_rep0003.json").write_text(json.dumps(t))
    assert Scheduler(ws).tick(T(8, 1)) == []  # a new scheduler (restart) reads what still waits
    assert load_state(ws)["t_rep0003"]["report_start"] == "skipped"
    assert runs_started(ws) == ["t_rep0001", "t_rep0002"]


def test_loop_asks_core_for_the_health_checks_once_a_minute_without_a_ticket(ws):
    """ORCH-104: the machine's health checks belong to no ticket. The loop asks core (`orch doctor soon`) on its
    own clock, also with no ticket at all, and at most once a minute; core decides whether a pass is due."""
    s = Scheduler(ws)
    s.tick(T(10, 0))
    s.tick(T(10, 0).replace(second=30))
    asked = [c for c in calls(ws) if c["args"][:2] == ["doctor", "soon"]]
    assert len(asked) == 1 and asked[0]["by"] is None
    s.tick(T(10, 1))
    assert len([c for c in calls(ws) if c["args"][:2] == ["doctor", "soon"]]) == 2


def test_loop_looks_at_skill_review_dates_once_an_hour_without_an_agent(ws):
    """ORCH-536: a skill whose review-by date passed gets a ticket from core (`orch skill review-due`, no AI). The
    loop asks once an hour, with no ticket of its own, and starts no run for it."""
    s = Scheduler(ws)
    assert s.tick(T(10, 0)) == []
    s.tick(T(10, 30))
    asked = [c for c in calls(ws) if c["args"][:2] == ["skill", "review-due"]]
    assert len(asked) == 1 and asked[0]["by"] is None
    s.tick(T(11, 0))
    assert len([c for c in calls(ws) if c["args"][:2] == ["skill", "review-due"]]) == 2
    assert runs_started(ws) == []


def test_loop_asks_core_for_the_nightly_triage_once_an_hour_and_not_while_paused(ws):
    """ORCH-4983: core tidies the ticket list by rule once a night and decides when; the loop only asks."""
    s = Scheduler(ws)

    def asked():
        return [c for c in calls(ws) if c["args"][:2] == ["triage", "--nightly"]]

    s.tick(T(10, 0))
    s.tick(T(10, 30))
    assert len(asked()) == 1 and asked()[0]["by"] is None
    (ws / ".orch" / "run").mkdir(parents=True, exist_ok=True)
    (ws / ".orch" / "run" / "paused.json").write_text("{}")
    s.tick(T(11, 30))
    assert len(asked()) == 1
    (ws / ".orch" / "run" / "paused.json").unlink()
    s.tick(T(11, 31))
    assert len(asked()) == 2 and runs_started(ws) == []


def test_failed_wake_start_is_retried_a_few_times_then_left(ws):
    """ORCH-255: a passed wake time must not leave the ticket without a helper after one failed start."""
    (ws / "noagent").write_text("")
    add_ticket(
        ws, "t_wake021", status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    s.tick(T(8))
    assert load_state(ws)["t_wake021"]["wake_tries"] == 0
    s.tick(T(8, 3))  # too soon
    assert load_state(ws)["t_wake021"]["wake_tries"] == 0
    (ws / "ended-t_wake021").write_text("")  # no run holds the ticket
    for minute in (6, 12, 18, 24, 30):
        s.tick(T(8, minute))
    assert load_state(ws)["t_wake021"]["wake_tries"] == 3  # three retries, then only Try again / Continue
    (ws / "noagent").unlink()
    assert s.tick(T(9)) == []  # left alone: a person presses Continue


def _limit_note(ws, tids, reset_at):
    d = ws / ".orch" / "run"
    d.mkdir(parents=True, exist_ok=True)
    (d / "limit-stop.json").write_text(
        json.dumps({"until": reset_at.timestamp(), "tickets": {t: {"at": 0} for t in tids}})
    )


def test_limit_stop_waits_until_reset_then_starts_once(ws):
    """ORCH-1786: a helper stopped by the usage limit waits (time wait) and is started once after the reset."""
    add_ticket(ws, "t_lim001", status="active")
    _limit_note(ws, ["t_lim001"], T(10))
    (ws / "ended-t_lim001").write_text("")
    s = Scheduler(ws)
    assert s.tick(T(9)) == []
    t = tk(ws, "t_lim001")
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "time", "until": "2026-11-04T10:02:00Z"}
    # ORCH-5711: core said it as it noted the stop; the same news a second time, in UTC, is not written
    assert not any("usage limit" in h["text"] for h in t["history"])
    assert s.tick(T(9, 30)) == [] and runs_started(ws) == []  # not before the reset
    assert s.tick(T(10, 3)) == ["t_lim001"]
    assert tk(ws, "t_lim001")["waiting_on"] is None
    assert s.tick(T(10, 10)) == [] and runs_started(ws) == [
        "t_lim001"
    ]  # once, even with the note still there


def test_each_stopped_ticket_waits_for_its_own_account(ws):
    """ORCH-4784: the Codex ticket waited for the weekly reset of Claude. Core is asked first: it may start a
    ticket on another account at once."""
    for tid in ("t_lim005", "t_lim006"):
        add_ticket(ws, tid, status="active")
        (ws / f"ended-{tid}").write_text("")
    _limit_note(ws, [], T(10))
    holds = {"claude|": {"until": T(20).timestamp()}, "codex|": {"until": T(10).timestamp()}}
    noted = {"t_lim005": {"at": 0, "source": "claude|"}, "t_lim006": {"at": 0, "source": "codex|"}}
    (ws / ".orch" / "run" / "limit-stop.json").write_text(json.dumps({"holds": holds, "tickets": noted}))
    s = Scheduler(ws)
    s.tick(T(9))
    assert tk(ws, "t_lim005")["waiting_on"]["until"] == "2026-11-04T20:02:00Z"
    assert tk(ws, "t_lim006")["waiting_on"]["until"] == "2026-11-04T10:02:00Z"
    assert len(_wakes_calls(ws)) == 1
    s.tick(T(9, 1))
    assert len(_wakes_calls(ws)) == 1  # not on every pass
    s.tick(T(9, 11))
    assert len(_wakes_calls(ws)) == 2


def test_limit_stop_untouched_while_paused_or_running_or_finished(ws):
    add_ticket(ws, "t_lim002", status="active")
    add_ticket(ws, "t_lim003", status="active")
    add_ticket(ws, "t_lim004", status="done")
    _limit_note(ws, ["t_lim002", "t_lim003", "t_lim004"], T(10))
    (ws / ".orch" / "run" / "paused.json").write_text("{}")
    s = Scheduler(ws)
    s.tick(T(9))
    assert not tk(ws, "t_lim002").get("waiting_on")  # orch pause: nothing is touched
    (ws / ".orch" / "run" / "paused.json").unlink()
    (ws / "ended-t_lim002").write_text("")
    s.tick(T(9, 5))
    assert tk(ws, "t_lim002")["waiting_on"]["kind"] == "time"
    assert not tk(ws, "t_lim003").get("waiting_on")  # a run is going: it is not ours to wait
    assert not tk(ws, "t_lim004").get("waiting_on")  # finished


def test_two_passes_at_the_same_time_start_one_helper_per_request(ws, monkeypatch):
    """ORCH-2722: a single pass (`run --once`) next to the running loop's pass. Both read the same released
    request as not started and each started a helper (nightly 30 Nov: 3 helper runs of 2). A pass holds the
    workspace's pass lock, so the second one reads what the first one started."""
    import threading

    request = ws / "request-started"
    starts: list[str] = []
    both = threading.Barrier(2)

    def tick(self, now):
        if not request.exists():  # the request is released and no helper works on it yet
            time.sleep(0.3)  # the time a start takes: the other pass would read "not started" in it
            starts.append(threading.current_thread().name)
            request.write_text("1")
        return []

    monkeypatch.setattr(Scheduler, "tick", tick)

    def one_pass():
        s = Scheduler(ws)
        both.wait(5)
        s.run_forever(once=True)

    passes = [threading.Thread(target=one_pass, name=f"pass {i}") for i in (1, 2)]
    for p in passes:
        p.start()
    for p in passes:
        p.join(20)
    assert len(starts) == 1, starts


def test_a_pass_that_cannot_have_its_turn_starts_nothing_and_says_so(ws, capsys, monkeypatch):
    """Another pass holds the lock longer than the wait: a single pass starts nothing and says what to do;
    the loop skips that turn and takes the next one."""
    from orch_automation import service

    add_ticket(ws, "t_wake2722", waiting_on={"kind": "time", "until": "2020-01-01T00:00:00Z"})
    monkeypatch.setattr(service, "PASS_WAIT", 0)
    waits = []

    def sleep(secs):
        waits.append(secs)
        if len(waits) == 2:
            raise KeyboardInterrupt

    with service.one_pass(ws) as mine:
        assert mine is True
        Scheduler(ws).run_forever(once=True)
        assert "Another automation pass is at work" in (out := capsys.readouterr().out)
        assert "orch automation run --once" in out and runs_started(ws) == []
        with contextlib.suppress(KeyboardInterrupt):
            Scheduler(ws).run_forever(sleep=sleep)
        assert len(waits) == 2 and runs_started(ws) == [] and capsys.readouterr().out == ""
    Scheduler(ws).run_forever(once=True)  # the lock ended with its holder: the next pass starts the helper
    assert runs_started(ws) == ["t_wake2722"]


def test_an_answer_on_a_closed_ticket_writes_nothing(ws):
    """ORCH-4703: core refuses every write on a closed ticket, so the mark failed and was tried on every pass."""
    q = {"id": "q1", "text": "x", "options": [], "kind": "automation:failure", "answer": "Leave it"}
    add_ticket(ws, "t_closed01", status="done", questions=[q])
    add_ticket(ws, "t_closed02", status="dropped", questions=[{**q, "answer": "Try again"}])
    add_ticket(ws, "t_block001", status="blocked", questions=[q])
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []
    assert [c["args"][2] for c in calls(ws) if c["args"][:2] == ["ext", "set"]] == ["t_block001"]


def test_every_pass_drops_kept_passwords_whose_time_is_over(ws, tmp_path, monkeypatch):
    """ORCH-4845: with no wait due and also while paused, nobody opening the chat."""
    from orch import chatkeys

    store = tmp_path / "chat-keys"  # never the key store of this computer
    store.mkdir(mode=0o700)
    monkeypatch.setattr(chatkeys, "_dir", lambda root, create: store)
    pw = "not-a-real-password-4845"
    ref = chatkeys.keep(ws, "Test login", pw, until="2099-01-01T18:00")["id"]
    kept = chatkeys.keep(ws, "Test key", pw + "-2", "key")["id"]
    s = Scheduler(ws)
    s.tick(T(8))
    assert pw in (store / f"{ref}.json").read_text()
    (ws / ".orch/run").mkdir(parents=True, exist_ok=True)
    (ws / ".orch/run/paused.json").write_text(json.dumps({"by": "human:x", "at": "2026-11-04T08:00:00Z"}))
    s.tick(datetime(2099, 1, 2, tzinfo=UTC))
    assert pw not in (store / f"{ref}.json").read_text()
    assert pw in (store / f"{kept}.json").read_text()


def test_a_damaged_add_on_list_is_not_read_as_turned_off(tmp_path, monkeypatch):
    from orch_automation import orchcli

    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "addons.json").write_text('{"active": {"automa')
    monkeypatch.setattr(orchcli, "addon_on", lambda root, name: False)  # what the listing answers then
    assert orchcli.is_active(tmp_path) is None


def test_a_full_disk_never_ends_the_loop(ws, monkeypatch):
    """The pass fails and its line cannot be written to the log either (the same full disk): the loop ended there
    and stayed ended after there was space again."""
    import errno
    import sys

    class FullLog:
        def write(self, text):
            raise OSError(errno.ENOSPC, "No space left on device")

        flush = write

    passes = []

    def tick(self, now):
        passes.append(now)
        raise OSError(errno.ENOSPC, "No space left on device")

    def sleep(secs):
        if len(passes) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(Scheduler, "tick", tick)
    monkeypatch.setattr(sys, "stdout", FullLog())
    with contextlib.suppress(KeyboardInterrupt):
        Scheduler(ws).run_forever(sleep=sleep)
    assert len(passes) == 3
