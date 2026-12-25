"""The https return address of an MCP sign-in and the client description that names it (ORCH-4620,
contracts/mcp-return.md). Two bases: the https name of a gateway in front of the dashboard, and the relay's
public address. Only addresses here: mcpoauth.py uses them when its caller asks for one."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import urllib.parse
from pathlib import Path

from orch.errors import Refused

WORKSPACE, RELAY = "workspace", "relay"
CLIENT_PATH = "/mcp/client/"
RETURN_PATH = "/mcp/return/"
QUERY_MAX = 8 * 1024
_SERVER = re.compile(r"[0-9a-f]{32}")
_WS = re.compile(r"ws_[a-z0-9]{10}")


def server_id(issuer: str) -> str:
    """The sign-in server's part of the address: one per issuer, so answers of two servers never meet."""
    return hashlib.sha256(issuer.encode()).hexdigest()[:32]


def workspace_base(root: Path) -> str | None:
    """`https://<name>` of the gateway in front of this workspace's dashboard, or None."""
    from orch import pagelaunch

    base = pagelaunch.remote_base(root, pagelaunch.LAUNCH_SERVERS[0])
    return base if base and base.startswith("https://") else None


def _prefix(root: Path, via: str) -> tuple[str, str]:
    """(base, the part before the server's id) of one kind of return address."""
    if via == WORKSPACE:
        base = workspace_base(root)
        if base is None:
            raise Refused(
                "This workspace has no https address of its own, so a sign-in cannot come back to it."
            )
        return base, ""
    if via != RELAY:
        raise Refused("A sign-in comes back to the workspace's https address or through the relay.")
    return relay_base(root)


def relay_base(root: Path) -> tuple[str, str]:
    """(the relay's https address, this workspace's part of the path); Refused without such a relay."""
    from orch import net, signin_relay

    cfg = net.load_service(root, "relay")
    base = signin_relay.origin_of(cfg["url"])
    if base is None or not base.startswith("https://") or not _WS.fullmatch(str(cfg["workspace"])):
        raise Refused("The relay has no https address, so a sign-in cannot come back through it.")
    return base, cfg["workspace"] + "/"


def address(root: Path, via: str, issuer: str) -> dict:
    """{return, client}: the return address for one sign-in server and its client description's address."""
    base, before = _prefix(root, via)
    tail = before + server_id(issuer)
    return {"return": base + RETURN_PATH + tail, "client": base + CLIENT_PATH + tail}


def metadata(redirect: str) -> dict:
    """What orch says about itself, in a description and in an open registration."""
    return {
        "client_name": "orch",
        "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }


def document(root: Path, path: str) -> dict | None:
    """The description this workspace's own https name serves at `path`; None: there is none (404)."""
    server = path.removeprefix(CLIENT_PATH)
    base = workspace_base(root) if path.startswith(CLIENT_PATH) and _SERVER.fullmatch(server) else None
    if base is None:
        return None
    return {"client_id": base + path, **metadata(base + RETURN_PATH + server)}


def answer_state(query: str) -> str | None:
    """The `state` of a query that can be an answer: at most 8 KB, no name twice, a code or an error in it.
    The relay reads it the same way (relay/src/mcpreturn.rs; both replay the contract's vectors)."""
    if len(query.encode("utf-8", "replace")) > QUERY_MAX:
        return None
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    one = dict(pairs)
    if len(one) != len(pairs) or not (one.get("code") or one.get("error")):
        return None
    return one.get("state") or None


def reachable(url: str) -> bool:
    """Whether a sign-in server elsewhere can probably fetch `url`: every address of its name is public. A
    private-network name never is. Only a hint, so that the person hears it here and not on an error page."""
    p = urllib.parse.urlsplit(url)
    try:
        found = {a[4][0] for a in socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)}
        return bool(found) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found)
    except (OSError, ValueError):
        return False
