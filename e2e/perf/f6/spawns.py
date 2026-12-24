"""F6 speed job: every process the test instance starts for N seconds (/proc every 0.25 s), with its parent and its
cpu time. Never committed. usage: python3 spawns.py <seconds> <label>   (env from env.sh)"""

import collections
import json
import os
import re
import sys
import time

N = int(sys.argv[1])
LABEL = sys.argv[2] if len(sys.argv) > 2 else "spawns"
T = os.environ["T"]
MARK = ("ORCH_HOME=" + T + "/orch-home").encode()
OUT = os.path.join(os.environ["BT"], "out", f"{LABEL}.json")
TICK = os.sysconf("SC_CLK_TCK")


def short(cmd: str) -> str:
    c = cmd.replace(T, "~T")
    c = re.sub(r"\S*/bin/python\S*( -[IPu])*", "py", c)
    c = re.sub(r"~T/home/\.local/bin/orch", "orch", c)
    c = re.sub(r"t_[a-z0-9]{6,16}", "t_ID", c)
    c = re.sub(r"[A-Z]{2,6}-\d+", "KEY", c)
    c = re.sub(r"--(session-id|token|port|ready-file)[ =]\S+", r"--\1 X", c)
    c = re.sub(r"\d{5,}", "N", c)
    return " ".join(c.split()[:7])[:110]


seen: dict = {}
known: dict = {}  # pid -> cmd of every process of ours seen (for parents)
t0 = time.time()
first = True
while time.time() - t0 < N:
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as f:
                stat = f.read()
            rest = stat[stat.rindex(")") + 2 :].split()
            start = rest[19]
            key = (name, start)
            cpu = (int(rest[11]) + int(rest[12])) / TICK
            if key in seen:
                seen[key]["cpu"] = cpu
                seen[key]["last"] = time.time() - t0
                continue
            with open(f"/proc/{name}/environ", "rb") as f:
                if MARK not in f.read():
                    continue
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            if not cmd or "spawns.py" in cmd:
                continue
            known[name] = cmd
            seen[key] = {"cmd": cmd, "ppid": rest[1], "cpu": cpu, "cpu0": cpu if first else 0.0, "at": time.time() - t0, "last": time.time() - t0, "old": first}
        except (OSError, ValueError, IndexError):
            continue
    first = False
    time.sleep(0.25)
dur = time.time() - t0
new = [v for v in seen.values() if not v["old"]]
old = [v for v in seen.values() if v["old"]]
by = collections.defaultdict(lambda: {"n": 0, "cpu": 0.0, "life": 0.0})
for v in new:
    parent = short(known.get(v["ppid"], "(gone)"))
    k = parent + "  ->  " + short(v["cmd"])
    by[k]["n"] += 1
    by[k]["cpu"] += v["cpu"]
    by[k]["life"] += v["last"] - v["at"]
rows = sorted(({"pair": k, **x} for k, x in by.items()), key=lambda r: -r["cpu"])
olds = sorted(({"cmd": short(v["cmd"]), "cpu": round(v["cpu"] - v["cpu0"], 2)} for v in old), key=lambda r: -r["cpu"])
tot_new = sum(v["cpu"] for v in new)
tot_old = sum(v["cpu"] - v["cpu0"] for v in old)
res = {"seconds": round(dur), "new": len(new), "new_per_min": round(len(new) * 60 / dur, 1), "cpu_new": round(tot_new, 1), "cpu_old": round(tot_old, 1),
       "pct_of_a_core": round((tot_new + tot_old) / dur * 100, 1), "pairs": rows[:60], "long_lived": olds[:30]}
json.dump(res, open(OUT, "w"), indent=1)
print(f"{LABEL}: {dur:.0f} s, {len(new)} new processes ({res['new_per_min']}/min), cpu new {tot_new:.1f} s + long-lived {tot_old:.1f} s = {res['pct_of_a_core']}% of a core")
for r in rows[:40]:
    print(f"{r['n']:5d} {r['cpu']:7.2f} cpu s  {r['pair']}")
print("long-lived:")
for r in olds[:16]:
    print(f"      {r['cpu']:7.2f} cpu s  {r['cmd']}")
