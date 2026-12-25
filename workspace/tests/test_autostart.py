"""ORCH-4460: orch start --install-service, npm folders in the home, and the plain lines from the Viki setup.

systemctl and loginctl are stand-ins on PATH that log every call: no test touches a real service manager."""

import json
import os
import sys

import pytest

from orch import adapters, addons, autostart, cli_status, launchenv

posix = pytest.mark.skipif(os.name == "nt", reason="shell script stand-ins; systemd is Linux only")


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def linux(proj, run, tmp_path, monkeypatch):
    """A Linux account with systemd (stand-ins) and a workspace; `linger` / `start-fails` files steer it."""
    home, tools = tmp_path / "home", tmp_path / "tools"
    home.mkdir()
    log = tmp_path / "calls.txt"
    _script(
        tools / "systemctl",
        f'echo "systemctl $*" >> "{log}"\n'
        f'case "$*" in *show-environment*) [ -e "{tmp_path}/no-manager" ] && exit 1; echo "HOME=$HOME";;\n'
        f'"--user restart "*) [ -e "{tmp_path}/start-fails" ] && echo "Job failed." >&2 && exit 1;; esac\n'
        "exit 0\n",
    )
    _script(
        tools / "loginctl",
        f'echo "loginctl $*" >> "{log}"\n'
        f'case "$1" in show-user) [ -e "{tmp_path}/linger" ] && echo Linger=yes || echo Linger=no;;\n'
        f'enable-linger) [ -e "{tmp_path}/may-linger" ] && touch "{tmp_path}/linger" || exit 1;; esac\n',
    )
    orch = _script(tools / "orch", "exit 0\n")
    assert run("init", "--yes")[0] == 0
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setattr(autostart, "is_linux", lambda: True)
    monkeypatch.setattr(addons, "orch_bin", lambda: str(orch))
    monkeypatch.setattr(launchenv, "user_home", lambda: home)
    return tmp_path


def _calls(tmp_path):
    return (tmp_path / "calls.txt").read_text(encoding="utf-8").splitlines()


@posix
def test_install_writes_enables_and_starts_the_unit(linux, proj):
    (linux / "may-linger").touch()
    npm = _script(linux / "home" / ".local" / "npm" / "bin" / "zz", "exit 0\n").parent
    res = autostart.install(proj)
    unit = autostart.unit_path(proj)
    text = unit.read_text(encoding="utf-8")
    assert f"WorkingDirectory={proj.resolve()}\n" in text
    assert f'ExecStart="{linux}/tools/orch" start --no-open\n' in text
    assert f'ExecStop="{linux}/tools/orch" stop\n' in text
    path = next(x for x in text.splitlines() if x.startswith('Environment="PATH='))
    assert str(npm) in path and str(linux / "tools") in path  # an npm helper is found by the service
    assert res["admin_line"] is None and "by itself after a restart" in autostart.said(res)[0]
    did = [c for c in _calls(linux) if "show" not in c]
    assert did == [
        "systemctl --user daemon-reload",
        f"systemctl --user enable {unit.name}",
        f"systemctl --user restart {unit.name}",  # also for a service that is on already: the new PATH
        "loginctl enable-linger",
    ]
    assert autostart.installed(proj) and cli_status.restart_hint({}, "linux", proj) is None


@posix
def test_a_refused_linger_gives_the_one_line_for_an_admin(linux, proj):
    res = autostart.install(proj)
    assert res["admin_line"].startswith("sudo loginctl enable-linger ")
    assert res["admin_line"] in autostart.said(res)[1]


@posix
def test_a_service_that_does_not_start_is_taken_out_again(linux, proj):
    (linux / "start-fails").touch()
    with pytest.raises(autostart.Refused, match="did not start.*Job failed"):
        autostart.install(proj)
    assert not autostart.unit_path(proj).exists()


@posix
def test_a_failed_second_install_keeps_the_service_that_worked(linux, proj, monkeypatch):
    autostart.install(proj)
    unit = autostart.unit_path(proj)
    before = unit.read_text(encoding="utf-8")
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}{os.pathsep}{linux / 'home'}")
    (linux / "start-fails").touch()
    with pytest.raises(autostart.Refused, match="the service you had before was put back"):
        autostart.install(proj)
    assert unit.read_text(encoding="utf-8") == before
    assert not any("disable" in c for c in _calls(linux))


@posix
def test_no_service_manager_is_refused_before_anything_is_written(linux, proj):
    (linux / "no-manager").touch()
    with pytest.raises(autostart.Refused, match="not through su or sudo"):
        autostart.install(proj)
    assert not (linux / "home" / ".config").exists()


@posix
def test_start_and_stop_with_the_flags(linux, proj, run):
    code, out, err = run("start", "--no-open", "--install-service")
    assert code == 0 and "Installed as a service of your account." in out, (out, err)
    assert "After a restart of this server" not in out
    unit = autostart.unit_path(proj)
    assert unit.is_file()
    code, out, err = run("stop", "--remove-service")
    assert code == 0 and "Service removed" in out and not unit.exists(), (out, err)
    assert f"systemctl --user disable {unit.name}" in _calls(linux)
    code, out, _ = run("stop", "--remove-service")
    assert code == 0 and "There was no service" in out
    code, out, err = run("start", "--no-open", "--install-service", "--json")
    assert code == 0 and json.loads(out)["service"]["unit"] == unit.name, err


@posix
def test_uninstall_takes_the_service_out(linux, proj, run):
    autostart.install(proj)
    unit = autostart.unit_path(proj)
    code, out, err = run("uninstall")
    assert code == 0 and not unit.exists() and "after a restart" in out, (out, err)


def test_other_systems_are_refused_plainly(proj, run, monkeypatch):
    assert run("init", "--yes")[0] == 0
    monkeypatch.setattr(autostart, "is_linux", lambda: False)
    code, _, err = run("start", "--no-open", "--install-service")
    assert code == 2 and "on Linux only" in err and "Nothing was changed" in err


@posix
def test_folder_names_cannot_change_the_unit(tmp_path):
    root = tmp_path / '50% "Büro" $HOME'
    text = autostart.render(root, "/opt/a $b/orch", "/usr/bin")
    assert f'WorkingDirectory={tmp_path}/50%% "Büro" $HOME\n' in text
    assert 'ExecStart="/opt/a $$b/orch" start --no-open\n' in text
    with pytest.raises(autostart.Refused):
        autostart.render(tmp_path / "a\nExecStart=x", "/orch", "/usr/bin")


@posix
@pytest.mark.parametrize("where", [".local/npm", ".npm-packages", "tools/mine"])
def test_find_binary_looks_in_the_npm_folders_of_the_home(tmp_path, monkeypatch, where):
    exe = _script(tmp_path / where / "bin" / "zz-npm-helper", "exit 0\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for name in ("NPM_CONFIG_PREFIX", "npm_config_prefix"):
        monkeypatch.delenv(name, raising=False)
    if where == "tools/mine":  # only npm's own setting names it
        assert adapters.find_binary("zz-npm-helper") is None
        (tmp_path / ".npmrc").write_text("fund=false\nprefix = ${HOME}/tools/mine\n", encoding="utf-8")
    assert adapters.find_binary("zz-npm-helper") == str(exe)
    monkeypatch.setattr(launchenv, "user_home", lambda: tmp_path)
    assert str(exe.parent) in launchenv.own_dirs("/opt/orch/bin/orch")  # every background add-on too


def test_the_permission_choice_says_that_the_helper_has_no_network(proj, run, monkeypatch):
    assert run("init", "--yes")[0] == 0
    assert run("config", "set", "workspace.agent", "codex")[0] == 0
    code, out, err = run("config", "set", "workspace.permissions", "auto")
    assert code == 0 and "has no network at this permission level" in out and "printer" in out, err
    code, out, _ = run("config", "set", "workspace.permissions", "full", "--by", "human:t")
    assert "no network" not in out


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX line")
def test_the_orch_root_note_names_the_untouched_workspace_and_the_way_there(proj, run, monkeypatch):
    from orch import cli

    main, other = proj / "main", proj / "other"
    for p in (main, other):
        (p / ".orch" / "tickets").mkdir(parents=True)
    monkeypatch.chdir(other)
    monkeypatch.setenv("ORCH_ROOT", str(main))
    monkeypatch.setattr(cli, "_noted", False)
    _, _, err = run("ticket", "list")
    assert f"The workspace in {other.resolve()} was not read or changed" in err
    assert "env -u ORCH_ROOT orch" in err
