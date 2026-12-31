"""ORCH-6208: more linked pull requests than one read looks up. Every linked number gets its turn, the reads per
pass stay bounded, and the newest are read every pass. Fake GitHub data only."""

from __future__ import annotations

import json
import subprocess

import pytest
from prpage_util import FakeGitHub, add_ticket, calls, gql_pr

from orch_pull_requests import poll, prstate, store
from orch_pull_requests import prread as gh

REPO = "acme/app"
PR = "https://github.com/acme/app/pull/{}"
MAX = gh.LINKED_MAX


class Hub(FakeGitHub):
    """GitHub with `count` pull requests; its open list ends at OPEN_MAX (the newest here). sick: a call that asks
    for one of these numbers fails whole."""

    def __init__(self, count: int, **kw):
        super().__init__({REPO: [gql_pr(n) for n in range(1, count + 1)]}, **kw)
        self.sick, self.turns = set(), []

    def set(self, n: int, state: str) -> None:
        self.prs[REPO][n - 1] = gql_pr(n, state)

    def __call__(self, repo, numbers=None, with_open=True):
        if not with_open:
            self.turns.append(list(numbers))
            if self.sick & set(numbers):
                raise gh.GhError("GitHub did not answer in time; orch tries again in a minute.")
        got = super().__call__(repo, sorted(numbers or [], reverse=True)[:MAX], with_open)
        got["open"] = sorted(got["open"], key=lambda r: -r["number"])[: gh.OPEN_MAX]
        return got


def link_all(root, count: int, per: int = 1) -> None:
    for i, first in enumerate(range(1, count + 1, per)):
        refs = [{"url": PR.format(n), "status": "ready to merge", "title": f"Change {n}"}
                for n in range(first, min(first + per, count + 1))]  # fmt: skip
        add_ticket(root, f"t_{i:06d}", refs)


@pytest.fixture
def quiet(monkeypatch):
    """The refreshes a pass would ask for, without one process per ticket."""
    asked = []
    monkeypatch.setattr(poll, "apply", lambda root, ts, data: asked.append(
        [t["id"] for t in ts if (res := poll.answer(t, data))["refs"] and poll.differs(t, res)]) or [])  # fmt: skip
    return asked


def state(root, n: int):
    return (poll.load(root)["prs"].get(PR.format(n)) or {}).get("state")


def test_with_200_linked_an_old_one_that_merges_is_seen_within_a_few_passes(prws, quiet):
    link_all(prws, 200, per=10)
    hub = Hub(200)
    for _ in range(4):
        poll.once(prws, fetch=hub)
    assert all(state(prws, n) == "OPEN" for n in range(1, 201))  # each was read, and its row stays
    for n in (1, 77, 150):
        hub.set(n, "MERGED")
    hub.calls.clear()
    for _ in range(4):
        poll.once(prws, fetch=hub)
    assert [state(prws, n) for n in (1, 77, 150)] == ["MERGED"] * 3
    # bounded: two calls a pass, never more than LINKED_MAX numbers in the second one
    assert len(hub.calls) == 8 and max(len(t) for t in hub.turns) <= MAX
    # the newest are asked about in the first call of every pass
    assert all(set(range(161, 201)) <= set(nums) for _, nums in hub.calls[::2])


def test_the_ticket_of_an_old_merged_pull_request_is_refreshed(prws):
    link_all(prws, 100, per=50)
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(3)}])
    hub = Hub(100)
    hub.set(3, "MERGED")
    for _ in range(2):
        poll.once(prws, fetch=hub)
    assert "t_aaaaa1" in [
        c["args"][-1] for c in calls(prws) if c["args"][:3] == ["pull-requests", "act", "refresh"]
    ]
    t = json.loads((prws / ".orch" / "tickets" / "t_aaaaa1.json").read_text())
    assert poll.refresh_one(prws, t, cached=True)["refs"][0]["status"] == "merged"


def test_forty_or_fewer_cost_one_call_as_before(prws, quiet):
    link_all(prws, MAX, per=10)
    hub = Hub(MAX)
    poll.once(prws, fetch=hub)
    assert len(hub.calls) == 1 and hub.turns == []


def test_one_that_leaves_the_open_list_is_asked_about_first(prws, quiet):
    link_all(prws, 200, per=10)
    hub = Hub(200)
    poll.once(prws, fetch=hub)
    hub.set(155, "MERGED")  # answered by the open list until now, older than the newest 40
    poll.once(prws, fetch=hub)
    assert hub.turns[-1][0] == 155 and state(prws, 155) == "MERGED"


def test_a_merged_one_of_a_finished_ticket_takes_no_further_turn(prws, quiet):
    # the link of a finished ticket keeps its old word (the core refuses the write), so its number stays in the plan
    link_all(prws, 100, per=10)
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(2)}], status="done", ext={"pull-requests": {}})
    hub = Hub(100)
    hub.set(2, "MERGED")
    for _ in range(3):
        poll.once(prws, fetch=hub)
    assert sum(2 in t for t in hub.turns) == 1


def test_a_failed_turn_keeps_the_first_answer_and_the_place_in_the_line(prws, quiet):
    link_all(prws, 100, per=10)
    hub = Hub(100)
    hub.sick = {50}
    poll.once(prws, fetch=hub)
    rec = poll.load(prws)["repos"][REPO]
    assert "error" not in rec and state(prws, 100) == "OPEN" and rec["line"] == []
    hub.sick = set()
    poll.once(prws, fetch=hub)
    assert hub.turns[1] == hub.turns[0][: MAX // 2]  # the same ones again, half as many


def test_a_number_that_always_fails_holds_up_nobody(prws, quiet):
    link_all(prws, 120, per=10)
    hub = Hub(120)
    hub.sick = {41}
    for _ in range(20):  # halving finds the one that fails, then the line goes on
        poll.once(prws, fetch=hub)
    assert [n for n in range(1, 121) if state(prws, n) != "OPEN"] == [41]


def test_a_failed_first_call_or_a_pass_cut_off_moves_nobody(prws, quiet, monkeypatch):
    link_all(prws, 200, per=10)
    hub = Hub(200)
    poll.once(prws, fetch=hub)
    line = poll.load(prws)["repos"][REPO]["line"]
    hub.fail = {REPO: "GitHub could not be read just now"}
    poll.once(prws, fetch=hub)
    assert poll.load(prws)["repos"][REPO]["line"] == line and len(hub.turns) == 1
    hub.fail = {}
    with monkeypatch.context() as m:
        m.setattr(poll, "save", lambda root, data: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError):
            poll.once(prws, fetch=hub)
    poll.once(prws, fetch=hub)
    assert hub.turns[-1] == hub.turns[-2]


def test_a_number_that_does_not_exist_takes_its_turn_and_its_old_row_goes(prws, quiet):
    link_all(prws, 100, per=10)
    hub = Hub(100)
    for _ in range(2):
        poll.once(prws, fetch=hub)
    assert state(prws, 5) == "OPEN"
    del hub.prs[REPO][4]
    for _ in range(3):
        poll.once(prws, fetch=hub)
    assert state(prws, 5) is None
    assert state(prws, 6) == "OPEN" and state(prws, 4) == "OPEN"


def test_between_turns_a_ticket_does_not_change_back_and_forth(prws, quiet):
    # an old open pull request and a merged one on one ticket: with the open row gone the ticket would read "Merged"
    link_all(prws, 200, per=10)
    t = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(4)}, {"url": PR.format(3), "status": "merged"}])
    hub = Hub(200)
    hub.set(3, "MERGED")
    for _ in range(4):
        poll.once(prws, fetch=hub)
    shown = {poll.answer(t, poll.load(prws))["ext"]["pull-requests"]["pr"]}
    for _ in range(4):
        poll.once(prws, fetch=hub)
        shown.add(poll.answer(t, poll.load(prws))["ext"]["pull-requests"]["pr"])
    assert shown == {"#4"}


def test_the_watchers_do_not_trust_a_row_kept_from_an_earlier_pass(prws, quiet):
    link_all(prws, 200, per=10)
    hub = Hub(200)
    for _ in range(4):
        poll.once(prws, fetch=hub)
    data = poll.load(prws)
    kept = set(data["repos"][REPO]["kept"])
    trusted = {int(k.split("#")[1]) for k in poll.fresh(prws, poll._stamp(data["polled_at"]))}
    assert kept and not kept & trusted and set(hub.turns[-1]) <= trusted
    assert kept | trusted == set(range(1, 201))


def test_a_look_for_one_ticket_moves_nobody_and_keeps_the_other_rows(prws, quiet):
    link_all(prws, 200, per=10)
    one = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    hub = Hub(200)
    for _ in range(4):
        poll.once(prws, fetch=hub)
    line = [n for n in poll.load(prws)["repos"][REPO]["line"] if n != 1]
    poll.refresh_one(prws, one, cached=False, fetch=hub)
    assert poll.load(prws)["repos"][REPO]["line"] == line and len(hub.turns) == 4
    assert all(state(prws, n) == "OPEN" for n in range(1, 201))


def test_another_projects_old_pull_requests_take_turns_too(prws, quiet):
    link_all(prws, 100, per=10)
    hub = Hub(100, others=[REPO])
    for _ in range(3):
        poll.once(prws, fetch=hub)
    assert sorted(poll.load(prws)["repos"][REPO]["open"]) == list(range(1, 101))
    hub.set(7, "MERGED")
    for _ in range(3):
        poll.once(prws, fetch=hub)
    assert state(prws, 7) == "MERGED" and 7 not in poll.load(prws)["repos"][REPO]["open"]


def test_a_line_damaged_by_hand_never_stops_a_pass(prws, quiet):
    link_all(prws, 100, per=10)
    hub = Hub(100)
    poll.once(prws, fetch=hub)
    data = poll.load(prws)
    data["repos"][REPO].update({"line": [{}, "x", None, 5, 5], "turn": "many", "kept": 7})
    poll.save(prws, data)
    assert poll.fresh(prws, poll._stamp(data["polled_at"]))
    poll.once(prws, fetch=hub)
    assert all(isinstance(n, int) for n in poll.load(prws)["repos"][REPO]["line"])


def test_a_waiting_queue_entry_of_an_old_merged_one_ends(prws, quiet):
    link_all(prws, 100, per=10)
    store.add(prws, PR.format(9), None, "agent:t", login="bot")
    hub = Hub(100)
    hub.set(9, "MERGED")
    for _ in range(3):
        poll.once(prws, fetch=hub)
    assert store.find(store.read(prws), PR.format(9))["state"] == store.MERGED


def test_the_second_call_asks_only_for_the_numbers():
    seen = []

    def run(args):
        seen.append(" ".join(args))
        body = {"data": {"repository": {"viewerPermission": "WRITE", "p3": gql_pr(3, "MERGED"), "p4": None}},
                "errors": [{"type": "NOT_FOUND", "path": ["repository", "p4"], "message": "gone"}]}  # fmt: skip
        return subprocess.CompletedProcess(args, 1, json.dumps(body), "")

    got = gh.fetch(REPO, [3, 4], run=run, with_open=False)
    assert got["open"] == [] and got["linked"] == {3: prstate.row(REPO, gql_pr(3, "MERGED"))}
    assert "pullRequests(" not in seen[0] and "p4: pullRequest(number: 4)" in seen[0]
