"""First boot on a bare server: build the shared orch of the fleet file, then hand over to it.

    PYTHONPATH=<orch clone>/workspace-addons/fleet/src python3 -P -m orch_fleet.bootstrap /etc/orch-fleet/fleet.yaml

Needs only the system's python3 with its YAML package (python3-yaml), git and uv. It builds orch at the file's
commit (checked) with fleet and the workspaces' add-ons from their lock files, exactly as setup does, so setup's own
orch step finds it done. Then it runs, from that orch: server setup, apply (when the server holds workspaces).
The fleet file is checked for secrets by that orch before anything else happens.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from . import pinned, runstate, serversetup
from .fleetfile import Refused, load


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python3 -m orch_fleet.bootstrap <fleet.yaml>", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("Refused: run it as root.", file=sys.stderr)
        return 2
    path = Path(argv[0])
    # first-boot.sh runs under 077; the shared orch and the services' folders are for others too
    os.umask(0o022)
    try:
        ff = load(
            path, lambda text: None
        )  # the shared orch checks for secrets right after, before any change
        commit = ff.data["releases"]["orch"]["commit"]
        print(
            "orch:",
            pinned.orch_tool(commit, serversetup.tool_addons(ff), serversetup.RealSystem()),
            commit[:12],
        )
    except Refused as e:
        print(f"Refused: {e}", file=sys.stderr)
        _failed("orch", f"python3 -m orch_fleet.bootstrap {path}")
        return 2
    py = str(pinned.TOOL_BASE / "current" / "venv" / "bin" / "python")
    steps = [["server", "setup", str(path)]]
    if "workspaces" in ff.server["roles"]:
        steps.append(["apply", str(path)])
    for s in steps:
        start = time.time()
        rc = os.spawnv(os.P_WAIT, py, [py, "-P", "-m", "orch_fleet", *s])
        if rc != 0:  # a run that ended on its own wrote result.json; a crash or a kill did not
            if not _marker_since(start):
                _failed(" ".join(s[:2]), f"orch fleet {' '.join(s)}")
            return rc if rc > 0 else 1
    return 0


def _marker_since(start: float) -> bool:
    """Did a run write result.json after start? (Found on the end-to-end walk: an exception left none.)"""
    try:
        return (runstate.state_dir() / "result.json").stat().st_mtime >= start - 1
    except OSError:
        return False


def _failed(step: str, again: str) -> None:
    """result.json for cloud-init when the build of orch failed (no run of the shared orch wrote one)."""
    d = runstate.ensure_dir()
    runstate._write_private(d / "result.json", json.dumps({
        "run": "bootstrap", "ok": False, "failed": [step], "again": again, "steps": 1,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1, sort_keys=True) + "\n")  # fmt: skip


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
