"""ORCH-7068: orch doctor names the real cause, and leftovers of ended helpers go away by themselves in every
workspace, also where no ticket starts by itself."""

import time

import pytest
from diag_fixtures import claim_dead, reset_diag, stuck

from orch import cli_leave, diag, runs, runs_live, tend

H = 3600


@pytest.fixture
def proj(proj, monkeypatch):
    (proj / ".orch").mkdir(exist_ok=True)
    reset_diag(monkeypatch)
    return proj


def _iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def _quiet(proj, tid, hours: float, **fields):
    """A claim with no process id (not made by hand) that wrote nothing for `hours`."""
    runs.claim(proj, tid, "agent:claude", "claude")
    rec = runs.read(proj, tid)
    rec["started_at"] = rec["renewed_at"] = _iso(time.time() - hours * H)
    rec.update(fields)
    runs._write(proj, rec)
    return rec


def _wakes(proj):
    return tend.wakes(proj)  # the once-a-minute pass of every workspace


@pytest.mark.parametrize("look", [runs_live.cleanup, _wakes], ids=["cleanup", "background pass"])
def test_a_dead_record_older_than_a_day_goes_without_ticket_starts(proj, new_ticket, look):
    tid = new_ticket()
    claim_dead(proj, tid)
    rec = runs.read(proj, tid)
    rec["started_at"] = rec["renewed_at"] = _iso(time.time() - 25 * H)
    runs._write(proj, rec)
    look(proj)
    assert runs.read(proj, tid) is None


def test_a_hand_claim_of_a_gone_session_goes_in_the_cleanup(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    runs.claim(proj, tid, "agent:copilot", "generic", hand=True, claimant=(424242, None))
    real = runs._running
    monkeypatch.setattr(runs, "_running", lambda pid, st: False if pid == 424242 else real(pid, st))
    rec = runs.read(proj, tid)
    rec["started_at"] = rec["renewed_at"] = _iso(time.time() - 3 * H)
    rec["claimant_gone_at"] = _iso(time.time() - 3 * H)
    runs._write(proj, rec)
    runs_live.cleanup(proj)
    assert runs.read(proj, tid) is None


def test_a_claim_with_no_process_id_goes_after_a_quiet_day(proj, new_ticket):
    old, fresh = new_ticket(), new_ticket("Other")
    _quiet(proj, old, 25)
    _quiet(proj, fresh, 23)
    runs_live.cleanup(proj)
    assert runs.read(proj, old) is None
    assert runs.read(proj, fresh)


def test_a_claim_with_no_process_id_stays_while_its_agent_runs_or_it_is_another_computers(proj, new_ticket):
    import os

    agent, away = new_ticket(), new_ticket("Other")
    _quiet(proj, agent, 25, agent_pid=os.getpid(), agent_pid_started=runs.pid_started(os.getpid()))
    _quiet(proj, away, 25, host="another-computer")
    runs_live.cleanup(proj)
    assert runs.read(proj, agent) and runs.read(proj, away)


def test_a_live_claim_of_a_process_is_never_freed(proj, new_ticket):
    import os

    tid = new_ticket()
    runs.claim(proj, tid, "agent:claude", "claude", pid=os.getpid())
    rec = runs.read(proj, tid)
    rec["started_at"] = rec["renewed_at"] = _iso(time.time() - 90 * H)
    runs._write(proj, rec)
    runs_live.cleanup(proj)
    assert runs.read(proj, tid)


def _row(proj, name):
    (row,) = [r for r in cli_leave.doctor(proj)["checks"] if r["name"] == name]
    return row


def test_doctor_gives_a_claim_its_own_next_step_and_it_works(proj, new_ticket, run):
    tid = stuck(proj)
    claim_dead(proj, tid)
    (runs.run_dir(proj) / "tickets" / f"{tid}.lock").unlink()  # only the claim is left over
    row = _row(proj, "dead_lock_holder")
    assert tid in row["fact"] and "lock file" not in row["next"]
    assert f"orch run release {tid}" in row["next"]
    code, out, err = run("run", "release", tid)
    assert code == 0, err
    assert runs.read(proj, tid) is None


def test_doctor_says_what_the_relay_refused_in_its_one_line(proj, monkeypatch):
    from orch import diag_checks, diag_collect

    for _ in range(3):
        diag.log("relay.send_failed", "warn", root=proj, status=403, what="chat message", why="No such chat.")
    events = list(diag_collect.recent_events(proj, time.time() - 86400))
    mod = next(m for m in diag_checks.modules() if m.NAME == "relay_refused")
    got = mod.check(
        {"now": time.time(), "collected": {"queues": {"data": {"relay_outbox": {}}}}, "events": events}
    )
    assert got["evidence"][0] == "3 refused: 3x chat message: No such chat."


def test_doctor_never_calls_another_computers_claim_gone(proj, new_ticket):
    tid = stuck(proj)
    claim_dead(proj, tid)
    (runs.run_dir(proj) / "tickets" / f"{tid}.lock").unlink()
    rec = runs.read(proj, tid)
    rec["host"] = "another-computer"
    runs._write(proj, rec)
    assert not [r for r in cli_leave.doctor(proj)["checks"] if r["name"] == "dead_lock_holder"]
