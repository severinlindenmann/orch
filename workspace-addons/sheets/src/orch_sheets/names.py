"""The one way every sheets command finds a sheet by the name a person or helper typed, and says who made a change
(ORCH-3872). `orch sheets get|set|range|history|share|unshare|pull` and `orch sheets chart` all go through here, so a
name that works for one works for all, and an unknown name or author is refused with the same words."""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

from . import store


class NotFound(LookupError):
    """No sheet, or more than one, answers to that name. The message says which sheets there are."""


class BadActor(ValueError):
    """The name given for who made the change does not follow the rule."""


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip().casefold()


def sheet(root: Path, name: str) -> dict:
    """The sheet (store entry: id, title, path, rev, ticket ...) a typed name means, tried in this order: its id,
    the id made from the name ('Travel Budget' -> travel-budget), its title, its file name ('budget.xlsx' or
    'sheets/budget.xlsx'). Refused (NotFound) when none or several answer."""
    name = name if isinstance(name, str) else ""
    sheets = store.list_sheets(Path(root))
    by_id = {s["id"]: s for s in sheets}
    for sid in (name, store.slug(name) if name.strip() else ""):
        if sid and store.ID_RE.match(sid) and sid in by_id:
            return by_id[sid]
    want = _fold(name)
    if want:
        for key in (
            lambda s: _fold(s["title"]),
            lambda s: _fold(Path(s["path"]).name),
            lambda s: _fold(Path(s["path"]).stem),
            lambda s: _fold(s["path"]),
        ):
            hits = [s for s in sheets if key(s) == want]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                ids = ", ".join(s["id"] for s in hits)
                raise NotFound(f"More than one sheet is called {name}: {ids}. Use one of these names.")
    known = ", ".join(s["id"] for s in sheets) or "none yet"
    raise NotFound(f"There is no sheet called {name}. Sheets here: {known}.")


# The one rule for who did something is orch core's (orch.personid, ORCH-3473): agent:<tool> or human:<name or
# sign-in id>, letters of any language. This copy only serves an install without the core next to it; a core test
# keeps it equal to the core's.
_ACTOR_RULE = re.compile(r"(agent|human):(?! )[\w .@'-]{1,64}(?<! )")
_LINK_RULE = re.compile(r"link:[A-Za-z0-9_.@ -]{1,64}")


def valid_actor(who) -> bool:
    """`who` may be written as who did something (the core's rule)."""
    try:
        from orch import personid
    except ImportError:
        return isinstance(who, str) and bool(_ACTOR_RULE.fullmatch(unicodedata.normalize("NFC", who)))
    return personid.valid_actor(who)


def login_actor(user) -> str:
    """`human:<computer login>` cleaned to the core's rule (umlauts kept), never empty."""
    try:
        from orch import personid
    except ImportError:
        name = re.sub(r"[^\w.@'-]", "_", user if isinstance(user, str) else "")[:64]
        return "human:" + (name or "user")
    return personid.login_actor(user)


def actor(explicit: str | None) -> str:
    """Who makes this change: the --by given (checked: the core's rule, or link:<name> for someone on a shared
    link), else the helper of this run (agent:<tool>), else the person logged in to this computer."""
    if explicit:
        if not (_LINK_RULE.fullmatch(explicit) or valid_actor(explicit)):
            raise BadActor(f"'{explicit}' is not a valid name for who made the change.")
        return explicit
    agent = os.environ.get("ORCH_AGENT")
    if os.environ.get("ORCH_RUN") or agent:
        return "agent:" + (re.sub(r"[^A-Za-z0-9_.@-]", "_", agent or "helper")[:64] or "helper")
    try:
        import getpass

        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return login_actor(user)
