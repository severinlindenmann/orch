"""Read-only: numbers from a workspace's own debug log (.orch/diag) for the given days. Names and times only."""
import collections
import glob
import json
import sys

root = sys.argv[1]
days = sys.argv[2:]


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(len(v) * p))] if v else 0


for day in days:
    cli = collections.defaultdict(list)
    fetch = collections.defaultdict(list)
    act = collections.defaultdict(list)
    spans = collections.defaultdict(list)
    reqs = collections.Counter()
    hours = collections.Counter()
    slow_fetch = []
    stale = []
    starts = []
    first = last = None
    for f in sorted(glob.glob(f"{root}/{day}.*.jsonl")):
        for line in open(f, errors="replace"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ev, kv, dur = d.get("ev"), d.get("kv") or {}, d.get("dur_ms")
            at = d.get("at") or ""
            first = first or at
            last = at or last
            if ev == "cli.command":
                cli[(kv.get("command"), kv.get("sub") or "")].append(dur or 0)
                hours[at[11:13]] += 1
            elif ev == "ui.fetch":
                fetch[(kv.get("method"), kv.get("route"))].append(kv.get("ms") or 0)
                slow_fetch.append((kv.get("ms") or 0, kv.get("method"), kv.get("route"), kv.get("status"), kv.get("outcome"), at[11:19]))
            elif ev == "dashboard.act":
                act[kv.get("op")].append(kv.get("ms") or 0)
            elif ev == "dashboard.request":
                reqs[(kv.get("method"), kv.get("path"))] += 1
            elif ev == "ui.state":
                stale.append(kv.get("cache_age_ms") or 0)
            elif ev == "run.start_timeout":
                starts.append((at[11:19], kv.get("waited_s"), kv.get("limit_s"), kv.get("load1")))
            elif dur is not None:
                spans[ev + (":" + kv["addon"] if "addon" in kv else "")].append(dur)
    print(f"\n===== {day}  ({first} .. {last})")
    tot = sum(len(v) for v in cli.values())
    tot_ms = sum(sum(v) for v in cli.values())
    print(f"CLI commands: {tot} ({tot / 24:.0f} an hour if the whole day), their time added up {tot_ms / 1000:.0f} s")
    print("  per hour (UTC):", " ".join(f"{h}:{n}" for h, n in sorted(hours.items())))
    print(f"  {'n':>6} {'sum s':>7} {'p50':>6} {'p95':>6} {'max':>7}  command")
    for k, v in sorted(cli.items(), key=lambda x: -sum(x[1]))[:28]:
        print(f"  {len(v):6d} {sum(v) / 1000:7.0f} {pct(v, .5):6.0f} {pct(v, .95):6.0f} {max(v):7.0f}  orch {k[0]} {k[1]}")
    print("slow spans (only logged when slow):")
    for k, v in sorted(spans.items(), key=lambda x: -sum(x[1]))[:16]:
        print(f"  {len(v):6d} {sum(v) / 1000:7.0f} {pct(v, .5):6.0f} {pct(v, .95):6.0f} {max(v):7.0f}  {k}")
    print("page reads the browser logged (ui.fetch):")
    for k, v in sorted(fetch.items(), key=lambda x: -sum(x[1]))[:16]:
        print(f"  {len(v):6d} {sum(v) / 1000:7.0f} {pct(v, .5):6.0f} {pct(v, .95):6.0f} {max(v):7.0f}  {k[0]} {k[1]}")
    print("  slowest 10:", sorted(slow_fetch, reverse=True)[:10])
    print("clicks (dashboard.act) by op:")
    for k, v in sorted(act.items(), key=lambda x: -pct(x[1], .5))[:20]:
        print(f"  {len(v):6d} p50 {pct(v, .5):6.0f} p95 {pct(v, .95):6.0f} max {max(v):7.0f}  {k}")
    print("dashboard requests logged (debug level):", sum(reqs.values()), reqs.most_common(12))
    if stale:
        print(f"ui.state cache age ms: n {len(stale)} p50 {pct(stale, .5)} p95 {pct(stale, .95)} max {max(stale)}")
    print("helper starts that ran out of time (at, waited s, limit s, load):", starts[:12])
