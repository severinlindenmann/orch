"""The one "needs a look" rule (R4.3): the page's health column and cards and the check-up finder both ask here.
A skill needs a look when it was used at least LOOK_MIN_USES times and LOOK_SHARE of those uses failed or were
refused; a key or connection needs a look at its first refusal."""

LOOK_MIN_USES = 3
LOOK_SHARE = 0.2


def needs_look(kind, uses, failed, refused) -> bool:
    bad = failed + refused
    if kind in ("key", "mcp") and refused > 0:
        return True
    return uses >= LOOK_MIN_USES and bad >= 1 and bad / uses >= LOOK_SHARE
