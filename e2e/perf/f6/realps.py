"""Read-only: orch's own processes on this computer for N seconds (ps once a second). Prints cpu seconds per kind,
how many short-lived orch commands started, and memory. Touches nothing."""
import collections
import re
import subprocess
import sys
import time

N = int(sys.argv[1]) if len(sys.argv) > 1 else 120
HOME = "/Users/lume"


def cpu_s(t: str) -> float:
    days = 0
    if "-" in t:
        d, t = t.split("-")
        days = int(d)
    parts = [float(x) for x in t.split(":")]
    s = 0.0
    for p in parts:
        s = s * 60 + p
    return s + days * 86400


def kind(cmd):
    if "orch-workspace/bin/python" not in cmd and "/.local/bin/orch " not in cmd and "tmux -L orch-" not in cmd:
        return None
    if ".orch-test" in cmd or "/copilot-sprint/wt/" in cmd:
        return None  # tests, not the installed orch
    ws = re.search(r"--dir (\S+)", cmd)
    m = re.search(r"-m (orch[a-z_.]*)\s*(.*)", cmd) or re.search(r"bin/(orch)\s+(.*)", cmd)
    if not m:
        return "tmux (helper terminals)" if "tmux" in cmd else "other"
    mod, rest = m.group(1), m.group(2)
    rest = re.sub(r"--dir \S+", "", rest).strip()
    words = [w for w in rest.split() if not w.startswith("-") and not w.startswith("/") and not re.match(r"t_[a-z0-9]+|[A-Z]+-\d+", w)][:2]
    if mod == "orch_dashboard":
        return "dashboard server " + (ws.group(1).replace(HOME, "~") if ws else "")
    if mod == "orch.readworker":
        return "orch.readworker (state readers)"
    return (mod + " " + " ".join(words)).strip()


seen: dict = {}
allcmd: dict = {}
parent: dict = {}
first: dict = {}
t0 = time.time()
samples = 0
mem = collections.defaultdict(list)
while time.time() - t0 < N:
    allcmd_prev = dict(allcmd)
    out = subprocess.run(["ps", "-axo", "pid=,rss=,time=,ppid=,lstart=,command="], capture_output=True, text=True).stdout
    now_mem: dict = collections.defaultdict(float)
    for line in out.splitlines():
        p = line.split(None, 9)
        if len(p) < 10:
            continue
        pid, rss, t, ppid, cmd = p[0], p[1], p[2], p[3], p[9]
        allcmd[pid] = cmd
        k = kind(cmd)
        if not k:
            continue
        key = (pid, " ".join(p[4:9]))
        c = cpu_s(t)
        if key not in seen:
            first[key] = (c, time.time() - t0, k)
            parent[key] = ppid
        seen[key] = (c, time.time() - t0, k, int(rss) / 1024)
        now_mem[k] += int(rss) / 1024
    for k, v in now_mem.items():
        mem[k].append(v)
    samples += 1
    time.sleep(1.0)
dur = time.time() - t0
by = collections.defaultdict(lambda: [0.0, 0, 0])
for key, (c, at, k, rss) in seen.items():
    c0, at0, _ = first[key]
    new = at0 > 1.5  # started while we watched
    # a process seen first after the start: its whole cpu time is ours; one that was there: the difference
    by[k][0] += c if new else c - c0
    by[k][1] += 1
    by[k][2] += 1 if new else 0
total = sum(v[0] for v in by.values())
print(f"{dur:.0f} s watched, {samples} samples. orch's own processes used {total:.1f} cpu s = {total / dur * 100:.0f}% of one processor")
print(f"{'cpu s':>7} {'%1cpu':>6} {'procs':>5} {'new':>4} {'MB avg':>7} {'MB max':>7}  kind")
for k, v in sorted(by.items(), key=lambda x: -x[1][0])[:40]:
    m = mem.get(k) or [0]
    print(f"{v[0]:7.1f} {v[0] / dur * 100:6.1f} {v[1]:5d} {v[2]:4d} {sum(m) / samples:7.0f} {max(m):7.0f}  {k}")
tot_mem = [sum(mem[k][i] if i < len(mem[k]) else 0 for k in mem) for i in range(samples)]
print(f"memory of all of them: avg {sum(tot_mem) / len(tot_mem):.0f} MB, max {max(tot_mem):.0f} MB (not exact: kinds missing in a sample count 0)")
print(f"new processes started: {sum(v[2] for v in by.values())} in {dur:.0f} s = {sum(v[2] for v in by.values()) / dur:.1f} per second (seen at 1 s steps: shorter ones are missed)")

print("\nwho started the new ones (parent -> child, count, cpu s):")
pc = collections.defaultdict(lambda: [0, 0.0])
for key, (c, at, k, rss) in seen.items():
    c0, at0, _ = first[key]
    if at0 <= 1.5:
        continue
    pcmd = allcmd.get(parent.get(key, ""), "")
    pk = kind(pcmd) or (re.sub(r"/Users/lume", "~", pcmd)[:70] if pcmd else "(parent gone)")
    if "claude" in pcmd and not kind(pcmd):
        pk = "a helper (claude)"
    pc[(pk, k)][0] += 1
    pc[(pk, k)][1] += c
for (pk, k), (n, c) in sorted(pc.items(), key=lambda x: -x[1][1])[:45]:
    print(f"{n:5d} {c:7.1f}  {pk}  ->  {k}")
