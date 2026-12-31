"""stuckwake (ORCH-6171): one wake per pull request, commit and state, at most 3 such helpers at once, no second
wake after the merge queue's or the failed checks watcher's own. No helper is started: runs.start is faked."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_checks import FakeGitHub as ChecksGitHub
from test_checks import Waker, job, tend
from test_queue import FakeGit, make
from test_queue import FakeGitHub as QueueGitHub
from test_stuck_wait import LATER, T0, pr, ticket, url

from orch_pull_requests import checks, cli, store, stuckwake

HEAD, NEW = "a" * 40, "b" * 40


class Helpers:
    """The helpers that work: a start makes the ticket active and held, finish() ends it."""

    def __init__(self):
        self.started: list[str] = []
        self.alive: set[str] = set()
        self.fail: Exception | None = None

    def start(self, root, tid, by, *, priority="normal"):
        from orch import runs_live, tickets

        assert by == runs_live.AUTOMATION_BY and priority == "low"
        if self.fail:
            raise self.fail
        self.started.append(tid)
        self.alive.add(tid)
        tickets.apply_op(root, tid, lambda t: t.update(status="active"), by="agent:t")
        return {"run": f"r_{len(self.started)}"}

    def finish(self, root, tid, status="review"):
        from orch import tickets

        self.alive.discard(tid)
        tickets.apply_op(root, tid, lambda t: t.update(status=status), by="agent:t")


@pytest.fixture
def helpers(monkeypatch):
    from orch import runs

    h = Helpers()
    monkeypatch.setattr(runs, "start", h.start)
    real = runs.snapshot

    def snapshot(root, tid=None, **k):
        got = real(root, tid, **k)
        got.held = got.held or tid in h.alive
        return got

    monkeypatch.setattr(runs, "snapshot", snapshot)
    return h


def wait_again(ws: Path, tid: str, n: int) -> None:
    from orch import tickets

    def op(x):
        x["status"], x["waiting_on"] = "waiting", {"kind": "pr", "ref": url(n)}
        x.pop("waits", None)

    tickets.apply_op(ws, tid, op, by="agent:t")


def stuck(ws: Path, *prs: tuple, head: str = HEAD, at: float = T0) -> dict:
    """These (number, state) are read at `at` and again 30 minutes later: the second pass's result."""
    for when in (at, at + LATER - T0):
        for n, word in prs:
            pr(ws, n, word, when, head=head)
        got = stuckwake.run(ws, now=when)
    return got


def status(ws: Path, tid: str) -> str:
    from orch import tickets

    return tickets.load(ws, tid)["status"]


@pytest.mark.parametrize("word", ["conflict", "checks failed"])
def test_it_wakes_the_helper_once_and_says_why(ws, helpers, word):
    from orch import runs, tickets

    t = ticket(ws, 1)
    got = stuck(ws, (1, word))
    assert helpers.started == [t] and len(got["woke"]) == 1 and got["show"] == []
    [item] = runs.undelivered(ws, t)
    assert url(1) in item["text"] and HEAD[:7] in item["text"] and "queue add" in item["text"]
    said = [h["text"] for h in tickets.load(ws, t)["history"]]
    assert any(url(1) in x and "started the helper (run r_1)" in x for x in said)
    assert not tickets.active_waits(tickets.load(ws, t))
    stuckwake.run(ws, now=LATER)
    assert helpers.started == [t]


def test_waiting_again_unchanged_is_shown_not_woken(ws, helpers):
    t = ticket(ws, 1)
    stuck(ws, (1, "conflict"))
    helpers.finish(ws, t)
    wait_again(ws, t, 1)
    got = stuck(ws, (1, "conflict"), at=LATER + 60)
    assert helpers.started == [t] and status(ws, t) == "waiting"
    assert [(r["ticket"], r["state"], r["act"]) for r in got["show"]] == [(t, "conflict", "show")]


def test_a_new_commit_or_state_wakes_again_but_never_a_fourth_time(ws, helpers):
    t = ticket(ws, 1)
    at = T0
    for word, head in [
        ("conflict", HEAD),
        ("checks failed", HEAD),
        ("conflict", NEW),
        ("conflict", "c" * 40),
    ]:
        got = stuck(ws, (1, word), head=head, at=at)
        if status(ws, t) != "waiting":
            helpers.finish(ws, t)
            wait_again(ws, t, 1)
        at += 7200
    assert helpers.started == [t, t, t]
    assert [r["act"] for r in got["show"]] == ["show"]


def test_draft_and_not_queued_wake_nobody(ws, helpers):
    ticket(ws, 1)
    ticket(ws, 2)
    got = stuck(ws, (1, "draft"), (2, "ready to merge"))
    assert helpers.started == [] and len(got["show"]) == 2


def test_at_most_three_at_once(ws, helpers):
    ids = [ticket(ws, n) for n in range(1, 6)]
    prs = [(n, "conflict") for n in range(1, 6)]
    stuck(ws, *prs)
    assert len(helpers.started) == 3 and [status(ws, t) for t in ids].count("waiting") == 2
    stuckwake.run(ws, now=LATER)
    assert len(helpers.started) == 3
    helpers.finish(ws, helpers.started[0])
    stuckwake.run(ws, now=LATER)
    assert len(helpers.started) == 4


def test_a_start_that_waits_in_line_counts_and_the_next_ones_wait(ws, helpers, monkeypatch):
    from orch import runs, runs_live

    line: list = []
    monkeypatch.setattr(runs_live, "waiting_line", lambda root, closed=None: list(line))

    def busy(root, tid, by, *, priority="normal"):
        line.append((tid, priority))
        raise runs.Busy("in line", {"pending": True})

    monkeypatch.setattr(runs, "start", busy)
    ids = [ticket(ws, n) for n in (1, 2)]
    stuck(ws, (1, "conflict"), (2, "conflict"))
    assert len(line) == 1 and line[0][1] == "low"
    assert [status(ws, t) for t in ids].count("waiting") == 1
    assert len(stuckwake._at_work(ws, stuckwake._read(ws))) == 1


def test_other_waiting_starts_go_first(ws, helpers, monkeypatch):
    from orch import runs_live

    t = ticket(ws, 1)
    monkeypatch.setattr(runs_live, "waiting_line", lambda root, closed=None: [("t_other1", "normal")])
    stuck(ws, (1, "conflict"))
    assert helpers.started == [] and status(ws, t) == "waiting"


@pytest.mark.parametrize(
    ("module", "name", "value"),
    [
        ("brake", "paused", {"by": "human:p"}),
        ("limitstop", "active", {"until": "2031-01-01T00:00:00Z"}),
        ("history", "wait_here", False),  # the wait came through sync
        ("runs_live", "person_stopped", True),
        ("crashstop", "held", True),
    ],
)
def test_what_starts_nothing_and_keeps_the_wait(ws, helpers, monkeypatch, module, name, value):
    import importlib

    t = ticket(ws, 1)
    target = importlib.import_module(f"orch.{module}")
    with monkeypatch.context() as m:
        m.setattr(target, name, lambda *a, **k: value)
        stuck(ws, (1, "conflict"))
        assert helpers.started == [] and status(ws, t) == "waiting"
    stuckwake.run(ws, now=LATER)
    assert helpers.started == [t]  # nothing was used up


def test_a_start_that_fails_is_said_and_not_tried_again(ws, helpers):
    from orch import tickets

    t = ticket(ws, 1)
    helpers.fail = RuntimeError("no tool")
    stuck(ws, (1, "conflict"))
    assert any("could not start: no tool" in h["text"] for h in tickets.load(ws, t)["history"])
    helpers.fail = None
    wait_again(ws, t, 1)
    stuckwake.run(ws, now=LATER)
    assert helpers.started == []


def test_two_stuck_pull_requests_of_one_ticket_are_one_start(ws, helpers):
    from orch import runs

    t = ticket(ws, 1, 2)
    stuck(ws, (1, "conflict"), (2, "checks failed"))
    assert helpers.started == [t]
    [item] = runs.undelivered(ws, t)
    assert url(1) in item["text"] and url(2) in item["text"]


@pytest.mark.parametrize("head", [HEAD, None])
def test_no_second_wake_after_the_merge_queues_own(ws, helpers, woke, head):
    t = ticket(ws, 1)
    store.add(ws, url(1), t, "agent:t", login="bot")
    r, _ = make(ws, QueueGitHub({1: {}}), FakeGit())
    entry = dict(store.read(ws)[0], head=head)
    r.finish(entry, store.OUT, f"{url(1)} left: checks failed", "checks failed")
    assert len(woke) == 1
    got = stuck(ws, (1, "checks failed"))
    assert helpers.started == [] and [x["state"] for x in got["show"]] == ["checks failed"]
    stuck(ws, (1, "checks failed"), head=NEW, at=LATER + 3600)
    assert helpers.started == [t]  # a new commit is its own failure


def test_no_second_wake_after_the_failed_checks_watcher(ws, helpers):
    t = ticket(ws, 1)
    checks.set_on(ws, True)
    waker = Waker()
    tend(ws, ChecksGitHub({1: [job("test", "FAILURE", 11)]}, head=HEAD), waker=waker)
    assert len(waker.calls) == 1
    stuck(ws, (1, "checks failed"))
    assert helpers.started == [] and status(ws, t) == "waiting"


def test_the_failed_checks_watcher_stays_quiet_after_this_wake(ws, helpers):
    ticket(ws, 1)
    stuck(ws, (1, "checks failed"))
    checks.set_on(ws, True)
    waker = Waker()
    got = tend(ws, ChecksGitHub({1: [job("test", "FAILURE", 11)]}, head=HEAD), waker=waker)
    assert waker.calls == [] and got["woke"] == []


def test_a_damaged_list_wakes_nobody(ws, helpers):
    ticket(ws, 1)
    store.folder(ws).mkdir(parents=True, exist_ok=True)
    (store.folder(ws) / "woken.json").write_text("{", encoding="utf-8")
    with pytest.raises(store.Refused):
        stuck(ws, (1, "conflict"))
    assert helpers.started == []


def test_the_watchers_round_runs_it(ws, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_tend", lambda root: {})
    monkeypatch.setattr(stuckwake, "run", lambda root: (seen.append(root), {"woke": [], "show": []})[1])
    cli._watch_round(ws)
    assert seen == [ws]
