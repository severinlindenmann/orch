"""When this computer last started (ORCH-6868). macOS and Linux; None on Windows, where nothing asks yet.

`boot_id` names one start of the computer: compare it to know whether the computer restarted since.
`boot_time` is the moment, to tell what happened before it; a corrected clock may move it a little, so it
never names a start."""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from pathlib import Path


def _sysctl(name: str) -> str:
    return subprocess.run(
        ["/usr/sbin/sysctl", "-n", name],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        stdin=subprocess.DEVNULL,
    ).stdout.strip()


_id: str | None = None  # it cannot change while this process lives


def boot_id() -> str | None:
    """The name of this start of the computer, or None when it cannot be told."""
    global _id
    if _id is None:
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            if sys.platform == "darwin":
                _id = _sysctl("kern.bootsessionuuid") or None
            elif sys.platform.startswith("linux"):
                _id = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    return _id


def boot_time() -> int | None:
    """When this computer last started (seconds), or None when it cannot be told."""
    try:
        if sys.platform == "darwin":
            m = re.search(r"sec = (\d+)", _sysctl("kern.boottime"))
            return int(m.group(1)) if m else None
        if sys.platform.startswith("linux"):
            for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
                if line.startswith("btime "):
                    return int(line.split()[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None
