"""Acting is reading (ORCH-3018): the person's answer or chat line marks the ticket chat read up to that
point, here and (through chatstate's mark) on every phone. Lines written after it stay unread; a helper's
answer reads nothing."""

from test_chat_state_phone import _chat, _reads, _say, _unread, shared  # noqa: F401  (the fixture)
from test_phone_close import _ask
from test_phone_proposal import conn  # noqa: F401  (the fixture)

from orch import chat, chatstate, ticketchats, tickets


def _qid(proj, run, tid):
    _ask(run, tid)
    return tickets.load(proj, tid)["questions"][-1]["id"]


def _asked_at(proj, tid, qid, at):
    def op(t):
        next(q for q in t["questions"] if q["id"] == qid)["asked_at"] = at

    tickets.apply_op(proj, tid, op, by="agent:x")


def test_answering_reads_up_to_the_question_everywhere(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)  # Line 1, Line 2 from Sales, 09:00 and 09:01
    qid = _qid(proj, run, tid)
    _asked_at(proj, tid, qid, "2026-11-30T09:02:00Z")
    _say(proj, tid, "Line 3", "2026-11-30T09:10:00+00:00")  # after the question: still unread
    assert _unread(proj, tid) == 3
    tickets.answer(proj, tid, qid, "CSV", "human:severin", "phone")
    assert _unread(proj, tid) == 1
    assert chatstate.sync(proj) == [tid]
    assert [m["state"]["read_up_to"] for m in _reads(conn)] == [2]


def test_a_helper_answer_reads_nothing(proj, run, conn, shared):  # noqa: F811
    tid = _chat(proj, run)
    qid = _qid(proj, run, tid)
    _asked_at(proj, tid, qid, "2026-11-30T09:02:00Z")
    tickets.answer(proj, tid, qid, "CSV", "agent:x", "cli")
    assert _unread(proj, tid) == 2
    assert chatstate.sync(proj) == []


def test_writing_in_the_chat_reads_up_to_the_line(proj, run, conn, shared, monkeypatch):  # noqa: F811
    tid = _chat(proj, run)
    monkeypatch.setattr(tickets, "agent_tool", lambda: False)
    monkeypatch.setattr(chat.runs_live, "send", lambda *a, **k: False)
    chat.say_ticket(proj, tid, "Thanks, go on", by="human:severin")
    assert _unread(proj, tid) == 0
    assert chatstate.sync(proj) == [tid]
    assert [m["state"]["read_up_to"] for m in _reads(conn)] == [3]  # the two lines and the person's own


def test_marking_never_moves_back_or_fails(proj, run, shared):  # noqa: F811
    tid = _chat(proj, run)
    ticketchats.mark_read(proj, tid, chatstate.READER)
    assert ticketchats.mark_acted(proj, tid, at="2026-11-30T08:00:00Z") == 0
    assert ticketchats.mark_acted(proj, tid, line_id="nope") == 0
    assert ticketchats.mark_acted(proj, "t_missing99", at="2026-11-30T09:00:00Z") == 0
    assert _unread(proj, tid) == 0
