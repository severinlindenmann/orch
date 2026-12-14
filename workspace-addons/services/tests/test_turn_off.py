"""Turning the add-on on and off through the real core: tickets stay readable, the command is refused once off,
and the records stay (kept unless --purge), like every add-on (contracts/addon-manifest.md, Install and activation)."""

import json
import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parents[1]


@pytest.fixture
def core(tmp_path, monkeypatch, capsys):
    from orch import adapters, addons, cli, runs_live

    proj = tmp_path / "pröject"
    proj.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(proj)
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.setattr(addons, "real_home", lambda: home)
    monkeypatch.setenv("ORCH_HOME", str(home / "orchhome"))
    monkeypatch.setenv("ORCH_NO_PULL_LOOK", "1")
    monkeypatch.setenv("ORCH_NO_HEALTH_CHECK", "1")
    monkeypatch.setattr(runs_live, "resume_after_answer", lambda *a, **k: None)
    # init looks for agent programs in the usual install folders too: never start this computer's real ones
    monkeypatch.setattr(adapters, "find_binary", lambda binary: None)
    eps: dict = {}
    monkeypatch.setattr(addons, "_entry_points", lambda: dict(eps))

    def fake_uv(args):  # "installing" = the package is already importable here; register its entry point
        eps["services"] = "orch_services"

    monkeypatch.setattr(addons, "run_uv", fake_uv)

    def reexec(args):
        if cli.main(args) != 0:
            raise RuntimeError("project step failed")

    monkeypatch.setattr(addons, "reexec", reexec)

    def leave_here(root, name, m):  # the add-on's leave step in this process, so it sees the fake driver
        import contextlib
        import io

        from orch_services.cli import main as services

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = services(["--dir", str(root), "leave", "--json"])
        return code, buf.getvalue()

    monkeypatch.setattr(addons, "_run_leave", leave_here)

    def run(*argv):
        code = cli.main(list(argv))
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return proj, run


def test_turning_the_addon_off_leaves_the_core_and_tickets_working(core, fake, monkeypatch, capsys):
    proj, run = core
    assert run("init")[0] == 0
    code, out, err = run("ticket", "new", "Keep the preview running", "--json")
    assert code == 0, err
    tid = json.loads(out)["id"]
    code, out, err = run("addon", "add", str(ADDON), "--yes")
    assert code == 0, err
    assert (proj / ".agents/skills/orch-services/SKILL.md").is_file()
    assert "## orch-services" in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")

    from orch_services.cli import main as services

    monkeypatch.setenv("ORCH_ROOT", str(proj))
    assert (
        services(["add", "Web", "--id", "web", "--ticket", tid, "--start", "--json", "--", sys.executable])
        == 0
    )
    capsys.readouterr()
    assert fake.entries["web"]["running"]

    code, out, err = run("addon", "remove", "services")
    assert code == 0, err
    assert not (proj / ".agents/skills/orch-services").exists()
    assert "orch-services" not in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")
    code, out, err = run("services", "list")
    assert code == 2 and "not turned on" in err
    code, out, err = run("ticket", "list", "--json")
    assert code == 0 and tid in out
    code, out, err = run("ticket", "show", tid, "--json")
    assert code == 0 and json.loads(out)["title"] == "Keep the preview running"
    code, out, err = run("check", "add", tid, "Still works")
    assert code == 0, err
    assert (proj / ".orch/addons/services/services/web.json").is_file()  # kept unless --purge


def test_orch_uninstall_stops_and_removes_a_running_auto_start_service(core, fake, monkeypatch, capsys):
    """ORCH-3664 (R79 Windows walk): `orch uninstall` left the service's scheduled task and its keeper running from
    orch's tool folder, so `uv tool uninstall` could not remove it. Now the add-on's leave step removes every entry
    first; adopted jobs (not orch's) are left as they are."""
    proj, run = core
    assert run("init")[0] == 0
    code, out, err = run("addon", "add", str(ADDON), "--yes")
    assert code == 0, err
    from orch_services.cli import main as services

    monkeypatch.setenv("ORCH_ROOT", str(proj))
    assert (
        services(
            ["add", "Walk stays", "--id", "walkstay", "--auto", "--start", "--json", "--", sys.executable]
        )
        == 0
    )
    capsys.readouterr()
    entry = fake.entry_path(fake.entries["walkstay"]["spec"])
    assert fake.entries["walkstay"]["running"] and fake.entries["walkstay"]["auto"] and entry.is_file()

    code, out, err = run("uninstall")
    assert code == 0, err
    assert "walkstay" not in fake.entries and not entry.exists()  # stopped, and no task starts it at sign-in
    assert ("uninstall", "walkstay") in fake.calls
    assert "Walk stays" in out and "uv tool uninstall" in out
    assert not (proj / ".orch/addons/services/services/walkstay.json").exists()


def test_orch_uninstall_refuses_with_the_next_step_when_a_service_cannot_be_removed(
    core, fake, monkeypatch, capsys
):
    proj, run = core
    assert run("init")[0] == 0
    code, _out, err = run("addon", "add", str(ADDON), "--yes")
    assert code == 0, err
    from orch_services.cli import main as services
    from orch_services.store import Refused as SvcRefused

    monkeypatch.setenv("ORCH_ROOT", str(proj))
    assert services(["add", "Web", "--id", "web", "--auto", "--start", "--json", "--", sys.executable]) == 0
    capsys.readouterr()

    def stuck(spec):
        raise SvcRefused("Task Scheduler did not remove it.")

    monkeypatch.setattr(fake, "uninstall", stuck)
    code, _out, err = run("uninstall")
    assert code == 2
    assert "orch services remove web" in err and "orch uninstall again" in err
    # nothing else changed: the add-on is still on and the service is still there
    assert (proj / ".agents/skills/orch-services/SKILL.md").is_file()
    assert fake.entries["web"]["running"]
    assert (proj / ".orch/addons/services/services/web.json").is_file()
