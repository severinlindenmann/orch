"""Triage by rule (`orch triage`, ORCH-4983): three safe rules act with a line and Undo, four cases end on one
card, no helper is started."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fakes import helper_on

from orch import addons, brake, mergequeue, reviewer, runs, tickets, tickets_status, triagerules
from orch.errors import Refused

T = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
PR = "https://github.com/o/r/pull/12"
ME = "human:owner"
BACK = "The Reviewer found work missing: pull request #12 is not merged yet. " + reviewer._VERDICT_TAIL


def _edit(root, tid, **fields):
    p = tickets.ticket_path(root, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t.update(fields)
    p.write_text(json.dumps(t), encoding="utf-8")


def _mk(root, title, worked="2026-12-21T09:00:00Z", **fields):
    t = tickets.create(root, title, "human:tester")
    hist = [{"at": worked, "by": "human:tester", "text": "Created"}]
    _edit(root, t["id"], **{"history": hist, "created_at": "2026-10-01T09:00:00Z", **fields})
    return tickets.load(root, t["id"])


def _step(n, done=True, text="Do it"):
    ev = [{"type": "note", "ref": "Checked by hand", "at": "2026-12-20T09:00:00Z"}] if done else []
    return {"id": f"c{n}", "text": text, "done": done, "evidence": ev}


def _link(status):
    return {"type": "web", "url": PR, "title": "PR 12", "status": status, "added_at": "2026-12-20T09:00:00Z"}


def _get(root, t):
    return tickets.load(root, t["id"])


def _lines(root, t):
    return [h["text"] for h in _get(root, t)["history"]]


@pytest.fixture(autouse=True)
def no_starts(monkeypatch):
    def never(*a, **k):
        raise AssertionError("triage by rule starts no helper")

    monkeypatch.setattr(runs, "start", never)


@pytest.fixture
def reader(monkeypatch):
    """An add-on that reads pull requests is on; {"queue"} holds what waits in the merge queue."""
    m = {"name": "pull-requests", "background": "x", "ticket_links": {}}
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"pull-requests": m})
    monkeypatch.setattr(tickets, "_check_pr_wait", lambda *a: None)
    q = {"queue": set()}
    monkeypatch.setattr(mergequeue.Queue, "waiting", property(lambda self: q["queue"]))
    return q


def _merge_left(root, status, **fields):
    steps = [_step(1), _step(2, done=False, text=BACK)]
    return _mk(root, "Built", status="ready", checklist=steps, refs=[_link(status)], **fields)


# ---- rule 1: only the merge is left


@pytest.mark.parametrize("word, queued", [("ready to merge", False), ("checks running", True)])
def test_built_and_only_the_merge_left_waits_for_the_pull_request(proj, reader, word, queued):
    reader["queue"] = {PR} if queued else set()
    t = _merge_left(proj, word)
    r = triagerules.run(proj, ME, T)
    assert [m["rule"] for m in r["moved"]] == ["merge_left"]
    now = _get(proj, t)
    assert now["status"] == "waiting" and now["waiting_on"] == {"kind": "pr", "ref": PR}
    assert any(x.startswith("Triage: only the merge of pull request #12 is left") for x in _lines(proj, t))
    assert triagerules.run(proj, ME, T)["moved"] == []  # a second run changes nothing


@pytest.mark.parametrize(
    "word, queued",
    [("checks failed", True), ("conflict", True), ("checks running", False), ("", False), ("closed", False)],
)
def test_a_pull_request_that_is_not_green_stays_in_to_do(proj, reader, word, queued):
    reader["queue"] = {PR} if queued else set()
    t = _merge_left(proj, word)
    assert triagerules.run(proj, ME, T)["moved"] == [] and _get(proj, t)["status"] == "ready"


def test_other_open_work_an_open_question_or_a_helper_keeps_it_in_to_do(proj, reader, monkeypatch):
    more = _merge_left(proj, "ready to merge")
    _edit(proj, more["id"], checklist=[_step(1, False), _step(2, False, BACK)])
    both = _merge_left(proj, "ready to merge")
    two = BACK.replace("yet.", "yet; 'Docs' has no evidence.")
    _edit(proj, both["id"], checklist=[_step(1, False, two)])
    asks = _merge_left(proj, "ready to merge")
    q = {"id": "q1", "text": "Which?", "options": [], "recommended": None, "answer": None}
    _edit(proj, asks["id"], questions=[{**q, "answered_by": None, "via": None}])
    held = _merge_left(proj, "ready to merge")
    helper_on(monkeypatch, lambda root, tid: tid == held["id"])
    assert triagerules.run(proj, ME, T)["moved"] == []
    assert {_get(proj, t)["status"] for t in (more, both, asks, held)} == {"ready"}


def test_with_no_reader_of_pull_requests_it_stays_and_says_why(proj):
    t = _merge_left(proj, "ready to merge")
    r = triagerules.run(proj, ME, T)
    assert r["moved"] == [] and "tracks" in r["kept"][0]["why"] and _get(proj, t)["status"] == "ready"


# ---- rule 2: every step done


@pytest.mark.parametrize("status", ["ready", "waiting"])
def test_every_step_done_and_merged_goes_to_review(proj, status):
    t = _mk(proj, "Finished", status=status, checklist=[_step(1)], refs=[_link("merged")])
    r = triagerules.run(proj, ME, T)
    assert [m["rule"] for m in r["moved"]] == ["steps_done"], r["kept"]
    assert _get(proj, t)["status"] == "review"
    assert "Triage: every step is done and its pull request is merged, so it is in Review." in _lines(proj, t)


def test_open_pull_request_open_sub_ticket_repeat_and_kept_open_do_not_move(proj):
    done = {"status": "ready", "checklist": [_step(1)]}
    not_merged = _mk(proj, "Open pull request", refs=[_link("ready to merge")], **done)
    epic = _mk(proj, "Epic with work left", **done)
    _mk(proj, "Sub", parent=epic["id"])
    repeat = _mk(proj, "Every Monday", ext={"x": {"recurring": True}}, **done)
    role = _mk(proj, "Role", kept_open=True, **done)
    plan = _mk(proj, "No steps yet", status="ready")
    assert triagerules.run(proj, ME, T)["moved"] == []
    assert {_get(proj, t)["status"] for t in (not_merged, epic, repeat, role, plan)} == {"ready"}


def test_missing_proof_stays_and_costs_no_round(proj):
    t = _mk(proj, "Fix the parser bug", kind={"name": "bug", "by": "human:x"}, status="ready",
            checklist=[{**_step(1), "evidence": []}])  # fmt: skip
    before = reviewer.rounds(proj, t["id"])
    r = triagerules.run(proj, ME, T)
    if not r["moved"]:
        assert r["kept"] and _get(proj, t)["status"] == "ready"
    assert reviewer.rounds(proj, t["id"]) == before


@pytest.mark.parametrize(("missing", "words"), [(["a"], "(1 point)"), (["a", "b"], "(2 points)")])
def test_missing_proof_is_counted_in_plain_words(proj, monkeypatch, missing, words):
    """ORCH-5697: one missing point read "(1 points)"."""
    t = _mk(proj, "Fix the parser bug", status="ready", checklist=[_step(1)])
    monkeypatch.setattr(triagerules.proofcheck, "by_program", lambda *a, **k: False)
    monkeypatch.setattr(triagerules.proofcheck, "check", lambda *a, **k: {"missing": missing})
    r = triagerules.run(proj, ME, T)
    assert not r["moved"] and _get(proj, t)["status"] == "ready"
    assert [k["why"] for k in r["kept"]] == [f"every step is done, but evidence is missing {words}"]


# ---- rule 3: the day has passed


def test_a_passed_day_goes_back_to_to_do_and_a_coming_one_waits(proj):
    past = _mk(proj, "Past", status="waiting", waiting_on={"kind": "time", "until": "2026-12-20T09:00:00Z"})
    later = _mk(proj, "Later", worked="2026-11-01T09:00:00Z", status="waiting",
                waiting_on={"kind": "time", "until": "2027-01-20T09:00:00Z"})  # fmt: skip
    r = triagerules.run(proj, ME, T)
    assert [m["key"] for m in r["moved"]] == [past["key"]] and r["card"] is None
    assert _get(proj, past)["status"] == "ready" and _get(proj, past)["waiting_on"] is None
    assert _get(proj, later)["status"] == "waiting"


# ---- undo


def test_undo_puts_everything_back_and_the_rule_leaves_it_alone(proj, reader):
    a = _merge_left(proj, "ready to merge")
    wait = {"kind": "time", "until": "2026-12-20T09:00:00Z"}
    b = _mk(proj, "Past", status="waiting", waiting_on=wait)
    triagerules.run(proj, ME, T)
    assert sorted(triagerules.undo(proj, ME)["undone"]) == sorted([a["key"], b["key"]])
    assert _get(proj, a)["status"] == "ready" and _get(proj, a)["waiting_on"] is None
    assert _get(proj, b)["status"] == "waiting" and _get(proj, b)["waiting_on"] == wait
    assert _lines(proj, b)[-1].startswith("Triage: undone")
    assert triagerules.run(proj, ME, T)["moved"] == []
    with pytest.raises(Refused, match="nothing"):
        triagerules.undo(proj, ME)


def test_undo_one_ticket_and_never_over_later_work(proj):
    wait = {"kind": "time", "until": "2026-12-20T09:00:00Z"}
    a = _mk(proj, "One", status="waiting", waiting_on=wait)
    b = _mk(proj, "Two", status="waiting", waiting_on=wait)
    triagerules.run(proj, ME, T)
    assert triagerules.undo(proj, ME, a["id"])["undone"] == [a["key"]]
    tickets.set_status(proj, b["id"], "dropped", ME)
    assert triagerules.look(proj, T)["last"] is None
    assert triagerules.undo(proj, ME, b["id"])["kept"][0]["why"] == "it moved on since"
    assert _get(proj, b)["status"] == "dropped"


# ---- the one card


def _four(root):
    old = "2026-11-01T09:00:00Z"
    block = _mk(root, "Not started yet")
    w = _mk(root, "Waits on it", status="waiting", waiting_on={"kind": "ticket", "ref": block["key"]})
    epic = _mk(root, "Closed parent", status="done")
    kid = _mk(root, "Left over part", parent=epic["id"], status="ready")
    one = _mk(root, "Board lanes for backlog and waiting tickets", created_at="2026-10-01T08:00:00Z")
    two = _mk(root, "Board lanes for backlog and waiting cards")
    stale = _mk(root, "Nobody touched this", worked=old)
    return block, w, kid, one, two, stale


def _card_q(root, r):
    return next(q for q in tickets.load(root, r["card"]["ticket"])["questions"] if q["answer"] is None)


def test_the_four_cases_end_on_one_card_and_no_second_one(proj):
    _four(proj)
    r = triagerules.run(proj, ME, T)
    assert r["moved"] == [] and r["asked"] == 4
    q = _card_q(proj, r)
    assert [x["case"] for x in q["action"]["triage"]] == list(triagerules.CASES)
    assert [w[-1] for w in q["idea_words"]] == ["Leave", "Leave", "Different", "Keep"]
    assert len(q["ideas"]) == 4 and "Nobody touched this had no change for 51 days" in q["ideas"][3]
    seen = triagerules.look(proj, T)  # the menu: all four are on the open card, a new one is not
    assert (
        seen["on_card"] == {c: seen["counts"][c] for c in triagerules.CASES} and seen["on_card"]["stale"] == 1
    )
    again = triagerules.run(proj, ME, T)
    assert again["asked"] == 0 and again["card"] == r["card"]
    assert sum(t["title"] == triagerules.CARD_TITLE for t in tickets.list_all(proj)) == 1


def _answer(root, r, k, *lines):
    """Press answer k (from 0, -1 the last) on these lines."""
    from orch import review

    c, words = r["card"], _card_q(root, r)["idea_words"]
    note = {"picks": {str(n): words[n - 1][k] for n in lines}}
    review.decide(root, c["ticket"], c["question"], "ok", note=note, by=ME, via="dashboard")


def test_first_answers_act_and_close_the_card(proj, monkeypatch):
    # "Park until" is 30 days after the fixed clock T; `orch wait` refuses a day the real clock has passed
    monkeypatch.setattr(tickets_status, "PAST_WAIT_GRACE", (datetime.now(UTC) - T).total_seconds() + 3600)
    block, w, kid, one, two, stale = _four(proj)
    r = triagerules.run(proj, ME, T)
    _answer(proj, r, 0, 1, 2, 3, 4)
    assert _get(proj, block)["status"] == "ready" and _get(proj, w)["status"] == "waiting"
    assert not _get(proj, kid).get("parent")
    assert _get(proj, two)["superseded_by"] == one["id"] and _get(proj, one)["status"] == "open"
    assert _get(proj, stale)["waiting_on"]["kind"] == "time"
    card = tickets.load(proj, r["card"]["ticket"])
    assert card["status"] == "done" and card["summary"] == "Your picks are done: 4 tickets changed."
    assert any("picked “Move it up”" in x for x in _lines(proj, kid))


def test_second_answers(proj):
    _, w, kid, one, two, stale = _four(proj)
    r = triagerules.run(proj, ME, T)
    _answer(proj, r, 1, 1, 2, 4)
    assert _get(proj, w)["status"] == "ready" and _get(proj, w)["waiting_on"] is None
    assert _get(proj, kid)["status"] == "dropped" and _get(proj, stale)["status"] == "dropped"
    assert _get(proj, two)["status"] == "open"  # not answered: stays, and is asked again
    assert triagerules.run(proj, ME, T)["asked"] == 1


@pytest.mark.parametrize("how", ["lines", "no", "words"])
def test_leave_is_remembered_and_changes_nothing(proj, how):
    from orch import review

    all_ = _four(proj)
    was = [(_get(proj, t)["status"], _get(proj, t).get("parent")) for t in all_]
    r = triagerules.run(proj, ME, T)
    c = r["card"]
    if how == "lines":
        _answer(proj, r, -1, 1, 2, 3, 4)
    elif how == "no":
        review.decide(proj, c["ticket"], c["question"], "no", by=ME, via="dashboard")
    else:
        tickets.answer(proj, c["ticket"], c["question"], "1c 2c, 3b 4c", ME, "cli")
    assert [(_get(proj, t)["status"], _get(proj, t).get("parent")) for t in all_] == was
    night = triagerules.run(proj, ME, T + timedelta(days=1))
    assert night["asked"] == 0 and night["card"] is None
    assert tickets.load(proj, c["ticket"])["status"] == "done"


def test_no_line_answered_and_an_agent_are_refused(proj):
    from orch import review

    _four(proj)
    r = triagerules.run(proj, ME, T)
    c = r["card"]
    with pytest.raises(review.BadVerdict, match="at least one line"):
        review.decide(proj, c["ticket"], c["question"], "ok", by=ME, via="dashboard")
    for note, says in (
        (
            {"ideas": {"keep": [1], "later": [2], "no": []}},
            "older than the card",
        ),  # a page from before an update
        ({"picks": {"3": "Drop"}}, "no such answer"),
        ({"picks": {"9": "Leave"}}, "from 1 to 4"),
    ):
        with pytest.raises(review.BadVerdict, match=says):
            review.decide(proj, c["ticket"], c["question"], "ok", note=note, by=ME, via="dashboard")
    with pytest.raises(Refused, match="only the person"):
        tickets.answer(proj, c["ticket"], c["question"], "1a", "agent:x", "cli")
    with pytest.raises(Refused, match="Only triage"):
        tickets.ask(proj, c["ticket"], "Same?", ["A"], None, "agent:x", action='{"triage": []}')


def test_a_line_that_cannot_be_done_never_stops_the_others(proj, monkeypatch):
    _, w, kid, _, _, stale = _four(proj)
    r = triagerules.run(proj, ME, T)
    helper_on(monkeypatch, lambda root, tid: tid == kid["id"])
    _answer(proj, r, 1, 2, 4)
    assert _get(proj, kid)["status"] == "ready" and _get(proj, stale)["status"] == "dropped"
    card = tickets.load(proj, r["card"]["ticket"])
    assert "1 could not be changed" in card["summary"]


def test_a_title_that_asks_for_a_secret_is_left_out_of_the_card(proj):
    t = _mk(proj, "Send me the API key please", worked="2026-11-01T09:00:00Z")
    r = triagerules.run(proj, ME, T)
    assert _card_q(proj, r)["ideas"] == [f"{t['key']} had no change for 51 days"]


def test_a_long_list_comes_in_parts(proj):
    for i in range(14):
        _mk(proj, f"Thing{i}", worked="2026-11-01T09:00:00Z")
    r = triagerules.run(proj, ME, T)
    assert r["asked"] == 12 and r["more"] == 2


# ---- night, counts, terminal


def test_nightly_runs_once_a_night_and_never_while_paused(proj):
    wait = {"kind": "time", "until": "2026-12-20T09:00:00Z"}
    t = _mk(proj, "Past", status="waiting", waiting_on=wait)
    night = datetime(2026, 12, 22, 3, 0).astimezone()
    assert triagerules.nightly(proj, night.replace(hour=1))["due"] is False
    brake.pause(proj, ME)
    assert triagerules.nightly(proj, night) == {"due": False, "paused": True}
    brake.resume(proj, ME)
    assert triagerules.nightly(proj, night)["due"] is True and _get(proj, t)["status"] == "ready"
    assert triagerules.nightly(proj, night + timedelta(hours=1))["due"] is False
    assert triagerules.nightly(proj, night + timedelta(days=1))["due"] is True


def test_look_counts_and_changes_nothing(proj):
    _four(proj)
    _mk(proj, "Finished", status="ready", checklist=[_step(1)])
    before = [t["revision"] for t in tickets.list_all(proj) if "revision" in t]
    r = triagerules.look(proj, T)
    assert r["counts"] == {"merge_left": 0, "steps_done": 1, "wait_passed": 0, "waits_backlog": 1,
                           "parent_closed": 1, "look_alike": 1, "stale": 1}  # fmt: skip
    assert r["tickets"] == 5 and r["card"] is None
    assert [t["revision"] for t in tickets.list_all(proj) if "revision" in t] == before


def test_terminal(proj, run):
    t = _mk(proj, "Finished", status="ready", checklist=[_step(1)])
    _mk(proj, "Nobody touched this", worked="2026-10-01T09:00:00Z")
    code, out, err = run("triage")
    assert code == 0, err
    assert f"- {t['key']} Finished: every step is done" in out and "a Park until" in out
    assert "Next: the person answers" in out
    code, out, _ = run("triage", "--undo", t["key"])
    assert code == 0 and f"Put back: {t['key']}." in out and _get(proj, t)["status"] == "ready"
    assert run("triage", "--list", "--start")[0] == 2
