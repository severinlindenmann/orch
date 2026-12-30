"""What a helper in the sandbox asks the orch outside to do for it (ORCH-4382, ORCH-4110). One matter so far:
the ticket's own copy of a project (`orch copy make`, `orch copy update`), whose list lies out of its reach.

    inside    ask("copy-place", project="shop")   -> the answer, or Refused with orch's own sentence
    outside   answer(box, kind, asked)            called by the proxy (sandbox_proxy), a thread of the wrapper

Outside only looks and writes down: it never runs git's changing commands or a project's own command for the
helper, since the helper can change the folders those would work in. That part runs inside, with its limits.
The ticket is the box's own; nothing the helper sends names one."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
from pathlib import Path

from orch.errors import Refused

ENV = "ORCH_SANDBOX_DOOR"  # "127.0.0.1:<port>" of the proxy, set by it for the programs inside
HOST = "orch.invalid"  # no real address ever has this ending
MAX = 16 * 1024
WAIT = 200  # seconds: the copies lock may be held by another start for LOCK_WAIT


def inside() -> bool:
    """Is this a helper's command in the sandbox, for the workspace of its run? (Not orch's own tests, which
    it may run in a throw-away workspace.)"""
    from orch import runtoken

    return runtoken._NOW is not None and bool(os.environ.get(ENV))


def ask(kind: str, **asked) -> dict:
    host, _, port = os.environ.get(ENV, "").rpartition(":")
    got = None
    with contextlib.suppress(OSError, ValueError, http.client.HTTPException):
        c = http.client.HTTPConnection(host, int(port), timeout=WAIT)
        try:
            c.request("POST", f"http://{HOST}/{kind}", body=json.dumps(asked).encode())
            got = json.loads(c.getresponse().read(4 * MAX))
        finally:
            c.close()
    if not isinstance(got, dict):
        raise Refused("orch outside the sandbox did not answer. Try again in a moment.")
    if "refused" in got:
        raise Refused(str(got["refused"]))
    return got


def answer(box, kind: str, asked: object) -> dict:
    from orch import sandbox_copies

    root, tid = Path(box.root), box.tid
    project = asked.get("project") if isinstance(asked, dict) else None
    try:
        if kind == "copy-place" and isinstance(project, str):
            return sandbox_copies.place_for_copy(root, tid, project)
        if kind == "copy-made" and isinstance(project, str):
            return {"notes": sandbox_copies.keep_copy(root, tid, project)}
        if kind == "copy-update":
            return sandbox_copies.update_from(root, tid)
    except Refused as e:
        return {"refused": str(e)}
    except Exception as e:  # noqa: BLE001  said inside, never a hanging helper
        return {"refused": f"orch could not do that ({type(e).__name__}). Try again in a moment."}
    return {"refused": "orch does not do that for a helper in the sandbox."}
