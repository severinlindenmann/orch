"""The one Windows VM slot and its waiting line (ORCH-4173).

The dispatcher picked the next develop commit right after each 70-80 min run, so a run started by hand (the manager's
e2e round 12 Windows lane) waited more than 2 h, and a helper's own clone took no lock at all. Every user now waits in
one line (e2e/winvm/slot.py): release heads first, then runs by hand or by helpers, then the dispatcher's develop
runs; and the dispatcher makes no develop pick while someone waits.
"""

import datetime as dt
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WINVM = ROOT / "e2e" / "winvm"
SLOT = WINVM / "slot.py"
NOW = dt.datetime(2026, 11, 21, 9, 0, tzinfo=dt.timezone.utc)
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the slot lives on the Mac (pids, bash)")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(path.parent))
    return mod


@pytest.fixture
def slot(tmp_path, monkeypatch):
    monkeypatch.setenv("WINVM_SLOT_DIR", str(tmp_path / "slot"))
    return _load("winvm_slot", SLOT)


def _sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])


def _wait_entry(slot_dir: Path, kind: str, who: str, pid: int, since: float):
    (slot_dir / "waiting").mkdir(parents=True, exist_ok=True)
    (slot_dir / "waiting" / f"x-{since}-{pid}-{who}.json").write_text(
        json.dumps({"who": who, "kind": kind, "pid": pid, "since": since}))


def _taker(tmp_path, who, kind, *extra):
    env = {**os.environ, "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_SLOT_LINE_PAUSE": "0.1"}
    return subprocess.Popen([sys.executable, str(SLOT), "take", "--who", who, "--kind", kind, *extra], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _until(cond, secs=20):
    t = time.monotonic()
    while time.monotonic() - t < secs:
        if cond():
            return True
        time.sleep(0.05)
    return False


@posix_only
def test_the_line_goes_release_then_manual_then_develop_and_drops_dead_entries(slot, tmp_path):
    d = tmp_path / "slot"
    me, dead = os.getpid(), _sleeper()
    dead.kill()
    dead.wait()
    _wait_entry(d, "develop", "dispatcher develop", me, 1.0)
    _wait_entry(d, "manual", "e2e lane", me, 3.0)
    _wait_entry(d, "manual", "helper clone", me, 2.0)
    _wait_entry(d, "release", "dispatcher release", me, 4.0)
    _wait_entry(d, "manual", "gone", dead.pid, 0.5)
    assert [e["who"] for e in slot.waiting()] == ["dispatcher release", "helper clone", "e2e lane",
                                                   "dispatcher develop"]
    assert not any("gone" in p.name for p in (d / "waiting").iterdir())
    assert [e["who"] for e in slot.ahead_of("develop")] == ["dispatcher release", "helper clone", "e2e lane"]
    assert [e["who"] for e in slot.ahead_of("manual")] == ["dispatcher release"]
    assert slot.ahead_of("release") == []


@posix_only
def test_a_waiting_manual_run_gets_the_slot_before_the_dispatchers_next_run(slot, tmp_path):
    """Done when: a waiting manual winvm run gets the next slot after the current dispatcher run."""
    run = _sleeper()  # the dispatcher's current run.sh
    procs = [run]
    try:
        assert slot.take("dispatcher: develop push aaaa", "develop", hold_pid=run.pid, clone="o1127")
        manual = _taker(tmp_path, "manager e2e round 12", "manual", "--hold-pid", str(os.getpid()))
        procs.append(manual)
        assert _until(lambda: [e["who"] for e in slot.waiting()] == ["manager e2e round 12"])
        # the dispatcher sees someone waiting and makes no develop pick ...
        dispatch = _load("winvm_dispatch", WINVM / "dispatch.py")
        assert dispatch.others_waiting() is True
        assert dispatch.pick("winvm", [], "bbbb", {}, NOW.date().isoformat(), NOW, True) is None
        # ... and even a dispatcher run that already stands in line comes after it
        nxt = _taker(tmp_path, "dispatcher: develop push bbbb", "develop", "--hold-pid", str(os.getpid()))
        procs.append(nxt)
        assert _until(lambda: len(slot.waiting()) == 2)
        assert "waiting 1: manager e2e round 12 (manual" in slot.show()
        run.kill()
        run.wait()
        slot.release(hold_pid=run.pid)
        assert manual.wait(20) == 0
        assert slot.holder()["who"] == "manager e2e round 12"
        assert nxt.poll() is None  # still waiting behind the manual run
        assert slot.release(hold_pid=os.getpid())
        assert nxt.wait(20) == 0 and slot.holder()["who"] == "dispatcher: develop push bbbb"
    finally:
        for p in procs:
            p.kill()


@posix_only
def test_release_heads_keep_their_place_before_everyone(slot, tmp_path):
    """Done when: release heads keep priority."""
    pick = _load("winvm_dispatch", WINVM / "dispatch.py").pick
    assert pick("winvm", ["r"], "d", {}, None, NOW, True) == ("r", "release pull request")
    assert pick("winvm", ["r"], "d", {"r": "success"}, None, NOW, True) is None  # no nightly while one waits
    assert pick("winvm", [], "d", {}, None, NOW, True) is None
    assert pick("winvm", [], "d", {}, NOW.date().isoformat(), NOW, False) == ("d", "develop push")

    holder = _sleeper()
    procs = [holder]
    try:
        assert slot.take("someone", "manual", hold_pid=holder.pid)
        manual = _taker(tmp_path, "manual first", "manual")
        procs.append(manual)
        assert _until(lambda: len(slot.waiting()) == 1)
        release = _taker(tmp_path, "dispatcher: release pull request rrrr", "release")
        procs.append(release)
        assert _until(lambda: len(slot.waiting()) == 2)
        holder.kill()
        holder.wait()
        assert release.wait(20) == 0 and slot.holder()["who"] == "dispatcher: release pull request rrrr"
        assert manual.poll() is None
        slot.release(hold_pid=None, clone=None)  # someone else's release call frees nothing
        assert slot.holder() is not None
    finally:
        for p in procs:
            p.kill()


@posix_only
def test_a_holder_that_is_gone_is_taken_over(slot, tmp_path):
    dead = _sleeper()
    dead.kill()
    dead.wait()
    (tmp_path / "slot" / "holder").mkdir(parents=True)  # a run that crashed while it held the slot
    (tmp_path / "slot" / "holder" / "holder.json").write_text(
        json.dumps({"who": "crashed run", "kind": "develop", "pid": dead.pid, "since": time.time()}))
    said = []
    assert slot.take("next", "manual", hold_pid=os.getpid(), pause=0, say=said.append)
    assert "taking it over" in said[0] and slot.holder()["who"] == "next"
    assert slot.release(hold_pid=os.getpid()) and slot.holder() is None

    # a clone made with winvm create holds it until the clone is gone from winvm ls; a fresh one may not show yet
    assert slot.take("helper ORCH-4107 clone t4107", "manual", clone="t4107")
    assert not slot.take("other", "manual", wait=False, list_clones=lambda: {"golden"})
    slot.CLONE_GRACE = 0
    assert not slot.take("other", "manual", wait=False, list_clones=lambda: {"golden", "t4107"})
    assert not slot.take("other", "manual", wait=False, list_clones=lambda: None)  # winvm did not answer
    assert slot.take("other", "manual", wait=False, list_clones=lambda: {"golden"}, say=said.append)
    assert slot.holder()["who"] == "other" and slot.waiting() == []


@posix_only
def test_the_cli_take_release_and_show(tmp_path):
    env = {**os.environ, "WINVM_SLOT_DIR": str(tmp_path / "slot")}
    cli = [sys.executable, str(SLOT)]
    r = subprocess.run([*cli, "show"], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "Windows VM slot: free" in r.stdout and "nobody waits" in r.stdout
    r = subprocess.run([*cli, "take", "--who", "helper ORCH-1 clone t1", "--clone", "t1"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0
    r = subprocess.run([*cli, "take", "--who", "x", "--no-wait"], env=env, capture_output=True, text=True)
    assert r.returncode == 75
    r = subprocess.run([*cli, "show"], env=env, capture_output=True, text=True)
    assert "held by helper ORCH-1 clone t1 (manual" in r.stdout
    data = json.loads(subprocess.run([*cli, "show", "--json"], env=env, capture_output=True, text=True).stdout)
    assert data["holder"]["clone"] == "t1" and data["waiting"] == []
    subprocess.run([*cli, "release", "--clone", "t2"], env=env, check=True)
    assert "held by" in subprocess.run([*cli, "show"], env=env, capture_output=True, text=True).stdout
    subprocess.run([*cli, "release", "--clone", "t1"], env=env, check=True)
    assert "slot: free" in subprocess.run([*cli, "show"], env=env, capture_output=True, text=True).stdout


def test_the_dispatcher_tells_run_sh_its_place_in_line():
    d = _load("winvm_dispatch", WINVM / "dispatch.py")
    assert d.kind_of("release pull request") == "release"
    assert d.kind_of("nightly") == d.kind_of("develop push") == "develop"
    src = (WINVM / "dispatch.py").read_text(encoding="utf-8")
    assert 'env["WINVM_KIND"] = kind_of(why)' in src and 'env["WINVM_WHO"]' in src


@posix_only
def test_the_loop_makes_no_develop_pick_while_someone_waits(monkeypatch, tmp_path):
    monkeypatch.setenv("WINVM_SLOT_DIR", str(tmp_path / "slot"))
    d = _load("winvm_dispatch", WINVM / "dispatch.py")
    _wait_entry(tmp_path / "slot", "manual", "manager e2e round 12", os.getpid(), time.time())
    monkeypatch.setenv("WINVM_OUT", str(tmp_path / "out"))
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "develop_head", lambda: "dddd")
    monkeypatch.setattr(d, "status_of", lambda sha: "")
    ran = []
    monkeypatch.setattr(d, "post", lambda sha, state, text: ran.append(("post", sha, state)))
    monkeypatch.setattr(d, "attempt", lambda sha, why, *a: (ran.append((sha, why)), (True, "ok"))[1])
    monkeypatch.setattr(d, "release_heads", lambda: [])
    assert d.main() == 0 and ran == []
    monkeypatch.setattr(d, "release_heads", lambda: ["rrrr"])
    assert d.main() == 0 and ("rrrr", "release pull request") in ran


FAKE_WINVM = r"""#!/usr/bin/env bash
echo "$* slot=${WINVM_SLOT_HELD:-}" >> "$HOME/calls"
case $1 in
  run) case " $* " in *" --detach "*) echo "job j42 started" ;; esac; exit 0 ;;
  wait) echo "42 passed"; exit 0 ;;
  *) exit 0 ;;
esac
"""


@posix_only
@pytest.mark.skipif(not shutil.which("bash"), reason="run.sh is a bash script")
def test_run_sh_holds_the_slot_for_its_run_and_frees_it(tmp_path):
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "winvm").write_text(FAKE_WINVM, encoding="utf-8")
    (bin_dir / "winvm").chmod(0o755)
    slot_dir = tmp_path / "slot"
    env = {"PATH": f"/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin:{Path(sys.executable).parent}",
           "HOME": str(tmp_path), "WINVM_SLOT_DIR": str(slot_dir), "WINVM_REPO": str(ROOT),
           "WINVM_KIND": "develop", "WINVM_WHO": "dispatcher: develop push abc"}
    r = subprocess.run(["bash", str(WINVM / "run.sh"), "HEAD", str(tmp_path / "out")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "create o1127 4 8G slot=o1127" in (tmp_path / "calls").read_text()  # the client takes no second turn
    assert not (slot_dir / "holder").exists()

    holder = _sleeper()
    try:
        env2 = {**env, "WINVM_SLOT_DIR": str(slot_dir)}
        mod = subprocess.run([sys.executable, str(SLOT), "take", "--who", "someone", "--hold-pid", str(holder.pid)],
                             env=env2, capture_output=True, text=True)
        assert mod.returncode == 0
        r = subprocess.run(["bash", str(WINVM / "run.sh"), "HEAD", str(tmp_path / "out2")],
                           env={**env, "WINVM_NO_WAIT": "1"}, capture_output=True, text=True, timeout=60)
        assert r.returncode == 75 and "busy" in r.stdout
        # the dispatcher's run gives up after WINVM_SLOT_WAIT (its commit then counts as failed)
        r = subprocess.run(["bash", str(WINVM / "run.sh"), "HEAD", str(tmp_path / "out3")],
                           env={**env, "WINVM_SLOT_WAIT": "0"}, capture_output=True, text=True, timeout=60)
        assert r.returncode == 75 and "busy" in r.stdout
        assert json.loads((slot_dir / "holder" / "holder.json").read_text())["who"] == "someone"
    finally:
        holder.kill()


def test_an_unreadable_clone_list_never_frees_a_clone_holder(slot, monkeypatch):
    def ls(out, rc=0):
        monkeypatch.setattr(slot.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, out, ""))
        return slot.clones()

    assert ls("NAME STATUS\ngolden stopped\nt4107 running\n") == {"golden", "t4107"}
    assert ls("NAME STATUS\ngolden stopped\n") == {"golden"}
    assert ls("") is None  # an empty answer is no answer: the clone may still be there
    assert ls("ssh: connect to host winvm-host: timed out\n") is None
    assert ls("NAME STATUS\nt4107 running\n", rc=255) is None


@posix_only
def test_a_clone_left_behind_keeps_the_slot_and_only_its_own_rm_frees_it(slot, tmp_path):
    run = _sleeper()
    try:
        assert slot.take("dispatcher: develop push abc", "develop", hold_pid=run.pid, clone="o1127")
        assert not slot.release(clone="o1127")  # a winvm rm by someone else never frees a running run's slot
        assert slot.hand_to_clone(run.pid, "o1127")
    finally:
        run.kill()
        run.wait()
    h = slot.holder()
    assert h["pid"] is None and h["made"] and "clone o1127 left behind" in h["who"]
    # its run is gone, but the clone is still there: nobody takes the slot
    assert not slot.take("next", "manual", wait=False, list_clones=lambda: {"golden", "o1127"})
    assert slot.release(clone="o1127") and slot.holder() is None


@posix_only
def test_a_stopped_run_leaves_the_line_and_a_half_written_entry_stays(slot, tmp_path):
    d = tmp_path / "slot"
    holder = _sleeper()
    waiter = _sleeper()
    try:
        assert slot.take("someone", "manual", hold_pid=holder.pid)
        (d / "waiting" / "1-fresh.json").write_text("")  # a waiter still writing its entry
        assert slot.waiting() == [] and (d / "waiting" / "1-fresh.json").exists()
        os.utime(d / "waiting" / "1-fresh.json", (time.time() - 120, time.time() - 120))
        slot.waiting()
        assert not (d / "waiting" / "1-fresh.json").exists()
        p = _taker(tmp_path, "a run", "manual", "--hold-pid", str(waiter.pid))
        assert _until(lambda: len(slot.waiting()) == 1)
        waiter.kill()
        waiter.wait()
        assert p.wait(20) == 75 and slot.waiting() == []
        assert slot.holder()["who"] == "someone"
    finally:
        holder.kill()
        waiter.kill()
