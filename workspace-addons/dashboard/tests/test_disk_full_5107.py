"""ORCH-5107: an action on a page while the disk is full answers with the same plain sentence as the terminal.
The page's request goes through the real `orch`; only "no space left" on the ticket lock is made up."""

import sys
import threading
from pathlib import Path

import pytest

from orch_dashboard.server import make_server

from .test_act import post

SRC = Path(__file__).resolve().parents[3] / "workspace" / "src"
FULL_ORCH = """#!{py}
import errno, os, sys
sys.path.insert(0, {src!r})
real_open = os.open
def full(path, flags, *a, **k):
    if flags & os.O_CREAT and "/.orch/tickets/" in os.fsdecode(path):
        raise OSError(errno.ENOSPC, "No space left on device", os.fsdecode(path))
    return real_open(path, flags, *a, **k)
os.open = full
from orch.cli import main
raise SystemExit(main())
"""


@pytest.mark.parametrize(
    "op, args",
    [
        ("ticket.edit", {"ticket": "t_weekly01", "title": "A new name"}),
        ("check.add", {"ticket": "t_weekly01", "text": "Third step"}),
    ],
)
def test_a_page_action_on_a_full_disk_says_so(ws, tmp_path, op, args):
    orch = tmp_path / "full-orch"
    orch.write_text(FULL_ORCH.format(py=sys.executable, src=str(SRC)))
    orch.chmod(0o700)
    before = (ws / ".orch" / "tickets" / "t_weekly01.json").read_bytes()
    srv = make_server(ws, 0, orch_bin=str(orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, text, _ = post(f"http://127.0.0.1:{srv.server_address[1]}", {"op": op, "args": args})
    finally:
        srv.shutdown()
        srv.server_close()
    assert code == 422
    assert text == (
        "The disk is full, so orch could not save this. Free some disk space (empty the trash, delete large "
        "files you no longer need), then try again."
    )
    assert (ws / ".orch" / "tickets" / "t_weekly01.json").read_bytes() == before
    assert not list((ws / ".orch" / "tickets").glob(".*"))
