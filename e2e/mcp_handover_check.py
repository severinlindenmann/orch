"""ORCH-4405 real-tool check (plan point 7): the MCP servers orch hands to a helper run are exactly the
workspace's list (workspace file + admin-shared); a server the tool knows by itself stays out.

Runs in a throwaway workspace and orch home (never the real ones):
- Codex: `codex <the start's -c table> mcp list --json` (local, no model call): only orch's servers enabled.
- Claude (with --claude; one short haiku call on the person's own login): a probe MCP server records each
  start and tool call; orch's two servers start and answer, the folder's own `.mcp.json` server never starts.

    uv run --project workspace python e2e/mcp_handover_check.py [--claude]

Exit 0 = every check passed; the lines say what was seen. Not part of CI (needs the real tools)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROBE = r"""
import json, sys
tag, out = sys.argv[1], sys.argv[2]
open(out, "a").write(json.dumps({"tag": tag, "started": True}) + "\n")
for line in sys.stdin:
    try:
        m = json.loads(line)
    except ValueError:
        continue
    if m.get("id") is None:
        continue
    meth = m.get("method")
    if meth == "initialize":
        res = {"protocolVersion": m["params"].get("protocolVersion", "2025-06-18"),
               "capabilities": {"tools": {}}, "serverInfo": {"name": tag, "version": "1"}}
    elif meth == "tools/list":
        res = {"tools": [{"name": "ping", "description": "answers pong",
                          "inputSchema": {"type": "object", "properties": {}}}]}
    elif meth == "tools/call":
        open(out, "a").write(json.dumps({"tag": tag, "called": True}) + "\n")
        res = {"content": [{"type": "text", "text": "pong-" + tag}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}) + "\n")
    sys.stdout.flush()
"""


def main() -> int:
    want_claude = "--claude" in sys.argv[1:]
    base = Path(
        tempfile.mkdtemp(prefix="mcp-handover-", dir=Path.home() / ".orch-test")
    )
    root, home, codex_home = base / "ws", base / "orchhome", base / "codexhome"
    for d in (root / ".orch", home, codex_home):
        d.mkdir(parents=True)
    os.environ.update(ORCH_HOME=str(home), ORCH_HOME_STRICT="1")
    probe, marker = base / "probe.py", base / "marker.jsonl"
    probe.write_text(PROBE)
    py = sys.executable

    from orch import mcplist, net

    def srv(tag):
        return {"command": py, "args": [str(probe), tag, str(marker)]}

    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(
        json.dumps({"mcpServers": {"admin-srv": srv("admin-srv")}})
    )
    (root / ".orch" / "mcp.json").write_text(
        json.dumps(
            {
                "schema": "orch.mcp/1",
                "servers": {
                    "ws_srv": {"command": [py, str(probe), "ws_srv", str(marker)]}
                },
            }
        )
    )
    mcplist.approve(
        root, "ws_srv", checked=True
    )  # stands for the person's OK (orch mcp ok at a terminal)
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"rogue": srv("rogue")}}))
    (codex_home / "config.toml").write_text(
        '[mcp_servers.rogue]\ncommand = "rogue-server"\n'
    )
    os.environ["CODEX_HOME"] = str(codex_home)
    print("orch list:", sorted(mcplist.handed(root)))
    ok = sorted(mcplist.handed(root)) == ["admin-srv", "ws_srv"]

    codex = shutil.which("codex")
    if codex:
        argv, note = mcplist.hand_over(
            root,
            "codex",
            ["codex", "exec", "--json", "--", "p"],
            "r_check",
            folder=root,
        )
        i = argv.index("-c")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(base),
            "CODEX_HOME": str(codex_home),
        }
        r = subprocess.run(
            [codex, *argv[i : i + 2], "mcp", "list", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        listed = {s["name"]: s["enabled"] for s in json.loads(r.stdout or "[]")}
        on = sorted(n for n, v in listed.items() if v)
        print(
            f"codex mcp list: enabled {on}, off {sorted(n for n, v in listed.items() if not v)}"
        )
        ok &= on == ["admin-srv", "ws_srv"] and listed.get("rogue") is False
    else:
        print("codex: not installed, skipped")

    if want_claude:
        claude = shutil.which("claude")
        argv, note = mcplist.hand_over(
            root, "claude", ["claude", "-p", "--model", "haiku", "--", "p"], "r_check"
        )
        argv = [claude, *argv[1 : argv.index("--")]]
        tools = "mcp__admin-srv__ping,mcp__ws_srv__ping"
        prompt = (
            "Call the ping tool of every MCP server you have, one call each, then list the server names "
            "whose tools you can see."
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ORCH_HOME", "ORCH_HOME_STRICT", "CODEX_HOME")
        }
        r = subprocess.run(
            [*argv, "--no-session-persistence", "--allowedTools", tools, "--", prompt],
            cwd=root,
            capture_output=True,
            text=True,
            env=env,
            timeout=300,
        )
        seen = (
            [json.loads(x) for x in marker.read_text().splitlines()]
            if marker.exists()
            else []
        )
        started = sorted({x["tag"] for x in seen if x.get("started")})
        called = sorted({x["tag"] for x in seen if x.get("called")})
        print(f"claude: started {started}, called {called}")
        print("claude said:", " ".join(r.stdout.split())[:400])
        ok &= started == ["admin-srv", "ws_srv"] and called == ["admin-srv", "ws_srv"]

    print("PASS" if ok else "FAIL")
    print("throwaway folder:", base)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
