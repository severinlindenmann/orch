"""ORCH-5761: which of orch's own passes (`orch run tend`, `orch review tend`) a script repeat here already runs.

Before orch ran them by itself, a person set up a script repeat for each by hand. Such a workspace keeps its
repeats and core stands back (`orch run own-passes --repeat ...`). As soon as the repeat is paused, removed or
its script is not allowed here, core runs the pass, so nothing stands still and nothing runs twice."""

from __future__ import annotations

import re
from pathlib import Path

from . import scripts
from .plain import daily_or_slower

# the command of the script, also inside a `sh -c "..."`; a look only (--dry-run, --wakes) is not the pass
_REST = r"(?![\w-])(?!.*--(?:dry-run|wakes|help))"
COMMANDS = {
    "watcher": re.compile(r"(?:^|[\s/'\"])orch(?:\.exe)?['\"]?\s(?:.*\s)?run\s+tend" + _REST, re.DOTALL),
    "reviewer": re.compile(r"(?:^|[\s/'\"])orch(?:\.exe)?['\"]?\s(?:.*\s)?review\s+tend" + _REST, re.DOTALL),
}


def pass_of(argv: list[str] | None) -> str | None:
    """Which pass of orch this command is: "watcher", "reviewer" or None."""
    text = " ".join(argv or []).replace("\\", "/")
    return next((name for name, r in COMMANDS.items() if r.search(text)), None)


def by_repeats(root: Path, rows: list[dict]) -> list[str]:
    """The passes that running repeats of this workspace do, by name. A repeat that is paused, that only runs once
    a day or when something changed, or whose script this computer may not run, does not count."""
    from .loop import change_of, group_of, scheduled, script_of

    found = set()
    for t in rows:
        sched = (t.get("ext") or {}).get("automation") or {}
        cron = sched.get("cron")
        if (
            not scheduled(t)
            or sched.get("recurring") is not True
            or sched.get("paused") is True
            or not isinstance(cron, str)
            or change_of(t)
        ):
            continue
        plans = group_of(t) or ({script_of(t): cron} if script_of(t) else {})
        for name, plan in plans.items():
            if not daily_or_slower(cron) and not daily_or_slower(plan):
                found.add(pass_of(scripts.command(root, name)))
    return sorted(found - {None})
