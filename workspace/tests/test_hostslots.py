"""Host slots (ORCH-4007): a counted flock budget for heavy runs on a shared computer; the pytest plugin."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
import types
from pathlib import Path

import pytest

from orch import hostslots, pytest_hostslots

pytestmark = pytest.mark.skipif(os.name == "nt", reason="no host slots on Windows")

SRC = str(Path(hostslots.__file__).resolve().parents[1])


@pytest.fixture
def slots(tmp_path, monkeypatch):
    d = tmp_path / "slots"
    monkeypatch.setenv(hostslots.ENV_DIR, str(d))
    monkeypatch.delenv(hostslots.ENV_OFF, raising=False)
    # no real CI runner lock, here and in every `python -m orch.hostslots` the test starts: on the Mac runner
    # the job's own lock is an ancestor of the test, so a child would take it as its slot (ORCH-4065)
    monkeypatch.setenv(hostslots.ENV_SHARED, str(tmp_path / "shared"))
    monkeypatch.setattr(hostslots, "SHARED", tmp_path / "shared")
    return hostslots.folder()


def _holder(
    d: Path, kind: str = "tests", tag: str = "other", extra: str = "", workers: int | None = None
) -> subprocess.Popen:
    """Another process that takes a slot, prints 'held', then sleeps until killed. `workers`: its places of
    the test budget (None: a whole slot)."""
    code = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {SRC!r})
        from orch import hostslots
        hostslots.SHARED = __import__('pathlib').Path({str(d.parent / "shared")!r})
        s = hostslots.acquire({kind!r}, {tag!r}, poll=0.05, workers={workers!r})
        print("held", flush=True)
        {extra}
        time.sleep(60)
    """)
    env = {**os.environ, hostslots.ENV_DIR: str(d)}
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=env)
    assert p.stdout.readline().strip() == "held"
    return p


def test_one_test_slot_by_default_and_a_second_run_waits_until_the_first_ends(slots):
    assert hostslots.limits(slots) == {"tests": 1, "browser": 2, "workers": max(2, hostslots.cores() // 2)}
    p = _holder(slots, tag="ORCH-1 pytest")
    try:
        assert hostslots.acquire("tests", "me", wait=False, d=slots) is None
        said = []
        assert hostslots.acquire("tests", "me", d=slots, poll=0.05, timeout=0.3, say=said.append) is None
        assert "held by ORCH-1 pytest" in said[0]
        assert [h["tag"] for h in hostslots.holders("tests", slots)] == ["ORCH-1 pytest"]
    finally:
        p.kill()
        p.wait()
    # the lock ended with its process: no time limit, no stale lease
    with hostslots.acquire("tests", "me", wait=False, d=slots) as s:
        assert s is not None and s.index == 0
        assert hostslots.holders("tests", slots)[0]["pid"] == os.getpid()
    assert hostslots.holders("tests", slots) == []


def test_browser_has_two_slots_and_limits_can_be_set(slots):
    a, b = _holder(slots, "browser", "a"), _holder(slots, "browser", "b")
    try:
        assert sorted(h["slot"] for h in hostslots.holders("browser", slots)) == [0, 1]
        assert hostslots.acquire("browser", "c", wait=False, d=slots) is None
        hostslots.set_limit("browser", 3, slots)
        with hostslots.acquire("browser", "c", wait=False, d=slots) as c:
            assert c is not None and c.index == 2
    finally:
        for p in (a, b):
            p.kill()
            p.wait()
    with pytest.raises(ValueError):
        hostslots.set_limit("tests", 0, slots)


def test_a_second_take_in_the_same_process_uses_its_own_slot(slots):
    with hostslots.acquire("tests", "me", d=slots) as s:
        again = hostslots.acquire("tests", "me again", wait=False, d=slots)
        assert s.index == 0 and again.inherited["pid"] == os.getpid()


def test_a_process_below_the_holder_uses_its_slot_and_never_waits(slots):
    with hostslots.acquire("tests", "ci_light", d=slots) as mine:
        assert mine.index == 0
        code = (
            f"import sys; sys.path.insert(0, {SRC!r}); from orch import hostslots; "
            f"hostslots.SHARED = __import__('pathlib').Path({str(slots.parent / 'shared')!r}); "
            "s = hostslots.acquire('tests', 'child', wait=False); "
            "print('inherited' if s and s.inherited else 'none')"
        )
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}  # env -i alike: no token
        env[hostslots.ENV_DIR] = str(slots)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=9)
        assert out.stdout.strip() == "inherited", out.stderr


def test_waiters_take_turns_oldest_first_and_the_queue_check_goes_first(slots):
    hostslots._write(hostslots._open(slots / "tests.wait.1"), {})  # a dead waiter's file: ignored, removed
    p = _holder(slots, tag="first holder")
    order = slots.parent / "order.txt"
    extra = f"open({str(order)!r}, 'a').write(sys.argv[1] + '\\n')"
    env = {**os.environ, hostslots.ENV_DIR: str(slots)}

    def waiter(tag: str, first: bool = False) -> subprocess.Popen:
        code = textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {SRC!r})
            from orch import hostslots
            hostslots.SHARED = __import__('pathlib').Path({str(slots.parent / "shared")!r})
            s = hostslots.acquire("tests", sys.argv[1], poll=0.05, first={first})
            {extra}
            time.sleep(0.3)
        """)
        return subprocess.Popen([sys.executable, "-c", code, tag], env=env)

    try:
        late = []
        for tag in ("w1", "w2"):
            late.append(waiter(tag))
            time.sleep(0.4)
        late.append(waiter("queue", first=True))
        time.sleep(0.4)
        assert sorted(hostslots.status(slots)["waiting"]["tests"]) == sorted(w.pid for w in late)
        assert not (slots / "tests.wait.1").exists()
    finally:
        p.kill()
        p.wait()
    for w in late:
        w.wait(timeout=30)
    assert order.read_text().split() == ["queue", "w1", "w2"]


def test_the_ci_runner_job_counts_as_a_busy_test_slot_from_two_slots_on(slots, tmp_path):
    lock = tmp_path / "shared" / "heavy"
    lock.mkdir(parents=True)
    job = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # not an ancestor of ours
    (lock / "holder").write_text(f"tag=mac-runner pid={job.pid} user=orch-ci since=2026-12-12 10:00:00\n")
    assert hostslots.ci_job()["tag"] == "mac-runner"
    hostslots.set_limit("tests", 2, slots)
    p = _holder(slots)
    try:
        assert hostslots.acquire("tests", "me", wait=False, d=slots) is None  # 2 slots: helper + CI job
    finally:
        p.kill()
        p.wait()
    hostslots.set_limit("tests", 1, slots)
    with hostslots.acquire("tests", "me", wait=False, d=slots) as s:
        assert s is not None  # 1 slot: the CI job runs beside it, it never takes the only one
    job.kill()
    job.wait()
    assert hostslots.ci_job() is None  # its job ended: nothing counts


def test_off_gives_an_empty_slot_at_once(slots, monkeypatch):
    monkeypatch.setenv(hostslots.ENV_OFF, "off")
    p = _holder(slots)
    try:
        s = hostslots.acquire("tests", "me", wait=False, d=slots)
        assert s is not None and s.index is None
    finally:
        p.kill()
        p.wait()


def test_a_started_command_never_sees_the_real_ci_runner_lock(slots, tmp_path):
    """ORCH-4065: on the Mac runner the job's lock (an ancestor) let `run` and `hold` skip their slot."""
    lock = tmp_path / "shared" / "heavy"
    lock.mkdir(parents=True)
    (lock / "holder").write_text(f"tag=mac-runner pid={os.getpid()} since=2026-12-13\n")  # an ancestor
    code = "from orch import hostslots; print(hostslots.SHARED); print(hostslots.inherited('tests'))"
    env = {**os.environ, "PYTHONPATH": SRC}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
    shared, inh = out.stdout.splitlines()
    assert shared == str(tmp_path / "shared"), out.stderr
    assert "mac-runner" in inh  # the stand-in is the one it reads
    (lock / "holder").unlink()
    st = subprocess.run(
        [sys.executable, "-m", "orch.hostslots", "status", "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert '"ci_job": null' in st.stdout, st.stdout


def test_command_line_status_and_run(slots):
    env = {**os.environ, hostslots.ENV_DIR: str(slots), "PYTHONPATH": SRC}
    out = subprocess.run(
        [sys.executable, "-m", "orch.hostslots", "run", "tests", "t", "--", sys.executable, "-c",
         "import subprocess,sys; print(subprocess.run([sys.executable,'-m','orch.hostslots','status',"
         "'--json'],capture_output=True,text=True).stdout)"],
        capture_output=True, text=True, env=env, timeout=60,
    )  # fmt: skip
    assert '"tag": "t"' in out.stdout, out.stderr
    cmd = [sys.executable, "-m", "orch.hostslots", "status"]
    st = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert "tests: free" in st.stdout
    hostslots.set_limit("workers", 4, slots)
    p = _holder(slots, tag="one file", workers=1)
    try:
        st = subprocess.run(cmd, capture_output=True, text=True, env=env)
        assert "test workers: 1 used, 3 free of 4" in st.stdout
        assert f"tests: one file pid {p.pid} (1 worker)" in st.stdout
        assert hostslots.status(slots)["workers"] == {"total": 4, "used": 1, "free": 3}
    finally:
        p.kill()
        p.wait()


# ---------------------------------------------------------------- one worker budget (ORCH-4864)


def test_runs_share_the_worker_budget(slots):
    hostslots.set_limit("workers", 4, slots)
    a, b = _holder(slots, tag="a", workers=2), _holder(slots, tag="b", workers=2)  # both hold at once
    try:
        assert hostslots.status(slots)["workers"] == {"total": 4, "used": 4, "free": 0}
        said = []
        got = hostslots.acquire("tests", "me", d=slots, poll=0.05, timeout=0.2, say=said.append, workers=1)
        assert got is None
        assert "waiting for 1 worker of the test budget (4 on this computer)" in said[0]
        assert f"a (pid {a.pid}, 2 workers, 0 min)" in said[0] and f"b (pid {b.pid}, 2 workers" in said[0]
        a.kill()
        a.wait()
        assert hostslots.acquire("tests", "me", wait=False, d=slots, workers=3) is None  # only 2 are free
        with hostslots.acquire("tests", "me", wait=False, d=slots, workers=2) as s:
            assert s is not None and s.index is not None
    finally:
        for p in (a, b):
            p.kill()
            p.wait()
    with hostslots.acquire("tests", "me", wait=False, d=slots, workers=99) as s:
        assert s is not None  # more than the budget: the whole budget, never an endless wait
        assert hostslots.status(slots)["workers"]["used"] == 4


@pytest.mark.parametrize("rec", [{}, {"workers": "2"}, {"workers": 0}, {"workers": True}])
def test_a_holder_without_a_number_counts_as_a_whole_slot(slots, rec):
    """An older orch in another working copy writes no number: it may run a full set."""
    hostslots.set_limit("workers", 4, slots)
    fd = hostslots._open(slots / "tests.0.lock")
    try:
        assert hostslots._try_lock(fd)
        hostslots._write(fd, {"pid": 1, "tag": "old", **rec})
        assert hostslots.status(slots)["workers"]["free"] == 0
    finally:
        os.close(fd)


def _pytest_run(folder: Path, slots: Path, *args: str) -> subprocess.Popen:
    """A real pytest run of one small test that prints the budget it sees."""
    folder.mkdir()
    (folder / "test_one.py").write_text(
        "from orch import hostslots\n"
        "def test_one():\n    print('USED', hostslots.status()['workers']['used'])\n"
    )
    skip = ("PYTEST_", "ORCH_", "RUNNER_ENVIRONMENT")
    env = {k: v for k, v in os.environ.items() if not k.startswith(skip)}
    env |= {
        hostslots.ENV_DIR: str(slots),
        hostslots.ENV_SHARED: str(slots.parent / "shared"),
        "PYTHONPATH": SRC,
    }
    cmd = [sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "test_one.py", *args]
    pipe = subprocess.PIPE
    return subprocess.Popen(cmd, cwd=folder, env=env, stdout=pipe, stderr=pipe, text=True)


def test_a_pytest_run_with_one_process_waits_for_a_place_and_says_who_holds_the_budget(slots, tmp_path):
    hostslots.set_limit("workers", 2, slots)
    p = _holder(slots, tag="ORCH-1 pytest", workers=2)
    run = _pytest_run(tmp_path / "one", slots)
    try:
        line = run.stderr.readline()  # it says so before any test runs
        assert "waiting for 1 worker of the test budget (2 on this computer)" in line
        assert "held by ORCH-1 pytest" in line
        assert run.poll() is None
        p.kill()
        p.wait()
        out, err = run.communicate(timeout=60)
        assert run.returncode == 0, out + err
        assert "USED 1" in out
    finally:
        for x in (p, run):
            x.kill()
            x.wait()


def test_a_pytest_run_below_a_holder_never_waits(slots, tmp_path):
    hostslots.set_limit("workers", 2, slots)
    with hostslots.acquire("tests", "ci_light", d=slots, workers=2):
        run = _pytest_run(tmp_path / "below", slots)
        try:
            out, err = run.communicate(timeout=60)
        finally:
            run.kill()
            run.wait()
        assert run.returncode == 0, out + err
        assert "USED 2" in out and "waiting" not in err


def test_a_brand_test_run_without_the_orch_package_takes_its_place_too(slots):
    """brand/tests runs without orch-workspace: its conftest loads the plugin from the repository."""
    brand = Path(SRC).parents[1] / "brand" / "tests"
    hostslots.set_limit("workers", 2, slots)
    p = _holder(slots, tag="ORCH-1 pytest", workers=2)
    skip = ("PYTEST_", "ORCH_", "RUNNER_ENVIRONMENT", "PYTHONPATH")
    env = {k: v for k, v in os.environ.items() if not k.startswith(skip)}
    env |= {hostslots.ENV_DIR: str(slots), hostslots.ENV_SHARED: str(slots.parent / "shared")}
    # the installed plugin is switched off, as where orch is not installed; conftest.py holds no tests
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:orch_hostslots",
        "-p",
        "no:cacheprovider",
        "conftest.py",
    ]
    pipe = subprocess.PIPE
    run = subprocess.Popen(cmd, cwd=brand, env=env, stdout=pipe, stderr=pipe, text=True)
    try:
        line = run.stderr.readline()
        assert "waiting for 1 worker of the test budget (2 on this computer)" in line
        assert run.poll() is None
        p.kill()
        p.wait()
        out, err = run.communicate(timeout=60)
        assert run.returncode == 5, out + err  # no tests in that file; it went on once a place was free
    finally:
        for x in (p, run):
            x.kill()
            x.wait()


# ---------------------------------------------------------------- the pytest plugin


def _config(n: int, dist: str = "load", worker: bool = False, **options):
    opt = types.SimpleNamespace(**{"numprocesses": n, "tx": ["popen"] * n, "dist": dist, **options})
    c = types.SimpleNamespace(option=opt)
    if worker:
        c.workerinput = {}
    return c


def test_plugin_caps_workers_takes_the_slot_and_gives_it_back(slots, monkeypatch, capsys):
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    monkeypatch.setattr(hostslots, "lower_priority", lambda step=10: None)
    hostslots.set_limit("workers", 3, slots)
    c = _config(8)
    pytest_hostslots.pytest_configure(c)
    try:
        assert c.option.numprocesses == 3 and c.option.tx == ["popen"] * 3
        assert [h["pid"] for h in hostslots.holders("tests", slots)] == [os.getpid()]
        assert "capped to 3" in capsys.readouterr().err
    finally:
        pytest_hostslots.pytest_unconfigure(c)
    assert hostslots.holders("tests", slots) == []


@pytest.mark.parametrize("cfg,places", [(_config(1), 1), (_config(0, dist="no"), 1), (_config(2), 2)])
def test_plugin_takes_one_place_per_worker(slots, monkeypatch, cfg, places):
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    lowered = []
    monkeypatch.setattr(hostslots, "lower_priority", lambda step=10: lowered.append(step))
    hostslots.set_limit("workers", 4, slots)
    pytest_hostslots.pytest_configure(cfg)
    try:
        assert [h["workers"] for h in hostslots.holders("tests", slots)] == [places]
        assert bool(lowered) == (places > 1)
    finally:
        pytest_hostslots.pytest_unconfigure(cfg)
    assert hostslots.holders("tests", slots) == []


@pytest.mark.parametrize(
    "cfg,env,why",
    [
        (_config(4, worker=True), {}, "an xdist worker"),
        (_config(4, collectonly=True), {}, "runs no tests"),
        (_config(1, dist="no", help=True), {}, "runs no tests"),
        (_config(4), {"RUNNER_ENVIRONMENT": "github-hosted"}, "GitHub's own machine"),
        (_config(4), {"ORCH_HOST_SLOTS": "off"}, "slots are off"),
    ],
)
def test_plugin_leaves_these_runs_alone(slots, monkeypatch, cfg, env, why):
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert pytest_hostslots.skip_reason(cfg) == why
    pytest_hostslots.pytest_configure(cfg)
    assert hostslots.holders("tests", slots) == []


def test_plugin_never_fails_a_run(monkeypatch, capsys):
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    monkeypatch.delenv(hostslots.ENV_OFF, raising=False)

    def broken():
        raise PermissionError("no folder")

    monkeypatch.setattr(hostslots, "folder", broken)
    pytest_hostslots.pytest_configure(_config(4))
    assert "host test slot not used" in capsys.readouterr().err


def test_the_entry_point_is_registered():
    text = (Path(SRC).parent / "pyproject.toml").read_text(encoding="utf-8")
    assert 'orch_hostslots = "orch.pytest_hostslots"' in text


def test_a_planted_link_is_never_followed(slots, tmp_path):
    target = tmp_path / "victim.txt"
    target.write_text("keep me\n")
    (slots / "tests.0.lock").symlink_to(target)
    with pytest.raises(OSError):
        hostslots._open(slots / "tests.0.lock")
    assert target.read_text() == "keep me\n"
    assert hostslots.holders("tests", slots) == []


def test_after_the_longest_wait_a_run_goes_on_without_a_slot(slots, monkeypatch):
    p = _holder(slots, tag="hung run")
    monkeypatch.setattr(hostslots, "MAX_WAIT_S", 0.2)
    said = []
    try:
        s = hostslots.acquire("tests", "me", d=slots, poll=0.05, say=said.append)
        assert s is not None and s.index is None
        assert "going on without one" in said[-1]
    finally:
        p.kill()
        p.wait()


def test_a_planted_file_at_one_index_does_not_block_the_slot(slots, tmp_path):
    (slots / "tests.0.lock").symlink_to(tmp_path / "elsewhere")
    with hostslots.acquire("tests", "me", wait=False, d=slots) as s:
        assert s is not None and s.index == 1


def test_an_unreadable_process_list_never_waits(slots, monkeypatch):
    p = _holder(slots)
    monkeypatch.setattr(hostslots, "_table", lambda: {})
    said = []
    try:
        s = hostslots.acquire("tests", "me", d=slots, say=said.append, timeout=5)
        assert s is not None and s.index is None and "process list" in said[0]
    finally:
        p.kill()
        p.wait()


def test_a_waiter_whose_place_was_removed_takes_a_new_one(slots, monkeypatch):
    p = _holder(slots)
    real = hostslots._waiters
    calls = []

    def waiters(kind, d):
        calls.append(1)
        if len(calls) == 2:
            for f in d.glob(f"{kind}.wait.*"):
                f.unlink()  # someone removed our file
        return real(kind, d)

    monkeypatch.setattr(hostslots, "_waiters", waiters)
    try:
        assert hostslots.acquire("tests", "me", d=slots, poll=0.02, timeout=0.3) is None
        assert len(calls) >= 3 and not list(slots.glob("tests.wait.*"))  # back in line, then gone at the end
    finally:
        p.kill()
        p.wait()


def test_hold_gives_up_its_place_when_the_caller_goes(slots):
    p = _holder(slots)
    env = {**os.environ, hostslots.ENV_DIR: str(slots), "PYTHONPATH": SRC}
    cmd = [sys.executable, "-m", "orch.hostslots", "hold", "tests", "ct"]
    pipe = subprocess.PIPE
    h = subprocess.Popen(cmd, stdin=pipe, stdout=pipe, stderr=subprocess.DEVNULL, env=env)
    try:
        for _ in range(100):
            if hostslots.status(slots)["waiting"]["tests"]:
                break
            time.sleep(0.05)
        assert hostslots.status(slots)["waiting"]["tests"] == [h.pid]
        h.stdin.close()  # the click-through runner died
        assert h.wait(timeout=10) == 0
        assert hostslots.status(slots)["waiting"]["tests"] == []
    finally:
        h.kill()
        p.kill()
        p.wait()
