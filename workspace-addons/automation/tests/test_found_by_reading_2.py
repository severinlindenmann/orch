"""Faults found by reading the code, second round (23 Dec): each test failed before its fix."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import T, add_ticket, calls

from orch_automation import actions, cli, needs, roles, scripts
from orch_automation.cron import fmt
from orch_automation.loop import KIND, Scheduler
from orch_automation.runner import history, update_state

REPEAT = {"recurring": True, "cron": "0 */6 * * *", "tz": "UTC"}


def _ext(ws, tid):
    return json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())["ext"]["automation"]


def _stops(ws):
    return [c for c in calls(ws) if c["args"][:2] == ["run", "stop"]]


# 1 ---- a finding in another script than Latin


def test_findings_in_other_scripts_than_latin_are_told_apart():
    """The match name kept a-z and 0-9 only: every Japanese or Russian title became the empty name."""
    assert roles.match_name("ログイン失敗") and roles.match_name("Ошибка входа")
    assert roles.match_name("Ошибка входа") != roles.match_name("Нет отчёта")
    assert roles.match_name("Größe fehlt") != roles.match_name("Grüße fehlt")
    # as before for plain titles: case, punctuation and spaces do not count
    assert roles.match_name("  Login: FAILS (again)_now ") == "login fails again now"


def test_a_finding_with_a_title_in_another_script_is_taken(ws, capsys):
    add_ticket(ws, "t_role0021", key="ORCH-21", ext={"automation": dict(REPEAT)})
    roles.begin(ws, "t_role0021", "2026-11-02T00:00:00Z")
    assert cli.main(["--dir", str(ws), "finding", "t_role0021", "ログイン失敗", "--json"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert cli.main(["--dir", str(ws), "finding", "t_role0021", "支払いエラー", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert first["made"] and second["made"] and first["ticket"] != second["ticket"]


# 2 ---- the time limit of a run that ended


def test_a_time_limit_never_stops_a_later_run_of_the_ticket(ws):
    """The limited run of 10:00 ended at 10:10. A helper the person started on the ticket at 14:00 was stopped
    in the next pass "after 30 minutes": the old run's limit was still looked at."""
    tid = "t_role0022"
    add_ticket(ws, tid, ext={"automation": {**REPEAT, "time_limit": 30}})
    roles.begin(ws, tid, "2026-11-20T10:00:00Z", limit=30)
    history(ws, tid, "2026-11-20T10:00:00Z", 600, 0)  # watched to its end
    s = Scheduler(ws)
    s.enforce_limits(datetime(2026, 11, 20, 14, 1, tzinfo=UTC))  # the fake orch says: a helper runs
    assert _stops(ws) == []


def test_a_run_that_began_after_the_limit_was_over_is_not_the_limited_one(ws, monkeypatch):
    """Run now gave the run of 10:00 a limit and nobody watched it end. The helper running at 14:00 began at
    13:55 (core's own record), long after that limit: it is another run."""
    from orch_automation import orchcli

    tid = "t_role0023"
    add_ticket(ws, tid, ext={"automation": {**REPEAT, "time_limit": 30}})
    roles.begin(ws, tid, "2026-11-20T10:00:00Z", limit=30)
    claim = {"run": "r_9", "started_at": "2026-11-20T13:55:00Z"}
    monkeypatch.setattr(
        orchcli, "run_status", lambda root, t: {"ticket": t, "running": True, "claim": dict(claim)}
    )
    monkeypatch.setattr(orchcli, "run_running", lambda root, t: True)
    s = Scheduler(ws)
    s.enforce_limits(datetime(2026, 11, 20, 14, 1, tzinfo=UTC))
    assert _stops(ws) == []
    claim["started_at"] = "2026-11-20T10:00:05Z"  # the limited run itself, still going: stopped as before
    s.enforce_limits(datetime(2026, 11, 20, 14, 2, tzinfo=UTC))
    assert len(_stops(ws)) == 1


# 3 ---- Save in the repeat window


def test_save_in_the_repeat_window_keeps_the_scripts_of_a_group(ws, monkeypatch):
    """Save sends only the plan (ORCH-1969). A repeat that runs a group of scripts lost the group there and
    started a helper at every planned time instead."""
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)
    group = {"tend": "*/5 * * * *", "review": "*/15 * * * *"}
    add_ticket(ws, "t_grp00051", ext={"automation": {**REPEAT, "group": dict(group)}})
    actions.act(ws, "repeat", "t_grp00051", by="human:tester", value="every 30 minutes")
    a = _ext(ws, "t_grp00051")
    assert a["cron"] == "*/30 * * * *" and a["group"] == group


def test_save_in_the_repeat_window_keeps_a_ticket_for_each_run(ws):
    add_ticket(
        ws, "t_each0051", ext={"automation": {**REPEAT, "cron": "0 7 * * *", "each_run": "sub-ticket"}}
    )
    actions.act(ws, "repeat", "t_each0051", by="human:tester", value="daily 08:30")
    a = _ext(ws, "t_each0051")
    assert a["cron"] == "30 8 * * *" and a["each_run"] == "sub-ticket"
    # a plan it cannot go with (more often than daily) still drops it, as the command line does
    actions.act(ws, "repeat", "t_each0051", by="human:tester", value="every 2 hours")
    assert "each_run" not in _ext(ws, "t_each0051")


def test_the_command_line_still_says_all_of_a_repeat(ws, capsys):
    """`orch automation repeat` without --each-run or --script means none, as before."""
    add_ticket(
        ws, "t_each0052", ext={"automation": {**REPEAT, "cron": "0 7 * * *", "each_run": "sub-ticket"}}
    )
    assert cli.main(["--dir", str(ws), "repeat", "t_each0052", "daily 08:30"]) == 0
    assert "each_run" not in _ext(ws, "t_each0052")


# 4 ---- a result for a run that never began


def test_a_result_for_a_run_that_has_not_begun_lands_on_the_run_going_on(ws):
    """A start that found the ticket busy queued "This is run 5 ..." for the helper of run 4 (the next number,
    never begun). Its result was stored for run 5: run 4 showed none, and the real run 5 showed it at its start."""
    tid = "t_role0024"
    t = add_ticket(ws, tid, ext={"automation": dict(REPEAT)})
    for day in (1, 2, 3):
        n = roles.begin(ws, tid, f"2026-11-0{day}T00:00:00Z")
        history(ws, tid, f"2026-11-0{day}T00:00:00Z", 60, 0)
    assert roles.begin(ws, tid, "2026-11-04T00:00:00Z") == 4 and n == 3
    line = roles.result(ws, tid, "All checked.", "ok", run=5)
    assert line["run"] == 4
    assert roles.runs(ws, t, running=False)[0]["text"] == "All checked."
    assert (
        roles.result(ws, tid, "Run 2 again.", "ok", run=2)["run"] == 2
    )  # an earlier run by its number: as is


def test_a_finding_for_a_run_that_has_not_begun_lands_on_the_run_going_on(ws, capsys):
    tid = "t_role0025"
    add_ticket(ws, tid, ext={"automation": dict(REPEAT)})
    assert roles.begin(ws, tid, "2026-11-04T00:00:00Z") == 1
    assert cli.main(["--dir", str(ws), "finding", tid, "Totals differ", "--run", "2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["run"] == 1


# 5 ---- the hint of a script stopped at its time limit


def test_a_stopped_script_names_no_time_limit_a_script_repeat_cannot_have(ws, monkeypatch):
    """The card said "or give the repeat a longer time limit", and the time limit refuses a repeat that runs a
    script ("A repeat that runs a script has no time limit.")."""
    monkeypatch.setattr(scripts, "_allowed_path", lambda: ws.parent / "allowed.json")
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)
    monkeypatch.setattr(scripts, "SCRIPT_MINUTES", 0)
    monkeypatch.setattr(scripts, "_run_script", lambda *a, **kw: scripts.TIMED_OUT)
    scripts.add(ws, "hang", ["true"])
    tid = "t_scr00051"
    add_ticket(ws, tid, ext={"automation": {**REPEAT, "script": "hang"}})
    said = []
    assert (
        scripts.run(ws, tid, "hang", fmt(T(8)), lambda why, ran=False: said.append(why)) == scripts.TIMED_OUT
    )
    assert len(said) == 1 and "was stopped" in said[0] and "Check what it waits for" in said[0]
    with pytest.raises(actions.Bad, match="has no time limit"):
        actions.act(ws, "limit", tid, by="human:tester", value="120")
    assert "time limit" not in said[0].split("was stopped.")[1]


# 6, 7 ---- what `orch needs` says


def _failed_run(ws, tid, at):
    history(ws, tid, at, 1900, 1)


def test_an_old_answered_failure_question_hides_no_new_failed_run(ws):
    """Any failure question ever asked on the ticket hid the row, also one answered weeks ago."""
    now = T(12)
    old = {"id": "q1", "kind": KIND, "text": "x", "answer": "Leave it", "asked_at": "2026-10-01T08:00:00Z"}
    add_ticket(ws, "t_need0051", status="active", questions=[old])
    _failed_run(ws, "t_need0051", fmt(now - timedelta(hours=2)))
    assert [r["kind"] for r in needs.rows(ws, now)] == ["automation:failed-run"]


def test_a_failure_question_for_that_run_still_hides_its_row(ws):
    now = T(12)
    ran = fmt(now - timedelta(hours=2))
    open_q = {"id": "q1", "kind": KIND, "text": "x", "answer": None, "asked_at": "2026-10-01T08:00:00Z"}
    add_ticket(ws, "t_need0052", status="waiting", questions=[open_q])  # open: core shows it
    answered = {
        "id": "q1",
        "kind": KIND,
        "text": "x",
        "answer": "Leave it",
        "asked_at": fmt(now - timedelta(hours=1)),
    }
    add_ticket(ws, "t_need0053", status="active", questions=[answered])  # asked for this run, and answered
    _failed_run(ws, "t_need0052", ran)
    _failed_run(ws, "t_need0053", ran)
    assert needs.rows(ws, now) == []


def test_ran_today_counts_the_person_s_day_not_the_utc_day(ws, set_tz):
    """Ten starts between 23:00 and 23:50 UTC are ten starts of the same morning in Tokyo (08:00-08:50). At
    09:10 there (00:10 UTC) the row was gone: "today" was the UTC date (the page counts the local day, ORCH-89)."""
    set_tz("Asia/Tokyo")
    add_ticket(ws, "t_loop0051", status="active")
    starts = [fmt(T(23, m, d=3)) for m in range(0, 50, 5)]
    update_state(ws, "t_loop0051", starts=starts)
    rows = needs.rows(ws, T(0, 10, d=4))
    assert [r["kind"] for r in rows] == ["automation:loop"] and rows[0]["text"] == "Ran 10× today without you"
    # and yesterday's starts there are not today's: 14:00 UTC of the 3rd is 23:00 of the 3rd in Tokyo
    update_state(ws, "t_loop0051", starts=[fmt(T(14, m, d=3)) for m in range(0, 50, 5)])
    assert needs.rows(ws, T(15, 10, d=3)) == []  # 00:10 of the 4th in Tokyo
