"""Linux: where the person's own service manager listens. `systemctl --user` finds it only through
XDG_RUNTIME_DIR, which a shell without a login session (and orch's small fixed environment) does not have."""

from __future__ import annotations

import os
from pathlib import Path

RUN_USER = Path("/run/user")  # not there on macOS and Windows


def user_bus_env() -> dict:
    """The two variables, worked out from the user id (never copied from the caller's environment).
    Empty when the person has no runtime folder of their own here."""
    if not hasattr(os, "getuid"):
        return {}
    folder = RUN_USER / str(os.getuid())
    try:
        if not folder.is_dir() or folder.stat().st_uid != os.getuid():
            return {}
    except OSError:
        return {}
    env = {"XDG_RUNTIME_DIR": str(folder)}
    if (folder / "bus").exists():
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={folder / 'bus'}"
    return env
