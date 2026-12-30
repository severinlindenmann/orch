"""ORCH-6687: with the sandbox on, a Merge card made before its repository was renamed still holds the pull request
under its new address."""

from types import SimpleNamespace

import pytest
from orch import startnote
from test_queue import states, url
from test_queue_alone import SaidGitHub, add, members
from test_queue_card_forged import WORKFLOW, _card, _on, _runner, answered, taken_out

from orch_pull_requests import github, runner, store

NEW = "https://github.com/acme/newname/pull/1"


class RenamedSince(SaidGitHub):
    """acme/app is acme/newname now: GitHub leads the old address on."""

    where = "https://github.com/Acme/NewName/pull/1"

    def __init__(self, *a):
        super().__init__(*a)
        self.asked = []

    def pr(self, u):
        v = super().pr(u)
        return v and {**v, "url": u.replace("/acme/app/", "/acme/newname/")}

    def now_at(self, u):
        self.asked.append(u)
        return self.where


@pytest.mark.parametrize("pr", [{}, WORKFLOW], ids=["ordinary", "workflow"])
@pytest.mark.parametrize("way", [lambda ws, tid: None, answered, taken_out], ids=["open", "answered", "out"])
def test_a_card_from_before_a_rename_holds_the_new_address(ws, way, pr):
    _on(ws)
    tid = _card(ws)
    way(ws, tid)
    store.add(ws, NEW, None, "agent:t", login="bot")
    gh = RenamedSince({1: dict(pr)})
    r, _, _ = _runner(ws, gh)
    r.run()
    assert gh.prs[1].get("state", "OPEN") == "OPEN" and not gh.merged and not gh.reviews
    assert "person merges it" in store.find(store.read(ws), NEW)["why"]
    assert "acme/newname#1" in startnote.carded(ws)  # known from now on, without asking again
    _on(ws, "off")
    assert "acme/newname#1" in startnote.carded(ws)


def test_the_same_number_in_another_repository_is_no_rename_and_asked_once(ws):
    _on(ws)
    _card(ws)
    store.add(ws, NEW, None, "agent:t", login="bot")
    gh = RenamedSince({1: {}})
    gh.where = url(1)
    r, _, asked = _runner(ws, gh)
    r.run()
    assert store.find(store.read(ws), NEW)["state"] == "merged" and gh.asked == [url(1)] and not asked


def test_a_rename_while_the_queue_runs_is_seen_although_another_pull_request_was_compared(ws):
    _on(ws)
    _card(ws)
    gh = RenamedSince({1: {}})
    gh.where = url(1)  # not renamed yet
    r, _, _ = _runner(ws, gh)
    third = "https://github.com/acme/third/pull/1"
    assert r.card_before_rename(third, {}) is None
    gh.where = NEW
    store.add(ws, NEW, None, "agent:t", login="bot")
    assert r.card_before_rename(NEW, {})[0] == runner.AGAIN
    assert store.find(store.read(ws), NEW)["check_only"] is True


def test_a_card_whose_pull_request_is_gone_holds_no_other(ws):
    _on(ws)
    _card(ws)
    store.add(ws, NEW, None, "agent:t", login="bot")
    gh = RenamedSince({1: {}})
    gh.where = ""
    r, _, _ = _runner(ws, gh)
    r.run()
    assert store.find(store.read(ws), NEW)["state"] == "merged"


def test_not_found_is_kept_for_some_minutes_and_then_asked_again(ws):
    """A helper can write any number of cards with one number: not one question each at every look."""
    _on(ws)
    for repo in ("one", "two", "three"):
        startnote.card_moved(ws, f"acme/{repo}#1")
    gh = RenamedSince({1: {}})
    gh.where = ""
    r, _, _ = _runner(ws, gh)
    now = [1000.0]
    r.clock = lambda: now[0]
    for _ in range(5):
        assert r.card_before_rename(NEW, {}) is None
    assert r.card_before_rename("https://github.com/acme/other/pull/1", {}) is None  # gone for every one
    assert len(gh.asked) == 3
    now[0] += runner.GONE_AGAIN_SECS
    gh.where = NEW  # the sign-in can see it now
    store.add(ws, NEW, None, "agent:t", login="bot")
    assert r.card_before_rename(NEW, {})[0] == runner.AGAIN


def test_no_clear_answer_is_never_kept(ws):
    _on(ws)
    _card(ws)
    gh = RenamedSince({1: {}})
    gh.where = None
    r, _, _ = _runner(ws, gh)
    for n in (1, 2):
        assert r.card_before_rename(NEW, {})[0] == runner.UNKNOWN and len(gh.asked) == n


def test_while_github_does_not_say_where_the_card_is_it_waits(ws):
    _on(ws)
    _card(ws)
    store.add(ws, NEW, None, "agent:t", login="bot")
    gh = RenamedSince({1: {}})
    gh.where = None
    r, _, _ = _runner(ws, gh)
    row = store.find(store.read(ws), NEW)
    _, kind, line, _ = r.look(dict(row, head=None, proof=False), runner.merge_cards(ws), ["develop"])
    assert kind == runner.UNKNOWN and url(1) in line and not gh.merged


@pytest.mark.parametrize("on", [False, True])
def test_other_pull_requests_ask_github_nothing_more(ws, on):
    if on:
        _on(ws)
    _card(ws, 9)
    add(ws, 1, 2)
    gh = RenamedSince({1: {}, 2: {}})
    gh.pr = lambda u: SaidGitHub.pr(gh, u)
    r, calls, _ = _runner(ws, gh)
    r.run()
    assert members(gh, calls) == [[1, 2]] and set(states(ws).values()) == {"merged"} and gh.asked == []


@pytest.mark.parametrize(
    ("code", "out", "err", "want"),
    [
        (0, "https://github.com/acme/newname/pull/1\n", "", "https://github.com/acme/newname/pull/1"),
        (1, "", "gh: Not Found (HTTP 404)", ""),
        (1, "", "error connecting to api.github.com", None),
        (0, "", "", None),
    ],
)
def test_github_is_asked_where_a_pull_request_is_now(monkeypatch, code, out, err, want):
    gh, seen = github.GitHub.__new__(github.GitHub), []
    gh._run = lambda *a: seen.append(a) or SimpleNamespace(returncode=code, stdout=out, stderr=err)
    assert gh.now_at(url(1)) == want
    assert seen[0][:2] == ("api", "repos/acme/app/pulls/1")
