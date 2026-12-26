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
import re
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
    if a.get("admin"):  # only ever the admin's own key of its provider, never a workspace key of that name
        rule = admin_rule(name)
        if not rule or rule[0] != a.get("provider"):
            return False
        try:
            return name in _admin_offered(root)
        except (_core_refused(), OSError):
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
        if a.get("admin"):
            raise store.Refused(ADMIN_ONLY)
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
    no_limit: bool = False,
) -> dict:
    """A new API credit of this workspace with its key; it comes first in the order. An Anthropic credit added
    with no limit takes its Console workspace's monthly limit when an Admin API key is saved (ORCH-4316); the
    line for the person goes into `notes`. `no_limit`: the person typed none, so the Console is not asked."""
    value = _value(key)
    provider = (provider or "").strip().lower()
    helper = tool or tool_for(root, provider)
    if not helper:
        raise store.Refused(f"No helper tool here can start on a {store.provider_words(provider)} key.")
    console = None
    if limit is None and not no_limit and period == "month" and provider == "anthropic":  # Console: monthly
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
    if a.get("admin"):
        if has_key(root, a):
            return "API key from your admin; helpers here start on it."
        return "Your admin took this API key back; helpers here do not start on it."
    if has_key(root, a):
        return "API key saved in this workspace; helpers here start on it."
    return f'Its API key is missing here. Set it: orch usage key "{a["label"]}"'


# ---- keys the relay admin gives this workspace (ORCH-4315) -----------------------------------------------------
#
# The relay admin makes a shared credential named `anthropic-api-key` or `anthropic-api-key-<anything>` (OpenAI:
# `openai-api-key...`), its value the plain API key, and gives it to a workspace. The relay refresh stores it as an
# ADMIN key (orch.keystore.set_admin, read-only here). Usage turns each such key into an API credit of this
# workspace, first in the order, so helpers start on it with nothing typed. Only NAMES and types are read, never
# a value: a name with "admin" in it is never taken (an organisation's admin key is not a helper key).

ADMIN_RULE = re.compile(r"(anthropic|openai)-api-key(?:[-.]([A-Za-z0-9][A-Za-z0-9._-]{0,40}))?")
ADMIN_MAX = 3  # live admin credits per provider (not removed, key still given): more are left out
ADMIN_WORDS = {"anthropic": "Anthropic API key from your admin", "openai": "OpenAI API key from your admin"}
ADMIN_ONLY = "This API key is managed by your admin and cannot be changed here."


def admin_rule(name: str) -> tuple[str, str] | None:
    """(provider, suffix) when a key-store name follows the admin rule, else None."""
    m = ADMIN_RULE.fullmatch(name or "")
    if not m or "admin" in name.lower():
        return None
    return m.group(1), m.group(2) or ""


def _admin_offered(root: Path) -> dict[str, tuple[str, str]]:
    """The admin keys here that follow the rule, are tokens and are not shadowed by a workspace key of the same
    name: {name: (provider, suffix)}. Names and types only."""
    from orch import keystore

    rows = keystore.list_keys(root)
    mine = {r["name"] for r in rows if r.get("source") == "workspace"}
    out = {}
    for r in rows:
        n = r.get("name") or ""
        if r.get("source") != "admin" or r.get("type") != "token" or r.get("state") != "active" or n in mine:
            continue
        rule = admin_rule(n)
        if rule:
            out[n] = rule
    return out


def _admin_label(provider: str, suffix: str) -> str:
    base = ADMIN_WORDS[provider]
    return f"{base} ({suffix})" if suffix else base


def from_admin(root: Path) -> list[str]:
    """Add an API credit for each admin key that follows the rule and has none yet (a removed credit included: the
    person removed it, so it stays removed). Never raises: a key store or account file that cannot be read leaves
    everything as it is. Returns the labels added."""
    try:
        offered = _admin_offered(root)
    except Exception:  # noqa: BLE001 - no guarded home, a damaged key file, an older orch: nothing to add
        return []
    if not offered:
        return []
    try:
        have = {a.get("keyname") for a in store.load(root)["accounts"]}
        if all(n in have for n in offered):
            return []
        added: list[str] = []
        with store.change(root) as (accounts, rows):
            have = {
                a.get("keyname") for a in accounts
            }  # again inside the lock: one credit even from two starts
            count = {
                p: sum(
                    1
                    for a in accounts
                    if a.get("admin")
                    and a.get("provider") == p
                    and not a.get("removed")
                    and a.get("keyname") in offered
                )
                for p in ADMIN_WORDS
            }
            for name in sorted(offered):
                provider, suffix = offered[name]
                if name in have or count[provider] >= ADMIN_MAX:
                    continue
                helper = tool_for(root, provider)
                if not helper:
                    continue
                label = _admin_label(provider, suffix)
                if any(a["label"].lower() == label.lower() for a in accounts):
                    label = _admin_label(provider, name)
                    if any(a["label"].lower() == label.lower() for a in accounts):
                        continue
                a = {
                    "id": store.new_id(accounts),
                    "label": label,
                    "type": "api-key",
                    "provider": provider,
                    "on": True,
                    "order": 0,
                    "rule": {"limits": [], "for": [], "ends": None},
                    "prev": None,
                }
                _attach(root, a, helper)
                a["keyname"] = name  # the admin key itself: keystore.get_value reads it at the start
                a["admin"] = True
                accounts.append(a)
                rows.append(store._line("usage", f"API key from your admin ({name})", a, None, None))
                count[provider] += 1
                added.append(label)
        return added
    except Exception:  # noqa: BLE001 - never stop a start or the list for this
        return []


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
