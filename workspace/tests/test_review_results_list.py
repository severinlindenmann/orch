"""ORCH-4902 (owner picked A, 22 Dec): which finished tickets may stand in the one Review list that closes
with one click. In doubt a result stays its own card."""

import pytest

from orch import review, reviewer, tickets

BY = "human:tester"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def _finished(proj, run, new_ticket, title="Search field keeps its words", steps=1):
    tid = new_ticket(title)
    for n in range(1, steps + 1):
        assert run("check", "add", tid, f"Part {n} of the search field", "--by", BY)[0] == 0
        args = ("--command", "uv run pytest -q", "--summary", f"{n} passed")
        assert run("check", "done", tid, f"c{n}", *args, "--by", BY)[0] == 0
    tickets.set_summary(proj, tid, "Fixed, tests pass.", BY)
    assert run("ticket", "status", tid, "done", "--by", "agent:claude")[0] == 0
    assert tickets.load(proj, tid)["status"] == "review"
    return tid


def _listed(proj, tid):
    row = next(c for c in review.stack(proj) if c["id"] == f"core:review:{tid}")
    return row.get("closes_in_list")


def _edit(proj, tid, change):
    t = tickets.load(proj, tid)
    change(t)
    tickets.save(proj, t)


def test_a_finished_result_with_evidence_and_no_picture_is_listed(proj, run, new_ticket):
    tid = _finished(proj, run, new_ticket, steps=2)
    got = _listed(proj, tid)
    assert got["tested"] is True
    assert "1 passed" in got["got"]


def test_a_missing_point_of_the_evidence_check_keeps_its_own_card(proj, run, new_ticket):
    tid = _finished(proj, run, new_ticket, title="Fix the export of the sales data")
    row = next(c for c in review.stack(proj) if c["id"] == f"core:review:{tid}")
    assert row["card"]["left"]["tone"] == "warn"  # the result itself (a file or a link) is not on the ticket
    assert "closes_in_list" not in row


def test_the_mark_is_not_part_of_the_digest(proj, run, new_ticket, monkeypatch):
    tid = _finished(proj, run, new_ticket)
    before = review.check_digest(tickets.load(proj, tid), proj)
    monkeypatch.setattr(review, "closes_in_list", lambda *a: None)
    assert review.check_digest(tickets.load(proj, tid), proj) == before


def test_tested_is_said_only_when_a_check_ran(proj, run, new_ticket):
    tid = _finished(proj, run, new_ticket)
    note = [{"type": "note", "ref": "Counted by hand."}]
    _edit(proj, tid, lambda t: t["checklist"][0].update(evidence=note))
    assert _listed(proj, tid) == {"got": "Counted by hand.", "tested": False}


@pytest.mark.parametrize("folder", ["evidence", "artifacts"])
def test_a_picture_keeps_its_own_card(proj, run, new_ticket, folder):
    tid = _finished(proj, run, new_ticket)
    d = proj / ".orch" / "tickets" / tid / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "after.png").write_bytes(PNG)
    if folder == "evidence":
        ref = {"type": "file", "ref": f".orch/tickets/{tid}/evidence/after.png"}
        _edit(proj, tid, lambda t: t["checklist"][0]["evidence"].append(ref))
    assert _listed(proj, tid) is None


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t["checklist"].append({"id": "c9", "text": "Ship it", "done": False, "evidence": []}),
        lambda t: t["checklist"][0].update(evidence=[]),
        lambda t: t["checklist"][0].update(origin="change_request"),
        lambda t: t["checklist"][0]["evidence"][0].update(exit=1),
        lambda t: t.update(kind="draft"),
        lambda t: t.update(checklist=[]),
        lambda t: t.update(done_when="The flyer is printed in blue"),
    ],
    ids=[
        "open step",
        "no evidence",
        "sent back by you",
        "failed check",
        "draft",
        "no steps",
        "part not covered",
    ],
)
def test_what_is_not_plainly_done_keeps_its_own_card(proj, run, new_ticket, change):
    tid = _finished(proj, run, new_ticket)
    assert _listed(proj, tid)
    _edit(proj, tid, change)
    assert _listed(proj, tid) is None


def test_sent_back_by_a_reviewer_before_keeps_its_own_card(proj, run, new_ticket):
    tid = _finished(proj, run, new_ticket)
    reviewer.add_round(proj, tid)
    assert _listed(proj, tid) is None


def test_a_pull_request_not_merged_keeps_its_own_card(proj, run, new_ticket):
    t = {
        "id": "t_abcdef",
        "title": "Fix",
        "refs": [{"kind": "github-pr", "url": "https://github.com/acme/app/pull/12", "status": "open"}],
        "checklist": [
            {"text": "Fix it", "done": True, "evidence": [{"type": "command", "ref": "pytest", "exit": 0}]}
        ],
    }
    assert review.closes_in_list(t, review.check_card(t)) is None
    t["refs"][0]["status"] = "merged"
    assert review.closes_in_list(t, review.check_card(t)) == {"got": "Ran: pytest", "tested": True}
