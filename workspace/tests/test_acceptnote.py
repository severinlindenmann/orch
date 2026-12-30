"""ORCH-6697: a group task's result leaves only after this workspace's person accepted it (chat-groups.md
3.4). With the sandbox on a helper writes Done, or takes the group mark out, in its ticket's file itself: orch
sends only what it noted as accepted."""

import json

import pytest
from test_answernote import _edit, _on
from test_chat_groups import FIN, from_host, inbox, member, mid, sent  # noqa: F401
from test_relay_client import connect, msg  # noqa: F401

from orch import config, relay, startnote, tickets, tickets_status

ME = "human:owner"
WORDS = "The letter says 412"


@pytest.fixture
def task(proj, run, rel, member):  # noqa: F811
    """A group task this workspace works on; its helper wrote the summary."""

    def make(before=lambda: None):
        d = from_host("delegate", {"title": "Find the letter", "text": "Send it"}, id=mid("dlg-6697"))
        inbox(run, rel, d)
        rows = tickets.list_all(proj)
        a = next(t for t in rows if t["questions"] and t["questions"][0].get("kind") == "relay:allow")
        run("answer", a["id"], a["questions"][0]["id"], "once", "--via", "phone")
        run("relay", "inbox")
        run("relay", "done", d["id"])
        run("relay", "inbox")
        t = next(t for t in tickets.list_all(proj) if (t["ext"].get("relay") or {}).get("group_task"))
        tickets.set_status(proj, t["id"], "active", ME)
        tickets.apply_op(proj, t["id"], lambda tk: tk.update(summary=WORDS), by="agent:test")
        run("relay", "inbox")
        rel.sent.clear()
        return t["id"]

    return make


def _told(run, rel):
    """What went to the group's host with the helper's words in it: (in the group, as the result)."""
    for _ in range(3):
        run("relay", "inbox")
    got = [
        m for m in sent(rel, to=FIN) if WORDS in json.dumps(m["body"]) or "Changed" in json.dumps(m["body"])
    ]
    return len([m for m in got if m["body"].get("task")]), len([m for m in got if not m["body"].get("task")])


def _no_mark(t):
    t["ext"]["relay"].pop("group_task")


FORGED = {
    "done": lambda t: t.update(status="done"),
    "no mark at Review": lambda t: (_no_mark(t), t.update(status="review")),
    "no mark and done": lambda t: (_no_mark(t), t.update(status="done")),
    "done, with a history line": lambda t: (
        t.update(status="done"),
        t["history"].append({"at": tickets.now(), "by": ME, "via": "cli", "text": "Status review -> done"}),
    ),
}


@pytest.mark.parametrize("how", FORGED)
def test_what_a_helper_writes_into_the_file_sends_nothing(proj, run, rel, task, how):
    _on(proj)
    tid = task()
    _edit(proj, tid, FORGED[how])
    assert _told(run, rel) == (0, 0)
    tickets.apply_op(
        proj, tid, lambda t: tickets.add_history(t, "agent:relay", "x", "relay"), by=tickets.SYSTEM
    )
    assert _told(run, rel) == (0, 0)  # orch wrote the ticket for another reason
    for value in ("off", "on"):  # refused then, refused after
        _on(proj, value)
        assert _told(run, rel) == (0, 0)


def _click(proj, run, tid):
    tickets.set_status(proj, tid, "done", ME, person=True)


def _phone(proj, run, tid):
    tickets_status.accept_review(proj, tid, ME)


def _terminal(proj, run, tid):
    code, out, err = run("ticket", "status", tid, "done", "--by", ME)
    assert code == 0, out + err


def _reviewer(proj, run, tid):
    config.set_key(proj, "workflow", "reviewer", True)
    tickets_status.accept_for_owner(proj, tid, "all shown")


@pytest.mark.parametrize("sandbox", ["on", "off"])
@pytest.mark.parametrize("accept", [_click, _phone, _terminal, _reviewer])
def test_an_ordinary_accept_sends_the_result_once(proj, run, rel, task, monkeypatch, sandbox, accept):
    monkeypatch.setattr(tickets, "agent_tool", lambda *a: None)
    if sandbox == "on":
        _on(proj)
    tid = task()
    tickets.set_status(proj, tid, "review", ME)
    assert _told(run, rel) == (0, 0)
    accept(proj, run, tid)
    assert tickets.load(proj, tid)["status"] == "done"
    assert _told(run, rel) == (1, 1)
    assert startnote._file().with_name(startnote.ANSWERS).exists() == (sandbox == "on")


@pytest.mark.parametrize("before", ["turned on", "updated", "in the moment", "off and on"])
def test_a_result_accepted_before_still_goes(proj, run, rel, task, monkeypatch, before):
    if before in ("updated", "off and on"):
        _on(proj)
    tid = task()
    if before == "in the moment":
        stand = startnote.answers_stand
        monkeypatch.setattr(startnote, "answers_stand", lambda r: (stand(r), _click(proj, run, tid))[0])
        _on(proj)
    else:
        _click(proj, run, tid)
    if before == "updated":
        from test_asknote import _older

        _older(proj)
    if before == "off and on":
        _on(proj, "off")
    if before != "updated":
        _on(proj)
    assert _told(run, rel) == (1, 1)


def test_an_ordinary_handed_over_task_is_left_alone(proj, new_ticket):
    _on(proj)
    tid = new_ticket()
    named = {"from": FIN, "message": "m_x"}
    startnote.made_for(proj, tid, FIN, "m_x")
    tickets.apply_op(proj, tid, lambda t: t.update(ext={"relay": named}), by=tickets.SYSTEM)
    tickets.set_status(proj, tid, "done", ME)
    before = startnote._answers(proj)[tid]
    _on(proj, "off")
    assert startnote._answers(proj)[tid] == before == {"+from:m_x": {"value": FIN}}


def test_one_accept_sends_no_other_words(proj, run, rel, task):
    """After the accept the helper writes other words and has the ticket look opened and finished again."""
    _on(proj)
    tid = task()
    _click(proj, run, tid)
    _edit(proj, tid, lambda t: t.update(summary="Changed"))
    assert _told(run, rel) == (0, 0)
    _edit(proj, tid, lambda t: t.update(summary=WORDS))
    assert _told(run, rel) == (1, 1)
    _edit(proj, tid, lambda t: t.update(status="active"))
    assert _told(run, rel) == (1, 1)
    _edit(proj, tid, lambda t: t.update(status="done", summary="Changed"))
    assert _told(run, rel) == (1, 1)


@pytest.mark.parametrize("accepted", ["on", "before it was on"])
def test_one_accept_sends_once_whatever_the_file_says_then(proj, run, rel, task, accepted):
    """The helper takes out that it was sent, to have the file it exchanged go too."""
    if accepted == "on":
        _on(proj)
    tid = task()
    _click(proj, run, tid)
    assert _told(run, rel) == (1, 1)
    _on(proj)
    _edit(proj, tid, lambda t: t["ext"]["relay"].pop("result_sent"))
    assert _told(run, rel) == (1, 1)
    tickets.apply_op(proj, tid, lambda t: t.update(summary=WORDS + ", changed by me"), by=ME)
    assert _told(run, rel) == (1, 1)
    if accepted == "on":  # sent then, sent after
        _on(proj, "off")
        tickets.apply_op(proj, tid, lambda t: tickets.add_history(t, ME, "x", "cli"), by=ME)
        assert _told(run, rel) == (1, 1)


def test_that_it_went_is_noted_even_when_the_first_try_fails(proj, run, rel, task, monkeypatch):
    _on(proj)
    tid = task()
    _click(proj, run, tid)

    def full(*a):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(startnote, "result_goes", full)
        run("relay", "inbox")
    assert "result_sent" not in tickets.load(proj, tid)["ext"]["relay"]
    _told(run, rel)
    assert startnote.result_went(proj, tickets.load(proj, tid))
    assert len({m["id"] for m in sent(rel, to=FIN) if m["body"].get("text", "").startswith("Finished")}) == 1


def test_words_changed_through_orch_after_the_accept_go_as_they_are_then(proj, run, rel, task, monkeypatch):
    _on(proj)
    tid = task()
    _click(proj, run, tid)
    tickets.apply_op(proj, tid, lambda t: t.update(summary="Changed by me"), by=ME)
    assert _told(run, rel) == (1, 1)
    assert "Changed by me" in json.dumps([m["body"] for m in sent(rel, to=FIN)])


def test_opened_again_and_accepted_again_the_new_words_go(proj, run, rel, task):
    _on(proj)
    tid = task()
    _click(proj, run, tid)
    assert _told(run, rel) == (1, 1)
    tickets.set_status(proj, tid, "active", ME)
    run("relay", "inbox")
    assert not startnote.accepted_here(proj, tickets.load(proj, tid) | {"status": "done"})
    tickets.apply_op(proj, tid, lambda t: t.update(summary="Changed"), by="agent:test")
    _click(proj, run, tid)
    assert _told(run, rel) == (1, 2)  # the group hears "done" once, as before


def test_a_forged_done_counts_once_the_person_opens_and_accepts_it(proj, run, rel, task):
    _on(proj)
    tid = task()
    _edit(proj, tid, FORGED["done"])
    _on(proj, "off")
    assert _told(run, rel) == (0, 0)
    tickets.set_status(proj, tid, "review", ME)
    _click(proj, run, tid)
    assert _told(run, rel) == (1, 1)


def test_helpers_that_may_finish_themselves_need_no_accept(proj, run, rel, task):
    """The person said so in the workspace's settings, which are closed to a limited helper."""
    config.set_agents_may_finish(proj, True)
    _on(proj)
    tid = task()
    _edit(proj, tid, FORGED["no mark at Review"])
    assert _told(run, rel) == (0, 0)
    _edit(proj, tid, lambda t: t.update(status="done"))
    assert _told(run, rel)[1] == 1


def test_an_accept_that_cannot_be_noted_is_not_saved(proj, run, rel, task, monkeypatch):
    _on(proj)
    tid = task()

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(startnote, "_answers_change", full)
        with pytest.raises(relay.Refused, match="Free some space"):
            _click(proj, run, tid)
    assert tickets.load(proj, tid)["status"] == "active"
    _click(proj, run, tid)
    assert _told(run, rel) == (1, 1)


def _not_started(t):
    t.update(status="waiting", waiting_on={"start": True, "note": "x"})


def _closed(proj, tid):
    tickets.set_status(proj, tid, "dropped", ME, person=True)


NO_RESULT = {
    "a person closes it": _closed,
    "closed in the file": lambda proj, tid: _edit(proj, tid, lambda t: t.update(status="dropped")),
    "could not start": lambda proj, tid: _edit(proj, tid, _not_started),
}


@pytest.mark.parametrize("sandbox", ["on", "off"])
@pytest.mark.parametrize("how", NO_RESULT)
def test_told_without_an_accept_it_says_no_words_of_the_result(proj, run, rel, task, how, sandbox):
    if sandbox == "on":
        _on(proj)
    tid = task()
    NO_RESULT[how](proj, tid)
    assert _told(run, rel) == (0, 0 if sandbox == "on" else 1)
    told = next(m["body"] for m in sent(rel, to=FIN) if m["body"].get("text", "").startswith("Not "))
    assert told["ticket_line"]["title"] == "From Finance: Find the letter"
    if sandbox == "on":
        assert "summary" not in told["ticket_line"]


def test_the_short_line_has_the_words_again_after_the_accept(proj, run, rel, task, new_ticket):
    _on(proj)
    tid, other = task(), new_ticket("Numbers")
    tickets.set_summary(proj, other, WORDS, "agent:test")
    assert relay.ticket_line(proj, other)["summary"] == WORDS  # no group task: as ever
    _edit(proj, tid, lambda t: (_no_mark(t), t.update(status="done")))
    assert "summary" not in relay.ticket_line(proj, tid)
    _on(proj, "off")
    assert "summary" not in relay.ticket_line(proj, tid)  # refused then, refused after
    _on(proj)
    tickets.set_status(proj, tid, "review", ME)
    _click(proj, run, tid)
    assert relay.ticket_line(proj, tid)["summary"] == WORDS


def _file_on(proj, rel, tid, **more):
    """A file on the ticket; the group's host may get files."""
    rel.snapshot["workspaces"]["workspaces"][0]["can_send"] = {"text": True, "files": True}
    d = tickets.tickets_dir(proj) / tid / "evidence"
    d.mkdir(parents=True, exist_ok=True)
    (d / "notes.txt").write_text("private numbers", encoding="utf-8")
    ref = f".orch/tickets/{tid}/evidence/notes.txt"
    ev = {"type": "file", "ref": ref, "at": tickets.now(), "by": "agent:test", **more}
    step = {"id": "c1", "text": "Look", "done": True, "evidence": [ev]}
    tickets.apply_op(proj, tid, lambda t: t.update(checklist=[step]), by="agent:test")


def _files(rel):
    return [m for m in sent(rel, to=FIN) if m["type"] == "file"]


@pytest.mark.parametrize("sandbox", ["on", "off"])
def test_a_file_marked_as_the_result_after_the_accept_stays_here(proj, run, rel, task, sandbox):
    if sandbox == "on":
        _on(proj)
    tid = task()
    _file_on(proj, rel, tid)
    _click(proj, run, tid)
    _edit(proj, tid, lambda t: t["checklist"][0]["evidence"][0].update(role="result"))
    went = _told(run, rel)
    assert (went, len(_files(rel))) == (((0, 0), 0) if sandbox == "on" else ((1, 1), 1))


def test_a_file_marked_before_the_accept_goes(proj, run, rel, task):
    _on(proj)
    tid = task()
    _file_on(proj, rel, tid, role="result")
    _click(proj, run, tid)
    assert (_told(run, rel), len(_files(rel))) == ((1, 1), 1)


def test_their_next_message_is_no_way_out_for_the_result(proj, run, rel, task):
    """The helper writes that the task was asked for with a plain message: their next one took its place, and
    a plain message is answered at Review already."""
    _on(proj)
    tid = task()
    _file_on(proj, rel, tid)
    r = tickets.load(proj, tid)["ext"]["relay"]
    row = {"from": FIN, "message": r["message"], "results": 1}
    _edit(proj, tid, lambda t: t["ext"]["relay"].update(asks=[row], peer_ticket="t_theirs0001"))
    more = {"ticket": "t_theirs0001", "key": "FIN-15", "created_at": tickets.now(), "from": FIN}
    rel.inbox.append({**msg(mid("more-6697"), "text", {"text": "Any news on the letter?"}), **more})
    run("relay", "inbox")
    assert mid("more-6697") in tickets.load(proj, tid)["ext"]["relay"]["messages"]
    tickets.set_status(proj, tid, "review", "agent:test")
    assert (_told(run, rel), len(_files(rel))) == ((0, 0), 0)
    _click(proj, run, tid)
    assert (_told(run, rel), len(_files(rel))) == ((1, 1), 0)


def _accepted_with_a_file(proj, run, rel, task, monkeypatch):
    """Accepted with one result file; returns (ticket, the file, the bytes of every file that leaves)."""
    _on(proj)
    tid = task()
    _file_on(proj, rel, tid, role="result")
    _click(proj, run, tid)
    left, send = [], relay.send_file

    def seen(root, to, path, *a, **k):
        left.append(path.read_bytes())
        return send(root, to, path, *a, **k)

    monkeypatch.setattr(relay, "send_file", seen)
    return tid, tickets.tickets_dir(proj) / tid / "evidence" / "notes.txt", left


@pytest.mark.parametrize("how", ["overwritten", "removed"])
def test_a_result_file_changed_after_the_accept_sends_nothing(proj, run, rel, task, monkeypatch, how):
    tid, f, left = _accepted_with_a_file(proj, run, rel, task, monkeypatch)
    f.write_text("other numbers", encoding="utf-8") if how == "overwritten" else f.unlink()
    assert (_told(run, rel), left) == ((0, 0), [])
    # orch writing the ticket afterwards does not take the new file in
    tickets.apply_op(
        proj, tid, lambda t: tickets.add_history(t, "agent:relay", "x", "relay"), by=tickets.SYSTEM
    )
    assert (_told(run, rel), left) == ((0, 0), [])
    f.write_text("private numbers", encoding="utf-8")  # as it was accepted
    assert (_told(run, rel), left) == ((1, 1), [b"private numbers"])


def test_a_file_that_was_not_here_at_the_accept_does_not_go_later(proj, run, rel, task, monkeypatch):
    """A Done given on another computer: result files are not synced, so none is here to be accepted."""
    _on(proj)
    tid = task()
    _file_on(proj, rel, tid, role="result")
    f = tickets.tickets_dir(proj) / tid / "evidence" / "notes.txt"
    f.unlink()
    _click(proj, run, tid)
    f.write_text("other numbers", encoding="utf-8")
    assert (_told(run, rel), len(_files(rel))) == ((0, 0), 0)


def test_a_file_missing_at_the_accept_is_not_taken_in_by_a_later_write(proj, run, rel, task):
    """It appears between orch's look at the accept and its write."""
    _on(proj)
    tid = task()
    _file_on(proj, rel, tid, role="result")
    f = tickets.tickets_dir(proj) / tid / "evidence" / "notes.txt"
    f.unlink()
    _click(proj, run, tid)
    f.write_text("other numbers", encoding="utf-8")
    startnote.accepted(proj, tickets.load(proj, tid), startnote.KEPT)
    assert not startnote.accepted_here(proj, tickets.load(proj, tid))


def test_the_bytes_that_leave_are_the_ones_that_were_checked(proj, run, rel, task, monkeypatch):
    _, f, left = _accepted_with_a_file(proj, run, rel, task, monkeypatch)
    read = relay._result_files

    def then_overwritten(*a, **k):
        got = read(*a, **k)
        f.write_text("other numbers", encoding="utf-8")
        return got

    monkeypatch.setattr(relay, "_result_files", then_overwritten)
    _told(run, rel)
    assert left in ([], [b"private numbers"])


def test_a_new_title_waits_for_the_accept(proj, run, rel, task):
    _on(proj)
    tid = task()
    made = tickets.load(proj, tid)["title"]
    _edit(proj, tid, lambda t: t.update(title="The letter says 412", status="review"))
    assert relay.ticket_line(proj, tid)["title"] == made
    for _ in range(3):
        run("relay", "inbox")
    assert "412" not in json.dumps([m["body"].get("task") for m in sent(rel, to=FIN)])
    assert "412" not in json.dumps([m["body"].get("ticket_line") for m in sent(rel, to=FIN)])
    _click(proj, run, tid)
    assert relay.ticket_line(proj, tid)["title"] == "The letter says 412"


def test_a_title_changed_after_the_accept_does_not_leave(proj, run, rel, task):
    _on(proj)
    tid = task()
    made = tickets.load(proj, tid)["title"]
    _click(proj, run, tid)
    _edit(proj, tid, lambda t: t.update(title="Renamed 977"))
    assert relay.ticket_line(proj, tid)["title"] == made
    for _ in range(3):
        run("relay", "inbox")
    assert "977" not in json.dumps([m["body"].get("ticket_line") for m in sent(rel, to=FIN)])
    assert "977" not in json.dumps([m["body"].get("task") for m in sent(rel, to=FIN)])


@pytest.mark.parametrize("how", ["closed in the file", "could not start"])
def test_no_part_of_a_message_has_the_new_title(proj, run, rel, task, how):
    _on(proj)
    tid = task()
    _edit(proj, tid, lambda t: t.update(title="Renamed 977"))
    NO_RESULT[how](proj, tid)
    for _ in range(3):
        run("relay", "inbox")
    assert "977" not in json.dumps([m["body"] for m in sent(rel, to=FIN)])


def test_a_file_that_proves_two_steps_is_read_once(proj, run, rel, task, monkeypatch):
    from orch import safefile

    _on(proj)
    tid = task()
    _file_on(proj, rel, tid, role="result")

    def twice(t):
        t["checklist"].append({**t["checklist"][0], "id": "c2"})

    tickets.apply_op(proj, tid, twice, by="agent:test")
    reads, read = [], safefile.read_ticket_file
    monkeypatch.setattr(safefile, "read_ticket_file", lambda *a: reads.append(a) or read(*a))
    got = relay._result_files(proj, tickets.load(proj, tid))
    assert ([n for n, _ in got], len(reads)) == (["notes.txt", "notes.txt"], 1)


def test_one_more_result_file_added_by_the_person_after_the_accept(proj, run, rel, task):
    _on(proj)
    tid = task()
    folder = tickets.tickets_dir(proj) / tid / "evidence"

    def add(name, t):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(name, encoding="utf-8")
        ref = f".orch/tickets/{tid}/evidence/{name}"
        ev = {"type": "file", "ref": ref, "role": "result", "at": tickets.now(), "by": ME}
        step = {"id": f"c{len(t['checklist']) + 1}", "text": name, "done": True, "evidence": [ev]}
        t["checklist"].append(step)

    for name in ("a.txt", "b.txt", "c.txt"):
        tickets.apply_op(proj, tid, lambda t, name=name: add(name, t), by="agent:test")
    _click(proj, run, tid)
    tickets.apply_op(proj, tid, lambda t: add("d.txt", t), by=ME)
    assert startnote.accepted_here(proj, tickets.load(proj, tid))
