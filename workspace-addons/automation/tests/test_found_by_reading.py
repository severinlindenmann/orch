"""Six faults found by reading the code (22-24 Dec): each test failed before its fix."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import T, add_ticket
from orch import runfiles
from test_when_changed import gated, repo  # noqa: F401  (repo: the git project fixture)

from orch_automation import needs, roles, scripts, service
from orch_automation.cli import describe, main
from orch_automation.cron import fmt, parse
from orch_automation.loop import Scheduler
from orch_automation.runner import load_state


def _no_ps(monkeypatch):
    """`ps` does not answer in time (a busy computer)."""

    def slow(*a, **kw):
        raise subprocess.TimeoutExpired("ps", 5)

    monkeypatch.setattr(runfiles, "_run", slow)


def test_list_reads_a_repeat_without_its_own_zone_like_the_scheduler(ws):
    """The scheduler reads such a repeat in the workspace's zone (loop.tz_of); the list said UTC."""
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "Asia/Tokyo"\n', encoding="utf-8")
    add_ticket(ws, "t_rep00009", ext={"automation": {"recurring": True, "cron": "0 9 * * *"}})
    (row,) = describe(ws)
    assert parse(row["at"]).astimezone(ZoneInfo("Asia/Tokyo")).hour == 9
    tz = Scheduler(ws).tz_of({})
    assert parse(row["at"]).astimezone(tz).hour == 9


def test_a_skipped_planned_time_leaves_the_run_still_going_alone(ws, repo):  # noqa: F811
    """A quick check that skips a planned time while the last run still works took that run's place: its time
    limit was gone and it was written down as finished."""
    tid = "t_chg00009"
    add_ticket(
        ws,
        tid,
        ext={
            "automation": {
                "recurring": True,
                "cron": "0 * * * *",
                "when_changed": "proj@develop",
                "time_limit": 120,
            }
        },
    )
    s = Scheduler(ws)
    assert s.tick(T(6, 1)) == [tid]
    going = load_state(ws)[tid]["current_run"]
    assert going == {"run": 1, "at": fmt(T(6, 1)), "limit": 120}
    assert s.tick(T(7, 1)) == []  # planned again, nothing changed, the helper of 06:01 still works
    assert load_state(ws)[tid]["current_run"] == going
    assert roles.run_lines(ws, tid) == []  # nothing ended and nothing was skipped
    assert roles.over_limit(ws, tid, T(8, 2)) == 120  # the limit still holds for it
    (ws / f"ended-{tid}").write_text("")  # the helper ended: the next skipped time is a line again
    s.tick(T(8, 1))
    assert [(x["run"], bool(x.get("skipped"))) for x in roles.run_lines(ws, tid)] == [(1, False), (2, True)]


def _loop_record(ws):
    me = os.getpid()
    d = ws / ".orch" / "run" / "automation"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"pid": me, "nonce": "1" * 32, "started": service.proc_start(me)}
    (d / "automation.json").write_text(json.dumps(rec))
    return d / "automation.json"


def test_a_ps_that_does_not_answer_keeps_the_running_loops_record(ws, monkeypatch):
    """One `ps` that timed out removed automation.json: the loop ran on, but nothing could find or stop it."""
    p = _loop_record(ws)
    _no_ps(monkeypatch)
    assert service.running_pid(ws) is None  # could not check now
    assert p.exists()
    assert main(["--dir", str(ws), "status"]) == 1 and p.exists()


def test_a_stop_that_cannot_check_the_loop_keeps_its_record(ws, monkeypatch, capsys):
    p = _loop_record(ws)
    sent = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append((pid, sig)))
    _no_ps(monkeypatch)
    assert main(["--dir", str(ws), "stop"]) == 1
    assert "Try again in a moment" in capsys.readouterr().out
    assert p.exists() and not [x for x in sent if x[1] != 0]  # nothing signalled, nothing forgotten


def test_a_ps_that_does_not_answer_never_starts_a_script_a_second_time(ws, monkeypatch):
    """busy() read "cannot tell" as "not running": the same script then ran twice at once."""
    tid, me = "t_scr00009", os.getpid()
    p = scripts._pidfile(ws, tid)
    p.write_text(json.dumps({"pid": me, "started": runfiles.proc_start(me)}))
    assert scripts.busy(ws, tid)
    _no_ps(monkeypatch)
    assert scripts.busy(ws, tid)
    assert not scripts._claim(ws, tid) and json.loads(p.read_text())["pid"] == me


@pytest.mark.parametrize("ago", [[180, 120], [180, 120, 30, 10]])
def test_needs_names_a_failed_run_only_while_it_is_the_newest_and_once(ws, ago):
    """Every failed run of the last day was a row "The last automatic run did not work", also after a good one."""
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    tid = "t_need0009"
    add_ticket(ws, tid, status="active")
    lines = [{"ticket": tid, "at": fmt(now - timedelta(minutes=m)), "took": 5, "exit": 1} for m in ago]
    if len(ago) == 2:  # the newest run worked
        lines.append({"ticket": tid, "at": fmt(now - timedelta(minutes=60)), "took": 5, "exit": 0})
    f = ws / ".orch" / "addons" / "automation" / "runs.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in lines))
    rows = [r for r in needs.rows(ws, now) if r["kind"] == "automation:failed-run"]
    if len(ago) == 2:
        assert rows == []
    else:
        assert [r["since"] for r in rows] == [fmt(now - timedelta(minutes=10))]
