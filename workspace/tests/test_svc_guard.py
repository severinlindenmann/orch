"""The test clean-up finds and removes services jobs a test left in the account (ORCH-3334, svc_guard.py).

The fake tests run everywhere (launchctl / systemctl replaced); the real one loads a throwaway launchd job
from a temp folder, sweeps it and checks the account has nothing of it left (macOS + ORCH_SERVICES_REAL=1)."""

from __future__ import annotations

import os
import plistlib
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
import svc_guard

PRINT = """gui/501/ch.orch.svc.aa.preview = {{
\tactive count = 0
\tpath = {plist}
\ttype = LaunchAgent
\tprogram = /usr/bin/python3
\tworking directory = {cwd}
\tstdout path = {log}
}}
"""


class FakeTool:
    """launchctl / systemctl stand-in: `list` and `print` answer from `loaded`; every call is recorded."""

    def __init__(self, loaded: dict[str, str]):
        self.loaded = loaded  # label -> `launchctl print` text
        self.calls: list[list[str]] = []
        self.bootout_rc = 0
        self.units: dict[str, str] = {}  # loaded systemd unit -> `systemctl show` text

    def __call__(self, argv):
        self.calls.append(argv)
        out = ""
        if argv[:2] == ["launchctl", "list"]:
            out = (
                "PID\tStatus\tLabel\n"
                + "".join(f"-\t2\t{lab}\n" for lab in self.loaded)
                + "-\t0\tcom.apple.x\n"
            )
        elif argv[:2] == ["launchctl", "print"]:
            out = self.loaded.get(argv[2].rsplit("/", 1)[-1], "")
        elif argv[:2] == ["launchctl", "bootout"]:
            if self.bootout_rc:
                return subprocess.CompletedProcess(argv, self.bootout_rc, "", "Operation not permitted")
            self.loaded.pop(argv[2].rsplit("/", 1)[-1], None)
        elif argv[:3] == ["systemctl", "--user", "list-units"]:
            out = "".join(f"{u} loaded active running x\n" for u in self.units)
        elif argv[:3] == ["systemctl", "--user", "show"]:
            out = self.units.get(argv[3], "")
        return subprocess.CompletedProcess(argv, 0, out, "")


def _plist(folder: Path, label: str, cwd: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{label}.plist"
    p.write_bytes(
        plistlib.dumps({"Label": label, "WorkingDirectory": str(cwd), "StandardOutPath": str(cwd / "x.log")})
    )
    return p


def test_print_fields_reads_the_plist_folder_and_log():
    text = PRINT.format(plist="/t/home/Library/LaunchAgents/a.plist", cwd="/t/ws", log="/t/home/x.log")
    assert svc_guard.print_fields(text) == ["/t/home/Library/LaunchAgents/a.plist", "/t/ws", "/t/home/x.log"]


def test_mac_sweep_boots_out_a_loaded_job_of_the_test_folder_and_deletes_a_leftover_plist(
    tmp_path, monkeypatch
):
    test = tmp_path / "test-home"
    other = tmp_path / "real-workspace"
    home = tmp_path / "account"
    agents = home / "Library" / "LaunchAgents"
    loaded_mine = "ch.orch.svc.aa.preview"  # loaded from the deleted test home's own plist
    left_plist = _plist(agents, "ch.orch.svc.bb.web", test / "ws")  # in the real folder (the ORCH-3262 case)
    real_plist = _plist(agents, "ch.orch.svc.cc.share", other)  # a real workspace's job: untouched
    tool = FakeTool(
        {
            loaded_mine: PRINT.format(
                plist=test / "Library/LaunchAgents/x.plist", cwd=test / "ws", log=test / "x.log"
            ),
            "ch.orch.svc.cc.share": PRINT.format(
                plist=real_plist, cwd=other, log=home / "Library/Logs/x.log"
            ),
        }
    )
    monkeypatch.setattr(svc_guard, "_run", tool)
    monkeypatch.setattr(svc_guard, "_os", lambda: "darwin")

    assert svc_guard.jobs_under([test], home) == {loaded_mine: None, "ch.orch.svc.bb.web": left_plist}
    gone = svc_guard.sweep([test], home)

    assert gone == [loaded_mine, "ch.orch.svc.bb.web"]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    boots = [c[2] for c in tool.calls if c[1] == "bootout"]
    assert boots == [f"gui/{uid}/{loaded_mine}", f"gui/{uid}/ch.orch.svc.bb.web"]
    assert not left_plist.exists() and real_plist.exists()
    assert "ch.orch.svc.cc.share" in tool.loaded
    assert svc_guard.jobs_under([test], home) == {}  # nothing of the test left


def test_a_folder_given_by_its_symlinked_name_still_matches(tmp_path, monkeypatch):
    real = tmp_path / "real"
    (real / "ws").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    home = tmp_path / "account"
    p = _plist(home / "Library" / "LaunchAgents", "ch.orch.svc.dd.web", real / "ws")
    monkeypatch.setattr(svc_guard, "_run", FakeTool({}))
    monkeypatch.setattr(svc_guard, "_os", lambda: "darwin")
    assert svc_guard.jobs_under([link], home) == {"ch.orch.svc.dd.web": p}
    assert svc_guard.jobs_under([tmp_path / "re"], home) == {}  # a name prefix is not the folder


def test_linux_sweep_stops_and_deletes_the_unit_of_the_test_folder(tmp_path, monkeypatch):
    test = tmp_path / "test-home"
    home = tmp_path / "account"
    units = home / ".config" / "systemd" / "user"
    units.mkdir(parents=True)
    mine = units / "orch-svc-aa-web.service"
    mine.write_text(
        f"[Service]\nWorkingDirectory={test}/ws\nStandardOutput=append:{test}/x.log\n", encoding="utf-8"
    )
    real = units / "orch-svc-bb-web.service"
    real.write_text(f"[Service]\nWorkingDirectory={tmp_path}/real\n", encoding="utf-8")
    tool = FakeTool({})
    monkeypatch.setattr(svc_guard, "_run", tool)
    monkeypatch.setattr(svc_guard, "_os", lambda: "linux")

    assert svc_guard.sweep([test], home) == ["orch-svc-aa-web.service"]
    assert not mine.exists() and real.exists()
    assert ["systemctl", "--user", "stop", "orch-svc-aa-web.service"] in tool.calls
    assert ["systemctl", "--user", "daemon-reload"] in tool.calls


def test_a_label_a_real_job_has_loaded_is_never_stopped_even_with_a_stale_test_plist(tmp_path, monkeypatch):
    """A leftover plist pointing into a test folder, while a real workspace's job of that label is loaded."""
    test, other, home = tmp_path / "test-home", tmp_path / "real-workspace", tmp_path / "account"
    label = "ch.orch.svc.ee.web"
    stale = _plist(home / "Library" / "LaunchAgents", label, test)
    tool = FakeTool({label: PRINT.format(plist=stale, cwd=other, log=other / "x.log")})
    monkeypatch.setattr(svc_guard, "_run", tool)
    monkeypatch.setattr(svc_guard, "_os", lambda: "darwin")
    assert svc_guard.sweep([test], home) == []
    assert stale.exists() and label in tool.loaded
    assert not [c for c in tool.calls if c[1] == "bootout"]


def test_a_job_that_will_not_stop_keeps_its_file_for_the_next_sweep(tmp_path, monkeypatch):
    test, home = tmp_path / "test-home", tmp_path / "account"
    left = _plist(home / "Library" / "LaunchAgents", "ch.orch.svc.ff.web", test)
    tool = FakeTool({})
    tool.bootout_rc = 1
    monkeypatch.setattr(svc_guard, "_run", tool)
    monkeypatch.setattr(svc_guard, "_os", lambda: "darwin")
    assert svc_guard.sweep([test], home) == ["ch.orch.svc.ff.web"]
    assert left.exists()
    assert svc_guard.jobs_under([test], home) == {"ch.orch.svc.ff.web": left}


def test_linux_finds_a_loaded_unit_whose_file_is_gone(tmp_path, monkeypatch):
    test, home = tmp_path / "test-home", tmp_path / "account"
    tool = FakeTool({})
    tool.units = {
        "orch-svc-aa-web.service": f"WorkingDirectory={test}/ws\nFragmentPath=\n",
        "orch-svc-bb-web.service": f"WorkingDirectory={tmp_path}/real\nFragmentPath=\n",
    }
    monkeypatch.setattr(svc_guard, "_run", tool)
    monkeypatch.setattr(svc_guard, "_os", lambda: "linux")
    assert svc_guard.sweep([test], home) == ["orch-svc-aa-web.service"]
    assert ["systemctl", "--user", "stop", "orch-svc-aa-web.service"] in tool.calls
    assert ["systemctl", "--user", "stop", "orch-svc-bb-web.service"] not in tool.calls


def test_the_shared_add_on_guard_sweeps_the_session_folder():
    """Every add-on tree's pytest_sessionfinish (check_real_home), the core's and e2e run the sweep."""
    here = Path(__file__).resolve()
    guard = (here.parents[2] / "workspace-addons" / "_orch_test_guard.py").read_text(encoding="utf-8")
    core = (here.parent / "conftest.py").read_text(encoding="utf-8")
    e2e = (here.parents[2] / "e2e" / "main.py").read_text(encoding="utf-8")
    assert "svc_guard.sweep([factory.getbasetemp()])" in guard
    assert "svc_guard.sweep([factory.getbasetemp()])" in core
    assert "guard.sweep([tmp, *lib.EXTRA_ROOTS])" in e2e


@pytest.mark.skipif(
    not (sys.platform == "darwin" and os.environ.get("ORCH_SERVICES_REAL") == "1"),
    reason="real launchd test: macOS + ORCH_SERVICES_REAL=1",
)
def test_real_launchd_job_of_a_test_home_is_gone_from_the_account_after_the_sweep(tmp_path):
    """A job loaded from a test home's plist (as `orch services start` does there) is loaded in the account's
    own launchd; after the sweep it is not loaded and no ch.orch.svc plist of it is in the account's
    LaunchAgents."""
    label = f"ch.orch.svc.{secrets.token_hex(16)}.guardtest"
    test = tmp_path / "test-home"
    plist = _plist(test / "Library" / "LaunchAgents", label, test)
    data = plistlib.loads(plist.read_bytes())
    data.update(
        ProgramArguments=["/bin/sh", "-c", "exit 2"], RunAtLoad=True, KeepAlive={"SuccessfulExit": False}
    )
    plist.write_bytes(plistlib.dumps(data))
    target = f"gui/{os.getuid()}/{label}"
    try:
        subprocess.run(
            ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)], check=True, capture_output=True
        )
        assert subprocess.run(["launchctl", "print", target], capture_output=True).returncode == 0
        assert label in svc_guard.jobs_under([test])

        assert svc_guard.sweep([test]) == [label]

        assert subprocess.run(["launchctl", "print", target], capture_output=True).returncode != 0
        agents = svc_guard.real_home() / "Library" / "LaunchAgents"
        assert not list(agents.glob(f"{label}*"))
        assert svc_guard.jobs_under([test]) == {}
    finally:
        subprocess.run(["launchctl", "bootout", target], capture_output=True, check=False)
