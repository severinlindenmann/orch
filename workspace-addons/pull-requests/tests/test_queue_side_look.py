"""ORCH-4786: what the merge queue does for the entries that wait for something outside it, also while a group is
checked: the red second run is said at once, a security review starts when a pull request joins the line and its
reason stays true, commits of a held pull request never come in with another one, and somebody always fixes it."""

from __future__ import annotations

import pytest
from test_queue import REPO, FakeGit, FakeGitHub, _git, make, states, url
from test_queue_own_checks import OwnChecks
from test_queue_security_wait import SECRET, head, keeper, rows, verdict  # noqa: F401 - keeper is a fixture

from orch_pull_requests import runner, store
from orch_pull_requests.group import Git
from orch_pull_requests.store import Refused


def add(root, *nums, ticket=None):
    for n in nums:
        store.add(root, url(n), ticket, "agent:t", login="bot")


# -- point 2: the second run ended red ---------------------------------------------------------------------
def test_a_red_second_run_is_said_while_another_group_is_still_checked(ws, woke):
    """#5684 and #5723 stood for over an hour with a second run that was red long ago: the runner was busy with
    another group and only the start of its next round looked."""
    add(ws, 1, ticket="t_abc123")
    add(ws, 2)
    gh = OwnChecks({1: {}, 2: {}}, {1: {"failed": ["lint"]}})  # the second run stays red
    r, _ = make(ws, gh, FakeGit())
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [2] and len(gh.reruns) == 1
    r.sleep(runner.LOOK_SECS + 1)
    r.side_look()  # the group of #2 still runs: no new round
    row = rows(ws)[1]
    assert row["state"] == "out" and "failed again after one rerun: lint" in row["why"]
    assert [tid for tid, _ in woke] == ["t_abc123"] and rows(ws)[2]["state"] != "out"


def test_a_second_run_that_still_goes_keeps_its_place(ws):
    add(ws, 1)
    gh = OwnChecks({1: {}}, {1: {"failed": ["lint"]}})
    r, _ = make(ws, gh, FakeGit())
    r.next_batch()
    gh.pr_runs = lambda repo, sha: [{"id": 77, "status": "in_progress"}]
    r.sleep(runner.LOOK_SECS + 1)
    r.side_look()
    assert rows(ws)[1]["state"] == "waiting" and "run a second time" in rows(ws)[1]["why"]
    gh.pr_runs = lambda repo, sha: None  # GitHub did not say: never called red on that
    r.sleep(runner.LOOK_SECS + 1)
    r.side_look()
    assert rows(ws)[1]["state"] == "waiting"
    gh.pr_runs = lambda repo, sha: [{"id": 77, "status": "completed"}]
    r.sleep(runner.LOOK_SECS + 1)
    r.side_look()
    assert rows(ws)[1]["state"] == "out"


def test_a_green_second_run_goes_back_in_line_and_an_entry_in_a_group_is_left_alone(ws):
    add(ws, 1, 2)
    gh = OwnChecks({1: {}, 2: {}}, {1: {"failed": ["lint"]}}, after={1: {}})
    r, _ = make(ws, gh, FakeGit())
    r.next_batch()
    store.set_state(ws, url(2), store.RUNNING, "its own check is not looked at here")
    r.sleep(runner.LOOK_SECS + 1)
    r.side_look()
    assert rows(ws)[1]["why"] == runner.IN_LINE and rows(ws)[2]["state"] == "running"


def test_the_look_runs_beside_the_rounds_and_ends_with_them(ws, monkeypatch):
    add(ws, 1)
    looks = []
    r, _ = make(ws, FakeGitHub({1: {}}), FakeGit())
    r.side = 0.01
    monkeypatch.setattr(r, "side_look", lambda end=None: looks.append(r._aside.on))
    rounds = r._rounds

    def slow():
        import time

        until = time.monotonic() + 5
        while not looks and time.monotonic() < until:
            time.sleep(0.01)
        return rounds()

    monkeypatch.setattr(r, "_rounds", slow)
    r.run()
    import threading

    assert looks and all(looks) and states(ws) == {1: "merged"}
    assert not any(t.name == "merge-queue looks" for t in threading.enumerate())


# -- point 4: the security review -----------------------------------------------------------------------------
def test_a_new_entry_gets_its_review_started_while_a_group_is_checked(keeper, monkeypatch):  # noqa: F811
    from orch import secreview

    asked = []
    monkeypatch.setattr(
        secreview,
        "queue_start",
        lambda root, repo, base, pr: asked.append((repo, base, pr["number"], pr["url"])),
    )
    r, _ = make(keeper, FakeGitHub({2: {"files": SECRET}}), FakeGit())
    add(keeper, 2)
    r.side_look()
    assert asked == [(REPO, "develop", 2, url(2))]
    assert rows(keeper)[2]["why"].startswith("waits for its security review")
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    r.side_look()
    assert len(asked) == 1  # could not start: tried again only after START_AGAIN_SECS
    r.sleep(runner.START_AGAIN_SECS)
    r.side_look()
    assert len(asked) == 2


def test_an_ok_that_came_meanwhile_ends_the_wait_without_a_new_round(keeper):  # noqa: F811
    add(keeper, 2)
    r, _ = make(keeper, FakeGitHub({2: {"files": SECRET}}), FakeGit())
    r.side_look()
    verdict(keeper, 2, head(2))
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    r.side_look()
    assert rows(keeper)[2]["why"] == runner.IN_LINE and rows(keeper)[2]["not_before"] == 0


def test_a_finding_wakes_the_ticket_once(keeper, woke):  # noqa: F811
    from orch import tickets

    t = tickets.create(keeper, "Inbox: outside ways in", "human:p")
    tickets.ref_add(keeper, t["id"], url(2), "agent:t")
    tickets.set_status(keeper, t["id"], "done", "human:p", person=True)
    add(keeper, 2, ticket=t["id"])
    verdict(keeper, 2, head(2), "problems")
    r, _ = make(keeper, FakeGitHub({2: {"files": SECRET}}), FakeGit())
    for _ in range(3):
        r.side_look()
        r.sleep(runner.SECURITY_LOOK_SECS + 1)
    assert states(keeper) == {2: "waiting"} and tickets.load(keeper, t["id"])["status"] == "ready"
    assert len(woke) == 1 and woke[0][0] == t["id"]
    assert "security review found a problem" in woke[0][1] and "do not add it again" in woke[0][1]


# -- point 1: commits of a held pull request --------------------------------------------------------------------
class Stack(FakeGitHub):
    def open_prs(self, repo, base):
        return [
            {
                "number": n,
                "headRefOid": self.pr(url(n))["headRefOid"],
                "headRefName": f"pr{n}",
                "isDraft": False,
            }
            for n, p in self.prs.items()
            if p.get("state", "OPEN") == "OPEN"
        ]


class StackGit(FakeGit):
    """commits: number -> the commits of that pull request which the base does not have."""

    def __init__(self, commits):
        super().__init__()
        self.commits = commits

    def fetch_open(self, base, numbers):
        pass

    def own_commits(self, n):
        return frozenset(self.commits[n])


def test_a_pull_request_with_commits_of_one_that_has_a_finding_waits(keeper):  # noqa: F811
    """#5720: #5670 had an open finding; #5696, built on it, had its own OK and took it into develop."""
    add(keeper, 6, 7)
    verdict(keeper, 5, head(5), "problems")
    verdict(keeper, 6, head(6))
    gh = Stack({5: {"files": SECRET}, 6: {"files": SECRET}, 7: {}})
    r, _ = make(keeper, gh, StackGit({5: {head(5)}, 6: {head(5), head(6)}, 7: {head(7)}}))
    assert [e["number"] for e in r.next_batch()] == [7]
    row = rows(keeper)[6]
    assert row["state"] == "waiting" and row["why"].startswith("contains commits of #5, which waits for")
    assert "it found problems" in row["why"] and not row.get("tries")
    verdict(keeper, 5, head(5))  # fixed and reviewed again
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    r.side_look()
    assert rows(keeper)[6]["why"] == runner.IN_LINE


@pytest.mark.parametrize(
    "commits, held",
    [
        ({5: {"a" * 40, head(5)}, 6: {"a" * 40, head(6)}}, True),  # #5 moved on since: part of its commits
        ({5: {head(5), head(6)}, 6: {head(6)}}, False),  # #5 is built on #6, not the other way round
        ({5: {head(5)}, 6: {head(6)}}, False),  # nothing shared
        ({4: {"a" * 40}, 5: {"a" * 40, head(5)}, 6: {"a" * 40, head(6)}}, False),  # both are built on #4
    ],
)
def test_whose_commits_they_are(keeper, commits, held):  # noqa: F811
    add(keeper, 6)
    verdict(keeper, 5, head(5), "problems")
    gh = Stack({n: {"files": SECRET if n == 5 else ("src/app.py",)} for n in commits})
    r, _ = make(keeper, gh, StackGit(commits))
    assert (r.next_batch() == []) is held
    assert ("contains commits of #5" in str(rows(keeper)[6]["why"])) is held


def test_commits_that_cannot_be_compared_keep_it_waiting_without_a_try(keeper):  # noqa: F811
    add(keeper, 6)
    gh = Stack({6: {}})
    gh.open_prs = lambda repo, base: None
    r, _ = make(keeper, gh, StackGit({6: {head(6)}}))
    assert r.next_batch() == []
    row = rows(keeper)[6]
    assert row["state"] == "waiting" and row["why"] == runner.NOT_COMPARED and not row.get("tries")

    def refuse(base, numbers):
        raise Refused("fetch failed")

    git = StackGit({6: {head(6)}})
    git.fetch_open = refuse
    r, _ = make(keeper, Stack({6: {}}), git)
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    assert r.next_batch() == [] and rows(keeper)[6]["state"] == "waiting"


def test_own_commits_with_real_git(keeper, tmp_path):  # noqa: F811
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q")
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    shas = {}
    for n, start in ((5, "develop"), (6, "pr5"), (7, "develop")):
        _git(work, "checkout", "-q", "-b", f"pr{n}", start)
        _git(work, "commit", "-q", "--allow-empty", "-m", f"pr {n}")
        shas[n] = _git(work, "rev-parse", "HEAD")
    bare = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    for n, sha in shas.items():
        _git(bare, "update-ref", f"refs/pull/{n}/head", sha)
    add(keeper, 6, 7)
    verdict(keeper, 5, shas[5], "problems")
    gh = Stack({5: {"files": SECRET, "head": shas[5]}, 6: {"head": shas[6]}, 7: {"head": shas[7]}})
    r, _ = make(keeper, gh, Git(store.folder(keeper), REPO, url=str(bare)))
    assert [e["number"] for e in r.next_batch()] == [7]
    assert "contains commits of #5" in rows(keeper)[6]["why"]
    _git(bare, "update-ref", "refs/heads/develop", shas[5])  # #5 is in develop now: its commits are nobody's
    gh.prs[5]["state"] = "MERGED"
    r.sleep(runner.SECURITY_LOOK_SECS + 1)
    r.side_look()
    assert rows(keeper)[6]["why"] == runner.IN_LINE


# -- point 3: somebody fixes it ------------------------------------------------------------------------------
def _red(ws, tid, woke):
    add(ws, 1, ticket=tid)
    r, _ = make(ws, FakeGitHub({1: {}}), FakeGit(), bad={1})
    r.run()
    assert states(ws) == {1: "out"}
    return [t for t, _ in woke]


def test_a_done_ticket_that_does_not_link_it_gets_one_follow_up_ticket_with_a_helper(ws, woke):
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    tickets.set_status(ws, t["id"], "done", "human:p", person=True)
    (new,) = _red(ws, t["id"], woke)
    got = tickets.load(ws, new)
    assert (
        new != t["id"]
        and got["status"] == "ready"
        and "#1" in got["title"]
        and "Fix the page" in got["title"]
    )
    assert any(x.get("url") == url(1) for x in got["refs"]) and f"--ticket {new}" in woke[0][1]
    assert tickets.load(ws, t["id"])["status"] == "done"
    woke.clear()  # red once more: the same follow-up, not a second one
    store.add(ws, url(1), t["id"], "agent:t", login="bot")
    assert _red(ws, t["id"], woke) == [new] and len(tickets.list_all(ws)) == 2


def test_an_open_ticket_that_links_it_is_used_before_a_new_one(ws, woke):
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    tickets.set_status(ws, t["id"], "done", "human:p", person=True)
    review = tickets.create(ws, "Security review: pull request #1 Fix the page", "human:p")
    other = tickets.create(ws, "Page work goes on", "human:p")
    for x in (review, other):
        tickets.ref_add(ws, x["id"], url(1), "agent:t")
    assert _red(ws, t["id"], woke) == [other["id"]]


def test_its_own_ticket_is_opened_again_before_another_that_links_it(ws, woke):
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    other = tickets.create(ws, "Page work goes on", "human:p")
    for x in (t, other):
        tickets.ref_add(ws, x["id"], url(1), "agent:t")
    tickets.set_status(ws, t["id"], "done", "human:p", person=True)
    assert _red(ws, t["id"], woke) == [t["id"]] and tickets.load(ws, t["id"])["status"] == "ready"


def test_a_follow_up_whose_link_could_not_be_written_is_found_again(ws, monkeypatch):
    from orch import tickets
    from orch.errors import Refused as CoreRefused

    t = tickets.create(ws, "Fix the page", "human:p")
    tickets.set_status(ws, t["id"], "done", "human:p", person=True)

    def refuse(*a, **k):
        raise CoreRefused("busy")

    monkeypatch.setattr(tickets, "ref_add", refuse)
    e = {"ticket": t["id"], "url": url(1), "number": 1}
    new = runner.fixer(ws, e, "red")
    assert new != t["id"] and runner.fixer(ws, e, "red") == new
    assert runner.fixer(ws, {**e, "url": url(12), "number": 12}, "red") != new


def test_a_wont_do_ticket_gets_no_follow_up(ws, woke):
    from orch import tickets

    t = tickets.create(ws, "Dropped", "human:p")
    tickets.set_status(ws, t["id"], "dropped", "human:p", person=True)
    _red(ws, t["id"], woke)
    assert len(tickets.list_all(ws)) == 1 and tickets.load(ws, t["id"])["status"] == "dropped"
