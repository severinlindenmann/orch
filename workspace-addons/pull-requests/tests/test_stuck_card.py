"""The one card (ORCH-6172): every stuck wait that wakes nobody is listed once, on one row of Home's "Needs you"."""

from __future__ import annotations

import time

from test_queue import url
from test_stuck_wait import LATER, T0, ticket
from test_stuck_wake import HEAD, helpers, stuck, wait_again  # noqa: F401 - helpers is a fixture

from orch_pull_requests import cli, store, stuckwake


def card(ws, now: float = LATER) -> list[dict]:
    return stuckwake.card_rows(ws, now)


def test_draft_not_queued_taken_out_and_still_stuck_are_listed_once_on_one_card(ws, helpers):  # noqa: F811
    from orch import needs, tickets

    ids = [ticket(ws, n) for n in (1, 2, 3, 4)]
    store.add(ws, url(3), ids[2], "agent:t", login="bot")
    store.change(ws, lambda rows: rows[0].update(state=store.OUT, why="taken out by human:p"))
    prs = ((1, "draft"), (2, "ready to merge"), (3, "ready to merge"), (4, "conflict"))
    stuck(ws, *prs)
    assert helpers.started == [ids[3]]
    helpers.finish(ws, ids[3])
    wait_again(ws, ids[3], 4)
    stuck(ws, *prs, at=LATER + 60)
    keys = [tickets.load(ws, t)["key"] for t in ids]

    [row] = card(ws, LATER + 60 + (LATER - T0))
    assert row["title"] == "4 pull requests will not merge by themselves"
    assert row["text"].startswith(row["title"] + ": ")
    for key, said in zip(
        keys, ["is a draft", "is not in the merge queue", "was taken out by hand", "still has a conflict"]
    ):
        assert row["text"].count(f"{key} {said}") == 1
    assert row["actions"] == [{"label": "Not now", "later": True}]
    assert needs._valid_row("pull-requests", row) is not None


def test_one_pull_request_is_said_in_the_singular(ws, helpers):  # noqa: F811
    ticket(ws, 1)
    stuck(ws, (1, "draft"))
    [row] = card(ws)
    assert row["title"] == "1 pull request will not merge by itself"


def test_two_of_one_ticket_name_their_numbers(ws, helpers):  # noqa: F811
    from orch import tickets

    t = ticket(ws, 1, 2)
    stuck(ws, (1, "draft"), (2, "draft"))
    key = tickets.load(ws, t)["key"]
    [row] = card(ws)
    assert f"{key} (#1) is a draft" in row["text"] and f"{key} (#2) is a draft" in row["text"]


def test_many_stay_within_one_row(ws, helpers):  # noqa: F811
    for n in range(1, 41):
        ticket(ws, n)
    stuck(ws, *[(n, "draft") for n in range(1, 41)])
    [row] = card(ws)
    assert len(row["text"]) <= 500 and row["text"].endswith(" more.") and "40 pull requests" in row["title"]


def test_a_helper_a_person_stopped_is_shown_instead(ws, helpers, monkeypatch):  # noqa: F811
    from orch import runs_live

    ticket(ws, 1)
    monkeypatch.setattr(runs_live, "person_stopped", lambda *a: True)
    stuck(ws, (1, "conflict"))
    [row] = card(ws)
    assert helpers.started == [] and "still has a conflict" in row["text"]


def test_no_card_when_nothing_is_stuck_or_the_watcher_stopped(ws, helpers):  # noqa: F811
    assert card(ws) == []
    ticket(ws, 1)
    stuck(ws, (1, "draft"))
    assert card(ws) and card(ws, LATER + 3600) == []
    stuck(ws, (1, "queued"), at=LATER + 7200)
    assert card(ws, LATER + 7200 + 1800) == []


def test_orch_needs_of_the_add_on_has_the_card(ws, helpers):  # noqa: F811
    ticket(ws, 1)
    now = int(time.time())  # whole seconds: exactly 30 minutes must count
    stuck(ws, (1, "draft"), at=now - (LATER - T0))
    assert [r["id"] for r in cli.needs_rows(ws)] == ["pull-requests:stuck:waits"]
