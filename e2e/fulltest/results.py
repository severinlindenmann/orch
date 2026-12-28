"""Results of the full test: one file per area, checked and joined into one overview and one list of proposals.

An area's file (`kit.sh draft` makes it from a walk, the test agent completes it):

    {"schema": "orch.fulltest-result/1", "area": "A11", "commit": "…", "by": "…",
     "parts": {"UI-SELECT": {"checked": ["opened with the keyboard, picked, Escape"], "pictures": ["pictures/x.jpg"], "note": ""}},
     "findings": [
       {"kind": "fault", "part": "UI-SELECT", "title": "…", "where": [{"address": "…", "engine": "webkit", "width": 390}],
        "steps": ["…"], "expected": "…", "found": "…", "picture": "pictures/y.jpg", "repair": "direct", "done": ""},
       {"kind": "proposal", "part": "…", "title": "…", "where": […], "before": "…", "picture": "…", "proposal": "…",
        "effort": "S", "recommendation": "do", "why": "…"}],
     "to_look_at": [{"part": "…", "kind": "cut off", "text": "…", "where": […], "pictures": […], "decision": ""}]}

A part's state is worked out, never written: fault or proposal when a finding names it, ok when something was checked and
there is a picture (or, for a command or server, a note with what came out), else not checked. Every to_look_at line
of the walk needs a decision: "finding" (then it is one of the findings) or "no: <why it is no fault>".
"""

from __future__ import annotations

import html
import json
import re
import shutil
import time
from pathlib import Path

RESULT, WALK = "orch.fulltest-result/1", "orch.fulltest-walk/1"
STATIC = Path(__file__).resolve().parents[2] / "workspace" / "src" / "orch_ui" / "static"
LOOK = ("tokens.css", "components.css", "widgets.css")
EFFORT = {"S": "under an hour", "M": "a day at most", "L": "more than a day"}
RECOMMEND = ("do", "later", "no")
STATES = ("fault", "proposal", "ok", "not checked")


class Bad(Exception):
    """A file that cannot be joined, said line by line."""


def read(path: Path, schema: str) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as x:
        raise Bad(f"{path}: cannot be read: {x}") from None
    if not isinstance(d, dict) or d.get("schema") != schema:
        raise Bad(f"{path}: not a {schema} file.")
    return d


def one_kind(text: str) -> str:
    """The same words in another width: the numbers outside quotes differ (cut off by 14 px, by 84 px)."""
    return "".join(s if i % 2 else re.sub(r"\d+", "#", s) for i, s in enumerate(re.split(r'("[^"]*")', text)))


def alike(text: str) -> str:
    """The words of a problem without what differs from one place to the next: quoted names, numbers, extra spaces."""
    return " ".join(re.sub(r"\d+([.:,]\d+)*", "#", re.sub(r"\"[^\"]*\"?", '""', text)).lower().split()).rstrip(".")


# -- from a walk to an area's file ------------------------------------------------------------------------------------


def draft(walk: dict, by: str, parts: dict) -> dict:
    """One entry per part of the area, and what the walk noticed, each kind of problem once with all its places."""
    mine = [p for p in parts["parts"] if p["area"] == walk["area"] or p["id"] in walk["parts"]]
    out = {"schema": RESULT, "area": walk["area"], "commit": walk["commit"], "by": by, "parts": {}, "findings": [], "to_look_at": []}
    for p in mine:
        seen = walk["parts"].get(p["id"], {})
        note = f"same page as {seen['same_page_as']}" if seen.get("same_page_as") else "" if seen else "no address: check it by hand"
        note = "; ".join([note] * bool(note) + [n for n in seen.get("notes", []) if n.startswith("no picture")])
        out["parts"][p["id"]] = {"checked": [], "pictures": [x["file"] for x in seen.get("pictures", [])], "note": note}
        groups: dict = {}
        for x in seen.get("problems", []):
            # a rule names its element; elsewhere the words themselves say which place it is
            key = (x["kind"], alike(x["text"]) if x["kind"] == "UX rule" else one_kind(x["text"]))
            groups.setdefault(key, []).append(x)
        for (kind, _), xs in groups.items():
            where = [{"address": x["address"], "engine": x["engine"], "width": x["width"]} for x in xs]
            out["to_look_at"].append({"part": p["id"], "kind": kind, "text": xs[0]["text"], "times": len(xs),
                                      "where": [w for i, w in enumerate(where) if w not in where[:i]],
                                      "pictures": sorted({x["picture"] for x in xs if x.get("picture")})[:4], "decision": ""})
    return out


def together(walks: list[dict]) -> dict:
    """The walks of one folder as one: an area can be walked in pieces, a browser or a width each."""
    first = walks[0]
    if len({(w["area"], w["commit"]) for w in walks}) > 1:
        raise Bad("The walks in this folder are of different areas or commits. Walk one of them into another folder.")
    out = {**first, "parts": {}}
    for w in walks:
        for pid, p in w["parts"].items():
            q = out["parts"].setdefault(pid, {**p, "pictures": [], "problems": [], "notes": []})
            for k in ("pictures", "problems", "notes"):
                q[k] = q[k] + [v for v in p[k] if v not in q[k]]
    return out


def draft_command(folder: Path, by: str, parts: dict) -> int:
    found = sorted(folder.glob("walk-*.json"))
    if not found:
        raise Bad(f"There is no walk in {folder}. Make one: kit.sh walk <env> --out {folder}.")
    walk = together([read(p, WALK) for p in found])
    if not walk["area"]:
        raise Bad("This walk names no area; walk again with --area.")
    path = folder / f"{walk['area']}.json"
    if path.exists():
        raise Bad(f"{path} exists already; it may hold decisions. Walk into a new folder, or move it away.")
    d = draft(walk, by, parts)
    path.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{path}: {len(d['parts'])} parts to check, {len(d['to_look_at'])} things to look at")
    return 0


# -- checking an area's file ------------------------------------------------------------------------------------------


def problems(d: dict, parts: dict, folder: Path) -> list[str]:
    """What keeps an area's file from being joined, one line each."""
    known = {p["id"] for p in parts["parts"]}
    out: list[str] = []

    def picture(at: str, name) -> None:
        p = (folder / str(name)).resolve()
        if folder.resolve() not in p.parents or not p.is_file():
            out.append(f"{at}: there is no picture {name}")

    if d.get("area") not in parts["areas"]:
        out.append(f"there is no area {d.get('area')}")
    for need in ("commit", "by"):
        if not d.get(need):
            out.append(f"{need} is missing")
    for pid, p in d.get("parts", {}).items():
        if pid not in known:
            out.append(f"{pid}: no such part")
        for x in p.get("pictures", []):
            picture(pid, x)
    for i, f in enumerate(d.get("findings", []), 1):
        at = f"finding {i} ({f.get('title') or 'no title'})"
        kind = f.get("kind")
        if kind not in ("fault", "proposal"):
            out.append(f"{at}: kind is fault or proposal")
            continue
        if f.get("part") not in known:
            out.append(f"{at}: no such part {f.get('part')}")
        need = ("title", "where", "steps", "expected", "found") if kind == "fault" else ("title", "where", "before", "proposal", "why")
        out += [f"{at}: {n} is missing" for n in need if not f.get(n)]
        if not f.get("picture") and not f.get("output"):
            out.append(f"{at}: a picture is missing (or output, for a command)")
        if f.get("picture"):
            picture(at, f["picture"])
        if kind == "fault" and f.get("repair") not in ("direct", "list"):
            out.append(f"{at}: repair is direct or list")
        if kind == "proposal" and f.get("effort") not in EFFORT:
            out.append(f"{at}: effort is S, M or L")
        if kind == "proposal" and f.get("recommendation") not in RECOMMEND:
            out.append(f"{at}: recommendation is do, later or no")
    open_ = [x for x in d.get("to_look_at", []) if x.get("decision") != "finding" and not re.match(r"no: \S", x.get("decision", ""))]
    if open_:
        out.append(f"{len(open_)} things of the walk have no decision yet, first: {open_[0]['part']} {open_[0]['kind']}: {open_[0]['text'][:80]}")
    return out


def state(pid: str, d: dict) -> str:
    kinds = {f["kind"] for f in d["findings"] if f["part"] == pid}
    p = d["parts"].get(pid, {})
    if kinds:
        return "fault" if "fault" in kinds else "proposal"
    return "ok" if p.get("checked") and (p.get("pictures") or p.get("note")) else "not checked"


# -- joining ----------------------------------------------------------------------------------------------------------


def joined(files: dict[str, dict], parts: dict) -> dict:
    """All areas in one: every part with its state, and every finding once with all the places it was seen in."""
    out = {"parts": [], "faults": [], "proposals": []}
    for p in parts["parts"]:
        d = next((d for d in files.values() if p["id"] in d["parts"]), None)
        seen = [d for d in files.values() if any(f["part"] == p["id"] for f in d["findings"])]
        out["parts"].append({"id": p["id"], "area": p["area"], "name": p["name"],
                             "state": state(p["id"], seen[0]) if seen else state(p["id"], d) if d else "not checked"})
    merged: dict = {}
    for name, d in files.items():
        for f in d["findings"]:
            key = (f["kind"], f.get("same_as") or alike(f["title"]))
            m = merged.get(key)
            if m is None:
                m = merged[key] = {**f, "parts": [], "areas": [], "seen": 0, "picture": f"{name}/{f['picture']}" if f.get("picture") else ""}
                m["where"] = []
                del m["part"]
            m["seen"] += 1
            m["parts"] += [f["part"]] if f["part"] not in m["parts"] else []
            m["areas"] += [d["area"]] if d["area"] not in m["areas"] else []
            m["where"] += [w for w in f["where"] if w not in m["where"]]
    n = {"fault": 0, "proposal": 0}
    for m in sorted(merged.values(), key=lambda m: (m.get("done", "") != "", -len(m["parts"]), m["areas"], m["title"])):
        n[m["kind"]] += 1
        m["number"] = f"{'F' if m['kind'] == 'fault' else 'P'}{n[m['kind']]}"
        out["faults" if m["kind"] == "fault" else "proposals"].append(m)
    out["proposals"].sort(key=lambda m: RECOMMEND.index(m["recommendation"]))
    return out


def places(m: dict) -> str:
    by: dict = {}
    for w in m["where"]:
        by.setdefault(w.get("address", ""), []).append(w)
    names = {"chromium": "Chrome", "webkit": "Safari"}
    return "; ".join(f"{a} ({', '.join(sorted({names.get(w.get('engine'), w.get('engine') or 'command') + (f' {w['width']}' if w.get('width') else '') for w in ws}))})"
                     for a, ws in by.items())


def x(text) -> str:
    return html.escape(str(text if text is not None else ""))


def page(title: str, body: str) -> str:
    links = "".join(f'<link rel="stylesheet" href="look/{n}">' for n in LOOK)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{x(title)}</title>{links}</head><body><main class="page pad stack">{body}</main></body></html>\n')


CHIP = {"fault": "chip warning", "proposal": "chip outline", "ok": "chip success", "not checked": "chip"}


def chip(s: str, n=None) -> str:
    return f'<span class="{CHIP[s]}">{x(s if n is None else f"{n} {s}")}</span>'


def card(m: dict, rows: list[tuple[str, str]]) -> str:
    shot = f'<p><a href="{x(m["picture"])}"><img src="{x(m["picture"])}" alt="{x(m["title"])}" loading="lazy" width="320"></a></p>' if m["picture"] else ""
    more = f" · seen {m['seen']} times" if m["seen"] > 1 else ""
    said = "".join(f"<dt class=\"meta\">{x(k)}</dt><dd>{v}</dd>" for k, v in rows if v)
    return (f'<article class="card pad stack" id="{m["number"]}"><h3>{m["number"]} {x(m["title"])}</h3>'
            f'<p class="meta">{x(", ".join(m["parts"]))}{more}</p>{shot}<dl>{said}</dl><p class="meta">{x(places(m))}</p></article>')


def write(j: dict, parts: dict, files: dict, commit: str, out: Path) -> None:
    count = {s: sum(p["state"] == s for p in j["parts"]) for s in STATES}
    open_faults = [m for m in j["faults"] if not m.get("done")]
    rows = ""
    for a, area in parts["areas"].items():
        own = [p for p in j["parts"] if p["area"] == a]
        per = {s: sum(p["state"] == s for p in own) for s in STATES}
        who = ", ".join(sorted({d["by"] for d in files.values() if d["area"] == a})) or "nobody yet"
        rows += (f'<tr><td class="key"><a href="#{a}">{a}</a></td><td>{x(area["name"])}</td><td>{" ".join(chip(s, per[s]) for s in STATES if per[s])}</td>'
                 f"<td>{x(who)}</td></tr>")
    detail = "".join(f'<details id="{a}"><summary>{a} {x(area["name"])}</summary><ul>'
                     + "".join(f'<li>{chip(p["state"])} {x(p["name"])} <span class="meta">{p["id"]}</span></li>' for p in j["parts"] if p["area"] == a)
                     + "</ul></details>" for a, area in parts["areas"].items())
    faults = "".join(card(m, [("Steps", "<ol>" + "".join(f"<li>{x(s)}</li>" for s in m["steps"]) + "</ol>"), ("Expected", x(m["expected"])),
                              ("Found", x(m["found"])), ("Output", f"<pre>{x(m['output'])}</pre>" if m.get("output") else ""),
                              ("Repair", x(m.get("done") and f"done: {m['done']}" or {"direct": "directly", "list": "on the list, with a before and after"}[m["repair"]]))])
                     for m in j["faults"])
    commits = sorted({d["commit"] for d in files.values()})
    (out / "index.html").write_text(page("Full test of orch", f"""<h1>Full test of orch</h1>
<p class="meta">Tested: {x(", ".join(commits))} · joined with {x(commit)} on {time.strftime("%Y-%m-%d %H:%M")}</p>
<p>{" ".join(chip(s, count[s]) for s in STATES)} of {len(j["parts"])} parts.
 {len(open_faults)} faults are open, {len(j["faults"]) - len(open_faults)} repaired. <a href="proposals.html">{len(j["proposals"])} proposals</a>.</p>
<div class="card table-wrap"><table class="data-table"><thead><tr><th>Area</th><th>What</th><th>Parts</th><th>Tested by</th></tr></thead><tbody>{rows}</tbody></table></div>
<h2>Faults</h2>{faults or "<p>None.</p>"}<h2>Every part</h2>{detail}"""), encoding="utf-8")
    cards = "".join(card(m, [("Before", x(m["before"])), ("Proposal", x(m["proposal"])), ("Effort", f"{m['effort']}, {EFFORT[m['effort']]}"),
                             ("Recommendation", x(f"{m['recommendation']}: {m['why']}"))]) for m in j["proposals"])
    (out / "proposals.html").write_text(page("Proposals of the full test", f'<p><a href="index.html">Overview</a></p><h1>Proposals</h1>'
                                             f'<p>Other steps, a new look, a new rule or a new function. Nothing here is built before the owner picked it.</p>'
                                             f"{cards or '<p>None.</p>'}"), encoding="utf-8")
    (out / "joined.json").write_text(json.dumps({"schema": "orch.fulltest/1", "commits": commits, "count": count, **j}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = [f"# Full test: {count['ok']} ok, {count['fault']} fault, {count['proposal']} proposal, {count['not checked']} not checked of {len(j['parts'])}", ""]
    lines += [f"- {m['number']} {m['title']} ({', '.join(m['parts'])}){' - repaired: ' + m['done'] if m.get('done') else ''}" for m in j["faults"]]
    lines += ["", "## Proposals", ""] + [f"- {m['number']} [{m['recommendation']}, {m['effort']}] {m['title']}: {m['proposal']}" for m in j["proposals"]]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def join_command(src: Path, out: Path, parts: dict, commit: str) -> int:
    """Every area file under `src`; its folder (with its pictures) goes along under the file's own number."""
    found = sorted(p for p in src.rglob("A[0-9][0-9]*.json") if out.resolve() not in p.resolve().parents)
    if not found:
        raise Bad(f"There is no area file (A01.json and the like) in {src}. Make one: kit.sh draft <walk folder> --by <who>.")
    files, bad = {}, []
    for i, p in enumerate(found, 1):
        d = read(p, RESULT)
        bad += [f"{p}: {line}" for line in problems(d, parts, p.parent)]
        files[f"{d['area']}-{i}"] = d
    if bad:
        raise Bad("Nothing was joined. Repair these first:\n" + "\n".join(f"  {b}" for b in bad))
    out.mkdir(parents=True, exist_ok=True)
    (out / "look").mkdir(exist_ok=True)
    for n in LOOK:
        shutil.copy2(STATIC / n, out / "look" / n)
    j = joined(files, parts)
    for (name, d), p in zip(files.items(), found, strict=True):
        for f in d["findings"]:
            if f.get("picture"):
                to = out / name / f["picture"]
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p.parent / f["picture"], to)
    write(j, parts, files, commit, out)
    print((out / "summary.md").read_text(encoding="utf-8").splitlines()[0].removeprefix("# "))
    print(f"{len(j['faults'])} faults, {len(j['proposals'])} proposals: {out / 'index.html'}")
    return 0
