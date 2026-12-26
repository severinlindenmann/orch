"""Bugs found by reading the add-on, second round (23 Dec 2026). Each test failed on develop before its fix.

1. Merge when green picked a pull request's queue entry by its place in the file. An entry the runner put back
   to the front stands before the older, finished entry of the same pull request, so the watcher took the
   finished one: the switch turned off left the pull request in line, and a pull request that waited in line
   was "put in line" again every ten minutes until its three tries were used up.
2. A refusal of the core (a ticket that does not exist) with --json printed nothing on stdout.
3. The last lines of a failed job's log were cut at their last tab: a diff of tab-indented code lost its
   +/- marks and everything before the tab.
4. A look at one ticket's pull requests (Refresh) dropped the open pull requests other tickets link when the
   repository has more open ones than one read lists.
5. The failed-checks wake said "again after one rerun" for a job whose rerun GitHub refused: it never ran again.
6. A queue, group or block file whose list is a number or true ended every queue command in a traceback.
"""

from __future__ import annotations

import json

import pytest
import test_checks as tc
import test_switch as ts
from prpage_util import FakeGitHub as PageGitHub
from prpage_util import add_ticket, gql_pr

from orch_pull_requests import broken, checks, cli, poll, store

PR = "https://github.com/acme/app/pull/{}"


# -- 1 ---------------------------------------------------------------------------------------------------------
def back_in_front_of_its_old_entry(ws) -> str:
    """The line [1 waiting, 2 waiting, 1 out]: pull request 1 left once, was put in line again by the switch,
    taken by the runner and put back to the front (a new commit, a pause, a red base)."""
    store.add(ws, PR.format(2), None, "human:p", login="helper-bot")
    tid = ts.ticket(ws, 1)
    gh = ts.FakeGitHub({1: {}})
    assert ts.tend(ws, gh)["added"] == [PR.format(1)]
    store.set_state(ws, PR.format(1), store.OUT, "the group could not be built")
    assert ts.tend(ws, gh, clock=lambda: 2000.0)["added"] == [PR.format(1)]  # ten minutes later: again
    (row,) = [r for r in store.read(ws) if r["number"] == 1 and r["state"] == store.WAITING]
    assert store.claim(ws, [row]) == [row]
    store.back_to_front(ws, [PR.format(1)], "it got a new commit; waits again")
    assert [(r["number"], r["state"]) for r in store.read(ws)] == [(1, "waiting"), (2, "waiting"), (1, "out")]
    return tid


def test_a_pull_request_back_at_the_front_is_not_put_in_line_again(ws):
    back_in_front_of_its_old_entry(ws)
    gh = ts.FakeGitHub({1: {}})
    for at in (2700.0, 3400.0, 4100.0):  # it waits in line the whole time
        got = ts.tend(ws, gh, clock=lambda at=at: at)
        assert got["added"] == [] and got["skipped"] == []
    assert gh.calls == []  # in line: GitHub is not even asked


def test_switch_off_takes_out_an_entry_that_stands_before_its_old_one(ws):
    from orch import tickets

    tid = back_in_front_of_its_old_entry(ws)
    tickets.ext_set(ws, tid, "pull-requests", json.dumps({"merge_when_green": "off"}), "human:p")
    got = ts.tend(ws, ts.FakeGitHub({1: {}}), clock=lambda: 2700.0)
    assert got["removed"] == [PR.format(1)]
    assert [(r["number"], r["state"]) for r in store.read(ws)] == [(1, "out"), (2, "waiting"), (1, "out")]


# -- 2 ---------------------------------------------------------------------------------------------------------
def test_a_refusal_of_the_core_is_on_stdout_too_with_json(ws, capsys):
    assert cli.main(["queue", "add", PR.format(1), "--ticket", "NOPE-1", "--json"]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out) == {"error": err.strip()} and "NOPE-1" in err


# -- 3 ---------------------------------------------------------------------------------------------------------
GH = "lint\tRun gofmt -d .\t2026-12-23T01:02:03.1234567Z "  # what gh puts in front of every log line


def test_the_log_end_keeps_a_line_that_has_a_tab_in_it():
    log = f"{GH}--- a/main.go\n{GH}-\tif err != nil {{\treturn err }}\n{GH}+\tif err != nil {{\n"
    assert checks.log_end(log).splitlines() == [
        "--- a/main.go",
        "- if err != nil { return err }",
        "+ if err != nil {",
    ]


def test_a_failing_test_is_found_on_a_line_that_has_a_tab_in_it():
    log = f"{GH}not ok 3 - parses a row\twith a tab\n"
    assert broken.failing_test(log) == "parses a row with a tab"


# -- 4 ---------------------------------------------------------------------------------------------------------
def test_a_look_at_one_ticket_keeps_the_open_pull_requests_other_tickets_link(prws):
    one = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2", [{"url": PR.format(9)}])
    github = PageGitHub({"acme/app": [gql_pr(1), gql_pr(2), gql_pr(9)]})

    def fetch(
        repo, numbers=None
    ):  # the repository has more open pull requests than one read lists (OPEN_MAX)
        got = github(repo, numbers)
        return {**got, "open": [r for r in got["open"] if r["number"] != 9]}

    poll.once(prws, fetch=fetch)
    assert sorted(poll.load(prws)["prs"]) == [PR.format(1), PR.format(2), PR.format(9)]
    poll.refresh_one(prws, one, cached=False, fetch=fetch)  # Refresh on the first ticket asks only about #1
    data = poll.load(prws)
    assert sorted(data["prs"]) == [PR.format(1), PR.format(2), PR.format(9)]
    assert sorted(data["repos"]["acme/app"]["open"]) == [1, 2, 9]


def test_the_pass_itself_still_drops_an_open_row_github_no_longer_answers_for(prws):
    """What stays as it was (#2662): the pass asks about every link, so a row it gets no answer for is old."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2", [{"url": PR.format(9)}])
    github = PageGitHub({"acme/app": [gql_pr(1), gql_pr(9)]})
    poll.once(prws, fetch=github)
    github.prs["acme/app"] = [gql_pr(1)]  # GitHub no longer shows #9 at all
    poll.once(prws, fetch=github)
    assert sorted(poll.load(prws)["prs"]) == [PR.format(1)]


# -- 5 ---------------------------------------------------------------------------------------------------------
def test_a_refused_rerun_is_not_called_a_rerun_in_the_wake(ws):
    checks.set_on(ws, True)
    tc.ticket(ws, 1)
    gh, waker = tc.FakeGitHub({1: [tc.job("e2e", "CANCELLED", 12)]}, rerun_ok=False), tc.Waker()
    tc.tend(ws, gh, waker=waker)
    (call,) = waker.calls
    assert "`ci / e2e`: cancelled" in call[1] and "again after one rerun" not in call[1]


# -- 6 ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", ["5", "true"])
def test_a_file_whose_list_is_a_number_or_true_reads_as_empty(ws, value, capsys):
    d = store.folder(ws)
    d.mkdir(parents=True)
    for name, key in (("queue.json", "entries"), ("groups.json", "groups"), ("blocked.json", "blocks")):
        (d / name).write_text(f'{{"{key}": {value}}}', encoding="utf-8")
    assert store.read(ws) == [] and store.groups(ws) == [] and store.blocks(ws) == []
    assert cli.main(["queue", "list"]) == 0
    assert capsys.readouterr().out.strip() == "The merge queue is empty."
