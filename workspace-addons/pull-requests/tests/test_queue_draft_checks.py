"""A check from draft time that was run again never hides the newer green one of the same commit (#6504)."""

from __future__ import annotations

import json

import pytest
from test_github import REPO, URL, gh
from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import store

HEAD = "a" * 40
DRAFT, READY = 100, 200  # the run made while it was a draft, and the one made when it was marked ready


def _red_draft_check(monkeypatch, runs, jobs, head=HEAD):
    """gh shows only the check that started last: the draft run's summary, run again after the ready run's."""
    link = f"https://github.com/{REPO}/actions/runs/{DRAFT}/job/1"
    row = {"name": "summary", "bucket": "fail", "state": "FAILURE", "link": link, "workflow": "ci",
           "startedAt": "2026-12-24T18:00:45Z", "completedAt": "2026-12-24T18:00:50Z"}  # fmt: skip

    def answer(a):
        if a[:2] == ("pr", "checks"):
            return 1, json.dumps([row])
        if a[:2] == ("pr", "view"):
            return 0, json.dumps({"headRefOid": head})
        if "/jobs" in a[1]:
            return (0, json.dumps({"jobs": jobs})) if jobs is not None else (1, "")
        return (0, json.dumps({"workflow_runs": runs})) if runs is not None else (1, "")

    return gh(monkeypatch, answer)


def _run(rid, status="completed", workflow=7, sha=HEAD, event="pull_request"):
    return {
        "id": rid,
        "workflow_id": workflow,
        "status": status,
        "head_sha": sha,
        "event": event,
        "name": "ci",
    }


GREEN = [{"name": "summary", "status": "completed", "conclusion": "success"}]


def test_a_draft_time_check_run_again_does_not_hide_the_newer_green_one(monkeypatch):
    got = _red_draft_check(monkeypatch, [_run(DRAFT), _run(READY)], GREEN).own_checks(URL)
    assert got["failed"] == [] and got["pending"] == []
    assert got["hidden"] == ["summary"]  # the caller knows that GitHub itself still shows the old one


def test_while_the_newer_run_goes_on_the_check_is_running_not_red(monkeypatch):
    got = _red_draft_check(monkeypatch, [_run(DRAFT), _run(READY, "in_progress")], []).own_checks(URL)
    assert got["failed"] == [] and got["pending"] == ["summary"]


@pytest.mark.parametrize(
    "runs, jobs",
    [
        ([_run(DRAFT)], GREEN),  # there is no newer run
        ([_run(DRAFT), _run(READY)], [dict(GREEN[0], conclusion="failure")]),
        ([_run(DRAFT), _run(READY)], [dict(GREEN[0], conclusion="skipped")]),
        ([_run(DRAFT), _run(READY)], [dict(GREEN[0], name="light")]),  # the newer run has no such check
        ([_run(DRAFT), _run(READY)], None),  # GitHub did not say
        ([_run(DRAFT), _run(READY, workflow=8)], GREEN),  # another workflow with a job of the same name
        ([_run(DRAFT), _run(READY, sha="b" * 40)], GREEN),  # another commit
        ([_run(DRAFT), _run(READY, event="workflow_dispatch")], GREEN),  # started by hand
        ([_run(READY)], GREEN),  # the red run is not one of this commit
        ([_run(DRAFT), _run(READY), _run(300)], None),
        (None, GREEN),
    ],
)
def test_without_a_newer_green_one_of_the_same_check_it_stays_red(monkeypatch, runs, jobs):
    got = _red_draft_check(monkeypatch, runs, jobs).own_checks(URL)
    assert [x["name"] for x in got["failed"]] == ["summary"]


def test_such_a_pull_request_is_merged_only_through_a_group_of_its_own(ws):
    """Its hidden check was never read by the waiter, so its own checks alone never merge it."""
    store.add(ws, url(1), None, "agent:t", login="bot")
    hub = FakeGitHub({1: {}})
    hub.own_checks = lambda u: {"failed": [], "pending": [], "cancelled": [], "hidden": ["summary"]}
    r, calls = make(ws, hub, FakeGit())
    r.run()
    assert states(ws) == {1: "merged"}
    assert hub.direct == [] and len(calls) == 1  # one group run, no direct merge
