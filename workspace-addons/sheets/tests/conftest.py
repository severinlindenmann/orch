import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper), and the core (orch, orch_ui) is found by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "workspace" / "src"))
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import budget


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


@pytest.fixture
def ws(tmp_path):
    """A workspace with the travel budget of the approved draft in sheets/."""
    (tmp_path / ".orch").mkdir()
    budget.make(tmp_path / "sheets" / "travel-budget.xlsx")
    return tmp_path
