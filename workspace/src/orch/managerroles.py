"""The roles that ran before the Manager and stay without AI, shown as its tasks with one switch each
(ORCH-4699): the helper watcher (`orch run tend`) and the Reviewer (`orch review tend`).

Nothing moves to another runner. orch's own passes (ownpasses) or a script repeat of the workspace make the
pass as before, one at a time under the same lock, also while the Manager is off. The task IS the role's
switches (config.ROLE_SWITCHES): on while a person turned them on on this computer, off when none is. So no
role can run in two places, and an update changes nothing about who runs it.

- Off turns off the switches that are on here and keeps which they were, in the orch home of this computer.
  The pass of a repeat is held as well (`stopped`), which no switch did before.
- On gives back exactly those. Away for the night never comes back by itself. When nothing is kept, it turns
  on the first switch of the role: the one with the fewest rights.
- A switch that only came with the workspace's files gives nothing (ORCH-5821) and is never turned on unseen.
- A person who turns one of the switches on in Settings turns the role on: the last word of a person counts.

The release keeper is not switched here: it releases from one workspace, by a repeat that carries its login
and its options. Its row only shows it (`release`)."""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import config, ownpasses
from orch.errors import Refused

TASK = {"watcher": "helpers", "reviewer": "reviewer"}  # the pass and the id of its task


def _switched_on(root: Path, name: str) -> list[str]:
    """The role's switches that the workspace's file has on."""
    return [k for k in config._switches_on(root) if k in config.ROLE_SWITCHES[name]]


def repeat_runs(root: Path, name: str) -> bool:
    """A script repeat makes this pass here now. The Reviewer's does something only while one of its switches
    is on. A folder copied from elsewhere names repeats that do not run here."""
    named = name in ownpasses.by_repeats(root) and (name == "watcher" or bool(_switched_on(root, name)))
    return named and ownpasses.runs_here(root)


def stopped(root: Path, name: str) -> bool:
    """A person switched the role off here and nobody turned it on since (that takes the mark away,
    config._set_switch): no pass of it does anything, whatever the workspace's file says."""
    return config.role_off(root, name) is not None


def said_off(root: Path, name: str) -> bool:
    """Off is kept here whole: marked, and no switch of the role left that a file could bring back."""
    here = config.switches_here(root)
    return stopped(root, name) and not any(k in here for k in config.ROLE_SWITCHES[name])


def on(root: Path, name: str) -> bool:
    return not stopped(root, name) and (ownpasses.wanted(root, name) or repeat_runs(root, name))


def switch(root: Path, on: bool, by: str, name: str) -> None:
    """The caller has checked that the owner asks (managerrights.set_level)."""
    had = config.role_off(root, name) or []
    if not on:
        here = [k for k in config.switches_here(root) if k in config.ROLE_SWITCHES[name]]
        now = [k for k in _switched_on(root, name) if k in here]
        # marked first: from here on nothing of it runs, whatever fails below
        config.set_role_off(root, name, had + [k for k in now if k not in had])
        _set(root, here, False, by)  # also one the file has off just now: sync could bring it back
        return
    by_repeat = not had and name in ownpasses.by_repeats(root)  # its repeat may be all that ran it
    want = [] if by_repeat else [k for k in had if k != "away"] or [config.ROLE_SWITCHES[name][0]]
    came = [k for k in _switched_on(root, name) if k not in config.switches_here(root) and k not in want]
    if came:
        names = " and ".join(f"“{ownpasses.SWITCHES[k][1]}”" for k in came)
        raise Refused(
            f"{names} came turned on with this workspace's files. Say first if you want that here: "
            f"{ownpasses._turn_on([f'workflow.{k}' for k in came])} (or off)"
        )
    if by_repeat:  # that goes on, with no more rights than before
        if not ownpasses.runs_here(root):
            raise Refused(
                "A repeat of this workspace runs it, and automation is not running. Start it: orch start"
            )
        config.set_role_off(root, name, None)
        if repeat_runs(root, name):
            return
        want = [config.ROLE_SWITCHES[name][0]]
    _set(root, want, True, by)


def _set(root: Path, keys: list[str], value: bool, by: str) -> None:
    from orch import rulelog

    for k in keys:
        before = config.file_switch(root, "workflow", k, False) is True
        config._set_switch(root, k, value, by)
        rulelog.record_config(root, f"workflow.{k}", before, value, by)  # as Settings does (ORCH-4334)


def words(root: Path, name: str) -> str:
    """One line for its row: what it does here now, or why it does nothing."""
    if on(root, name):
        if (why := ownpasses.missing(root)) is not None:
            return why
        names = [ownpasses.SWITCHES[k][1] for k in _switched_on(root, name)]
        return f"On in Settings: {', '.join(names)}." if names else ""
    came = [k for k in _switched_on(root, name) if k not in config.switches_here(root)]
    if came and not stopped(root, name):
        return "It came turned on with this workspace's files. It does nothing here until you turn it on."
    return ""


def release(root: Path) -> dict | None:
    """The release keeper (`orch github release`) as a row to read, only where it is set up: {"ticket": key of
    its role ticket, "ran": when its last pass ended or None, "hold": why no new release is cut or None}."""
    from orch import releasekeeper, tickets

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        cfg = releasekeeper.Cfg(Path(root))
        if releasekeeper.missing(cfg):
            return None
        t = tickets.load(root, tickets.resolve(root, cfg.role))
        ran = None
        with contextlib.suppress(OSError):
            ran = cfg.state_path.stat().st_mtime  # every pass writes it
        return {"ticket": str(t.get("key") or t["id"]), "ran": ran, "hold": releasekeeper.hold_text(cfg)}
    return None
