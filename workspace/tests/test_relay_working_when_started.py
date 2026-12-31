"""ORCH-6311: after Do it on another workspace's request the automation is woken at once, and the asking side
hears Working only once a helper here has read the request; until then it hears that it was accepted."""

from __future__ import annotations

import contextlib
import os

import pytest
from test_relay_client import connect, msg
from test_relay_start_rule import _old_allow

from orch import relay, relayask, runs, runs_live, tickets, toread

MID = "m_start00000000001"
ME = "human:me"


@pytest.fixture(autouse=True)
def _told_in_step(monkeypatch):
    """The product tells "Working" on a thread beside a starting helper. Here it is told in the caller, at the
    same points, so no test depends on when a thread gets the computer (ORCH-6641)."""
    monkeypatch.setattr(relayask, "tell_working_soon", relayask.tell_working_quietly)


def _ask_us(proj, run, rel, mid=MID):
    connect(run, rel)
    rel.inbox.append(msg(mid, "text", {"text": "Can you leave four apps out?"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    t = tickets.load(proj, row["ticket"])
    return t, t["questions"][0]


def _states(rel):
    return [m["body"]["request_state"] for m in rel.sent if "request_state" in m["body"]]


def _starts(proj, tid, mode="oneshot"):
    return runs.claim(proj, tid, "agent:automation", "claude", mode, pid=os.getpid())["run"]


def _reads(proj, tid):
    runs.mark_delivered(proj, tid, [i["id"] for i in runs.undelivered(proj, tid)])


def _helper_reads(proj, tid):
    _starts(proj, tid)
    _reads(proj, tid)


@pytest.mark.parametrize("word", ["Do it", "Answer only"])
def test_working_is_said_when_a_helper_read_the_request_not_at_the_yes(proj, run, rel, word):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], word, ME, "dashboard")
    relay.apply_request_answers(proj)
    relay.apply_request_answers(proj)  # the next pass, still no helper
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted", "working"]
    toread.pickup_started(proj, MID, "r_abc12345")
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted", "working"], "once"


def test_working_is_said_when_the_one_pass_notes_the_run(proj, run, rel, monkeypatch):
    """ORCH-6255: the pass says it with `to-read --mark`, also when the helper could not tell it itself."""
    t, q = _ask_us(proj, run, rel)
    assert toread.rows(proj, relay=True) == [], "it waits for the person's Do it"
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    (row,) = toread.rows(proj, relay=True)
    ids = [i["id"] for i in row["items"]]
    monkeypatch.setattr(relayask, "tell_working_soon", lambda root: None)
    toread.mark(proj, t["id"], ids, "began")
    rid = _starts(proj, t["id"])
    _reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted"]
    toread.mark(proj, t["id"], ids, "taken", run=rid)
    assert _states(rel) == ["waiting", "accepted", "working"]


def test_a_start_that_only_stands_in_line_is_not_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    toread.pickup_started(proj, MID, "already running")  # what the loop notes for a start in line
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel)[-1] == "working"


def _puts_the_prompt_in(proj, tid):
    """What a live start does before it opens the window (runs_live.start)."""
    with runs.locked(proj, tid):
        theirs = [i["id"] for i in runs.undelivered(proj, tid)]
        runs.prompt_add_locked(proj, tid, ME, "The prompt", theirs)


def test_a_live_start_that_never_gets_its_window_is_not_working(proj, run, rel):
    """It marks the request as read first: that stands in the prompt, which the helper reads by itself."""
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    rid = _starts(proj, t["id"], "live")
    _puts_the_prompt_in(proj, t["id"])
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"], "the window is not there yet"
    runs.release(proj, t["id"], rid)  # it could not be opened
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"]
    _starts(proj, t["id"], "live")
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"], "nobody has read it: the failed start gave it back"
    _puts_the_prompt_in(proj, t["id"])
    _reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted", "working"]


def test_working_is_not_said_from_the_middle_of_a_failing_live_start(proj, run, rel, monkeypatch):
    """ORCH-6641: the telling runs beside the start, so it can look right after any write of its input."""
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    real = runs._pending_write

    def then_look(*args):
        real(*args)
        relayask.tell_working(proj)

    monkeypatch.setattr(runs, "_pending_write", then_look)
    rid = _starts(proj, t["id"], "live")
    _puts_the_prompt_in(proj, t["id"])
    runs.release(proj, t["id"], rid)
    assert _states(rel) == ["waiting", "accepted"]


def test_working_is_not_said_when_the_start_writes_while_the_telling_reads(proj, run, rel, monkeypatch):
    """ORCH-6641: what one look sees of the input must be from one moment."""
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    _starts(proj, t["id"], "live")
    real, done = runs._pending_read, []

    def read_then_start_goes_on(*args, **kw):
        out = real(*args, **kw)
        if not done:
            done.append(1)
            _puts_the_prompt_in(proj, t["id"])
        return out

    monkeypatch.setattr(runs, "_pending_read", read_then_start_goes_on)
    relayask.tell_working(proj)
    assert done and _states(rel) == ["waiting", "accepted"]


def _wraps_a_oneshot(proj, run, monkeypatch, turn):
    """The real wrapper around one stand-in agent turn: no process, no clock."""
    t, q = _ask_us(proj, run, rel=turn.rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    rid = _starts(proj, t["id"])
    ids = ",".join(i["id"] for i in runs.undelivered(proj, t["id"]))
    monkeypatch.setattr(runs, "_run_turn", turn)
    with contextlib.suppress(SystemExit):  # the wrapper ends with the agent's exit code
        run("run", "_wrap", rid, "--ticket", t["id"], "--agent", "claude", "--items", ids, "--", "claude")
    assert runs.read(proj, t["id"]) is None
    return t


def test_a_start_that_shows_nothing_and_is_stopped_is_not_working(proj, run, rel, monkeypatch):
    """The input counts as given once the process is up; a hung one is stopped and may never have read it."""

    def turn(argv, cwd, stdin, log, env, on_started=None, on_proc=None, watchdog=None, flags=None, *a, **kw):
        if on_started:
            on_started()
        relay.apply_request_answers(proj)  # the automation's next pass, while it shows nothing
        flags["hung"] = True
        return -9, ""

    turn.rel = rel
    t = _wraps_a_oneshot(proj, run, monkeypatch, turn)
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"]
    assert runs.undelivered(proj, t["id"]), "it waits for the next start"


def test_a_start_that_shows_something_is_working(proj, run, rel, monkeypatch):
    seen = []

    def turn(argv, cwd, stdin, log, env, on_started=None, *a, **kw):
        if on_started:
            on_started()
        seen.append(list(_states(rel)))
        kw["on_spoke"]()
        seen.append(list(_states(rel)))
        return 0, "hello"

    turn.rel = rel
    _wraps_a_oneshot(proj, run, monkeypatch, turn)
    assert seen[:2] == [["waiting", "accepted"], ["waiting", "accepted", "working"]]


@pytest.mark.skipif(os.name == "nt", reason="a shell stands in for the agent")
def test_the_first_output_of_a_watched_start_is_reported_while_it_runs(tmp_path):
    seen = tmp_path / "seen"
    script = f"echo hello; while [ ! -f '{seen}' ]; do sleep 0.05; done"  # ends only once it was reported
    rc, out = runs._run_turn(
        ["/bin/sh", "-c", script], tmp_path, None, tmp_path / "log", dict(os.environ),
        watchdog=600, flags={}, on_spoke=seen.touch,
    )  # fmt: skip
    assert (rc, out.strip()) == (0, "hello")


@pytest.mark.parametrize("kind", ["item", "run"])
def test_a_phone_text_is_not_working_before_the_window_is_there(proj, run, rel, monkeypatch, kind):
    said = []
    monkeypatch.setattr(relay, "send_text", lambda root, to, text, *a, **kw: said.append(text))
    tid = tickets.create(proj, "Water the plants", ME)["id"]
    item = runs.pending_add(proj, tid, ME, "message", "Today", "phone", "p_phone000001")
    relay._working_add(proj, "m_phone000001", "ph_one", tid, False, kind)
    rid = _starts(proj, tid, "live")
    relay.send_working(proj)
    with runs.locked(proj, tid):
        runs.prompt_add_locked(proj, tid, ME, "The prompt", [item["id"]])
    relay.send_working(proj)
    runs.release(proj, tid, rid)  # it could not be opened
    relay.send_working(proj)
    assert said == []
    rid = _starts(proj, tid, "live")
    runs.set_process_fields(proj, tid, rid, live={"state": "starting"})  # the window is there
    runs.mark_delivered(proj, tid, [i["id"] for i in runs.undelivered(proj, tid)])
    relay.send_working(proj)
    assert said == ["Working on it"]


def test_a_start_whose_program_does_not_run_is_not_working(proj, run, rel, monkeypatch):
    def turn(argv, cwd, stdin, log, env, *a, **kw):
        return 127, "not found"

    turn.rel = rel
    _wraps_a_oneshot(proj, run, monkeypatch, turn)
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"]


@pytest.mark.parametrize("end", ["give up", "stop"])
def test_a_live_session_that_never_read_its_prompt_gives_the_request_back(proj, run, rel, monkeypatch, end):
    monkeypatch.setattr(runs_live, "_close", lambda *a, **kw: None)
    monkeypatch.setattr(runs_live, "start_waiting", lambda *a, **kw: [])
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    own = runs.pending_add(proj, t["id"], ME, "message", "And the fifth one too")["id"]
    theirs = [i["id"] for i in runs.undelivered(proj, t["id"])]
    _starts(proj, t["id"], "live")
    _puts_the_prompt_in(proj, t["id"])
    if end == "stop":
        runs_live.stop(proj, t["id"], hold=True)
        held = runs_live._held_mark(proj, t["id"])
        assert own in held["ids"], "the Stop holds it: nothing starts again by itself"
    else:
        with runs.locked(proj, t["id"]):
            runs_live._give_up_locked(proj, runs.read(proj, t["id"]))
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"]
    assert set(theirs) <= {i["id"] for i in runs.undelivered(proj, t["id"])}


def test_a_thank_you_on_a_finished_ticket_is_neither_accepted_nor_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    row = {**relay.pickups(proj)[0], "hold": None, "not_started": relay.CLOSING_WHY}
    assert relayask.request_state(proj, t["id"], row) is None


def test_a_request_the_rule_starts_is_accepted_first_too(proj, run, rel):
    connect(run, rel)
    _old_allow(proj)
    rel.inbox.append(msg(MID, "text", {"text": "Can you leave four apps out?"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert _states(rel) == ["accepted"]
    _helper_reads(proj, row["ticket"])
    assert _states(rel) == ["accepted", "working"]


def test_a_ticket_closed_before_any_helper_never_says_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    tickets.apply_op(proj, t["id"], lambda tk: tk.update(status="dropped"), by=tickets.SYSTEM)
    relay.apply_request_answers(proj)
    assert "working" not in _states(rel)
    assert not any(r.get("accepted") for r in relay.pickups(proj))


REAL_RESUME = runs_live.resume_after_answer


@pytest.fixture
def full(monkeypatch):
    """The answer takes effect, but no helper can start now: what is left goes to the automation
    (ORCH-6913)."""

    def start(*a, **k):
        raise runs.Refused("every helper place is taken")

    monkeypatch.setattr(runs_live, "resume_after_answer", REAL_RESUME)
    monkeypatch.setattr(runs, "start", start)


def test_a_helpers_answer_or_another_card_applies_and_wakes_nothing(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    runs_live.pass_answer(proj, t["id"], {**q, "answer": "Do it"}, "agent:claude", wait=False)
    runs_live.pass_answer(proj, t["id"], {**q, "kind": "plain", "answer": "x"}, ME, wait=False)
    assert not runs.wake_path(proj).exists()


def test_do_it_wakes_the_automation_for_what_could_not_start(proj, run, rel, full):
    t, q = _ask_us(proj, run, rel)
    wake = runs.wake_path(proj)
    assert not wake.exists()
    said = ("--verdict", "ok", "--picked", "Do it", "--by", ME)
    code, _, err = run("review", "answer", t["id"], q["id"], *said)
    assert code == 0, err
    assert wake.exists()


def test_do_it_on_a_handed_over_task_wakes_the_automation_too(proj, run, rel, full):
    """ORCH-6414: the task waited for the automation's next round, up to a minute after the person's Do it."""
    connect(run, rel)
    rel.inbox.append(msg(MID, "delegate", {"title": "Print the flyer", "text": "10 copies."}))
    run("relay", "inbox")
    (t,) = [x for x in tickets.list_all(proj) if any(q.get("kind") == "relay:allow" for q in x["questions"])]
    q = next(q for q in t["questions"] if q.get("kind") == "relay:allow")
    wake = runs.wake_path(proj)
    assert not wake.exists()
    said = ("--verdict", "ok", "--picked", q["options"][0], "--by", ME)
    code, _, err = run("review", "answer", t["id"], q["id"], *said)
    assert code == 0, err
    assert wake.exists()


def test_go_on_wakes_the_automation_too(proj, run, rel, full):
    t, q = _ask_us(proj, run, rel)
    runs_live.resume_after_answer(proj, t["id"], {**q, "kind": "relay:loop", "answer": "Go on"}, ME)
    assert runs.wake_path(proj).exists()


@pytest.mark.parametrize("kind", ["relay:request", "relay:allow", "relay:loop"])
def test_the_answer_never_applies_in_the_callers_process(proj, run, rel, monkeypatch, kind):
    """A phone's answer comes here under relay.lock, which applying it needs too (ORCH-6913)."""
    t, q = _ask_us(proj, run, rel)
    soon = []
    monkeypatch.setattr(runs_live, "resume_soon", lambda *a: soon.append(a[1:]))
    runs_live.pass_answer(proj, t["id"], {**q, "kind": kind, "answer": "Do it"}, ME)
    assert soon == [(t["id"], q["id"], ME)]
