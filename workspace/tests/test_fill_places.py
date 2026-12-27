"""ORCH-4787: a free helper place is filled at once, with no AI call and no script next to orch.

Seen 21 and 22 Dec: the line for a free place moved only with the full pass (a repeat, every 5 minutes),
sessions of finished tickets stayed open, helpers that only waited for GitHub counted as working, a start on
a closed ticket was put in line and then dropped without a word, and after an overload the starts stayed
held long after the load was down."""

import json
import os
import time

import pytest

from orch import adapters, config, runs, runs_live, runwatch, startask, tend, tickets

AUTO = runs_live.AUTOMATION_BY
PULL = "https://github.com/o/r/pull/9"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)  # busy CI runner
    monkeypatch.setattr(runs_live, "_keeps_busy", lambda root, rec: False)


@pytest.fixture
def ended(monkeypatch):
    """Sessions closed by orch: the claim goes, no real program is stopped (they carry this test's pid)."""
    gone = []

    def close(root, rec, interrupt=False):
        gone.append(rec["ticket"])
        runs.release(root, rec["ticket"], rec["run"])

    monkeypatch.setattr(runs_live, "_close", close)
    return gone


@pytest.fixture
def starts(monkeypatch):
    """A start claims the ticket like the real one, through orch's own limit (auto_place), with no agent."""
    calls = []

    def fake(root, tid, by, **kw):
        with runs_live.auto_place(root, tid, by, lambda why: None):
            _live(root, tid, "working", 0, by=by)
        with runs.locked(root, tid):
            runs._pending_write(root, tid, [])
        calls.append(tid)
        return {"run": "r_x"}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _live(proj, tid, state, age_s, by=AUTO):
    rec = runs.read(proj, tid) or runs.claim(proj, tid, by, "claude", "live", pid=os.getpid())
    since = runs._iso(time.time() - age_s)
    rec.update(live={"state": state, "since": since}, started_at=runs._iso(time.time() - 3600))
    runs._write(proj, rec)
    return rec


def _set(proj, tid, **fields):
    tickets.apply_op(proj, tid, lambda t: t.update(**fields), by="agent:x")


def _queue(proj, tid):
    runs_live._queue_for_slot(proj, tid, AUTO, "Start when a place is free.")


# ---------------------------------------------------------------- 1 and 2: the line, finished sessions


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_ten_places_and_a_full_line_a_free_place_is_filled_by_the_minute_pass(
    proj, new_ticket, starts, ended, status
):
    config.set_key(proj, "workspace", "auto_max", 10)
    busy = [new_ticket(f"busy {n}") for n in range(10)]
    line = [new_ticket(f"line {n}") for n in range(5)]
    for t in busy:
        _live(proj, t, "working", 5)
    for t in line:
        _queue(proj, t)
    assert tend.wakes(proj)["actions"] == [] and starts == []  # ten work: the line waits

    _set(proj, busy[0], status=status)
    _live(proj, busy[0], "idle", 5)
    assert len(runs_live.auto_alive(proj)) == 9  # finished: it holds no place from the first second
    res = tend.wakes(proj)
    assert starts == [line[0]]
    assert [a["ticket"] for a in res["actions"] if a["action"] == "start"] == [line[0]]
    assert [q["ticket"] for q in res["queue"]] == line[1:]
    assert ended == []  # it just finished: a person may still read along

    _live(proj, busy[0], "idle", tend.ROOM_SECONDS + 5)
    tend.wakes(proj)
    assert ended == [busy[0]]  # others wait in line: its session makes room


def test_a_helper_that_ends_a_turn_does_not_hold_the_line_back(proj, new_ticket):
    """With no limit set, any change of state in the last 30 seconds held every start; now only a start."""
    tid = new_ticket()
    rec = _live(proj, tid, "working", 1)
    assert runs_live._held(proj, AUTO) is None
    runs._write(proj, {**rec, "started_at": runs._iso(time.time() - 1)})
    assert runs_live._held(proj, AUTO) == "other helpers are just starting"


def test_with_nobody_in_line_the_minute_pass_ends_no_session(proj, new_ticket, starts, ended):
    tid = new_ticket()
    _set(proj, tid, status="review")
    _live(proj, tid, "idle", 300)
    assert tend.wakes(proj)["actions"] == [] and ended == []


def test_a_person_typing_keeps_a_finished_session_open(proj, new_ticket, starts, ended, monkeypatch):
    tid, other = new_ticket("a"), new_ticket("b")
    _set(proj, tid, status="review")
    _live(proj, tid, "idle", 300)
    _queue(proj, other)
    monkeypatch.setattr(tend.bgwork, "talking", lambda root, rec, now=None: True)
    tend.wakes(proj)
    assert ended == []


def test_a_busy_computer_ends_no_finished_session(proj, new_ticket, starts, ended, monkeypatch):
    """No start could go now, so an ended session would make room for nobody."""
    tid, other = new_ticket("a"), new_ticket("b")
    _set(proj, tid, status="review")
    _live(proj, tid, "idle", 300)
    _queue(proj, other)
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(runs_live, "_load", lambda: (20.0, 10))  # over orch's own limit, not a person's
    tend.wakes(proj)
    assert ended == [] and starts == []


def test_the_minute_pass_asks_an_add_on_once_when_it_holds_every_start(proj, new_ticket, monkeypatch):
    """Monitor holds every start while the computer is overloaded: one question, not one per ticket."""
    line = [new_ticket(f"line {n}") for n in range(4)]
    for t in line:
        _queue(proj, t)
        startask.hold(proj, t, startask.Wait("monitor", "Monitor: overloaded", None))
    asked = []

    def refuse(root, tid, by, **kw):
        asked.append(tid)
        raise runs.Refused("Not started: Monitor: overloaded")

    monkeypatch.setattr(runs, "start", refuse)
    monkeypatch.setattr(runs_live.time, "time", lambda: 1_800_000_060.0)  # not the fifth minute
    assert runs_live.start_waiting(proj, quick=True) == [] and asked == line[:1]
    asked.clear()
    runs_live.start_waiting(proj)  # the full pass asks for each
    assert asked == line


# ---------------------------------------------------------------- 3: only waiting is not working


def _shell(script):
    return f"/bin/zsh -c source /x/snap.sh && eval '{script}'"


@pytest.mark.parametrize(
    "script,inner,only",
    [
        ("until gh pr checks 9; do sleep 30; done", "sleep 30", True),
        ("while true; do gh run view 5 --json status; sleep 60; done", "gh run view 5 --json status", True),
        ("while ! orch pull-requests queue list | grep merged; do sleep 60; done", "sleep 60", True),
        ("gh run watch 123", "gh run watch 123", True),
        ("gh pr checks 9 --watch", "gh pr checks 9 --watch", True),
        ("orch ref wait ORCH-1", "orch ref wait ORCH-1", True),
        ("until gh pr checks 9; do sleep 30; done; pytest", "pytest", False),
        ("sleep 600", "sleep 600", False),
        ("while true; do ./build.sh; sleep 5; done", "sleep 5", False),
        ("gh pr create --draft", "gh pr create --draft", False),
    ],
)
def test_a_wait_for_github_is_told_from_work(script, inner, only):
    table = [(10, 7, 60, _shell(script)), (11, 10, 5, inner)]
    assert runwatch.only_waits_for_checks(7, table) is only


@pytest.mark.parametrize("silent,holds", [(300, False), (10, True)])
def test_a_helper_that_waits_in_the_middle_of_its_turn_holds_no_place(
    proj, new_ticket, monkeypatch, tmp_path, silent, holds
):
    """`orch ref wait` run in the foreground: the screen says working, and its conversation stands still."""
    tid = new_ticket()
    _live(proj, tid, "working", 600)
    said = tmp_path / "talk.jsonl"
    said.write_text("{}\n")
    os.utime(said, (time.time() - silent,) * 2)
    monkeypatch.setattr(runs_live, "_transcript", lambda root, rec: said)
    assert len(runs_live.auto_alive(proj)) == 1  # it runs no wait: it works
    monkeypatch.setattr(runwatch, "only_waits_for_checks", lambda pid, table=None: True)
    assert (len(runs_live.auto_alive(proj)) == 1) is holds


@pytest.mark.parametrize(
    "state,age,refs,holds",
    [
        ("idle", 90, [{"url": PULL, "status": "open"}], False),  # the merge queue or a review has it
        ("idle", 10, [{"url": PULL, "status": "open"}], True),  # between two turns
        ("idle", 90, [{"url": PULL, "status": "merged"}], True),
        ("idle", 90, [], True),
        ("working", 90, [{"url": PULL, "status": "open"}], True),
    ],
)
def test_a_helper_at_rest_with_an_open_pull_request_holds_no_place(proj, new_ticket, state, age, refs, holds):
    tid = new_ticket()
    _set(proj, tid, status="active", refs=refs)
    _live(proj, tid, state, age)
    assert (len(runs_live.auto_alive(proj)) == 1) is holds
    assert len(runs_live.helpers_alive(proj)) == 1  # the helper limit a person set counts it as before


def test_a_helper_at_rest_that_runs_tests_keeps_its_place(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _set(proj, tid, status="active", refs=[{"url": PULL, "status": "open"}])
    _live(proj, tid, "idle", 90)
    monkeypatch.setattr(runwatch, "tool_commands", lambda pid, table=None: [{"check_wait": False}])
    assert len(runs_live.auto_alive(proj)) == 1


# ---------------------------------------------------------------- 4: a closed ticket


@pytest.mark.parametrize("status,word", [("done", "Done"), ("dropped", "Won't do")])
def test_a_start_that_would_wait_says_the_ticket_is_closed(proj, run, new_ticket, monkeypatch, status, word):
    tid = new_ticket()
    _set(proj, tid, status=status)
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    code, out, err = run("run", "start", tid, "--mode", "oneshot")
    said = out + err
    key = runs_live.ref(proj, tid)
    assert code == 2 and "waits in line" not in said, said
    assert f"{key} is closed ({word})" in said and f"orch ticket status {key} ready" in said
    assert runs.undelivered(proj, tid) == []


@pytest.mark.parametrize("status,word", [("done", "Done"), ("dropped", "Won't do")])
def test_a_start_with_a_free_place_says_the_ticket_is_closed(
    proj, run, new_ticket, monkeypatch, status, word
):
    tid = new_ticket()
    _set(proj, tid, status=status)
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    code, out, err = run("run", "start", tid, "--mode", "oneshot")
    said = out + err
    key = runs_live.ref(proj, tid)
    assert code == 2 and "Started" not in said, said
    assert f"{key} is closed ({word})" in said and f"orch ticket status {key} ready" in said
    assert runs.read(proj, tid) is None and runs.undelivered(proj, tid) == []


# ---------------------------------------------------------------- 5: the end of an overload


def test_the_load_hold_ends_when_the_last_minute_is_calm(proj, monkeypatch):
    """The one rule looks at the last minute (ORCH-4929), so a load that is over holds nothing."""
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(runs_live, "_load", lambda: (20.0, 10))
    assert runs_live.busy_words(own=True)
    monkeypatch.setattr(runs_live, "_load", lambda: (6.0, 10))
    assert runs_live.busy_words(own=True) is None


def test_the_line_of_a_ticket_an_add_on_held_starts_once_it_says_go(proj, new_ticket, starts):
    tid = new_ticket()
    _queue(proj, tid)
    startask.hold(proj, tid, startask.Wait("monitor", "Monitor: overloaded", None))
    assert startask.lift(proj, tid, "monitor", "Monitor: the computer is fine again")
    assert json.loads(json.dumps(tend.wakes(proj)))["actions"][0]["action"] == "start"
    assert starts == [tid]
