"""Rotating a service log at about 5 MB (ORCH-3871). Kept free of orch imports: the Windows keeper uses it too and
runs as `pythonw -P -m orch_services.keeper` with nothing else loaded."""

from __future__ import annotations

import contextlib
import os
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

LOG_LIMIT = 5 * 1024 * 1024  # a service log is rotated when it reaches this size


def older_log(log: Path) -> Path:
    """Where rotate_log keeps the earlier lines: <id>.log.1 next to the log (one older part only)."""
    return log.with_name(log.name + ".1")


def rotate_log(log: Path, limit: int = LOG_LIMIT) -> bool:
    """When log has reached limit bytes: copy it to <id>.log.1 (replacing the older part) and empty it in place, so
    a running program (launchd and systemd write with append) goes on at the start of the same file. Lines written
    between the copy and the emptying are lost (a moment). True when rotated; never raises."""
    old, tmp = older_log(log), log.with_name(f".{log.name}.1.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        if log.is_symlink() or log.stat().st_size < limit:
            return False
        shutil.copyfile(log, tmp)
        if tmp.stat().st_size < limit:  # another rotation emptied it meanwhile: keep the older part it made
            tmp.unlink()
            return False
        os.replace(tmp, old)
        with open(log, "r+b") as f:
            f.truncate(0)
        mb = max(1, limit // (1024 * 1024))
        at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[orch services {at}] The log reached {mb} MB; earlier lines are in {old.name}.\n")
        return True
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        return False
