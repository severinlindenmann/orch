"""The one "needs a look" rule over the counts of `orch record counts` (R4.3): the list of what helpers used
and the health check that proposes fixes both ask here, and they are pages of different add-ons (ORCH-4795).
A skill needs a look when it was used at least LOOK_MIN_USES times and LOOK_SHARE of those uses failed or were
refused; a key or connection needs a look at its first refusal."""

LOOK_MIN_USES = 3
LOOK_SHARE = 0.2


def needs_look(kind, uses, failed, refused) -> bool:
    bad = failed + refused
    if kind in ("key", "mcp") and refused > 0:
        return True
    return uses >= LOOK_MIN_USES and bad >= 1 and bad / uses >= LOOK_SHARE
