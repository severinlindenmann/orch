"""A full disk goes on to the program's start file (the core's sentence); a taken port is one plain line (ORCH-5423)."""

import errno
import socket

import pytest

from orch_insights import cli


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])  # a used up quota is a full disk too
def test_a_full_disk_goes_on_to_the_start_file(tmp_path, monkeypatch, code):
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise OSError(code, "No space left on device", "x.json")

    monkeypatch.setattr(cli, "_manage", full)
    with pytest.raises(OSError, match="No space left"):
        cli.main(["--dir", str(tmp_path), "status"])


def test_a_taken_port_is_named_with_the_way_out(tmp_path, capsys):
    (tmp_path / ".orch").mkdir()
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        assert cli.main(["--dir", str(tmp_path), "serve", "--port", str(port)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"Port {port} is in use") and "orch insights open" in err and "Errno" not in err
