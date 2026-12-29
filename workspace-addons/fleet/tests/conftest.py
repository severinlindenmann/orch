import os
import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper), and the core (orch) is found by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "workspace" / "src"))
CONTRACTS = HERE.parents[2] / "contracts"
SAMPLE = HERE.parent / "src" / "orch_fleet" / "samples" / "fleet.yaml"


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    """Every test gets its own fleet folder; nothing under /var/lib is ever touched."""
    d = tmp_path / "fleet-state"
    monkeypatch.setenv("ORCH_FLEET_STATE_DIR", str(d))
    old = os.umask(0o022)
    yield d
    os.umask(old)


@pytest.fixture
def sample_text():
    return SAMPLE.read_text(encoding="utf-8")
