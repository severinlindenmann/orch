"""ORCH-6239: a failed download of uv stops install.sh with that reason, not later as "uv: not found"."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")


def _run(tmp_path, curl: str):
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    part = text.split("# uv-begin", 1)[1].split("# uv-end", 1)[0].split("\n", 1)[1]
    fake = tmp_path / "curl"
    fake.write_text(f"#!/bin/sh\n{curl}\n", encoding="utf-8")
    fake.chmod(0o755)
    return subprocess.run(
        ["sh", "-c", f"set -eu\n{part}\necho went-on"],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    "curl",
    ["echo 'curl: (6) Could not resolve host' >&2; exit 6", "echo 'exit 3'"],
    ids=["download fails", "uv's own installer fails"],
)
def test_a_uv_setup_that_fails_stops_and_says_so(tmp_path, curl):
    r = _run(tmp_path, curl)
    assert r.returncode == 1 and "stopped while setting up uv" in r.stderr
    assert "went-on" not in r.stdout


def test_a_downloaded_uv_installer_is_run(tmp_path):
    r = _run(tmp_path, "echo 'echo uv-set-up'")
    assert r.returncode == 0 and r.stdout.split() == ["uv-set-up", "went-on"]
