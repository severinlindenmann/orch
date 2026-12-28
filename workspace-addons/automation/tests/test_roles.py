"""ORCH-827 / ORCH-814: runs of a repeating ticket, their results, findings and the totals both pages show."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta

from conftest import T, add_ticket, calls

from orch_automation import actions, cli, roles, view
from orch_automation.cron import fmt
from orch_automation.loop import Scheduler
from orch_automation.runner import history, load_state

REPEAT = {"automation": {"recurring": True, "cron": "0 */6 * * *", "tz": "UTC"}}


def _role(ws, tid="t_role01", **kw):
    return add_ticket(ws, tid, title="Quality pass", key="ORCH-279", ext=json.loads(json.dumps(REPEAT)), **kw)


def _lines(ws, name):
    p = ws / ".orch" / "addons" / "automation" / name
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_a_run_gets_its_number_at_start_and_keeps_it(ws):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 0)  # an old line without a number: numbered by order
    n = roles.begin(ws, t["id"], "2026-11-02T00:00:00Z")
    assert n == 2
    history(ws, t["id"], "2026-11-02T00:00:00Z", 120, 0)
    assert _lines(ws, "runs.jsonl")[-1]["run"] == 2
    assert [r["run"] for r in roles.runs(ws, t)] == [2, 1]


def _in_line(monkeypatch):
    """Core's answer when a place is taken: no helper works on the ticket, it starts from the line later."""
    from orch_automation import orchcli

    out = json.dumps({"error": "waits in line", "pending": True, "held": "2 helpers are working at once"})
    real = orchcli._run

    def run(cmd, **kw):
        if "start" in cmd:
            return subprocess.CompletedProcess(cmd, 2, out, "")
        return real(cmd, **kw)

    monkeypatch.setattr(orchcli, "_run", run)


def test_a_run_that_waited_in_line_keeps_its_own_result(ws, monkeypatch):
    """Its result was booked on the run before it, or on no run at all ("It has not run yet")."""
    t = _role(ws)
    roles.begin(ws, t["id"], "2026-11-02T00:00:00Z")
    roles.result(ws, t["id"], "all fine", "ok", run=1)
    _in_line(monkeypatch)
    assert actions.act(ws, "run", t["id"], by="human:anna")["result"] == "pending"
    assert [r["run"] for r in roles.runs(ws, t)] == [1]  # it only waits: no run yet
    roles.result(ws, t["id"], "one page is slow", "problems", run=2)
    assert [(r["run"], r["text"]) for r in roles.runs(ws, t)] == [(2, "one page is slow"), (1, "all fine")]


def test_a_planned_run_from_the_line_is_listed_once_its_helper_works(ws, monkeypatch):
    from orch_automation import loop, orchcli

    t = _role(ws)
    s = loop.Scheduler(ws)
    _in_line(monkeypatch)
    assert s.start_run(t["id"], "planned", datetime(2026, 11, 2, tzinfo=UTC)) == "pending"
    status = {"running": False}
    monkeypatch.setattr(orchcli, "run_status", lambda root, tid: status)
    s.begin_lined()
    assert roles.runs(ws, t) == []
    status = {"running": True, "claim": {"started_at": "2026-11-02T00:04:00Z"}}
    s.begin_lined()
    s.begin_lined()
    assert [(r["run"], r["at"]) for r in roles.runs(ws, t)] == [(1, "2026-11-02T00:04:00Z")]


def test_result_names_the_current_run_and_the_newest_wins(ws):
    t = _role(ws)
    roles.begin(ws, t["id"], "2026-11-02T00:00:00Z")
    roles.result(ws, t["id"], "first try", "ok")
    roles.result(
        ws,
        t["id"],
        "Tests stopped early",
        "not-finished",
        checked=["Tests: 41 passed"],
        files=["a/b.png"],
        cost=1.11,
    )
    history(ws, t["id"], "2026-11-02T00:00:00Z", 420, 0)
    r = roles.runs(ws, t)[0]
    assert (r["outcome"], r["words"], r["tone"], r["text"]) == (
        "not-finished",
        "not finished",
        "warn",
        "Tests stopped early",
    )
    assert r["checked"] == ["Tests: 41 passed"] and r["cost"] == 1.11
    assert r["files"] == [
        {"name": "b.png", "state": "unknown", "kind": "artifacts"}
    ]  # nothing measured yet: unknown, never unopened


def test_a_run_without_a_result_says_so(ws):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 0)
    history(ws, t["id"], "2026-11-01T06:00:00Z", 3, 1)
    assert [r["words"] for r in roles.runs(ws, t)] == ["stopped early", "finished, no result written"]


def test_a_skipped_run_costs_nothing_and_stays_out_of_recent_starts(ws):
    t = _role(ws)
    roles.skipped(ws, t["id"], "2026-11-01T06:00:00Z")
    r = roles.runs(ws, t)[0]
    assert (r["outcome"], r["cost"], r["words"]) == ("skipped", 0, "skipped, nothing changed")
    assert view._runs(ws) == []


def test_an_unwatched_run_is_kept_when_the_next_one_starts(ws):
    t = _role(ws)
    roles.begin(ws, t["id"], "2026-11-01T00:00:00Z")  # Run now on a helper: nobody writes its end line
    assert roles.runs(ws, t, running=True)[0]["outcome"] == "running"
    roles.begin(ws, t["id"], "2026-11-01T06:00:00Z")
    assert [r["run"] for r in roles.runs(ws, t)] == [2, 1]


def test_result_without_a_run_is_refused(ws):
    t = _role(ws)
    assert cli.main(["--dir", str(ws), "result", t["id"], "x", "--outcome", "ok"]) == 2


def test_finding_makes_a_ticket_naming_role_and_run_and_reuses_it(ws):
    t = _role(ws)
    roles.begin(ws, t["id"], "2026-11-01T00:00:00Z")
    assert cli.main(["--dir", str(ws), "finding", "orch-279", "Usage page cut off at 390"]) == 0
    made = [c for c in calls(ws) if c["args"][:2] == ["ticket", "new"]]
    assert len(made) == 1
    new = json.loads((ws / ".orch" / "tickets" / "t_new002.json").read_text())
    assert "Found by ORCH-279 (Quality pass), run 1" in new["history"][-1]["text"]
    roles.begin(ws, t["id"], "2026-11-01T06:00:00Z")
    assert (
        cli.main(["--dir", str(ws), "finding", t["id"], "Usage page: cut off at 390!"]) == 0
    )  # same match name
    assert len([c for c in calls(ws) if c["args"][:2] == ["ticket", "new"]]) == 1
    assert [f["run"] for f in roles.findings_of(ws, t["id"])] == [1, 2]
    assert roles.runs(ws, t)[0]["findings"] == [
        {"title": "Usage page: cut off at 390!", "ticket": "t_new002"}
    ]


def test_a_finding_seen_again_after_its_ticket_closed_gets_a_new_linked_ticket(ws):
    t = _role(ws)
    roles.begin(ws, t["id"])
    cli.main(["--dir", str(ws), "finding", t["id"], "Broken link"])
    p = ws / ".orch" / "tickets" / "t_new002.json"
    old = json.loads(p.read_text())
    old["status"] = "done"
    p.write_text(json.dumps(old))
    cli.main(["--dir", str(ws), "finding", t["id"], "Broken link"])
    new = json.loads((ws / ".orch" / "tickets" / "t_new003.json").read_text())
    assert "Seen again after t_new002 was closed" in new["history"][-1]["text"]


def test_finding_on_the_days_review_ticket_keeps_each_finding_linked(ws):
    t = _role(ws)
    add_ticket(ws, "t_daily1", title="Review today's findings")
    roles.begin(ws, t["id"])
    cli.main(["--dir", str(ws), "finding", t["id"], "One", "--ticket", "t_daily1"])
    cli.main(["--dir", str(ws), "finding", t["id"], "Two", "--ticket", "t_daily1"])
    tot = roles.totals(
        ws, t, {x: json.loads((ws / ".orch" / "tickets" / f"{x}.json").read_text()) for x in ("t_daily1",)}
    )
    assert (tot["findings"], tot["distinct_findings"], tot["tickets"], tot["open"]) == (2, 2, 1, 1)


def test_totals_count_each_ticket_once_by_its_status(ws):
    t = _role(ws)
    for i, (title, status) in enumerate([("a", "done"), ("b", "dropped"), ("c", "open")]):
        add_ticket(ws, f"t_fnd00{i}", status=status)
        roles.finding_line(ws, t["id"], 1, title, f"t_fnd00{i}", title)
    roles.finding_line(ws, t["id"], 2, "a", "t_fnd000", "a")  # seen again: one more sighting, same ticket
    tix = {
        f"t_fnd00{i}": {"id": f"t_fnd00{i}", "status": s} for i, s in enumerate(["done", "dropped", "open"])
    }
    tot = roles.totals(ws, t, tix, [])
    assert (tot["findings"], tot["distinct_findings"], tot["fixed"], tot["dropped"], tot["open"]) == (
        4,
        3,
        1,
        1,
        1,
    )


def test_file_open_state_opened_unopened_unknown(ws):
    t = _role(ws)
    art = ws / ".orch" / "tickets" / t["id"] / "artifacts"
    art.mkdir(parents=True)
    for name in ("old.png", "new.png", "seen.png"):
        (art / name).write_text("x")
    old = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(art / "old.png", (old, old))
    opens = ws / ".orch" / roles.OPENS
    opens.parent.mkdir(parents=True)
    since = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    opens.write_text(json.dumps({"since": since, "files": {t["id"]: {"seen.png": since}}}))
    roles.begin(ws, t["id"])
    roles.result(ws, t["id"], "x", "ok", files=["old.png", "new.png", "seen.png"])
    tot = roles.totals(ws, t, {})
    assert tot["files"] == {"opened": 1, "unopened": 1, "unknown": 1}
    assert view.files_words(tot) == "3 files, 1 not opened"
    # whether a file was opened is not always known: a page says how many files there are, never "2 unknown"
    said = lambda o, u, x: view.files_words({"files": {"opened": o, "unopened": u, "unknown": x}})
    assert [said(0, 0, 0), said(0, 0, 2), said(2, 0, 0), said(0, 0, 1)] == [
        "no files",
        "2 files",
        "all files opened",
        "1 file",
    ]


def test_role_numbers_have_the_right_word_and_no_zeros(ws, capsys):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 1, 0)
    assert cli.main(["--dir", str(ws), "role", t["id"]]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.endswith(": 1 run, 0 findings, no tickets.")
    said = lambda f, o, d: view.tickets_words({"fixed": f, "open": o, "dropped": d})
    assert [said(1, 0, 0), said(1, 2, 0), said(0, 0, 1)] == [
        "1 fixed ticket",
        "1 fixed, 2 open tickets",
        "1 dropped ticket",
    ]


def test_grouped_scripts_count_per_script(ws):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 1, 0, script="helper-tend")
    history(ws, t["id"], "2026-11-01T00:05:00Z", 1, 0, script="helper-tend")
    history(ws, t["id"], "2026-11-01T00:05:01Z", 1, 1, script="merge")
    tot = roles.totals(ws, t, {})
    assert tot["scripts"] == {"helper-tend": 2, "merge": 1} and tot["runs"] == 3


def test_automation_page_shows_the_same_totals(ws):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 0)
    roles.skipped(ws, t["id"], "2026-11-01T06:00:00Z")
    add_ticket(ws, "t_fnd001", status="done")
    roles.finding_line(ws, t["id"], 1, "a", "t_fnd001", "a")
    table = view.roles_table(
        ws,
        [json.loads((ws / ".orch" / "tickets" / f).read_text()) for f in ("t_role01.json", "t_fnd001.json")],
    )
    cells = table["rows"][0]["cells"]
    # ORCH-5369: every cell names its number, so the phone's one line without column names still reads
    assert cells == {
        "role": cells["role"],
        "runs": "2 runs (1 skipped)",
        "findings": "1 finding",
        "tickets": "1 fixed ticket",
        "files": "no files",
    }
    assert table["rows"][0]["link"] == t["id"]


def test_the_role_prompt_names_the_run_and_both_commands(ws):
    text = roles.prompt("t_role01", 7)
    assert (
        "run 7" in text
        and "orch automation result t_role01" in text
        and "orch automation finding t_role01" in text
        and text.count("--run 7") == 2  # ORCH-3555: the commands work without a stored current run
    )


def test_result_and_finding_fall_back_to_the_newest_run_when_its_start_was_not_stored(ws):
    """ORCH-3555: the run's start (current_run) was lost; the brief's commands still land on that run."""
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 0)
    history(ws, t["id"], "2026-11-01T06:00:00Z", 60, 0)
    assert "current_run" not in (load_state(ws).get(t["id"]) or {})
    assert cli.main(["--dir", str(ws), "result", t["id"], "all fine", "--outcome", "ok"]) == 0
    assert _lines(ws, "outcomes.jsonl")[-1]["run"] == 2
    assert cli.main(["--dir", str(ws), "finding", t["id"], "Usage page cut off"]) == 0
    assert _lines(ws, "findings.jsonl")[-1]["run"] == 2
    # what the brief says, word for word, also works with no stored start
    assert cli.main(["--dir", str(ws), "result", t["id"], "again", "--run", "3", "--outcome", "ok"]) == 0
    assert _lines(ws, "outcomes.jsonl")[-1]["run"] == 3


def test_role_command_json(ws, capsys):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 0)
    assert cli.main(["--dir", str(ws), "role", "ORCH-279", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["totals"]["runs"] == 1 and out["runs"][0]["run"] == 1
    assert load_state(ws) == {}


def test_the_time_limit_is_fixed_when_the_run_starts(ws):
    t = _role(ws)
    start = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
    roles.begin(ws, t["id"], "2026-11-20T10:00:00Z", limit=30)
    assert roles.over_limit(ws, t["id"], start + timedelta(minutes=29)) is None
    assert roles.over_limit(ws, t["id"], start + timedelta(minutes=31)) == 30
    roles.mark_stopped(ws, t["id"])
    assert roles.over_limit(ws, t["id"], start + timedelta(minutes=40)) is None  # stopped once
    roles.begin(ws, t["id"], "2026-11-20T11:00:00Z")  # a later change counts only from a new run
    assert roles.over_limit(ws, t["id"], start + timedelta(hours=5)) is None


def test_the_scheduler_stops_a_run_over_its_limit_once(ws):
    from orch_automation.loop import Scheduler

    t = _role(ws)
    roles.begin(ws, t["id"], "2026-11-20T10:00:00Z", limit=30)  # Run now on a helper: no watch, still limited
    s = Scheduler(ws)
    s.enforce_limits(datetime(2026, 11, 20, 10, 45, tzinfo=UTC))
    s.enforce_limits(datetime(2026, 11, 20, 10, 50, tzinfo=UTC))
    stops = [c for c in calls(ws) if c["args"][:2] == ["run", "stop"]]
    assert len(stops) == 1 and stops[0]["args"][2] == t["id"]
    assert (
        "Stopped after 30 minutes"
        in json.loads((ws / ".orch" / "tickets" / f"{t['id']}.json").read_text())["history"][-1]["text"]
    )


def test_a_script_repeat_has_no_time_limit(ws):
    import pytest

    from orch_automation import actions

    ext = json.loads(json.dumps(REPEAT))
    ext["automation"]["script"] = "say"
    add_ticket(ws, "t_scr001", ext=ext)
    with pytest.raises(actions.Bad):
        actions.act(ws, "limit", "t_scr001", value="60")


def test_finding_files_show_on_the_current_run_and_evidence_files_say_so(ws):
    t = _role(ws)
    ev = ws / ".orch" / "tickets" / t["id"] / "evidence"
    ev.mkdir(parents=True)
    (ev / "shot.png").write_text("x")
    roles.begin(ws, t["id"], "2026-11-20T10:00:00Z")
    roles.finding_line(ws, t["id"], 1, "Cut off", "t_x00001", "cut off", files=["shot.png"])
    r = roles.runs(ws, t, running=True)[0]
    assert r["outcome"] == "running" and r["files"] == [
        {"name": "shot.png", "state": "unknown", "kind": "evidence"}
    ]


def _script_role(ws, tid="t_scr002", **automation):
    ext = json.loads(json.dumps(REPEAT))
    ext["automation"].update(automation)
    return add_ticket(ws, tid, title="Count the cellar", ext=ext)


def test_a_failed_script_run_says_the_script_failed_and_leads_to_what_it_printed(ws):
    """ORCH-5369: it read "stopped early" and the page "The helper wrote no result": no helper was there."""
    t = _script_role(ws, script="count-cellar")
    at = datetime.now(UTC) - timedelta(seconds=30)
    history(ws, t["id"], at.strftime("%Y-%m-%dT%H:%M:%SZ"), 2, 2)
    art = ws / ".orch" / "tickets" / t["id"] / "artifacts"
    art.mkdir(parents=True)
    (art / "count-cellar-output.txt").write_text("ls: cannot access 'cellar': No such file or directory\n")
    end = at.timestamp() + 3
    os.utime(art / "count-cellar-output.txt", (end, end))
    r = roles.runs(ws, t)[0]
    assert r["outcome"] == "failed" and r["words"] == "the script failed" and r["tone"] == "bad"
    assert r["text"] == "The script count-cellar failed (exit code 2). Open what it printed to see why."
    assert [f["name"] for f in r["files"]] == ["count-cellar-output.txt"]
    assert "helper" not in (r["words"] + r["text"]).lower()


def test_a_script_run_names_only_the_output_of_its_own_failure(ws):
    """An older failure's output file is not this run's; a script stopped at its limit says so; a good run is plain."""
    t = _script_role(ws, group={"good": "0 * * * *", "second": "0 * * * *"})
    old = datetime.now(UTC) - timedelta(days=2)
    art = ws / ".orch" / "tickets" / t["id"] / "artifacts"
    art.mkdir(parents=True)
    (art / "second-output.txt").write_text("old")
    os.utime(art / "second-output.txt", (old.timestamp(), old.timestamp()))
    history(ws, t["id"], "2026-11-01T00:00:00Z", 1, 0, script="good")
    history(ws, t["id"], "2026-11-01T00:05:00Z", 3600, 124, script="second")
    late, good = roles.runs(ws, t)
    assert good["outcome"] == "none" and good["words"] == "finished"
    assert good["text"] == "The script good ran and ended without an error."
    assert late["outcome"] == "failed" and late["files"] == []
    assert late["text"] == "The script second was stopped at its time limit."


def test_a_helper_run_that_ended_badly_still_reads_stopped_early(ws):
    t = _role(ws)
    history(ws, t["id"], "2026-11-01T00:00:00Z", 60, 1)
    r = roles.runs(ws, t)[0]
    assert r["outcome"] == "stopped" and r["words"] == "stopped early" and r["text"] == ""


def test_a_repeat_of_scripts_only_is_marked_so_the_page_shows_no_helper_setting(ws):
    one = _script_role(ws, "t_scr003", script="count-cellar")
    two = _script_role(ws, "t_scr004", group={"good": "0 * * * *", "second": "0 * * * *"})
    assert cli._role_schedule(ws, one)["script"] is True and cli._role_schedule(ws, two)["script"] is True
    assert cli._role_schedule(ws, _role(ws))["script"] is False


def test_list_says_automation_is_stopped_and_how_to_start_it(ws, capsys, monkeypatch):
    """ORCH-5369: `orch automation list` named a next time while nothing would start it."""
    _role(ws)
    monkeypatch.setattr(cli.service, "running_pid", lambda root, **kw: None)
    assert cli.main(["--dir", str(ws), "list"]) == 0
    out = capsys.readouterr().out
    assert "next " in out
    assert out.rstrip().endswith(
        "Automation is stopped: nothing starts by itself. Start it: orch automation start"
    )
    monkeypatch.setattr(cli.service, "running_pid", lambda root, **kw: 4242)
    assert cli.main(["--dir", str(ws), "list"]) == 0
    assert "Automation is stopped" not in capsys.readouterr().out
    held = ws / ".orch/run/paused.json"
    held.parent.mkdir(parents=True, exist_ok=True)
    held.write_text("{}")
    assert cli.main(["--dir", str(ws), "list"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("nothing starts by itself until orch resume.")


def test_the_run_history_keeps_thirty_days_and_each_run_its_number(ws):
    """ORCH-5040: runs.jsonl grew without end (19,155 lines) and every run start reads it whole."""
    now = T(8, 0)
    p = ws / ".orch/addons/automation/runs.jsonl"
    rows = [  # a group's scripts: no number of their own, numbered by their order
        {"ticket": "t_often001", "at": fmt(now - timedelta(hours=6 * n)), "took": 1, "exit": 0, "script": "a"}
        for n in range(400, 0, -1)
    ]
    rows += [
        {"ticket": "t_rare0001", "at": fmt(now - timedelta(days=30 * n)), "exit": 0} for n in range(15, 0, -1)
    ]
    p.write_text("".join(json.dumps(x) + "\n" for x in rows) + "not json\n")
    before = {x["at"]: x["run"] for x in roles.run_lines(ws, "t_often001")}

    Scheduler(ws).tick(now)

    often = roles.run_lines(ws, "t_often001")
    assert len(often) == 120 and often[0]["at"] == fmt(now - timedelta(days=30))
    assert all(before[x["at"]] == x["run"] for x in often) and often[-1]["run"] == 400
    assert len(roles.run_lines(ws, "t_rare0001")) == 12  # a monthly repeat keeps a year
    size = p.stat().st_size
    for day in range(1, 6):  # and it stays that long
        for n in range(4):
            history(ws, "t_often001", fmt(now + timedelta(days=day - 1, hours=6 * n)), 1, 0, script="a")
        roles.trim_runs(ws, now + timedelta(days=day))
        assert len(roles.run_lines(ws, "t_often001")) == 120
    assert roles.run_lines(ws, "t_often001")[-1]["run"] == 420
    assert p.stat().st_size <= size * 1.05
    assert not list(p.parent.glob(".runs-*"))


def test_a_trim_that_fails_never_stops_the_pass(ws, monkeypatch, capsys):
    def full(*_):
        raise OSError("no space left")

    monkeypatch.setattr(roles, "trim_runs", full)
    assert Scheduler(ws).tick(T(8, 0)) == []
    assert "run history: not shortened" in capsys.readouterr().out
