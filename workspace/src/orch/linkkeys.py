"""A publish link never loses its key in the workspace that reads it (ORCH-6867).

A ticket file keeps a shared link without its key (R5.1, tickets.drop_link_keys: tickets go to git and to
other workspaces). What the person reads gets the key back (phone_view.whole_links). Two parts of that live
here:

- `learn` / `seen`: the keys of links ANOTHER workspace shared. The save that takes such a key out of a ticket
  keeps it in `.orch/secrets/files/seen-links.json`; before, it was gone for good and the link never opened
  again. It goes back only onto the very address it came with.
- `refuse_cut`: a helper that writes a link whose key is gone is told so, and which command prints the whole
  one."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from orch import net
from orch.errors import Refused

KEEP = 2000  # links per kind; the oldest go first
KEY_LEN = 43  # contracts/crypto.md: 32 bytes as base64url without padding

_ADDRESS = r"(?P<origin>https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?)"
_FILE = re.compile(
    _ADDRESS + rf"/f/(?P<name>[A-Za-z0-9_-]{{1,64}})/?#k=(?P<key>[A-Za-z0-9_-]{{{KEY_LEN}}})"
    r"(?![A-Za-z0-9-]|_+[A-Za-z0-9-])"  # `_https://…#k=<key>_`: the closing mark is no part of the key
)
_APP = re.compile(
    _ADDRESS + r"/a/(?P<name>[a-z0-9-]{1,63})(?:/[A-Za-z0-9._~/-]*)?"
    r"\?token=(?P<key>apv_[A-Za-z0-9_-]{16,128})(?![A-Za-z0-9_-])"
)
_KINDS = (("files", _FILE), ("apps", _APP))

_DOTS = r"(?:\u2026|%E2%80%A6|\.\.\.)"
_CUT_FILE = re.compile(
    _ADDRESS
    + r"/f/(?P<name>[A-Za-z0-9_-]{1,64})/?(?:(?P<mark>#k=)(?P<key>[A-Za-z0-9_-]*)(?P<dots>"
    + _DOTS
    + r")?|(?![A-Za-z0-9_/?#%-]))",
    re.IGNORECASE,
)
_CUT_APP = re.compile(
    _ADDRESS + r"/a/(?P<name>[a-z0-9-]{1,63})(?:/[A-Za-z0-9._~/-]*)?\?token=(?:apv_[A-Za-z0-9_-]*)?" + _DOTS,
    re.IGNORECASE,
)


def _path(root: Path) -> Path:
    return net.secrets_dir(root) / "files" / "seen-links.json"


def _clean(d) -> dict:
    """{"files" / "apps": {"https://host": {id or name: key}}}; anything odd in the file is left out."""
    out: dict = {"files": {}, "apps": {}}
    for kind, hosts in out.items():
        saved = d.get(kind) if isinstance(d, dict) else None
        for origin, keys in saved.items() if isinstance(saved, dict) else ():
            if isinstance(keys, dict):
                hosts[origin] = {k: v for k, v in keys.items() if isinstance(v, str)}
    return out


def seen(root: Path) -> dict:
    p = _path(root)
    return _clean(net.read_json(p, {}) if p.is_file() else {})


def _trim(hosts: dict) -> None:
    """The oldest key of the server with the most goes first, so a new server's only link stays."""
    while sum(len(k) for k in hosts.values()) > KEEP:
        most = max(hosts.values(), key=len)
        most.pop(next(iter(most)))


def learn(root: Path, texts: list[str], own: tuple | list = ()) -> None:
    """Keep the keys of the shared links in `texts` that are not this workspace's `own`. Never fails the
    save it belongs to: a key that cannot be kept now leaves the link cut, as before."""
    new = [
        (kind, m["origin"].lower(), m["name"], m["key"])
        for text in texts
        for kind, rx in _KINDS
        for m in rx.finditer(text)
        if m["key"] not in own
    ]
    if not new:
        return
    from orch import tickets

    def missing(d: dict) -> list:
        # a file's key never changes, so the first one stays: a mistyped or hostile second link cannot break
        # the good one. An app's token can be renewed: the newest counts.
        out = []
        for kind, origin, name, key in new:
            kept = d[kind].get(origin, {}).get(name)
            if kept is None or (kind == "apps" and kept != key):
                out.append((kind, origin, name, key))
        return out

    with contextlib.suppress(OSError, Refused):
        if not missing(seen(root)):
            return
        with tickets.locked(root, "seen-links", wait=1.0):
            p = _path(root)
            d = _clean(net.read_json_for_write(p, {}))
            for kind, origin, name, key in missing(d):
                d[kind].setdefault(origin, {})[name] = key
            for hosts in d.values():
                _trim(hosts)
            net.write_json(p, d, True)


def for_file(root: Path, text: str) -> str:
    """`text` as a file of the workspace may hold it: without the key of any shared link, as in a ticket. For
    what a page shows whole and a person edits and saves (ask-when.md, the rules, the lessons)."""
    from orch import tickets

    own, cut = tickets.own_link_secrets(root), []
    out = tickets.drop_link_keys(text, own, cut)
    learn(root, cut, own)
    return out


def values(root: Path) -> list[str]:
    """Every kept key and token, for what hides them (secretrun)."""
    return sorted({v for hosts in seen(root).values() for keys in hosts.values() for v in keys.values()})


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)


def refuse_cut(root: Path | None, body) -> None:
    """Refuse a publish link in `body` that would not open: its key is missing, too short or ends in dots. A
    link another workspace shared whose key is kept here passes: it is shown whole. Names no key."""
    texts = [t for t in _strings(body) if "/f/" in t or "/a/" in t]
    if root is None or not texts:
        return
    from orch import phone_view

    own = phone_view.publish_origin(root)
    here = f"{own[0]}://{own[1]}" if own else ""
    mine = phone_view.saved_json(net.secrets_dir(root) / "files" / "keys.json") if own else {}
    others = seen(root)
    for text in texts:
        for kind, rx in (("files", _CUT_FILE), ("apps", _CUT_APP)):
            for m in rx.finditer(text):
                origin, name = m["origin"].lower(), m["name"]
                known = others[kind].get(origin, {})
                if kind == "files":
                    if m["mark"] is None and name not in known and not (origin == here and name in mine):
                        continue  # an address with /f/ in it that is no shared file orch knows
                    if m["mark"] is not None and not m["dots"] and len(m["key"]) >= KEY_LEN:
                        continue  # whole
                    if origin != here and name not in known and m["key"] and not m["dots"]:
                        continue  # another site's own `#k=12`
                if name in known and origin != here:
                    continue
                where = f"{m['origin']}/{'f' if kind == 'files' else 'a'}/{name}"
                if origin == here:
                    err = Refused(
                        f"The link {where} has lost its key, so it would not open. orch publish list prints "
                        "the whole link: copy all of it, to the last character."
                    )
                    err.hint = "orch publish list"
                else:
                    err = Refused(
                        f"The link {where} has lost its key, so it would not open, and this workspace does "
                        "not have the key. Ask who shared it to send the whole link again."
                    )
                raise err


# The commands that write words a person reads. Not the ones that search, list or scan: they may name a cut
# link.
WRITES = frozenset(
    {"ask", "answer", "chat", "check", "lessons", "log", "ref", "relay", "rules", "ticket", "wait"}
)
_ONLY_LOOKS = frozenset({"list", "show", "find", "search", "for", "rm", "tree", "set", "merge", "wait"})
# what was there before and a command that ran: not new words for the person
_NOT_WORDS = frozenset({"was", "ran", "command"})


def check_texts(root: Path | None, body) -> None:
    """refuse_cut for a helper. A person is never held up: what they typed or pasted is kept as it is."""
    from orch import tickets

    if tickets.acting_by_helper():
        refuse_cut(root, body)


def check_command(root: Path | None, args) -> None:
    """The one door for what a helper types: the new words given to a command that writes."""
    cmd, sub = getattr(args, "cmd", None), getattr(args, "sub", None)
    if cmd not in WRITES or (sub in _ONLY_LOOKS and (cmd, sub) != ("ticket", "set")):
        return
    if cmd == "relay":
        from orch import onesend

        # never tell a helper to send a key to another workspace: there the cut link is the safe one
        if not onesend.is_device_target(getattr(args, "workspace", None)):
            return
    words = {k: v for k, v in vars(args).items() if k not in _NOT_WORDS}
    check_texts(root, [v for v in words.values() if isinstance(v, (str, list, tuple))])
