"""Count the numbers card from an orch workspace's own tickets: python brand/launch/numbers.py <workspace folder>."""

import json
import sys
from pathlib import Path

SOLID = {
    "pr",
    "commit",
    "file",
    "command",
    "url",
}  # evidence a reader can open or run again; the rest is a note


def count(tickets: Path) -> dict:
    n = {
        "tickets_done": 0,
        "tasks_done": 0,
        "with_evidence": 0,
        "solid": 0,
        "first": None,
        "last": None,
    }
    for f in tickets.glob("t_*.json"):
        t = json.loads(f.read_text(encoding="utf-8"))
        n["tickets_done"] += t.get("status") == "done"
        day = str(t.get("created_at", ""))[:10]
        if day:
            n["first"] = min(n["first"] or day, day)
            n["last"] = max(n["last"] or day, day)
        for c in t.get("checklist", []):
            if not c.get("done"):
                continue
            kinds = {e.get("type") for e in c.get("evidence", [])}
            n["tasks_done"] += 1
            n["with_evidence"] += bool(kinds)
            n["solid"] += bool(kinds & SOLID)
    return n


if __name__ == "__main__":
    print(json.dumps(count(Path(sys.argv[1]) / ".orch" / "tickets"), indent=2))
