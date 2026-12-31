"""ORCH-4520: the Queue tab's data (queueview.build, a pure function of the facts gather reads) and its ops."""

import json
import os

import pytest

from orch_dashboard import queueview
from orch_dashboard.actions import BadRequest, build_argv

NOW = 1_800_000_000.0  # a fixed "now"; every time below is relative to it


def iso(minutes_ago):
    return queueview._iso(NOW - minutes_ago * 60)


def tk(tid, **kw):
    base = {
        "id": tid,
        "key": "ORCH-" + tid[2:],
        "title": "Ticket " + tid,
        "status": "ready",
        "priority": "normal",
        "revision": 3,
        "due": None,
        "waiting_on": None,
        "question": None,
        "estimate": None,
        "repeat": None,
        "why_not": None,
    }
    base.update(kw)
    return base


def facts(**over):
    f = {
        "now": NOW,
        "settings": {
            "dispatcher": True,
            "auto_max": 3,
            "live_max": 5,
            "budget_cap": 100,
            "prepare_on_save": True,
        },
        "target": {
            "target": 3,
            "helpers": 3,
            "most": 3,
            "held": None,
            "why": "weekly budget 45 % used, on pace",
        },
        "budget": {"used": 45.0, "word": "on pace", "accounts": 1, "resets_at": None},
        "line_why": None,
        "running": [],
        "line": [],
        "picks": [],
        "tickets": [],
    }
    f.update(over)
    return f


def test_schedule_never_goes_above_the_limits_and_unknown_times_free_nobody():
    running = [{"id": "a", "left": 15}, {"id": "b", "left": 30}, {"id": "c", "left": None}]
    pend = [
        {"id": "x", "ready": 0, "auto": True},
        {"id": "y", "ready": 0, "auto": True},
        {"id": "z", "ready": 0, "auto": True},
    ]
    at = queueview.schedule(running, pend, all_max=3, auto_max=3)
    assert at == {"x": 15, "y": 30}  # z: every later helper's time is unknown
    # a person's own start goes up to the helper limit, past Helpers working at once
    at = queueview.schedule(running, [{"id": "p", "ready": 0, "auto": False}], all_max=4, auto_max=3)
    assert at == {"p": 0}
    # the budget start's own target holds orch's picks lower
    at = queueview.schedule([], [{"id": "q", "ready": 0, "auto": True, "cap": 0}], all_max=9, auto_max=3)
    assert at == {}


def test_build_groups_chains_and_times():
    tickets = [
        tk("t_run1", status="active", estimate=60.0),
        tk("t_run2", status="active", estimate=None),
        tk("t_line1"),
        tk("t_pick1", due="2026-12-24"),
        tk("t_after1", status="waiting", waiting_on={"kind": "ticket", "ref": "ORCH-run1", "on": "review"}),
        tk("t_after2", status="waiting", waiting_on={"kind": "ticket", "ref": "t_after1", "on": "done"}),
        tk("t_time1", status="waiting", waiting_on={"kind": "time", "until": "2027-01-15T08:00:00Z"}),
        tk("t_rep1", status="active", repeat={"cron": "0 8 * * 1", "next_run": "2027-01-11T07:00:00Z"}),
        tk("t_ask1", status="active", question="q2"),
        tk("t_stop1", why_not="a person stopped its helper"),
        tk("t_back1", status="open", why_not="it is in Backlog"),
        tk("t_back2", status="open", why_not="it is in Backlog"),
    ]
    f = facts(
        running=[
            {"id": "t_run1", "state": "working", "since": iso(1), "started_at": iso(20)},
            {"id": "t_run2", "state": "working", "since": iso(1), "started_at": iso(5)},
        ],
        line=[{"id": "t_line1", "priority": "normal", "by_hand": True}],
        picks=[{"id": "t_pick1", "rank": "ready"}],
        tickets=tickets,
    )
    out = queueview.build(f)
    assert [r["id"] for r in out["running"]] == ["t_run1", "t_run2"]
    assert out["running"][0]["left"] == 40 and out["running"][1]["left"] is None  # 60 min estimate, 20 run
    assert [(x["id"], x["source"], x["place"]) for x in out["line"]] == [
        ("t_line1", "line", 1),
        ("t_pick1", "pick", 2),
    ]
    # two helpers work and 3 at once: the person's start and one pick go now
    assert out["line"][0]["at"] == 1 and out["line"][1].get("at") is None
    after = {a["id"]: a for a in out["after"]}
    assert after["t_after1"]["on"] == "t_run1" and after["t_after1"]["event"] == "review"
    assert after["t_after2"]["on"] == "t_after1" and after["t_after2"]["event"] == "done"
    assert after["t_after2"].get("at") is None  # Done waits for a person: no time
    assert [x["id"] for x in out["timed"]] == ["t_rep1", "t_time1"]
    assert out["timed"][0]["repeat"] == "0 8 * * 1"
    assert [(n["id"], n["why"]) for n in out["needs"]] == [("t_ask1", "question")]
    assert [(w["id"], w["kind"]) for w in out["wont"]] == [("t_stop1", "stopped")]
    assert out["backlog"] == 2 and out["follow"] == 2
    assert out["next"] == {"id": "t_line1", "at": 1}


def test_a_waiting_ticket_joins_when_the_one_it_follows_is_in_review():
    tickets = [
        tk("t_run1", status="active", estimate=30.0),
        tk("t_after1", status="waiting", waiting_on={"kind": "ticket", "ref": "t_run1", "on": "review"}),
        tk("t_pick1"),
    ]
    f = facts(
        settings={
            "dispatcher": True,
            "auto_max": 1,
            "live_max": None,
            "budget_cap": 100,
            "prepare_on_save": True,
        },
        target={"target": 1, "held": None},
        running=[{"id": "t_run1", "state": "working", "since": iso(1), "started_at": iso(0)}],
        picks=[{"id": "t_pick1", "rank": "ready"}],
        tickets=tickets,
    )
    out = queueview.build(f)
    after = out["after"][0]
    assert after["at"] == 30  # its ticket's helper is free then and it goes ahead of the normal picks
    assert out["line"][0].get("at") is None
    # #6484: with nothing here that starts a waiting ticket it has no time, and the pick takes the free place
    out = queueview.build({**f, "starts_waits": False})
    assert out["after"][0].get("at") is None and out["line"][0]["at"] == 30


def test_the_ticket_a_waiting_one_follows_has_its_name_never_an_id():
    """ORCH-4959: it is in Backlog, waits for a pull request, is in Review, is gone, or is in another workspace."""

    def wait(ref, **kw):
        return {"status": "waiting", "waiting_on": {"kind": "ticket", "ref": ref, "on": "done", **kw}}

    tickets = [
        tk("t_back1", status="open", why_not="it is in Backlog"),
        tk("t_pull1", status="waiting", waiting_on={"kind": "pr", "ref": "https://github.com/o/r/pull/7"}),
        tk("t_a1", **wait("t_back1")),
        tk("t_a2", **wait("ORCH-pull1")),
        tk("t_a3", **wait("t_seen1")),
        tk("t_a4", **wait("t_gone1")),
        tk("t_a5", **wait("ORCH-back1", workspace="ws_abcdef0123")),
    ]
    others = [{"id": "t_seen1", "key": "ORCH-9", "title": "In Review"}]
    out = queueview.build(facts(tickets=tickets, others=others))
    assert [(a["on"], a["on_title"]) for a in out["after"]] == [
        ("t_back1", "Ticket t_back1"),
        ("t_pull1", "Ticket t_pull1"),
        ("t_seen1", "In Review"),
        (None, ""),
        (None, "ORCH-back1"),
    ]


def test_the_followed_ticket_comes_with_its_key_and_state():
    """ORCH-5291: the page names it "KEY Title" with its state, also when the wait holds its id."""

    def wait(ref):
        return {"status": "waiting", "waiting_on": {"kind": "ticket", "ref": ref, "on": "done"}}

    tickets = [tk("t_back1", status="open", why_not="it is in Backlog"), tk("t_a1", **wait("t_back1"))]
    others = [{"id": "t_seen1", "key": "ORCH-9", "title": "Sent", "status": "done"}]
    tickets += [tk("t_a2", **wait("t_seen1")), tk("t_a3", **wait("t_gone1"))]
    out = queueview.build(facts(tickets=tickets, others=others))
    assert [(a["on_ticket"], a["on_status"]) for a in out["after"]] == [
        ("ORCH-back1", "open"),
        ("ORCH-9", "done"),
        (None, None),
    ]


def test_gather_reads_the_state_of_a_done_ticket_that_another_one_waits_for(ws):
    from orch import tickets as core

    first = core.create(ws, "Write the text", by="human:Test")
    second = core.create(ws, "Send the text", by="human:Test")
    core.wait(ws, second["id"], None, f"ticket:{first['id']}", "human:Test", event="done")
    core.patch(ws, first["id"], first["revision"], json.dumps({"status": "done"}), "human:Test")
    others = queueview.gather(ws)["others"]
    assert [(t["key"], t["status"]) for t in others] == [(first["key"], "done")]


def test_gather_names_a_ticket_in_review_that_another_one_waits_for(ws):
    from orch import tickets as core

    first = core.create(ws, "Write the text", by="human:Test")
    second = core.create(ws, "Send the text", by="human:Test")
    core.patch(ws, first["id"], first["revision"], json.dumps({"status": "review"}), "human:Test")
    core.wait(ws, second["id"], None, f"ticket:{first['id']}", "human:Test", event="done")
    out = queueview.load_queue(ws)
    assert [(a["on"], a["on_title"]) for a in out["after"]] == [(first["id"], "Write the text")]
    assert [(a["on_ticket"], a["on_status"]) for a in out["after"]] == [(first["key"], "review")]

    # Move to To do on it needs its revision, also before the page's state lists the ticket
    assert out["after"][0]["on_revision"] == core.load(ws, first["id"])["revision"]


def test_changing_one_wait_the_way_the_page_does_keeps_the_other_waits(ws):
    """ORCH-5474: the two steps the page sends for a ticket with several waits (add the new one with also, then
    clear only the old one), and the Review/Done switch with also, leave every other wait in place."""
    from orch import tickets as core

    a, b, c, d = (core.create(ws, name, by="human:Test") for name in ("Write", "Check", "Print", "Send"))
    core.wait(ws, d["id"], None, f"ticket:{a['id']}", "human:Test", event="review")
    core.wait(ws, d["id"], None, f"ticket:{b['id']}", "human:Test", event="review", also=True)
    (row,) = queueview.load_queue(ws)["after"]
    assert (row["on"], row["more"]) == (b["id"], 1)

    def run(args):
        argv = build_argv("ticket.wait", {"ticket": d["id"], **args})
        flags = dict(f.removeprefix("--").partition("=")[::2] for f in argv[2:] if f.startswith("--"))
        core.wait(
            ws,
            d["id"],
            None,
            flags.get("on"),
            "human:Test",
            clear="clear" in flags,
            event=flags.get("event"),
            also="also" in flags,
        )

    run({"on": c["id"], "event": "review", "also": True})
    run({"clear": True, "on": row["on_key"]})
    run({"on": c["id"], "event": "done", "also": True})
    waits = core.load(ws, d["id"])["waits"]
    assert sorted((w["ref"], w["on"]) for w in waits) == sorted([(a["id"], "review"), (c["id"], "done")])


def test_picks_wait_while_start_by_themselves_is_off_or_held_and_quiet_helpers_need_you():
    tickets = [tk("t_pick1"), tk("t_run1", status="active")]
    running = [{"id": "t_run1", "state": "quiet", "since": iso(25), "started_at": iso(60)}]
    off = facts(
        settings={"dispatcher": False, "auto_max": 3, "live_max": None},
        picks=[{"id": "t_pick1"}],
        tickets=tickets,
        running=running,
    )
    out = queueview.build(off)
    assert out["line"][0]["off"] == "auto_off" and out["line"][0].get("at") is None
    assert [(n["id"], n["why"], n["quiet_min"]) for n in out["needs"]] == [("t_run1", "quiet", 25)]
    held = facts(
        target={"target": 2, "held": "automation is paused"}, picks=[{"id": "t_pick1"}], tickets=tickets
    )
    assert queueview.build(held)["line"][0]["off"] == "held"


def test_picks_wait_while_nothing_here_starts_them():
    """ORCH-5761: the switch is on, but Automation does not run: no time is promised."""
    on = {"dispatcher": True, "auto_max": 3, "live_max": None}
    f = {"picks": [{"id": "t_pick1"}], "tickets": [tk("t_pick1")]}
    row = queueview.build(facts(settings={**on, "runs": False}, **f))["line"][0]
    assert row["off"] == "idle" and row.get("at") is None
    for runs in (True, None):  # it runs; an older core that cannot say
        assert "off" not in queueview.build(facts(settings={**on, "runs": runs}, **f))["line"][0]
    came = {**on, "runs": True, "not_here": ["workflow.dispatcher"]}  # ORCH-5821
    row = queueview.build(facts(settings=came, **f))["line"][0]
    assert row["off"] == "here" and row.get("at") is None


def test_a_kept_open_ticket_with_no_task_left_is_not_in_the_queue(ws):
    """#5826: the dispatcher does not start it, and it is no work that waits for anything either."""
    from orch import tickets as core

    kept, plain = (core.create(ws, x, by="human:Test") for x in ("Usage rules", "Write the text"))
    for t in (kept, plain):
        core.set_status(ws, t["id"], "ready", "human:Test")
    core.set_kept_open(ws, kept["id"], True, "human:Test")
    q = queueview.build(queueview.gather(ws))
    shown = json.dumps(q)
    assert kept["id"] not in shown and plain["id"] in shown


def test_gather_says_whether_something_here_starts_tickets(ws):
    from orch import ownpasses

    assert queueview.gather(ws)["settings"]["runs"] is ownpasses.runs_here(ws) is False


def test_gather_says_whether_a_waiting_ticket_is_started_here(ws, monkeypatch):
    from orch import startwhen

    assert queueview.gather(ws)["starts_waits"] is False
    monkeypatch.setattr(startwhen, "starts_waits", lambda root: True)
    assert queueview.gather(ws)["starts_waits"] is True


def test_gather_says_when_the_switch_only_came_with_the_files(ws):
    from orch import config

    config.switches_here(ws)
    config.set_key(ws, "workflow", "dispatcher", True)
    assert queueview.gather(ws)["settings"]["not_here"] == ["workflow.dispatcher"]
    config.set_dispatcher(ws, True, "human:owner")
    assert "not_here" not in queueview.gather(ws)["settings"]


def test_a_full_helper_limit_is_said():
    tickets = [tk("t_a", status="active"), tk("t_b", status="active")]
    running = [{"id": "t_a", "state": "working"}, {"id": "t_b", "state": "working"}]
    f = facts(settings={"dispatcher": False, "auto_max": 3, "live_max": 2}, running=running, tickets=tickets)
    assert queueview.build(f)["full"] is True


def test_queue_ops_build_the_core_commands():
    argv = build_argv("ticket.wait", {"ticket": "t_abc123", "on": "ORCH-12", "event": "done"})
    assert argv[:2] == ["wait", "t_abc123"] and "--on=ticket:ORCH-12" in argv and "--event=done" in argv
    assert "--also" not in argv
    assert "--clear" in build_argv("ticket.wait", {"ticket": "t_abc123", "clear": True})
    other = {"ticket": "t_abc123", "on": "MKT-7", "workspace": "ws_abcdef0123", "also": True}
    argv = build_argv("ticket.wait", other)
    assert "--workspace=ws_abcdef0123" in argv and "--also" in argv
    # ORCH-5474: one wait goes, the others stay
    one = {"ticket": "t_abc123", "clear": True, "on": "MKT-7", "workspace": "ws_abcdef0123"}
    assert build_argv("ticket.wait", one)[2:5] == [
        "--clear",
        "--on=ticket:MKT-7",
        "--workspace=ws_abcdef0123",
    ]
    assert "--event=review" not in build_argv(
        "ticket.wait", {"ticket": "t_abc123", "clear": True, "on": "ORCH-1"}
    )
    for bad in (
        {"ticket": "t_abc123"},
        {"ticket": "t_abc123", "on": "x y"},
        {"ticket": "t_abc123", "on": "ORCH-1", "event": "now"},
        {"ticket": "t_abc123", "clear": True, "on": "x y"},
        {"ticket": "t_abc123", "clear": True, "on": "ORCH-1", "event": "done"},
        {"ticket": "t_abc123", "clear": True, "workspace": "ws_abcdef0123"},
        {"ticket": "t_abc123", "clear": True, "also": True},
        {"ticket": "t_abc123", "on": "MKT-7", "workspace": "--also"},
        {"ticket": "t_abc123", "on": "ORCH-1", "also": "yes"},
    ):
        with pytest.raises(BadRequest):
            build_argv("ticket.wait", bad)
    # ORCH-5706: Undo of a move sets a wait for a pull request or something outside again
    pull = {"ticket": "t_abc123", "kind": "pr", "on": "https://github.com/o/r/pull/7", "also": True}
    assert build_argv("ticket.wait", pull) == [
        *["wait", "t_abc123", "--on=pr:https://github.com/o/r/pull/7", "--also"],
        *build_argv("ticket.wait", {**pull, "also": False})[3:],
    ]
    outside = {"ticket": "t_abc123", "kind": "external", "on": "the shop calls back"}
    assert "--on=external:the shop calls back" in build_argv("ticket.wait", outside)
    for bad in (
        {**pull, "on": "https://example.org/o/r/pull/7"},
        {**pull, "on": "https://github.com/o/r/pull/7 --clear"},
        {**pull, "event": "done"},
        {**pull, "clear": True},
        {**outside, "on": " "},
        {**outside, "on": "x" * 201},
        {**outside, "on": 5},
        {**outside, "kind": "question"},
        {**outside, "kind": ["pr"]},
    ):
        with pytest.raises(BadRequest):
            build_argv("ticket.wait", bad)
    assert "--priority=high" in build_argv("run.start", {"ticket": "t_abc123", "priority": "high"})
    with pytest.raises(BadRequest):
        build_argv("run.start", {"ticket": "t_abc123", "priority": "top"})
    argv = build_argv("setting.set", {"key": "workflow.budget_cap_percent", "value": 90})
    assert argv[:3] == ["config", "set", "workflow.budget_cap_percent"] and argv[-1] == "90"
    with pytest.raises(BadRequest):
        build_argv("setting.set", {"key": "workflow.budget_cap_percent", "value": 40})


def test_gather_reads_a_real_workspace_and_changes_nothing(ws):
    """The facts come from core; the read changes no file (the page polls it)."""
    before = {p: p.stat().st_mtime_ns for p in ws.rglob("*") if p.is_file()}
    out = queueview.load_queue(ws)
    assert out is not None and set(out) >= {"settings", "running", "line", "after", "timed", "needs", "wont"}
    assert out["settings"]["auto_max"] >= 1 and out["running"] == []
    assert {p: p.stat().st_mtime_ns for p in ws.rglob("*") if p.is_file()} == before


def test_a_helper_on_a_ticket_in_review_still_holds_a_place_and_odd_priorities_count_as_normal():
    tickets = [tk("t_rev1", status="review"), tk("t_line1", priority="normal")]
    f = facts(
        settings={"dispatcher": False, "auto_max": 3, "live_max": 1},
        running=[{"id": "t_rev1", "state": "working"}],
        line=[{"id": "t_line1", "priority": "urgent", "by_hand": False}],
        tickets=tickets,
    )
    out = queueview.build(f)
    assert [r["id"] for r in out["running"]] == ["t_rev1"] and out["full"] is True
    assert out["line"][0].get("at") is None  # the one place is taken: no time
    gone = facts(running=[{"id": "t_gone1", "state": "working"}], tickets=[])
    assert queueview.build(gone)["running"][0]["id"] == "t_gone1"


def test_a_quiet_helper_on_a_ticket_the_list_cannot_read_needs_you():
    """ORCH-4846: the read raised KeyError and the whole tab stayed empty."""
    out = queueview.build(facts(running=[{"id": "t_gone01", "state": "quiet", "since": iso(25)}]))
    assert [(n["id"], n["title"], n["why"], n["quiet_min"]) for n in out["needs"]] == [
        ("t_gone01", "t_gone01", "quiet", 25)
    ]


def test_a_wait_row_carries_its_workspace_and_how_many_other_waits_the_ticket_has():
    """ORCH-5474: the page sends both back when the wait is changed, so nothing is dropped. And a wait for
    WEB-9 of another workspace never hangs under the WEB-9 of this one."""
    here = {"kind": "ticket", "ref": "ORCH-9", "on": "done"}
    there = {"kind": "ticket", "ref": "ORCH-9", "on": "review", "workspace": "ws_abcdef0123"}
    pull = {"kind": "pr", "ref": "https://github.com/o/r/pull/7"}
    tickets = [
        tk("t_9", status="active"),
        tk("t_a1", status="waiting", waiting_on=here),
        tk("t_a2", status="waiting", waiting_on=there, waits=[pull, here, there]),
    ]
    rows = queueview.build(facts(tickets=tickets, running=[{"id": "t_9", "state": "working"}]))["after"]
    assert [(a["on"], a["on_key"], a["workspace"], a["more"]) for a in rows] == [
        ("t_9", "ORCH-9", None, 0),
        (None, "ORCH-9", "ws_abcdef0123", 2),
    ]


TIME = {"kind": "time", "until": "2027-01-15T08:00:00Z"}
HERE = {"kind": "ticket", "ref": "ORCH-12", "on": "done", "at": "2026-12-20T08:00:00Z"}
THERE = {"kind": "ticket", "ref": "MKT-7", "on": "review", "at": "2026-12-20T08:00:00Z"} | {
    "workspace": "ws_abcdef0123"
}


@pytest.mark.parametrize(
    ("head", "waits", "back"),
    [
        (TIME, None, [{"until": TIME["until"]}]),
        ({**TIME, "ref": "the shop opens"}, None, [{"until": TIME["until"], "ref": "the shop opens"}]),
        (HERE, None, [{"on": "ORCH-12", "event": "done"}]),
        (THERE, None, [{"on": "MKT-7", "event": "review", "workspace": "ws_abcdef0123"}]),
        # several waits: the time first, whatever its place
        (
            TIME,
            [HERE, TIME, THERE],
            [
                {"until": TIME["until"]},
                {"on": "ORCH-12", "event": "done"},
                {"on": "MKT-7", "event": "review", "workspace": "ws_abcdef0123"},
            ],
        ),
        # one that the page cannot set again: no Undo at all, never a part of the waits
        (TIME, [TIME, {"kind": "pr", "ref": "https://github.com/a/b/pull/1"}], None),
        ({"kind": "ticket", "ref": "ORCH-12"}, None, None),  # set before events existed
        ({**HERE, "start": True}, None, None),
    ],
)
def test_a_waiting_row_says_how_to_set_all_its_waits_again(head, waits, back):
    out = queueview.build(facts(tickets=[tk("t_wait1", status="waiting", waiting_on=head, waits=waits)]))
    (row,) = out["after"] + out["timed"]
    assert row["put_back"] == back


PULL = "https://github.com/o/r/pull/"


def wt(tid, reason, **on):
    return tk(tid, status="waiting", reason=reason, waiting_on=on)


def test_every_open_ticket_has_exactly_one_place():
    """ORCH-4982: tickets for the computer, sub-tickets, a pull request, in Review or without a helper were nowhere."""
    tickets = [
        tk("t_run1", status="active"),
        tk("t_own1", status="active", by="own"),
        tk("t_gone1", status="active"),
        tk("t_hold1", status="active", by="person"),
        tk("t_rest1", status="active", paused=True),
        tk("t_built1", built=True),
        tk("t_built2", built=True, status="review"),
        tk("t_built3", built=True, status="active"),
        tk("t_mine1", built=True),  # built, and a person pressed Start on it
        tk("t_fail1", trouble="checks"),
        tk("t_pick1"),
        tk("t_late1"),  # To do, not in line yet
        tk("t_stop1", why_not="a person stopped its helper"),
        tk("t_back1", status="open", why_not="a person holds it"),
        tk("t_rev1", status="review"),
        tk("t_rev2", status="review", trouble="conflict"),
        tk("t_ask1", status="active", question="q1"),
        wt("t_after1", "ticket", kind="ticket", ref="t_back1", on="review"),
        wt("t_time1", "time", kind="time", until="2027-01-15T08:00:00Z"),
        wt("t_busy1", "computer", kind="external", ref="load_per_core 1.2", hold="x"),
        wt("t_limit1", "other", kind="external", ref="5 hours 100%", hold="x"),
        wt("t_kids1", "tickets", kind="tickets", ref="t_kids1"),
        wt("t_pull1", "pr", kind="pr", ref=PULL + "7"),
        wt("t_shop1", "other", kind="external", ref="the shop calls back"),
        wt("t_fail2", "start", kind="external", ref="no", start=True),
        tk("t_block1", status="blocked"),
    ]
    out = queueview.build(
        facts(
            tickets=tickets,
            running=[{"id": "t_run1", "state": "working"}],
            line=[{"id": "t_mine1", "priority": "normal", "by_hand": True}],
            picks=[{"id": x} for x in ("t_built1", "t_fail1", "t_pick1")],
        )
    )

    def ids(k):
        return [x["id"] for x in out[k]]

    assert ids("running") == ["t_run1", "t_own1"] and out["running"][1]["state"] == "own"
    assert ids("built") == ["t_built1", "t_built2", "t_built3"]
    assert [(x["id"], x["place"], x.get("trouble")) for x in out["line"]] == [
        ("t_mine1", 1, None),
        ("t_fail1", 2, "checks"),
        ("t_pick1", 3, None),
    ]
    assert [(x["id"], x["why"]) for x in out["needs"]] == [
        ("t_gone1", "gone"),
        ("t_ask1", "question"),
        ("t_fail2", "start"),
    ]
    assert [(x["id"], x["kind"]) for x in out["wont"]] == [
        ("t_hold1", "person"),
        ("t_rest1", "paused"),
        ("t_late1", "other"),
        ("t_stop1", "stopped"),
    ]
    waits = {x["id"]: x for x in out["waits"]}
    assert {i: x["reason"] for i, x in waits.items()} == {
        "t_rev1": "review",
        "t_rev2": "pr",
        "t_busy1": "computer",
        "t_limit1": "other",
        "t_kids1": "tickets",
        "t_pull1": "pr",
        "t_shop1": "other",
        "t_block1": "other",
    }
    assert waits["t_pull1"]["number"] == 7 and waits["t_shop1"]["what"] == "the shop calls back"
    assert "what" not in waits["t_limit1"] and "what" not in waits["t_busy1"]  # never a hold's raw numbers
    assert out["after"][0]["on_backlog"] is True
    assert out["next"]["id"] == "t_mine1"
    groups = ("running", "built", "line", "after", "timed", "needs", "wont", "waits")
    placed = [i for k in groups for i in ids(k)]
    assert len(placed) == len(set(placed)) and out["backlog"] == 1
    assert {*placed, "t_back1"} == {t["id"] for t in tickets}


def test_a_built_ticket_orch_would_start_still_takes_a_helper_in_the_times():
    tickets = [tk("t_run1", status="active", estimate=30.0), tk("t_built1", built=True), tk("t_pick1")]
    f = facts(
        settings={"dispatcher": True, "auto_max": 1, "live_max": None},
        target={"target": 1, "held": None},
        running=[{"id": "t_run1", "state": "working", "started_at": iso(0)}],
        picks=[{"id": "t_built1"}, {"id": "t_pick1"}],
        tickets=tickets,
    )
    (row,) = queueview.build(f)["line"]
    assert row["id"] == "t_pick1" and row["place"] == 1 and row.get("at") is None


def test_gather_reads_where_a_ticket_stands_from_core(ws):
    from orch import tickets as core

    def new(title, **data):
        t = core.create(ws, title, by="human:Test")
        core.patch(ws, t["id"], t["revision"], json.dumps(data), "human:Test")
        return t["id"]

    shop = core.create(ws, "Waits for the shop", by="human:Test")["id"]
    core.wait(ws, shop, None, "external:the shop", "human:Test")
    seen = new("Look at this", status="review")
    gone = new("Its helper is gone", status="active")
    out = queueview.load_queue(ws)
    assert {x["id"]: x["reason"] for x in out["waits"] if x["id"] in (shop, seen)} == {
        shop: "other",
        seen: "review",
    }
    assert [x["why"] for x in out["needs"] if x["id"] == gone] == ["gone"]
    assert out["merge_queue"] is False


def test_a_wait_is_set_again_from_every_status_undo_starts_at(ws, monkeypatch):
    """ORCH-5706: Undo of a move sends ticket.wait for a ticket that is in Backlog, To do, Working or finished now."""
    from orch import adapters
    from orch import tickets as core

    for name in set(os.environ) - set(adapters.human_environ(os.environ)):
        monkeypatch.delenv(name)  # a person's click, also when a helper runs this test
    first = core.create(ws, "Write the text", by="human:Test")
    for status in ("open", "ready", "active", "review", "done", "dropped"):
        t = core.create(ws, f"Send the text {status}", by="human:Test")
        core.patch(ws, t["id"], t["revision"], json.dumps({"summary": "Sent."}), "human:Test")
        core.wait(ws, t["id"], None, f"ticket:{first['id']}", "human:Test", event="done")
        rev = core.load(ws, t["id"])["revision"]
        core.patch(ws, t["id"], rev, json.dumps({"status": status}), "human:Test", person=True)
        assert core.load(ws, t["id"])["status"] == status
        core.wait(ws, t["id"], None, f"ticket:{first['id']}", "human:Test", event="done")
        now = core.load(ws, t["id"])
        assert (now["status"], now["waiting_on"]["ref"], now["waiting_on"]["on"]) == (
            "waiting",
            first["id"],
            "done",
        )


def test_a_start_held_until_a_time_can_be_put_back():
    """ORCH-6729: such a hold names its add-on; Undo of Don't start by itself sets a wait for the same time."""
    w = {"kind": "time", "until": "2030-01-07T08:00:00Z", "ref": "No room", "hold": "usage", "was": "open"}
    assert queueview._put_back({"waiting_on": w}) == [{"until": w["until"], "ref": "No room"}]
    assert queueview._put_back({"waiting_on": {"kind": "external", "ref": "x", "hold": "usage"}}) is None
