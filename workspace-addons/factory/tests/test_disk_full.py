"""A full disk is handed on to the program's start file, which answers with the core's sentence (ORCH-5423)."""

import errno

import pytest

from orch_factory import cli


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])  # a used up quota is a full disk too
def test_a_full_disk_goes_on_to_the_start_file(tmp_path, monkeypatch, code):
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise OSError(code, "No space left on device", "x.json")

    monkeypatch.setattr(cli.commands, "listing", full)
    with pytest.raises(OSError, match="No space left"):
        cli.main(["--dir", str(tmp_path), "list"])
