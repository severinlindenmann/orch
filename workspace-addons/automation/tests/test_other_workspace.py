"""ORCH-5414: a helper run of another workspace can read automation here, but not stop it or set a repeat
(B's automation would start a helper on that ticket later). The core reads which commands only show from
the manifest (`read_commands`), wherever the word stands in the line."""

from pathlib import Path

import pytest

service_guard = pytest.importorskip("orch.service_guard")
from orch import addons  # noqa: E402
from orch.errors import Refused  # noqa: E402

CHANGES = [
    ["stop"],
    ["--dir", ".", "stop"],
    ["--dir=.", "stop"],
    ["--dir", ".", "start"],
    ["run", "--once"],
    ["repeat", "t_abcdef", "every day at 9"],
    ["--dir", ".", "repeat", "t_abcdef", "every day at 9"],
    ["allow", "t_abcdef"],
    ["script", "add", "x", "--", "true"],
    ["script", "allow", "x"],
    ["script", "run", "t_abcdef"],
    ["fix-failed", "on"],
    ["act", "off", "--", "t_abcdef"],
]
READS = [
    ["list"],
    ["--dir", ".", "list", "--json"],
    ["status"],
    ["view", "--json"],
    ["needs", "--json"],
    ["role", "t_abcdef"],
    ["script", "list"],
    ["fix-failed", "status"],
    ["--help"],
]


@pytest.fixture
def from_elsewhere(tmp_path, monkeypatch):
    """This process is a helper run of another workspace; automation is on here, with its real manifest."""
    manifest = addons.folder_manifest(Path(__file__).resolve().parents[1])
    monkeypatch.setattr(addons, "discover", lambda: {"automation": manifest})
    monkeypatch.setattr(addons, "active", lambda root: ["automation"])
    monkeypatch.setenv("ORCH_RUN", "r_other")
    monkeypatch.setattr(service_guard, "run_from_elsewhere", lambda root: True)
    (tmp_path / ".orch").mkdir()
    return tmp_path


@pytest.mark.parametrize("argv", CHANGES)
def test_run_of_another_workspace_cannot_stop_automation_or_set_a_repeat(from_elsewhere, argv):
    with pytest.raises(Refused, match="belongs to another workspace"):
        service_guard.addon(from_elsewhere, "automation", argv)


@pytest.mark.parametrize("argv", READS)
def test_run_of_another_workspace_may_still_read_automation(from_elsewhere, argv):
    service_guard.addon(from_elsewhere, "automation", argv)  # no Refused


@pytest.mark.parametrize("argv", [c for c in CHANGES if c[-1] not in ("stop",)])
def test_a_run_of_this_workspace_is_not_refused(from_elsewhere, argv, monkeypatch):
    monkeypatch.setattr(service_guard, "run_from_elsewhere", lambda root: False)
    service_guard.addon(from_elsewhere, "automation", argv)
