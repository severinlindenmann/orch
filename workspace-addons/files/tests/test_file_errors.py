"""A full disk goes on to the program's start file (the core's sentence); a taken port is one plain line (ORCH-5423)."""

import errno
import json
import socket
import sqlite3

import pytest

from orch_files import cli


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])  # a used up quota is a full disk too
def test_a_full_disk_goes_on_to_the_start_file(tmp_path, monkeypatch, code):
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise OSError(code, "No space left on device", "x.json")

    monkeypatch.setattr(cli, "_search", full)
    with pytest.raises(OSError, match="No space left"):
        cli.main(["--dir", str(tmp_path), "search", "note"])


def test_a_taken_port_is_named_with_the_way_out(tmp_path, capsys):
    (tmp_path / ".orch").mkdir()
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        assert cli.main(["--dir", str(tmp_path), "serve", "--port", str(port)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"Port {port} is in use") and "orch files open" in err and "Errno" not in err


def test_a_search_list_that_cannot_be_written_is_one_plain_line(tmp_path, capsys, monkeypatch):
    """SQLite says a full disk in an error of its own, not a file error: it ended in a traceback."""
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(cli.index, "connect", full)
    assert cli.main(["--dir", str(tmp_path), "index"]) == 2
    err = capsys.readouterr().err
    assert "the disk is probably full" in err and "then try again" in err and "I/O" not in err
    assert cli.main(["--dir", str(tmp_path), "index", "--json"]) == 2
    assert "probably full" in json.loads(capsys.readouterr().out)["error"]


def test_a_full_search_list_goes_on_to_the_start_file_as_a_full_disk(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()

    def full(*a, **k):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(cli.index, "connect", full)
    with pytest.raises(OSError) as raised:
        cli.main(["--dir", str(tmp_path), "index"])
    assert raised.value.errno == errno.ENOSPC


def test_another_search_list_error_still_goes_on(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()

    def broken(*a, **k):
        raise sqlite3.OperationalError("no such table: files")

    monkeypatch.setattr(cli.index, "connect", broken)
    with pytest.raises(sqlite3.OperationalError):
        cli.main(["--dir", str(tmp_path), "index"])
