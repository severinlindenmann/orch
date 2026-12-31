"""ORCH-4927: topics of relay.py live in files of their own (relay_<topic>.py); their old names on relay still
work, also when a test replaces one. relay_problems, relay_space and relay_view never were part of it."""

import ast
import re
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

from orch import relay

CORE = Path(relay.__file__).parent
PART = "\nfrom orch import relay  # noqa: E402"  # the last line of each part
TOPICS = sorted(p.stem for p in CORE.glob("relay_*.py") if PART in p.read_text(encoding="utf-8"))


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
    assert {"relay_inbox", "relay_send", "relay_pairing", "relay_files"} <= set(TOPICS)


@pytest.mark.parametrize("topic", TOPICS)
def test_every_moved_name_is_still_on_relay(topic):
    moved, module = _defined(topic), import_module(f"orch.{topic}")
    assert moved
    assert [n for n in moved if getattr(relay, n, None) is not getattr(module, n)] == []


@pytest.mark.parametrize("first", ["relay", *TOPICS])
def test_each_file_can_be_imported_first(first):
    code = f"import orch.{first}; from orch import relay; assert relay.inbox and relay.connect"
    subprocess.run([sys.executable, "-c", code], check=True)


def _replaced_in_tests() -> set[str]:
    """The names a test in the repo replaces on relay, by monkeypatch or mock."""
    repo = CORE.parents[2]
    files = [*(repo / "workspace" / "tests").rglob("*.py")]
    files += [p for d in (repo / "workspace-addons").glob("*/tests") for p in d.rglob("*.py")]
    one = re.compile(r"""\(\s*(?:\w+\.)?relay,\s*["'](\w+)["']|["']orch\.relay\.(\w+)["']""")
    return {a or b for p in files for a, b in one.findall(p.read_text(encoding="utf-8"))}


def test_a_name_replaced_on_relay_reaches_the_moved_code():
    """Moved code asks `relay.<name>` for what a test replaces: a plain <name> would find the original."""
    replaced = _replaced_in_tests()
    assert {"inbox", "send_text", "_api"} <= replaced  # the search works
    bad = []
    for topic in TOPICS:
        mine = replaced & set(_defined(topic))
        for n in ast.walk(ast.parse((CORE / f"{topic}.py").read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in mine:
                bad.append(f"{topic}.py:{n.lineno}: {n.func.id}")
    assert not bad, "write relay.<name> there:\n" + "\n".join(bad)
