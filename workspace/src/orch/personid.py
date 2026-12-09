"""People by a stable sign-in id, shown by their current name (ORCH-3473).

A person who signs in to the dashboard acts under the id of the sign-in, not under their name:

    human:pw.p_1a2b3c4d5e6f        a password person of this workspace (orch.signin, `p_` + 12 random hex)
    human:relay.rp_k3f9q2m1xa0b7c5d a person the relay signed in (the relay's fixed id, `rp_` + 16 random)

The files keep the id; pages and the terminal show the person's current name, so a rename shows everywhere at
once and two people with the same name stay two people. The id is only a label: what acts is the browser's
session, and the dashboard takes the id from the session record on the server, never from the request.

Old entries that hold a name (`human:Severin Lindenmann`, `human:lume`) stay as they are and read as written.
`agent:<tool>` and the person list's own ids (`human:pr_…`, orch.people) are unchanged.

One rule for every part of orch (core and add-ons):
- `clean_name`: a person's name, letters of any language (Jürg Müller), digits, spaces and . _ @ ' -,
  1 to 40 long; never the shape of an id (a name can never read as someone else's id).
- `valid_actor`: what may stand in a `by` field: `agent:` or `human:` plus 1 to 64 of the same characters.

The names of sign-in ids are kept in `.orch/local/person-names.json` (this computer only, never synced),
written when the person uses the dashboard, so a name stays readable after the person is gone. A password
person's name is read from the sign-in list first, so an admin's rename shows at once.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
import unicodedata
from pathlib import Path

NAME_MAX = 40
LABEL_MAX = 64
SCHEMA = "orch.person-names/1"
MAX_NAMES = 500

# a by field: agent:/human: plus letters of any language, digits, space and . _ @ ' - (the ORCH-3473 rule)
ACTOR_RE = re.compile(r"(agent|human):(?! )[\w .@'-]{1,64}(?<! )")
# for JSON schemas (contracts): any printable character but < > (a tolerant reader of what was written)
ACTOR_PATTERN = r"^(agent|human):[^\u0000-\u001f\u007f-\u009f<>\u2028\u2029]{1,64}$"

DOORS = {"password": "pw", "relay": "relay"}
_PW_ID = re.compile(r"p_[a-f0-9]{12}")
_RELAY_ID = re.compile(r"rp_[A-Za-z0-9_-]{4,64}")
SIGNIN_LABEL_RE = re.compile(r"pw\.p_[a-f0-9]{12}|relay\.rp_[A-Za-z0-9_-]{4,57}")
# what a name may never look like: one of orch's ids for people, phones and browsers
_ID_SHAPED = re.compile(r"(?i)(?:pw\.|relay\.)?(?:pr|ph|br|rp|p)_[A-Za-z0-9_-]+")


class BadName(ValueError):
    pass


def clean_name(value) -> str:
    """One short plain name: letters of any language, digits, spaces and . _ @ ' -; 1 to 40 long. Other
    characters are dropped, spaces folded. Refused (BadName) when nothing is left or it looks like an id."""
    if not isinstance(value, str):
        raise BadName("Type a name.")
    value = unicodedata.normalize("NFC", value)
    kept = "".join(ch for ch in value if ch.isalnum() or ch in " ._@'-")
    name = " ".join(kept.split())[:NAME_MAX].strip()
    if not name:
        raise BadName("Type a name.")
    if _ID_SHAPED.fullmatch(name):
        raise BadName("That looks like an id, not a name. Type the person's name.")
    return name


# capitals whose small letter looks like another Latin letter: mapped by their own look, before casefold
_LOOKALIKE_CAPITALS = str.maketrans(dict(zip("ΗΝΥΙ", "HNYI", strict=True)))
# letters of other scripts that look like Latin ones (after casefold): two names that differ only here are one
_LOOKALIKE = str.maketrans(
    {
        **dict(zip("аеорсухіјѕԁӏһвкмнт", "aeopcyxijsdlhbkmht", strict=True)),  # Cyrillic
        **dict(zip("οανρτικβεζημυχ", "oavptikbeznmux", strict=True)),  # Greek
    }
)


def name_key(name) -> str:
    """What two names are compared on so look-alikes count as the same name (security review ORCH-3473):
    compatibility forms (fullwidth letters), accents, case, look-alike Cyrillic and Greek letters and spaces
    do not count. Only for comparing; never shown or stored."""
    if not isinstance(name, str):
        return ""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).translate(_LOOKALIKE_CAPITALS)
    s = s.casefold().translate(_LOOKALIKE)
    return " ".join(s.split())


def not_an_id(name) -> str:
    """`name` when it may follow `human:` as a plain name, else "": a name stored before the one rule (a
    phone's, an old profile) that has the shape of an id would read as that person on every page."""
    return name if isinstance(name, str) and not _ID_SHAPED.fullmatch(name.strip()) else ""


def valid_actor(by) -> bool:
    """`by` may be written: agent:<tool> or human:<name or id> under the shared rule."""
    return isinstance(by, str) and bool(ACTOR_RE.fullmatch(unicodedata.normalize("NFC", by)))


def login_actor(user) -> str:
    """`human:<computer login>` for a caller that names nobody (cleaned to the rule, never empty)."""
    raw = unicodedata.normalize("NFC", user) if isinstance(user, str) else ""
    name = re.sub(r"[^\w.@'-]", "_", raw)[:LABEL_MAX]
    return "human:" + (name or "user")


def signin_label(door, pid) -> str | None:
    """The label a sign-in acts under (`pw.p_…`, `relay.rp_…`), or None for anything that is not a well-formed
    id of a password or relay sign-in."""
    if door == "password" and isinstance(pid, str) and _PW_ID.fullmatch(pid):
        return "pw." + pid
    if door == "relay" and isinstance(pid, str) and _RELAY_ID.fullmatch(pid):
        label = "relay." + pid
        return label if len(label) <= LABEL_MAX else None
    return None


def signin_actor(door, pid) -> str | None:
    label = signin_label(door, pid)
    return "human:" + label if label else None


def label_of(by) -> str | None:
    """The sign-in label in `human:pw.…` / `human:relay.…` (or a bare label), else None."""
    if not isinstance(by, str):
        return None
    s = by[6:] if by.startswith("human:") else by
    return s if SIGNIN_LABEL_RE.fullmatch(s) else None


# ------------------------------------------------------------------ the names of sign-in ids


def path(root: Path) -> Path:
    return Path(root) / ".orch" / "local" / "person-names.json"


def _read(root: Path) -> dict[str, str]:
    try:
        doc = json.loads(path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    names = doc.get("names") if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None
    out: dict[str, str] = {}
    for k, v in (names if isinstance(names, dict) else {}).items():
        if isinstance(k, str) and SIGNIN_LABEL_RE.fullmatch(k) and isinstance(v, str):
            with contextlib.suppress(BadName):
                out[k] = clean_name(v)
    return out


_SEEN: dict[tuple[str, str], str] = {}
_SEEN_LOCK = threading.Lock()


def remember(root: Path, label, name) -> None:
    """Keep the current name of a sign-in id (called when the person uses the dashboard). Writes only when the
    name is new or changed. Never raises."""
    try:
        if not isinstance(label, str) or not SIGNIN_LABEL_RE.fullmatch(label):
            return
        name = clean_name(name)
        key = (str(Path(root)), label)
        with _SEEN_LOCK:
            if _SEEN.get(key) == name:
                return
        from orch import tickets

        with tickets._locked(Path(root), "person-names"):
            names = _read(root)
            if names.get(label) != name:
                names.pop(label, None)
                names[label] = name
                while len(names) > MAX_NAMES:  # the oldest first
                    names.pop(next(iter(names)))
                _write(root, names)
        with _SEEN_LOCK:
            _SEEN[key] = name
    except Exception:  # noqa: BLE001 - a name that can't be kept reads as the id, nothing breaks
        return


def _write(root: Path, names: dict[str, str]) -> None:
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp-person-names-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"schema": SCHEMA, "names": names}, f, indent=1, ensure_ascii=False)
            f.write("\n")
        from orch import procs

        procs.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def names(root: Path | None) -> dict[str, str]:
    """{sign-in label: current name} for everyone who signed in here: the kept names, with a password person's
    name from the sign-in list on top (a rename there shows at once)."""
    if root is None:
        return {}
    out = _read(root)
    try:
        from orch import signin

        for p in signin.people(root):
            label = signin_label("password", p.get("id"))
            if label:
                with contextlib.suppress(BadName):
                    out[label] = clean_name(p.get("name"))
    except Exception:  # noqa: BLE001 - no sign-in list: the kept names only
        pass
    return out


def show(root: Path | None, by) -> str | None:
    """The current name for a `human:pw.…` / `human:relay.…` actor, None for anything else or an id nobody
    knows here (the caller shows it as written)."""
    label = label_of(by)
    return names(root).get(label) if label else None
