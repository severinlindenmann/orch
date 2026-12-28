"""A model gateway account (ORCH-2795): helpers run through a model gateway, picked like any other account
(order, limits, kinds of work), spend counted in Usage.

Kinds (ORCH-3949, orch.gateway KINDS): `databricks` (the Databricks AI Gateway: a workspace address is made its
Anthropic address, its coding-agent header, service principals), `anthropic` (any Anthropic-compatible address,
like our own Management gateway), `foundry` (Microsoft Foundry's Anthropic address; model names are its
deployment names), `openai` (an OpenAI-compatible address ending in its version, like https://host/v1). The
kind picks the helper tool (the first whose adapter speaks it). An account made before kinds is `databricks`.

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
KINDS = ("databricks", "anthropic", "foundry", "openai")
PROVIDERS = {"databricks": "databricks", "anthropic": "gateway", "foundry": "microsoft", "openai": "gateway"}
KIND_WORDS = {
    "databricks": "Databricks AI Gateway",
    "anthropic": "Anthropic-style gateway",
    "foundry": "Microsoft Foundry",
    "openai": "OpenAI-style gateway",
}


def kind_of(a: dict | None) -> str:
    """The kind of a gateway account; one made before kinds is a Databricks gateway."""
    k = ((a or {}).get("gateway") or {}).get("kind")
    return k if k in KINDS else "databricks"


def check_kind(kind: str | None) -> str:
    k = (kind or "databricks").strip().lower()
    if k not in KINDS:
        raise store.Refused(f"Pick one of the gateway kinds: {', '.join(KINDS)}.")
    return k


def headers_for(kind: str) -> dict:
    return dict(HEADERS) if kind == "databricks" else {}


ANTHROPIC_PATH = (
    "/ai-gateway/anthropic"  # Databricks AI Gateway: the Anthropic Messages API for coding agents
)
HEADERS = {"x-databricks-use-coding-agent-mode": "true"}  # Databricks' own setup for coding agents sends it


def _check_sign_in(kind: str, client_id: str | None, allow: list | None) -> None:
    if client_id and kind != "databricks":
        raise store.Refused(
            "Only a Databricks gateway signs in as a service principal. Give its key instead."
        )
    if allow and kind == "openai":
        raise store.Refused(
            "An OpenAI-style gateway's helper picks its model itself, so orch cannot hold it to a list. "
            "Limit the models in the gateway itself."
        )


def keyname(account_id: str) -> str:
    return "usage-gateway-" + account_id.removeprefix("a_")


def base_url(workspace: str, kind: str = "databricks") -> str:
    """The Anthropic address of a Databricks workspace: `https://adb-1.2.azuredatabricks.net` (any path, ?o=...
    dropped) -> `https://adb-1.2.azuredatabricks.net/ai-gateway/anthropic`. An address that already ends in an
    Anthropic path is kept as it is. Another kind: the address as given (https added when it has no scheme),
    checked like every gateway address."""
    from orch import gateway as core
    from orch.errors import Refused as CoreRefused

    s = (workspace or "").strip()
    if kind != "databricks":
        if s and "://" not in s:
            s = "https://" + s
        try:
            return core.check_url(s)
        except CoreRefused as e:
            raise store.Refused(str(e)) from None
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
    given: dict | None,
    have: dict | None = None,
    allowed: list | None = None,
    listed: list | None = None,
    openai: bool = False,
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
    if not out and openai:
        return {}  # an OpenAI-style tool picks its model itself
    if not out and allowed:
        raise store.Refused(
            "None of the allowed models is an Opus, Sonnet or Haiku. Pick them: --opus <name> --sonnet <name>."
        )
    if not out:
        raise store.Refused(
            "The workspace did not list its models. Name them: --opus <name> --sonnet <name> --haiku <name>."
        )
    return out


def tool(root: Path, kind: str = "databricks") -> str:
    from orch import gateway as core

    names = core.tools(root, kind)
    if not names:
        raise store.Refused(f"No helper tool here can run through a {KIND_WORDS.get(kind, kind)}.")
    return names[0]


def _core_refused():
    from orch.errors import Refused

    return Refused


EXAMPLE = {
    "databricks": "https://adb-123.azuredatabricks.net",
    "anthropic": "https://gateway.example.com",
    "foundry": "https://<resource>.services.ai.azure.com/anthropic",
    "openai": "https://gateway.example.com/v1",
}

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


def bearer(url: str, cred: dict, kind: str = "databricks") -> str:
    """The token to send now: the kept one, or a fresh one from the service principal's sign-in."""
    from orch import gateway as core

    cfg = {"url": url, "token": cred["token"], "kind": kind}
    if cred["client"]:
        cfg.update(client_id=cred["client"][0], client_secret=cred["client"][1])
    try:
        return core.signed_in(cfg)["token"]
    except _core_refused() as e:
        raise store.Refused(str(e)) from None


def save_key(
    root: Path,
    name: str,
    url: str,
    cred: dict,
    models: dict,
    allowed: list | None = None,
    kind: str = "databricks",
) -> None:
    """The address, sign-in (sign_in()), model names and allowed models into the workspace's key store (one
    json key). Never printed."""
    from orch import gateway as core
    from orch import keystore

    try:
        keystore.add(
            root,
            name,
            "json",
            core.value(
                url, cred["token"], models, headers_for(kind), allowed, client=cred["client"], kind=kind
            ),
        )
    except _core_refused() as e:
        raise store.Refused(str(e)) from None


def has_key(root: Path, a: dict) -> bool:
    """Is the account's gateway key in THIS workspace's key store (the store is per workspace)?"""
    from orch import keystore

    name = (a.get("gateway") or {}).get("keyname")
    if not name:
        return False
    if a.get("admin"):  # only the admin's own key of that name, never a workspace key named like it
        try:
            return name in _admin_offered(root)
        except Exception:  # noqa: BLE001 - no guarded home, a damaged key file: not here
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


def check_address(root: Path, label: str, workspace: str | None, kind: str | None = None) -> None:
    """Refuse an address or a kind that cannot work, before the person types a token for it."""
    kind = check_kind(kind) if kind is not None else None
    if not workspace:
        return
    want = (label or "").strip().lower()
    have = next(
        (a for a in store.load(root)["accounts"] if a["label"].lower() == want and a.get("gateway")), None
    )
    base_url(workspace, kind or (kind_of(have) if have else "databricks"))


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
    kind: str | None = None,
) -> tuple[dict, bool]:
    """Add a gateway account, or set a new address, token, model names or allowed models on one: (account,
    added). `allowed`: None keeps the list kept before, [] allows every model the gateway has.
    `client_id`: sign in as that service principal, `token` is then its client secret (sign_in())."""
    from orch import gateway as core

    label = (label or "").strip()
    allow = None if allowed is None else _names(allowed, "Allow only names the gateway lists.")
    if kind is not None:
        kind = check_kind(kind)
    doc = store.load(root)
    have = next(
        (a for a in doc["accounts"] if a["label"].lower() == label.lower() and a.get("gateway")), None
    )
    if have is not None:
        if have.get("admin"):
            raise store.Refused(ADMIN_ONLY)
        if have.get(
            "removed"
        ):  # on no list: a key saved for it would never be used, and nobody would see why
            raise store.Refused(
                f"'{have['label']}' was removed. Bring it back: orch usage restore \"{have['label']}\"."
            )
        if kind is not None and kind != kind_of(have):
            raise store.Refused(
                f"{have['label']} is a {KIND_WORDS[kind_of(have)]}. Remove it and add it again as another kind."
            )
        kind = kind_of(have)
        _check_sign_in(kind, client_id, allow)
        remember_health(root, have["id"], None)  # a new address or key is asked again before the next start
        name = have["gateway"]["keyname"]
        old = None
        try:
            old = core.read(root, name)
        except _core_refused():
            pass
        url = base_url(workspace, kind) if workspace else (old or {}).get("url")
        if not url:
            raise store.Refused(f"Give the gateway's address: --url {EXAMPLE[kind]}")
        cred = sign_in(token, client_id, old)
        kept = (old or {}) if url == (old or {}).get("url") else {}  # a new address: picked again
        if allow is None:
            allow = kept.get("allowed") or []
        listed = core.list_models(url, bearer(url, cred, kind), headers_for(kind), kind=kind)
        mods = models_from(models, kept.get("models"), allow, listed, kind == "openai")
        save_key(root, name, url, cred, mods, allow, kind)
        remember_models(root, have["id"], listed)
        with store.change(root) as (accounts, rows):
            a = store.find(accounts, have["id"])
            rows.append(store._line(who, "gateway set again", a, None, None))
        return a, False
    kind = kind or "databricks"
    _check_sign_in(kind, client_id, allow)
    if not workspace:
        raise store.Refused(f"Give the gateway's address: --url {EXAMPLE[kind]}")
    url = base_url(workspace, kind)
    cred = sign_in(token, client_id)
    listed = core.list_models(url, bearer(url, cred, kind), headers_for(kind), kind=kind)
    mods = models_from(models, None, allow, listed, kind == "openai")
    helper = tool(root, kind)
    with store.change(root) as (accounts, rows):
        a = store.add_gateway(
            accounts,
            rows,
            who,
            label=label,
            provider=PROVIDERS[kind],
            keyname="usage-gateway-pending",
            spend_log=spend_log(root),
            tool=helper,
            kinds=kinds,
            limit=limit,
            first=first,
            **store.owner(root),  # its key is in this workspace's key store (ORCH-2746, ORCH-4313)
        )
        a["gateway"]["keyname"] = keyname(a["id"])
        a["gateway"]["kind"] = kind
        save_key(root, a["gateway"]["keyname"], url, cred, mods, allow, kind)
    remember_models(root, a["id"], listed)
    return a, True


def listing(
    root: Path,
    label: str,
    workspace: str | None,
    token: str | None,
    client_id: str | None = None,
    kind: str | None = None,
) -> dict:
    """`orch usage gateway <label> --models`: the names the gateway lists, with the picked and allowed ones.
    A gateway set up here uses its saved address and token; a new one needs both, and so does another address
    than the saved one: the saved sign-in only ever goes to the address it was saved for (ORCH-5540; a helper
    may run this). Changes nothing but the page's copy of the saved address's list."""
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
    kind = kind_of(have) if have is not None else check_kind(kind)
    url = base_url(workspace, kind) if workspace else cfg.get("url")
    if not url:
        raise store.Refused(f"Give the gateway's address: --url {EXAMPLE[kind]}")
    saved = url == cfg.get("url")
    cred = sign_in(token, client_id, cfg if saved else None)
    names = core.list_models(url, bearer(url, cred, kind), headers_for(kind), kind=kind)
    if not names:
        raise store.Refused(
            "The gateway did not list its models. Check the address and the token: orch usage check"
        )
    if have is not None and saved:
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
    if not has_key(root, a) and a.get("admin"):
        return {**out, "fact": ADMIN_GONE, "next": ""}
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
        remember_models(
            root, a["id"], core.list_models(cfg["url"], cfg["token"], cfg["headers"], kind=cfg["kind"])
        )
    return out


# ---- health before a start ------------------------------------------------------------------------------------

# per account: when it last answered a health check (a time only; per workspace)
HEALTH = "gateway-health.json"


def health_of(cfg: dict) -> dict:
    """orch.gateway.health of one gateway key (tests stand in here)."""
    from orch import gateway as core

    try:
        cfg = core.signed_in(cfg, timeout=core.HEALTH_TIMEOUT)
    except _core_refused() as e:
        return {"ok": False, "state": "key", "fact": str(e)}
    return core.health(cfg)


def last_health(root: Path) -> dict:
    from orch import statefile

    from . import computer

    return statefile.read_json(computer.local_dir(root) / HEALTH)


def remember_health(root: Path, account_id: str, at: float | None) -> None:
    """Keep when the gateway last answered; a failed check forgets it (the next start asks again)."""
    from orch import statefile

    from . import computer

    data = last_health(root)
    if at is None:
        if account_id not in data:
            return
        data.pop(account_id, None)
    else:
        data[account_id] = at
    statefile.write_json(computer.local_dir(root) / HEALTH, data, indent=None)


# ---- the Usage page: last check, the save item ----------------------------------------------------------------

CHECKS = "gateway-check.json"  # this workspace's last check of each gateway and the models it lists (per workspace)


def _checks_path(root: Path) -> Path:
    from . import computer

    return computer.local_dir(root) / CHECKS


def last_checks(root: Path) -> dict:
    from orch import statefile

    return statefile.read_json(_checks_path(root))


def _write_checks(root: Path, data: dict) -> None:
    from orch import statefile

    statefile.write_json(_checks_path(root), data, indent=None)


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
        "kind": kind_of(a),
        "kind_words": KIND_WORDS[kind_of(a)],
        "admin": bool(a.get("admin")),  # shared by the relay admin: address, key and models are not set here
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
    if have is not None and have.get("admin"):
        raise store.Refused(ADMIN_ONLY)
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
    kind = None if have else (str(form.get("kind") or "").strip() or None)
    a, added = setup(
        root, who, label, url, token, picks, kinds=kinds, limit=limit, allowed=allowed, kind=kind
    )
    r = check(root, a)
    return {"saved": True, "revision": revision(root), "changed": True, "added": added, "check": r}


# ---- gateways the relay admin shares with this workspace (ORCH-4377) ------------------------------------------
#
# The relay admin adds a model gateway and gives a workspace its own key for it. The relay refresh stores it as the
# ADMIN json key `gateway-<name>` ({kind, url, token, models, headers}; orch.keystore.set_admin, read-only here).
# Usage turns each one into a gateway account of this workspace by itself, first in the order, so helpers start on
# it with nothing typed. The person can set its limits, kinds of work, order, turn it off or remove it; the address,
# the key and the model names stay the admin's. When the admin takes the key back, the next refresh drops the key
# and Usage removes the account.

ADMIN_PREFIX = "gateway-"
ADMIN_ONLY = "This gateway is shared by your admin: its address, key and models cannot be changed here."
ADMIN_GONE = "Your admin took this gateway back; helpers here do not start on it."
ADMIN_SUFFIX = " (from your admin)"


def _admin_offered(root: Path) -> dict[str, dict]:
    """The admin keys here named `gateway-<name>` that read as a gateway key and are not shadowed by a workspace
    key of the same name: {key name: {"kind", "name"}}. Raises when the key store cannot be read (the caller then
    changes nothing)."""
    from orch import gateway as core
    from orch import keystore

    rows = keystore.list_keys(root)
    mine = {r.get("name") for r in rows if r.get("source") == "workspace"}
    out: dict[str, dict] = {}
    for r in rows:
        n = r.get("name") or ""
        if (
            r.get("source") != "admin"
            or r.get("type") != "json"
            or r.get("state") != "active"
            or n in mine
            or not n.startswith(ADMIN_PREFIX)
            or len(n) == len(ADMIN_PREFIX)
        ):
            continue
        try:
            cfg = core.parse(keystore.get_value(root, n))
        except (_core_refused(), OSError):
            continue
        out[n] = {"kind": cfg["kind"], "name": n[len(ADMIN_PREFIX) :]}
    return out


def admin_label(name: str) -> str:
    return (name[: 64 - len(ADMIN_SUFFIX)] + ADMIN_SUFFIX).strip()


def from_admin(root: Path) -> dict:
    """Add a gateway account for each admin gateway key that has none, and remove the admin gateway accounts whose
    key is gone (the admin took it back). Never raises: a key store or account file that cannot be read changes
    nothing. Returns {"added": [labels], "removed": [labels]}."""
    done: dict = {"added": [], "removed": []}
    try:
        offered = _admin_offered(root)
        from orch import keystore

        # an admin key that is still there but shadowed or unreadable keeps its account (and the person's rules):
        # only a key the admin took back removes it
        present = {r.get("name") for r in keystore.list_keys(root) if r.get("source") == "admin"}
    except Exception:  # noqa: BLE001 - no guarded home, a damaged key file, an older orch: nothing changes
        return done
    try:
        doc = store.load(root)["accounts"]
        have = {(a.get("gateway") or {}).get("keyname"): a for a in doc if a.get("gateway")}
        stale = [
            a for a in doc if a.get("admin") and a.get("gateway") and a["gateway"]["keyname"] not in present
        ]
        drift = [
            a
            for a in doc
            if a.get("admin")
            and a.get("gateway")
            and a["gateway"]["keyname"] in offered
            and kind_of(a) != offered[a["gateway"]["keyname"]]["kind"]
        ]
        if not stale and not drift and all(n in have for n in offered):
            return done
        with store.change(root) as (accounts, rows):
            for a in [a for a in accounts if a.get("admin") and a.get("gateway")]:
                g = a["gateway"]
                if g["keyname"] not in present:  # taken back: the account goes (its spend history stays)
                    accounts.remove(a)
                    rows.append(
                        store._line(
                            "usage", f"gateway taken back by your admin ({g['keyname']})", a, None, None
                        )
                    )
                    done["removed"].append(a["label"])
                    continue
                if g["keyname"] not in offered:  # shadowed or unreadable: kept, has_key says it is not usable
                    continue
                kind = offered[g["keyname"]]["kind"]
                if kind != kind_of(a):  # the admin changed its kind: the helper tool follows
                    tools = _admin_tools(root, kind)
                    if not tools:
                        continue
                    g["kind"], a["provider"] = kind, PROVIDERS[kind]
                    if a.get("tool") not in tools:
                        a["tool"] = tools[0]
            store._renumber(accounts)
            keys = {(a.get("gateway") or {}).get("keyname") for a in accounts if a.get("gateway")}
            for name in sorted(offered):  # again inside the lock: one account even from two starts
                if name in keys:
                    continue
                kind = offered[name]["kind"]
                tools = _admin_tools(root, kind)
                if not tools:
                    continue  # no helper tool here speaks this kind: nothing to start on
                label = admin_label(offered[name]["name"])
                if any(a["label"].lower() == label.lower() for a in accounts):
                    continue  # the person has an account of that name: theirs stays, nothing is renamed
                try:
                    a = store.add_gateway(
                        accounts,
                        rows,
                        "usage",
                        label=label,
                        provider=PROVIDERS[kind],
                        keyname=name,
                        spend_log=spend_log(root),
                        tool=tools[0],
                        first=True,
                        **store.owner(root),
                    )
                except store.Refused:
                    continue
                a["gateway"]["kind"] = kind
                a["admin"] = True
                done["added"].append(label)
        return done
    except Exception:  # noqa: BLE001 - never stop a start or the list for this
        return done


def _admin_tools(root: Path, kind: str) -> list[str]:
    from orch import gateway as core

    try:
        return list(core.tools(root, kind))
    except Exception:  # noqa: BLE001
        return []
