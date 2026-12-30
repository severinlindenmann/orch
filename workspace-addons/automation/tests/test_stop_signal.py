"""`orch stop` ends the running Automation server, whichever of its threads the signal lands on (ORCH-6498)."""

import os

import pytest
from _orch_test_guard import assert_ends_on_a_side_stop


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_the_stop_signal_on_a_side_thread_ends_the_server(tmp_path):
    root = tmp_path / "Pilatus"
    (root / ".orch" / "tickets").mkdir(parents=True)
    assert_ends_on_a_side_stop("orch_automation", root, "--dir", str(root), "run")
