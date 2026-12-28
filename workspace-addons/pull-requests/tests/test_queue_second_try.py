"""The check on this computer waits for room, and a test that passes only on its second try is counted (ORCH-6597)."""

from __future__ import annotations

import sys
import time

import pytest
from orch import runs_live, tickets
from test_queue import make, states
from test_queue_local_check import (  # noqa: F401  (fixtures)
    BuiltGit,
    StatusHub,
    _add,
    _copy,
    _set,
    check_repo,
    orch_repository,
    quiet_computer,
)

from orch_pull_requests import localcheck, runner

T = "workspace-addons/dashboard/tests/test_a.py::test_b"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(localcheck, "ROOM_LOOK", 0.01)
    monkeypatch.setattr(runs_live, "_load", lambda: (0.1, 8))
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)


def test_a_busy_computer_sends_the_group_to_github(ws, monkeypatch):
    _set(ws, group_check="local")
    _add(ws, 1, 2)
    monkeypatch.setattr(localcheck, "ROOM_SECS", 0.05)
    monkeypatch.setattr(runs_live, "_load", lambda: (30.0, 8))
    monkeypatch.setattr(localcheck, "_run", lambda *a, **k: pytest.fail("the check started"))
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, calls = make(ws, gh, git)
    r.run()
    assert states(ws) == {1: "merged", 2: "merged"} and len(calls) == 1 and gh.posted == []
    assert localcheck.LOCAL_LINE not in gh.bodies[0]
    row = localcheck.rows(ws)[-1]
    assert row["local"] == "skipped" and "load 30.0 on 8 cores" in row["line"]
    got = localcheck.summary(ws)
    assert got["local"]["busy"] == 1 and got["local"]["fell_back"] == 0
    assert "1 went there because this computer was busy" in localcheck.text(got)


def test_it_starts_as_soon_as_there_is_room():
    said = ["busy", "busy", None]
    assert localcheck.wait_for_room(lambda: said.pop(0)) is None and said == []


def test_no_helper_starts_while_the_check_runs_and_a_person_still_can(monkeypatch):
    seen = []

    def run(*a):
        seen.append((runs_live.busy_words(own=True), runs_live.busy_words(own=False)))
        return localcheck.Result(localcheck.GREEN, 1.0, "ok")

    monkeypatch.setattr(localcheck, "_run", run)
    localcheck.run(None, "a", "b", ["x"], room=lambda: None)
    localcheck.run(None, "a", "b", ["x"])  # side by side: it holds nobody
    assert seen == [("the computer is busy (a check before a merge runs on it)", None), (None, None)]
    assert runs_live.busy_words(own=True) is None


def _check(git, heads, code, told):
    script = (
        "import json, os, sys\n"
        f"open(os.environ['ORCH_CHECK_AGAIN'], 'w').write(json.dumps({told!r}))\n"
        f"print('the first try said why'); sys.exit({code})"
    )
    return localcheck.run(git, heads["1"], heads["base"], [sys.executable, "-c", script])


def test_the_check_says_which_tests_needed_a_second_try(ws, check_repo):  # noqa: F811
    git, heads = _copy(ws, check_repo)
    res = _check(git, heads, 0, {"green": [T], "red": []})
    assert res.verdict == "green" and res.again == [T]
    assert res.line.endswith("; passed on the second try: test_a.py::test_b")
    assert "the first try said why" in res.out  # kept, so the cause can be found
    res = _check(git, heads, 1, {"green": [], "red": [T]})
    assert (
        res.verdict == "red"
        and res.again == []
        and "not green on the second try: test_a.py::test_b" in res.line
    )


def _again(ws, *days_ago, test=T):
    for d in days_ago:
        localcheck.record(ws, mode="again", sha="a" * 40, tests=[test], at=time.time() - d * 86400)


def test_three_times_in_a_week_makes_one_ticket(ws):
    _again(ws, 8, 2, 1)
    assert localcheck.again_ticket(ws, runner.BY) is None  # one of the three is older than a week
    _again(ws, 0.01)
    tid = localcheck.again_ticket(ws, runner.BY)
    t = tickets.load(ws, tid)
    assert "test_a.py::test_b" in t["title"] and f"{T}: 3 times" in t["note"]
    _again(ws, 0, 0, 0)
    assert localcheck.again_ticket(ws, runner.BY) is None  # its ticket is open
    assert localcheck.summary(ws)["again"] == {T: 6}
    assert f"6 time(s): {T}" in localcheck.text(localcheck.summary(ws))


def test_after_its_ticket_is_closed_a_test_counts_from_there(ws, monkeypatch):
    _again(ws, 3, 2, 1)
    tid = localcheck.again_ticket(ws, runner.BY)
    real = tickets.load
    monkeypatch.setattr(
        tickets, "load", lambda root, t: {**real(root, t), "status": "done"} if t == tid else real(root, t)
    )
    assert localcheck.again_ticket(ws, runner.BY) is None
    for _ in range(3):
        localcheck.record(ws, mode="again", tests=[T], at=time.time() + 5)
    assert localcheck.again_ticket(ws, runner.BY) not in (None, tid)


def test_the_runner_counts_them_and_a_failed_count_changes_no_verdict(ws, monkeypatch):
    r, _ = make(ws, StatusHub({}), BuiltGit())
    ok = localcheck.Result(localcheck.GREEN, 1.0, "ok", again=[T])
    monkeypatch.setattr(localcheck, "run", lambda *a, **k: ok)
    assert r.local_check("acme/app", "a" * 40, "b") is ok
    assert [x["tests"] for x in localcheck.rows(ws) if x["mode"] == "again"] == [[T]]
    monkeypatch.setattr(localcheck, "record", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    assert r.local_check("acme/app", "a" * 40, "b") is ok
