"""ORCH-6577: every page test of an add-on (*.test.js, .mjs, .cjs) is run by a check. Personal's six ran nowhere, and two
of them were red without anybody noticing."""

from pathlib import Path

ADDONS = Path(__file__).resolve().parents[2] / "workspace-addons"
WORKFLOW = ADDONS.parent / ".github" / "workflows" / "addons.yml"
ENDS = (".test.js", ".test.mjs", ".test.cjs")


def not_run(addons: Path) -> list[str]:
    """The page tests no check runs. The dashboard's run by `node --test tests/*.test.js` (addons.yml); those of
    another add-on by its Python tests: through page_tests() of _orch_test_guard.py, or by name."""
    out = []
    for f in sorted(addons.glob("*/**/*.test.*")):
        where = f.relative_to(addons)
        if not f.name.endswith(ENDS) or {"node_modules", ".venv"} & set(where.parts):
            continue
        tests = addons / where.parts[0] / "tests"
        if where.parts[0] == "dashboard":
            runs = f.parent == tests and f.name.endswith(".test.js")
        else:
            texts = [p.read_text(encoding="utf-8") for p in tests.glob("test_*.py")]
            runs = f.parent == tests and any("page_tests(Path(__file__).parent)" in t or f'"{f.name}"' in t for t in texts)
        if not runs:
            out.append(where.as_posix())
    return out


def test_every_page_test_of_an_add_on_is_run():
    assert "node --test tests/*.test.js" in WORKFLOW.read_text(encoding="utf-8")
    assert not_run(ADDONS) == [], (
        "no check runs these: put the file right in the add-on's tests/ folder and add a test_page_scripts.py there "
        "(copy workspace-addons/personal/tests/test_page_scripts.py)"
    )


def test_a_page_test_nobody_runs_is_found(tmp_path):
    for name in ("dashboard/tests/a.test.js", "dashboard/tests/sub/b.test.js", "dashboard/tests/c.test.mjs",
                 "x/tests/d.test.js", "y/tests/e.test.js", "y/tests/sub/f.test.js", "z/tests/g.test.mjs", "z/tests/h.test.mjs"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    (tmp_path / "y/tests/test_page_scripts.py").write_text("page_tests(Path(__file__).parent)")
    (tmp_path / "z/tests/test_page.py").write_text('NAMES = ["g.test.mjs"]')
    assert not_run(tmp_path) == ["dashboard/tests/c.test.mjs", "dashboard/tests/sub/b.test.js", "x/tests/d.test.js",
                                 "y/tests/sub/f.test.js", "z/tests/h.test.mjs"]
