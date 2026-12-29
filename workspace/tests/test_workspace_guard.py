"""The test session never writes into the workspace it was started from (17 Nov: a helper's test run put
'T', 'Do the thing' and 'Export' into the real ticket list: the helper's ORCH_ROOT reached the tests)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import workspace_guard

HERE = Path(__file__).resolve().parent


def _outer(tmp_path: Path) -> Path:
    ws = tmp_path / "realws"
    (ws / ".orch" / "tickets").mkdir(parents=True)
    return ws


def _inner(outer: Path, probe: str = "workspace_probe.py", **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "ORCH_TEST_"))}
    env.update(
        ORCH_ROOT=str(outer), ORCH_RUN="r_helper", ORCH_TICKET="t_helper", ORCH_AGENT="claude", **extra
    )
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(HERE / probe)],
        env=env, cwd=HERE.parent, capture_output=True, text=True, timeout=120,
    )  # fmt: skip


def test_a_helpers_orch_root_never_reaches_the_tests(tmp_path):
    outer = _outer(tmp_path)
    r = _inner(outer)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "3 passed" in r.stdout
    assert list((outer / ".orch" / "tickets").iterdir()) == []  # nothing landed in the helper's workspace


def test_a_test_that_walks_into_the_outer_workspace_fails(tmp_path):
    outer = _outer(tmp_path)
    r = _inner(outer, PROBE_WALK_IN="1", PROBE_OUTER=str(outer))
    assert r.returncode != 0, r.stdout
    assert "the workspace this test run was started from" in r.stdout
    assert list((outer / ".orch" / "tickets").iterdir()) == []


def test_outer_workspaces_are_orch_root_and_the_store_above_the_start_folder(tmp_path, monkeypatch):
    above = tmp_path / "above"
    (above / ".orch").mkdir(parents=True)
    deep = above / "repo" / "workspace"
    deep.mkdir(parents=True)
    env_ws = _outer(tmp_path)
    (tmp_path / "plain").mkdir()
    got = workspace_guard.outer_workspaces({"ORCH_ROOT": str(env_ws)}, deep)
    assert got == [env_ws.resolve(), above.resolve()]
    assert workspace_guard.outer_workspaces({"ORCH_ROOT": str(tmp_path / "plain")}, tmp_path / "plain") == []
    assert workspace_guard.outer_workspaces({}, tmp_path / "plain") == []


def test_the_helper_variables_are_gone_in_every_test():
    for k in ("ORCH_ROOT", "ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        assert k not in os.environ, k


@pytest.mark.parametrize("how", ["write", "mkdir", "rename", "env", "cwd", "swallowed"])
def test_a_write_into_the_outer_workspace_is_refused(tmp_path, how):
    """Every way in, past orch's own root lookup: the file itself, or a program sent there."""
    outer = _outer(tmp_path)
    r = _inner(outer, PROBE_WRITE=how, PROBE_OUTER=str(outer))
    assert r.returncode != 0, r.stdout
    assert workspace_guard.SAYS in r.stdout
    assert [p.name for p in (outer / ".orch").rglob("*")] == ["tickets"]


def test_an_add_ons_tests_never_reach_the_helpers_workspace(tmp_path):
    """ORCH-4788: the add-on trees share the guard. The dashboard's paste test made the real ORCH-4759."""
    outer, tree = _outer(tmp_path), tmp_path / "addon" / "tests"
    tree.mkdir(parents=True)
    addons = HERE.parents[1] / "workspace-addons"
    (tree / "conftest.py").write_text(
        f"import sys\nsys.path.insert(0, {str(addons)!r})\n"
        "from _orch_test_guard import isolated_orch_home  # noqa: F401\n",
        encoding="utf-8",
    )
    (tree / "test_paste.py").write_text(
        "import os, pathlib, subprocess, sys\n"
        "def test_paste(tmp_path):\n"
        "    (tmp_path / '.orch' / 'tickets').mkdir(parents=True)\n"
        "    new = [sys.executable, '-m', 'orch', 'ticket', 'new', 'Stray']\n"
        "    subprocess.run(new, cwd=tmp_path, check=True)\n"
        "    assert list((tmp_path / '.orch' / 'tickets').glob('t_*.json'))\n"
        "def test_write():\n"
        "    pathlib.Path(os.environ['PROBE_OUTER'], '.orch', 'tickets', 't_x.json').write_text('{}')\n",
        encoding="utf-8",
    )
    r = _inner(outer, str(tree), PROBE_OUTER=str(outer))
    assert "1 failed, 1 passed" in r.stdout, r.stdout + r.stderr
    assert workspace_guard.SAYS in r.stdout
    assert list((outer / ".orch" / "tickets").iterdir()) == []


def test_only_orch_itself_counts_as_orch_and_the_tests_own_folders_stay_free(tmp_path, monkeypatch):
    runs = workspace_guard._runs_orch
    assert runs(["orch", "ticket", "new"]) and runs(["/x/bin/orch"]) and runs("C:\\x\\orch.exe ticket list")
    assert (
        runs([sys.executable, "-m", "orch"])
        and runs(["python3", "-I", "-m", "orch"])
        and runs(["python", "/b/orch"])
    )
    assert not runs(["git", "-C", "/x/orch", "status"]) and not runs(["ls", "orch"]) and not runs([])
    outer = _outer(tmp_path)
    monkeypatch.setattr(workspace_guard, "outer", [outer])
    own = outer / ".orch" / "tmp"
    assert workspace_guard._inside(own / "x") and not workspace_guard._inside(tmp_path / "x")
    monkeypatch.setattr(workspace_guard.tempfile, "tempdir", str(own))  # TMPDIR in the workspace's own .orch/
    assert not workspace_guard._inside(own / "x") and workspace_guard._inside(outer / ".orch" / "tickets")
