import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool: autouse private HOME/ORCH_HOME + a session guard (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

# The add-on runs inside orch's own Python: the page server asks the core whether the dashboard vouches (ORCH-4975).
CORE_SRC = str(Path(__file__).resolve().parents[3] / "workspace" / "src")
sys.path.insert(0, CORE_SRC)

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"

# Tests that plant a symbolic link, a FIFO or a read-only folder; Windows has no FIFOs and no POSIX modes, and a
# symbolic link needs an administrator or developer mode there (GitHub's Windows runner has it, a person's PC may not).
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX only (FIFOs, file modes, /bin/sh)")


def _can_link() -> bool:
    if os.name != "nt":
        return True
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        try:
            (Path(d) / "link").symlink_to(Path(d) / "target")
        except OSError:
            return False
    return True


needs_links = pytest.mark.skipif(not _can_link(), reason="this Windows user cannot make symbolic links")


def executable(path: Path, body: str) -> Path:
    """A fake program running `body` with this Python: a #! script on macOS/Linux; on Windows (no #! lines) the
    body as a .py next to a .cmd that starts it, the way core's Windows tests fake orch. Returns what to start."""
    if os.name != "nt":
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(0o755)
        return path
    script = path.with_name(path.name + ".py")
    script.write_text(body, encoding="utf-8")
    cmd = path.with_name(path.name + ".cmd")
    # %~dp0 = the .cmd's own folder, read from Windows: a folder name with an umlaut never passes cmd's code page;
    # text mode turns the \n into \r\n
    cmd.write_text(f'@"{sys.executable}" "%~dp0{script.name}" %*\n', encoding="utf-8")
    return cmd


def orch_argv() -> list[str]:
    """How a test itself starts the fake orch: on Windows its .py with this Python, never through the .cmd (cmd.exe
    cuts an argument at its first line break)."""
    b = os.environ["ORCH_BIN"]
    if os.name == "nt" and b.lower().endswith(".cmd"):
        return [sys.executable, b[: -len(".cmd")] + ".py"]
    return [b]


@pytest.fixture
def ws(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("ORCH_HOME", str(home / ".orch-tool"))
    root = tmp_path / "workspace"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    # a started `python -m orch_factory` finds the core like this test does (orch.runfiles, ORCH-4756)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in (CORE_SRC, os.environ.get("PYTHONPATH")) if p))
    script = executable(
        tmp_path / "orch", Path(__file__).with_name("fake_orch.py").read_text(encoding="utf-8")
    )
    monkeypatch.setenv("ORCH_BIN", str(script))
    return root


@pytest.fixture
def proposal():
    return (CONTRACTS / "examples/factory-proposal/valid-run.json").read_bytes()


@pytest.fixture
def run(ws):
    def invoke(*args, data=None, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "orch_factory", *args, "--json"],
            cwd=ws,
            input=data,
            capture_output=True,
            check=False,
            env=os.environ,
            timeout=30,
        )
        assert result.returncode == code, result.stderr.decode()
        value = json.loads(result.stdout)
        if code == 2:
            assert result.stderr.startswith(b"Refused: ") and value["error"] and value["code"]
        return value

    return invoke


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)
