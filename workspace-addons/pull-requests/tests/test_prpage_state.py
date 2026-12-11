"""A pull request's checks, merge state and the word its ticket link shows (pure, no network)."""

import pytest
from prpage_util import gql_pr

from orch_pull_requests import prread, prstate


def run_(name, status="COMPLETED", conclusion="SUCCESS"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def test_parse_url():
    assert prstate.parse_url("https://github.com/acme/app/pull/12") == ("acme/app", 12)
    assert prstate.parse_url("https://github.com/acme/app/pull/12/") == ("acme/app", 12)
    assert prstate.parse_url("https://github.com/acme/app/issues/12") is None
    assert prstate.parse_url("https://evil.example/acme/app/pull/12") is None


@pytest.mark.parametrize(
    "nodes,word",
    [
        ([], "none"),
        ([run_("a"), run_("b", conclusion="SKIPPED")], "passed"),
        ([run_("a"), run_("b", status="IN_PROGRESS", conclusion=None)], "running"),
        ([run_("a", conclusion="FAILURE"), run_("b", status="QUEUED", conclusion=None)], "failed"),
        ([run_("a", conclusion="CANCELLED")], "failed"),
        ([run_("a", conclusion="TIMED_OUT")], "failed"),
        ([run_("a", conclusion="NEUTRAL")], "failed"),  # the core waiter never counts NEUTRAL as green
        ([{"__typename": "StatusContext", "context": "ci/x", "state": "PENDING"}], "running"),
        ([{"__typename": "StatusContext", "context": "ci/x", "state": "ERROR"}], "failed"),
        ([{"__typename": "StatusContext", "context": "ci/x", "state": "SUCCESS"}], "passed"),
    ],
)
def test_check_words(nodes, word):
    assert prstate.checks(nodes)["word"] == word


def test_unexpanded_matrix_job_is_left_out():
    c = prstate.checks([run_("test (${{ matrix.os }})", conclusion="SKIPPED")])
    assert c["word"] == "none" and c["passed"] == 0


def test_counts_and_failed_names():
    c = prstate.checks([run_("a"), run_("lint", conclusion="FAILURE"), run_("c", "QUEUED", None)])
    assert (c["passed"], c["failed"], c["running"], c["failed_names"]) == (1, 1, 1, ["lint"])


def test_only_the_newest_run_of_a_check_counts():
    old = {**run_("lint", conclusion="FAILURE"), "startedAt": "2026-11-19T08:00:00Z"}
    new = {**run_("lint"), "startedAt": "2026-11-19T09:00:00Z"}
    for order in ([old, new], [new, old]):  # GitHub's order is not the time order
        c = prstate.checks(order)
        assert (c["word"], c["failed"], c["passed"]) == ("passed", 0, 1)
    newest_bad = {**run_("lint", conclusion="FAILURE"), "startedAt": "2026-11-19T10:00:00Z"}
    assert prstate.checks([old, new, newest_bad])["word"] == "failed"


def test_the_same_name_in_two_workflows_is_two_checks():
    def wf(w, concl):
        return {**run_("test", conclusion=concl), "checkSuite": {"workflowRun": {"workflow": {"name": w}}}}

    assert prstate.checks([wf("ci", "SUCCESS"), wf("nightly", "FAILURE")])["word"] == "failed"


@pytest.mark.parametrize(
    "kw,merge,status",
    [
        ({}, "ready", "ready to merge"),
        ({"state": "MERGED"}, "merged", "merged"),
        ({"state": "CLOSED"}, "closed", "closed"),
        ({"draft": True}, "draft", "draft"),
        ({"mergeable": "CONFLICTING", "merge": "DIRTY"}, "conflict", "conflict"),
        ({"merge": "BEHIND"}, "behind", "behind"),
        ({"merge": "BLOCKED"}, "blocked", "blocked"),
        ({"merge": "UNKNOWN", "mergeable": "UNKNOWN"}, "unknown", "open"),
        ({"merge": "BLOCKED", "checks": [run_("a", conclusion="FAILURE")]}, "blocked", "checks failed"),
        ({"merge": "BLOCKED", "checks": [run_("a", "IN_PROGRESS", None)]}, "blocked", "checks running"),
    ],
)
def test_merge_and_status(kw, merge, status):
    r = prstate.row("acme/app", gql_pr(5, **kw))
    assert (r["merge"], r["status"]) == (merge, status)
    assert r["status"] in prstate.STATUS_WORDS and r["merge"] in prstate.MERGE_WORDS


def test_row_ignores_junk():
    assert prstate.row("acme/app", None) is None
    assert prstate.row("acme/app", {"number": "5"}) is None
    r = prstate.row("acme/app", {"number": 5})
    assert r["checks"]["word"] == "none" and r["status"] == "open"


def test_main_pr_is_the_newest_open_one():
    rows = [
        prstate.row("acme/app", gql_pr(3)),
        prstate.row("acme/app", gql_pr(9, state="MERGED")),
        prstate.row("acme/app", gql_pr(4, checks=[run_("a", conclusion="FAILURE")])),
    ]
    # ORCH-3275: the failing checks are named too, so the Chat card opens the failing one
    assert prstate.ext_of(rows) == {
        "pr": "#4",
        "checks": "Failed",
        "merge": "Ready to merge",
        "failed": ["a"],
    }
    assert prstate.ext_of([rows[1]]) == {"pr": "#9", "checks": "Passed", "merge": "Merged"}
    assert prstate.ext_of([]) is None


def test_a_check_with_a_conclusion_is_finished_although_github_says_in_progress():
    """22 Nov, group #2465: GitHub kept 'changes' in_progress with conclusion SUCCESS for 46 min."""
    node = {"__typename": "CheckRun", "name": "changes", "status": "IN_PROGRESS", "conclusion": "SUCCESS"}
    got = prstate.checks([node])
    assert got["word"] == "passed" and got["running"] == 0
    still = {"__typename": "CheckRun", "name": "changes", "status": "IN_PROGRESS", "conclusion": None}
    assert prstate.checks([still])["running"] == 1


def test_more_checks_than_one_page_never_show_passed():
    """ORCH-3824: contexts(first: 100) has a next page: a failed check past 100 may hide there."""
    pr = gql_pr(5)
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["pageInfo"] = {"hasNextPage": True}
    r = prstate.row("acme/app", pr)
    assert r["checks"]["word"] == "running" and r["status"] == "checks running"
    assert "pageInfo" in prread.FIELDS and "hasNextPage" in prread.FIELDS
