"""One sign-in per MCP server per workspace, kept by orch (ORCH-4406, plan ORCH-4403 points 3-6 and 10).

Where it lives: the key store, outside the workspace folder (`<guarded home>/keys/<ws>/mcp/<name>.json`, 0600,
one file per server so two refreshes never overwrite each other). Never in `.orch/mcp.json`, never in the
per-run file a tool reads, never on a command line.

What it is bound to: the server's source (workspace or admin), its name and where it is (its https address, or
for a program the version of its program and arguments). A sign-in is used only while all three still match:
a changed address in the folder file needs a new sign-in, so the file cannot send a token somewhere else.

Two kinds:
- token: a token or API key a person pasted (`orch mcp signin <name> --token`, read from stdin). An address
  server gets it as a header (default `Authorization: Bearer <token>`, or one named header with the raw
  value);
  a program server gets it as one named environment variable.
- oauth: orch's own MCP sign-in flow (mcpoauth.py). Access and refresh token; refreshed before a helper start
  under a per-server lock; a refused refresh marks the sign-in "sign in again" and the start says so.

How a helper gets it: `refs()` tells the handover (mcplist.hand_over) which servers carry a sign-in and under
which environment name; the per-run file and the config table hold only that name. `helper_env()` puts the
values into the helper process's environment at start.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from pathlib import Path

from orch import adapters
from orch.errors import Refused

SCHEMA = "orch.mcp-signin/1"
KINDS = ("token", "oauth")
TOKEN_MAX = 16 * 1024
HEADER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}\Z")
# headers a token may never be put in: they change how the request is routed or read
HEADER_DENY = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "transfer-encoding",
        "connection",
        "cookie",
        "accept",
        "mcp-session-id",
        "mcp-protocol-version",
        "upgrade",
        "te",
        "trailer",
        "proxy-authorization",
    }
)
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")
REFRESH_BEFORE = 300  # seconds: an access token that ends sooner is refreshed before a helper starts
AGAIN = "again"
OK = "ok"
PREFIX = "ORCH_MCP_"


# ------------------------------------------------------------------------------------------ the store


def _dir(root: Path, create: bool) -> Path | None:
    from orch import home as orch_home
    from orch import keystore

    d = orch_home.key_dir(root) if create else keystore._existing_dir(root)
    if d is None:
        return None
    m = d / "mcp"
    if create:
        orch_home._private_dir(m, d.parent)
    elif not m.is_dir():
        return None
    return m


def _path(d: Path, name: str, suffix: str = ".json") -> Path:
    from orch import mcplist

    return d / f"{mcplist.check_name(name)}{suffix}"


def _read_file(p: Path) -> dict | None:
    from orch import keystore

    try:
        raw = keystore._read(p, 256 * 1024)
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refused("A sign-in record in the orch folder is unreadable. Sign in again.") from None
    if not isinstance(doc, dict):
        raise Refused("A sign-in record in the orch folder is unreadable. Sign in again.")
    return doc


def _write_file(p: Path, doc: dict) -> None:
    from orch import home as orch_home

    orch_home._write_private(p, json.dumps(doc, indent=2) + "\n")


def read(root: Path, name: str) -> dict | None:
    """The stored sign-in of `name`, or None. A record of another shape counts as none."""
    d = _dir(root, create=False)
    if d is None:
        return None
    doc = _read_file(_path(d, name))
    if not doc or doc.get("schema") != SCHEMA or doc.get("kind") not in KINDS or doc.get("name") != name:
        return None
    return doc


def _save(root: Path, doc: dict) -> None:
    d = _dir(root, create=True)
    doc = {**doc, "schema": SCHEMA, "saved_at": int(time.time())}
    _write_file(_path(d, doc["name"]), doc)


def forget(root: Path, name: str, *, source: str | None = None) -> bool:
    """Remove the sign-in (and a pending one) of `name`. True when there was one. source: only what belongs to
    that source's server (or is unreadable), so the admin's sign-in stays when a workspace server goes."""
    d = _dir(root, create=False)
    if d is None:
        return False
    gone = False
    with lock(root, name):  # never while a refresh writes: a signed-out server does not come back
        for suffix in (".json", ".pending.json"):
            p = _path(d, name, suffix)
            if source is not None:
                with contextlib.suppress(Refused):
                    if (_read_file(p) or {}).get("source", source) != source:
                        continue
            with contextlib.suppress(FileNotFoundError):
                p.unlink()
                gone = gone or suffix == ".json"
    return gone


@contextlib.contextmanager
def lock(root: Path, name: str):
    """The per-server lock around a refresh: one refresh at a time, the record read again inside."""
    from orch import home as orch_home
    from orch import mcplist

    d = _dir(root, create=True)
    with orch_home._file_lock(d, f"{mcplist.check_name(name)}.lock"):
        yield


def pending_read(root: Path, name: str) -> dict | None:
    d = _dir(root, create=False)
    return _read_file(_path(d, name, ".pending.json")) if d is not None else None


def pending_write(root: Path, name: str, doc: dict) -> None:
    _write_file(_path(_dir(root, create=True), name, ".pending.json"), doc)


def pending_drop(root: Path, name: str) -> None:
    d = _dir(root, create=False)
    if d is not None:
        with contextlib.suppress(FileNotFoundError):
            _path(d, name, ".pending.json").unlink()


def pending_sweep(root: Path, seconds: float) -> None:
    """Drop every server's pending sign-in that is older than `seconds` (or unreadable)."""
    d = _dir(root, create=False)
    for p in d.glob("*.pending.json") if d is not None else ():
        try:
            created = float((_read_file(p) or {}).get("created") or 0)
        except (Refused, TypeError, ValueError):
            created = 0.0
        if time.time() - created > seconds:
            with contextlib.suppress(OSError):
                p.unlink()


# ------------------------------------------------------------------------------------- the target


def target(root: Path, name: str) -> dict:
    """{name, source, server (the shape orch hands over), where}: the server a sign-in is for. The admin's
    wins on one name, as in mcplist.entries. Refused when there is none or it cannot be handed over."""
    from orch import mcplist

    name = mcplist.check_name(name)
    # one read of the list: the server, its source and its OK come from the same entry
    found = [e for e in mcplist.entries(root) if e["name"] == name]
    if not found:
        raise Refused(
            f"There is no MCP server named {name}. Add it first: orch mcp add {name} --url <address>"
        )
    admin = [e for e in found if e["source"] == "admin"]
    if admin:  # the admin's server owns the name: never a workspace entry of the same name
        found = admin
    on = next((e for e in found if e["state"] == "on" and e["server"]), None)
    if on is None:
        e = found[0]
        if e["state"] == "waits":
            raise Refused(f"{name} cannot get a sign-in: {e['why']}.")
        raise Refused(
            f"{name} is not on the list helpers get yet ({e.get('why') or 'not used'}). "
            f"Give it its OK first: orch mcp ok {name}"
        )
    return {"name": name, "source": on["source"], "server": on["server"], "where": where(on["server"])}


def where(server: dict) -> str:
    """What a sign-in is bound to: the https address, or the version of the program and its arguments."""
    from orch import mcplist

    if server.get("url"):
        return server["url"].strip()
    return "program:" + mcplist.version({"command": server["command"], "args": server["args"]})


def env_name(name: str) -> str:
    """The environment name an address server's token travels under: ORCH_MCP_<NAME>_<4 hex>, dash as
    underscore; the hash of the exact name keeps `a-b` and `a_b` apart (refs() also refuses any duplicate)."""
    import hashlib

    return (
        PREFIX + name.upper().replace("-", "_") + "_" + hashlib.sha256(name.encode()).hexdigest()[:10].upper()
    )


# a program server's key variable: an ordinary secret name, never one that steers a helper tool or the system
ENV_SUFFIX = ("_KEY", "_TOKEN", "_SECRET", "_PAT", "_PASSWORD")
ENV_TOOL_PREFIX = (
    "ANTHROPIC", "OPENAI", "COPILOT", "AZURE_OPENAI", "AWS_", "GOOGLE_APPLICATION", "GH_",
    "GITHUB_TOKEN", "GEMINI", "MCP_",
    *(n.upper() for n in adapters.builtin_names() if n != "generic"),  # every helper tool's own variables
)  # fmt: skip


def require_person(root: Path, by: str | None = None) -> None:
    """A sign-in is a person's own action (the dashboard's grant or a terminal outside any helper run): a
    helper never does a sign-in or sign-out."""
    from orch import msgtrust

    try:
        msgtrust.require_person_via("MCP sign-in", root, by)
    except Refused:
        raise Refused("Only a person signs in to a server, at a terminal: orch mcp signin <name>") from None


def bound(rec: dict | None, t: dict) -> bool:
    return bool(rec) and rec.get("source") == t["source"] and rec.get("where") == t["where"]


# ---------------------------------------------------------------------------------- pasting a token


def check_token(value: str) -> str:
    v = (value or "").strip()
    if not v:
        raise Refused("No token was given. Paste it on the line orch asks for (it is not shown).")
    if len(v) > TOKEN_MAX or any(not 0x21 <= ord(c) <= 0x7E for c in v.replace(" ", "!")):
        raise Refused("This does not look like a token: one line of letters, digits and marks.")
    if len(v) < 8:
        raise Refused("This token is too short to hide safely in records: at least 8 characters.")
    return v


def _check_header(header: str) -> str:
    h = (header or "").strip()
    if not HEADER_RE.match(h) or h.lower() in HEADER_DENY:
        raise Refused("Give the name of the header the server reads the key from, such as X-Api-Key.")
    return h


def _check_env(root: Path, name: str, var: str) -> str:
    from orch import keystore

    v = (var or "").strip()
    if (
        not ENV_RE.match(v)
        or v.startswith(("ORCH_", *ENV_TOOL_PREFIX))
        or not v.endswith(ENV_SUFFIX)
        or keystore.env_denied(v)
        or keystore.env_denied(v, "env")
    ):
        raise Refused(
            "Give the name of the variable the program reads its key from, in capitals, ending in _KEY, "
            "_TOKEN, _SECRET, _PAT or _PASSWORD, such as WEATHER_API_KEY (not a name of the system, "
            "of orch or of a helper tool)."
        )
    for other in _all(root):  # two servers in one helper cannot both own one variable
        if other.get("name") != name and other.get("env") == v:
            raise Refused(f"{other['name']} already gets its key as {v}. Use another name.")
    return v


def save_token(
    root: Path, name: str, value: str, *, header: str | None = None, env: str | None = None
) -> dict:
    """Keep a pasted token or API key for `name`, bound to the server as it is now."""
    t = target(root, name)
    token = check_token(value)
    doc = {
        "name": t["name"],
        "source": t["source"],
        "where": t["where"],
        "kind": "token",
        "state": OK,
        "access_token": token,
        "refresh_token": None,
        "expires_at": None,
    }
    if t["server"].get("url"):
        if env:
            raise Refused("An address server gets its key as a header (--header), not as a variable.")
        if header and header.strip().lower() != "authorization":
            doc.update(header=_check_header(header), prefix="")
        else:
            doc.update(header="Authorization", prefix="Bearer ")
    else:
        if header:
            raise Refused("A program server gets its key as a variable (--env NAME), not as a header.")
        if not env:
            raise Refused("Say which variable the program reads its key from: --env NAME")
        doc["env"] = _check_env(root, t["name"], env)
    with lock(root, t["name"]):
        _save(root, doc)
    return {
        "name": t["name"],
        "source": t["source"],
        "kind": "token",
        "header": doc.get("header"),
        "env": doc.get("env"),
    }


def save_oauth(root: Path, t: dict, tokens: dict, oauth: dict) -> None:
    """Keep the outcome of orch's sign-in flow (mcpoauth.finish) for target t."""
    with lock(root, t["name"]):
        _save_oauth(root, t, tokens, oauth)


def _save_oauth(root: Path, t: dict, tokens: dict, oauth: dict) -> None:
    _save(
        root,
        {
            "name": t["name"],
            "source": t["source"],
            "where": t["where"],
            "kind": "oauth",
            "state": OK,
            "header": "Authorization",
            "prefix": "Bearer ",
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token"),
            "expires_at": tokens.get("expires_at"),
            "oauth": oauth,
        },
    )


# ----------------------------------------------------------------------------------------- reading


def _all(root: Path) -> list[dict]:
    d = _dir(root, create=False)
    if d is None:
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        if p.name.endswith(".pending.json"):
            continue
        with contextlib.suppress(Refused, OSError):
            doc = read(root, p.stem)
            if doc:
                out.append(doc)
    return out


def state(root: Path, name: str, source: str, server: dict | None) -> str | None:
    """The sign-in state a person sees: signed-in, again (sign in again), other-address (the server moved
    since the sign-in), or None (no sign-in)."""
    try:
        rec = read(root, name)
    except Refused:
        return AGAIN
    if not rec:
        return None
    if server is None or not bound(rec, {"source": source, "where": where(server)}):
        return "other-address"
    if rec.get("state") == AGAIN or not rec.get("access_token"):
        return AGAIN
    exp = rec.get("expires_at")
    if isinstance(exp, (int, float)) and exp < time.time() and not rec.get("refresh_token"):
        return AGAIN
    return "signed-in"


def refs(root: Path, servers: dict[str, dict], sources: dict[str, str] | None = None) -> dict[str, dict]:
    """{name: {"var", "header", "prefix"} or {"var", "env"}} for every handed server with a usable sign-in:
    what the handover writes in place of a value. Never a value. sources: {name: admin|workspace} of the
    handed servers (worked out when left out)."""
    if sources is None:
        sources = _sources(root)
    out: dict[str, dict] = {}
    for name, server in servers.items():
        if state(root, name, sources.get(name, ""), server) != "signed-in":
            continue
        rec = read(root, name) or {}
        if server.get("url"):
            out[name] = {
                "var": env_name(name),
                "header": rec.get("header") or "Authorization",
                "prefix": rec.get("prefix") if isinstance(rec.get("prefix"), str) else "Bearer ",
            }
        elif rec.get("env"):
            out[name] = {"var": rec["env"], "env": rec["env"]}
    seen: dict[str, int] = {}
    for r in out.values():
        seen[r["var"]] = seen.get(r["var"], 0) + 1
    # two servers on one variable would get each other's key: neither gets one (fail closed)
    return {n: r for n, r in out.items() if seen[r["var"]] == 1}


def _sources(root: Path) -> dict[str, str]:
    from orch import mcplist

    return {e["name"]: e["source"] for e in mcplist.entries(root) if e["state"] == "on"}


def needles(root: Path) -> dict[str, str]:
    """Every sign-in value, for output hiding (keystore.all_needles)."""
    out: dict[str, str] = {}
    with contextlib.suppress(Refused, OSError):
        for rec in _all(root):
            for k in ("access_token", "refresh_token"):
                if isinstance(rec.get(k), str) and len(rec[k]) >= 8:
                    out[f"mcp-{rec['name']}-{k}"] = rec[k]
            sec = (rec.get("oauth") or {}).get("client_secret")
            if isinstance(sec, str) and len(sec) >= 8:
                out[f"mcp-{rec['name']}-client"] = sec
    return out


# ----------------------------------------------------------------------------- refresh and helper env


def fresh(root: Path, name: str, *, now: float | None = None) -> tuple[str | None, str | None]:
    """(the access token to hand, None) or (None, why not). An OAuth token that ends within REFRESH_BEFORE
    seconds is refreshed first under the server's lock; the record is read again inside the lock, so a second
    start that waited uses the first one's new token. A refused refresh marks the sign-in "sign in again"."""
    from orch import mcpoauth

    rec = read(root, name)
    if not rec or not rec.get("access_token"):
        return None, f"{name} is not signed in: orch mcp signin {name}"
    if rec.get("state") == AGAIN:
        return None, f"{name} needs a new sign-in: orch mcp signin {name}"
    t = time.time() if now is None else now
    exp = rec.get("expires_at")
    if rec.get("kind") != "oauth" or not isinstance(exp, (int, float)) or exp - t > REFRESH_BEFORE:
        return rec["access_token"], None
    with lock(root, name):
        rec = read(root, name) or {}
        exp = rec.get("expires_at")
        if rec.get("state") == AGAIN or not rec.get("access_token"):
            return None, f"{name} needs a new sign-in: orch mcp signin {name}"
        if isinstance(exp, (int, float)) and exp - t > REFRESH_BEFORE:
            return rec["access_token"], None  # another start refreshed it while this one waited
        if not rec.get("refresh_token"):
            if isinstance(exp, (int, float)) and exp > t:
                return rec["access_token"], None
            _save(root, {**rec, "state": AGAIN})
            return None, f"{name}'s sign-in ran out: orch mcp signin {name}"
        try:
            got = mcpoauth.refresh(rec)
        except mcpoauth.Denied as e:
            if isinstance(e, mcpoauth.UnknownClient):
                mcpoauth.forget_client(root, rec["oauth"].get("issuer"), rec["oauth"].get("client_id"))
            _save(root, {**rec, "state": AGAIN})
            return None, f"{name} refused to renew its sign-in: sign in again with orch mcp signin {name}"
        except Refused as e:  # no answer: use the old token while it lasts
            if isinstance(exp, (int, float)) and exp > t:
                return rec["access_token"], None
            return None, f"{name}'s sign-in could not be renewed now ({str(e)[:120]})"
        rec.update(access_token=got["access_token"], expires_at=got.get("expires_at"), state=OK)
        if got.get("refresh_token"):
            rec["refresh_token"] = got["refresh_token"]
        _save(root, rec)
        return rec["access_token"], None


def helper_env(root: Path, tid: str | None = None) -> dict[str, str]:
    """The environment values one helper start gets: for every handed server with a sign-in, its token under
    the name the handover wrote. Never raises; a server whose sign-in cannot be used is said once on the
    ticket's history (when tid is given) and left without a token."""
    out: dict[str, str] = {}
    notes: list[str] = []
    try:
        from orch import mcplist

        servers = mcplist.handed(root)
        sources = _sources(root)
        got = refs(root, servers, sources)
        for name, ref in got.items():
            token, why = fresh(root, name)
            if token is not None:
                out[ref["var"]] = token
            elif why:
                notes.append(why)
        for name, server in servers.items():
            if name not in got and state(root, name, sources.get(name, ""), server) == AGAIN:
                notes.append(f"{name} needs a new sign-in: orch mcp signin {name}")
    except Exception as e:  # noqa: BLE001 - a start is never blocked by a sign-in
        notes.append(f"MCP sign-in tokens were not handed over: {str(e)[:160]}")
    if notes and tid:
        with contextlib.suppress(Exception):
            from orch import tickets

            tickets.log(root, tid, "MCP: " + "; ".join(dict.fromkeys(notes)), "orch")
    return out
