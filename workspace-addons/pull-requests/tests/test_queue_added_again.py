"""A pull request added to the merge queue again: an old verdict never lands on the new entry (#6339), and another
ticket gets the entry (#5784)."""

from __future__ import annotations

from test_queue import FakeGit, FakeGitHub, make, url

from orch_pull_requests import store


def _checks_read_while(ws, then):
    hub = FakeGitHub({1: {}})
    seen = []

    def own_checks(u):
        if seen:
            return {"failed": [], "pending": [], "cancelled": []}
        seen.append(u)
        then()  # meanwhile, in another process
        return {"failed": [{"name": "lint", "link": "", "state": "FAILURE"}], "pending": [], "cancelled": []}

    hub.own_checks = own_checks
    return hub


def test_the_old_verdict_never_lands_on_the_entry_added_again(ws, woke):
    from orch import tickets

    t = tickets.create(ws, "Fix the page", "human:p")
    store.add(ws, url(1), t["id"], "agent:t", login="bot")

    def again():
        assert store.remove(ws, url(1), "agent:t")
        store.add(ws, url(1), t["id"], "agent:t", login="bot")

    r, _ = make(ws, _checks_read_while(ws, again), FakeGit())
    assert not r.next_batch()
    old, new = store.read(ws)
    assert old["why"] == "taken out by agent:t"
    assert new["state"] == "waiting" and new["why"] == "waiting in line" and "red_head" not in new
    assert woke == [] and not any("Checks of" in h["text"] for h in tickets.load(ws, t["id"])["history"])
    r.run()
    assert store.read(ws)[1]["state"] == "merged"  # judged by its own checks
