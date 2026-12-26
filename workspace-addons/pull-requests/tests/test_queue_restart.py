"""ORCH-4929: a runner that is stopped in the middle of a red group is followed by one that takes the same next
step, and what the queue knows about red groups and tries is kept in its files, not in one process."""

from __future__ import annotations

import pytest
from test_queue import FakeGit, make, states, url
from test_queue_split import NamedChecks

from orch_pull_requests import runner, store


class Killed(BaseException):
    """The runner's process ends here: nothing of it runs on (no `except Exception` sees it)."""


def _ws(ws, n=8):
    (ws / ".orch").mkdir(parents=True, exist_ok=True)
    (ws / ".orch" / "config.toml").write_text(
        "[pull_requests]\nmax_group = 10\nmerge_alone = false\noverlap = false\n"
    )
    for i in range(1, n + 1):
        store.add(ws, url(i), None, "agent:t", login="bot")


def _runner(ws, gh, red, kill_at=None):
    """A runner whose process ends at its kill_at-th group run, before the checks said anything."""
    r, _ = make(ws, gh, FakeGit(), red_on_base=red)
    real, seen = r.waiter, []

    def waiter(u, *a, **kw):
        if u in gh.groups:
            seen.append(gh.groups[u])
            if kill_at is not None and len(seen) > kill_at:
                raise Killed
        return real(u, *a, **kw)

    r.waiter = waiter
    return r, seen


def _hub(n=8):
    return NamedChecks({i: {} for i in range(1, n + 1)}, frozenset({"clock / suites"}))


def _straight(tmp, red):
    _ws(tmp)
    gh = _hub()
    r, seen = _runner(tmp, gh, red)
    r.run()
    return seen, states(tmp)


@pytest.mark.parametrize("red", [{3}, {1, 6}])
def test_a_runner_stopped_anywhere_in_a_red_group_goes_on_with_the_same_next_step(ws, tmp_path, red):
    """Stopped at every group run in turn: the next runner checks the very group that ran, then the same ones."""
    want, end = _straight(tmp_path / "straight", red)
    assert len(want) > 4  # the red group and its parts
    for k in range(len(want)):
        root = tmp_path / f"stopped-{k}"
        _ws(root)
        gh = _hub()
        first, before = _runner(root, gh, red, kill_at=k)
        with pytest.raises(Killed):
            first.run()
        second, after = _runner(root, gh, red)
        second.run()
        assert before == want[: k + 1], k
        assert after == want[k:], k
        assert states(root) == end, k
        assert store.red_memory(root, "split") == []


def test_a_second_stop_and_a_member_taken_out_meanwhile(ws):
    _ws(ws, 4)
    gh = _hub(4)
    for _ in range(2):  # stopped twice at the same place: [1, 2] of the split
        r, seen = _runner(ws, gh, {3}, kill_at=1 if not store.red_memory(ws, "split") else 0)
        with pytest.raises(Killed):
            r.run()
        assert seen[-1] == [1, 2]
    r, _ = _runner(ws, gh, {3})
    r.sign_in()
    r.recover()  # not started yet: a waiting part may be taken out, as in any split
    assert store.remove(ws, url(4), "human:p")
    r, seen = _runner(ws, gh, {3})
    r.run()
    assert seen == [[1, 2], [3]]
    assert states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "out"}


def test_a_runner_of_another_login_takes_no_part_over(ws):
    _ws(ws, 4)
    r, _ = _runner(ws, _hub(4), {3}, kill_at=1)
    with pytest.raises(Killed):
        r.run()
    gh = _hub(4)
    gh.me = "someone-else"
    r, seen = _runner(ws, gh, {3})
    r.run()
    assert seen == [] and set(states(ws).values()) == {"waiting"}


def test_an_error_in_a_part_leaves_nothing_to_go_on_with(ws):
    _ws(ws, 4)
    r, _ = _runner(ws, _hub(4), {3})
    real, n = r.group, []

    def group(batch, **kw):
        n.append(1)
        if len(n) == 2:
            raise RuntimeError("boom")
        return real(batch, **kw)

    r.group = group
    r.run()
    assert store.red_memory(ws, "split") == [] and r._rest == []
    assert states(ws)[3] == "out" and states(ws)[1] == "merged"


def test_two_red_groups_in_a_row_on_one_check_block_the_queue_also_with_a_restart_between(ws):
    """The first red group is remembered in the file: the second runner sees the second red one as in a row."""
    _ws(ws, 4)
    gh = _hub(4)
    first, _ = _runner(ws, gh, ())
    first.red_checks = frozenset({"clock / suites"})
    assert not first.red_streak("acme/app", "develop", "g1", [{"url": url(1)}, {"url": url(2)}], [])
    second, _ = _runner(ws, gh, ())
    second.red_checks = frozenset({"clock / suites"})
    assert second.red_streak("acme/app", "develop", "g2", [{"url": url(3)}, {"url": url(4)}], [])
    (block,) = store.blocks(ws)
    assert block["checks"] == ["clock / suites"] and block["groups"] == ["g1", "g2"]
    second.unblock("acme/app", "develop")  # something merged: forgotten for every runner
    assert store.red_memory(ws, "red") == [] and store.blocks(ws) == []


def test_a_red_group_of_long_ago_is_not_one_in_a_row(ws):
    r, _ = _runner(ws, _hub(4), ())
    r.red_checks = frozenset({"clock / suites"})
    assert not r.red_streak("acme/app", "develop", "g1", [{"url": url(1)}, {"url": url(2)}], [])
    r.sleep(runner.RED_KEEP_SECS + 1)
    assert not r.red_streak("acme/app", "develop", "g2", [{"url": url(3)}, {"url": url(4)}], [])
    assert store.blocks(ws) == []


def test_the_group_list_keeps_what_it_does_not_change(ws):
    store.set_red_memory(ws, "split", "acme/app", "develop", {"parts": [[{"url": url(1)}]]})
    store.change_group(ws, "acme/app", "orch-queue/x", url="u")
    store.set_red_memory(ws, "red", "acme/app", "develop", {"url": "g1"})
    store.change_group(ws, "acme/app", "orch-queue/x", drop=True)
    assert store.groups(ws) == []
    assert [len(store.red_memory(ws, k)) for k in ("red", "split")] == [1, 1]
