"""Connection and key cards in Chat (ORCH-4590, draft E screen 12): a password or key a helper made is kept in
the key store of this workspace (outside the workspace, like every key), and the chat holds only a card with a
reference to it. The person's signed-in dashboard session asks for the value on Show or Copy; nothing else
ever reads it back (no command prints it to a helper or a terminal).

One file per card: `<guarded orch home>/keys/<workspace>/chat/<id>.json` (0600, folder 0700, written as the
key store writes: new file + rename). The value is in every value hider at once (keystore.all_needles ->
needles), so a log, a run's screen, a diagnose report or a chat text that holds it is hidden or refused.

States: ready (the value is kept), ended (its time ran out, or the helper ended it: the value is gone),
deleted (the person deleted it; Undo brings it back for UNDO_S seconds, after that the value is gone for
good). A value whose time is over goes when its card is read, and at the next background pass
(`settle`, ORCH-4845) when nobody opens the chat."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import secrets
import time
from pathlib import Path

from orch.errors import Refused

SCHEMA = "orch.chat-key/1"
ID_RE = re.compile(r"ck_[0-9a-f]{16}")
KINDS = ("screen", "login", "key")  # the card's picture: a remote screen, a sign-in, a key
UNDO_S = 60  # Undo after Delete: the value stays this long, then it is gone for good
MAX_ROWS = 4
LABEL_MAX = 24
ROW_MAX = 300
TITLE_MAX = 80
VALUE_MIN = 8  # as the key store: a shorter value would garble normal text when it is hidden
VALUE_MAX = 4096
CARD_FIELDS = (
    "kind",
    "id",
    "card",
    "title",
    "rows",
    "label",
    "used_by",
    "until",
    "added_by",
)  # what a card shows
NO_CARD = "There is no such card. It may have been made on another computer."


# ------------------------------------------------------------------------------------------ the store


def _dir(root: Path, create: bool) -> Path | None:
    from orch import home as orch_home
    from orch import keystore

    d = orch_home.key_dir(root) if create else keystore._existing_dir(root)
    if d is None:
        return None
    c = d / "chat"
    if create:
        orch_home._private_dir(c, d.parent)
    elif not c.is_dir():
        return None
    return c


def _id(cid) -> str:
    if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
        raise Refused(NO_CARD)
    return cid


def _read(p: Path) -> dict | None:
    from orch import keystore

    try:
        raw = keystore._read(p, 64 * 1024)  # the key store's rights check: a loose file is refused
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refused("A card in the key store is unreadable.") from None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("id") != p.stem:
        raise Refused("A card in the key store is unreadable.")
    return doc


def _write(d: Path, doc: dict) -> None:
    from orch import home as orch_home

    orch_home._write_private(d / f"{doc['id']}.json", json.dumps(doc, indent=2) + "\n")


@contextlib.contextmanager
def _lock(d: Path):
    from orch import home as orch_home

    with orch_home._file_lock(d, "chat.lock"):
        yield


def _settle(doc: dict, now: float) -> bool:
    """Drop a value whose time is over: its connection ended, or its Undo time after Delete passed. True when
    the card changed (the caller writes it)."""
    if "value" not in doc:
        return False
    if doc.get("deleted_at") and now - float(doc["deleted_at"]) >= UNDO_S:
        del doc["value"]
        return True
    if doc.get("until") and now >= float(doc["until"]) and not doc.get("deleted_at"):
        del doc["value"]
        doc["ended_at"] = float(doc["until"])
        return True
    return False


def settle(root: Path, now: float | None = None) -> int:
    """Drop every kept value whose time is over, read or not; how many went. The helper watcher's pass
    (tend.run) and every pass of the background scheduler call it, so a value never stays only because its
    chat is not opened again."""
    n = 0
    with contextlib.suppress(Refused, OSError):
        d = _dir(root, create=False)
        for p in sorted(d.glob("ck_*.json")) if d else []:
            with contextlib.suppress(Refused, OSError):  # one unreadable card never keeps the others
                had = "value" in (_read(p) or {})
                _, doc = _load(root, p.stem, now)
                n += had and "value" not in (doc or {})
    return n


def state(doc: dict | None) -> str:
    if not doc:
        return "gone"
    if doc.get("deleted_at"):
        return "deleted"
    if "value" not in doc:
        return "ended"
    return "ready"


def _load(root: Path, cid: str, now: float | None = None) -> tuple[Path | None, dict | None]:
    """(folder, card) with an over-time value dropped first (written back), or (None, None) when there is
    none."""
    d = _dir(root, create=False)
    if d is None:
        return None, None
    p, now = d / f"{_id(cid)}.json", time.time() if now is None else now
    doc = _read(p)
    if doc is not None and _settle(dict(doc), now):
        with _lock(d):  # read again inside the lock: a Delete or Undo in between is kept
            doc = _read(p)
            if doc is not None and _settle(doc, now):
                _write(d, doc)
    return d, doc


# ------------------------------------------------------------------------------------- making a card


def _until(root: Path, text: str | None, now: float) -> float | None:
    """--until: a time today ("18:00", in the workspace's time zone) or a full date and time; must be in the
    future."""
    from orch import chat

    if not text:
        return None
    text = text.strip()
    tz = chat.tz_of(root)
    try:
        if re.fullmatch(r"\d{1,2}:\d{2}", text):
            h, m = (int(x) for x in text.split(":"))
            at = dt.datetime.fromtimestamp(now, tz).replace(hour=h, minute=m, second=0, microsecond=0)
        else:
            at = dt.datetime.fromisoformat(text)
            if at.tzinfo is None:
                at = at.replace(tzinfo=tz)
    except ValueError:
        raise Refused(
            f"'{text}' is not a time. Use e.g. --until 18:00 or --until 2026-12-21T09:00."
        ) from None
    when = at.timestamp()
    if when <= now:
        raise Refused("--until is in the past. Give a time that is still to come.")
    return when


def _rows(rows: list[str]) -> list[list[str]]:
    out = []
    for r in rows or []:
        label, sep, value = str(r).partition("=")
        label, value = " ".join(label.split()), value.strip()
        if not sep or not label or not value:
            raise Refused('A row is "Label=value", e.g. --row "Address=vnc://test-machine:5901".')
        if len(label) > LABEL_MAX or len(value) > ROW_MAX or "\n" in value:
            raise Refused(
                f"A row's label has at most {LABEL_MAX} characters"
                f" and its value one line of at most {ROW_MAX}."
            )
        out.append([label, value])
    if len(out) > MAX_ROWS:
        raise Refused(f"A card has at most {MAX_ROWS} rows next to the hidden one.")
    return out


def _shows(value: str, texts: list) -> bool:
    """The value inside a shown text, as written, URL-decoded, in another case or with spaces taken out."""
    from urllib.parse import unquote

    def forms(x: str) -> set[str]:
        x = str(x or "")
        return {x, unquote(x), x.lower(), unquote(x).lower(), "".join(unquote(x).split()).lower()}

    want = {value, value.lower()}
    return any(w in f for t in texts for f in forms(t) for w in want)


def keep(
    root: Path,
    title: str,
    value: str,
    kind: str = "login",
    rows: list[str] | None = None,
    label: str | None = None,
    until: str | None = None,
    used_by: str | None = None,
    by: str = "helper",
) -> dict:
    """Keep `value` (a password or key the caller made) in the key store and return the card's id. Only the
    hidden value is secret: the title, the rows and "used by" are shown as they are and are checked for
    secrets like every chat text (a password in an address is refused)."""
    from orch import tickets

    now = time.time()
    title = " ".join(str(title or "").split())
    if not title or len(title) > TITLE_MAX:
        raise Refused(f"A card's title has 1 to {TITLE_MAX} characters.")
    if kind not in KINDS:
        raise Refused("--kind is screen, login or key.")
    value = (value or "").removesuffix("\n").removesuffix("\r")
    if "\n" in value or "\r" in value or "\x00" in value:
        raise Refused("The value is one line. Give it on stdin.")
    if not VALUE_MIN <= len(value) <= VALUE_MAX:
        raise Refused(
            f"The value has {VALUE_MIN} to {VALUE_MAX} characters"
            " (a shorter one cannot be hidden safely in records)."
        )
    label = " ".join(str(label or ("Key" if kind == "key" else "Password")).split())
    if not label or len(label) > LABEL_MAX:
        raise Refused(f"--secret-label has 1 to {LABEL_MAX} characters.")
    used_by = " ".join(str(used_by or "").split()) or None
    if used_by and len(used_by) > ROW_MAX:
        raise Refused(f"--used-by has at most {ROW_MAX} characters.")
    shown = {
        "title": title,
        "rows": _rows(rows or []),
        "label": label,
        **({"used_by": used_by} if used_by else {}),
    }
    if _shows(value, [title, label, used_by, *(c for r in shown["rows"] for c in r)]):
        raise Refused("The hidden value is also in the card's shown text. Take it out of the title and rows.")
    tickets.no_secret(root, shown, "Chat card")
    doc = {
        "schema": SCHEMA,
        "id": "ck_" + secrets.token_hex(8),
        "kind": kind,
        **shown,
        "value": value,
        "made_at": now,
        "made_by": by,
        **({"until": _until(root, until, now)} if until else {}),
    }
    d = _dir(root, create=True)
    with _lock(d):
        _write(d, doc)
    return {"id": doc["id"], "ref": "connection:" + doc["id"]}


# ------------------------------------------------------------------------------------- the card in Chat


def card(root: Path, cid: str) -> dict | None:
    """What a chat message keeps of a card (never the value): {kind: connection, id, card, title, rows, label,
    used_by?, until?}; None when there is no such card or it is not ready."""
    with contextlib.suppress(Refused, OSError):
        _, doc = _load(root, cid)
        if state(doc) == "ready":
            return {
                "kind": "connection",
                "id": doc["id"],
                "card": doc["kind"],
                "title": doc["title"],
                "rows": doc["rows"],
                "label": doc["label"],
                **({"used_by": doc["used_by"]} if doc.get("used_by") else {}),
                **({"until": int(doc["until"])} if doc.get("until") else {}),
            }
    return None


def live(root: Path, ref: dict, now: float | None = None) -> dict:
    """The card of a chat message with its state now (ready, ended, deleted, gone) and when it ended or was
    deleted; read on every Chat read, never with the value."""
    out = {k: ref[k] for k in CARD_FIELDS if k in ref}
    try:
        _, doc = _load(root, str(ref.get("id") or ""), now)
    except (Refused, OSError):
        doc = None
    out["state"] = state(doc)
    if doc and doc.get("ended_at"):
        out["ended_at"] = int(doc["ended_at"])
    if doc and doc.get("deleted_at"):
        out["deleted_at"] = int(doc["deleted_at"])
        if "value" in doc:
            out["undo_until"] = int(float(doc["deleted_at"]) + UNDO_S)
    return out


# ------------------------------------------------------------------------------------------ the person


def _history(root: Path, who: str, line: str, strict: bool = False) -> None:
    """A line in the Chat ticket's history. strict (Show and Copy): no line, no value."""
    from orch import tickets

    gid = tickets.general_id(root)
    try:
        if not gid:
            raise Refused("There is no Chat yet.")
        tickets.apply_op(root, gid, lambda t: tickets.add_history(t, who, line), by=who)
    except (Refused, OSError):
        if strict:
            raise Refused(
                "orch could not write this in the Chat's history, so it shows nothing. Try again."
            ) from None


def _who_name(who: str) -> str:
    return who.split(":", 1)[-1] or "You"


def reveal(root: Path, cid: str, how: str, who: str) -> str:
    """The value, for the person's own Show or Copy in the dashboard (renew.person_only checked by the
    caller). Each one is a line in the Chat ticket's history, with the card's title only."""
    if how not in ("show", "copy"):
        raise Refused("Show or copy.")
    _, doc = _load(root, cid)
    st = state(doc)
    if st != "ready":
        raise Refused(
            {
                "gone": NO_CARD,
                "ended": "This connection has ended."
                " Its password no longer works and is gone from the key store.",
                "deleted": "This was deleted from the key store.",
            }[st]
        )
    verb = "showed" if how == "show" else "copied"
    _history(
        root,
        who,
        f'{_who_name(who)} {verb} the {doc["label"].lower()} of the chat card "{doc["title"]}".',
        strict=True,
    )
    return doc["value"]


def delete(root: Path, cid: str, who: str, undo: bool = False) -> dict:
    """Delete (the value stays UNDO_S seconds for Undo, then it is gone) or Undo a delete."""
    d = _dir(root, create=False)
    if d is None:
        raise Refused(NO_CARD)
    now = time.time()
    with _lock(d):
        doc = _read(d / f"{_id(cid)}.json")
        if doc is None:
            raise Refused(NO_CARD)
        _settle(doc, now)
        if undo:
            if not doc.get("deleted_at"):
                raise Refused("This card was not deleted.")
            if "value" not in doc:
                raise Refused("Too late to undo: the value is gone for good.")
            del doc["deleted_at"]
            if doc.get("until") and now >= float(doc["until"]):
                del doc["value"]
                doc["ended_at"] = float(doc["until"])
        else:
            if doc.get("deleted_at"):
                return {"id": cid, "state": "deleted"}
            doc["deleted_at"] = now
        _write(d, doc)
    _history(
        root,
        who,
        f"{_who_name(who)} {'put back' if undo else 'deleted'} the {doc['label'].lower()} of the chat card "
        f'"{doc["title"]}" {"in" if undo else "from"} the key store.',
    )
    return {"id": cid, "state": state(doc)}


def end(root: Path, cid: str, who: str) -> dict:
    """The connection is over (the helper closed it): the value is dropped now and the card says Ended."""
    d = _dir(root, create=False)
    if d is None:
        raise Refused(NO_CARD)
    with _lock(d):
        doc = _read(d / f"{_id(cid)}.json")
        if doc is None:
            raise Refused(NO_CARD)
        ended = "value" in doc
        if ended:
            del doc["value"]
            doc["ended_at"] = time.time()
            _write(d, doc)
    if ended:  # a line on the Chat ticket: the page reads the Chat again and the card says Ended
        _history(
            root,
            who,
            f'The connection "{doc["title"]}" ended; its {doc["label"].lower()} is gone from the key store.',
        )
    return {"id": cid, "state": state(doc)}


def needles(root: Path) -> dict[str, str]:
    """Every kept value, for output hiding and the secret scan (keystore.all_needles). Reads only: it runs
    inside every writer, so it never takes the lock or writes; a value whose time is over stays hidden until a
    read of its card or `settle` drops it."""
    out: dict[str, str] = {}
    with contextlib.suppress(Refused, OSError):
        d = _dir(root, create=False)
        if d is None:
            return out
        for p in sorted(d.glob("ck_*.json")):
            with contextlib.suppress(Refused, OSError):
                doc = _read(p)
                if doc and isinstance(doc.get("value"), str) and len(doc["value"]) >= VALUE_MIN:
                    out[f"chat-{doc['id']}"] = doc["value"]
    return out
