"""ORCH-3343: `orch … | head -1` ends quietly when the reader leaves, with no 'BrokenPipeError' on stderr."""

import os
import subprocess
import sys

import pytest


def _run_into_closed_pipe(args: list[str], tmp_path) -> subprocess.CompletedProcess:
    r, w = os.pipe()
    os.close(r)  # the reader has already left: every write orch makes meets a broken pipe
    try:
        env = {**os.environ, "ORCH_HOME": str(tmp_path / "home"), "ORCH_HOME_STRICT": "1"}
        return subprocess.run(
            [sys.executable, "-m", "orch", *args],
            stdout=w,
            stderr=subprocess.PIPE,
            text=True,
            cwd=tmp_path,
            env=env,
            timeout=60,
        )
    finally:
        os.close(w)


@pytest.mark.skipif(os.name == "nt", reason="a closed pipe is EINVAL on Windows; the POSIX case is the bug")
@pytest.mark.parametrize("args", [["--version"], ["--help"]])
def test_output_into_a_closed_pipe_ends_quietly(tmp_path, args):
    (tmp_path / "home").mkdir()
    p = _run_into_closed_pipe(args, tmp_path)
    assert "BrokenPipeError" not in p.stderr and "Traceback" not in p.stderr, p.stderr
    assert p.returncode == 0


def test_a_broken_pipe_inside_a_command_is_not_a_crash(monkeypatch):
    from orch import cli

    def broken(argv, watchdog):
        raise BrokenPipeError

    quiet = []
    monkeypatch.setattr(cli, "_main", broken)
    monkeypatch.setattr(cli, "_quiet_stdout", lambda: quiet.append(1))
    assert cli.main(["ticket", "list"]) == 0
    assert quiet
