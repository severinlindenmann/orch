"""How the answer of an MCP sign-in comes back over https (ORCH-4621, contracts/mcp-return.md sections 4
and 6): to this workspace's own https name, or through the relay. Only the way back is here: mcpweb.py runs
the sign-in, and mcpoauth.finish checks every answer the same, whichever way it came.

own https name   the dashboard's public page hands the query to `arrive`, which leaves it once for the
                 worker of the one attempt that waits for this `state`, in that attempt's private folder.
relay            the workspace says first which answer it waits for (only the hash of the `state`), then
                 fetches it. A relay that does not know this yet, or does not answer: the next way is taken.
The query holds a one-time code: never logged or shown, and gone as soon as the worker has read it.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import time
import urllib.parse
from pathlib import Path

from orch import mcpreturn
from orch.errors import Refused

ANSWER = "answer.json"
POLL = 5  # seconds one question to the relay waits; between two the worker looks whether it is still wanted
OVER = "The sign-in did not come back through the relay. Press Sign in again."


def ways(root: Path, at: str | None) -> list[str | None]:
    """The ways back to try, best first, for a page opened at the origin `at`; None = 127.0.0.1 on the
    workspace's computer. The name the browser is on now works for it; the relay works from anywhere."""
    host = urllib.parse.urlsplit(at or "").hostname
    if not host or host in ("127.0.0.1", "localhost", "::1"):
        return [None]
    own = mcpreturn.workspace_base(root)
    out: list[str | None] = [mcpreturn.WORKSPACE] if own and own == at else []
    with contextlib.suppress(Refused):  # no relay here: not a word about it
        mcpreturn.relay_base(root)
        out.append(mcpreturn.RELAY)
    if own and mcpreturn.WORKSPACE not in out:
        out.append(mcpreturn.WORKSPACE)
    return [*out, None]


# ------------------------------------------------------------------------------------------- the relay


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _relay(root: Path, method: str, path: str, body: dict | None = None, timeout: float = 15):
    from orch import net

    cfg = net.load_service(root, "relay")
    url = f"{cfg['url']}/v1/mcp/returns{path}"
    return net.call_json(
        method,
        url,
        net.auth_headers(cfg),
        body,
        timeout=timeout,
        redirects=False,
        retry=False,
        limit=64 * 1024,
    )


def announce(root: Path, pend: dict) -> None:
    """Tell the relay which answer this workspace waits for. Before the link goes out."""
    from orch import mcpoauth

    body = {"state_hash": _hash(pend["state"]), "server": mcpreturn.server_id(pend["meta"]["issuer"])}
    try:
        _relay(root, "POST", "", body)
    except Refused as e:
        raise mcpoauth.NoWay(str(e)) from None


def _from_relay(root: Path, state: str, deadline: float, stop) -> str | None:
    path = "/" + _hash(state)
    try:
        while time.time() < deadline and not stop():
            try:
                _status, doc = _relay(root, "GET", f"{path}?wait={POLL}", timeout=POLL + 5)
            except Refused as e:
                if getattr(e, "status", None) in (
                    401,
                    403,
                    404,
                    410,
                ):  # ended or restarted: nothing will come
                    raise Refused(OVER) from None
                time.sleep(1)  # no answer now: the sign-in itself still waits there
                continue
            if isinstance(doc, dict) and isinstance(doc.get("query"), str):
                return doc["query"]
        return None
    finally:
        with contextlib.suppress(Refused):
            _relay(root, "DELETE", path, timeout=5)


# ------------------------------------------------------------------------------- the workspace's own name


def arrive(root: Path, server: str, query: str) -> bool:
    """The browser is at `<https name>/mcp/return/<server>?<query>`: leave the answer for the attempt that
    waits for it. False: nothing waits for this one (unknown, late, repeated, another sign-in server's)."""
    from orch import keystore, mcpoauth, mcpsignin, mcpweb

    state, base = mcpreturn.answer_state(query), mcpreturn.workspace_base(root)
    keys = keystore._existing_dir(root) if state and base else None
    if keys is None:
        return False
    want = base + mcpreturn.RETURN_PATH + server

    def waits(d: Path) -> dict | None:
        doc = mcpweb._load(d / "state.json")
        if not doc or doc.get("state") != "link" or doc.get("way") != mcpreturn.WORKSPACE:
            return None
        pend = mcpsignin.pending_read(root, d.name) or {}
        if not hmac.compare_digest(str(pend.get("state") or "").encode(), state.encode()):
            return None
        late = time.time() - float(pend.get("created") or 0) > mcpoauth.PENDING_SECONDS
        if late or pend["client"]["redirect_uri"] != want or doc.get("answered") or not mcpweb._alive(d):
            return None  # the last: its worker is gone, nobody would read it
        return doc

    for p in sorted((keys / "mcp-web").glob("*/state.json")):
        d = p.parent
        if waits(d) is None:  # anyone can ask: a stranger's request never takes the lock
            continue
        with mcpweb._lock(d):
            doc = waits(d)
            if doc is None:
                return False
            # both under one lock: a second answer is late
            mcpweb._write(p, {**doc, "answered": True})
            mcpweb._write(d / ANSWER, {"schema": mcpweb.SCHEMA, "id": doc["id"], "query": query})
            return True
    return False


def _from_page(d: Path, sid: str, deadline: float, stop) -> str | None:
    from orch import mcpweb

    while time.time() < deadline and not stop():
        doc = mcpweb._load(d / ANSWER)
        if doc and doc.get("id") == sid:
            mcpweb._drop(d, ANSWER)
            return doc["query"]
        time.sleep(0.2)
    return None


def wait(root: Path, d: Path, sid: str, way: str, pend: dict, deadline: float, stop) -> str | None:
    """The address the browser came back to, or None at the deadline or when stop() says so."""
    if way == mcpreturn.RELAY:
        query = _from_relay(root, pend["state"], deadline, stop)
    else:
        query = _from_page(d, sid, deadline, stop)
    return None if query is None else f"{pend['client']['redirect_uri']}?{query}"
