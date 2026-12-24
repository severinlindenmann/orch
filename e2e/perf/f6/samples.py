import json,sys,collections
f=sys.argv[1]; rows=[r for r in (json.loads(l) for l in open(f) if l.strip()) if "dt" in r]
T=sum(r['dt'] for r in rows)
cpu=collections.Counter(); mem=collections.defaultdict(list)
for r in rows:
    for k,v in r['cpu'].items(): cpu[k]+=v
    for k,v in r['memMb'].items(): mem[k].append(v)
print(f"{f}: {len(rows)} samples, {T:.0f} s, load first {rows[0]['load']} last {rows[-1]['load']}, nproc {min(r['nproc'] for r in rows)}-{max(r['nproc'] for r in rows)}")
tot=sum(v for k,v in cpu.items()); 
print(f"all: cpu {tot:.1f} s = {100*tot/T:.1f}% of a core; memory avg {sum(sum(r['memMb'].values()) for r in rows)/len(rows):.0f} MB max {max(sum(r['memMb'].values()) for r in rows):.0f} MB")
for k,v in cpu.most_common():
    m=mem[k]; print(f"  {k[:28]:28} cpu {v:7.1f} s {100*v/T:5.1f}%  mem avg {sum(m)/len(m):5.0f} max {max(m):5.0f} MB")
# peaks
pk=sorted(rows,key=lambda r:-sum(r['cpu'].values())/r['dt'])[:3]
for r in pk: print("  peak t=%s %.0f%%"%(r['t'],100*sum(r['cpu'].values())/r['dt']), {k:round(v,1) for k,v in r['cpu'].items() if v>0.3})
for tab in ('tab_A','tab_B'):
    if tab in rows[0] and rows[0][tab]:
        a=[r[tab] for r in rows if r.get(tab)]
        print(f"  {tab}: main busy {100*sum(x['task'] for x in a)/T:.2f}% heap {a[0]['heapMb']}->{a[-1]['heapMb']} MB (max {max(x['heapMb'] for x in a)}) nodes {a[0]['nodes']}->{a[-1]['nodes']} (max {max(x['nodes'] for x in a)}) listeners {a[0]['listeners']}->{a[-1]['listeners']}")
        lt=[x for r in rows for x in r.get('lt_'+tab[-1],[])]
        print(f"    long tasks: {len(lt)}", sorted([round(x if isinstance(x,(int,float)) else x.get('d',0)) for x in lt])[-10:])
        rq='req_'+tab[-1]
        if rq in rows[0]: print(f"    requests {rows[-1][rq]-rows[0][rq]} in {T:.0f}s = {60*(rows[-1][rq]-rows[0][rq])/T:.1f}/min, bytes {(rows[-1]['bytes_'+tab[-1]]-rows[0]['bytes_'+tab[-1]])/1e6:.1f} MB")
