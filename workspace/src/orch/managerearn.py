"""Permission the Manager earns (ORCH-4700).

After NEEDED yes answers in a row to the same action of the same task, orch offers to let it do that one
action alone. One no or one Undo starts the count again, and ends the permission when there is one. Only the
owner accepts an offer.

A yes counts only when Alone would have done the same without asking: never for what the "always asks" list
holds, for a run that read words from outside, for "do something else" (always a question) or for what the
workspace does not allow helpers. What is under that list asks also after the permission is given
(managerrights._may).

The count is this computer's (.orch/run/manager/earned.json); it only ever leads to an offer. The permission
is a line under [manager] of .orch/config.toml and holds only as a person set it (config.person_set)."""

from __future__ import annotations

import json
from pathlib import Path

from orch import config, managerservice, runs
from orch.errors import Refused

NEEDED = 5


def _path(root: Path) -> Path:
    return managerservice._dir(root) / "earned.json"


def _counts(root: Path) -> dict:
    try:
        d = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def count(root: Path, task: str, action: str) -> int:
    n = _counts(root).get(f"{task}|{action}")
    return n if isinstance(n, int) and n > 0 else 0


def _keep(root: Path, task: str, action: str, value) -> None:
    with managerservice._lock(root, "earned", 5.0) as got:
        if not got:
            return  # a count that is not kept only delays an offer
        d = _counts(root)
        key = f"{task}|{action}"
        d[key] = value(count(root, task, action))
        if not d[key]:
            del d[key]
        runs._atomic(_path(root), json.dumps(d, indent=1) + "\n")


def yes(root: Path, task: str, action: str) -> None:
    _keep(root, task, action, lambda n: n + 1)


def _key(task: str, action: str) -> str:
    return f"alone_{task}_{action}"


def granted(root: Path, task: str, action: str) -> bool:
    try:
        table = config.read(root).get("manager")
    except Refused:
        return False
    key = _key(task, action)
    return (
        isinstance(table, dict) and table.get(key) is True and config.person_set(root, "manager", key) is True
    )


def revoke(root: Path, task: str, action: str) -> None:
    """Stricter, so anyone's no or Undo may do it. Decided by what a person set, not by the two together: a
    line someone changed in the file must not leave that record behind, to hold again later."""
    if config.person_set(root, "manager", _key(task, action)) not in (None, False):
        config.set_by_person(root, "manager", _key(task, action), False)


def reset(root: Path, task: str, action: str) -> None:
    """A no or an Undo: the count starts again and the permission ends."""
    _keep(root, task, action, lambda n: 0)
    revoke(root, task, action)


def clear_task(root: Path, task: str) -> None:
    """The owner set the task's level: their last word, so nothing earned stands beside it."""
    from orch import managerrights

    for action in (*managerrights.ACTIONS, managerrights.OTHER.id):
        revoke(root, task, action)
        if count(root, task, action):
            _keep(root, task, action, lambda n: 0)


def allow(root: Path, task: str, action: str, on: bool, by: str) -> None:
    """Accept the offer (on), or keep asking (off: the count starts again). Only the owner."""
    from orch import managerrights

    managerrights.owner_only(root, by)
    known = managerservice.find(root, task)
    if known is None or action not in managerrights.ACTIONS:
        raise Refused("There is nothing to allow there. See the offers: orch manager earned")
    if not on:
        reset(root, task, action)
    else:
        if count(root, task, action) < NEEDED:
            raise Refused(
                f"This is offered after {NEEDED} yes answers in a row. Set the task itself instead."
            )
        config.set_by_person(root, "manager", _key(task, action), True)
    words = managerrights.ACTIONS[action].what or known.title
    managerservice.note(root, {"why": "you", "earned": words, "task": task, "on": on, "by": by})
    managerrights.settle(root)


def rows(root: Path, task) -> list[dict]:
    """[{"action", "words", "yes", "state": "offer" | "alone"}] of one task."""
    from orch import managerrights

    out = []
    for action, act in managerrights.ACTIONS.items():
        n = count(root, task.id, action)
        state = "alone" if granted(root, task.id, action) else "offer" if n >= NEEDED else ""
        # beside Alone or Off there is nothing to offer
        if state and managerrights.level(root, task) == "ask":
            out.append({"action": action, "words": act.what or task.title, "yes": n, "state": state})
    return out
