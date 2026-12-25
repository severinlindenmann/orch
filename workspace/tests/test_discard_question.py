"""ORCH-3069: `orch answer T q3 --discard`: the person settles an open question that no longer matters."""

import json

import pytest

from orch import runs_live, tickets
from orch.errors import Refused


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Weekly hours", "--json", "--by", "agent:x")
    assert code == 0
    tid = json.loads(out)["id"]
    code, out, err = run(
        "ask", tid, "Spesen?", "--option", "Yes", "--option", "No", "--recommend", "No", "--json",
        "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    return proj, tid, json.loads(out)["id"]


def test_a_person_discards_and_the_ticket_can_move_on(tk, run, monkeypatch):
    root, tid, qid = tk
    told, started = [], []
    monkeypatch.setattr(runs_live, "tell_discarded", lambda *a, **k: told.append((a, k)))
    monkeypatch.setattr(runs_live, "pass_answer", lambda *a, **k: started.append(a))
    monkeypatch.setattr(runs_live, "resume_soon", lambda *a, **k: started.append(a))
    assert tickets.load(root, tid)["waiting_on"] == {"kind": "question", "ref": qid}
    # the helper cannot finish while the question is open
    with pytest.raises(Refused, match="is not answered yet"):
        tickets._check_not_too_early(root, tickets.load(root, tid))
    code, out, err = run("answer", tid, qid, "--discard", "--by", "human:pat")
    assert code == 0, out + err
    assert out.startswith(f"Discarded {qid}. The helper is told")
    t = tickets.load(root, tid)
    q = t["questions"][0]
    assert q["taken_back"]["by"] == "human:pat" and q["taken_back"]["reason"] == tickets.DISCARDED
    assert q["answer"] == tickets.TAKEN_BACK + tickets.DISCARDED
    assert t["waiting_on"] is None and t["status"] != "waiting"
    assert tickets._open_questions(t) == []
    tickets._check_not_too_early(root, t)  # no refusal any more
    assert json.loads(run("needs", "--json")[1]) == []
    # the helper is told; none is started for a discard (ORCH-3443)
    assert len(told) == 1 and told[0][0][1] == tid and told[0][0][2]["id"] == qid
    assert started == []
    # a second discard changes nothing; an answer after it is refused
    code, out, _ = run("answer", tid, qid, "--discard", "--by", "human:pat")
    assert code == 0 and out.startswith(f"{qid} was already discarded.")
    assert len(told) == 1
    code, out, err = run("answer", tid, qid, "Yes", "--by", "human:pat")
    assert code != 0 and "This question was taken back: Discarded by the person" in out + err


def test_only_a_person_discards(tk):
    root, tid, qid = tk
    with pytest.raises(Refused, match="Only the person discards a question"):
        tickets.discard(root, tid, qid, "agent:x")
    assert tickets.load(root, tid)["questions"][0]["answer"] is None


def test_refusals(tk, run):
    root, tid, qid = tk
    code, out, err = run("answer", tid, qid, "Yes", "--discard", "--by", "human:pat")
    assert code != 0 and "--discard goes without an answer" in out + err
    code, out, err = run("answer", tid, qid, "--by", "human:pat")
    assert code != 0 and "Give the answer" in out + err
    code, out, err = run("answer", tid, "q9", "--discard", "--by", "human:pat")
    assert code != 0 and "has no question q9" in out + err
    assert run("answer", tid, qid, "Yes", "--by", "human:pat")[0] == 0
    code, out, err = run("answer", tid, qid, "--discard", "--by", "human:pat")
    assert code != 0 and "already answered" in out + err


def test_a_discard_from_a_page_refuses_a_question_that_changed_after_it_was_shown(tk, run):
    """ORCH-5522: a page's Discard names the question as it was shown (its digest), as an answer does; a
    question its helper changed meanwhile is not discarded unseen."""
    root, tid, qid = tk
    shown = tickets.question_digest(tickets.load(root, tid)["questions"][0])

    def edit(ticket):
        ticket["questions"][0]["text"] = "Spesen and the car?"
        return ticket["questions"][0]

    tickets.apply_op(root, tid, edit, by="agent:x")
    code, out, err = run("answer", tid, qid, "--discard", "--question-digest", shown, "--by", "human:pat")
    assert code != 0 and f"{qid} changed after it was shown" in out + err
    assert tickets.load(root, tid)["questions"][0]["answer"] is None, "still open"
    code, out, err = run(
        "answer", tid, qid, "--discard", "--question-digest", "nonsense", "--by", "human:pat"
    )
    assert code != 0 and "changed or can't be checked" in out + err
    assert tickets.load(root, tid)["questions"][0]["answer"] is None
    # the question as it is now: discarded; and a discard with no page behind it (the CLI) needs no digest
    now = tickets.question_digest(tickets.load(root, tid)["questions"][0])
    code, out, err = run("answer", tid, qid, "--discard", "--question-digest", now, "--by", "human:pat")
    assert code == 0 and out.startswith(f"Discarded {qid}."), out + err


def test_a_discard_starts_no_helper_and_leaves_one_line_for_its_next_run(tk, run, monkeypatch):
    """ORCH-3443 (owner, 8 Dec): a discarded question starts no helper; the helper finds one line in
    its input."""
    from orch import runs

    root, tid, qid = tk
    starts = []
    monkeypatch.setattr(runs, "start", lambda *a, **k: starts.append(a))
    monkeypatch.setattr(runs_live, "resume_soon", lambda *a, **k: starts.append(a))
    code, out, err = run("answer", tid, qid, "--discard", "--by", "human:pat")
    assert code == 0, out + err
    assert starts == []
    waiting = runs.undelivered(root, tid)
    assert len(waiting) == 1
    assert f"discarded your question {qid}" in waiting[0]["text"] and "Do not act on it" in waiting[0]["text"]


def test_the_line_of_a_discard_is_no_input_that_automation_starts_a_helper_for(tk, run):
    """ORCH-3443: automation starts a helper for every id in human_pending_ids. The line of a discard waits
    for the next run and is not in that list; what the person writes afterwards is."""
    from orch import runs

    root, tid, qid = tk
    assert run("answer", tid, qid, "--discard", "--by", "human:pat")[0] == 0
    st = json.loads(run("run", "status", tid, "--json")[1])
    assert st["pending"] == 1 and st["human_pending_ids"] == []
    assert len(runs.undelivered(root, tid)) == 1
    item = runs_live.send(root, tid, "human:pat", "Go on with the second part")
    assert json.loads(run("run", "status", tid, "--json")[1])["human_pending_ids"] == [item["id"]]
