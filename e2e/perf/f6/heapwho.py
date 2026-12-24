"""F6 speed job: who keeps detached DOM nodes? Reads a Chrome heap snapshot, walks from the root (no weak edges)
and prints the shortest holder chain of detached nodes, grouped. Never committed. usage: heapwho.py <file>"""
import collections, json, sys
d = json.load(open(sys.argv[1]))
m = d["snapshot"]["meta"]; nf = m["node_fields"]; ef = m["edge_fields"]
NT = m["node_types"][0]; ET = m["edge_types"][0]
N = len(nf); E = len(ef)
nodes = d["nodes"]; edges = d["edges"]; strings = d["strings"]
i_type, i_name, i_ec = nf.index("type"), nf.index("name"), nf.index("edge_count")
i_det = nf.index("detachedness") if "detachedness" in nf else None
e_type, e_name, e_to = ef.index("type"), ef.index("name_or_index"), ef.index("to_node")
n = len(nodes) // N
first = [0] * (n + 1)
for i in range(n): first[i + 1] = first[i] + nodes[i * N + i_ec]
name = lambda i: strings[nodes[i * N + i_name]]
typ = lambda i: NT[nodes[i * N + i_type]]
parent = [-1] * n; via = [None] * n; seen = bytearray(n); seen[0] = 1
q = collections.deque([0])
while q:
    a = q.popleft()
    for k in range(first[a], first[a + 1]):
        t = ET[edges[k * E + e_type]]
        if t in ("weak",): continue
        b = edges[k * E + e_to] // N
        if seen[b]: continue
        seen[b] = 1; parent[b] = a
        x = edges[k * E + e_name]; via[b] = (t, strings[x] if t not in ("element", "hidden") else x)
        q.append(b)
det = [i for i in range(n) if (i_det is not None and nodes[i * N + i_det] == 2) or name(i).startswith("Detached ")]
print("nodes", n, "detached", len(det), "reached", sum(1 for i in det if seen[i]))
print(collections.Counter(name(i) for i in det).most_common(12))
def chain(i, cut=14):
    out = []
    while i > 0 and len(out) < 40:
        out.append(f"{typ(i)}:{name(i)[:50]}" + (f" <-[{via[i][0]} {str(via[i][1])[:40]}]" if via[i] else "")); i = parent[i]
    return out
# the first holder that is not itself a detached DOM node: group by the chain above it
groups = collections.Counter(); sample = {}
for i in det:
    if not seen[i]: continue
    j = i
    while j > 0 and ((i_det is not None and nodes[j * N + i_det] == 2) or name(j).startswith("Detached ")): j = parent[j]
    key = " <= ".join(chain(j)[:6])
    groups[key] += 1; sample.setdefault(key, i)
for key, c in groups.most_common(8):
    print("\n==", c, "detached nodes held through:"); print("  ", key)
    print("   full chain of one:"); [print("     ", x) for x in chain(sample[key])[:22]]
