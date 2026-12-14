"""ORCH-3817: the merge queue runner neither exits past a fresh add nor dies on an error outside process()."""

from __future__ import annotations

from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import cli, runner, store


def test_an_add_while_the_runner_lets_go_of_its_lock_is_still_taken(ws, monkeypatch):
    """A queue add between the runner's last look and its lock drop sees a live runner and starts none: the
    runner reads the line again once the lock is free and takes the lock back for it."""
    runs, seen = [], []

    class Ends:
        new_code, gave_up = False, False

        def __init__(self, *a, **k):
            pass

        def run(self):
            runs.append(cli.runner_alive(ws))  # the lock is held while the round runs
            return 0

        def has_work(self):
            seen.append(cli.runner_alive(ws))  # the line is read only once the lock is free
            return len(runs) == 1  # first look: the add that came in; second look: nothing waits

    monkeypatch.setattr(runner, "Runner", Ends)
    monkeypatch.setattr(cli, "_github", lambda: None)
    assert cli._run(ws) == 0
    assert runs == [True, True] and seen == [False, False] and not cli.runner_alive(ws)


def test_an_error_in_next_batch_pauses_and_the_round_is_tried_again(ws):
    """A store write that stays locked (store.Refused) outside process() does not end the runner."""
    store.add(ws, url(1), None, "agent:t", login="bot")
    r, calls = make(ws, FakeGitHub({1: {}}), FakeGit())
    lines = []
    r.log = lines.append
    real, tries = r.next_batch, []

    def flaky(*a, **k):
        tries.append(1)
        if len(tries) == 1:
            raise store.Refused("The queue file stays locked.")
        return real(*a, **k)

    r.next_batch = flaky
    r.run()
    assert states(ws) == {1: "merged"} and len(calls) == 1 and not r.gave_up
    assert any("hit an error (Refused" in s and "tries again" in s for s in lines)


def test_an_error_in_retry_after_a_failed_process_does_not_end_the_runner(ws):
    store.add(ws, url(1), None, "agent:t", login="bot")
    r, _ = make(ws, FakeGitHub({1: {}}), FakeGit())
    lines = []
    r.log = lines.append
    real_process, real_retry, n = r.process, r.retry, []

    def process(batch):
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("boom")
        return real_process(batch)

    def retry(*a, **k):
        if len(n) == 1:
            raise ValueError("damaged queue file")
        return real_retry(*a, **k)

    r.process, r.retry = process, retry
    r.recover = lambda: None
    r.run()  # before ORCH-3817 the ValueError from retry ended the runner with a traceback
    assert n == [1, 1] and not r.gave_up and states(ws) == {1: "merged"}  # back in line, then merged
    assert any("hit an error (ValueError: damaged queue file)" in s for s in lines)


def test_a_fault_that_stays_stops_the_runner_after_a_few_rounds_and_it_is_not_taken_up_again(ws, monkeypatch):
    """No endless loop (ORCH-2372): ROUND_FAILS errors in a row end the runner, and cli._run does not take the
    lock back for the entry that still waits."""
    store.add(ws, url(1), None, "agent:t", login="bot")
    r, calls = make(ws, FakeGitHub({1: {}}), FakeGit())
    lines = []
    r.log = lines.append

    def broken(*a, **k):
        raise store.Refused("The queue file stays locked.")

    r.next_batch = broken
    r.run()
    assert r.gave_up and calls == [] and states(ws) == {1: "waiting"}
    assert sum("tries again" in s for s in lines) == runner.ROUND_FAILS - 1
    assert "rounds in a row" in lines[-1]

    made = []
    monkeypatch.setattr(runner, "Runner", lambda *a, **k: made.append(1) or r)
    monkeypatch.setattr(cli, "_github", lambda: None)
    r.run = lambda: 0
    assert cli._run(ws) == 1 and made == [1] and not cli.runner_alive(ws)
