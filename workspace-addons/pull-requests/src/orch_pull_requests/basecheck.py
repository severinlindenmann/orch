"""`orch pull-requests queue base-check` (ORCH-4655): did the checks of the branch the merge queue merges into
fail twice in a row? One red run can be a flaky test; two in a row need somebody. Read by the watchdog
([[watch]] in orch-addon.toml). Reads only, one GitHub call."""

from __future__ import annotations

from pathlib import Path

from . import settings, store

OK, RED, NOT_KNOWN = 0, 1, 3
SKIP = ("cancelled", "skipped", "stale", "action_required", None, "")  # says nothing about the code
GREEN = ("success", "neutral")


def twice_red(runs: list) -> list[str]:
    """The workflows whose last two finished runs both failed (runs: newest first, as gh lists them)."""
    last: dict[str, list[bool]] = {}
    for r in runs:
        if isinstance(r, dict) and r.get("status") == "completed" and r.get("conclusion") not in SKIP:
            last.setdefault(str(r.get("workflowName") or "checks"), []).append(r["conclusion"] in GREEN)
    return sorted(wf for wf, green in last.items() if green[:2] == [False, False])


def check(root: Path, github) -> tuple[int, str]:
    """(exit code, the line to print) for the base branch of the newest pull request of the queue."""
    row = next((r for r in reversed(store.read(root)) if r.get("repo")), None)
    names = settings.bases(root)
    if row is None or not names:
        return OK, "Nothing was ever in the merge queue."
    base = row["base"] if row.get("base") in names else names[0]
    try:
        runs = github()._json(
            "run", "list", "--repo", row["repo"], "--branch", base, "--event", "push", "--limit", "30",
            "--json", "workflowName,status,conclusion",
        )  # fmt: skip
    except store.Refused:  # no gh on this computer
        runs = None
    if not isinstance(runs, list):
        return NOT_KNOWN, "GitHub did not answer."
    red = twice_red(runs)
    if red:
        return RED, f"{base} of {row['repo']}: {', '.join(red)[:120]}"
    return OK, f"The checks of {base} did not fail twice in a row."
