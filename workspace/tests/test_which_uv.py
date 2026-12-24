"""Discover installed uv without executing a binary or touching the user's tool home."""

import os
from pathlib import Path

import pytest

from orch import addons, cli_leave


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home with spaces ü"
    home.mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("UV_INSTALL_DIR", raising=False)
    monkeypatch.delenv("XDG_BIN_HOME", raising=False)
    monkeypatch.chdir(home)
    return home


def uv(folder):
    folder.mkdir(parents=True, exist_ok=True)
    binary = folder / ("uv.exe" if os.name == "nt" else "uv")
    binary.write_text("test placeholder; never executed\n")
    binary.chmod(0o755)
    return binary


@pytest.mark.parametrize("install_dir", [".local/bin", ".cargo/bin", "UV_INSTALL_DIR", "XDG_BIN_HOME"])
def test_user_install_is_found_from_home(home, monkeypatch, install_dir):
    folder = home / install_dir
    binary = uv(folder)
    if install_dir.isupper():
        monkeypatch.setenv(install_dir, str(folder))
    monkeypatch.setenv("PATH", str(folder))
    assert Path(addons._which_uv()) == binary
    monkeypatch.setattr(cli_leave, "_launcher_row", lambda: {})
    checked = []
    monkeypatch.setattr(cli_leave, "_uv_fails", lambda found: checked.append(found))
    row = next(r for r in cli_leave.install_checks(home) if r.get("name") == "uv")
    assert row["ok"]
    assert [Path(found) for found in checked] == [binary]


# ORCH-5637: the home folder is no project. From there every tool the person installed is "below the current
# folder", so a uv from winget, scoop, mise, nix, pip --user or ~/bin was skipped and orch said "uv is not installed".
OTHER_INSTALLS = [
    "AppData/Local/Microsoft/WinGet/Links",
    "scoop/shims",
    ".local/share/mise/shims",
    "Library/Python/3.13/bin",
    ".nix-profile/bin",
    "bin",
]


@pytest.mark.parametrize("install_dir", OTHER_INSTALLS)
def test_any_user_install_is_found_from_home(home, monkeypatch, install_dir):
    binary = uv(home / install_dir)
    monkeypatch.setenv("PATH", str(binary.parent))
    assert Path(addons._which_uv()) == binary
    # run_uv is what `orch update` and `orch addon add` call: it must start this uv, not refuse.
    ran = []
    monkeypatch.setattr(addons.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or _Ok())
    addons.run_uv(["--version"])
    assert [Path(cmd[0]) for cmd in ran] == [binary]


class _Ok:
    returncode = 0
    stdout = stderr = ""


def test_winget_link_to_its_package_is_found_from_home(home, monkeypatch):
    target = uv(home / "AppData/Local/Microsoft/WinGet/Packages/astral-sh.uv")
    links = home / "AppData/Local/Microsoft/WinGet/Links"
    links.mkdir(parents=True)
    try:
        (links / target.name).symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable on this account")
    monkeypatch.setenv("PATH", str(links))
    assert Path(addons._which_uv()) == links / target.name


def test_folder_above_home_is_no_project(home, tmp_path, monkeypatch):
    binary = uv(home / "scoop/shims")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(binary.parent))
    assert Path(addons._which_uv()) == binary


@pytest.mark.parametrize("install_dir", OTHER_INSTALLS)
def test_project_stays_closed_to_a_planted_uv(home, monkeypatch, install_dir):
    project = home / "project"
    planted = uv(project / install_dir)
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", str(planted.parent))
    assert addons._which_uv() is None


def test_project_binary_does_not_hide_later_install(home, monkeypatch):
    project = home / "project"
    planted = uv(project / "bin")
    installed = uv(home / ".local/bin")
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", os.pathsep.join([str(planted.parent), str(installed.parent)]))
    assert Path(addons._which_uv()) == installed
    monkeypatch.setenv("PATH", str(planted.parent))
    assert addons._which_uv() is None


@pytest.mark.parametrize("entry", ["", ".", "./bin", "bin"])
def test_relative_entries_are_skipped(home, monkeypatch, entry):
    uv(home)
    uv(home / "bin")
    monkeypatch.setenv("UV_INSTALL_DIR", ".")
    monkeypatch.setenv("XDG_BIN_HOME", "bin")
    monkeypatch.setenv("PATH", entry)
    assert addons._which_uv() is None


def test_missing_uv(home, monkeypatch):
    monkeypatch.setenv("PATH", str(home / "missing"))
    assert addons._which_uv() is None


def test_symlink_into_project_is_refused(home, monkeypatch):
    target = uv(home / "project/bin")
    folder = home / ".local/bin"
    folder.mkdir(parents=True)
    try:
        (folder / target.name).symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable on this account")
    monkeypatch.chdir(home / "project")
    monkeypatch.setenv("PATH", str(folder))
    assert addons._which_uv() is None


def test_external_path_and_user_install_work_from_project(home, tmp_path, monkeypatch):
    binary = uv(tmp_path / "system-bin")
    project = home / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", str(binary.parent))
    assert Path(addons._which_uv()) == binary
    installed = uv(home / ".local/bin")
    monkeypatch.setenv("PATH", str(installed.parent))
    assert Path(addons._which_uv()) == installed
