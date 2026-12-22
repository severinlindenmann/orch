"""Marketplace C journeys (ORCH-4321, part C of ORCH-3575): a workspace makes its own add-on, on a fresh install of
this checkout (main.py installs orch into a new home). The workspace has a fake printer (fake-printer/printer.json,
written by a simulated print server) and a `printing` skill; the add-on is the one a helper writes with the
orch-addon-maker skill (e2e/fixtures/own-printer, the shape a helper's real run produced).

* C-MKT1 (CLI): `orch addon new printer --from-skill printing`, the helper fills it in, `orch addon check` and
  `orch addon try` every command; a helper is refused to turn it on; the person sees the card (nothing on without
  the yes), turns it on, and `orch printer status|levels|jobs` answer from the copy. A teammate's commit changes it:
  it is off, the new card names who changed it, the diff and the new permission; a new yes turns it on again.
* C-MKT2 (dashboard): Settings > Add-ons shows "<Name> is ready to turn on" and the Made here row; Look at it opens
  the card, Turn on (one click) turns it on; its Home card shows the state, the ink and the last documents; its page
  opens; a teammate's change shows Changed, the diff and who changed it, Turn on again.

Pictures at 1280 and 390 (Home also 1920) go to $E2E_SHOTS/own-addon (the CLI transcript drawn as a page too)."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from lib import check, scenario
from scenarios_marketplace_git import _draw as _draw_git
from scenarios_look import _real_home, find_node, find_pw_dir

FIX = Path(__file__).parent / "fixtures" / "own-printer"
SKILL = """---
name: printing
description: Use when a ticket needs to know about the office printer: its state, its ink and what was printed. Read only.
---
# printing

The office printer is simulated here: its print server writes `fake-printer/printer.json` in the workspace.
"""


def _shots(e) -> Path:
    base = Path(os.environ["E2E_SHOTS"]) if os.environ.get("E2E_SHOTS") else e.tmp / "shots"
    d = base / "own-addon"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _git(e, ws: Path, *args: str, who: str = "Anna Keller") -> str:
    env = {**e.env, "GIT_AUTHOR_NAME": who, "GIT_COMMITTER_NAME": who, "GIT_AUTHOR_EMAIL": "team@example.invalid",
           "GIT_COMMITTER_EMAIL": "team@example.invalid"}
    rc, out, err = e.sh(["git", "-c", "core.autocrlf=false", *args], cwd=ws, env=env)
    check(rc == 0, f"git {args[0]} failed: {err[-300:]}")
    return out


def _office(e, name: str) -> Path:
    """A workspace with git, the fake printer and the printing skill."""
    ws = e.ws(name)
    if not (ws / ".git").is_dir():
        _git(e, ws, "init", "-q", "-b", "main")
    (ws / "fake-printer").mkdir(exist_ok=True)
    shutil.copy(FIX / "printer.json", ws / "fake-printer" / "printer.json")
    sk = ws / ".agents" / "skills" / "printing"
    sk.mkdir(parents=True, exist_ok=True)
    (sk / "SKILL.md").write_text(SKILL, encoding="utf-8")
    return ws


def _helper_writes(ws: Path) -> Path:
    """What the helper writes into the template (the maker skill's steps 3 and 4)."""
    folder = ws / ".orch" / "own-addons" / "printer"
    for rel in ("main.py", "orch-addon.toml", "skill/SKILL.md", "skill/AGENTS-block.md"):
        shutil.copy(FIX / rel, folder / rel)
    return folder


def _teammate_change(e, ws: Path) -> None:
    """Ben's commit: the add-on now also asks the printer on the network (a new permission) and shows 8 documents."""
    folder = ws / ".orch" / "own-addons" / "printer"
    t = folder / "orch-addon.toml"
    t.write_text(t.read_text(encoding="utf-8").replace('reads = ["fake-printer/printer.json"]',
                                                       'reads = ["fake-printer/printer.json"]\nnetwork = ["printer.local"]'),
                 encoding="utf-8")
    m = folder / "main.py"
    m.write_text(m.read_text(encoding="utf-8").replace('"card": lambda: _view(_blocks(5))',
                                                       '"card": lambda: _view(_blocks(8))'), encoding="utf-8")
    _git(e, ws, "commit", "-qam", "Ink watch: show 8 documents, ask the printer itself", who="Ben Huber")


def _say(log: list[str], e, ws, *args: str, ok: bool = True, helper: bool = False):
    if helper:  # the helper's own shell: its tool's marker is set
        env = {**e.env, "CLAUDECODE": "1"}
        rc, out, err = e.sh(["orch", *args], cwd=e.path_of(ws), env=env)
    else:
        rc, out, err = e.orch(ws, *args, ok=False)
    who = "helper" if helper else "person"
    log.append(f"[{who}] $ orch {' '.join(args)}\n{out}{err}(exit {rc})\n")
    if ok:
        check(rc == 0, f"orch {' '.join(args)} failed: {(err or out)[-400:]}")
    return rc, out, err


def _hash(e, ws) -> str:
    rc, out, err = e.orch(ws, "addon", "add", "printer", "--preview", "--json", ok=False)
    check(rc == 0, f"no card: {err[-300:]}")
    return json.loads(out)["hash"]


@scenario("C-MKT1", slow=True)
def own_addon_cli(e):
    """CLI: new from the template, check, try, a helper refused, the person's yes, the commands answer; a teammate's
    change turns it off until a new yes that shows who and what."""
    ws = _office(e, "Office")
    shots = _shots(e)
    log: list[str] = []
    _say(log, e, ws, "addon", "new", "printer", "--from-skill", "printing", "--title", "Ink watch", helper=True)
    rc, out, err = _say(log, e, ws, "addon", "check", "./.orch/own-addons/printer", ok=False, helper=True)
    check(rc == 1 and "template's" in out + err, f"check let the template's words pass: {out}{err}")
    _helper_writes(ws)
    rc, out, err = _say(log, e, ws, "addon", "check", "./.orch/own-addons/printer", helper=True)
    check("orch ask" in out + err, f"check's next step is not to ask the person: {out}{err}")
    for cmd in ("status", "jobs", "levels", "card", "view"):
        rc, out, err = _say(log, e, ws, "addon", "try", "printer", cmd, "--json", helper=True)
        check("It answered as it should." in out, f"try {cmd}: {out}{err}")
    _git(e, ws, "add", "-A")
    _git(e, ws, "commit", "-qm", "Ink watch: an add-on for the office printer (WS-1)", who="Helper Claude")
    h = _hash(e, ws)
    rc, out, err = _say(log, e, ws, "addon", "add", "printer", "--yes", "--expect", h, ok=False, helper=True)
    check(rc == 2 and "Only a person turns on" in out + err, f"a helper turned it on: {out}{err}")
    rc, out, err = _say(log, e, ws, "printer", "status", ok=False)
    check(rc == 2 and "Made here" in out + err, f"its command answered before the yes: {out}{err}")
    rc, out, err = _say(log, e, ws, "addon", "add", "printer", ok=False)  # off a terminal: the card, nothing on
    check(rc == 2 and "Made in this workspace" in out + err and "Helper Claude" in out + err, f"no card: {out}{err}")
    _say(log, e, ws, "addon", "add", "printer", "--yes", "--expect", h)
    rc, out, _ = _say(log, e, ws, "printer", "status")
    check("HP OfficeJet Pro 9010: ready" in out, f"orch printer status said {out!r}")
    rc, out, _ = _say(log, e, ws, "printer", "levels", "--json")
    check(json.loads(out)["cyan"] == 18, f"levels said {out!r}")
    rc, out, _ = _say(log, e, ws, "printer", "jobs")
    check("flyer-fr-v3.pdf" in out, f"jobs said {out!r}")
    _say(log, e, ws, "addon", "list")
    _teammate_change(e, ws)
    rc, out, err = _say(log, e, ws, "printer", "status", ok=False)
    check(rc == 2 and "changed in this workspace" in out + err, f"a changed add-on still ran: {out}{err}")
    rc, out, err = _say(log, e, ws, "addon", "add", "printer", "--preview")
    for words in ("Last changed by Ben Huber", "NEW permission: network: printer.local", "changed: main.py", "_blocks(8)"):
        check(words in out, f"the new card lacks {words!r}: {out[-600:]}")
    _say(log, e, ws, "addon", "add", "printer", "--yes", "--expect", _hash(e, ws))
    rc, out, _ = _say(log, e, ws, "printer", "card", "--json")
    check(len(next(b for b in json.loads(out)["blocks"] if b["type"] == "list")["items"]) == 6, "not the new version")
    _say(log, e, ws, "addon", "remove", "printer")  # off, then gone from this computer: the folder stays
    _say(log, e, ws, "addon", "uninstall", "printer")
    rc, out, err = _say(log, e, ws, "addon", "list", ok=False)
    check("Made here, ready to turn on" in out, f"the folder is not listed again after uninstall: {out}")
    _draw_git(e, shots, "cli-journey", "\n".join(log))
    (shots / "cli-journey.txt").write_text("\n".join(log), encoding="utf-8")
    return f"made, checked, tried; a helper refused; the person's yes; a teammate's change needed a new yes; {shots}"


def _browser(e, *args: str, timeout: int) -> dict:
    from lib import Skip

    pw, node = find_pw_dir(), find_node(e.path)
    if not pw or not node:
        raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    real = _real_home()
    cache = next((str(c) for c in (real / "Library/Caches/ms-playwright", real / ".cache/ms-playwright") if c.is_dir()), "")
    env = {**e.env, "PW_DIR": pw, **({"PLAYWRIGHT_BROWSERS_PATH": cache} if cache else {})}
    rc, out, err = e.sh([node, str(Path(__file__).parent / "own_addon_dash.cjs"), *args], env=env, timeout=timeout)
    check(rc == 0 and out.strip(), f"browser half own_addon_dash.cjs failed: {(err or out)[-600:]}")
    return json.loads(out.strip().splitlines()[-1])


def _launch(e, ws) -> str:
    launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                   if x.get("addon") == "dashboard"), "")
    check("#launch=" in launch, "orch start printed no sign-in link for the dashboard")
    return launch


@scenario("C-MKT2", slow=True)
def own_addon_dash(e):
    """Dashboard: ready banner, Made here, the card, Turn on (one click), its Home card and page; a teammate's change:
    Changed, the diff and who, Turn on again. Pictures at 1280 and 390."""
    ws = _office(e, "OfficeDash")
    shots = _shots(e)
    rows = {r["name"]: r for r in e.orchj(ws, "addon", "list", "--catalog")}
    if not rows.get("dashboard", {}).get("active"):
        e.addon_add(ws, "dashboard")
    if not e.orchj(ws, "ticket", "list", "--json"):  # a Home with no ticket shows only the first step (W-017)
        e.orch(ws, "ticket", "new", "Print the winter flyers")
    if not (ws / ".orch/own-addons/printer").is_dir():
        e.sh(["orch", "addon", "new", "printer", "--from-skill", "printing", "--title", "Ink watch"],
             cwd=ws, env={**e.env, "CLAUDECODE": "1"}, check_rc=True)
        _helper_writes(ws)
        _git(e, ws, "add", "-A")
        _git(e, ws, "commit", "-qm", "Ink watch: an add-on for the office printer (WS-1)", who="Helper Claude")
    try:
        e.orch(ws, "start", "--no-open")
        url = next(a["url"] for r in e.orchj(ws, "status") for a in r["addons"] if a["addon"] == "dashboard")
        got = _browser(e, "on", url, _launch(e, ws), str(shots), "{}", timeout=10 * 60)
        check(got.get("elsewhere"), f"Turn on from the other pages: {got}")
        check(got.get("banner") and got.get("card") and got.get("on"), f"turn on by click: {got}")
        check(got.get("home") and got.get("page"), f"Home card / page: {got}")
        rc, out, err = e.orch(ws, "printer", "status", ok=False)
        check(rc == 0, f"its command does not answer after the click: {err[-300:]}")
        _teammate_change(e, ws)
        got2 = _browser(e, "changed", url, _launch(e, ws), str(shots), "{}", timeout=10 * 60)
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.path_of(ws))
    (shots / "dash-journey.json").write_text(json.dumps({"on": got, "changed": got2}, indent=1), encoding="utf-8")
    check(got2.get("changed") and got2.get("who") and got2.get("diff") and got2.get("newMarked"), f"changed card: {got2}")
    check(got2.get("onAgain"), f"Turn on again: {got2}")
    bad = got.get("errors") or got2.get("errors")
    check(not bad, f"page errors: {(bad or [])[:3]}")
    return f"turned on by one click, Home card and page work, a change needed a new yes; pictures in {shots}"
