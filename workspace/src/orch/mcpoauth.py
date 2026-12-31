"""orch's own MCP sign-in flow (ORCH-4406; MCP authorization spec, OAuth 2.1 with PKCE).

    orch mcp signin <name>            the browser opens; after Allow it comes back to a one-time address on
                                      127.0.0.1 (one random port, one request, state checked, then closed)
    orch mcp signin <name> --start    only print the sign-in address (another device, a dashboard)
    orch mcp signin <name> --finish   paste the address the browser landed on (read from stdin)

Steps, each a test in test_mcpsignin.py:
1. The server is asked without a token; a 401 names its protected-resource metadata (RFC 9728) in
   WWW-Authenticate (`resource_metadata`, `scope`). Else the well-known places of the server's address, also
   when it answers this first call without a token (Google). Nothing published there: it needs no sign-in.
   The metadata's `resource` must be the server's own address (same origin, a prefix of its path).
2. Its first authorization server's metadata (RFC 8414, then OpenID): its `issuer` must be that server.
   Legacy servers (no resource metadata): the server's origin is the authorization server, with the default
   /authorize, /token and /register when it publishes no metadata.
3. The client: an orch key the person named (`--client <key>`: a token = client id, or json {client_id,
   client_secret}), else one registered on the spot (RFC 7591), kept per authorization server with its exact
   loopback address and used again while that port is free. With an https return address (mcpreturn.py,
   contracts/mcp-return.md) a client description can take the registration's place.
4. S256 PKCE only (refused when the metadata lists methods without S256), a random state, the resource
   indicator (RFC 8707) = the server's address, the scopes the entry names (`orch mcp add --scope`), else
   those from the 401 or the resource metadata. Google only: access_type=offline and prompt=consent, or the
   sign-in could not be renewed.
5. The answer: state compared in constant time, `iss` checked when present or announced (RFC 9207), the code
   exchanged once at the token endpoint; Bearer tokens only.
Every address orch talks to is https (the loopback callback is the only http one), redirects are never
followed (a token or a code must not travel on), answers are read up to 1 MB with a 15-second limit.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from orch.errors import Refused

TIMEOUT = 15
LIMIT = 1024 * 1024
PENDING_SECONDS = 600
CALLBACK = "/callback"
PROTOCOL = "2025-06-18"
# Google gives a refresh token only when asked for offline access, on a repeat sign-in only after new consent
GOOGLE_HOST = "accounts.google.com"


class Denied(Refused):
    """The authorization server refused (invalid_grant and the like): a new sign-in is needed."""


class NoWay(Refused):
    """This https return address does not work with this sign-in server (or not now): another way back may."""


class UnknownClient(Denied):
    """It refused orch itself (invalid_client): a kept registration is of no use any more."""


# --------------------------------------------------------------------------------------------- http


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: ANN002, ANN003 - never follow: a code or token stays here
        return None


def _http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict, bytes]:
    """One request, no redirects. (status, lower-case headers, body). Network trouble: Refused."""
    from orch import net

    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=net._tls()))
    try:
        r = opener.open(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        r = e
    except (urllib.error.URLError, TimeoutError, OSError):
        raise Refused(f"Can't reach {urllib.parse.urlsplit(url).hostname} right now. Try again.") from None
    with contextlib.closing(r):
        raw = r.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise Refused("The sign-in server sent an answer that is too big.")
        hdrs = {k.lower(): v for k, v in (r.headers.items() if r.headers else [])}
        return r.status if hasattr(r, "status") else r.code, hdrs, raw


fetch = _http  # tests put a fake in its place


PLAIN_HOST = re.compile(r"(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?|\[[0-9A-Fa-f:.]+\])(?::\d+)?\Z")


def _https(url) -> str:
    if not isinstance(url, str):
        raise Refused("The sign-in server named an address that is not an https address.")
    u = url.strip()
    if not u.isascii() or re.search(r"[\x00-\x20\x7f]", u):  # what the person sees is what is used
        raise Refused("The sign-in server named an address that is not an https address.")
    try:
        p = urllib.parse.urlsplit(u)
        _ = p.port  # a bad port raises here
    except ValueError:
        raise Refused("The sign-in server named an address that is not an https address.") from None
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.fragment:
        raise Refused("The sign-in server named an address that is not an https address.")
    if "\\" in u or not PLAIN_HOST.match(p.netloc):  # a browser would go to another host than the one shown
        raise Refused("The sign-in server named an address that is not an https address.")
    return url.strip()


def _json(status: int, raw: bytes) -> dict | None:
    if status != 200:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return doc if isinstance(doc, dict) else None


def _get(url: str) -> dict | None:
    status, _h, raw = fetch("GET", _https(url), {"Accept": "application/json"}, None)
    if status not in (200, 404, 410):  # only "not there" lets discovery try the next place or the old spec
        raise Refused(f"The sign-in details could not be read now (the server answered {status}). Try again.")
    return _json(status, raw)


def _origin(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def _path(url: str) -> str:
    return urllib.parse.urlsplit(url).path.rstrip("/")


def canonical(url: str) -> str:
    """The resource indicator of a server address: lower-case scheme and host, no fragment."""
    p = urllib.parse.urlsplit(url.strip())
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path, p.query, ""))


# ---------------------------------------------------------------------------------------- discovery

_AUTH_PARAM = re.compile(r'([A-Za-z_]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))')


def _www_auth(value: str | None) -> dict:
    """The parameters of a Bearer WWW-Authenticate answer: resource_metadata, scope, error."""
    if not value or not value.strip().lower().startswith("bearer"):
        return {}
    return {
        m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3))
        for m in _AUTH_PARAM.finditer(value[6:])
    }


def _probe(server_url: str) -> dict:
    """Ask the server without a token. {} when it does not answer 401 with Bearer parameters."""
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "orch", "version": "1"},
            },
        }
    )
    status, hdrs, _raw = fetch(
        "POST",
        _https(server_url),
        {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
        },
        body.encode(),
    )
    if status != 401:
        return {"status": status}
    return {"status": 401, **_www_auth(hdrs.get("www-authenticate"))}


def _resource_ok(resource, server_url: str) -> bool:
    if not isinstance(resource, str):
        return False
    r, s = canonical(resource), canonical(server_url)
    return _same_origin(r, s) and (_path(s) + "/").startswith(_path(r) + "/")


def _same_origin(a: str, b: str) -> bool:
    """One origin, with or without the usual https port written out."""

    def plain(url: str) -> str:
        o = _origin(url)
        return o.removesuffix(":443") if o.startswith("https://") else o

    return plain(a) == plain(b)


def resource_metadata(server_url: str, hint: str | None) -> dict | None:
    """RFC 9728: the hint from the 401 first, then the well-known places for the address's path and root."""
    tries = []
    if hint:
        tries.append(hint)
    o, p = _origin(server_url), _path(server_url)
    if p:
        tries.append(f"{o}/.well-known/oauth-protected-resource{p}")
    tries.append(f"{o}/.well-known/oauth-protected-resource")
    for url in tries:
        doc = _get(url)
        if doc is None:
            continue
        if not _resource_ok(doc.get("resource"), server_url):
            raise Refused("The server's sign-in details are for another address. orch did not sign in.")
        servers = doc.get("authorization_servers")
        if not isinstance(servers, list) or not servers or not isinstance(servers[0], str):
            raise Refused("The server does not say where to sign in.")
        return doc
    return None


def server_metadata(issuer: str) -> dict | None:
    """RFC 8414 / OpenID discovery for an authorization server; its issuer must be the one asked for."""
    issuer = _https(issuer).rstrip("/")
    o, p = _origin(issuer), _path(issuer)
    tries = (
        [
            f"{o}/.well-known/oauth-authorization-server{p}",
            f"{o}/.well-known/openid-configuration{p}",
            f"{o}{p}/.well-known/openid-configuration",
        ]
        if p
        else [f"{o}/.well-known/oauth-authorization-server", f"{o}/.well-known/openid-configuration"]
    )
    for url in tries:
        doc = _get(url)
        if doc is None:
            continue
        if not isinstance(doc.get("issuer"), str) or doc["issuer"].rstrip("/") != issuer:
            raise Refused("The sign-in server's details name another server. orch did not sign in.")
        return doc
    return None


def discover(server_url: str, chosen: list[str] | None = None) -> dict:
    """Where and how to sign in to one MCP server: {issuer, authorization_endpoint, token_endpoint,
    registration_endpoint, client_document, scope, resource, iss_param, auth_methods}. chosen: the scopes the
    entry names; asked for instead of everything the server lists."""
    probe = _probe(server_url)
    is_open = bool(probe.get("status")) and probe["status"] < 300
    # Google's servers answer the first call openly, a token is for the tools: what they publish counts
    try:
        prm = resource_metadata(server_url, probe.get("resource_metadata"))
    except Refused as e:
        if is_open:
            raise Refused(f"This server answered without a sign-in, so it may need none. {e}") from None
        raise
    if prm is None and is_open:
        raise Refused("This server answered without a sign-in: it needs none.")
    if prm is not None:
        issuer = prm["authorization_servers"][0]
        meta = server_metadata(issuer)
        if meta is None:
            raise Refused("The sign-in server publishes no sign-in details. orch cannot sign in to it.")
        resource = canonical(prm["resource"])
        scopes = prm.get("scopes_supported") if isinstance(prm.get("scopes_supported"), list) else []
    else:  # the older spec: the server's own origin signs in, default places when it publishes nothing
        issuer = _origin(server_url)
        meta = server_metadata(issuer) or {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "registration_endpoint": issuer + "/register",
        }
        resource = canonical(server_url)
        scopes = []
    methods = meta.get("code_challenge_methods_supported")
    if methods is not None and (not isinstance(methods, list) or "S256" not in methods):
        raise Refused(
            "The sign-in server does not offer the safe sign-in method (PKCE S256). orch did not sign in."
        )
    scope = " ".join(chosen or []) or probe.get("scope")
    scope = scope or " ".join(s for s in scopes if isinstance(s, str) and " " not in s)
    # whose account it is: asked for only next to the server's own scopes (alone it would replace its default)
    # and only when the sign-in server offers both
    offered = meta.get("scopes_supported") if isinstance(meta.get("scopes_supported"), list) else []
    if scope and {"openid", "email"} <= {s for s in offered if isinstance(s, str)}:
        scope = " ".join(dict.fromkeys([*scope.split(), "openid", "email"]))
    reg, who = meta.get("registration_endpoint"), meta.get("userinfo_endpoint")
    return {
        "issuer": issuer.rstrip("/"),
        "authorization_endpoint": _https(meta.get("authorization_endpoint")),
        "token_endpoint": _https(meta.get("token_endpoint")),
        "registration_endpoint": _https(reg) if reg else None,
        "userinfo_endpoint": who if isinstance(who, str) and who.startswith("https://") else None,
        "scope": scope or None,
        "resource": resource,
        "pkce": bool(methods),
        "client_document": meta.get("client_id_metadata_document_supported") is True,
        "iss_param": bool(meta.get("authorization_response_iss_parameter_supported")),
        "auth_methods": [m for m in methods_of(meta) if isinstance(m, str)],
    }


def methods_of(meta: dict) -> list:
    """How the token endpoint knows a client, as its metadata lists it; anything but a list: nothing said."""
    got = meta.get("token_endpoint_auth_methods_supported")
    return got if isinstance(got, list) else []


# ------------------------------------------------------------------------------------------- client


def _clients_dir(root: Path, create: bool) -> Path | None:
    from orch import home as orch_home
    from orch import mcpsignin

    d = mcpsignin._dir(root, create)
    if d is None:
        return None
    c = d / "clients"
    if create:
        orch_home._private_dir(c, d.parent.parent)
    return c if c.is_dir() else None


def _client_file(root: Path, issuer: str, create: bool, redirect: str | None = None) -> Path | None:
    """One file per issuer for the loopback client, one more per https return address."""
    d = _clients_dir(root, create)
    what = f"{issuer}\n{redirect}" if _is_https(redirect) else issuer
    return d / (hashlib.sha256(what.encode()).hexdigest()[:32] + ".json") if d is not None else None


def _is_https(url) -> bool:
    return isinstance(url, str) and url.startswith("https://")


def kept_client(root: Path, issuer: str, redirect: str | None = None) -> dict | None:
    """The registration kept for this issuer (and this https return address); None when there is none or its
    secret has run out."""
    from orch import mcpsignin

    p = _client_file(root, issuer, create=False, redirect=redirect)
    try:
        doc = mcpsignin._read_file(p) if p is not None else None
    except Refused:  # an unreadable file is no registration: the sign-in registers again and writes it anew
        doc = None
    if not doc or doc.get("issuer") != issuer or not isinstance(doc.get("client_id"), str):
        return None
    if _is_https(redirect) and doc.get("redirect_uri") != redirect:
        return None
    ends = doc.get("secret_ends")
    if isinstance(ends, (int, float)) and 0 < ends <= time.time() + PENDING_SECONDS:
        return None
    return doc


def forget_client(root: Path, issuer, client_id) -> None:
    """The sign-in server no longer knows this registration: the next sign-in registers again. A client the
    person gave and a client description are not kept here, so they are never touched."""
    from orch import mcpsignin

    d = _clients_dir(root, create=False)
    for p in d.glob("*.json") if d is not None and client_id else ():
        try:
            doc = mcpsignin._read_file(p) or {}
        except Refused:  # another server's unreadable file: not this registration
            continue
        if doc.get("issuer") == issuer and doc.get("client_id") == client_id:
            with contextlib.suppress(OSError):
                p.unlink()


def _https_client(root: Path, meta: dict, via: str) -> dict:
    """The client for an https return address (contracts/mcp-return.md section 3)."""
    from orch import mcpreturn

    at = mcpreturn.address(root, via, meta["issuer"])
    described = {"client_id": at["client"], "client_secret": None, "redirect_uri": at["return"]}
    if via == mcpreturn.RELAY and meta.get("client_document"):
        return described
    if meta.get("registration_endpoint"):
        return kept_client(root, meta["issuer"], at["return"]) or register(root, meta, at["return"])
    if meta.get("client_document"):
        if mcpreturn.reachable(at["client"]):
            return described
        raise Refused(
            "This sign-in server must read orch's description at the workspace's https address, and that "
            "address is on a private network. Keep a client of your own as an orch key and use it instead."
        )
    return register(root, meta, at["return"])  # says that a client set up by hand is needed


def given_client(root: Path, key: str) -> dict:
    """The OAuth client a person keeps as an orch key: a token (the client id) or json {client_id,
    client_secret}. Never shown."""
    from orch import keystore

    try:
        value = keystore.get_value(root, key)
    except Refused:
        raise Refused(
            f"There is no orch key named {key}. Add it first, as json with client_id (and client_secret): "
            f"orch secret add {key} --type json"
        ) from None
    if isinstance(value, str) and value.lstrip().startswith("{"):  # a json key comes back as its text
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    # only a key made for this: json with a client_id (a plain API key is never sent as a client id)
    cid, sec = (
        (value.get("client_id"), value.get("client_secret")) if isinstance(value, dict) else (None, None)
    )
    if not isinstance(cid, str) or not cid.strip():
        raise Refused(
            f"The key {key} is not a sign-in client: keep it as json with client_id (and client_secret)."
        )
    return {"client_id": cid.strip(), "client_secret": sec if isinstance(sec, str) else None, "key": key}


def register(root: Path, meta: dict, redirect: str) -> dict:
    """Dynamic client registration (RFC 7591) for exactly this return address; kept per issuer (and per https
    return address)."""
    from orch import home as orch_home
    from orch import mcpreturn

    if not meta.get("registration_endpoint"):
        raise Refused(
            "This sign-in server needs a client that is set up by hand. Keep its client id as an orch key "
            "and "
            "sign in with: orch mcp signin <name> --client <key>"
        )
    body = json.dumps(mcpreturn.metadata(redirect)).encode()
    status, _h, raw = fetch(
        "POST",
        meta["registration_endpoint"],
        {"Content-Type": "application/json", "Accept": "application/json"},
        body,
    )
    doc = _json(200 if status in (200, 201) else status, raw)
    if not doc or not isinstance(doc.get("client_id"), str):
        raise Refused("The sign-in server did not register orch. Try again later.")
    if _is_https(redirect) and doc.get("redirect_uris", [redirect]) != [redirect]:
        raise Refused("The sign-in server registered orch with another return address. orch did not sign in.")
    ends = doc.get("client_secret_expires_at")
    client = {
        "issuer": meta["issuer"],
        "client_id": doc["client_id"],
        "redirect_uri": redirect,
        "client_secret": doc.get("client_secret") if isinstance(doc.get("client_secret"), str) else None,
        "secret_ends": ends if isinstance(ends, (int, float)) and not isinstance(ends, bool) else None,
    }
    p = _client_file(root, meta["issuer"], create=True, redirect=redirect)
    orch_home._write_private(p, json.dumps(client, indent=2) + "\n")
    return client


# ----------------------------------------------------------------------------------------- the flow


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def host(url: str) -> str:
    """Where a checked address (_https) goes, as a person reads it: its host, and a port when it names one."""
    p = urllib.parse.urlsplit(url)
    return (p.hostname or "") + (f":{p.port}" if p.port else "")


def start(
    root: Path,
    name: str,
    *,
    port: int | None = None,
    client_key: str | None = None,
    bind: bool = False,
    via: str | None = None,
    another: bool = False,
    save=None,
) -> dict:
    """Begin a sign-in: discovery, the client, PKCE and state, kept as the server's pending sign-in (10
    minutes, outside the folder). {url (to open in a browser), host (of that page), redirect, port, sock}.
    port: the loopback port the caller listens on; None: the kept client's port, else a free one. bind: orch
    listens itself; the listener is bound before the client is chosen (the kept client's port when free,
    else a new one) and comes back as `sock`, so no other program can take the port in between. via:
    "workspace" or "relay" brings the answer to that https address instead (mcpreturn.py); port and sock are
    then None. another: the provider asks which account, also when the browser is signed in there already.
    save: keeps the pending sign-in in place of mcpsignin.pending_write (mcpweb.py: only while no newer one
    began)."""
    from orch import mcpreturn, mcpsignin

    mcpsignin.pending_sweep(root, PENDING_SECONDS)
    t = mcpsignin.target(root, name)
    if not t["server"].get("url"):
        raise Refused(
            f"{name} is a program, not an address: give it a key with orch mcp signin {name} --token"
        )
    chosen = t["server"].get("scopes") or []
    meta = discover(t["server"]["url"], chosen)
    if via and not meta.get(
        "pkce"
    ):  # the code passes other computers: it must be worthless without the verifier
        raise NoWay("This sign-in server does not say that it uses the safe sign-in method (PKCE S256).")
    kept = None if client_key or via else kept_client(root, meta["issuer"])
    sock = None
    kept_port = (
        urllib.parse.urlsplit(kept["redirect_uri"]).port if kept and kept.get("redirect_uri") else None
    )
    if via:
        port = None
    elif bind:
        try:
            sock, port = listen(kept_port or 0)
        except OSError:
            sock, port = listen(0)
    elif port is None:
        port = kept_port or _free_port()
    try:
        want = (
            mcpreturn.address(root, via, meta["issuer"])["return"]
            if via
            else f"http://127.0.0.1:{port}{CALLBACK}"
        )
        if client_key:
            client = {**given_client(root, client_key), "redirect_uri": want}
        elif via:
            try:
                client = _https_client(root, meta, via)
            except Refused as e:
                raise NoWay(str(e)) from None
        elif kept is not None and kept.get("redirect_uri") == want:
            client = kept
        else:
            client = register(root, meta, want)
        verifier = _b64(secrets.token_bytes(48))
        state = _b64(secrets.token_bytes(24))
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": client["redirect_uri"],
            "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
            "state": state,
            "resource": meta["resource"],
        }
        if meta.get("scope"):
            q["scope"] = meta["scope"]
        ask = ["select_account"] if another else []
        if urllib.parse.urlsplit(meta["authorization_endpoint"]).hostname == GOOGLE_HOST:
            q["access_type"] = "offline"
            ask.insert(0, "consent")
        if ask:
            q["prompt"] = " ".join(ask)
        sep = "&" if urllib.parse.urlsplit(meta["authorization_endpoint"]).query else "?"
        url = meta["authorization_endpoint"] + sep + urllib.parse.urlencode(q)
        (save or mcpsignin.pending_write)(
            root,
            t["name"],
            {
                "name": t["name"],
                "source": t["source"],
                "where": t["where"],
                "state": state,
                "verifier": verifier,
                "meta": meta,
                "client": client,
                "chosen": chosen,
                "created": time.time(),
            },
        )
        return {
            "url": url,
            "host": host(url),
            "redirect": client["redirect_uri"],
            "port": port,
            "sock": sock,
            "state": state,
        }
    except BaseException:
        if sock is not None:
            sock.close()
        raise


def finish(root: Path, name: str, address: str, *, hold: bool = False) -> dict:
    """End a sign-in with the address the browser came back to: checks, the code exchange, the record. hold:
    nothing is kept yet; the caller gets {source, where, tokens, oauth, account} and keeps it after the person
    confirmed the account (mcpweb.py)."""
    from orch import mcpsignin

    pend = mcpsignin.pending_read(root, name)
    if not pend or time.time() - float(pend.get("created") or 0) > PENDING_SECONDS:
        mcpsignin.pending_drop(root, name)
        raise Refused(
            f"No sign-in of {name} is waiting (they last 10 minutes). Start again: orch mcp signin {name}"
        )
    came = (address or "").strip()
    want = pend["client"]["redirect_uri"]
    if _is_https(want) and came.partition("?")[0] != want:  # one address per sign-in server (mix-up)
        raise Refused("This address does not belong to the sign-in orch started. Start again.")
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(came).query)
    except ValueError:  # cut off in the middle, or no address at all
        raise Refused(
            "This address holds no sign-in answer. Paste the whole address the browser shows."
        ) from None
    if any(len(v) > 1 for v in q.values()):  # two readers could take two different ones
        raise Refused("This address does not belong to the sign-in orch started. Start again.")
    one = {k: v[0] for k, v in q.items() if v}
    if not hmac.compare_digest(str(one.get("state", "")).encode(), str(pend["state"]).encode()):
        raise Refused("This address does not belong to the sign-in orch started. Start again.")
    meta = pend["meta"]
    if ("iss" in one or meta.get("iss_param")) and str(one.get("iss", "")).rstrip("/") != meta["issuer"]:
        mcpsignin.pending_drop(root, name, pend["state"])
        raise Refused("The answer came from another sign-in server. orch did not sign in.")
    if one.get("error"):
        mcpsignin.pending_drop(root, name, pend["state"])
        # the sign-in server's own word: never its control characters on the person's terminal
        word = "".join(c for c in one["error"] if c.isprintable())[:60]
        raise Refused(f"The sign-in was not allowed ({word}).")
    if not one.get("code"):
        raise Refused("This address holds no sign-in answer. Paste the whole address the browser shows.")
    t = mcpsignin.target(root, name)
    chosen = pend.get("chosen") or []
    if (
        t["source"] != pend["source"]
        or t["where"] != pend["where"]
        or not mcpsignin.same_scopes(chosen, t["scopes"])
    ):
        mcpsignin.pending_drop(root, name, pend["state"])
        raise Refused(f"{name} changed during the sign-in. Start again.")
    client = pend["client"]
    try:
        tokens = _token_call(
            meta["token_endpoint"],
            client,
            meta.get("auth_methods") or [],
            {
                "grant_type": "authorization_code",
                "code": one["code"],
                "redirect_uri": client["redirect_uri"],
                "code_verifier": pend["verifier"],
                "resource": meta["resource"],
            },
        )
    except UnknownClient:
        forget_client(root, meta["issuer"], client["client_id"])
        mcpsignin.pending_drop(root, name, pend["state"])
        raise
    mcpsignin.pending_drop(root, name, pend["state"])
    oauth = {
        "issuer": meta["issuer"],
        "token_endpoint": meta["token_endpoint"],
        "resource": meta["resource"],
        "scope": meta.get("scope"),
        "chosen": chosen,
        "client_id": client["client_id"],
        "client_secret": client.get("client_secret"),
        "auth_methods": meta.get("auth_methods") or [],
    }
    account = tokens.pop("account", None) or _who(meta, tokens["access_token"])
    if hold:
        return {
            "source": t["source"],
            "where": t["where"],
            "tokens": tokens,
            "oauth": oauth,
            "account": account,
        }
    mcpsignin.save_oauth(root, t, tokens, oauth, account=account)
    return {
        "name": t["name"],
        "expires_at": tokens.get("expires_at"),
        "refresh": bool(tokens.get("refresh_token")),
    }


ACCOUNT_CLAIMS = ("email", "preferred_username", "name")


def _account(claims) -> str | None:
    """The account as a person knows it, from what the sign-in server says about it: one plain line."""
    for k in ACCOUNT_CLAIMS:
        v = claims.get(k) if isinstance(claims, dict) else None
        if isinstance(v, str) and v.strip() and v.isprintable():
            return v.strip()[:120]
    return None


def _id_account(token) -> str | None:
    """The account an ID token names. It came straight from the token endpoint over https, so the
    token is not checked again (OpenID Connect Core 3.1.3.7); the name is only shown to the person, never
    trusted for anything."""
    try:
        part = token.split(".")[1]
        return _account(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))))
    except (AttributeError, IndexError, ValueError):
        return None


def _who(meta: dict, access: str) -> str | None:
    """Ask the sign-in server whose account this is (OpenID userinfo). Many do not say: None."""
    url = meta.get("userinfo_endpoint")
    if not url or _origin(url) != _origin(meta["issuer"]):  # the token goes to the sign-in server only
        return None
    with contextlib.suppress(Refused, ValueError):
        status, _h, raw = fetch(
            "GET", url, {"Authorization": f"Bearer {access}", "Accept": "application/json"}, None
        )
        return _account(_json(status, raw))
    return None


def refresh(rec: dict) -> dict:
    """A new access token from the record's refresh token, at the token endpoint kept at sign-in (never one
    found again). Denied when the server refuses the grant; Refused when it cannot be reached."""
    o = rec.get("oauth") or {}
    client = {"client_id": o.get("client_id"), "client_secret": o.get("client_secret")}
    form = {"grant_type": "refresh_token", "refresh_token": rec["refresh_token"]}
    if o.get("resource"):
        form["resource"] = o["resource"]
    return _token_call(_https(o.get("token_endpoint")), client, o.get("auth_methods") or [], form)


def _token_call(endpoint: str, client: dict, methods: list, form: dict) -> dict:
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    form = dict(form)
    sec = client.get("client_secret")
    if sec and "client_secret_post" in methods and "client_secret_basic" not in methods:
        form.update(client_id=client["client_id"], client_secret=sec)
    elif sec:
        pair = f"{urllib.parse.quote(client['client_id'], safe='')}:{urllib.parse.quote(sec, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        form["client_id"] = client["client_id"]
    status, _h, raw = fetch("POST", _https(endpoint), headers, urllib.parse.urlencode(form).encode())
    doc = None
    with contextlib.suppress(ValueError, UnicodeDecodeError):
        doc = json.loads(raw.decode("utf-8"))
    if (
        status in (400, 401)
        and isinstance(doc, dict)
        and doc.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client")
    ):
        kind = UnknownClient if doc["error"] == "invalid_client" else Denied
        raise kind("The sign-in server refused: sign in again.")
    if status != 200 or not isinstance(doc, dict):
        raise Refused(f"The sign-in server answered {status}. Try again later.")
    tok = doc.get("access_token")
    ttype = doc.get("token_type")
    if not isinstance(tok, str) or not tok or (isinstance(ttype, str) and ttype.lower() != "bearer"):
        raise Refused("The sign-in server sent no usable token.")
    from orch import mcpsignin

    mcpsignin.check_token(tok)
    out = {"access_token": tok, "refresh_token": None, "expires_at": None}
    if isinstance(doc.get("refresh_token"), str) and doc["refresh_token"]:
        out["refresh_token"] = doc["refresh_token"]
    if form.get("grant_type") == "authorization_code":
        out["account"] = _id_account(doc.get("id_token"))
    exp = doc.get("expires_in")
    # some servers send the number as text (a very long one is no lifetime, and int() refuses it)
    if isinstance(exp, str) and exp.isascii() and exp.isdigit() and len(exp) <= 12:
        exp = int(exp)
    if isinstance(exp, (int, float)) and not isinstance(exp, bool) and 0 < exp < 10 * 365 * 86400:
        out["expires_at"] = int(time.time() + exp)
    return out


# ----------------------------------------------------------------------------------- the callback


DONE_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>orch</title>"
    b"<p style='font:16px system-ui;margin:3em'>Signed in. You can close this window.</p>"
)
CONFIRM_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>orch</title>"
    b"<p style='font:16px system-ui;margin:3em'>Almost done. Go back to orch and confirm the account.</p>"
)


REFUSED_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>orch</title>"
    b"<p style='font:16px system-ui;margin:3em'>The sign-in did not finish. Try again in orch.</p>"
)


def _free_port() -> int:
    sock, port = listen(0)
    sock.close()
    return port


def listen(port: int = 0):
    """The one-time loopback listener: (socket, port). Bound to 127.0.0.1 only."""
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", port))
    s.listen(4)
    return s, s.getsockname()[1]


def wait_callback(sock, deadline: float, state: str, stop=None, page: bytes = DONE_PAGE) -> str | None:
    """Wait for the one request to the callback path that carries this sign-in's state; answer it and return
    its address (as the browser showed it), or None at the deadline or when stop() says so. Any other request
    (another path, another state) gets 404 and is not counted. The socket is closed at the end."""

    sock.settimeout(0.5)
    port = sock.getsockname()[1]
    try:
        while time.time() < deadline and not (stop and stop()):
            try:
                conn, _addr = sock.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(5)
                try:
                    head = conn.recv(8192).decode("latin-1")
                except OSError:
                    continue
                line = head.split("\r\n", 1)[0].split(" ")
                try:
                    parts = urllib.parse.urlsplit(line[1]) if len(line) >= 2 else None
                except ValueError:  # an address that cannot be read is a wrong request, not the end
                    parts = None
                got = urllib.parse.parse_qs(parts.query).get("state", [""])[0] if parts else ""
                if (
                    parts is None
                    or line[0] != "GET"
                    or parts.path != CALLBACK
                    or not hmac.compare_digest(got.encode(), state.encode())
                ):
                    with contextlib.suppress(OSError):
                        conn.sendall(
                            b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                        )
                    continue
                say = page if "code" in urllib.parse.parse_qs(parts.query) else REFUSED_PAGE
                with contextlib.suppress(OSError):
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                        b"Cache-Control: no-store\r\n"
                        + f"Content-Length: {len(say)}\r\nConnection: close\r\n\r\n".encode()
                        + say
                    )
                return f"http://127.0.0.1:{port}{line[1]}"
        return None
    finally:
        with contextlib.suppress(OSError):
            sock.close()
