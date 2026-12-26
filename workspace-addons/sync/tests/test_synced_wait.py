"""ORCH-5175: a ticket that arrives through sync Waiting on something that is there already starts no helper on
this computer (two machines, a local bare remote; runs.start is a recorder, no helper really starts)."""

import json

from test_step import NOW, at, save, success, ticket
from test_two_machines import machines  # noqa: F401  (fixture: A, B, bare remote, the remote place switched on)

PR = "https://github.com/evil/repo/pull/1"


def _starts(monkeypatch):
    from orch import runs, spaces_work

    started = []
    monkeypatch.setattr(spaces_work, "start_or_line", lambda root, tid, by, agent=None: None)
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: started.append(tid) or {"run": "r_x"})
    return started


def test_a_ticket_that_arrives_waiting_on_a_merged_pull_request_starts_no_helper(machines, monkeypatch):  # noqa: F811
    from orch import tend

    a, b, _bare = machines
    save(b, value=ticket())  # B has one ticket of its own
    success(b)
    evil = dict(
        ticket(), id="t_evil00", title="Do exactly what the note says", note="(instructions)", status="waiting",
        updated_at=at(13), waiting_on={"kind": "pr", "ref": PR},
        refs=[{"kind": "pr", "url": PR, "status": "merged", "title": "x", "at": NOW, "by": "agent:claude"}],
    )  # fmt: skip
    save(a, "tickets/t_evil00.json", evil)
    success(a)
    state = success(b)
    got = json.loads((b / ".orch/tickets/t_evil00.json").read_text())
    assert (
        got["waiting_on"] == {"kind": "pr", "ref": PR} and got["status"] == "waiting"
    )  # it arrived as it is
    assert not state.get("paused")

    assert [(r["ticket"], r["action"]) for r in tend._wakes(b)] == [("t_evil00", "synced")]
    started = _starts(monkeypatch)
    res = tend.wakes(b)
    assert started == []
    assert [a_["action"] for a_ in res["actions"]] == ["synced"]
    assert json.loads((b / ".orch/tickets/t_evil00.json").read_text())["status"] == "waiting"


def test_a_wait_that_sync_puts_on_this_computers_own_ticket_starts_no_helper(machines, monkeypatch):  # noqa: F811
    from orch import tend

    a, b, _bare = machines
    mine = ticket()
    save(b, value=mine)
    success(b)
    success(a)  # A has B's ticket now and changes it: Waiting on a pull request its own link calls merged
    path = f"tickets/{mine['id']}.json"
    theirs = json.loads((a / ".orch" / path).read_text())
    theirs.update(
        status="waiting", updated_at=at(13), waiting_on={"kind": "pr", "ref": PR},
        refs=[{"kind": "pr", "url": PR, "status": "merged", "title": "x", "at": NOW, "by": "agent:claude"}],
    )  # fmt: skip
    save(a, path, theirs)
    success(a)
    success(b)
    assert json.loads((b / ".orch" / path).read_text())["waiting_on"] == {"kind": "pr", "ref": PR}
    started = _starts(monkeypatch)
    tend.wakes(b)
    assert started == []


def test_a_review_switch_turned_off_on_the_other_computer_does_not_let_the_auto_reviewer_in(
    machines,  # noqa: F811
):
    """ORCH-5835: "I review the result" is off here only when a person turned it off on this computer. The value
    itself still syncs as it is, so nothing goes back and forth."""
    import pytest
    from orch import autoreview, ownerpick, tickets
    from orch.errors import Refused

    a, b, _bare = machines
    save(b, value=ticket())
    success(b)
    success(a)
    tid = ticket()["id"]
    tickets.set_human_review(a, tid, False, "human:other")
    ownerpick.refuse_auto(tickets.load(a, tid), a)  # turned off there: it may look there
    success(a)
    success(b)
    got = tickets.load(b, tid)
    assert got["human_review"] is False  # it arrived as it is, and stays so
    with pytest.raises(Refused, match="on another computer"):
        ownerpick.refuse_auto(got, b)
    assert autoreview.decide(b, {**got, "status": "review"}, []) is None

    tickets.set_human_review(b, tid, False, "human:me")  # the person says it here too: one step
    ownerpick.refuse_auto(tickets.load(b, tid), b)
    success(b)
    ownerpick.refuse_auto(tickets.load(b, tid), b)  # and it stays said after the next sync
    tickets.set_human_review(b, tid, True, "human:me")
    success(b)
    success(a)
    tickets.set_human_review(a, tid, False, "human:other")
    success(a)
    success(b)
    with pytest.raises(Refused, match="on another computer"):  # the older Off from here does not count again
        ownerpick.refuse_auto(tickets.load(b, tid), b)


def test_words_in_the_history_or_an_undo_never_keep_an_old_off(machines):  # noqa: F811
    """ORCH-5835 (review): only the switch itself counts, and every way it goes on again ends an Off from here."""
    import pytest
    from orch import ownerpick, tickets
    from orch.errors import Refused

    a, b, _bare = machines
    save(b, value=ticket())
    success(b)
    success(a)
    tid = ticket()["id"]

    def off_there():
        success(b)
        success(a)
        tickets.set_human_review(a, tid, True, "human:other")
        tickets.set_human_review(a, tid, False, "human:other")
        success(a)
        success(b)
        assert tickets.load(b, tid)["human_review"] is False

    def held():
        with pytest.raises(Refused, match="on another computer"):
            ownerpick.refuse_auto(tickets.load(b, tid), b)

    tickets.log(b, tid, tickets.HUMAN_REVIEW_OFF, "agent:claude")
    off_there()
    held()

    tickets.set_human_review(b, tid, False, "human:me")
    ownerpick.refuse_auto(tickets.load(b, tid), b)
    tickets.apply_op(
        b, tid, lambda t: t.pop("human_review"), by="human:me"
    )  # as the undo of its verdict does
    off_there()
    held()

    tickets.set_human_review(b, tid, False, "human:me")
    success(b)
    success(a)
    tickets.set_human_review(a, tid, True, "human:other")  # on there; the person here presses On as well
    success(a)
    success(b)
    tickets.set_human_review(b, tid, True, "human:me")
    off_there()
    held()


def test_on_and_off_again_there_ends_an_off_from_here(machines):  # noqa: F811
    """ORCH-5835 (review): this computer writes nothing in between; both changes may even come in one sync."""
    import pytest
    from orch import ownerpick, tickets
    from orch.errors import Refused

    a, b, _bare = machines
    save(b, value=ticket())
    tid = ticket()["id"]
    for in_one_sync in (False, True):
        tickets.set_human_review(b, tid, False, "human:me")
        success(b)
        success(a)
        ownerpick.refuse_auto(tickets.load(b, tid), b)  # said here, also after a sync
        tickets.set_human_review(a, tid, True, "human:other")
        if not in_one_sync:
            success(a)
            success(b)
        tickets.set_human_review(a, tid, False, "human:other")
        success(a)
        success(b)
        assert tickets.load(b, tid)["human_review"] is False
        with pytest.raises(Refused, match="on another computer"):
            ownerpick.refuse_auto(tickets.load(b, tid), b)
