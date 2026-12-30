"""ORCH-6726. What a group costs of this computer's GitHub write limit: no needless write, the clean-up last."""

from __future__ import annotations

import pytest
import test_queue as tq
import test_queue_safety as qs
from test_queue_alone import CI
from test_queue_safety import add, make, url

from orch_pull_requests import runner, store

world = qs.world


def test_what_a_group_costs_in_writes(ws, world):
    took: list[tuple[str, str]] = []
    add(ws, 1, 2)
    make(ws, world, take=lambda kind, what: took.append((kind, what.split()[-2])) or True).run()
    assert took == [("other", "push"), ("pr", "group"), ("other", "delete")]  # (this GitHub takes no marks)


def test_a_proof_group_is_marked_first_and_tidied_last_without_a_close(ws):
    store.add(ws, url(3), None, "agent:t", login="bot", base="develop")
    gh, took = tq.FakeGitHub({3: dict(CI)}), []
    r, _ = tq.make(ws, gh, tq.FakeGit(), ask=lambda *a: "ORCH-9")
    r._take = lambda kind, what: took.append(what.split()[1]) or True
    r.run()
    assert took == ["push", "group", "mark", "delete"]  # was: push, mark, group, close, delete, mark
    assert gh.marks == [(f"{3:040d}", "Checked green in a queue group on top of develop")]
    assert gh.closed == [] and len(gh.deleted) == 1 and store.groups(ws) == []


def test_a_branch_github_does_not_delete_has_its_pull_request_closed(ws):
    gh = tq.FakeGitHub({1: {}})
    gh.delete_branch = lambda repo, branch: False
    r, _ = tq.make(ws, gh, tq.FakeGit())
    u = f"https://github.com/{tq.REPO}/pull/500"
    store.change_group(ws, tq.REPO, "orch-queue/develop-1", url=u)
    r.tidy()
    r.tidy()
    assert gh.closed == [u] and store.groups(ws)[0]["tries"] == 2


@pytest.mark.parametrize("waiting", [True, False])
def test_the_clean_up_leaves_room_for_the_next_group(ws, waiting):
    asked = []
    r, _ = tq.make(ws, tq.FakeGitHub({1: {}}), tq.FakeGit())
    r._take, r._limit_take = None, lambda kind, what, **how: asked.append(how) or False
    for n in (1, 2):
        store.change_group(ws, tq.REPO, f"orch-queue/develop-{n}")
    if waiting:
        store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    r.tidy()
    assert len(asked) == 1 and len(store.groups(ws)) == 2  # no room for one is no room for the next
    assert (asked[0].get("helper"), asked[0].get("wait")) == (
        (True, runner.TIDY_WAIT_SECS) if waiting else (None, None)
    )
