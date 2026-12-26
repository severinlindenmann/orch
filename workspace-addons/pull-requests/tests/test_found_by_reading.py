"""Bugs found by reading the add-on (23 Dec 2026). Each test failed on develop before its fix.

1. A repository GitHub spells with capitals: a ticket's link keeps GitHub's spelling, the merge queue keeps one
   spelling in lower case. The watcher's pass never ended a waiting entry GitHub showed merged.
2. The same on the Pull requests page: a queued pull request showed twice, once as "Not in the merge queue".
3. An entry someone took out while the runner looked at it: its helper was woken and its ticket told the queue's
   reason, though the queue's own file said "taken out by ...".
4. "1 checks left."
"""

from __future__ import annotations

from prpage_util import FakeGitHub as PageGitHub
from prpage_util import add_ticket, gql_pr
from test_queue import FakeGit, FakeGitHub, make, url

from orch_pull_requests import poll, store, view

CAPS = "https://github.com/Acme/App/pull/{}"  # as GitHub spells it, and as a person pastes it into a ticket
LOW = "https://github.com/acme/app/pull/{}"  # the queue's one spelling (store.canonical)


def caps_pr(n: int, **kw) -> dict:
    return {**gql_pr(n, **kw), "url": CAPS.format(n)}


# -- 1 ---------------------------------------------------------------------------------------------------------
def test_a_merged_pull_request_of_a_repository_with_capitals_ends_its_waiting_entry(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": CAPS.format(1)}])
    store.add(prws, CAPS.format(1), "t_aaaaa1", "agent:t", login="bot")
    assert store.read(prws)[0]["url"] == LOW.format(1)
    got = poll.once(prws, fetch=PageGitHub({"Acme/App": [caps_pr(1, state="MERGED")]}))
    assert got["errors"] == {}
    assert CAPS.format(1) in poll.load(prws)["prs"]  # the page's row keeps the link's spelling
    (row,) = store.read(prws)
    assert row["state"] == "merged" and row["why"] == f"{LOW.format(1)} is merged already."


# -- 2 ---------------------------------------------------------------------------------------------------------
def test_a_queued_pull_request_of_a_repository_with_capitals_is_one_row_in_the_queue(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": CAPS.format(1)}])
    poll.once(prws, fetch=PageGitHub({"Acme/App": [caps_pr(1, title="Faster start")]}))
    store.add(prws, CAPS.format(1), "t_aaaaa1", "agent:t", base="develop", login="bot")
    v = view.build(prws, running=True, queue_alive=True)
    (table,) = [b for b in v["blocks"] if b["type"] == "table"]
    cells = [(r["cells"]["pr"], r["cells"]["state"], r["cells"]["ticket"]) for r in table["rows"]]
    assert cells == [("Faster start", "In line", "DM-1")]
    assert table["meta"] == "1 open"
    (flow,) = [b for b in v["blocks"] if b["type"] == "flow"]
    assert flow["stages"][1]["items"][0]["hint"] == "Faster start"  # its title, not only "#1"


def test_a_merged_pull_request_of_a_repository_with_capitals_counts_once_in_the_chart(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": CAPS.format(1)}])
    store.add(prws, CAPS.format(1), "t_aaaaa1", "agent:t", base="develop", login="bot")
    at = store.now()
    store.set_state(prws, LOW.format(1), store.MERGED, "merged with its group")  # the queue merged it
    poll.once(prws, fetch=PageGitHub({"Acme/App": [caps_pr(1, state="MERGED", created=at, merged=at)]}))
    first, _ = view.chart_blocks(prws, poll.load(prws), view.time.time())
    assert [sum(x["values"]) for x in first["series"]] == [1, 1]  # opened 1, merged 1 (not 2)


# -- 3 ---------------------------------------------------------------------------------------------------------
def test_an_entry_taken_out_while_the_runner_looked_at_it_wakes_no_helper(ws, woke):
    """A helper sees its red check, takes its pull request out and pushes a fix. The runner was reading that
    pull request's checks at the same moment: its "checks failed" verdict came after the entry had ended."""
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    tickets.ref_add(ws, t["id"], url(1), "agent:t")
    tickets.set_status(ws, t["id"], "done", "human:p", person=True)
    store.add(ws, url(1), t["id"], "agent:t", login="bot")
    gh = FakeGitHub({1: {}})

    def own_checks(u):
        assert store.remove(ws, u, "human:p")  # meanwhile, in another process
        return {"failed": [{"name": "lint", "link": "", "state": "FAILURE"}], "pending": [], "cancelled": []}

    gh.own_checks = own_checks
    said: list[str] = []
    r, _ = make(ws, gh, FakeGit(), log=said.append)
    assert not r.next_batch()
    (row,) = store.read(ws)
    assert row["state"] == "out" and row["why"] == "taken out by human:p"
    got = tickets.load(ws, t["id"])
    assert woke == [] and got["status"] == "done"
    assert not any("left the merge queue" in h["text"] or "Checks of" in h["text"] for h in got["history"])
    assert said == [f"{url(1)} had left the merge queue already; its helper is not woken."]


def test_an_entry_that_leaves_by_the_queues_own_verdict_still_wakes_its_helper(ws, woke):
    """The guard of 3 must not silence the usual way out."""
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    tickets.ref_add(ws, t["id"], url(1), "agent:t")
    store.add(ws, url(1), t["id"], "agent:t", login="bot")
    gh = FakeGitHub({1: {}})
    gh.own_checks = lambda u: {
        "failed": [{"name": "lint", "link": "", "state": "FAILURE"}], "pending": [], "cancelled": []
    }  # fmt: skip
    r, _ = make(ws, gh, FakeGit())
    assert not r.next_batch()
    assert store.read(ws)[0]["state"] == "out" and [tid for tid, _ in woke] == [t["id"]]


# -- 4 ---------------------------------------------------------------------------------------------------------
def test_one_check_left_is_one_check():
    one = {"status": "checks running", "merge": "blocked", "checks": {"word": "running", "running": 1}}
    two = {**one, "checks": {"word": "running", "running": 2}}
    assert view._pr_state(one)[2] == "1 check left."
    assert view._pr_state(two)[2] == "2 checks left."
