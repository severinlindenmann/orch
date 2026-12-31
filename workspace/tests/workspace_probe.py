"""Run only as the inner session of test_workspace_guard.py (not collected by the normal run)."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_ticket_lands_in_the_test_folder(proj, run):
    code, out, _ = run("ticket", "new", "Probe", "--json")
    assert code == 0
    assert (proj / ".orch" / "tickets" / f"{json.loads(out)['id']}.json").is_file()
    assert "ORCH_ROOT" not in os.environ


def test_walking_into_the_outer_workspace_fails(proj, run, monkeypatch):
    if not os.environ.get("PROBE_WALK_IN"):
        return
    monkeypatch.chdir(Path(os.environ["PROBE_OUTER"]))
    run("ticket", "new", "Stray", "--json")


def test_writing_into_the_outer_workspace_fails(tmp_path):
    how = os.environ.get("PROBE_WRITE")
    if not how:
        return
    outer = Path(os.environ["PROBE_OUTER"])
    target = outer / ".orch" / "tickets" / "t_stray.json"
    new = [sys.executable, "-m", "orch", "ticket", "new", "Stray"]
    if how == "write":
        target.write_text("{}")
    elif how == "mkdir":
        (outer / ".orch" / "stray").mkdir()
    elif how == "rename":
        (tmp_path / "t.json").write_text("{}")
        os.replace(tmp_path / "t.json", target)
    elif how == "env":
        subprocess.run(new, cwd=tmp_path, env={**os.environ, "ORCH_ROOT": str(outer)}, check=False)
    elif how == "cwd":
        subprocess.run(new, cwd=outer, check=False)
    elif how == "swallowed":
        try:
            target.write_text("{}")
        except BaseException:  # noqa: BLE001, S110
            pass
