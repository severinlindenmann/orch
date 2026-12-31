"""A time limit for one command of run.sh (ORCH-6848): limit.py <seconds> <marker> <command...>

macOS has no `timeout`, and ending only the command would leave its children (winvm runs ssh) holding the pipe, so
the command gets its own process group and the whole group is ended. A command ended here leaves the file <marker>
and exits 124: run.sh goes by the file, because a command can exit 124 by itself. With no time left, nothing starts.
"""

import os
import signal
import subprocess
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    seconds, marker, command = float(argv[0]), Path(argv[1]), argv[2:]
    if seconds <= 0:
        marker.touch()
        return 124
    proc = subprocess.Popen(command, start_new_session=True)

    def end() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    def stopped(signum, _frame) -> None:  # run.sh was stopped: the command goes with it
        end()
        sys.exit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stopped)
    try:
        rc = proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        end()
        marker.touch()
        return 124
    return rc if rc >= 0 else 128 - rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
