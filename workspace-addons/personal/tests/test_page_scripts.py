"""The page tests of this add-on (*.test.js next to this file) run with its Python tests (ORCH-6577)."""

from pathlib import Path

import pytest
from _orch_test_guard import page_tests, run_page_test


@pytest.mark.parametrize("file", page_tests(Path(__file__).parent), ids=lambda p: p.name)
def test_page_script(file):
    run_page_test(file)
