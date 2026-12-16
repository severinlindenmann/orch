"""ORCH-4287: a pull request the release keeper sends to a security review never enters a queue group (nor is
merged) without an OK recorded for the head it would merge. It keeps its place in line with the reason, the
others go on, and it is taken once the OK is there (PR #5081 and #5086 sat in the queue without one)."""

from __future__ import annotations

import json

import pytest
from test_queue import REPO, FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import runner, store

SECRET = ("relay/src/auth.rs",)


@pytest.fixture
def keeper(ws):
    (ws / ".orch" / "config.toml").write_text(
        f'[github]\nrelease_keeper = "ORCH-79"\nrelease_repo = "{REPO}"\nrelease_clone = "{ws.as_posix()}"\n',
        encoding="utf-8",
    )
    return ws


def verdict(root, n, head, word="ok"):
    from orch import releasekeeper as rk
    from orch import runs

    cfg = rk.Cfg(root)
    st = rk.read_state(cfg)
    st.setdefault("security", {}).setdefault("prs", {})[str(n)] = {"sha": head}
    rk._write_state(cfg, st)
    p = runs.run_dir(root) / "security-verdicts.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    data[str(n)] = {"sha": head, "verdict": word, "line": "checked"}
    p.write_text(json.dumps(data), encoding="utf-8")


def forget_verdicts(root):
    from orch import runs

    (runs.run_dir(root) / "security-verdicts.json").write_text("{}", encoding="utf-8")


def rows(ws):
    return {r["number"]: r for r in store.read(ws)}


def head(n):
    return f"{n:040d}"  # the fake GitHub's head of pull request n


def test_a_security_change_without_an_ok_waits_and_the_others_go_on(keeper):
    for n in (1, 2, 3):
        store.add(keeper, url(n), None, "agent:t", login="bot")
    gh = FakeGitHub({1: {}, 2: {"files": SECRET}, 3: {}})
    r, _ = make(keeper, gh, FakeGit())
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [1, 3]
    held = rows(keeper)[2]
    assert held["state"] == "waiting" and held["why"].startswith("waits for its security review")
    assert "release keeper starts it" in held["why"]
    assert float(held["not_before"]) > 1000.0  # looked at again later, no try used
    assert not held.get("tries")
    r.process(batch)
    assert states(keeper) == {1: "merged", 2: "waiting", 3: "merged"}
    assert all(2 not in members for members in gh.groups.values())


def test_an_ok_for_its_head_lets_it_in(keeper):
    store.add(keeper, url(2), None, "agent:t", login="bot")
    gh = FakeGitHub({2: {"files": SECRET}})
    verdict(keeper, 2, head(2))
    r, calls = make(keeper, gh, FakeGit())
    r.run()
    assert states(keeper) == {2: "merged"} and gh.groups[calls[0]] == [2]


def test_an_ok_for_an_older_head_or_problems_does_not(keeper):
    store.add(keeper, url(2), None, "agent:t", login="bot")
    store.add(keeper, url(4), None, "agent:t", login="bot")
    gh = FakeGitHub({2: {"files": SECRET}, 4: {"files": SECRET}})
    verdict(keeper, 2, "f" * 40)  # #5086: the review was of an older head
    verdict(keeper, 4, head(4), "problems")
    r, _ = make(keeper, gh, FakeGit())
    assert r.next_batch() == []
    assert "none has started for this commit yet" in rows(keeper)[2]["why"]
    assert "it found problems in this commit" in rows(keeper)[4]["why"]


def test_it_is_taken_once_the_ok_comes(keeper):
    store.add(keeper, url(2), None, "agent:t", login="bot")
    gh = FakeGitHub({2: {"files": SECRET}})
    r, _ = make(keeper, gh, FakeGit())
    assert r.next_batch() == []
    verdict(keeper, 2, head(2))
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    assert [e["number"] for e in r.next_batch()] == [2]


def test_an_ok_that_is_gone_before_the_merge_stops_the_merge(keeper):
    """The last look before the merge asks the security check again: a verdict taken back meanwhile holds it."""
    for n in (1, 2):
        store.add(keeper, url(n), None, "agent:t", login="bot")
    gh = FakeGitHub({1: {}, 2: {"files": SECRET}})
    verdict(keeper, 2, head(2))
    r, _ = make(keeper, gh, FakeGit())
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [1, 2]
    forget_verdicts(keeper)
    r.process(batch)
    got = rows(keeper)
    assert got[2]["state"] == "waiting" and got[2]["why"].startswith("waits for its security review")
    assert gh.prs[2].get("state") != "MERGED"


def test_its_ticket_hears_why_once(keeper):
    from orch import tickets

    tid = tickets.create(keeper, "Inbox: outside ways in", "human:t")["id"]
    store.add(keeper, url(2), tid, "agent:t", login="bot")
    gh = FakeGitHub({2: {"files": SECRET}})
    r, _ = make(keeper, gh, FakeGit())
    for _ in range(3):
        r.next_batch()
        r.sleep(runner.SECURITY_LOOK_SECS + 1)
    said = [h for h in tickets.load(keeper, tid).get("history") or [] if "security review" in json.dumps(h)]
    assert len(said) == 1
    assert "keeps its place in the merge queue" in json.dumps(said[0])


def test_nothing_is_held_without_the_release_keeper(ws):
    store.add(ws, url(2), None, "agent:t", login="bot")
    gh = FakeGitHub({2: {"files": SECRET}})
    r, _ = make(ws, gh, FakeGit())
    r.run()
    assert states(ws) == {2: "merged"}


def test_an_orch_too_old_to_check_holds_it(keeper, monkeypatch):
    from orch import secreview

    monkeypatch.delattr(secreview, "queue_hold")
    store.add(keeper, url(1), None, "agent:t", login="bot")
    r, _ = make(keeper, FakeGitHub({1: {}}), FakeGit())
    assert r.next_batch() == []
    assert "cannot check it; update orch" in rows(keeper)[1]["why"]


def test_an_orch_too_old_to_check_holds_nothing_without_the_release_keeper(ws, monkeypatch):
    from orch import secreview

    monkeypatch.delattr(secreview, "queue_hold")
    store.add(ws, url(1), None, "agent:t", login="bot")
    r, _ = make(ws, FakeGitHub({1: {"files": SECRET}}), FakeGit())
    assert [e["number"] for e in r.next_batch()] == [1]
