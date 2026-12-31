from __future__ import annotations

import errno
import json
import sys


class Refused(Exception):
    """An action orch refuses; the message is plain words. Exit code 2. `hint`: the command that works, for
    the command line only (printed as `Next: ...`, ORCH-4719): the message itself is also shown to people on
    the dashboard and the phone."""

    hint = ""

    def __init__(self, *args, hint: str = ""):
        super().__init__(*args)
        if hint:
            self.hint = hint


class LockBusy(Refused):
    """A lock another writer holds right now (a ticket, a run, a sync step): the same step works again a
    moment later, so a reader that retries later (the relay inbox, ORCH-3710) never drops the work."""


class Taken(Refused):
    """Another helper has a shared thing right now (`orch lock`): `take` waits, `free` has nothing to do.
    Not a fault, so it is not counted among the refusals that get reported (ORCH-6152, ORCH-6247)."""


class SecretFound(Refused):
    """`orch secret scan` found something: the answer to what was asked, not a blocked command, so it is not
    counted among the refusals that get reported (ORCH-6745)."""


class SecretInTicket(Refused):
    """The secret check refused a ticket's own text (ORCH-3003). The message adds the way to keep the value as
    a key (the CLI words); `plain` is the refusal alone, for a page that offers Keep it as a key itself."""

    def __init__(self, plain: str, hint: str):
        super().__init__(f"{plain} {hint}")
        self.plain = plain


_DISK_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
_DISK_FULL_WINDOWS = {39, 112}  # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL


def disk_full(e: BaseException) -> Refused | None:
    """The plain sentence for a write that found no space left (or a used up disk quota); None for any other
    error. For the edges that answer a person: the writers just raise, their temp files and locks go first."""
    if not isinstance(e, OSError):
        return None
    if str(e.strerror or "").startswith(
        "No usable temporary directory"
    ):  # Python found no folder to write in
        return Refused(
            "orch could not write a temporary file in any folder. The disk is probably full: free some space "
            "(empty the trash, delete large files you no longer need), then try again."
        )
    if e.errno not in _DISK_FULL and getattr(e, "winerror", None) not in _DISK_FULL_WINDOWS:
        return None
    return Refused(
        "The disk is full, so orch could not save this. Free some disk space (empty the trash, delete large "
        "files you no longer need), then try again."
    )


def addon_failed(e: OSError) -> int:
    """For an add-on's own program (its `__main__`), when a command ended in a file error: a full disk is the
    core's plain sentence and exit 2, as `orch` itself answers. An add-on's command is its own program, so
    the core's edge never sees its errors (ORCH-5423). Any other error goes on as before."""
    full = disk_full(e)
    if full is None:
        raise e
    print(f"Refused: {full}", file=sys.stderr)
    if "--json" in sys.argv:
        print(json.dumps({"error": str(full)}, ensure_ascii=False))
    return 2
