"""ORCH-4225: the lead helper of a space. One hidden lead ticket per space, `orch space lead start|stop`,
report lines from the space's tickets in the lead's chat (queued while it is stopped), report cards whose
answers are the ticket's own question, and the first plan the lead proposes (keep / drop). Hidden on every
surface: test_spacelead_hidden.py."""

import json
import threading
from pathlib import Path

import jsonschema
import pytest
from fakes import helper_on

from orch import history, modelpick, runs, runs_live, sessions, spacelead, spaces, tickets
from orch.errors import Refused

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
BY = ("--by", "human:tester")
H = "human:tester"


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def space_ok():
    schema = json.loads((CONTRACTS / "space.schema.json").read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())

    def _v(doc):
        errs = [f"{list(e.path)}: {e.message}" for e in v.iter_errors(doc)]
        assert not errs, errs
        assert not spaces.problems(doc)

    return _v


@pytest.fixture
def fake_start(monkeypatch):
    started = []

    def start(root, tid, by, fresh=False, mode=None, **kw):
        started.append((tid, mode, kw.get("agent")))
        return {"run": "r_x", "notes": []}

    monkeypatch.setattr(runs, "start", start)
    helper_on(monkeypatch, lambda root, tid: tid in [s[0] for s in started])
    stopped = []

    def stop(root, tid, hold=False):
        stopped.append((tid, hold))
        started[:] = [s for s in started if s[0] != tid]
        return True

    monkeypatch.setattr(runs_live, "stop", stop)
    return {"started": started, "stopped": stopped}


@pytest.fixture
def space(proj):
    return spaces.create(proj, "World Trip", H, goal="Route and visas")


def in_space(run, sp, title="Book flights"):
    return ok(run, "ticket", "new", title, "--space", sp["id"])["id"]


def lead_lines(proj, sid):
    lead = spacelead.lead_id(proj, sid)
    return [h for h in history.lines(proj, tickets.load(proj, lead)) if isinstance(h.get("report"), dict)]


# ---- the hidden lead ticket ----------------------------------------------------------------------------


def test_one_hidden_lead_ticket_per_space_made_once(proj, space, validate):
    other = spaces.create(proj, "Thesis", H)
    tid = spacelead.ensure(proj, space["id"], H)
    assert spacelead.ensure(proj, space["id"], H) == tid
    assert spacelead.ensure(proj, other["id"], H) != tid
    t = tickets.load(proj, tid)
    validate(t)
    assert t["session"] == "space" and t["space"] == space["id"] and not t.get("key")
    assert tickets.is_hidden(t) and tickets.is_session(proj, tid) and spacelead.is_lead(t)
    assert tid not in {x["id"] for x in tickets.list_all(proj)}
    assert tid not in {x["id"] for x in spaces.tickets_of(proj, space["id"])}  # never a row of its space
    ignore = (proj / ".orch" / ".gitignore").read_text(encoding="utf-8")
    assert f"tickets/{tid}.json" in ignore  # this computer's own conversation


def test_two_first_calls_at_once_make_one_lead(proj, space):
    got: list[str] = []
    ts = [
        threading.Thread(target=lambda: got.append(spacelead.ensure(proj, space["id"], H))) for _ in range(4)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(set(got)) == 1


@pytest.mark.parametrize("status", ["done", "review", "dropped", "open"])
def test_the_lead_ticket_is_never_finished_or_moved(proj, space, status):
    tid = spacelead.ensure(proj, space["id"], H)
    with pytest.raises(Refused, match="session without a ticket is not a ticket"):
        tickets.set_status(proj, tid, status, H)


def test_the_lead_never_joins_a_space_or_a_session_command(proj, space, run):
    tid = spacelead.ensure(proj, space["id"], H)
    with pytest.raises(Refused, match="not a ticket that can be in a space"):
        spaces.add(proj, space["id"], [tid], H)
    with pytest.raises(Refused, match="lead helper of a space"):
        sessions.find(proj, tid)


def test_the_lead_starts_on_sonnet():
    assert (
        modelpick.pick({"session": "space", "title": "Lead of X", "note": "security design"})[0] == "sonnet"
    )


# ---- start and stop ------------------------------------------------------------------------------------


def test_lead_start_and_stop_keep_one_lasting_session(proj, space, run, fake_start):
    res = ok(run, "space", "lead", "start", "World Trip")
    tid = res["lead"]["id"]
    assert res["started"] and res["lead"]["running"]
    assert fake_start["started"] == [(tid, "live", None)]
    again = ok(run, "space", "lead", "start", space["id"])
    assert not again["started"] and again["lead"]["id"] == tid and len(fake_start["started"]) == 1
    assert ok(run, "space", "show", "World Trip")["lead"]["running"]
    stop = ok(run, "space", "lead", "stop", "World Trip")
    assert stop["stopped"] and fake_start["stopped"] == [(tid, True)]  # a person's stop holds input
    assert not ok(run, "space", "lead", "show", "World Trip")["lead"]["running"]
    assert not ok(run, "space", "lead", "stop", "World Trip")["stopped"]
    # the next start is the same hidden ticket, so the same conversation goes on
    assert ok(run, "space", "lead", "start", "World Trip")["lead"]["id"] == tid


def test_a_finished_space_has_no_lead(proj, space, fake_start):
    spaces.finish(proj, space["id"], H)
    with pytest.raises(Refused, match="is finished"):
        spacelead.start(proj, space["id"], H)
    assert not fake_start["started"]


def test_lead_start_takes_the_persons_model(proj, space, fake_start):
    res = spacelead.start(proj, space["id"], H, model="opus")
    assert tickets.next_model(tickets.load(proj, res["lead"]["id"])) == "opus"


def test_model_and_agent_go_with_start_only(proj, space, run):
    code, _, err = run("space", "lead", "stop", "World Trip", "--model", "opus", *BY)
    assert code == 2 and "go with orch space lead start" in err


def test_the_lead_gets_its_own_start_text(proj, space, run):
    tid = spacelead.ensure(proj, space["id"], H)
    text = spacelead.prompt(proj, tickets.load(proj, tid))
    assert 'lead helper of the space "World Trip"' in text and "Route and visas" in text
    assert "never add tasks to it" in text and "Report from your space" in text
    assert "--propose" in text  # empty space: propose a first plan
    in_space(run, space)
    assert "--propose" not in spacelead.prompt(proj, tickets.load(proj, tid))


# ---- report-back ---------------------------------------------------------------------------------------


def test_a_question_on_a_space_ticket_reports_to_the_stopped_lead(proj, space, run, fake_start):
    tid = in_space(run, space)
    ok(
        run,
        "ask",
        tid,
        "Which airline?",
        "--option",
        "Swiss",
        "--option",
        "Edelweiss",
        "--recommend",
        "Swiss",
    )
    lines = lead_lines(proj, space["id"])
    assert len(lines) == 1
    r = lines[0]["report"]
    assert r == {"id": f"asked:{tid}:q1", "event": "asked", "ticket": tid, "question": "q1"}
    assert "asks: Which airline?" in lines[0]["text"] and lines[0]["by"] == "orch"
    lead = spacelead.lead_id(proj, space["id"])
    waiting = [i for i in runs.undelivered(proj, lead) if i["kind"] == "event"]
    assert len(waiting) == 1 and "Which airline?" in waiting[0]["text"]  # queued for its next start
    assert not fake_start["started"]  # a report never starts the lead
    assert spacelead.state(proj, space)["waiting"] == 1


def test_a_finished_space_ticket_reports_once(proj, space, run, new_ticket):
    tid = in_space(run, space)
    ok(run, "check", "add", tid, "Do it")
    ok(run, "check", "done", tid, "c1", "--note", "did it")
    ok(run, "ticket", "status", tid, "done")
    ok(run, "ticket", "status", tid, "done")  # already finished: nothing new
    lines = lead_lines(proj, space["id"])
    assert [h["report"]["event"] for h in lines] == ["finished"]
    assert "is finished and in" in lines[0]["text"] and "1 of 1 steps done" in lines[0]["text"]
    outside = new_ticket("Not in a space")
    ok(run, "ask", outside, "Anything?", "--option", "Yes", "--option", "No")
    assert len(lead_lines(proj, space["id"])) == 1


def test_the_same_question_twice_is_reported_once(proj, space, run):
    tid = in_space(run, space)
    for _ in range(2):
        ok(run, "ask", tid, "Which airline?", "--option", "Swiss", "--option", "Edelweiss")
    assert len(lead_lines(proj, space["id"])) == 1
    t = tickets.load(proj, tid)
    spacelead.report(proj, t, "asked", qid="q1")  # a hook called twice
    assert len(lead_lines(proj, space["id"])) == 1


def test_no_report_from_the_lead_itself_or_a_finished_space(proj, space, run, monkeypatch):
    tid = in_space(run, space)
    lead = spacelead.ensure(proj, space["id"], H)
    monkeypatch.setenv("ORCH_TICKET", lead)
    tickets.ask(proj, tid, "Shall I?", ["Yes", "No"], None, "agent:claude")
    assert not lead_lines(proj, space["id"])
    monkeypatch.delenv("ORCH_TICKET")
    sp = spaces.load(proj, space["id"])  # finished while the ticket is open (set by hand: finish refuses)
    sp["finished_at"] = tickets.now()
    spaces._write(proj, sp)
    tickets.ask(proj, tid, "And now?", ["Yes", "No"], None, "agent:claude")
    assert not lead_lines(proj, space["id"])


def test_a_running_lead_gets_the_report_now(proj, space, run, monkeypatch):
    sent = []
    monkeypatch.setattr(
        runs_live, "send", lambda root, tid, by, text, kind="message": sent.append((tid, kind))
    )
    tid = in_space(run, space)
    ok(run, "ask", tid, "Which airline?", "--option", "Swiss", "--option", "Edelweiss")
    assert sent == [(spacelead.lead_id(proj, space["id"]), "event")]


def test_a_failing_report_never_fails_the_question(proj, space, run, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("lead broken")

    monkeypatch.setattr(spacelead, "report", boom)
    tid = in_space(run, space)
    ok(run, "ask", tid, "Which airline?", "--option", "Swiss", "--option", "Edelweiss")
    assert tickets.load(proj, tid)["questions"][0]["id"] == "q1"


# ---- report cards answer the ticket's own question -----------------------------------------------------


def test_a_report_card_answers_the_tickets_own_question(proj, space, run):
    tid = in_space(run, space)
    ok(
        run,
        "ask",
        tid,
        "Which airline?",
        "--option",
        "Swiss",
        "--option",
        "Edelweiss",
        "--recommend",
        "Swiss",
    )
    card = ok(run, "space", "reports", "World Trip")["cards"][0]
    assert card["ticket"]["id"] == tid and card["ticket"]["status"] == "waiting"
    q = card["question"]
    assert q == {
        "id": "q1",
        "text": "Which airline?",
        "options": ["Swiss", "Edelweiss"],
        "recommended": "Swiss",
        "answered": False,
        "answer": None,
        "said": None,
    }
    # the card's button is the ticket's normal answer: the same operation as on Review
    tickets.answer(proj, card["ticket"]["id"], q["id"], "Swiss", H, "dashboard")
    after = ok(run, "space", "reports", "World Trip")["cards"][0]["question"]
    assert after["answered"] and after["answer"] == "Swiss"
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "Swiss"
    lead = tickets.load(proj, spacelead.lead_id(proj, space["id"]))
    assert lead["questions"] == []  # never a second record on the lead


def test_reports_text_names_the_answer_command(proj, space, run):
    tid = in_space(run, space)
    ok(run, "ask", tid, "Which airline?", "--option", "Swiss", "--option", "Edelweiss")
    code, out, _ = run("space", "reports", "World Trip", *BY)
    key = tickets.load(proj, tid).get("key") or tid
    assert code == 0 and f'orch answer {key} q1 "<answer>"' in out
    code, out, _ = run("space", "lead", "show", "World Trip")
    assert "1 report waits for its next start" in out


def test_reports_show_the_words_typed_with_an_answer(proj, space, run, monkeypatch, person_grant):
    """ORCH-6526: typed words can overrule the pick, so the lead's report list says both."""
    monkeypatch.setattr(runs_live, "pass_answer", lambda *a, **k: None)
    tid = in_space(run, space)
    ok(run, "ask", tid, "Which airline?", "--option", "Swiss", "--option", "Edelweiss")
    person_grant(proj)
    words = json.dumps({"text": "skip the flight\nand take the train"})
    code, out, err = run(
        "review", "answer", tid, "q1", "--verdict", "ok", "--picked", "Swiss", "--note", words, "--by", H
    )
    assert code == 0, out + err
    told = "Swiss (in their words: skip the flight and take the train)"
    q = ok(run, "space", "reports", "World Trip")["cards"][0]["question"]
    assert q["answer"] == "Swiss" and q["said"] == told
    code, out, _ = run("space", "reports", "World Trip", *BY)
    assert code == 0 and f"(answered: {told})" in out


def test_no_reports_yet(proj, space, run):
    res = ok(run, "space", "reports", "World Trip")
    assert res["cards"] == [] and res["lead"]["id"] is None


# ---- the first plan ------------------------------------------------------------------------------------


def test_proposed_first_plan_is_kept_or_dropped(proj, space, run, space_ok):
    ok(run, "space", "todo", "World Trip", "Pick countries", "--stage", "now", "--propose")
    ok(run, "space", "todo", "World Trip", "Visa check", "--propose")
    ok(run, "space", "todo", "World Trip", "Buy a backpack", "--propose")
    v = ok(run, "space", "show", "World Trip")
    assert v["counts"]["proposed"] == 3
    assert [r["proposed"] for r in v["rows"]] == [True, True, True]
    space_ok(json.loads((proj / ".orch" / "spaces" / f"{space['id']}.json").read_text(encoding="utf-8")))
    assert ok(run, "space", "keep", "World Trip", "d1")["keep"] == ["d1"]
    assert ok(run, "space", "drop", "World Trip", "d3")["drop"] == ["d3"]
    assert ok(run, "space", "keep", "World Trip")["keep"] == ["d2"]  # none named: all proposed
    sp = spaces.load(proj, space["id"])
    space_ok(sp)
    assert [(d["id"], "proposed" in d) for d in sp["todos"]] == [("d1", False), ("d2", False)]
    assert "d3" not in sp["order"]
    code, _, err = run("space", "keep", "World Trip", *BY)
    assert code == 2 and "no proposed to-dos" in err
    code, _, err = run("space", "drop", "World Trip", "d1", *BY)
    assert code == 2 and "not proposed" in err
    code, _, err = run("space", "todo", "World Trip", "--item", "d1", "--stage", "later", "--propose", *BY)
    assert code == 2 and "Only a new to-do is proposed" in err


def test_a_dropped_proposal_takes_its_files(proj, space, run, tmp_path):
    f = tmp_path / "route.txt"
    f.write_text("Zurich - Tokyo", encoding="utf-8")
    ok(run, "space", "todo", "World Trip", "Route", "--file", str(f), "--propose")
    folder = spaces.files_dir(proj, space["id"])
    assert any(folder.iterdir())
    ok(run, "space", "drop", "World Trip")
    assert not any(folder.iterdir())


def test_a_proposed_flag_that_is_not_true_is_damage(proj, space):
    sp = spaces.load(proj, space["id"])
    sp["todos"].append({"id": "d1", "text": "x", "stage": "now", "done": False, "proposed": False})
    assert any("proposed" in p for p in spaces.problems(sp))


def test_a_fresh_lead_run_starts_with_the_leads_own_text(proj, space):
    tid = spacelead.ensure(proj, space["id"], H)
    p = runs.plan(proj, tid, agent="claude", mode="oneshot")["prompt"]
    assert 'lead helper of the space "World Trip"' in p and "--propose" in p


@pytest.mark.parametrize("status", ["review", "done"])
def test_a_ticket_finished_with_patch_reports_once(proj, space, run, status):
    """ORCH-5449: orch ticket patch (and the Board) moved it without telling the lead."""
    tid = in_space(run, space)
    for _ in range(2):  # the second time it is finished already: nothing new
        rev = tickets.load(proj, tid)["revision"]
        ok(run, "ticket", "patch", tid, "--if-revision", str(rev), json.dumps({"status": status}))
    assert [h["report"]["event"] for h in lead_lines(proj, space["id"])] == ["finished"]
