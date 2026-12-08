"""Calls to the orch CLI with --json: the add-on changes tickets only through it (contract: tickets are changed only
by the orch CLI)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

BY = "agent:sheets"


def _orch_cmd() -> list[str]:
    try:
        from orch import procs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return [os.environ.get("ORCH_BIN") or "orch"]
    return procs.orch_cmd()


def _run(*args, **kwargs):
    """subprocess.run, looked up at each call: tests patch this name."""
    return subprocess.run(*args, check=False, **kwargs)


class Refused(Exception):
    pass


def call(root: Path, *args: str, by: str | None = BY, stdin: str | None = None, timeout: float = 60):
    """`orch <args> --json [--by]`; the parsed answer, or Refused with orch's own words. `stdin` is piped in
    (a secret value for `orch publish env set`, never on the command line)."""
    cmd = [*_orch_cmd(), *args, "--json"] + (["--by", by] if by else [])
    try:
        p = _run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
            input=stdin if stdin is not None else "",
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused("orch did not answer; try again in a moment.") from e
    try:
        data = json.loads(p.stdout or "null")
    except ValueError:
        data = None
    if p.returncode != 0:
        why = data.get("error") if isinstance(data, dict) else None
        raise Refused(why or (p.stderr or "").strip()[:300] or "orch refused it.")
    return data
