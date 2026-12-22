"""No test writes into a real workspace: one implementation for every pytest tree (core and add-ons).

A helper session (orch run) exports ORCH_ROOT, the REAL workspace it works for, and ORCH_ROOT beats the
current folder in orch's root lookup. A test that inherited it wrote its tickets into the real list whatever
folder it worked in: 17 Nov 'T', 'Do the thing', 'Export' (core tests); 22 Dec a ticket named 80 times A
(ORCH-4759, the dashboard's test_paste_creates_ticket_with_full_note, in a helper's run without `env -i`;
ORCH-4788).

`start()` (at import of the conftest) remembers the workspaces this run was started from, takes the helper's
variables out of the environment for the whole session, children included, and refuses from then on, in this
process: a write under one of those workspaces' .orch/, and the start of a program that would work there.
`hits()` names what was refused since the last call, for code that swallowed the refusal (a server thread).
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

HELPER_VARS = (
    "ORCH_ROOT", "ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT", "ORCH_ADDON", "ORCH_AUTOMATION_NONCE", "ORCH_JOB",
    "ORCH_JOB_TOKEN", "ORCH_VIA",
)  # fmt: skip
# the controller's list, handed to xdist workers (they start after the variables are gone)
OUTER_VAR = "ORCH_TEST_OUTER_WORKSPACES"
SAYS = "the workspace this test run was started from"

_WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_CHANGES = {"os.mkdir": 1, "os.remove": 1, "os.rmdir": 1, "os.truncate": 1, "os.rename": 2, "os.link": 2}
_CHANGES["os.symlink"] = 2
_ORCH = re.compile(r"(^|[\\/])orch(\.exe|\.cmd)?$")
_PYTHON = re.compile(r"(^|[\\/])python[\d.]*(\.exe)?$")

outer: list[Path] = []
_hits: list[str] = []
_on = False


def nearest(start: Path) -> Path | None:
    """The nearest folder with .orch/ at or above `start`."""
    return next((p for p in (start, *start.parents) if (p / ".orch").is_dir()), None)


def outer_workspaces(env, start: Path) -> list[Path]:
    """The workspaces this run was started from: ORCH_ROOT's, and the nearest folder with .orch/ above the
    start folder (the shared clone sits inside the real workspace)."""
    found = []
    raw = env.get("ORCH_ROOT")
    if raw:
        with contextlib.suppress(OSError, RuntimeError):
            p = Path(raw).resolve()
            if (p / ".orch").is_dir():
                found.append(p)
    with contextlib.suppress(OSError, RuntimeError):
        up = nearest(start.resolve())
        if up is not None and up not in found:
            found.append(up)
    return found


def refuse(what: str) -> None:
    text = f"{what}: {SAYS}. A test must work in its own folder (tmp_path), never in a real workspace."
    _hits.append(text)
    pytest.fail(text, pytrace=True)  # a BaseException: no `except Exception` in orch swallows it


def hits() -> list[str]:
    out = _hits[:]
    _hits.clear()
    return out


def _norm(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _under(p: str, folder: str) -> bool:
    return p == folder or p.startswith(folder + os.sep)


def _inside(path) -> bool:
    if isinstance(path, int) or path is None:  # an open file's number
        return False
    p = _norm(os.fsdecode(path))
    stores = [_norm(o / ".orch") for o in outer]
    if not any(_under(p, s) for s in stores):
        return False
    # this working copy and the temp folder may themselves lie under .orch/: those are the tests' own
    own = (_norm(Path(__file__).parents[2]), _norm(tempfile.gettempdir()))
    return not any(_under(p, o) and any(_under(o, s) for s in stores) for o in own)


def _runs_orch(args) -> bool:
    """`orch …`, `python …/orch …` or `python … -m orch …`; never a folder named orch (`git -C …/orch`)."""
    words = (
        [w.strip('"') for w in args.split()]
        if isinstance(args, str)
        else [os.fsdecode(a) for a in args or ()]
    )
    if not words or not _PYTHON.search(words[0]):
        return bool(words) and bool(_ORCH.search(words[0]))
    return bool(_ORCH.search(next((w for w in words[1:] if not w.startswith("-")), "")))


def _program(args, cwd, env) -> None:
    root = (os.environ if env is None else env).get("ORCH_ROOT")
    if root and Path(root).resolve() in outer:
        refuse(f"a program was started with ORCH_ROOT={root}")
    if _runs_orch(args) and not root and nearest(Path(os.fsdecode(cwd or os.getcwd())).resolve()) in outer:
        refuse(f"orch was started in {cwd or os.getcwd()}")


def _hook(event: str, args: tuple) -> None:
    if not outer:
        return
    if event == "open":
        path, mode, flags = args
        writes = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & _WRITE)
        if writes and _inside(path):
            refuse(f"a test wrote {path}")
    elif event in _CHANGES:
        for path in args[: _CHANGES[event]]:
            if _inside(path):
                refuse(f"a test changed {path} ({event})")
    elif event == "subprocess.Popen":
        _program(*args[1:4])


def start() -> None:
    global _on
    if OUTER_VAR not in os.environ:
        os.environ[OUTER_VAR] = os.pathsep.join(map(str, outer_workspaces(os.environ, Path.cwd())))
    outer[:] = [Path(p) for p in os.environ[OUTER_VAR].split(os.pathsep) if p]
    for k in HELPER_VARS:
        os.environ.pop(k, None)
    if not _on:  # an audit hook stays for the life of the process
        _on = True
        sys.addaudithook(_hook)
