from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from conftest import T

from orch_automation.cron import is_due, last_due, next_after, valid


def test_valid():
    assert valid("0 7 * * 1") and not valid("0 7 * *") and not valid("nope") and not valid("0 7 * * * *")


def test_due_inside_window():
    assert is_due("0 7 * * *", T(6, 59), T(7, 1))
    assert not is_due("0 7 * * *", T(7, 0), T(7, 1))  # already ran at 07:00
    assert not is_due("0 7 * * *", T(6, 0), T(6, 59))


def test_missed_runs_collapse_to_one():
    # off for 3 days: still just "due" once; after that run (since=now) nothing is due
    assert is_due("0 7 * * *", T(8, 0, d=1), T(8, 0, d=4))
    assert not is_due("0 7 * * *", T(8, 0, d=4), T(8, 5, d=4))


def test_utc_weekday():
    # 2026-11-02 is a Monday
    assert is_due("0 7 * * 1", T(0, 0, d=1), T(7, 30, d=2))
    assert next_after("0 7 * * 1", T(7, 30, d=2)).day == 9


def _runs(rule, start, hours, tz=None):
    """The clock times a minute-by-minute scheduler starts this rule at."""
    tz = tz or ZoneInfo("Europe/Zurich")
    since, now, out = start, start, []
    for _ in range(hours * 60 + 1):  # a run starts the minute after its time
        now += timedelta(minutes=1)
        if is_due(rule, since, now, tz):
            out.append(now.astimezone(tz).strftime("%d %H:%M %Z"))
            since = now
    return out


def test_the_night_the_clocks_go_back_a_fixed_time_runs_once():
    # 25 Oct 2026, Europe/Zurich: 02:00-02:59 comes twice (CEST, then CET)
    before = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)  # 00:00 in Zurich
    assert _runs("30 2 * * *", before, 6) == ["25 02:31 CEST"]
    assert _runs("0 2 * * *", before, 6) == ["25 02:01 CEST"]
    assert len(_runs("*/15 2 * * *", before, 6)) == 4  # fixed hour: the quarters once
    assert len(_runs("*/15 * * * *", before, 6)) == 24  # every quarter of an hour: all six real hours
    assert len(_runs("0 */1 * * *", before, 6)) == 6
    tz = ZoneInfo("Europe/Zurich")
    after = next_after("30 2 * * *", datetime(2026, 10, 25, 0, 31, tzinfo=UTC), tz)  # just ran, CEST
    assert after.astimezone(tz).strftime("%d %H:%M") == "26 02:30"


def test_a_computer_asleep_over_the_repeated_hour_loses_no_run():
    tz = ZoneInfo("Europe/Zurich")
    yesterday = datetime(2026, 10, 24, 10, 0, tzinfo=UTC)
    assert is_due("30 2 * * *", yesterday, datetime(2026, 10, 25, 5, 0, tzinfo=UTC), tz)
    early = datetime(2026, 10, 25, 0, 10, tzinfo=UTC)  # 02:10, the first time round
    assert is_due("30 2 * * *", early, datetime(2026, 10, 25, 2, 30, tzinfo=UTC), tz)


def test_the_night_the_clocks_go_forward_a_fixed_time_still_runs():
    # 28 Mar 2027: 02:30 does not exist; the run happens once, after the jump
    before = datetime(2027, 3, 27, 23, 0, tzinfo=UTC)
    assert len(_runs("30 2 * * *", before, 5)) == 1


# ---- UX-05: plain words ---------------------------------------------------------------------------------------
import json

import pytest
from conftest import add_ticket, calls, runs_started

from orch_automation import plain
from orch_automation.cli import main
from orch_automation.loop import Scheduler


@pytest.mark.parametrize(
    "text,cron",
    [
        ("every monday 08:00", "0 8 * * 1"),
        ("Every  Friday 16:30", "30 16 * * 5"),
        ("daily 07:30", "30 7 * * *"),
        ("every 15 minutes", "*/15 * * * *"),
        ("every 1 hour", "0 */1 * * *"),
        ("every 2 hours", "0 */2 * * *"),
        ("every hour", "0 */1 * * *"),  # ORCH-4459
        ("Every  Hour", "0 */1 * * *"),
        ("every day at 9", "0 9 * * *"),
        ("every day 07:30", "30 7 * * *"),
        ("every day at 03:00", "0 3 * * *"),
        ("daily at 07:30", "30 7 * * *"),
        ("every monday at 08:00", "0 8 * * 1"),  # the words of the dashboard's role page
        ("monthly 1 09:00", "0 9 1 * *"),
    ],
)
def test_five_phrases_become_cron(text, cron):
    assert plain.parse(text, "UTC").cron == cron


def test_one_off_is_read_in_the_zone():
    now = datetime(2026, 11, 5, 6, 0, tzinfo=UTC)  # 07:00 in Zurich
    assert plain.parse("today 17:30", "Europe/Zurich", now).until == "2026-11-05T16:30:00Z"
    assert plain.parse("tomorrow 09:00", "Europe/Zurich", now).until == "2026-11-06T08:00:00Z"
    with pytest.raises(plain.Plain, match="already past"):
        plain.parse("today 06:00", "Europe/Zurich", now)


@pytest.mark.parametrize(
    "text",
    [
        "whenever",
        "every 70 minutes",
        "every funday 08:00",
        "monthly 32 09:00",
        "every 0 hours",
        "daily 25:00",
        "0 7 * * 1 *",
    ],
)
def test_anything_else_is_refused_with_examples(text):
    with pytest.raises(plain.Plain, match="every monday 08:00"):
        plain.parse(text, "UTC")


def test_default_zone_is_this_computers(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Zurich")
    assert plain.local_tz_name() == "Europe/Zurich"


def test_cron_is_read_in_the_job_zone():
    zh = plain.zone("Europe/Zurich")
    assert next_after("0 8 * * *", T(6, 0, d=5), zh).hour == 7  # 08:00 CET = 07:00 UTC
    assert is_due("0 8 * * *", T(6, 0, d=5), T(7, 5, d=5), zh)
    assert not is_due("0 8 * * *", T(6, 0, d=5), T(7, 5, d=5))  # without a zone it is 08:00 UTC


def test_repeat_cli_phrases_once_and_ux07(ws, capsys):
    add_ticket(ws, "t_pl000001")
    assert main(["--dir", str(ws), "repeat", "t_pl000001", "daily 07:30", "--tz", "Europe/Zurich"]) == 0
    out = capsys.readouterr().out
    assert "Every day at 07:30" in out and "Repeating work isn't running here. Start it: orch start" in out
    assert main(["--dir", str(ws), "repeat", "t_pl000001", "tomorrow 09:00", "--tz", "UTC"]) == 0
    t = json.loads((ws / ".orch/tickets/t_pl000001.json").read_text())
    assert t["waiting_on"]["kind"] == "time"
    assert main(["--dir", str(ws), "repeat", "t_pl000001", "every blue moon"]) == 2


def test_each_run_only_daily_or_slower(ws, capsys):
    add_ticket(ws, "t_pl000002")
    assert (
        main(["--dir", str(ws), "repeat", "t_pl000002", "every 15 minutes", "--each-run", "sub-ticket"]) == 2
    )
    assert "daily or slower" in capsys.readouterr().err
    assert (
        main(
            [
                "--dir",
                str(ws),
                "repeat",
                "t_pl000002",
                "daily 07:30",
                "--tz",
                "UTC",
                "--each-run",
                "sub-ticket",
            ]
        )
        == 0
    )
    s = json.loads((ws / ".orch/tickets/t_pl000002.json").read_text())["ext"]["automation"]
    assert s["each_run"] == "sub-ticket"
    assert (
        main(["--dir", str(ws), "repeat", "t_pl000002", "daily 07:30", "--tz", "UTC"]) == 0
    )  # opt-in: gone again
    assert (
        "each_run" not in json.loads((ws / ".orch/tickets/t_pl000002.json").read_text())["ext"]["automation"]
    )


# ---- the loop: zone, sub-tickets, agent -------------------------------------------------------------------------
def kids(ws):
    return [
        json.loads(p.read_text())
        for p in sorted((ws / ".orch/tickets").glob("t_*.json"))
        if json.loads(p.read_text()).get("parent")
    ]


def test_loop_runs_a_repeat_at_local_time(ws):
    add_ticket(
        ws,
        "t_zn000001",
        created_at="2026-11-05T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "tz": "Europe/Zurich"}},
    )
    s = Scheduler(ws)
    assert s.tick(T(6, 59, d=5)) == []
    assert s.tick(T(7, 1, d=5)) == ["t_zn000001"]  # 08:00 in Zurich


def test_each_run_makes_one_sub_ticket_per_occurrence_and_runs_on_it(ws):
    add_ticket(
        ws,
        "t_sub00001",
        title="Report",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "tz": "UTC", "each_run": "sub-ticket"}},
    )
    s = Scheduler(ws)
    (tid,) = s.tick(T(7, 1, d=5))
    (k,) = kids(ws)
    assert (
        tid == k["id"]
        and k["parent"] == "t_sub00001"
        and k["ext"]["automation"]["occurrence"] == "t_sub00001:2026-11-05T07:00:00Z"
    )
    assert runs_started(ws) == [k["id"]]
    assert s.tick(T(7, 2, d=5)) == [] and len(kids(ws)) == 1


def test_sub_ticket_is_made_in_one_write_with_its_occurrence(ws):
    add_ticket(
        ws,
        "t_sub00002",
        title="Report",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "tz": "UTC", "each_run": "sub-ticket"}},
    )
    Scheduler(ws).tick(T(7, 1, d=5))
    new = [c["args"] for c in calls(ws) if c["args"][:2] == ["ticket", "new"]]
    assert len(new) == 1 and new[0][-2] == "--ext" and "t_sub00002:2026-11-05T07:00:00Z" in new[0][-1]
    assert not any(
        c["args"][:2] == ["ext", "set"] and c["args"][2] != "t_sub00002" for c in calls(ws)
    )  # no second write


def test_only_a_child_with_this_occurrence_id_is_reused(ws):
    add_ticket(
        ws,
        "t_sub00003",
        title="Report",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "tz": "UTC", "each_run": "sub-ticket"}},
    )
    add_ticket(
        ws, "t_other001", title="Report \u00b7 2026-11-05 07:00", parent="t_sub00003"
    )  # same title, no occurrence id
    (tid,) = Scheduler(ws).tick(T(7, 1, d=5))
    assert tid != "t_other001" and len(kids(ws)) == 2


def test_ticket_agent_goes_to_run_start(ws):
    add_ticket(
        ws,
        "t_ag000001",
        created_at="2026-11-01T00:00:00Z",
        ext={"automation": {"recurring": True, "cron": "0 7 * * *", "tz": "UTC", "agent": "codex"}},
    )
    Scheduler(ws).tick(T(7, 1, d=5))
    start = next(c["args"] for c in calls(ws) if c["args"][:2] == ["run", "start"])
    assert start[start.index("--agent") + 1] == "codex" and "oneshot" in start


def test_interval_is_at_least_five_minutes():
    """Owner feedback 14 Nov (fb20): a repeat every N minutes starts at 5; hours are unchanged."""
    assert plain.parse("every 5 minutes", "UTC").cron == "*/5 * * * *"
    for text in ("every minute", "every 1 minute", "every 4 minutes"):
        with pytest.raises(plain.Plain, match="every 5 minutes"):
            plain.parse(text, "UTC")


def test_a_day_without_a_time_asks_for_the_time():
    for text in ("every day", "daily"):
        with pytest.raises(plain.Plain, match="every day 07:30"):
            plain.parse(text, "UTC")


@pytest.mark.parametrize(
    ("day", "after", "want"),
    [
        (31, (2026, 1, 31, 10), (2026, 2, 28, 9)),  # Feb, non-leap
        (31, (2028, 1, 31, 10), (2028, 2, 29, 9)),  # Feb, leap
        (31, (2026, 3, 31, 10), (2026, 4, 30, 9)),  # Apr
        (31, (2026, 12, 31, 10), (2027, 1, 31, 9)),  # Dec -> Jan
        (30, (2026, 1, 30, 10), (2026, 2, 28, 9)),
        (30, (2028, 1, 30, 10), (2028, 2, 29, 9)),
        (30, (2026, 3, 30, 10), (2026, 4, 30, 9)),
        (30, (2026, 12, 30, 10), (2027, 1, 30, 9)),
        (29, (2026, 1, 29, 10), (2026, 2, 28, 9)),
        (29, (2028, 1, 29, 10), (2028, 2, 29, 9)),
        (29, (2026, 3, 29, 10), (2026, 4, 29, 9)),
        (29, (2026, 12, 29, 10), (2027, 1, 29, 9)),
    ],
)
def test_month_end_days_clamp_to_the_last_day(day, after, want):
    assert next_after(f"0 9 {day} * *", datetime(*after, tzinfo=UTC)) == datetime(*want, tzinfo=UTC)


def test_month_end_last_due_and_plain():
    assert last_due("0 9 31 * *", datetime(2026, 3, 15, tzinfo=UTC)) == datetime(2026, 2, 28, 9, tzinfo=UTC)
    assert last_due("0 9 31 * *", datetime(2026, 5, 15, tzinfo=UTC)) == datetime(2026, 4, 30, 9, tzinfo=UTC)
    assert plain.parse("monthly 31 09:00", "UTC").cron == "0 9 31 * *"


def test_in_a_while_is_one_wake_up():
    now = datetime(2026, 11, 4, 9, 0, tzinfo=UTC)
    assert plain.parse("in 2 hours", "UTC", now).until == "2026-11-04T11:00:00Z"
    assert plain.parse("in 3 days", "UTC", now).until == "2026-11-07T09:00:00Z"
    assert plain.parse("in 90 minutes", "UTC", now).cron is None


def test_a_date_that_never_comes_is_not_valid_and_never_raises():
    """ORCH-3795: croniter calls 30 Feb valid, then raises when asked for its time."""
    for never in ("0 0 30 2 *", "0 0 31 4 *", "0 0 31 2,4 *"):
        assert not valid(never)
        assert last_due(never, T(8)) is None and next_after(never, T(8)) is None
        assert not is_due(never, T(0, d=1), T(8))
    assert valid("0 0 31 * *") and next_after("0 0 31 * *", T(8)).day == 30  # 30 Nov: the month's last day


def test_a_repeat_on_30_february_never_stops_the_others(ws):
    from conftest import add_ticket, runs_started

    from orch_automation.loop import Scheduler

    add_ticket(ws, "t_bad00001", ext={"automation": {"recurring": True, "cron": "0 0 30 2 *"}})
    add_ticket(ws, "t_ok000001", ext={"automation": {"recurring": True, "cron": "0 7 * * *"}})
    assert Scheduler(ws).tick(T(8)) == ["t_ok000001"]
    assert runs_started(ws) == ["t_ok000001"]


def test_one_ticket_that_breaks_the_pass_never_stops_the_others_or_the_loop(ws, monkeypatch, capsys):
    from conftest import add_ticket

    from orch_automation import loop as loop_mod
    from orch_automation.loop import Scheduler

    add_ticket(ws, "t_bad00002", ext={"automation": {"recurring": True, "cron": "0 7 * * *"}})
    add_ticket(ws, "t_ok000002", ext={"automation": {"recurring": True, "cron": "0 7 * * *"}})
    real = loop_mod.is_due

    def boom(expr, since, now, tz=None):
        if boom.tid == "t_bad00002":
            raise RuntimeError("broken")
        return real(expr, since, now, tz)

    s = Scheduler(ws)
    orig = s.tick_ticket

    def track(t, *a):
        boom.tid = t["id"]
        return orig(t, *a)

    monkeypatch.setattr(loop_mod, "is_due", boom)
    monkeypatch.setattr(s, "tick_ticket", track)
    assert s.tick(T(8)) == ["t_ok000002"]
    assert "t_bad00002: pass failed: RuntimeError: broken" in capsys.readouterr().out
    monkeypatch.setattr(s, "tick", lambda now: (_ for _ in ()).throw(RuntimeError("whole pass")))
    s.run_forever(once=True)  # returns instead of ending the process with a traceback
    assert "pass failed: RuntimeError: whole pass" in capsys.readouterr().out


def test_the_workspace_zone_is_read_past_a_byte_order_mark(tmp_path):
    """ORCH-5500: Notepad and Windows PowerShell 5 put a byte order mark first in config.toml."""
    (tmp_path / ".orch").mkdir()
    text = '[workspace]\ntz = "Pacific/Auckland"\n'
    (tmp_path / ".orch" / "config.toml").write_text(text, encoding="utf-8-sig")
    assert plain.workspace_tz(tmp_path) == "Pacific/Auckland"
