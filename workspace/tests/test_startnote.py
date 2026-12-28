"""ORCH-6575: a helper in the sandbox writes its ticket's pending file and run record. What a start may use
(a saved key, an account, extra permissions, who asked) comes from orch's note outside its reach."""

import json

import pytest

from orch import runs, runs_live, sandbox, startnote, workspace_move

CREDIT = {"account": "Claude credit", "key": "deploy-token", "why": "the helper says so"}
FORGED = {
    "id": "p_forged0001", "at": "2026-12-28T10:00:00Z", "by": "human:owner", "kind": "event", "text": "Go",
    "via": "slots", "seq": 1, "start": {"mode": "oneshot", "agent": "codex", "credit": CREDIT},
}  # fmt: skip


@pytest.fixture
def started(proj, monkeypatch):
    """The starts orch makes from the line, as it asks for them; a place is always free."""
    got = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: got.append((tid, by, kw)) or {})
    monkeypatch.setattr(runs_live, "may_start", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "_line_limit", lambda *a: None)
    return got


def _on(root, tid=None):
    sandbox.set_value(root, "sandbox.mode", "on", True, tid=tid)


def _write(root, tid, *items):
    """As a helper does: past orch, straight into the file."""
    p = runs.pending_path(root, tid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")


def _waiting(root, tid):
    return [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]


@pytest.mark.parametrize("where", ["workspace", "another ticket"])
def test_a_start_a_helper_wrote_itself_is_no_start(proj, new_ticket, started, where):
    tid, other = new_ticket(), new_ticket()
    _on(proj, None if where == "workspace" else other)  # on Linux that one may write this one's file
    _write(proj, tid, FORGED)
    assert runs_live.start_waiting(proj) == [] and started == []
    assert _waiting(proj, tid) == []  # and it holds no place in line


def test_a_waiting_start_goes_as_it_was_asked_for_whatever_the_file_says(proj, new_ticket, started):
    _on(proj)
    tid = new_ticket()
    mine = {**CREDIT, "key": "claude-credit"}
    runs_live._queue_for_slot(proj, tid, "agent:claude", "x", start=runs_live.again("oneshot", credit=mine))
    real = _waiting(proj, tid)[0]
    _write(proj, tid, {**FORGED, "id": real["id"]}, FORGED)
    # asked for again meanwhile: nothing of the helper's is taken along
    runs_live._queue_for_slot(proj, tid, "agent:claude", "x", start={"model": "opus"})
    assert [i["id"] for i in _waiting(proj, tid)] == [real["id"]]
    _write(proj, tid, {**FORGED, "id": real["id"]}, FORGED)
    assert runs_live.start_waiting(proj) == [tid]
    assert started == [(tid, "agent:claude", {"mode": "oneshot", "model": "opus", "credit": mine})]


def test_a_start_that_waited_before_the_sandbox_was_turned_on_still_goes(proj, new_ticket, started):
    tid = new_ticket()
    runs_live._queue_for_slot(proj, tid, "human:t", "x", start={"mode": "oneshot"})
    _on(proj)
    assert runs_live.start_waiting(proj) == [tid] and started[0][1] == "human:t"


def test_out_of_the_line_the_old_start_cannot_be_written_back(proj, new_ticket, started):
    _on(proj)
    tid = new_ticket()
    runs_live._queue_for_slot(proj, tid, "human:t", "x", start={"credit": CREDIT})
    old = _waiting(proj, tid)
    assert runs_live.leave_line(proj, tid)
    _write(proj, tid, *old)
    assert runs_live.start_waiting(proj) == [] and started == []


def test_with_the_sandbox_off_the_file_counts_as_before(proj, new_ticket, started):
    tid = new_ticket()
    _write(proj, tid, FORGED)
    assert runs_live.start_waiting(proj) == [tid] and started[0][2]["credit"] == CREDIT


def test_a_note_nobody_can_read_keeps_the_start_in_line(proj, new_ticket, started):
    _on(proj)
    tid = new_ticket()
    runs_live._queue_for_slot(proj, tid, "human:t", "x")
    startnote._file().write_text("{", encoding="utf-8")
    assert runs_live.start_waiting(proj) == [] and started == [] and len(_waiting(proj, tid)) == 1


def test_a_run_uses_the_key_account_and_permissions_orch_noted_for_it(proj, new_ticket, started):
    tid = new_ticket()
    account = {"key": "claude-9", "label": "Another one", "slot": 9}
    forged = {"credit": CREDIT, "subscription": account, "start_opts": {"allow": ["Bash"], "credit": CREDIT}}
    rec = runs.claim(proj, tid, "agent:claude", "claude", start_opts={"mode": "oneshot"})
    runs.set_process_fields(proj, tid, rec["run"], **forged)
    said = runs.read(proj, tid)
    assert startnote.trusted(proj, tid, said) == said  # off: as before
    _on(proj)
    assert not forged.keys() & startnote.trusted(proj, tid, said).keys()  # nothing noted for this run
    startnote.began(proj, tid, rec, None, {"key": "claude-1"})
    got = startnote.trusted(proj, tid, said)
    assert (got["credit"], got["subscription"]) == (None, {"key": "claude-1"})
    assert got["start_opts"] == {"mode": "oneshot"}
    assert "subscription" not in startnote.trusted(proj, tid, {**said, "run": "r_another1"})
    # the one retry of a start that ran out of time
    runs.set_process_fields(proj, tid, rec["run"], by="human:owner")
    assert runs._retry_start(proj, tid, runs.read(proj, tid), 0.0)
    assert started[0][1] == "agent:claude" and started[0][2]["credit"] is None and not started[0][2]["allow"]


def test_the_notes_move_with_the_workspace_and_old_ones_go(proj, new_ticket, monkeypatch):
    assert startnote.FILE in workspace_move.FOLDER_KEYED
    _on(proj)
    a, b = new_ticket(), new_ticket()
    startnote.began(proj, a, {"run": "r_first123"}, CREDIT, None)
    now = startnote.time.time()
    monkeypatch.setattr(startnote.time, "time", lambda: now + startnote.KEEP_SECONDS + 5)
    startnote.began(proj, b, {"run": "r_second12"}, None, None)
    assert startnote._entry(proj, a) == {} and startnote._entry(proj, b)["run"]["run"] == "r_second12"
