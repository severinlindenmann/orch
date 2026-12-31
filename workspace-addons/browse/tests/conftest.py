import contextlib
import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


def browser_ready() -> bool:
    """The pinned headless browser is downloaded (CI: playwright install; here: PLAYWRIGHT_BROWSERS_PATH)."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            return Path(p.chromium.executable_path).exists() or _shell_exists()
    except Exception:  # noqa: BLE001
        return False


def _shell_exists() -> bool:
    base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    return bool(base) and any(Path(base).glob("chromium_headless_shell-*"))


WID = "0123456789abcdef0123456789abcdef"


def lock(root: Path, home: Path) -> None:
    """The workspace is in locked mode (ORCH-4538): the walled per-ticket browser answers everywhere. The switch is
    written as a person's `orch browse locked on` leaves it; test_locked.py turns it on and off for real."""
    (root / ".orch" / ".local-id").write_text(WID + "\n", encoding="utf-8")
    folder = home / "browse" / WID
    folder.mkdir(parents=True, mode=0o700)
    (folder / "locked.json").write_text('{"locked": true}', encoding="utf-8")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (root / ".orch" / "tickets" / "t_abc123.json").write_text(
        json.dumps({"id": "t_abc123", "key": "DM1-12"}), encoding="utf-8"
    )
    monkeypatch.setenv("ORCH_ROOT", str(root))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    lock(root, Path(os.environ["ORCH_HOME"]))
    for k in ("ORCH_RUN", "ORCH_AGENT", "ORCH_TICKET"):
        monkeypatch.delenv(k, raising=False)
    # Another test may have left the core importable. The guard only points it at the faked home when it was
    # loaded before the test, so a test that loads it first would be refused: do the same here.
    try:
        from orch import addons
    except ImportError:
        pass
    else:
        monkeypatch.setattr(addons, "real_home", lambda: Path(os.environ["HOME"]))
    return root


@pytest.fixture(autouse=True)
def _no_second_download(monkeypatch):
    """On Linux `setup` also downloads the full Chromium when the computer has none (test_real_browser.py checks it):
    the older setup tests look at the first download only."""
    from orch_browse import cli

    monkeypatch.setattr(cli, "_real_missing", lambda: False)


def close_broker(ws, tid: str = "t_abc123") -> None:
    """Close the ticket's broker and wait until it has ended: `close` answers before the broker is gone, and the
    session's leftover check fails the run when that was the worker's last test (develop runs 49335953363,
    49519511460; ORCH-4138, ORCH-4218)."""
    from orch_browse import cli, paths

    st = paths.read_state(paths.run_dir(ws, tid))
    pid = st.get("pid") if st.get("state") == "ready" else None  # an ended broker's pid may be reused
    cli.main(["close", "--ticket", tid])
    _wait_gone(pid)


def _alive(pid: int) -> bool:
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:  # our own child (a CLI start): reap it
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_gone(pid, wait_s: float = 30) -> None:
    """Wait for the broker to end, else kill it. POSIX only, like the leftover check."""
    if not isinstance(pid, int) or pid <= 0 or sys.platform == "win32":
        return
    end = time.monotonic() + wait_s
    while _alive(pid) and time.monotonic() < end:
        time.sleep(0.1)
    if _alive(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        _alive(pid)


@pytest.fixture(autouse=True)
def _machine_not_asked(monkeypatch):
    """`setup` and the setup check start the computer's browser where Linux blocks its sandbox (GitHub's Ubuntu, not a
    Mac), and only when the core is loaded, which another test may have done: no test depends on that (ORCH-6820)."""
    from orch_browse import cli

    real = cli._blocked
    monkeypatch.setattr(cli, "_blocked", lambda: None)
    return real


@pytest.fixture
def asks_the_machine(_machine_not_asked, monkeypatch):
    """The real question again, for a test that fakes the computer's answer itself."""
    from orch_browse import cli

    monkeypatch.setattr(cli, "_blocked", _machine_not_asked)


CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"


@pytest.fixture
def core(monkeypatch):
    """The add-on runs inside orch's own python, so the core is importable; this folder's tests run without it, so
    it is put on the path for the tests that ask for it and taken off again."""
    monkeypatch.delitem(sys.modules, "orch", raising=False)  # a fixture before this one may keep it out
    before = set(sys.modules)
    monkeypatch.syspath_prepend(str(CORE))
    from orch import addons

    monkeypatch.setattr(
        addons, "real_home", lambda: Path(os.environ["HOME"])
    )  # as isolated_orch_home, too early here
    yield
    for name in set(sys.modules) - before:
        if name == "orch" or name.startswith("orch."):
            del sys.modules[name]
