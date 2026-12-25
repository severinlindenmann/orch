import errno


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
    """Another helper has a shared thing right now (`orch lock`): the answer is to wait, not a fault, so it
    is not counted among the refusals that get reported (ORCH-6152)."""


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
    if e.errno not in _DISK_FULL and getattr(e, "winerror", None) not in _DISK_FULL_WINDOWS:
        return None
    return Refused(
        "The disk is full, so orch could not save this. Free some disk space (empty the trash, delete large "
        "files you no longer need), then try again."
    )
