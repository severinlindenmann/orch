"""Faults found by reading the automation add-on, third round. Each test failed on develop before its fix."""

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest
from conftest import T, add_ticket, calls, runs_started

from orch_automation import cli, fixcheck, orchcli, roles, scripts
from orch_automation.actions import act
from orch_automation.loop import Scheduler
from orch_automation.runner import load_state
from orch_automation.view import build, cron_human


@pytest.fixture(autouse=True)
def utc(set_tz):
    set_tz("UTC")


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


# 1. roles.py _opens: the record of opened files was read through runfiles.read_json, which reads 4096 bytes
#    (it is made for pid files). The dashboard keeps up to 500 tickets in it, so after some sixty opened files
#    the record no longer parsed and every run file of every repeat counted as "unknown".
def test_opened_files_still_count_when_many_files_were_opened(ws):
    t = add_ticket(
        ws, "t_role01", title="Quality pass", ext={"automation": {"recurring": True, "cron": "0 */6 * * *"}}
    )
    art = ws / ".orch" / "tickets" / t["id"] / "artifacts"
    art.mkdir(parents=True)
    for name in ("new.png", "seen.png"):
        (art / name).write_text("x")
    since = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    files = {f"t_other{i:03d}": {f"report-{i}.html": since} for i in range(200)}
    files[t["id"]] = {"seen.png": since}
    opens = ws / ".orch" / roles.OPENS
    opens.parent.mkdir(parents=True)
    opens.write_text(json.dumps({"since": since, "files": files}))
    assert opens.stat().st_size > 4096
    roles.begin(ws, t["id"])
    roles.result(ws, t["id"], "x", "ok", files=["new.png", "seen.png"])
    tot = roles.totals(ws, t, {})
    assert tot["files"] == {"opened": 1, "unopened": 1, "unknown": 0}
    assert tot["files_measured"] is True


# 2. loop.py queued_input: every pass wrote an empty entry (queued_started [], queued_tries {}) into state.json
#    for every Ready ticket without waiting input: one lock and one rewrite of the whole file per ticket and
#    pass, and an entry that never goes (a real workspace: 1,728 of 2,474 entries held nothing else).
def test_a_ready_ticket_without_waiting_input_leaves_the_state_alone(ws):
    add_ticket(ws, "t_idle0001", status="ready")
    (ws / "ended-t_idle0001").write_text("")
    Scheduler(ws).tick(T(8))
    assert "t_idle0001" not in load_state(ws)
    assert not (ws / ".orch" / "addons" / "automation" / "state.json").exists()


def test_a_ticket_whose_input_was_read_still_gets_its_marks_cleared(ws):
    """The other half of the same rule: what was stored is still taken away once nothing waits."""
    add_ticket(ws, "t_idle0002", status="ready")
    (ws / "ended-t_idle0002").write_text("")
    (ws / "pending-t_idle0002").write_text(json.dumps(["p_a0000001"]))
    Scheduler(ws).tick(T(8))
    (ws / "pending-t_idle0002").write_text(json.dumps([]))
    Scheduler(ws).tick(T(8, 1))
    assert load_state(ws)["t_idle0002"]["queued_started"] == []


# 3. actions.py act("run"): Start now on a one-time wake-up used the wake-up only when the ticket had no
#    ext.automation at all. A ticket whose repeat was turned off (recurring false), one made by a phone text
#    (phone_started) or one with an answered failure card (acted) kept its wait, so it started a second time at
#    the planned time. The Once table offers Start now for exactly these tickets.
@pytest.mark.parametrize(
    "block",
    [{"recurring": False, "cron": "0 8 * * *"}, {"phone_started": True}, {"acted": ["q1"]}],
)
def test_start_now_uses_the_wake_up_of_a_ticket_that_does_not_repeat(ws, block):
    add_ticket(
        ws,
        "t_once0003",
        status="waiting",
        waiting_on={"kind": "time", "until": "2099-01-01T10:00:00Z"},
        ext={"automation": block},
    )
    act(ws, "run", "t_once0003")
    assert runs_started(ws) == ["t_once0003"]
    assert ["wait", "t_once0003", "--clear"] in [c["args"][:3] for c in calls(ws)]
    assert tk(ws, "t_once0003")["waiting_on"] is None
    assert load_state(ws)["t_once0003"]["last_wake"] == "2099-01-01T10:00:00Z"


def test_start_now_on_a_repeat_keeps_its_own_wait(ws):
    """Unchanged: a repeat's Start now is one more run of the repeat; a wait its helper set stays."""
    add_ticket(
        ws,
        "t_rec00030",
        status="waiting",
        waiting_on={"kind": "time", "until": "2099-01-01T10:00:00Z"},
        ext={"automation": {"recurring": True, "cron": "0 8 * * *"}},
    )
    act(ws, "run", "t_rec00030")
    assert not any(c["args"][:3] == ["wait", "t_rec00030", "--clear"] for c in calls(ws))


# 4. view.py _runs: the page read only the newest 200 lines of runs.jsonl. A repeat every 5 minutes writes 288
#    lines a day, so a daily repeat's own last run fell out within hours: "Last time" then said a bare
#    "Started" (ORCH-3745 says never), also for a run that had failed.
def test_last_time_of_a_rare_repeat_survives_a_busy_one(ws):
    add_ticket(
        ws,
        "t_rec00040",
        title="Daily",
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "last_run": "2026-11-04T08:00:00Z"}},
    )
    add_ticket(ws, "t_rec00041", title="Often", ext={"automation": {"recurring": True, "cron": "* * * * *"}})
    lines = [{"ticket": "t_rec00040", "at": "2026-11-04T08:00:00Z", "took": 60, "exit": 1}]
    at = T(8, 1)
    for i in range(250):
        lines.append({"ticket": "t_rec00041", "at": (at + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ"), "took": 1, "exit": 0})  # fmt: skip
    (ws / ".orch" / "addons" / "automation" / "runs.jsonl").write_text(
        "".join(json.dumps(x) + "\n" for x in lines)
    )
    v = build(ws, T(13))
    table = next(b for b in v["blocks"] if b["type"] == "table" and b["title"] == "Repeating")
    row = next(r for r in table["rows"] if r["link"] == "t_rec00040")
    assert row["cells"]["last"] == "Stopped · Wed 08:00"
    recent = next(b for b in v["blocks"] if b["type"] == "table" and b["title"] == "Recent starts")
    # and its start is not listed again as a run nothing recorded
    assert not [r for r in recent["rows"] if r["cells"]["ticket"].startswith("Daily")]


# 5. fixcheck.py _start / finish_without / propose: when the first card could not be asked (orch busy for a
#    moment), the check went on without a card: after 30 minutes nothing was asked, and the helper's proposal
#    was refused with "The person already answered the card". The failure never reached the person.
@pytest.fixture
def failing_script(ws, tmp_path, monkeypatch):
    monkeypatch.setattr(scripts, "_allowed_path", lambda: tmp_path / "allowed.json")
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)
    (ws / ".orch" / "config.toml").write_text("[automation]\nfix_failed_scripts = true\n")
    scripts.add(ws, "copy", [sys.executable, "-c", "import sys; sys.exit(1)"])
    add_ticket(
        ws, "t_fix00031", ext={"automation": {"recurring": True, "cron": "*/5 * * * *", "script": "copy"}}
    )
    real, lost = orchcli.call, []

    def call(root, *args, **kw):
        if args[0] == "ask" and not lost:  # the first card is lost
            lost.append(args)
            return None
        return real(root, *args, **kw)

    monkeypatch.setattr(orchcli, "call", call)
    assert cli.main(["--dir", str(ws), "script", "run", "t_fix00031"]) == 1
    assert lost and not tk(ws, "t_fix00031").get("questions")
    return "t_fix00031"


def test_a_check_whose_first_card_was_lost_still_ends_with_a_card(ws, failing_script):
    fixcheck.timeouts(ws, datetime.now(UTC) + timedelta(minutes=31))
    (q,) = [q for q in tk(ws, failing_script).get("questions", []) if q["answer"] is None]
    assert q["text"].startswith("The script did not work")
    assert q["facts"] == ["A helper looked for 30 minutes and found no cause."]


def test_a_proposal_is_used_when_the_first_card_was_lost(ws, failing_script, capsys):
    code = cli.main(
        [
            "--dir",
            str(ws),
            "fix",
            "propose",
            failing_script,
            "--script",
            "copy",
            "--cause",
            "It always exits 1",
        ]
    )
    assert code == 0, capsys.readouterr()
    (q,) = [q for q in tk(ws, failing_script).get("questions", []) if q["answer"] is None]
    assert q["facts"] == ["Cause: It always exits 1"]


# 6. view.py cron_human: "*/1 * * * *" (the same plan as "* * * * *") read "Every 1 minutes".
def test_every_one_minute_reads_every_minute():
    assert cron_human("*/1 * * * *") == "Every minute"
