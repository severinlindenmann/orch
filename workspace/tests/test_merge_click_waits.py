"""A Merge click that would throw a running queue group away is taken by the merge queue (ORCH-6770): nothing
is merged here, the answer is saved and says what happens next. Any other click merges at once, as before."""

import json
import subprocess

import pytest
import test_merge_card as mc
from test_merge_card import HEAD, ME, PR, _ask, _q

from orch import ghmerge, mergequeue, tickets

gh, tk = mc.gh, mc.tk
LINE = f"Your Merge is taken: {PR} goes in right after the group the merge queue is checking now."


@pytest.fixture
def queue(monkeypatch):
    asked = []
    monkeypatch.setattr(
        mergequeue.Queue, "take_click", lambda self, url, tid, head: asked.append((url, tid, head)) or LINE
    )
    return asked


def _click(run, tid):
    return run("review", "answer", tid, "q1", "--verdict", "ok", "--by", ME)


def test_a_taken_click_merges_nothing_saves_the_merge_and_says_so(tk, run, gh, queue):
    root, tid = tk
    assert _ask(run, tid)[0] == 0
    code, out, err = _click(run, tid)
    assert code == 0, out + err
    assert not gh.merges and queue == [(PR, tid, HEAD)]
    assert not [
        c for c in gh.calls if c[:3] == ["api", "-X", "POST"]
    ]  # the card named no review: none is added
    q = _q(root, tid)
    assert q["answer"] == "Merge" and q["decision"]["action"] == "approve" and q["decision"]["next"] == LINE
    assert LINE in out
    hist = [h["text"] for h in tickets.load(root, tid)["history"]]
    assert LINE in hist and not any(x.startswith("Merged the pull request") for x in hist)


def test_a_click_that_is_not_taken_merges_at_once(tk, run, gh, monkeypatch):
    monkeypatch.setattr(mergequeue.Queue, "take_click", lambda *a: "")
    root, tid = tk
    assert _ask(run, tid)[0] == 0
    assert _click(run, tid)[0] == 0
    assert len(gh.merges) == 1 and "next" not in _q(root, tid)["decision"]


def _merge(**kw):
    return ghmerge.merge(PR, HEAD, wait_for=lambda: LINE, **kw)


def test_the_persons_review_is_added_before_the_queue_goes_on(gh):
    """The queue cannot give the person's review: a card that said the click approves adds it now (#7365)."""
    assert _merge(add_review=True)["waits"] == LINE
    assert len([c for c in gh.calls if c[:3] == ["api", "-X", "POST"]]) == 1 and not gh.merges


def test_the_persons_own_pull_request_needs_no_review_of_theirs(gh):
    gh.author = "pat-gh"
    assert _merge(add_review=True)["waits"] == LINE
    assert not [c for c in gh.calls if c[:3] == ["api", "-X", "POST"]] and not gh.merges


def test_a_review_github_refuses_leaves_the_merge_to_github_as_before(gh):
    gh.review_err = "no"
    assert "waits" not in _merge(add_review=True)
    assert gh.merges


@pytest.mark.parametrize("what", ["state", "head", "checks"])
def test_the_queue_is_asked_only_when_everything_else_says_yes(gh, what):
    if what == "state":
        gh.state = "CLOSED"
    elif what == "head":
        gh.head = "b" * 40
    else:
        gh.rollup = [{"__typename": "CheckRun", "name": "test", "status": "IN_PROGRESS", "conclusion": ""}]
    asked = []
    with pytest.raises(ghmerge.Refused):
        ghmerge.merge(PR, HEAD, wait_for=lambda: asked.append(1) or LINE)
    assert not asked and not gh.merges


@pytest.mark.parametrize(
    "rc, out, want",
    [
        (0, json.dumps({"taken": True, "line": LINE}), LINE),
        (0, json.dumps({"taken": False, "line": ""}), ""),
        (0, json.dumps({"taken": False, "line": "Not taken."}), ""),
        (2, "", ""),  # a queue too old to know --on-click
        (2, json.dumps({"taken": True, "line": LINE}), ""),
        (0, "no json", ""),
        (0, "[]", ""),
        (0, json.dumps({"taken": True, "line": 3}), ""),
        (None, "", ""),  # no answer in time
    ],
)
def test_only_a_plain_yes_of_the_queue_holds_the_click(proj, queue_on, monkeypatch, rc, out, want):
    ran = []

    def fake(argv, **kw):
        ran.append(argv)
        if rc is None:
            raise subprocess.TimeoutExpired(argv, 60)
        return subprocess.CompletedProcess(argv, rc, out, "")

    monkeypatch.setattr(mergequeue.subprocess, "run", fake)
    assert mergequeue.Queue(proj).take_click(PR, "t_abc123", HEAD) == want
    assert ran[0][-8:] == ["queue", "add", PR, "--ticket", "t_abc123", "--on-click", HEAD, "--json"]


def test_without_a_merge_queue_nobody_is_asked(proj, monkeypatch):
    monkeypatch.setattr(mergequeue.addons, "active_manifests", lambda root: {})
    monkeypatch.setattr(mergequeue.subprocess, "run", lambda *a, **k: pytest.fail("asked"))
    assert mergequeue.Queue(proj).take_click(PR, "t_abc123", HEAD) == ""
