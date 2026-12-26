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
