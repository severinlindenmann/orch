"""stuckwait (ORCH-6170): which waits on a pull request are stuck, held on purpose or someone else's."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch_pull_requests import poll, store, stuckwait

REPO = "acme/app"
T0 = 1_800_000_000.0
LATER = T0 + stuckwait.STUCK_SECS


def url(n: int) -> str:
    return f"https://github.com/{REPO}/pull/{n}"


def pr(ws: Path, n: int, status: str, at: float, checks: str = "passed", head: str = "a" * 40) -> None:
    """One pull request as the poll keeps it, read at `at`."""
    data = poll.load(ws)
    data["repos"][REPO] = {"polled_at": datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    data["prs"][url(n)] = {"repo": REPO, "number": n, "url": url(n), "state": "OPEN", "status": status,
                           "head_sha": head, "checks": {"word": checks}}  # fmt: skip
    poll.save(ws, data)


def ticket(ws: Path, *prs: int, wait: bool = True, title: str = "Change") -> str:
    from orch import tickets

    t = tickets.create(ws, title, "human:p")["id"]
    for n in prs:
        tickets.ref_add(ws, t, url(n), "agent:t")
    if wait:

        def op(x):
            waits = [{"kind": "pr", "ref": url(n)} for n in prs]
            x["status"], x["waiting_on"] = "waiting", waits[-1]
            if len(waits) > 1:
                x["waits"] = waits

        tickets.apply_op(ws, t, op, by="agent:t")
    return t


def also(ws: Path, tid: str, w: dict) -> None:
    from orch import tickets

    def op(x):
        x["waits"] = [*tickets.waits_of(x), w]
        x["waiting_on"] = tickets.wait_head(x["waits"])

    tickets.apply_op(ws, tid, op, by="agent:t")


def status(ws: Path, tid: str, word: str) -> None:
    from orch import tickets

    tickets.apply_op(ws, tid, lambda x: x.update(status=word, waiting_on=None), by="human:p")


def after_30_minutes(ws: Path, *prs: tuple) -> list[dict]:
    """A first pass at T0 and one 30 minutes later, with these (number, status[, checks]) each time."""
    for at in (T0, LATER):
        for n, word, *checks in prs:
            pr(ws, n, word, at, *checks)
        got = stuckwait.look(ws, now=at)
    return got


@pytest.mark.parametrize(
    ("word", "checks", "state", "act"),
    [
        ("conflict", "passed", "conflict", "wake"),
        ("checks failed", "failed", "checks failed", "wake"),
        ("draft", "passed", "draft", "show"),
        ("ready to merge", "passed", "not queued", "show"),
        ("behind", "passed", "not queued", "show"),
        ("blocked", "none", "not queued", "show"),
    ],
)
def test_stuck_after_30_minutes(ws, word, checks, state, act):
    t = ticket(ws, 1)
    pr(ws, 1, word, T0, checks)
    assert stuckwait.look(ws, now=T0) == []
    pr(ws, 1, word, LATER - 1, checks)
    assert stuckwait.look(ws, now=LATER - 1) == []
    pr(ws, 1, word, LATER, checks)
    [got] = stuckwait.look(ws, now=LATER)
    assert (got["ticket"], got["url"], got["state"], got["act"]) == (t, url(1), state, act)


@pytest.mark.parametrize("word", ["checks running", "open", "merged", "closed"])
def test_other_states_are_not_stuck(ws, word):
    ticket(ws, 1)
    assert after_30_minutes(ws, (1, word)) == []


def test_a_new_commit_or_state_starts_the_30_minutes_again(ws):
    ticket(ws, 1)
    pr(ws, 1, "conflict", T0)
    stuckwait.look(ws, now=T0)
    pr(ws, 1, "conflict", LATER, head="b" * 40)
    assert stuckwait.look(ws, now=LATER) == []
    pr(ws, 1, "draft", LATER + 1800, head="b" * 40)
    assert stuckwait.look(ws, now=LATER + 1800) == []


def test_an_old_read_says_nothing_and_keeps_the_clock(ws):
    ticket(ws, 1)
    pr(ws, 1, "conflict", T0)
    stuckwait.look(ws, now=T0)
    assert stuckwait.look(ws, now=LATER) == []  # read 30 minutes ago
    pr(ws, 1, "conflict", LATER + 60)
    assert [r["since"] for r in stuckwait.look(ws, now=LATER + 60)] == [T0]


def test_in_the_queue_is_not_stuck(ws):
    ticket(ws, 1)
    store.add(ws, url(1), None, "agent:t")
    assert after_30_minutes(ws, (1, "ready to merge")) == []


def test_taken_out_by_hand_is_shown_never_woken(ws):
    ticket(ws, 1)
    store.add(ws, url(1), None, "agent:t")
    store.remove(ws, url(1), "human:p")
    [got] = after_30_minutes(ws, (1, "conflict"))
    assert (got["state"], got["act"]) == ("taken out", "show")


@pytest.mark.parametrize(
    "hold",
    [
        {"kind": "time", "until": "2031-01-01T00:00:00Z"},
        {"kind": "external", "ref": "the supplier's answer"},
    ],
)
def test_held_by_another_wait(ws, hold):
    also(ws, ticket(ws, 1), hold)
    assert after_30_minutes(ws, (1, "conflict")) == []


def test_held_by_an_open_ticket_but_not_by_a_dropped_one(ws):
    other = ticket(ws, wait=False)
    t = ticket(ws, 1)
    also(ws, t, {"kind": "ticket", "ref": other, "on": "done"})
    assert after_30_minutes(ws, (1, "conflict")) == []
    status(ws, other, "dropped")
    assert [r["ticket"] for r in stuckwait.look(ws, now=LATER)] == [t]


def test_held_by_another_pull_request_that_is_not_stuck(ws):
    ticket(ws, 1, 2)
    assert after_30_minutes(ws, (1, "conflict"), (2, "checks running")) == []


def test_two_stuck_pull_requests_hold_nothing(ws):
    ticket(ws, 1, 2)
    got = after_30_minutes(ws, (1, "conflict"), (2, "draft"))
    assert sorted((r["url"], r["act"]) for r in got) == [(url(1), "wake"), (url(2), "show")]


@pytest.mark.parametrize("word", ["active", "ready", "review", "waiting"])
def test_another_tickets_pull_request_is_left_alone(ws, word):
    owner = ticket(ws, 1, wait=False)
    status(ws, owner, word)
    ticket(ws, 1)  # waits for the owner's pull request
    assert after_30_minutes(ws, (1, "conflict")) == []


@pytest.mark.parametrize("word", ["open", "done", "dropped"])
def test_a_ticket_that_is_not_at_work_is_not_in_charge(ws, word):
    status(ws, ticket(ws, 1, wait=False), word)
    t = ticket(ws, 1)
    assert [r["ticket"] for r in after_30_minutes(ws, (1, "conflict"))] == [t]


def test_two_tickets_waiting_on_one_pull_request_give_the_one_that_linked_it_first(ws):
    from orch import tickets

    ids = [ticket(ws, 1), ticket(ws, 1)]
    for first in ids:
        for t in ids:
            at = "2026-01-01T00:00:00Z" if t == first else "2026-02-01T00:00:00Z"
            tickets.apply_op(ws, t, lambda x, at=at: x["refs"][0].update(at=at), by="agent:t")
        assert [r["ticket"] for r in after_30_minutes(ws, (1, "conflict"))] == [first]


def test_the_ticket_that_queued_it_is_in_charge(ws):
    ticket(ws, 1)
    second = ticket(ws, 1)
    store.add(ws, url(1), second, "agent:t")
    store.set_state(ws, url(1), store.OUT, "checks failed")
    assert [r["ticket"] for r in after_30_minutes(ws, (1, "checks failed", "failed"))] == [second]


def test_a_review_ticket_is_never_in_charge(ws):
    from orch import secreview

    status(ws, ticket(ws, 1, wait=False, title=secreview.TITLE.split("#")[0] + "1"), "active")
    t = ticket(ws, 1)
    assert [r["ticket"] for r in after_30_minutes(ws, (1, "conflict"))] == [t]


def test_it_changes_no_ticket_and_no_queue(ws):
    ticket(ws, 1)
    before = {p.name: p.read_bytes() for p in (ws / ".orch" / "tickets").glob("*.json")}
    assert after_30_minutes(ws, (1, "conflict"))
    assert {p.name: p.read_bytes() for p in (ws / ".orch" / "tickets").glob("*.json")} == before
    assert store.read(ws) == []


def test_a_damaged_queue_file_decides_nothing(ws):
    store.folder(ws).mkdir(parents=True)
    (store.folder(ws) / "queue.json").write_text("{", encoding="utf-8")
    with pytest.raises(store.Refused):
        stuckwait.look(ws, now=T0)


def test_the_address_is_only_what_matched():
    ticket = {"status": "waiting", "waiting_on": {"kind": "pr", "ref": " https://github.com/o/r/pull/7\n"}}
    assert stuckwait._waited(ticket) == {"o/r#7": "https://github.com/o/r/pull/7"}
