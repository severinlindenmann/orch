"""ORCH-4929: `queue list`, `--wait` and the Pull requests page say the same why for a waiting pull request."""

from __future__ import annotations

import json
import time

import pytest
from test_queue import url

from orch_pull_requests import cli, picture, store, view

REPO = "acme/app"


@pytest.fixture
def line(ws, monkeypatch):
    for n in (1, 2, 3):
        store.add(ws, url(n), None, "agent:t", login="bot", base="develop")
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    return ws


def _all(ws, capsys, alive=True):
    """{number: (picture, its line in the list, the page's note)}"""
    now = time.time()
    pic = {p["url"]: p for p in picture.picture(ws, alive, now=now)}
    capsys.readouterr()
    assert cli.main(["queue", "list"]) == 0
    text = capsys.readouterr().out.splitlines()
    page = view._queue_state(ws, view._queue_rows(store.read(ws)), alive, now)
    return {
        n: (pic[url(n)], next(x for x in text if url(n) + " " in x), page[url(n)]["note"]) for n in (1, 2, 3)
    }


def test_in_line_paused_and_being_checked(line, capsys):
    store.set_state(line, url(1), store.RUNNING, "in the group being checked")
    store.set_state(
        line, url(2), store.WAITING, "waits again: no room", not_before=time.time() + 600, tries=2
    )
    got = _all(line, capsys)
    assert [got[n][0]["state"] for n in (1, 2, 3)] == [picture.CHECKED, picture.PAUSED, picture.LINE]
    assert [got[n][0]["place"] for n in (1, 2, 3)] == [0, 1, 2] and got[2][0]["tries"] == 2
    assert got[2][0]["why"] == "waits again: no room; tries again by itself in 10 min."
    assert got[2][1].endswith(got[2][0]["why"])
    assert got[2][2] == "1st in line, paused. No room; tries again by itself in 10 min."
    assert got[3][1].endswith("waiting in line") and got[3][2] == "2nd in line."


def test_a_blocking_check_is_the_why_of_all_but_the_fix(line, capsys):
    store.set_block(line, REPO, "develop", {"checks": ["perf"], "groups": [], "retry_at": time.time() + 1800})
    store.add(line, url(3), None, "agent:t", first=True)
    got = _all(line, capsys)
    for n in (1, 2):
        assert got[n][0]["state"] == picture.HELD and got[n][0]["why"] in got[n][1]
        assert "perf failed in two groups in a row" in got[n][2]
    assert got[3][0]["state"] == picture.LINE


def test_no_runner_comes_before_every_other_reason(line, monkeypatch, capsys):
    monkeypatch.setattr(cli, "runner_alive", lambda root: False)
    store.set_state(line, url(3), store.RUNNING, "in the group being checked")
    assert picture.picture(line, False)[2]["why"] == picture.STOPPED  # nobody looks at its checks
    store.set_state(line, url(3), store.WAITING, "waiting in line")
    store.set_block(line, REPO, "develop", {"checks": ["perf"], "groups": [], "retry_at": time.time() + 1800})
    store.change(line, lambda rows: [r.update(added="2026-11-20T08:00:00Z") for r in rows])
    got = _all(line, capsys, alive=False)
    for p, listed, page in got.values():
        assert p["state"] == picture.NO_RUNNER and picture.STOPPED in listed
        assert page.endswith(" " + picture.STOPPED_PAGE)  # the page has "Start it again" (ORCH-6915)
    assert cli.main(["queue", "list", "--json"]) == 0
    waits = json.loads(capsys.readouterr().out)["waits"]
    assert [w["state"] for w in waits] == [picture.NO_RUNNER] * 3


def test_a_finished_entry_is_in_no_picture(line):
    store.remove(line, url(1), "human:p")
    assert [p["url"] for p in picture.picture(line, True)] == [url(2), url(3)]
