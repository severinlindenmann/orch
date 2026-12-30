import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper), and the core (orch) is found by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "workspace" / "src"))
sys.path.insert(0, str(HERE.parent / "src"))


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """`on` leaves a note in the home folder; never in the real one."""
    d = tmp_path / "home"
    d.mkdir()
    monkeypatch.setattr(Path, "home", lambda: d)
    (tmp_path / "machine").mkdir()
    monkeypatch.setenv("ORCH_MACHINE_DIR", str(tmp_path / "machine"))  # never the real /var/tmp
    return d


@pytest.fixture(autouse=True)
def stored_keys(monkeypatch):
    """The core refuses a test the real key store; the scanner gets an empty one of its own."""
    from orch import hider, phone_results

    needles: dict = {}
    monkeypatch.setattr(phone_results, "value_hider", lambda root: hider.Hider(dict(needles)))
    return needles
