"""ORCH-6697: a group task's result leaves only after this workspace's person accepted it (chat-groups.md
3.4). With the sandbox on a helper writes Done, or takes the group mark out, in its ticket's file itself: orch
sends only what it noted as accepted."""

import json

import pytest
from test_answernote import _edit, _on
from test_chat_groups import FIN, from_host, inbox, member, mid, sent  # noqa: F401
from test_relay_client import connect  # noqa: F401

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
