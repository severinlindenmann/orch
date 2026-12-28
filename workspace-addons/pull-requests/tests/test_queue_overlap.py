"""The next group while one runs (ORCH-432): built on top of the running group's commit, checked at the same time,
merged only after the group before it merged. Real git and the real core waiter, as in test_queue_safety."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import test_queue_safety as qs
from orch import prwait
from test_queue_safety import Src, add, make, nothing_left_behind, out, states

from orch_pull_requests import runner, store

world = qs.world  # the same stand-in for GitHub, with real git


@pytest.fixture(autouse=True)
def groups_of_two(monkeypatch):
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)


def overlapping(w, seen: dict):
    """A waiter that gives the next group time to be built while a group runs, and lets a group on top of
    another wait until that one ended (stopped, or merged). seen['most']: most groups open at once."""

    def waiter(u, before_merge, merge=True, stop=None):
        end = time.monotonic() + 10
        if stop is None:  # a group that may get one on top of it: give it a moment to be built
            mine = list(w.groups).index(u) if u in w.groups else -1
            # up to 4 s: a busy shared Mac took longer than 0.5 s to build it (flaky in the local group check)
            while len(w.groups) <= mine + 1 and time.monotonic() < end - 6:
                time.sleep(0.01)
        else:  # on top of another: wait until that one ended
            while not stop() and any(g["state"] == "OPEN" for x, g in w.groups.items() if x != u):
                if time.monotonic() > end:
                    break
                time.sleep(0.01)
        seen["most"] = max(seen.get("most", 0), len(w.open_groups()))
        return prwait.run_one(u, merge, src=Src(w, u), before_merge=before_merge, stop=stop)

    return waiter


def _config(ws: Path, text: str) -> None:
    (ws / ".orch" / "config.toml").write_text(text, encoding="utf-8")


def test_the_next_group_is_checked_on_top_of_the_running_one(ws, world):
    seen: dict = {}
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=overlapping(world, seen)).run()
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    first, second = world.groups.values()
    assert first["members"] == [1, 2] and second["members"] == [3, 4]
    assert seen["most"] == 2  # both groups' checks ran at the same time
    # built on the first group's own commit, not on develop after it merged
    parents = out(world.bare, "rev-list", "--parents", "-n", "1", second["head"]).split()
    assert out(world.bare, "merge-base", first["head"], second["head"]) == first["head"]
    assert first["head"] in out(world.bare, "rev-list", second["head"]).split() and len(parents) >= 2
    assert all(world.landed(n) for n in (1, 2, 3, 4))
    nothing_left_behind(ws, world)


def test_a_merged_group_is_written_down_while_the_one_on_top_still_runs(ws, world):
    seen: dict = {}
    inner = overlapping(world, seen)

    def waiter(u, before_merge, merge=True, stop=None):
        if stop is not None:  # the group on top: its checks still run when the first one has merged
            end = time.monotonic() + 8
            while time.monotonic() < end and [states(ws).get(n) for n in (1, 2)] != ["merged"] * 2:
                time.sleep(0.01)
            seen["early"] = [states(ws).get(n) for n in (1, 2)]
        return inner(u, before_merge, merge, stop)

    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=waiter, logs=logs).run()
    assert seen["early"] == ["merged", "merged"]
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    assert len([x for x in logs if x.startswith("Merged ")]) == 4  # each written down once
    nothing_left_behind(ws, world)


def test_a_red_group_stops_the_one_on_top_and_costs_it_no_try(ws, world):
    world.bad = {1}
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=overlapping(world, seen), logs=logs).run()
    assert any(x.startswith("Next group on top of") for x in logs)
    assert any("before it was not merged" in x for x in logs), logs
    assert states(ws) == {1: "out", 2: "merged", 3: "merged", 4: "merged"}
    assert not world.landed(1) and all(world.landed(n) for n in (2, 3, 4))
    rows = {r["number"]: r for r in store.read(ws)}
    assert not rows[3].get("tries") and not rows[4].get("tries")  # stopped on top of a red group: no try
    nothing_left_behind(ws, world)


def members(w) -> list[list[int]]:
    return [g["members"] for g in w.groups.values()]


def test_a_group_red_on_top_of_a_merged_one_is_split_not_run_again(ws, world):
    """ORCH-4833: the group before it merged, so its red result holds for develop: no second run of [3, 4]."""
    world.bad = {3}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=overlapping(world, {}), logs=logs).run()
    assert members(world) == [[1, 2], [3, 4], [3], [4]], logs
    assert states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "merged"}
    assert not world.landed(3)
    nothing_left_behind(ws, world)


def test_one_red_on_top_of_a_merged_group_leaves_the_queue(ws, world):
    """ORCH-4833: a group of one has nothing to split: its red run on top of the merged group counts."""
    world.bad = {3}
    add(ws, 1, 2, 3)
    make(ws, world, waiter=overlapping(world, {})).run()
    assert members(world) == [[1, 2], [3]]
    assert states(ws) == {1: "merged", 2: "merged", 3: "out"}
    assert "failed" in store.find(store.read(ws), qs.url(3))["why"]
    nothing_left_behind(ws, world)


def red_first(w):
    """A waiter in which the group on top is red before the group below it ended."""
    top_red = threading.Event()

    def waiter(u, before_merge, merge=True, stop=None):
        if stop is None and w.groups[u]["members"] == [1, 2]:
            assert top_red.wait(20)
        o = prwait.run_one(u, merge, src=Src(w, u), before_merge=before_merge, queue=True, stop=stop)
        if stop is not None:
            assert o.status == "checks failed", o.line
            top_red.set()
        return o

    return waiter


def test_red_on_top_waits_for_the_group_before_it_to_merge(ws, world):
    world.bad = {3}
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=red_first(world)).run()
    assert members(world) == [[1, 2], [3, 4], [3], [4]]
    assert states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "merged"}
    nothing_left_behind(ws, world)


def test_red_on_top_of_a_group_that_fails_goes_back_without_a_try(ws, world, monkeypatch):
    """ORCH-4833: the lower group failed, so the red above it may be its fault: back in line, as before."""
    world.bad = {1, 3}
    logs: list[str] = []
    back: list[list[str]] = []
    real = store.back_to_front

    def spy(root, urls, why, *a, **k):
        if "on top of another group" in why:
            back.append(list(urls))
            rows = {r["url"]: r for r in store.read(root)}
            assert not any(rows[u].get("tries") for u in urls)
        return real(root, urls, why, *a, **k)

    monkeypatch.setattr(store, "back_to_front", spy)
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=red_first(world), logs=logs).run()
    assert back and back[0] == [qs.url(3), qs.url(4)], logs
    assert members(world)[:2] == [[1, 2], [3, 4]]
    assert states(ws) == {1: "out", 2: "merged", 3: "out", 4: "merged"}
    nothing_left_behind(ws, world)


def test_one_red_on_top_that_got_a_new_commit_is_checked_again(ws, world, monkeypatch):
    """Its red run was for the old commit: it is not thrown out for it."""
    world.bad = {3}
    add(ws, 1, 2, 3)
    r = make(ws, world, waiter=overlapping(world, {}))
    real = r.red_on_top

    def pushed():
        if world.bad:  # the fix is pushed before the red group is judged
            world.bad = set()
            old = world.head(3)
            tree = out(world.bare, "rev-parse", f"{old}^{{tree}}")
            new = out(world.bare, "commit-tree", tree, "-p", old, "-m", "fix")
            out(world.bare, "update-ref", "refs/pull/3/head", new)
        real()

    monkeypatch.setattr(r, "red_on_top", pushed)
    r.run()
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged"}
    nothing_left_behind(ws, world)


def test_an_error_while_splitting_the_group_on_top_leaves_nobody_running(ws, world):
    world.bad = {3}
    add(ws, 1, 2, 3, 4)
    r = make(ws, world, waiter=overlapping(world, {}))
    real, hit = r.split, []

    def broken(*a, **k):
        if not hit:
            hit.append(1)
            raise RuntimeError("a test hiccup")
        return real(*a, **k)

    r.split = broken
    r.run()
    assert hit and states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "merged"}
    nothing_left_behind(ws, world)


def test_red_on_top_of_a_part_the_last_runner_left_is_split_too(ws, world):
    """ORCH-4833 with ORCH-4929: the next runner goes on with the left part, and a group red on top of that one is
    judged as well, also with nobody else in line: before, its members stayed "running" when the runner ended."""
    add(ws, 1, 2, 3, 4)
    first = make(ws, world, waiter=overlapping(world, {}))
    first.sign_in()
    left = first.next_batch()  # stopped here, while it checked this part of a red group
    assert [e["number"] for e in left] == [1, 2]
    store.set_red_memory(ws, "split", left[0]["repo"], left[0]["base"], {"parts": [left]})
    world.bad = {3}
    make(ws, world, waiter=overlapping(world, {})).run()
    # ORCH-5336: beside a part, not on top of it: that part merged, so the red one is judged again on the new base
    assert members(world) == [[1, 2], [3, 4], [3, 4], [3], [4]]
    assert states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "merged"}
    nothing_left_behind(ws, world)


def test_overlap_off_checks_one_group_at_a_time(ws, world):
    _config(ws, "[pull_requests]\noverlap = false\n")
    seen: dict = {}
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=overlapping(world, seen)).run()
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    assert seen["most"] == 1
    nothing_left_behind(ws, world)


def test_trouble_with_the_group_on_top_uses_no_try(ws, world):
    seen: dict = {}
    add(ws, 1, 2, 3, 4)
    r = make(ws, world, waiter=overlapping(world, seen))
    real = r.make_git
    built = []

    def flaky(repo):
        g = real(repo)
        if r._ahead is not None and not built:  # the first group on top of another cannot be built
            built.append(1)

            def broken(*a, **k):
                raise store.Refused("git build failed: a test hiccup")

            g.build = broken
        return g

    r.make_git = flaky
    r.run()
    assert built and states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    rows = {x["number"]: x for x in store.read(ws)}
    assert not rows[3].get("tries") and not rows[4].get("tries")


def test_a_lone_pull_request_first_in_line_is_never_passed_by_groups_on_top(ws, world, monkeypatch):
    """ORCH-545, 20 Nov: a pull request that runs alone was skipped by every group built on top of a running
    one; with a group always running it waited 9.5 h. First in line, it stops the stacking and runs next.
    ORCH-5215: one that is due when the round starts takes that round itself, so here #3 becomes a lone one
    (a push that changes CI) while the first group runs."""
    real = runner.Runner.lone_reason
    monkeypatch.setattr(
        runner.Runner,
        "lone_reason",
        lambda self, v, proof: (
            "it changes CI" if v.get("number") == 3 and world.groups else real(self, v, proof)
        ),
    )
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=overlapping(world, seen), logs=logs).run()
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    members = [g["members"] for g in world.groups.values()]
    assert members[:2] == [[1, 2], [3]], members  # nothing built on top of [1, 2] past it
    assert any("is first in line: waits until the running groups end" in x for x in logs), logs
    nothing_left_behind(ws, world)


def test_the_list_line_says_why_the_lone_one_waits(ws, world, monkeypatch):
    real = runner.Runner.lone_reason
    monkeypatch.setattr(
        runner.Runner,
        "lone_reason",
        lambda self, v, proof: "it changes CI" if v.get("number") == 3 else real(self, v, proof),
    )
    add(ws, 3, 4)
    r = make(ws, world)
    r.sign_in()
    repo = store.read(ws)[0]["repo"]
    lead = runner.Lead(
        repo=repo, base="develop", url="https://github.com/o/r/pull/99", sha="0" * 40, done=threading.Event()
    )
    assert r.next_batch(follow=lead) == []
    rows = {x["number"]: x for x in store.read(ws)}
    assert rows[3]["state"] == "waiting" and rows[3]["why"].startswith("first in line: waits until")
    assert rows[4]["state"] == "waiting"  # not stacked past it


def test_a_lone_pull_request_not_due_lets_the_next_group_go_on_top(ws, world, monkeypatch):
    """ORCH-1377: a lone one whose turn has not come (it ran within the last two rounds) no longer stops every
    group on top; once due (test above) it stops the stacking and runs next, alone on top of develop."""
    real = runner.Runner.lone_reason
    monkeypatch.setattr(
        runner.Runner,
        "lone_reason",
        lambda self, v, proof: "it changes CI" if v.get("number") == 3 else real(self, v, proof),
    )
    add(ws, 3, 4)
    r = make(ws, world)
    r.sign_in()
    r._since_lone = 0
    repo = store.read(ws)[0]["repo"]
    lead = runner.Lead(
        repo=repo, base="develop", url="https://github.com/o/r/pull/99", sha="0" * 40, done=threading.Event()
    )
    assert [e["number"] for e in r.next_batch(follow=lead)] == [4]
    rows = {x["number"]: x for x in store.read(ws)}
    assert rows[3]["state"] == "waiting" and rows[3]["why"] == runner.LONE_TURN
