"""ORCH-4927: one test for each public function of the tickets_<topic>.py files that no test named before they
moved out of tickets.py. Most ran inside a command's test already; here each one is asked by name."""

import pytest

from orch import autoreview, tickets
from orch.errors import Refused

ME, BOT = "human:t", "agent:x"
PR = "https://github.com/o/r/pull/12"


def _texts(ticket):
    return [h["text"] for h in ticket["history"]]


def _edit(root, tid, fn):
    """Change a ticket as a stored file would hold it."""
    tickets.apply_op(root, tid, lambda t: fn(t) and None, by=tickets.SYSTEM)
    return tickets.load(root, tid)


# ---------------------------------------------------------------- fields


def test_set_release(proj, new_ticket):
    tid = new_ticket()
    t = tickets.set_release(proj, tid, True, ME)
    assert t["release"] is True and _texts(t)[-1] == "Marked as a release"
    n = len(t["history"])
    assert len(tickets.set_release(proj, tid, True, ME)["history"]) == n  # nothing changed: no line
    t = tickets.set_release(proj, tid, False, ME)
    assert "release" not in t and _texts(t)[-1] == "No longer a release"


def test_set_lane_order(proj, new_ticket):
    a, b = new_ticket("A"), new_ticket("B")
    assert len(tickets.set_lane_order(proj, "todo", [b, a], ME)) == 2
    assert tickets.load(proj, b)["lane_order"] == {"lane": "todo", "n": 1}
    assert tickets.set_lane_order(proj, "todo", [b, a], ME) == []  # only what moved is written
    for lane, ids in (("To do", [a]), ("todo", []), ("todo", [a, a])):
        with pytest.raises(Refused):
            tickets.set_lane_order(proj, lane, ids, ME)


def test_set_outcome(proj, new_ticket):
    tid = new_ticket()
    t = tickets.set_outcome(proj, tid, BOT, changed=" the page ", why="it was slow")
    assert t["outcome"] == {"changed": "the page", "why": "it was slow"}
    assert tickets.set_outcome(proj, tid, BOT, why="")["outcome"] == {"changed": "the page"}
    for bad in ({}, {"other": "x"}, {"why": "x" * 301}):
        with pytest.raises(Refused):
            tickets.set_outcome(proj, tid, BOT, **bad)


# ---------------------------------------------------------------- files


def test_proof_present(proj):
    ref = ".orch/tickets/t_a/evidence/a.txt"
    assert not tickets.proof_present(proj, {"type": "file", "ref": ref})
    (proj / ref).parent.mkdir(parents=True)
    (proj / ref).write_text("x")
    assert tickets.proof_present(proj, {"type": "file", "ref": ref})
    assert tickets.proof_present(proj, {"type": "note", "ref": "seen"})  # nothing to look for


def test_artifacts_dir_raw(proj, new_ticket):
    tid = new_ticket()
    d = tickets.artifacts_dir_raw(proj, tid, ("feedback",))
    assert d.is_dir() and d == proj / ".orch" / "tickets" / tid / "artifacts" / "feedback"
    d.rmdir()
    d.write_text("a file")
    with pytest.raises(Refused, match="blocked by a file"):
        tickets.artifacts_dir_raw(proj, tid, ("feedback",))


def test_check_attach_and_attach_check():
    assert tickets.check_attach("a.md", b"text") == "md"
    for name, data in (("a.md", b""), ("a.md", b"\x00"), ("a.md", b"\xff\xfe"), ("a.png", b"no picture")):
        with pytest.raises(Refused):
            tickets.check_attach(name, data)
    assert tickets.attach_check("C:\\x\\a.txt", b"text") == "a.txt"
    with pytest.raises(Refused):
        tickets.attach_check("a.exe", b"MZ", any_type=True)


def test_note_results(proj, new_ticket):
    tid = new_ticket()
    d = tickets.artifacts_dir(proj, tid)
    (d / "page.html").write_text("x")
    (d / ".hidden").write_text("x")
    ticket = tickets.load(proj, tid)
    tickets.note_results(proj, ticket, BOT)
    tickets.note_results(proj, ticket, BOT)  # one line per file, however often it looks
    assert [x for x in _texts(ticket) if x.startswith("Added file ")] == ["Added file page.html"]


def test_remove_attached(proj, new_ticket):
    tid = new_ticket()
    tickets.attach(proj, tid, "a.txt", b"one", ME)
    ticket = tickets.load(proj, tid)
    assert not tickets.remove_attached(proj, ticket, "a.txt", [b"other bytes"])
    assert not tickets.remove_attached(proj, {**ticket, "summary": "see a.txt"}, "a.txt", [b"one"])
    assert [f["name"] for f in tickets.artifacts_list(proj, tid)] == ["a.txt"]
    assert tickets.remove_attached(proj, ticket, "a.txt", [b"one"])
    assert tickets.artifacts_list(proj, tid) == []


def test_already_in_results(proj, new_ticket):
    tid = new_ticket()
    (tickets.artifacts_dir(proj, tid) / "a.html").write_bytes(b"page")
    assert tickets.already_in_results(proj, tid, "somewhere/a.html", b"page")["name"] == "a.html"
    assert tickets.already_in_results(proj, tid, "a.html", b"else") is None


def test_other_files(proj, new_ticket):
    tid = new_ticket()
    assert tickets.other_files(proj, tid) == []
    for folder in ("evidence", "files"):
        d = proj / ".orch" / "tickets" / tid / folder
        d.mkdir(parents=True)
        (d / f"{folder}.txt").write_text("x")
    got = [(f["name"], f["from"]) for f in tickets.other_files(proj, tid)]
    assert got == [("evidence.txt", "proof"), ("files.txt", "phone")]


# ---------------------------------------------------------------- prepare


def test_placeholder_title_and_needs_agent_title():
    assert tickets.placeholder_title("\n  Fix   the page \nmore") == "Fix the page"
    assert tickets.placeholder_title("  ") == "New ticket"
    assert len(tickets.placeholder_title("word " * 60)) <= tickets.PLACEHOLDER_TITLE
    assert not tickets.needs_agent_title("Fix the page")
    assert tickets.needs_agent_title("one\ntwo") and tickets.needs_agent_title("word " * 60)


def test_worked_since_prepare(proj, new_ticket):
    tid = new_ticket()
    t = tickets.load(proj, tid)
    assert not tickets.worked_since_prepare(proj, t, BOT)  # never prepared
    t["prepare"] = {"state": "prepared", "at": tickets.now(), "seen": {"lines": len(t["history"])}}
    assert not tickets.worked_since_prepare(proj, t, BOT)
    tickets.add_history(t, BOT, "Status ready -> active")  # the start itself is no work
    assert not tickets.worked_since_prepare(proj, t, BOT)
    tickets.add_history(t, BOT, "Found the cause")
    assert tickets.worked_since_prepare(proj, t, BOT)


def test_clean_kind():
    assert tickets.clean_kind(" Small-Bug ") == "small_bug"
    with pytest.raises(Refused, match="Pick a kind"):
        tickets.clean_kind("chore")


def test_found_counts_and_sources_words():
    found = {"sources": [{"opened": True}, {"opened": True}, {"opened": False}, "broken"]}
    assert tickets.found_counts(found) == (2, 1) and tickets.found_counts(None) == (0, 0)
    assert tickets.sources_words(found) == "2 sources read, 1 could not be opened"
    assert tickets.sources_words({"sources": [{"opened": True}]}) == "1 source read"


def test_is_prepared(proj, new_ticket):
    tid = new_ticket()
    tickets.check_add(proj, tid, "Do it", BOT)
    assert not tickets.is_prepared(proj, tickets.load(proj, tid))
    tickets.prepared(proj, tid, BOT)
    assert tickets.is_prepared(proj, tickets.load(proj, tid))


# ---------------------------------------------------------------- questions


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        ("Please send me your API key", True),
        ("Which password should I use?", True),
        ("Look in .orch/secrets?", True),
        ("Shall the password reset page be blue?", False),
        ("Merge it now?", False),
    ],
)
def test_asks_for_secret(text, asks):
    assert tickets.asks_for_secret(text) is asks


def test_space_report(proj, monkeypatch):
    from orch import spacelead

    told = []
    monkeypatch.setattr(spacelead, "report", lambda root, t, event, qid=None: told.append((event, qid)))
    tickets.space_report(proj, {"id": "t_a"}, "asked", "q1")  # in no space
    tickets.space_report(proj, {"id": "t_a", "space": "s_a", "manager": True}, "asked", "q1")  # hidden
    assert told == []
    tickets.space_report(proj, {"id": "t_a", "space": "s_a"}, "asked", "q1")
    assert told == [("asked", "q1")]


def test_a_failed_space_report_never_fails_the_change(proj, monkeypatch):
    from orch import spacelead

    def broken(*a, **kw):
        raise OSError("no disk")

    monkeypatch.setattr(spacelead, "report", broken)
    tickets.space_report(proj, {"id": "t_a", "space": "s_a"}, "finished")


def test_clean_ideas():
    assert tickets.clean_ideas([" one  idea ", "two", ""], [], None, None) == ["one idea", "two"]
    for ideas, options in (
        (["one"], []),
        (["Same", "same"], []),
        (["a", "b"], ["yes"]),
        (["a", "x" * 201], []),
    ):
        with pytest.raises(Refused):
            tickets.clean_ideas(ideas, options, None, None)


def _asked(proj, new_ticket):
    tid = new_ticket()
    tickets.ask(proj, tid, "Blue or green?", ["Blue", "Green"], "Blue", BOT)
    return tid


def test_needs_pick_up_and_pick_up_answers(proj, new_ticket):
    tid = _asked(proj, new_ticket)
    assert not tickets.needs_pick_up(proj, tickets.load(proj, tid), BOT)
    tickets.answer(proj, tid, "q1", "Green", ME, "cli")
    t = tickets.load(proj, tid)
    assert tickets.needs_pick_up(proj, t, BOT) and not tickets.needs_pick_up(proj, t, ME)
    t = tickets.pick_up_answers(proj, tid, BOT)
    assert _texts(t)[-1] == "Picked up the answer to q1"
    assert not tickets.needs_pick_up(proj, t, BOT)


def test_taken_back_text_refuse_if_taken_back_and_reopen_question(proj, new_ticket):
    tid = _asked(proj, new_ticket)
    q = tickets.load(proj, tid)["questions"][0]
    assert tickets.taken_back_text(q) is None
    tickets.refuse_if_taken_back(q)
    assert not tickets.reopen_question(proj, tid, "q9", ME, "Undone")  # no such question
    q = tickets.discard(proj, tid, "q1", ME)[1]
    assert tickets.taken_back_text(q) == "Taken back: Discarded by the person"
    with pytest.raises(Refused, match="was taken back: Discarded"):
        tickets.refuse_if_taken_back(q)
    assert tickets.reopen_question(proj, tid, "q1", ME, "Undone")
    t = tickets.load(proj, tid)
    assert t["questions"][0]["answer"] is None and t["status"] == "waiting" and _texts(t)[-1] == "Undone"


def test_answered_device():
    assert tickets.answered_device({"device": "Anna's iPhone"}) == "Anna's iPhone"
    assert tickets.answered_device({}) is None and tickets.answered_device({"device": 3}) is None


# ---------------------------------------------------------------- hidden tickets and agent sessions


def test_hidden_tickets(proj, new_ticket):
    new_ticket()
    assert tickets.hidden_tickets(proj) == []
    mid, sid = tickets.ensure_manager(proj, ME), tickets.ensure_session(proj, "terminal", ME)
    assert {t["id"] for t in tickets.hidden_tickets(proj)} == {mid, sid}


def test_session_number_and_session_title():
    assert [tickets.session_number({"number": n}) for n in (3, None, True, 0, 99)] == [3, 1, 1, 1, 1]
    assert tickets.session_title("terminal") == "Plain terminal"
    assert tickets.session_title("empty", 2) == "Empty helper 2"


def test_adopt_own_sessions(proj):
    marker = proj / ".orch" / "run" / "own-sessions.adopted"
    marker.unlink(missing_ok=True)
    tickets.adopt_own_sessions(proj)
    assert marker.exists()


def test_pick_session_and_session_row(proj, new_ticket):
    tid = new_ticket()
    tickets.record_session(proj, tid, "claude", "s-1", "laptop")
    tickets.pick_session(proj, tid, "claude", "s-2", "laptop")
    t = tickets.load(proj, tid)
    row = tickets.session_row(t, "claude", "laptop")
    assert row["id"] == "s-2" and row["picked"] is True
    assert tickets.session_row(t, "claude", "elsewhere") == {}


# ---------------------------------------------------------------- status and waiting


def test_reads_a_pull_unmerged_pulls_and_unmerged_text():
    refs = [{"kind": "github-pr", "url": PR, "status": "open"}, {"kind": "url", "url": "https://a.example"}]
    assert tickets.unmerged_pulls({"title": "Fix it", "refs": refs}) == [PR]
    assert tickets.unmerged_pulls({"title": "Fix it", "refs": [{**refs[0], "status": "merged"}]}) == []
    from orch import lookreview

    look = {"title": lookreview.TITLE + " x", "refs": refs}
    assert tickets.reads_a_pull(look) and not tickets.reads_a_pull({"title": "Fix it"})
    assert tickets.unmerged_pulls(look) == []  # the one it reads, not its own work
    assert tickets.unmerged_text([PR]) == "pull request #12 is not merged yet"
    assert tickets.unmerged_text([PR, PR + "3"]) == "2 pull requests are not merged yet"


def test_finish_status(proj, new_ticket):
    t = tickets.load(proj, new_ticket())
    assert tickets.finish_status(proj, t, "ready", ME) == ("ready", ME)
    with pytest.raises(Refused, match="--no-picture is one of"):
        tickets.finish_status(proj, t, "ready", ME, no_picture="because")


def test_kind_label():
    assert tickets.kind_label({"kind": {"name": "small_bug"}}) == "Small bug"
    assert tickets.kind_label({}) == "unsorted"


def _done_by_the_reviewer(proj, tid):
    def op(t):
        t["status"] = "done"
        tickets.add_history(t, tickets.REVIEWER, "Status review -> done", tickets.REVIEWER_VIA)

    return _edit(proj, tid, op)


def test_accepted_by_reviewer_and_undo_reviewer_accept(proj, new_ticket):
    tid = new_ticket()
    assert not tickets.accepted_by_reviewer(proj, tickets.load(proj, tid))
    assert tickets.accepted_by_reviewer(proj, _done_by_the_reviewer(proj, tid))
    with pytest.raises(Refused, match="Only a person"):
        tickets.undo_reviewer_accept(proj, tid, BOT)
    t = tickets.undo_reviewer_accept(proj, tid, ME)
    assert t["status"] == "review" and _texts(t)[-1].startswith(autoreview.UNDONE_LINE)
    with pytest.raises(Refused, match="nothing to undo"):
        tickets.undo_reviewer_accept(proj, tid, ME)


def test_undo_reviewer_send_back(proj, new_ticket):
    tid = new_ticket()
    tickets.check_add(proj, tid, "Make it bigger", tickets.REVIEWER)
    t = tickets.undo_reviewer_send_back(proj, tid, "c1", ME)
    assert t["status"] == "review" and t["checklist"] == [] and "(Make it bigger)" in _texts(t)[-1]
    with pytest.raises(Refused, match="already took"):
        tickets.undo_reviewer_send_back(proj, tid, "c1", ME)


def test_superseded_value(proj, new_ticket):
    a, b = new_ticket("A"), new_ticket("B")
    assert tickets.superseded_value(proj, a, tickets.load(proj, b)["key"]) == b
    assert tickets.superseded_value(proj, a, "") is None
    for bad in (a, "t_nowhere", 7):
        with pytest.raises(Refused):
            tickets.superseded_value(proj, a, bad)


def test_clean_due():
    assert tickets.clean_due("2026-11-10") == "2026-11-10"
    assert tickets.clean_due("2026-11-10 08:30") == "2026-11-10T08:30"
    assert tickets.clean_due("8:30", today="2026-11-10") == "2026-11-10T08:30"
    for bad in ("tomorrow", "2026-13-01", "25:00"):
        with pytest.raises(Refused, match="due must be"):
            tickets.clean_due(bad)


def test_pr_ref():
    r = {"kind": "github-pr", "url": PR + "/files"}
    assert (
        tickets.pr_ref(
            {"refs": ["broken", r]}, PR.upper().replace("HTTPS://GITHUB.COM", "https://github.com")
        )
        is r
    )
    assert tickets.pr_ref({"refs": [r]}, PR + "3") is None


def test_plain_wait_and_settle_waits():
    when, ext = {"kind": "time", "until": "2030-01-01T00:00:00Z"}, {"kind": "external", "ref": "x"}
    assert tickets.plain_wait(ext) and not tickets.plain_wait({"kind": "question", "ref": "q1"})
    assert not tickets.plain_wait({**ext, "signin": True})
    t = {"status": "waiting", "waiting_on": ext, "waits": [ext, when]}
    tickets.settle_waits(t)
    assert t["waiting_on"] == when and t["waits"] == [ext, when]  # the time is the one shown
    t["status"] = "review"
    tickets.settle_waits(t)
    assert "waits" not in t


def test_wait_words(proj, new_ticket):
    tid = new_ticket()
    key = tickets.load(proj, tid)["key"]
    assert tickets.wait_words({"kind": "external", "ref": "wh_ab"}) == "on external wh_ab"
    assert tickets.wait_words({"kind": "ticket", "ref": tid}, proj) == f"on ticket {key}"
    assert tickets.wait_words({"kind": "time", "until": "2030-01-01T00:00:00Z"}).startswith("until ")


def test_clear_wait_if(proj, new_ticket):
    tid = new_ticket()
    tickets.wait(proj, tid, None, "external:wh_ab", ME)
    w = tickets.load(proj, tid)["waiting_on"]
    assert not tickets.clear_wait_if(proj, tid, {"kind": "external", "ref": "other"}, ME)
    assert tickets.clear_wait_if(proj, tid, w, ME)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and t["waiting_on"] is None
    assert not tickets.clear_wait_if(proj, tid, w, ME)  # once, however many race for it


def test_children_of_and_kids_open_text():
    all_ = [{"id": "a", "parent": "p"}, {"id": "b"}, {"id": "c", "parent": "p"}]
    assert [t["id"] for t in tickets.children_of(all_, "p")] == ["a", "c"]
    assert tickets.kids_open_text({"open": 5, "total": 6}) == "5 of 6 sub-tickets still open"
    assert tickets.kids_open_text({"open": 1, "total": 1}) == "1 of 1 sub-ticket still open"


def test_kids_finished(proj, new_ticket):
    parent, kid = new_ticket("Epic"), new_ticket("Part")
    tickets.set_parent(proj, kid, parent, ME)

    def waits(t):
        t["status"], t["waiting_on"] = "waiting", {"kind": "tickets", "ref": parent}

    _edit(proj, parent, waits)
    assert tickets.kids_finished(proj, parent) is None  # one is open
    _edit(proj, kid, lambda t: t.update(status="done"))
    tickets.kids_finished(proj, parent)  # the kid's own close may have sent it on already
    t = tickets.load(proj, parent)
    assert t["status"] == "review" and _texts(t)[-1] == "All its sub-tickets are finished: moved to Review"


# ---------------------------------------------------------------- steps and evidence


def test_ev_failed():
    ok, bad = {"type": "command", "ref": "x", "exit": 0}, {"type": "command", "ref": "x", "exit": 1}
    assert tickets.ev_failed([ok, bad]) and not tickets.ev_failed([bad, ok])  # the newest run decides
    assert not tickets.ev_failed([{"type": "command", "ref": "x"}])  # no exit recorded: unknown


def test_the_words_of_a_done_when_part():
    assert tickets.norm_words("The  Page, loads!") == "the page loads"
    assert tickets.covered("The page loads.", "page loads") and not tickets.covered("pages", "page")
    assert tickets.loosely_named("the start page loads fast", ["make the start page load: loads fast"])
    assert not tickets.loosely_named("page loads", ["page loads"])  # under three words
    assert tickets.is_guard("Nothing changed on the server") and not tickets.is_guard("The page loads")
    assert tickets.sentences("See e.g. Inter. Then no. 5 follows.") == [
        "See e.g. Inter.",
        "Then no. 5 follows.",
    ]


def test_evidence_hints():
    t = {"id": "t_a", "key": "WS-1", "checklist": []}
    assert tickets.evidence_hints(None, t, ["c1", "c2"]) == [
        '  orch check done WS-1 c1 --note "<what shows it is done>"',
        '  orch check done WS-1 c2 --note "<what shows it is done>"',
    ]


def test_proof_label():
    assert tickets.proof_label({"type": "file", "ref": "a\\b/c.png", "text": "ok"}) == "c.png (ok)"
    assert (
        tickets.proof_label({"type": "command", "ref": "pytest", "text": "5 passed"}) == "pytest · 5 passed"
    )
    assert tickets.proof_label({"type": "pr", "ref": PR, "title": "Fix"}) == "Fix"


def test_refuse_secret_in_evidence(proj):
    tickets.refuse_secret_in_evidence(proj, [{"type": "note", "ref": "all fine"}])
    with pytest.raises(Refused):
        tickets.refuse_secret_in_evidence(proj, [{"type": "note", "ref": "ghp_" + "a1B2" * 9}])


def test_answered_wont_do_yes_and_wont_do_from_yes(proj, new_ticket):
    q = {"id": "q1", "check": "c1", "text": "Mark step c1 as won't do?", "options": ["yes", "no"]}
    yes = {**q, "answer": "yes"}
    assert tickets.answered_wont_do_yes(yes) and not tickets.answered_wont_do_yes({**q, "answer": "no"})
    step = {"id": "c1", "wont_do": True, "reason": "Answered yes to q1"}
    t = {"questions": [yes], "checklist": [step]}
    assert tickets.wont_do_from_yes(t, yes) is step
    step["reason"] = "Not needed"  # the person's own reason
    assert tickets.wont_do_from_yes(t, yes) is None


def test_check_exists_check_note_and_check_takes_evidence(proj, new_ticket):
    tid = new_ticket()
    tickets.check_add(proj, tid, "Do it", BOT)
    tickets.check_exists(proj, tid, "c1")
    with pytest.raises(Refused, match="has no check c2"):
        tickets.check_exists(proj, tid, "c2")
    item = tickets.check_note(proj, tid, "c1", "half of it is left", BOT)[1]
    assert not item.get("done") and [e["ref"] for e in item["evidence"]] == ["half of it is left"]
    with pytest.raises(Refused, match="Say what the note is"):
        tickets.check_note(proj, tid, "c1", " ", BOT)
    tickets.check_takes_evidence(proj, tid, "c1", ['{"type": "note", "ref": "x"}'])
    with pytest.raises(Refused):
        tickets.check_takes_evidence(proj, tid, "c1", ['{"type": "nothing"}'])
    tickets.check_wont_do(proj, tid, "c1", ME)
    with pytest.raises(Refused):
        tickets.check_takes_evidence(proj, tid, "c1", [])
