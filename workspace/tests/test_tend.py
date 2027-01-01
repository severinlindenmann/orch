"""The helper watcher (`orch run tend`, ORCH-78): ends sessions on finished or waiting tickets, reminds an
idle helper once, starts it fresh when it does not move, and starts the line
in priority order."""

import json
import subprocess
import time
from pathlib import Path

import pytest

from orch import adapters, brake, config, runs, runs_live, runwatch, tend, ticketindex, tickets


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No tmux and no process table: nothing runs in the helper, nothing is typed into a screen."""
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid, stop=None: 0)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)


@pytest.fixture
def child():
    procs = []

    def make():
        p = subprocess.Popen(["sleep", "120"])
        procs.append(p)
        return p.pid

    yield make
    for p in procs:
        p.kill()
        p.wait()


@pytest.fixture
def starts(monkeypatch):
    """runs.start recorded instead of spawning an agent."""
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by, kw))
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _live(proj, tid, pid, idle_for, state="idle", run="r_test1234", started=7200, mode="live"):
    runs._write(
        proj,
        {
            "schema": "orch.run/1",
            "ticket": tid,
            "run": run,
            "by": "human:tester",
            "agent": "generic",
            "mode": mode,
            "pid": pid,
            "started_at": _since(started),
            "renewed_at": _since(started),
            "live": {"state": state, "since": _since(idle_for)},
        },
    )


def _status(proj, tid, status):
    tickets.apply_op(proj, tid, lambda t: t.update(status=status), by="agent:x")


def _history(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"] if h["by"] == tend.BY]


def _actions(result):
    return [(a["key"], a["action"]) for a in result["actions"] if a["action"] != "forget"]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_closed_ticket_session_ends_after_ten_quiet_minutes(proj, new_ticket, child, status):
    """ORCH-4721: a session ends with its ticket, with room for more or not."""
    tid = new_ticket()
    _status(proj, tid, status)
    _live(proj, tid, child(), idle_for=9 * 60)
    assert tend.run(proj)["actions"] == []
    assert runs.read(proj, tid) is not None
    _live(proj, tid, child(), idle_for=11 * 60)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["end"]


def test_a_done_ticket_session_makes_room_after_ten_quiet_minutes_when_full(
    proj, new_ticket, child, monkeypatch
):
    monkeypatch.setattr(runs_live, "_crowded", lambda root: True)
    tid = new_ticket()
    _status(proj, tid, "done")
    _live(proj, tid, child(), idle_for=11 * 60)
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["end"]
    assert runs.read(proj, tid) is None  # the claim is gone; the conversation stays on the ticket
    assert "the ticket is finished" in res["actions"][0]["text"]  # a Done ticket takes no history line


def test_a_finished_ticket_session_quiet_for_a_short_time_stays(proj, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "review")
    _live(proj, tid, child(), idle_for=3 * 60)
    assert tend.run(proj)["actions"] == []
    assert runs.read(proj, tid) is not None


def test_a_review_ticket_session_ends_with_room_for_more(proj, new_ticket, child):
    """ORCH-4721 (owner, 22 Dec): a session ends at Review."""
    tid = new_ticket()
    _status(proj, tid, "review")
    _live(proj, tid, child(), idle_for=11 * 60)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["end"]


def test_a_review_ticket_session_makes_room_when_the_sessions_are_full(proj, new_ticket, child, monkeypatch):
    monkeypatch.setattr(runs_live, "_crowded", lambda root: True)
    tid = new_ticket()
    _status(proj, tid, "review")
    _live(proj, tid, child(), idle_for=11 * 60)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["end"]


def test_a_session_waiting_on_an_answer_stays_warm_for_the_hour(proj, run, new_ticket, child):
    tid = new_ticket()
    assert run("ask", tid, "Which colour?", "--option", "red", "--option", "blue")[0] == 0
    _live(proj, tid, child(), idle_for=30 * 60)
    assert tend.run(proj)["actions"] == []
    assert runs.read(proj, tid) is not None


def test_a_session_waiting_on_a_person_stays_open_when_the_sessions_are_full(
    proj, run, new_ticket, child, monkeypatch
):
    """ORCH-254: the person may still answer; full sessions do not cut the hour short."""
    monkeypatch.setattr(runs_live, "_crowded", lambda root: True)
    tid = new_ticket()
    assert run("ask", tid, "Which colour?", "--option", "red", "--option", "blue")[0] == 0
    _live(proj, tid, child(), idle_for=6 * 60)
    assert tend.run(proj)["actions"] == []
    assert runs.read(proj, tid) is not None


def test_a_session_waiting_on_a_persons_answer_ends_and_says_it_continues(proj, run, new_ticket, child):
    tid = new_ticket()
    assert run("ask", tid, "Which colour?", "--option", "red", "--option", "blue")[0] == 0
    _live(proj, tid, child(), idle_for=61 * 60)
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["end"]
    assert runs.read(proj, tid) is None
    line = _history(proj, tid)[0]
    assert "an answer from the person" in line and "continues when that comes" in line


def test_a_waiting_session_is_left_alone_while_a_command_runs(proj, run, new_ticket, child, monkeypatch):
    tid = new_ticket()
    assert run("ask", tid, "Which colour?", "--option", "red", "--option", "blue")[0] == 0
    _live(proj, tid, child(), idle_for=60 * 60)
    monkeypatch.setattr(
        runwatch, "tool_commands", lambda pid, table=None: [{"label": "pr-green.sh", "seconds": 600}]
    )
    assert tend.run(proj)["actions"] == []


def test_a_question_on_the_screen_or_input_on_the_way_is_never_touched(proj, new_ticket, child):
    a, b = new_ticket("a"), new_ticket("b")
    _live(proj, a, child(), idle_for=60 * 60, state="attention")
    _live(proj, b, child(), idle_for=60 * 60)
    runs.pending_add(proj, b, "human:tester", "message", "Please also fix the title.")
    assert tend.run(proj)["actions"] == []


def test_an_idle_helper_is_reminded_once_with_what_changed(proj, run, new_ticket, child):
    tid = new_ticket()
    assert run("check", "add", tid, "Write the page")[0] == 0
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=21 * 60)
    tickets.log(proj, tid, "Release 28 is out.", "human:tester")
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["nudge"]
    sent = [i for i in runs.undelivered(proj, tid) if i["by"] == tend.BY]
    assert len(sent) == 1
    assert "Release 28 is out." in sent[0]["text"] and "Write the page" in sent[0]["text"]
    assert "Sent the helper on" in _history(proj, tid)[0]  # it has an open step (ORCH-318)
    for i in sent:  # it went in; the helper is still idle
        runs.mark_delivered(proj, tid, [i["id"]])
    assert tend.run(proj)["actions"] == []  # once


def test_waiting_on_something_outside_is_quiet_neither_reminded_nor_restarted(
    proj, run, new_ticket, child, starts
):
    """#1339: a Waiting ticket (orch wait --on external:...) is a quiet state (R2.6), not an idle helper."""
    tid = new_ticket()
    run("check", "add", tid, "Ship it")  # open steps: otherwise sent on within a minute
    assert run("wait", tid, "--on", "external:release 28")[0] == 0
    _live(proj, tid, child(), idle_for=21 * 60)
    assert tend.run(proj)["actions"] == []
    _nudged(proj, tid)  # reminded before the wait was set: still no fresh start near the idle limit
    _live(proj, tid, child(), idle_for=61 * 60)
    assert tend.run(proj, now=_later(11))["actions"] == []
    assert starts == [] and runs.read(proj, tid) is not None and _history(proj, tid) == []


def test_waiting_on_a_pull_request_in_the_merge_queue_is_not_nudged(proj, run, new_ticket, child, queue_on):
    url = "https://github.com/o/r/pull/7"
    qfile = proj / ".orch" / "addons" / "pull-requests" / "queue.json"

    def queue(state):
        qfile.parent.mkdir(parents=True, exist_ok=True)
        qfile.write_text(json.dumps({"entries": [{"url": url, "state": state, "ticket": tid}]}))

    tid = new_ticket()
    run("check", "add", tid, "Open the pull request")
    assert run("wait", tid, "--on", f"external:{url}")[0] == 0
    _live(proj, tid, child(), idle_for=21 * 60)
    queue("waiting")
    assert tend.run(proj)["actions"] == []
    queue("out")  # out of the queue with the ticket still Waiting: still quiet (#1553)
    assert tend.run(proj)["actions"] == []
    run("wait", tid, "--clear")  # the wait is over: the usual reminder
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["nudge"]


def test_a_ticket_waiting_on_a_finished_ticket_is_started_again_once(proj, run, new_ticket, starts):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert tend.run(proj)["actions"] == []  # the other one is not finished yet
    _status(proj, other, "review")
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["wake"]
    assert starts == [(tid, runs_live.AUTOMATION_BY, {})]
    assert any("is in Review now" in i["text"] for i in runs.undelivered(proj, tid))
    assert tickets.load(proj, tid)["status"] == "ready"  # ORCH-4047: To do; the fake start leaves it
    assert "Started the helper again" in _history(proj, tid)[-1]
    assert tend.run(proj)["actions"] == []  # never twice


def test_the_wakes_pass_starts_a_done_wait_and_touches_no_idle_helper(proj, run, new_ticket, child, starts):
    """ORCH-4298: `orch run tend --wakes` (the automation scheduler's call in every workspace) starts the
    ticket whose wait on another ticket is over, once; an idle helper elsewhere is not reminded or ended."""
    other, tid, idle = new_ticket("crew"), new_ticket("lead"), new_ticket("idle")
    assert run("wait", tid, "--on", f"ticket:{other}", "--event", "done")[0] == 0
    _live(proj, idle, child(), idle_for=60 * 60)
    _status(proj, other, "review")
    assert tend.wakes(proj)["actions"] == []  # it waits for Done, not Review
    _status(proj, other, "done")
    code, out, err = run("run", "tend", "--wakes", "--json", "--by", "agent:automation")  # the add-on's call
    assert code == 0, err
    assert [(a["key"], a["action"], a["done"]) for a in json.loads(out)["actions"]] == [
        (tickets.load(proj, tid)["key"], "wake", True)
    ]
    assert starts == [(tid, runs_live.AUTOMATION_BY, {})]
    assert "is Done now" in runs.undelivered(proj, tid)[0]["text"]
    assert "Started the helper again" in _history(proj, tid)[-1]
    assert _history(proj, idle) == [] and runs.read(proj, idle) is not None  # no reminder, not ended
    assert tend.wakes(proj)["actions"] == []  # never twice


def test_the_wakes_pass_reads_only_the_waiting_tickets(proj, run, new_ticket, starts, monkeypatch):
    """ORCH-5790: it read all 10,000 ticket files once a minute to find the few that wait."""
    other, tid, plain = new_ticket("crew"), new_ticket("lead"), new_ticket("plain")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "review")
    ticketindex.rows(proj)
    read, real = [], tickets.read_text
    monkeypatch.setattr(
        tickets, "read_text", lambda p, *a, **k: read.append(Path(p).stem) or real(p, *a, **k)
    )
    assert [r["ticket"] for r in tend._wakes(proj)] == [tid]
    assert tid in read and plain not in read


def test_a_line_that_cannot_move_is_known_without_a_pass(proj, new_ticket, monkeypatch):
    """ORCH-5790: "stands" only when every start in line is held; a place that got free, a finished ticket's
    session that could make room or anything unsure asks for the pass."""
    a, b = new_ticket("a"), new_ticket("b")
    for tid in (a, b):
        runs_live._queue_for_slot(proj, tid, runs_live.AUTOMATION_BY, "it is due")
    held = {a: "3 helpers are working at once", b: "3 helpers are working at once"}
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)
    monkeypatch.setattr(runs_live, "busy_words", lambda own, load=None: None)
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: held[tid])
    assert tend.line_stands(proj) is True
    held[b] = None
    assert tend.line_stands(proj) is False  # b may start
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": "the computer is very busy")
    assert tend.line_stands(proj) is True  # nothing at all may start
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)
    held[b] = "3 helpers are working at once"
    monkeypatch.setattr(runs_live, "records", lambda root: [{"ticket": b, "mode": "live"}])
    assert tend.line_stands(proj) is True
    _status(proj, b, "review")
    assert tend.line_stands(proj) is False  # its session may end and make room
    monkeypatch.setattr(runs_live, "records", lambda root: 1 / 0)
    assert tend.line_stands(proj) is False  # unsure: the pass looks


def test_the_wakes_pass_does_nothing_while_paused_or_at_the_usage_limit(
    proj, run, new_ticket, starts, monkeypatch
):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "review")
    brake.pause(proj, "human:tester")
    assert tend.wakes(proj)["paused"] is True
    brake.resume(proj, "human:tester")
    limit = {"on": True}
    monkeypatch.setattr(
        tend.limitstop, "active", lambda root, now: {"until": now + 600} if limit["on"] else None
    )
    assert tend.wakes(proj)["actions"] == []
    assert starts == [] and tickets.load(proj, tid)["status"] == "waiting"
    limit["on"] = False
    assert [a["action"] for a in tend.wakes(proj, dry_run=True)["actions"]] == ["wake"]
    assert starts == []  # a dry run starts nothing
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["wake"]
    assert [s[0] for s in starts] == [tid]


PR_URL = "https://github.com/o/r/pull/9"


@pytest.fixture
def prs_on(queue_on):
    del queue_on["merge_queue"]  # a reference tracker need not provide a queue


def _pr_state(proj, tid, status):
    tickets.ref_set(proj, tid, PR_URL, status, "agent:pull-requests")


def test_a_ticket_waiting_on_a_pr_wakes_only_when_it_is_merged(proj, run, new_ticket, starts, prs_on):
    """ORCH-815: no helper looks while the pull request is open; the watcher starts it once it is merged."""
    tid = new_ticket()
    assert run("ref", "add", tid, PR_URL)[0] == 0
    _pr_state(proj, tid, "checks running")
    assert run("wait", tid, "--on", f"pr:{PR_URL}")[0] == 0
    assert tickets.load(proj, tid)["waiting_on"] == {"kind": "pr", "ref": PR_URL}
    for _ in range(3):  # open: nothing is started, however often the watcher passes
        assert tend.run(proj)["actions"] == []
    assert starts == []
    _pr_state(proj, tid, "merged")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert starts == [(tid, runs_live.AUTOMATION_BY, {})]
    assert any(
        f"{PR_URL}, which you waited on, is merged now" in i["text"] for i in runs.undelivered(proj, tid)
    )
    assert tickets.load(proj, tid)["status"] == "ready"  # ORCH-4047: To do; the fake start leaves it
    assert "is merged" in _history(proj, tid)[-1]
    assert tend.run(proj)["actions"] == []  # never twice


def test_a_closed_pull_request_wakes_its_waiting_ticket_too(proj, run, new_ticket, starts, prs_on):
    tid = new_ticket()
    run("ref", "add", tid, PR_URL)
    assert run("wait", tid, "--on", f"pr:{PR_URL}")[0] == 0
    _pr_state(proj, tid, "closed")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]


def test_a_pull_request_wait_is_refused_when_nothing_would_wake_it(
    proj, run, new_ticket, monkeypatch, queue_manifest
):
    from orch import addons

    tid = new_ticket()
    run("ref", "add", tid, PR_URL)
    code, _, err = run("wait", tid, "--on", f"pr:{PR_URL}")
    assert code == 2 and "Wait for a time instead" in err and "pull-requests" not in err
    monkeypatch.setattr(addons, "active", lambda root: {"pull-requests": {}})
    for bad in ("not-a-link", f"{PR_URL}oops"):
        code, _, err = run("wait", tid, "--on", f"pr:{bad}")
        assert code == 2 and "pull/<n>" in err
    _pr_state(proj, tid, "merged")
    code, _, err = run("wait", tid, "--on", f"pr:{PR_URL}")
    assert code == 2 and "merged already" in err
    assert tickets.load(proj, tid)["status"] != "waiting"


def test_waiting_on_an_unlinked_pull_request_adds_the_link(proj, run, new_ticket, starts, prs_on):
    """ORCH-6111: one command, not a refusal and then two."""
    tid = new_ticket()
    code, out, _ = run("wait", tid, "--on", f"pr:{PR_URL}/files")
    assert code == 0 and f"Added the link {PR_URL} to the ticket" in out
    assert [r["url"] for r in tickets.load(proj, tid)["refs"]] == [PR_URL]
    code, out, _ = run("wait", tid, "--on", f"pr:{PR_URL}")
    assert code == 0 and "Added the link" not in out
    assert len(tickets.load(proj, tid)["refs"]) == 1
    _pr_state(proj, tid, "merged")  # the added link is a real one: its state wakes the ticket
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]


def test_waiting_on_another_tickets_pull_request_names_that_ticket(proj, run, new_ticket, prs_on):
    owner, tid = new_ticket(), new_ticket()
    assert run("ref", "add", owner, PR_URL)[0] == 0
    key = tickets.load(proj, owner)
    key = key.get("key") or key["id"]
    code, _, err = run("wait", tid, "--on", f"pr:{PR_URL}")
    assert code == 2 and f"--on ticket:{key}" in err
    t = tickets.load(proj, tid)
    assert t["refs"] == [] and t["status"] != "waiting"
    tickets.set_status(proj, owner, "dropped", "human:tester")  # a dropped ticket holds no pull request
    assert run("wait", tid, "--on", f"pr:{PR_URL}")[0] == 0


@pytest.fixture
def merged_wait(proj, run, new_ticket, child, prs_on, monkeypatch):
    """ORCH-6967: a ticket that waited on a pull request, merged a moment ago, and whose helper's session is
    still open. Returns (ticket, the sessions something was typed into)."""
    typed = []
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid, stop=None: typed.append(tid) or 1)

    def make(idle_for=60, state="idle"):
        tid = new_ticket()
        run("ref", "add", tid, PR_URL)
        assert run("wait", tid, "--on", f"pr:{PR_URL}")[0] == 0
        _live(proj, tid, child(), idle_for=idle_for, state=state)
        assert tend.wakes(proj)["actions"] == []  # still open: nothing is said
        _pr_state(proj, tid, "merged")
        return tid

    return make, typed


@pytest.mark.parametrize("look", [tend.wakes, tend.run])
@pytest.mark.parametrize("idle_for", [5, 30 * 60, 2 * 3600])
def test_a_merge_is_told_to_a_helper_still_open_at_its_prompt(proj, starts, merged_wait, look, idle_for):
    """ORCH-6967: ORCH-6913 and ORCH-6951 stayed Waiting for half an hour after the merge: the pass skipped
    every ticket with an open session until that session had been quiet for an hour and was ended."""
    make, typed = merged_wait
    tid = make(idle_for)
    assert [a["action"] for a in look(proj)["actions"]] == ["wake"]  # told, and not ended in the same pass
    assert typed == [tid] and starts == []  # into the open session, no second helper
    assert [i["text"] for i in runs.undelivered(proj, tid)] == [
        f"The helper watcher: pull request {PR_URL}, which you waited on, is merged now. "
        f"Go on with {tickets.load(proj, tid)['key']}."
    ]
    t = tickets.load(proj, tid)
    assert t["status"] == "active" and not t["waiting_on"]
    assert _history(proj, tid)[-1].startswith("Told the helper: pull request")
    assert tend.wakes(proj)["actions"] == [] and tend.run(proj)["actions"] == []  # never twice
    assert typed == [tid] and len(runs.undelivered(proj, tid)) == 1


@pytest.mark.parametrize("busy", ["working", "attention", "command", "input", "stopped"])
def test_a_merge_waits_for_a_helper_that_is_not_free(proj, starts, merged_wait, monkeypatch, busy):
    """ORCH-6967: a helper at work, one that asks something, one with a command of its own running, one with
    input on its way and one a person stopped are left alone; the next pass after that tells it."""
    make, typed = merged_wait
    tid = make(state=busy if busy in ("working", "attention") else "idle")
    command = {"on": busy == "command"}
    describe = runwatch.describe

    def described(*a):
        info = describe(*a)
        more = [{"kind": "command", "what": "pytest"}] if command["on"] else []
        return {**info, "waiting_on": [*info["waiting_on"], *more]}

    monkeypatch.setattr(runwatch, "describe", described)
    rec = runs.read(proj, tid)
    if busy == "input":
        runs.pending_add(proj, tid, "human:tester", "message", "one more thing")
    if busy == "stopped":
        runs._write(proj, {**rec, "stopped_since": rec["live"]["since"]})
    assert tend.wakes(proj)["actions"] == [] and tend.run(proj)["actions"] == []
    assert typed == [] and starts == [] and tickets.load(proj, tid)["status"] == "waiting"
    command["on"] = False
    for i in runs.undelivered(proj, tid):
        runs.pending_discard(proj, tid, i["id"])
    runs._write(proj, {**rec, "live": {"state": "idle", "since": _since(3)}})
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["wake"]
    assert typed == [tid] and starts == []


def test_a_session_that_ends_while_it_is_told_is_started_again(proj, starts, merged_wait, monkeypatch):
    """ORCH-6967: the session went away between the look and the text: the ticket starts as it did before."""
    make, typed = merged_wait
    tid = make()
    clear = tickets.wake_wait

    def gone(*a):
        rec = runs.read(proj, tid)
        runs.release(proj, tid, rec["run"])
        return clear(*a)

    monkeypatch.setattr(tickets, "wake_wait", gone)
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["wake"]
    assert typed == [] and [s[0] for s in starts] == [tid]


def test_an_idle_helper_waiting_on_a_pull_request_is_ended_not_reminded(proj, run, new_ticket, child, prs_on):
    tid = new_ticket()
    run("check", "add", tid, "Open the pull request")
    run("ref", "add", tid, PR_URL)
    assert run("wait", tid, "--on", f"pr:{PR_URL}")[0] == 0
    _live(proj, tid, child(), idle_for=2 * 3600)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["end"]


def test_an_idle_helper_under_twenty_minutes_is_not_reminded(proj, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=15 * 60)
    assert tend.run(proj)["actions"] == []


def _nudged(proj, tid, run="r_test1234", **more):
    """Reminded right after everything on the ticket so far (the pass then runs with a later `now`)."""
    state = tend._read_state(proj)
    state[tid] = {"run": run, "nudged_at": _since(-1), **more}
    tend._write_state(proj, state)


def _later(minutes):
    return time.time() + minutes * 60 + 1


def test_still_idle_after_the_reminder_for_the_hour_starts_fresh(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=61 * 60)
    _nudged(proj, tid)
    res = tend.run(proj, now=_later(11))
    assert [a["action"] for a in res["actions"]] == ["restart"]
    assert starts == [(tid, runs_live.AUTOMATION_BY, {"fresh": True})]
    assert any("started you fresh" in i["text"] for i in runs.undelivered(proj, tid))
    assert "Started the helper fresh" in _history(proj, tid)[0]
    assert "restarted_at" in tend._read_state(proj)[tid]


def test_no_fresh_start_before_ten_minutes(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=61 * 60)
    _nudged(proj, tid)
    assert tend.run(proj, now=_later(5))["actions"] == []
    assert starts == []


def test_no_fresh_start_before_the_hour_keeps_the_cache(proj, new_ticket, child, starts):
    """ORCH-149: a reminded helper idle 31 minutes keeps its session (its cache is still warm)."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=31 * 60)
    _nudged(proj, tid)
    assert tend.run(proj, now=_later(11))["actions"] == []
    assert starts == []


def test_no_fresh_start_when_the_helper_moved_after_the_reminder(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=30 * 60)
    _nudged(proj, tid)
    time.sleep(2.1)
    tickets.log(proj, tid, "Checked the CI run.", "agent:generic")
    res = tend.run(proj, now=_later(11))
    assert _actions(res) == [] and starts == []
    assert tid not in tend._read_state(proj)  # a new chance: reminded again after the next quiet stretch


def test_a_second_fresh_start_within_six_hours_is_left_for_a_person(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=61 * 60, run="r_second001")
    _nudged(proj, tid, run="r_second001", restarted_at=_since(3600))
    assert [a["action"] for a in tend.run(proj, now=_later(11))["actions"]] == ["leave"]
    assert starts == []
    assert "left for a person" in _history(proj, tid)[0]
    assert tend.run(proj, now=_later(12))["actions"] == []  # said once


def test_nothing_happens_while_automation_is_paused(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "review")
    _live(proj, tid, child(), idle_for=60 * 60)
    brake.pause(proj, "human:tester")
    res = tend.run(proj)
    assert res["paused"] is True and res["actions"] == []
    assert runs.read(proj, tid) is not None


def test_dry_run_only_says_what_it_would_do(proj, run, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "review")
    _live(proj, tid, child(), idle_for=60 * 60)
    code, out, err = run("run", "tend", "--dry-run", "--json")
    assert code == 0, err
    data = json.loads(out)
    assert [(a["action"], a["done"]) for a in data["actions"]] == [("end", False)]
    assert runs.read(proj, tid) is not None
    assert "would be ended" in tend.text(data, dry_run=True)


def test_all_fine_says_so(proj, run):
    code, out, err = run("run", "tend")
    assert code == 0, err
    assert "nothing to do" in out


# ---------------------------------------------------------------- the line, in priority order


def _queue(proj, tid, priority="normal"):
    runs_live._queue_for_slot(proj, tid, "human:tester", "Start when a slot is free.", priority)


def test_the_line_goes_by_priority_then_oldest(proj, new_ticket):
    a, b, c, d = (new_ticket(n) for n in "abcd")
    _queue(proj, a, "low")
    _queue(proj, b)
    _queue(proj, c, "high")
    _queue(proj, d)
    assert runs_live.waiting_line(proj) == [(c, "high"), (b, "normal"), (d, "normal"), (a, "low")]


def test_queued_again_keeps_one_place_with_the_higher_priority(proj, new_ticket):
    a, b = new_ticket("a"), new_ticket("b")
    _queue(proj, a)
    _queue(proj, b)
    _queue(proj, b, "high")
    _queue(proj, a, "low")  # never lowers
    assert runs_live.waiting_line(proj) == [(b, "high"), (a, "normal")]
    assert len([i for i in runs.undelivered(proj, b) if i.get("via") == "slots"]) == 1


def test_free_slots_start_the_line_in_order_until_full(proj, new_ticket, monkeypatch):
    a, b, c = (new_ticket(n) for n in "abc")
    _queue(proj, a, "low")
    _queue(proj, b, "high")
    _queue(proj, c)
    started = []
    monkeypatch.setattr(runs_live, "_full", lambda root: 4 if len(started) >= 2 else None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)  # busy CI runner
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid))
    assert runs_live.start_waiting(proj) == [b, c]
    assert started == [b, c]


def test_a_done_ticket_is_never_started_from_the_line(proj, new_ticket, monkeypatch):
    a, b = new_ticket("a"), new_ticket("b")
    _queue(proj, a)
    _queue(proj, b)
    tickets.set_status(proj, a, "done", "test")
    started = []
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)  # busy CI runner
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid))
    assert runs_live.start_waiting(proj) == [b]
    assert started == [b]


def test_one_step_helpers_hold_places_and_a_start_at_the_limit_waits(
    proj, run, new_ticket, child, monkeypatch
):
    """ORCH-1677: a live session and a one-step run fill a limit of 2; a one-step start then waits in line."""
    a, b, c = new_ticket("a"), new_ticket("b"), new_ticket("c")
    config.set_live_max(proj, "2")
    _live(proj, a, child(), idle_for=5, state="working", run="r_live00001")
    _live(proj, b, child(), idle_for=5, state="working", run="r_step00001", mode="oneshot")
    assert runs_live._full(proj) == 2
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    code, out, err = run("run", "start", c, "--mode", "oneshot", "--agent", "codex", "--fresh", "--json")
    assert code == 2 and json.loads(out)["pending"] is True and "2 helpers are working at once" in err
    assert runs.read(proj, c) is None
    (item,) = [i for i in runs.undelivered(proj, c) if i.get("via") == "slots"]
    assert item["start"] == {"mode": "oneshot", "agent": "codex", "fresh": True}


def test_a_start_from_the_line_keeps_its_tool_and_fresh_choice(proj, run, new_ticket, monkeypatch):
    """ORCH-1677: `orch run start --agent X --fresh` waits in line, then starts with X, fresh, live."""
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    code, out, err = run("run", "start", tid, "--agent", "codex", "--fresh", "--mode", "live")
    assert code == 2 and "waits in line" in out + err, out + err
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: calls.append((t, kw)))
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)  # busy CI runner
    assert runs_live.start_waiting(proj) == [tid]
    assert calls == [(tid, {"mode": "live", "agent": "codex", "fresh": True})]


def test_start_priority_queues_when_every_slot_is_taken(proj, run, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    code, out, err = run("run", "start", tid, "--priority", "high", "--mode", "live")
    assert code == 2 and "waits in line" in out + err, out + err
    assert runs_live.waiting_line(proj) == [(tid, "high")]
    code, out, err = run("run", "tend", "--json")
    assert code == 0, err
    assert json.loads(out)["queue"] == [{"ticket": tid, "key": runs_live.ref(proj, tid), "priority": "high"}]


def test_a_time_wait_names_the_time(proj, run, new_ticket):
    tid = new_ticket()
    assert run("wait", tid, "--until", "2030-01-02T08:00:00Z")[0] == 0
    waits = runwatch.waiting_on(proj, None, tickets.load(proj, tid))
    assert waits[0]["kind"] == "time" and waits[0]["ref"] == "2030-01-02T08:00:00Z"
    assert waits[0]["what"] != "until "


# ---------------------------------------------------------------- a ceiling even with no limit set


def test_no_limit_twenty_waiting_start_in_steps(proj, new_ticket, monkeypatch):
    ids = [new_ticket(f"t{n}") for n in range(20)]
    for t in ids:
        _queue(proj, t)
    started = []
    monkeypatch.setattr(runs_live, "max_live", lambda root: None)  # "no limit" in Settings
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(
        runs_live, "live_all", lambda root: [{"live": {"since": tickets.now()}}] if started else []
    )
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid))
    assert len(runs_live.start_waiting(proj)) == 1  # one new helper per pass
    assert runs_live.start_waiting(proj) == []  # the next waits until it is up
    assert len(started) == 1


def test_no_new_helper_while_load_or_disk_says_stop(proj, new_ticket, monkeypatch):
    a = new_ticket("a")
    _queue(proj, a)
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid))
    monkeypatch.setattr(runs_live.os, "getloadavg", lambda: (45.0, 40.0, 30.0), raising=False)
    monkeypatch.setattr(runs_live.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(runs_live, "_processes", lambda: [(1200.0, "real work")])
    assert runs_live.start_waiting(proj) == []
    monkeypatch.setattr(runs_live.os, "getloadavg", lambda: (1.0, 1.0, 1.0), raising=False)
    monkeypatch.setattr(runs_live.shutil, "disk_usage", lambda p: type("U", (), {"free": 2 * 2**30})())
    assert runs_live.start_waiting(proj) == []
    assert started == []


def test_a_start_handed_over_by_a_script_queues_under_load(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs_live.os, "getloadavg", lambda: (45.0, 40.0, 30.0), raising=False)
    monkeypatch.setattr(runs_live.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(runs_live, "_processes", lambda: None)  # CPU use unknown: the load alone counts
    with pytest.raises(runs.Busy) as e:
        runs_live.start_live(proj, tid, "agent:x", "claude", fresh=False, take_over=False, busy_text="wait")
    assert e.value.extra["pending"] and "very busy" in str(e.value)
    assert runs_live.waiting_line(proj) == [(tid, "normal")]


# ---------------------------------------------------------------- ORCH-190: stopped right after the start


def test_a_helper_that_stopped_right_after_its_start_is_reminded_within_minutes(proj, new_ticket, child):
    """It went idle 20 s after its start (asked for a go-ahead in its own window): reminded after 3 minutes,
    not 20, with words that say nobody reads that window."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=4 * 60, started=4 * 60 + 20)
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["nudge"]
    sent = [i for i in runs.undelivered(proj, tid) if i["by"] == tend.BY]
    assert len(sent) == 1 and "stopped right after the start" in sent[0]["text"]
    assert "right after its start" in _history(proj, tid)[0]
    assert tend._read_state(proj)[tid]["early"] is True


def test_a_helper_idle_early_but_under_three_minutes_is_left(proj, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=2 * 60, started=2 * 60 + 20)
    assert tend.run(proj)["actions"] == []


def test_a_helper_that_worked_first_waits_the_usual_twenty_minutes(proj, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=4 * 60, started=30 * 60)  # it worked 26 minutes, then went quiet
    assert tend.run(proj)["actions"] == []


def test_still_idle_after_the_early_reminder_starts_fresh_without_a_person(proj, new_ticket, child, starts):
    """No wait for the idle limit: five minutes after the reminder with nothing changed, it starts fresh."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=9 * 60, started=9 * 60 + 20)
    _nudged(proj, tid, early=True)
    assert tend.run(proj, now=_later(4))["actions"] == []
    assert starts == []
    res = tend.run(proj, now=_later(5))
    assert [a["action"] for a in res["actions"]] == ["restart"]
    assert starts == [(tid, runs_live.AUTOMATION_BY, {"fresh": True})]
    assert "Started the helper fresh" in _history(proj, tid)[0]


def test_an_early_helper_that_moved_after_the_reminder_is_not_restarted(proj, new_ticket, child, starts):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=9 * 60, started=9 * 60 + 20)
    _nudged(proj, tid, early=True)
    time.sleep(2.1)
    tickets.log(proj, tid, "Started on the first task.", "agent:generic")
    assert _actions(tend.run(proj, now=_later(6))) == []
    assert starts == []


# ---------------------------------------------------------------- ORCH-266: Home says why nothing starts


def test_line_status_says_why_tickets_wait(proj, new_ticket, monkeypatch):
    assert runs_live.line_status(proj) is None  # nothing waits: Home shows nothing
    a = new_ticket("a")
    _queue(proj, a)
    monkeypatch.setattr(
        runs_live, "_pressure", lambda root: "the computer is very busy (54 'orch record tail' at once)"
    )
    st = runs_live.line_status(proj)
    assert st == {
        "waiting": [a],
        "why": "the computer is very busy (54 'orch record tail' at once)",
        "limit": None,
        "stands": None,
    }
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: 3)
    assert runs_live.line_status(proj) == {
        "waiting": [a], "why": "3 helpers are working at once, the most you allowed", "limit": 3,
        "stands": None,
    }  # fmt: skip
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    assert runs_live.line_status(proj)["why"] is None  # only the short pause between starts: no reason shown


# ---------------------------------------------------------------- ORCH-318: stopped with open steps


def _stopped_with_open_step(proj, run, new_ticket, child, idle_for):
    tid = new_ticket()
    assert run("check", "add", tid, "Write the page")[0] == 0
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=idle_for, started=3 * 3600)
    return tid


def test_a_helper_that_stops_with_open_steps_is_sent_on_within_a_minute(proj, run, new_ticket, child):
    tid = _stopped_with_open_step(proj, run, new_ticket, child, idle_for=50)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["nudge"]
    assert "Sent the helper on" in _history(proj, tid)[0]
    assert tickets.load(proj, tid).get("model", {}).get("name") != "opus"  # first time: no move


def test_a_helper_idle_under_the_open_steps_limit_is_left(proj, run, new_ticket, child):
    _stopped_with_open_step(proj, run, new_ticket, child, idle_for=20)
    assert tend.run(proj)["actions"] == []


def test_without_open_steps_the_twenty_minute_reminder_still_rules(proj, new_ticket, child):
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=50, started=3 * 3600)
    assert tend.run(proj)["actions"] == []


def test_a_waiting_helper_with_open_steps_is_not_sent_on(proj, run, new_ticket, child):
    tid = _stopped_with_open_step(proj, run, new_ticket, child, idle_for=50)
    assert run("ask", tid, "Which one?", "--option", "A", "--option", "B")[0] == 0
    assert "nudge" not in [a["action"] for a in tend.run(proj)["actions"]]


def test_the_second_stop_moves_the_ticket_up_to_opus(proj, run, new_ticket, child):
    tid = _stopped_with_open_step(proj, run, new_ticket, child, idle_for=50)
    tend.run(proj)
    for i in runs.undelivered(proj, tid):
        runs.mark_delivered(proj, tid, [i["id"]])
    st = tend._read_state(proj)
    st.pop(tid)  # the helper moved after the first reminder: a new chance
    tend._write_state(proj, st)
    _live(proj, tid, child(), idle_for=50, started=3 * 3600)
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["nudge"]
    t = tickets.load(proj, tid)
    assert t["model"]["name"] == "opus"
    assert "moved up to Opus" in " ".join(_history(proj, tid))


def test_a_draft_pull_request_is_not_reported_as_a_failed_check(proj, run, new_ticket):
    """#1339: a draft's red check is on purpose: the reminder says draft, not that a check failed."""
    from orch import stuck

    tid = new_ticket()
    draft, red, old = (f"https://github.com/o/r/pull/{n}" for n in (1, 2, 3))
    for url in (draft, red, old):
        run("ref", "add", tid, url)
    now = time.time()
    base = {"state": "OPEN", "head": "a" * 40, "green": False, "at": now}
    pulls = {
        draft: {**base, "failed": None, "draft": True},
        red: {**base, "failed": [["lint", "FAILURE"]], "draft": False},
        old: {**base, "failed": None, "draft": False},
    }
    stuck._write(proj, {**stuck._read(proj), "pulls": pulls})
    text = tend._what_changed(proj, tickets.load(proj, tid), None)
    assert f"Pull request {draft}: a draft" in text
    assert f"Pull request {red}: a check failed" in text
    assert f"Pull request {old}: checks not finished" in text


def test_a_start_hold_whose_reason_is_over_is_lifted_by_the_pass(proj, new_ticket, monkeypatch):
    """ORCH-4047: the pass lifts a start hold that ran out (startask.expire) and says so."""
    from orch import startask

    tid = new_ticket()
    startask.hold(proj, tid, startask.Wait("hello", "Monitor: Processor overloaded.", None))
    key = tickets.load(proj, tid).get("key") or tid
    monkeypatch.setattr(startask, "expire", lambda root, now=None: [f"{key}: the hold ran for 30 minutes"])
    res = tend.run(proj)
    assert (key, "lift") in _actions(res)
    assert f"{key}: no longer held: the hold ran for 30 minutes" in tend.text(res)

    def broken(root, now=None):
        raise OSError("boom")

    monkeypatch.setattr(startask, "expire", broken)
    assert "lift" not in [a["action"] for a in tend.run(proj)["actions"]]  # a broken ask never stops the pass


# ---------------------------------------------------------------- start when another ticket (ORCH-4060)


def _waits(proj, tid):
    t = tickets.load(proj, tid)
    return t["status"], t.get("waiting_on")


def test_a_wait_for_review_wakes_on_review_with_the_summary_and_results(proj, run, new_ticket, starts):
    other, tid = new_ticket("Pricing page"), new_ticket("Announce it")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert _waits(proj, tid)[1]["on"] == "review"
    tickets.apply_op(proj, other, lambda t: t.update(summary="Three plans, live on staging."), by="agent:x")
    run("ref", "add", other, "https://github.com/o/r/pull/7")
    _status(proj, other, "review")
    assert _actions(tend.run(proj)) == [(tickets.load(proj, tid)["key"], "wake")]
    text = next(i["text"] for i in runs.undelivered(proj, tid))
    assert "«Pricing page»" in text and "is in Review now" in text
    assert "Its summary: Three plans, live on staging." in text
    assert "https://github.com/o/r/pull/7" in text
    assert len(starts) == 1


def test_a_wait_for_done_ignores_review_and_wakes_on_done(proj, run, new_ticket, starts):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}", "--event", "done")[0] == 0
    _status(proj, other, "review")
    assert tend.run(proj)["actions"] == [] and starts == []
    _status(proj, other, "done")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert len(starts) == 1 and _waits(proj, tid) == ("ready", None)  # ORCH-4047: To do after a fake start
    assert "is Done" in _history(proj, tid)[-1]


def test_a_dropped_ticket_never_wakes_and_asks_the_person_once(proj, run, new_ticket, starts):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "dropped")
    tend.run(proj)
    tend.run(proj)
    assert starts == []
    t = tickets.load(proj, tid)
    qs = [q for q in t["questions"] if q.get("kind") == "wait:start-when"]
    assert len(qs) == 1 and qs[0]["options"] == ["Start anyway", "Drop it too"]
    assert "was dropped" in qs[0]["text"] and t["status"] == "waiting"


def test_start_anyway_starts_it_and_drop_it_too_drops_it(proj, run, new_ticket, starts):
    other, a, b = new_ticket("crew"), new_ticket("a"), new_ticket("b")
    for tid in (a, b):
        assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "dropped")
    tend.run(proj)
    tickets.answer(proj, a, "q1", "Start anyway", "human:tester", "dashboard")
    tickets.answer(proj, b, "q1", "Drop it too", "human:tester", "dashboard")
    assert [s[0] for s in starts] == [a]
    assert any("start" in i["text"] and "anyway" in i["text"] for i in runs.undelivered(proj, a))
    assert tickets.load(proj, b)["status"] == "dropped"


def test_an_old_wait_without_an_event_still_wakes_on_dropped(proj, new_ticket, starts):
    other, tid = new_ticket("crew"), new_ticket("lead")
    old = {"kind": "ticket", "ref": other}
    tickets.apply_op(proj, tid, lambda t: t.update(status="waiting", waiting_on=old), by="agent:x")
    _status(proj, other, "dropped")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert len(starts) == 1


def test_two_passes_at_once_start_the_waiting_ticket_once(proj, run, new_ticket, starts, monkeypatch):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "review")
    seen = tend.plan(proj, time.time())  # both passes looked before either acted
    assert [r["action"] for r in seen] == ["wake"]
    monkeypatch.setattr(tend, "plan", lambda root, now, **kw: [dict(r) for r in seen])
    tend._run(proj, False, None)
    tend._run(proj, False, None)
    assert len(starts) == 1
    assert len([i for i in runs.undelivered(proj, tid) if "is in Review now" in i["text"]]) == 1


def test_a_click_that_clears_first_wins_and_the_pass_starts_nothing(
    proj, run, new_ticket, starts, monkeypatch
):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "review")
    real = tend.plan

    def plan_then_click(root, now, **kw):
        out = real(root, now, **kw)
        tickets.wait(root, tid, None, None, "human:tester", clear=True)  # Start now, between look and act
        return out

    monkeypatch.setattr(tend, "plan", plan_then_click)
    tend.run(proj)
    assert starts == []


def test_an_unknown_ticket_asks_after_a_day_only(proj, run, new_ticket, starts):
    tid = new_ticket("lead")
    assert run("wait", tid, "--on", "ticket:t_gone99")[0] == 0
    tend.run(proj)
    assert tickets.load(proj, tid)["questions"] == []
    w = {**tickets.load(proj, tid)["waiting_on"], "at": _since(25 * 3600)}
    tickets.apply_op(proj, tid, lambda t: t.update(waiting_on=w), by="agent:x")
    tend.run(proj)
    q = tickets.load(proj, tid)["questions"][0]
    assert "t_gone99 is not found" in q["text"] and q["options"] == ["Start anyway", "Remove the wait"]
    assert starts == []


def test_a_late_drop_it_too_never_drops_a_ticket_that_runs_meanwhile(proj, run, new_ticket, starts, child):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    _status(proj, other, "dropped")
    tend.run(proj)
    _live(proj, tid, child(), idle_for=10)  # a person pressed Start now meanwhile
    tickets.answer(proj, tid, "q1", "Drop it too", "human:tester", "dashboard")
    assert tickets.load(proj, tid)["status"] != "dropped"
    assert "changed nothing" in tickets.load(proj, tid)["history"][-1]["text"]


def test_the_question_is_not_asked_once_the_wait_changed(proj, run, new_ticket):
    from orch import startwhen

    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    seen = tickets.load(proj, tid)
    run("wait", tid, "--clear")  # cleared between the look and the question
    with pytest.raises(tickets.Refused):
        startwhen.ask(proj, seen, seen["waiting_on"], "dropped", other, tend.BY)
    assert tickets.load(proj, tid)["questions"] == []


GIT_AGENT = 4242
WATCHER = (
    '/bin/sh -c exec 3<&0; "$@" & watcher=$!; (read -r _ <&3; kill 0) & sh /usr/bin/git fsmonitor--daemon run'
)


def _git_table(seconds, watch=False, shell_seconds=None, watcher_seconds=5 * 60):
    """A live agent with Claude Code's own file watcher and one git step `seconds` old."""
    inner = "gh pr checks 12 --watch" if watch else "git push -u origin fix/x"
    return [
        (GIT_AGENT, 1, 7200, "claude --session-id abc"),
        (7001, GIT_AGENT, watcher_seconds, WATCHER),
        (7002, 7001, watcher_seconds, "/usr/bin/git -c core.fsmonitor= fsmonitor--daemon run"),
        (7100, GIT_AGENT, shell_seconds or seconds, f"/bin/zsh -c source /h/s.sh && eval '{inner}'"),
        (7101, 7100, seconds, inner),
    ]


def _git_live(proj, tid, pid, idle_for=60 * 60):
    _live(proj, tid, pid, idle_for=idle_for)
    rec = runs.read(proj, tid)
    rec["agent_pid"] = GIT_AGENT
    runs._write(proj, rec)


def test_the_sessions_own_git_watcher_is_no_reason_to_keep_the_slot(proj, new_ticket, child, monkeypatch):
    """ORCH-4101: helpers showed "waiting: git (running 54 min)" for Claude Code's file watcher and kept their
    slot; it is no command now, so the idle helper of a finished ticket is ended as usual."""
    tid = new_ticket()
    _status(proj, tid, "done")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(0)[:3])
    assert [a for _, a in _actions(tend.run(proj))] == ["end"]


def test_a_git_step_running_long_with_the_helper_idle_is_noted_once(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")  # Working: a closed ticket takes no line
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(9 * 60))
    assert tend.run(proj)["actions"] == []  # under 10 min: it works, left alone
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(11 * 60))
    assert [a for _, a in _actions(tend.run(proj))] == ["flag_git"]
    line = _history(proj, tid)[0]
    assert "git (running 11 min)" in line and "likely hung" in line and "after 30 min" in line
    assert _actions(tend.run(proj)) == []  # once per run


def test_a_hung_git_step_is_stopped_after_the_limit(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")  # Working: a closed ticket takes no line
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(31 * 60))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _git_table(31 * 60))
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    assert [a for _, a in _actions(tend.run(proj))] == ["stop_git"]
    assert killed == [7100]  # the step's shell, never the session's watcher or the agent
    assert "Stopped a git step that hung" in _history(proj, tid)[0]


def test_a_hung_git_step_whose_pid_moved_on_is_never_stopped(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")  # Working: a closed ticket takes no line
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(31 * 60))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _git_table(31 * 60)[:3])  # ended meanwhile
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    tend.run(proj)
    assert killed == [] and _history(proj, tid) == []


def test_gh_watch_and_other_work_still_keep_the_slot(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")  # Working: a closed ticket takes no line
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(40 * 60, watch=True))
    assert tend.run(proj)["actions"] == []


def test_a_git_step_after_long_tests_in_the_same_shell_is_judged_by_its_own_age(
    proj, new_ticket, child, monkeypatch
):
    """`uv run pytest && git push`: the shell ran 40 min, the push only 1 min. Neither noted nor stopped."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(60, shell_seconds=40 * 60))
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    assert tend.run(proj)["actions"] == [] and killed == []


def test_a_hung_git_step_replaced_by_a_younger_one_is_never_stopped(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _git_table(31 * 60))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _git_table(5, shell_seconds=31 * 60))  # a new push
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    tend.run(proj)
    assert killed == []


def _watcher_table(watcher_seconds):
    return _git_table(0, watcher_seconds=watcher_seconds)[:3]


def test_the_git_file_watcher_is_ended_after_ten_minutes_under_a_working_helper(
    proj, new_ticket, child, monkeypatch
):
    """ORCH-4139: a watcher ran 25 min under a helper; tend ends its git program (not the wrapper, not the
    agent) once it is 10 min old, whether the helper works or idles, and writes nothing on the ticket."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child())
    rec = runs.read(proj, tid)
    rec["live"] = {**(rec.get("live") or {}), "state": "working"}
    runs._write(proj, rec)
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    monkeypatch.setattr(runwatch, "_table", lambda: _watcher_table(9 * 60))
    assert tend.run(proj)["actions"] == [] and killed == []  # under 10 min: left alone
    monkeypatch.setattr(runwatch, "_table", lambda: _watcher_table(25 * 60))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(25 * 60))
    result = tend.run(proj)
    assert [a for _, a in _actions(result)] == ["stop_watcher"]
    assert killed == [7002]
    assert "git file watcher" in result["actions"][0]["text"] and "25 min" in result["actions"][0]["text"]
    assert _history(proj, tid) == []


def test_an_old_watcher_does_not_stop_the_idle_helper_of_a_finished_ticket_being_ended(
    proj, new_ticket, child, monkeypatch
):
    tid = new_ticket()
    _status(proj, tid, "done")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _watcher_table(40 * 60))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(40 * 60))
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    monkeypatch.setattr(tend, "_end", lambda root, row: True)
    assert sorted(a for _, a in _actions(tend.run(proj))) == ["end", "stop_watcher"]
    assert killed == [7002]  # only the watcher's git: never its wrapper (7001) or the agent


def test_a_watcher_pid_that_moved_on_is_never_ended(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _watcher_table(25 * 60))
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(25 * 60)[:2])  # ended meanwhile
    tend.run(proj)
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(30))  # a new watcher, same pid
    tend.run(proj)
    moved = [(7001, GIT_AGENT, 25 * 60, WATCHER), (7002, 7009, 25 * 60, "/usr/bin/git fsmonitor--daemon run")]
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(25 * 60)[:1] + moved)  # other wrapper
    tend.run(proj)
    assert killed == []
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _watcher_table(25 * 60))  # still the same: ended
    tend.run(proj)
    assert killed == [7002]


def test_dry_run_only_says_it_would_end_the_watcher(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child())
    monkeypatch.setattr(runwatch, "_table", lambda: _watcher_table(25 * 60))
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    result = tend.run(proj, dry_run=True)
    assert killed == [] and "would be its git file watcher ended" in tend.text(result, dry_run=True)


def _tool_git_table(seconds, args="status --porcelain"):
    """A helper busy with its tests while a git step Claude Code itself started is `seconds` old."""
    return [
        (GIT_AGENT, 1, 7200, "claude --session-id abc"),
        (7001, GIT_AGENT, seconds, WATCHER),
        (7002, 7001, seconds, f"/usr/bin/git -c protocol.ext.allow=never -c gc.auto=0 {args}"),
        (7100, GIT_AGENT, 7000, "/bin/zsh -c source /h/s.sh && eval 'uv run pytest -q'"),
        (7101, 7100, 7000, "uv run pytest -q"),
    ]


@pytest.mark.parametrize(
    "mode,state,args",
    [
        ("live", "working", "status --porcelain"),
        ("live", "idle", "status --porcelain"),
        ("live", "attention", "fetch origin"),
        ("oneshot", "working", "status --porcelain"),
        ("oneshot", "working", "fsmonitor--daemon run"),  # the watcher rule looks at live sessions only
    ],
)
def test_claude_codes_own_hung_git_is_stopped_after_twenty_minutes_under_any_helper(
    proj, new_ticket, child, monkeypatch, mode, state, args
):
    """ORCH-4651: the helper goes on with its work; only that git program ends, with no line on the ticket."""
    tid = new_ticket()
    _status(proj, tid, "active")
    _live(proj, tid, child(), idle_for=60, state=state, mode=mode)
    rec = runs.read(proj, tid)
    rec["agent_pid"] = GIT_AGENT
    runs._write(proj, rec)
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    monkeypatch.setattr(runwatch, "_table", lambda: _tool_git_table(19 * 60, args))
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _tool_git_table(19 * 60, args))
    assert tend.run(proj)["actions"] == [] and killed == []  # under 20 min: left alone
    monkeypatch.setattr(runwatch, "_table", lambda: _tool_git_table(21 * 60, args))
    dry = tend.run(proj, dry_run=True)
    assert "would be a hung git step of its own tool stopped" in tend.text(dry, dry_run=True)
    assert killed == []
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _tool_git_table(21 * 60, args)[:2])  # ended meanwhile
    tend.run(proj)
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _tool_git_table(30, args))  # a new one, same pid
    tend.run(proj)
    assert killed == []
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: _tool_git_table(21 * 60, args))
    result = tend.run(proj)
    assert [a for _, a in _actions(result)] == ["stop_tool_git"]
    assert killed == [7002]  # never the wrapper, the agent or its test run
    assert "21 min" in result["actions"][0]["text"]
    assert _history(proj, tid) == []


def test_an_old_file_watcher_is_ended_once_not_by_both_rules(proj, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _status(proj, tid, "active")
    _git_live(proj, tid, child(), idle_for=60)
    table = _tool_git_table(25 * 60, "fsmonitor--daemon run")
    monkeypatch.setattr(runwatch, "_table", lambda: table)
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: table)
    killed = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, grace=2.0: killed.append(pid) or True)
    assert [a for _, a in _actions(tend.run(proj))] == ["stop_watcher"]
    assert killed == [7002]
