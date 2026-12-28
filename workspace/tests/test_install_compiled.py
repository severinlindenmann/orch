"""ORCH-6518: orch's Python files are compiled while they are installed. Left to the first start, a fresh
Windows PC compiled them while the new dashboard built its first view, and its answers waited."""

import subprocess
from pathlib import Path

import pytest

from orch import addons, winfinish

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("script", ["install.sh", "install.ps1"])
def test_every_install_line_compiles(script):
    text = (ROOT / script).read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if ln.strip().startswith("uv tool install --reinstall")]
    assert lines and all("--compile-bytecode" in ln for ln in lines)


@pytest.mark.parametrize("asked, got", [(None, "1"), ("0", "0")], ids=["orch asks", "the person said no"])
def test_orch_own_reinstalls_compile(monkeypatch, asked, got):
    """An add-on added or orch updated brings new files: they are compiled too."""
    monkeypatch.delenv("UV_COMPILE_BYTECODE", raising=False)
    if asked is not None:
        monkeypatch.setenv("UV_COMPILE_BYTECODE", asked)
    seen = []

    def run(cmd, **kw):
        seen.append(kw["env"]["UV_COMPILE_BYTECODE"])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(addons, "_which_uv", lambda: "uv")
    monkeypatch.setattr(subprocess, "run", run)
    addons._REAL_RUN_UV(["tool", "install", "x"])
    assert seen == [got]


def test_the_windows_finisher_compiles_too():
    assert 'env.setdefault("UV_COMPILE_BYTECODE", "1")' in winfinish.FINISHER
