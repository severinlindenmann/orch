"""ORCH-2482: the installer needs tmux on a Mac and on Linux (a helper's live terminal runs in it). It
installs it with the package manager that is there (Homebrew, apt, dnf), else it stops with one line
that says how.

The tmux part of install.sh runs alone here, with a PATH that holds only stand-in programs: nothing real is
installed, and the machine's own tmux and Homebrew are never seen (ORCH_INSTALL_LOOK)."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")


def _part() -> str:
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert text.count("# tmux-begin") == 1 and text.count("# tmux-end") == 1
    part = text.split("# tmux-begin", 1)[1].split("# tmux-end", 1)[0]
    return "set -eu\n" + part.split("\n", 1)[1] + 'echo "went on"\n'


def _prog(folder: Path, name: str, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / name
    exe.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)


def _run(tmp_path, *, uid="501", system="Linux", progs=(), tmux=False, look=None, works=True, sudo_ok=True):
    """Run the tmux part. progs: the package managers on PATH. A stand-in that 'installs' puts a tmux into
    the folder it would really land in (PATH for apt and dnf, the extra folder for Homebrew)."""
    bin_ = tmp_path / "bin"
    calls = tmp_path / "calls.txt"
    calls.write_text("")
    _prog(bin_, "id", f"echo {uid}")
    _prog(bin_, "uname", f"echo {system}")
    if tmux:
        _prog(bin_, "tmux", "exit 0")
    made = f"printf '#!/bin/sh\\n' > '{bin_}/tmux'; /bin/chmod +x '{bin_}/tmux'" if works else "exit 1"
    for name in progs:
        if name == "sudo":
            run = 'if [ "$1" = -n ]; then exit ' + ("0" if sudo_ok else "1") + '; fi; "$@"'
            _prog(bin_, "sudo", f'echo "sudo $*" >> "{calls}"\n{run}')
        elif name == "brew-elsewhere":  # Homebrew that PATH does not lead to (a short PATH)
            _prog(tmp_path / "brewbin", "brew", f'echo "brew $*" >> "{calls}"\n{made}')
        else:
            _prog(bin_, name, f'echo "{name} $*" >> "{calls}"\n{made}')
    env = {"PATH": str(bin_), "HOME": str(tmp_path), "ORCH_INSTALL_LOOK": look or str(tmp_path / "brewbin")}
    r = subprocess.run(["/bin/sh", "-c", _part()], capture_output=True, text=True, env=env, timeout=30)
    return r, calls.read_text().splitlines()


def test_tmux_already_there_installs_nothing(tmp_path):
    r, calls = _run(tmp_path, tmux=True, progs=("brew", "apt-get", "sudo"))
    assert r.returncode == 0 and r.stdout == "went on\n" and calls == []


def test_tmux_in_the_homebrew_folder_counts_with_a_short_path(tmp_path):
    _prog(tmp_path / "brewbin", "tmux", "exit 0")
    r, calls = _run(tmp_path, system="Darwin", progs=("brew-elsewhere",))
    assert r.returncode == 0 and r.stdout == "went on\n" and calls == []


def test_a_mac_with_homebrew_installs_tmux(tmp_path):
    r, calls = _run(tmp_path, system="Darwin", progs=("brew",))
    assert r.returncode == 0, r.stderr
    assert calls == ["brew install tmux"]
    assert "Installing tmux" in r.stdout and r.stdout.endswith("went on\n")


def test_homebrew_is_found_when_path_does_not_lead_to_it(tmp_path):
    r, calls = _run(tmp_path, system="Darwin", progs=("brew-elsewhere",))
    assert r.returncode == 0, r.stderr
    assert calls == ["brew install tmux"]


def test_linux_as_root_installs_with_apt(tmp_path):
    r, calls = _run(tmp_path, uid="0", progs=("apt-get",))
    assert r.returncode == 0, r.stderr
    assert calls == ["apt-get install -y tmux"]


def test_linux_with_sudo_that_needs_no_password_installs_with_apt(tmp_path):
    r, calls = _run(tmp_path, progs=("apt-get", "sudo"))
    assert r.returncode == 0, r.stderr
    assert "apt-get install -y tmux" in calls and "sudo apt-get install -y tmux" in calls


def test_linux_with_dnf(tmp_path):
    r, calls = _run(tmp_path, uid="0", progs=("dnf",))
    assert r.returncode == 0, r.stderr
    assert calls == ["dnf install -y tmux"]


def _one_line(r) -> str:
    assert r.returncode == 1 and "went on" not in r.stdout
    lines = r.stderr.strip().splitlines()
    assert len(lines) == 1, r.stderr  # one plain line
    assert lines[0].startswith("orch needs tmux") and lines[0].endswith("Then run this installer again.")
    return lines[0]


def test_no_admin_rights_stops_with_one_line_and_never_asks_for_a_password(tmp_path):
    """No person at a terminal (stderr is not one) and sudo wants a password: nothing is tried with sudo."""
    r, calls = _run(tmp_path, progs=("apt-get", "sudo"), sudo_ok=False)
    assert "sudo apt-get install tmux" in _one_line(r)
    assert set(calls) == {"sudo -n true"}  # only the question "does sudo need a password", no install


def test_no_package_manager_on_a_mac_names_homebrew(tmp_path):
    r, calls = _run(tmp_path, system="Darwin")
    line = _one_line(r)
    assert "https://brew.sh" in line and "brew install tmux" in line and calls == []


def test_no_package_manager_on_linux_stops(tmp_path):
    r, calls = _run(tmp_path)
    assert "your package manager" in _one_line(r) and calls == []


def test_an_install_that_fails_stops_with_the_line(tmp_path):
    r, calls = _run(tmp_path, system="Darwin", progs=("brew",), works=False)
    assert "brew install tmux" in _one_line(r) and calls == ["brew install tmux"]


def test_homebrew_is_never_run_as_root(tmp_path):
    r, calls = _run(tmp_path, uid="0", system="Darwin", progs=("brew",))
    assert "https://brew.sh" in _one_line(r) and calls == []


def test_the_tmux_step_comes_after_the_checks_and_before_orch_is_installed():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert text.index("ORCH_INSTALL_KIND must be") < text.index("# tmux-begin")
    assert text.index("# tmux-end") < text.index("uv tool install --reinstall")
    assert "tmux" not in (ROOT / "install.ps1").read_text(encoding="utf-8")  # Windows stays as it is
