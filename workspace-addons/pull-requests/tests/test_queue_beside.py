"""The next group beside a part of a red group, not on top of it (ORCH-5336).

22 and 23 Dec: 29 groups were checked on top of a running one and 7 of them merged. When the group below was a
part of a group that had just been red (the suspects first, or a half), it ended red in 9 of 11 cases, and the
group on top was thrown away with it in 10 of 11: its members ran again, some of them 13 times. Beside such a
part the next group is built on the base branch itself: it merges when the part ends red, and goes back in line
without a try used only when the part merged first. Real git and the real core waiter, as in test_queue_overlap."""

from __future__ import annotations

import itertools
import time

import pytest
import test_queue_safety as qs
from orch import prwait
from test_queue_safety import Src, add, make, nothing_left_behind, out, states

from orch_pull_requests import runner, store

world = qs.world  # the same stand-in for GitHub, with real git


@pytest.fixture(autouse=True)
def groups_of_two(monkeypatch):
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)


def side_by_side(w, seen: dict):
    """A waiter that gives the next group time to be built while a group runs, and lets that next group wait
    until the first one's checks ended. seen['most']: most groups open at once; seen['ended']: in which order
    the waits ended."""
    ended = seen.setdefault("ended", [])

    def waiter(u, before_merge, merge=True, stop=None):
        end = time.monotonic() + 10
        if stop is None:  # a group that may get a next one: give it a moment to be built
            mine = list(w.groups).index(u) if u in w.groups else -1
            while len(w.groups) <= mine + 1 and time.monotonic() < end - 6:
                time.sleep(0.01)
        else:  # the next group: its checks end after those of the group it follows
            others = [x for x in w.open_groups() if x != u]
            while not stop() and any(x not in ended for x in others) and time.monotonic() < end:
                time.sleep(0.01)
        seen["most"] = max(seen.get("most", 0), len(w.open_groups()))
        try:
            return prwait.run_one(u, merge, src=Src(w, u), before_merge=before_merge, stop=stop)
        finally:
            ended.append(u)

    return waiter


def _groups_with(w, n: int) -> list[dict]:
    return [g for g in w.groups.values() if n in g["members"]]


def test_the_next_group_runs_beside_a_part_of_a_red_group_and_merges_when_the_part_is_red(ws, world):
    world.bad = {1}
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=side_by_side(world, seen), logs=logs).run()
    assert states(ws) == {1: "out", 2: "merged", 3: "merged", 4: "merged"}
    assert not world.landed(1) and all(world.landed(n) for n in (2, 3, 4))
    beside = [x for x in logs if x.startswith("Next group beside")]
    assert beside, logs
    # [3, 4] ran twice only: on top of [1, 2] (stopped when that was red), then beside the red part with #1,
    # where it merged although that part was red. On top of the part it would have been thrown away again.
    runs = _groups_with(world, 3)
    assert [g["members"] for g in runs] == [[3, 4], [3, 4]] and runs[-1]["state"] == "MERGED", world.groups
    part = next(g for g in world.groups.values() if g["members"] == [1])
    assert part["state"] == "CLOSED"
    # built on the base branch, not on the part's commit
    assert part["head"] not in out(world.bare, "rev-list", runs[-1]["head"]).split()
    assert seen["most"] == 2  # the part and the group beside it were checked at the same time
    rows = {r["number"]: r for r in store.read(ws)}
    assert not rows[3].get("tries") and not rows[4].get("tries")
    nothing_left_behind(ws, world)


def test_a_group_beside_a_part_that_merges_goes_back_in_line_without_a_try(ws, world):
    """The part was green after all: the base branch moved, so the group beside it was checked on an old base.
    It is not merged; it runs again from the new base, and no try is used."""
    world.bad = {2}
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    r = make(ws, world, waiter=side_by_side(world, seen), logs=logs)
    r.split = lambda red, failed, tests=None: [[red[0]], red[1:]]  # the innocent #1 is checked first
    r.run()
    assert states(ws) == {1: "merged", 2: "out", 3: "merged", 4: "merged"}
    assert all(world.landed(n) for n in (1, 3, 4)) and not world.landed(2)
    assert any("beside it merged first" in x for x in logs), logs
    assert any(x.startswith("Back in line, no try used") and "beside" in x for x in logs), logs
    # every merged group holds what merged before it: nothing landed on a base it was not checked on
    merged = [g for g in world.groups.values() if g["state"] == "MERGED"]
    for before, after in itertools.pairwise(merged):
        assert before["head"] in out(world.bare, "rev-list", after["head"]).split()
    rows = {r["number"]: r for r in store.read(ws)}
    assert not rows[3].get("tries") and not rows[4].get("tries")
    nothing_left_behind(ws, world)


def test_a_fresh_group_still_gets_the_next_one_on_top(ws, world):
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    make(ws, world, waiter=side_by_side(world, seen), logs=logs).run()
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}
    assert any(x.startswith("Next group on top of") for x in logs)
    assert not any(x.startswith("Next group beside") for x in logs)
    first, second = world.groups.values()
    assert first["head"] in out(world.bare, "rev-list", second["head"]).split()


def test_a_group_beside_a_part_whose_wait_broke_is_not_merged(ws, world):
    """Nothing is known about the part (its wait broke, it may have merged): the group beside it is never
    merged past it. It goes back in line and merges in a round of its own."""
    world.bad = {1}
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    inner = side_by_side(world, seen)
    broke = []

    def waiter(u, before_merge, merge=True, stop=None):
        if world.groups[u]["members"] == [1] and not broke:  # the part with #1: its wait breaks once
            broke.append(u)
            inner(u, None, False, stop)  # the group beside it is built meanwhile
            raise RuntimeError("a test hiccup")
        return inner(u, before_merge, merge, stop)

    make(ws, world, waiter=waiter, logs=logs).run()
    assert broke and any("beside it broke" in x for x in logs), logs
    beside = next(g for g in _groups_with(world, 3)[1:2])
    assert beside["state"] == "CLOSED", world.groups  # checked beside the part, not merged
    assert states(ws)[3] == states(ws)[4] == "merged" and not world.landed(1)
    nothing_left_behind(ws, world)


def test_a_group_beside_a_part_is_not_merged_when_the_base_branch_moved(ws, world, tmp_path):
    """The part ended red, but the base branch got a commit meanwhile (a merge nobody confirmed, a push): the
    group beside it was not checked on that commit and is not merged; it runs again from the new base."""
    world.bad = {1}
    seen: dict = {}
    logs: list[str] = []
    add(ws, 1, 2, 3, 4)
    inner = side_by_side(world, seen)
    pushed = []

    def waiter(u, before_merge, merge=True, stop=None):
        part = next(
            (x for x, g in world.groups.items() if g["members"] == [1] and g["state"] == "OPEN"), None
        )
        if stop is not None and part and not pushed:  # the group beside the part: the base moves under it
            work = tmp_path / "push"
            qs.git(tmp_path, "clone", "-q", "--branch", "develop", str(world.bare), str(work))
            (work / "other.txt").write_text("x\n", encoding="utf-8")
            qs.git(work, "add", "other.txt")
            qs.git(work, "commit", "-q", "-m", "somebody else")
            qs.git(work, "push", "-q", "origin", "develop")
            pushed.append(out(world.bare, "rev-parse", "develop"))
        return inner(u, before_merge, merge, stop)

    make(ws, world, waiter=waiter, logs=logs).run()
    assert pushed and any("develop moved while it was checked beside" in x for x in logs), logs
    assert states(ws) == {1: "out", 2: "merged", 3: "merged", 4: "merged"}
    for g in world.groups.values():  # whatever merged was built on the commit that was pushed
        if g["state"] == "MERGED":
            assert pushed[0] in out(world.bare, "rev-list", g["head"]).split(), world.groups
    nothing_left_behind(ws, world)


def test_a_round_that_starts_no_group_says_why_once(ws, world):
    logs: list[str] = []
    add(ws, 1, 2)
    r = make(ws, world, logs=logs)
    r.sign_in()
    for row in r.mine():
        store.set_state(ws, row["url"], "waiting", f"{row['url']} waits for its security review (ORCH-5).",
                        not_before=r.clock() + 600)  # fmt: skip
    assert r.next_batch() == [] and r.next_batch() == []
    said = [x for x in logs if x.startswith("No group")]
    assert said == ["No group starts: 2 in line: 2 x waits for its security review."], logs
