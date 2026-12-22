"""orch printer: the office printer's state, ink and last documents (fake printer for the e2e, ORCH-4321).

Reads fake-printer/printer.json in the workspace (the simulated print server writes it). Standard library only.
"""

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

COMMANDS = ("status", "jobs", "levels", "card", "view")
COLOURS = ("black", "cyan", "magenta", "yellow")


def _read() -> dict | None:
    p = Path(os.environ.get("ORCH_ROOT", ".")) / "fake-printer" / "printer.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def status() -> dict:
    d = _read()
    if d is None:
        return {"state": "unknown", "note": "The printer did not answer (no fake-printer/printer.json)."}
    return {"model": d.get("model", ""), "state": d.get("state", "unknown"), "waiting": d.get("waiting", 0)}


def levels() -> dict:
    ink = (_read() or {}).get("ink") or {}
    return {c: int(ink.get(c, 0)) for c in COLOURS}


def jobs(limit: int = 5) -> dict:
    return {"jobs": ((_read() or {}).get("jobs") or [])[:limit]}


def _when(at: str) -> str:
    try:
        t = dt.datetime.fromisoformat(at)
    except ValueError:
        return at
    return t.strftime("%H:%M") if t.date() == dt.date(2026, 12, 17) else t.strftime("%a %d %b")


def _view(blocks: list) -> dict:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": "orch.addon-view/1", "generated_at": now, "blocks": blocks}


def _blocks(n: int) -> list:
    s, ink = status(), levels()
    low = [c for c, v in ink.items() if v < 20]
    return [
        {"type": "stat", "label": s.get("model") or "Printer", "value": s["state"].capitalize(),
         "tone": "good" if s["state"] == "ready" else "warn"},
        {"type": "stat", "label": "Ink running low", "value": ", ".join(c.capitalize() for c in low) or "None",
         "tone": "warn" if low else "good"},
        {"type": "chart", "title": "Ink left (%)", "labels": [c.capitalize() for c in COLOURS],
         "series": [{"name": "Ink", "values": [ink[c] for c in COLOURS]}]},
        {"type": "list", "title": f"Last {n} printed",
         "items": [{"title": j["file"], "subtitle": f'{j["by"]} · {j["pages"]} page' + ("" if j["pages"] == 1 else "s"), "meta": [_when(j["at"])]}
                   for j in jobs(n)["jobs"]],
         "empty": {"title": "Nothing printed yet", "text": s.get("note") or "Printed documents show here."}},
    ]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orch printer")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in COMMANDS:
        sub.add_parser(c).add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    out = {"status": status, "jobs": jobs, "levels": levels,
           "card": lambda: _view(_blocks(5)), "view": lambda: _view(_blocks(10))}[a.cmd]()
    if a.json:
        print(json.dumps(out))
    elif a.cmd == "status":
        print(f'{out.get("model", "Printer")}: {out["state"]}' + (f' ({out["waiting"]} waiting)' if out.get("waiting") else ""))
    elif a.cmd == "levels":
        print("  ".join(f"{c}: {v}%" for c, v in out.items()))
    elif a.cmd == "jobs":
        print("\n".join(f'{j["file"]}  {j["by"]}  {_when(j["at"])}' for j in out["jobs"]) or "Nothing printed yet.")
    else:
        print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
