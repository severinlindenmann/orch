"""A helper that runs through a model gateway (ORCH-2795), e.g. the Databricks AI Gateway: the gateway's
Anthropic-compatible address and its token live in this workspace's key store as ONE json key, never in a file
of the workspace, a log or the run record:

    {"url": "https://<host>/ai-gateway/anthropic",     the Anthropic-compatible base (POST <url>/v1/messages)
     "token": "<the gateway's token>",                    sent as `Authorization: Bearer`
     "client_id": "...", "client_secret": "...",          or instead: a service principal (ALTY-59)
     "models": {"opus": "<gateway model name>", ...},    the gateway's names for opus, sonnet and haiku
     "allowed": ["<gateway model name>", ...],            optional: the only models it may pick (ALTY-59)
     "headers": {"x-...": "..."}}                         optional plain headers the gateway asks for

A start on such a key is a start on an API key (keystart.py): the key's name, the account label and the reason
are the only things kept. Right before each turn the wrapper reads the key and gives the helper process alone
the address, the token and the model names, the way its adapter says (agents/*.json `gateway`). The helper's
own subagents run in that process, so they use the gateway too.

The gateway's spend: the tokens of each model in the turn's result line, at orch's price list (usage.PRICES; a
gateway that bills at the model maker's price list, like Databricks, costs the same). When the result line
has no tokens per model, the dollars the tool reports.

A service principal signs in with OAuth (client credentials, Databricks `POST <host>/oidc/v1/token`) right
before each turn, check and model list (signed_in()): the helper gets only that short-lived token (Databricks:
one hour), never the client secret.

`check()` sends one tiny message (1 output token) to see that the address, the token and a model answer. It
never prints or returns the token; of the gateway's answer to a refused message only its own short reason is
shown (trimmed, anything that looks like a token taken out).

`list_models()` reads the gateway's model names: its Anthropic model list (`GET <url>/v1/models`) first, which
holds the names its messages address takes (Databricks: Unity Catalog names, `system.ai.<model>`);
only when that cannot be read the workspace's serving endpoints.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from orch.errors import Refused

MODELS = ("opus", "sonnet", "haiku")
URL_MAX = 512
TOKEN_MAX = 4096
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}$")
HEADER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
HEADER_VALUE_RE = re.compile(r"^[\x20-\x7e]{0,256}$")
TIMEOUT = 20.0


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(url: object) -> str:
    """The base address, checked: https (http only to this computer, for a stand-in), no login or query."""
    s = str(url or "").strip().rstrip("/")
    if not s or len(s) > URL_MAX:
        raise Refused("The gateway address is missing or too long.")
    try:
        p = urllib.parse.urlsplit(s)
    except ValueError:
        raise Refused("The gateway address is not a web address.") from None
    host = p.hostname or ""
    if p.scheme not in ("https", "http") or not host:
        raise Refused("The gateway address must start with https://.")
    if p.scheme == "http" and not _loopback(host):
        raise Refused("The gateway address must start with https://.")
    if p.username or p.password or p.query or p.fragment or any(c.isspace() for c in s):
        raise Refused("The gateway address must be a plain address, without a login, ? or #.")
    return s


def parse(value: object) -> dict:
    """The key's value (the json text from the key store) as {"url", "token", "models", "headers"}; Refused
    in plain words when it is not a gateway key. Never puts the token into an error."""
    try:
        d = json.loads(value) if isinstance(value, str) else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise Refused("The gateway key is not a JSON object. Set the gateway up again.")
    url = check_url(d.get("url"))
    token = _secret(d.get("token"))
    client_id, client_secret = _secret(d.get("client_id")), _secret(d.get("client_secret"))
    if not token and not (client_id and client_secret):
        raise Refused("The gateway key has no usable token. Set the gateway up again.")
    raw = d.get("models") if isinstance(d.get("models"), dict) else {}
    models = {k: v for k, v in raw.items() if k in MODELS and isinstance(v, str) and MODEL_RE.match(v)}
    if not models:
        raise Refused("The gateway key names no model. Set the gateway up again with its model names.")
    rawa = d.get("allowed") if isinstance(d.get("allowed"), list) else []
    allowed = list(dict.fromkeys(m for m in rawa if isinstance(m, str) and MODEL_RE.match(m)))
    if allowed and (bad := sorted(m for m in models.values() if m not in allowed)):
        raise Refused(
            f"The gateway key picks {', '.join(bad)}, which is not one of its allowed models. "
            "Set the gateway up again."
        )
    rawh = d.get("headers") if isinstance(d.get("headers"), dict) else {}
    headers = {
        k: v
        for k, v in rawh.items()
        if isinstance(k, str)
        and HEADER_RE.match(k)
        and k.lower() not in ("authorization", "x-api-key", "host", "content-length")
        and isinstance(v, str)
        and HEADER_VALUE_RE.match(v)
    }
    out = {"url": url, "token": token, "models": models, "allowed": allowed, "headers": headers}
    if not token:
        out.update(client_id=client_id, client_secret=client_secret)
    return out


def _secret(v: object) -> str | None:
    """A token, client id or client secret: one short line, else None."""
    if not isinstance(v, str) or not v.strip() or len(v) > TOKEN_MAX or any(c in v for c in "\r\n\0"):
        return None
    return v.strip()


def is_gateway(value: object) -> bool:
    try:
        parse(value)
    except Refused:
        return False
    return True


def value(
    url: str,
    token: str | None,
    models: dict,
    headers: dict | None = None,
    allowed: list | None = None,
    client: tuple[str, str] | None = None,
) -> str:
    """The json text to keep in the key store (checked like a read). `client`: (client id, client secret) of a
    service principal, kept instead of a token."""
    text = json.dumps(
        {
            "url": url,
            **({"client_id": client[0], "client_secret": client[1]} if client else {"token": token}),
            "models": models,
            **({"allowed": list(allowed)} if allowed else {}),
            **({"headers": headers} if headers else {}),
        },
        separators=(",", ":"),
    )
    parse(text)
    return text


def read(root: Path, key: str) -> dict:
    from orch import keystore

    rows = {r["name"]: r for r in keystore.list_keys(root) if r.get("state") != "shadowed"}
    if key not in rows:
        raise Refused(f"There is no key named {key} in this workspace's key store.")
    if rows[key].get("type") != "json":
        raise Refused(f"The key {key} is not a gateway key.")
    return parse(keystore.get_value(root, key))


def keys(root: Path) -> list[str]:
    """The names of this workspace's gateway keys (json keys shaped like one)."""
    from orch import keystore

    out = []
    try:
        rows = keystore.list_keys(root)
    except (Refused, OSError):
        return []
    for r in rows:
        if r.get("type") != "json" or r.get("state") == "shadowed":
            continue
        try:
            if is_gateway(keystore.get_value(root, r["name"])):
                out.append(r["name"])
        except (Refused, OSError):
            continue
    return out


def _get_json(req, timeout: float, opener) -> object:
    """The json answer of one GET; None when it fails or is not json."""
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            return json.loads(r.read(2 * 1024 * 1024) or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def list_models(
    base_url: str, token: str, headers: dict | None = None, timeout: float = TIMEOUT, opener=None
) -> list[str]:
    """The gateway's model names, as its messages address takes them. First its Anthropic model list
    (`GET <url>/v1/models`: {"data": [{"id": ...}, ...]}); the Databricks AI Gateway lists its Unity Catalog
    names there (`system.ai.<model>`) and refuses the older endpoint names. When that list cannot be
    read, the workspace's serving endpoints (`GET <host>/api/2.0/serving-endpoints`). [] when neither."""
    req = urllib.request.Request(base_url.rstrip("/") + "/v1/models")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("anthropic-version", "2023-06-01")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = _get_json(req, timeout, opener)
    rows = data.get("data") if isinstance(data, dict) else None
    names = [
        e["id"]
        for e in rows or []
        if isinstance(e, dict) and isinstance(e.get("id"), str) and MODEL_RE.match(e["id"])
    ]
    if names:
        return list(dict.fromkeys(names))
    p = urllib.parse.urlsplit(base_url)
    req = urllib.request.Request(
        urllib.parse.urlunsplit((p.scheme, p.netloc, "/api/2.0/serving-endpoints", "", ""))
    )
    req.add_header("Authorization", "Bearer " + token)
    data = _get_json(req, timeout, opener)
    rows = data.get("endpoints") if isinstance(data, dict) else None
    names = [
        e["name"]
        for e in rows or []
        if isinstance(e, dict) and isinstance(e.get("name"), str) and MODEL_RE.match(e["name"])
    ]
    return list(dict.fromkeys(names))


def newest(names: list[str]) -> dict:
    """Per family the newest name that has the family's word (the highest version numbers in the name)."""

    def pick(word: str) -> str | None:
        hits = [n for n in names if word in n.lower()]
        return max(hits, key=lambda n: tuple(int(x) for x in re.findall(r"\d+", n)), default=None)

    return {f: m for f in MODELS if (m := pick(f))}


def models(
    base_url: str, token: str, timeout: float = TIMEOUT, opener=None, headers: dict | None = None
) -> dict:
    """The gateway's names for orch's models: per family the newest it lists (list_models). {} when the list
    cannot be read (the person then names them)."""
    return newest(list_models(base_url, token, headers, timeout, opener))


def _sign_in(cfg: dict, timeout: float, opener) -> tuple[str | None, str, str]:
    """(token, fact, next) of one OAuth sign-in of the key's service principal: client credentials at the
    workspace's token address (Databricks `POST <host>/oidc/v1/token`, scope all-apis). The token or None with
    plain words; never the client secret."""
    p = urllib.parse.urlsplit(cfg["url"])
    host = p.hostname or "the gateway"
    req = urllib.request.Request(
        urllib.parse.urlunsplit((p.scheme, p.netloc, "/oidc/v1/token", "", "")),
        data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": "all-apis"}).encode(),
        method="POST",
    )
    basic = base64.b64encode(f"{cfg['client_id']}:{cfg['client_secret']}".encode()).decode()
    req.add_header("Authorization", "Basic " + basic)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    again = (
        "Check the service principal's client id and secret (or make a new secret), "
        "then set the gateway up again."
    )
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            data = json.loads(r.read(64 * 1024) or b"{}")
    except urllib.error.HTTPError as e:
        why = reason(e, cfg["client_secret"])
        return (
            None,
            f"{host} refused the service principal's sign-in ({e.code}){': ' + why if why else ''}.",
            again,
        )
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = getattr(e, "reason", e)
        why = type(why).__name__ if not isinstance(why, str) else why
        return (
            None,
            f"{host} could not be reached to sign in ({str(why)[:80]}).",
            "Check the workspace address and this computer's internet connection.",
        )
    token = _secret(data.get("access_token")) if isinstance(data, dict) else None
    if not token:
        return None, f"{host} answered the sign-in without a token.", again
    return token, "", ""


def signed_in(cfg: dict, timeout: float = TIMEOUT, opener=None) -> dict:
    """The key with a token to send: its own, or for a service principal a fresh one from its OAuth sign-in
    (right before each turn, check and model list). Refused in plain words, never with the secret."""
    if cfg.get("token"):
        return cfg
    token, fact, nxt = _sign_in(cfg, timeout, opener)
    if not token:
        raise Refused(f"{fact} {nxt}")
    return {**cfg, "token": token}


def tools(root: Path | None = None) -> list[str]:
    """The helper tools whose adapter can run through a gateway (a `gateway` block), built-in ones first."""
    from orch import adapters, agentsdata

    out = []
    for name in agentsdata.load()["adapters"]:
        try:
            if spec(adapters.load(name, root)):
                out.append(name)
        except Refused:
            continue
    return out


# ---- the helper's environment ----------------------------------------------------------------------------


def spec(adapter: dict) -> dict | None:
    """The adapter's `gateway` block, checked; None when the tool cannot run through a gateway."""
    s = adapter.get("gateway")
    if not isinstance(s, dict):
        return None
    env_re = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
    url_env, token_env = s.get("url_env"), s.get("token_env")
    if not (
        isinstance(url_env, str)
        and env_re.match(url_env)
        and isinstance(token_env, str)
        and env_re.match(token_env)
    ):
        return None
    models_env = s.get("models_env") or {}
    if not isinstance(models_env, dict) or not all(
        k in MODELS and isinstance(v, str) and env_re.match(v) for k, v in models_env.items()
    ):
        return None
    headers_env = s.get("headers_env")
    if headers_env is not None and not (isinstance(headers_env, str) and env_re.match(headers_env)):
        return None
    sets = s.get("set") or {}
    drop = s.get("drop") or []
    if not isinstance(sets, dict) or not all(
        env_re.match(str(k)) and isinstance(v, str) for k, v in sets.items()
    ):
        return None
    if not isinstance(drop, list) or not all(isinstance(d, str) and env_re.match(d) for d in drop):
        return None
    return {
        "url_env": url_env,
        "token_env": token_env,
        "models_env": dict(models_env),
        "headers_env": headers_env,
        "set": dict(sets),
        "drop": list(drop),
    }


def helper_env(s: dict, cfg: dict, env: dict) -> dict:
    """The helper's environment for one turn: every other sign-in and gateway setting taken out, then this
    gateway's address, token, model names and headers."""
    gone = set(s["drop"]) | {s["url_env"], s["token_env"], *s["models_env"].values()}
    if s["headers_env"]:
        gone.add(s["headers_env"])
    out = {k: v for k, v in env.items() if k not in gone}
    out.update(s["set"])
    out[s["url_env"]] = cfg["url"]
    out[s["token_env"]] = cfg["token"]
    for fam, var in s["models_env"].items():
        m = cfg["models"].get(fam)
        if m:
            out[var] = m
    if s["headers_env"] and cfg["headers"]:
        out[s["headers_env"]] = "\n".join(f"{k}: {v}" for k, v in cfg["headers"].items())
    return out


# ---- spend -----------------------------------------------------------------------------------------------


def turn_spend(out: str) -> dict:
    """{"usd", "tokens"} of one turn from the tool's last result line: the tokens of each model at orch's
    price list; without them, the dollars the tool reports; nothing: unknown (None), never 0."""
    from orch import usage

    last = None
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("type") == "result":
            last = d
    if last is None:
        return {"usd": None, "tokens": None}

    def n(u: dict, k: str) -> int:
        v = u.get(k)
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0

    per = last.get("modelUsage")
    usd, tokens, priced = 0.0, 0, False
    if isinstance(per, dict):
        for model, u in per.items():
            if not isinstance(u, dict):
                continue
            plain, out_t = n(u, "inputTokens"), n(u, "outputTokens")
            write, read_t = n(u, "cacheCreationInputTokens"), n(u, "cacheReadInputTokens")
            tokens += plain + out_t + write + read_t
            if usage.price(model) is not None:
                usd += usage._cost(model, plain, write, read_t, out_t)
                priced = True
    if priced:
        return {"usd": round(usd, 6), "tokens": tokens or None}
    cost = last.get("total_cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
        return {"usd": round(float(cost), 6), "tokens": tokens or None}
    return {"usd": None, "tokens": tokens or None}


# ---- does it work ----------------------------------------------------------------------------------------


def _test_model(cfg: dict) -> tuple[str, str]:
    for fam in ("haiku", "sonnet", "opus"):  # the cheapest model the gateway names
        if cfg["models"].get(fam):
            return fam, cfg["models"][fam]
    raise Refused("The gateway key names no model.")


REASON_MAX = 200
_TOKENISH = re.compile(r"(?i)\b(?:dapi|sk-ant-)[A-Za-z0-9_-]{8,}|[A-Za-z0-9_+/=-]{32,}")
_TOKEN_WORDS = re.compile(r"(?i)\b(?:token|credential|unauthori[sz]ed|unauthenticated|authenticat|expired)")


def reason(e: urllib.error.HTTPError, token: str = "") -> str:
    """The gateway's own short reason for a refused message: `message` of its json answer (Databricks:
    {"error_code", "message"}; Anthropic: {"error": {"message"}}), one line, at most REASON_MAX characters,
    with the token and anything else that looks like one taken out. "" when there is none."""
    try:
        raw = e.read(16 * 1024)
        d = json.loads(raw or b"{}")
    except (OSError, ValueError, AttributeError):
        return ""
    msg = d.get("message") if isinstance(d, dict) else None
    if not isinstance(msg, str) and isinstance(d, dict) and isinstance(d.get("error"), dict):
        msg = d["error"].get("message")
    if not isinstance(msg, str) and isinstance(d, dict):  # OAuth: {"error", "error_description"}
        msg = d.get("error_description")
    if not isinstance(msg, str):
        return ""
    if token:
        msg = msg.replace(token, "[hidden]")
    msg = _TOKENISH.sub("[hidden]", msg)
    msg = " ".join("".join(c if c.isprintable() else " " for c in msg).split()).rstrip(".")
    return msg if len(msg) <= REASON_MAX else msg[: REASON_MAX - 3].rstrip() + "..."


def _about_token(why: str) -> bool:
    return bool(_TOKEN_WORDS.search(why))


def check(cfg: dict, timeout: float = TIMEOUT, opener=None) -> dict:
    """Send one tiny message through the gateway. {"ok", "fact", "next", "model", "status"}: plain words and
    the gateway's own short reason (reason()), never the token or the gateway's raw answer."""
    fam, model = _test_model(cfg)
    if not cfg.get("token"):
        token, fact, nxt = _sign_in(cfg, timeout, opener)
        if not token:
            return {"ok": False, "model": fam, "status": None, "fact": fact, "next": nxt}
        cfg = {**cfg, "token": token}
    body = json.dumps(
        {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]}
    ).encode()
    req = urllib.request.Request(cfg["url"] + "/v1/messages", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("anthropic-version", "2023-06-01")
    req.add_header("Authorization", "Bearer " + cfg["token"])
    for k, v in cfg["headers"].items():
        req.add_header(k, v)
    out = {"ok": False, "model": fam, "status": None}
    host = urllib.parse.urlsplit(cfg["url"]).hostname or "the gateway"
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            out["status"] = r.status
            try:
                data = json.loads(r.read(64 * 1024) or b"{}")
            except ValueError:
                data = None
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        why = reason(e, cfg["token"])
        said = f": {why}" if why else ""
        if e.code == 401 or (e.code == 403 and (not why or _about_token(why))):
            return {
                **out,
                "fact": f"{host} refused the token ({e.code}){said}.",
                "next": "Make a new token in the gateway's workspace and set the gateway up again.",
            }
        if e.code == 403:
            return {
                **out,
                "fact": f"{host} refused the model {model} ({e.code}){said}.",
                "next": "Pick another of the models the gateway lists, or ask its admin for access.",
            }
        if e.code in (400, 404):
            return {
                **out,
                "fact": f"{host} does not know the address or the model {model} ({e.code}){said}.",
                "next": "Check the workspace address and the model names, then set the gateway up again.",
            }
        if e.code == 429:
            return {
                **out,
                "fact": f"{host} answers but is at its rate limit now (429).",
                "next": "Try again in a few minutes or raise the gateway's rate limit.",
            }
        return {
            **out,
            "fact": f"{host} answered with an error ({e.code}){said}.",
            "next": "Try again later; if it stays, check the gateway in its workspace.",
        }
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = getattr(e, "reason", e)
        why = type(why).__name__ if not isinstance(why, str) else why
        return {
            **out,
            "fact": f"{host} could not be reached ({str(why)[:80]}).",
            "next": "Check the workspace address and this computer's internet connection.",
        }
    if not isinstance(data, dict) or data.get("type") != "message":
        return {
            **out,
            "fact": f"{host} answered, but not like an Anthropic gateway.",
            "next": "Check the workspace address: it must be the gateway's Anthropic address.",
        }
    return {**out, "ok": True, "fact": f"{host} answers with {model}.", "next": ""}
