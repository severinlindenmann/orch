"""`orch pull-requests queue base-check` (ORCH-4655): red twice in a row on the branch the queue merges into."""

import pytest

from orch_pull_requests import basecheck, cli, store


def r(conclusion, wf="ci", status="completed"):
    return {"workflowName": wf, "status": status, "conclusion": conclusion}


@pytest.mark.parametrize(
    "runs,red",
    [
        ([], []),
        ([r("failure")], []),
        ([r("failure"), r("success"), r("failure")], []),
        ([r("failure"), r("failure"), r("success")], ["ci"]),
        ([r("failure"), r("timed_out")], ["ci"]),
        # a run still going, a cancelled one and another workflow's say nothing about this one
        ([r(None, status="in_progress"), r("failure"), r("cancelled"), r("failure")], ["ci"]),
        ([r("failure"), r("failure", "smoke"), r("success"), r("success", "smoke")], []),
    ],
)
def test_twice_red(runs, red):
    assert basecheck.twice_red(runs) == red


class Hub:
    def __init__(self, runs):
        self.runs, self.asked = runs, []

    def _json(self, *args):
        self.asked.append(args)
        return self.runs


@pytest.fixture
def row(monkeypatch):
    rows = [{"repo": "o/r", "base": "develop", "state": store.MERGED}]
    monkeypatch.setattr(store, "read", lambda root, **k: rows)
    return rows


def test_check_reads_the_base_of_the_newest_row(ws, row):
    hub = Hub([r("failure"), r("failure")])
    assert basecheck.check(ws, lambda: hub) == (1, "develop of o/r: ci")
    assert "develop" in hub.asked[0] and "o/r" in hub.asked[0]
    assert basecheck.check(ws, lambda: Hub([r("success")]))[0] == 0


def test_no_answer_is_not_known_and_an_empty_queue_asks_nobody(ws, row):
    assert basecheck.check(ws, lambda: Hub(None))[0] == 3

    def no_gh():
        raise store.Refused("no gh")

    assert basecheck.check(ws, no_gh)[0] == 3
    row.clear()
    assert basecheck.check(ws, no_gh)[0] == 0


def test_the_command_prints_the_line_and_ends_with_the_code(ws, row, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_github", lambda: Hub([r("failure"), r("failure")]))
    assert cli.main(["queue", "base-check"]) == 1
    assert capsys.readouterr().out == "develop of o/r: ci\n"
