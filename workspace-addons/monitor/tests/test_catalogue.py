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
    monkeypatch.setattr(catalogue, "_walked", {})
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


def _many(base: Path, folders: int, each: int) -> int:
    for i in range(folders):
        d = base / f"p{i}" / "lib"
        d.mkdir(parents=True)
        (d / "a.bin").write_bytes(b"x" * each)
    return folders * each


def test_a_big_cache_is_estimated_not_cut_off(tree, monkeypatch):
    """A 49.8 GB uv cache was shown as 0.32 GB, the part seen before the walk stopped: 'over 5 GB' never fired."""
    home, _, _ = tree
    real = _many(home / ".cache" / "uv" / "archive-v0", 300, 5000)
    monkeypatch.setattr(catalogue, "GB", 1000)  # sizes in kB here
    monkeypatch.setattr(catalogue, "SIZE_MAX_ENTRIES", 120)  # the walk can not see all of it
    assert 0.8 * real < catalogue.measure("uv-cache")["size_gb"] * 1000 < 1.2 * real


def test_big_helper_copies_are_estimated_too(tree, tmp_path, monkeypatch):
    from orch import worktrees

    real = _many(tmp_path / "copies", 300, 5000)
    monkeypatch.setattr(worktrees, "copies_dir", lambda root: tmp_path / "copies")
    monkeypatch.setattr(worktrees, "usage", lambda root, seconds: {"bytes": 9, "copies": 300, "partial": True})
    monkeypatch.setattr(catalogue, "GB", 1000)
    monkeypatch.setattr(catalogue, "SIZE_MAX_ENTRIES", 120)
    m = catalogue.measure("helper-worktrees", tmp_path)
    assert m["count"] == 300 and 0.8 * real < m["size_gb"] * 1000 < 1.2 * real


def test_the_next_looks_make_the_estimate_better(tree, monkeypatch):
    """Few packages hold most of a cache: one look can miss them, the looks together can not."""
    home, _, _ = tree
    base = home / ".cache" / "uv"
    real = _many(base / "archive-v0", 200, 10)
    for i in range(4):
        # still one file per folder: a walk cut inside a folder could else keep only part of it, at random
        (base / "archive-v0" / f"p{i}" / "lib" / "a.bin").write_bytes(b"x" * 50_000)
    real += 4 * (50_000 - 10)
    monkeypatch.setattr(catalogue, "SIZE_MAX_ENTRIES", 70)
    for _ in range(12):
        size = catalogue._size(base, remember=True)
        if len(catalogue._walked[str(base)]) == 200:
            break
    assert size == real  # every folder walked once: exact
    catalogue._size(base, remember=True)
    assert len(catalogue._walked[str(base)]) < 200  # then it starts again: folders change


def test_a_folder_seen_whole_is_exact(tree):
    home, _, _ = tree
    base = home / ".cache" / "uv"
    real = _many(base, 5, 1000)
    (base / "loose.bin").write_bytes(b"x" * 70)
    (base / "p0" / "loose.bin").write_bytes(b"x" * 7)
    assert catalogue._size(base) == real + 77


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


# ---- Xcode build data, Simulator systems, orch's own data (ORCH-5937)
PROJECT = "Shop-" + "abcdefghijklmnopqrstuvwxyzab"


def _derived(home):
    d = home / "Library" / "Developer" / "Xcode" / "DerivedData"
    _mk(d / PROJECT, 15 * 24)
    _mk(d / PROJECT.replace("Shop", "New"), 24)
    _mk(d / "ModuleCache.noindex", 400 * 24)  # shared by all projects: never
    return d


def test_only_old_project_folders_of_xcode_can_go(tree, monkeypatch):
    d = _derived(tree[0])
    monkeypatch.setattr(catalogue, "_xcode_runs", lambda: False)
    found = catalogue.find("xcode-build-data", cwds=[])
    assert [Path(c.path).name for c in found] == [PROJECT]
    assert [r["ok"] for r in catalogue.clean("xcode-build-data", found)] == [True]
    assert sorted(p.name for p in d.iterdir()) == ["ModuleCache.noindex", PROJECT.replace("Shop", "New")]


def test_build_data_stays_while_xcode_runs(tree, monkeypatch):
    d = _derived(tree[0])
    monkeypatch.setattr(catalogue, "_xcode_runs", lambda: False)
    found = catalogue.find("xcode-build-data", cwds=[])
    monkeypatch.setattr(catalogue, "_xcode_runs", lambda: True)
    assert catalogue.find("xcode-build-data", cwds=[]) == []
    assert catalogue.clean("xcode-build-data", found)[0]["why"] == "Xcode is running"  # started since it was found
    assert (d / PROJECT).is_dir()


def _simctl(monkeypatch, out, code=0):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return type("R", (), {"returncode": code, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(catalogue, "_tool", lambda entry: "/usr/bin/xcrun")
    monkeypatch.setattr(catalogue, "_cmd_run", run)
    return calls


def test_simulator_systems_are_what_simctl_itself_would_delete(monkeypatch):
    calls = _simctl(monkeypatch, "Would delete:\n  iOS 27.0 - E0C73395-41F9-437D-B6D9-5A89D9090B05\n")
    assert catalogue.measure("simulator-systems")["count"] == 1
    assert calls[0][1:] == ["simctl", "runtime", "delete", "--notUsedSinceDays", "14", "--dry-run"]
    calls.clear()
    assert catalogue.clean("simulator-systems", [])[0]["ok"]
    deletes = [c for c in calls if "--dry-run" not in c]
    assert [c[1:] for c in deletes] == [["simctl", "runtime", "delete", "--notUsedSinceDays", "14"]]


def test_an_xcode_without_that_command_has_nothing_to_clean(monkeypatch):
    _simctl(monkeypatch, "Unrecognized option E0C73395-41F9-437D-B6D9-5A89D9090B05", code=1)
    assert catalogue.find("simulator-systems") == []


def test_orch_data_is_cleaned_by_the_core(tmp_path):
    logs = tmp_path / ".orch" / "run" / "logs"
    logs.mkdir(parents=True)
    old = logs / "t_aaaaaa-r_11111111.log"
    old.write_text("x" * 1000)
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    assert catalogue.measure("orch-data", tmp_path)["count"] == 1
    found = catalogue.find("orch-data", tmp_path)
    assert len(found) == 1 and catalogue.clean("orch-data", found, tmp_path)[0]["ok"]
    assert not old.exists() and catalogue.find("orch-data", tmp_path) == []
