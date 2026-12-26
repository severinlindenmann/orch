"""ORCH-4934: the start of a helper lives in runs_start.py; its old names on runs still work."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from orch import runs, runs_start


def _defined(module) -> list[str]:
    names = []
    for n in ast.parse(Path(module.__file__).read_text(encoding="utf-8")).body:
        if isinstance(n, ast.FunctionDef | ast.ClassDef):
            names.append(n.name)
        elif isinstance(n, ast.Assign):
            names += [t.id for t in n.targets if isinstance(t, ast.Name)]
        elif isinstance(n, ast.AnnAssign):
            names.append(n.target.id)
    return names


def test_every_moved_name_is_still_on_runs():
    moved = _defined(runs_start)
    assert {"plan", "start", "wrap", "_wrap", "wrap_live", "start_prepare", "fresh_prompt"} <= set(moved)
    assert [n for n in moved if getattr(runs, n, None) is not getattr(runs_start, n)] == []


@pytest.mark.parametrize("first", ["orch.runs", "orch.runs_start"])
def test_either_module_can_be_imported_first(first):
    code = f"import {first}; from orch import runs, runs_start; assert runs.start is runs_start.start"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_replacing_a_name_on_runs_reaches_the_moved_code(proj, new_ticket, monkeypatch):
    """Tests replace runs.plan: the start, now in another module, still asks runs for it."""

    class Asked(Exception):
        pass

    def plan(*a, **kw):
        raise Asked

    monkeypatch.setattr(runs, "plan", plan)
    with pytest.raises(Asked):
        runs.start(proj, new_ticket(), "agent:t", agent="claude", mode="oneshot")
