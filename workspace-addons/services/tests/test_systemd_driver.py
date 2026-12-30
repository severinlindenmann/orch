"""The Linux driver through the real commands, against a fake `systemctl` on PATH (runs on any computer).

The fake keeps unit state in a JSON file and refuses a unit that has no file under ~/.config/systemd/user or was
not loaded with daemon-reload, like systemd does."""

import json
import os
import sys
from pathlib import Path

import pytest
from conftest import WID, jrun

from orch_services.drivers import Spec, systemd

FAKE = r"""#!{python}
import json, os, sys
from pathlib import Path
state_file = Path(os.environ["FAKE_SD_STATE"])
st = json.loads(state_file.read_text()) if state_file.exists() else {{"units": {{}}, "loaded": [], "calls": []}}
args = sys.argv[1:]
st["calls"].append(args)
def save():
    state_file.write_text(json.dumps(st))
if not args or args[0] != "--user":
    print("only --user", file=sys.stderr); save(); sys.exit(1)
verb, rest = args[1], args[2:]
units = Path(os.environ["HOME"]) / ".config/systemd/user"
if os.environ.get("FAKE_SD_NEEDS_RUNTIME") and not os.environ.get("XDG_RUNTIME_DIR"):
    print("Failed to connect to bus", file=sys.stderr); save(); sys.exit(1)
if os.environ.get("FAKE_SD_SHOW_FAILS") and verb == "show":
    print("Failed to connect to bus", file=sys.stderr); save(); sys.exit(1)
if os.environ.get("FAKE_SD_GONE"):
    print("Failed to connect to bus", file=sys.stderr); save(); sys.exit(1)
if verb == "show-environment":
    if os.environ.get("FAKE_SD_HOME"):
        print("HOME=" + os.environ["FAKE_SD_HOME"])
    save(); sys.exit(0)
if verb == "daemon-reload":
    st["loaded"] = sorted(p.name for p in units.glob("*.service")) if units.is_dir() else []
    save(); sys.exit(0)
unit = rest[0]
u = st["units"].setdefault(unit, {{"active": False, "enabled": False}})
if verb in ("start", "restart", "stop", "enable", "disable") and unit not in st["loaded"]:
    print(f"Unit {{unit}} not found.", file=sys.stderr); save(); sys.exit(5)
if verb in ("start", "restart"):
    u["active"] = True
elif verb == "stop":
    if os.environ.get("FAKE_SD_STOP_FAILS") == "1":
        print("Job for unit failed.", file=sys.stderr); save(); sys.exit(1)
    u["active"] = False
elif verb == "enable":
    u["enabled"] = True
elif verb == "disable":
    u["enabled"] = False
elif verb == "reset-failed":
    pass
elif verb == "show":
    if "--timestamp=utc" not in rest:
        print("unknown option", file=sys.stderr); save(); sys.exit(1)
    print("ActiveState=" + ("active" if u["active"] else "inactive"))
    print("MainPID=" + ("777" if u["active"] else "0"))
    print("ActiveEnterTimestamp=Tue 2026-11-17 16:19:15 UTC")
    print("InactiveEnterTimestamp=Tue 2026-11-17 15:00:00 UTC")
save()
"""

# loginctl: Linger kept in a file ("no" until enable-linger); FAKE_LG_REFUSE=1 makes enable-linger fail.
FAKE_LOGINCTL = r"""#!{python}
import os, sys
from pathlib import Path
f = Path(os.environ["FAKE_LG_STATE"])
args = sys.argv[1:]
with open(str(f) + ".calls", "a") as log:
    log.write(" ".join(args) + "\n")
if args[:1] == ["show-user"]:
    print(f.read_text().strip() if f.exists() else "no")
elif args == ["enable-linger"]:
    if os.environ.get("FAKE_LG_REFUSE") == "1":
        print("Could not enable linger: Access denied", file=sys.stderr); sys.exit(1)
    f.write_text("yes")
else:
    sys.exit(1)
"""


@pytest.fixture
def sd(tmp_path, monkeypatch, ws):
    from orch_services import drivers
    from orch_services.drivers.systemd import Systemd

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "systemctl"
    tool.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
    tool.chmod(0o755)
    lg = bin_dir / "loginctl"
    lg.write_text(FAKE_LOGINCTL.format(python=sys.executable), encoding="utf-8")
    lg.chmod(0o755)
    monkeypatch.setenv("FAKE_LG_STATE", str(tmp_path / "linger"))
    state = tmp_path / "sd-state.json"
    monkeypatch.setenv("FAKE_SD_STATE", str(state))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}")
    monkeypatch.setattr(drivers, "get", lambda: Systemd())

    def read():
        return json.loads(state.read_text(encoding="utf-8"))

    return read


@pytest.fixture
def scli(ws, sd, capsys):
    from orch_services.cli import main

    def run(*argv):
        code = main([*argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


def test_linux_start_stop_restart_and_auto(scli, sd, ws):
    unit = f"orch-svc-{WID}-web.service"
    path = Path.home() / ".config/systemd/user" / unit
    code, out = jrun(scli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")
    assert code == 0, out
    assert path.is_file() and "WorkingDirectory=" in path.read_text(encoding="utf-8")
    assert out["service"]["state"] == "stopped" and sd()["units"][unit]["enabled"] is False

    code, out = jrun(scli, "start", "web")
    assert code == 0 and out["service"]["state"] == "running"
    assert out["service"]["since"] == "2026-11-17T16:19:15Z" and out["service"]["pid"] == 777
    code, out = jrun(scli, "stop", "web")
    assert out["service"]["state"] == "stopped" and out["service"]["since"] == "2026-11-17T15:00:00Z"
    code, out = jrun(scli, "restart", "web")
    assert out["service"]["state"] == "running"
    code, out = jrun(scli, "auto", "web", "on")
    assert code == 0 and sd()["units"][unit]["enabled"] is True
    code, out = jrun(scli, "auto", "web", "off")
    assert code == 0 and sd()["units"][unit]["enabled"] is False

    code, out = jrun(scli, "remove", "web")
    assert code == 0 and not path.exists()
    assert all(c[0] == "--user" for c in sd()["calls"])  # never the system manager, never sudo


def test_linux_refuses_when_systemctl_is_missing(ws, monkeypatch, fake, capsys, tmp_path):
    from orch_services import drivers
    from orch_services.cli import main
    from orch_services.drivers.systemd import Systemd

    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(drivers, "get", lambda: Systemd())
    code = main(["add", "Web", "--id", "web", "--json", "--", "/bin/sh"])
    out = json.loads(capsys.readouterr().out)
    assert code == 2
    assert out["error"] == "This computer cannot keep services running for you: systemctl is missing."


def test_linux_add_keeps_services_running_after_logout(scli, sd, ws, tmp_path):
    """Owner 17 Nov (ORCH-328 q2): orch switches linger on by itself, for the person's own account, in one line."""
    linger = tmp_path / "linger"
    code, out = jrun(scli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")
    assert code == 0, out
    assert out["note"] == "Your services now keep running after you log out and start again after a restart."
    assert linger.read_text() == "yes"
    code, out = jrun(scli, "add", "Api", "--id", "api", "--", "python3", "-m", "http.server")
    assert code == 0 and "note" not in out  # already on: nothing said, nothing changed
    calls = (tmp_path / "linger.calls").read_text().splitlines()
    assert calls.count("enable-linger") == 1  # never another user's name, never sudo


def test_linux_add_still_works_when_keeping_running_is_refused(scli, sd, ws, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_LG_REFUSE", "1")
    code, out = jrun(scli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")
    assert code == 0, out
    assert out["service"]["id"] == "web"
    assert out["note"] == "This computer did not allow it: your services stop when you log out."
    code, text, _ = scli("list")
    assert code == 0 and "web" in text


def test_linux_remove_keeps_the_service_when_it_does_not_stop(scli, sd, ws, monkeypatch):
    # review ORCH-378: a failed stop was ignored; the unit file and the record went while the program kept running
    unit = f"orch-svc-{WID}-web.service"
    path = Path.home() / ".config/systemd/user" / unit
    assert jrun(scli, "add", "Web", "--id", "web", "--start", "--", "python3", "-m", "http.server")[0] == 0
    monkeypatch.setenv("FAKE_SD_STOP_FAILS", "1")
    code, out = jrun(scli, "remove", "web")
    assert code == 2 and "Could not stop it" in out["error"]
    assert path.is_file() and (ws / ".orch/addons/services/services/web.json").is_file()
    assert sd()["units"][unit]["active"] is True
    monkeypatch.delenv("FAKE_SD_STOP_FAILS")
    assert jrun(scli, "remove", "web")[0] == 0 and not path.exists()


def test_linux_refuses_in_plain_words_when_home_is_not_the_one_the_service_manager_reads(
    scli, sd, ws, monkeypatch
):
    # ORCH-371 bug 9: with HOME elsewhere the unit was written where systemd never looks: a raw systemd line came back
    from orch_services.drivers.systemd import HOME_ELSEWHERE

    monkeypatch.setenv("FAKE_SD_HOME", str(ws / "not-this-home"))
    code, out = jrun(scli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")
    assert code == 2 and out["error"] == HOME_ELSEWHERE
    assert not (Path.home() / ".config/systemd/user" / f"orch-svc-{WID}-web.service").exists()
    monkeypatch.setenv("FAKE_SD_HOME", str(Path.home()))  # the same home: works as before
    assert jrun(scli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")[0] == 0


def test_a_job_that_closes_its_own_programs_gets_a_stop_for_its_main_program_only(ws, tmp_path):
    """ORCH-4534: a stop that signals a browser's every process at once loses its newest logins."""
    spec = Spec(
        sid="b", name="B", workspace_id="w", argv=["/bin/x"], cwd=tmp_path, log=tmp_path / "l", auto=False
    )
    assert "KillMode" not in systemd.render(spec)
    spec.closes_itself = True
    text = systemd.render(spec)
    assert "\nKillMode=mixed\nTimeoutStopSec=45\n\n[Install]\n" in text


def test_closes_itself_is_kept_in_the_record(scli, ws):
    import json

    scli("add", "Browser", "--id", "browser", "--closes-itself", "--", "sleep", "9")
    scli("add", "Plain", "--id", "plain", "--", "sleep", "9")
    recs = ws / ".orch" / "addons" / "services" / "services"
    assert json.loads((recs / "browser.json").read_text())["closes_itself"] is True
    assert "closes_itself" not in json.loads((recs / "plain.json").read_text())


def test_linux_works_in_a_shell_without_the_runtime_folder_variable(scli, sd, ws, monkeypatch, tmp_path):
    """A card's terminal, cron or sudo -u has no XDG_RUNTIME_DIR: it is worked out from the user id."""
    from orch import userbus

    if not hasattr(os, "getuid"):
        pytest.skip("Linux only")
    (tmp_path / "run" / str(os.getuid())).mkdir(parents=True)
    monkeypatch.setattr(userbus, "RUN_USER", tmp_path / "run")
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("FAKE_SD_NEEDS_RUNTIME", "1")
    code, out = jrun(scli, "add", "Web", "--id", "web", "--start", "--", "python3", "-m", "http.server")
    assert code == 0 and out["service"]["state"] == "running", out


@pytest.mark.parametrize("broken", ["FAKE_SD_SHOW_FAILS", "FAKE_SD_GONE"])
def test_linux_does_not_say_stopped_when_the_service_manager_cannot_be_asked(
    scli, sd, ws, monkeypatch, broken
):
    from orch_services import view
    from orch_services.cli import _rows

    assert jrun(scli, "add", "Web", "--id", "web", "--start", "--", "python3", "-m", "http.server")[0] == 0
    monkeypatch.setenv(broken, "1")
    code, text, _ = scli("list")
    assert code == 0 and "(Unknown" in text and "Stopped" not in text
    item = view.build(ws, _rows(ws))["blocks"][0]["groups"][0]["items"][0]
    assert item["state"] == {"label": "Unknown", "tone": "neutral"}
    assert "action" not in item and item["panel"]["buttons"] == []  # no button could reach it
    assert item["panel"]["facts"][0]["value"] == "Unknown"


@pytest.mark.parametrize("hangs", ["show-environment", "show"])
def test_linux_a_hung_service_manager_is_unknown_not_stopped(scli, sd, ws, monkeypatch, hangs):
    from orch_services import drivers

    assert jrun(scli, "add", "Web", "--id", "web", "--start", "--", "python3", "-m", "http.server")[0] == 0
    real = drivers.run_tool

    def run_tool(argv, timeout=60):
        if hangs in argv:
            raise drivers.NoAnswer("systemctl did not answer within 60 seconds.")
        return real(argv, timeout)

    monkeypatch.setattr(systemd, "run_tool", run_tool)
    code, text, _ = scli("list")
    assert code == 0 and "(Unknown" in text and "Stopped" not in text
