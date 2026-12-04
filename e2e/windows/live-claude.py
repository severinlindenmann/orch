"""A live run of the REAL Claude Code in orch's own terminal host, plus the plain terminal (ORCH-2503; R3.4).

A release smoke, never in CI: it needs a signed-in `claude` on PATH and spends a few cents. Run it on a
Windows machine with the Python orch is installed in (or `uv run` from a checkout):

    set ORCH_HOME=%USERPROFILE%\\.orch-test\\home & <python> e2e/windows/live-claude.py

What it shows: a live run of the real tool starts in the terminal host, the tool's first-run screens (folder
trust) are passed, the task is typed into the empty prompt box, the tool's hooks say idle, a message sent
later is typed in and answered, `orch run screen` reads it, stop ends it. Then the plain terminal opens the
person's shell (PowerShell on Windows), takes a command and closes. It works in a test folder under
~/.orch-test with a space and an umlaut and never touches the real ~/.orch-tool."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

if not os.environ.get("ORCH_HOME"):
    sys.exit("Set ORCH_HOME to a test folder first (never the real ~/.orch-tool).")

from orch import config, procs, runs_live  # noqa: E402

ORCH = procs.orch_python_argv()
ROOT = Path.home() / ".orch-test" / f"live claude Büro {os.getpid()}"
BY = "human:e2e"
ENV = {**os.environ, "ORCH_HOME_STRICT": "1"}
TID = [""]


def orch(*args: str, ok: bool = True, by: str | None = BY) -> str:
    a = [*ORCH, *args] + (["--by", by] if by else [])
    r = subprocess.run(
        a, cwd=ROOT, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if ok and r.returncode != 0:
        fail(f"orch {' '.join(args)} ended with {r.returncode}: {(r.stderr or r.stdout).strip()[-600:]}")
    return r.stdout


def screen(tid: str) -> str:
    return runs_live.tmux(ROOT, "capture-pane", "-p", "-t", runs_live.target(tid)).stdout


def fail(why: str):
    print(f"FAILED: {why}")
    try:
        if TID[0]:
            print("screen:\n" + screen(TID[0])[-3000:])
            print(f"live state: {live()}")
            print("run status: " + orch("run", "status", TID[0], "--json", ok=False)[-1500:])
            print("ticket: " + orch("ticket", "show", TID[0], ok=False)[-1500:])
    finally:
        cleanup()
    sys.exit(1)


def cleanup() -> None:
    if TID[0]:
        subprocess.run([*ORCH, "run", "stop", TID[0], "--by", BY], cwd=ROOT, env=ENV, capture_output=True)
    subprocess.run([*ORCH, "session", "end", "terminal", "--by", BY], cwd=ROOT, env=ENV, capture_output=True)
    runs_live.tmux(ROOT, "kill-server")


def wait(what: str, cond, secs: float = 120.0, show: str = ""):
    end, shown = time.monotonic() + secs, 0.0
    while time.monotonic() < end:
        if show and os.environ.get("SMOKE_SHOW") and time.monotonic() - shown > 20:
            shown = time.monotonic()
            print(f"--- screen ({live().get('state')}):\n" + screen(show).rstrip()[-1200:], flush=True)
        got = cond()
        if got:
            print(f"ok: {what}")
            return got
        time.sleep(0.5)
    fail(f"{what} (waited {int(secs)} s)")


def up_or_asks(tid: str) -> str:
    text = screen(tid)
    if "Detected a custom API key" in text:
        return "asks"
    return "up" if "PONG" in text or "? for shortcuts" in text else ""


def live() -> dict:
    claim = json.loads(orch("run", "status", TID[0], "--json", ok=False) or "{}").get("claim") or {}
    return claim.get("live") or {}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the tool's box lines on any code page
    if not shutil.which("claude"):
        sys.exit("FAILED: no `claude` on PATH (install Claude Code and sign in first).")
    ROOT.mkdir(parents=True)
    print(f"folder: {ROOT}\nhost: {runs_live.tmux_bin()} ({' '.join(runs_live.host_argv())})")
    if not runs_live.tmux_bin():
        sys.exit("FAILED: this machine has no terminal host (no tmux, no pseudo console).")
    orch("init", "--yes", by=None)
    config.select_agent(ROOT, "claude", BY)
    TID[0] = json.loads(orch("ticket", "new", "Live Übung mit Claude", "--json"))["id"]
    tid = TID[0]
    orch("check", "add", tid, "Answer with the single word PONG, change no file and run no tool")

    r = json.loads(orch("run", "start", tid, "--mode", "live", "--json"))
    if r.get("mode") != "live" or not isinstance(r.get("tmux"), dict):
        fail(f"the start did not open a live terminal: {r}")
    print(f"ok: a live run of the real tool started ({r['tmux']})")
    first = wait("the tool showed its prompt box or a first-run screen", lambda: up_or_asks(tid), 120)
    if first == "asks":
        # a fresh tool with ANTHROPIC_API_KEY asks whether to use the key: a person's choice, which orch never
        # answers (it shows the run as waiting for a person). Answer it as the person would in Focus.
        wait("orch shows the run as waiting for a person", lambda: live().get("state") == "attention", 120)
        at = runs_live.target(tid)
        runs_live.tmux(ROOT, "send-keys", "-t", at, "Up")
        time.sleep(0.5)
        runs_live.tmux(ROOT, "send-keys", "-t", at, "Enter")
        print("ok: answered the tool's API key question as the person")
    wait("the task was typed in and the tool answered", lambda: "PONG" in screen(tid), 240, show=tid)
    wait("the tool's hooks say idle", lambda: live().get("state") == "idle", 180)

    orch("run", "send", tid, "Now answer with the single word PING2, nothing else")
    wait(
        "a message sent later is typed in and answered",
        lambda: "PING2" in screen(tid).replace("PING2,", ""),
        240,
    )
    shot = json.loads(orch("run", "screen", tid, "--json"))
    if not any("PING2" in ln for ln in shot.get("lines", [])):
        fail(f"orch run screen does not show the terminal: {shot.get('lines')}")
    print("ok: orch run screen reads the terminal")
    orch("run", "stop", tid)
    wait("stop ends the terminal session", lambda: not runs_live.session_exists(ROOT, tid), 30)

    d = json.loads(orch("session", "new", "terminal", "--json"))
    term = d.get("id") or ""
    if not d.get("shell") or not runs_live.session_exists(ROOT, term):
        fail(f"the plain terminal did not start its shell: {d}")
    print("ok: the plain terminal runs its shell")
    runs_live.tmux(ROOT, "send-keys", "-t", runs_live.target(term), "-l", "echo pl''ain-ok")
    runs_live.tmux(ROOT, "send-keys", "-t", runs_live.target(term), "Enter")
    wait("the plain terminal runs a command", lambda: "plain-ok" in screen(term), 60)
    print(screen(term).rstrip()[-600:])
    orch("session", "end", "terminal")
    wait("closing ends the shell", lambda: not runs_live.session_exists(ROOT, term), 30)
    runs_live.tmux(ROOT, "kill-server")
    shutil.rmtree(ROOT, ignore_errors=True)
    print("LIVE CLAUDE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
