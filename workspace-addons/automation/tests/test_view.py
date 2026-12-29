import json
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest
from conftest import T, add_ticket

from orch_automation import runner
from orch_automation.cli import main
from orch_automation.loop import Scheduler
from orch_automation.view import build

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts" / "addon-view.schema.json").read_text()
)


@pytest.fixture(autouse=True)
def utc(set_tz):
    """Views show local time: run these tests in UTC."""
    set_tz("UTC")


def check(view):
    jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker()).validate(view)
    assert len(json.dumps(view)) < 256_000


def blocks(view, type_, title=None):
    return [
        b
        for b in view["blocks"]
        if b["type"] == type_ and (title is None or b.get("title", "").split(" · ")[0] == title)
    ]


def test_empty_view_is_valid(ws):
    v = build(ws, T(8))
    check(v)
    assert {b["type"] for b in v["blocks"]} == {"list", "footnote"}  # no schedules: no table, no week
    (sch,) = blocks(v, "list", "Repeating")  # the same word as the table it becomes, its title above the card
    assert sch["items"] == [] and sch["above"] is True and sch["empty"]["title"] == "No repeats yet"
    assert "stopped" in v["notice"] and "Ask your helper" not in v["notice"] and "Press" not in v["notice"]
    assert v["button"] == {"label": "Start", "action": {"op": "addon.start"}}


def test_schedule_listed_as_a_table_with_the_week_ahead(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(
        ws,
        "t_rec00001",
        title="Weekly <b>report</b>",
        ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}},
    )
    v = build(ws, T(8))
    check(v)
    assert not blocks(v, "stat")
    (table,) = blocks(v, "table")
    assert [c["label"] for c in table["columns"]] == ["Ticket", "Plan", "Next time", "Last time"]
    (row,) = table["rows"]
    assert row["cells"]["schedule"] == "Weekly breport/b" and row["cells"]["repeats"] == "Mondays at 07:00"
    assert row["cells"]["last"] == "Not yet" and row["link"] == "t_rec00001"
    assert not blocks(v, "calendar")  # one schedule: no week strip (fb20)


def test_recent_runs_short_list_with_titles(ws):
    add_ticket(
        ws, "t_wake002", title="Bank check", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"}
    )
    s = Scheduler(ws)
    s.tick(T(8))
    (ws / "ended-t_wake002").write_text("")  # ended at once, wrote nothing: a fast fail
    s.tick(T(8, 1))
    v = build(ws, T(9))
    check(v)
    (lst,) = blocks(v, "table", "Recent starts")  # one line per start since ORCH-537
    assert lst["compact"] is True
    assert lst["rows"][0]["cells"] == {"ticket": "Bank check", "when": "Wed 08:00", "result": "Stopped"}
    assert lst["rows"][0]["link"] == "t_wake002"
    assert "exit" not in json.dumps(lst).lower()


def test_good_run_has_duration(ws):
    add_ticket(ws, "t_wake003", title="Good", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    s = Scheduler(ws)
    s.tick(T(8))
    import os
    import time

    (ws / "ended-t_wake003").write_text("")
    os.utime(ws / ".orch/run/logs/t_wake003-r1.log", (time.time() + 60, time.time() + 60))
    s.tick(T(8, 1))
    v = build(ws, T(9))
    check(v)
    row = blocks(v, "table", "Recent starts")[0]["rows"][0]
    assert row["cells"]["result"].startswith("Done in ")


def test_view_is_read_only_and_cli_prints_json(ws, capsys):
    add_ticket(ws, "t_wake004")
    before = sorted(p.name for p in (ws / ".orch").rglob("*") if p.is_file())
    assert main(["--dir", str(ws), "view", "--json"]) == 0
    check(json.loads(capsys.readouterr().out))
    assert before == sorted(p.name for p in (ws / ".orch").rglob("*") if p.is_file())


def test_frequent_repeat_is_one_row(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(
        ws,
        "t_five0001",
        title="TEST: every 5 min",
        ext={"automation": {"recurring": True, "cron": "*/5 * * * *"}},
    )
    v = build(ws, T(15, 2))
    check(v)
    (rep,) = blocks(v, "table")
    assert len(rep["rows"]) == 1 and rep["rows"][0]["cells"]["repeats"] == "Every 5 minutes"


def test_notice_says_next_run_when_running(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(ws, "t_hour0001", ext={"automation": {"recurring": True, "cron": "0 * * * *"}})
    v = build(ws, T(8))
    check(v)
    assert v["notice"].startswith("On. Next: ")
    assert "button" not in v


def test_a_paused_workspace_promises_no_next_run(ws, monkeypatch, capsys):
    """R8.6: `orch pause` stops every repeat, so the page and `orch automation status` say that, not "On. Next: "."""
    from orch_automation import cli, service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(ws, "t_hour0001", ext={"automation": {"recurring": True, "cron": "0 * * * *"}})
    (ws / ".orch" / "run").mkdir(parents=True, exist_ok=True)
    (ws / ".orch" / "run" / "paused.json").write_text('{"by": "human:anna"}')
    v = build(ws, T(8))
    check(v)
    assert v["notice"].startswith("Automation is paused") and v["notice_tone"] == "warn"
    (rep,) = blocks(v, "table")
    assert rep["rows"][0]["cells"]["next"] == "Paused"
    # ORCH-5387: the week of coming times is a promise too (it shows with two or more repeats)
    add_ticket(ws, "t_day00001", ext={"automation": {"recurring": True, "cron": "30 6 * * *"}})
    assert blocks(build(ws, T(8)), "calendar") == []
    (empty,) = [x for x in blocks(build(ws, T(8)), "list") if x["title"] == "Recent starts"]
    assert empty["empty"]["text"] == "Use Start now to run one sooner."
    (ws / ".orch" / "run" / "paused.json").unlink()
    assert len(blocks(build(ws, T(8)), "calendar")) == 1
    (ws / ".orch" / "run" / "paused.json").write_text('{"by": "human:anna"}')
    monkeypatch.chdir(ws)
    assert cli.main(["status"]) == 0
    assert "paused: nothing starts by itself" in capsys.readouterr().out


def test_no_notice_row_when_running_with_nothing_planned(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    v = build(ws, T(8))
    check(v)
    assert "notice" not in v and "Nothing planned" not in str(v)


@pytest.mark.parametrize(
    "cron,words",
    [
        ("* * * * *", "Every minute"),
        ("*/5 * * * *", "Every 5 minutes"),
        ("0 * * * *", "Every hour"),
        ("15 * * * *", "Every hour at 15 past"),
        ("0 */1 * * *", "Every hour"),
        ("0 */3 * * *", "Every 3 hours"),
        ("30 6 * * *", "Every day at 06:30"),
        ("0 8 * * 1", "Mondays at 08:00"),
        ("0 8 * * mon,thu", "Mondays and Thursdays at 08:00"),
        ("0 8 * * 1-5", "Weekdays at 08:00"),
        ("0 8 * * 6,0", "Weekends at 08:00"),
        ("0 9 1 * *", "Every month on day 1 at 09:00"),
        ("0 9 31 * *", "Every month on day 31 (the last day in shorter months) at 09:00"),
        ("0 9 1 1 *", "On a custom plan (0 9 1 1 *)"),
        ("*/1 * * * *", "Every minute"),
    ],
)
def test_cron_in_plain_words(cron, words):
    from zoneinfo import ZoneInfo

    from orch_automation.view import cron_human

    assert cron_human(cron, ZoneInfo("UTC"), None, ZoneInfo("UTC")) == words


def test_cron_words_are_in_the_local_zone_never_utc():
    from zoneinfo import ZoneInfo

    from orch_automation.view import cron_human

    zh, ny = ZoneInfo("Europe/Zurich"), ZoneInfo("America/New_York")
    assert cron_human("0 7 * * *", None, T(8), zh) == "Every day at 08:00"
    assert cron_human("0 7 * * *", zh, T(8), zh) == "Every day at 07:00"
    assert cron_human("0 2 * * 1", None, T(8), ny) == "Sundays at 21:00"  # the day moves with the time


def test_schedule_time_is_shown_once_in_local_time(ws, set_tz, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    """D15: a cron without a zone (read in UTC) must not read '07:00 UTC' next to a local '08:00'."""
    set_tz("Europe/Zurich")
    add_ticket(ws, "t_utc00001", title="Report", ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}})
    add_ticket(
        ws,
        "t_zh000001",
        title="Zurich",
        ext={"automation": {"recurring": True, "cron": "30 9 * * *", "tz": "Europe/Zurich"}},
    )
    v = build(ws, T(8))
    check(v)
    (sch,) = blocks(v, "table")
    rows = {r["cells"]["schedule"]: r["cells"] for r in sch["rows"]}
    utc, zh = rows["Report"], rows["Zurich"]
    assert "UTC" not in utc["repeats"] and utc["repeats"] == "Mondays at 08:00"
    # the next run and the words agree, in this computer's named zone
    assert utc["next"].endswith("08:00 CET")
    assert zh["repeats"] == "Every day at 09:30"


def test_repeats_are_one_row_each_sorted_and_monthly_stays(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(
        ws,
        "t_mon00001",
        title="Close",
        ext={"automation": {"recurring": True, "cron": "0 9 1 * *", "tz": "Europe/Zurich"}},
    )
    add_ticket(
        ws,
        "t_day00001",
        title="Daily",
        ext={"automation": {"recurring": True, "cron": "30 7 * * *", "tz": "Europe/Zurich"}},
    )
    v = build(ws, T(8))
    check(v)
    (rep,) = blocks(v, "table")
    assert [r["link"] for r in rep["rows"]] == ["t_day00001", "t_mon00001"]
    assert rep["rows"][1]["cells"]["repeats"] == "Every month on day 1 at 08:00"  # 09:00 Zurich


def test_listen_section_shows_state_and_arrivals(ws):
    from orch_automation import listen, service

    service_pid = lambda root, clean=False: 1
    import pytest as _p

    mp = _p.MonkeyPatch()
    mp.setattr(service, "running_pid", service_pid)
    try:
        listen._write(
            ws,
            listening=True,
            note="",
            recent=[
                {"id": "m_1", "type": "start", "at": "2026-11-04T07:00:00Z", "seen": True, "allowed": True},
                {
                    "id": "m_2",
                    "type": "delegate",
                    "at": "2026-11-04T07:30:00Z",
                    "seen": False,
                    "allowed": False,
                },
            ],
        )
        v = build(ws, T(8))
    finally:
        mp.undo()
    check(v)
    assert not blocks(v, "stat")
    (arr,) = blocks(v, "list", "Incoming work")
    (relay,) = arr["items"]
    assert relay["title"] == "Phone and other workspaces"
    assert [r.split(" · ")[-1] for r in relay["detail"][0]["lines"]] == ["Waiting for you", "Started"]


def test_schedule_row_has_a_switch_and_buttons(ws):
    add_ticket(
        ws,
        "t_rec00001",
        title="Month-end check",
        status="active",
        ext={
            "automation": {"recurring": True, "cron": "0 8 * * 1-5", "tz": "Europe/Zurich", "agent": "claude"}
        },
    )
    v = build(ws, T(8))
    check(v)
    (sch,) = blocks(v, "table")
    (row,) = sch["rows"]
    assert row["toggle"]["on"] is True and row["toggle"]["action"] == {
        "op": "addon.act",
        "args": {"verb": "toggle", "target": "t_rec00001"},
    }
    assert row["toggle"]["text"] == "Repeats"  # the switch says what it turns on (bug hunt 17 Nov)
    assert row["subtitle"] == "claude"
    assert [a["label"] for a in row["actions"]] == ["Start now", "Edit"]
    assert row["actions"][1]["action"] == {"op": "addon.edit", "args": {"target": "t_rec00001"}}


def test_last_result_comes_from_the_recorded_run(ws):
    add_ticket(ws, "t_rec00004", title="Daily", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})
    runs = ws / ".orch" / "addons" / "automation"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "runs.jsonl").write_text(
        json.dumps({"ticket": "t_rec00004", "at": "2026-11-04T08:00:00Z", "exit": 0}) + "\n"
    )
    v = build(ws, T(9))
    check(v)
    (row,) = blocks(v, "table")[0]["rows"]
    assert row["cells"]["last"].startswith("Done · ")


def test_group_last_result_says_a_script_failed(ws):
    add_ticket(ws, "t_rec00005", title="Pair", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})
    runs = ws / ".orch" / "addons" / "automation"
    runs.mkdir(parents=True, exist_ok=True)
    lines = [
        {"ticket": "t_rec00005", "at": "2026-11-04T08:00:00Z", "exit": 1, "script": "a"},
        {"ticket": "t_rec00005", "at": "2026-11-04T08:00:01Z", "exit": 0, "script": "b"},
    ]
    (runs / "runs.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (row,) = blocks(build(ws, T(9)), "table")[0]["rows"]
    assert row["cells"]["last"].startswith("A script failed · ")


def test_paused_schedule_stays_listed_but_is_not_planned(ws):
    add_ticket(
        ws,
        "t_rec00001",
        title="Close",
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "paused": True}},
    )
    v = build(ws, T(7))
    check(v)
    (row,) = blocks(v, "table")[0]["rows"]
    assert (
        row["toggle"]["on"] is False and row["cells"]["next"] == "Paused"
    )  # ORCH-3745: Paused, not "None"; its switch says Off


def test_webhook_source_has_a_copy_field(ws):
    add_ticket(
        ws,
        "t_hook0001",
        title="Pay suppliers",
        status="waiting",
        waiting_on={"kind": "external", "ref": "wh_abc123"},
    )
    v = build(ws, T(7))
    check(v)
    items = blocks(v, "list", "Incoming work")[0]["items"]
    assert items[0]["detail"][0] == {"label": "Webhook address", "value": "wh_abc123", "copy": True}


def test_rows_show_the_title_without_the_key(ws):
    """ORCH-1697: the key led every row ("MEC-7 · ..."); the row names its ticket by title and links to it."""
    add_ticket(
        ws,
        "t_rec00002",
        title="Weekly report",
        key="MEC-7",
        ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}},
    )
    v = build(ws, T(8))
    check(v)
    (rep,) = blocks(v, "table")
    assert rep["rows"][0]["cells"]["schedule"] == "Weekly report"


def test_repeat_takes_a_key_and_list_shows_it(ws):
    from orch_automation.cli import describe, repeat

    add_ticket(ws, "t_rec00003", title="Bank check", key="MEC-9")
    assert repeat(ws, "mec-9", "0 7 * * 1", False)["ticket"] == "t_rec00003"
    assert [r["key"] for r in describe(ws) if r["ticket"] == "t_rec00003"] == ["MEC-9"]


def test_stopped_scheduler_shows_paused_not_a_countdown(ws):
    add_ticket(ws, "t_rec00003", title="Weekly", ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}})
    v = build(ws, T(8))  # no running service
    check(v)
    (rep,) = blocks(v, "table")
    assert rep["rows"][0]["cells"]["next"] == "Paused"


def test_countdown_words_are_written_in_full():
    from datetime import timedelta

    from orch_automation.view import _in

    assert _in(timedelta(days=3)) == "in 3 days"
    assert _in(timedelta(days=1, hours=2)) == "in 1 day"
    assert _in(timedelta(hours=5)) == "in 5 hours"
    assert _in(timedelta(minutes=1)) == "in 1 minute"


def test_page_has_the_accepted_headings_and_footnote(ws, monkeypatch, set_tz):
    """Coming up (with the week), Recent starts (heading above its card, empty state) and the incoming-work footnote."""
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    set_tz("Europe/Zurich")
    add_ticket(
        ws, "t_rec00009", title="Weekly report", ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}}
    )
    add_ticket(
        ws, "t_rec00010", title="Daily note", ext={"automation": {"recurring": True, "cron": "0 9 * * *"}}
    )
    v = build(ws, T(7))
    check(v)
    (table,) = blocks(v, "table")
    assert (
        table["title"] == "Repeating" and table["meta"] == "2"
    )  # ORCH-537: titled since Once has its own table
    (week,) = blocks(v, "calendar")
    assert week["title"] == "Coming up" and "Workspace time" not in week["meta"]
    (runs,) = blocks(v, "list", "Recent starts")
    assert runs["above"] is True and "meta" not in runs and runs["items"] == []
    # the next start in plain words, by its title, never its number; the button it names is on the page
    assert runs["empty"]["title"] == "Nothing has run yet"
    assert runs["empty"]["text"] == "Daily note starts today at 10:00. Use Start now to run one sooner."
    foot = v["blocks"][-1]
    assert foot["type"] == "footnote" and foot["link"]["to"] == "app:addon/relay"
    # plain words for a person who never heard of the relay (AGENTS.md section 0)
    assert foot["text"] == "Incoming from your phone and other workspaces \u00b7 Off"


def test_stopped_page_promises_no_start_and_footnote_says_why_in_plain_words(ws, monkeypatch):
    """Stopped: Recent starts names no time (nothing starts by itself); a relay that can't be reached is said plainly."""
    from orch_automation import listen, service

    add_ticket(
        ws, "t_rec00011", title="Daily note", ext={"automation": {"recurring": True, "cron": "0 9 * * *"}}
    )
    v = build(ws, T(7))
    (runs,) = blocks(v, "list", "Recent starts")
    assert runs["empty"]["text"] == "Use Start now to run one sooner."
    assert v["blocks"][-1]["text"].endswith("\u00b7 Off")
    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    listen._write(ws, listening=False, note="Not listening: the relay could not be reached just now")
    foot = build(ws, T(7))["blocks"][-1]
    assert (
        foot["text"].endswith("\u00b7 Can't connect just now, trying again") and "relay" not in foot["text"]
    )


@pytest.mark.parametrize("running", [False, True])
def test_relay_off_no_phone_or_relay_words_on_page_or_status(ws, monkeypatch, capsys, running):
    """ORCH-2022 (R1.1): with the relay off here, no incoming footnote, no relay link, no phone words; on: as before."""
    from orch_automation import listen, service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1 if running else None)
    listen._write(
        ws,
        listening=False,
        note=listen.NOT_LISTENING,
        recent=[{"id": "m_1", "type": "start", "at": "2026-11-04T07:00:00Z"}],
    )
    (ws / "relay-off").write_text("")
    v = build(ws, T(8))
    check(v)
    assert not blocks(v, "footnote")
    words = json.dumps(v).lower()
    assert "relay" not in words and "phone" not in words and "other workspaces" not in words
    main(["--dir", str(ws), "status"])
    assert not {"relay", "phone", "listening"} & set(
        capsys.readouterr().out.lower().replace(".", " ").split()
    )

    (ws / "relay-off").unlink()
    v = build(ws, T(8))
    (foot,) = blocks(v, "footnote")
    assert foot["link"] == {"label": "Manage incoming work", "to": "app:addon/relay"}
    assert foot["text"].startswith("Incoming from your phone and other workspaces")
    main(["--dir", str(ws), "status"])
    out = capsys.readouterr().out
    assert ("relay" in out) == running


def test_recent_runs_and_last_result_read_the_same_runs(ws):
    """A run that started (Last result shows it) is in Recent starts too, never "Nothing has run yet"."""
    add_ticket(
        ws,
        "t_rec00009",
        title="Weekly report",
        ext={"automation": {"recurring": True, "cron": "0 8 * * 1", "last_run": "2026-11-04T08:00:00Z"}},
    )
    v = build(ws, T(9))
    check(v)
    (table,) = blocks(v, "table", "Repeating")
    assert table["rows"][0]["cells"]["last"].startswith("Started")
    (lst,) = blocks(v, "table", "Recent starts")
    assert [r["cells"]["ticket"] for r in lst["rows"]] == ["Weekly report"]
    assert lst["rows"][0]["cells"]["result"] == "Started"


def test_a_synced_schedule_not_allowed_here_offers_allow_instead_of_run_now(ws, monkeypatch):
    from orch_automation import view

    add_ticket(
        ws,
        "t_rec00002",
        title="From the other computer",
        status="active",
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "tz": "Europe/Zurich"}},
    )
    monkeypatch.setattr(view, "allowed", lambda root, t: False)
    v = build(ws, T(8))
    check(v)
    (sch,) = blocks(v, "table")
    (row,) = sch["rows"]
    assert [a["label"] for a in row["actions"]] == ["Allow on this computer", "Edit"]
    assert row["actions"][0]["action"] == {"op": "addon.allow", "args": {"target": "t_rec00002"}}


@pytest.mark.parametrize(
    "phrase",
    ["daily 08:00", "every monday 08:00", "0 8 * * 1,3", "monthly 5 08:00", "0 8 */3 * *"],
)
def test_every_phrase_the_dashboard_sends_is_saved_and_listed(ws, monkeypatch, phrase):
    """The dashboard's Save repeat sends one of these phrases: after the save the list must show that row."""
    from orch_automation import service
    from orch_automation.actions import act

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(ws, "t_save0001", title="TEST: save then list")
    assert act(ws, "repeat", "t_save0001", by="human:tester", value=phrase)["recurring"] is True
    (rep,) = blocks(build(ws, T(15, 2)), "table")
    assert [r for r in rep["rows"] if "save then list" in json.dumps(r)], "the saved schedule is not listed"


def _two(ws, monkeypatch, cron_a="0 8 * * 1", cron_b="0 9 * * *"):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(ws, "t_wk000001", title="Weekly", ext={"automation": {"recurring": True, "cron": cron_a}})
    add_ticket(ws, "t_wk000002", title="Daily", ext={"automation": {"recurring": True, "cron": cron_b}})


def test_week_strip_comes_first_and_only_with_two_schedules(ws, monkeypatch):
    """Owner feedback 14 Nov (fb20): the week strip sits above the table; one schedule needs no calendar."""
    _two(ws, monkeypatch)
    v = build(ws, T(7))
    check(v)
    types = [b["type"] for b in v["blocks"]]
    assert types.index("calendar") < types.index("table")
    (week,) = blocks(v, "calendar")
    assert len(week["days"]) == 7 and any(d["items"] for d in week["days"])
    assert len(blocks(v, "table")[0]["rows"]) == 2


def test_no_week_strip_while_automation_is_stopped(ws, monkeypatch):
    """#6600: every Next time said Paused, and Coming up still listed the times of the whole week."""
    from orch_automation import service

    _two(ws, monkeypatch)
    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: None)
    v = build(ws, T(7))
    check(v)
    assert "stopped" in v["notice"] and not blocks(v, "calendar")
    assert [r["cells"]["next"] for r in blocks(v, "table")[0]["rows"]] == ["Paused", "Paused"]


def test_one_schedule_has_no_week_strip(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(ws, "t_wk000003", ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}})
    v = build(ws, T(7))
    check(v)
    assert blocks(v, "table") and not blocks(v, "calendar")


def test_a_repeat_every_few_hours_is_one_item_a_day(ws, monkeypatch):
    """Not the same ticket six times in one day: one item, 'Every 4 h', with the run count."""
    _two(ws, monkeypatch, cron_a="0 */4 * * *")
    (week,) = blocks(build(ws, T(7)), "calendar")
    today = [i for i in week["days"][1]["items"] if i["title"] == "Weekly"]
    assert len(today) == 1 and today[0]["every"] == "Every 4 hours" and "6 times a day" in today[0]["note"]


def test_plain_words_in_the_week_strip_and_the_notice(ws, monkeypatch):
    """UX round 6: no ticket codes in the week strip, 'Every 2 hours', 'times a day', 'today' for the same day."""
    from orch_automation import service
    from orch_automation.view import _every

    assert _every(7200) == "Every 2 hours" and _every(3600) == "Every hour" and _every(300) == "Every 5 min"
    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(
        ws,
        "t_wk000010",
        key="DEM-3",
        title="Answer mail",
        ext={"automation": {"recurring": True, "cron": "0 */2 * * *"}},
    )
    add_ticket(
        ws,
        "t_wk000011",
        key="DEM-4",
        title="Weekly",
        ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}},
    )
    v = build(ws, T(7))
    (week,) = blocks(v, "calendar")
    titles = [i["title"] for d in week["days"] for i in d["items"]]
    assert titles and not any("DEM-" in x for x in titles)
    assert "times a day" in json.dumps(week) and "runs" not in json.dumps(week)
    assert ' h"' not in json.dumps(week)


def test_ran_today_counts_the_local_day_not_the_utc_date(ws, set_tz, monkeypatch):
    """ORCH-89: at 00:30 in Zurich (23:30 UTC the day before) yesterday's runs must not count as today."""
    from datetime import UTC, datetime

    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    set_tz("Europe/Zurich")
    add_ticket(ws, "t_qtr00001", ext={"automation": {"recurring": True, "cron": "*/15 * * * *"}})
    runs = ws / ".orch" / "addons" / "automation"
    runs.mkdir(parents=True, exist_ok=True)
    # 6 runs on the local evening of 4 Nov (UTC 4 Nov 17:00-18:15), 6 after local midnight (UTC 4 Nov 23:00-23:15 ...)
    lines = [
        {"ticket": "t_qtr00001", "at": f"2026-11-04T{17 + i // 4:02d}:{i % 4 * 15:02d}:00Z", "exit": 0}
        for i in range(6)
    ]
    lines += [{"ticket": "t_qtr00001", "at": f"2026-11-04T23:{m:02d}:00Z", "exit": 0} for m in (0, 15)]
    (runs / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))
    v = build(ws, datetime(2026, 11, 4, 23, 20, tzinfo=UTC))  # 00:20 on 5 Nov in Zurich
    assert (
        "Ran" not in v["notice"]
    )  # only 2 runs since local midnight; the 6 of the evening before are not today
    v = build(ws, datetime(2026, 11, 4, 22, 50, tzinfo=UTC))  # 23:50 on 4 Nov in Zurich: all 6 evening runs
    assert v["notice"].endswith("Ran 6 times today")


def test_clip_ends_at_a_word_with_an_ellipsis():
    from orch_automation.view import clip

    long = "Usage stage 1: test with owner's rules, screenshots, one-day side by side with the old page"
    out = clip(long)
    assert len(out) <= 80 and out.endswith("…") and not out.endswith(" …")
    assert long.startswith(out[:-1]) and long[len(out) - 1] == " "
    assert clip("Short title") == "Short title"
    assert clip("x" * 100) == "x" * 79 + "…"


def test_long_calendar_titles_end_at_a_whole_word_with_an_ellipsis():
    from orch_automation.view import clean

    long = "Usage stage 1: test with owner's rules, screenshots, one-day side by side with the old page"
    out = clean(long)
    assert out.endswith("…") and len(out) <= 80 and long.startswith(out[:-1])
    assert long[len(out) - 1] == " "
    assert clean("Weekly report") == "Weekly report"


def test_one_time_wake_up_is_a_row_marked_once(ws, monkeypatch):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    add_ticket(
        ws,
        "t_once0001",
        title="Check the build",
        waiting_on={"kind": "time", "until": "2026-11-04T10:00:00Z"},
    )
    add_ticket(ws, "t_rec00002", title="Weekly", ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}})
    v = build(ws, T(8))
    check(v)
    # ORCH-537: repeats and one-time wake-ups sit in two compact tables
    (rep,) = blocks(v, "table", "Repeating")
    (once,) = blocks(v, "table", "Once")
    assert [r["cells"]["schedule"] for r in rep["rows"]] == ["Weekly"]
    assert rep["rows"][0]["cells"]["repeats"] == "Mondays at 07:00" and rep["rows"][0]["toggle"]
    assert [c["label"] for c in once["columns"]] == ["Ticket", "Starts"]
    (row,) = once["rows"]
    assert row["cells"] == {"schedule": "Check the build", "next": "Wed 4 Nov, 10:00 UTC"}
    assert "subtitle" not in row and "toggle" not in row
    assert [a["label"] for a in row["actions"]] == ["Start now"]
    assert rep["compact"] and once["compact"] and rep["show"] == once["show"] == 5


def test_long_tables_show_five_rows_then_show_more(ws, monkeypatch):
    """ORCH-537: every row is sent (up to 100), the page shows five and the rest behind Show more."""
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    for n in range(8):
        add_ticket(
            ws,
            f"t_wake{n:04d}",
            title=f"Wake {n}",
            waiting_on={"kind": "time", "until": "2026-11-04T10:00:00Z"},
        )
    v = build(ws, T(8))
    check(v)
    assert not blocks(v, "table", "Repeating")
    (once,) = blocks(v, "table", "Once")
    assert len(once["rows"]) == 8 and once["show"] == 5 and once["more"] == 0


# ---- ORCH-1861: the zone the repeat window's time is read in, and a Next time that names its zone ----------------
def _next_cell(v, title):
    (sch,) = blocks(v, "table", "Repeating")
    return {r["cells"]["schedule"]: r["cells"]["next"] for r in sch["rows"]}[title]


def _scheduler_next(ws, tid, now):
    """The instant the scheduler itself would start this repeat (loop.tz_of + next_after)."""
    from orch_automation.cron import next_after

    sched = json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())["ext"]["automation"]
    return next_after(sched["cron"], now, Scheduler(ws).tz_of(sched))


def test_zones_name_a_new_repeat_s_default_and_each_saved_repeat_s_zone(ws, set_tz):
    set_tz("America/New_York")  # this computer; no [workspace] tz
    add_ticket(
        ws,
        "t_named001",
        title="Named",
        ext={"automation": {"recurring": True, "cron": "0 8 * * 1", "tz": "Europe/Zurich"}},
    )
    add_ticket(ws, "t_old00001", title="Old", ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}})
    add_ticket(ws, "t_plain001", title="Not a repeat")
    v = build(ws, T(8))
    check(v)
    assert v["zones"] == {
        "new": "America/New_York",
        "repeats": {"t_named001": "Europe/Zurich", "t_old00001": "UTC"},
    }
    # [workspace] tz: what `repeat` saves without --tz, and what the scheduler reads an old zone-less repeat in
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "Asia/Tokyo"\n')
    v = build(ws, T(8))
    assert v["zones"] == {
        "new": "Asia/Tokyo",
        "repeats": {"t_named001": "Europe/Zurich", "t_old00001": "Asia/Tokyo"},
    }
    assert v["zones"]["repeats"]["t_old00001"] == Scheduler(ws).tz_of({}).key


def test_new_repeat_zone_is_the_zone_repeat_saves(ws, set_tz):
    from orch_automation import cli, plain

    set_tz("Europe/Zurich")
    add_ticket(ws, "t_new00001", title="New")
    cli.repeat(ws, "t_new00001", "every monday 08:00", False)
    saved = json.loads((ws / ".orch" / "tickets" / "t_new00001.json").read_text())["ext"]["automation"]
    assert saved["tz"] == plain.new_repeat_zone(ws) == build(ws, T(8))["zones"]["repeats"]["t_new00001"]


@pytest.mark.parametrize(
    ("here", "ext", "now", "shown"),
    [
        # a named zone, read on a computer in that zone
        ("Europe/Zurich", {"cron": "0 8 * * 1", "tz": "Europe/Zurich"}, T(8), "Mon 9 Nov, 08:00 CET"),
        # an old zone-less repeat runs at 08:00 UTC: on this computer that is 09:00, said with its zone
        ("Europe/Zurich", {"cron": "0 8 * * 1"}, T(8), "Mon 9 Nov, 09:00 CET"),
        # the computer is a day behind the repeat's zone: Monday 08:00 in Zurich is Sunday evening there
        ("America/Los_Angeles", {"cron": "0 8 * * 1", "tz": "Europe/Zurich"}, T(8), "Sun 8 Nov, 23:00 PST"),
        # a daylight-saving change between now and the run (Zurich moves on 29 Mar 2026): 08:00 UTC is 10:00 CEST
        (
            "Europe/Zurich",
            {"cron": "0 8 * * *"},
            datetime(2026, 3, 28, 12, tzinfo=UTC),
            "Sun 29 Mar, 10:00 CEST",
        ),
        # a named zone across its own change: 08:00 Zurich time stays 08:00, the label moves to summer time
        (
            "Europe/Zurich",
            {"cron": "0 8 * * *", "tz": "Europe/Zurich"},
            datetime(2026, 3, 28, 12, tzinfo=UTC),
            "Sun 29 Mar, 08:00 CEST",
        ),
    ],
)
def test_next_time_names_its_zone_and_agrees_with_the_scheduler(
    ws, set_tz, monkeypatch, here, ext, now, shown
):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    set_tz(here)
    add_ticket(ws, "t_rep00001", title="Report", ext={"automation": {"recurring": True, **ext}})
    v = build(ws, now)
    check(v)
    assert _next_cell(v, "Report") == shown
    at = _scheduler_next(ws, "t_rep00001", now).astimezone()
    assert shown == f"{at:%a} {at.day} {at:%b, %H:%M} {at.tzname()}"


def test_a_zone_less_repeat_in_a_workspace_with_a_zone_shows_the_scheduler_s_time(ws, set_tz, monkeypatch):
    """The scheduler reads an old repeat in [workspace] tz when there is one; the list said UTC's time before."""
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    set_tz("Europe/Zurich")
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "Asia/Tokyo"\n')
    add_ticket(ws, "t_old00001", title="Old", ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}})
    v = build(ws, T(8))
    at = _scheduler_next(ws, "t_old00001", T(8)).astimezone()
    assert _next_cell(v, "Old") == f"{at:%a} {at.day} {at:%b, %H:%M} CET" == "Mon 9 Nov, 00:00 CET"


def test_a_long_zone_name_becomes_its_offset():
    from datetime import timedelta, timezone

    from orch_automation.view import _basis

    assert (
        _basis(datetime(2026, 11, 9, 8, tzinfo=timezone(timedelta(hours=1), "W. Europe Standard Time")))
        == "UTC+01:00"
    )
    assert (
        _basis(
            datetime(
                2026,
                11,
                9,
                8,
                tzinfo=timezone(timedelta(hours=-3, minutes=-30), "Newfoundland Standard Time"),
            )
        )
        == "UTC-03:30"
    )


# ---- ORCH-1969: the calendar and the notice name the zone their times are in, as the list's Next time does --------
@pytest.mark.parametrize(
    "here, now, meta, notice",
    [
        ("Europe/Zurich", T(7), "4\u201310 November \u00b7 CET", "On. Next: today at 09:00 CET"),
        ("America/New_York", T(7), "4\u201310 November \u00b7 EST", "On. Next: today at 03:00 EST"),
        # the week crosses the change from summer time: both names
        (
            "Europe/Zurich",
            datetime(2026, 10, 22, 7, tzinfo=UTC),
            "22\u201328 October \u00b7 CEST / CET",
            "On. Next: today at 10:00 CEST",
        ),
    ],
)
def test_calendar_and_notice_name_their_zone(ws, set_tz, monkeypatch, here, now, meta, notice):
    from orch_automation import service

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)
    set_tz(here)
    add_ticket(ws, "t_rec00011", title="Daily", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})
    add_ticket(ws, "t_rec00012", title="Weekly", ext={"automation": {"recurring": True, "cron": "0 8 * * 1"}})
    v = build(ws, now)
    check(v)
    (week,) = blocks(v, "calendar")
    assert week["meta"] == meta
    assert v["notice"] == notice


def test_identical_recent_starts_fold_into_one_line_with_a_count(ws):
    """The same repeat ending the same way in the same minute is one line, 'x3' (ORCH-2629)."""
    add_ticket(ws, "t_wake009", title="Same", waiting_on={"kind": "time", "until": "2026-11-04T08:00:00Z"})
    run = {"at": "2026-11-04T08:00:00Z", "ticket": "t_wake009", "exit": 0, "took": 60}
    runs_ = [dict(run), dict(run), dict(run)]
    import orch_automation.view as vw

    orig = vw._runs
    vw._runs = lambda root: runs_
    try:
        v = build(ws, T(9))
    finally:
        vw._runs = orig
    rows = blocks(v, "table", "Recent starts")[0]["rows"]
    assert len(rows) == 1 and rows[0]["cells"]["ticket"].endswith(" ×3")


def test_what_repeats_found_is_compact_so_no_heading_is_pushed_out():
    import inspect

    import orch_automation.view as vw

    assert '"compact": True' in inspect.getsource(vw.roles_table)


def _helper_repeat(ws, runs, last_run="2026-11-02T08:00:00Z"):
    add_ticket(
        ws,
        "t_rec00007",
        title="Daily helper",
        runs=runs,
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "agent": "claude", "last_run": last_run}},
    )
    v = build(ws, T(9))
    check(v)
    (row,) = blocks(v, "table")[0]["rows"]
    return row


def test_last_time_says_running_while_the_helper_run_goes_on(ws):
    row = _helper_repeat(ws, [{"id": "r_aaaaaaaa", "agent": "claude", "started": "2026-11-02T08:00:05Z"}])
    assert row["cells"]["last"] == "Running \u00b7 since Mon 08:00"  # ORCH-3745: not a bare "Started"


def test_last_time_says_done_when_the_helper_run_ended(ws):
    run = {"id": "r_aaaaaaaa", "agent": "claude", "started": "2026-11-02T08:00:05Z"}
    row = _helper_repeat(ws, [{**run, "ended": "2026-11-02T08:12:00Z", "minutes": 12}])
    assert row["cells"]["last"] == "Done \u00b7 Mon 08:12"


def test_an_old_helper_run_does_not_stand_for_the_newest_start(ws):
    old = {
        "id": "r_aaaaaaaa",
        "agent": "claude",
        "started": "2026-10-20T08:00:00Z",
        "ended": "2026-10-20T08:05:00Z",
    }
    row = _helper_repeat(ws, [old])
    assert row["cells"]["last"] == "Started \u00b7 Mon 08:00"  # nothing recorded the newest start yet


def test_start_now_on_a_helper_repeat_asks_once_with_the_cost(ws):
    row = _helper_repeat(ws, [])
    (start,) = [a for a in row["actions"] if a["label"] == "Start now"]
    assert start["confirm"] == "Start a helper now? It uses your plan time."


def test_start_now_on_a_script_repeat_asks_nothing(ws):
    add_ticket(
        ws,
        "t_rec00008",
        title="Sync",
        ext={"automation": {"recurring": True, "cron": "0 8 * * *", "script": "sync"}},
    )
    v = build(ws, T(9))
    check(v)
    (row,) = blocks(v, "table")[0]["rows"]
    assert all("confirm" not in a for a in row["actions"])  # a script spends no plan time


def test_recent_starts_say_how_the_helper_run_went(ws):
    run = {
        "id": "r_aaaaaaaa",
        "agent": "claude",
        "started": "2026-11-02T08:00:05Z",
        "ended": "2026-11-02T08:12:00Z",
    }
    _helper_repeat(ws, [{**run, "minutes": 12}])
    (recent,) = [b for b in blocks(build(ws, T(9)), "table") if b.get("title") == "Recent starts"]
    assert [r["cells"]["result"] for r in recent["rows"]] == ["Done in 12 min"]  # ORCH-3745: not "Started"


def test_a_repeats_linked_tickets_show_the_status_words_of_the_word_list():
    from orch_automation import view

    t = {"id": "t_a", "title": "Weekly report", "status": "ready"}
    kids = [{"id": "t_b", "title": "One run", "status": "dropped", "parent": "t_a"}]
    assert [x["status"]["label"] for x in view._linked(t, [t, *kids])] == ["To do", "Won't do"]


def _finished_helper_repeat(ws, code):
    """A repeat whose helper run ended: core's run record (no outcome in it) and automation's own finished line,
    written with the time of the start, a few seconds before the helper began."""
    add_ticket(
        ws,
        "t_rec00009",
        title="Daily helper",
        runs=[
            {
                "id": "r_aaaaaaaa",
                "agent": "claude",
                "started": "2026-11-02T08:00:05Z",
                "ended": "2026-11-02T08:30:00Z",
                "minutes": 30,
            }
        ],
        ext={
            "automation": {
                "recurring": True,
                "cron": "0 8 * * *",
                "agent": "claude",
                "last_run": "2026-11-02T08:00:00Z",
            }
        },
    )
    runner.history(ws, "t_rec00009", "2026-11-02T08:00:00Z", 1800, code)
    v = build(ws, T(9))
    check(v)
    (row,) = blocks(v, "table")[0]["rows"]
    (recent,) = [b for b in blocks(v, "table") if b.get("title") == "Recent starts"]
    return row["cells"]["last"], [r["cells"]["result"] for r in recent["rows"]]


def test_last_time_says_stopped_when_the_helper_run_was_stopped(ws):
    # stopped by its time limit, or ended at once: Recent starts said "Stopped", Last time said "Done"
    assert _finished_helper_repeat(ws, 1) == ("Stopped \u00b7 Mon 08:30", ["Stopped"])


def test_last_time_says_done_when_the_helper_run_ended_well(ws):
    assert _finished_helper_repeat(ws, 0) == ("Done \u00b7 Mon 08:30", ["Done in 30 min"])


@pytest.mark.parametrize(
    ("hidden", "name"),
    [({"general": True}, "Chat"), ({"manager": True}, "Manager"), (None, "A deleted ticket")],
)
def test_recent_starts_name_a_run_whose_ticket_is_in_no_list(ws, monkeypatch, hidden, name):
    """Automation starts the helper that answers in Chat: that run belongs to Chat's own hidden ticket, which no list
    holds. Its row showed no name at all (full test, 28 Dec); the same for a ticket deleted since."""
    from orch_automation import orchcli

    if hidden:
        add_ticket(ws, "t_hidden01", title="General", **hidden)
    monkeypatch.setattr(orchcli, "tickets", lambda root: [])  # like core: a hidden ticket is in no list
    runner.history(ws, "t_hidden01", "2026-11-04T08:00:00Z", 70, 0)
    v = build(ws, T(9))
    check(v)
    (row,) = blocks(v, "table", "Recent starts")[0]["rows"]
    assert row["cells"]["ticket"] == name and "link" not in row
