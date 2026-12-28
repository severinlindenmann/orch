"""A pull request added to the merge queue again: an old verdict never lands on the new entry (#6339), and another
ticket gets the entry (#5784)."""

from __future__ import annotations

from test_queue import FakeGit, FakeGitHub, make, url

from orch_pull_requests import cli, runner, store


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


def _two_tickets(ws):
    from orch import tickets

    return [tickets.create(ws, x, "human:p") for x in ("Build it", "Fix the finding")]


def test_added_again_for_another_ticket_it_moves_there_and_keeps_its_place(ws, monkeypatch, capsys):
    a, b = _two_tickets(ws)
    monkeypatch.setattr(cli, "_github", lambda: FakeGitHub({1: {}, 2: {}}))
    monkeypatch.setattr(cli, "start_runner", lambda root: None)
    monkeypatch.chdir(ws)
    store.add(ws, url(1), a["id"], "agent:t", login="bot")
    store.add(ws, url(2), None, "agent:t", login="bot")
    assert cli.main(["queue", "add", url(1), "--ticket", b["id"]]) == 0
    assert [(r["number"], r["ticket"]) for r in store.read(ws)] == [(1, b["id"]), (2, None)]
    out = capsys.readouterr().out
    assert "Already in the merge queue" in out and f"Its ticket is {b['key']} now" in out
    assert cli.main(["queue", "add", url(1), "--ticket", b["id"]]) == 0  # the same one: nothing to say
    assert cli.main(["queue", "add", url(1)]) == 0  # none named: it keeps the one it has
    assert "Its ticket is" not in capsys.readouterr().out
    assert store.read(ws)[0]["ticket"] == b["id"]


def test_the_queues_own_switch_never_moves_an_entry_to_another_ticket(ws):
    """Merge when green finds a pull request on every ticket that links it: only a named ticket moves it."""
    a, b = _two_tickets(ws)
    store.add(ws, url(1), a["id"], "agent:t", login="bot")
    row, new = store.add(ws, url(1), b["id"], "agent:pull-requests", login="bot")
    assert not new and row["ticket"] == a["id"]


def test_a_verdict_goes_to_the_ticket_the_entry_has_now(ws, woke):
    from orch import tickets

    a, b = _two_tickets(ws)
    store.add(ws, url(1), a["id"], "agent:t", login="bot")
    move = lambda: store.add(ws, url(1), b["id"], "agent:t", move=True)
    r, _ = make(ws, _checks_read_while(ws, move), FakeGit())
    r.next_batch()
    said = {x["key"]: " ".join(h["text"] for h in tickets.load(ws, x["id"])["history"]) for x in (a, b)}
    assert "Checks of" in said[b["key"]] and "Checks of" not in said[a["key"]]
    assert [w[0] for w in woke] == [b["id"]]


def test_a_wait_is_told_to_the_ticket_the_entry_has_now(ws):
    from orch import tickets

    a, b = _two_tickets(ws)
    e, _ = store.add(ws, url(1), a["id"], "agent:t", login="bot")
    store.add(ws, url(1), b["id"], "agent:t", move=True)
    r, _ = make(ws, FakeGitHub({1: {}}), FakeGit())
    r.settle(e, runner.HOLD, "waits for its security review", "a" * 40)
    said = [" ".join(h["text"] for h in tickets.load(ws, x["id"])["history"]) for x in (a, b)]
    assert "security review" not in said[0] and "security review" in said[1]


def test_the_merge_card_is_made_on_the_ticket_the_entry_has_now(ws):
    a, b = _two_tickets(ws)
    e, _ = store.add(ws, url(1), a["id"], "agent:t", login="bot")
    store.add(ws, url(1), b["id"], "agent:t", move=True)
    asked = []
    r, _ = make(ws, FakeGitHub({1: {}}), FakeGit(), ask=lambda root, tid, u: (asked.append(tid), "QE-2")[1])
    r.owner_card(e)
    assert asked == [b["id"]]
