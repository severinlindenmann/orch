"""ORCH-2483: the terminal bridge on orch's own terminal host (the live terminal on Windows, on ConPTY).

The bridge is the same code as on tmux (test_termbridge.py); only the program its commands go to differs. The
real host runs here on every system: on Windows on a real pseudo console, elsewhere on a pty."""

import base64
import secrets
import sys
import time
from pathlib import Path

import pytest
from orch import conpty, runs_live

from orch_dashboard import termbridge, termsession

pytestmark = pytest.mark.skipif(not conpty.supported(), reason="no pseudo console on this machine")

TID = "t_own0001"
PROGRAM = """
import shutil, sys
print("ready", flush=True)
for line in sys.stdin:
    line = line.strip()
    if line == "size":
        print("size", *shutil.get_terminal_size(), flush=True)
    elif line:
        print("got:" + line, flush=True)
"""


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """A 'helper' (a program that prints what it gets) in a session of orch's own host."""
    sock = "orch-" + secrets.token_hex(4)
    # a size in the environment (GitHub's runners have COLUMNS=80 LINES=24) must not reach the helper: it would
    # win over the terminal's real size after a resize (the 29 Nov nightly, ORCH-2554)
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")
    # this suite has core on sys.path, not installed: the host is started through a file that adds it
    shim = tmp_path / "host.py"
    shim.write_text(
        f"import sys\nsys.path.insert(0, {str(Path(runs_live.__file__).parents[1])!r})\n"
        "from orch import ptyhost\nptyhost.SELF = [sys.executable, __file__]\nsys.exit(ptyhost.main())\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(runs_live, "host_argv", lambda: [sys.executable, str(shim)])
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: runs_live.BUILTIN)
    monkeypatch.setattr(termsession, "tmux_bin", lambda: runs_live.BUILTIN)
    monkeypatch.setattr(termbridge, "LINGER", 0.3)
    monkeypatch.setattr(
        termsession, "ref_kind", lambda root, orch_bin, tid, plain=False: ((sock, TID), False)
    )
    script = tmp_path / "program.py"
    script.write_text(PROGRAM, encoding="utf-8")
    r = termsession._tmux(
        sock, "new-session", "-d", "-x", "80", "-y", "24", "-s", TID, "--", sys.executable, "-u", str(script),
        timeout=30,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    wait(lambda: "ready" in termsession._tmux(sock, "capture-pane", "-p", "-t", TID).stdout)
    yield sock
    for w in list(termbridge._WATCHES.values()):
        w.close()
    termsession._tmux(sock, "kill-server")


def wait(cond, secs=20.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def out_of(w, seq=0):
    return b"".join(p for _, kind, p in w.since(seq)[0] if kind == "out")


def test_a_page_gets_the_screen_then_every_byte_and_typing_and_resizing_reach_the_helper(helper, tmp_path):
    w = termbridge.join(tmp_path, None, TID, page="p1")
    assert isinstance(w, termbridge.Watch), w
    snap, at = w.screen()
    assert (snap["cols"], snap["rows"]) == (80, 24)
    assert b"ready" in base64.b64decode(snap["data"])
    # typing (raw terminal input, as the page sends it) reaches the helper; its answer comes as output
    assert termbridge.type_text(TID, "hello;\r", page="p1") == (200, "{}")
    assert wait(lambda: b"got:hello;" in out_of(w, at))
    # the page's size becomes the helper's (W-002: the terminal fits the pane); every page hears it
    assert termbridge.resize(TID, 90, 30, page="p1") == (200, "{}")
    assert wait(lambda: w.size == (90, 30))
    assert any(kind == "size" for _, kind, _ in w.since(at)[0])
    assert termbridge.type_text(TID, "size\r", page="p1") == (200, "{}")
    # the helper's own words when it does not answer (the 29 Nov nightly at a fake clock, ORCH-2554)
    assert wait(lambda: b"size 90 30" in out_of(w, at)), (w.size, out_of(w, at)[-400:], w.since(at)[1])
    # the still screen and the keys routes read and type through the same host
    shot = termsession.snapshot(tmp_path, None, TID)
    assert shot["state"] == "live" and "size 90 30" in shot["screen"] and shot["cols"] == 90
    assert termsession.keys(tmp_path, None, TID, [{"t": "keys"}, {"k": "Enter"}]) == (200, "{}")
    assert wait(lambda: b"got:keys" in out_of(w, at))


def test_leaving_and_reloading_keeps_the_helper_and_its_screen(helper, tmp_path):
    w = termbridge.join(tmp_path, None, TID, page="p1")
    assert w.screen() is not None
    termbridge.type_text(TID, "before the reload\r", page="p1")
    assert wait(lambda: b"got:before the reload" in out_of(w))
    termbridge.leave(w, "p1")
    w.close()  # the page is gone: the bridge's client detaches
    assert wait(lambda: w.proc.poll() is not None)
    assert termsession._tmux(helper, "has-session", "-t", TID).returncode == 0  # the helper still runs
    again = termbridge.join(tmp_path, None, TID, page="p2")  # the reloaded page
    assert isinstance(again, termbridge.Watch) and again is not w
    snap, _ = again.screen()
    assert b"got:before the reload" in base64.b64decode(snap["data"])


def test_the_session_ending_ends_the_watch(helper, tmp_path):
    w = termbridge.join(tmp_path, None, TID, page="p1")
    assert w.screen() is not None
    termsession._tmux(helper, "kill-session", "-t", TID)
    assert wait(lambda: w.ended)
    assert termbridge.join(tmp_path, None, TID, page="p2") == "none"
