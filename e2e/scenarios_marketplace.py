"""Marketplace journeys (ORCH-4319, part A of ORCH-3575): every add-on orch ships is in orch's marketplace index with
its tier, and each one is added, works and goes again: A-MKT1 at the CLI, A-MKT2 in the dashboard's Settings > Add-ons
(the picked draft B), both on a fresh install of this checkout (main.py installs orch into a new home).

"Works after the add" is what orch's own after-update check asks of an add-on (orch.selfcheck.run_checks): what its
manifest declares ([[selfcheck]]), and its page or its command. Pictures at 1280 and 390 go to $E2E_SHOTS/marketplace
(the CLI transcripts drawn as a page too), else into the run's temp folder."""
from __future__ import annotations

import json
import os
from pathlib import Path

from lib import Fail, check, scenario, tool_python
from scenarios_look import _real_home, find_node, find_pw_dir

WS = "Market"
LABELS = {"built-in": "Built in", "orch": "From orch"}
# A probe that needs the internet or a person on purpose, not a broken add-on: the browser download (browse setup).
NOT_HERE = {("browse", "Browser downloaded")}


def _index(e) -> dict:
    return json.loads((e.repo / "workspace" / "src" / "orch" / "marketplace.json").read_text(encoding="utf-8"))


def _shots(e) -> Path:
    base = Path(os.environ["E2E_SHOTS"]) if os.environ.get("E2E_SHOTS") else e.tmp / "shots"
    d = base / "marketplace"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rows(e, ws) -> dict:
    return {r["name"]: r for r in e.orchj(ws, "addon", "list", "--catalog")}


def _works(e, ws, name: str) -> list[str]:
    """What orch's after-update check finds wrong with this add-on here ([] = it works)."""
    code = ("import json, sys; from pathlib import Path; from orch import selfcheck; "
            "print(json.dumps(selfcheck.run_checks(Path(sys.argv[1]))))")
    rc, out, err = e.sh([tool_python(e.bin), "-c", code, str(e.path_of(ws))], cwd=e.path_of(ws), timeout=600)
    check(rc == 0, f"the self-check did not run: {(err or out)[-300:]}")
    rows = _rows(e, ws)
    mine = {str(x.get("label") or name) for x in rows[name].get("selfcheck") or []} | {f"{name} page"}
    return [f"{r['name']}: {r['why']}" for r in json.loads(out.strip().splitlines()[-1])
            if r["name"] in mine and not r["ok"] and (name, r["name"]) not in NOT_HERE]


def _browser(e, *args: str, timeout: int) -> dict:
    from lib import Skip

    pw, node = find_pw_dir(), find_node(e.path)
    if not pw or not node:
        raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    real = _real_home()
    cache = next((str(c) for c in (real / "Library/Caches/ms-playwright", real / ".cache/ms-playwright") if c.is_dir()), "")
    env = {**e.env, "PW_DIR": pw, **({"PLAYWRIGHT_BROWSERS_PATH": cache} if cache else {})}
    rc, out, err = e.sh([node, str(Path(__file__).parent / "mkt_dash.cjs"), *args], env=env, timeout=timeout)
    if rc != 0 or not out.strip():
        said = (err or out)[-4000:]
        print(said, flush=True)  # the whole report: the scenario's reason line is cut short
        add = next((x[11:] for x in said.splitlines() if x.startswith("ADD-FAILED ")), "")  # ORCH-6466
        raise Fail(f"browser half mkt_dash.cjs failed: {add or said[-600:]}")
    return json.loads(out.strip().splitlines()[-1])


def _draw(e, shots: Path, name: str, text: str) -> None:
    f = shots / f"{name}.txt"
    f.write_text(text, encoding="utf-8")
    try:
        _browser(e, "text", str(shots), name, str(f), timeout=120)
    except Exception:  # noqa: BLE001 - no browser here: the transcript file stays
        pass


@scenario("A-MKT1", slow=True)
def mkt_cli(e):
    """CLI: `orch addon list` shows each add-on's tier from the index; each one is added, passes orch's own check
    (its declared probes, its page or command), is turned off, and one from orch is uninstalled again."""
    ws = e.ws(WS)
    index = _index(e)
    shots = _shots(e)
    log: list[str] = []

    def run(*args: str, ok: bool = True) -> str:
        rc, out, err = e.orch(ws, *args, ok=False)
        log.append(f"$ orch {' '.join(args)}\n{out}{err}".rstrip() + f"\n(exit {rc})\n")
        if ok and rc != 0:
            raise Fail(f"orch {' '.join(args)} exit {rc}: {(err or out).strip()[-300:]}")
        return out

    try:
        rows = _rows(e, ws)
        for name, t in index.items():
            check(name in rows, f"orch addon list --catalog does not list {name}")
            check(rows[name]["tier"] == t["tier"], f"{name}: tier {rows[name]['tier']!r}, index says {t['tier']!r}")
        text = run("addon", "list")
        for name, t in index.items():
            line = next((x for x in text.splitlines() if x.split()[:1] == [name]), None)
            if line is not None:  # relay and publish are listed once they are on
                check(LABELS[t["tier"]] in line, f"orch addon list does not say {LABELS[t['tier']]} for {name}: {line!r}")
        for name in sorted(index):
            t = index[name]["tier"]
            rc, out, err = e.addon_add(ws, name)
            log.append(f"$ orch addon add {name} --yes\n{(out + err).strip()[-1500:]}\n(exit {rc})\n")
            check(rc == 0, f"orch addon add {name}: {(err or out)[-300:]}")
            check(_rows(e, ws)[name]["active"] is True, f"{name} is not on after orch addon add")
            bad = _works(e, ws, name)
            log.append(f"# orch's check of {name}: {'passes' if not bad else '; '.join(bad)}\n")
            check(not bad, f"{name} does not work after the add: {bad}")
            run(name, "--help")
            if name == "dashboard":
                continue  # the host of A-MKT2: it stays
            run("addon", "remove", name)
            check(_rows(e, ws)[name]["active"] is False, f"{name} is still on after orch addon remove")
            if t == "orch":
                run("addon", "uninstall", name)
                check(_rows(e, ws)[name]["installed"] is False, f"{name} is still installed after orch addon uninstall")
        run("addon", "list")
    finally:
        _draw(e, shots, "cli-journey", "\n".join(log))
    return f"{len(index)} add-ons added, checked and taken away again; pictures in {shots}"


@scenario("A-MKT2", slow=True)
def mkt_dash(e):
    """Dashboard: Settings > Add-ons lists every add-on under where it comes from; each one is added with its row's Add
    (the window asks about this one add-on), is on, its page opens, and goes again (Remove, or the switch for a
    built-in one)."""
    ws = e.ws(WS)
    index = _index(e)
    shots = _shots(e)
    rows = _rows(e, ws)
    if not rows.get("dashboard", {}).get("active"):
        e.addon_add(ws, "dashboard")
    # relay and publish need their servers to be worth a page (P and R scenarios): here they are switched on and off
    # at the CLI only (A-MKT1); every other add-on goes through the page
    plan = [{"name": n, "tier": index[n]["tier"], "page": bool(rows[n].get("page") or rows[n].get("dashboard"))}
            for n in sorted(index) if n not in ("dashboard", "relay", "publish")]
    # a fresh start for one from orch: not installed here. A built-in one that A-MKT1 left here (off) cannot be removed
    # (ORCH-5452): the page turns it on with its switch
    for p in plan:
        if rows[p["name"]]["installed"] and p["tier"] != "built-in":
            e.orch(ws, "addon", "uninstall", p["name"], ok=False)
    try:
        e.orch(ws, "start", "--no-open")
        url = next(a["url"] for r in e.orchj(ws, "status") for a in r["addons"] if a["addon"] == "dashboard")
        launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        check("#launch=" in launch, "orch start printed no sign-in link for the dashboard")
        got = _browser(e, "dash", url, launch, str(shots), json.dumps(plan), timeout=60 * 60)
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.path_of(ws))
    (shots / "dash-journey.json").write_text(json.dumps(got, indent=1), encoding="utf-8")
    for p in plan:
        want = LABELS[p["tier"]]
        check(got["rows"].get(p["name"]) == want, f"{p['name']}: the heading over its row says {got['rows'].get(p['name'])!r}, not {want!r}")
    check(not got["repeats"], f"rows that repeat the heading over them: {got['repeats']}")
    for s in got["steps"]:
        check(s["added"] and s["on"], f"{s['name']} was not added and on: {s}")
        check(s["page"] in (None, "opens"), f"{s['name']}: its page did not open after the add ({s['page']})")
        check(s["gone"], f"{s['name']} did not go again: {s}")
        if next(p for p in plan if p["name"] == s["name"])["tier"] == "built-in":
            check(s.get("noRemove"), f"{s['name']} is built in but offers Remove")
    check(not got["errors"], f"page errors: {got['errors'][:3]}")
    return f"{len(plan)} add-ons added and taken away in the page; pictures in {shots}"
