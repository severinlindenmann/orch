"""ORCH-189: the one Stuck rule (an old question, no news on a Working ticket, past the due date)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from orch import tickets

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def ticket(**kw):
    t = {"status": "open", "history": [{"at": iso(NOW - timedelta(hours=1)), "text": "x"}], "questions": []}
    t.update(kw)
    return t


def test_nothing_stuck():
    assert tickets.stuck_why(ticket(), NOW) is None
    assert tickets.stuck_why(ticket(status="active"), NOW) is None


def test_question_asked_at_counts():
    """A question made by orch ask has asked_at only (sent_at is set when it reaches a phone)."""
    q = {"id": "q1", "text": "?", "asked_at": iso(NOW - timedelta(hours=48))}
    assert tickets.stuck_why(ticket(status="waiting", questions=[q]), NOW) == "question"


def test_question_waiting_over_a_day():
    q = {"id": "q1", "text": "?", "sent_at": iso(NOW - timedelta(hours=25))}
    assert tickets.stuck_why(ticket(status="waiting", questions=[q]), NOW) == "question"
    fresh = dict(q, sent_at=iso(NOW - timedelta(hours=23)))
    assert tickets.stuck_why(ticket(status="waiting", questions=[fresh]), NOW) is None
    answered = dict(q, answer="yes")
    assert tickets.stuck_why(ticket(questions=[answered]), NOW) is None
    taken = dict(q, taken_back={"why": "no longer"})
    assert tickets.stuck_why(ticket(questions=[taken]), NOW) is None


def test_working_without_news_for_a_day():
    old = [{"at": iso(NOW - timedelta(hours=25)), "text": "x"}]
    assert tickets.stuck_why(ticket(status="active", history=old), NOW) == "quiet"
    six = [{"at": iso(NOW - timedelta(hours=7)), "text": "x"}]  # quiet (grey line) but not yet stuck
    assert tickets.stuck_why(ticket(status="active", history=six), NOW) is None
    assert tickets.stuck_why(ticket(status="open", history=old), NOW) is None


def test_past_due():
    local = datetime(2026, 11, 17, 12, 0)
    assert tickets.stuck_why(ticket(due="2026-11-16"), local) == "overdue"
    assert tickets.stuck_why(ticket(due="2026-11-17"), local) is None  # due today is not late yet
    assert tickets.stuck_why(ticket(due="2026-11-17T11:30"), local) == "overdue"
    assert tickets.stuck_why(ticket(due="2026-11-17T12:30"), local) is None
    assert tickets.stuck_why(ticket(due="bad"), local) is None


def test_finished_or_in_review_never_stuck():
    for status in ("done", "dropped", "review"):
        assert tickets.stuck_why(ticket(status=status, due="2020-01-01"), NOW) is None
    assert not tickets.overdue({"status": "done", "due": "2020-01-01"})


def test_finish_hint_says_nothing_for_a_pull_request_github_calls_merged(proj, monkeypatch):
    """ORCH-1212: the recorded state of the reference is old; GitHub's answer decides."""
    from orch import stuck

    url = "https://github.com/o/r/pull/7"
    t = {"id": "t_1", "key": "ORCH-1", "status": "review", "refs": [{"url": url, "status": "open"}]}
    for state, hint in (("OPEN", True), ("MERGED", False), (None, False)):
        monkeypatch.setattr(stuck.ghmerge, "checks", lambda u, s=state: {"state": s} if s else None)
        assert bool(stuck.finish_hint(proj, t)) is hint


def test_a_look_reads_the_pull_request_looked_at_longest_ago_first(proj, monkeypatch):
    """ORCH-6208: with more pull requests than fit in CHECK_EVERY, the same first ones were read each time."""
    from orch import stuck

    urls = [f"https://github.com/o/r/pull/{n}" for n in range(100, 100 + stuck.MAX_PULLS * 3)]
    monkeypatch.setattr(stuck, "_left_open", lambda root, ts: [({}, "gone", u) for u in urls])
    asked = []
    seen = {"state": "OPEN", "head": "a", "green": False}
    monkeypatch.setattr(stuck.ghmerge, "checks", lambda u: asked.append(u) or seen)
    for i in range(3):  # each look so late that every earlier answer is old again
        assert stuck.look(proj, [], now=1_000_000 + i * (stuck.CHECK_EVERY + 1)) == stuck.MAX_PULLS
    assert sorted(asked) == urls


PR, PR2 = "https://github.com/acme/app/pull/7", "https://github.com/acme/app/pull/8"


@pytest.fixture
def to_review(proj, run, new_ticket, monkeypatch):
    """Move a ticket with open pull requests to Review as a helper; gives its key and the next step."""
    from orch import stuck

    def go(*urls, queued=(), state="waiting", base="develop", draft=False):
        look = {"state": "OPEN", "base": base, "draft": draft}
        monkeypatch.setattr(stuck.ghmerge, "checks", lambda u: look)
        q = proj / ".orch" / "addons" / "pull-requests" / "queue.json"
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(json.dumps({"entries": [{"url": u, "state": state} for u in queued]}), encoding="utf-8")
        tid = new_ticket()
        for u in urls:
            assert run("ref", "add", tid, u)[0] == 0
        assert run("check", "add", tid, "Fix it")[0] == 0
        assert run("check", "done", tid, "c1", "--command", "pytest -q")[0] == 0  # Review wants proof
        code, out, err = run("ticket", "status", tid, "review", "--by", "agent:claude", "--json")
        assert code == 0, err
        t = json.loads(out)
        assert t["status"] == "review"
        return t.get("key") or t["id"], t.get("next_step")

    return go


@pytest.mark.parametrize("state", ["waiting", "running"])
def test_review_with_the_pull_request_in_the_queue_leaves_nothing_to_do(to_review, queue_on, state):
    """ORCH-5737: the helper that queued it is never sent past the queue."""
    _, hint = to_review(PR, queued=[PR], state=state)
    assert "nothing is left to do" in hint and "in the merge queue" in hint and PR in hint
    assert "orch " not in hint


@pytest.mark.parametrize("draft", [False, True])
def test_review_with_the_pull_request_not_in_the_queue_names_the_add_command(to_review, queue_on, draft):
    key, hint = to_review(PR, PR2, queued=[PR], draft=draft)
    assert hint.endswith(f"orch pull-requests queue add {PR2} --ticket {key}")
    assert "ref wait" not in hint and ("mark it ready" in hint) is draft


def test_review_with_a_pull_request_the_queue_put_out_names_the_add_command(to_review, queue_on):
    key, hint = to_review(PR, queued=[PR], state="out")
    assert hint.endswith(f"orch pull-requests queue add {PR} --ticket {key}")


def test_review_without_the_queue_says_wait_and_merge(to_review):
    key, hint = to_review(PR)
    assert hint == (
        f"the pull request is still open ({PR}). If the ticket says to merge it once its checks pass, "
        f"wait for them and merge it: orch ref wait {key} --merge"
    )


def test_review_with_a_base_the_queue_does_not_serve_says_wait_and_merge(to_review, queue_on):
    key, hint = to_review(PR, base="next")
    assert hint.endswith(f"orch ref wait {key} --merge")
    key, hint = to_review(PR, PR2, queued=[PR], base="next")
    assert hint.endswith(f"orch ref wait {key} {PR2} --merge")


def test_a_queue_that_does_not_answer_never_stops_the_move(to_review, queue_on):
    queue_on["merge_queue"]["read"] = ["no-such-command"]
    _, hint = to_review(PR)
    assert "ref wait" not in str(hint)
