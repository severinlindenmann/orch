"""ORCH-4073: a claim made by hand (orch run claim: a session or a sprint job) whose process is gone no longer
holds its ticket from the dispatcher. On 13 Dec 21 Ready tickets were held by claims of sprint jobs of 10 Dec
that ended without releasing."""

import json
import os
import time

from orch import runs, tend, tickets

H = 3600


def _claim(proj, tid, claimant=(424242, None)):
    return runs.claim(proj, tid, "agent:copilot", "generic", hand=True, claimant=claimant)


def _gone(monkeypatch, *pids):
    real = runs._running
    monkeypatch.setattr(runs, "_running", lambda pid, st: False if pid in pids else real(pid, st))


def _ps(monkeypatch, table):
    monkeypatch.setattr(runs, "_ps_names", lambda: table)
    monkeypatch.setattr(runs, "pid_started", lambda pid: f"start-{pid}")


def test_the_claimant_is_the_nearest_parent_that_is_not_a_shell(monkeypatch):
    # orch <- zsh (the tool's shell) <- claude (the session) <- python (a sprint runner) <- launchd
    _ps(monkeypatch, {50: (40, "zsh"), 40: (30, "claude"), 30: (1, "python3"), 1: (0, "launchd")})
    assert runs.claimant(50) == (40, "start-40")


def test_no_claimant_when_only_shells_lead_to_the_top_or_ps_cannot_be_read(monkeypatch):
    _ps(monkeypatch, {50: (40, "-zsh"), 40: (1, "env"), 1: (0, "launchd")})
    assert runs.claimant(50) is None
    _ps(monkeypatch, None)
    assert runs.claimant(50) is None


def test_a_claim_whose_session_runs_is_kept(proj, new_ticket):
    tid = new_ticket()
    _claim(proj, tid, claimant=(os.getpid(), runs.pid_started(os.getpid())))
    assert runs.stale_hand_claim(proj, tid, time.time() + 30 * H) is None
    assert runs.read(proj, tid)


def test_a_claim_whose_session_is_gone_is_freed_after_two_hours(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _gone(monkeypatch, 424242)
    _claim(proj, tid)
    at = time.time()
    assert runs.stale_hand_claim(proj, tid, at) is None  # first seen gone: noted, still held
    assert runs.read(proj, tid)["claimant_gone_at"]
    assert runs.snapshot(proj, tid).held
    assert runs.stale_hand_claim(proj, tid, at + 2 * H - 60) is None
    line = runs.stale_hand_claim(proj, tid, at + 2 * H + 1)
    assert "agent:copilot" in line and "ended more than 2 hours ago" in line
    assert runs.read(proj, tid) is None and not runs.snapshot(proj, tid).held


def test_a_claim_still_renewed_is_kept_though_its_claimant_is_gone(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _gone(monkeypatch, 424242)
    _claim(proj, tid)
    at = time.time()
    runs.stale_hand_claim(proj, tid, at)
    rec = runs.read(proj, tid)
    rec["renewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at + 2 * H))
    runs._write(proj, rec)
    assert runs.stale_hand_claim(proj, tid, at + 3 * H) is None
    assert runs.stale_hand_claim(proj, tid, at + 4 * H + 1)


def test_a_long_lived_parent_is_never_the_claimant(monkeypatch):
    _ps(monkeypatch, {50: (40, "zsh"), 40: (30, "tmux"), 30: (1, "/usr/sbin/sshd"), 1: (0, "launchd")})
    assert runs.claimant(50) is None


def test_a_session_seen_again_clears_the_gone_mark(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    state = {"alive": False}
    monkeypatch.setattr(runs, "_running", lambda pid, st: state["alive"])
    _claim(proj, tid)
    at = time.time()
    runs.stale_hand_claim(proj, tid, at)
    state["alive"] = True
    assert runs.stale_hand_claim(proj, tid, at + 3 * H) is None
    assert "claimant_gone_at" not in runs.read(proj, tid)


def test_an_old_claim_with_no_process_recorded_is_freed_after_a_quiet_day(proj, new_ticket):
    """The claims of 10 Dec were made before the claimant was recorded: only their quiet time tells."""
    tid = new_ticket()
    _claim(proj, tid, claimant=None)
    at = time.time()
    assert runs.stale_hand_claim(proj, tid, at + 23 * H) is None
    assert "nothing was done under its claim for 24 hours" in runs.stale_hand_claim(proj, tid, at + 25 * H)
    assert runs.read(proj, tid) is None


def test_a_renewed_old_claim_is_kept(proj, new_ticket):
    tid = new_ticket()
    rec = _claim(proj, tid, claimant=None)
    at = time.time() + 25 * H
    runs.renew(proj, tid, rec["run"])
    rec = runs.read(proj, tid)
    rec["renewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at - H))
    runs._write(proj, rec)
    assert runs.stale_hand_claim(proj, tid, at) is None


def test_orchs_own_runs_and_other_computers_claims_are_never_freed_here(proj, new_ticket, monkeypatch):
    _gone(monkeypatch, 424242)
    own = new_ticket("Own run")
    runs.claim(proj, own, "agent:t", "generic", pid=os.getpid())
    other = new_ticket("Other computer")
    _claim(proj, other, claimant=None)
    rec = runs.read(proj, other)
    rec["host"] = "another-mac"
    runs._write(proj, rec)
    for tid in (own, other):
        assert runs.stale_hand_claim(proj, tid, time.time() + 48 * H) is None
        assert runs.read(proj, tid)


def test_run_tend_frees_the_claim_and_the_ticket_is_ready_again(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(tend, "plan", lambda root, now=None: [])
    tid = new_ticket()
    _claim(proj, tid, claimant=None)
    assert tickets.load(proj, tid)["status"] == "active"
    res = tend.run(proj, now=time.time() + 25 * H)
    freed = [a for a in res["actions"] if a["action"] == "free"]
    assert [a["ticket"] for a in freed] == [tid]
    assert runs.read(proj, tid) is None
    t = tickets.load(proj, tid)
    assert t["status"] == "ready"
    assert any("Freed the ticket from the claim of agent:copilot" in h.get("text", "") for h in t["history"])
    assert "Freed the ticket" in tend.text(res)


def test_orch_run_claim_records_its_session(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runs, "claimant", lambda start=None: (4321, "start-4321"))
    code, out, _ = run("run", "claim", tid, "--by", "agent:t", "--json")
    assert code == 0 and json.loads(out)["claimed"]
    rec = runs.read(proj, tid)
    assert rec["hand"] is True and rec["claimant_pid"] == 4321 and rec["claimant_started"] == "start-4321"
