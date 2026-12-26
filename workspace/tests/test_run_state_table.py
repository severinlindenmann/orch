"""ORCH-4930: what orch answers about a run for every combination of its stores (the claim record, the
process, the terminal session, the ticket's status, the waiting input), and what each repair function does
with it. These answers are pinned: a change here is a change of behaviour."""

import itertools
import json
import os
import re
import time
from pathlib import Path

import pytest

from orch import holders, runs, runs_live, runs_start, sessions, spaces, tickets

GONE = 424242
MIN = 60


def _iso(ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """GONE never runs; no terminal program is asked and nothing is started."""
    real = runs._running
    monkeypatch.setattr(runs, "_running", lambda pid, st: False if pid == GONE else real(pid, st))
    monkeypatch.setattr(runs_live, "start_waiting", lambda *a, **k: None)


# the record: how it is made -> what state() says
RECORDS = {
    "none": (None, None),
    "process runs": ({"pid": os.getpid()}, "alive"),
    "process gone": ({"pid": GONE}, "dead"),
    "only the agent runs": ({"pid": GONE, "agent_pid": os.getpid()}, "alive"),
    "both gone": ({"pid": GONE, "agent_pid": GONE}, "dead"),
    "by hand, fresh": ({"hand": True}, "alive"),
    "by hand, quiet 40 min": ({"hand": True, "renewed_at": _iso(40 * MIN)}, "maybe-stale"),
    "no process, no time": ({"hand": True, "renewed_at": None}, "alive"),
}
HELD = ("alive", "maybe-stale")


def _put(proj, tid, kind, **more):
    """The record of `kind` on tid, written as it stands on disk (None: no record)."""
    fields = RECORDS[kind][0]
    if fields is None:
        return None
    rec = runs.claim(proj, tid, "agent:t", "generic", hand=bool(fields.get("hand")))
    rec.update(fields)
    rec.update(more)
    if rec.get("renewed_at") is None:
        rec.pop("renewed_at")
    runs._write(proj, rec)
    return rec


def _ticket(proj, tid, **fields):
    p = tickets.ticket_path(proj, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t.update(fields)
    p.write_text(json.dumps(t), encoding="utf-8")


@pytest.mark.parametrize("kind", RECORDS)
def test_the_reader_for_every_record(proj, new_ticket, kind):
    tid = new_ticket()
    _put(proj, tid, kind)
    want = RECORDS[kind][1]
    rec = runs.read(proj, tid)
    assert (runs.state(rec) if rec else None) == want
    for snap in (runs.snapshot(proj, tid), runs.snapshot(proj, rec=rec), runs.snapshot(None, rec=rec)):
        assert snap.rec == rec and snap.state == want
        assert snap.alive is (want == "alive") and snap.held is (want in HELD)


WHY = {
    "none": "no helper holds the ticket",
    "process runs": "its process runs",
    "process gone": "its process is gone",
    "only the agent runs": "its process runs",
    "both gone": "its process is gone",
    "by hand, fresh": "claimed without a process, last heard of at 20",
    "by hand, quiet 40 min": "claimed without a process, last heard of at 20",
    "no process, no time": "claimed without a process, last heard of at an unknown time",
}


@pytest.mark.parametrize("kind", RECORDS)
def test_the_reader_says_why(proj, new_ticket, kind):
    tid = new_ticket()
    _put(proj, tid, kind)
    assert runs.snapshot(proj, tid).why.startswith(WHY[kind])


def test_the_reader_brings_the_waiting_input_and_the_terminal_session(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    asked = []
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: asked.append(t) or True)
    rec = _put(proj, tid, "process runs")
    runs.pending_add(proj, tid, "human:tester", "text", "and the footer")
    snap = runs.snapshot(proj, rec=rec)
    assert snap.held and asked == []  # the terminal program is asked only when somebody wants to know
    assert [i["text"] for i in snap.pending] == ["and the footer"]
    assert snap.session is True and snap.session is True and asked == [tid]


def test_the_reader_judges_a_record_at_a_given_time(proj, new_ticket):
    rec = _put(proj, new_ticket(), "by hand, fresh")
    assert runs.snapshot(proj, rec=rec, at=time.time() + 40 * MIN).state == "maybe-stale"


def test_nothing_else_decides_whether_a_helper_runs():
    """ORCH-4925: outside runs.py (and runs_start.py, the start moved out of it) every caller asks
    runs.snapshot(), so no two surfaces can disagree."""
    repo = Path(runs.__file__).resolve().parents[3]
    folders = [repo / "workspace" / "src", *(repo / "workspace-addons").glob("*/src")]
    assert len(folders) > 5
    old = re.compile(r"\b\w*runs\.(state|held|running)\(|from orch\.runs import .*\b(state|held|running)\b")
    found = [
        f"{p.relative_to(repo)}:{n}"
        for folder in folders
        for p in folder.rglob("*.py")
        if p not in (Path(runs.__file__).resolve(), Path(runs_start.__file__).resolve())
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if old.search(line)
    ]
    assert found == [], "ask runs.snapshot(root, tid) or runs.snapshot(root, rec=rec) instead"


@pytest.mark.parametrize("kind", RECORDS)
def test_settle_and_settle_orphan_for_every_combination(proj, new_ticket, kind):
    free = RECORDS[kind][1] not in HELD
    for status, waits in itertools.product(("active", "ready", "review"), (False, True)):
        tid = new_ticket()
        _put(proj, tid, kind)
        if waits:
            runs.pending_add(proj, tid, "human:tester", "text", "and the footer")
        case = f"{kind}, {status}, input waits: {waits}"
        old = _iso(10 * MIN)

        _ticket(proj, tid, status=status, updated_at=old)
        moved = runs.settle(proj, tid, "agent:t")
        assert moved is (status == "active" and free and not waits), case
        assert tickets.load(proj, tid)["status"] == ("ready" if moved else status), case

        _ticket(proj, tid, status=status, updated_at=old)
        moved = runs.settle_orphan(proj, tid)  # waiting input does not keep a ticket Working here
        assert moved is (status == "active" and free), case
        assert tickets.load(proj, tid)["status"] == ("ready" if moved else status), case
        assert bool(runs.undelivered(proj, tid)) is waits, case


def test_settle_orphan_gives_a_start_its_time_and_leaves_an_outside_session_alone(
    proj, new_ticket, monkeypatch
):
    tid = new_ticket()
    _ticket(proj, tid, status="active", updated_at=_iso(5))
    assert runs.settle_orphan(proj, tid) is False
    _ticket(proj, tid, status="active", updated_at=_iso(10 * MIN))
    monkeypatch.setattr(holders, "working", lambda root, t, now=None: True)
    assert runs.settle_orphan(proj, tid) is False


@pytest.mark.parametrize("terminal", (True, False))
@pytest.mark.parametrize("kind", ("process runs", "process gone", "by hand, quiet 40 min"))
def test_cleanup_ends_only_the_terminal_session_of_a_dead_run(proj, new_ticket, monkeypatch, kind, terminal):
    tid = new_ticket()
    _put(proj, tid, kind, mode="live", live={"state": "working", "since": _iso(5)})
    calls = []
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: terminal)
    monkeypatch.setattr(runs_live, "tmux", lambda root, *a, **k: calls.append(a[0]))
    assert runs_live.cleanup(proj) == []
    assert calls == (["kill-session"] if terminal and RECORDS[kind][1] == "dead" else [])
    assert runs.read(proj, tid)  # the record stays


# ---------------------------------------------------------------- repair functions no other test names


def _lead(proj, tid, sid="s_one", claimant=None):
    _ticket(proj, tid, space=sid)
    return runs.claim(
        proj, tid, "agent:t", "generic", hand=True, lead=sid, claimant=claimant or (os.getpid(), None)
    )


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({}, None),
        ({"rec": {"claimant_pid": GONE}}, "the lead helper of its space stopped"),
        ({"rec": {"renewed_at": _iso(40 * MIN)}}, "was silent for 30 minutes"),
        ({"ticket": {"status": "review"}}, "the ticket is finished"),
        ({"ticket": {"space": "s_two"}}, "the ticket left the space"),
        ({"space": {"finished_at": "2026-12-01T00:00:00Z"}}, "its space is finished"),
    ],
)
def test_lead_stale_says_why_a_leads_hold_is_over(proj, new_ticket, monkeypatch, change, why):
    monkeypatch.setattr(spaces, "load", lambda root, sid: change.get("space", {}))
    tid = new_ticket()
    rec = {**_lead(proj, tid), **change.get("rec", {})}
    _ticket(proj, tid, **change.get("ticket", {}))
    got = runs._lead_stale(proj, rec, time.time())
    assert got is None if why is None else why in got


def test_lead_release_frees_only_that_spaces_hold(proj, new_ticket):
    held, other = new_ticket("Held"), new_ticket("Other")
    rec = _lead(proj, held)
    runs.claim(proj, other, "agent:t", "generic", pid=os.getpid())
    assert runs.lead_release(proj, held, "s_two") is None and runs.read(proj, held)
    assert runs.lead_release(proj, other) is None and runs.read(proj, other)
    assert runs.lead_release(proj, held, "s_one")["run"] == rec["run"]
    assert runs.read(proj, held) is None


def test_stop_leftovers_kills_only_the_recorded_process_and_the_exact_session(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    killed, tmux = [], []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, *a, **k: killed.append(pid))
    monkeypatch.setattr(runs_live, "tmux", lambda root, *a, **k: tmux.append(a))
    me, born = os.getpid(), runs.pid_started(os.getpid())
    runs._stop_leftovers(proj, tid, {"mode": "oneshot", "pid": GONE, "pid_started": born})
    runs._stop_leftovers(proj, tid, {"mode": "oneshot", "pid": me})  # no start time: maybe another process
    assert killed == [] and tmux == []
    runs._stop_leftovers(proj, tid, {"mode": "live", "pid": me, "pid_started": born})
    assert killed == [me] and tmux == [("kill-session", "-t", runs_live.target(tid))]


def test_undeliver_puts_only_the_named_input_back(proj, new_ticket):
    tid = new_ticket()
    _put(proj, tid, "process runs")
    a = runs.pending_add(proj, tid, "human:tester", "text", "first")
    runs.pending_add(proj, tid, "human:tester", "text", "second")
    items = [{**i, "delivered_at": _iso(5)} for i in runs._pending_read(proj, tid)]
    runs._pending_write(proj, tid, items)
    assert runs.undeliver(proj, tid, []) is False and runs.undelivered(proj, tid) == []
    assert runs.undeliver(proj, tid, [a["id"]]) is True
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["first"]
    assert runs.read(proj, tid)["pending"] is True


@pytest.mark.parametrize(
    ("kind", "live", "waits", "free"),
    [
        ("process runs", {"state": "idle", "since": "x"}, False, True),
        ("process runs", {"state": "idle", "since": "y"}, False, False),  # it did something meanwhile
        ("process runs", {"state": "idle", "since": "x"}, True, False),
        ("process gone", {"state": "idle", "since": "x"}, False, False),
    ],
)
def test_claim_close_marks_only_a_run_still_idle_with_nothing_waiting(
    proj, new_ticket, kind, live, waits, free
):
    tid = new_ticket()
    rec = _put(proj, tid, kind, mode="live", live=live)
    if waits:
        runs.pending_add(proj, tid, "human:tester", "text", "one more thing")
    assert runs_live._claim_close(proj, {**rec, "live": {"state": "idle", "since": "x"}}) is free
    assert bool(runs.read(proj, tid).get("closing")) is free


@pytest.mark.parametrize("waits", (True, False))
def test_give_up_keeps_the_input_for_one_step_or_leaves_a_note(proj, new_ticket, waits):
    tid = new_ticket()
    rec = _put(proj, tid, "process runs", mode="live")
    if waits:
        runs.pending_add(proj, tid, "human:tester", "text", "the footer")
    with runs.locked(proj, tid):
        runs_live._give_up_locked(proj, rec)
    left = runs.undelivered(proj, tid)
    assert len(left) == 1 and left[0]["live_retry"] is True
    assert (left[0]["text"] == "the footer") is waits
    now = runs.read(proj, tid)
    assert now["restart"] and now["live_retry"] and now["pending"] and now["stop_requested"]


@pytest.mark.parametrize(
    ("status", "waiting_on", "later"),
    [
        ("waiting", {"kind": "time", "ref": "2030-01-01T00:00:00Z"}, True),
        ("waiting", {"kind": "ticket", "ref": "t_x"}, True),
        ("waiting", {"kind": "time", "ref": "2030-01-01T00:00:00Z", "start": True}, False),
        ("waiting", {"kind": "external", "ref": "a person"}, False),
        ("ready", None, False),
    ],
)
def test_waits_for_later_only_for_a_wait_that_wakes_itself(proj, new_ticket, status, waiting_on, later):
    tid = new_ticket()
    _ticket(proj, tid, status=status, waiting_on=waiting_on)
    assert runs_live._waits_for_later(proj, tid, []) is later


def test_end_binding_frees_only_the_sessions_own_claim(proj, new_ticket):
    tid = new_ticket()
    _put(proj, tid, "process runs", via_session="t_hidden")
    sessions._end_binding(proj, "t_other", tid, "human:tester")
    assert runs.read(proj, tid)
    sessions._end_binding(proj, "t_hidden", tid, "human:tester")
    assert runs.read(proj, tid) is None


def test_rebind_takes_the_claim_again_or_lets_the_ticket_go(proj, new_ticket, monkeypatch):
    hidden, tid = new_ticket("Session"), new_ticket("Work")
    bound = []
    monkeypatch.setattr(sessions, "bind", lambda root, kind, n, t, by: bound.append(t))
    assert sessions._rebind(proj, hidden, "human:tester") == [] and bound == []  # bound to nothing
    _ticket(proj, hidden, bound_to=tid)
    assert sessions._rebind(proj, hidden, "human:tester") == [] and bound == [tid]

    def busy(*a):
        raise RuntimeError("someone works on it")

    monkeypatch.setattr(sessions, "bind", busy)
    assert "starts without a ticket" in sessions._rebind(proj, hidden, "human:tester")[0]
    assert "bound_to" not in tickets.load(proj, hidden)


# ---------------------------------------------------------------- a session outside orch's runs (holders)


@pytest.mark.parametrize(
    ("pid", "started", "ago", "works", "ended"),
    [
        ("me", "same", 60, True, False),
        ("me", "other", 60, False, True),  # the number was given to another process
        (GONE, "same", 60, False, True),
        ("me", "same", 5 * 3600, False, False),  # wrote nothing for longer than HOLD_SECONDS
        ("me", None, 60, False, True),
    ],
)
def test_an_outside_session_holds_its_ticket_only_while_it_runs_and_writes(
    proj, new_ticket, monkeypatch, pid, started, ago, works, ended
):
    from orch import procs, services

    tid = new_ticket()
    real = services.pid_alive
    monkeypatch.setattr(services, "pid_alive", lambda p: p != GONE and real(p))
    born = {"same": procs.pid_started(os.getpid()), "other": "Thu Jan  1 00:00:00 1970", None: None}[started]
    note = {"by": "agent:claude", "tool": "claude", "pid": os.getpid() if pid == "me" else pid}
    holders._write(proj, {tid: {**note, "pid_started": born, "at": time.time() - ago}})
    assert holders.working(proj, tid) is works
    assert (holders.holder(proj, tid) is not None) is works
    assert (holders.ended(proj, tid) is not None) is ended
    assert holders.working(proj, "t_nobody") is False


def test_a_holder_note_is_forgotten_and_a_broken_file_holds_nothing(proj, new_ticket):
    a, b = new_ticket("A"), new_ticket("B")
    holders._write(proj, {a: {"by": "agent:x", "at": 1}, b: {"by": "agent:y", "at": 1}})
    holders.forget(proj, a)
    assert set(holders._read(proj)) == {b}
    holders._path(proj).write_text("{broken", encoding="utf-8")
    assert holders._read(proj) == {} and holders.working(proj, b) is False


def test_at_work_names_the_run_first_then_the_outside_session(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(holders, "holder", lambda root, t: {"by": "agent:outside"})
    assert holders.at_work(proj, tid) == "agent:outside"
    rec = _put(proj, tid, "process gone")
    assert holders.at_work(proj, tid) == "agent:outside"
    runs._write(proj, {**rec, "pid": os.getpid()})
    assert holders.at_work(proj, tid) == "agent:generic"
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    assert holders.at_work(proj, tid) is None
