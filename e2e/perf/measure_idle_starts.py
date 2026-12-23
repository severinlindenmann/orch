"""How many orch processes an idle workspace starts (ORCH-4725): Automation, the relay long poll and the dashboard
run on a stand-in relay where nothing arrives, once with the permanent process (orch.resident) and once without it,
side by side on the same computer.

usage (a throwaway home, never the real one):
  env -i HOME=$T ORCH_HOME=$T/orch ORCH_HOME_STRICT=1 PATH=... uv run --project workspace \\
    --with-editable workspace-addons/automation --with-editable workspace-addons/dashboard \\
    python e2e/perf/measure_idle_starts.py [seconds, 120]

Prints per minute: orch processes started (the command log) and, on Linux, processor seconds of everything the two
services started."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "workspace" / "tests"))
ADDONS = ("automation", "dashboard")
WARM = 150  # seconds: the permanent process starts in the first minute, its workers in the second


def quiet_relay():
    import fakes

    srv = fakes.make_relay()

    def inbox(m, q, body):
        time.sleep(min(30, int((q.get("wait") or ["0"])[0])))  # nothing arrives: the relay holds the call
        return 200, {"items": [], "next": None}

    srv.routes.insert(0, ("GET", "/v1/inbox", inbox))
    if not getattr(srv, "_started", False):
        srv.start()
    return srv


def allow(ws: Path) -> None:
    """The add-ons of this checkout count as installed in the throwaway home and allowed in this workspace."""
    from orch import addons

    rows = [{"name": n, "source": "built-in", "version": "0.1.0"} for n in ADDONS]
    addons.registry_path().write_text(json.dumps(rows))
    for name in ADDONS:
        addons.record_consent(ws, name)


def commands(ws: Path) -> list[dict]:
    rows = []
    for f in (ws / ".orch" / "diag").glob("*.cli.*.jsonl"):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            row = json.loads(line)
            if row.get("ev") == "cli.command":
                rows.append(row)
    return rows


def cpu(ws: Path) -> dict[int, tuple[float, str]]:
    """Processor seconds of every process that names this workspace, or hangs below one that does, ended children
    included, by process id with its command line (Linux)."""
    if not Path("/proc/self/stat").exists():
        return {}
    stat, mine, line = {}, set(), {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            words = (d / "stat").read_text().rsplit(")", 1)[1].split()
            stat[int(d.name)] = (int(words[1]), sum(int(x) for x in words[11:15]))
            line[int(d.name)] = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            if str(ws) in line[int(d.name)]:
                mine.add(int(d.name))
        except (OSError, IndexError):
            continue
    more = True
    while more:
        new = {p for p, (parent, _) in stat.items() if parent in mine} - mine
        mine |= new
        more = bool(new)
    tick = os.sysconf("SC_CLK_TCK")
    return {p: (stat[p][1] / tick, line.get(p, "")) for p in mine if p in stat}


def main() -> int:
    if os.environ.get("ORCH_HOME_STRICT") != "1":
        print("Run it in a throwaway home (ORCH_HOME_STRICT=1).")
        return 2
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    import fakes

    srv, base = quiet_relay(), Path(tempfile.mkdtemp(prefix="idle-starts-"))
    orch, sides = shutil.which("orch"), {}
    try:
        for side in ("before", "after"):
            ws = base / side
            ws.mkdir()
            env = {**os.environ, "ORCH_BIN": orch}
            for k in ("ORCH_ROOT", "ORCH_NO_RESIDENT"):
                env.pop(k, None)
            if side == "before":
                env["ORCH_NO_RESIDENT"] = "1"

            def run(*argv, ws=ws, env=env):
                r = subprocess.run(
                    [orch, *argv, "--by", "human:test"], cwd=ws, env=env, capture_output=True, text=True
                )
                if r.returncode:
                    raise SystemExit(f"orch {argv[0]} -> {r.returncode}: {(r.stdout + r.stderr)[-600:]}")

            run("init")
            run("addon", "add", "relay", "--yes")
            run("relay", "connect", srv.url, "--workspace", fakes.WS, "--token", srv.token)
            allow(ws)
            for name in ADDONS:
                run("addon", "add", name, "--project-only", "--yes")
            run("stop")
            run("start")
            sides[side] = (ws, run)
        time.sleep(WARM)
        began = {s: (len(commands(ws)), cpu(ws)) for s, (ws, _) in sides.items()}
        time.sleep(seconds)
        for side, (ws, _) in sides.items():
            rows, now = commands(ws)[began[side][0] :], cpu(ws)
            each = {p: (sec - began[side][1].get(p, (0.0,))[0], text) for p, (sec, text) in now.items()}
            used = sum(sec for sec, _ in each.values())
            count: dict[tuple, int] = {}
            for r in commands(ws):
                key = (r["pid"], r.get("proc_start"))
                count[key] = count.get(key, 0) + 1
            fresh = {
                (r["pid"], r.get("proc_start")) for r in rows if count[(r["pid"], r.get("proc_start"))] == 1
            }
            per = 60 / seconds
            print(
                f"{side}: {len(fresh) * per:.1f} orch processes a minute "
                f"for {len(rows) * per:.1f} commands, {used * per:.2f} processor seconds a minute"
            )
            for sec, text in sorted(each.values(), reverse=True)[:8]:
                words = text.split(" -m ")[-1].replace(str(ws), "<ws>")[:60]
                print(f"   {sec * per:.2f} s a minute  {words}")
            print(
                "  ", sorted({f"{r['kv'].get('command')} {r['kv'].get('sub') or ''}".strip() for r in rows})
            )
    finally:
        for _, run in sides.values():
            with contextlib.suppress(SystemExit):
                run("stop")
        srv.stop()
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
