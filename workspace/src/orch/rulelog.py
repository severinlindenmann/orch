"""Who changed what helpers may do (ORCH-4334): one log for every rule area, read by `orch config changes`.

A rule area is one place where a person (or, where allowed, a helper) sets what helpers may do: the ask list,
review and away, protected machines and contacts are the core's own; an add-on declares its area in its
manifest (`[rule_area]`, contracts/addon-manifest.md) and calls `record` after each change it saves.

Two files, both JSON lines:
- `.orch/rule-changes.jsonl`: changes made by people and helpers. Small and rare, never rotated (the page must
  still show last month's protected-machines change). The first line is a header with the day the log started.
- `.orch/run/rule-actions.jsonl`: what the rules did by themselves (Usage switched accounts, Monitor held
  helper starts). It can grow fast, so it rotates (one `.1` file) and never pushes a person's change out.
Contacts are shared by every workspace of this computer: their changes go to `rule-changes.jsonl` in the orch
home too, and the read merges them, marked as for all workspaces.

`record` never raises: a change the person made stays made. When the line cannot be written it says so once on
stderr. Texts are short plain summaries (capped, scanned for secrets), never raw files or keys.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import statefile

V = 1
CHANGES = "rule-changes.jsonl"
ACTIONS = "rule-actions.jsonl"
IMPORTED = "rule-import.json"
ROTATE_BYTES = 1_000_000
TEXT_MAX = 160
NOW_TIMEOUT = 4.0
KINDS = ("change", "did")

# The core's own areas: id -> (label, who can change it, where it is changed: a dashboard link)
CORE_AREAS: dict[str, dict] = {
    "ask": {
        "label": "When helpers must ask",
        "who": "Only a person",
        "page": "#settings/rules",
        "page_label": "Change in Settings",
    },
    "review": {
        "label": "Review and away",
        "who": "A person; a helper may only turn some of these off",
        "page": "#settings/rules",
        "page_label": "Change in Settings",
    },
    "protected": {
        "label": "Protected machines",
        "who": "Only a person",
        "page": "#settings/safety",
        "page_label": "Change in Settings",
    },
    "contacts": {
        "label": "Who can reach this workspace",
        "who": "Only a person",
        "page": "#settings/contacts",
        "page_label": "Change in Settings",
        "home": True,
    },
}

# `orch config set` keys whose changes are recorded, by area. The words name the setting in a change line.
CONFIG_KEYS: dict[str, tuple[str, str]] = {
    "workflow.reviewer": ("review", "The Reviewer"),
    "workflow.reviewer_answers": ("review", "Reviewer answers routine questions"),
    "workflow.reviewer_look": ("review", "Second look on bigger work"),
    "workflow.evidence_challenger": ("review", "Evidence challenger"),
    "workflow.reviewer_mode": ("review", "What the Reviewer may do"),
    "workflow.reviewer_kinds": ("review", "Work the Reviewer accepts by itself"),
    "workflow.auto_reviewer": ("review", "Auto Reviewer"),
    "workflow.away": ("review", "Away mode"),
    "workspace.protected_machines": ("protected", "Protected machines"),
}


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def changes_path(root: Path) -> Path:
    return Path(root) / ".orch" / CHANGES


def actions_path(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / ACTIONS


def _home_path(root: Path) -> Path | None:
    """The orch home's contacts log, or None when this workspace has no guarded home (a refusal is not an
    error here: the change itself already went through its own checks)."""
    try:
        from orch import home

        return home.guarded_home(Path(root)) / CHANGES
    except Exception:  # noqa: BLE001 - no home, no home log; the workspace log still has the line
        return None


def _say(msg: str) -> None:
    try:
        print(f"Note: {msg}", file=sys.stderr)
    except Exception:  # noqa: BLE001 - a closed stderr never breaks the change
        pass


def clean(text, root: Path | None = None) -> str | None:
    """One short plain line: no line breaks, at most TEXT_MAX characters, and nothing that looks like a
    secret."""
    if text is None:
        return None
    s = " ".join(str(text).split())
    if len(s) > TEXT_MAX:
        s = s[: TEXT_MAX - 1].rstrip() + "…"
    if not s:
        return s
    try:
        from orch import secretscan

        if secretscan.find(s, None, strict=False, labels=False):
            return "(hidden: it looked like a key)"
    except Exception:  # noqa: BLE001 - a scan that cannot run hides the text rather than keep it
        return "(hidden)"
    return s


def _append(path: Path, rows: list[dict], header: bool = False, rotate: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with statefile.locked(path.with_name(path.name + ".lock"), wait=3.0, stale_after=30):
        if rotate:
            try:
                if path.stat().st_size > ROTATE_BYTES:
                    os.replace(path, path.with_name(path.name + ".1"))
            except FileNotFoundError:
                pass
        new = not path.exists() or path.stat().st_size == 0
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            if new and header:
                f.write(json.dumps({"v": V, "started": _iso(_now())}) + "\n")
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def row(
    area: str,
    what: str,
    by: str,
    *,
    before=None,
    after=None,
    kind: str = "change",
    ticket: str | None = None,
    at: str | None = None,
    root: Path | None = None,
) -> dict:
    r = {
        "v": V,
        "at": at or _iso(_now()),
        "area": str(area)[:40],
        "what": clean(what, root) or "",
        "by": str(by or "agent:unknown")[:80],
        "kind": kind if kind in KINDS else "change",
    }
    for k, v in (("before", before), ("after", after)):
        if v is not None:
            r[k] = clean(v, root)
    if ticket:
        r["ticket"] = str(ticket)[:40]
    return r


def record(
    root: Path,
    area: str,
    what: str,
    by: str,
    *,
    before=None,
    after=None,
    kind: str = "change",
    ticket: str | None = None,
    home: bool = False,
) -> bool:
    """Write one line. kind "change" (a person or a helper changed a rule) or "did" (a rule acted by itself;
    `by` is then `orch:<area>`). `home`: the rule is shared by every workspace here (contacts). Never
    raises."""
    try:
        if not ticket and str(by).startswith("agent:"):
            ticket = _run_ticket(root)  # a helper's change names the ticket it worked on
        r = row(area, what, by, before=before, after=after, kind=kind, ticket=ticket, root=root)
        if r["kind"] == "did":
            _append(actions_path(root), [r], rotate=True)
            return True
        _append(changes_path(root), [r], header=True)
        if home:
            hp = _home_path(root)
            if hp is not None:
                _append(hp, [{**r, "home": True}], header=True)
        return True
    except Exception as e:  # noqa: BLE001 - the change stays made; only its line is missing
        _say(f"the change was saved, but who made it could not be written down ({type(e).__name__}).")
        return False


def _run_ticket(root: Path) -> str | None:
    """The key (else the id) of the ticket a helper's run works on, from its environment."""
    tid = os.environ.get("ORCH_TICKET")
    if not tid:
        return None
    try:
        from orch import ticketindex

        for r in ticketindex.rows(root):
            if r.get("id") == tid:
                return str(r.get("key") or tid)
    except Exception:  # noqa: BLE001 - the id is enough
        pass
    return tid


def record_config(root: Path, key: str, before, after, by: str) -> bool:
    """`orch config set` of a key that is a rule (CONFIG_KEYS); other keys are not recorded here."""
    hit = CONFIG_KEYS.get(key)
    if not hit or _same(before, after):
        return False
    area, name = hit
    return record(root, area, f"{name}: {_words(after)}", by, before=_words(before), after=_words(after))


def _same(a, b) -> bool:
    return _words(a) == _words(b)


def _words(v) -> str:
    if v is None or v == "" or v == []:
        return "not set"
    if v is True:
        return "on"
    if v is False:
        return "off"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v) or "not set"
    return str(v)


# --- reading ------------------------------------------------------------------------------------------------


def _read_lines(path: Path) -> tuple[list[dict], str | None]:
    rows, started = [], None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return rows, started
    for ln in text.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue  # a hand-broken line is skipped, the rest still reads
        if not isinstance(d, dict):
            continue
        if "started" in d and "at" not in d:
            started = started or str(d["started"])
            continue
        if isinstance(d.get("at"), str) and isinstance(d.get("area"), str):
            rows.append(d)
    return rows, started


def started(root: Path) -> str | None:
    return _read_lines(changes_path(root))[1]


def who_kind(by: str) -> str:
    """person, helper or orch."""
    b = str(by or "")
    if b.startswith("human:"):
        return "person"
    if b.startswith("orch:") or b == "orch":
        return "orch"
    return "helper"


def who_name(by: str) -> str:
    b = str(by or "")
    if b.startswith("human:"):
        return b[6:] or "A person"
    if b.startswith("orch:"):
        return "orch itself"
    if b.startswith("agent:"):
        return "Helper" if b[6:] in ("", "unknown", "helper") else f"Helper ({b[6:]})"
    return b or "Unknown"


def read(
    root: Path,
    *,
    area: str | None = None,
    who: str | None = None,
    did: bool = False,
    before: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """Newest first. `who`: people or helpers. `did`: also what the rules did. `before`: rows older than that
    time (paging). `limit` counts changes and `did` rows each for themselves, so many `did` rows never push a
    person's change out. Contacts lines of the orch home are merged (marked home) without doubles."""
    import_past(root)
    rows, _ = _read_lines(changes_path(root))
    seen = {(r.get("at"), r.get("area"), r.get("what"), r.get("by")) for r in rows}
    hp = _home_path(root)
    if hp is not None and hp.exists():
        for r in _read_lines(hp)[0]:
            k = (r.get("at"), r.get("area"), r.get("what"), r.get("by"))
            if k not in seen:
                rows.append({**r, "home": True})
                seen.add(k)
    if did:
        ap = actions_path(root)
        for p in (ap.with_name(ap.name + ".1"), ap):
            rows += [{**r, "kind": "did"} for r in _read_lines(p)[0]]
    out = []
    for r in rows:
        r.setdefault("kind", "change")
        wk = who_kind(r.get("by", ""))
        if r["kind"] != "did" and wk == "orch":
            r["kind"] = "did"
        if r["kind"] == "did" and not did:
            continue
        if area and r.get("area") != area:
            continue
        if who == "people" and wk != "person":
            continue
        if who == "helpers" and wk != "helper":
            continue
        if before and str(r.get("at")) > before:  # the same second again: the page drops what it already has
            continue
        out.append({**r, "who_kind": wk, "who_name": who_name(r.get("by", ""))})
    out.reverse()  # written order: the later of two lines in the same second comes first
    out.sort(key=lambda r: str(r.get("at")), reverse=True)
    top = max(1, min(int(limit), 1000))
    taken = dict.fromkeys(KINDS, 0)
    page = []
    for r in out:
        k = "did" if r["kind"] == "did" else "change"
        taken[k] += 1
        if taken[k] <= top:
            page.append(r)
    return page


# --- areas --------------------------------------------------------------------------------------------------


def addon_areas(root: Path) -> dict[str, dict]:
    """`[rule_area]` of every add-on that is on here: id -> {label, who, page, page_label, now, past,
    addon}."""
    try:
        from orch import addons

        found = addons.active_manifests(root)
    except Exception:  # noqa: BLE001 - no add-ons, only the core's areas
        return {}
    out = {}
    for name, m in sorted(found.items()):
        a = m.get("rule_area")
        if isinstance(a, dict) and a.get("id") and a["id"] not in CORE_AREAS:
            out[a["id"]] = {**a, "addon": name, "cmd": addons.command(m)}
    return out


def _run_addon(root: Path, area: dict, args: list[str]) -> str | None:
    """`orch <addon> <args>` through orch's own python, short timeout; its stdout or None."""
    try:
        from orch import addons

        env = addons._child_env(Path(root), area["addon"])
        r = subprocess.run(  # noqa: S603 - the one command orch starts this add-on with (addons.command)
            [*area["cmd"], *args],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=NOW_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError, KeyError):
        return None
    return r.stdout if r.returncode == 0 else None


def _core_now(root: Path, aid: str) -> str:
    from orch import config

    if aid == "ask":
        try:
            from orch import askwhen

            own = askwhen.path(root).exists()
        except Exception:  # noqa: BLE001
            own = False
        return (
            "Helpers ask first by this workspace's own list."
            if own
            else "Helpers ask first before anything that cannot be undone, costs money, touches production, "
            "deletes real data or is seen outside (orch's own list)."
        )
    if aid == "protected":
        try:
            machines = config.protected_machines(root)
        except Exception:  # noqa: BLE001
            machines = []
        return (
            "No helper may test on: " + ", ".join(machines) + "."
            if machines
            else "No machine is marked off limits."
        )
    if aid == "review":
        cfg = _cfg(root)
        wf = cfg.get("workflow", {}) if isinstance(cfg.get("workflow"), dict) else {}
        parts = [
            "The Reviewer is " + ("on" if wf.get("reviewer") else "off"),
            "answers routine questions after 30 minutes" if wf.get("reviewer_answers") else None,
            "Away is " + ("on" if wf.get("away") else "off"),
        ]
        return (
            "; ".join(p for p in parts if p)
            + ". New wording, money, going live, deleting data and keys always wait for a person."
        )
    if aid == "contacts":
        return "Only contacts a person accepted can send work here."
    return ""


def _cfg(root: Path) -> dict:
    try:
        from orch import config

        return config.read(root) or {}
    except Exception:  # noqa: BLE001
        return {}


def areas(root: Path, rows: list[dict] | None = None, now: bool = True) -> list[dict]:
    """Every area here with its label, who can change it, where, the rule now (one line) and its last change
    by a person or a helper (None when nothing was recorded)."""
    rows = rows if rows is not None else read(root, limit=1000)
    last: dict[str, dict] = {}
    for r in rows:
        if r.get("kind") != "did":
            last.setdefault(r.get("area"), r)
    out = []
    for aid, a in [*CORE_AREAS.items(), *addon_areas(root).items()]:
        line = ""
        if now:
            if aid in CORE_AREAS:
                line = _core_now(root, aid)
            elif isinstance(a.get("now"), list):
                said = _run_addon(root, a, a["now"])
                try:
                    line = str(json.loads(said or "{}").get("line") or "")
                except (ValueError, AttributeError):
                    line = ""
        out.append(
            {
                "id": aid,
                "label": a.get("label") or aid,
                "who": a.get("who") or "Only a person",
                "page": a.get("page") or "",
                "page_label": a.get("page_label") or "Change it",
                "now": clean(line) or "",
                "home": bool(a.get("home")),
                "last": last.get(aid),
            }
        )
    return out


# --- earlier history of add-ons -----------------------------------------------------------------------------


def import_past(root: Path) -> int:
    """Once per add-on: its `[rule_area] past` command prints its older changes as JSON rows in this log's
    form ({at, what, by, before?, after?, kind?}); they are added with `imported: true`. Marked done even when
    the add-on had nothing, so it never runs twice. Returns the number of rows added."""
    mark = Path(root) / ".orch" / "run" / IMPORTED
    areas_ = {k: a for k, a in addon_areas(root).items() if isinstance(a.get("past"), list)}
    if not areas_:
        return 0
    mark.parent.mkdir(parents=True, exist_ok=True)
    try:
        with statefile.locked(mark.with_name(mark.name + ".lock"), wait=3.0, stale_after=60):
            return _import_locked(root, mark, areas_)
    except Exception:  # noqa: BLE001 - another read imports now; this one shows what is there
        return 0


def _import_locked(root: Path, mark: Path, areas_: dict) -> int:
    since = started(root)  # rows the add-on wrote here itself from then on are already in the log
    done = statefile.read_json(mark, default={}) if mark.exists() else {}
    if not isinstance(done, dict):
        done = {}
    todo = {k: a for k, a in areas_.items() if k not in done}
    if not todo:
        return 0
    added = 0
    for aid, a in todo.items():
        said = _run_addon(root, a, a["past"])
        try:
            got = json.loads(said) if said else []
        except ValueError:
            got = []
        if said is None:
            continue  # it did not answer: try again next read
        rows = []
        for g in got if isinstance(got, list) else []:
            if not isinstance(g, dict) or not g.get("at") or not g.get("what"):
                continue
            if since and str(g["at"]) >= since:
                continue
            r = row(
                aid,
                g["what"],
                g.get("by") or "agent:unknown",
                before=g.get("before"),
                after=g.get("after"),
                kind=g.get("kind") or "change",
                ticket=g.get("ticket"),
                at=str(g["at"]),
                root=root,
            )
            r["imported"] = True
            rows.append(r)
        try:
            ch = [r for r in rows if r["kind"] == "change"]
            if ch:
                _append(changes_path(root), ch, header=True)
            dd = [r for r in rows if r["kind"] == "did"]
            if dd:
                _append(actions_path(root), dd, rotate=True)
            done[aid] = _iso(_now())
            mark.parent.mkdir(parents=True, exist_ok=True)
            statefile.write_json(mark, done)
            added += len(rows)
        except Exception:  # noqa: BLE001 - try again next read
            continue
    return added


def week_start(at: datetime | None = None) -> str:
    t = (at or _now()).astimezone()
    monday = (t - timedelta(days=t.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return _iso(monday)
