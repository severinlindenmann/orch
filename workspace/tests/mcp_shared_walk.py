"""The walk of relay/tests/mcp_shared_door.rs (ORCH-5192), started by it: a fresh workspace linked to the test relay
uses a shared server through orch's own door, as a helper run does, while the admin takes things away. Prints each
step; `CALL <id>` lines are the call ids of the workspace's log."""

import http.client
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

RELAY, ADMIN = os.environ["WALK_RELAY"], os.environ["WALK_ADMIN"]
SERVER, WS, KEY = os.environ["WALK_SERVER"], os.environ["WALK_WS"], os.environ["WALK_KEY"]
TOOL = {"crm": "add_note", "tasks": "add_task"}[SERVER]


def admin(method, path, body=None):
    url = f"{ADMIN}/admin/api/mcp-shared/{SERVER}{path}"
    head = {"X-Orch-Admin": os.environ["WALK_ADMIN_TOKEN"], "Content-Type": "application/json"}
    req = urllib.request.Request(url, json.dumps(body or {}).encode(), head, method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"{}")


class Helper:
    """What a helper tool does with the address and the key it got."""

    def __init__(self, door):
        self.door, self.session = door, None

    def ask(self, method, **params):
        c = http.client.HTTPConnection("127.0.0.1", self.door.http.server_address[1], timeout=30)
        head = {"Authorization": f"Bearer {self.door.key}", "Accept": "application/json, text/event-stream"}
        if self.session:
            head["Mcp-Session-Id"] = self.session
        msg = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        c.request("POST", f"/{SERVER}", json.dumps(msg), head)
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        if method == "initialize":
            self.session = r.getheader("Mcp-Session-Id")
        try:
            return r.status, json.loads(body.rsplit("data: ", 1)[-1])
        except ValueError:
            return r.status, body

    def connect(self):
        self.session = None
        who = {"name": "helper", "version": "1"}
        status, got = self.ask("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo=who)
        assert status == 200, got

    def call(self, tool=TOOL, text="Call Muster AG back"):
        status, got = self.ask("tools/call", name=tool, arguments={"text": text})
        if status == 404 and self.session:  # its session is over: a tool starts anew by itself
            self.connect()
            return self.call(tool, text)
        assert status == 200, (status, got)
        return got["result"]["content"][0]["text"]


def main(root: Path) -> None:
    from orch import init, mcpdoor, mcplist, net, relay_pairing, tickets

    def names(helper):
        return [t["name"] for t in helper.ask("tools/list")[1]["result"]["tools"]]

    def step(text, want, got):
        print(f"{text}: {got}")
        assert want in got if isinstance(got, str) else want == got, f"wanted {want!r}"

    init.init(root)
    net.write_json(net.secrets_dir(root) / "relay.json", {"url": RELAY, "workspace": WS, "token": KEY}, True)
    relay_pairing.refresh(root)
    (mine,) = [e for e in mcplist.entries(root) if e["name"] == SERVER]
    step("the refresh brings it, to be used through the relay", "relay", mine["source"])
    tid = tickets.create(root, "Walk", "human:tester")["id"]
    door = mcpdoor.open_for(root, "r_walk", tid, root, dict(os.environ))
    helper = Helper(door)
    helper.connect()
    tools = names(helper)
    step("a tool the admin did not tick is not listed", False, "delete_customer" in tools)
    step("the one that is ticked is", True, TOOL in tools)
    step("a call", "done", helper.call())
    step("a tool that is not ticked", "has not allowed this tool", helper.call("delete_customer"))
    step("a secret", "hold a secret", helper.call(text="ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"))
    admin("PUT", "/on", {"on": False})
    step("stopped for everyone", f"stopped {SERVER} for everyone", helper.call())
    admin("PUT", "/on", {"on": True})
    step("on again, in the same run", "done", helper.call())
    ticked = admin("GET", "/tools")
    admin("PUT", "/tools", {"tools": []})
    step("the tool is not allowed any more", "has not allowed this tool", helper.call())
    again = [{"name": t["name"], "hash": t["hash"]} for t in ticked["items"] if t["name"] == TOOL]
    admin("PUT", "/tools", {"tools": again})
    step("allowed again", "done", helper.call())

    mcplist.block(root, SERVER, [TOOL])
    second = mcpdoor.open_for(root, "r_walk2", tid, root, dict(os.environ))
    narrow = Helper(second)
    narrow.connect()
    step("the workspace keeps it from its helpers", False, TOOL in names(narrow))
    step("and refuses it", "is blocked for helpers in this workspace", narrow.call())
    second.close()

    admin("DELETE", f"/workspaces/{WS}")
    step("taken away", "is not shared with this workspace", helper.call())
    relay_pairing.refresh(root)
    step("and gone from the list", [], [e for e in mcplist.entries(root) if e["name"] == SERVER])
    admin("PUT", f"/workspaces/{WS}")
    admin("DELETE", "/signin")
    step("signed out", "must sign in", helper.call())
    link = net.read_json(net.secrets_dir(root) / "relay.json", {})
    net.write_json(net.secrets_dir(root) / "relay.json", {**link, "url": "http://127.0.0.1:1"}, True)
    step("the relay is away", "can't reach the relay right now", helper.call())
    net.write_json(net.secrets_dir(root) / "relay.json", {**link, "token": "wrong-key-123456"}, True)
    step("the relay does not know this key", "did not accept this workspace", helper.call())
    door.close()

    rows = mcpdoor.read_calls(root)
    print("the workspace's log:", [(r["tool"], r["result"], r["code"]) for r in rows])
    for r in rows:
        if r["call"] and r["result"] == "ok":
            print("CALL", r["call"])
    kept = [p for p in (root / ".orch").rglob("*") if p.is_file()]
    texts = "".join(p.read_text(errors="replace") for p in kept)
    step("no team sign-in anywhere in the workspace", False, "example-team" in texts)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="orch-walk-", ignore_cleanup_errors=True) as tmp:
        os.environ["ORCH_HOME"] = str(Path(tmp) / "home")
        os.environ["HOME"] = str(Path(tmp) / "person")
        (Path(tmp) / "person").mkdir()
        (Path(tmp) / "ws").mkdir()
        main(Path(tmp) / "ws")
    sys.exit(0)
