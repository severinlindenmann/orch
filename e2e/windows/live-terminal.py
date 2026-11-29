"""A live helper terminal end to end, with the scripted fake agent (ORCH-2483; R3.4).

Run with the Python that orch is installed in (so it tests the installed orch, not a checkout):

    <tool python> e2e/windows/live-terminal.py

On Windows the live terminal is orch's own terminal host on a pseudo console (ConPTY); on a Mac and Linux it
is tmux. The steps are the same everywhere: start a live run, the first task is typed in, a message sent
later arrives once, `orch run screen` reads the terminal, a watcher (the dashboard's control client) joins,
gets the screen, resizes it and leaves without ending the helper, a second watcher still sees what was
there (a reload), and stop ends it all. It works in a test folder under ~/.orch-test with a space and an
umlaut and never touches the real ~/.orch-tool (ORCH_HOME must point at a test folder)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

if not os.environ.get("ORCH_HOME"):
    sys.exit("Set ORCH_HOME to a test folder first (never the real ~/.orch-tool).")

from orch import config, procs, runs_live  # noqa: E402

AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "generic-agent" / "agent.py"
ORCH = procs.orch_python_argv()
ROOT = Path.home() / ".orch-test" / f"live term Büro {os.getpid()}"
LOG = ROOT.parent / f"live-term-agent-{os.getpid()}.log"
BY = "human:e2e"


def posix(p) -> str:
    return str(p).replace("\\", "/")


ENV = {
    **os.environ,
    "ORCH_HOME_STRICT": "1",
    "ORCH_CMD": " ".join(f'"{posix(a)}"' for a in ORCH),
    "ORCH_TEST_AGENT_LOG": str(LOG),
}


def orch(*args: str, ok: bool = True, by: str | None = BY) -> str:
    a = [*ORCH, *args] + (["--by", by] if by else [])
    r = subprocess.run(a, cwd=ROOT, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if ok and r.returncode != 0:
        fail(f"orch {' '.join(args)} ended with {r.returncode}: {(r.stderr or r.stdout).strip()[-600:]}")
    return r.stdout


def host(*args: str) -> subprocess.CompletedProcess:
    return runs_live.tmux(ROOT, *args)


def fail(why: str):
    print(f"FAILED: {why}")
    try:
        if LOG.exists():
            print("agent log:\n" + LOG.read_text(encoding="utf-8", errors="replace")[-1500:])
        print("screen:\n" + host("capture-pane", "-p", "-t", runs_live.target(TID[0])).stdout[-2000:])
    except Exception as e:  # noqa: BLE001
        print(f"(no more detail: {e})")
    finally:
        cleanup()
    sys.exit(1)


def cleanup() -> None:
    subprocess.run([*ORCH, "run", "stop", TID[0], "--by", BY], cwd=ROOT, env=ENV, capture_output=True)
    host("kill-server")


def wait(what: str, cond, secs: float = 60.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        got = cond()
        if got:
            print(f"ok: {what}")
            return got
        time.sleep(0.3)
    fail(f"{what} (waited {int(secs)} s)")


def inputs() -> list[str]:
    if not LOG.exists():
        return []
    rows = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    return [r for r in rows if r.startswith("input:")]


def claim() -> dict:
    return json.loads(orch("run", "status", TID[0], "--json")).get("claim") or {}


class Watcher:
    """A control-mode client on the session, as the dashboard's terminal bridge opens one."""

    def __init__(self):
        argv = [*runs_live.host_argv(), "-L", runs_live.socket_name(ROOT), "-C", "attach-session"]
        argv += ["-f", "ignore-size", "-t", runs_live.target(TID[0])]
        env = {k: v for k, v in os.environ.items() if k != "TMUX"}
        env.setdefault("LANG", "en_US.UTF-8")
        self.p = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env
        )
        self.lines: list[bytes] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for raw in iter(self.p.stdout.readline, b""):
            self.lines.append(raw)

    def ask(self, line: str) -> None:
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def saw(self, part: bytes) -> bool:
        return any(part in ln for ln in self.lines)

    def leave(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=15)


TID = [""]


def main() -> int:
    ROOT.mkdir(parents=True)
    print(f"folder: {ROOT}\nhost: {runs_live.tmux_bin()} ({' '.join(runs_live.host_argv())})")
    if not runs_live.tmux_bin():
        sys.exit("FAILED: this machine has no terminal host (no tmux, no pseudo console).")
    orch("init", "--yes", by=None)
    py = posix(sys.executable)
    config.add_agent(
        ROOT, "fake", f'"{py}" "{posix(AGENT)}" {{prompt}}', f'"{py}" "{posix(AGENT)}" --interactive',
        approve=True, by=BY,
    )  # fmt: skip
    config.select_agent(ROOT, "fake", BY)
    TID[0] = json.loads(orch("ticket", "new", "Live Übung", "--json"))["id"]
    tid = TID[0]
    orch("check", "add", tid, "one step")

    r = json.loads(orch("run", "start", tid, "--mode", "live", "--json"))
    if r.get("mode") != "live" or not isinstance(r.get("tmux"), dict):
        fail(f"the start did not open a live terminal: {r}")
    print(f"ok: a live run started ({r['tmux']})")
    wait("the first task was typed into the helper's terminal", lambda: inputs())
    if "Live Übung" not in inputs()[0]:
        fail(f"the first input is not the task: {inputs()[0]!r}")
    wait("the helper says it is idle", lambda: (claim().get("live") or {}).get("state") == "idle")

    orch("run", "send", tid, "Use CHF please")
    wait("a message sent later arrives", lambda: len(inputs()) >= 2)
    time.sleep(2)
    if len(inputs()) != 2 or not inputs()[1].endswith("Use CHF please"):
        fail(f"the message did not arrive exactly once: {inputs()}")
    print("ok: it arrived exactly once")

    shot = json.loads(orch("run", "screen", tid, "--json"))
    if not any("got:" in ln for ln in shot.get("lines", [])):
        fail(f"orch run screen does not show the terminal: {shot.get('lines')}")
    print("ok: orch run screen reads the terminal")

    pane = host("display-message", "-p", "-t", runs_live.target(tid), "#{pane_id}").stdout.strip()
    w = Watcher()
    wait("a watcher attached", lambda: w.saw(b"%end"))
    w.ask(f"capture-pane -e -N -p -S -1000 -t {pane}")
    wait("the watcher gets the screen as it is", lambda: w.saw(b"got:"))
    orch("run", "send", tid, "while you watch")
    wait("the watcher sees new output live", lambda: w.saw(b"%output") and len(inputs()) >= 3, 90)
    was = host("display-message", "-p", "-t", pane, "#{pane_width} #{pane_height}").stdout.split()
    if host("resize-window", "-t", pane, "-x", "101", "-y", "31").returncode != 0:
        fail("the terminal could not be resized")
    now = host("display-message", "-p", "-t", pane, "#{pane_width} #{pane_height}").stdout.split()
    if now != ["101", "31"]:
        fail(f"the terminal did not take the new size: {was} -> {now}")
    wait("the watcher hears the new size", lambda: w.saw(b"%layout-change"), 20)
    w.leave()
    if not runs_live.session_exists(ROOT, tid) or not json.loads(orch("run", "status", tid, "--json"))["running"]:
        fail("the helper ended when the watcher left")
    print("ok: the watcher left, the helper keeps running")
    again = Watcher()
    again.ask(f"capture-pane -e -N -p -S -1000 -t {pane}")
    wait("a watcher that joins later (a reload) still gets what was there", lambda: again.saw(b"Use CHF"))

    orch("run", "stop", tid)
    wait("stop ends the terminal session", lambda: not runs_live.session_exists(ROOT, tid), 30)
    wait("the watcher is told", lambda: again.p.poll() is not None, 20)
    if json.loads(orch("run", "status", tid, "--json"))["running"]:
        fail("the run still counts as running after stop")
    host("kill-server")
    import shutil

    shutil.rmtree(ROOT, ignore_errors=True)  # the test folder and the agent's log: nothing stays behind
    LOG.unlink(missing_ok=True)
    print("LIVE TERMINAL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
