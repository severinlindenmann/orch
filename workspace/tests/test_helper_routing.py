"""ORCH-2509 / ORCH-2510 (Fernscout reports 2 and 3): answers reach the session that asked, the person's words
go into the helper directly, idle helpers with open steps are sent on without a repeat, a helper that stood
down gets no reminders, no second helper starts next to a live outside session, and helpers of related
tickets are warned before they do the same step."""

import json
import subprocess
import time

import pytest

from orch import brake, cli_run, holders, runs, runs_live, runwatch, tend, tickets
from orch.errors import Refused
from orch.runs_live import resume_after_answer as _real_resume  # the real one (conftest stubs it per test)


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
        return p

    yield make
    for p in procs:
        p.kill()
        p.wait()


@pytest.fixture
def starts(monkeypatch):
    """runs.start recorded instead of spawning an agent."""
    calls = []

    def fake(root, tid, by, **kw):
        calls.append(tid)
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


@pytest.fixture
def outside(monkeypatch, child):
    """An agent session outside orch's runs (a person's own Claude Code, a sprint job): its process is a
    real child process, found as this command's agent tool."""
    p = child()
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    monkeypatch.setattr(holders, "agent_process", lambda tool, table=None: p.pid)
    holders.cli_mode()
    return p


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _live(proj, tid, pid, idle_for=50, state="idle", run="r_test1234", agent="generic"):
    runs._write(
        proj,
        {
            "schema": "orch.run/1",
            "ticket": tid,
            "run": run,
            "by": "human:tester",
            "agent": agent,
            "mode": "live",
            "pid": pid,
            "up": True,
            "started_at": _since(3 * 3600),
            "renewed_at": _since(3 * 3600),
            "live": {"state": state, "since": _since(idle_for)},
        },
    )


def _note(proj, tid, by="agent:copilot"):
    """The outside session works the ticket (as its `orch check …` would)."""
    holders.cli_mode(True)
    holders.touch(proj, tid, by)


def _person(monkeypatch):
    """From here on the caller is the person on the dashboard (no agent tool)."""
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)


# ---------------------------------------------------------------- ORCH-2510: a live outside session


def test_an_outside_agent_write_notes_its_session_and_a_start_is_refused(
    proj, run, new_ticket, outside, monkeypatch
):
    tid = new_ticket()
    assert run("check", "add", tid, "Upload the build", "--by", "agent:copilot")[0] == 0
    _person(monkeypatch)
    h = holders.holder(proj, tid)
    assert h and h["by"] == "agent:copilot"
    with pytest.raises(Refused) as e:
        runs.start(proj, tid, "human:tester")
    assert "No helper started: agent:copilot works on this ticket in its own session" in str(e.value)
    assert "--take-over" in str(e.value)
    runs.refuse_if_held(proj, tid, take_over=True)  # a person's explicit take-over goes on
    outside.kill()
    outside.wait()
    assert holders.holder(proj, tid) is None  # the session ended: the ticket is free again


def test_a_refused_start_says_how_old_the_last_write_is_and_hands_the_page_the_holder(
    proj, run, new_ticket, outside, monkeypatch
):
    """ORCH-3412: the page offers Take over from these facts; quiet after holders.QUIET_MINUTES."""
    tid = new_ticket()
    assert run("check", "add", tid, "Upload the build", "--by", "agent:copilot")[0] == 0
    _person(monkeypatch)
    with pytest.raises(Refused) as e:
        runs.refuse_if_held(proj, tid)
    assert "min ago)" in str(e.value) or "just now)" in str(e.value)
    held = e.value.extra["held"]
    assert held["by"] == "agent:copilot" and held["quiet"] is False and held["quiet_minutes"] < 2
    data = json.loads((proj / ".orch" / "run" / "holders.json").read_text())
    data[tid]["at"] -= 85 * 60  # the owner's case: last write 85 min before the click
    (proj / ".orch" / "run" / "holders.json").write_text(json.dumps(data))
    with pytest.raises(Refused) as e:
        runs.refuse_if_held(proj, tid)
    assert "85 min ago" in str(e.value)
    assert e.value.extra["held"]["quiet"] is True and e.value.extra["held"]["quiet_minutes"] == 85
    code, out, err = run("run", "start", tid, "--json")  # the JSON a page reads carries it too
    assert code == 2 and json.loads(out)["held"]["by"] == "agent:copilot"


def test_a_start_after_the_holding_session_ended_goes_on_and_says_so(
    proj, run, new_ticket, outside, monkeypatch
):
    """ORCH-3412: a session whose process is gone is detected; the start says it ended and drops its note."""
    tid = new_ticket()
    assert run("check", "add", tid, "Upload the build", "--by", "agent:copilot")[0] == 0
    _person(monkeypatch)
    outside.kill()
    outside.wait()
    assert holders.holder(proj, tid) is None
    gone = holders.ended(proj, tid)
    assert gone and gone["by"] == "agent:copilot"
    said = runs.refuse_if_held(proj, tid)
    assert said and said.startswith("The earlier session of agent:copilot on this ticket has ended")
    assert holders.ended(proj, tid) is None  # said once: the note is gone
    assert runs.refuse_if_held(proj, tid) is None


def test_the_session_itself_may_hand_its_ticket_to_a_helper(proj, run, new_ticket, outside):
    tid = new_ticket()
    assert run("check", "add", tid, "Write the page", "--by", "agent:copilot")[0] == 0
    assert holders.holder(proj, tid) is None  # its own `orch run start` is a hand-over it asked for
    runs.refuse_if_held(proj, tid)


def test_no_note_inside_a_run_or_without_a_visible_agent_process(proj, run, new_ticket, outside, monkeypatch):
    tid = new_ticket()
    monkeypatch.setenv("ORCH_RUN", "r_abc12345")
    _note(proj, tid, "agent:claude")
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.setattr(holders, "agent_process", lambda tool, table=None: None)
    holders.touch(proj, tid, "agent:claude")
    assert not holders._path(proj).exists()


def test_a_note_older_than_the_hold_time_holds_nothing(proj, new_ticket, outside, monkeypatch):
    tid = new_ticket()
    _note(proj, tid)
    _person(monkeypatch)
    assert holders.holder(proj, tid) is not None
    assert holders.holder(proj, tid, now=time.time() + holders.HOLD_SECONDS + 1) is None


def test_a_reused_pid_is_not_the_session(proj, new_ticket, outside, monkeypatch):
    tid = new_ticket()
    _note(proj, tid)
    _person(monkeypatch)
    data = holders._read(proj)
    data[tid]["pid_started"] = "2001-01-01T00:00:00Z"
    holders._write(proj, data)
    assert holders.holder(proj, tid) is None


def test_the_waiting_line_skips_a_held_ticket(proj, new_ticket, outside, monkeypatch, starts):
    tid = new_ticket()
    _note(proj, tid)
    _person(monkeypatch)
    runs.pending_add(proj, tid, "human:tester", "event", "start", "slots")
    assert runs_live.start_waiting(proj) == []
    assert starts == []


def _queued_start(proj, tid):
    return next(i["start"] for i in runs.undelivered(proj, tid) if i.get("via") == "slots")


def _line_starts(monkeypatch):
    """The starts the line makes, recorded; each is refused as the real start would refuse it."""
    calls = []

    def fake(root, tid, by, **kw):
        runs.refuse_if_held(root, tid, kw.get("take_over", False))
        calls.append((tid, kw))
        return {"run": "r_fresh0001", "mode": kw.get("mode"), "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def test_a_take_over_that_waits_in_line_starts_when_a_place_is_free(proj, new_ticket, outside, monkeypatch):
    """ORCH-5661: the queued start lost its take-over, so the line skipped the ticket for as long as the
    outside session lived, and Home gave no reason."""
    tid = new_ticket()
    _note(proj, tid)
    _person(monkeypatch)
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)  # the helper limit is reached
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "human:tester", take_over=True, mode="oneshot", agent="claude")
    assert _queued_start(proj, tid) == {"mode": "oneshot", "agent": "claude", "take_over": True}
    assert holders.holder(proj, tid) is not None  # the outside session is still there
    monkeypatch.setattr(runs_live, "_full", lambda root: None)  # a place is free
    calls = _line_starts(monkeypatch)
    assert runs_live.start_waiting(proj) == [tid]
    assert calls == [(tid, {"mode": "oneshot", "agent": "claude", "take_over": True})]


def test_a_session_handing_its_own_ticket_on_keeps_its_place_in_line(proj, new_ticket, outside, monkeypatch):
    """ORCH-5661: the session's own `orch run start` is a hand-over (#3538); the process that looks at the
    line is another one, and must not take that session for a holder."""
    tid = new_ticket()
    _note(proj, tid)
    assert holders.holder(proj, tid) is None  # the caller is the session itself
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "human:tester", mode="oneshot", agent="claude")
    assert _queued_start(proj, tid).get("take_over") is True
    _person(monkeypatch)  # the dashboard looks at the line
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    calls = _line_starts(monkeypatch)
    assert runs_live.start_waiting(proj) == [tid] and calls[0][1]["take_over"] is True


def test_a_queued_start_skipped_for_an_outside_session_says_why(proj, new_ticket, outside, monkeypatch):
    """ORCH-5661: without a take-over the start keeps waiting (ORCH-2510), and Home says for what."""
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    _person(monkeypatch)
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "human:tester", mode="oneshot", agent="claude")
    assert "take_over" not in _queued_start(proj, tid)
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    _note(proj, tid)  # the outside session takes the ticket up while the start waits
    _person(monkeypatch)
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    calls = _line_starts(monkeypatch)
    assert runs_live.start_waiting(proj) == [] and calls == []
    why = runs_live.line_status(proj)["why"]
    assert why.startswith("agent:copilot works on this ticket in its own session")
    assert why.endswith("it starts when that session ends")
    assert runs_live.line_hold(proj, tid) == why  # `orch run status` says the same


# ---------------------------------------------------------------- ORCH-2509: the answer goes to the asker


def _sub(run, parent, title="Upload the build"):
    code, out, _ = run("ticket", "new", title, "--parent", parent, "--json", "--by", "human:tester")
    assert code == 0, out
    return json.loads(out)["id"]


def _ask_from(run, monkeypatch, on, from_tid):
    monkeypatch.setenv("ORCH_RUN", "r_sub12345")
    monkeypatch.setenv("ORCH_TICKET", from_tid)
    code, out, err = run("ask", on, "Which build number?", "--option", "41", "--option", "42", "--json")
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.delenv("ORCH_TICKET")
    assert code == 0, err
    return json.loads(out)


def test_a_question_asked_from_a_sub_tickets_run_names_that_ticket(
    proj, run, new_ticket, monkeypatch, validate
):
    parent = new_ticket("Release 3")
    sub = _sub(run, parent)
    q = _ask_from(run, monkeypatch, parent, sub)
    assert q["from_ticket"] == sub
    validate(tickets.load(proj, parent))
    own = _ask_from(run, monkeypatch, sub, sub)  # asked on its own ticket: nothing extra
    assert "from_ticket" not in own


def test_the_answer_goes_to_the_live_session_that_asked(proj, run, new_ticket, monkeypatch, child, starts):
    parent = new_ticket("Release 3")
    sub = _sub(run, parent)
    q = _ask_from(run, monkeypatch, parent, sub)
    _live(proj, sub, child().pid)
    q = {**q, "answer": "42"}
    runs_live.pass_answer(proj, parent, q, "human:tester")
    waiting = [i["text"] for i in runs.undelivered(proj, sub)]
    assert any("Answer to your question q1 on" in w and ": 42" in w for w in waiting)
    assert runs.undelivered(proj, parent) == []  # the parent's helper never gets it
    assert starts == []


def test_the_answer_wakes_the_asking_helper_not_the_one_it_was_asked_on(
    proj, run, new_ticket, monkeypatch, starts
):
    parent = new_ticket("Release 3")
    sub = _sub(run, parent)
    q = {**_ask_from(run, monkeypatch, parent, sub), "answer": "42"}
    monkeypatch.setattr(runs_live, "resume_after_answer", _real_resume)
    runs_live.pass_answer(proj, parent, q, "human:tester")
    assert starts == [sub]
    assert any(": 42" in i["text"] for i in runs.undelivered(proj, sub))


def test_an_answer_for_a_live_outside_session_starts_no_helper(
    proj, run, new_ticket, outside, monkeypatch, starts
):
    """The ORCH-2499 case (29 Nov): answering a sprint job's q1 started a helper next to that job."""
    tid = new_ticket()
    code, _, err = run("ask", tid, "Ship it?", "--option", "Yes", "--option", "No", "--by", "agent:copilot")
    assert code == 0, err
    _person(monkeypatch)
    monkeypatch.setattr(runs_live, "resume_after_answer", _real_resume)
    assert run("answer", tid, "q1", "Yes", "--via", "cli", "--by", "human:tester")[0] == 0
    assert starts == []
    lines = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert any(
        t.startswith("No helper started for the answer: agent:copilot works on this ticket") for t in lines
    )


# ---------------------------------------------------------------- ORCH-2509: the words go in directly


def test_the_notice_hook_hands_the_words_to_the_agent(proj, new_ticket, child):
    tid = new_ticket()
    _live(proj, tid, child().pid, agent="claude", state="working")
    runs.pending_add(proj, tid, "human:anna", "message", "Use the blue logo, not the red one.")
    payload = {"prompt": runs_live.notice_line(tid, False)}
    text = runs_live.notice_context(proj, tid, "r_test1234", payload)
    assert "Use the blue logo, not the red one." in text and "human:anna" in text
    assert "do not need to run orch run input" in text
    assert runs.undelivered(proj, tid) == []  # delivered: the agent has it
    assert runs_live.notice_context(proj, tid, "r_test1234", payload) is None  # nothing new


def test_the_notice_hook_ignores_other_prompts_runs_and_tools(proj, new_ticket, child):
    tid = new_ticket()
    _live(proj, tid, child().pid, agent="claude", state="working")
    runs.pending_add(proj, tid, "human:anna", "message", "Hello")
    assert runs_live.notice_context(proj, tid, "r_test1234", {"prompt": "do something else"}) is None
    assert (
        runs_live.notice_context(proj, tid, "r_other999", {"prompt": runs_live.notice_line(tid, False)})
        is None
    )
    _live(proj, tid, child().pid, agent="generic", state="working")  # a tool that does not read hook output
    assert (
        runs_live.notice_context(proj, tid, "r_test1234", {"prompt": runs_live.notice_line(tid, False)})
        is None
    )
    assert len(runs.undelivered(proj, tid)) == 1


def test_run_event_working_prints_the_hook_context(proj, run, new_ticket, child, monkeypatch):
    tid = new_ticket()
    _live(proj, tid, child().pid, agent="claude", state="idle")
    runs.pending_add(proj, tid, "human:anna", "message", "Ship the fix today.")
    monkeypatch.setattr(cli_run, "_hook_input", lambda args: {"prompt": runs_live.notice_line(tid, False)})
    monkeypatch.setenv("ORCH_RUN", "r_test1234")
    monkeypatch.setenv("ORCH_TICKET", tid)
    code, out, err = run("run", "event", "--kind", "working")
    assert code == 0, err
    assert out.startswith(f"orch: here is the input for ticket {tid}")
    assert "Ship the fix today." in out


# ---------------------------------------------------------------- ORCH-2509: tended by default


def _open_step(proj, run, new_ticket, child, idle_for=50):
    tid = new_ticket()
    assert run("check", "add", tid, "Write the page")[0] == 0
    tickets.apply_op(proj, tid, lambda t: t.update(status="active"), by="agent:x")
    _live(proj, tid, child().pid, idle_for=idle_for)
    return tid


def test_the_live_wrapper_sends_an_idle_helper_with_open_steps_on(proj, run, new_ticket, child):
    tid = _open_step(proj, run, new_ticket, child)
    line = tend.tend_own(proj, tid, "r_test1234")
    assert line and line.startswith("Sent the helper on")
    assert any(i["by"] == tend.BY for i in runs.undelivered(proj, tid))
    assert tend.tend_own(proj, tid, "r_test1234") is None  # once per stop, like the repeat's pass
    assert tend.run(proj)["actions"] == []  # the repeat's pass does not send it a second time


def test_the_wrapper_look_waits_its_turn_and_only_when_idle(proj, run, new_ticket, child, monkeypatch):
    tid = _open_step(proj, run, new_ticket, child)
    calls = []
    monkeypatch.setattr(tend, "tend_own", lambda root, t, r: calls.append(t))
    memo: dict = {}
    runs_live.check_tend(proj, tid, "r_test1234", memo, now=100.0)
    runs_live.check_tend(proj, tid, "r_test1234", memo, now=105.0)  # within TEND_EVERY
    assert calls == [tid]
    _live(proj, tid, child().pid, state="working")
    runs_live.check_tend(proj, tid, "r_test1234", memo, now=200.0)
    assert calls == [tid]


def test_the_wrapper_look_does_nothing_while_paused_or_too_early(proj, run, new_ticket, child):
    tid = _open_step(proj, run, new_ticket, child, idle_for=10)
    assert tend.tend_own(proj, tid, "r_test1234") is None  # under OPEN_STEPS_SECONDS
    _live(proj, tid, child().pid, idle_for=50)
    brake.pause(proj, "human:tester")
    assert tend.tend_own(proj, tid, "r_test1234") is None


def test_the_wrapper_sends_on_at_most_a_few_times_per_run(proj, run, new_ticket, child):
    tid = _open_step(proj, run, new_ticket, child)
    sent = 0
    for _ in range(tend.OWN_NUDGES + 2):
        st = tend._read_state(proj)
        st.pop(tid, None)  # as if it took the reminder, moved, and stopped again
        tend._write_state(proj, st)
        runs.mark_delivered(proj, tid, [i["id"] for i in runs.undelivered(proj, tid)])
        sent += bool(tend.tend_own(proj, tid, "r_test1234"))
    assert sent == tend.OWN_NUDGES


def test_a_helper_that_stood_down_for_a_live_session_gets_no_reminders(
    proj, run, new_ticket, child, outside, monkeypatch
):
    tid = _open_step(proj, run, new_ticket, child)
    _note(proj, tid)
    _person(monkeypatch)
    assert tend.tend_own(proj, tid, "r_test1234") is None
    assert tend.run(proj)["actions"] == []


def test_a_helper_that_marked_its_stand_down_gets_no_reminders(proj, run, new_ticket, child):
    tid = _open_step(proj, run, new_ticket, child)
    assert run("wait", tid, "--on", "external:the person does it")[0] == 0
    assert tend.tend_own(proj, tid, "r_test1234") is None
    assert "nudge" not in [a["action"] for a in tend.run(proj)["actions"]]


# ------------------------------------------------------------ ORCH-2510: the same step on a related ticket


def test_check_start_warns_when_a_related_ticket_does_the_same_step(proj, run, new_ticket, child):
    parent = new_ticket("Release 3")
    a = _sub(run, parent, "Build for the store")
    b = _sub(run, parent, "Fix the login")
    assert run("check", "add", a, "Upload the build to App Store Connect")[0] == 0
    assert run("check", "add", b, "Archive and upload the build")[0] == 0
    _live(proj, a, child().pid)
    code, out, err = run("check", "start", b, "c1")
    assert code == 0, err
    assert "has the same step open (c1 Upload the build to App Store Connect), and agent:generic works" in out
    assert "Upload the build to App Store Connect" in out


def test_check_start_does_not_warn_against_the_callers_own_run(proj, run, new_ticket, child, monkeypatch):
    """ORCH-2773: one run on the parent step that tracks a sub-ticket step is not a second worker."""
    parent = new_ticket("Release 3")
    a = _sub(run, parent, "Build for the store")
    assert run("check", "add", parent, "Upload the build")[0] == 0
    assert run("check", "add", a, "Upload the build")[0] == 0
    _live(proj, parent, child().pid)
    monkeypatch.setenv("ORCH_RUN", runs.read(proj, parent)["run"])
    code, out, err = run("check", "start", a, "c1")
    assert code == 0, err
    assert "Careful" not in out


def test_check_start_says_nothing_when_nobody_works_the_related_ticket(proj, run, new_ticket):
    parent = new_ticket("Release 3")
    a = _sub(run, parent, "Build for the store")
    assert run("check", "add", parent, "Upload the build")[0] == 0
    assert run("check", "add", a, "Upload the build")[0] == 0
    code, out, _ = run("check", "start", a, "c1")
    assert code == 0 and "Careful" not in out


def test_the_start_prompt_names_related_tickets_a_helper_works_on(proj, run, new_ticket, child):
    parent = new_ticket("Release 3")
    a = _sub(run, parent, "Build for the store")
    b = _sub(run, parent, "Fix the login")
    assert run("check", "add", a, "Upload the build")[0] == 0
    assert run("check", "start", a, "c1")[0] == 0
    _live(proj, a, child().pid)
    text = runs.fresh_prompt(tickets.load(proj, b), [], proj)
    assert "Related tickets that a helper works on right now" in text
    assert "on c1 Upload the build" in text


def test_looking_after_other_work_holds_no_ticket(proj, run, new_ticket, outside, monkeypatch):
    """A session that only starts, sends to or makes tickets (a person's own Manager-like session, a sprint
    runner) never blocks the helpers it starts."""
    tid = new_ticket()
    assert holders.works_ticket(["check", "add", tid, "x"]) and holders.works_ticket(
        ["ticket", "summary", tid, "x"]
    )
    assert not holders.works_ticket(["run", "start", tid]) and not holders.works_ticket(
        ["ticket", "new", "x"]
    )
    assert not holders.works_ticket(["answer", tid, "q1", "Yes"])
    code, out, _ = run("ticket", "new", "Made by a session", "--json", "--by", "agent:copilot")
    assert code == 0
    _person(monkeypatch)
    assert holders.holder(proj, json.loads(out)["id"]) is None


def test_touch_and_forget_at_once_keep_every_other_note(proj, outside, monkeypatch):
    """ORCH-3978: forget holds the same lock as touch, so one session's note is never lost to another's
    forget of a different ticket, however their read and write interleave."""
    import threading

    gone = [f"t_gone{i:02d}" for i in range(6)]
    kept = [f"t_kept{i:02d}" for i in range(6)]
    holders._write(proj, {tid: {"by": "agent:old", "at": time.time()} for tid in gone})
    real = holders._read

    def slow(root):
        data = real(root)
        time.sleep(0.02)  # widen the read-modify-write window
        return data

    monkeypatch.setattr(holders, "_read", slow)
    holders.cli_mode(True)
    workers = [threading.Thread(target=holders.touch, args=(proj, tid, "agent:claude")) for tid in kept]
    workers += [threading.Thread(target=holders.forget, args=(proj, tid)) for tid in gone]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    notes = real(proj)
    assert sorted(notes) == sorted(kept)
    assert all(notes[tid]["by"] == "agent:claude" for tid in kept)


@pytest.mark.parametrize("text", ["{garbage", "[1, 2]", ""])
def test_a_garbage_holders_file_does_not_crash(proj, new_ticket, outside, monkeypatch, text):
    tid = new_ticket()
    path = holders._path(proj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert holders.holder(proj, tid) is None
    holders.forget(proj, tid)
    _note(proj, tid)
    _person(monkeypatch)
    assert holders.holder(proj, tid)["by"] == "agent:copilot"
