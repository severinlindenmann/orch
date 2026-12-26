"""Lint: the core stays easy to change (ORCH-4927).

1. No other module uses a private name of orch.tickets (`tickets._x`, also through an alias such as
   `from orch import tickets as core`) or of a file its topics moved to (`tickets_steps.py` and so on).
   What others need has a public name, so it is plain what is safe to change.
2. A core file has at most LIMIT lines. The files that were larger when the rule came are listed in LARGER
   with a ceiling (their size then, plus room for the work that was open). A ceiling only ever goes down:
   whoever moves a topic out of a listed file lowers its number in the same pull request. A file that reaches
   its limit gets a topic moved into a file of its own, not a higher number."""

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CORE = REPO / "workspace" / "src" / "orch"
ROOTS = [REPO / "workspace" / "src", *sorted((REPO / "workspace-addons").glob("*/src"))]

LIMIT = 2500
ROOM = 1000  # a ceiling further above the file than this was forgotten when a topic moved out
LARGER = {
    "tickets.py": 2900,
    "relay.py": 9700,
    "worktrees.py": 5000,
    "addons.py": 5000,
    "releasekeeper.py": 4700,
    "chat_groups.py": 4400,
    "phone_view.py": 4200,
    "record.py": 3700,
    "cli.py": 3600,
    "runs_live.py": 3900,
    "review.py": 3000,
}


def _is_tickets(module: str | None, level: int = 0) -> bool:
    """orch.tickets or a part of it (`orch.tickets_x`), also as a relative import inside orch."""
    full = f"orch.{module}" if level and module else module or ""
    return full == "orch.tickets" or full.startswith(("orch.tickets.", "orch.tickets_"))


def private_uses(src: str) -> list[tuple[int, str]]:
    """(line, name) of each private orch.tickets name this source uses, whatever it calls the module."""
    tree = ast.parse(src)
    called = {"tickets"}
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            if _is_tickets(n.module, n.level):
                out += [(n.lineno, a.name) for a in n.names if a.name.startswith("_")]
            called |= {a.asname for a in n.names if a.name == "tickets" and a.asname}
            if n.module == "orch" or (n.level and not n.module):
                called |= {a.asname or a.name for a in n.names if a.name.startswith("tickets_")}
        elif isinstance(n, ast.Import):
            called |= {a.asname for a in n.names if a.name == "orch.tickets" and a.asname}
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr.startswith("_") and not n.attr.startswith("__"):
            v = n.value
            if (isinstance(v, ast.Name) and v.id in called) or (
                isinstance(v, ast.Attribute) and ast.unparse(v) == "orch.tickets"
            ):
                out.append((n.lineno, n.attr))
    return sorted(out)


def _is_part_of_tickets(path: Path) -> bool:
    return path.parent == CORE and (path.name == "tickets.py" or path.name.startswith("tickets_"))


def too_long(sizes: dict[str, int], larger: dict[str, int], limit: int = LIMIT) -> list[str]:
    return [
        f"{name}: {n} lines, at most {larger.get(name, limit)}"
        for name, n in sorted(sizes.items())
        if n > larger.get(name, limit)
    ]


def _sizes() -> dict[str, int]:
    return {
        p.relative_to(CORE).as_posix(): len(p.read_text(encoding="utf-8").splitlines())
        for p in CORE.rglob("*.py")
        if "templates" not in p.relative_to(CORE).parts
    }


def test_no_other_module_uses_a_private_name_of_tickets():
    files = [p for root in ROOTS for p in sorted(root.rglob("*.py")) if not _is_part_of_tickets(p)]
    assert len(files) > 200  # the roots were found
    bad = [
        f"{p.relative_to(REPO).as_posix()}:{line}: tickets.{name}"
        for p in files
        if "tickets" in (src := p.read_text(encoding="utf-8"))
        for line, name in private_uses(src)
    ]
    assert not bad, "give the name a public one in orch/tickets.py (no leading _):\n" + "\n".join(bad)


def test_the_lint_sees_every_way_to_reach_a_private_name():
    assert private_uses("from orch import tickets\ntickets._a()\ntickets.b()\n") == [(2, "_a")]
    assert private_uses("def f():\n    from orch import tickets as core\n    core._a()\n") == [(3, "_a")]
    assert private_uses("import orch.tickets\norch.tickets._a()\n") == [(2, "_a")]
    assert private_uses("import orch.tickets as t\nt._a()\n") == [(2, "_a")]
    assert private_uses("from .tickets import _a, b\n") == [(1, "_a")]
    assert private_uses("from orch.tickets.questions import _a\n") == [(1, "_a")]
    assert private_uses("from orch.tickets_questions import _a\n") == [(1, "_a")]
    assert private_uses("from orch import tickets_steps\ntickets_steps._a()\n") == [(2, "_a")]
    assert private_uses("from .other import _a\nself.tickets._a()\n") == []
    assert private_uses("# tickets._a\nother._a()\ntickets.__name__\n") == []


def test_no_core_file_is_over_its_size():
    sizes = _sizes()
    assert len(sizes) > 100  # the folder was found
    bad = too_long(sizes, LARGER)
    assert not bad, "move a topic into a file of its own (see this file's docstring):\n" + "\n".join(bad)


def test_the_ceilings_follow_the_files_down():
    sizes = _sizes()
    gone = [name for name in LARGER if name not in sizes]
    assert not gone, f"no such core file any more, take it off LARGER: {gone}"
    high = [f"{n}: {sizes[n]} lines, ceiling {c}" for n, c in LARGER.items() if c - sizes[n] > ROOM]
    assert not high, "a topic moved out: lower the ceiling in LARGER:\n" + "\n".join(high)


def test_a_file_over_the_size_is_named():
    assert too_long({"a.py": 2500, "b.py": 2501}, {}) == ["b.py: 2501 lines, at most 2500"]
    assert too_long({"a.py": 3000, "b.py": 3001}, {"a.py": 3000, "b.py": 3000}) == [
        "b.py: 3001 lines, at most 3000"
    ]
