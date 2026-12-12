"""The clean catalogue: only known throwaway folders of finished runs, never anything else."""

import os
import time
from pathlib import Path

import pytest

from orch_monitor import catalogue


@pytest.fixture
def tree(tmp_path, monkeypatch):
    home = Path(os.environ["HOME"])  # the guard's private home
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(catalogue, "_tmp", lambda: tmp)
    monkeypatch.setattr(catalogue, "_user", lambda: "me")
    # no running program works in these folders; not the runner's own lsof (missing on slim Linux = unknown = in use)
    monkeypatch.setattr(catalogue, "process_dirs", list)
    test = home / ".orch-test"
    test.mkdir(exist_ok=True)
    return home, test, tmp


def _old(p: Path, hours: float):
    t = time.time() - hours * 3600
    for d, dirs, files in os.walk(p):
        for n in files + dirs:
            os.utime(os.path.join(d, n), (t, t), follow_symlinks=False)
    os.utime(p, (t, t))


def _mk(p: Path, hours: float, files: int = 2) -> Path:
    p.mkdir(parents=True)
    for i in range(files):
        (p / f"f{i}.txt").write_text("x" * 1000)
    _old(p, hours)
    return p


def test_only_matching_old_folders_can_go(tree):
    _, test, _ = tree
    _mk(test / "e2e-old", 5)
    _mk(test / "e2e-young", 1)  # younger than 4 h
    _mk(test / "orch-check-1", 10)
    _mk(test / "pr123", 30)
    _mk(test / "pr124", 2)  # pr* needs a day
    _mk(test / "demo-home", 500)  # not a known throwaway name: never
    (test / "loose-file").write_text("x")
    found = sorted(Path(c.path).name for c in catalogue.find("test-homes", cwds=[]))
    assert found == ["e2e-old", "orch-check-1", "pr123"]


def test_links_are_never_followed_or_removed(tree, tmp_path):
    _, test, _ = tree
    outside = _mk(tmp_path / "precious", 100)
    try:
        os.symlink(outside, test / "e2e-link")
    except OSError:  # Windows without the right to make links
        pytest.skip("this account can not make symbolic links")
    assert catalogue.find("test-homes", cwds=[]) == []
    res = catalogue.clean("test-homes", [catalogue.Candidate(str(test / "e2e-link"), 0, 100, None)])
    assert not res[0]["ok"] and (outside / "f0.txt").exists()


def test_a_path_outside_the_root_or_with_another_name_is_refused(tree, tmp_path):
    _, test, _ = tree
    other = _mk(tmp_path / "e2e-elsewhere", 100)
    named = _mk(test / "keep-me", 100)
    res = catalogue.clean(
        "test-homes", [catalogue.Candidate(str(other), 0, 100, None), catalogue.Candidate(str(named), 0, 100, None)]
    )
    assert [r["ok"] for r in res] == [False, False]
    assert other.exists() and named.exists()


def test_a_folder_that_changed_since_it_was_found_stays(tree):
    _, test, _ = tree
    _mk(test / "e2e-a", 5)
    cands = catalogue.find("test-homes", cwds=[])
    (test / "e2e-a" / "new.txt").write_text("fresh")  # changes the folder's mtime
    res = catalogue.clean("test-homes", cands)
    assert not res[0]["ok"] and res[0]["why"] == "changed since it was found"


def test_clean_removes_read_only_pytest_leftovers(tree):
    _, _, tmp = tree
    base = tmp / "pytest-of-me"
    d = _mk(base / "pytest-12", 2)
    g = d / "garbage-x"
    g.mkdir()
    (g / "f").write_text("x")
    os.chmod(g, 0o500)  # pytest's garbage-* folders end up read-only
    _old(d, 2)
    cands = catalogue.find("pytest-temp", cwds=[])
    assert [Path(c.path).name for c in cands] == ["pytest-12"]
    res = catalogue.clean("pytest-temp", cands)
    assert res[0]["ok"] and not d.exists()


def test_in_use_folder_is_skipped(tree, monkeypatch):
    _, test, _ = tree
    p = _mk(test / "e2e-busy", 5)
    assert catalogue.find("test-homes", cwds=[str(p / "sub")]) == []


def test_command_entries_run_one_fixed_prune(tree, monkeypatch):
    calls = []

    class R:
        returncode = 0
        stdout = ""

    monkeypatch.setattr(catalogue, "_tool", lambda e: "/bin/uv")
    monkeypatch.setattr(catalogue, "_cmd_run", lambda a, **k: calls.append(a) or R())
    res = catalogue.clean("uv-cache", [catalogue.Candidate("uv-cache", 0, 0)])
    assert res[0]["ok"] and calls[0] == ["/bin/uv", "cache", "prune"]
    assert all(c[:3] == ["/bin/uv", "cache", "prune"] for c in calls)


def test_measure_only_entries_can_not_be_cleaned(tree):
    res = catalogue.clean("orch-folders", [])
    assert not res[0]["ok"]
    assert "orch-folders" not in catalogue.ENTRIES and "helper-worktrees" not in catalogue.ENTRIES


def test_measure_counts_what_can_go(tree):
    _, test, _ = tree
    _mk(test / "e2e-1", 5, files=3)
    m = catalogue.measure("test-homes")
    assert m["count"] == 1 and catalogue.find("test-homes", cwds=[])[0].size_bytes == 3000


@pytest.mark.skipif(os.name == "nt", reason="Windows gives no folder list and refuses to remove open folders")
def test_an_unknown_folder_list_cleans_nothing(tree, monkeypatch):
    """lsof missing or too slow (None): every folder counts as in use, never as free."""
    _, test, _ = tree
    p = _mk(test / "e2e-old", 5)
    assert catalogue.find("test-homes", cwds=None) == []
    cands = catalogue.find("test-homes", cwds=[])
    assert [Path(c.path).name for c in cands] == ["e2e-old"]
    monkeypatch.setattr(catalogue, "process_dirs", lambda: None)
    res = catalogue.clean("test-homes", cands)
    assert not res[0]["ok"] and res[0]["why"] == "in use by a running program" and p.exists()
