class Refused(Exception):
    """An action orch refuses; the message is plain words. Exit code 2."""


class SecretInTicket(Refused):
    """The secret check refused a ticket's own text (ORCH-3003). The message adds the way to keep the value as
    a key (the CLI words); `plain` is the refusal alone, for a page that offers Keep it as a key itself."""

    def __init__(self, plain: str, hint: str):
        super().__init__(f"{plain} {hint}")
        self.plain = plain
