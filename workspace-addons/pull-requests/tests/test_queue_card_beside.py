"""A pull request that is only checked for a Merge card merges nothing, so it must not hold the line (ORCH-6768).

30 Dec: two such rounds of 27 and 14 minutes each held every other pull request while 14 waited. Now the next
group is built on the base branch and checked beside it, and merges without waiting for it."""

from __future__ import annotations

import time

import pytest
import test_queue_safety as qs
from orch import prwait
from test_queue_safety import Src, add, make, nothing_left_behind, states, url

from orch_pull_requests import runner, store

world = qs.world  # the same stand-in for GitHub, with real git


@pytest.fixture(autouse=True)
def groups_of_two(monkeypatch):
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)


def slow_card_round(w, seen: dict):
    """A waiter whose card-only round (merge=False) lasts until another group has ended, at most 5 s."""

    def waiter(u, before_merge, merge=True, stop=None):
        if not merge:
            end = time.monotonic() + 5
            while not seen.get("ended") and time.monotonic() < end:
                time.sleep(0.01)
            seen["merged_meanwhile"] = [n for n in (2, 3) if w.landed(n)]
        try:
            return prwait.run_one(u, merge, src=Src(w, u), before_merge=before_merge, stop=stop)
        finally:
            if merge:
                seen.setdefault("ended", []).append(u)

    return waiter


def test_others_are_merged_while_a_card_only_pull_request_is_checked(ws, world):
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3)
    store.only_check(ws, {url(1)})
    make(ws, world, waiter=slow_card_round(world, seen), logs=logs).run()
    assert seen["merged_meanwhile"] == [2, 3], logs
    assert states(ws) == {1: "out", 2: "merged", 3: "merged"}
    assert not world.landed(1)
    assert any(x.startswith("Next group beside") for x in logs), logs
    nothing_left_behind(ws, world)


def test_a_red_card_only_round_beside_a_group_blames_only_itself(ws, world):
    world.bad = {1}
    seen: dict = {}
    add(ws, 1, 2, 3)
    store.only_check(ws, {url(1)})
    make(ws, world, waiter=slow_card_round(world, seen)).run()
    assert states(ws) == {1: "out", 2: "merged", 3: "merged"}
    assert not any(r.get("tries") for r in store.read(ws) if r["number"] != 1)
    nothing_left_behind(ws, world)


def test_a_merge_said_during_the_round_waits_when_the_group_beside_moved_the_base(ws, world, monkeypatch):
    """The queue merges such a pull request itself; its green round was on the base before the other merged."""
    said: dict = {}
    calls: list = []
    monkeypatch.setattr(runner, "approved_merges", lambda root: said)
    monkeypatch.setattr(runner.Runner, "merge_said", lambda self, e, s, line: calls.append(1))
    seen: dict = {}
    inner = slow_card_round(world, seen)

    def waiter(u, before_merge, merge=True, stop=None):
        o = inner(u, before_merge, merge, stop)
        if not merge:  # the person says Merge while the round runs
            said["o/r#1"] = {"head": world.head(1), "card": "ORCH-9", "by": "p"}
            monkeypatch.setattr(runner, "pr_key", lambda u: "o/r#" + u.rsplit("/", 1)[1])
        return o

    add(ws, 1, 2, 3)
    store.only_check(ws, {url(1)})
    r = make(ws, world, waiter=waiter)
    r.sign_in()
    moved: list = []
    monkeypatch.setattr(runner.Runner, "retry", lambda self, rows, why, count=True: moved.append(str(why)))
    r.process(r.next_batch())
    assert not calls and any("develop moved while it was checked" in x for x in moved), moved


def test_a_fault_beside_a_card_only_round_keeps_its_green_result(ws, world, monkeypatch):
    real = runner.Runner.next_batch

    def broken(self, follow=None):
        if follow is not None:
            raise OSError("queue file locked")
        return real(self)

    monkeypatch.setattr(runner.Runner, "next_batch", broken)
    add(ws, 1)
    store.only_check(ws, {url(1)})
    logs: list[str] = []
    make(ws, world, logs=logs).run()
    assert states(ws) == {1: "out"} and not store.read(ws)[0].get("tries"), logs
    assert any("was checked green" in str(r.get("why")) for r in store.read(ws)), store.read(ws)
