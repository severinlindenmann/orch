"""ORCH-2783: the installer offers to put ~/.local/bin on PATH where `ssh host orch ...` reads it too:
~/.profile and, for bash, the top of ~/.bashrc (above Ubuntu's early return). Runs the PATH part alone."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")
UBUNTU_RC = "# ~/.bashrc\ncase $- in\n    *i*) ;;\n      *) return;;\nesac\nalias ll='ls -l'\n"


def _run(home: Path, shell="/bin/bash", answer="yes", orig_path="/usr/bin:/bin"):
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    part = text.split("# path-begin", 1)[1].split("# path-end", 1)[0]
    script = f'set -eu\nBIN="$HOME/.local/bin"\nORIG_PATH="{orig_path}"\n{part}'
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "SHELL": shell}
    if answer is not None:
        env["ORCH_INSTALL_PATH"] = answer
    return subprocess.run(
        ["sh", "-c", script], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )


def test_bash_yes_is_found_by_ssh_command(tmp_path):
    (tmp_path / ".bashrc").write_text(UBUNTU_RC, encoding="utf-8")
    r = _run(tmp_path)
    assert r.returncode == 0 and "ssh commands" in r.stdout
    assert "# orch: PATH" in (tmp_path / ".profile").read_text(encoding="utf-8")
    # what sshd does for `ssh host cmd`: a non-interactive bash that reads ~/.bashrc
    (tmp_path / ".local/bin").mkdir(parents=True)
    exe = tmp_path / ".local/bin/orch"
    exe.write_text("#!/bin/sh\necho orch-ok\n", encoding="utf-8")
    exe.chmod(0o755)
    out = subprocess.run(
        ["bash", "-c", f". {tmp_path}/.bashrc; command -v orch"],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert out.stdout.strip() == str(exe)


def test_second_install_does_not_repeat_the_line(tmp_path):
    (tmp_path / ".bashrc").write_text(UBUNTU_RC, encoding="utf-8")
    _run(tmp_path)
    _run(tmp_path)
    assert (tmp_path / ".bashrc").read_text(encoding="utf-8").count("# orch: PATH") == 1
    assert (tmp_path / ".profile").read_text(encoding="utf-8").count("# orch: PATH") == 1


def test_no_answer_changes_nothing_and_names_the_ssh_case(tmp_path):
    r = _run(tmp_path, answer="no")
    assert not (tmp_path / ".profile").exists() and not (tmp_path / ".bashrc").exists()
    assert "Add this line to ~/.bashrc" in r.stdout and "ssh" in r.stdout and "return" in r.stdout


def test_no_terminal_and_no_answer_only_prints(tmp_path):
    r = _run(tmp_path, answer=None)
    assert not (tmp_path / ".profile").exists() and "ssh" in r.stdout


def test_already_on_path_says_nothing_about_files(tmp_path):
    r = _run(tmp_path, orig_path=f"/usr/bin:{tmp_path}/.local/bin")
    assert not (tmp_path / ".profile").exists() and "Add this line" not in r.stdout


def test_zsh_uses_zshenv(tmp_path):
    _run(tmp_path, shell="/bin/zsh")
    assert "# orch: PATH" in (tmp_path / ".zshenv").read_text(encoding="utf-8")
