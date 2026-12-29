"""A second person who may only write, and how a browser signs in to a test workspace. Runs with the environment's own
orch (its Python), never with this computer's.

    person.py <workspace folder> make <owner's name> <name>    makes both sign-ins, prints {"id": the second person's id}
    person.py <workspace folder> open <port>                    prints {"url": a one-time sign-in link for the owner}
    person.py <workspace folder> as <person id>                 prints {"cookie": {...}, "page": the page's secret}
"""

import json
import sys
import time
from pathlib import Path

from orch import dashlogin, pagelaunch, signin

PASSWORD = "plants need water on Fridays"


def code(key: str) -> str:
    """The six digits an authenticator app would show now for the key of the setup page."""
    import base64

    key = key.replace(" ", "")
    return signin.code_at(base64.b32decode(key + "=" * (-len(key) % 8)), int(time.time()) // 30)


def finish(root: Path, link: str, name: str) -> str:
    half = signin.setup_begin(root, link, name, PASSWORD)
    return signin.setup_finish(root, link, code(half["key"]))["person"]["id"]


def main() -> int:
    root, what, *rest = Path(sys.argv[1]), *sys.argv[2:]
    if what == "make":
        owner = finish(root, signin.setup_link(root), rest[0])
        out = {"id": finish(root, signin.invite(root, owner, rest[1]), rest[1])}
    elif what == "open":
        token = pagelaunch.write_launch_token(root, "dashboard")
        out = {"url": f"http://127.0.0.1:{rest[0]}/#launch={token}"}
    else:
        s = dashlogin.open_password_session(root, rest[0], "Full test")
        out = {"cookie": {"name": dashlogin.cookie_name(root), "value": s["cookie"]}, "page": s["page"]}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
