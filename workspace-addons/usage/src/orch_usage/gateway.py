"""A model gateway account (ORCH-2795): helpers run through the Databricks AI Gateway, picked like any other
account (order, limits, kinds of work), spend counted in Usage.

Set up once per workspace (`orch usage gateway <label> --url <workspace address>`, token on stdin or typed; or the
Usage page): the gateway's Anthropic address, its token and its model names go into the workspace's key store as
one json key (orch.gateway); accounts.json keeps only the key's NAME, the label and the rule. A start Usage picks it
for runs the helper tool through the gateway (orch.keystart), one step at a time; its spend goes into the
workspace's helper spend log and counts against the account's limits.

`check()` sends one tiny message through the gateway and says in plain words whether it works.
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path

from . import store

PROVIDER = "databricks"
ANTHROPIC_PATH = (
    "/ai-gateway/anthropic"  # Databricks AI Gateway: the Anthropic Messages API for coding agents
)
HEADERS = {"x-databricks-use-coding-agent-mode": "true"}  # Databricks' own setup for coding agents sends it


def keyname(account_id: str) -> str:
    return "usage-gateway-" + account_id.removeprefix("a_")


def base_url(workspace: str) -> str:
    """The Anthropic address of a Databricks workspace: `https://adb-1.2.azuredatabricks.net` (any path, ?o=...
    dropped) -> `https://adb-1.2.azuredatabricks.net/ai-gateway/anthropic`. An address that already ends in an
    Anthropic path is kept as it is."""
    from orch import gateway as core
    from orch.errors import Refused as CoreRefused

    s = (workspace or "").strip()
    if s and "://" not in s:
        s = "https://" + s
    try:
        p = urllib.parse.urlsplit(s)
    except ValueError:
        raise store.Refused(
            "The workspace address is not a web address, like https://adb-123.azuredatabricks.net."
        ) from None
    if not p.hostname:
        raise store.Refused("Give the workspace address, like https://adb-123.azuredatabricks.net.")
    path = p.path.rstrip("/")
    if not path.endswith("/anthropic"):
        path = ANTHROPIC_PATH
    url = urllib.parse.urlunsplit((p.scheme, p.netloc, path, "", ""))
    try:
        return core.check_url(url)
    except CoreRefused as e:
        raise store.Refused(str(e)) from None


def models_from(url: str, token: str, given: dict | None, have: dict | None = None) -> dict:
    """The gateway's names for opus, sonnet and haiku: the ones the person gave, else the ones kept before, else
    the newest the workspace lists (orch.gateway.models). Refused when none is known."""
    from orch import gateway as core

    out = dict(have or {})
    if len(out) < 3:
        out = {**core.models(url, token), **out}
    out.update({k: v.strip() for k, v in (given or {}).items() if v and v.strip()})
    if not out:
        raise store.Refused(
            "The workspace did not list its models. Name them: --opus <name> --sonnet <name> --haiku <name>."
        )
    return out


def tool(root: Path) -> str:
    from orch import gateway as core

    names = core.tools(root)
    if not names:
        raise store.Refused("No helper tool here can run through a model gateway.")
    return names[0]


def _core_refused():
    from orch.errors import Refused

    return Refused


def save_key(root: Path, name: str, url: str, token: str, models: dict) -> None:
    """The address, token and model names into the workspace's key store (one json key). Never printed."""
    from orch import gateway as core
    from orch import keystore

    token = (token or "").strip()
    if not token:
        raise store.Refused("Give the gateway's token (a Databricks personal access token).")
    try:
        keystore.add(root, name, "json", core.value(url, token, models, HEADERS))
    except _core_refused() as e:
        raise store.Refused(str(e)) from None


def has_key(root: Path, a: dict) -> bool:
    """Is the account's gateway key in THIS workspace's key store (the store is per workspace)?"""
    from orch import keystore

    name = (a.get("gateway") or {}).get("keyname")
    if not name:
        return False
    try:
        return any(
            r.get("name") == name and r.get("type") == "json" and r.get("state") != "shadowed"
            for r in keystore.list_keys(root)
        )
    except (_core_refused(), OSError):
        return False


def spend_log(root: Path) -> str:
    from orch import keystart

    return str(Path(root) / ".orch" / "run" / keystart.SPEND_LOG)


def setup(
    root: Path,
    who: str,
    label: str,
    workspace: str | None,
    token: str | None,
    models: dict | None = None,
    kinds: list[str] | None = None,
    limit: float | None = None,
    first: bool = False,
) -> tuple[dict, bool]:
    """Add a gateway account, or set a new address, token or model names on one: (account, added)."""
    from orch import gateway as core

    label = (label or "").strip()
    doc = store.load(root)
    have = next(
        (a for a in doc["accounts"] if a["label"].lower() == label.lower() and a.get("gateway")), None
    )
    if have is not None:
        name = have["gateway"]["keyname"]
        old = None
        try:
            old = core.read(root, name)
        except _core_refused():
            pass
        url = base_url(workspace) if workspace else (old or {}).get("url")
        tok = token if token else (old or {}).get("token")
        if not url:
            raise store.Refused("Give the workspace address: --url https://adb-123.azuredatabricks.net")
        if not (tok or "").strip():
            raise store.Refused("Give the gateway's token (a Databricks personal access token).")
        mods = models_from(url, tok, models, (old or {}).get("models") if not workspace else None)
        save_key(root, name, url, tok, mods)
        with store.change(root) as (accounts, rows):
            a = store.find(accounts, have["id"])
            rows.append(store._line(who, "gateway set again", a, None, None))
        return a, False
    if not workspace:
        raise store.Refused("Give the workspace address: --url https://adb-123.azuredatabricks.net")
    url = base_url(workspace)
    if not (token or "").strip():
        raise store.Refused("Give the gateway's token (a Databricks personal access token).")
    mods = models_from(url, token, models)
    helper = tool(root)
    with store.change(root) as (accounts, rows):
        a = store.add_gateway(
            accounts,
            rows,
            who,
            label=label,
            provider=PROVIDER,
            keyname="usage-gateway-pending",
            spend_log=spend_log(root),
            tool=helper,
            kinds=kinds,
            limit=limit,
            first=first,
            workspace=store.workspace_id(root),  # its key is in this workspace's key store (ORCH-2746)
        )
        a["gateway"]["keyname"] = keyname(a["id"])
        save_key(root, a["gateway"]["keyname"], url, token, mods)
    return a, True


def check(root: Path, a: dict) -> dict:
    """{"account", "ok", "fact", "next"} for one gateway account: one tiny message through it."""
    from orch import gateway as core

    out = {"account": a["label"], "ok": False}
    if not a.get("gateway"):
        return {**out, "fact": f"{a['label']} is not a gateway.", "next": ""}
    if not has_key(root, a):
        return {
            **out,
            "fact": f"{a['label']} is not set up in this workspace.",
            "next": f'Set it up here: orch usage gateway "{a["label"]}" --url <workspace address>',
        }
    try:
        cfg = core.read(root, a["gateway"]["keyname"])
    except _core_refused() as e:
        return {
            **out,
            "fact": str(e),
            "next": f'Set it up again: orch usage gateway "{a["label"]}" --url <address>',
        }
    r = core.check(cfg)
    out = {**out, "ok": r["ok"], "fact": r["fact"], "next": r["next"]}
    remember(root, a["id"], out)
    return out


# ---- the Usage page: last check, the save item ----------------------------------------------------------------

CHECKS = "gateway-check.json"  # this workspace's last check of each gateway (the key store is per workspace)


def _checks_path(root: Path) -> Path:
    from . import computer

    return computer.local_dir(root) / CHECKS


def last_checks(root: Path) -> dict:
    import json

    try:
        data = json.loads(_checks_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember(root: Path, account_id: str, r: dict) -> None:
    """Keep the check's plain words for the page (never the token or the address)."""
    import json
    import os
    import tempfile

    data = last_checks(root)
    data[account_id] = {
        "ok": bool(r.get("ok")),
        "fact": str(r.get("fact", ""))[:200],
        "next": str(r.get("next", ""))[:200],
        "at": store.now(),
    }
    p = _checks_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".gwcheck.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def item(account_id: str | None) -> str:
    """The page's opaque item for a gateway form (the dashboard's Save: `e_` + 24 hex): a new one, or one account."""
    import hashlib

    return "e_" + hashlib.sha256(f"usage-gateway:{account_id or 'new'}".encode()).hexdigest()[:24]


def revision(root: Path) -> str:
    """Changes when a gateway is added or removed: a Save from an older page is refused."""
    import hashlib

    ids = sorted(a["id"] for a in store.load(root)["accounts"] if a.get("gateway") and not a.get("removed"))
    return hashlib.sha256(("gw:" + ",".join(ids)).encode()).hexdigest()


def save(root: Path, who: str, target: str, rev: str, text: str) -> dict:
    """The page's Save of a gateway form (the dashboard sends the form on stdin only, never in the argv):
    {"label", "url", "token", "for": [...], "limit": "100"}. Answers {"saved", "revision", "changed", "check"}."""
    import json

    if rev != revision(root):
        raise store.Refused("The gateways changed since the page was opened. Reload it and try again.")
    try:
        form = json.loads(text)
    except ValueError:
        form = None
    if not isinstance(form, dict):
        raise store.Refused("That form could not be read. Reload the page and try again.")
    gws = [a for a in store.load(root)["accounts"] if a.get("gateway") and not a.get("removed")]
    have = next((a for a in gws if item(a["id"]) == target), None)
    if have is None and target != item(None):
        raise store.Refused("That gateway is not there any more. Reload the page.")
    label = have["label"] if have else str(form.get("label") or "").strip()
    url = str(form.get("url") or "").strip() or None
    token = str(form.get("token") or "").strip() or None
    kinds = form.get("for") if isinstance(form.get("for"), list) else []
    kinds = store.parse_kinds([",".join(str(k) for k in kinds)]) if kinds else None
    limit = None
    raw = str(form.get("limit") or "").strip().replace("$", "")
    if raw and not have:
        try:
            limit = float(raw)
        except ValueError:
            raise store.Refused("Write the limit as a number, like 100, or leave it empty.") from None
        if not 0 < limit <= store.LEFT_MAX:
            raise store.Refused("Write the limit as a number above 0, or leave it empty.")
    a, added = setup(root, who, label, url, token, None, kinds=kinds, limit=limit)
    r = check(root, a)
    return {"saved": True, "revision": revision(root), "changed": True, "added": added, "check": r}
