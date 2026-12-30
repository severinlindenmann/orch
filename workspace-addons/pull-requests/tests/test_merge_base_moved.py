"""ORCH-6718 (#7328): the queue merges a pull request as a person's card said, and another merge lands in the
same seconds. GitHub then answers "try the merge again"; that is no refusal."""

import subprocess

import pytest

from orch_pull_requests import github

URL, HEAD = "https://github.com/acme/app/pull/12", "a" * 40
MOVED = "GraphQL: Base branch was modified. Review and try the merge again. (mergePullRequest)\n"


@pytest.fixture
def merge(monkeypatch):
    """merge(answers): merge_pr with these answers of GitHub ("" merged); (its result, calls, pauses)."""

    def go(answers):
        calls, slept, left = [], [], list(answers)

        def run(self, *args, timeout=60):
            calls.append(args)
            said = left.pop(0)
            return subprocess.CompletedProcess(args, 1 if said else 0, "", said)

        monkeypatch.setattr(github.GitHub, "_run", run)
        monkeypatch.setattr(github.time, "sleep", slept.append)
        gh = object.__new__(github.GitHub)
        return gh.merge_pr(URL, HEAD), calls, slept

    return go


def test_a_merge_that_meets_another_one_is_tried_again(merge):
    why, calls, slept = merge([MOVED, MOVED, ""])
    assert why == "" and slept == [3, 6]
    assert set(calls) == {("pr", "merge", URL, "--merge", "--match-head-commit", HEAD)}


def test_it_stops_after_a_few_tries(merge):
    why, calls, slept = merge([MOVED] * 9)
    assert why.startswith("GraphQL: Base branch was modified") and len(calls) == 4 and slept == [3, 6, 12]


@pytest.mark.parametrize(
    "said",
    [
        "GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)",
        "X Pull request acme/app#12 is not mergeable: the merge commit cannot be cleanly created.",
    ],
)
def test_any_other_answer_is_final_at_once(merge, said):
    why, calls, slept = merge([said, ""])
    assert why and len(calls) == 1 and slept == []
