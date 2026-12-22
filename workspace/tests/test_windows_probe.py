"""A probe for the job windows-tests (ORCH-4807): fails only on Windows. Removed again before the merge."""

import os


def test_fails_only_on_windows():
    assert os.name != "nt"


def test_passes_everywhere():
    assert True
