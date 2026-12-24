"""CPU seconds and memory of one background pass on the seeded workspace A (ORCH-5741). env from env.sh."""
import json, os, resource, sys, time
from datetime import UTC, datetime
from pathlib import Path
OUT = Path(os.environ["BT"]) / "out"
WS = Path(json.loads((OUT / "setup.json").read_text())["A"]["ws"])
os.environ["ORCH_ROOT"] = str(WS); os.chdir(WS)
def cpu():
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime
def rss(): return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
def timed(name, fn, n):
    rows = []
    for _ in range(n):
        c, t = cpu(), time.time(); fn(); rows.append((round(cpu() - c, 2), round(time.time() - t, 2)))
    print(name, "cpu/wall s:", rows, "peak MB", rss(), flush=True)
part = sys.argv[1]
if part == "automation":
    from orch_automation import needs, orchcli
    from orch_automation.loop import Scheduler
    s = Scheduler(WS)
    tid = orchcli.tickets(WS)[0]["id"]
    timed("one ticket", lambda: orchcli.ticket(WS, tid), 3)
    timed("whole pass", lambda: s.tick(datetime.now(UTC)), 4)
    timed("automation needs", lambda: needs.rows(WS), 2)
elif part == "prs":
    from orch_pull_requests import poll
    timed("pull requests read", lambda: poll.tickets(WS), 3)
elif part == "factory":
    from orch_factory import orchcli, view
    timed("factory view", lambda: view.view(WS), 2)
elif part == "needs":
    import subprocess
    timed("orch needs twice in a row", lambda: subprocess.run(["orch", "needs", "--json"], capture_output=True), 4)
