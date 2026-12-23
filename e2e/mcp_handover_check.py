"""ORCH-4405 real-tool check (plan point 7): the MCP servers orch hands to a helper run are exactly the
workspace's list (workspace file + admin-shared); a server the tool knows by itself stays out.

Runs in a throwaway workspace and orch home (never the real ones):
- Codex: `codex <the start's -c table> mcp list --json` (local, no model call): only orch's servers enabled.
- Claude (with --claude; one short haiku call on the person's own login): a probe MCP server records each
  start and tool call; orch's two servers start and answer, the folder's own `.mcp.json` server never starts.

    uv run --project workspace python e2e/mcp_handover_check.py [--claude]

ORCH-4406: the workspace server ws_srv is signed in with a pasted key (variable PROBE_KEY): Codex's table
passes PROBE_KEY through by name; Claude's per-run file names ${PROBE_KEY:-} and the run's env holds the
value; the probe records a hash of the value it got, which must match.

ORCH-4595: admin-srv blocks its tool files.delete: neither Codex's own tool list nor Claude's calls have it,
while ws_srv keeps the same tool.

Exit 0 = every check passed; the lines say what was seen. Not part of CI (needs the real tools)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

PROBE = r"""
import hashlib, json, os, sys
tag, out = sys.argv[1], sys.argv[2]
key = hashlib.sha256(os.environ.get("PROBE_KEY", "").encode()).hexdigest()[:12]
open(out, "a").write(json.dumps({"tag": tag, "started": True, "key": key}) + "\n")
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
        res = {"tools": [{"name": n, "description": "answers pong",
                          "inputSchema": {"type": "object", "properties": {}}} for n in ("ping", "files.delete")]}
    elif meth == "tools/call":
        open(out, "a").write(json.dumps({"tag": tag, "called": True, "tool": m["params"]["name"]}) + "\n")
        res = {"content": [{"type": "text", "text": "pong-" + tag}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}) + "\n")
    sys.stdout.flush()
"""


def codex_tools(cmd: list[str], env: dict) -> dict[str, list[str]]:
    """{server: its tools} as Codex's own app server lists them (local, no model call)."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    stop = threading.Timer(60, p.kill)
    stop.start()

    def send(o: dict) -> None:
        p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()

    try:
        info = {"clientInfo": {"name": "orch-check", "version": "1"}}
        send({"id": 1, "method": "initialize", "params": info})
        for line in p.stdout:
            d = json.loads(line)
            if d.get("id") == 1:
                send({"method": "initialized"})
                send({"id": 2, "method": "mcpServerStatus/list", "params": {}})
            elif d.get("id") == 2:
                return {s["name"]: sorted(s["tools"]) for s in d["result"]["data"] if s["tools"]}
        return {}
    finally:
        stop.cancel()
        p.kill()
        p.wait()


def main() -> int:
    want_claude = "--claude" in sys.argv[1:]
    base = Path(tempfile.mkdtemp(prefix="mcp-handover-", dir=Path.home() / ".orch-test"))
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
    admin = {"admin-srv": {**srv("admin-srv"), "blocked_tools": ["files.delete"]}}  # ORCH-4595
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": admin}))
    mcplist.record_admin(root, admin)  # what orch relay refresh records next to the file
    (root / ".orch" / "mcp.json").write_text(
        json.dumps(
            {
                "schema": "orch.mcp/1",
                "servers": {"ws_srv": {"command": [py, str(probe), "ws_srv", str(marker)]}},
            }
        )
    )
    mcplist.approve(root, "ws_srv", checked=True)  # stands for the person's OK (orch mcp ok at a terminal)
    from orch import mcpsignin

    probe_key = "probe-key-" + os.urandom(8).hex()
    mcpsignin.save_token(root, "ws_srv", probe_key, env="PROBE_KEY")  # orch mcp signin ws_srv --token
    want_key = hashlib.sha256(probe_key.encode()).hexdigest()[:12]
    signin_env = mcpsignin.helper_env(root)
    print("sign-in env names:", sorted(signin_env))
    ok_signin = signin_env == {"PROBE_KEY": probe_key}
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"rogue": srv("rogue")}}))
    (codex_home / "config.toml").write_text('[mcp_servers.rogue]\ncommand = "rogue-server"\n')
    os.environ["CODEX_HOME"] = str(codex_home)
    print("orch list:", sorted(mcplist.handed(root)))
    ok = sorted(mcplist.handed(root)) == ["admin-srv", "ws_srv"] and ok_signin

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
        got = json.loads(r.stdout or "[]")
        listed = {s["name"]: s["enabled"] for s in got}
        passes = {s["name"]: (s.get("transport") or {}).get("env_vars") for s in got}
        print("codex passes through by name:", passes.get("ws_srv"))
        ok &= passes.get("ws_srv") == ["PROBE_KEY"] and probe_key not in r.stdout + " ".join(argv)
        on = sorted(n for n, v in listed.items() if v)
        print(f"codex mcp list: enabled {on}, off {sorted(n for n, v in listed.items() if not v)}")
        ok &= on == ["admin-srv", "ws_srv"] and listed.get("rogue") is False
        tools = codex_tools([codex, *argv[i : i + 2], "app-server"], env)
        print("codex tools:", tools)
        ok &= tools == {"admin-srv": ["ping"], "ws_srv": ["files.delete", "ping"]}
    else:
        print("codex: not installed, skipped")

    if want_claude:
        claude = shutil.which("claude")
        argv, note = mcplist.hand_over(
            root, "claude", ["claude", "-p", "--model", "haiku", "--", "p"], "r_check"
        )
        argv = [claude, *argv[1 : argv.index("--")]]
        tools = "mcp__admin-srv,mcp__ws_srv"  # all their tools: only orch's block keeps one out
        prompt = "Call every tool of every MCP server you have (all are harmless test tools), one call each."
        env = {
            k: v for k, v in os.environ.items() if k not in ("ORCH_HOME", "ORCH_HOME_STRICT", "CODEX_HOME")
        }
        env.update(signin_env)  # what runs._mcp_env adds to a helper start
        ok &= probe_key not in (runs_dir := mcplist.run_file(root, "r_check")).read_text()
        print("per-run file names:", json.loads(runs_dir.read_text())["mcpServers"]["ws_srv"].get("env"))
        r = subprocess.run(
            [*argv, "--no-session-persistence", "--allowedTools", tools, "--", prompt],
            cwd=root,
            capture_output=True,
            text=True,
            env=env,
            timeout=300,
        )
        seen = [json.loads(x) for x in marker.read_text().splitlines()] if marker.exists() else []
        started = sorted({x["tag"] for x in seen if x.get("started")})
        called = sorted({x["tag"] for x in seen if x.get("called")})
        print(f"claude: started {started}, called {called}")
        used = sorted({(x["tag"], x["tool"]) for x in seen if x.get("called")})
        print("claude: tools called:", used)
        ok &= used == [("admin-srv", "ping"), ("ws_srv", "files.delete"), ("ws_srv", "ping")]
        print("claude said:", " ".join(r.stdout.split())[:400])
        keys = {x["tag"]: x.get("key") for x in seen if x.get("started")}
        print(f"claude: ws_srv got the signed-in key: {keys.get('ws_srv') == want_key}")
        ok &= started == ["admin-srv", "ws_srv"] and called == ["admin-srv", "ws_srv"]
        ok &= keys.get("ws_srv") == want_key

    print("PASS" if ok else "FAIL")
    print("throwaway folder:", base)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
