"""A model gateway account (ORCH-2795): helpers run through the Databricks AI Gateway, picked like any other
account (order, limits, kinds of work), spend counted in Usage.

Set up once per workspace (`orch usage gateway <label> --url <workspace address>`, token on stdin or typed; or the
Usage page): the gateway's Anthropic address, its token, its model names and the models it may pick (`--allow`)
go into the workspace's key store as one json key (orch.gateway); accounts.json keeps only the key's NAME, the
label and the rule. The names the gateway lists (`--models`) are kept for the page, never the token. A start Usage picks it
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


def _names(given: list | None, what: str) -> list[str]:
    from orch import gateway as core

    out = []
    for n in given or []:
        n = str(n).strip()
        if n and not core.MODEL_RE.match(n):
            raise store.Refused(f"{n[:60]} is not a model name the gateway could know. {what}")
        if n and n not in out:
            out.append(n)
    return out


def models_from(
    given: dict | None, have: dict | None = None, allowed: list | None = None, listed: list | None = None
) -> dict:
    """The gateway's names for opus, sonnet and haiku: the ones the person gave, else the ones kept before, else
    the newest of the allowed models, else of the ones the gateway lists (orch.gateway.newest). A kept name
    the gateway does not list (any more) or that is not allowed is picked again. Refused when a given name is
    not allowed, or when none is known."""
    from orch import gateway as core

    allowed = list(allowed or [])
    out = {
        k: v for k, v in (have or {}).items() if (not allowed or v in allowed) and (not listed or v in listed)
    }
    if len(out) < 3:
        out = {**core.newest(allowed or list(listed or [])), **out}
    for k, v in (given or {}).items():
        if not (v and v.strip()):
            continue
        v = _names([v], "Pick one the gateway lists: orch usage gateway <name> --models")[0]
        if allowed and v not in allowed:
            raise store.Refused(
                f"{v} is not one of the allowed models ({', '.join(allowed)}). Allow it with --allow, or pick one of them."
            )
        out[k] = v
    if not out and allowed:
        raise store.Refused(
            "None of the allowed models is an Opus, Sonnet or Haiku. Pick them: --opus <name> --sonnet <name>."
        )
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


NO_TOKEN = (
    "Give the gateway's token (a Databricks personal access token), or sign in as a service principal: "
    "--client-id <id> with its secret."
)


def sign_in(token: str | None, client_id: str | None, old: dict | None = None) -> dict:
    """How the gateway signs in, to keep: {"token": ...} or {"client": (client id, client secret)} of a
    service principal (ALTY-59). Its secret comes where the token would (stdin or typed). A new token or client
    id replaces the kept sign-in; nothing given keeps it."""
    old = old or {}
    token, client_id = (token or "").strip() or None, (client_id or "").strip() or None
    if client_id:
        secret = token or (old.get("client_secret") if old.get("client_id") == client_id else None)
        if not secret:
            raise store.Refused(
                "Give the service principal's client secret: pipe it in with --token - or type it."
            )
        return {"token": None, "client": (client_id, secret)}
    if token:
        return {"token": token, "client": None}
    if old.get("token"):
        return {"token": old["token"], "client": None}
    if old.get("client_id") and old.get("client_secret"):
        return {"token": None, "client": (old["client_id"], old["client_secret"])}
    raise store.Refused(NO_TOKEN)


def bearer(url: str, cred: dict) -> str:
    """The token to send now: the kept one, or a fresh one from the service principal's sign-in."""
    from orch import gateway as core

    cfg = {"url": url, "token": cred["token"]}
    if cred["client"]:
        cfg.update(client_id=cred["client"][0], client_secret=cred["client"][1])
    try:
        return core.signed_in(cfg)["token"]
    except _core_refused() as e:
        raise store.Refused(str(e)) from None


def save_key(root: Path, name: str, url: str, cred: dict, models: dict, allowed: list | None = None) -> None:
    """The address, sign-in (sign_in()), model names and allowed models into the workspace's key store (one
    json key). Never printed."""
    from orch import gateway as core
    from orch import keystore

    try:
        keystore.add(
            root,
            name,
            "json",
            core.value(url, cred["token"], models, HEADERS, allowed, client=cred["client"]),
        )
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
    allowed: list[str] | None = None,
    client_id: str | None = None,
) -> tuple[dict, bool]:
    """Add a gateway account, or set a new address, token, model names or allowed models on one: (account,
    added). `allowed`: None keeps the list kept before, [] allows every model the gateway has.
    `client_id`: sign in as that service principal, `token` is then its client secret (sign_in())."""
    from orch import gateway as core

    label = (label or "").strip()
    allow = None if allowed is None else _names(allowed, "Allow only names the gateway lists.")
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
        if not url:
            raise store.Refused("Give the workspace address: --url https://adb-123.azuredatabricks.net")
        cred = sign_in(token, client_id, old)
        kept = (old or {}) if url == (old or {}).get("url") else {}  # a new address: picked again
        if allow is None:
            allow = kept.get("allowed") or []
        listed = core.list_models(url, bearer(url, cred), HEADERS)
        mods = models_from(models, kept.get("models"), allow, listed)
        save_key(root, name, url, cred, mods, allow)
        remember_models(root, have["id"], listed)
        with store.change(root) as (accounts, rows):
            a = store.find(accounts, have["id"])
            rows.append(store._line(who, "gateway set again", a, None, None))
        return a, False
    if not workspace:
        raise store.Refused("Give the workspace address: --url https://adb-123.azuredatabricks.net")
    url = base_url(workspace)
    cred = sign_in(token, client_id)
    listed = core.list_models(url, bearer(url, cred), HEADERS)
    mods = models_from(models, None, allow, listed)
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
        save_key(root, a["gateway"]["keyname"], url, cred, mods, allow)
    remember_models(root, a["id"], listed)
    return a, True


def listing(
    root: Path, label: str, workspace: str | None, token: str | None, client_id: str | None = None
) -> dict:
    """`orch usage gateway <label> --models`: the names the gateway lists, with the picked and allowed ones.
    A gateway set up here uses its saved address and token; a new one needs both. Changes nothing but the
    page's copy of the list."""
    from orch import gateway as core

    have = next(
        (
            a
            for a in store.load(root)["accounts"]
            if a["label"].lower() == (label or "").strip().lower() and a.get("gateway")
        ),
        None,
    )
    cfg = {}
    if have is not None:
        try:
            cfg = core.read(root, have["gateway"]["keyname"])
        except _core_refused():
            cfg = {}
    url = base_url(workspace) if workspace else cfg.get("url")
    if not url:
        raise store.Refused("Give the workspace address: --url https://adb-123.azuredatabricks.net")
    names = core.list_models(url, bearer(url, sign_in(token, client_id, cfg)), HEADERS)
    if not names:
        raise store.Refused(
            "The gateway did not list its models. Check the address and the token: orch usage check"
        )
    if have is not None:
        remember_models(root, have["id"], names)
    return {
        "models": names,
        "picked": dict(cfg.get("models") or {}),
        "allowed": list(cfg.get("allowed") or []),
    }


def picked(root: Path, a: dict) -> dict:
    """{"models": {family: name}, "allowed": [...]} of a gateway set up here (names only, never the token)."""
    from orch import gateway as core

    if not has_key(root, a):
        return {"models": {}, "allowed": []}
    try:
        cfg = core.read(root, a["gateway"]["keyname"])
    except (_core_refused(), OSError):
        return {"models": {}, "allowed": []}
    return {"models": dict(cfg["models"]), "allowed": list(cfg["allowed"])}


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
    try:
        cfg = core.signed_in(cfg)  # a service principal: one sign-in for the check and the model list
    except _core_refused() as e:
        out = {**out, "fact": str(e), "next": ""}
        remember(root, a["id"], out)
        return out
    r = core.check(cfg)
    out = {**out, "ok": r["ok"], "fact": r["fact"], "next": r["next"]}
    remember(root, a["id"], out)
    if r.get("status") is not None:  # it answered: read its model list again for the page
        remember_models(root, a["id"], core.list_models(cfg["url"], cfg["token"], cfg["headers"]))
    return out


# ---- the Usage page: last check, the save item ----------------------------------------------------------------

CHECKS = "gateway-check.json"  # this workspace's last check of each gateway and the models it lists (per workspace)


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


def _write_checks(root: Path, data: dict) -> None:
    import json
    import os
    import tempfile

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


def remember(root: Path, account_id: str, r: dict) -> None:
    """Keep the check's plain words for the page (never the token or the address)."""
    data = last_checks(root)
    data[account_id] = {
        **(data.get(account_id) if isinstance(data.get(account_id), dict) else {}),
        "ok": bool(r.get("ok")),
        "fact": str(r.get("fact", ""))[:400],
        "next": str(r.get("next", ""))[:200],
        "at": store.now(),
    }
    _write_checks(root, data)


MODELS_MAX = 200


def remember_models(root: Path, account_id: str, names: list[str]) -> None:
    """Keep the model names the gateway lists for the page's model pick (names only). An empty list (it could
    not be read) keeps the one from before."""
    if not names:
        return
    data = last_checks(root)
    entry = data.get(account_id) if isinstance(data.get(account_id), dict) else {}
    data[account_id] = {**entry, "models": [str(n) for n in names[:MODELS_MAX]]}
    _write_checks(root, data)


def page_view(root: Path, a: dict, checks: dict) -> dict:
    """The page's part of one gateway: set up here or not, its last check, the models it lists, the picked and
    allowed ones, its Save item. Never the token or the address."""
    entry = dict(checks.get(a["id"]) or {})
    listed = entry.pop("models", None)
    pick = picked(root, a)
    return {
        "here": has_key(root, a),
        "check": entry if "ok" in entry else None,
        "item": item(a["id"]),
        "listed": listed if isinstance(listed, list) else [],
        "models": pick["models"],
        "allowed": pick["allowed"],
    }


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
    {"label", "url", "token", "for": [...], "limit": "100"}, or the model pick of one set up here:
    {"models": {"opus": ..., ...}, "allowed": [...]}. Answers {"saved", "revision", "changed", "check"}."""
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
    picks = form.get("models") if isinstance(form.get("models"), dict) else None
    if picks is not None:
        picks = {
            k: str(v) for k, v in picks.items() if k in ("opus", "sonnet", "haiku") and isinstance(v, str)
        }
    allowed = form.get("allowed") if isinstance(form.get("allowed"), list) else None
    if (picks is not None or allowed is not None) and have is None and not url:
        raise store.Refused("Add the gateway first, then pick its models.")
    a, added = setup(root, who, label, url, token, picks, kinds=kinds, limit=limit, allowed=allowed)
    r = check(root, a)
    return {"saved": True, "revision": revision(root), "changed": True, "added": added, "check": r}
