"""A group that can no longer merge ends at once (25 Dec: #6548 waited half an hour for one queued check although
two of its members had new commits), and `queue remove` of a member being checked ends its group instead of refusing.
Real git and the runner's own wait (orch.prwait), as in test_queue_safety."""

from __future__ import annotations

import pytest
import test_queue as tq
import test_queue_flaky as fl
import test_queue_safety as qs
from orch import prwait
from test_queue_safety import Src, add, git, nothing_left_behind, out, states, url

from orch_pull_requests import cli, runner, settings, store
from orch_pull_requests.group import Git

world = qs.world  # the same stand-in for GitHub, with real git
PENDING = {"name": "smoke (macos-15)", "state": "QUEUED", "bucket": "pending"}


class Slow(Src):
    """A check that never gets a machine, for the groups named in world.stuck; red ones next to it in world.bad."""

    def look(self):
        got, runs = super().look()
        if (self.w.groups.get(self.url) or {}).get("members") in self.w.stuck:
            return [*got, PENDING], "ci"
        return got, runs

    def sleep(self, secs):
        super().sleep(secs)
        self.w.now[0] += secs  # the wait and the runner read the same clock


@pytest.fixture
def lost(world, monkeypatch):
    """The world with the runner's own waiter: only GitHub itself is a stand-in."""
    world.stuck, world.cancelled, world.lists = [], [], 0
    monkeypatch.setattr(prwait, "Live", lambda u: Slow(world, u))

    def open_prs(repo, base):
        world.lists += 1
        return [
            {"number": n, "headRefOid": world.head(n), "headRefName": f"pr{n}", "isDraft": p["isDraft"]}
            for n, p in world.prs.items()
            if p["state"] == "OPEN" and p["base"] == base
        ]

    world.open_prs = open_prs
    world.cancel_runs = lambda repo, sha: world.cancelled.append(sha) or True
    monkeypatch.setattr(runner.settings, "overlap", lambda root: False)
    return world


def make(ws, w, logs=None):
    t = w.now = [1000.0]
    return runner.Runner(
        ws, w, lambda repo: Git(store.folder(ws), qs.REPO, url=str(w.bare)), take=lambda kind, what: True,
        log=(logs.append if logs is not None else (lambda s: None)), clock=lambda: t[0],
        sleep=lambda s: t.__setitem__(0, t[0] + s),
    )  # fmt: skip


def push(w, n: int) -> None:
    """A new commit on pull request n."""
    old = w.head(n)
    new = out(w.bare, "commit-tree", f"{old}^{{tree}}", "-p", old, "-m", "one more")
    git(w.bare, "update-ref", f"refs/pull/{n}/head", new)


def once(w, do) -> None:
    """Run do() when the checks of the first group are looked at for the first time."""
    done = []
    w.on_wait = lambda u: None if done else (done.append(u), do())


def members(w) -> list[list[int]]:
    return [g["members"] for g in w.groups.values()]


def no_tries(ws) -> bool:
    return not any(r.get("tries") for r in store.read(ws))


@pytest.mark.parametrize("red", [set(), {3}])
def test_a_new_commit_on_a_member_ends_the_group_and_the_others_go_on(ws, lost, red):
    lost.stuck, lost.bad = [[1, 2, 3]], set(red)
    once(lost, lambda: (push(lost, 2), lost.bad.clear()))
    logs: list[str] = []
    add(ws, 1, 2, 3)
    make(ws, lost, logs).run()
    # 2 pauses, the others are checked at once; 2 is never merged on its own light checks after that either
    assert members(lost) == [[1, 2, 3], [1, 3], [2]], logs
    assert lost.cancelled == [next(iter(lost.groups.values()))["head"]]  # its checks give their machines back
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged"} and no_tries(ws)
    assert any("#2" in x and "new commit" in x for x in logs), logs
    nothing_left_behind(ws, lost)


@pytest.mark.parametrize("change", [{"state": "CLOSED"}, {"isDraft": True}])
def test_a_member_closed_or_made_a_draft_ends_the_group(ws, lost, change):
    lost.stuck = [[1, 2, 3]]
    once(lost, lambda: lost.prs[2].update(change))
    add(ws, 1, 2, 3)
    make(ws, lost).run()
    assert members(lost) == [[1, 2, 3], [1, 3]]
    assert states(ws) == {1: "merged", 2: "out", 3: "merged"} and no_tries(ws)


def test_queue_remove_of_a_member_being_checked_ends_its_group(ws, lost):
    lost.stuck = [[1, 2, 3]]
    once(lost, lambda: store.remove(ws, url(2), "human:p"))
    add(ws, 1, 2, 3)
    make(ws, lost).run()
    assert members(lost) == [[1, 2, 3], [1, 3]] and len(lost.cancelled) == 1
    assert states(ws) == {1: "merged", 2: "out", 3: "merged"} and no_tries(ws)
    assert store.find(store.read(ws), url(2))["why"] == "taken out by human:p"
    assert not lost.landed(2)
    nothing_left_behind(ws, lost)


def test_asked_out_at_the_last_look_is_never_merged_with_the_group(ws, lost):
    """The checks are green at that very look: the question right before the merge sees it."""
    once(lost, lambda: store.remove(ws, url(2), "human:p"))
    add(ws, 1, 2)
    make(ws, lost).run()
    assert states(ws) == {1: "merged", 2: "out"} and not lost.landed(2)


def test_a_group_ends_only_when_github_says_twice_that_a_member_changed(ws, lost, monkeypatch):
    """No answer, or a list without the member although it is open: the wait goes on, nothing is cancelled."""
    real, calls = lost.open_prs, []

    def shaky(repo, base):
        calls.append(1)
        return None if len(calls) % 2 else real(repo, base)[:1]

    lost.open_prs = shaky
    looks = []
    green = Slow.look

    class Later(Slow):
        def look(self):
            looks.append(1)
            return ([PENDING], "ci") if len(looks) < 5 else green(self)

    monkeypatch.setattr(prwait, "Live", lambda u: Later(lost, u))
    r = make(ws, lost)
    r.clock = lambda c=[0.0]: c.__setitem__(0, c[0] + 100) or c[0]  # every look at the checks is 100 s later
    add(ws, 1, 2)
    r.run()
    assert len(calls) >= 2 and lost.cancelled == [] and len(lost.groups) == 1
    assert states(ws) == {1: "merged", 2: "merged"}


def test_the_members_are_listed_at_most_every_two_minutes(ws, lost):
    add(ws, 1, 2)
    r = make(ws, lost)
    entries = [dict(e, head=lost.head(e["number"])) for e in store.read(ws)]
    lost.groups["g"] = {}
    now = [0.0]
    r.clock = lambda: now[0]
    with r.watching("g", "develop", entries):
        stop = r.stop_for("g")
        for now[0] in (0.0, 60.0, 119.0, 120.0, 180.0):
            assert stop() is None
        assert lost.lists == 2


def test_a_changed_member_of_the_running_group_also_ends_the_one_on_top(ws, lost, monkeypatch):
    monkeypatch.setattr(runner.settings, "overlap", lambda root: True)
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)
    lost.stuck = [[1, 2], [3, 4]]
    add(ws, 1, 2, 3, 4)
    r = make(ws, lost)
    real = r.next_batch

    def next_batch(follow=None):
        got = real(follow)
        if follow is not None and got:
            push(lost, 1)
        return got

    r.next_batch = next_batch
    # the running group waits for the one on top to exist, so the order is always the same
    sleep = Slow.sleep

    def nap(self, secs):
        import time

        end = time.monotonic() + 4
        while len(lost.groups) < 2 and time.monotonic() < end:
            time.sleep(0.01)
        lost.stuck = [[1, 2], [3, 4]] if len(lost.groups) <= 2 else []
        sleep(self, secs)

    monkeypatch.setattr(Slow, "sleep", nap)
    r.run()
    assert members(lost)[:2] == [[1, 2], [3, 4]]
    assert len(lost.cancelled) == 2 and no_tries(ws)
    assert set(states(ws).values()) == {"merged"}
    nothing_left_behind(ws, lost)


def test_one_left_of_an_ended_group_is_never_merged_on_its_own_light_checks(ws):
    """merge_alone is on: what was already red in the ended group is not lost, it runs again on top of develop."""
    for n in (1, 2):
        store.add(ws, tq.url(n), None, "agent:t", login="bot")
    gh = tq.FakeGitHub({1: {"fresh": True}, 2: {}})
    r, calls = tq.make(ws, gh, tq.FakeGit())
    inner = r.waiter

    def waiter(u, before_merge=None, merge=True):
        if gh.groups.get(u) == [1, 2]:
            store.remove(ws, tq.url(2), "human:p")
            return tq.Outcome(u, False, "stopped", "stopped: #2 was asked out")
        return inner(u, before_merge, merge)

    r.waiter = waiter
    r.run()
    assert gh.direct == [] and [gh.groups[c] for c in calls] == [[1]]
    assert tq.states(ws) == {1: "merged", 2: "out"}


def test_a_proof_group_ends_when_its_pull_request_changes(ws, lost, monkeypatch):
    monkeypatch.setattr(runner, "owner_change", lambda v: True)
    lost.stuck = [[1]]
    once(lost, lambda: store.remove(ws, url(1), "human:p"))
    add(ws, 1)
    make(ws, lost).run()
    assert states(ws) == {1: "out"} and len(lost.cancelled) == 1 and len(lost.groups) == 1


# -- the store --------------------------------------------------------------------------------------------------
def test_asked_out_then_the_runner_stops_it_leaves_all_the_same(ws):
    add(ws, 1)
    store.set_state(ws, url(1), store.RUNNING, "in a group")
    assert store.remove(ws, url(1), "human:p") and states(ws) == {1: "running"}
    store.back_to_front(ws, [url(1)], "the last runner stopped")
    assert states(ws) == {1: "out"}


def test_added_again_while_its_group_runs_it_stays(ws):
    add(ws, 1)
    store.set_state(ws, url(1), store.RUNNING, "in a group")
    store.remove(ws, url(1), "human:p")
    add(ws, 1)
    store.back_to_front(ws, [url(1)], "again")
    assert states(ws) == {1: "waiting"}


def test_the_command_says_that_the_group_ends(ws, monkeypatch, capsys):
    monkeypatch.chdir(ws)
    add(ws, 1)
    store.set_state(ws, url(1), store.RUNNING, "in a group")
    assert cli.main(["queue", "remove", url(1)]) == 0
    said = capsys.readouterr().out
    assert "Noted" in said and "the others are checked again" in said
    assert "next time wait for the verdict" in said


# -- one rerun, not two -------------------------------------------------------------------------------------------
def test_a_group_whose_failed_jobs_ran_again_already_gets_no_second_rerun(ws):
    """The wait ran the failed jobs once more; 18 of 24 groups that got one more rerun were red again."""
    fl._config(ws)
    r, gh, _ = fl._go(ws, [{"failed": ["addons / dashboard"]}])
    g = "https://github.com/acme/app/pull/500"
    gh.groups[g] = [1, 2, 3]
    v = prwait.Verdict(False, "addons / dashboard FAILURE", retried=["addons / dashboard"])
    o = prwait.Outcome(g, False, "checks failed", "NOT green", v)
    assert settings.only_flaky(ws, {"addons / dashboard"})
    assert r.flaky_rerun(tq.REPO, g, o, []) is False and gh.reruns == []
