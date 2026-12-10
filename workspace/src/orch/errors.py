class Refused(Exception):
    """An action orch refuses; the message is plain words. Exit code 2."""


class LockBusy(Refused):
    """A lock another writer holds right now (a ticket, a run, the sync gate): the same step works again a
    moment later, so a reader that retries later (the relay inbox, ORCH-3710) never drops the work."""


class SecretInTicket(Refused):
    """The secret check refused a ticket's own text (ORCH-3003). The message adds the way to keep the value as
    a key (the CLI words); `plain` is the refusal alone, for a page that offers Keep it as a key itself."""

    def __init__(self, plain: str, hint: str):
        super().__init__(f"{plain} {hint}")
        self.plain = plain
