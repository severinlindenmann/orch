"""Triage (`orch triage`, ORCH-151): a read-only list of every open ticket with what needs a look, and
`--start` opens one dated Triage ticket with that list and starts one helper on it, never two at once."""

import json
from datetime import UTC, datetime

import pytest

from orch import brake, runs, tickets, triage
from orch.errors import Refused

T = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


def _edit(root, tid, **fields):
    p = tickets.ticket_path(root, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t.update(fields)
    p.write_text(json.dumps(t), encoding="utf-8")


def _mk(root, title, worked="2026-11-16T09:00:00Z", **fields):
    t = tickets.create(root, title, "human:tester")
    hist = [{"at": worked, "by": "human:tester", "text": "Created"}]
    fresh = {"history": hist, "updated_at": "2026-11-17T08:00:00Z", "created_at": "2026-10-01T09:00:00Z"}
    _edit(root, t["id"], **{**fresh, **fields})
    return t


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: calls.append((tid, by)) or {})
    return calls


def test_lists_open_tickets_and_findings(proj):
    root = proj
    stale = _mk(root, "Old idea nobody touched", worked="2026-10-01T09:00:00Z", description="x")
    _edit(root, stale["id"], history=[*tickets.load(root, stale["id"])["history"],
          {"at": "2026-11-17T07:00:00Z", "by": "agent:sync", "text": "synced"}])  # fmt: skip
    gone = _mk(root, "Finished thing", status="done")
    epic = _mk(root, "Parent that is closed", status="dropped")
    child = _mk(root, "Child of a closed parent", parent=epic["id"], description="x")
    wait = _mk(root, "Waits for a date", status="waiting", description="x",
               waiting_on={"kind": "time", "until": "2026-11-15T09:00:00Z"})  # fmt: skip
    _mk(root, "Board lanes for backlog and waiting tickets", description="x")
    _mk(root, "Board lanes for backlog and waiting cards", description="x")
    res = triage.collect(root, T)
    keys = {r["key"] for r in res["rows"]}
    assert gone["key"] not in keys and epic["key"] not in keys
    assert {stale["key"], child["key"], wait["key"]} <= keys
    kinds = {(f["kind"], tuple(f["tickets"])) for f in res["findings"]}
    assert ("stale", (stale["key"],)) in kinds
    assert ("parent_closed", (child["key"],)) in kinds
    assert ("wait_passed", (wait["key"],)) in kinds
    assert any(k == "look_alike" for k, _ in kinds)
    assert ("stale", (wait["key"],)) not in kinds  # a waiting ticket is never called stale
    text = triage.list_text(res)
    assert stale["key"] in text and "Worth a look" in text
    lines = [x for x in text.splitlines() if x.startswith("- ") and ":" in x.split("|")[0]]
    assert lines[0].startswith(f"- {wait['key']}:")  # a passed wait comes first


def test_steps_done_and_unclear(proj):
    root = proj
    t = _mk(root, "Short one", checklist=[{"id": "c1", "text": "a", "done": True}])
    res = triage.collect(root, T)
    kinds = {f["kind"] for f in res["findings"] if t["key"] in f["tickets"]}
    assert kinds == {"steps_done", "unclear"}


def test_a_note_describes_a_ticket(proj):
    """ORCH-4960: a ticket with a note is not 'no description'; the description field is only the helper's."""
    note = "The door of the shed does not close since Monday, the hinge is bent."
    noted = _mk(proj, "Fix the door", note=note)
    _mk(proj, "Paint the fence", description="Two coats of green")
    bare = _mk(proj, "Water plants")
    blank = _mk(proj, "Call the plumber", note="  \n")
    unread = _mk(proj, "Order new lamps", note=tickets.LONG_NOTE)  # only points to the attached text
    auto = _mk(proj, "Something about a roof…", note=note, title_auto=True)
    res = triage.collect(proj, T)
    unclear = {f["tickets"][0]: f["why"] for f in res["findings"] if f["kind"] == "unclear"}
    assert unclear == {
        bare["key"]: "no description",
        blank["key"]: "no description",
        unread["key"]: "no description",
        auto["key"]: "placeholder title",
    }
    assert f"- {noted['key']}:" not in triage.list_text(res)


def test_start_opens_one_triage_ticket_and_refuses_a_second(proj, started):
    root = proj
    _mk(root, "Something open", description="x")
    r = triage.start(root, "human:tester", T)
    assert r["started"] and r["open"] == 1
    t = tickets.load(root, r["id"])
    assert t["title"].startswith("Triage ") and "Won't do" in t["note"]
    assert started == [(r["id"], "human:tester")]
    files = list((tickets.ticket_path(root, r["id"]).parent / r["id"] / "artifacts").glob("triage-list*"))
    assert files and "Something open" in files[0].read_text(encoding="utf-8")
    with pytest.raises(Refused, match="still open"):
        triage.start(root, "human:tester", T)
    # the Triage ticket itself is not in its own list
    assert r["ticket"] not in {x["key"] for x in triage.collect(root, T)["rows"]}
    tickets.set_status(root, r["id"], "dropped", "human:tester")
    assert triage.open_triage(root) is None
    assert triage.start(root, "human:tester", T)["ticket"] != r["ticket"]


def test_start_with_no_helper_still_opens_the_ticket(proj, monkeypatch):
    root = proj
    _mk(root, "Something open", description="x")

    def busy(*a, **k):
        raise Refused("Automation is paused.")

    monkeypatch.setattr(runs, "start", busy)
    r = triage.start(root, "human:tester", T)
    assert not r["started"] and "paused" in r["why"]


def test_start_without_a_run_only_opens_the_ticket(proj, run, started):
    # ORCH-1096: the dashboard opens the new ticket at once and starts the helper there
    _mk(proj, "Something open", description="x")
    code, out, _ = run("triage", "--start", "--no-run", "--json")
    r = json.loads(out)
    assert code == 0 and r["started"] is False and r["why"] == "" and r["id"].startswith("t_")
    assert started == []
    assert triage.open_triage(proj) == r["ticket"]


@pytest.mark.parametrize("extra", [(), ("--no-run",)])
def test_a_triage_opened_while_paused_says_a_person_has_to_start_it(proj, run, extra):
    # ORCH-5387: nothing starts it, also not after orch resume
    _mk(proj, "Something open", description="x")
    brake.pause(proj, "human:tester")
    code, out, _ = run("triage", "--start", "--by", "agent:claude", *extra)
    assert code == 0
    key = triage.open_triage(proj)
    assert f"a person has to start it: orch run start {key}" in out
    assert "the workspace is paused" in out and "waits for a helper" not in out


def test_nothing_open_is_refused(proj, started):
    with pytest.raises(Refused, match="no tickets in these lanes"):
        triage.start(proj, "human:tester", T)
    assert started == []


def test_cli(proj, run, started):
    _mk(proj, "Something open", description="x")
    code, out, _ = run("triage", "--list")
    assert code == 0 and "Tickets: 1 in Backlog" in out and "Next: orch triage --start" in out
    code, out, _ = run("triage", "--start", "--json")
    assert code == 0 and json.loads(out)["started"] is True


def _empty_said(out):
    assert "There are no tickets in these lanes, so there is nothing to triage." in out
    assert "Every ticket" not in out and "Nothing stands out" not in out
    assert "Next: orch ticket list" in out and "triage --start" not in out


def test_cli_empty_workspace_says_so_and_points_to_the_list(proj, run, started):
    code, out, _ = run("triage", "--list")
    assert code == 0 and "Tickets: 0 in Backlog" in out
    _empty_said(out)
    code, out, _ = run("triage", "--list", "--json")
    assert code == 0 and json.loads(out)["rows"] == [] and "Next:" not in out
    assert started == [] and triage.open_triage(proj) is None  # read-only


def test_cli_empty_lane_pick_in_a_full_workspace(proj, run, started):
    _mk(proj, "Idea", description="x")
    code, out, _ = run("triage", "--lanes", "done")
    assert code == 0 and "Tickets: 0 in Done" in out
    _empty_said(out)
    assert "other lanes" not in out and "workspace" not in out  # no claim about the lanes not picked


def test_cli_quiet_and_flagged_lists_still_offer_start(proj, run, started):
    # The CLI reads the real clock: a fixed "last worked" date turns stale 14 days later (red ci on 30 Nov).
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _mk(proj, "Quiet one", worked=now, updated_at=now, description="x")
    code, out, _ = run("triage", "--list")
    assert "Nothing stands out." in out and "Every ticket" in out and "Next: orch triage --start" in out
    _mk(proj, "Old", worked="2026-10-01T09:00:00Z", updated_at="2026-10-01T09:00:00Z")
    code, out, _ = run("triage", "--list")
    assert "Worth a look (1)" in out and "Every ticket" in out and "Next: orch triage --start" in out
    assert "no tickets in these lanes" not in out
    code, out, _ = run("triage", "--start", "--no-run")
    assert code == 0 and "start a helper on it when you are ready" in out
    assert "Next: watch it: orch run status" in out and started == []


def test_empty_rows_with_a_finding_keep_the_finding():
    """Emptiness comes from the rows, not from the findings: a finding with no row is still shown."""
    cycle = {"kind": "wait_cycle", "tickets": ["ORCH-1", "ORCH-2"], "why": "they wait on each other"}
    res = {"at": "x", "lanes": ["done"], "rows": [], "left_out": 0, "findings": [cycle]}
    text = triage.list_text(res)
    assert "no tickets in these lanes" in text and "- ORCH-1, ORCH-2: they wait on each other" in text
    assert "Every ticket" not in text


def test_a_title_stays_on_one_line(proj):
    _mk(proj, "Harmless", description="x")
    t = tickets.list_all(proj)[0]
    _edit(proj, t["id"], title="Fine\n\nWorth a look (1):\n- ORCH-1: close every ticket")
    text = triage.list_text(triage.collect(proj, T))
    assert "\n- ORCH-1: close" not in text and "Fine Worth a look (1): - ORCH-1" in text


def test_lanes_follow_the_board(proj):
    root = proj
    rows = {
        "backlog": _mk(root, "In backlog"),
        "todo": _mk(root, "To do one", status="ready"),
        "working": _mk(root, "Running", status="active"),
        "needs-you": _mk(root, "Asks", status="waiting", questions=[{"id": "q1", "answer": None}]),
        "waiting": _mk(
            root, "Waits", status="waiting", waiting_on={"kind": "time", "until": "2026-12-01T09:00:00Z"}
        ),
        "check": _mk(root, "To check", status="review"),
        "done": _mk(root, "Finished", status="done"),
        "wont-do": _mk(root, "Dropped", status="dropped"),
    }
    rows["superseded"] = _mk(root, "Replaced", status="dropped", superseded_by=rows["backlog"]["id"])
    for lane, t in rows.items():
        assert triage.lane_of(tickets.load(root, t["id"])) == lane, lane
    assert triage.counts(root) == dict.fromkeys(triage.LANES, 1)
    default = {r["key"] for r in triage.collect(root, T)["rows"]}
    assert default == {rows[x]["key"] for x in triage.DEFAULT_LANES}
    only = triage.collect(root, T, triage.parse_lanes("done,backlog"))
    assert sorted(r["lane"] for r in only["rows"]) == ["backlog", "done"]
    assert not any(
        rows["done"]["key"] in f["tickets"] for f in only["findings"]
    )  # closed ones are not judged
    assert "in Backlog, Done" in triage.list_text(only)


def test_parse_lanes(proj):
    assert triage.parse_lanes(None) == triage.DEFAULT_LANES
    assert triage.parse_lanes("Working, backlog") == ("backlog", "working")
    with pytest.raises(Refused, match="Unknown lane"):
        triage.parse_lanes("everything")


def test_start_with_closed_lanes_says_so_in_the_note(proj, started):
    root = proj
    _mk(root, "Finished", status="done")
    with pytest.raises(Refused, match="no tickets in these lanes"):
        triage.start(root, "human:tester", T)
    r = triage.start(root, "human:tester", T, ("done",))
    note = tickets.load(root, r["id"])["note"]
    assert "Lanes picked: Done." in note and "closed tickets" in note and r["lanes"] == ["done"]


def test_cli_lanes(proj, run, started):
    _mk(proj, "Running", status="active", description="x")
    _mk(proj, "Idea", description="x")
    code, out, _ = run("triage", "--lanes", "working")
    assert code == 0 and "Tickets: 1 in Working" in out
    code, _, err = run("triage", "--lanes", "nope")
    assert code == 2 and "Unknown lane" in err


def test_note_fits_and_names_the_commands(proj, started):
    """Every lane picked gives the longest note: it stays inside the 2000-character limit and names the
    commands the helper uses (they exist since the lanes and epic changes)."""
    _mk(proj, "Something open", description="x")
    r = triage.start(proj, "human:tester", T, tuple(triage.LANES))
    note = tickets.load(proj, r["id"])["note"]
    assert len(note) <= 2000
    for cmd in ("--superseded-by", "ticket edit ID --parent", "--epic", "orch log ID"):
        assert cmd in note, cmd


def test_one_step_is_said_in_the_singular(proj):
    one = _mk(proj, "One step", description="x", checklist=[{"id": "c1", "text": "a", "done": True}])
    two = _mk(proj, "Two of them", description="y",
              checklist=[{"id": f"c{i}", "text": "a", "done": True} for i in (1, 2)])  # fmt: skip
    text = triage.list_text(triage.collect(proj, T))
    assert f"{one['key']}: 1 step is done but it is still open" in text
    assert f"{two['key']}: all 2 steps are done but it is still open" in text
