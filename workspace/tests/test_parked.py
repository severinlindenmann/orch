"""ORCH-2431: a parked ticket (in Backlog, or waiting on a time, a ticket or something outside) gives no row
in `orch needs`, on Review or in the Needs you number; it comes back when the wait ends, a person brings it
back or it moves to To do; `orch needs --parked` lists what is parked, with the reason."""

import json

import pytest

from orch import counts, history, parked, review, stuck, tickets

NOW = "2026-11-28T12:00:00Z"


def _t(tid, status="waiting", on=None, **kw):
    return {"id": tid, "status": status, "waiting_on": on, "questions": [], **kw}


def _new(run, title):
    return json.loads(run("ticket", "new", title, "--json")[1])["id"]


def _needs(run):
    code, out, err = run("needs", "--json")
    assert code == 0, err
    return json.loads(out)


def _number(proj, run):
    """THE number, the same from `orch counts` and from the rows a page draws (`orch needs`)."""
    n = json.loads(run("counts", "--json")[1])["needs_you"]["count"]
    shown = history.shown_json(proj, tickets.list_all(proj))
    assert n == counts.needs_you(shown, stopped=_needs(run))["count"]
    return n


def test_what_parks_a_ticket_and_what_does_not():
    assert parked.why(_t("t_backlg", "open"), NOW) == {"kind": "backlog"}
    w = {"kind": "time", "until": "2026-12-01T09:00:00Z", "ref": "the price list"}
    assert parked.why(_t("t_timeaa", on=w), NOW) == w
    assert parked.why(_t("t_extern", on={"kind": "external", "ref": "my own test"}), NOW) == {
        "kind": "external",
        "ref": "my own test",
    }
    assert parked.why(_t("t_ticket", on={"kind": "ticket", "ref": "DM-2"}), NOW)["kind"] == "ticket"
    # the wait ended: the time has come, or the ticket it waited on is finished
    assert parked.why(_t("t_pastaa", on={"kind": "time", "until": "2026-11-28T08:00:00Z"}), NOW) is None
    late = {"kind": "external", "ref": "Acme IT", "until": "2020-01-01T00:00:00Z"}
    assert parked.why(_t("t_pastex", on=late), NOW) is None
    other = parked.lookup([{"id": "t_otherr", "key": "DM-2", "status": "done"}])
    assert parked.why(_t("t_ticket", on={"kind": "ticket", "ref": "dm-2"}), NOW, other) is None
    # never parked: a question (that is the row), a failed start, a pull request, any other status
    assert parked.why(_t("t_questn", on={"kind": "question", "ref": "q1"}), NOW) is None
    assert parked.why(_t("t_startt", on={"kind": "external", "ref": "x", "start": True}), NOW) is None
    assert parked.why(_t("t_pullrq", on={"kind": "pr", "ref": "https://github.com/a/b/pull/1"})) is None
    for status in ("ready", "active", "review", "done", "dropped"):
        assert parked.why(_t("t_status", status), NOW) is None
    assert parked.why(_t("t_genera", "open", general=True), NOW) is None


def test_the_reason_is_plain_words():
    assert parked.reason({"kind": "backlog"}) == "In Backlog"
    assert parked.reason({"kind": "external", "ref": "my own test"}) == "Until you bring it back: my own test"
    assert parked.reason({"kind": "ticket", "ref": "DM-2"}) == "Until DM-2 is finished"
    assert parked.reason({"kind": "external", "ref": "Not now"}) == "Until you bring it back"
    assert ": " not in parked.reason({"kind": "time", "until": "2999-01-01T09:00:00Z", "ref": "Not now"})[9:]
    assert parked.reason({"kind": "time", "until": "2999-01-01T09:00:00Z"}).startswith("Until ")


def test_a_parked_ticket_is_not_in_the_needs_you_number():
    q = [{"id": "q1", "answer": None}]
    ts = [
        _t("t_backlg", "open", questions=q),
        _t("t_extern", on={"kind": "external", "ref": "x"}, questions=q),
        _t("t_future", on={"kind": "time", "until": "2999-01-01T00:00:00Z", "ref": "Not now"}, questions=q),
        _t("t_onotha", on={"kind": "ticket", "ref": "t_extern"}, questions=q),
        _t("t_asking", on={"kind": "question", "ref": "q1"}, questions=q),
        _t("t_pastaa", on={"kind": "time", "until": "2020-01-01T00:00:00Z"}, questions=q),
        _t("t_doneaa", "done"),
        _t("t_ondone", on={"kind": "ticket", "ref": "t_doneaa"}, questions=q),
        _t("t_halted", "ready"),
    ]
    stopped = [
        {"id": "core:failing:t_extern", "source": "core", "kind": "helper:failing", "ticket": "t_extern"},
        {"id": "core:failing:t_asking", "source": "core", "kind": "helper:failing", "ticket": "t_asking"},
        {"id": "core:failing:t_halted", "source": "core", "kind": "helper:failing", "ticket": "t_halted"},
        {"id": "core:idle:t_halted", "source": "core", "kind": "helper:idle", "ticket": "t_halted"},
    ]
    n = counts.needs_you(ts, stopped=stopped)
    # one row per ticket: t_asking's question is its row, t_halted counts once
    assert n["tickets"] == ["t_asking", "t_pastaa", "t_ondone", "t_halted"]
    assert (n["count"], n["questions"], n["stopped"]) == (4, 3, 1)
    # a parked ticket is in progress (or not started) until it comes back, never lost from the lists
    s = counts.summary(ts)
    assert "t_backlg" in s["not_started"] and {"t_extern", "t_future", "t_onotha"} <= set(s["in_progress"])


def test_a_parked_ticket_gives_no_stuck_row(proj, run):
    assert run("init")[0] == 0
    failing = {"type": "command", "exit": 1, "at": "2026-11-28T10:00:00Z"}
    step = {"id": "c1", "text": "Wait for the release", "evidence": [failing] * stuck.FAILED_RUNS}
    ts = [
        _t("t_failaa", "ready", checklist=[step]),
        _t("t_parked", on={"kind": "external", "ref": "x"}, checklist=[step]),
        _t("t_backlg", "open", checklist=[step]),
    ]
    assert [r["ticket"] for r in stuck.rows(proj, ts)] == ["t_failaa"]
    assert [r["ticket"] for r in stuck.stuck_rows(proj, ts)] == ["t_failaa"]


def test_one_row_per_ticket_at_most(proj, run):
    """A step that keeps failing on a ticket whose wake time has passed: one row, not two (ORCH-1205)."""
    assert run("init")[0] == 0
    tid = _new(run, "Wait for the release")
    assert run("check", "add", tid, "Wait until it is released")[0] == 0
    for _ in range(stuck.FAILED_RUNS):
        assert run("check", "record", tid, "c1", "--cmd", "make", "--exit", "1")[0] == 0
    assert run("ticket", "wait", tid, "--until", "2999-01-01T00:00:00Z")[0] == 0
    assert _needs(run) == []  # parked until then
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["waiting_on"]["until"] = "2020-01-01T00:00:00Z"
    p.write_text(json.dumps(t), encoding="utf-8")
    assert [r["kind"] for r in _needs(run)] == ["helper:failing"]
    assert _number(proj, run) == 1
    # its own question is the row once it asks
    assert run("ask", tid, "Go on?", "--option", "Yes", "--option", "No")[0] == 0
    t = json.loads(p.read_text(encoding="utf-8"))
    t["waiting_on"] = {"kind": "time", "until": "2020-01-01T00:00:00Z"}
    p.write_text(json.dumps(t), encoding="utf-8")
    assert [r["kind"] for r in _needs(run)] == ["question"]
    assert _number(proj, run) == 1


def test_parking_takes_the_question_off_and_bringing_back_returns_it(proj, run):
    """Needs, the Needs you number and the Review cards, for both ways to park and both ways back."""
    assert run("init")[0] == 0
    tid = _new(run, "Try it on my notebook")
    assert run("ask", tid, "Did it work?", "--option", "Yes", "--option", "No")[0] == 0
    assert [r["id"] for r in _needs(run)] == [f"core:q:{tid}:q1"]
    assert _number(proj, run) == 1 and len(review.stack(proj)) == 1

    # "until I bring it back"
    assert run("ticket", "wait", tid, "--on", "external:my own test on the notebook")[0] == 0
    assert _needs(run) == [] and _number(proj, run) == 0 and review.stack(proj) == []
    code, out, _ = run("needs")
    assert out.startswith("Nothing needs you.") and "1 parked, not listed here: orch needs --parked" in out
    (row,) = json.loads(run("needs", "--parked", "--json")[1])
    assert (row["ticket"], row["kind"], row["questions"]) == (tid, "external", 1)
    assert row["reason"] == "Until you bring it back: my own test on the notebook"
    key = tickets.load(proj, tid).get("key") or tid
    assert row["cli"] == f"orch ticket wait {key} --clear"
    text = run("needs", "--parked")[1]
    assert text.startswith("Parked (1)") and "(1 open question)" in text and row["cli"] in text

    # brought back: the question is the row again, and the ticket waits on it as before
    assert run("ticket", "wait", tid, "--clear")[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q1"})
    assert [r["id"] for r in _needs(run)] == [f"core:q:{tid}:q1"]
    assert _number(proj, run) == 1 and len(review.stack(proj)) == 1
    assert run("needs", "--parked")[1].startswith("Nothing is parked.")

    # Later until a date: off while the date is ahead, back once it has passed
    assert run("ticket", "wait", tid, "--until", "2999-01-01T00:00:00Z")[0] == 0
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["waiting_on"]["ref"] = "Not now"  # as Later on the card writes it
    p.write_text(json.dumps(t), encoding="utf-8")
    assert _needs(run) == [] and _number(proj, run) == 0 and review.stack(proj) == []
    t["waiting_on"]["until"] = "2020-01-01T00:00:00Z"
    p.write_text(json.dumps(t), encoding="utf-8")
    assert f"core:q:{tid}:q1" in [r["id"] for r in _needs(run)]
    assert _number(proj, run) == 1 and len(review.stack(proj)) == 1


@pytest.mark.parametrize("also", [(), ("--also",)])
@pytest.mark.parametrize("ask_first", [True, False])
@pytest.mark.parametrize("how", [("--on", "external:the other side"), ("--until", "2999-01-01T00:00:00Z")])
def test_a_helpers_wait_never_hides_its_open_question(proj, run, monkeypatch, how, ask_first, also):
    """ORCH-6250: ask then wait took the question off `orch needs`; wait then ask kept it."""
    assert run("init")[0] == 0
    tid = _new(run, "Ask and wait")
    monkeypatch.setenv("CLAUDECODE", "1")  # a helper, not the person
    ask = ("ask", tid, "Which one?", "--option", "A", "--option", "B")
    wait = ("wait", tid, *how, *also)
    for cmd in (ask, wait) if ask_first else (wait, ask):
        code, out, err = run(*cmd)
        assert code == 0, err
    if ask_first:
        assert "q1 is still open and stays on the person's list" in out
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q1"})
    assert len(t["waits"]) == 1
    assert [r["id"] for r in _needs(run)] == [f"core:q:{tid}:q1"]

    monkeypatch.delenv("CLAUDECODE")  # the person answers: the wait counts again
    assert run("answer", tid, "q1", "A")[0] == 0
    t = tickets.load(proj, tid)
    assert len(t["waits"]) == 1 and t["status"] != "waiting"


def test_a_backlog_ticket_shows_nothing_until_it_moves_to_todo(proj, run):
    assert run("init")[0] == 0
    tid = _new(run, "Later idea")
    assert run("ask", tid, "Which colour?", "--option", "red", "--option", "blue")[0] == 0
    assert run("ticket", "status", tid, "open")[0] == 0  # back to Backlog, its question still open
    assert tickets.load(proj, tid)["status"] == "open"
    assert _needs(run) == [] and _number(proj, run) == 0 and review.stack(proj) == []
    (row,) = json.loads(run("needs", "--parked", "--json")[1])
    assert (row["ticket"], row["reason"], row["questions"]) == (tid, "In Backlog", 1)
    assert row["cli"].startswith("orch ticket status ") and row["cli"].endswith(" ready")
    # a Backlog ticket that holds nothing back is not in the parked list: Backlog itself lists it
    _new(run, "Plain backlog ticket")
    assert len(json.loads(run("needs", "--parked", "--json")[1])) == 1

    assert run("ticket", "status", tid, "ready")[0] == 0  # To do
    assert [r["id"] for r in _needs(run)] == [f"core:q:{tid}:q1"]
    assert _number(proj, run) == 1 and len(review.stack(proj)) == 1


def test_a_wait_on_a_ticket_ends_when_that_ticket_is_finished(proj, run):
    assert run("init")[0] == 0
    first, then = _new(run, "First"), _new(run, "Then")
    assert run("ask", then, "Go on?", "--option", "Yes", "--option", "No")[0] == 0
    assert run("ticket", "wait", then, "--on", f"ticket:{first}")[0] == 0
    assert _needs(run) == [] and review.stack(proj) == []
    tickets.set_status(proj, first, "review", "agent:claude")
    assert f"core:q:{then}:q1" in [r["id"] for r in _needs(run)]
    assert then in [c["ticket"] for c in review.stack(proj)]


def _waits_on_a_failing_step(run, other_status):
    """A ticket with a step that keeps failing, waiting on another ticket in `other_status`: its id."""
    other, tid = _new(run, "Ship the release"), _new(run, "Announce the release")
    assert run("check", "add", tid, "Post the announcement")[0] == 0
    for _ in range(stuck.FAILED_RUNS):
        assert run("check", "record", tid, "c1", "--cmd", "make", "--exit", "1")[0] == 0
    assert run("ticket", "wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert run("ticket", "status", other, other_status, "--by", "human:tester")[0] == 0
    return tid


def test_a_wait_on_a_finished_ticket_ended_though_that_ticket_is_not_in_the_list(proj, run):
    """ORCH-5657: `orch needs` passes only the tickets that may need a person (never a done one): the
    finished ticket is looked up in the ticket index, so the row of work that stopped is back."""
    assert run("init")[0] == 0
    tid = _waits_on_a_failing_step(run, "done")
    only = [tickets.load(proj, tid)]  # the candidate list: no finished ticket in it
    assert [r["ticket"] for r in stuck.rows(proj, only)] == [tid]
    assert [(r["ticket"], r["kind"]) for r in _needs(run)] == [(tid, "helper:failing")]
    assert _number(proj, run) == 1


def test_a_wait_on_an_unfinished_ticket_still_gives_no_stuck_row(proj, run):
    assert run("init")[0] == 0
    tid = _waits_on_a_failing_step(run, "ready")
    assert stuck.rows(proj, [tickets.load(proj, tid)]) == []
    assert stuck.stuck_rows(proj, [tickets.load(proj, tid)]) == []
    assert _needs(run) == []


@pytest.mark.parametrize("kind", ["relay:loop", "plain"])
def test_a_wait_for_a_time_never_hides_an_open_question(proj, run, kind):
    """ORCH-7022: a relay question stayed off Review for a day behind the helper's time wait. It shows, in Can
    wait; only Later on the card puts it off."""
    assert run("init")[0] == 0
    tid = _new(run, "Try two spaces")
    assert run("check", "add", tid, "Run the trial")[0] == 0
    assert run("ask", tid, "Go on?", "--option", "Go on", "--option", "Stop here")[0] == 0
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["questions"][0]["kind"] = kind
    t["status"], t["waiting_on"] = "waiting", {"kind": "time", "until": "2999-01-01T00:00:00Z"}
    t.pop("waits", None)
    p.write_text(json.dumps(t), encoding="utf-8")

    assert [r["ticket"] for r in _needs(run)] == [tid]
    assert _number(proj, run) == 1 and parked.ids(proj) == set() and parked.rows(proj) == []
    (card,) = review.stack(proj)
    assert (card["key"], card["waits"]["group"]) == ("q1", "can_wait")

    t = json.loads(p.read_text(encoding="utf-8"))
    t["waiting_on"]["ref"] = "Not now"
    p.write_text(json.dumps(t), encoding="utf-8")
    assert _needs(run) == [] and review.stack(proj) == [] and parked.ids(proj) == {tid}


def test_which_questions_and_waits_a_time_wait_rule_covers():
    time = {"kind": "time", "until": "2999-01-01T00:00:00Z"}
    for q, shows in (
        ({"id": "q1", "answer": None, "kind": "relay:loop"}, True),
        ({"id": "q1", "answer": "Go on"}, False),
        ({"id": "q1", "answer": None, "asked_of": {"workspace": "ws_x"}}, False),
        ({"id": "q1", "answer": None, "left_from": "q0"}, False),
    ):
        assert (parked.why(_t("t_waitaa", on=time, questions=[q]), NOW) is None) is shows
    open_q = [{"id": "q1", "answer": None}]
    for other in ({"kind": "ticket", "ref": "X-9"}, {"kind": "external", "ref": "my own test"}):
        assert parked.why(_t("t_waitaa", on=other, questions=open_q), NOW) is not None
