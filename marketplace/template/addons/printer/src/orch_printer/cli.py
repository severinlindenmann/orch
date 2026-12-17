"""orch printer: status, jobs, view. Reads the printer with `lpstat` (CUPS); without it, says so in plain words.

CLI contract (contracts/addon-manifest.md): every command takes --json; exit 0 = one JSON value on stdout,
exit 2 = refused with {"error": "<plain words>"}.
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys


def _lpstat(*args: str) -> str | None:
    if not shutil.which("lpstat"):
        return None
    try:
        out = subprocess.run(["lpstat", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else ""


def status() -> dict:
    text = _lpstat("-p")
    if text is None:
        return {"printers": [], "note": "No printing system on this computer (lpstat not found)."}
    printers = []
    for line in text.splitlines():
        if line.startswith("printer "):
            parts = line.split()
            state = "stopped" if "disabled" in line else "printing" if "now printing" in line else "ready"
            printers.append({"name": parts[1], "state": state})
    return {"printers": printers}


def jobs(limit: int = 5) -> dict:
    text = _lpstat("-W", "completed", "-o")
    if text is None:
        return {"jobs": [], "note": "No printing system on this computer (lpstat not found)."}
    rows = [line.split(None, 3) for line in text.splitlines() if line.strip()]
    return {"jobs": [{"id": r[0], "by": r[1] if len(r) > 1 else "", "when": r[3] if len(r) > 3 else ""}
                     for r in rows[-limit:][::-1]]}


def view() -> dict:
    """The dashboard page as blocks (orch.addon-view/1): plain text only, no HTML."""
    s, j = status(), jobs()
    ready = sum(1 for p in s["printers"] if p["state"] == "ready")
    blocks = [
        {"type": "stat", "label": "Printers ready", "value": ready, "tone": "good" if ready else "neutral"},
        {"type": "stat", "label": "Printers known", "value": len(s["printers"])},
        {"type": "list", "title": "Last printed", "items": [
            {"title": r["id"], **({"subtitle": f'{r["by"]} {r["when"]}'.strip()} if r["by"] else {})}
            for r in j["jobs"]],
         "empty": {"title": "Nothing printed yet", "text": s.get("note") or "Printed documents show here."}},
    ]
    return {"schema": "orch.addon-view/1",
            "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "blocks": blocks}


def _view(blocks: list) -> dict:
    return {"schema": "orch.addon-view/1",
            "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "blocks": blocks}


def card() -> dict:
    """The Home card ([[home_card]]): one number and the last three documents."""
    s, j = status(), jobs(3)
    ready = sum(1 for p in s["printers"] if p["state"] == "ready")
    return _view([
        {"type": "stat", "label": "Printers ready", "value": ready, "tone": "good" if ready else "neutral"},
        {"type": "list", "title": "Last printed", "items": [{"title": r["id"]} for r in j["jobs"]],
         "empty": {"title": "Nothing printed yet", "text": s.get("note") or "Printed documents show here."}},
    ])


def panel(ticket: str) -> dict:
    """The ticket panel ([[ticket_panel]]): the printers a helper on this ticket can use."""
    s = status()
    return _view([
        {"type": "chips", "title": "Printers", "items": [
            {"label": f'{p["name"]}: {p["state"]}'[:40], "tone": "good" if p["state"] == "ready" else "warn"}
            for p in s["printers"]] or [{"label": (s.get("note") or "No printers")[:40], "tone": "neutral"}]},
    ])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="orch printer")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("status", "jobs", "view", "card", "panel"):
        sp = sub.add_parser(name)
        if name == "panel":
            sp.add_argument("ticket")
        sp.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    out = panel(a.ticket) if a.cmd == "panel" else {"status": status, "jobs": jobs, "view": view, "card": card}[a.cmd]()
    if a.json:
        print(json.dumps(out))
    elif a.cmd == "status":
        print("\n".join(f'{x["name"]}: {x["state"]}' for x in out["printers"]) or out.get("note", "No printers."))
    elif a.cmd == "jobs":
        print("\n".join(f'{x["id"]}  {x["by"]}  {x["when"]}' for x in out["jobs"]) or out.get("note", "Nothing printed yet."))
    else:
        print(json.dumps(out, indent=1))
    return 0
