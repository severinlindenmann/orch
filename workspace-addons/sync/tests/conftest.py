import sys
from pathlib import Path

import pytest

from orch_sync import repo, service

# No test may touch the real ~/.orch-tool: autouse private HOME/ORCH_HOME + a session guard (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

REAL_ENSURE_RUNNING = service.ensure_running  # tests of the auto-start put it back


def _proof_home(root):
    """The private home next to the test workspace. Recorded as orch's own folder like the real guarded_home
    does: on Windows rights are written only inside a recorded home (no-op elsewhere, ORCH-3869)."""
    from orch import winacl

    home = Path(root).parent / "proof-home"
    home.mkdir(parents=True, exist_ok=True)
    winacl.allow_home(home)
    return home


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    from orch import addons
    from orch import home as orch_home

    # The suite runs as a TEST install (the same core check the guarded home uses): local bare remotes are
    # allowed there, inspected before every push/fetch. Tests of a normal install use `normal_install`.
    monkeypatch.setattr(orch_home, "install_kind", lambda: "test")
    # Turning sync on records it (and signs this machine's own person fields) in the guarded orch home: the
    # tests' workspaces live in the temp folder, so a private home next to them, never a real one.
    monkeypatch.setattr(orch_home, "guarded_home", _proof_home)
    monkeypatch.setattr(addons, "real_home", lambda: home)
    monkeypatch.setattr(addons, "discover", dict)
    for key, value in [
        ("HOME", home),
        ("ORCH_HOME", home / "toolhome"),  # under the faked real home = trusted (ORCH_HOME_STRICT is on)
        ("XDG_CONFIG_HOME", home / "xdg"),
        ("GIT_CONFIG_GLOBAL", home / "gitconfig"),
    ]:
        monkeypatch.setenv(key, str(value))
    monkeypatch.delenv("ORCH_SYNC_REMOTE_PREVIEW", raising=False)
    monkeypatch.setattr(service, "ensure_running", lambda root: None)  # a set never starts a real loop here
    from orch_sync import visibility

    # the visibility probe never reaches the network in a test (test_visibility drives its seams itself)
    monkeypatch.setattr(visibility, "_anonymous_read", lambda address: False)
    monkeypatch.setattr(visibility, "_github_api", lambda parts: None)


@pytest.fixture
def normal_install(monkeypatch):
    """A real (normal) install: sync accepts only https and ssh remotes."""
    from orch import home as orch_home

    monkeypatch.setattr(orch_home, "install_kind", lambda: "normal")


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "workspace"
    (root / ".orch").mkdir(parents=True)
    return root


@pytest.fixture
def ready(root):
    repo.ensure(root)
    repo.git(root, "config", "user.name", "Test")
    repo.git(root, "config", "user.email", "test@example.invalid")
    repo.git(root, "commit", "--allow-empty", "-m", "base")
    return root


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)
