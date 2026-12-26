"""ORCH-6264: GitHub does not answer while the Merge card is made: the queue tries again until it exists."""

from __future__ import annotations

import pytest
from orch import ghmerge
from test_queue import FakeGit, FakeGitHub, make, states, url
from test_queue_alone import add

from orch_pull_requests import runner, store

CI = {"files": [".github/workflows/ci.yml"]}
TIMEOUT = (
    'GitHub did not show the pull request: Post "https://api.github.com/graphql": '
    "dial tcp: operation timed out. Open the pull request and merge it there."
)


def asks(*fails, then=None):
    """An ask that raises each of fails in turn and then makes the card; .calls counts the tries."""
    left = list(fails)

    def ask(root, tid, u):
        ask.calls += 1
        if then is not None:
            then()
        if left:
            raise left.pop(0)
        ask.cards += 1
        return "ORCH-9"

    ask.calls = ask.cards = 0
    return ask


class PushedGit(FakeGit):
    """git sees the same head GitHub does, also after a push."""

    def __init__(self, gh):
        super().__init__()
        self.gh = gh

    def fetch(self, base, nums):
        return super().fetch(base, nums) | {str(n): self.gh.pr(url(n))["headRefOid"] for n in nums}


def row(ws):
    return store.find(store.read(ws), url(1))


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError(TIMEOUT),
        ghmerge.GitHubUnreachable("GitHub did not answer in time. Try again in a minute."),
    ],
)
def test_one_time_out_is_followed_by_one_card(ws, error):
    add(ws, 1, ticket="t_abc123")
    ask = asks(error)
    r, calls = make(ws, FakeGitHub({1: CI}), FakeGit(), ask=ask)
    r.run()
    assert (ask.calls, ask.cards) == (2, 1) and states(ws) == {1: "out"}
    assert "a person merges it with the Merge card on ORCH-9" in row(ws)["why"]
    assert len(calls) == 1  # its group is not checked a second time


def test_it_keeps_trying_and_uses_up_no_tries(ws):
    add(ws, 1, ticket="t_abc123")
    ask = asks(*[RuntimeError(TIMEOUT)] * (runner.MAX_TRIES + 3))
    lines = []
    r, _ = make(ws, FakeGitHub({1: CI}), FakeGit(), ask=ask, log=lines.append)
    r.run()
    assert ask.cards == 1 and states(ws) == {1: "out"} and "Merge card on ORCH-9" in row(ws)["why"]
    assert len([x for x in lines if "was not made" in x]) == 1  # said once, not every try


@pytest.mark.parametrize(
    "change,state,words",
    [
        ({"state": "MERGED"}, "merged", "is merged already"),
        ({"state": "CLOSED"}, "out", "is closed"),
    ],
)
def test_it_stops_once_the_pull_request_is_merged_or_closed(ws, change, state, words):
    add(ws, 1, ticket="t_abc123")
    gh = FakeGitHub({1: dict(CI)})
    ask = asks(RuntimeError(TIMEOUT), then=lambda: gh.prs[1].update(change))
    r, _ = make(ws, gh, FakeGit(), ask=ask)
    r.run()
    assert (ask.calls, ask.cards) == (1, 0) and states(ws) == {1: state} and words in row(ws)["why"]


def test_a_new_head_is_checked_again_before_its_card(ws):
    add(ws, 1, ticket="t_abc123")
    gh = FakeGitHub({1: dict(CI)})

    def push():
        gh.prs[1]["head"] = "f" * 40

    ask = asks(RuntimeError(TIMEOUT), then=push)
    r, calls = make(ws, gh, PushedGit(gh), ask=ask)
    r.run()
    assert len(calls) == 2 and ask.cards == 1 and states(ws) == {1: "out"}
    assert ("f" * 40, "Checked green in a queue group on top of develop") in gh.marks


def test_github_silent_on_the_retry_waits_for_the_next_one(ws):
    add(ws, 1, ticket="t_abc123")
    gh = FakeGitHub({1: CI})
    ask = asks(RuntimeError(TIMEOUT))
    r, _ = make(ws, gh, FakeGit(), ask=ask)
    r.process(r.next_batch())
    seen, gh.pr = gh.pr, lambda u: None
    r.clock = lambda: 10_000.0
    assert r.next_batch() == []
    assert ask.calls == 1 and states(ws) == {1: "waiting"}
    gh.pr = seen
    r.clock = lambda: 20_000.0
    r.next_batch()
    assert ask.cards == 1 and states(ws) == {1: "out"}


def test_the_look_beside_a_running_group_makes_the_card_too(ws):
    add(ws, 1, ticket="t_abc123")
    ask = asks(RuntimeError(TIMEOUT))
    r, _ = make(ws, FakeGitHub({1: CI}), FakeGit(), ask=ask)
    r.process(r.next_batch())
    r.side_look()
    assert ask.calls == 1  # not before its pause is over
    r.clock = lambda: 10_000.0
    r.side_look()
    assert ask.cards == 1 and states(ws) == {1: "out"}


def test_a_card_that_was_written_although_the_call_timed_out_is_not_made_twice(ws):
    from orch import tickets

    t = tickets.create(ws, "A change", by="agent:t")
    add(ws, 1, ticket=t["id"])
    gh = FakeGitHub({1: CI})

    def ask(root, tid, u):
        ask.calls += 1

        def op(doc):
            doc.setdefault("questions", []).append(
                {
                    "id": "q1",
                    "text": "Merge?",
                    "answer": "Merge",
                    "action": {"merge": u, "head": f"{1:040d}"},
                    "card": {"kind": "link", "open": u, "ok_label": "Merge"},
                }
            )

        tickets.apply_op(root, tid, op, by="agent:t")
        raise RuntimeError(TIMEOUT)

    ask.calls = 0
    r, _ = make(ws, gh, FakeGit(), ask=ask)
    r.run()
    assert ask.calls == 1 and states(ws) == {1: "out"} and "Merge card on" in row(ws)["why"]


def test_a_refusal_that_is_no_time_out_is_not_tried_again(ws):
    add(ws, 1, ticket="t_abc123")
    ask = asks(RuntimeError("the ticket file is locked"))
    r, _ = make(ws, FakeGitHub({1: CI}), FakeGit(), ask=ask)
    r.run()
    assert ask.calls == 1 and states(ws) == {1: "out"} and "no Merge card" in row(ws)["why"]
