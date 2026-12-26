"""ORCH-4927: the topics of tickets.py live in files of their own (tickets_<topic>.py); their old names on
tickets still work, also when a test replaces one."""

import ast
import re
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

from orch import tickets

CORE = Path(tickets.__file__).parent
TOPICS = sorted(p.stem for p in CORE.glob("tickets_*.py"))


def _defined(name: str) -> list[str]:
    names = []
    for n in ast.parse((CORE / f"{name}.py").read_text(encoding="utf-8")).body:
        if isinstance(n, ast.FunctionDef | ast.ClassDef):
            names.append(n.name)
        elif isinstance(n, ast.Assign):
            names += [t.id for t in n.targets if isinstance(t, ast.Name)]
        elif isinstance(n, ast.AnnAssign):
            names.append(n.target.id)
    return names


def test_the_topics_are_found():
    assert "tickets_steps" in TOPICS


@pytest.mark.parametrize("topic", TOPICS)
def test_every_moved_name_is_still_on_tickets(topic):
    moved, module = _defined(topic), import_module(f"orch.{topic}")
    assert moved
    assert [n for n in moved if getattr(tickets, n, None) is not getattr(module, n)] == []


@pytest.mark.parametrize("first", ["tickets", *TOPICS])
def test_each_file_can_be_imported_first(first):
    code = f"import orch.{first}; from orch import tickets; assert tickets.check_done and tickets.load"
    subprocess.run([sys.executable, "-c", code], check=True)


def _replaced_in_tests() -> set[str]:
    """The names a test in the repo replaces on tickets, by monkeypatch or mock."""
    repo = CORE.parents[2]
    files = [*(repo / "workspace" / "tests").rglob("*.py")]
    files += [p for d in (repo / "workspace-addons").glob("*/tests") for p in d.rglob("*.py")]
    one = re.compile(r"""\(\s*(?:\w+\.)?tickets,\s*["'](\w+)["']|["']orch\.tickets\.(\w+)["']""")
    return {a or b for p in files for a, b in one.findall(p.read_text(encoding="utf-8"))}


def test_a_name_replaced_on_tickets_reaches_the_moved_code():
    """Moved code asks `tickets.<name>` for what a test replaces: a plain <name> would find the original."""
    replaced = _replaced_in_tests()
    assert {"load", "ask", "attach"} <= replaced  # the search works
    bad = []
    for topic in TOPICS:
        mine = replaced & set(_defined(topic))
        for n in ast.walk(ast.parse((CORE / f"{topic}.py").read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in mine:
                bad.append(f"{topic}.py:{n.lineno}: {n.func.id}")
    assert not bad, "write tickets.<name> there:\n" + "\n".join(bad)
