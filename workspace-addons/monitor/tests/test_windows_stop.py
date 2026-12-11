"""Windows paths (ORCH-3812): start times from the system so launch records and stops work, and a polite taskkill
that a console program refuses still leads to the forced stop."""

from orch_monitor import act, owned, sample
from orch_monitor.sample import Proc

T0 = 2_000_000_000.0


def _fake_windows(monkeypatch, table, starts):
    monkeypatch.setattr(sample, "_win_table", lambda: table)
    monkeypatch.setattr(sample, "_win_started", lambda pid: starts.get(pid))


def test_windows_processes_carry_their_age(monkeypatch):
    _fake_windows(
        monkeypatch,
        [(0, 0, "[System Process]"), (500, 4, "claude.exe"), (600, 500, "node.exe")],
        {500: T0 - 100, 600: T0 - 40},
    )
    procs = {p.pid: p for p in sample.processes_windows(now=T0)}
    assert procs[500].age_s == 100 and procs[600].age_s == 40
    assert procs[0].age_s is None  # never opened
    assert owned.started_at(procs[600], T0) == T0 - 40


def test_windows_snapshot_failure_gives_no_programs(monkeypatch):
    def boom():
        raise OSError("no snapshot")

    monkeypatch.setattr(sample, "_win_table", boom)
    assert sample.processes_windows(now=T0) == []


def test_windows_launch_records_know_orchs_programs(monkeypatch):
    _fake_windows(
        monkeypatch,
        [(500, 4, "claude.exe"), (600, 500, "node.exe"), (700, 4, "notepad.exe")],
        {500: T0 - 100, 600: T0 - 40, 700: T0 - 30},
    )
    table = sample.processes_windows(now=T0)
    rec = owned.update({}, [{"ticket": "t_1", "run": "r1", "roots": [500]}], table, now=T0)
    assert [r["pid"] for r in rec.values()] == [600]
    by_pid = {p.pid: p for p in table}
    assert owned.owner_of(by_pid[600], rec, T0)["ticket"] == "t_1"
    assert owned.owner_of(by_pid[700], rec, T0) is None


def _member(pid, start):
    return {"pid": pid, "start": start, "name": "node.exe", "memory_gb": 0.0}


def test_windows_refused_polite_stop_still_goes_to_force(monkeypatch):
    signals = []
    monkeypatch.setattr(act, "WINDOWS", True)
    monkeypatch.setattr(act, "_still_same", lambda pid, start: True)
    monkeypatch.setattr(act, "_send", lambda pid, force: signals.append((pid, force)) or force)  # polite refused
    table = [Proc(600, 4, None, 0.0, 0.0, 40.0, "node.exe", "node.exe")]
    done = act.stop_programs([_member(600, T0 - 40)], table, set(), T0)
    assert signals == [(600, False)] and done[0]["ok"] is True
    st = {"pending_stops": {"600:x": {"pid": 600, "start": T0 - 40, "name": "node.exe", "force_at": T0 + 20}}}
    assert act.force_pending(st, T0 + 21)[0]["forced"] is True
    assert signals[-1] == (600, True)


def test_refused_polite_stop_off_windows_is_not_pending(monkeypatch):
    monkeypatch.setattr(act, "WINDOWS", False)
    monkeypatch.setattr(act, "_still_same", lambda pid, start: True)
    monkeypatch.setattr(act, "_send", lambda pid, force: False)  # gone or not ours
    table = [Proc(600, 4, None, 0.0, 0.0, 40.0, "node", "node")]
    assert act.stop_programs([_member(600, T0 - 40)], table, set(), T0)[0]["ok"] is False


def test_windows_program_without_start_time_is_never_signalled(monkeypatch):
    signals = []
    monkeypatch.setattr(act, "WINDOWS", True)
    monkeypatch.setattr(act, "_send", lambda pid, force: signals.append(pid) or True)
    table = [Proc(600, 4, None, 0.0, 0.0, None, "node.exe", "node.exe")]
    assert act.stop_programs([_member(600, None)], table, set(), T0) == [] and signals == []


def test_windows_refused_polite_stop_of_a_gone_program_is_not_counted(monkeypatch):
    monkeypatch.setattr(act, "WINDOWS", True)
    checks = iter([True, False])  # same before the polite stop, gone after it
    monkeypatch.setattr(act, "_still_same", lambda pid, start: next(checks))
    monkeypatch.setattr(act, "_send", lambda pid, force: False)
    table = [Proc(600, 4, None, 0.0, 0.0, 40.0, "node.exe", "node.exe")]
    assert act.stop_programs([_member(600, T0 - 40)], table, set(), T0)[0]["ok"] is False


def test_windows_pid_reused_after_the_snapshot_has_no_age(monkeypatch):
    _fake_windows(monkeypatch, [(600, 500, "node.exe")], {600: T0 + 30})
    assert sample.processes_windows(now=T0)[0].age_s is None


def test_windows_child_of_a_reused_parent_pid_is_not_linked(monkeypatch):
    # 600's parent 500 ended; a new program got pid 500 later under the helper run (pid 400)
    _fake_windows(
        monkeypatch,
        [(400, 4, "claude.exe"), (500, 400, "node.exe"), (600, 500, "notepad.exe")],
        {400: T0 - 100, 500: T0 - 10, 600: T0 - 50},
    )
    table = {p.pid: p for p in sample.processes_windows(now=T0)}
    assert table[500].ppid == 400 and table[600].ppid == 0
    rec = owned.update({}, [{"ticket": "t_1", "run": "r1", "roots": [400]}], list(table.values()), now=T0)
    assert [r["pid"] for r in rec.values()] == [500]
