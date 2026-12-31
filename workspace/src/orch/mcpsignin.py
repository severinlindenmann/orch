"""One sign-in per MCP server per workspace, kept by orch (ORCH-4406, plan ORCH-4403 points 3-6 and 10).

Where it lives: the key store, outside the workspace folder (`<guarded home>/keys/<ws>/mcp/<name>.json`, 0600,
one file per server so two refreshes never overwrite each other). Never in `.orch/mcp.json`, never in the
per-run file a tool reads, never on a command line.

What it is bound to: the server's source (workspace or admin), its name and where it is (its https address, or
for a program the version of its program and arguments). A sign-in is used only while all three still match:
a changed address in the folder file needs a new sign-in, so the file cannot send a token somewhere else.

A sign-in of orch's own flow is also for the scopes the entry named then (`asked`): one that asked for more is
never used after a person narrowed them.

Two kinds:
- token: a token or API key a person pasted (`orch mcp signin <name> --token`, read from stdin). An address
  server gets it as a header (default `Authorization: Bearer <token>`, or one named header with the raw
  value);
  a program server gets it as one named environment variable.
- oauth: orch's own MCP sign-in flow (mcpoauth.py). Access and refresh token; renewed during a run under a
  per-server lock; a refused renewal marks the sign-in "sign in again" and the ticket says so.

A helper never gets it: orch's MCP door (mcpdoor.py) asks `usable()` for each request and adds it itself, or
puts a program's key in that program's environment.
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
    from orch import mcplist, mcpwaits, mcpweb

    gone = False
    # hidden behind the admin's server of that name: a running sign-in and a waiting helper are the admin's
    hidden = source == "workspace" and name in mcplist.admin_names(root)
    try:
        if not hidden:
            mcpweb.forget(root, name)  # first: a sign-in that waits for a yes cannot be kept after this
    finally:  # the kept sign-in goes whatever happens to the rest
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
    if not hidden:
        mcpwaits.clear(root, name)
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


def pending_drop(root: Path, name: str, state: str | None = None) -> None:
    """state: only the sign-in with this state; a newer one that took its place stays."""
    d = _dir(root, create=False)
    if d is not None:
        if state is not None and (pending_read(root, name) or {}).get("state") != state:
            return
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
    """{name, source, server (the shape orch hands over), where, scopes}: the server a sign-in is for. The
    admin's wins on one name, as in mcplist.entries. Refused when there is none or it cannot be
    handed over."""
    from orch import mcplist

    name = mcplist.check_name(name)
    # one read of the list: the server, its source and its OK come from the same entry
    found = [e for e in mcplist.entries(root) if e["name"] == name]
    if not found:
        raise Refused(
            f"There is no MCP server named {name}. Add it first: orch mcp add {name} --url <address>"
        )
    if any(e["source"] == "relay" for e in found):
        raise Refused(
            f"The relay admin signs in to {name} for everyone: there is nothing to sign in to here."
        )
    admin = [e for e in found if e["source"] == "admin"]
    if admin:  # the admin's server owns the name: never a workspace entry of the same name
        found = admin
    on = next((e for e in found if e["state"] == "on" and e["server"]), None)
    if on is None:
        e = found[0]
        if e["state"] == "waits":
            raise Refused(f"{name} cannot get a sign-in: {e['why']}.")
        if e["state"] == "off":
            raise Refused(f"{name} is off here: turn it on first (Skills page, Connected services).")
        raise Refused(
            f"{name} is not on the list helpers get yet ({e.get('why') or 'not used'}). "
            f"Give it its OK first: orch mcp ok {name}"
        )
    got = on["server"]
    return {
        "name": name,
        "source": on["source"],
        "server": got,
        "where": where(got),
        "scopes": got.get("scopes") or [],
    }


def where(server: dict) -> str:
    """What a sign-in is bound to: the https address, or the version of the program and its arguments."""
    from orch import mcplist

    if server.get("relay"):  # its sign-in is the relay's: no record here is ever for it
        return "relay"
    if server.get("url"):
        return server["url"].strip()
    return "program:" + mcplist.version({"command": server["command"], "args": server["args"]})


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


def same_scopes(a, b) -> bool:
    return set(a or []) == set(b or [])


def asked(rec: dict, t: dict) -> bool:
    """Whether this sign-in asked for the scopes the entry names now. A pasted token has its rights."""
    chosen = (rec.get("oauth") or {}).get("chosen")
    return rec.get("kind") == "token" or same_scopes(chosen, t.get("scopes"))


def end_other_scopes(root: Path, name: str, server: dict) -> None:
    """A person said OK to an entry with other scopes than its sign-in asked for: that sign-in ends now, for a
    run already going too, whatever the list says later (ORCH-4563)."""
    if read(root, name) is None:
        return
    with lock(root, name):
        rec = read(root, name)
        if rec and bound(rec, {"source": "workspace", "where": where(server)}) and not asked(rec, server):
            _save(root, {**rec, "state": AGAIN})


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


def save_oauth(root: Path, t: dict, tokens: dict, oauth: dict, account: str | None = None) -> None:
    """Keep the outcome of orch's sign-in flow (mcpoauth.finish) for target t."""
    with lock(root, t["name"]):
        _save_oauth(root, t, tokens, oauth, account)
    from orch import mcpwaits

    mcpwaits.clear(root, t["name"])  # every helper that waits for it goes on, and the notices go


def _lasts(expires_at) -> int | None:
    """How many seconds a new token lasts (None: not said)."""
    return max(0, int(expires_at - time.time())) if isinstance(expires_at, (int, float)) else None


def _save_oauth(root: Path, t: dict, tokens: dict, oauth: dict, account: str | None) -> None:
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
            "lasts": _lasts(tokens.get("expires_at")),
            "oauth": oauth,
            "account": account,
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


def account(root: Path, name: str) -> str | None:
    """Whose account the kept sign-in is, as its service names it (None: it did not say)."""
    who = (read(root, name) or {}).get("account")
    return who if isinstance(who, str) and who else None


def state(root: Path, name: str, source: str, server: dict | None) -> str | None:
    """The sign-in state a person sees: signed-in, again (sign in again), other-address (the server moved
    since the sign-in), or None (no sign-in)."""
    from orch import mcplist

    if not isinstance(name, str) or not mcplist.NAME_RE.match(name):
        return None  # a name orch never uses (an entry written by hand) has no sign-in to renew
    if source == "relay":  # signed in on the relay, by its admin
        return None
    try:
        rec = read(root, name)
    except Refused:
        return AGAIN
    if not rec:
        return None
    if server is None and source == "workspace":  # it waits for an OK: compare what the list says now
        server = mcplist.shape(mcplist.workspace_servers(root).get(name))[0]
    if server is None or not bound(rec, {"source": source, "where": where(server)}):
        return "other-address"
    if not asked(rec, server):
        return AGAIN
    if rec.get("state") == AGAIN or not rec.get("access_token"):
        return AGAIN
    exp = rec.get("expires_at")
    if isinstance(exp, (int, float)) and exp < time.time() and not rec.get("refresh_token"):
        return AGAIN
    return "signed-in"


def needles(root: Path) -> dict[str, str]:
    """Every sign-in value, for output hiding (keystore.all_needles)."""
    out: dict[str, str] = {}
    with contextlib.suppress(Refused, OSError):
        from orch import mcpweb

        waiting = [  # signed in on the page, not confirmed by the person yet
            {"name": f"held-{i}", "oauth": h.get("oauth"), **(h.get("tokens") or {})}
            for i, h in enumerate(mcpweb.held(root))
        ]
        for rec in [*_all(root), *waiting]:
            for k in ("access_token", "refresh_token"):
                if isinstance(rec.get(k), str) and len(rec[k]) >= 8:
                    out[f"mcp-{rec['name']}-{k}"] = rec[k]
            sec = (rec.get("oauth") or {}).get("client_secret")
            if isinstance(sec, str) and len(sec) >= 8:
                out[f"mcp-{rec['name']}-client"] = sec
    return out


# ------------------------------------------------------------------------------------ for orch's MCP door


def usable(root: Path, name: str, t: dict, *, refused: str | None = None) -> tuple[dict | None, str | None]:
    """(the sign-in record to use now for the server t {source, where, scopes}, None) or (None, why not;
    None when there is no sign-in at all). Bound: a record for another address or source is never given. An
    OAuth token that ends within REFRESH_BEFORE seconds is renewed first, under the server's lock across
    processes; the record is read again inside the lock, so a second run that waited uses the first one's
    new token (a renewal right is often good for one use only). refused: a token the server said no to
    although it has not run out; a newer one is given back, else it is renewed now. A refused renewal marks
    "sign in again"."""
    rec = read(root, name)
    if not rec:
        return None, None
    if not bound(rec, t):
        return None, f"{name}'s sign-in is for another address: a person runs orch mcp signin {name}"
    changed = f"{name} needs a new sign-in: orch mcp signin {name}"  # it asked for other scopes
    if not asked(rec, t):
        return None, changed
    got, why = _good(rec, name, refused)
    if got is not None or why:
        return got, why
    with lock(root, name):
        rec = read(root, name)
        if not bound(rec, t):
            return None, f"{name} is not signed in: orch mcp signin {name}"
        if not asked(rec, t):
            return None, changed
        got, why = _good(rec, name, refused)
        if got is not None or why:
            return got, why
        return _renew(root, rec, refused)


def _good(rec: dict, name: str, refused: str | None) -> tuple[dict | None, str | None]:
    """(rec, None): use it as it is. (None, why): a person signs in again. (None, None): renew it first."""
    if rec.get("state") == AGAIN or not rec.get("access_token"):
        return None, f"{name} needs a new sign-in: orch mcp signin {name}"
    if refused is not None and rec["access_token"] == refused:
        if rec.get("kind") != "oauth":
            return None, f"{name} refused its sign-in: orch mcp signin {name}"
        return None, None
    exp = rec.get("expires_at")
    if rec.get("kind") != "oauth" or not isinstance(exp, (int, float)):
        return rec, None
    # a token that lasts only minutes: renewed in its second half, not at every call
    lasts = rec.get("lasts")
    before = min(REFRESH_BEFORE, lasts / 2) if isinstance(lasts, (int, float)) else REFRESH_BEFORE
    if exp - time.time() > before:
        return rec, None
    if exp > time.time() and (rec.get("retry_at") or 0) > time.time():
        return rec, None  # the sign-in server did not answer just now: the old one while it lasts
    return None, None


def _renew(root: Path, rec: dict, refused: str | None) -> tuple[dict | None, str | None]:
    """Inside the server's lock: a new access token from the renewal right."""
    from orch import mcpoauth

    name, exp = rec["name"], rec.get("expires_at")
    lasts = refused is None and isinstance(exp, (int, float)) and exp > time.time()  # the old one still works
    if not rec.get("refresh_token"):
        if lasts:
            return rec, None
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
        if not lasts:
            return None, f"{name}'s sign-in could not be renewed now ({str(e)[:120]})"
        _save(root, {**rec, "retry_at": int(time.time()) + 60})
        return rec, None
    rec = {**rec, "access_token": got["access_token"], "expires_at": got.get("expires_at"), "state": OK}
    rec["lasts"] = _lasts(rec["expires_at"])
    rec.pop("retry_at", None)
    if got.get("refresh_token"):
        rec["refresh_token"] = got["refresh_token"]
    _save(root, rec)
    return rec, None
