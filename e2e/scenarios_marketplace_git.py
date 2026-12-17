"""Marketplace B journeys (ORCH-4320, part B of ORCH-3575): an add-on from any git repo, on a fresh install of this
checkout (main.py installs orch into a new home). A fresh outside repo is made from marketplace/template (a local
bare git repo, so the run needs no network), then:

* B-MKT1 (CLI): one command adds it to a fresh workspace (card first, nothing added without the yes), its command
  answers from its own Python environment, the author pushes a version that talks to the network: `outdated` sees it,
  the update card marks the new permission, update, go back, remove, uninstall. A broken manifest and unsafe ones
  (a path out of its folder, a reserved name, a link in the repo, HTML in a label, no lock file) are refused.
* B-MKT2 (dashboard): Settings > Add-ons > Get more > Add from a link: paste, Read it, the card, Add (one click); the
  row says where it comes from; Look for an update shows the new permission marked, Update, Go back, Remove.

Pictures at 1280 and 390 go to $E2E_SHOTS/marketplace-git (the CLI transcripts drawn as a page too)."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from lib import check, scenario
from scenarios_look import _real_home, find_node, find_pw_dir

WS = "Linked"
MANIFEST = "addons/printer/src/orch_printer/orch-addon.toml"


def _shots(e) -> Path:
    base = Path(os.environ["E2E_SHOTS"]) if os.environ.get("E2E_SHOTS") else e.tmp / "shots"
    d = base / "marketplace-git"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Outside:
    """A fresh outside repo made from marketplace/template, and the bare repo its link points at."""

    def __init__(self, e, name: str):
        self.e = e
        self.src = e.tmp / f"outside-{name}" / "src"
        if self.src.parent.exists():
            shutil.rmtree(self.src.parent)
        shutil.copytree(e.repo / "marketplace" / "template", self.src)
        self.bare = self.src.parent / "repo.git"
        self.git("init", "-q", "-b", "main")
        self.commit("template")
        rc, out, err = e.sh(["git", "clone", "-q", "--bare", str(self.src), str(self.bare)])
        check(rc == 0, f"bare clone failed: {err[-300:]}")
        self.link = self.bare.resolve().as_uri()

    def git(self, *args: str) -> str:
        rc, out, err = self.e.sh(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false",
                                  *args], cwd=self.src)
        check(rc == 0, f"git {args[0]} failed: {err[-300:]}")
        return out

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", msg)

    def edit(self, old: str, new: str, rel: str = MANIFEST) -> None:
        p = self.src / rel
        text = p.read_text(encoding="utf-8")
        check(old in text, f"{rel} has no {old!r}")
        p.write_text(text.replace(old, new), encoding="utf-8")

    def push(self, msg: str) -> None:
        self.commit(msg)
        self.git("push", "-q", str(self.bare), "main")

    def network_version(self) -> None:
        """The author's next version: it now talks to printer.local (a new permission)."""
        self.edit('programs = ["lpstat"]', 'programs = ["lpstat"]\nnetwork = ["printer.local"]')
        self.edit('version = "0.1.0"', 'version = "0.2.0"')
        self.push("talks to the printer")


def _browser(e, *args: str, timeout: int) -> dict:
    from lib import Skip

    pw, node = find_pw_dir(), find_node(e.path)
    if not pw or not node:
        raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    real = _real_home()
    cache = next((str(c) for c in (real / "Library/Caches/ms-playwright", real / ".cache/ms-playwright") if c.is_dir()), "")
    env = {**e.env, "PW_DIR": pw, **({"PLAYWRIGHT_BROWSERS_PATH": cache} if cache else {})}
    rc, out, err = e.sh([node, str(Path(__file__).parent / "mkt_git_dash.cjs"), *args], env=env, timeout=timeout)
    check(rc == 0 and out.strip(), f"browser half mkt_git_dash.cjs failed: {(err or out)[-600:]}")
    return json.loads(out.strip().splitlines()[-1])


def _draw(e, shots: Path, name: str, text: str) -> None:
    f = shots / f"{name}.txt"
    f.write_text(text, encoding="utf-8")
    try:
        _browser(e, "text", str(shots), name, str(f), timeout=120)
    except Exception:  # noqa: BLE001 - no browser here: the transcript file stays
        pass


def _say(log: list[str], e, ws, *args: str, ok: bool = True):
    rc, out, err = e.orch(ws, *args, ok=False)
    log.append(f"$ orch {' '.join(args)}\n{out}{err}(exit {rc})\n")
    if ok:
        check(rc == 0, f"orch {' '.join(args)} failed: {(err or out)[-400:]}")
    return rc, out, err


def _registry(e) -> dict:
    p = e.orch_home / "addons.json"
    try:
        return {x["name"]: x for x in json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return {}


@scenario("B-MKT1", slow=True)
def mkt_git_cli(e):
    """CLI: add from a git link with one command, its own environment, update with the new permission marked, go back,
    remove; broken and unsafe repos are refused and leave nothing behind."""
    ws = e.ws(WS)
    shots = _shots(e)
    log: list[str] = []
    repo = Outside(e, "cli")
    rc, out, err = _say(log, e, ws, "addon", "add", repo.link, ok=False)  # no --yes: the card, nothing added
    check(rc == 2 and "not checked by orch" in out + err and "--yes" in out + err, f"no card without --yes: {out}{err}")
    check("printer" not in _registry(e), "added without a yes")
    _say(log, e, ws, "addon", "add", repo.link, "--yes")
    reg = _registry(e)["printer"]
    check(Path(reg["env"]).is_dir() and "addon-envs" in reg["env"], f"no own environment: {reg.get('env')}")
    rc, out, _ = _say(log, e, ws, "printer", "status", "--json")
    check("printers" in json.loads(out), f"orch printer status said {out!r}")
    _say(log, e, ws, "addon", "list")
    repo.network_version()
    rc, out, _ = _say(log, e, ws, "addon", "outdated")
    check("printer" in out and "->" in out, f"outdated did not see the new version: {out}")
    rc, out, _ = _say(log, e, ws, "addon", "update", "printer", "--preview")
    check("printer.local (NEW)" in out and "NEW permission" in out, f"the new permission is not marked: {out}")
    _say(log, e, ws, "addon", "update", "printer", "--yes")
    check(_registry(e)["printer"]["version"] == "0.2.0", "not updated")
    _say(log, e, ws, "printer", "status", "--json")
    rc, out, _ = _say(log, e, ws, "addon", "back", "printer", "--yes")
    check("went back to 0.1.0" in out, f"go back said {out!r}")
    _say(log, e, ws, "addon", "remove", "printer")
    rc, *_ = _say(log, e, ws, "printer", "status", ok=False)
    check(rc == 2, "its command still answers after remove")
    _say(log, e, ws, "addon", "uninstall", "printer")
    check("printer" not in _registry(e), "still installed after uninstall")
    _draw(e, shots, "cli-journey", "\n".join(log))

    bad = [
        ("broken manifest", lambda r: r.edit('name = "printer"', 'name = "printer'), "cannot be read"),
        ("path out of its folder", lambda r: r.edit('skill = "skills/orch-printer"', 'skill = "../../../etc"'),
         "cannot be added"),
        ("reserved name", lambda r: r.edit('name = "printer"', 'name = "dashboard"'), "name of an add-on of orch"),
        ("HTML in a label", lambda r: r.edit('label = "Printer"', 'label = "<b>Printer</b>"'), "cannot be added"),
        ("no lock file", lambda r: (r.src / "addons/printer/uv.lock").unlink(), "no uv.lock"),
    ]
    if os.name != "nt":
        bad.append(("a link in the repo", lambda r: os.symlink("/etc/passwd", r.src / "addons/printer/pw"), "is a link"))
    refused: list[str] = []
    for i, (what, change, words) in enumerate(bad):
        r = Outside(e, f"bad{i}")
        change(r)
        r.push(what)
        rc, out, err = _say(refused, e, ws, "addon", "add", r.link, "--yes", ok=False)
        check(rc == 2 and words in out + err, f"{what}: not refused with {words!r}: {(out + err)[-300:]}")
        check("printer" not in _registry(e) and "dashboard" not in {k for k, v in _registry(e).items() if v.get("git")},
              f"{what}: something was added")
    _draw(e, shots, "cli-refused", "\n".join(refused))
    return f"added, updated (new permission marked), went back, removed; {len(bad)} bad repos refused; pictures in {shots}"


@scenario("B-MKT2", slow=True)
def mkt_git_dash(e):
    """Dashboard: Get more > Add from a link > Read it > the card > Add; the row; Look for an update (new permission
    marked) > Update > Go back > Remove. Pictures at 1280 and 390."""
    ws = e.ws(WS + "Dash")
    shots = _shots(e)
    repo = Outside(e, "dash")
    rows = {r["name"]: r for r in e.orchj(ws, "addon", "list", "--catalog")}
    if not rows.get("dashboard", {}).get("active"):
        e.addon_add(ws, "dashboard")
    if "printer" in _registry(e):  # B-MKT1 leaves none; a rerun in the same home starts clean
        e.orch(ws, "addon", "remove", "printer", ok=False)
        e.orch(ws, "addon", "uninstall", "printer", ok=False)
    try:
        e.orch(ws, "start", "--no-open")
        url = next(a["url"] for r in e.orchj(ws, "status") for a in r["addons"] if a["addon"] == "dashboard")
        launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        check("#launch=" in launch, "orch start printed no sign-in link for the dashboard")
        plan = {"link": repo.link, "bad": "https://example.invalid/none.git"}
        got = _browser(e, "add", url, launch, str(shots), json.dumps(plan), timeout=20 * 60)
        check(got.get("added") and got.get("row") and "not checked by orch" in got["row"], f"add by click: {got}")
        check("printer" in _registry(e), "the click did not add it")
        rc, out, err = e.orch(ws, "printer", "status", "--json", ok=False)
        check(rc == 0, f"its command does not answer after the click: {err[-300:]}")
        # the new places (ORCH-4320 second part): its Home card, and its panel on a ticket of kind other
        title = "Print the price list for the fair"
        tid = e.orchj(ws, "ticket", "new", title)["id"]
        e.orch(ws, "ticket", "tidy", tid, title, "--kind", "other")
        launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        got3 = _browser(e, "places", url, launch, str(shots), json.dumps({**plan, "ticket": tid}), timeout=10 * 60)
        check(got3.get("card") and got3.get("hidden") and got3.get("shownAgain"), f"Home card: {got3}")
        check(got3.get("panel"), f"ticket panel: {got3}")
        repo.network_version()
        launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")  # a sign-in link works once
        got2 = _browser(e, "update", url, launch, str(shots), json.dumps(plan), timeout=20 * 60)
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.path_of(ws))
    (shots / "dash-journey.json").write_text(json.dumps({"add": got, "places": got3, "update": got2}, indent=1), encoding="utf-8")
    check(got2.get("newMarked"), f"the update card does not mark the new permission: {got2}")
    check(got2.get("updated") and got2.get("wentBack") and got2.get("removed"), f"update / back / remove: {got2}")
    bad = got.get("errors") or got3.get("errors") or got2.get("errors")
    check(not bad, f"page errors: {(bad or [])[:3]}")
    return f"added by one click, updated with the new permission marked, went back, removed; pictures in {shots}"
