"""Keep helper shells from disrupting a workspace's running helpers or remote sign-in."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from orch import addons, home, pagelaunch, runs, runs_live, tickets
from orch.errors import Refused


def isolated(root: Path) -> bool:
    if pagelaunch.is_test_workspace(root):
        return True
    # A temporary HOME alone must never exempt a real workspace elsewhere.
    base = Path.home().resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    return (
        base != temp
        and base.is_relative_to(temp)
        and root.resolve().is_relative_to(base)
        and os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")
        and bool(os.environ.get("ORCH_HOME"))
        and Path(os.environ["ORCH_HOME"]).resolve().is_relative_to(base)
        and not home._same(str(base), str(home.account_home()))
    )


def require_change(root: Path, by: str | None = None) -> None:
    if not tickets.agent_tool() and not (by or "").startswith("agent:"):
        return
    if isolated(root):
        return
    if any(pagelaunch.remote_base(root, a) for a in addons.active(root)) or any(
        runs.state(rec) == "alive" for rec in runs_live.records(root)
    ):
        raise Refused(
            "A helper shell cannot change services here while helpers or remote sign-in are active; "
            "use orch ask to ask the person to do it from their own terminal or a card."
        )


def _checks_own_stop(cmd: str) -> bool:
    """Manifest `checks_own_stop`: the add-on calls require_change itself when its stop stops a service."""
    return bool(addons.discover().get(cmd, {}).get("checks_own_stop"))


# built-in add-ons whose `stop` acts on a server, not on a local service: `orch publish stop <app>` stops an
# app on the publish server, and no helper or remote sign-in here is touched by it (ORCH-3356)
REMOTE_STOP = frozenset({"publish"})


def command(root: Path, cmd: str, sub: str | None = None, by: str | None = None) -> None:
    if (
        cmd in ("start", "stop", "restart", "update", "uninstall")  # uninstall stops every helper (ORCH-5171)
        or (cmd == "addon" and sub in ("add", "remove"))
        # an add-on's own stop (orch dashboard stop), unless the add-on checks it itself or stops a remote app
        or (
            sub == "stop"
            and cmd not in REMOTE_STOP
            and cmd in addons.active(root)
            and not _checks_own_stop(cmd)
        )
    ):
        try:
            require_change(root, by)
        except Refused as e:
            if cmd == "update" and "relay" in addons.active(root):
                # ORCH-3016: another workspace's update request goes to orch, which updates by itself
                raise Refused(
                    f"{e} When another workspace asked for this update: "
                    "orch relay update-request <message id> (orch updates by itself once it is allowed)."
                ) from None
            raise
