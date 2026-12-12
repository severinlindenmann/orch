"""ORCH-3947 (11 Dec): #4713, the fix for a check that failed every group, was put first in line but waited while
red groups kept splitting, every split red on the same check. A fix runs before any further split; two red groups
in a row that share no member and fail on the same check stop the splitting, hold new groups back and say which
check blocks the queue (queue list, orch needs). The tests replay recorded group histories."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import cli, required_checks, runner, settings, store

CHECK = "workspace / test (ubuntu-latest, 1/2)"
ROLLUP = required_checks.ROLLUP  # CI's roll-up job: a summary check


class Named(FakeGitHub):
    """Every red group fails on CHECK (plus the roll-up), each with its recorded failed test files."""

    def __init__(self, prs, tests=None):
        super().__init__(prs)
        self.tests = tests or {}  # group number tuple -> failed test files of its log

    def failed_checks(self, u):
        if u not in self.groups:
            return frozenset()
        return frozenset({CHECK, ROLLUP})

    def failed_tests(self, u):
        return list(self.tests.get(tuple(self.groups.get(u) or ()), []))


def _record(r, gh):
    """The order of every check run: ('group', members) or ('alone', number)."""
    seen = []
    inner = r.waiter

    def waiter(u, before_merge=None, merge=True, **kw):
        seen.append(("group", gh.groups[u]) if u in gh.groups else ("alone", int(u.rsplit("/", 1)[1])))
        return inner(u, before_merge, merge)

    r.waiter = waiter
    return seen


def _cfg(ws, text="max_group = 4\n"):
    (ws / ".orch" / "config.toml").write_text("[pull_requests]\n" + text)


def test_a_first_fix_added_while_a_group_runs_goes_before_its_split(ws):
    """Recorded: group #1-#4 red; #5 added with --first while it ran. Before: [1,2], [3,4], the halves of those,
    then #5. Now: #5 runs right after the red group, alone, and the split goes on after it."""
    _cfg(ws, "max_group = 4\noverlap = false\n")
    for n in range(1, 5):
        store.add(ws, url(n), None, "agent:t", login="bot")
    gh = Named({n: {} for n in range(1, 6)} | {5: {"fresh": True}})
    r, _ = make(ws, gh, FakeGit(), red_on_base={3})
    seen = _record(r, gh)
    inner = r.waiter

    def waiter(u, before_merge=None, merge=True, **kw):
        if not store.find(store.read(ws), url(5)):  # the fix arrives while the first group runs
            store.add(ws, url(5), None, "agent:t", first=True, login="bot")
        return inner(u, before_merge, merge)

    r.waiter = waiter
    r.run()
    assert seen[0] == ("group", [1, 2, 3, 4])
    assert seen[1] == ("alone", 5)  # the fix next, alone (its own checks green, develop did not touch it)
    assert states(ws)[5] == "merged"
    assert states(ws) == {1: "merged", 2: "merged", 3: "out", 4: "merged", 5: "merged"}


def test_a_fix_stops_a_split_halfway(ws):
    """The fix is added while the first half runs: the second half waits again (no try used) behind the fix."""
    _cfg(ws, "max_group = 4\noverlap = false\n")
    for n in range(1, 5):
        store.add(ws, url(n), None, "agent:t", login="bot")
    gh = Named({n: {} for n in range(1, 6)} | {5: {"fresh": True}})
    r, _ = make(ws, gh, FakeGit(), red_on_base={4})
    seen = _record(r, gh)
    inner = r.waiter

    def waiter(u, before_merge=None, merge=True, **kw):
        if gh.groups.get(u) == [1, 2]:
            store.add(ws, url(5), None, "agent:t", first=True, login="bot")
        return inner(u, before_merge, merge)

    r.waiter = waiter
    r.process(r.next_batch())
    assert seen == [("group", [1, 2, 3, 4]), ("group", [1, 2])]
    left = {x["number"]: x for x in store.read(ws)}
    assert left[3]["state"] == left[4]["state"] == "waiting"
    assert not left[3].get("tries") and left[3]["why"] == runner.FIX_FIRST
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [5]  # the fix, alone, though #3 and #4 stand before it in the file


def test_every_split_red_on_the_same_check_stops_the_queue_and_says_which_check(ws, capsys, monkeypatch):
    """Recorded from 11 Dec: every group and every part red on one check. #1 leaves (red alone, as before); #2,
    red alone on the same check with nothing shared with #1, blocks the queue: no more splits, no tries used."""
    _cfg(ws, "max_group = 4\noverlap = false\n")
    for n in range(1, 7):
        store.add(ws, url(n), None, "agent:t", login="bot")
    gh = Named({n: {} for n in range(1, 8)} | {7: {"fresh": True}})
    lines: list[str] = []
    r, _ = make(ws, gh, FakeGit(), red_on_base={1, 2, 3, 4, 5, 6}, log=lines.append)
    seen = _record(r, gh)
    r.process(r.next_batch())
    assert seen == [("group", [1, 2, 3, 4]), ("group", [1, 2]), ("group", [1]), ("group", [2])], seen
    got = states(ws)
    assert got[1] == "out" and all(got[n] == "waiting" for n in (2, 3, 4, 5, 6))
    assert not any(x.get("tries") for x in store.read(ws))
    (b,) = store.blocks(ws)
    assert b["checks"] == [CHECK] and b["groups"] == [gh_url(gh, [1]), gh_url(gh, [2])]
    assert any("stops splitting" in x and CHECK in x for x in lines)
    # no new group: the next round takes nothing, and the entries say why
    assert r.next_batch() == []
    assert all(x["why"].startswith(runner.BLOCKED) for x in store.waiting(ws))
    # queue list and orch needs name the check
    monkeypatch.setattr(cli, "_root", lambda start: ws)
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    monkeypatch.setattr(cli.time, "time", lambda: r.clock())
    assert cli.main(["queue", "list"]) == 0
    out = capsys.readouterr().out.splitlines()[-1]
    assert out.startswith(f"acme/app: The merge queue is stopped: {CHECK} failed in two groups in a row")
    assert cli.main(["queue", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["blocked"][0]["checks"] == [CHECK]
    assert cli.main(["needs", "--json"]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["kind"] == "pull-requests:blocked" and CHECK in row["text"] and row["tone"] == "bad"
    _valid_needs([row])
    # a fix still runs, alone; once it merged the block is gone and the others run again without a pause
    store.add(ws, url(7), None, "agent:t", first=True, login="bot")
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [7]
    r.process(batch)
    assert states(ws)[7] == "merged" and store.blocks(ws) == []
    assert all(not float(x.get("not_before") or 0) for x in store.waiting(ws))
    assert cli.main(["needs", "--json"]) == 0 and json.loads(capsys.readouterr().out) == []


def test_groups_run_and_split_again_after_the_block_time(ws):
    """Two different bad pull requests that fail the same check never stop the queue for good."""
    _cfg(ws, "max_group = 4\noverlap = false\n")
    for n in range(1, 5):
        store.add(ws, url(n), None, "agent:t", login="bot")
    gh = Named({n: {} for n in range(1, 5)})
    r, _ = make(ws, gh, FakeGit(), red_on_base={1, 2})
    r.process(r.next_batch())
    assert store.blocks(ws) and r.next_batch() == []
    r.sleep(runner.BLOCK_RETRY_SECS + 1)
    batch = r.next_batch()
    assert sorted(e["number"] for e in batch) == [2, 3, 4]


def test_red_groups_that_share_a_member_or_fail_in_other_tests_do_not_block(ws):
    _cfg(ws)
    gh = Named({})
    r, _ = make(ws, gh, FakeGit())
    a = [{"url": url(1)}, {"url": url(2)}]
    r.red_checks = frozenset({CHECK})
    assert not r.red_streak("acme/app", "develop", "g1", a, ["test_a.py"])
    assert not r.red_streak("acme/app", "develop", "g2", a[:1], ["test_a.py"])  # a part of it: the split
    assert not r.red_streak("acme/app", "develop", "g3", [{"url": url(3)}], ["test_b.py"])  # other test file
    r.red_checks = frozenset({ROLLUP, "lint"})  # the roll-up check alone says nothing; lint is another check
    assert not r.red_streak("acme/app", "develop", "g4", [{"url": url(4)}], [])
    assert store.blocks(ws) == []


def test_flaky_and_summary_checks_never_block(ws):
    _cfg(ws, 'flaky_checks = ["addons / *"]\n')
    got = settings.blocking_checks(ws, {ROLLUP, "addons / dashboard-clickthroughs", CHECK, ""})
    assert got == frozenset({CHECK})


def test_a_damaged_block_file_blocks_nothing(ws):
    (store.folder(ws)).mkdir(parents=True, exist_ok=True)
    (store.folder(ws) / "blocked.json").write_text("{not json", encoding="utf-8")
    assert store.blocks(ws) == []
    store.set_block(ws, "acme/app", "develop", None)  # clearing a damaged file is fine


def gh_url(gh, members):
    return next(u for u, m in gh.groups.items() if m == members)


def _valid_needs(rows):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((Path(__file__).resolve().parents[3] / "contracts" / "needs.schema.json").read_text())
    jsonschema.validate(rows, schema)
