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


class SecretInTicket(Refused):
    """The secret check refused a ticket's own text (ORCH-3003). The message adds the way to keep the value as
    a key (the CLI words); `plain` is the refusal alone, for a page that offers Keep it as a key itself."""

    def __init__(self, plain: str, hint: str):
        super().__init__(f"{plain} {hint}")
        self.plain = plain
