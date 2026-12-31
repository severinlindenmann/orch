"""What orch's own processes cost this computer at 10,000 tickets (ORCH-5741, R8.3): processor and memory of all of
them together, under work and at rest, with Home open.

usage: python e2e/perf/own_load.py <base folder> [--tickets 10000] [--work 240] [--open 240] [--rest 240]
         [--against <develop's own-load.json> ...]

Run it like check_limits.py: orch installed as a tool and on PATH, ORCH_HOME a throwaway folder with
ORCH_HOME_STRICT=1, PW_DIR the folder holding node_modules/playwright. Linux only (it reads /proc).

It seeds a throwaway workspace (seed.py, 8 working tickets), turns on the add-ons that keep a process running, opens
Home and measures three stretches:
- work: a person and helpers write to tickets every 3 seconds (new, log, steps, state);
- open: the same writes go on, and nobody touched the page for 5 minutes (ORCH-6800): the share of the dashboard and
  the short programs it starts. This is the page that sits open on a busy workspace, so its target is a limit;
- rest: nobody does anything.
Counted is every process that carries this run's ORCH_HOME, children that already ended included; the commands of the
work itself run without a place in that count and get their own row, shown only. A loop that reads every ticket again
and again costs nothing a page or a command shows, which is how orch came to use most of a processor core.

--against (several times): fails when a number is more than 30% higher than the highest of these runs and by more
than a small noise floor. A run that failed is no yardstick: a slow night would otherwise make the next one pass. No
numbers to compare with: it says so and passes. The targets in limits.json (own_load) are shown and never fail it,
except open_cpu: more than its noise floor over it fails.
Writes <base>/out/own-load.json.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import resource
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import baseline  # noqa: E402
import check_limits  # noqa: E402  (the same 30% and the same job summary)

ADDONS = ("dashboard", "factory", "automation", "pull-requests", "monitor", "usage")
SETTLE = 90  # seconds after the start: the first reading of every ticket is not what a day costs
SAMPLE = 5
UNTOUCHED = 310  # seconds without a click before the open stretch: over the dashboard's IDLE_AFTER (state_cache.py)
# The dashboard and the programs that read for it. orch.resident starts the readers and gets the seconds of one that
# ended (used() takes them off the reader's number): without it a reader that retires made the sum too low.
DASHBOARD = ("orch_dashboard", "orch.readworker", "orch.resident")
LIMITS = ("open_cpu",)  # targets that fail the run, once passed by more than the noise
# (key, what the table says, unit, a difference below this is noise)
ROWS = (
    ("work_cpu", "Under work: share of one processor", "%", 3.0),
    ("work_mb", "Under work: memory", "MB", 100.0),
    ("open_cpu", "Helpers write, Home open and untouched: the dashboard's share of one processor", "%", 3.0),
    ("rest_cpu", "At rest, Home open: share of one processor", "%", 2.0),
    ("rest_mb", "At rest, Home open: memory", "MB", 100.0),
)


def processes(home: str, leave_out: set[int]) -> dict[int, tuple[float, float, str]]:
    """{pid: (processor seconds with ended children, MB, its module)} of every process that carries this ORCH_HOME."""
    tick, mark, out = os.sysconf("SC_CLK_TCK"), f"ORCH_HOME={home}".encode(), {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            if int(d.name) in leave_out or mark not in (d / "environ").read_bytes().split(b"\0"):
                continue
            words = (d / "stat").read_text().rsplit(")", 1)[1].split()
            line = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            pss = next(x for x in (d / "smaps_rollup").read_text().splitlines() if x.startswith("Pss:"))
        except (OSError, IndexError, StopIteration):
            continue  # ended while it was read
        name = (
            line.split(" -m ", 1)[1].split()[0]
            if " -m " in line
            else line.split(" ", 1)[0].rsplit("/", 1)[-1]
        )
        out[int(d.name)] = (sum(int(x) for x in words[11:15]) / tick, int(pss.split()[1]) / 1024, name)
    return out


def used(before: dict, now: dict) -> dict[str, float]:
    """Processor seconds per module between two looks. A child that ended moves into its parent's number, so the parent
    gives back what the child already counted."""
    out: dict[str, float] = {}
    for pid, (sec, _mb, name) in now.items():
        out[name] = out.get(name, 0.0) + sec - before.get(pid, (0.0,))[0]
    for pid, (sec, _mb, name) in before.items():
        if pid not in now:
            out[name] = out.get(name, 0.0) - sec
    return out


def stretch(seconds: float, look, step=None) -> dict:
    """Measure for `seconds`; `step` does one piece of work every 3 seconds."""
    t0 = last = time.monotonic()
    before, cpu, mem = look(), {}, []
    while (now := time.monotonic()) - t0 < seconds:
        if step:
            step()
        time.sleep(3 if step else SAMPLE)
        if time.monotonic() - last >= SAMPLE or not step:
            seen, last = look(), now
            for name, sec in used(before, seen).items():
                cpu[name] = cpu.get(name, 0.0) + sec
            mem.append(sum(mb for _, mb, _ in seen.values()))
            before = seen
    took = time.monotonic() - t0
    each = {k: round(100 * v / took, 1) for k, v in sorted(cpu.items(), key=lambda x: -x[1])}
    return {
        "cpu": round(100 * max(0.0, sum(cpu.values())) / took, 1),
        "mb": round(sum(mem) / len(mem)),
        "each": each,
    }


def worker(ws: Path, orch: str):
    """One write per call, like a person and their helpers on a busy day."""
    rng, made = random.Random(6), []

    def orch_(*args: str) -> str:
        return baseline.sh([orch, *args, "--by", "human:test"], ws, timeout=120).stdout

    def step() -> None:
        pick = rng.random()
        if pick < 0.2 or not made:
            made.append(
                json.loads(orch_("ticket", "new", f"Check the monthly numbers {len(made)}", "--json"))["id"]
            )
        elif pick < 0.6:
            orch_("log", rng.choice(made), "looked at the next step")
        elif pick < 0.8:
            orch_("check", "add", rng.choice(made), "One more step")
        else:
            orch_("ticket", "status", rng.choice(made), rng.choice(["ready", "open"]))

    return step


def dashboards(each: dict[str, float]) -> float:
    """The share of the dashboard with the programs that read for it, out of one stretch's shares per module."""
    return round(sum(each.get(k, 0.0) for k in DASHBOARD), 1)


def compare(now: dict, develops: list[dict], targets: dict) -> tuple[list[str], list[str]]:
    """(table lines, what costs more than 30% more than develop's highest number in plain words)."""
    good = [d for d in develops if not d.get("failed")]
    lines, bad = ["| orch's own processes | Measured | develop | Target |", "|---|---:|---:|---:|"], []
    for key, what, unit, floor in ROWS:
        v = now.get(key)
        if v is None:  # an older run's numbers have no such row
            continue
        had = [d[key] for d in good if check_limits._num(d.get(key))]
        b = max(had) if had else None
        t = targets.get(key)
        lines.append(f"| {what} | {v:g} {unit} | {'-' if b is None else f'{b:g} {unit}'} | "
                     f"{'-' if t is None else f'{t:g} {unit}'} |")  # fmt: skip
        if b is not None and v > b * check_limits.REGRESSION and v - b > floor:
            bad.append(f"{what}: {v:g} {unit}, develop {b:g} {unit}")
        elif key in LIMITS and t is not None and v > t + floor:
            bad.append(f"{what}: {v:g} {unit}, limit {t:g} {unit}")
    return lines, bad


def measure(base: Path, tickets: int, work: float, untouched: float, rest: float) -> dict:
    orch = shutil.which("orch")
    if not orch:
        raise SystemExit("No orch on PATH (install it as a tool in the throwaway home first).")
    home, py, ws = os.environ["ORCH_HOME"], baseline.orch_python(orch), base / f"load{tickets}"
    ws.mkdir(parents=True)
    baseline.sh(["git", "init", "-q", "-b", "main"], ws)
    baseline.sh([orch, "init"], ws)
    seeded = baseline.sh([py, str(HERE / "seed.py"), str(ws), "--tickets", str(tickets), "--live", "8"], ws)
    stand_in, page = json.loads(seeded.stdout.strip().splitlines()[-1]).get("live_pid"), None
    try:
        check_limits.turn_on(ws, orch, ADDONS)
        started = json.loads(
            baseline.sh([orch, "start", "--print-launch-url", "--no-open", "--json"], ws, timeout=300).stdout
        )
        launch = next(x["url"] for x in started["launch"] if x.get("addon") == "dashboard")
        env = {
            k: v for k, v in os.environ.items() if k != "ORCH_HOME"
        }  # the browser is not one of orch's processes
        page = subprocess.Popen(["node", str(HERE / "keep_home.cjs"), launch], env=env, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)  # fmt: skip
        if page.stdout.readline().strip() != "open":
            raise SystemExit("Home did not open.")
        opened = time.monotonic()  # the sign-in is the last thing anybody did on the page
        time.sleep(SETTLE)
        leave_out = {os.getpid(), stand_in}

        def look() -> dict:
            return processes(home, leave_out)

        def commands() -> float:
            r = resource.getrusage(resource.RUSAGE_CHILDREN)
            return r.ru_utime + r.ru_stime

        c0 = commands()
        step = worker(ws, orch)
        busy = stretch(work, look, step)
        typed = commands() - c0
        while time.monotonic() - opened < UNTOUCHED:
            step()
            time.sleep(3)
        still = stretch(untouched, look, step)
        time.sleep(30)  # what the last write started is still work
        quiet = stretch(rest, look)
        return {
            "tickets": tickets, "work_cpu": busy["cpu"], "work_mb": busy["mb"],
            "open_cpu": dashboards(still["each"]), "rest_cpu": quiet["cpu"],
            "rest_mb": quiet["mb"], "work_commands_cpu": round(100 * typed / work, 1),
            "each": {"work": busy["each"], "open": still["each"], "rest": quiet["each"]},
        }  # fmt: skip
    finally:
        if page:
            page.stdin.close()
            try:
                page.wait(20)
            except subprocess.TimeoutExpired:
                page.kill()
        baseline.sh([orch, "stop"], ws, check=False, timeout=120)
        baseline.stand_in_end(stand_in)


def _read(path: str) -> dict | None:
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--tickets", type=int, default=10000)
    ap.add_argument("--work", type=float, default=240)
    ap.add_argument("--open", type=float, default=240)
    ap.add_argument("--rest", type=float, default=240)
    ap.add_argument(
        "--against", action="append", default=[], help="own-load.json of a develop run (several times)"
    )
    a = ap.parse_args(argv)
    if os.environ.get("ORCH_HOME_STRICT") != "1" or not os.environ.get("ORCH_HOME"):
        raise SystemExit("Run it in a throwaway home: ORCH_HOME=<throwaway folder>, ORCH_HOME_STRICT=1.")
    if not Path("/proc/self/smaps_rollup").exists():
        raise SystemExit("This check reads /proc: run it on Linux.")
    base = Path(a.base).resolve()
    out = base / "out"
    out.mkdir(parents=True, exist_ok=True)
    now = measure(base, a.tickets, a.work, a.open, a.rest)
    develops = [d for d in map(_read, a.against) if d]
    targets = json.loads((HERE / "limits.json").read_text(encoding="utf-8"))["own_load"]
    lines, bad = compare(now, develops, targets)
    (out / "own-load.json").write_text(json.dumps({**now, "failed": bool(bad)}, indent=1) + "\n")
    text = f"### What orch's own processes cost at {a.tickets:,} tickets\n\n" + "\n".join(lines) + "\n\n"
    text += (
        f"The commands typed during the work, shown only: {now['work_commands_cpu']:g}% of one processor.\n"
    )
    for name, each in now["each"].items():
        text += f"\n{name}: " + ", ".join(f"{k} {v:g}%" for k, v in each.items() if v >= 0.1) + "\n"
    if not any(not d.get("failed") for d in develops):
        text += "\nNo develop numbers to compare with yet: nothing to fail on.\n"
    if bad:
        text += "\n**More than 30% above develop, or over a limit:**\n" + "\n".join(f"- {b}" for b in bad) + "\n"
        text += (
            "\nFind the process in the lines above: a background loop reads or starts more than it needs.\n"
        )
    print(text)
    check_limits.summarize(text)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
