"""A pull request's own pull_request run was cancelled by a manual run on the same commit (ORCH-3396, #4264): its
checks look green (the newer manual run's), but GitHub's required checks count only the pull_request run. Before
a direct merge the queue runs that run again ONCE (never a new manual run) and says why; cancelled again, the pull
request is checked in a queue group of its own."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import github, required_checks, store

HEAD = f"{1:040d}"


class PrRuns(FakeGitHub):
    """runs: the newest pull_request run of each workflow on the head; a rerun turns it to `after`."""

    def __init__(self, prs, runs, after="queued"):
        super().__init__(prs)
        self.runs, self.after = runs, after
        self.reruns: list[tuple[str, int]] = []
        self.dispatched: list[str] = []
        self.refuse = False

    def pr_runs(self, repo, head):
        assert head == HEAD
        return [dict(r) for r in self.runs]

    def rerun_failed(self, repo, run):
        self.reruns.append((repo, run))
        if self.refuse:
            return False
        for r in self.runs:
            if r["id"] == run and self.after:
                r.update(status=self.after, conclusion="", attempt=r.get("attempt", 1) + 1)
        return True

    def workflow_run(self, *a):  # a new manual run must never be started
        self.dispatched.append(a)
        return True


def _ci(status="completed", conclusion="cancelled", run=500):
    return {"id": run, "workflow": "ci", "status": status, "conclusion": conclusion, "attempt": 1}


def _again(ws):
    store.set_state(ws, url(1), "waiting", _row(ws)["why"], not_before=0)


def _row(ws):
    return store.find(store.read(ws), url(1))


def test_a_cancelled_pull_request_run_is_run_again_once_and_the_why_names_the_required_check(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci(), {"id": 501, "workflow": "rules", "status": "completed",
                                         "conclusion": "success"}])  # fmt: skip
    lines = []
    r, _ = make(ws, gh, FakeGit(), log=lines.append)
    r.process(r.next_batch())
    assert gh.reruns == [("acme/app", 500)] and gh.dispatched == []
    row = _row(ws)
    assert row["state"] == "waiting" and row.get("tries", 0) == 0
    assert row["rerun_head"] == HEAD and row["rerun_runs"] == ["500"]
    assert "pull_request run of ci was cancelled" in row["why"]
    assert f"required check {required_checks.ROLLUP}" in row["why"] and "manual run" in row["why"]
    assert gh.direct == [] and gh.marks == []  # never merged on the manual run's green
    assert any("runs it again once" in x for x in lines)


def test_it_waits_while_the_rerun_runs_and_merges_when_it_is_green(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci()])
    r, _ = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    assert gh.runs[0]["status"] == "queued"
    _again(ws)
    r.process(r.next_batch())  # still running: waits again, no second rerun
    assert gh.reruns == [("acme/app", 500)] and states(ws)[1] == "waiting"
    assert "still runs" in _row(ws)["why"]
    gh.runs[0].update(status="completed", conclusion="success")
    _again(ws)
    r.process(r.next_batch())
    assert states(ws)[1] == "merged" and gh.reruns == [("acme/app", 500)] and gh.dispatched == []


def test_cancelled_again_it_is_checked_in_a_group_of_its_own_not_run_a_third_time(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci()], after="completed")  # the rerun is cancelled at once
    r, calls = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    gh.runs[0]["conclusion"] = "cancelled"
    _again(ws)
    r.process(r.next_batch())
    assert gh.reruns == [("acme/app", 500)]  # once per head
    assert gh.direct == [] and len(calls) == 1 and states(ws)[1] == "merged"  # merged through its own group


def test_a_refused_rerun_goes_to_a_group_of_its_own(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci(conclusion="timed_out")])
    gh.refuse = True
    r, calls = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    assert gh.reruns == [("acme/app", 500)] and len(calls) == 1 and states(ws)[1] == "merged"


def test_a_rerun_that_ends_red_is_not_merged_directly(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci()])
    r, calls = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    gh.runs[0].update(status="completed", conclusion="failure")
    _again(ws)
    r.process(r.next_batch())
    assert gh.direct == [] and len(calls) == 1  # checked in its own group, where the red check runs


def test_github_still_showing_the_cancelled_attempt_after_the_rerun_is_waited_for(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [_ci()], after="")  # GitHub has not shown the new attempt yet
    r, calls = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    _again(ws)
    r.process(r.next_batch())
    assert states(ws)[1] == "waiting" and "still runs" in _row(ws)["why"] and calls == []
    assert gh.reruns == [("acme/app", 500)]


@pytest.mark.parametrize("runs", [[_ci(conclusion="success")], None])
def test_green_pull_request_runs_or_no_answer_merge_directly_as_before(ws, runs):
    store.add(ws, url(1), None, "agent:t", login="bot")
    gh = PrRuns({1: {"fresh": True}}, [])
    gh.pr_runs = lambda repo, head: runs
    r, calls = make(ws, gh, FakeGit())
    r.process(r.next_batch())
    assert gh.reruns == [] and calls == [] and states(ws)[1] == "merged"


def test_pr_runs_keeps_only_the_newest_pull_request_run_of_each_workflow(monkeypatch):
    answer = {"workflow_runs": [
        {"id": 900, "name": "ci", "workflow_id": 1, "event": "workflow_dispatch", "status": "completed",
         "conclusion": "success"},
        {"id": 700, "name": "ci", "workflow_id": 1, "event": "pull_request", "status": "completed",
         "conclusion": "cancelled", "run_attempt": 2},
        {"id": 650, "name": "ci", "workflow_id": 1, "event": "pull_request", "status": "completed",
         "conclusion": "success"},
        {"id": 640, "name": "ci", "workflow_id": 3, "event": "pull_request", "status": "in_progress",
         "conclusion": None},
        {"id": 701, "name": "rules", "workflow_id": 2, "event": "pull_request", "status": "completed",
         "conclusion": "success"},
    ]}  # fmt: skip
    seen = []

    def run(*args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(answer), "")

    gh = github.GitHub.__new__(github.GitHub)
    monkeypatch.setattr(gh, "_run", run, raising=False)
    got = gh.pr_runs("acme/app", "a" * 40)
    assert got == [
        {"id": 640, "workflow": "ci", "status": "in_progress", "conclusion": "", "attempt": 1},
        {"id": 700, "workflow": "ci", "status": "completed", "conclusion": "cancelled", "attempt": 2},
        {"id": 701, "workflow": "rules", "status": "completed", "conclusion": "success", "attempt": 1},
    ]
    assert "event=pull_request" in seen[0][1]
    assert gh.pr_runs("acme/app", "not-a-sha") is None
