"""ORCH-5641: output that cannot be written because the disk is full (`orch ticket list --json > file`)
ends with the full-disk sentence and exit 2, not with exit 0 and an empty file. A closed pipe still ends
quietly."""

from __future__ import annotations

import errno
import io
import os
import subprocess
import sys

import pytest

from orch import cli

SENTENCE = (
    "Refused: The disk is full, so orch could not save this. Free some disk space (empty the trash, delete "
    "large files you no longer need), then try again.\n"
)


class _Stdout(io.StringIO):
    """A stdout whose write or flush fails with the given error, as a file on a full disk does."""

    def __init__(self, error: OSError, on: str):
        super().__init__()
        self.error, self.on = error, on

    def write(self, s):
        if self.on == "write":
            raise self.error
        return super().write(s)

    def flush(self):
        if self.on == "flush":
            raise self.error


def _full() -> OSError:
    return OSError(errno.ENOSPC, "No space left on device")


def _run(monkeypatch, capsys, error: OSError, on: str, *argv):
    monkeypatch.setattr(sys, "stdout", _Stdout(error, on))
    code = cli.main(list(argv))
    return code, capsys.readouterr().err


@pytest.mark.parametrize("on", ["write", "flush"])
@pytest.mark.parametrize("more", [["--json"], []])
def test_a_full_disk_behind_the_output_is_said(proj, new_ticket, monkeypatch, capsys, on, more):
    new_ticket("Here")
    code, err = _run(monkeypatch, capsys, _full(), on, "ticket", "list", *more)
    assert (code, err) == (2, SENTENCE)


def test_a_full_disk_met_only_at_the_last_flush_is_said(proj, monkeypatch, capsys):
    """Output that no command flushes itself (the help) meets the full disk when orch ends."""
    monkeypatch.setattr(sys, "stdout", _Stdout(_full(), "flush"))
    assert cli.main(["--help"]) == 2
    assert capsys.readouterr().err == SENTENCE


@pytest.mark.parametrize("on", ["write", "flush"])
def test_a_closed_pipe_still_ends_quietly(proj, new_ticket, monkeypatch, capsys, on):
    new_ticket("Here")
    code, err = _run(monkeypatch, capsys, BrokenPipeError(errno.EPIPE, "Broken pipe"), on, "ticket", "list")
    assert (code, err) == (0, "")


def test_a_closed_pipe_on_windows_is_a_reader_that_left(monkeypatch):
    """Windows shows a closed pipe as an invalid argument, not as a broken pipe; a full disk is neither."""
    closed = OSError(errno.EINVAL, "Invalid argument")
    left = {}
    for name in ("posix", "nt"):  # both set by name: this test runs on Windows too
        with monkeypatch.context() as m:
            m.setattr(os, "name", name)
            left[name] = cli._reader_left(closed), cli._reader_left(_full())
    assert left == {"posix": (False, False), "nt": (True, False)}


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full (Linux)")
def test_output_into_a_full_device(tmp_path):
    (tmp_path / "home").mkdir()
    env = {**os.environ, "ORCH_HOME": str(tmp_path / "home"), "ORCH_HOME_STRICT": "1"}
    subprocess.run(
        [sys.executable, "-m", "orch", "init"], cwd=tmp_path, env=env, capture_output=True, timeout=60
    )
    with open("/dev/full", "w") as full:
        p = subprocess.run(
            [sys.executable, "-m", "orch", "ticket", "list", "--json"],
            stdout=full,
            stderr=subprocess.PIPE,
            text=True,
            cwd=tmp_path,
            env=env,
            timeout=60,
        )
    assert (p.returncode, p.stderr) == (2, SENTENCE)


@pytest.mark.parametrize("code", [1, 3])
def test_a_full_disk_is_said_when_the_command_ends_with_another_code(monkeypatch, capsys, code):
    """A check that ends with exit 1 still loses its report on a full disk."""

    def command(argv, watchdog):
        print("problems found")
        return code

    monkeypatch.setattr(cli, "_main", command)
    assert _run(monkeypatch, capsys, _full(), "flush") == (2, SENTENCE)
