"""A full disk is handed on to the program's start file, which answers with the core's sentence (ORCH-5423)."""

import errno

import pytest

from orch_files import cli


def test_a_full_disk_goes_on_to_the_start_file(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device", "x.json")

    monkeypatch.setattr(cli, "_search", full)
    with pytest.raises(OSError, match="No space left"):
        cli.main(["--dir", str(tmp_path), "search", "note"])
