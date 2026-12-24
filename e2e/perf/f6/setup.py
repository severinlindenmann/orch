"""F6 speed job: two seeded throw-away workspaces with dashboards (job 10-f6-focus). Never committed.
Run with the installed orch's Python, env from ~/bt/f6/env.sh. Writes ~/bt/f6/out/setup.json."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

T = Path(os.environ["T"])
BT = Path(os.environ["BT"])
OUT = BT / "out"
HERE = Path(__file__).resolve().parent
PERF = HERE.parent
ORCH = shutil.which("orch")
STUBS = T / "stubs"
assert ORCH and ORCH.startswith(str(T)), f"orch is not the test install: {ORCH}"
assert os.environ.get("ORCH_HOME_STRICT") == "1" and os.environ["ORCH_HOME"].startswith(str(T))

from orch import adapters, config  # noqa: E402

A_ADDONS = ("dashboard", "factory", "files", "focus", "insights", "personal", "skills", "usage", "lessons",
            "pull-requests", "services", "automation", "monitor")  # fmt: skip
B_ADDONS = ("dashboard", "focus", "automation")


def sh(args, cwd, timeout=900, check=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise SystemExit(f"{' '.join(map(str, args[:5]))} failed ({r.returncode}): {(r.stderr or r.stdout)[-800:]}")
    return r


def stubs() -> None:
    """Stand-ins for every built-in agent program, first on PATH: no real agent can start here."""
    STUBS.mkdir(exist_ok=True)
    for n in adapters.builtin_names():
        b = (adapters.load(n).get("detect") or {}).get("binary")
        if not b or os.path.basename(b) != b:
            continue
        p = STUBS / b
        p.write_text(f'#!/bin/sh\necho "$(date) {b} $*" >> "{T}/stub-agent.log"\nexit 1\n')
        p.chmod(0o755)
        got = adapters.find_binary(b)
        if got != str(p):
            raise SystemExit(f"{b} would be {got}, not the stand-in: refusing")


def standin(ws: Path) -> None:
    fake = T / "fake-agent.sh"
    fake.write_text(
        "#!/bin/sh\n"
        "# stand-in helper: writes a line a second like a busy terminal, for F6_HELPER_SECONDS\n"
        f'echo "$(date) $ORCH_TICKET $*" >> "{T}/fake-agent.log"\n'
        f'end=$(( $(date +%s) + $(cat "{T}/helper-seconds" 2>/dev/null || echo 20) ))\n'
        "n=0\n"
        'while [ "$(date +%s)" -lt "$end" ]; do\n'
        "  n=$((n+1))\n"
        '  echo "step $n: reading files, running the tests, 12 passed, 0 failed ............ ok"\n'
        '  if [ $((n % 30)) = 0 ] && [ -n "$ORCH_TICKET" ]; then orch log "$ORCH_TICKET" "progress $n" > /dev/null 2>&1; fi\n'
        "  sleep 1\n"
        "done\n"
    )
    fake.chmod(0o755)
    cfg = ws / ".orch" / "config.toml"
    text = re.sub(r"(?m)^agent = .*\n", "", cfg.read_text() if cfg.exists() else "")
    text = (
        text.replace("[workspace]\n", '[workspace]\nagent = "standin"\n', 1)
        if "[workspace]\n" in text
        else (text + '\n[workspace]\nagent = "standin"\n')
    )
    cfg.write_text(text + f'\n[agents.standin]\nadapter = "generic"\ncommand = "sh {fake} {{prompt}}"\n')
    key = next(p["key"] for p in config.pending_agents(ws) if p["name"] == "standin")
    config.allow_agent(ws, "standin", key)
    if adapters.chosen(ws) != "standin" or config.pending_agents(ws):
        raise SystemExit("the stand-in helper is not the one that would run: refusing")


def make(name: str, tickets: int, live: int, addons) -> dict:
    ws = T / "perf" / name
    info = {"ws": str(ws), "tickets": tickets}
    if not ws.exists():
        ws.mkdir(parents=True)
        sh(["git", "init", "-q", "-b", "main"], ws)
        sh([ORCH, "init"], ws)
        t0 = time.time()
        r = sh([sys.executable, str(PERF / "seed.py"), str(ws), "--tickets", str(tickets), "--live", str(live)], ws, timeout=3600)
        info["seed"] = json.loads(r.stdout.strip().splitlines()[-1])
        info["seed_seconds"] = round(time.time() - t0, 1)
        standin(ws)
    for a in addons:
        for _ in range(3):
            sh([ORCH, "addon", "add", a, "--yes"], ws, check=False)
            listed = sh([ORCH, "addon", "list"], ws).stdout
            if any(line.split()[:2] == [a, "on"] for line in listed.splitlines()):
                break
            time.sleep(5)
        else:
            print(f"could not turn on {a} in {name}", flush=True)
    info["addons"] = sh([ORCH, "addon", "list"], ws).stdout
    r = sh([ORCH, "start", "--no-open", "--json"], ws, timeout=300, check=False)
    info["start"] = (r.stdout or r.stderr)[-3000:]
    return info


stubs()
(T / "helper-seconds").write_text("20")
out = {"T": str(T), "A": make("wsA", int(os.environ.get("TICKETS", "1400")), 8, A_ADDONS), "B": make("wsB", 300, 2, B_ADDONS)}
for k in ("A", "B"):
    ws = Path(out[k]["ws"])
    counts: dict[str, int] = {}
    for f in (ws / ".orch" / "tickets").glob("t_*.json"):
        try:
            s = json.loads(f.read_text()).get("status")
        except ValueError:
            s = "?"
        counts[s] = counts.get(s, 0) + 1
    out[k]["statuses"] = counts
    out[k]["live_records"] = len(list((ws / ".orch" / "run" / "tickets").glob("t_*.json")))
(OUT / "setup.json").write_text(json.dumps(out, indent=1))
print(json.dumps({k: {x: out[k].get(x) for x in ("ws", "statuses", "live_records", "seed_seconds")} for k in ("A", "B")}, indent=1))
print(out["A"]["addons"])
print(out["A"]["start"][-1500:])
