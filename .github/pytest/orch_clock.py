"""The suites at a fake clock (clock.yml, scripts/at-clock.sh): each test process has its own faketime lock.

libfaketime 0.9.10 (Ubuntu's) makes one shared semaphore in the first process it loads into and hands it to
every child through FAKETIME_SHARED. Every stat() in every process then waits on that one semaphore. A child
killed between its wait and its post (a subprocess timeout kills with SIGKILL) leaves it taken for good: from
then on every process of the run hangs at its next stat (ORCH-3225: the workspace part at 23:59:40 hit its
11 minute limit, every xdist worker stuck in a git child, a wall of setup errors).

A plain offset (at-clock's FAKETIME="-83315") never needs the shared state: it is only there for the start-at
and speed modes. So each pytest process (the controller and every xdist worker; PYTEST_PLUGINS loads this in
each) drops the variable before it starts anything: its children then make their own semaphore, and a killed
child can only block its own children. at-clock.sh also sets FAKETIME_DISABLE_SHM, which newer libfaketime
honours directly.
"""

from __future__ import annotations

import os


def drop_shared_lock(env=os.environ) -> bool:
    """Forget the inherited shared libfaketime lock (only under libfaketime). True when one was dropped."""
    if "faketime" not in env.get("LD_PRELOAD", ""):
        return False
    return env.pop("FAKETIME_SHARED", None) is not None


drop_shared_lock()
