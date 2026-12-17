"""An API key per workspace (ORCH-2747): an Anthropic (or OpenAI) API credit whose helpers start on its key.

Set by a person, once per workspace (`orch usage add <label> --provider anthropic --limit '$150' --key`, or
`orch usage key <account>` for a credit already listed; the key typed hidden or piped in with `--key -`; or the
Usage page): the key goes into the workspace's key store as a token under `usage-key-<id>`. accounts.json keeps
only that NAME, the helper tool and the rule; the account belongs to this workspace (ORCH-2746).

Usage picks it for a start like any other account (order, limits, kinds of work); the answer names the key
(`keyname`) and the core starts the helper tool on it (orch.keystart: one step at a time, the key only for that
helper). The helper's own spend goes into the workspace's `.orch/run/helper-spend.jsonl`; the account's
spend-log reader counts it by the label, so its dollar limit stops new starts when it is used up.

Never prints, logs or answers the key.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import console_limit, store

PREFIX = "usage-key-"
WHO = "A person sets an API key (it goes into the key store). Ask them to run this."


def keyname(account_id: str) -> str:
    return PREFIX + account_id.removeprefix("a_")


def _core_refused():
    from orch.errors import Refused

    return Refused


def tool_for(root: Path, provider: str) -> str | None:
    """The helper tool set up here that can start on a key of this provider (its adapter's `api_key`), or None."""
    from orch import adapters, keystart

    for name in adapters.found_names(root):
        try:
            a = adapters.load(name, root)
        except _core_refused():
            continue
        if a.get("provider") == provider and keystart.spec(name, root) is not None:
            return name
    return None


def providers(root: Path) -> list[str]:
    """The providers whose API key a helper tool here can start on (for the page's Add form)."""
    return [p for p in store.PROVIDERS if tool_for(root, p)]


def has_key(root: Path, a: dict) -> bool:
    """Is the account's API key in THIS workspace's key store?"""
    from orch import keystore

    name = a.get("keyname")
    if not name:
        return False
    try:
        return any(
            r.get("name") == name and r.get("type") == "token" and r.get("state") != "shadowed"
            for r in keystore.list_keys(root)
        )
    except (_core_refused(), OSError):
        return False


def spend_log(root: Path) -> str:
    from orch import keystart

    return str(Path(root) / ".orch" / "run" / keystart.SPEND_LOG)


def _save_key(root: Path, name: str, value: str) -> None:
    from orch import keystore

    try:
        keystore.add(root, name, "token", value)
    except _core_refused() as e:
        raise store.Refused(str(e)) from None


def _attach(root: Path, a: dict, tool: str) -> None:
    """Make `a` start on its key: the helper tool, the key's name, this workspace, and the reader that counts the
    spend orch writes for the helpers that run on it."""
    a["keyname"] = keyname(a["id"])
    a["tool"] = tool
    a.update(store.owner(root))
    a["source"] = {"reader": "spend-log", "path": spend_log(root), "name": a["label"]}


def _value(key: str | None) -> str:
    key = (key or "").strip()
    if not key:
        raise store.Refused("Paste the API key from the provider's console.")
    if any(c.isspace() for c in key):
        raise store.Refused("An API key is one word without spaces. Paste it again.")
    return key


def set_key(root: Path, who: str, ref: str, key: str | None, tool: str | None = None) -> tuple[dict, bool]:
    """Give an API credit listed here its key (or a new one): (account, first time). A first key puts it first in
    the order, so this workspace's helpers start on it."""
    value = _value(key)
    with store.change(root) as (accounts, rows):
        a = store.find(accounts, ref)
        if a["type"] != "api-key" or a.get("gateway"):
            raise store.Refused(f"{a['label']} is not an API credit. Add one: orch usage add <name> --key")
        if a.get("removed"):
            raise store.Refused(
                f"'{a['label']}' was removed. Bring it back: orch usage restore \"{a['label']}\"."
            )
        helper = tool or a.get("tool") or tool_for(root, a.get("provider") or "")
        if not helper:
            raise store.Refused(
                f"No helper tool here can start on a {store.provider_words(a.get('provider') or '')} key."
            )
        first = not a.get("keyname")
        _attach(root, a, helper)
        if first:
            a["order"] = 0
        _save_key(root, a["keyname"], value)
        rows.append(store._line(who, "API key set" if first else "API key set again", a, None, None))
    return a, first


def add(
    root: Path,
    who: str,
    *,
    label: str,
    provider: str,
    key: str | None,
    kinds: list[str] | None = None,
    limit: float | None = None,
    period: str = "month",
    since: str | None = None,
    tool: str | None = None,
    notes: list[str] | None = None,
) -> dict:
    """A new API credit of this workspace with its key; it comes first in the order. An Anthropic credit added
    with no limit takes its Console workspace's monthly limit when an Admin API key is saved (ORCH-4316); the
    line for the person goes into `notes`."""
    value = _value(key)
    provider = (provider or "").strip().lower()
    helper = tool or tool_for(root, provider)
    if not helper:
        raise store.Refused(f"No helper tool here can start on a {store.provider_words(provider)} key.")
    console = None
    if limit is None and period == "month" and provider == "anthropic":  # a Console limit is monthly
        console = console_limit.read(root, value)  # outside the lock: it may wait on the network
        if console.limit is not None and console.limit <= store.LEFT_MAX:
            limit = console.limit
        elif console.limit is not None:
            console = console_limit.Result(None, "odd-limit")
    with store.change(root) as (accounts, rows):
        a = store.add_account(
            accounts,
            rows,
            who,
            label=label,
            provider=provider,
            type_="api-key",
            name="usage-key-new",  # a stand-in: the reader below finds its spend by the label
            kinds=kinds or [],
            limit=limit,
            period=period,
            since=since,
            first=True,
            **store.owner(root),
        )
        _attach(root, a, helper)
        _save_key(root, a["keyname"], value)
        if console is not None and console.reason != "no-admin-key":
            what = (
                "monthly limit from the Anthropic Console"
                if console.limit
                else "no limit from the Anthropic Console"
            )
            rows.append(store._line(who, what, a, None, console.limit if console.limit else console.reason))
    if console is not None and notes is not None:
        line = console_limit.note(console, a["label"])
        if line:
            notes.append(line)
    return a


def status(root: Path, a: dict) -> str | None:
    """One plain line for `orch usage list` and the page: whether its key is here. None for other accounts."""
    if not a.get("keyname"):
        return None
    if has_key(root, a):
        return "API key saved in this workspace; helpers here start on it."
    return f'Its API key is missing here. Set it: orch usage key "{a["label"]}"'


# ---- the Usage page: the save item ----------------------------------------------------------------------------


def item(account_id: str | None) -> str:
    """The page's opaque item for a key form (the dashboard's Save: `e_` + 24 hex): a new credit, or one account."""
    return "e_" + hashlib.sha256(f"usage-key:{account_id or 'new'}".encode()).hexdigest()[:24]


def revision(root: Path) -> str:
    """Changes when an API credit is added or removed here: a Save from an older page is refused."""
    ids = sorted(
        a["id"] for a in store.load(root)["accounts"] if a["type"] == "api-key" and not a.get("removed")
    )
    return hashlib.sha256(("key:" + ",".join(ids)).encode()).hexdigest()


def is_item(root: Path, target: str) -> bool:
    if target == item(None):
        return True
    return any(item(a["id"]) == target for a in store.load(root)["accounts"] if a["type"] == "api-key")


def save(root: Path, who: str, target: str, rev: str, text: str) -> dict:
    """The page's Save of a key form (the dashboard sends the form on stdin only, never in the argv): a new credit
    {"label", "provider", "key", "limit"} or a key for one credit {"key"}. Answers {"saved", "revision", ...}."""
    if rev != revision(root):
        raise store.Refused("The API credits changed since the page was opened. Reload it and try again.")
    try:
        form = json.loads(text)
    except ValueError:
        form = None
    if not isinstance(form, dict):
        raise store.Refused("That form could not be read. Reload the page and try again.")
    key = str(form.get("key") or "")
    have = next(
        (a for a in store.load(root)["accounts"] if a["type"] == "api-key" and item(a["id"]) == target), None
    )
    if have is not None:
        a, _ = set_key(root, who, have["id"], key)
        return {
            "saved": True,
            "revision": revision(root),
            "changed": True,
            "added": False,
            "account": a["label"],
        }
    if target != item(None):
        raise store.Refused("That API credit is not there any more. Reload the page.")
    limit = None
    raw = str(form.get("limit") or "").strip().replace("$", "")
    if raw:
        try:
            limit = float(raw)
        except ValueError:
            raise store.Refused("Write the limit as a number, like 150, or leave it empty.") from None
        if not 0 < limit <= store.LEFT_MAX:
            raise store.Refused("Write the limit as a number above 0, or leave it empty.")
    notes: list[str] = []
    a = add(
        root,
        who,
        label=str(form.get("label") or ""),
        provider=str(form.get("provider") or ""),
        key=key,
        limit=limit,
        notes=notes,
    )
    out = {"saved": True, "revision": revision(root), "changed": True, "added": True, "account": a["label"]}
    if notes:
        out["note"] = notes[0]
    return out
