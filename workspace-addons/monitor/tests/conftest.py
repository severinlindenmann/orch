import sys
from pathlib import Path

import pytest

# The add-on runs inside orch's own Python: core is importable in this standalone test env.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workspace" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# No test may touch the real ~/.orch-tool: autouse private HOME/ORCH_HOME + a session guard (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# orch.adapters is imported now, so isolated_orch_home hides the computer's real agent tools from the first test on
# (ORCH-5572)
import orch.adapters  # noqa: F401
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)  # the real ~/.orch-tool, services jobs and programs a test left running (ORCH-4072)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A fresh workspace with one ticket; returns (root, ticket)."""
    import os

    from orch import adapters, addons, cli, winfinish

    monkeypatch.setattr(  # never the real agent tools of this computer
        adapters, "detect", lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}]
    )
    home = Path(os.environ["HOME"])  # the guard's private home: ORCH_HOME is under it
    monkeypatch.setattr(addons, "real_home", lambda: home)
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.chdir(root)
    assert cli.main(["init", "--yes"]) == 0
    from orch import tickets

    t = tickets.list_all(root)
    if not t:
        assert cli.main(["ticket", "new", "Bake the bread"]) == 0
        t = tickets.list_all(root)
    return root, t[0]


@pytest.fixture(autouse=True)
def no_real_tools(monkeypatch):
    """Never the real simctl, uv or npm from a test: their prune commands and lists are faked."""
    from orch_monitor import catalogue

    monkeypatch.setattr(catalogue, "_unavailable_sims", list)

    def refuse(*a, **k):
        raise OSError("no real tool in tests")

    monkeypatch.setattr(catalogue, "_cmd_run", refuse)


@pytest.fixture(autouse=True)
def no_real_loop(request, monkeypatch):
    """No test starts a real Monitor loop by accident (ORCH-4072: 53 loops of temp workspaces ran for hours and
    drove the load to 500). A start is refused unless the test is marked `real_loop`; then every process it
    started is ended with its whole group when the test ends, whatever the test did."""
    import os
    import signal
    import subprocess

    import orch.procs

    real = orch.procs.service_start
    if request.node.get_closest_marker("real_loop"):
        monkeypatch.setenv("ORCH_MONITOR_TEST_LOOP", "1")  # loop.TEST_LOOP_ENV: a test folder's loop may run
    started: list = []

    def tracked(root, argv, **kw):
        if not request.node.get_closest_marker("real_loop"):
            raise orch.procs.NotStarted("no real Monitor loop in tests (mark the test real_loop)")
        p = real(root, argv, **kw)
        started.append(p)
        return p

    monkeypatch.setattr(orch.procs, "service_start", tracked)
    yield started
    for p in started:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM) if os.name != "nt" else p.terminate()
                p.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
                p.wait(5)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_loop: the test may start a real Monitor loop (ended when it ends)")
