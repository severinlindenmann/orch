"""orch fleet check: does the whole installation of a fleet file work? Each check is pass or fail with one line.

On the server (root): relay and publish answer with the pinned release, the server checks (isolation, admin, users),
the firewall as fleet left it, and per workspace a message round trip, one file and one app on publish, the
dashboard, and (unless --no-agent) one tiny call with the workspace's own model key. Test items carry the run id
in their name and are always removed at the end.

From another machine (--server <ssh target>): the public side first (health over HTTPS, admin ports and SSH closed
to the world), then the server part over ssh; when everything passed, the firewall change is confirmed. A JSON
report is always written; with --ticket it is attached to that ticket and every check is recorded there.
"""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from . import checks, firewall, runstate
from .fleetfile import FleetFile, Refused

HAIKU = "claude-haiku-5-5"


def _line(check: str, ok: bool | None, line: str) -> dict:
    """ok None = not checked (said, never counted as passed)."""
    return {"check": check, "ok": ok, "line": line}


def run_id() -> str:
    return "fc" + time.strftime("%m%d%H%M", time.gmtime()) + secrets.token_hex(2)


# --- on the server --------------------------------------------------------------------------------------------------


def health(ff: FleetFile, sysm) -> list[dict]:
    out = []
    for role, port in checks.PUBLIC_PORTS.items():
        if role not in ff.server["roles"]:
            continue
        want = ff.data["releases"][role]["version"]
        status, text = sysm.get(f"http://127.0.0.1:{port}/health")
        ok = status == 200 and text.strip().startswith("ok") and want in text
        out.append(_line(f"{role} answers with {want}", ok, f"{status} {text.strip()[:60]}"))
    return out


def firewall_drift(ff: FleetFile, sysm, d: Path | None) -> dict:
    rec = (d or runstate.state_dir()) / "firewall.json"
    if not firewall.settings(ff)["enabled"]:
        return _line("firewall as set up", None, "firewall is off in the file")
    if not rec.exists():
        return _line("firewall as set up", False, "fleet never set up the firewall here")
    want = json.loads(rec.read_text())["rules"]
    ok = firewall.live_matches(sysm, want)
    return _line(
        "firewall as set up", ok, f"{len(want)} rules in place" if ok else "rules or defaults changed"
    )


def round_trip(ff: FleetFile, users: dict, rid: str) -> dict:
    """A message from the first relay workspace to another one of its group arrives."""
    ws = [w for w in ff.data.get("workspaces", []) if w.get("relay")]
    pair = next(((a, b) for a in ws for b in ws if a is not b and a.get("group") == b.get("group")), None)
    if pair is None:
        return _line("message round trip", None, "needs two relay workspaces in one group")
    a, b = pair
    sent = users[a["name"]].orch_json(
        a["folder"], "relay", "send", b["name"], f"fleet check {rid}: please ignore"
    )
    if not sent.get("sent") or not sent.get("id"):
        return _line(
            "message round trip", False, f"{a['name']} could not send: {sent.get('problem') or sent}"
        )
    for _ in range(10):
        got = users[b["name"]].orch_json(b["folder"], "relay", "inbox", "--since", "0")
        if any(i.get("id") == sent["id"] for i in got.get("items", [])):
            return _line("message round trip", True, f"{a['name']} -> {b['name']} arrived")
        users[b["name"]].sysm.sleep(3)
    return _line("message round trip", False, f"{a['name']} -> {b['name']}: not arrived in 30 s")


def publish_items(w: dict, me, sysm, rid: str, cleanup: list) -> list[dict]:
    out = []
    p = w.get("publish") or {}
    tmp = f"/home/{w['user']}/{rid}"
    me.run(["mkdir", "-p", tmp])
    cleanup.append(lambda: me.run(["rm", "-rf", tmp], check=False))
    if p.get("files"):
        me.run(["tee", f"{tmp}/check.txt"], stdin=f"fleet check {rid}\n")
        f = me.orch_json(w["folder"], "publish", "file", f"{tmp}/check.txt", "--days", "1", "--note", rid)
        if f.get("id"):
            cleanup.append(
                lambda fid=f["id"]: me.orch_cmd(w["folder"], "publish", "delete", fid, check=False)
            )
            status, _ = sysm.get(f["url"].rstrip("/") + "/meta")
            out.append(_line(f"{w['name']}: file share", status == 200, f"link answers {status}"))
        else:
            out.append(_line(f"{w['name']}: file share", False, str(f.get("error") or f)[:200]))
    if p.get("apps"):
        app = f"{tmp}/{rid}"
        me.orch_json(w["folder"], "publish", "new", "static", app)
        a = me.orch_json(w["folder"], "publish", "app", app, "--days", "1", "--no-auth")
        if a.get("name"):
            cleanup.append(lambda n=a["name"]: me.orch_cmd(w["folder"], "publish", "delete", n, check=False))
            status, _ = sysm.get(a.get("link") or a.get("url", ""))
            out.append(_line(f"{w['name']}: app", status == 200, f"{a.get('status')}, answers {status}"))
        else:
            out.append(_line(f"{w['name']}: app", False, str(a.get("error") or a)[:200]))
    return out


def dashboard(w: dict, sysm, private_ip: str | None) -> dict | None:
    port = (w.get("dashboard") or {}).get("port")
    if not port:
        return None
    status, _ = sysm.get(f"http://{private_ip}:{port}/")
    return _line(
        f"{w['name']}: dashboard opens", status is not None and status < 500, f"{private_ip}:{port} {status}"
    )


def agent(w: dict, store, sysm) -> dict | None:
    """One tiny message with the workspace's own key (a few hundredths of a cent): the model source works."""
    m = w.get("model") or {}
    if m.get("source") != "api":
        return None
    key = store.get(m["item"])
    if not key:
        return _line(f"{w['name']}: helper model answers", False, f"the store has no {m['item']}")
    status, _ = sysm.post_json("https://api.anthropic.com/v1/messages",
                               {"x-api-key": key, "anthropic-version": "2023-06-01"},
                               {"model": HAIKU, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]})  # fmt: skip
    return _line(f"{w['name']}: helper model answers", status == 200, f"model API {status}")


def inside(ff: FleetFile, sysm, store, as_user, private_ip: str | None, rid: str, with_agent: bool = True,
           d: Path | None = None) -> list[dict]:  # fmt: skip
    """Every check that runs on the server; test items are removed whatever happens."""
    out = health(ff, sysm)
    out += checks.run(ff, sysm, private_ip, list(checks.KINDS), d)
    out.append(firewall_drift(ff, sysm, d))
    ws = ff.data.get("workspaces", [])
    users = {w["name"]: as_user(w) for w in ws}
    cleanup: list = []
    try:
        out.append(round_trip(ff, users, rid))
        for w in ws:
            try:
                out += publish_items(w, users[w["name"]], sysm, rid, cleanup)
            except Refused as e:
                out.append(_line(f"{w['name']}: publish", False, str(e)))
            x = dashboard(w, sysm, private_ip)
            if x:
                out.append(x)
            x = (
                agent(w, store, sysm)
                if with_agent
                else _line(f"{w['name']}: helper model answers", None, "skipped")
            )
            if x:
                out.append(x)
    finally:
        left = 0
        for undo in reversed(cleanup):
            try:
                r = undo()
                left += bool(getattr(r, "returncode", 0))
            except Exception:  # noqa: BLE001 - every item gets its try
                left += 1
        out.append(
            _line("test items removed", left == 0, "all" if not left else f"{left} could not be removed")
        )
    return out


# --- from another machine ------------------------------------------------------------------------------------------


def outside(ff: FleetFile, sysm, public_ip: str) -> list[dict]:
    out = []
    for role in ("relay", "publish"):
        if role not in ff.server["roles"]:
            continue
        host = ff.server[role]["host"]
        status, _ = sysm.get(f"https://{host}/health")
        out.append(_line(f"{role} public over HTTPS", status == 200, f"https://{host}/health {status}"))
        status, _ = sysm.get(f"https://{host}/admin/api/workspaces")
        out.append(_line(f"{role} admin not public", status != 200, f"/admin/api answers {status}"))
    closed = [p for r in ("relay", "publish") if r in ff.server["roles"] for p in firewall.ADMIN_PORTS[r]]
    if not firewall.settings(ff)["keep_public_ssh"]:
        closed.append(22)
    open_ = [p for p in closed if sysm.tcp_open(public_ip, p)]
    out.append(_line("closed to the world", not open_,
                     f"ports {', '.join(map(str, closed))} closed on {public_ip}" if not open_
                     else f"open on {public_ip}: {', '.join(map(str, open_))}"))  # fmt: skip
    return out


def summary(lines: list[dict]) -> dict:
    failed = [x for x in lines if x["ok"] is False]
    return {"ok": not failed, "passed": sum(1 for x in lines if x["ok"]), "failed": len(failed),
            "not_checked": sum(1 for x in lines if x["ok"] is None), "checks": lines}  # fmt: skip
