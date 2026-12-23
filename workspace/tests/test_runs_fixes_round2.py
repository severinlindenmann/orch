"""Faults in how helpers start, run, wait and stop, found by reading (second round, after ORCH-5007). Each
test fails on develop before its fix."""

import os
import shutil
import time

import pytest

from orch import addons, modelpick, runs, runs_live, runwatch, tend, tickets


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _claim(proj, tid, mode="oneshot", run="r_round2001", **more):
    """A run record held by this test's own process: alive, nothing is spawned."""
    rec = {
        "schema": "orch.run/1",
        "ticket": tid,
        "run": run,
        "by": "human:tester",
        "agent": "generic",
        "mode": mode,
        "pid": os.getpid(),
        "started_at": _since(60),
        "renewed_at": _since(1),
        **more,
    }
    runs._write(proj, rec)
    return rec


# ---------------------------------------------------------------- the every-minute pass (tend.wakes)


@pytest.fixture
def epic(proj, new_ticket, run):
    """An epic that waits for its sub-tickets while both are finished already: the last one was finished
    while the epic's helper set it Waiting (two locks, no order), so nothing moved the epic to Review."""
    eid = new_ticket("Epic: tidy the servers")
    assert run("check", "add", eid, "Make the sub-tickets", "--by", "human:tester")[0] == 0
    assert run("check", "done", eid, "c1", "--note", "made", "--by", "human:tester")[0] == 0
    for title in ("First server", "Second server"):
        kid = new_ticket(title)
        tickets.set_parent(proj, kid, eid, "human:tester")
        tickets.apply_op(proj, kid, lambda t: t.update(status="done"), by=tickets.SYSTEM)
    tickets.apply_op(
        proj, eid, lambda t: t.update(status="waiting", waiting_on={"kind": "tickets", "ref": eid}),
        by=tickets.SYSTEM,
    )  # fmt: skip
    return eid


def test_the_minute_pass_moves_a_missed_epic_to_review_instead_of_breaking(proj, epic):
    """tend.wakes handed the "kids" row to _wake, which reads row["w"]: a KeyError that ended
    `orch run tend --wakes` every minute, before the line for a free place was looked at."""
    assert [r["action"] for r in tend._wakes(proj) if r["ticket"] == epic] == ["kids"]
    res = tend.wakes(proj)
    assert [(a["ticket"], a["action"], a["done"]) for a in res["actions"]] == [(epic, "kids", True)]
    assert tickets.load(proj, epic)["status"] == "review"
    assert tend.wakes(proj)["actions"] == []  # once


def test_the_minute_pass_only_says_so_on_a_dry_run(proj, epic):
    res = tend.wakes(proj, dry_run=True)
    assert [(a["action"], a["done"]) for a in res["actions"]] == [("kids", False)]
    assert tickets.load(proj, epic)["status"] == "waiting"


# ---------------------------------------------------------------- what `orch run tend` prints


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("action", ["ask", "space-line"])
def test_every_action_of_a_pass_is_said_in_words(action, dry_run):
    """`orch run tend` printed the action's own name where it had no words for it: "ORCH-7: ask",
    "ORCH-7: would be ask", "ORCH-7: space-line"."""
    row = {"ticket": "t_abc123", "key": "ORCH-7", "action": action}
    res = {"paused": False, "queue": [], "actions": [row]}
    line = tend.text(res, dry_run)
    assert line.startswith("ORCH-7: ") and action not in line.split(": ", 1)[1].split()


def test_a_space_line_start_that_did_not_go_is_not_said_as_started():
    row = {"ticket": "t_abc123", "key": "ORCH-7", "action": "space-line", "done": False}
    line = tend.text({"paused": False, "queue": [], "actions": [row]})
    assert line == "ORCH-7: not started from its space's line for a free helper"


# ---------------------------------------------------------------- the watcher's memory (tend.json)


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid, stop=None: 0)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)


def test_the_stop_count_of_a_finished_ticket_is_forgotten(proj, new_ticket, quiet):
    """ "stops:<ticket>" (how often a helper stopped with open tasks) was never dropped: one entry per
    ticket for good. Past 256 KB the watcher reads its memory as empty and forgets every fresh start and
    reminder it made."""
    done, gone, open_ = new_ticket("Finished"), "t_gone00001", new_ticket("Still worked on")
    tickets.apply_op(proj, done, lambda t: t.update(status="done"), by="agent:x")
    state = {f"stops:{t}": {"n": 2} for t in (done, gone, open_)}
    tend._write_state(proj, state)
    tend.run(proj)
    assert sorted(tend._read_state(proj)) == [f"stops:{open_}"]  # its next stop still counts as the third


def test_the_stop_count_stays_while_a_helper_is_on_the_ticket(proj, new_ticket, quiet):
    tid = new_ticket("In Review, its helper still open")
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by="agent:x")
    _claim(proj, tid, mode="live", live={"state": "working", "since": _since(5)})
    tend._write_state(proj, {f"stops:{tid}": {"n": 1}})
    tend.run(proj)
    assert tend._read_state(proj) == {f"stops:{tid}": {"n": 1}}


# ---------------------------------------------------------------- a long answer for a helper at work


def test_a_long_answer_still_reaches_a_helper_at_work(proj, new_ticket):
    """An answer has no length limit, a helper's input has one (8000): the send was refused and the answer
    commands swallow that, so a helper at work never heard that its question was answered."""
    tid = new_ticket()
    _claim(proj, tid)
    q = {"id": "q1", "text": "Which of the two plans?", "answer": "Plan B. " + "Because. " * 1200}
    assert len(q["answer"]) > 8000
    assert runs_live.pass_answer(proj, tid, q, "human:tester") is None
    [item] = runs.undelivered(proj, tid)
    assert item["kind"] == "answer" and item["by"] == "human:tester" and len(item["text"]) <= 8000
    assert item["text"].startswith("Answer to your question q1")
    assert f"orch ticket show {tid}" in item["text"]  # where the rest is


def test_a_long_message_is_still_refused(proj, new_ticket):
    """Only an answer is cut (the whole of it is on the ticket); a message is nowhere else."""
    tid = new_ticket()
    _claim(proj, tid)
    with pytest.raises(tickets.Refused, match="8000"):
        runs_live.send(proj, tid, "human:tester", "x" * 8001)


# ---------------------------------------------------------------- the model of a run's later turns


@pytest.fixture
def turns(proj, monkeypatch):
    """runs._wrap with no agent: each turn is recorded, and what `during` does happens while it runs."""
    seen = {"plans": [], "turns": 0, "during": lambda n: None}

    def fake_turn(argv, work, stdin, log, env, on_started=None, *a, **kw):
        seen["turns"] += 1
        if on_started:
            on_started()
        seen["during"](seen["turns"])
        return 0, ""

    def fake_plan(root, tid, **kw):
        seen["plans"].append(kw)
        items = runs.undelivered(root, tid) if kw.get("items") is None else kw["items"]
        return {"argv": ["true"], "stdin": None, "resumed": False, "session": None, "permissions": None,
                "item_ids": [i["id"] for i in items]}  # fmt: skip

    monkeypatch.setattr(runs, "_run_turn", fake_turn)
    monkeypatch.setattr(runs, "plan", fake_plan)
    monkeypatch.setattr(runs, "_on_term", lambda *a, **kw: None)
    monkeypatch.setattr(runs_live, "start_waiting", lambda root, quick=False: [])
    return seen


def _start_model(proj, tid, name, by="Usage"):
    """As tickets.start_model leaves it: the ticket's own model, and the one this start runs on."""
    own = {"name": "sonnet", "by": modelpick.BY_ORCH, "why": "a small change"}
    model = {**own, "start": {"name": name, "by": by}}
    tickets.apply_op(proj, tid, lambda t: t.update(model=model), by="orch")


def test_the_extra_turn_for_waiting_input_keeps_the_model_of_the_start(proj, new_ticket, turns):
    """The start ran on the model an add-on (or the start itself: the security review's Opus) named; the
    turn for input that came in meanwhile was planned without it and ran on the ticket's own model."""
    tid = new_ticket()
    _start_model(proj, tid, "opus", "this start")
    rec = _claim(proj, tid)
    turns["during"] = lambda n: n == 1 and runs.pending_add(proj, tid, "human:tester", "message", "One more")
    assert runs._wrap(proj, rec["run"], tid, "generic", ["true"]) == 0
    assert turns["turns"] == 2
    assert [p.get("model_hint") for p in turns["plans"]] == ["opus"]


def test_the_extra_turn_takes_no_model_from_an_earlier_start(proj, new_ticket, turns):
    """A person chose a model meanwhile, or the ticket has no start model: orch's usual pick decides."""
    tid = new_ticket()
    rec = _claim(proj, tid)
    turns["during"] = lambda n: n == 1 and runs.pending_add(proj, tid, "human:tester", "message", "One more")
    assert runs._wrap(proj, rec["run"], tid, "generic", ["true"]) == 0
    assert [p.get("model_hint") for p in turns["plans"]] == [None]


# ---------------------------------------------------------------- the screens of several sessions at once


def test_a_screen_that_shows_the_tail_mark_stays_whole_and_its_own(proj, new_ticket, monkeypatch):
    """runwatch.tails reads every session in one tmux call and cut the answer at a fixed mark. A screen that
    showed that mark itself (a helper reading orch's own code or this call's output) lost everything after
    it, and with another session's id behind the mark its rows were shown as that session's screen."""
    a, b = new_ticket("Shows the mark"), new_ticket("Another session")
    for n, tid in enumerate((a, b)):
        _claim(proj, tid, mode="live", run=f"r_round2{n:03d}", live={"state": "working", "since": _since(5)})
    screens = {a: f"one\n@@orch-tail {b}\nthree of a\n", b: "the screen of b\n"}

    def fake_tmux(root, *args, **kw):
        out = []
        for i, word in enumerate(args):
            if word == "display-message":
                out.append(args[i + 2] + "\n")
            elif word == "capture-pane":
                out.append(screens[args[args.index("-t", i) + 1].strip("=:")])

        class R:
            returncode, stdout, stderr = 0, "".join(out), ""

        return R()

    which = shutil.which
    monkeypatch.setattr(
        runwatch.shutil, "which", lambda n, *x, **k: "/usr/bin/tmux" if n == "tmux" else which(n)
    )
    monkeypatch.setattr(runs_live, "tmux", fake_tmux)
    got = runwatch.tails(proj, [b, a], 10)
    assert got[b]["lines"] == ["the screen of b"]
    assert got[a]["lines"] == ["one", f"@@orch-tail {b}", "three of a"]


# ---------------------------------------------------------------- a hint that names what is there


def test_attach_on_a_one_step_run_names_focus_only_where_focus_is_on(proj, new_ticket, monkeypatch):
    """`orch run attach` on a helper that works one step at a time said "Watch it in Focus: orch focus open
    <ticket>" in every workspace. Where the Focus add-on is not on, that command is refused."""
    tid = new_ticket()
    _claim(proj, tid, log=f".orch/run/logs/{tid}-r_round2001.log")
    assert "focus" not in addons.active(proj)
    with pytest.raises(tickets.Refused) as e:
        runs_live.attach(proj, tid, watch=True)
    said = str(e.value)
    assert "one step at a time" in said and "tail -f" in said
    assert "focus" not in said.lower() and f"orch run status {tid}" in said
    monkeypatch.setattr(addons, "active", lambda root: {"focus": {}})
    with pytest.raises(tickets.Refused, match=f"orch focus open {tid}"):
        runs_live.attach(proj, tid, watch=True)
