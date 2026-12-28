"""ORCH-6427: the record's size is counted by listing and lstat; no file is opened."""

import os

import pytest

from orch import record


def _detail(root):
    folder = root / ".orch" / "record" / "detail" / "r_one"
    folder.mkdir(parents=True)
    (folder / "a.json").write_bytes(b"x" * 100)
    (folder / "b.json").write_bytes(b"x" * 11)
    return folder


def test_sizes_are_counted_without_opening_a_file(tmp_path, monkeypatch):
    _detail(tmp_path)
    (tmp_path / ".orch" / "record" / "meta.json").write_bytes(b"x" * 7)
    monkeypatch.setattr(record, "_open", lambda *a, **kw: pytest.fail("a file was opened"))
    got = record.record_sizes(tmp_path)
    assert got.status == "ok" and got.value == {"record": 118, "detail": 111}


def test_no_record_yet_is_zero(tmp_path):
    (tmp_path / ".orch").mkdir()
    assert record.record_sizes(tmp_path).value == {"record": 0, "detail": 0}


@pytest.mark.skipif(os.name != "posix", reason="links and pipes")
@pytest.mark.parametrize("plant", ["symlink", "hardlink", "fifo"])
def test_what_orch_never_writes_still_counts_as_changed_outside(tmp_path, plant):
    folder = _detail(tmp_path)
    if plant == "symlink":
        os.symlink(folder / "a.json", folder / "c.json")
    elif plant == "hardlink":
        os.link(folder / "a.json", folder / "c.json")
    else:
        os.mkfifo(folder / "c.json")
    assert record.record_sizes(tmp_path).status != "ok"
