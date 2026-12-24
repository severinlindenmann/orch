"""F6 speed job: work in workspace A for <seconds>: 8 stand-in helpers in live terminals plus a person and helpers
writing to tickets every few seconds. Never committed. Run with the installed orch's Python, env from env.sh."""

from __future__ import annotations

import json
import os
import pty
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

T = Path(os.environ["T"])
OUT = Path(os.environ["BT"]) / "out"
SETUP = json.loads((OUT / "setup.json").read_text())
WS = Path(SETUP["A"]["ws"])
ORCH = shutil.which("orch")
SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 600
assert ORCH and ORCH.startswith(str(T))

from orch import adapters, config  # noqa: E402

if adapters.chosen(WS) != "standin" or config.pending_agents(WS):
    raise SystemExit("the stand-in helper is not the one that would run: refusing")
for n in adapters.builtin_names():
    b = (adapters.load(n).get("detect") or {}).get("binary")
    if b and os.path.basename(b) == b and adapters.find_binary(b) not in (None, str(T / "stubs" / b)):
        raise SystemExit(f"{b} would be a real program: refusing")

TIMES: list = []


def person(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    """One orch command as the person: a terminal as its input."""
    a, b = pty.openpty()
    t0 = time.time()
    try:
        r = subprocess.run([ORCH, *args], cwd=WS, stdin=b, capture_output=True, text=True, timeout=timeout)
    finally:
        os.close(a)
        os.close(b)
    TIMES.append([" ".join(args[:2]), round((time.time() - t0) * 1000), r.returncode])
    return r


def log(*a) -> None:
    print(time.strftime("%H:%M:%S"), *a, flush=True)


(T / "helper-seconds").write_text(str(SECONDS))
live = {f.stem for f in (WS / ".orch" / "run" / "tickets").glob("t_*.json")}
cands = []
for f in sorted((WS / ".orch" / "tickets").glob("t_*.json")):
    try:
        t = json.loads(f.read_text())
    except ValueError:
        continue
    if t.get("status") in ("ready", "open") and t["id"] not in live and not t.get("children") and not t.get("waiting_on"):
        cands.append(t["id"])
started, refused = [], []
for tid in cands:
    if len(started) >= 8:
        break
    r = person("run", "start", tid, "--mode", "live", "--json")
    if r.returncode == 0:
        started.append(tid)
        log("started", tid, (r.stdout or "").strip()[-160:].replace("\n", " "))
    else:
        refused.append([tid, (r.stderr or r.stdout).strip()[-300:]])
        log("refused", tid, refused[-1][1][:200])
    if len(refused) > 12:
        break
(OUT / "work-started.json").write_text(json.dumps({"tickets": started, "refused": refused[:6], "times": TIMES}, indent=1))
log("run list:", person("run", "list").stdout.strip()[-1500:])
log("tmux:", subprocess.run("tmux ls 2>&1; for s in /tmp/tmux-*/orch-* $TMPDIR/tmux-*/orch-*; do [ -e \"$s\" ] && echo $s; done",
                            shell=True, capture_output=True, text=True).stdout.strip()[-600:])  # fmt: skip

rng = random.Random(6)
end = time.time() + SECONDS - 75
made: list[str] = []
n = 0
while time.time() < end:
    n += 1
    pick = rng.random()
    if pick < 0.2 or not made:
        r = person("ticket", "new", f"F6 work ticket {n}: check the monthly numbers", "--note", "made by the F6 speed run", "--json")
        try:
            made.append(json.loads(r.stdout)["id"])
        except (ValueError, KeyError):
            log("new failed", (r.stderr or r.stdout)[-200:])
    elif pick < 0.45:
        person("log", rng.choice(started or made), f"looked at step {n}")
    elif pick < 0.7:
        tid = rng.choice(made)
        r = person("check", "add", tid, f"Step {n}", "--json")
        person("check", "done", tid, "c1", "--note", f"done in round {n}")
    elif pick < 0.85:
        person("ticket", "status", rng.choice(made), rng.choice(["ready", "open"]))
    else:
        person("log", rng.choice(made), f"a note from the person, round {n}")
    time.sleep(3)
log("writes:", n, "made:", len(made))
for tid in started:
    r = person("run", "stop", tid)
    log("stop", tid, r.returncode)
by: dict = {}
for name, ms, rc in TIMES:
    b = by.setdefault(name, [])
    b.append(ms)
summary = {k: {"n": len(v), "median": sorted(v)[len(v) // 2], "max": max(v)} for k, v in by.items()}
bad = [x for x in TIMES if x[2] != 0][:20]
(OUT / "work-cli.json").write_text(json.dumps({"summary": summary, "failed": bad, "writes": n}, indent=1))
log(json.dumps(summary))
