"""ORCH-5740: the quick copy a click answers with says the same as a full build, every ticket and every field. A full
build used to repair what the copy left out within half a second; since the builds give way to clicks it is what the
person sees, also after a reload."""

import os
import time

import pytest

from orch_dashboard import data, state_cache

pytest.importorskip("orch")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    from orch import addons, cli, pagesession

    acct = tmp_path / "acct"
    root = acct / ".orch-test" / "ws"
    root.mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    for k in list(os.environ):
        if k.startswith("CODEX_") or k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ORCH_AGENT"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(root)
    assert cli.main(["init"]) in (0, None)
    return root, pagesession.SELF


def _same(root, orch_bin, held, tid):
    """The copy after a click on `tid`, checked against a full build, field by field."""
    got = data.patch_ticket(root, orch_bin, held, tid)
    full = data.load_state(root, orch_bin=orch_bin, with_settings=True)
    # the clicked ticket comes whole, a build gives its shorter list row: compared as that row
    mine, built = ({t["id"]: data.slim_row(t) for t in s["tickets"]} for s in (got, full))
    assert set(mine) == set(built)
    wrong = [
        f"{built[i]['title']}.{k}: {mine[i].get(k)!r}, built {built[i].get(k)!r}"
        for i in built
        for k in sorted(set(mine[i]) | set(built[i]))
        if mine[i].get(k) != built[i].get(k)
    ]
    assert not wrong, "\n".join(wrong)
    assert got["sessions"] == full["sessions"]
    assert got["ticket_counts"] == full["ticket_counts"]
    return got


def test_every_change_of_a_ticket_reads_as_a_full_build_does(ws):
    from orch import tickets

    root, orch_bin = ws
    by = "human:t"
    one, two, part, other = (
        tickets.create(root, t, by)["id"] for t in ("Team day", "Spring fair", "Name badges", "Cake")
    )
    state = data.load_state(root, orch_bin=orch_bin, with_settings=True)
    for tid, change in (
        (part, lambda: tickets.set_parent(root, part, one, by)),
        (part, lambda: tickets.edit(root, part, None, by, {"owner": "Anna", "due": "2031-05-01"})),
        (other, lambda: tickets.set_parent(root, other, one, by)),
        (part, lambda: tickets.set_parent(root, part, two, by)),  # from one ticket to another one
        (part, lambda: tickets.set_priority(root, part, "high", by)),
        (part, lambda: tickets.set_status(root, part, "ready", by)),
        (part, lambda: tickets.set_parent(root, part, None, by)),  # "Part of" stayed, also after a reload
        (part, lambda: tickets.edit(root, part, None, by, {"owner": None, "due": None})),
        (part, lambda: tickets.set_priority(root, part, "normal", by)),
    ):
        change()
        state = _same(root, orch_bin, state, tid)


def test_a_terminal_a_click_opened_is_in_its_answer(ws):
    """Run here in a helper's chat: the terminal shows under the command only once the state lists it."""
    from orch import sessions, tickets

    root, orch_bin = ws
    tid = tickets.create(root, "Install the search tool", "human:t")["id"]
    state = data.load_state(root, orch_bin=orch_bin, with_settings=True)
    sessions._reserve(root, "terminal", "human:t", None, False)
    got = _same(root, orch_bin, state, tid)
    assert [x["kind"] for x in got["sessions"] if x["open"]] == ["terminal"]


def test_a_ticket_made_elsewhere_does_not_wait_for_the_build_clicks_hold_back(ws, monkeypatch):
    """A ticket made in a terminal while somebody clicks: the Queue listed it and the state did not have it."""
    from orch import tickets

    root, orch_bin = ws
    tid = tickets.create(root, "Order the paper", "human:t")["id"]
    cache = state_cache.StateCache(root, orch_bin)
    builds, real = [], state_cache.load_state
    monkeypatch.setattr(state_cache, "load_state", lambda *a, **k: builds.append(1) or real(*a, **k))
    monkeypatch.setattr(state_cache, "CLICK_ROW", 600.0)  # a slow computer never ends the row by itself
    monkeypatch.setattr(state_cache, "CLICK_MOST", 600.0)
    cache.get()
    # Two clicks in a row: the build waits. The second comes while the first is still being answered: after a click on
    # its own the build may start at once, so with a gap between them it sometimes ran before the second one began.
    with cache.clicking():
        tickets.edit(root, tid, "one", "human:t")
        cache.patch_click(tid)
        with cache.clicking():
            tickets.edit(root, tid, "two", "human:t")
            cache.patch_click(tid)
    made = [tickets.create(root, t, "human:t")["id"] for t in ("Pick the greeting", "Print the greeting")]
    cache._changed(None)  # what the watcher says when it sees more than one new file
    held = {t["id"]: t for t in cache.state["tickets"]}
    assert len(builds) == 1, "a full build ran while the clicks held it back"
    assert [held[i]["revision"] for i in made] == [tickets.load(root, i)["revision"] for i in made]
    copy = cache.state
    cache._changed(None)  # nothing new: the copy stays, the pages are not told again
    assert cache.state is copy
    cache.close()


def test_what_newly_waits_reaches_a_page_nobody_clicks_on_without_a_build(ws, monkeypatch):
    """ORCH-5935: somebody watching Review without clicking counted as idle after five minutes, and a new question
    or result waited for the slow idle build: they reloaded the page to see it. It is read into the copy at once;
    every other change still waits for that build."""
    from orch import tickets

    root, orch_bin = ws
    by = "human:t"
    asked, result, busy = (tickets.create(root, t, by)["id"] for t in ("Team day", "Spring fair", "Cake"))
    cache = state_cache.StateCache(root, orch_bin)
    cache.get()
    cache.sig = "s1"  # as with a watcher: the copy carries the files' look
    monkeypatch.setattr(cache, "kick", lambda *a, **kw: None)  # the idle budget is spent: no build comes
    monkeypatch.setattr(state_cache, "IDLE_AFTER", 0.0)
    held = lambda: {t["id"]: t for t in cache.state["tickets"]}

    tickets.edit(root, busy, "one", by)
    copy = cache.state
    cache._changed(busy)
    assert cache.state is copy, "a change that asks nothing of the person waits for the build"

    tickets.ask(root, asked, "Which day?", ["Monday", "Friday"], "Monday", "agent:claude")
    cache._changed(asked)
    assert [q["answer"] for q in held()[asked]["questions"]] == [None]
    assert asked in [c.get("ticket") for c in cache.state["review"]["cards"]]

    tickets.set_status(
        root, result, "review", by
    )  # the copy is stored as changed now: the next one still comes
    cache._changed(result)
    assert held()[result]["status"] == "review"

    copy = cache.state
    cache._changed(asked)
    cache._changed(result)
    assert cache.state is copy, "a question or result the copy holds is not read again"

    new = tickets.create(root, "Order the paper", by)[
        "id"
    ]  # several files in one look: no single ticket named
    tickets.ask(root, new, "Which paper?", ["White", "Cream"], "White", "agent:claude")
    cache.revisions = type("R", (), {"changed_tickets": [busy, new], "publish": lambda *a: None})()
    cache._changed(None)
    assert [q["text"] for q in held()[new]["questions"]] == ["Which paper?"]
    cache.close()


def test_the_watcher_brings_a_new_question_to_an_idle_open_page(ws, monkeypatch):
    """ORCH-5935, the whole way: the file watcher sees the question and the open page's stream is told a new copy
    is there, with nobody clicking and no full build."""
    from orch import tickets

    from orch_dashboard import events

    root, orch_bin = ws
    tid = tickets.create(root, "Team day", "human:t")["id"]
    revisions = events.Revisions(root)
    cache = state_cache.StateCache(root, orch_bin, revisions)
    try:
        cache.get()
        monkeypatch.setattr(cache, "kick", lambda *a, **kw: None)  # the idle budget is spent
        monkeypatch.setattr(state_cache, "IDLE_AFTER", 0.0)
        assert revisions.join()
        told = revisions.rev
        tickets.ask(root, tid, "Which day?", ["Monday", "Friday"], "Monday", "agent:claude")
        deadline = time.monotonic() + 30
        while revisions.rev == told and time.monotonic() < deadline:
            time.sleep(0.05)
        assert revisions.rev != told, "the open page was not told"
        assert tid in [c.get("ticket") for c in cache.state["review"]["cards"]]
    finally:
        revisions.leave()
        revisions.close()
        cache.close()
