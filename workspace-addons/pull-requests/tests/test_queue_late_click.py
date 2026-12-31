"""A Merge answered after the queue's own group ended: the pull request had left the line with its Merge card, so
the watcher's pass puts it back and the queue carries the click out. No helper has to add it again."""

from __future__ import annotations

import time

from test_queue import FakeGit, make, states, url
from test_queue_alone import CI, SaidGitHub, _said_merge, add, members

from orch_pull_requests import store, switch


def head(n: int) -> str:
    return f"{n:040d}"


def answered(ws, at=None, **said):
    from orch import tickets

    tid, key = _said_merge(ws, 1, head(1), **said)
    t = tickets.load(ws, tid)
    t["questions"][0]["answered_at"] = at or tickets.now()
    tickets.save(ws, t)
    return tid, key


def left_for_its_card(ws, **pr):
    """#1 ran green in a round of its own and left the line: a person merges it with the Merge card."""
    gh = SaidGitHub({1: {**CI, "fresh": True, **pr}})
    add(ws, 1)
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1]] and states(ws) == {1: "out"} and not gh.merged
    return gh


def tend(ws, gh):
    return switch.tend(ws, gh, log=lambda s: None)["added"]


def test_a_merge_said_after_the_check_ended_merges_without_a_helper(ws):
    gh = left_for_its_card(ws)
    assert tend(ws, gh) == []  # nobody said yes yet
    answered(ws)
    assert tend(ws, gh) == [url(1)]
    row = store.find(store.read(ws), url(1))
    assert row["check_only"] and row["clicked"] == head(1)  # only the recorded click merges it
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert calls == [] and gh.merged == [(url(1), head(1))] and states(ws) == {1: "merged"}


def test_once_per_click_a_failed_round_or_a_removal_is_not_undone(ws):
    gh = left_for_its_card(ws)
    answered(ws)
    assert tend(ws, gh) == [url(1)]
    assert tend(ws, gh) == []  # in line already
    assert store.remove(ws, url(1), "human:p")
    store.change(ws, lambda rows: rows[-1].update(ended="2999-01-01T00:00:00Z"))  # a person took it out
    assert tend(ws, gh) == []


def stamp(secs_ahead=0):
    """A fixed answer time: two answers in the same second tie (the one that is no Merge wins), so a test that
    lets the clock pick them passes or fails by the second it runs in."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + secs_ahead))


def test_no_add_for_a_send_back_even_after_a_merge(ws):
    gh = left_for_its_card(ws)
    answered(ws, at=stamp(), answer="Send back", action="send_back")
    assert tend(ws, gh) == []
    answered(ws, at=stamp(1))
    answered(ws, at=stamp(2), answer="Send back", action="send_back")  # takes that Merge back
    assert tend(ws, gh) == [] and states(ws) == {1: "out"}


def test_no_add_for_an_old_answer(ws):
    gh = left_for_its_card(ws)
    # the entry ended before the answer: only its age keeps it out of the line
    store.change(ws, lambda rows: rows[-1].update(ended="2019-01-01T00:00:00Z"))
    answered(ws, at="2020-01-01T00:00:00Z")
    assert tend(ws, gh) == [] and states(ws) == {1: "out"}


def push(gh):
    """A new commit on #1 (the fake reads "head"; it ignores GitHub's own name "headRefOid")."""
    gh.prs[1]["head"] = head(9)
    assert gh.pr(url(1))["headRefOid"] == head(9)


class Pushed(FakeGit):
    """git fetches the pushed commit too: with the old one the runner would take it for pushed to just now,
    round after round."""

    def fetch(self, base, nums):
        return {**super().fetch(base, nums), "1": head(9)}


def test_no_add_and_no_merge_for_a_newer_commit(ws):
    gh = left_for_its_card(ws)
    answered(ws)  # Merge on the commit before the push
    push(gh)
    assert tend(ws, gh) == [] and states(ws) == {1: "out"}
    r, calls = make(ws, gh, Pushed())
    r.run()
    assert calls == [] and gh.merged == []


def test_a_commit_pushed_after_it_was_put_back_is_not_merged_by_the_old_click(ws):
    gh = left_for_its_card(ws)
    answered(ws)
    assert tend(ws, gh) == [url(1)]
    push(gh)
    r, calls = make(ws, gh, Pushed())
    r.run()
    assert members(gh, calls) == [[1]] and states(ws) == {1: "out"}  # the new commit was only checked
    assert gh.merged == [] and gh.reviews == [] and gh.prs[1].get("state", "OPEN") == "OPEN"


def test_a_click_that_came_while_the_round_ended_is_not_lost(ws):
    gh = left_for_its_card(ws)
    answered(ws)
    store.change(ws, lambda rows: rows[-1].update(ended="2999-01-01T00:00:00Z"))  # ended after the click
    assert tend(ws, gh) == [url(1)]


def test_a_passing_github_trouble_is_tried_again(ws):
    gh = left_for_its_card(ws)
    answered(ws)
    login, gh.login = gh.login, lambda: None
    now = time.time()
    assert switch.tend(ws, gh, clock=lambda: now, log=lambda s: None)["added"] == []
    gh.login = login
    assert switch.tend(ws, gh, clock=lambda: now + 60, log=lambda s: None)["added"] == []  # not every minute
    assert switch.tend(ws, gh, clock=lambda: now + 601, log=lambda s: None)["added"] == [url(1)]
