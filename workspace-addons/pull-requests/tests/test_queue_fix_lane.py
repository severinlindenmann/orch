"""A fix for a release (label "fix for release N", ORCH-552) goes first and is checked alone: no other change
rides along into the N.1 release."""

from __future__ import annotations

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import cli, runner, store


def add(ws, n, **kw):
    store.add(ws, url(n), None, "agent:t", login="bot", base="develop", **kw)


def test_admit_reads_the_fix_label(ws):
    class Labelled(FakeGitHub):
        def pr(self, u):
            v = super().pr(u)
            n = int(u.rsplit("/", 1)[1])
            v["labels"] = [{"name": "Fix for release 33"}] if n == 2 else [{"name": "urgent"}]
            return v

    gh = Labelled({1: {}, 2: {}})
    assert runner.admit(ws, gh, url(2)) == {
        "base": "develop",
        "login": "bot",
        "title": "Change 2",
        "fix_release": 33,
    }
    assert "fix_release" not in runner.admit(ws, gh, url(1))


def test_a_release_fix_goes_first_and_alone(ws):
    for n in (1, 2, 3):
        add(ws, n)
    add(ws, 4, fix_release=33)  # added last
    gh = FakeGitHub({n: {} for n in (1, 2, 3, 4)})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    # develop changed its files: checked first, in a queue group of its own on top of develop
    assert gh.groups[calls[0]] == [4]
    assert all(members == [4] for members in gh.groups.values() if 4 in members)
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged", 4: "merged"}


def test_a_fresh_release_fix_merges_directly_before_the_rest(ws):
    for n in (1, 2):
        add(ws, n)
    add(ws, 3, fix_release=33)
    gh = FakeGitHub({1: {}, 2: {}, 3: {"fresh": True}})  # develop changed none of its files
    make(ws, gh, FakeGit())[0].run()
    assert gh.direct[0] == url(3)
    assert all(3 not in members for members in gh.groups.values())
    assert states(ws) == {1: "merged", 2: "merged", 3: "merged"}


def test_without_a_fix_the_line_still_groups(ws):
    for n in (1, 2, 3):
        add(ws, n)
    gh = FakeGitHub({n: {} for n in (1, 2, 3)})
    make(ws, gh, FakeGit())[0].run()
    assert any(len(m) == 3 for m in gh.groups.values())


def test_queue_check_after_an_update(ws, monkeypatch, capsys):
    """The add-on's [[selfcheck]] (ORCH-551): fine with an empty line or a live runner, exit 1 when pull
    requests wait and no runner is alive."""
    monkeypatch.chdir(ws)
    monkeypatch.setattr(cli, "runner_alive", lambda root: False)
    assert cli.main(["queue", "check"]) == 0
    add(ws, 1)
    assert cli.main(["queue", "check"]) == 1
    assert "1 pull requests wait and no merge queue runner is running" in capsys.readouterr().out
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    assert cli.main(["queue", "check"]) == 0


def test_queue_add_says_when_gh_is_not_signed_in(ws, monkeypatch):
    from subprocess import CompletedProcess

    from orch import prwait

    class SignedOut(FakeGitHub):
        gh = "/bin/gh"

        def pr(self, u):
            return None

    said = "You are not logged into any GitHub hosts. To log in, run: gh auth login"
    monkeypatch.setattr(prwait, "_run", lambda argv, timeout=30: CompletedProcess(argv, 1, "", said))
    with pytest.raises(store.Refused, match="gh auth login"):
        runner.admit(ws, SignedOut({}), url(1))
    monkeypatch.setattr(prwait, "_run", lambda argv, timeout=30: CompletedProcess(argv, 1, "", "timed out"))
    with pytest.raises(store.Refused, match="try again in a minute"):
        runner.admit(ws, SignedOut({}), url(1))
