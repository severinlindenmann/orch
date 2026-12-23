"""Keep it as a key on New ticket (ORCH-3022, the owner picked draft A).

The secret check refuses a new ticket whose text holds a password or token (tickets.no_secret). When that hit
is one value the scrub can cut out of the text, the person may keep it with one click: the value is stored as
a workspace key for the new ticket only (cli_secret.keep_new_key, the path of `orch secret add --ticket`), and
the text says [key <name>] where the value was. The web address or label around the value stays readable.

The value is never written to the ticket, its history, a record, a log or an answer: only the key's name is.
Anything the cut cannot explain (two different values, a stored key's value, a hit the scrub does not hide)
is not offered: the person removes it themselves, as before.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from pathlib import Path

from orch.errors import Refused

MIN_LEN = 8  # keystore.MIN_LEN: a shorter value cannot be kept as a key
MAX_SPOTS = 5  # one value at most this often in the text; more is not offered
NAME_MAX = 24  # a picked name stays short (keystore.PROFILE_RE allows 32)
_HOST_SKIP = frozenset({"www", "api", "app", "hooks", "hook", "webhooks"})
_WORD = re.compile(r"[a-z][a-z0-9-]{1,15}")
_LABEL = re.compile(r"[A-Za-z][\w.-]{1,30}")
_NOT_LABEL = frozenset({"bearer", "basic", "the", "is", "a", "an", "to", "with", "use", "key"})
# the part of a hidden span that stays readable: `Bearer `, and the scheme and user of `scheme://user:pw@`
_KEEP_FRONT = (re.compile(r"(?i)(?:bearer|basic)\s+"), re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^\s/?#@:]*:"))


def _spots(text: str) -> list[tuple[int, int]] | None:
    """(start, end) of each value the phone view's scrub hides in `text` (the one scanner's rules), narrowed
    to the value itself. [] when it hides nothing; None when the spots cannot be told apart."""
    from orch import phone_view

    hidden = phone_view.HIDDEN
    if hidden in text:  # the text holds the scrub's own mark: a cut would be a guess
        return None
    parts = phone_view._scrub_text(text).split(hidden)
    if len(parts) == 1:
        return []
    if len(parts) - 1 > MAX_SPOTS:
        return None
    m = re.fullmatch("(.+?)".join(re.escape(p) for p in parts), text, re.S)
    if m is None:
        return None
    out = []
    for i in range(1, len(parts)):
        start, end = m.span(i)
        for rx in _KEEP_FRONT:
            front = rx.match(text, start, end)
            if front:
                start = front.end()
        if text[start:end].endswith("@") and "://" in text[m.start(i) : start]:
            end -= 1  # the `@` before the host stays
        if end <= start:
            return None
        out.append((start, end))
    return out


def cut(body: dict[str, str]) -> tuple[str, dict[str, list[tuple[int, int]]]] | None:
    """(the value, {field: its spots}) when every value the scrub hides in the body's texts is one and the
    same value; None otherwise."""
    value, where = None, {}
    for field, text in body.items():
        if not isinstance(text, str) or not text:
            continue
        spots = _spots(text)
        if spots is None:
            return None
        for start, end in spots:
            v = text[start:end]
            if value is not None and v != value:
                return None  # two different values: not one key
            value = v
        if spots:
            where[field] = spots
    if value is None or len(value) < MIN_LEN or len(value) > 4096 or any(c in value for c in "\r\n\x00"):
        return (
            None  # a key is one line of 8 characters or more (keystore); a private key block is not offered
        )
    return value, where


def put_name(body: dict[str, str], where: dict[str, list[tuple[int, int]]], name: str) -> dict[str, str]:
    """The body with [key <name>] in each spot."""
    out = dict(body)
    for field, spots in where.items():
        text = body[field]
        for start, end in reversed(spots):
            text = text[:start] + f"[key {name}]" + text[end:]
        out[field] = text
    return out


def _slug(word: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", word.lower()).strip("-")


def _picked(text: str, start: int, end: int) -> str:
    """A short name from what is around the value: the web address (shop.example.com/hook -> shop-hook,
    postgres://bob:pw@db.example.com/app -> db-app), else the label before it (api_key= -> api-key), else
    `key`."""
    line_start = text.rfind("\n", 0, start) + 1
    before = text[line_start:start]
    word_start = start - len(re.split(r"\s", before)[-1])
    after = re.split(r"\s", text[end:], maxsplit=1)[0]
    word = text[word_start:start] + "\x00" + after  # the value as one mark: no name part ever comes from it
    if "://" in word:
        rest = word.split("://", 1)[1]
        netloc = re.split(
            r"[/?#]",
            rest.split("@", 1)[1] if "\x00" in rest.split("@", 1)[0] and "@" in rest else rest,
            maxsplit=1,
        )[0]
        host = netloc.rsplit("@", 1)[-1].split(":")[0].lower()
        labels = [x for x in host.split(".") if x and x not in _HOST_SKIP and "\x00" not in x]
        if len(labels) > 1:
            labels = labels[:-1]  # the ending (.com, .ch) says nothing
        name = _slug(labels[0]) if labels else ""
        tail = rest[rest.index(netloc) + len(netloc) :] if netloc and netloc in rest else ""
        path = re.split(r"[?#]", tail, maxsplit=1)[0]
        segs = [x.lower() for x in path.split("/") if x and "\x00" not in x]
        if segs and _WORD.fullmatch(segs[-1]) and segs[-1] != name:
            name = f"{name}-{segs[-1]}" if name else segs[-1]
        if name:
            return name
    for label in reversed(_LABEL.findall(before)[-2:]):  # `api_key=`, `Authorization: Bearer `
        if label.lower() not in _NOT_LABEL and _slug(label):
            return _slug(label)
    return "key"


def pick_name(root: Path, body: dict[str, str]) -> str | None:
    """The name Keep it as a key offers for this body, free among the keys and profiles; None when the body's
    secret cannot be kept as one key (cut)."""
    from orch import keystore

    found = cut(body)
    if found is None:
        return None
    value, where = found
    field, spots = next(iter(where.items()))
    name = _picked(body[field], *spots[0])
    if not name[:1].isalpha():
        name = "key-" + name
    name = name[:NAME_MAX].strip("-") or "key"
    if keystore.env_denied(name.replace("-", "_").upper(), "env"):
        name = f"{name}-key"
    return _free_name(root, name)


def _free_name(root: Path, name: str) -> str:
    """`name`, or name-2, name-3 ... when a key or a profile has it already."""
    from orch import keystore

    try:
        taken = set(keystore.read_profiles(root)) | {k["name"] for k in keystore.list_keys(root)}
    except Refused:
        taken = set()
    base, n = name, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


# ---------------------------------------------------------------- a key pasted into an answer (ORCH-5203)

# The makes of key an answer is read for, and the name each gets: only a key with a known start (the one
# scanner's own patterns). A password after a label, a web address, a publish link or a login token stays in
# the answer as written (ORCH-4718): nothing here guesses.
ANSWER_NAMES = {
    "api-key": "api-key",
    "github-token": "github-token",
    "gitlab-or-slack-token": "token",
    "api-token": "api-token",
}
# A name that is no key by itself: an AWS key id (its kind is left out above) and a Twilio key SID come with
# a separate secret, so keeping the id alone would hide the wrong half.
_ONLY_AN_ID = re.compile(r"SK[0-9a-f]{32}")


def in_answer(root: Path, text: str) -> tuple[str, str, str] | None:
    """(name, value, the answer with [key <name>] where the value was) when a person's answer holds one key
    of a known make; None when it holds none, or two different ones (then it is saved as written). The answer
    is never refused for it."""
    one = _one_key(text)
    if one is None:
        return None
    value, kind = one
    name = _free_name(root, ANSWER_NAMES[kind])
    return name, value, text.replace(value, f"[key {name}]")


def _one_key(text: str) -> tuple[str, str] | None:
    """(value, kind) of the one key of a known make in `text`, else None."""
    from orch import secretscan

    found: dict[str, str] = {}
    for kind, rx in secretscan.PATTERNS:
        if kind in ANSWER_NAMES:
            for m in rx.finditer(text):
                found.setdefault(m.group(0), kind)
    if len(found) != 1:
        return None
    value, kind = next(iter(found.items()))
    if len(value) < MIN_LEN or len(value) > 4096 or _ONLY_AN_ID.fullmatch(value):
        return None
    if not secretscan._random_piece(value):
        return None  # plain words with a key's start (sk-learn-...) are no key
    return value, kind


def without_answer_key(m: dict, kept: str, cleaned) -> dict | None:
    """A phone's answer message with [key <name>] where the key was, once `kept` (the answer on the ticket)
    is this message's text with that name in the key's place (`cleaned`: what the answer path makes of the
    text): the message to save instead. None for anything else (no key in it, the ticket's answer saved as
    written, or another answer than the one on the ticket, which stays as sent). Like a key kept on the phone, the signed bytes leave the envelope
    (their SHA-256 stays)."""
    from orch import msgsig

    part = "body" if isinstance(m.get("body"), dict) else "answer"
    field = "answer" if part == "body" else "text"
    text = m[part].get(field) if isinstance(m.get(part), dict) else None
    one = _one_key(text) if isinstance(text, str) else None
    if one is None:
        return None
    # the answer may name an older key too: the one is meant that gives exactly the ticket's answer
    names = re.findall(r"\[key [a-z][a-z0-9-]*\]", kept)
    name = next((n for n in names if cleaned(text).replace(one[0], n) == kept), None)
    if name is None:
        return None
    out = {**m, part: {**m[part], field: text.replace(one[0], name)}}
    env = m.get("envelope")
    if isinstance(env, dict):
        e = {key: v for key, v in env.items() if key != "signed"}
        with contextlib.suppress(msgsig.SigError, TypeError, ValueError):
            e["bytes_sha256"] = hashlib.sha256(msgsig.read_envelope(env).signed).hexdigest()
        out["envelope"] = e
    return out


def keep_answer(root: Path, name: str, value: str, ticket: str, who: str) -> bool:
    """Keep the key of an answer for its ticket's helper before the answer is saved. False when it could not
    be kept (no key store here, a damaged file): the answer is then saved as written, never lost."""
    from orch import cli_secret

    try:
        cli_secret.keep_new_key(root, name, "token", value, ticket, who, fresh=True)
    except (Refused, OSError):
        return False
    return True


def drop_answer(root: Path, name: str, ticket: str) -> None:
    """The answer was not saved after all: the key kept for it a moment ago goes again. Best effort."""
    from orch import home as orch_home
    from orch import keystore

    with contextlib.suppress(Refused, OSError):
        with orch_home._key_lock(orch_home.key_dir(root)):
            profiles = keystore.read_profiles(root)
            if profiles.get(name, {}).get("tickets") == [ticket]:
                del profiles[name]
                keystore.write_profiles(root, profiles)
            keystore.remove(root, name)


def take(root: Path, name: str, body: dict[str, str]) -> tuple[dict[str, str], str]:
    """For `orch ticket new --keep-key <name>`: (the body with [key <name>] where the value was, the value),
    or Refused. Every check of the keep runs here, before anything is written (but the ticket id)."""
    from orch import cli_secret, keystore, tickets

    if not keystore.PROFILE_RE.match(name or ""):
        raise Refused(
            "Refused: a key needs a name of lower-case letters, digits and dashes (at most 32), "
            "such as shop-hook."
        )
    if keystore.env_denied(cli_secret.env_name(name), "env"):
        raise Refused(f"Refused: {name} is a name orch does not hand keys in. Choose another name.")
    if name in {k["name"] for k in keystore.list_keys(root) if k["source"] == "workspace"}:
        raise Refused(f"Refused: there is already a key named {name}. Choose another name.")
    if name in keystore.read_profiles(root):
        raise Refused(f"Refused: there is already a profile named {name}. Choose another name.")
    found = cut(body)
    if found is None:
        raise Refused(
            "Refused: orch could not find one password or token to keep in the text. Take it out of the "
            "text yourself and save again."
        )
    value, where = found
    out = put_name(body, where, name)
    try:
        tickets.no_secret(root, out, "ticket")
    except Refused:
        raise Refused(
            "Refused: the text holds more than one password or token. Take them out of the text yourself "
            "and save again."
        ) from None
    return out, value


def store(root: Path, name: str, value: str, ticket: dict, who: str) -> dict:
    """Keep `value` as the key `name` for the new `ticket` (one lock, rolled back on failure) and say so in
    its history (names only). A failure after the ticket was made says the ticket is there but the key is
    not."""
    from orch import cli_secret

    try:
        extra = cli_secret.keep_new_key(root, name, "token", value, ticket["id"], who, fresh=True)
    except Refused as e:
        why = str(e).removeprefix("Refused: ")
        raise Refused(
            f"{ticket['key']} was saved with [key {name}] in its text, but the key was not kept: {why} "
            f"Keep it with: orch secret add {name} --type token --ticket {ticket['key']}"
        ) from None
    cli_secret.ticket_line(root, ticket["id"], name, True, who)
    return extra


USES_LOOKED_AT = 500  # key uses of a ticket per page (record query's own most)
PAGES_LOOKED_AT = 20  # at most this many pages; a key not seen in them shows as not used yet


def last_uses(root: Path, ticket: str, names: list[str]) -> dict[str, str | None]:
    """ORCH-3417: when each key kept for `ticket` was last handed to its helper: the newest key.use line of
    the ticket's runs for that key (by its name or its profile's) that was not refused, or None (not used
    yet).
    Read with the record's own query (the long-running reader's memory, reads.record_query); a record that
    cannot be read answers None for every key, never a guess."""
    from orch import reads

    out: dict[str, str | None] = dict.fromkeys(names)
    after = None
    for _ in range(PAGES_LOOKED_AT):  # newest first, page by page until every key has its newest use
        argv = ["record", "query", "--ticket", ticket, "--kind", "key.use", "--limit", str(USES_LOOKED_AT)]
        try:
            page = reads.record_query(root, [*argv, *(["--after", after] if after else [])])
        except Exception:  # noqa: BLE001 - shown as not used yet; Activity has every use that can be read
            return out
        rows = page.get("items") if isinstance(page, dict) else None
        for e in rows if isinstance(rows, list) else []:
            if not isinstance(e, dict):
                continue
            data = e.get("data") if isinstance(e.get("data"), dict) else {}
            if data.get("refused") or not isinstance(e.get("at"), str):
                continue
            used = e.get("used") if isinstance(e.get("used"), dict) else {}
            for name in (used.get("name"), data.get("profile")):
                if isinstance(name, str) and name in out and out[name] is None:
                    out[name] = e["at"]
        after = page.get("next") if isinstance(page, dict) else None
        if None not in out.values() or not isinstance(after, str):
            break
    return out


# ---------------------------------------------------------------- from the person's own phone (ORCH-3550)

PHONE_NAME = re.compile(r"[a-z][a-z0-9-]{1,23}")  # KeyHints.nameOK on the phone
PHONE_TRIES = 9  # name, name-2 ... name-9: a name another value has is never replaced


def from_phone(root: Path, m: dict, verified: bool) -> dict:
    """ORCH-3550: a text from the person's own paired phone may carry `ext.keep_key` {name, value}
    (the phone's Keep it as a key). The value is stored as a workspace key (for the message's ticket when it
    has one, its helper may use it) and never saved anywhere else. Returns the message to save: without the
    value, with `key_kept` <name> or `key_refused` <code>. Only a verified text from a phone paired with this
    workspace, whose text names [key <name>] and not the value itself; anything else is refused (nothing
    stored, the value still dropped)."""
    from orch import diag, msgtrust

    out, kk = msgtrust.without_kept_key(m)
    if kk is None:
        return m
    frm = str(m.get("from") or "")
    code = _phone_refusal(root, out, kk, frm, verified)
    if code:
        out["key_refused"] = code
        diag.log("relay.key_refused", "warn", root=root, id=str(m.get("id")), sender=frm, code=code)
        if code not in ("not_checked", "not_own_phone"):  # only the person's own phone writes on the ticket
            _refused_line(
                root,
                out.get("ticket") if isinstance(out.get("ticket"), str) else None,
                kk.get("name"),
                f"human:{frm}",
            )
        return out
    name, value = kk["name"], kk["value"]
    who = f"human:{frm}"
    ticket = out.get("ticket") if isinstance(out.get("ticket"), str) else None
    try:
        kept = _store_from_phone(root, name, value, ticket, who)
    except Exception as e:  # noqa: BLE001 - never stops the inbox pull: the value is dropped, the message saved
        out["key_refused"] = "not_stored"
        diag.log(
            "relay.key_refused",
            "warn",
            root=root,
            id=str(m.get("id")),
            sender=frm,
            code="not_stored",
            why=type(e).__name__,
        )
        _refused_line(root, ticket, name, who)
        return out
    if kept != name:  # the name had another value: the text names the one it was kept as
        body = dict(out.get("body") or {})
        body["text"] = str(body.get("text", "")).replace(f"[key {name}]", f"[key {kept}]")
        out["body"] = body
    out["key_kept"] = kept
    diag.log(
        "relay.key_kept", "info", root=root, id=str(m.get("id")), sender=frm, name=kept, ticket=ticket or ""
    )
    return out


def _refused_line(root: Path, ticket: str | None, name, who: str) -> None:
    """The ticket says a key from the phone was not kept (its name only), so [key <name>] points at nothing
    nobody knows about. Best effort."""
    from orch import tickets

    if not ticket or not isinstance(name, str) or not PHONE_NAME.fullmatch(name):
        return
    with contextlib.suppress(Exception):
        tickets.log(root, ticket, f"The key {name} sent from the phone was not kept. Send it again.", who)


def _phone_refusal(root: Path, m: dict, kk: dict, frm: str, verified: bool) -> str | None:
    from orch import relay

    if not verified:
        return "not_checked"
    if m.get("type") != "text" or not frm.startswith("ph_") or relay._paired_phone(root, frm) is None:
        return "not_own_phone"
    name, value = kk.get("name"), kk.get("value")
    if not isinstance(name, str) or not PHONE_NAME.fullmatch(name):
        return "bad_name"
    if not isinstance(value, str) or not MIN_LEN <= len(value) <= 4096 or any(c in value for c in "\r\n\x00"):
        return "bad_value"
    body = m.get("body") if isinstance(m.get("body"), dict) else {}
    text = str(body.get("text") or "")
    if f"[key {name}]" not in text or any(value in x for x in _strings(body)):
        return "text_mismatch"
    return None


def _strings(obj, depth: int = 0):
    """Every string in a JSON value, keys too (depth-limited: a body nests little)."""
    if depth > 20:
        return
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v, depth + 1)


def _store_from_phone(root: Path, name: str, value: str, ticket: str | None, who: str) -> str:
    """Store the value under `name`, or name-2 ... when another value has that name (the same value again is
    the same key: a message the relay handed over twice). Returns the name it is kept as."""
    from orch import cli_secret, keystore
    from orch import home as orch_home

    with orch_home._key_lock(orch_home.key_dir(root)):
        mine = {k["name"] for k in keystore.list_keys(root) if k["source"] == "workspace"}
        for n in range(1, PHONE_TRIES + 1):
            cand = name if n == 1 else f"{name}-{n}"
            if cand in mine:
                if keystore.get_value(root, cand) != value:
                    continue
                if ticket:
                    cli_secret.keep_for_ticket(root, cand, ticket, who)
                return cand
            if ticket:
                cli_secret.keep_new_key(root, cand, "token", value, ticket, who, fresh=True)
                cli_secret.ticket_line(root, cli_secret._ticket_id(root, ticket), cand, True, who)
            else:
                keystore.add(root, cand, "token", value)
            return cand
    raise Refused(f"Refused: the names {name} to {name}-{PHONE_TRIES} all hold other keys.")
