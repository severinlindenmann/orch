"""What `orch addon new --template <look>` starts from (ORCH-4744): one shared main.py, and per template only
how its page puts the blocks together. A template is a starting point: every block, layout and colour can be
mixed after.

The files are written as they are, with @NAME@, @TITLE@ and @SKILL@ filled in. Each one passes `orch addon check`
(once the manifest has its own words) and `orch addon try` as made: tests/test_addon_templates.py runs them all."""

# ruff: noqa: E501 - the lines of the written files stay as a helper reads them

from __future__ import annotations

import html

DEFAULT = "status-board"

_HEAD = '''"""orch @NAME@: an add-on made in this workspace (the light kind). Standard library only.

Every command takes --json: exit 0 = one JSON value on stdout; exit 2 = refused, {"error": "<plain words>"}.
`card` (the Home card) and `view` (its page) print an orch.addon-view/1 view; every block, layout and colour they may
use is in the skill orch-addon-maker. It runs in the workspace folder (also in $ORCH_ROOT). Made from skill: @SKILL@
"""

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("ORCH_ROOT") or ".")  # the workspace folder
SAMPLE = True  # the page says "Sample data" until this is False


class Refused(Exception):
    """Plain words for the person: the command exits 2 with {"error": ...}."""


def read() -> dict:
    """SAMPLE DATA. Replace it with the real reading (a program, a file in ROOT, a local address), then SAMPLE = False."""
    return {
        "things": [
            {"id": "printer", "title": "Office printer", "subtitle": "First floor", "icon": "printer",
             "state": {"label": "Ink low", "tone": "warn"}, "text": "Cyan is nearly empty. It still prints.",
             "meters": [{"label": "Black", "value": 62, "text": "62% left"},
                        {"label": "Cyan", "value": 9, "text": "9% left", "tone": "warn"}]},
            {"id": "shop", "title": "Shop computer", "subtitle": "Behind the till", "icon": "monitor",
             "state": {"label": "Ready", "tone": "good"}, "text": "Nothing to do.",
             "meters": [{"label": "Memory", "value": 6, "max": 32, "text": "6 of 32 GB"},
                        {"label": "Disk", "value": 410, "max": 1000, "text": "410 of 1000 GB"}]},
        ],
        "jobs": [
            {"name": "Price list", "on": "Office printer", "at": "14:02", "minutes": 2, "failed": False},
            {"name": "Nightly copy", "on": "Shop computer", "at": "03:00", "minutes": 18, "failed": True},
            {"name": "Flyer", "on": "Office printer", "at": "11:40", "minutes": 4, "failed": False},
        ],
    }


def status() -> dict:
    return read()


# ---- what the buttons of its page do: `orch @NAME@ act <verb> -- <id>`. "next" is the sentence the person reads.


def check(thing: dict) -> dict:
    return {"next": f"{thing['title']} was checked just now."}


def restart(thing: dict) -> dict:
    return {"next": f"Sample only: {thing['title']} was not restarted. Write restart() in main.py."}


ACTS = {"check": check, "restart": restart}


def act(verb: str, target: str) -> dict:
    thing = next((t for t in read()["things"] if t["id"] == target), None)
    if verb not in ACTS or thing is None:
        raise Refused("That is not here any more. Load the page again.")
    return ACTS[verb](thing)


def buttons(thing: dict) -> list:
    """`confirm` = orch asks first and says what will happen. `safe` = it changes nothing."""
    def do(verb):
        return {"op": "addon.act", "args": {"verb": verb, "target": thing["id"]}}

    return [
        {"label": "Check again", "action": do("check"), "safe": True},
        {"label": "Restart", "action": do("restart"),
         "confirm": {"title": f"Restart {thing['title']}?", "lines": ["It stops for about two minutes."]}},
    ]


# ---- pieces of the page


def things(d: dict) -> list:
    """What needs a look comes first."""
    return sorted(d["things"], key=lambda t: t["state"]["tone"] == "good")


def items(d: dict) -> list:
    return [{**t, "actions": buttons(t)} for t in things(d)]


def summary(d: dict) -> dict:
    todo = [t for t in things(d) if t["state"]["tone"] != "good"]
    if not todo:
        return {"type": "headline", "title": "Everything is fine", "tone": "good"}
    fine = len(d["things"]) - len(todo)
    return {"type": "headline", "title": f"{fine} of {len(d['things'])} {'is' if fine == 1 else 'are'} fine",
            "text": " · ".join(f"{t['title']}: {t['state']['label']}" for t in todo), "tone": "warn"}


def jobs(d: dict) -> list:
    """Failed ones first, then the newest."""
    return sorted(d["jobs"], key=lambda j: not j["failed"])


def result(j: dict) -> dict:
    return {"label": "Failed", "tone": "bad"} if j["failed"] else {"label": "Done", "tone": "good"}


def numbers(d: dict) -> list:
    failed = sum(j["failed"] for j in d["jobs"])
    return [
        {"type": "stat", "label": "Things", "value": len(d["things"]), "text": "looked at every two minutes"},
        {"type": "stat", "label": "Jobs", "value": len(d["jobs"]), "text": "since yesterday evening"},
        {"type": "stat", "label": "Failed", "value": failed, "tone": "bad" if failed else "good",
         "text": "to look at" if failed else "none"},
    ]


def _view(blocks: list, **look) -> dict:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if SAMPLE:
        look["notice"] = "Sample data. The real numbers are not connected yet."
    return {"schema": "orch.addon-view/1", "generated_at": now, **look, "blocks": blocks}


def card() -> dict:
    """The Home card: short, no buttons (orch shows five rows)."""
    d = read()
    return _view([{"type": "board", "items": [{k: v for k, v in t.items() if k in ("title", "state", "icon", "note")}
                                              for t in things(d)]}])


'''

_TAIL = """

# every command: its name and the function that answers it (a new command is one more line here)
COMMANDS = {"status": status, "card": card, "view": view}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orch @NAME@")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in COMMANDS:
        sub.add_parser(c).add_argument("--json", action="store_true")
    a = sub.add_parser("act", help="press a button of its page")
    a.add_argument("verb")
    a.add_argument("target")
    a.add_argument("--by", help="who pressed it")
    a.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        out = act(a.verb, a.target) if a.cmd == "act" else COMMANDS[a.cmd]()
    except Refused as e:
        print(json.dumps({"error": str(e)}) if a.json else str(e))
        return 2
    print(json.dumps(out) if a.json else json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""

# each: its view(); what it looks like is in the skill orch-addon-maker
_VIEWS: dict[str, str] = {
    "status-board": """def view() -> dict:
    d = read()
    last = [{"title": j["name"], "subtitle": f"{j['on']} · {j['at']}", "chips": [result(j)]} for j in jobs(d)[:5]]
    return _view([
        *numbers(d),
        {"type": "board", "look": "tiles", "column": 1, "items": items(d)},
        {"type": "list", "title": "Last jobs", "meta": "failed first", "column": 2, "items": last,
         "empty": {"title": "No jobs yet", "text": "Jobs show here once one ran."}},
    ], layout="side", accent="mint")
""",
    "device-list": """def view() -> dict:
    d = read()
    return _view([
        summary(d),
        {"type": "board", "title": "Things", "look": "rows", "items": items(d),
         "empty": {"title": "Nothing here yet", "text": "A thing shows here once it is switched on."}},
    ], accent="mint")
""",
    "meter-page": """def view() -> dict:
    d = read()
    names = [t["title"] for t in d["things"]]
    worked = [sum(j["minutes"] for j in d["jobs"] if j["on"] == n) for n in names]
    return _view([
        {"type": "board", "title": "Levels", "look": "dials", "items": items(d)},
        {"type": "chart", "title": "Minutes worked", "labels": [n[:16] for n in names],
         "series": [{"name": "Minutes", "values": worked}]},
    ], accent="blue")
""",
    "table": """def view() -> dict:
    d = read()
    rows = [{"cells": {"name": j["name"], "on": j["on"], "at": j["at"], "took": j["minutes"] * 60,
                       "result": result(j)["label"]}, "tones": {"result": result(j)["tone"]}} for j in jobs(d)]
    return _view([
        *numbers(d),
        {"type": "table", "title": "Jobs", "meta": "failed first", "rows": rows, "columns": [
            {"key": "name", "label": "Name", "type": "text"}, {"key": "on", "label": "Ran on", "type": "text"},
            {"key": "at", "label": "Started", "type": "text"}, {"key": "took", "label": "Took", "type": "duration"},
            {"key": "result", "label": "Result", "type": "text"}]},
    ], accent="violet")
""",
    "pick-and-look": """def view() -> dict:
    d = read()
    shown = []
    for t in things(d):
        mine = [j for j in jobs(d) if j["on"] == t["title"]][:4]
        facts = [{"label": j["name"], "value": f"{result(j)['label']} · {j['at']}", "tone": result(j)["tone"]}
                 for j in mine]
        shown.append({"id": t["id"], "title": t["title"], "state": t["state"],
                      "panel": {"text": t["text"], "meters": t["meters"], "look": "dials", "facts": facts,
                                "buttons": buttons(t)}})
    return _view([
        summary(d),
        {"type": "split", "title": "Things", "groups": [{"title": "Things", "items": shown}],
         "empty": {"title": "Nothing here yet"}},
    ], accent="mint")
""",
    "own-page": '''def view() -> dict:
    """page.html draws the page from `data`. The blocks stay needed: they are shown when the page does not open and
    on the phone, orch says above the page what they call wrong, and the page can only press their buttons."""
    d = read()
    return _view([summary(d), {"type": "board", "look": "bars", "items": items(d)}],
                 own_page="page.html", data={"things": things(d), "jobs": jobs(d)})
''',
}
_PLAIN = '''"""orch @NAME@: an add-on made in this workspace (the light kind). Standard library only.

Every command takes --json: exit 0 = one JSON value on stdout; exit 2 = refused, {"error": "<plain words>"}.
`card` (the Home card) and `view` (its page) print an orch.addon-view/1 view; every block they may use is in the skill
orch-addon-maker. It runs in the workspace folder (also in $ORCH_ROOT). Made from skill: @SKILL@
"""

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("ORCH_ROOT") or ".")  # the workspace folder


class Refused(Exception):
    """Plain words for the person: the command exits 2 with {"error": ...}."""


def status() -> dict:
    """Replace this with the real reading (a program, a file in ROOT, a local address)."""
    return {"state": "ready", "note": "Sample data: replace status() in main.py."}


def _view(blocks: list) -> dict:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": "orch.addon-view/1", "generated_at": now, "blocks": blocks}


def card() -> dict:
    s = status()
    return _view([{"type": "stat", "label": "State", "value": s["state"], "tone": "good"}])


def view() -> dict:
    s = status()
    return _view([
        {"type": "stat", "label": "State", "value": s["state"], "tone": "good"},
        {"type": "list", "title": "Notes", "items": [{"title": s["note"]}]},
    ])


# every command: its name and the function that answers it (a new command is one more line here)
COMMANDS = {"status": status, "card": card, "view": view}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="orch @NAME@")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in COMMANDS:
        sub.add_parser(c).add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        out = COMMANDS[a.cmd]()
    except Refused as e:
        print(json.dumps({"error": str(e)}) if a.json else str(e))
        return 2
    print(json.dumps(out) if a.json else json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

NAMES = (*_VIEWS, "plain")

_PAGE = """<!doctype html>
<!-- The page of @TITLE@. One file, at most 256 KB, everything inside it: nothing else can be loaded, no internet.
     orch.show(fn)          fn gets `data` of view() in main.py, now and each time it changes
     orch.act(verb, id)     presses a button that view() offers for that id; orch asks the person first
     var(--orch-text) ...   orch's colours: text, muted, surface, border, brand, good, warn, bad
     Opened by itself in a browser it draws SAMPLE, so you can look at it while you design. -->
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>@TITLE@</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; font: 14px/20px system-ui, sans-serif; }
  main { display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); }
  article { padding: 24px; border-radius: 20px; background: #ffe9d6; color: #1d1b3a; }
  article.warn, article.bad { background: #ffd166; }
  h2 { margin: 0; font-size: 28px; line-height: 32px; letter-spacing: -.02em; }
  p { margin: 8px 0 0; }
  .levels { display: flex; gap: 16px; margin: 24px 0; }
  .levels div { flex: 1; min-width: 0; text-align: center; font-weight: 600; }
  .tube { display: flex; align-items: flex-end; height: 96px; margin-bottom: 8px; border: 3px solid #1d1b3a; border-radius: 12px; overflow: hidden; }
  .tube i { flex: 1; background: #ff7a59; }
  button { min-height: 44px; margin: 0 8px 8px 0; padding: 0 20px; border: 0; border-radius: 22px; background: #1d1b3a; color: #fff; font: inherit; font-weight: 700; cursor: pointer; }
  button:focus-visible { outline: 3px solid #1d1b3a; outline-offset: 3px; }
</style></head><body><main id="page"></main>
<script>
  const SAMPLE = {things: [{id: 'printer', title: 'Office printer', state: {label: 'Ink low', tone: 'warn'}, text: 'Cyan is nearly empty.', meters: [{label: 'Cyan', value: 9, text: '9% left'}]}]};
  // Text always goes in as text (never innerHTML): the data may hold anything.
  const el = (tag, text, ...kids) => { const e = document.createElement(tag); if (text) e.textContent = text; e.append(...kids); return e; };
  function draw(data) {
    document.getElementById('page').replaceChildren(...data.things.map(t => {
      const levels = el('div', '', ...t.meters.map(m => {
        const fill = el('i'), tube = el('div', '', fill);
        tube.className = 'tube';
        fill.style.height = Math.max(0, Math.min(100, 100 * m.value / (m.max || 100))) + '%';
        return el('div', '', tube, el('span', m.label + ': ' + (m.text || m.value)));
      }));
      levels.className = 'levels';
      const press = (label, verb) => { const b = el('button', label); b.onclick = () => window.orch && orch.act(verb, t.id); return b; };
      const box = el('article', '', el('h2', t.title), el('p', t.state.label + '. ' + (t.text || '')), levels, press('Check again', 'check'), press('Restart', 'restart'));
      box.className = t.state.tone;
      return box;
    }));
  }
  if (window.orch) orch.show(draw); else draw(SAMPLE);
</script></body></html>
"""


def files(template: str, name: str, title: str, skill: str) -> dict[str, str]:
    """{path in the folder: text} of the template: main.py, and page.html for own-page."""
    if template == "plain":
        out = {"main.py": _PLAIN}
    else:
        out = {"main.py": _HEAD + "\n" + _VIEWS[template].strip("\n") + "\n" + _TAIL}
    out["main.py"] = out["main.py"].replace("\n\n\n\n", "\n\n\n")
    if template == "own-page":
        out["page.html"] = _PAGE.replace("@TITLE@", html.escape(title))
    for k, v in (("@NAME@", name), ("@TITLE@", title), ("@SKILL@", skill)):
        out = {rel: text.replace(k, v) for rel, text in out.items()}
    return out
