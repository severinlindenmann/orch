import json
import sys

d = json.load(open(sys.argv[1]))
print(f"idle seconds per page: {d['seconds']}")
allreq = {}
for r in d["rows"]:
    secs = r["secs"]
    tot = sum(x["perMin"] for x in r["reqs"])
    kb = sum(x["kb"] for x in r["reqs"]) * 60 / secs
    cpu = r["serverCpu"]
    orch = sum(v for k, v in cpu.items() if k.startswith("orch:") and "sleep" not in k)
    top = ", ".join(f"{k[5:]} {v}" for k, v in sorted(cpu.items(), key=lambda x: -x[1]) if k.startswith("orch:") and v >= 0.3)
    sse = "; ".join(f"{k.split(' :: ')[0][:28]}::{k.split(' :: ')[-1]} {v['n']}" for k, v in r["sse"].items())
    print(f"\n{r['hash']:30s} req/min {tot:5.1f}  KB/min {kb:6.1f}  page main thread busy {r['mainBusyPct']}%  heap {r['browser']['heapMb']} MB (+{r['browser']['heapGrewMb']})  nodes {r['browser']['nodes']}  blocks>=100 {[x for x in r['lt'] if x >= 100]}")
    print(f"    orch cpu {orch:.1f} s = {orch / secs * 100:.1f}% of a core ({top})")
    for x in r["reqs"][:7]:
        print(f"    {x['perMin']:5.1f}/min  {x['kb'] / max(1, x['n']):6.1f} KB  avg {x['avgMs']:4d} ms max {x['maxMs']:5d}  {x['req']}")
        a = allreq.setdefault(x["req"], [0, 0, 0])
        a[0] += 1
        a[1] = max(a[1], x["perMin"])
        a[2] = max(a[2], x["maxMs"])
    if sse:
        print("    events:", sse[:300])
    if r["open"]:
        print("    open streams:", sorted(set(r["open"]))[:6])
print("\nevery repeating read (pages it is on, most per minute, slowest):")
for k, v in sorted(allreq.items(), key=lambda x: -x[1][1]):
    print(f"  {v[1]:5.1f}/min on {v[0]:2d} pages, max {v[2]:5d} ms  {k}")
