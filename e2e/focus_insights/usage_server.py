"""Fixture workspace + Usage page server for e2e/focus_insights_shots.cjs and e2e/dash_usage_work.cjs.

    python e2e/focus_insights/usage_server.py <dir> <port>

A throw-away workspace in <dir> with no account in it. The three reads of the Work part are answered here, no command
runs: `record counts` from contracts/examples/counts/valid-answer.json plus a few extra items (a skill that fails, a
key nobody used), `tokens` and `usage week` from the real core over one stuck ticket (a question that waits since
January), so "Blocked now" shows the core's one Stuck count (ORCH-476). Run it from the usage add-on's environment
(`uv run --project workspace-addons/usage`). Writes only under <dir> (under ~/.orch-test). Prints `ready`.
"""

import copy
import json
import sys
from pathlib import Path

D, PORT = Path(sys.argv[1]).resolve(), int(sys.argv[2])
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workspace-addons" / "usage" / "src"))
sys.path.insert(0, str(ROOT / "workspace" / "src"))
from orch_usage import weekly, work  # noqa: E402
from orch_usage.server import Handler, make_server  # noqa: E402

# No dashboard stands in front, so nobody could vouch for a person: the test browser counts as signed in to READ.
# The real server needs the dashboard's word for every read of Work (ORCH-481); this one only listens on 127.0.0.1.
Handler._signed_in = lambda self: True

ws = D / "Pilatus"
(ws / ".orch").mkdir(parents=True, exist_ok=True)
answer = json.loads((ROOT / "contracts/examples/counts/valid-answer.json").read_text())
base = answer["items"][0]


def item(kind, name, source, uses, ok, failed, refused, used, seen="yes", **kw):
    it = copy.deepcopy(base)
    it.update(kind=kind, name=name, source=source, uses=uses, ok=ok, failed=failed, refused=refused, seen=seen, **kw)
    it["runs"] = {"used": used, "of": 23, "unseen": 4}
    return it


answer["items"] += [
    item("skill", "weekly-summary", "admin", 5, 2, 3, 0, 4, tickets={"done": 1, "sent_back": 2, "open": 1}),
    item("skill", "event-planning", "workspace", 9, 9, 0, 0, 6, first_seen="2026-11-14T08:00:00Z"),
    item("key", "old-slack-token", "workspace", 0, 0, 0, 0, 0, seen="not_seen", first_seen=None, last_seen=None, versions=[]),
]
answer["inventory"]["keys"].append({"name": "old-slack-token", "type": "token", "source": "workspace"})
answer["inventory"]["skills"].append({"name": "weekly-summary", "source": "admin", "version": "sha256:" + "d" * 64, "shadowed": False})
from orch import tickets as core  # noqa: E402
from orch import usage  # noqa: E402

stuck_t = core.create(ws, "Order the stage lights", "human:pilatus")
core.ask(ws, stuck_t["id"], "Which supplier?", ["Lumen", "Brightway"], "Lumen", "agent:claude")
stuck_t = core.load(ws, stuck_t["id"])
stuck_t["owner"] = "human:pilatus"
stuck_t["questions"][0]["asked_at"] = "2026-01-05T09:00:00Z"  # waits far past the Stuck limit
core.save(ws, stuck_t)
tokens = usage.workspace_usage(ws)
reads = {work.TOKENS: tokens, work.WEEK: weekly.collect(ws), work.COUNTS: answer}
srv = make_server(ws, PORT, read=lambda root, argv: json.loads(json.dumps(reads[argv])))
print("ready", flush=True)
srv.serve_forever()
