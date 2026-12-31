"""Read one active provider's local queue once per pass, only if a ticket needs it."""

import json
import os
import subprocess
import sys
from functools import cached_property
from pathlib import Path

from orch import addons, procs
from orch.errors import Refused


class Queue:
    def __init__(self, root: Path):
        self.root = root

    @cached_property
    def provider(self) -> dict | None:
        providers = [m for m in addons.active_manifests(self.root).values() if m.get("merge_queue")]
        if len(providers) > 1:
            raise Refused("More than one merge queue is on. Turn off the extra queue before merging.")
        return next(iter(providers), None)

    @cached_property
    def snapshot(self) -> dict:
        m = self.provider
        if not m:
            return {"bases": [], "entries": None}
        try:
            result = subprocess.run(
                [sys.executable, "-P", "-m", m["run"], *m["merge_queue"]["read"]],
                cwd=self.root,
                env={
                    **os.environ,
                    "ORCH_ROOT": str(self.root),
                    "ORCH_ADDON": m["name"],
                    "ORCH_BIN": addons.orch_bin(),
                },
                capture_output=True,
                timeout=10,
                check=True,
            )
            data = json.loads(result.stdout)
            if (
                isinstance(data, dict)
                and isinstance(data.get("bases"), list)
                and all(isinstance(b, str) for b in data["bases"])
                and "entries" in data
                and (
                    data["entries"] is None
                    or isinstance(data["entries"], list)
                    and all(
                        isinstance(r, dict)
                        and isinstance(r.get("url"), str)
                        and r.get("state") in ("waiting", "running", "out", "merged")
                        for r in data["entries"]
                    )
                )
            ):
                return data
        except (ValueError, subprocess.SubprocessError, OSError) as exc:
            raise Refused(f"The merge queue could not be read. Check {m['name']} and try again.") from exc
        raise Refused(f"The merge queue returned an invalid snapshot. Check {m['name']} and try again.")

    @cached_property
    def waiting(self) -> set[str]:
        return {
            row["url"].lower()
            for row in self.snapshot["entries"] or []
            if row["state"] in ("waiting", "running")
        }

    @cached_property
    def added(self) -> dict[str, str]:
        """{pull request in line: since when}, of the ones whose queue says it."""
        return {
            row["url"].lower(): row["added"]
            for row in self.snapshot["entries"] or []
            if row["state"] in ("waiting", "running") and isinstance(row.get("added"), str)
        }

    def add_args(self, url: str, ticket: str, *, first: bool = False) -> list[str]:
        m = self.provider
        if not m:
            raise Refused("No merge queue is on. Check the workspace add-ons before merging.")
        return [m["name"], *m["merge_queue"]["add"], url, "--ticket", ticket, *(["--first"] if first else [])]

    def take_click(self, url: str, ticket: str, head: str) -> str:
        """ORCH-6770: a person's Merge click on this commit would throw away a group being checked now: the
        queue takes the click and merges it right after that group. The line that says so, or "": merge it
        now, as always (no queue, one too old to know this, no such group, no answer)."""
        try:
            argv = [*self.add_args(url, ticket), "--on-click", head, "--json"]
            r = subprocess.run(
                procs.orch_python_argv(*argv),
                cwd=self.root,
                env={**os.environ, "ORCH_ROOT": str(self.root)},
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            got = json.loads(r.stdout) if r.returncode == 0 else {}
        except (Refused, OSError, ValueError, subprocess.SubprocessError):
            return ""
        line = got.get("line") if isinstance(got, dict) and got.get("taken") is True else ""
        return line if isinstance(line, str) else ""
