"""ORCH-6843 (31 Dec): two pull requests of a second repository waited 1 h 47 min while groups of the first one
were checked one on top of the other. A repository that waits gets a round."""

from __future__ import annotations

from datetime import datetime

from test_queue import FakeGit, FakeGitHub, make, url

from orch_pull_requests import runner, store

OTHER = "https://github.com/acme/kit/pull/7"


def _line(ws, waited: float):
    """#1 of acme/app in line ahead of #7 of acme/kit; the runner's clock is `waited` seconds after both."""
    store.add(ws, url(1), None, "agent:t", login="bot")
    store.add(ws, OTHER, None, "agent:t", login="bot")
    added = datetime.fromisoformat(store.read(ws)[1]["added"].replace("Z", "+00:00")).timestamp()
    gh = FakeGitHub({1: {}, 7: {}})
    r, _ = make(ws, gh, FakeGit())
    r.clock = lambda: added + waited
    return r


def _lead(r):
    lead = runner.Lead.__new__(runner.Lead)
    lead.repo, lead.base, lead.url, lead.beside = "acme/app", "develop", url(500), False
    return lead


def test_the_first_in_line_goes_while_nobody_waited_long(ws):
    r = _line(ws, 60)
    assert [e["url"] for e in r.next_batch()] == [url(1)]


def test_a_repository_that_waited_long_gets_the_next_round(ws):
    r = _line(ws, runner.REPO_WAIT_SECS)
    r._repo_tried["acme/app"] = r.clock() - 60  # it had a round a minute ago
    assert [e["url"] for e in r.next_batch()] == [OTHER]


def test_no_group_is_stacked_while_another_repository_waited_long(ws):
    r = _line(ws, runner.REPO_WAIT_SECS)
    assert r.next_batch(follow=_lead(r)) == []
    assert [x["state"] for x in store.read(ws)] == ["waiting", "waiting"]


def test_stacking_goes_on_while_nobody_waited_long(ws):
    r = _line(ws, 60)
    assert [e["url"] for e in r.next_batch(follow=_lead(r))] == [url(1)]


def test_a_repository_that_had_its_look_does_not_hold_the_others_again(ws):
    """Its pull request could not be taken: the other one stacks again until it has waited long once more."""
    r = _line(ws, runner.REPO_WAIT_SECS)
    r._repo_tried["acme/kit"] = r.clock()
    assert [e["url"] for e in r.next_batch(follow=_lead(r))] == [url(1)]


def test_a_merge_click_is_still_stacked_while_another_repository_waited_long(ws):
    r = _line(ws, runner.REPO_WAIT_SECS)
    store.set_state(ws, url(1), store.WAITING, "in line", clicked=f"{1:040d}")
    assert [e["url"] for e in r.next_batch(follow=_lead(r))] == [url(1)]


def test_a_repository_of_which_nothing_could_be_taken_is_due_again_soon(ws):
    r = _line(ws, runner.REPO_WAIT_SECS)
    r._repo_tried["acme/app"] = r.clock() - 60
    r.gh.prs[7]["isDraft"] = True
    assert r.next_batch() in ([], None)
    assert r.clock() - r._repo_tried["acme/kit"] == runner.REPO_WAIT_SECS - runner.REPO_AGAIN_SECS
