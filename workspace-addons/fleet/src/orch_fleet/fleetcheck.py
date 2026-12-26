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
import re
import secrets
import time
import urllib.parse
from pathlib import Path

from . import checks, firewall, runstate
from .fleetfile import FleetFile, Refused

MODELS_URL = "https://api.anthropic.com/v1/models?limit=1"  # lists models: proves the key, costs nothing


def _line(check: str, ok: bool | None, line: str) -> dict:
    """ok None = not checked (said, never counted as passed)."""
    return {"check": check, "ok": ok, "line": line}


RUN_RE = re.compile(r"fc[0-9]{8}[0-9a-f]{4}")
MSG_RE = re.compile(r"m_[a-z0-9]{16}")  # a relay message id, as orch writes it (its outbox file name)


def run_id() -> str:
    return "fc" + time.strftime("%m%d%H%M", time.gmtime()) + secrets.token_hex(2)


def check_run_id(rid: str) -> str:
    """The run id names folders that are removed again: only the form run_id makes."""
    if not RUN_RE.fullmatch(rid):
        raise Refused(f"'{rid}' is not a run id of fleet check.")
    return rid


# --- on the server --------------------------------------------------------------------------------------------------


def program(role: str, sysm) -> tuple[str | None, str | None]:
    """(version, build id) the installed program says: `orch-relay 0.3.0 (ad28f56b)`; (None, None) when it does not
    answer. A local build says "dev" as its build id and answers /health with a plain "ok"."""
    r = sysm.run([f"/opt/orch/bin/orch-{role}", "--version"], check=False)
    m = (
        re.fullmatch(rf"orch-{role} (\S+) \(([A-Za-z0-9._-]+)\)", r.stdout.strip())
        if r.returncode == 0
        else None
    )
    return (m.group(1), m.group(2)) if m else (None, None)


def health(ff: FleetFile, sysm) -> list[dict]:
    out = []
    for role, port in checks.PUBLIC_PORTS.items():
        if role not in ff.server["roles"]:
            continue
        want = ff.data["releases"][role]["version"]
        # /health says "ok <build id>", never the version: the version comes from the program, and the running
        # server must answer the program's build id (a program replaced but never restarted runs the old code)
        status, text = sysm.get(f"http://127.0.0.1:{port}/health")
        words = text.split() if status == 200 else []
        have, build = program(role, sysm)
        running = words[1] if len(words) > 1 else None
        ok = words[:1] == ["ok"] and have == want and running == (None if build == "dev" else build)
        said = f"health {status} {text.strip()[:40]}; program says {have or 'nothing'} ({build or '-'})"
        out.append(_line(f"{role} answers with {want}", ok, said))
    return out


def firewall_drift(ff: FleetFile, sysm, d: Path | None) -> dict:
    rec = (d or runstate.state_dir()) / "firewall.json"
    if not firewall.settings(ff)["enabled"]:
        return _line("firewall as set up", None, "firewall is off in the file")
    if not rec.exists():
        return _line("firewall as set up", False, "fleet never set up the firewall here")
    want = json.loads(rec.read_text())["rules"]
    ok = firewall.live_matches(sysm, want)
    back = rec.parent / "firewall-rolled-back"  # the rollback timer writes when it put the old firewall back
    if not ok and back.exists():
        at = back.read_text().strip()[:20]
        return _line("firewall as set up", False, f"the firewall before fleet came back at {at}: its change was "
                     "never confirmed. Run orch fleet server setup again, then this check")  # fmt: skip
    return _line("firewall as set up", ok, f"{len(want)} rules in place" if ok else _drift(sysm, want))


def _drift(sysm, want: list[list[str]]) -> str:
    """What differs from the firewall fleet left, in one line."""
    verbose = sysm.run(["ufw", "status", "verbose"], check=False).stdout
    if not verbose.startswith("Status: active"):
        return "ufw is off"
    if not firewall.defaults_ok(verbose, fwd := firewall.forward_policy(sysm)):
        now = next((x.strip() for x in verbose.splitlines() if x.startswith("Default:")), "none")
        extra = f" (DEFAULT_FORWARD_POLICY={fwd or 'unset'})" if "disabled (routed)" in now else ""
        return f"default policies changed: {now}{extra}"
    have = firewall.live_ours(sysm, want)
    missing = [r for r in want if r not in have]
    if missing:
        return (
            f"{len(missing)} of {len(want)} rules missing: "
            + "; ".join(" ".join(r) for r in missing[:3])[:200]
        )
    return "rules moved out of their order or doubled"


def round_trip(ff: FleetFile, users: dict, rid: str, cleanup: list) -> dict:
    """A message from the first relay workspace to another one of its group arrives."""
    ws = [w for w in ff.data.get("workspaces", []) if w.get("relay")]
    pair = next(((a, b) for a in ws for b in ws if a is not b and a.get("group") == b.get("group")), None)
    if pair is None:
        return _line("message round trip", None, "needs two relay workspaces in one group")
    a, b = pair
    me = users[a["name"]]
    sent = me.orch_json(a["folder"], "relay", "send", b["name"], f"fleet check {rid}: please ignore")
    mid = sent.get("id")
    # the id goes into a file name and into a command run as the other workspace's user: only the form orch
    # gives its messages (orch's own outbox reads only this form too), so it can never pass as an option or a path
    if not (isinstance(mid, str) and MSG_RE.fullmatch(mid)):
        return _line("message round trip", False, f"{a['name']} could not send: {_said(sent)}")
    if not sent.get("sent"):
        # not taken by the relay: it waits in the sender's outbox and would go out once the relay is back
        box = f"{a['folder']}/.orch/outbox/{mid}.json"
        cleanup.append((f"{a['name']}: unsent message", lambda: me.run(["rm", "-f", box], check=False)))
        for _ in range(6):  # a short blip (seen right after apply): the outbox is tried again for 30 s
            me.sysm.sleep(5)
            r = me.orch_json(a["folder"], "relay", "outbox", "--resend")
            if mid in (r.get("sent") or []):
                sent = {**sent, "sent": True}
                break
            sent = {**sent, "problem": r.get("problem") or sent.get("problem")}
    if not sent.get("sent"):
        # the relay may have kept it although its answer never came: marked done in case it arrived (best effort:
        # a relay that is away cannot take it, so a failed "done" here is no test item left behind)
        recv = users[b["name"]]
        cleanup.append(
            (
                f"{b['name']}: message",
                lambda: [recv.orch_cmd(b["folder"], "relay", "done", mid, check=False), None][1],
            )
        )
        return _line("message round trip", False, f"{a['name']} could not send in 30 s: {_said(sent)}")
    # the receiver marks it done, whether it arrived in time or later
    cleanup.append(
        (
            f"{b['name']}: message",
            lambda: users[b["name"]].orch_cmd(b["folder"], "relay", "done", mid, check=False),
        )
    )
    for _ in range(10):
        got = users[b["name"]].orch_json(b["folder"], "relay", "inbox", "--since", "0")
        if any(i.get("id") == sent["id"] for i in got.get("items", [])):
            return _line("message round trip", True, f"{a['name']} -> {b['name']} arrived")
        users[b["name"]].sysm.sleep(3)
    return _line("message round trip", False, f"{a['name']} -> {b['name']}: not arrived in 30 s")


def _said(res: dict) -> str:
    """Why a message was not sent, in words (never the whole message)."""
    return str(res.get("problem") or res.get("error") or "the relay did not take it")[:200]


def _open(sysm, url: str, host: str, follow: bool = False) -> int | None:
    """The status of a link a workspace user's program printed: only https on the publish host is ever opened."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.netloc != host:
        return None
    return sysm.get(url, follow=follow)[0]


def publish_items(w: dict, me, sysm, host: str, rid: str, cleanup: list, out: list) -> None:
    """Appends to out as each result comes, so a failure halfway keeps what was found."""
    p = w.get("publish") or {}
    tmp = f"/home/{w['user']}/{rid}"
    me.run(["mkdir", "-p", tmp])
    cleanup.append((f"{w['name']}: folder", lambda: me.run(["rm", "-rf", tmp], check=False)))
    if p.get("files"):
        me.run(["tee", f"{tmp}/check.txt"], stdin=f"fleet check {rid}\n")
        f = me.orch_json(w["folder"], "publish", "file", f"{tmp}/check.txt", "--days", "1")
        if f.get("id"):
            cleanup.append((f"{w['name']}: file share",
                            lambda fid=f["id"]: me.orch_cmd(w["folder"], "publish", "delete", fid, check=False)))  # fmt: skip
            status = _open(sysm, f["url"].rstrip("/") + "/meta", host)
            out.append(_line(f"{w['name']}: file share", status == 200, f"link answers {status}"))
        else:
            out.append(_line(f"{w['name']}: file share", False, str(f.get("error") or f)[:200]))
    if p.get("apps"):
        app = f"{tmp}/{rid}"
        me.orch_json(w["folder"], "publish", "new", "static", app)
        a = me.orch_json(w["folder"], "publish", "app", app, "--days", "1")  # opened by its link with key
        if a.get("name"):
            cleanup.append((f"{w['name']}: app",
                            lambda n=a["name"]: me.orch_cmd(w["folder"], "publish", "delete", n, check=False)))  # fmt: skip
            # the link moves (302) to the app's own address on the same server: follow it there
            status = _open(sysm, a.get("link") or a.get("url", ""), host, follow=True)
            out.append(_line(f"{w['name']}: app", status == 200, f"{a.get('status')}, answers {status}"))
        else:
            out.append(_line(f"{w['name']}: app", False, str(a.get("error") or a)[:200]))


def dashboard(w: dict, sysm, private_ip: str | None) -> dict | None:
    port = (w.get("dashboard") or {}).get("port")
    if not port:
        return None
    status, _ = sysm.get(f"http://{private_ip}:{port}/")
    for _ in range(3):  # a dashboard still starting (seen right after apply) gets 15 s
        if status is not None:
            break
        sysm.sleep(5)
        status, _ = sysm.get(f"http://{private_ip}:{port}/")
    return _line(
        f"{w['name']}: dashboard opens", status is not None and status < 500, f"{private_ip}:{port} {status}"
    )


def agent(w: dict, store, sysm) -> dict | None:
    """The workspace's own key lists the models (no tokens spent): the model source works."""
    m = w.get("model") or {}
    if m.get("source") != "api":
        return None
    key = (store.get(m["item"]) or "").strip()
    if not key:
        return _line(f"{w['name']}: helper model answers", False, f"the store has no {m['item']}")
    status, _ = sysm.get_json(MODELS_URL, {"x-api-key": key, "anthropic-version": "2023-06-01"})
    return _line(f"{w['name']}: helper model answers", status == 200, f"model API {status}")


def _guarded(out: list, name: str, fn, *args) -> None:
    """One check that breaks is one failed line; the rest still run and the test items still go."""
    try:
        x = fn(*args)
    except Exception as e:  # noqa: BLE001 - any failure of one check is that check's result
        x = _line(name, False, f"{type(e).__name__}: {str(e)[:200]}")
    if isinstance(x, dict):
        out.append(x)
    elif isinstance(x, list):
        out += x


def _why(r) -> str:
    """The first line a failed removal said (its error, never more than one line)."""
    for text in (getattr(r, "stderr", "") or "", getattr(r, "stdout", "") or ""):
        try:
            err = json.loads(text).get("error")
        except (ValueError, AttributeError):
            err = None
        line = str(err or next((x for x in text.splitlines() if x.strip()), "")).strip()
        if line:
            return line[:120]
    return f"exit {getattr(r, 'returncode', '?')}"


def remove_items(cleanup: list) -> list[str]:
    """Removes the test items, newest first; every item gets its try, and one more when that fails (a delete that
    ran out of time may have ended on the server: then the item is gone). Returns what stayed, with why."""
    left = []
    for label, undo in reversed(cleanup):
        try:
            r = undo()
            if not getattr(r, "returncode", 0):
                continue
            first = _why(r)
            r = undo()
            gone = "No such" in _why(r) and "No such" not in first
            if getattr(r, "returncode", 0) and not gone:
                left.append(f"{label} ({_why(r)})")
        except Exception as e:  # noqa: BLE001 - every item gets its try
            left.append(f"{label} ({type(e).__name__}: {str(e)[:100]})")
    return left


def inside(ff: FleetFile, sysm, store, as_user, private_ip: str | None, rid: str, with_agent: bool = True,
           d: Path | None = None) -> list[dict]:  # fmt: skip
    """Every check that runs on the server; test items are removed whatever happens."""
    check_run_id(rid)
    out: list = []
    _guarded(out, "relay and publish answer", health, ff, sysm)
    _guarded(out, "server checks", checks.run, ff, sysm, private_ip, list(checks.KINDS), d)
    _guarded(out, "firewall as set up", firewall_drift, ff, sysm, d)
    ws = ff.data.get("workspaces", [])
    users = {w["name"]: as_user(w) for w in ws}
    cleanup: list = []
    try:
        _guarded(out, "message round trip", round_trip, ff, users, rid, cleanup)
        for w in ws:
            _guarded(
                out,
                f"{w['name']}: publish",
                publish_items,
                w,
                users[w["name"]],
                sysm,
                (ff.server.get("publish") or {}).get("host", ""),
                rid,
                cleanup,
                out,
            )
            _guarded(out, f"{w['name']}: dashboard opens", dashboard, w, sysm, private_ip)
            if with_agent:
                _guarded(out, f"{w['name']}: helper model answers", agent, w, store, sysm)
            elif (w.get("model") or {}).get("source") == "api":
                out.append(_line(f"{w['name']}: helper model answers", None, "skipped"))
    finally:
        left = remove_items(cleanup)
        out.append(_line("test items removed", not left, "all" if not left else
                         f"{len(left)} could not be removed: " + "; ".join(left)[:300]))  # fmt: skip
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


def may_confirm(lines: list[dict]) -> bool:
    """Keep the new firewall only when nothing failed and the server part and its firewall check really ran."""
    by = {x["check"]: x["ok"] for x in lines}
    return all(x["ok"] is not False for x in lines) and by.get("firewall as set up") is True \
        and by.get("test items removed") is True  # fmt: skip


def summary(lines: list[dict]) -> dict:
    failed = [x for x in lines if x["ok"] is False]
    return {"ok": not failed, "passed": sum(1 for x in lines if x["ok"]), "failed": len(failed),
            "not_checked": sum(1 for x in lines if x["ok"] is None), "checks": lines}  # fmt: skip
