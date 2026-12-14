"""ORCH-4072: the session guard finds and stops programs a test left running."""

import os
import subprocess
import sys
import time

import proc_guard
import pytest

# the guard looks with POSIX ps and is a no-op on Windows (leftovers() returns [] there)
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX ps; the guard is off on Windows")
ROWS = [
    (500, 1, 500, "python -m orch_monitor --dir /private/tmp/pytest-of-me/pytest-41/test_a0/ws run"),
    (501, 1, 501, "python -m orch_monitor --dir /private/tmp/pytest-of-me/pytest-412/test_a0/ws run"),
    (502, 1, 502, "python -m orch_monitor --dir /Users/me/workspace-orch run"),
]


def test_a_program_naming_the_session_temp_folder_is_found_and_no_other_session():
    found = proc_guard.leftovers(["/private/tmp/pytest-of-me/pytest-41"], rows=ROWS)
    assert [pid for pid, _, _ in found] == [500]


def test_a_root_that_is_not_a_pytest_temp_folder_names_nothing():
    rows = [(502, 1, 502, "python -m orch_monitor --dir /Users/me/workspace-orch run")]
    assert proc_guard.leftovers(["/Users/me"], rows=rows) == []  # --basetemp=~ stops nothing


def test_children_of_the_test_process_are_found_but_never_its_parents():
    me, dad = os.getpid(), os.getppid()
    rows = [
        (dad, 1, dad, "shell"),
        (me, dad, me, "pytest"),
        (700, me, 700, "sleep 600"),
        (701, 700, 700, "grandchild"),
        (702, me, 702, "python -m multiprocessing.resource_tracker"),
    ]
    found = proc_guard.leftovers([], parent=me, rows=rows)
    assert sorted(pid for pid, _, _ in found) == [700, 701]


def test_sweep_stops_a_real_leftover_program_with_its_group(tmp_path):
    marker = tmp_path / "pytest-999"  # named like a pytest temp folder
    marker.mkdir()
    p = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)", str(marker)], start_new_session=True
    )
    try:
        time.sleep(0.3)
        left = proc_guard.sweep([marker])
        assert any(line.startswith(f"{p.pid} ") for line in left)
        assert p.wait(10) is not None
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(5)
