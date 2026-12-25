"""ORCH-4025 and ORCH-3888: programs of deleted helper copies are stopped, load spikes are recorded with their
cause, a start hold never outlives its loop or its load, no "disk full soon" on a roomy disk."""

import json
import os

import pytest

from orch_monitor import cli, owned, spikes, store, targets
from orch_monitor.sample import Proc

from .test_engine import T0, UID, make_env, smp, tick


@pytest.fixture
def env(ws, monkeypatch):
    return make_env(ws, monkeypatch)


def proc(pid, ppid, name, args, age=4000.0):
    return Proc(pid, ppid, UID, 200.0, 0.0, age, name, args)


def _copies(env, monkeypatch, tmp_path):
    base = tmp_path / "orch-wt"
    (base / "still-here").mkdir(parents=True)
    monkeypatch.setattr(owned, "copy_roots", lambda root=None: [base])
    gone = base / "orch-3486-card-links"
    return base, gone


def test_gone_copy_names_only_a_deleted_folder_under_a_copy_root(tmp_path):
    base = tmp_path / "orch-wt"
    (base / "here").mkdir(parents=True)
    roots = [base, tmp_path / "no-such-root"]
    assert owned.gone_copy(f"uv run -q --project {base}/gone/workspace python x", roots) == f"{base}/gone"
    assert owned.gone_copy(f"{base}/gone2/bin/tool --x", roots) == f"{base}/gone2"  # its program file
    assert owned.gone_copy(f"uv run --project={base}/gone3/workspace x", roots) == f"{base}/gone3"
    assert owned.gone_copy(f"/Applications/Editor --open {base}/gone4/notes.md", roots) is None  # data, not code
    assert owned.gone_copy(f"/usr/bin/python3 -u {base}/gone5/s.py", roots) == f"{base}/gone5"  # the script
    assert owned.gone_copy(f"python {base}/here/server.py", roots) is None
    assert owned.gone_copy(f"python {tmp_path}/no-such-root/a/b.py", roots) is None  # the root itself is missing
    assert owned.gone_copy("python /usr/lib/x.py relative/orch-wt/a", roots) is None


def test_a_program_in_an_existing_folder_with_a_space_is_never_a_leftover(tmp_path):
    """ORCH-5480: the command line was cut at spaces, so "<root>/my home/bin/srv" read as the deleted "<root>/my"."""
    base = tmp_path / "orch-wt"
    (base / "my home").mkdir(parents=True)
    (base / "Büro Müller").mkdir()
    roots = [base]
    assert owned.gone_copy(f"{base}/my home/bin/srv --port 1", roots) is None
    assert owned.gone_copy(f"/usr/bin/python3 -u {base}/my home/s.py", roots) is None
    assert owned.gone_copy(f"uv run -q --project {base}/my home python x", roots) is None
    assert owned.gone_copy(f"uv run --project={base}/Büro Müller/workspace python x", roots) is None
    assert owned.gone_copy(f"{base}/MY HOME/bin/srv", roots) is None  # a disk that ignores case: unsure, so not deleted
    table = [proc(40, 1, "srv", f"{base}/my home/bin/srv --port 1")]
    assert owned.deleted_copy_programs(table, set(), roots, T0) == []
    assert owned.gone_copy(f"{base}/my gone/bin/srv --port 1", roots)  # no folder there fits: deleted
    assert owned.gone_copy(f"{base}/my", roots) == f"{base}/my"


def test_a_deleted_copy_under_a_root_with_a_space_is_found(tmp_path):
    """ORCH-5480: a copy root like "My Work/.orch-test" never matched a cut word, so its leftovers stayed."""
    base = tmp_path / "My Work" / ".orch-test"
    (base / "here").mkdir(parents=True)
    roots = [base]
    assert owned.gone_copy(f"{base}/gone/bin/srv --port 1", roots) == f"{base}/gone"
    assert owned.gone_copy(f"/usr/bin/python3 -u {base}/gone/s.py", roots) == f"{base}/gone"
    assert owned.gone_copy(f"uv run -q --project {base}/gone/workspace python x", roots) == f"{base}/gone"
    assert owned.gone_copy(f"{base}/here/bin/srv --port 1", roots) is None
    assert owned.gone_copy(f"/Applications/Editor --open {base}/gone/notes.md", roots) is None  # data, not code
    assert owned.gone_copy(f"/backup{base}/gone/bin/srv", roots) is None  # the root only as the end of another path
    table = [proc(40, 1, "srv", f"{base}/gone/bin/srv --port 1")]
    assert owned.deleted_copy_programs(table, set(), roots, T0) == [(table[0], f"{base}/gone")]


def test_a_rule_for_one_ticket_takes_no_program_of_another_deleted_copy(tmp_path):
    """ORCH-5480: a helper's rule that watches its own ticket also got the programs of every deleted copy."""
    base = tmp_path / "orch-wt"
    (base / "here").mkdir(parents=True)
    procs = [proc(40, 1, "srv", f"{base}/other-ticket-copy/bin/srv --port 1")]
    ctx = targets.Ctx(sample=smp(T0, procs=procs), now=T0, copy_roots=[base])
    rule = {
        "id": "r1",
        "watch": {"programs": ".", "started_by": "orch"},
        "when": {"metric": "leftover", "over": 0, "for": "10m"},
        "then": {"do": "stop", "pick": "all", "keep": 0},
    }
    found = [m["pid"] for t in targets.build(rule, ctx) for m in t["members"]]
    assert found == [40]  # the rule for every ticket (the built-in one) still finds it
    rule["watch"]["ticket"] = "t_mine01"
    assert [m for t in targets.build(rule, ctx) for m in t["members"]] == []


def test_programs_of_a_deleted_copy_are_stopped_with_their_children(env, monkeypatch, tmp_path):
    base, gone = _copies(env, monkeypatch, tmp_path)
    env["runs"][:] = []
    procs = [
        proc(40, 1, "uv", f"uv run -q --project {gone}/workspace python {gone}/x/server.py"),
        proc(41, 40, "Python", f"/usr/bin/Python {gone}/workspace-addons/dashboard/clickthrough/server.py"),
        proc(50, 1, "uv", f"uv run --project {base}/still-here/workspace python s.py"),  # its copy is there
        proc(60, 1, "orch-relay", f"{gone}/relay/target/debug/orch-relay", age=100),  # too young yet
        proc(70, 99, "Python", f"/usr/bin/Python {gone}/server.py"),  # not a child of launchd
        proc(80, 1, "tmux", f"tmux new {gone}"),  # protected: never touched
    ]
    tick(env, T0, procs=procs)
    assert env["signals"] == []  # the rule waits 10 minutes
    later = [Proc(p.pid, p.ppid, p.uid, p.rss_mb, p.cpu, p.age_s + 601, p.name, p.args) for p in procs]
    tick(env, T0 + 601, procs=later)
    assert env["signals"][:2] == [(41, False), (40, False)]  # children first, politely
    assert {pid for pid, _ in env["signals"]} == {40, 41, 60}  # 60 is old enough now; 50, 70, 80 untouched
    acts = [a for a in store.actions(env["root"]) if a.get("rule") == "b-leftover-programs" and a.get("stopped")]
    assert acts and acts[-1]["stopped"] == 3


def test_a_load_spike_is_recorded_once_a_minute_with_its_cause(env, monkeypatch):
    root = env["root"]
    monkeypatch.setattr(spikes, "_slots", lambda: {"tests": ["pytest orch-wt/orch-3486/workspace"], "browser": []})
    other = os.getuid() + 1 if hasattr(os, "getuid") else 2

    def hot(t):
        s = smp(t, procs=[proc(10 + i, 1, "pytest", "pytest") for i in range(5)] + [proc(90, 1, "Runner.Worker", "w")])
        s.procs[-1] = Proc(90, 1, other, 10.0, 90.0, 5.0, "Runner.Worker", "w")
        s.load = (40.0, 10.0, 5.0)  # 4 cores: 10 a core
        return s

    from orch_monitor import loop

    loop.tick(root, env["mem"], now=T0, smp=hot(T0))
    loop.tick(root, env["mem"], now=T0 + 30, smp=hot(T0 + 30))  # within the minute: no second record
    loop.tick(root, env["mem"], now=T0 + 70, smp=smp(T0 + 70))  # calm: none
    rows = spikes.read(root)
    assert len(rows) == 1
    r = rows[0]
    assert r["load"][0] == 40.0 and r["per_core"] == 10.0 and r["by_name"][0] == ["pytest", 5]
    assert r["other_users"] == 1 and r["by_cpu"][0][0] == "Runner.Worker"
    line = spikes.words(r)
    assert "load 40 (10.0 a core)" in line and "pytest x5" in line and "other users (CI runner): 1" in line
    assert "slots tests: pytest orch-wt/orch-3486/workspace" in line
    assert cli.main(["--dir", str(root), "spikes", "--json"]) == 0


def test_a_hold_the_loop_no_longer_confirms_does_not_hold(env, monkeypatch):
    root = env["root"]
    st = store.state(root)
    st["checked_at"] = T0
    st["holds"] = {"b-memory-busy|computer:this": {"rule": "b-memory-busy", "why": "memory", "since": T0 - 999,
                                                    "seen": T0 - 200}}  # fmt: skip
    store.save_state(root, st)
    assert cli.before_start(root, now=T0 + 10) == {"go": True}
    st["holds"]["b-memory-busy|computer:this"]["seen"] = T0
    store.save_state(root, st)
    assert cli.before_start(root, now=T0 + 10)["go"] is False


def test_a_load_hold_lifts_at_start_once_the_load_is_down(env):
    root = env["root"]
    st = store.state(root)
    st["checked_at"] = T0
    st["holds"] = {"k": {"rule": "b-load-busy", "why": "Processor overloaded", "since": T0, "seen": T0}}
    store.save_state(root, st)
    assert cli.before_start(root, now=T0 + 5, load_now=1.4)["go"] is False
    assert cli.before_start(root, now=T0 + 5, load_now=0.9)["go"] is False  # not under the clear value yet
    assert cli.before_start(root, now=T0 + 5, load_now=0.6) == {"go": True}  # ORCH-4787: ten helpers' normal work


def test_the_load_hold_clears_at_normal_work_and_does_not_flap(env):
    """ORCH-4787, 22 Dec: the load was back at 0.6 per core and new helpers still waited over 10 minutes."""
    from orch_monitor import judge

    rule = store.find_rule(env["root"], "b-load-busy")
    ep, events = None, []
    loads = [1.4] * 11 + [0.6] + [1.1] * 5 + [0.6] * 5  # one look every 30 seconds
    for i, load in enumerate(loads):
        ev, ep = judge.step(rule, load, ep, T0 + 30 * i, 95.0)  # the processor stays busy (ORCH-4861)
        if ev in ("fire", "clear"):
            events.append((ev, i))
    assert events == [("fire", 10), ("clear", 11)]  # it ends with the first calm look; 2 busy minutes hold nothing


def test_a_dead_loop_holds_nothing_and_is_started_again_at_most_every_ten_minutes(env, monkeypatch):
    root = env["root"]
    st = store.state(root)
    st["checked_at"] = T0
    st["holds"] = {"k": {"rule": "b-memory-busy", "why": "memory", "since": T0, "seen": T0}}
    store.save_state(root, st)
    from orch_monitor import service

    started = []
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 1)
    monkeypatch.setattr("time.time", lambda: T0 + 600)
    assert cli.before_start(root, now=T0 + 600) == {"go": True}
    assert cli.before_start(root, now=T0 + 700) == {"go": True}
    assert len(started) == 1
    assert cli.before_start(root, now=T0 + 600 + cli.RESTART_EVERY_S + 1) == {"go": True}
    assert len(started) == 2


def test_no_disk_full_soon_while_the_disk_is_roomy():
    now = 2_000_000_000.0
    hist = [{"t": now - 3600 * 5 + i * 600, "disks": {"main": 211 - i * 1.5}} for i in range(30)]  # a big build
    assert targets.days_to_full(hist, "main", 171.0, now, free_pct=43.0) is None
    assert targets.days_to_full(hist, "main", 171.0, now, free_pct=20.0) is not None


def test_spikes_file_keeps_names_only(env, monkeypatch):
    root = env["root"]
    s = smp(T0, procs=[proc(10, 1, "python", "python --token=secret-value x.py")])
    s.load = (99.0, 1.0, 1.0)
    spikes.maybe_record(root, s, {}, T0, 0.0)
    text = spikes.path(root).read_text()
    assert "secret-value" not in text and json.loads(text.splitlines()[0])["by_name"] == [["python", 1]]


def test_a_loop_stopped_on_purpose_is_never_started_by_before_start(env, monkeypatch):
    from orch_monitor import service

    root = env["root"]
    started = []
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 1)
    service.mark_stopped(root)
    assert cli.before_start(root, now=T0 + 9999) == {"go": True} and started == []


def test_stop_of_a_loop_that_already_died_keeps_it_stopped(env, monkeypatch):
    """ORCH-5043: stop said 'not verified' for a record of a dead process and left no stopped mark, so the next
    helper start brought the loop back although the person had stopped it."""
    import subprocess
    import sys

    from orch_monitor import service

    root = env["root"]
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    rec = {"pid": p.pid, "nonce": "a" * 32, "started": "gone", "port": None}
    service.runfiles.write_json(service._dir(root) / "monitor.json", rec)
    assert service.stop(root) == "not running"
    assert not (service._dir(root) / "monitor.json").exists()
    started = []
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 1)
    assert cli.before_start(root, now=T0 + 9999) == {"go": True} and started == []
