"""A second person who is not the owner, and how a browser signs in to a test workspace. Runs with the environment's own
orch (its Python), never with this computer's.

    person.py <workspace folder> make <owner's name>            makes the owner's sign-in, prints {"id": the owner's id}
    person.py <workspace folder> open <port>                    prints {"url": a one-time sign-in link for the owner}
    person.py <workspace folder> as <name>                      prints {"cookie": {...}, "page": the page's secret}
"""

import hashlib
import json
import secrets
import sys
import time
from pathlib import Path

from orch import dashlogin, home, pagelaunch, signin

PASSWORD = "plants need water on Fridays"


def code(key: str) -> str:
    """The six digits an authenticator app would show now for the key of the setup page."""
    import base64

    key = key.replace(" ", "")
    return signin.code_at(base64.b32decode(key + "=" * (-len(key) % 8)), int(time.time()) // 30)


def finish(root: Path, link: str, name: str) -> str:
    half = signin.setup_begin(root, link, name, PASSWORD)
    return signin.setup_finish(root, link, code(half["key"]))["person"]["id"]


def not_the_owner(root: Path, name: str) -> dict:
    """The key-folder records of a sign-in from before Login 4 under `name`: the one sign-in of another person that needs
    no relay sign-in page (a workspace itself has only its owner, ORCH-6954)."""
    d, now = home.key_dir(root), int(time.time())
    tid, sid, page = secrets.token_hex(4), secrets.token_hex(8), secrets.token_urlsafe(32)
    cookie = f"{sid}.{secrets.token_urlsafe(32)}"
    until = {"created": now, "expires": now + 7 * 86400}
    for file, key, row in (
        ("dashboard-tokens.json", "tokens", {"id": tid, "label": "", "sha256": sha(tid), "revoked": False, **until}),
        ("dashboard-sessions.json", "sessions", {
            "sid": sid, "door": "token", "cookie_sha256": sha(cookie), "page_sha256": sha(page), "token": tid,
            "last_used": now, "device": "Full test", "person": name, **until}),
    ):  # fmt: skip
        rows = json.loads((d / file).read_text())[key] if (d / file).exists() else []
        home._write_private(d / file, json.dumps({key: [*rows, row]}))
    return {"cookie": cookie, "page": page}


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def main() -> int:
    root, what, *rest = Path(sys.argv[1]), *sys.argv[2:]
    if what == "make":
        out = {"id": finish(root, signin.setup_link(root), rest[0])}
    elif what == "open":
        token = pagelaunch.write_launch_token(root, "dashboard")
        out = {"url": f"http://127.0.0.1:{rest[0]}/#launch={token}"}
    else:
        s = not_the_owner(root, rest[0])
        out = {"cookie": {"name": dashlogin.cookie_name(root), "value": s["cookie"]}, "page": s["page"]}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
