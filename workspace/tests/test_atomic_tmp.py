"""ORCH-3071: a failed replace (Windows: target open elsewhere) must not leave .tmp-*.json behind."""

import json
import os
import time

import pytest

from orch import needs, procs, services, stuck


def _tmps(d):
    return sorted(p.name for p in d.glob(".tmp-*"))


def _busy(*a, **k):
    raise PermissionError(5, "Access is denied")


def test_write_text_atomic_writes(tmp_path):
    procs.write_text_atomic(tmp_path / "a.json", '{"x": 1}')
    assert json.loads((tmp_path / "a.json").read_text()) == {"x": 1}
    assert _tmps(tmp_path) == []


def test_failed_replace_removes_temp_and_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "replace", _busy)
    with pytest.raises(PermissionError):
        procs.write_text_atomic(tmp_path / "a.json", "{}")
    assert _tmps(tmp_path) == []
    assert not (tmp_path / "a.json").exists()


def test_first_write_sweeps_old_temps_only(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "_swept", set())
    old, new = tmp_path / ".tmp-old.json", tmp_path / ".tmp-new.json"
    old.write_text("x")
    new.write_text("x")
    t = time.time() - 2 * 3600
    os.utime(old, (t, t))
    procs.write_text_atomic(tmp_path / "a.json", "{}")
    assert _tmps(tmp_path) == [".tmp-new.json"]


def test_sweep_tmp_missing_folder(tmp_path):
    assert procs.sweep_tmp(tmp_path / "nope") == 0


def test_best_effort_writers_leave_no_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "replace", _busy)
    monkeypatch.setattr(needs, "_cache_path", lambda root, name: tmp_path / "needs.json")
    monkeypatch.setattr(stuck, "_cache_path", lambda root: tmp_path / "stuck.json")
    needs._write_cache(tmp_path, "x", [{"a": 1}])
    stuck._write(tmp_path, {"pulls": {}})
    assert _tmps(tmp_path) == []


def test_services_save_raises_but_leaves_no_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "replace", _busy)
    monkeypatch.setattr(services, "running_path", lambda: tmp_path / "running.json")
    with pytest.raises(PermissionError):
        services._save([])
    assert _tmps(tmp_path) == []
